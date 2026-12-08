"""
WhatsApp Cloud API connection — self-service "paste credentials, test, save"
flow (replaces manual Twilio console setup). Mirrors vocero-crm's
GET/PUT/POST(test) shape: the test endpoint never persists, PUT always
re-validates server-side before saving.
"""
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.config import settings
from app.core.crypto import encrypt_secret
from app.database import get_db
from app.models.user import User
from app.schemas.meta_whatsapp import (
    MetaWhatsappConnectionOut,
    MetaWhatsappCredentials,
    MetaWhatsappHealthOut,
    MetaWhatsappTestResult,
)
from app.services.meta_connect_service import subscribe_app_to_waba, test_connection
from app.services.meta_cost import service_pricing
from app.services.meta_oauth_service import exchange_embedded_code
from app.services.meta_provisioning import (
    configure_app_webhook,
    new_registration_pin,
    register_phone_number,
)
from app.services.meta_service import _connection
from app.services.meta_templates import (
    TemplateCategory,
    TemplateLanguage,
    TemplateValidationError,
    build_components,
    create_template,
    list_templates,
    normalize_name,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["meta-whatsapp"])


def _connection_out(user: User, *, webhook_message: str | None = None) -> MetaWhatsappConnectionOut:
    """Build the connection snapshot returned by every /me/whatsapp-connection*
    endpoint. `webhook_message` carries a transient note from the write that
    just ran (e.g. why the app webhook config failed)."""
    from app.core.crypto import EncryptedValue, decrypt_secret
    from app.services.wa_guide_service import panel_notice

    token_last4 = None
    if user.meta_token_cipher:
        try:
            token = decrypt_secret(EncryptedValue(
                cipher=user.meta_token_cipher, iv=user.meta_token_iv, tag=user.meta_token_tag,
            ))
            token_last4 = token[-4:] if len(token) >= 4 else token
        except Exception:
            token_last4 = None

    return MetaWhatsappConnectionOut(
        waba_id=user.meta_waba_id,
        phone_number_id=user.meta_phone_number_id,
        display_phone_number=user.meta_display_phone_number,
        verified_name=user.meta_verified_name,
        status=user.meta_connection_status,
        token_last4=token_last4,
        coexistence=bool(user.meta_coexistence),
        utility_template_status=user.meta_utility_template_status,
        utility_template_name=user.meta_utility_template_name,
        appointment_template_name=user.meta_appointment_template_name,
        radio_invite_template_name=user.meta_radio_invite_template_name,
        app_id_last4=(user.meta_app_id[-4:] if user.meta_app_id else None),
        app_secret_set=bool(user.meta_app_secret_cipher),
        webhook_configured=bool(user.meta_webhook_configured),
        webhook_message=webhook_message,
        verification_status=user.meta_verification_status,
        guide_notice=panel_notice(user, cfg=settings),
        wa_app_since=user.wa_app_since,
    )


@router.get("/me/whatsapp-connection", response_model=MetaWhatsappConnectionOut)
async def get_whatsapp_connection(current_user: User = Depends(get_current_user)):
    return _connection_out(current_user)


