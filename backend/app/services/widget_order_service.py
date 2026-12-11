"""Pedidos vía widget — reutiliza el modelo `Order` y `detect_order_intent`
(claude_service.py), pero con su propia máquina de estados, invocada solo
desde el endpoint del widget. No toca inbound_pipeline.py (el camino de
producción de WhatsApp) — ver el plan de landing page/pedidos/citas para el
razonamiento completo detrás de esta decisión.

Estados: (collecting_items →) collecting_name → collecting_address →
collecting_payment → confirming → confirmed | cancelled.

Es el respaldo cuando la IA no contesta (customer_agent cae aquí), así que no
acepta cualquier texto: el nombre tiene que parecer nombre, el pago es una de
tres opciones y antes de mandarlo enseña el resumen con "¿Lo confirmo?"
(simulación 2026-12-09: salió un pedido con nombre "mejor que sean 2 micas" y
pago "Sí").
"""
import asyncio
import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.contact import Contact
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.user import User
from app.services.catalog_service import get_active_products, match_products_in_text
from app.services.claude_service import detect_order_intent
from app.services.owner_question_service import owner_number as get_owner_number

logger = logging.getLogger(__name__)

# Un pedido a medias solo se retoma si se empezó hace poco. Sin este límite,
# un pedido abandonado hace días se "comía" el siguiente mensaje del cliente
# (ej. "me interesa la promo" se guardaba como dirección de entrega) — y con
# el portal del cliente, volver días después al chat es lo normal.
ORDER_RESUME_WINDOW = timedelta(hours=2)
JUST_SENT_WINDOW = timedelta(minutes=5)

IN_PROGRESS = ("collecting_items", "collecting_name", "collecting_address", "collecting_payment", "confirming")
# Pasos que solo existen en el chat web: WhatsApp (inbound_pipeline) no sabe
# seguirlos, así que no los toma como pedido en curso.
WEB_ONLY_STATES = ("collecting_items", "confirming")
PAYMENT_OPTIONS = ("Efectivo", "Tarjeta", "Transferencia")
_PAYMENT_KEYS = {
    "Efectivo": ("efectivo", "cash", "contado"),
    "Tarjeta": ("tarjeta", "debito", "credito"),
    "Transferencia": ("transfer", "deposito", "spei"),
}
_CANCEL = {"cancelar", "cancela", "cancelalo", "cancelala", "olvidalo"}
_VAGUE_WORDS = {
    "quiero", "quisiera", "queria", "me", "gustaria", "hacer", "un", "una", "el", "la", "lo", "pedido", "pedir",
    "ordenar", "orden", "apartar", "aparta", "apartame", "comprar", "algo", "hola", "buenas", "buenos", "dias",
    "tardes", "noches", "por", "favor", "porfa", "puedo", "se", "puede", "si", "como", "para", "de", "a", "mi",
}
_NOT_A_NAME = {
    "si", "no", "ok", "va", "sale", "dale", "claro", "gracias", "mejor", "quiero", "sean", "cambia", "cambiar",
    "mas", "menos", "otro", "otra", "cuanto", "cuesta", "precio", "que", "pedido", "efectivo", "tarjeta",
    "transferencia", "hola", "nel", "listo", "cancelar", "nada", "nose", "nombre", "prueba", "test",
}

_LAUGH = re.compile(r"(j[aeiou]){2,}j?|(h[aeiou]){2,}h?|x+d+|lol|mm+|e+h*|a+h*")

ASK_ITEMS = "¡Con gusto! 🛒 ¿Qué te gustaría pedir? Escríbelo o toca un producto 👇"
ASK_NAME_AGAIN = (
    "Solo necesito tu nombre para el pedido 🙂 ¿A qué nombre va? (por ejemplo: Ana López)\n"
    "Si quieres cambiar lo que pediste, escribe *cancelar* y empezamos de nuevo."
)
CANCELLED_REPLY = "Listo, cancelé el pedido 👍 ¿Te ayudo con algo más?"

