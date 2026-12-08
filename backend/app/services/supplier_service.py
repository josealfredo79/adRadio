"""Contacto "proveedor" (docs/specs/2026-12-08-contacto-proveedor.md).

Un contacto con contact_role ('supplier' o 'ask') es del dueño, no del bot: el bot no le
contesta ni le manda promos. Si escribe y el dueño no tiene su app conectada, se le
avisa al dueño (máximo uno por proveedor cada hora).
"""
import logging

from app.core.redis import get_redis_optional
from app.models.contact import CONTACT_ROLES, Contact
from app.models.user import User

logger = logging.getLogger(__name__)

NOTICE_EVERY_SECONDS = 3600
NOTICE = "🚚 {name} te escribió:\n«{text}»\n\nEl bot no le contesta porque lo marcaste como proveedor. Contéstale tú."


def is_held(contact: Contact | None) -> bool:
    """¿El bot debe quedarse callado con este contacto?"""
    return contact is not None and getattr(contact, "contact_role", None) in CONTACT_ROLES


async def _claim(contact: Contact) -> bool:
    """Candado de 1 h por proveedor. Sin Redis no se avisa: mejor perder un aviso que
    mandar uno por cada mensaje (cada aviso por el central puede costar)."""
    redis = await get_redis_optional()
    if redis is None:
        return False
    try:
        return bool(await redis.set(f"supplier_notice:{contact.id}", "1", nx=True, ex=NOTICE_EVERY_SECONDS))
    except Exception:
        logger.warning("[SUPPLIER] Redis falló, no se avisa", exc_info=True)
        return False


async def notify_supplier_message(advertiser: User, contact: Contact, text: str) -> str | None:
    """Casos 7 y 8: solo proveedores marcados y solo si el dueño no ve sus chats en su app."""
    if contact.contact_role != "supplier" or advertiser.meta_coexistence:
        return None
    if not await _claim(contact):
        return None
    from app.services.owner_notify import SUPPLIER_DAILY_CAP, notify_owner

    snippet = (text or "").strip() or "(mensaje sin texto)"
    if len(snippet) > 300:
        snippet = snippet[:300] + "…"
    try:
        return await notify_owner(advertiser, NOTICE.format(name=contact.name or contact.phone, text=snippet),
                                  kind="supplier_notice", cap=SUPPLIER_DAILY_CAP, cap_notice=False)
    except Exception:
        logger.warning("[SUPPLIER] no se pudo avisar al dueño", exc_info=True)
        return None