@router.get("/me/whatsapp-health", response_model=MetaWhatsappHealthOut)
async def get_whatsapp_health(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Capa 15 anti-baneo: snapshot de todo lo que las capas 6-14 vienen
    calculando en segundo plano (rating, tier, warm-up, tope efectivo de
    destinatarios, campañas activas/pausadas) para que el advertiser no
    tenga que adivinar por qué sus campañas dejaron de enviarse."""
    from sqlalchemy import func, select

    from app.models.campaign import Campaign
    from app.models.message import Message
    from app.services.meta_quality_service import (
        resolve_tier_limit,
        resolve_warmup_cap,
        warmup_days_remaining,
    )
    from app.workers.task_helpers.campaign_ops import get_recipient_cap_state

    tier_limit = resolve_tier_limit(current_user.meta_messaging_tier)
    warmup_cap = resolve_warmup_cap(current_user.meta_connected_at)
    cap_state = await get_recipient_cap_state(db, current_user)

    # Meta error 131042 = business-eligibility / payment-method problem on the
    # WABA — templates (any business-initiated message) stop going out entirely
    # until a payment method is added. It's an account-config gap Meta never
    # surfaces in-app, so mirror the last 7 days of failed sends carrying it.
    billing_error_last_seen = (
        await db.execute(
            select(func.max(Message.created_at)).where(
                Message.advertiser_id == current_user.id,
                Message.error_code.ilike("%131042%"),
                Message.created_at >= datetime.now(timezone.utc) - timedelta(days=7),
            )
        )
    ).scalar_one_or_none()

    counts_result = await db.execute(
        select(Campaign.status, func.count()).where(
            Campaign.advertiser_id == current_user.id,
            Campaign.status.in_(("scheduled", "running", "paused")),
        ).group_by(Campaign.status)
    )
    counts = dict(counts_result.all())
    active_count = counts.get("scheduled", 0) + counts.get("running", 0)
    paused_count = counts.get("paused", 0)

    return MetaWhatsappHealthOut(
        quality_rating=current_user.meta_quality_rating,
        messaging_tier=current_user.meta_messaging_tier,
        tier_recipient_limit=tier_limit,
        send_throttle_per_hour=current_user.meta_send_throttle_per_hour,
        connected_at=current_user.meta_connected_at.isoformat() if current_user.meta_connected_at else None,
        warmup_active=warmup_cap is not None,
        warmup_recipient_cap=warmup_cap,
        warmup_days_remaining=warmup_days_remaining(current_user.meta_connected_at),
        recipients_sent_last_24h=cap_state.count,
        effective_recipient_limit=cap_state.limit,
        active_campaigns_count=active_count,
        paused_campaigns_count=paused_count,
        billing_error_recent=billing_error_last_seen is not None,
        billing_error_last_seen=billing_error_last_seen.isoformat() if billing_error_last_seen else None,
    )


@router.post("/me/whatsapp-connection/test", response_model=MetaWhatsappTestResult)
async def test_whatsapp_connection(
    body: MetaWhatsappCredentials,
    current_user: User = Depends(get_current_user),
):
    """Validate token<->phone_number_id against the Graph API. Never persists.
    Requires auth even though nothing is written — otherwise this endpoint
    would be an open proxy for probing arbitrary Meta credentials."""
    check = await test_connection(body.phone_number_id, body.token)
    if not check.ok:
        status_code = 503 if check.code == "meta_unavailable" else 422
        raise HTTPException(status_code=status_code, detail=check.message)
    return MetaWhatsappTestResult(
        ok=check.ok,
        display_phone_number=check.display_phone_number,
        verified_name=check.verified_name,
        code=check.code,
        message=check.message,
    )


class MetaEmbeddedConfigOut(BaseModel):
    app_id: str
    config_id: str
    enabled: bool
    # Para el aviso de cobro: respuestas gratis al mes y lo que cobra Meta después.
    free_service_messages: int
    service_price_mxn: float
    # Datos que IaRadio ya tiene, para que la ventana de Meta salga llenada
    # (extras.setup): el dueño solo revisa y toca Siguiente. Meta los usa al
    # crear una empresa nueva; si no le sirven, la ventana sale vacía.
    prefill: dict | None = None


# Giro libre del negocio → categoría de WhatsApp de Meta (si no encaja, OTHER).
_META_CATEGORIES = (
    (("restaur", "comida", "cocina", "taco", "pizz", "cafe", "café", "panader", "tlayud", "antojit", "fonda"), "RESTAURANT"),
    (("abarrot", "tiendita", "super", "miscel", "fruter", "carnicer"), "GROCERY"),
    (("estetic", "estétic", "salon", "salón", "barber", "uñas", "spa", "belleza"), "BEAUTY"),
    (("ropa", "boutique", "zapat", "calzado", "moda"), "APPAREL"),
    (("doctor", "medic", "médic", "dental", "dentist", "consultorio", "clinica", "clínica", "farmac", "veterin"), "HEALTH"),
    (("escuela", "academ", "curso", "clases", "colegio"), "EDU"),
    (("hotel", "hostal", "posada", "cabaña"), "HOTEL"),
    (("taller", "mecanic", "mecánic", "auto", "llanter", "refacc"), "AUTO"),
    (("tienda", "celular", "electr", "papeler", "ferreter", "regal", "accesori", "venta"), "RETAIL"),
    (("abogad", "contador", "contab", "inmobil", "notar", "despacho", "servicio"), "PROF_SERVICES"),
    (("evento", "fiesta", "banquet", "salon de eventos"), "EVENT_PLAN"),
)


def _meta_category(category: str | None) -> str:
    text = (category or "").lower()
    for words, meta in _META_CATEGORIES:
        if any(w in text for w in words):
            return meta
    return "OTHER"


def _signup_prefill(user: User) -> dict | None:
    name = (user.business_name or "").strip()[:100]
    if not name:
        return None
    business: dict = {"name": name, "email": user.email, "country": (user.country or "MX")[:2].upper()}
    if user.slug and settings.FRONTEND_URL.startswith("https://"):
        business["website"] = f"{settings.FRONTEND_URL.rstrip('/')}/sitio/{user.slug}"
    city = (user.city or "").strip()
    description = f"{name}{f' en {city}' if city else ''}. Escríbenos y te atendemos al momento."[:512]
    return {
        "business": business,
        "phone": {"displayName": name, "category": _meta_category(user.business_category), "description": description},
    }


@router.post("/me/whatsapp-guide/app-started", response_model=MetaWhatsappConnectionOut)
async def whatsapp_guide_app_started(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """El dueño ya pasó su número a WhatsApp Business (guía de la mascota):
    a los 7 días le avisamos que ya puede conectar
    (docs/specs/2026-12-08-conectar-whatsapp-guiado.md, casos 6 y 8)."""
    from app.services.wa_guide_service import _today

    if not _embedded_enabled_for(current_user):
        raise HTTPException(status_code=403, detail="Aún no está disponible para tu cuenta")
    current_user.wa_app_since = _today()
    await db.commit()
    await db.refresh(current_user)
    return _connection_out(current_user)


@router.get("/me/whatsapp-embedded-config", response_model=MetaEmbeddedConfigOut)
async def get_whatsapp_embedded_config(current_user: User = Depends(get_current_user)):
    """Expose whether one-click "Conectar con Meta" is wired up server-side.
    App ID / config ID are public (they ship inside the FB JS SDK anyway).
    `enabled` also requires the explicit META_EMBEDDED_SIGNUP_ENABLED switch —
    the config can sit loaded in prod with the button still hidden until Meta
    approves TP/BSP (see meta_oauth_service docstring / migration notes)."""
    free_messages, price_mxn = service_pricing()
    return MetaEmbeddedConfigOut(
        app_id=settings.META_APP_ID,
        config_id=settings.META_EMBEDDED_SIGNUP_CONFIG_ID,
        enabled=_embedded_enabled_for(current_user),
        free_service_messages=free_messages,
        service_price_mxn=price_mxn,
        prefill=_signup_prefill(current_user),
    )


@router.post("/me/whatsapp-connection/help")
async def request_whatsapp_connection_help(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """"Quiero conectar mi WhatsApp": la petición queda en el Inbox de IaRadio
    (docs/specs/2026-10-17-meta-sin-friccion.md)."""
    from app.services.meta_help_request import request_whatsapp_help

    if not await request_whatsapp_help(db, current_user):
        raise HTTPException(
            status_code=422,
            detail="No pudimos registrar tu solicitud. Revisa que tu WhatsApp personal esté en Datos del negocio.",
        )
    return {"ok": True}


def _embedded_enabled_for(user: User) -> bool:
    """El botón aplica a este usuario (docs/specs/2026-10-12-conectar-con-meta.md)."""
    from app.services.wa_guide_service import pilot_enabled

    return pilot_enabled(user, settings)


def _is_central_account(user: User) -> bool:
    from app.services.wa_guide_service import is_central_account

    return is_central_account(user, settings)


async def _number_taken(db: AsyncSession, phone_number_id: str, user: User) -> bool:
    if phone_number_id and phone_number_id == settings.IARADIO_WA_PHONE_NUMBER_ID:
        return True
    other = await db.scalar(
        select(User.id).where(User.meta_phone_number_id == phone_number_id, User.id != user.id).limit(1)
    )
    return other is not None


class MetaEmbeddedSignupBody(BaseModel):
    """Payload from the "Conectar con Meta" flow: the OAuth code plus the
    WABA/phone the customer picked in Meta's own signup window. The IDs may
    come empty when Meta's sessionInfo message didn't arrive — the server
    then reads them from the token."""
    code: str
    waba_id: str = ""
    phone_number_id: str = ""
    # Meta terminó con FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING: el número es
    # el de su app WhatsApp Business (coexistencia).
    coexistence: bool = False


@router.post("/me/whatsapp-connection/embedded", response_model=MetaWhatsappConnectionOut)
async def connect_whatsapp_embedded(
    body: MetaEmbeddedSignupBody,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """One-click "Conectar con Meta" (Embedded Signup). Exchanges the code
    server-side, persists the resulting long-lived token, and subscribes the
    webhook — the advertiser never touches a token."""
    if _is_central_account(current_user):
        raise HTTPException(status_code=403, detail="Esta cuenta tiene el número central de IaRadio; no se puede reemplazar desde aquí")
    if not _embedded_enabled_for(current_user):
        raise HTTPException(status_code=403, detail="Conectar con Meta todavía no está disponible para tu cuenta")
    result = await exchange_embedded_code(body.code, body.waba_id, body.phone_number_id)
    if not result.ok or not result.token:
        status_code = 503 if result.code == "meta_unavailable" else 422
        raise HTTPException(status_code=status_code, detail=result.message)
    # Candado: si Meta no mandó los pasos de registro, el número sale del
    # token, y el Facebook del dueño de IaRadio también tiene el número
    # central. Nunca se pega (ni se re-registra) un número que ya es de otra
    # cuenta, empezando por el central.
    if await _number_taken(db, result.phone_number_id, current_user):
        raise HTTPException(
            status_code=409,
            detail="Ese número ya está conectado a otra cuenta de IaRadio. Vuelve a conectar y elige el número de tu negocio.",
        )

    from app.services.coexistence_service import is_on_business_app

    # El aviso del navegador puede perderse: Meta también dice si el número
    # está en la app Business, y registrarlo ahí está prohibido.
    coexistence = body.coexistence or await is_on_business_app(result.phone_number_id, result.token) is True
    if coexistence:
        # Coexistencia: el número ya está registrado en su app y Meta prohíbe
        # volver a registrarlo (docs/specs/2026-10-12-coexistencia.md).
        current_user.meta_verification_status = "registered"
    else:
        # Embedded Signup numbers must be registered on the Cloud API before they
        # can send. A failure doesn't block the connection (the token is valid);
        # verification_status tells the wizard to show it.
        pin = new_registration_pin()
        registration = await register_phone_number(result.phone_number_id, result.token, pin)
        if registration.ok and not registration.data.get("already_registered"):
            pin_enc = encrypt_secret(pin)
            current_user.meta_pin_cipher = pin_enc.cipher
            current_user.meta_pin_iv = pin_enc.iv
            current_user.meta_pin_tag = pin_enc.tag
        current_user.meta_verification_status = "registered" if registration.ok else "register_failed"
    current_user.meta_coexistence = coexistence
    if coexistence:
        # Recién conectado desde su app: el reloj de "abre tu app" empieza hoy.
        current_user.wa_app_owner_seen_at = datetime.now(timezone.utc)

    # Igual que el formulario manual: la rampa anti-baneo (capa 11) solo se
    # reinicia con un número distinto, no al reconectar el mismo.
    if current_user.meta_phone_number_id != result.phone_number_id:
        current_user.meta_connected_at = datetime.now(timezone.utc)
    # Ahora el número va por la app de IaRadio: los datos de una app propia
    # (formulario manual) ya no aplican y no deben mezclarse.
    current_user.meta_app_id = None
    current_user.meta_app_secret_cipher = None
    current_user.meta_app_secret_iv = None
    current_user.meta_app_secret_tag = None
    current_user.meta_webhook_configured = False

    enc = encrypt_secret(result.token)
    current_user.meta_waba_id = result.waba_id
    current_user.meta_phone_number_id = result.phone_number_id
    current_user.meta_display_phone_number = result.display_phone_number
    current_user.meta_verified_name = result.verified_name
    current_user.meta_token_cipher = enc.cipher
    current_user.meta_token_iv = enc.iv
    current_user.meta_token_tag = enc.tag
    current_user.meta_connection_status = "connected"
    await db.commit()
    await db.refresh(current_user)

    await subscribe_app_to_waba(result.waba_id, result.token)
    if coexistence:
        # Contactos e historial: Meta los da una sola vez y solo en las
        # primeras 24 h — se piden ya; si falla, la conexión no se pierde.
        from app.services.coexistence_service import request_initial_sync

        await request_initial_sync(result.phone_number_id, result.token)

    return _connection_out(current_user)


@router.put("/me/whatsapp-connection", response_model=MetaWhatsappConnectionOut)
async def save_whatsapp_connection(
    body: MetaWhatsappCredentials,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Re-validate server-side (never trust a client-reported 'it works'), then persist."""
    check = await test_connection(body.phone_number_id, body.token)
    if not check.ok:
        status_code = 503 if check.code == "meta_unavailable" else 422
        raise HTTPException(status_code=status_code, detail=check.message)

    # Capa 11: reiniciar la rampa de warm-up solo si es un número distinto al
    # que ya estaba conectado (incluye la primera conexión, donde no había
    # ninguno). Ojo: NO usar "meta_connected_at is None" como condición extra
    # — eso dispararía en cualquier resave (ej. refrescar un token vencido)
    # de una cuenta ya conectada desde antes de que existiera esta columna,
    # reiniciando de la nada la rampa de un número que ya lleva meses sano.
    is_new_number = current_user.meta_phone_number_id != body.phone_number_id
    if is_new_number:
        current_user.meta_connected_at = datetime.now(timezone.utc)

    enc = encrypt_secret(body.token)
    current_user.meta_waba_id = body.waba_id
    current_user.meta_phone_number_id = body.phone_number_id
    current_user.meta_display_phone_number = check.display_phone_number
    current_user.meta_verified_name = check.verified_name
    current_user.meta_token_cipher = enc.cipher
    current_user.meta_token_iv = enc.iv
    current_user.meta_token_tag = enc.tag

    # Onboarding manual self-service: si el anunciante trae su propia Meta App,
    # guardamos el App Secret (cifrado) y configuramos el webhook de esa app
    # por Graph API — sin esto, la app del anunciante no está conectada a
    # nuestro webhook central y los mensajes entrantes nunca llegan.
    webhook_message: str | None = None
    if body.app_id and body.app_secret:
        current_user.meta_app_id = body.app_id
        sec = encrypt_secret(body.app_secret)
        current_user.meta_app_secret_cipher = sec.cipher
        current_user.meta_app_secret_iv = sec.iv
        current_user.meta_app_secret_tag = sec.tag

        prov = await configure_app_webhook(body.app_id, body.app_secret)
        current_user.meta_webhook_configured = prov.ok
        if not prov.ok:
            webhook_message = (
                f"Credenciales guardadas, pero no se pudo configurar el webhook automáticamente: "
                f"{prov.message}. Configúralo a mano en tu Meta App → WhatsApp → Configuration "
                f"(Callback URL: {settings.BASE_URL.rstrip('/')}/api/v1/webhooks/meta)."
            )

    # Con App propia: el número ya se validó contra Meta (test_connection ok
    # arriba), así que el único bloqueante de Fase A es el webhook. Si quedó
    # configurado → 'connected'; si falló → 'pending_setup' hasta arreglarlo.
    # Sin App propia (Embedded Signup o número ya 100% en Cloud API) se
    # mantiene el flujo actual.
    if body.app_id and body.app_secret:
        current_user.meta_connection_status = (
            "connected" if current_user.meta_webhook_configured else "pending_setup"
        )
    else:
        current_user.meta_connection_status = "connected"

    await db.commit()
    await db.refresh(current_user)

    await subscribe_app_to_waba(body.waba_id, body.token)

    return _connection_out(current_user, webhook_message=webhook_message)


class MetaTemplatesUpdate(BaseModel):
    utility_template_name: str | None = None
    appointment_template_name: str | None = None
    radio_invite_template_name: str | None = None


@router.patch("/me/whatsapp-templates", response_model=MetaWhatsappConnectionOut)
async def update_whatsapp_templates(
    body: MetaTemplatesUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Record which approved Meta template to use for each purpose (created
    from AdRadio via /me/whatsapp-templates/meta or in WhatsApp Manager).
    """
    if body.utility_template_name is not None:
        name = body.utility_template_name.strip()
        current_user.meta_utility_template_name = name or None
        current_user.meta_utility_template_status = "approved" if name else "not_configured"
    if body.appointment_template_name is not None:
        current_user.meta_appointment_template_name = body.appointment_template_name.strip() or None
    if body.radio_invite_template_name is not None:
        current_user.meta_radio_invite_template_name = body.radio_invite_template_name.strip() or None
    await db.commit()
    await db.refresh(current_user)
    return _connection_out(current_user)


class MetaTemplateOut(BaseModel):
    id: str
    name: str
    language: str
    category: str
    status: str
    body: str
    rejected_reason: str | None = None


class MetaTemplateCreate(BaseModel):
    name: str
    category: TemplateCategory
    language: TemplateLanguage = "es_MX"
    body: str
    examples: list[str] = []
    footer: str | None = None


def _waba_credentials(user: User) -> tuple[str, str]:
    conn = _connection(user)
    if conn is None or not user.meta_waba_id:
        raise HTTPException(status_code=409, detail="Conecta tu WhatsApp primero")
    return user.meta_waba_id, conn[1]


def _raise_for(result) -> None:
    raise HTTPException(status_code=503 if result.code == "meta_unavailable" else 422, detail=result.message)


@router.get("/me/whatsapp-templates/meta", response_model=list[MetaTemplateOut])
async def get_meta_templates(current_user: User = Depends(get_current_user)):
    """The templates on the business's WABA, with their live Meta status."""
    waba_id, token = _waba_credentials(current_user)
    templates, error = await list_templates(waba_id, token)
    if error:
        _raise_for(error)
    return [MetaTemplateOut(**t.__dict__) for t in templates]


@router.post("/me/whatsapp-templates/meta", response_model=MetaTemplateOut, status_code=201)
async def create_meta_template(body: MetaTemplateCreate, current_user: User = Depends(get_current_user)):
    """Submit a new template to Meta for approval (it starts as PENDING;
    Meta usually decides within minutes, sometimes up to 24 h)."""
    waba_id, token = _waba_credentials(current_user)
    try:
        name = normalize_name(body.name)
        components = build_components(body.body, body.examples, body.footer)
    except TemplateValidationError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e

    result = await create_template(
        waba_id, token, name=name, category=body.category, language=body.language, components=components,
    )
    if not result.ok:
        _raise_for(result)
    return MetaTemplateOut(
        id=str(result.data.get("id", "")),
        name=name,
        language=body.language,
        category=result.data.get("category", body.category),
        status=result.data.get("status", "PENDING"),
        body=body.body.strip(),
    )
