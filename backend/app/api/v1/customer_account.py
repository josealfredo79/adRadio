"""Cuenta del cliente — /api/v1/public/me (ver customer_account.py).

El cliente entra con su número + un código por WhatsApp y ve todos los
negocios IaRadio donde es cliente; de ahí salta al portal de cada uno.
"""
import logging
import re
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from redis.asyncio import Redis as AsyncRedis
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.bot_guard import is_honeypot_hit
from app.core.rate_limiter import limiter
from app.core.redis import get_redis_optional
from app.core.turnstile import require_human
from app.database import get_db
from app.domain.campaign_actions import RADIO_MODES
from app.models.appointment import Appointment
from app.models.campaign import Campaign
from app.models.contact import Contact
from app.models.coupon import Coupon
from app.models.message import Message
from app.models.user import User
from app.services.availability_service import TZ
from app.services.customer_account import (
    CodeError,
    canonical_phone,
    check_code,
    contact_phone_canonical,
    issue_code,
    make_account_token,
    read_account_token,
    send_code,
)
from app.services.loyalty_service import get_card, loyalty_config
from app.services.portal_service import make_portal_token

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/public/me", tags=["customer-account"])

# Misma respuesta exista o no el número: no revelar quién es cliente de quién.
CODE_SENT = "Si tu número está registrado con algún negocio, te llegará un código por WhatsApp."


async def _contacts_for(db: AsyncSession, phone: str) -> list[tuple[Contact, User]]:
    rows = await db.execute(
        select(Contact, User)
        .join(User, User.id == Contact.advertiser_id)
        .where(contact_phone_canonical() == phone, Contact.status != "blocked")
        .order_by(User.business_name)
    )
    return list(rows.all())


# Con /mi abierto a todos ya no hay nada que esconder: cualquiera entra.
CODE_SENT_OPEN = "Te mandamos un código por WhatsApp."
NEW_NUMBERS_CAPPED = "Ya pediste muchos códigos hoy desde esta conexión. Intenta mañana."
ONLY_MEXICO = "Por ahora solo números de México (10 dígitos)."
NEW_NUMBERS_DAY_FULL = "Por ahora no podemos mandar más códigos. Intenta en unas horas."


def _open_for(phone: str) -> bool:
    """¿Puede entrar aunque no sea cliente de nadie? (IaRadio como app propia,
    docs/specs/2026-11-30-iaradio-app-propia.md)."""
    raw = (settings.CUSTOMER_ACCOUNT_OPEN or "").strip()
    if raw.lower() == "all":
        return True
    return phone in {canonical_phone(p) for p in raw.split(",") if p.strip()}


def _client_ip(request: Request) -> str:
    """La IP que agregó el proxy de Railway: la ÚLTIMA de X-Forwarded-For.
    La primera la escribe quien manda la petición (uvicorn con
    --forwarded-allow-ips '*' confía en ella), así que un bot podría inventar
    una distinta en cada intento para saltarse el tope."""
    forwarded = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    if forwarded:
        return forwarded[-1]
    return request.client.host if request.client else "unknown"


def _ip_key(ip: str) -> str:
    return f"otp_new_ip:{ip}:{time.strftime('%Y-%m-%d')}"


async def _ip_capped(redis: AsyncRedis, ip: str) -> bool:
    return await redis.scard(_ip_key(ip)) >= settings.OTP_NEW_NUMBERS_PER_IP_DAILY


