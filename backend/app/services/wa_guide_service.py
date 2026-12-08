"""Conectar WhatsApp guiado (docs/specs/2026-12-08-conectar-whatsapp-guiado.md).

Meta solo deja conectar el número de la app WhatsApp Business (coexistencia)
cuando lleva ~7 días en uso, y lo desconecta si el celular no abre la app en
~14. IaRadio cuenta esos días y le avisa al dueño:
- "ready": ya puede conectar (días 7 y 14 desde que empezó con la app).
- "app_inactive": conectado en coexistencia y 10 días sin mandar nada desde su app.
- "disconnected": Meta lo quitó (PARTNER_REMOVED).
Por WhatsApp (notify_owner: su número o el central con la plantilla aviso_dueno)
y en el panel. Solo para el piloto, y nunca más de un aviso de cada tipo por
semana (candado en Redis).
"""
import logging
import unicodedata
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.user import User

logger = logging.getLogger(__name__)

READY_DAYS = 7
READY_AGAIN_DAYS = 14
READY_LAST_DAY = 20  # pasado esto ya no se insiste
INACTIVE_DAYS = 10
SEEN_EVERY = timedelta(hours=1)  # no escribir en la base con cada eco
WEEK = 7 * 24 * 3600

NOTICES = {
    "ready": (
        "🎉 ¡Ya puedes conectar tu WhatsApp a IaRadio! Ya pasó la semana que pide Meta. "
        "Entra aquí y tu asistente te guía paso a paso: {url}"
    ),
    "app_inactive": (
        "📱 Abre hoy tu WhatsApp Business (con abrirlo basta). Si pasan 14 días sin abrirlo, "
        "Meta desconecta a tu bot de tu número. {url}"
    ),
    "disconnected": (
        "⚠️ Meta desconectó tu WhatsApp de IaRadio. Tu bot sigue atendiendo en tu página y tu QR. "
        "Para volver a conectarlo entra aquí: {url}"
    ),
}


def guide_url() -> str:
    return f"{settings.FRONTEND_URL.rstrip('/')}/app/settings?guia=whatsapp#whatsapp"


def is_central_account(user: User, cfg=None) -> bool:
    """La cuenta del número central de IaRadio: conectar otro número ahí lo
    reemplazaría y tumbaría el bot de ventas, los códigos y el Copiloto."""
    central = (cfg or settings).IARADIO_WA_PHONE_NUMBER_ID
    return bool(central) and user.meta_phone_number_id == central


def pilot_enabled(user: User, cfg=None) -> bool:
    """El botón de Meta (y por lo tanto la guía y sus avisos) aplica a este
    usuario: configurado, encendido y, mientras META_EMBEDDED_SIGNUP_ADMINS_ONLY
    siga activo, solo admins y cuentas de prueba. `cfg`: la configuración a usar
    (la API pasa la suya)."""
    cfg = cfg or settings
    testers = {e.strip().lower() for e in (cfg.META_EMBEDDED_SIGNUP_TEST_EMAILS or "").split(",") if e.strip()}
    return bool(
        cfg.META_APP_ID
        and cfg.META_EMBEDDED_SIGNUP_CONFIG_ID
        and cfg.META_EMBEDDED_SIGNUP_ENABLED
        and not is_central_account(user, cfg)
        and (
            not cfg.META_EMBEDDED_SIGNUP_ADMINS_ONLY
            or user.role == "admin"
            or (user.email or "").lower() in testers
        )
    )


def _today() -> date:
    from app.services.availability_service import TZ

    return datetime.now(TZ).date()


# Estados en los que tiene sentido "ya puedes conectar" (no reconectando ni quitado por Meta).
_NOT_CONNECTED = ("not_connected", "pending_setup")
RECONNECT_GRACE = 24 * 3600  # Meta reconecta en minutos; pasado un día se da por desconectado