NEEDS_CONTACT_REPLY = (
    "¡Con gusto te ayudo con tu pedido! 🛒 Para confirmártelo solo necesito tu "
    "nombre y tu WhatsApp — déjalos aquí abajo 👇"
)


async def _pending_order(db: AsyncSession, advertiser: User, contact: Contact) -> Order | None:
    result = await db.execute(
        select(Order).where(
            Order.advertiser_id == advertiser.id,
            Order.contact_id == contact.id,
            Order.state.in_(IN_PROGRESS),
            Order.created_at > datetime.now(timezone.utc) - ORDER_RESUME_WINDOW,
        ).order_by(Order.created_at.desc())
    )
    return result.scalars().first()


async def _just_sent(db: AsyncSession, advertiser: User, contact: Contact) -> Order | None:
    return (await db.execute(
        select(Order).where(
            Order.advertiser_id == advertiser.id,
            Order.contact_id == contact.id,
            Order.state == "confirmed",
            Order.confirmed_at > datetime.now(timezone.utc) - JUST_SENT_WINDOW,
        ).order_by(Order.confirmed_at.desc())
    )).scalars().first()


async def handle_widget_order(
    db: AsyncSession, advertiser: User, contact: Contact | None, message: str
) -> str | None:
    """Returns a reply to send instead of the RAG bot, or None if this message
    isn't order-related and the widget should fall through to answer_with_rag."""
    if contact:
        pending_order = await _pending_order(db, advertiser, contact)
        if pending_order:
            return await _advance(db, advertiser, contact, pending_order, message)

    if contact and _yes_no(message) is True:
        # Un "Sí" de más (doble toque) justo después de mandarlo: sin esto lo
        # contestaba el bot normal y se inventaba otro resumen (simulación 2026-12-09).
        sent = await _just_sent(db, advertiser, contact)
        if sent is not None:
            return f"¡Listo! Tu pedido #{sent.order_number:04d} ya está enviado 👍"

    if not detect_order_intent(message):
        return None

    if not contact:
        return NEEDS_CONTACT_REPLY

    return await _start(db, advertiser, contact, message)


async def answers_pending_order(
    db: AsyncSession, advertiser: User, contact: Contact | None, message: str, redis=None
) -> bool:
    """¿El mensaje contesta el paso del pedido de respaldo en curso? Entonces lo
    toma el respaldo aunque la IA ya haya vuelto: el "Sí" a su "¿Lo confirmo?"
    o el botón "Efectivo" no le dicen nada a la IA y el pedido se perdía sin
    aviso (revisor 2026-12-10)."""
    if contact is None:
        return False
    if redis is not None:
        from app.services.appointment_booking_service import BOOKING_REDIS_PREFIX

        # Cita a medias: su "Sí", su día o el botón con el nombre son de la cita,
        # no del pedido (revisor 2026-12-10: un "Sí" a otra fecha mandaba el pedido).
        if await redis.get(f"{BOOKING_REDIS_PREFIX}{advertiser.id}:{contact.id}"):
            return False
    order = await _pending_order(db, advertiser, contact)
    if order is None:
        return False
    if _is_cancel(message):
        return True
    if order.state == "confirming":
        return _yes_no(message) is not None
    if order.state == "collecting_payment":
        return _payment_choice(message) is not None
    if order.state == "collecting_name":
        return _looks_like_name(message)
    if order.state == "collecting_address":
        return len(message.strip()) >= 4 and "?" not in message and "¿" not in message \
            and _yes_no(message) is None and not detect_order_intent(message)
    # collecting_items: solo si nombra un producto del catálogo.
    return bool(match_products_in_text(await get_active_products(db, advertiser.id), message))