async def _new_number_allowed(redis: AsyncRedis, ip: str, phone: str) -> str | None:
    """Topes para números NUEVOS (cada código lo cobra Meta y un bot podría
    inventar números): distintos por IP al día y, aparte, un tope diario para
    todo IaRadio menor que el global, para que los clientes que ya existen
    siempre tengan cupo. Reenviar al mismo número no cuenta. None = adelante;
    si no, el mensaje para el 429."""
    key = _ip_key(ip)
    if await redis.sismember(key, phone):
        return None
    if await _ip_capped(redis, ip):
        return NEW_NUMBERS_CAPPED
    # SADD primero y luego contar: con peticiones al mismo tiempo, la que se
    # pase del tope se quita a sí misma (nunca quedan más de las permitidas).
    if await redis.sadd(key, phone):
        await redis.expire(key, 24 * 3600)
        if await redis.scard(key) > settings.OTP_NEW_NUMBERS_PER_IP_DAILY:
            await redis.srem(key, phone)
            return NEW_NUMBERS_CAPPED
    day_key = f"otp_new_global:{time.strftime('%Y-%m-%d')}"
    total = await redis.incr(day_key)
    if total == 1:
        await redis.expire(day_key, 24 * 3600)
    if total > settings.OTP_NEW_NUMBERS_DAILY_MAX:
        await redis.srem(key, phone)
        if total == settings.OTP_NEW_NUMBERS_DAILY_MAX + 1:
            logger.critical("[OTP] Tope diario de números nuevos alcanzado (%s)", settings.OTP_NEW_NUMBERS_DAILY_MAX)
        return NEW_NUMBERS_DAY_FULL
    return None


@router.get("/status")
async def account_status() -> dict:
    return {
        "available": settings.CUSTOMER_ACCOUNT_ENABLED,
        "open": (settings.CUSTOMER_ACCOUNT_OPEN or "").strip().lower() == "all",
    }


def _need_redis(redis: AsyncRedis | None) -> AsyncRedis:
    if redis is None:
        raise HTTPException(status_code=503, detail="Intenta de nuevo en un momento")
    return redis


@router.post("/code")
@limiter.limit("5/minute")
async def request_code(
    request: Request,
    body: dict,
    db: AsyncSession = Depends(get_db),
    redis: AsyncRedis | None = Depends(get_redis_optional),
) -> dict:
    if not settings.CUSTOMER_ACCOUNT_ENABLED:
        raise HTTPException(status_code=503, detail="Muy pronto podrás entrar con tu número.")
    phone = canonical_phone(str(body.get("phone") or ""))
    if phone is None:
        raise HTTPException(status_code=400, detail="Escribe tu número de WhatsApp a 10 dígitos")
    redis = _need_redis(redis)
    is_open = _open_for(phone)
    sent = CODE_SENT_OPEN if is_open else CODE_SENT
    if is_honeypot_hit(body, request, "account_code"):
        return {"message": sent}
    await require_human(body, request, "account_code")
    # Solo se gasta un WhatsApp (lo cobra Meta) si es cliente de alguien, o si
    # /mi está abierto para él (con topes de números nuevos).
    ip = _client_ip(request)
    if not await _contacts_for(db, phone):
        if not is_open:
            return {"message": CODE_SENT}
        # Números de otros países: Meta los cobra varias veces más caro.
        if not phone.startswith("52"):
            raise HTTPException(status_code=400, detail=ONLY_MEXICO)
        blocked = await _new_number_allowed(redis, ip, phone)
        if blocked:
            raise HTTPException(status_code=429, detail=blocked)
    elif is_open and await _ip_capped(redis, ip) and not await redis.sismember(_ip_key(ip), phone):
        # Misma respuesta que a un número nuevo: si no, el 429 deja averiguar
        # quién es cliente de algún negocio.
        raise HTTPException(status_code=429, detail=NEW_NUMBERS_CAPPED)
    try:
        code = await issue_code(redis, phone)
    except CodeError as e:
        raise HTTPException(status_code=429, detail=str(e)) from e
    if not await send_code(phone, code):
        raise HTTPException(status_code=503, detail="No pudimos mandarte el código. Intenta más tarde.")
    return {"message": sent}


@router.post("/verify")
@limiter.limit("10/minute")
async def verify_code(
    request: Request,
    body: dict,
    redis: AsyncRedis | None = Depends(get_redis_optional),
) -> dict:
    phone = canonical_phone(str(body.get("phone") or ""))
    if phone is None or not await check_code(_need_redis(redis), phone, str(body.get("code") or "")):
        raise HTTPException(status_code=400, detail="Código incorrecto o vencido")
    return {"token": make_account_token(phone)}