def panel_notice(user: User, today: date | None = None, cfg=None) -> str | None:
    """Qué tarjeta ve el dueño en su panel (o None)."""
    if not pilot_enabled(user, cfg):
        return None
    status = user.meta_connection_status
    if status == "reconnecting":
        return "reconnecting"
    if status == "disconnected":
        return "disconnected"
    today = today or _today()
    if status != "connected":
        if status in _NOT_CONNECTED and user.wa_app_since and (today - user.wa_app_since).days >= READY_DAYS:
            return "ready"
        return None
    if user.meta_coexistence:
        # Sin dato (conectado antes de esta función) no se avisa: la tarea diaria
        # empieza a contar desde hoy.
        seen = user.wa_app_owner_seen_at
        if seen and datetime.now(timezone.utc) - seen >= timedelta(days=INACTIVE_DAYS):
            return "app_inactive"
    return None


def mark_owner_seen(user: User, at: datetime) -> bool:
    """El dueño mandó algo desde su app. Regresa True si cambió (falta commit)."""
    prev = user.wa_app_owner_seen_at
    if prev is not None and at - prev < SEEN_EVERY:
        return False
    user.wa_app_owner_seen_at = at
    return True


async def _claim(kind: str, user: User, ttl: int) -> bool:
    """Candado: True la primera vez dentro de `ttl`. Sin Redis no se avisa
    (es un recordatorio, no algo urgente: mejor callar que repetir)."""
    from app.core.redis import get_redis_optional

    redis = await get_redis_optional()
    if redis is None:
        return False
    try:
        return bool(await redis.set(f"wa_guide_notice:{kind}:{user.id}", "1", ex=ttl, nx=True))
    except Exception:
        logger.warning("[WA-GUIDE] Redis falló, no se avisa", exc_info=True)
        return False


def _reconnecting_key(user: User) -> str:
    return f"wa_guide_reconnecting:{user.id}"


async def mark_reconnecting(user: User) -> None:
    """Meta avisó ACCOUNT_OFFBOARDED: se anota cuándo, para no esperar para siempre."""
    from app.core.redis import get_redis_optional

    redis = await get_redis_optional()
    if redis is None:
        return
    try:
        await redis.set(_reconnecting_key(user), datetime.now(timezone.utc).isoformat(), ex=7 * 24 * 3600)
    except Exception:
        logger.warning("[WA-GUIDE] no se pudo anotar la reconexión", exc_info=True)


async def _reconnect_timed_out(user: User) -> bool:
    """¿Lleva más de un día en "reconnecting"? Sin dato (Redis perdido o el aviso
    llegó en otro orden) se empieza a contar ahora."""
    from app.core.redis import get_redis_optional

    redis = await get_redis_optional()
    if redis is None:
        return False
    try:
        since = await redis.get(_reconnecting_key(user))
        if not since:
            await mark_reconnecting(user)
            return False
        if isinstance(since, bytes):
            since = since.decode()
        return (datetime.now(timezone.utc) - datetime.fromisoformat(since)).total_seconds() > RECONNECT_GRACE
    except Exception:
        logger.warning("[WA-GUIDE] no se pudo leer la reconexión", exc_info=True)
        return False


async def send_notice(user: User, kind: str, *, lock: str | None = None, ttl: int = WEEK) -> str | None:
    """Manda el aviso `kind` al dueño si es del piloto y no se le mandó ya.
    Devuelve por dónde salió (ver notify_owner) o None."""
    if not pilot_enabled(user):
        return None
    if not await _claim(lock or kind, user, ttl):
        return None
    from app.services.owner_notify import notify_owner

    try:
        return await notify_owner(user, NOTICES[kind].format(url=guide_url()))
    except Exception:
        logger.exception("[WA-GUIDE] no se pudo avisar %s a %s", kind, user.id)
        return None