async def drop_web_only_orders(db: AsyncSession, advertiser_id, contact_id) -> None:
    """El cliente empezó otro pedido por WhatsApp: el pedido web que esperaba
    su "Sí" se cancela, para que un "sí" posterior en la web no mande un
    pedido que ya no quería (otro aviso que Meta cobra). Sin commit: lo hace
    quien llama."""
    await db.execute(
        update(Order)
        .where(Order.advertiser_id == advertiser_id, Order.contact_id == contact_id,
               Order.state.in_(WEB_ONLY_STATES))
        .values(state="cancelled")
        .execution_options(synchronize_session=False)
    )


async def drop_pending_orders(db: AsyncSession, advertiser: User, contact: Contact) -> None:
    """La IA tomó la plática: el pedido de respaldo a medias se cancela para que
    un "Sí" posterior (dirigido a la IA) no lo mande ni avise dos veces."""
    await db.execute(
        update(Order)
        .where(Order.advertiser_id == advertiser.id, Order.contact_id == contact.id,
               Order.state.in_(IN_PROGRESS))
        .values(state="cancelled")
        .execution_options(synchronize_session=False)
    )
    await db.commit()


async def order_quick_replies(
    db: AsyncSession, advertiser: User, contact: Contact | None
) -> tuple[list[dict], bool]:
    """Botones del paso del pedido en curso (chat web: tocar en vez de
    escribir) y si toca mostrar Sí/No para confirmarlo."""
    if contact is None:
        return [], False
    order = await _pending_order(db, advertiser, contact)
    if order is None:
        return [], False
    if order.state == "confirming":
        return [], True
    if order.state == "collecting_payment":
        return [{"label": p, "value": p} for p in PAYMENT_OPTIONS], False
    if order.state == "collecting_name":
        name = (contact.name or "").strip()
        if _looks_like_name(name):
            return [{"label": name, "value": name}], False
    if order.state == "collecting_items":
        products = await get_active_products(db, advertiser.id)
        return [{"label": p.name[:30], "value": p.name} for p in products[:4]], False
    return [], False


def _words(text: str) -> list[str]:
    return re.findall(r"[a-zñ0-9]+", _plain(text))


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFD", (text or "").lower())
    return "".join(c for c in text if unicodedata.category(c) != "Mn")


def _is_cancel(message: str) -> bool:
    words = set(_words(message))
    return bool(words & _CANCEL) and len(words) <= 4


def _is_vague(message: str) -> bool:
    """"quiero hacer un pedido": no dice qué. Hay que preguntarlo."""
    return not [w for w in _words(message) if w not in _VAGUE_WORDS]


def _looks_like_name(text: str) -> bool:
    """Un nombre de persona, no "sí", "mejor que sean 2 micas" ni una pregunta
    (simulación 2026-12-09: el respaldo guardaba cualquier mensaje como nombre)."""
    text = (text or "").strip()
    words = _words(text)
    if not words or len(words) > 5 or len(text) > 40:
        return False
    if any(ch.isdigit() for ch in text) or "?" in text or "¿" in text:
        return False
    if any(_LAUGH.fullmatch(w) for w in words):
        return False
    return not (set(words) & _NOT_A_NAME or detect_order_intent(text))


def _payment_choice(message: str) -> str | None:
    lowered = _plain(message)
    for option, keys in _PAYMENT_KEYS.items():
        if any(k in lowered for k in keys):
            return option
    return None


def _yes_no(message: str) -> bool | None:
    from app.services.customer_agent import _clean_yes_no

    answer = _clean_yes_no(message)
    if answer is None and (_words(message) or [""])[0] in ("no", "nel"):
        return False
    return answer


async def _start(db: AsyncSession, advertiser: User, contact: Contact, message: str) -> str:
    count_result = await db.execute(
        select(func.count()).select_from(Order).where(Order.advertiser_id == advertiser.id)
    )
    order_count = count_result.scalar() or 0
    vague = _is_vague(message)
    order = Order(
        advertiser_id=advertiser.id,
        contact_id=contact.id,
        items_raw=None if vague else message.strip(),
        state="collecting_items" if vague else "collecting_name",
        order_number=order_count + 1,
    )
    db.add(order)
    if vague:
        await db.commit()
        return ASK_ITEMS

    await _add_items(db, advertiser, order, message)
    await db.commit()
    return "¡Con gusto! 🛒 ¿A qué nombre va el pedido?"


