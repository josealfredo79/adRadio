"""Permiso para promociones de IaRadio (spec docs/specs/2026-12-14-permiso-promociones.md).

Meta pide permiso explícito para promociones: escribir primero no cuenta. Aquí
se guarda el Sí/No de dueños (User) y de interesados del bot de ventas
(Contact de la cuenta de IaRadio), se lee la respuesta a los botones y se
decide si hay que preguntar (una sola vez por persona).
"""
import logging
from datetime import datetime, timezone

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.contact import Contact
from app.models.message import Message
from app.models.user import User

logger = logging.getLogger(__name__)

YES = "promo:yes"
NO = "promo:no"
STOP = "promo:stop"
# Texto del botón rápido de la plantilla de promoción (Meta lo devuelve como
# mensaje tipo "button" con ese texto si la plantilla no trae payload propio).
STOP_TEXT = "ya no quiero"

BUTTONS = [(YES, "Sí, avísame"), (NO, "No, gracias")]
QUESTION = (
    "Una pregunta rápida 🙂 ¿Te aviso por aquí de novedades y promociones de IaRadio? "
    "Máximo una por semana, y te puedes salir cuando quieras."
)
REPLY_YES = (
    "¡Listo! 🙌 Te avisaré por aquí de novedades de IaRadio. "
    "Si un día ya no quieres, toca «Ya no quiero» en cualquier promoción."
)
REPLY_NO = "Va, no te mandaré promociones 👍"
REPLY_STOP = "Listo, ya no te mandaremos promociones de IaRadio 🙏"

SOURCES = {"alta_chat", "registro", "configuracion", "copiloto", "bot_ventas", "boton_promo", "baja", "meta_bloqueo"}


def apply(obj, wants: bool, source: str) -> None:
    """Guarda el Sí/No en un User o Contact (sin commit)."""
    if source not in SOURCES:
        raise ValueError(f"origen de permiso desconocido: {source}")
    obj.promo_consent = "yes" if wants else "no"
    obj.promo_consent_at = datetime.now(timezone.utc)
    obj.promo_consent_source = source


def promo_reply_id(msg: dict) -> str | None:
    """Si el mensaje es la respuesta a un botón de permiso o al «Ya no quiero»
    de una promoción, devuelve YES/NO/STOP; si no, None."""
    msg_type = msg.get("type")
    if msg_type == "interactive":
        interactive = msg.get("interactive") or {}
        reply = interactive.get(interactive.get("type") or "", {}) or {}
        rid = str(reply.get("id", ""))
        return rid if rid in (YES, NO, STOP) else None
    if msg_type == "button":
        btn = msg.get("button") or {}
        payload = str(btn.get("payload") or "")
        if payload in (YES, NO, STOP):
            return payload
        if " ".join((btn.get("text") or payload).lower().split()) == STOP_TEXT:
            return STOP
    return None


def reply_text(reply_id: str) -> str:
    return {YES: REPLY_YES, NO: REPLY_NO}.get(reply_id, REPLY_STOP)


def should_ask(obj) -> bool:
    """Nunca respondió y nunca se le preguntó."""
    return obj.promo_consent is None and obj.promo_asked_at is None


# ── Número central (spec casos 5 a 10) ─────────────────────────────────────────

async def owners_for(db: AsyncSession, number: str) -> list[User]:
    """Cuentas de dueño con ese WhatsApp (mismo criterio que el Copiloto)."""
    from app.services.owner_question_service import _number_variants

    variants = _number_variants(number)
    return list((await db.execute(
        select(User).where(or_(User.whatsapp_number.in_(variants), User.phone.in_(variants)))
    )).scalars().all())


async def central_contacts(db: AsyncSession, account_id, number: str) -> list[Contact]:
    """Los registros del interesado (contactos de la cuenta de IaRadio) con ese
    número, el más viejo primero (puede haber duplicados con +52 y +521)."""
    from app.services.customer_account import canonical_phone, contact_phone_canonical

    phone = canonical_phone(number)
    if phone is None or account_id is None:
        return []
    return list((await db.execute(
        select(Contact)
        .where(Contact.advertiser_id == account_id, contact_phone_canonical() == phone)
        .order_by(Contact.created_at)
    )).scalars().all())


async def central_contact(db: AsyncSession, account_id, number: str) -> Contact | None:
    """El interesado (contacto de la cuenta de IaRadio) que escribe al central."""
    found = await central_contacts(db, account_id, number)
    return found[0] if found else None


async def handle_central_reply(db: AsyncSession, msg: dict, *, is_owner: bool, account_id) -> bool:
    """Si el mensaje es un botón de permiso o «Ya no quiero», lo guarda, contesta
    corto y devuelve True (no le llega al Copiloto ni al bot de ventas)."""
    from app.services.platform_whatsapp import send_platform_text

    reply_id = promo_reply_id(msg)
    if reply_id is None:
        return False
    number = f"+{msg.get('from', '')}"
    wants = reply_id == YES
    if is_owner:
        targets: list = await owners_for(db, number)
        source = "copiloto"
    else:
        contact = await central_contact(db, account_id, number) if account_id else None
        if contact is None and account_id:
            contact = Contact(advertiser_id=account_id, phone=number)
            db.add(contact)
        targets = [contact] if contact is not None else []
        source = "bot_ventas"
    if reply_id == STOP:
        source = "boton_promo"
    if not wants:
        # Un No vale para la persona, no para un registro: la misma persona puede
        # ser dueño e interesado (o estar dos veces). Si no, le seguiría llegando.
        targets = await owners_for(db, number) + await central_contacts(db, account_id, number)
    for target in targets:
        apply(target, wants, source)
    await db.commit()
    logger.info("[PROMO] ...%s respondió %s (%s)", number[-4:], reply_id, source)
    await send_platform_text(number, reply_text(reply_id))
    return True


async def _ask(db: AsyncSession, number: str, targets: list) -> None:
    from app.services.platform_whatsapp import send_platform_buttons

    _wamid, error = await send_platform_buttons(number, QUESTION, BUTTONS, fallback=False)
    if error:
        logger.warning("[PROMO] no se pudo preguntar a ...%s: %s", number[-4:], error)
        return
    now = datetime.now(timezone.utc)
    for target in targets:
        target.promo_asked_at = now
    await db.commit()


async def maybe_ask_owner(db: AsyncSession, number: str) -> None:
    """Caso 5: después de que el Copiloto contestó, pregunta una sola vez."""
    owners = await owners_for(db, number)
    if owners and all(should_ask(o) for o in owners):
        await _ask(db, number, owners)


async def maybe_ask_contact(db: AsyncSession, account_id, number: str) -> None:
    """Caso 8: después de que el bot de ventas contestó la primera duda,
    pregunta una sola vez. No a quien se dio de baja, es proveedor o personal."""
    contact = await central_contact(db, account_id, number)
    if contact is None or contact.status != "active" or contact.contact_role or not should_ask(contact):
        return
    last = (await db.execute(
        select(Message.direction)
        .where(Message.contact_id == contact.id)
        .order_by(Message.created_at.desc())
        .limit(1)
    )).scalar_one_or_none()
    if last != "outbound":
        return  # el bot no contestó (dueño atendiendo, sin respuesta): no se pregunta
    await _ask(db, number, [contact])