async def send_daily_notices(db: AsyncSession, today: date | None = None) -> dict[str, int]:
    """Tarea diaria: "ya puedes conectar" (días 7 y 14) y "abre tu app" (10 días)."""
    today = today or _today()
    rows = (await db.execute(
        select(User).where(or_(
            User.wa_app_since.is_not(None),
            User.meta_connection_status == "reconnecting",
            (User.meta_connection_status == "connected") & User.meta_coexistence.is_(True),
        ))
    )).scalars().all()
    sent = {"ready": 0, "app_inactive": 0, "disconnected": 0}
    for user in rows:
        if not pilot_enabled(user):
            continue
        status = user.meta_connection_status
        if status == "reconnecting":
            if await _reconnect_timed_out(user):
                user.meta_connection_status = "disconnected"
                user.meta_coexistence = False
                await db.commit()
                logger.warning("[WA-GUIDE] advertiser=%s no se reconectó en 24 h: desconectado", user.id)
                if await send_notice(user, "disconnected"):
                    sent["disconnected"] += 1
            continue
        if status == "connected" and user.meta_coexistence and user.wa_app_owner_seen_at is None:
            # Conectado antes de esta función: el reloj de 10 días empieza hoy.
            user.wa_app_owner_seen_at = datetime.now(timezone.utc)
            await db.commit()
            continue
        if status != "connected":
            if status not in _NOT_CONNECTED or not user.wa_app_since:
                continue
            days = (today - user.wa_app_since).days
            if READY_DAYS <= days < READY_AGAIN_DAYS:
                lock = "ready:1"
            elif READY_AGAIN_DAYS <= days <= READY_LAST_DAY:
                lock = "ready:2"
            else:
                continue
            if await send_notice(user, "ready", lock=lock, ttl=30 * 24 * 3600):
                sent["ready"] += 1
        elif user.meta_coexistence and panel_notice(user, today) == "app_inactive":
            if await send_notice(user, "app_inactive"):
                sent["app_inactive"] += 1
    if any(sent.values()):
        logger.info("[WA-GUIDE] avisos del día: %s", sent)
    return sent


# ─── El Copiloto abre la guía (spec 2026-12-08, casos 14-16) ────────────────
_WA_WORDS = ("whatsapp", "whats app", "wasap", "guasap", "watsap", "whats", "wpp")
_CONNECT_WORDS = (
    "conect", "vincul", "ligar", "enlaz", "activ", "instal",
    "conteste en mi", "responda en mi", "conteste por mi", "responda por mi", "bot en mi",
)
GUIDE_PATH = "/app/settings?guia=whatsapp#whatsapp"


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFD", (text or "").lower())
    return "".join(ch for ch in text if unicodedata.category(ch) != "Mn")


def wants_guide(message: str) -> bool:
    """¿El dueño pide conectar su WhatsApp? ("¿cómo conecto mi WhatsApp?",
    "quiero que el bot conteste en mi wasap"…)."""
    t = _plain(message)
    return any(w in t for w in _WA_WORDS) and any(c in t for c in _CONNECT_WORDS)


def copilot_reply(user: User, message: str, channel: str = "panel") -> dict | None:
    """Respuesta fija del Copiloto que abre la guía de la mascota, sin pasar por la
    IA (no puede inventar pasos de Meta ni gasta). None = que conteste la IA como
    siempre (no es del piloto, ya está conectado, o pidió otra cosa)."""
    if not wants_guide(message) or not pilot_enabled(user) or user.meta_connection_status == "connected":
        return None
    if channel == "whatsapp":
        return {
            "reply": "¡Claro! Te guío paso a paso para conectar tu WhatsApp. Entra aquí y tu asistente "
                     f"te lo explica en voz alta: {guide_url()}",
            "actions": [], "pending_confirmation": None,
        }
    return {
        "reply": "¡Claro! Te abro tu asistente para conectar tu WhatsApp: te guía paso a paso, en voz alta.",
        # El panel abre GUIDE_PATH (OwnerAssistant y CopilotPage lo conocen).
        "actions": [{"tool": "open_whatsapp_guide", "summary": "Abrí la guía para conectar tu WhatsApp.", "data": {}}],
        "pending_confirmation": None,
    }