async def _add_items(db: AsyncSession, advertiser: User, order: Order, message: str) -> None:
    await db.flush()
    active_products = await get_active_products(db, advertiser.id)
    matched = match_products_in_text(active_products, message)
    if matched:
        db.add_all([
            OrderItem(
                order_id=order.id,
                product_id=product.id,
                product_name_snapshot=product.name,
                quantity=qty,
            )
            for product, qty in matched
        ])


async def _advance(
    db: AsyncSession, advertiser: User, contact: Contact, order: Order, message: str
) -> str:
    message = message.strip()

    if order.state != "confirming" and _is_cancel(message):
        order.state = "cancelled"
        await db.commit()
        return CANCELLED_REPLY

    if order.state == "collecting_items":
        answer = _yes_no(message)
        if answer is False:
            order.state = "cancelled"
            await db.commit()
            return CANCELLED_REPLY
        if _is_vague(message) or answer is not None:
            return ASK_ITEMS
        order.items_raw = message
        order.state = "collecting_name"
        await _add_items(db, advertiser, order, message)
        await db.commit()
        return "¡Anotado! 🛒 ¿A qué nombre va el pedido?"

    if order.state == "collecting_name":
        if not _looks_like_name(message):
            return ASK_NAME_AGAIN
        order.customer_name = message
        order.state = "collecting_address"
        await db.commit()
        first_name = message.split()[0]
        if not advertiser.delivers_home:
            # Sin entrega a domicilio (o sin definir): no se pide dirección.
            order.state = "collecting_payment"
            await db.commit()
            return (f"Perfecto, {first_name} 👍 Tu pedido es para recoger en el local 🏪\n"
                    "¿Cómo prefieres pagar?\nResponde: *Efectivo*, *Tarjeta* o *Transferencia* 💳")
        return f"Perfecto, {first_name} 👍 ¿Cuál es tu dirección de entrega? 📍"

    if order.state == "collecting_address":
        if _yes_no(message) is not None or len(message) < 4:
            return "¿Cuál es tu dirección de entrega? 📍 Calle, número y colonia"
        order.delivery_address = message
        order.state = "collecting_payment"
        await db.commit()
        return "¡Anotado! 📝 ¿Cómo prefieres pagar?\nResponde: *Efectivo*, *Tarjeta* o *Transferencia* 💳"

    if order.state == "collecting_payment":
        choice = _payment_choice(message)
        if choice is None:
            return "¿Cómo prefieres pagar? Toca *Efectivo*, *Tarjeta* o *Transferencia* 👇"
        order.payment_method = choice
        order.state = "confirming"
        await db.commit()
        return await _summary(db, order)

    # order.state == "confirming" — the only remaining transition
    answer = _yes_no(message)
    if answer is None:
        return "¿Lo confirmo? Toca *Sí* o *No* 👇"
    if answer is False:
        # Mismo candado que el "Sí": si un "Sí" casi simultáneo ya lo mandó, no
        # dejarlo como cancelado cuando al dueño ya le llegó el aviso.
        cancelled = await db.execute(
            update(Order)
            .where(Order.id == order.id, Order.state == "confirming")
            .values(state="cancelled")
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        if cancelled.rowcount != 1:
            return "Tu pedido ya se había enviado 👍 Si quieres cambiarlo, escríbele al negocio."
        return "Va, no lo mandé 👍 Si cambias de opinión, aquí estoy."

    from app.services.order_handoff import order_total, sent_to_business_text

    # Candado: con doble toque en "Sí" llegan dos peticiones a la vez y solo la
    # que cambia la fila avisa al dueño (cada aviso es una plantilla que Meta cobra).
    # Sin sello al pedir: se gana al cobrar ("Cobré $___"), así un pedido de broma no suma.
    changed = await db.execute(
        update(Order)
        .where(Order.id == order.id, Order.state == "confirming")
        .values(state="confirmed", confirmed_at=datetime.now(timezone.utc))
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    if changed.rowcount != 1:
        await db.refresh(order)
        if order.state == "confirmed":
            return "¡Listo! Tu pedido ya está enviado 👍"
        # Lo canceló otro mensaje casi al mismo tiempo: no decir que se envió.
        return "Ese pedido ya no estaba activo, no lo mandé 🙏 Si lo quieres, dime qué te gustaría pedir."
    await db.refresh(order)

    total = await order_total(db, order)
    await _notify_owner(advertiser, contact, order, total=total)

    # IaRadio solo entrega el pedido: sin "confirmado" ni datos de pago (spec 2026-10-21).
    return sent_to_business_text(advertiser, order, total)


async def _summary(db: AsyncSession, order: Order) -> str:
    """Lo mismo que el agente: resumen y "¿Lo confirmo?" antes de mandarlo."""
    from app.services.order_handoff import order_total, pesos

    total = await order_total(db, order)
    total_line = f" · total aprox. {pesos(total)}" if total else ""
    return (
        "Te lo preparo así:\n"
        f"🛒 {order.items_raw}{total_line}\n"
        f"👤 {order.customer_name}\n"
        f"📍 {where_line(order)}\n"
        f"💳 {order.payment_method}\n"
        "¿Lo confirmo?"
    )


def where_line(order: Order, prefix: str = "") -> str:
    """La dirección del pedido, o "Para recoger en el local" si no hay."""
    address = (order.delivery_address or "").strip()
    return f"{prefix}{address}" if address else "Para recoger en el local"


async def _notify_owner(
    advertiser: User, contact: Contact, order: Order, origin: str = "desde tu página web", total: float | None = None
) -> None:
    from app.core.email import send_new_order_email
    from app.services.order_handoff import (
        customer_wa_link,
        owner_short_link,
        pesos,
        with_owner_link,
    )

    wa_link = customer_wa_link(advertiser, order, contact.phone, total)

    asyncio.create_task(
        send_new_order_email(
            to=advertiser.email,
            order_number=order.order_number,
            business_name=advertiser.business_name or "Tu negocio",
            items_raw=order.items_raw or "",
            customer_name=order.customer_name or "",
            customer_phone=contact.phone or "",
            delivery_address=where_line(order),
            payment_method=order.payment_method or "",
            wa_link=wa_link,
        )
    )

    if get_owner_number(advertiser):
        from app.services.owner_notify import notify_owner

        wa_notify = (
            f"📦 *NUEVO PEDIDO #{order.order_number:04d}* ({origin})\n"
            f"────────────────\n"
            f"🛒 {order.items_raw}{f' · total aprox. {pesos(total)}' if total else ''}\n"
            f"👤 Cliente: {order.customer_name}\n"
            f"📱 Teléfono: {contact.phone}\n"
            f"📍 {where_line(order, 'Dirección: ')}\n"
            + (f"💳 Pago: {order.payment_method}\n" if order.payment_method else "")
            + "────────────────"
        )
        link = wa_link and owner_short_link(order)
        wa_notify = with_owner_link(wa_notify, link)
        detail = " · ".join(filter(None, [
            order.items_raw, f"total aprox. {pesos(total)}" if total else "", where_line(order),
            f"Cliente: {order.customer_name}", f"Tel: {contact.phone}",
            f"Escríbele aquí: {link}" if link else "",
        ]))
        if len(detail) > 700:  # Meta también limita el cuerpo completo de la plantilla
            detail = (f"Escríbele aquí: {link} · " if link else "") + detail[:600] + "…"
        template = (settings.IARADIO_ORDER_TEMPLATE_NAME, [f"{order.order_number:04d}", detail])
        try:
            await notify_owner(advertiser, wa_notify, template=template)
        except Exception:
            logger.warning("[WIDGET-ORDER] Failed to notify owner via WhatsApp", exc_info=True)