def _account_phone(authorization: str) -> str:
    phone = read_account_token(authorization.removeprefix("Bearer ").strip())
    if phone is None:
        raise HTTPException(status_code=401, detail="Vuelve a entrar con tu número")
    return phone


async def _last_message(db: AsyncSession, contact_id) -> dict | None:
    """El último mensaje con ese negocio, para la lista de chats (como en
    WhatsApp): de la plática, o la última campaña que le llegó."""
    from app.api.v1.portal import _INTERNAL_MESSAGE

    rows = (await db.execute(
        select(Message, Campaign)
        .outerjoin(Campaign, Campaign.id == Message.campaign_id)
        .where(Message.contact_id == contact_id, Message.status != "queued")
        .order_by(Message.created_at.desc(), (Message.direction == "outbound").desc())
        .limit(10)
    )).all()
    for m, campaign in rows:
        if campaign is not None:
            audio = (campaign.ab_test or {}).get("campaign_mode") in RADIO_MODES
            text = f"{'🔊' if audio else '📣'} {campaign.name or 'Promoción'}"
        elif m.content and not _INTERNAL_MESSAGE.match(m.content):
            text = " ".join(m.content.split())
        else:
            continue
        return {
            "text": text[:120],
            "at": m.created_at.isoformat() if m.created_at else None,
            "from_me": m.direction == "inbound",
        }
    return None


@router.get("/businesses")
@limiter.limit("30/minute")
async def my_businesses(
    request: Request,
    authorization: str = Header(default=""),
    db: AsyncSession = Depends(get_db),
) -> dict:
    phone = _account_phone(authorization)
    now = datetime.now(timezone.utc)
    out = []
    for contact, advertiser in await _contacts_for(db, phone):
        next_appt = (
            await db.execute(
                select(Appointment)
                .where(
                    Appointment.contact_id == contact.id,
                    Appointment.status.in_(("pending", "confirmed")),
                    Appointment.scheduled_at > now,
                )
                .order_by(Appointment.scheduled_at)
                .limit(1)
            )
        ).scalar_one_or_none()
        coupons = (
            await db.execute(
                select(Coupon.id).where(
                    Coupon.contact_id == contact.id,
                    Coupon.expires_at > now,
                    Coupon.used_count < Coupon.max_uses,
                )
            )
        ).scalars().all()
        out.append({
            "portal_path": f"/c/{make_portal_token(contact.id)}",
            "name": advertiser.business_name or "",
            "logo_url": advertiser.logo_url or "",
            "color": advertiser.widget_color or "#25D366",
            "city": advertiser.city or "",
            "loyalty": await get_card(db, advertiser, contact.id),
            "next_appointment": {
                "service": next_appt.service,
                "scheduled_at": next_appt.scheduled_at.astimezone(TZ).isoformat(),
            } if next_appt else None,
            "coupons": len(coupons),
            "agent": advertiser.bot_name or "Asistente",
            "last_message": await _last_message(db, contact.id),
        })
    # Como en WhatsApp: arriba el que tuvo actividad más reciente.
    out.sort(key=lambda b: (b["last_message"] or {}).get("at") or "", reverse=True)
    return {"phone": phone, "businesses": out}


# ─── Descubre negocios ───────────────────────────────────────────────────────
# El cliente encuentra otros negocios IaRadio y les escribe gratis, sin
# WhatsApp: al unirse queda como su cliente (con el número que ya verificó
# con el código) y se le abre el chat. Él da el paso — ningún negocio le
# escribe a quien no se unió.
DISCOVER_LIMIT = 50
# Cuentas que ya no operan: no tiene caso mandarles clientes.
INACTIVE_SUBSCRIPTIONS = ("churned", "suspended")


def _listed():
    return (
        User.directory_listed.is_(True),
        User.slug.is_not(None),
        func.coalesce(User.business_name, "") != "",
        User.subscription_status.not_in(INACTIVE_SUBSCRIPTIONS),
    )


@router.get("/discover")
@limiter.limit("30/minute")
async def discover(
    request: Request,
    q: str = "",
    authorization: str = Header(default=""),
    db: AsyncSession = Depends(get_db),
) -> dict:
    phone = _account_phone(authorization)
    mine = await _contacts_for(db, phone)
    mine_ids = {adv.id for _, adv in mine}
    # Primero los de su ciudad (la de los negocios donde ya es cliente).
    my_cities = {(adv.city or "").strip().lower() for _, adv in mine if adv.city}

    query = select(User).where(*_listed())
    if mine_ids:
        query = query.where(User.id.not_in(mine_ids))
    term = " ".join(q.split())[:60]
    if term:
        like = f"%{term}%"
        query = query.where(or_(
            User.business_name.ilike(like), User.city.ilike(like),
            User.business_category.ilike(like), User.landing_tagline.ilike(like),
        ))
    rows = (await db.execute(query.order_by(User.business_name).limit(200))).scalars().all()
    rows = sorted(rows, key=lambda u: (u.city or "").strip().lower() not in my_cities)[:DISCOVER_LIMIT]
    out = []
    for u in rows:
        cfg = loyalty_config(u)
        out.append({
            "slug": u.slug,
            "name": u.business_name,
            "logo_url": u.logo_url or "",
            "color": u.widget_color or "#25D366",
            "city": u.city or "",
            "category": u.business_category or "",
            "tagline": u.landing_tagline or "",
            "reward": cfg["reward"] if cfg else None,
        })
    return {"businesses": out}


def _clean_name(raw) -> str:
    """El nombre que escribió el cliente sale en el aviso al dueño por el número
    central: sin links ni @, solo letras, espacios y . ' -"""
    words = []
    for w in str(raw or "").split():
        low = w.lower()
        if "http" in low or "www" in low or "@" in w or "/" in w or re.search(r"\.[a-z]{2,}", low):
            continue
        w = re.sub(r"[^\w.'-]", "", w)
        if w:
            words.append(w)
    return " ".join(words)[:60]


@router.post("/connect")
@limiter.limit("10/minute")
async def connect(
    request: Request,
    body: dict,
    authorization: str = Header(default=""),
    db: AsyncSession = Depends(get_db),
    redis: AsyncRedis | None = Depends(get_redis_optional),
) -> dict:
    """Unirse a un negocio del directorio: crea (o encuentra) su contacto ahí
    y regresa el link de su portal para abrir el chat."""
    phone = _account_phone(authorization)
    slug = str(body.get("slug") or "")
    business = (await db.execute(select(User).where(User.slug == slug, *_listed()))).scalar_one_or_none()
    if business is None:
        raise HTTPException(status_code=404, detail="Negocio no encontrado")

    mine = await _contacts_for(db, phone)
    for contact, adv in mine:
        if adv.id == business.id:
            return {"portal_path": f"/c/{make_portal_token(contact.id)}"}
    blocked = (
        await db.execute(
            select(Contact.id).where(
                Contact.advertiser_id == business.id, contact_phone_canonical() == phone, Contact.status == "blocked"
            )
        )
    ).first()
    if blocked:
        raise HTTPException(status_code=403, detail="No pudimos unirte a este negocio.")
    # El nombre con el que ya lo conocen sus otros negocios; si nadie lo
    # conoce (entró sin ser cliente), el que escribió en /mi.
    typed = _clean_name(body.get("name"))
    name = next((c.name for c, _ in mine if (c.name or "").strip()), typed or "Cliente")
    contact = Contact(advertiser_id=business.id, name=name, phone=f"+{phone}", source="directory",
                      consent_status="confirmed")
    db.add(contact)
    await db.commit()
    await db.refresh(contact)
    from app.services.owner_alerts import alert_new_customer

    await alert_new_customer(redis, business, name, "el directorio de IaRadio")
    return {"portal_path": f"/c/{make_portal_token(contact.id)}"}
