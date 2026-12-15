"""
Bot pipeline for an inbound WhatsApp message, decoupled from the transport
that received it. The Meta webhook (meta_incoming.py) parses the Graph API
payload, resolves the advertiser, and builds an `InboundMessage` + a `send`
closure bound to meta_service. Everything from there on (STOP-words,
appointment state machine, coupon redemption, order/plan state machine, RAG
fallback, message persistence, follow-up jobs) lives here.
"""
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import get_redis_optional
from app.models.appointment import Appointment
from app.models.campaign import Campaign
from app.models.contact import Contact
from app.models.conversation import Conversation
from app.models.coupon import Coupon
from app.models.customer_story import CustomerStory
from app.models.message import Message
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.user import User
from app.services import voces_copy
from app.services.appointment_booking_service import handle_appointment_booking
from app.services.catalog_service import (
    get_active_products,
    handle_catalog_query,
    match_products_in_text,
)
from app.services.claude_service import (
    detect_order_intent,
    detect_plan_purchase_intent,
    format_time_gap_note,
    parse_owner_question,
    personalize_message,
)
from app.services.coupon_service import (
    default_expiry,
    format_coupon_in_message,
    generate_coupon_code,
    is_expired,
    is_redeem_intent,
)
from app.services.handoff_service import matches_handoff_intent
from app.services.lead_score import calculate_lead_score
from app.services.owner_question_service import escalate_to_owner
from app.services.owner_question_service import owner_number as get_owner_number
from app.services.platform_whatsapp import platform_enabled
from app.services.portal_service import (
    maybe_portal_invite,
    portal_footer,
    whatsapp_near_free_limit,
)
from app.services.rag_service import answer_with_rag
from app.services.realtime import publish_conversation_event
from app.services.template_lookup import get_template
from app.services.widget_order_service import ORDER_RESUME_WINDOW, where_line

logger = logging.getLogger(__name__)

# (external_id, error) — same shape meta_service already returns.
SendFn = Callable[[str, str], Awaitable[tuple[str | None, str | None]]]
# (to, body, botones) — mensaje con botones de respuesta (meta_service.send_whatsapp_reply_buttons).
# Acepta header_image_url= opcional (foto del producto arriba del texto).
ButtonsFn = Callable[..., Awaitable[tuple[str | None, str | None]]]


@dataclass
class InboundMessage:
    advertiser: User
    from_number: str
    body_text: str
    audio_transcription: str | None = None
    media_url: str | None = None
    external_message_id: str | None = None
    # Nombre de perfil de WhatsApp (value.contacts[].profile.name del webhook).
    profile_name: str | None = None


# Respuestas de puro "sí / ok / gracias" a una invitación opt-in: no traen
# pregunta ni intención, así que tras disparar el contenido diferido basta un
# acuse corto — mandar al bot RAG a "responder" un "sí" a secas sale confuso.
_ACK_EXACT = {
    "si", "sí", "s", "yes", "ya", "ok", "oka", "okay", "okey", "va", "vale",
    "sale", "dale", "claro", "listo", "perfecto", "bien", "gracias",
    "muchas gracias", "esta bien", "está bien", "de acuerdo", "por favor",
    "porfa", "porfis", "simon", "simón", "obvio", "yes please", "escuchar",
    "escuchalo", "escúchalo", "escucharla", "escucharlo", "quiero", "lo quiero",
    "si quiero", "sí quiero", "claro que si", "claro que sí", "va que va",
}
_ACK_FIRST = {"si", "sí", "s", "ok", "okey", "okay", "claro", "dale", "va",
              "vale", "sale", "listo", "perfecto", "gracias", "simon", "simón"}


def _is_bare_ack(text: str) -> bool:
    """True si la respuesta es un asentimiento sin pregunta ni contenido real
    ("sí", "ok gracias", "sí quiero escucharla"). Una pregunta ("¿tienen
    envío?") o cualquier frase con "?" NO cuenta — esa sí va al bot."""
    if "?" in text or "¿" in text:
        return False
    t = re.sub(r"\s+", " ", re.sub(r"[^\w\sáéíóúñ]+", " ", text.strip().lower())).strip()
    if t in _ACK_EXACT:
        return True
    words = t.split()
    return 1 <= len(words) <= 4 and words[0] in _ACK_FIRST


def _phone_candidates(from_number: str) -> list[str]:
    """MX 521/52 prefix variants — same normalization used for advertiser resolution."""
    from_clean = from_number.lstrip("+").replace(" ", "")
    candidates = [from_number]
    if from_clean.startswith("521"):
        candidates.append("+52" + from_clean[3:])
    elif from_clean.startswith("52"):
        candidates.append("+521" + from_clean[2:])
    return candidates


UNSUBSCRIBED_REPLY = (
    "Listo, no volverás a recibir mensajes nuestros. "
    "Si cambias de opinión, escríbenos cuando quieras 🙏"
)


async def unsubscribe(db, contact) -> None:
    """BAJA del cliente, por WhatsApp o por la web. Sin commit.

    Las campañas solo salen a contactos "active" y la cola que ya esperaba la
    frena _campaign_send_stop. Lo que esperaba su respuesta tampoco debe salir:
    un "gracias" después de BAJA dispararía la promo con charge=False."""
    contact.status = "unsubscribed"
    contact.engagement_score = 0
    # BAJA también quita el permiso para promociones (spec 2026-12-14, caso 10).
    from app.services.promo_consent import apply as apply_promo_consent

    apply_promo_consent(contact, False, "baja")
    await db.execute(
        update(Message)
        .where(
            Message.contact_id == contact.id,
            Message.status == "queued",
            Message.content.like("[PENDING:%"),
        )
        .values(status="failed", error_code="contact_unsubscribed")
    )


# Un "??" o "..." que llega pegado al mensaje anterior no lleva respuesta propia.
_PUNCTUATION_WINDOW_S = 90
# Comillas incluidas: en la prueba real llegó '"??"' y el bot lo contestó.
_PUNCTUATION_ONLY = re.compile(r"[\s?¿!¡.…,\"'“”‘’«»]+")


_UNANSWERED_KEY = "unanswered_followups:{}"


def _unanswered_turn(text_: str) -> dict:
    return {"role": "user", "content": text_, "unanswered": True}


async def _keep_unanswered(db: AsyncSession, conv: Conversation, text_: str) -> None:
    """Agrega a la plática el "??" que el bot dejó pasar, para que se vea en el
    Inbox. Si la plática está ocupada (el bot está armando la respuesta del
    mensaje anterior, que la tiene bloqueada), no se espera: se deja en Redis y
    esa respuesta lo recoge al guardarse (_late_followups)."""
    try:
        free = (await db.execute(
            select(Conversation.id).where(Conversation.id == conv.id).with_for_update(skip_locked=True)
        )).scalar_one_or_none()
        if free is not None:
            await db.execute(
                update(Conversation).where(Conversation.id == conv.id)
                .values(messages=Conversation.messages.op("||")(func.jsonb_build_array(
                    func.jsonb_build_object("role", "user", "content", text_, "unanswered", True)
                )))
            )
            return
        redis = await get_redis_optional()
        if redis is not None:
            key = _UNANSWERED_KEY.format(conv.id)
            await redis.rpush(key, text_)
            await redis.expire(key, 600)
    except Exception:
        logger.warning("[PIPELINE] could not keep unanswered follow-up for %s", conv.id, exc_info=True)


async def _late_followups(conv: Conversation) -> list[dict]:
    """Los "??" sin respuesta que llegaron mientras el bot armaba esta respuesta."""
    try:
        redis = await get_redis_optional()
        if redis is None:
            return []
        key = _UNANSWERED_KEY.format(conv.id)
        texts = await redis.lrange(key, 0, -1)
        if texts:
            await redis.delete(key)
        return [_unanswered_turn(t.decode() if isinstance(t, bytes) else t) for t in texts]
    except Exception:
        logger.warning("[PIPELINE] could not read unanswered follow-ups for %s", conv.id, exc_info=True)
        return []


def _just_punctuation(text_: str | None) -> bool:
    return bool(text_) and _PUNCTUATION_ONLY.fullmatch(text_) is not None


async def _said_something_just_now(contact_id: uuid.UUID) -> bool:
    """¿El cliente mandó otro mensaje hace menos de _PUNCTUATION_WINDOW_S?
    Con Redis y no con la base: el mensaje anterior no se guarda en la base
    hasta que el bot termina de contestarlo, y el "??" llega antes."""
    redis = await get_redis_optional()
    if redis is None:
        return False
    key = f"inbound_recent:{contact_id}"
    try:
        recent = await redis.get(key)
        await redis.set(key, "1", ex=_PUNCTUATION_WINDOW_S)
    except Exception:
        return False
    return recent is not None


async def _web_invite(db: AsyncSession, advertiser: User, contact: Contact, customer_text: str, reply: str) -> str:
    """La invitación a seguir en la web para el final de una respuesta del bot,
    o "" (todavía no toca, ya van 2 hoy, o el negocio no va cerca de lo gratis
    de Meta). Nunca frena la respuesta."""
    _redis = await get_redis_optional()
    try:
        if await whatsapp_near_free_limit(db, _redis, advertiser.id):
            from app.services.loyalty_service import has_unopened_gift

            gift = await has_unopened_gift(db, advertiser, contact.id)
            return await maybe_portal_invite(_redis, contact.id, customer_text, reply, gift=gift)
    except Exception:
        logger.warning("[PIPELINE] portal invite check failed", exc_info=True)
    return ""


MAX_INBOUND_CHARS = 1500


async def process_inbound_message(
    db: AsyncSession,
    msg: InboundMessage,
    send: SendFn,
    send_owner: SendFn,
    send_buttons: ButtonsFn | None = None,
) -> dict[str, str]:
    """
    Run the full bot pipeline for an already-resolved advertiser + inbound text.

    `send` sends customer-facing replies; `send_owner` sends the advertiser's
    owner-notification messages. Kept as two separate callables even though
    the Meta adapter currently binds both to the same underlying function —
    a future channel could reasonably want owner notifications routed
    differently from customer replies.
    """
    advertiser = msg.advertiser
    from_number = msg.from_number
    # "🛒 Lo quiero" llega como "want:<producto>" (product_buttons): desde aquí
    # es su título, y el producto queda aparte.
    from app.services.product_buttons import parse_tap

    body_text, tapped_product_id = parse_tap(msg.body_text)
    # WhatsApp deja hasta 4,096 letras; nadie le escribe tanto a un negocio y cada
    # letra va a la IA. La web ya corta en 500 (widget.py).
    body_text = (body_text or "")[:MAX_INBOUND_CHARS]
    audio_transcription = msg.audio_transcription
    media_url = msg.media_url
    external_message_id = msg.external_message_id
    from_candidates = _phone_candidates(from_number)

    # Idempotency — skip if this message was already processed
    if external_message_id:
        existing = await db.execute(
            select(Message).where(Message.wa_message_id == external_message_id).limit(1)
        )
        if existing.scalar_one_or_none():
            return {"message": "ok"}

    # Human handoff — once a conversation is escalated (agent clicked "Pausar
    # bot" in the inbox), the bot must not touch it at all: no STOP-word
    # auto-unsubscribe, no appointment/order state machines, no RAG reply.
    # Just log the inbound message so it shows up for the human and stop.
    existing_contact_result = await db.execute(
        select(Contact).where(
            Contact.advertiser_id == advertiser.id,
            Contact.phone.in_(from_candidates),
        )
    )
    existing_contact = existing_contact_result.scalar_one_or_none()
    if existing_contact:
        escalated_result = await db.execute(
            select(Conversation).where(
                Conversation.advertiser_id == advertiser.id,
                Conversation.contact_id == existing_contact.id,
                Conversation.status == "escalated",
            )
        )
        escalated_conv = escalated_result.scalar_one_or_none()
        # Coexistencia: el dueño le acaba de escribir desde su celular → el bot
        # no se le encima con este cliente por 30 min (coexistence_service.py).
        from app.services.coexistence_service import owner_is_attending

        owner_attending = advertiser.meta_coexistence and await owner_is_attending(
            await get_redis_optional(), advertiser.id, existing_contact.id)
        # Proveedor o "por confirmar" (spec 2026-12-08-contacto-proveedor): igual que en pausa.
        from app.services.supplier_service import is_held, notify_supplier_message

        held = is_held(existing_contact)
        if escalated_conv or owner_attending or held:
            try:
                handoff_msg = Message(
                    advertiser_id=advertiser.id,
                    contact_id=existing_contact.id,
                    direction="inbound",
                    content=body_text,
                    status="delivered",
                    wa_message_id=external_message_id or None,
                )
                db.add(handoff_msg)
                await db.flush()
            except IntegrityError:
                await db.rollback()
            else:
                # Que el dueño lo vea en la plática del Inbox (se arma con
                # Conversation.messages, no con las filas de Message).
                from app.services.web_conversation import log_turns, open_conversation

                conv_for_owner = escalated_conv or await open_conversation(db, advertiser.id, existing_contact.id)
                log_turns(conv_for_owner, {"role": "user", "content": body_text})
                await db.commit()
                await publish_conversation_event(advertiser.id, {"type": "message", "contact_id": str(existing_contact.id)})
                if held:
                    await notify_supplier_message(advertiser, existing_contact, body_text)
            return {"message": "ok"}

    # Agente del cliente en WhatsApp (spec docs/specs/2026-10-15-agente-en-whatsapp.md):
    # solo en el número propio del negocio (el central no trae send_buttons),
    # con el interruptor CUSTOMER_AGENT_WHATSAPP y sin notas de voz.
    from app.config import settings
    from app.services import customer_agent

    agent_wa = bool(
        send_buttons is not None and not audio_transcription
        and customer_agent.whatsapp_enabled(advertiser) and advertiser.customer_agent_enabled
        and settings.ANTHROPIC_API_KEY
    )
    # Un "sí" a un "¿lo confirmo?" del agente es del agente, aunque haya un
    # recordatorio de cita esperando respuesta (los manejadores de abajo).
    agent_pending = False
    if agent_wa and existing_contact:
        _agent_redis = await get_redis_optional()
        agent_pending = bool(_agent_redis and await _agent_redis.get(
            f"{customer_agent.PENDING_PREFIX}{existing_contact.id}"))

    # Capa 12 anti-baneo: opt-out por palabra clave. Un STOP ignorado (por un
    # desfase de formato de número, o por puntuación/espacios que rompen el
    # match exacto) sigue enviándole campañas a alguien que pidió baja — la
    # causa #1 de reportes de spam que hunden el quality rating de la cuenta.
    stop_words = {"baja", "stop", "no quiero", "cancelar", "salir"}
    if agent_wa:
        # Con el agente, "cancelar" casi siempre es su cita o su pedido (más abajo).
        stop_words.discard("cancelar")
    normalized_stop_body = body_text.strip().lower().rstrip(".!¡¿? ")
    if normalized_stop_body in stop_words:
        contact_result = await db.execute(
            select(Contact).where(
                Contact.advertiser_id == advertiser.id,
                Contact.phone.in_(from_candidates),
            )
        )
        contact = contact_result.scalar_one_or_none()
        if contact:
            await unsubscribe(db, contact)
            await db.commit()
            try:
                await send(from_number, UNSUBSCRIBED_REPLY)
            except Exception:
                logger.warning("[STOP] Failed to send opt-out confirmation to %s", from_number, exc_info=True)
        return {"message": "ok"}

    # Prueba vencida sin pagar (trial_lifecycle.py): el bot no usa IA ni corre
    # flujos; contesta un aviso fijo, una vez al día por cliente (cada
    # mensaje de WhatsApp le cuesta al negocio).
    from app.services.trial_lifecycle import is_paused, paused_reply

    if is_paused(advertiser):
        redis = await get_redis_optional()
        first_today = True
        if redis:
            first_today = bool(await redis.set(
                f"paused_reply:{advertiser.id}:{from_number}", "1", ex=24 * 3600, nx=True
            ))
        if first_today:
            try:
                await send(from_number, paused_reply(advertiser))
            except Exception:
                logger.warning("[PAUSED] Failed to send paused reply to %s", from_number, exc_info=True)
        return {"message": "ok"}

    # Appointment reschedule handler
    # Solo las citas de ESTE cliente: sin este filtro, el "sí" de un cliente
    # contestaba el recordatorio de otro cliente del mismo negocio.
    _own_appt = (
        or_(Appointment.contact_id == existing_contact.id, Appointment.customer_phone.in_(from_candidates))
        if existing_contact else Appointment.customer_phone.in_(from_candidates)
    )
    reschedule_result = await db.execute(
        select(Appointment).where(
            Appointment.advertiser_id == advertiser.id,
            _own_appt,
            Appointment.awaiting_reschedule == True,
            Appointment.status == "cancelled",
        ).order_by(Appointment.scheduled_at.desc())
    )
    reschedule_appt = reschedule_result.scalars().first()
    if reschedule_appt and not agent_pending:
        normalized = body_text.strip().lower()
        if normalized in ("1", "si", "sí", "s", "yes", "y", "claro", "por supuesto", "reagendar"):
            reschedule_appt.awaiting_reschedule = False
            await db.commit()
            _tpl = await get_template(db, str(advertiser.id), "Cita", "appt_reschedule_yes")
            reply = personalize_message(_tpl, {"name": "", "city": ""}, {"business_name": advertiser.business_name or "", "city": ""}) if _tpl else (
                "¡Genial! 📅\n"
                "Por favor escríbeme qué día y hora prefieres esta semana "
                "y revisaré la disponibilidad para agendarte."
            )
            await send(from_number, reply)
            return {"message": "ok"}
        elif normalized in ("2", "no", "n", "nop", "cancelar"):
            reschedule_appt.awaiting_reschedule = False
            await db.commit()
            _tpl = await get_template(db, str(advertiser.id), "Cita", "appt_reschedule_no")
            reply = personalize_message(_tpl, {"name": "", "city": ""}, {"business_name": "", "city": ""}) if _tpl else "Entendido 👍. ¡Escríbenos cuando estés listo/a!"
            await send(from_number, reply)
            return {"message": "ok"}

    # Appointment confirmation handler
    _appt_reply: str | None = None
    confirm_keywords = {"1", "si", "sí", "yes", "confirmo", "confirmar", "✅", "ok", "dale"}
    cancel_keywords = {"2", "no", "cancela", "cancelar", "cancelar cita", "no puedo", "❌"}
    normalized = body_text.lower().strip()

    if (normalized in confirm_keywords or normalized in cancel_keywords) and not agent_pending:
        appt_result = await db.execute(
            select(Appointment).where(
                Appointment.advertiser_id == advertiser.id,
                _own_appt,
                Appointment.awaiting_confirmation == True,
                Appointment.status.in_(["pending", "confirmed"]),
            ).order_by(Appointment.scheduled_at.asc())
        )
        pending_appt = appt_result.scalars().first()

        if pending_appt:
            hora = pending_appt.scheduled_at.strftime("%I:%M %p").lstrip("0")
            fecha = pending_appt.scheduled_at.strftime("%A %d de %B")
            biz_name = advertiser.business_name or "el negocio"

            if normalized in confirm_keywords:
                pending_appt.status = "confirmed"
                pending_appt.awaiting_confirmation = False
                _tpl = await get_template(db, str(advertiser.id), "Cita", "appt_confirm")
                _ac = {
                    "nombre": pending_appt.customer_name or "Cliente",
                    "primer_nombre": (pending_appt.customer_name or "Cliente").split()[0],
                    "servicio": pending_appt.service or "",
                    "fecha": fecha,
                    "hora": hora,
                    "city": "",
                }
                _appt_reply = personalize_message(_tpl, _ac, {"business_name": biz_name, "city": ""}) if _tpl else (
                    f"✅ *¡Cita confirmada!*\n\n"
                    f"📌 {pending_appt.service}\n"
                    f"🕐 {fecha} a las {hora}\n"
                    f"🏪 {biz_name}\n\n"
                    f"¡Te esperamos! Si necesitas reagendar escríbenos 😊"
                )
                _appt_reply += portal_footer(pending_appt.contact_id)
                owner_notify = (
                    f"✅ *Cita confirmada por el cliente*\n"
                    f"👤 {pending_appt.customer_name} ({from_number})\n"
                    f"📌 {pending_appt.service}\n"
                    f"🕐 {fecha} a las {hora}"
                )
            else:
                pending_appt.status = "cancelled"
                pending_appt.awaiting_confirmation = False
                pending_appt.awaiting_reschedule = True
                # Igual que al cancelar desde la web o el portal: fuera también del
                # Google Calendar del dueño (antes se quedaba ahí la cita cancelada).
                if pending_appt.google_event_id and advertiser.google_refresh_token:
                    try:
                        from app.services.calendar_service import delete_event

                        delete_event(advertiser.google_refresh_token, pending_appt.google_event_id)
                        pending_appt.google_event_id = None
                    except Exception:
                        logger.warning("[PIPELINE] Google Calendar delete failed", exc_info=True)
                _tpl = await get_template(db, str(advertiser.id), "Cita", "appt_cancel")
                _acl = {
                    "nombre": pending_appt.customer_name or "Cliente",
                    "primer_nombre": (pending_appt.customer_name or "Cliente").split()[0],
                    "servicio": pending_appt.service or "",
                    "fecha": fecha,
                    "hora": hora,
                    "city": "",
                }
                _appt_reply = personalize_message(_tpl, _acl, {"business_name": biz_name, "city": ""}) if _tpl else (
                    f"❌ Cita cancelada.\n\n"
                    f"Sin problema, {pending_appt.customer_name.split()[0]}.\n"
                    f"¿Te gustaría que te muestre los horarios disponibles para reagendar tu cita? Responde *SÍ* o *NO* 📅"
                )
                owner_notify = (
                    f"❌ *Cita CANCELADA por el cliente*\n"
                    f"👤 {pending_appt.customer_name} ({from_number})\n"
                    f"📌 {pending_appt.service}\n"
                    f"🕐 {fecha} a las {hora}"
                )

            await db.commit()
            await send(from_number, _appt_reply)

            if get_owner_number(advertiser):
                owner_wa = get_owner_number(advertiser)
                await send_owner(owner_wa, owner_notify)

            return {"message": "ok"}

    # Capa 16 anti-baneo: reanudar un envío diferido (audio/banner/texto/
    # parrilla) ofrecido vía plantilla de opt-in cuando la ventana de 24h
    # estaba cerrada (ver `_offer_or_queue` en campaign_ops.py). Una
    # plantilla enviada por el negocio NO reabre la ventana por sí sola —
    # solo lo hace una respuesta real del cliente — así que el contenido
    # real quedó guardado como [PENDING:<kind>] y se dispara aquí, en la
    # primera respuesta genuina del contacto. La plantilla de invitación
    # configurada hoy no siempre trae botones Sí/No (solo una de las
    # plantillas aprobadas los tiene), así que cualquier respuesta cuenta
    # como reapertura real de ventana — solo un "no"/"ahora no" explícito
    # cancela el envío diferido en vez de dispararlo.
    #
    # IMPORTANTE: esto NO hace `return`. Después de disparar (o descartar) el
    # contenido diferido, el mensaje sigue por el pipeline normal, que es
    # quien: persiste la respuesta del cliente (aparece en el Inbox), marca
    # `consent_status="confirmed"` — esta respuesta ES la prueba de opt-in —,
    # actualiza `conv.last_activity` para que `is_window_open` vea la ventana
    # abierta, y atiende la intención real si la trae ("quiero una cita",
    # "cuánto cuesta", etc.). El propio contenido diferido que se envía aquí
    # es el acuse; no se manda un texto "¡Aquí tienes!" extra.
    #
    # `pending_resume` queda en "resumed"/"declined" si esta respuesta
    # gatilló (o canceló) un envío diferido y NO traía intención accionable
    # — en ese caso, más abajo, se responde con un acuse corto en vez de
    # mandar al bot a "adivinar" sobre un "sí" a secas. Si la respuesta sí
    # traía intención, algún handler (cita/pedido/catálogo) la atiende antes
    # de llegar a ese punto y este flag no aplica.
    pending_resume: str | None = None
    pending_contact_result = await db.execute(
        select(Contact).where(
            Contact.advertiser_id == advertiser.id,
            Contact.phone.in_(from_candidates),
        )
    )
    pending_contact = pending_contact_result.scalar_one_or_none()
    if pending_contact and pending_contact.status == "active":
        pending_result = await db.execute(
            select(Message).where(
                Message.advertiser_id == advertiser.id,
                Message.contact_id == pending_contact.id,
                Message.status == "queued",
                Message.content.like("[PENDING:%"),
            ).order_by(Message.created_at.desc()).limit(1)
        )
        pending_msg = pending_result.scalar_one_or_none()
        if pending_msg:
            normalized_reply = body_text.strip().lower().rstrip(".!¡¿? ")
            decline_words = {"ahora no", "no", "no gracias", "despues", "después"}
            kind, _, raw_payload = pending_msg.content.removeprefix("[PENDING:").partition("] ")
            try:
                payload = json.loads(raw_payload)
            except (ValueError, TypeError):
                payload = None

            if payload is None:
                # Fila [PENDING] malformada — no bloquear el pipeline por ella.
                logger.warning(
                    "[PENDING-OPTIN] Malformed pending payload for contact %s: %r",
                    pending_contact.id, pending_msg.content,
                )
                pending_msg.status = "failed"
                pending_msg.error_code = "malformed_payload"
            elif normalized_reply in decline_words:
                pending_msg.status = "failed"
                pending_msg.error_code = "declined_by_contact"
                pending_resume = "declined"
            else:
                # La ventana ya está abierta de verdad (estamos dentro del
                # webhook de la respuesta genuina del cliente). Se despacha
                # por la MISMA task Celery que usa la ruta de ventana abierta
                # en campaign_ops: reintentos, auto-supresión de contacto en
                # errores permanentes, detección de riesgo de baneo (Capa 13)
                # y un único punto de descuento de cuota (la task). Esto NO
                # se pauta con anti_ban_delay / is_human_hour a propósito —
                # es una respuesta 1:1 dentro de ventana, no un blast: las
                # capas de pacing existen para envíos masivos iniciados por
                # el negocio, no para contestarle a un cliente.
                from app.workers.tasks import (
                    send_whatsapp_image_message,
                    send_whatsapp_message,
                    send_whatsapp_voice_note,
                )
                pending_contact.last_campaign_sent_at = datetime.now(timezone.utc)
                # charge=False: the reopen template already billed 1 message
                # to the advertiser's quota at invite time (_offer_or_queue),
                # so this deferred send must not bill a second time.
                if kind in ("audio", "voice", "parrilla"):
                    pending_msg.content = f"[AUDIO] {payload['audio_url']}"
                    await db.flush()
                    send_whatsapp_voice_note.apply_async(
                        args=[str(pending_msg.id), from_number, payload["audio_url"], payload.get("script", "")],
                        kwargs={"charge": False},
                        queue="whatsapp",
                    )
                elif kind == "banner":
                    pending_msg.content = f"[BANNER] {payload['banner_url']}"
                    await db.flush()
                    send_whatsapp_image_message.apply_async(
                        args=[str(pending_msg.id), from_number, payload["banner_url"], payload.get("caption", "")],
                        kwargs={"charge": False},
                        queue="whatsapp",
                    )
                elif kind == "text":
                    pending_msg.content = payload["body"]
                    await db.flush()
                    send_whatsapp_message.apply_async(
                        args=[str(pending_msg.id), from_number, payload["body"]],
                        kwargs={"charge": False},
                        queue="whatsapp",
                    )
                else:
                    pending_msg.status = "failed"
                    pending_msg.error_code = f"unknown_pending_kind:{kind}"
                    logger.warning("[PENDING-OPTIN] Unknown pending kind %r for contact %s", kind, pending_contact.id)

                if pending_msg.status == "queued":
                    pending_resume = "resumed"
                # pending_msg.status queda "queued": la task lo pasa a
                # sent/failed y descuenta la cuota cuando el envío ocurre.

            # Persistir el estado del [PENDING] antes de continuar: un
            # reintento del webhook (sesión nueva) no debe re-disparar el
            # envío — el query exige content LIKE "[PENDING:%", que arriba ya
            # cambió (o status != "queued" en decline / kind desconocido).
            await db.commit()

    # Coupon redemption intent. "lo quiero" escrito canjea un cupón; el botón
    # "🛒 Lo quiero" de un producto llega con su dibujito y es un pedido.
    from app.services import product_buttons as _pb

    if is_redeem_intent(body_text) and not _pb.is_button_tap(body_text, _pb.WANT):
        contact_result = await db.execute(
            select(Contact).where(
                Contact.advertiser_id == advertiser.id,
                Contact.phone == from_number,
            )
        )
        contact = contact_result.scalar_one_or_none()
        if contact:
            coupon_result = await db.execute(
                select(Coupon).where(
                    Coupon.advertiser_id == advertiser.id,
                    Coupon.contact_id == contact.id,
                    Coupon.redeemed_at.is_(None),
                ).order_by(Coupon.created_at.desc())
            )
            coupon = coupon_result.scalars().first()
            if coupon and not is_expired(coupon.expires_at):
                coupon.redeemed_at = datetime.now(timezone.utc)
                coupon.redeemed_by_phone = from_number
                coupon.used_count += 1

                if coupon.campaign_id:
                    camp_result = await db.execute(
                        select(Campaign).where(Campaign.id == coupon.campaign_id)
                    )
                    camp = camp_result.scalar_one_or_none()
                    if camp:
                        stats = dict(camp.stats or {})
                        stats["coupons_redeemed"] = stats.get("coupons_redeemed", 0) + 1
                        camp.stats = stats

                await db.commit()
                redeem_reply = (
                    f"✅ ¡Cupón *{coupon.code}* canjeado exitosamente!\n"
                    f"Muestra este mensaje al llegar.\n"
                    f"Beneficio: {coupon.description or 'Descuento especial'} 🎉"
                )
            elif coupon and is_expired(coupon.expires_at):
                redeem_reply = "⏰ Tu cupón ya expiró. ¡Pero pronto tendremos nuevas ofertas para ti!"
            else:
                redeem_reply = "No encontré un cupón activo para ti. Escríbenos si crees que es un error."

            out_msg = Message(
                advertiser_id=advertiser.id,
                contact_id=contact.id,
                direction="outbound",
                content=redeem_reply,
                status="queued",
            )
            db.add(out_msg)
            await db.commit()
            from app.workers.tasks import update_contact_engagement_score
            sid_c, err_c = await send(from_number, redeem_reply)
            if sid_c:
                out_msg.status = "sent"
                out_msg.wa_message_id = sid_c
                out_msg.sent_at = datetime.now(timezone.utc)
            else:
                out_msg.status = "failed"
                out_msg.error_code = err_c
            await db.commit()
            await publish_conversation_event(advertiser.id, {"type": "message", "contact_id": str(contact.id)})
            try:
                update_contact_engagement_score.apply_async(
                    args=[str(contact.id)],
                    queue="whatsapp",
                    countdown=30,
                )
            except Exception:
                logger.warning("[PIPELINE] Failed to queue engagement score update")
        return {"message": "ok"}

    # Get or create contact
    contact_result = await db.execute(
        select(Contact).where(
            Contact.advertiser_id == advertiser.id,
            Contact.phone.in_(from_candidates),
        )
    )
    contact = contact_result.scalar_one_or_none()
    profile_name = (msg.profile_name or "").strip()[:255] or None
    if not contact:
        contact = Contact(
            advertiser_id=advertiser.id,
            name=profile_name or from_number,
            phone=from_number,
            source="landing",
        )
        db.add(contact)
        await db.flush()
        _is_new_contact = True
    else:
        _is_new_contact = False
        # Contacto que se creó sin nombre (quedó el teléfono): ahora que
        # WhatsApp nos dice cómo se llama, se lo ponemos. Un nombre que el
        # dueño ya escribió no se toca.
        if profile_name and (not contact.name or contact.name in (contact.phone, from_number)):
            contact.name = profile_name

    # Voces del Barrio — save customer story from audio, reward the customer
    # with a VIP coupon, notify the owner, and acknowledge (instead of a RAG
    # reply — see `story_ack_reply` at the RAG gate below).
    story_ack_reply: str | None = None
    new_story_id: uuid.UUID | None = None
    if audio_transcription and media_url:
        voces_result = await db.execute(
            select(Campaign).where(
                Campaign.advertiser_id == advertiser.id,
                Campaign.type == "voces",
                Campaign.status.in_(["running", "scheduled"]),
            ).limit(1)
        )
        voces_campaign = voces_result.scalar_one_or_none()
        if voces_campaign:
            ab = voces_campaign.ab_test or {}
            biz = advertiser.business_name or "el negocio"
            fn_raw = (contact.name or "").split()[0] if contact.name else ""
            first_name = "" if (fn_raw.startswith("+") or fn_raw.isdigit()) else fn_raw

            story = CustomerStory(
                advertiser_id=advertiser.id,
                contact_id=contact.id,
                campaign_id=voces_campaign.id,
                media_url=media_url,
                transcription=audio_transcription,
                consent_text=voces_copy.consent_line(ab.get("consent_line"), biz),
                consent_at=datetime.now(timezone.utc),
            )
            db.add(story)
            await db.flush()
            new_story_id = story.id

            ack = voces_copy.story_ack(first_name, biz)

            # One VIP coupon per contact per campaign.
            if ab.get("reward_coupon"):
                existing = await db.execute(
                    select(Coupon).where(
                        Coupon.campaign_id == voces_campaign.id,
                        Coupon.contact_id == contact.id,
                    ).limit(1)
                )
                if existing.scalar_one_or_none() is None:
                    coupon = Coupon(
                        advertiser_id=advertiser.id,
                        campaign_id=voces_campaign.id,
                        contact_id=contact.id,
                        code=generate_coupon_code(),
                        description=(ab.get("reward_coupon_desc") or "").strip() or "Cupón Cliente VIP",
                        discount_type=ab.get("reward_discount_type") or "percentage",
                        discount_value=ab.get("reward_discount_value") or 0,
                        expires_at=default_expiry(hours=int(ab.get("reward_coupon_hours") or 72)),
                    )
                    db.add(coupon)
                    await db.flush()
                    story.coupon_id = coupon.id
                    ack = format_coupon_in_message(ack, coupon.code, coupon.expires_at, coupon.description or "")

            story_ack_reply = ack

            owner_wa = get_owner_number(advertiser)
            if owner_wa:
                try:
                    await send_owner(owner_wa, voces_copy.owner_new_story(first_name, biz))
                except Exception:
                    logger.warning("[VOCES] Failed to notify owner of new story", exc_info=True)

    # Save inbound message (unique constraint on wa_message_id for idempotency)
    try:
        msg_row = Message(
            advertiser_id=advertiser.id,
            contact_id=contact.id,
            direction="inbound",
            content=body_text,
            status="delivered",
            wa_message_id=external_message_id or None,
        )
        db.add(msg_row)
        await db.flush()
    except IntegrityError:
        await db.rollback()
        logger.info("[PIPELINE] Duplicate webhook ignored (external_message_id=%s)", external_message_id)
        return {"message": "ok"}

    recent_inbound = await _said_something_just_now(contact.id)

    # Get or create conversation
    conv_result = await db.execute(
        select(Conversation).where(
            Conversation.advertiser_id == advertiser.id,
            Conversation.contact_id == contact.id,
            Conversation.status == "active",
        )
    )
    conv = conv_result.scalar_one_or_none()
    # Captured before conv.last_activity gets overwritten to "now" below —
    # this is the real previous-message timestamp used for the time-gap note.
    # Also sidesteps a real MissingGreenlet crash found in production
    # 2026-08-13: reading an ORM attribute later in this function (after other
    # commits may have expired it) requires an async reload that a bare
    # attribute access can't do — a plain Python value captured here has no
    # such problem.
    previous_last_activity = conv.last_activity if conv else None
    if not conv:
        conv = Conversation(
            advertiser_id=advertiser.id,
            contact_id=contact.id,
            messages=[],
            lead_score="cold",
        )
        db.add(conv)
        await db.flush()
    elif _just_punctuation(body_text) and recent_inbound:
        # "Dónde están" + "??" al mismo tiempo: el bot contestaba los dos, y el
        # segundo era un "¿Hay algo específico…?" de más (prueba CityCell
        # 2026-11-04). El mensaje queda guardado; la respuesta ya va en camino.
        # En el Inbox sí se ve (marcado "sin respuesta del bot"): se agrega a la
        # plática sin esperar ni pisar la respuesta que se está armando.
        await _keep_unanswered(db, conv, body_text)
        await db.commit()
        logger.info("[PIPELINE] punctuation-only follow-up from ...%s not answered", from_number[-4:])
        await publish_conversation_event(advertiser.id, {"type": "message", "contact_id": str(contact.id)})
        return {"message": "ok"}
    else:
        msg_count = len(conv.messages) if conv.messages else 0
        new_score = calculate_lead_score(body_text, msg_count)
        if new_score:
            conv.lead_score = new_score
    conv.last_activity = func.now()

    # Reset anti-suppression when contact replies
    contact.last_interaction = func.now()
    contact.failed_send_count = 0
    contact.suppressed_until = None
    # A real reply from this number is the strongest consent signal there is —
    # unblocks future cold-window template sends regardless of import origin.
    contact.consent_status = "confirmed"

    contact_name = (contact.name or "Cliente").split()[0]

    # Escalado a humano pedido por el cliente — mismo patrón de "silencio
    # total" que ya usa el botón manual "Pausar bot" (ver el gate de handoff
    # al inicio de esta función), pero disparado por el propio cliente. El
    # bot en AdRadio solo genera texto libre (nunca decide "escalar" como
    # acción estructurada), así que este regex de respaldo es hoy la única
    # vía — ver handoff_service.py para el porqué del patrón.
    if matches_handoff_intent(body_text):
        conv.status = "escalated"
        farewell = "Claro, en un momento te atiende alguien del equipo 🙌"
        out_msg = Message(
            advertiser_id=advertiser.id,
            contact_id=contact.id,
            direction="outbound",
            content=farewell,
            status="queued",
        )
        db.add(out_msg)
        await db.commit()
        await publish_conversation_event(advertiser.id, {"type": "message", "contact_id": str(contact.id)})

        sid_h, err_h = await send(from_number, farewell)
        if sid_h:
            out_msg.status = "sent"
            out_msg.wa_message_id = sid_h
            out_msg.sent_at = datetime.now(timezone.utc)
        else:
            out_msg.status = "failed"
            out_msg.error_code = err_h
        await db.commit()
        await publish_conversation_event(advertiser.id, {"type": "message", "contact_id": str(contact.id)})

        if get_owner_number(advertiser):
            owner_wa = get_owner_number(advertiser)
            try:
                await send_owner(owner_wa, f"🙋 {contact_name} pidió hablar con una persona — revisa el Inbox.")
            except Exception:
                logger.warning("[HANDOFF] Failed to notify owner of client-requested handoff", exc_info=True)
        return {"message": "ok"}

    if agent_wa:
        if normalized_stop_body == "cancelar" and not await customer_agent.has_something_to_cancel(
                db, advertiser, contact):
            agent_text, agent_confirm = customer_agent.NOTHING_TO_CANCEL_REPLY, False
        else:
            agent_reply = await customer_agent.handle(
                db, await get_redis_optional(), advertiser, contact, body_text, list(conv.messages or []),
                channel="whatsapp",
            )
            agent_text = agent_reply.text if agent_reply else None
            agent_confirm = bool(agent_reply and agent_reply.confirm)
        if agent_text is not None:
            if not agent_confirm:
                agent_text += await _web_invite(db, advertiser, contact, body_text, agent_text)
            conv.messages = (conv.messages + [
                {"role": "user", "content": body_text},
                {"role": "assistant", "content": agent_text},
            ])[-40:]
            conv.last_activity = func.now()
            out_msg = Message(advertiser_id=advertiser.id, contact_id=contact.id, direction="outbound",
                              content=agent_text, status="queued")
            db.add(out_msg)
            await db.commit()
            await publish_conversation_event(advertiser.id, {"type": "message", "contact_id": str(contact.id)})
            if agent_confirm:
                sid_g, err_g = await send_buttons(from_number, agent_text, customer_agent.CONFIRM_BUTTONS)
            else:
                sid_g, err_g = await send(from_number, agent_text)
            if sid_g:
                out_msg.status = "sent"
                out_msg.wa_message_id = sid_g
                out_msg.sent_at = datetime.now(timezone.utc)
            else:
                out_msg.status = "failed"
                out_msg.error_code = err_g
            await db.commit()
            await publish_conversation_event(advertiser.id, {"type": "message", "contact_id": str(contact.id)})
            return {"message": "ok"}

    # Catalog query (channel-agnostic, shared with the widget) — checked
    # first: narrowest, read-only, never creates a row, so it can't collide
    # with the appointment/order state machines below.
    catalog_reply = await handle_catalog_query(db, advertiser, body_text, channel="whatsapp")
    if catalog_reply is not None:
        # El catálogo es justo cuando más conviene seguir en la web (fotos y
        # precios), y por este camino la invitación no salía nunca.
        catalog_reply += await _web_invite(db, advertiser, contact, body_text, catalog_reply)
        updated_msgs = conv.messages + [
            {"role": "user", "content": body_text},
            {"role": "assistant", "content": catalog_reply},
        ]
        conv.messages = updated_msgs[-40:]
        conv.last_activity = func.now()

        out_msg = Message(
            advertiser_id=advertiser.id,
            contact_id=contact.id,
            direction="outbound",
            content=catalog_reply,
            status="queued",
        )
        db.add(out_msg)
        await db.commit()
        await publish_conversation_event(advertiser.id, {"type": "message", "contact_id": str(contact.id)})

        sid_c, err_c = await send(from_number, catalog_reply)
        if sid_c:
            out_msg.status = "sent"
            out_msg.wa_message_id = sid_c
            out_msg.sent_at = datetime.now(timezone.utc)
        else:
            out_msg.status = "failed"
            out_msg.error_code = err_c
        await db.commit()
        await publish_conversation_event(advertiser.id, {"type": "message", "contact_id": str(contact.id)})
        return {"message": "ok"}

    # Appointment self-service booking (channel-agnostic, shared with the
    # widget) — checked before the order state machine so "quiero pedir una
    # cita" resolves to booking, not to detect_order_intent's bare "pedir".

    _appt_redis = await get_redis_optional()
    appointment_reply = await handle_appointment_booking(db, advertiser, contact, body_text, _appt_redis, channel="whatsapp")
    if appointment_reply is not None:
        updated_msgs = conv.messages + [
            {"role": "user", "content": body_text},
            {"role": "assistant", "content": appointment_reply},
        ]
        conv.messages = updated_msgs[-40:]
        conv.last_activity = func.now()

        out_msg = Message(
            advertiser_id=advertiser.id,
            contact_id=contact.id,
            direction="outbound",
            content=appointment_reply,
            status="queued",
        )
        db.add(out_msg)
        await db.commit()
        await publish_conversation_event(advertiser.id, {"type": "message", "contact_id": str(contact.id)})

        from app.workers.tasks import update_contact_engagement_score

        sid_a, err_a = await send(from_number, appointment_reply)
        if sid_a:
            out_msg.status = "sent"
            out_msg.wa_message_id = sid_a
            out_msg.sent_at = datetime.now(timezone.utc)
        else:
            out_msg.status = "failed"
            out_msg.error_code = err_a
        await db.commit()
        await publish_conversation_event(advertiser.id, {"type": "message", "contact_id": str(contact.id)})
        try:
            update_contact_engagement_score.apply_async(
                args=[str(contact.id)],
                queue="whatsapp",
                countdown=10,
            )
        except Exception:
            logger.warning("[PIPELINE] Failed to queue engagement score update")
        return {"message": "ok"}

    # Order state machine
    from app.services.widget_order_service import WEB_ONLY_STATES, drop_web_only_orders

    # Un pedido web en "¿Lo confirmo?" no es de aquí: sin esto WhatsApp se quedaba
    # sin contestar el "Sí" y 2 h sin reconocer un pedido nuevo (revisor 2026-12-10).
    pending_order_result = await db.execute(
        select(Order).where(
            Order.advertiser_id == advertiser.id,
            Order.contact_id == contact.id,
            Order.state.not_in(["confirmed", "cancelled", *WEB_ONLY_STATES]),
            Order.created_at > datetime.now(timezone.utc) - ORDER_RESUME_WINDOW,
        ).order_by(Order.created_at.desc())
    )
    pending_order = pending_order_result.scalars().first()

    order_reply: str | None = None
    order_buttons: list[str] = []  # botones del paso del pedido (solo número propio)

    # Botones de producto (product_buttons.py): "Lo quiero" arranca el pedido
    # con el producto que se le mostró; "Otra pregunta" solo lo invita a
    # preguntar. Antes que el pedido a medias: "🛒 Lo quiero" no es un nombre.
    from app.services import product_buttons as pb

    tapped_product = None
    if pb.is_button_tap(body_text, pb.OTHER):
        order_reply = pb.OTHER_REPLY
    elif pb.is_button_tap(body_text, pb.WANT):
        tapped_product = (await pb.product_by_id(db, advertiser.id, tapped_product_id) if tapped_product_id
                          else await pb.offered_product(db, advertiser.id, conv.messages or []))
        if tapped_product is not None and not tapped_product.active:
            order_reply, tapped_product = pb.GONE_REPLY, None

    if order_reply is not None:
        pass
    elif tapped_product is not None:
        # Solo un pedido de productos a medias; nunca la compra de un plan.
        if pending_order and pending_order.state in pb.ORDER_IN_PROGRESS:
            pending_order.state = "cancelled"
        await drop_web_only_orders(db, advertiser.id, contact.id)
        order_count = (await db.execute(
            select(func.count()).select_from(Order).where(Order.advertiser_id == advertiser.id)
        )).scalar() or 0
        pending_order = Order(
            advertiser_id=advertiser.id, contact_id=contact.id, items_raw=tapped_product.name,
            state="collecting_name", order_number=order_count + 1,
        )
        db.add(pending_order)
        await db.flush()
        db.add(OrderItem(order_id=pending_order.id, product_id=tapped_product.id,
                         product_name_snapshot=tapped_product.name, quantity=1))
        await db.flush()
        from app.services.order_handoff import pesos

        _price = f" — {pesos(float(tapped_product.price))}" if tapped_product.price is not None else ""
        order_reply = f"¡Va! 🛒 *{tapped_product.name}*{_price}\n¿A nombre de quién va el pedido?"
        order_buttons = pb.name_buttons(contact)
        if order_buttons:
            order_reply += " Toca tu nombre o escríbelo 👇"
    elif pending_order:
        if pending_order.state == "pending_confirmation":
            normalized_msg = pb.plain(body_text).lower().strip()
            affirm_words = {"sí", "si", "s", "yes", "y", "ok", "dale", "claro", "adelante", "por supuesto"}
            is_affirmative = (
                normalized_msg in affirm_words
                or any(normalized_msg.startswith(f"{w} ") for w in ["sí", "si", "yes", "ok", "dale"])
            )
            if is_affirmative:
                pending_order.state = "collecting_name"
                order_buttons = pb.name_buttons(contact)
                _tpl = await get_template(db, str(advertiser.id), "Pedido", "order_name")
                contact_data = {"name": contact.name or "amigo", "city": ""}
                adv_data = {"business_name": advertiser.business_name or "nuestro negocio", "city": ""}
                order_reply = personalize_message(_tpl, contact_data, adv_data) if _tpl else (
                    "¡Excelente! 🎉\n"
                    "Para completarlo, ¿a qué nombre va el pedido?"
                )
            else:
                pending_order.state = "cancelled"
                await db.flush()

        elif pending_order.state == "collecting_name" and not advertiser.delivers_home:
            # Sin entrega a domicilio (o sin definir): no se pide dirección.
            pending_order.customer_name = pb.chosen_name(body_text, contact)
            pending_order.state = "collecting_payment"
            order_buttons = pb.PAYMENT_BUTTONS
            _first = (pending_order.customer_name.split() or ["👋"])[0]
            order_reply = (
                f"Perfecto, {_first} 👍 Tu pedido es para recoger en el local 🏪\n"
                "¿Cómo prefieres pagar?\nResponde: *Efectivo*, *Tarjeta* o *Transferencia* 💳"
            )
        elif pending_order.state == "collecting_name":
            # Con domicilio: primero si se lo llevan o pasa por él (botones);
            # si escribe su dirección de una vez, también sirve.
            pending_order.customer_name = pb.chosen_name(body_text, contact)
            pending_order.state = "collecting_address"
            order_buttons = pb.DELIVERY_BUTTONS
            _first = (pending_order.customer_name.split() or ["👋"])[0]
            order_reply = (
                f"Perfecto, {_first} 👍 ¿Te lo llevamos o pasas por él?\n"
                "Responde *A domicilio* o *Recojo en tienda*, o escribe tu dirección 📍"
            )
        elif pending_order.state == "collecting_address" and pb.delivery_choice(body_text) == "home":
            _tpl = await get_template(db, str(advertiser.id), "Pedido", "order_address")
            _first = ((pending_order.customer_name or "").split() or [""])[0]
            order_reply = personalize_message(_tpl, {"name": _first, "city": ""}, {"business_name": "", "city": ""}) if _tpl else (
                "¡Va! ¿Cuál es tu dirección de entrega? 📍"
            )
        elif pending_order.state == "collecting_address" and pb.delivery_choice(body_text) == "pickup":
            pending_order.delivery_address = None
            pending_order.state = "collecting_payment"
            order_buttons = pb.PAYMENT_BUTTONS
            order_reply = (
                "Va, para recoger en el local 🏪\n"
                "¿Cómo prefieres pagar?\nResponde: *Efectivo*, *Tarjeta* o *Transferencia* 💳"
            )
        elif pending_order.state == "collecting_address":
            pending_order.delivery_address = body_text.strip()
            pending_order.state = "collecting_payment"
            order_buttons = pb.PAYMENT_BUTTONS
            _tpl = await get_template(db, str(advertiser.id), "Pedido", "order_payment")
            order_reply = personalize_message(_tpl, {"name": "", "city": ""}, {"business_name": "", "city": ""}) if _tpl else (
                "¡Anotado! 📝 ¿Cómo prefieres pagar?\n"
                "Responde: *Efectivo*, *Tarjeta* o *Transferencia* 💳"
            )
        elif pending_order.state == "collecting_payment":
            pending_order.payment_method = pb.plain(body_text) or body_text.strip()
            pending_order.state = "confirmed"
            pending_order.confirmed_at = datetime.now(timezone.utc)
            await db.flush()
            # Sin sello al pedir: se gana al cobrar ("Cobré $___"), así un pedido de broma no suma.
            from app.services.order_handoff import (
                OLD_SEED_CONFIRMED,
                OLD_SEED_OWNER_NOTIFY,
                customer_wa_link,
                fill_order_template,
                order_total,
                owner_short_link,
                pesos,
                sent_to_business_text,
                with_owner_link,
            )

            _total = await order_total(db, pending_order)
            _wa_link = customer_wa_link(advertiser, pending_order, from_number, _total)
            _values = {
                "nombre": pending_order.customer_name or "Cliente",
                "order_number": f"{pending_order.order_number:04d}",
                "items": pending_order.items_raw or "",
                "telefono": from_number,
                "direccion": where_line(pending_order),
                "pago": pending_order.payment_method or "",
                "negocio": advertiser.business_name or "",
                "primer_nombre": (pending_order.customer_name or "Cliente").split()[0],
                "ciudad": advertiser.city or "",
                "total": pesos(_total) if _total else "",
            }
            # IaRadio solo entrega el pedido: sin "confirmado" ni datos de pago
            # (spec 2026-10-21). La plantilla de ejemplo sin cambios usa el texto nuevo.
            _tpl = await get_template(db, str(advertiser.id), "Pedido", "order_confirmed")
            order_reply = (fill_order_template(_tpl, _values) if _tpl and _tpl.strip() != OLD_SEED_CONFIRMED
                           else sent_to_business_text(advertiser, pending_order, _total))
            order_reply += portal_footer(pending_order.contact_id)

            _tpl_owner = await get_template(db, str(advertiser.id), "Pedido", "order_owner_notify")
            wa_notify = (fill_order_template(_tpl_owner, _values)
                         if _tpl_owner and _tpl_owner.strip() != OLD_SEED_OWNER_NOTIFY else (
                f"📦 *NUEVO PEDIDO #{pending_order.order_number:04d}*\n"
                f"────────────────\n"
                f"🛒 {pending_order.items_raw}{f' · total aprox. {pesos(_total)}' if _total else ''}\n"
                f"👤 Cliente: {pending_order.customer_name}\n"
                f"📱 WhatsApp: {from_number}\n"
                f"📍 {where_line(pending_order, 'Dirección: ')}\n"
                f"💳 Pago: {pending_order.payment_method}\n"
                f"────────────────"
            ))
            wa_notify = with_owner_link(wa_notify, _wa_link and owner_short_link(pending_order))
            if advertiser.phone or advertiser.whatsapp_number:
                owner_number = get_owner_number(advertiser)
                await send_owner(owner_number, wa_notify)

            import asyncio

            from app.core.email import send_new_order_email
            asyncio.create_task(
                send_new_order_email(
                    to=advertiser.email,
                    order_number=pending_order.order_number,
                    business_name=advertiser.business_name or "Tu negocio",
                    items_raw=pending_order.items_raw or "",
                    customer_name=pending_order.customer_name or "",
                    customer_phone=from_number,
                    delivery_address=where_line(pending_order),
                    payment_method=pending_order.payment_method or "",
                    wa_link=_wa_link,
                )
            )

        elif pending_order.state.startswith("plan_"):
            if pending_order.state == "plan_pending_confirmation":
                normalized_msg = body_text.lower().strip()
                affirm_words = {"sí", "si", "s", "yes", "y", "ok", "dale", "claro", "adelante", "por supuesto"}
                is_affirmative = (
                    normalized_msg in affirm_words
                    or any(normalized_msg.startswith(f"{w} ") for w in ["sí", "si", "yes", "ok", "dale"])
                )
                if is_affirmative:
                    pending_order.state = "plan_collecting_name"
                    _tpl = await get_template(db, str(advertiser.id), "Plan", "plan_name")
                    order_reply = personalize_message(_tpl, {"name": "", "city": ""}, {"business_name": "", "city": ""}) if _tpl else (
                        "¡Excelente! 🎉 ¿A qué nombre te registramos?"
                    )
                else:
                    pending_order.state = "cancelled"
                    await db.flush()

            elif pending_order.state == "plan_collecting_name":
                pending_order.customer_name = body_text.strip()
                pending_order.state = "plan_collecting_datetime"
                first_name = pending_order.customer_name.split()[0]
                _tpl = await get_template(db, str(advertiser.id), "Plan", "plan_datetime")
                _pd = {"nombre": first_name, "primer_nombre": first_name, "city": ""}
                order_reply = personalize_message(_tpl, _pd, {"business_name": "", "city": ""}) if _tpl else (
                    f"Perfecto, {first_name} 👍\n"
                    "¿Qué día y hora prefieres para tu cita de activación?\n"
                    "Por ejemplo: *Mañana a las 10 am* o *Viernes a las 4 pm* 📅"
                )

            elif pending_order.state == "plan_collecting_datetime":
                pending_order.notes = body_text.strip()
                pending_order.state = "plan_confirmed"
                pending_order.confirmed_at = datetime.now(timezone.utc)
                await db.flush()

                plan_name = pending_order.items_raw or "Plan"
                first_name = pending_order.customer_name.split()[0] if pending_order.customer_name else "Cliente"

                _tpl = await get_template(db, str(advertiser.id), "Plan", "plan_confirmed")
                _pc = {"nombre": pending_order.customer_name or "Cliente", "primer_nombre": first_name, "plan": plan_name.replace("Plan ", ""), "fecha": pending_order.notes or "", "city": ""}
                order_reply = personalize_message(_tpl, _pc, {"business_name": "", "city": ""}) if _tpl else (
                    f"✅ *{plan_name} registrado*\n\n"
                    f"👤 {pending_order.customer_name}\n"
                    f"📅 Preferencia: {pending_order.notes}\n\n"
                    "Te contactaremos pronto para confirmar los detalles y activar tu plan. ¡Gracias! 🚀"
                )

                wa_notify = (
                    f"🆕 *NUEVA VENTA DE PLAN*\n"
                    f"────────────────\n"
                    f"📋 {plan_name}\n"
                    f"👤 Cliente: {pending_order.customer_name}\n"
                    f"📱 WhatsApp: {from_number}\n"
                    f"📅 Cita preferida: {pending_order.notes}\n"
                    f"────────────────\n"
                    f"Contacta al cliente para activar su plan."
                )
                if advertiser.phone or advertiser.whatsapp_number:
                    owner_number = get_owner_number(advertiser)
                    await send_owner(owner_number, wa_notify)

    elif not pending_order:
        detected_plan = detect_plan_purchase_intent(body_text)
        if detected_plan:
            count_result = await db.execute(
                select(func.count()).select_from(Order).where(
                    Order.advertiser_id == advertiser.id
                )
            )
            order_count = count_result.scalar() or 0

            new_order = Order(
                advertiser_id=advertiser.id,
                contact_id=contact.id,
                items_raw=f"Plan {detected_plan.capitalize()}",
                state="plan_pending_confirmation",
                order_number=order_count + 1,
            )
            db.add(new_order)
            await db.flush()
            pending_order = new_order

            req_notify = (
                f"🎯 *NUEVA SOLICITUD DE PLAN*\n"
                f"────────────────\n"
                f"📋 Plan: {detected_plan.capitalize()}\n"
                f"👤 Cliente: {contact_name}\n"
                f"📱 WhatsApp: {from_number}\n"
                f"────────────────\n"
                f"Abre el inbox para dar seguimiento."
            )
            if advertiser.phone or advertiser.whatsapp_number:
                owner_number = get_owner_number(advertiser)
                try:
                    await send_owner(owner_number, req_notify)
                except Exception:
                    logger.warning("[PLAN] Failed to send plan request notification", exc_info=True)

            _tpl = await get_template(db, str(advertiser.id), "Plan", "plan_confirm")
            _pi = {"nombre": contact_name, "plan": detected_plan.capitalize(), "city": ""}
            order_reply = personalize_message(_tpl, _pi, {"business_name": "", "city": ""}) if _tpl else (
                f"¡Excelente elección! 💪\n"
                f"¿Confirmas que quieres el *Plan {detected_plan.capitalize()}*?\n"
                "Responde *Sí* o *No* 😊"
            )
        else:
            is_order = detect_order_intent(body_text)
            if is_order:
                count_result = await db.execute(
                    select(func.count()).select_from(Order).where(
                        Order.advertiser_id == advertiser.id
                    )
                )
                order_count = count_result.scalar() or 0
                await drop_web_only_orders(db, advertiser.id, contact.id)

                new_order = Order(
                    advertiser_id=advertiser.id,
                    contact_id=contact.id,
                    items_raw=body_text,
                    state="pending_confirmation",
                    order_number=order_count + 1,
                )
                db.add(new_order)
                await db.flush()

                active_products = await get_active_products(db, advertiser.id)
                matched = match_products_in_text(active_products, body_text)
                if matched:
                    db.add_all([
                        OrderItem(
                            order_id=new_order.id,
                            product_id=product.id,
                            product_name_snapshot=product.name,
                            quantity=qty,
                        )
                        for product, qty in matched
                    ])
                    await db.flush()

                pending_order = new_order
                order_buttons = pb.CONFIRM_BUTTONS

                _tpl = await get_template(db, str(advertiser.id), "Pedido", "order_confirm")
                order_reply = personalize_message(_tpl, {"name": "", "city": ""}, {"business_name": "", "city": ""}) if _tpl else (
                    "¡Gracias por tu interés! 🛒\n"
                    "¿Te gustaría hacer un pedido? Responde *Sí* o *No* 😊"
                )

    if order_reply is not None:
        updated_msgs = conv.messages + [
            {"role": "user", "content": body_text},
            {"role": "assistant", "content": order_reply},
        ]
        conv.messages = updated_msgs[-40:]
        conv.last_activity = func.now()

        out_msg = Message(
            advertiser_id=advertiser.id,
            contact_id=contact.id,
            direction="outbound",
            content=order_reply,
            status="queued",
        )
        db.add(out_msg)
        await db.commit()
        await publish_conversation_event(advertiser.id, {"type": "message", "contact_id": str(contact.id)})

        from app.workers.tasks import update_contact_engagement_score

        if order_buttons and send_buttons is not None:
            sid_o, err_o = await send_buttons(from_number, order_reply, order_buttons)
        else:
            sid_o, err_o = await send(from_number, order_reply)
        if sid_o:
            out_msg.status = "sent"
            out_msg.wa_message_id = sid_o
            out_msg.sent_at = datetime.now(timezone.utc)
        else:
            out_msg.status = "failed"
            out_msg.error_code = err_o
        await db.commit()
        await publish_conversation_event(advertiser.id, {"type": "message", "contact_id": str(contact.id)})
        try:
            update_contact_engagement_score.apply_async(
                args=[str(contact.id)],
                queue="whatsapp",
                countdown=10,
            )
        except Exception:
            logger.warning("[PIPELINE] Failed to queue engagement score update")
        return {"message": "ok"}

    # Build conversation history
    history = conv.messages[-40:] if conv.messages else []
    time_gap_note = format_time_gap_note(previous_last_activity)

    reply: str | None = None
    if story_ack_reply:
        # El cliente mandó una historia para "Voces del Barrio" — el acuse ES
        # la respuesta; no tiene sentido pasarlo por el bot RAG.
        reply = story_ack_reply
    elif pending_resume == "declined":
        reply = "Entendido 👍 Si cambias de opinión, aquí estamos."
    elif pending_resume == "resumed" and _is_bare_ack(body_text):
        # El contenido diferido ya va en camino y la respuesta fue un puro
        # "sí/ok/gracias" — un acuse corto, no un turno de RAG que sale
        # confuso adivinando sobre un "sí" a secas. Si la respuesta trae una
        # pregunta o intención real, no entra aquí: la atiende un handler de
        # arriba, o cae al bot normal abajo.
        reply = "¡Perfecto! 🙌"

    asked_owner = False
    if reply is None:
        # "Déjame preguntarle al dueño": solo con el número central de IaRadio
        # configurado y un número del dueño a dónde escribirle.
        can_ask_owner = platform_enabled() and bool(get_owner_number(advertiser))
        rag_query = body_text
        if audio_transcription:
            rag_query = f"[El cliente envió un mensaje de voz. Transcripción: {audio_transcription}]"

        try:
            reply = await answer_with_rag(
                advertiser_id=str(advertiser.id),
                query=rag_query,
                conversation_history=history,
                db=db,
                business_name=advertiser.business_name or "el negocio",
                bot_name=advertiser.bot_name or "Asistente",
                bot_personality=advertiser.bot_personality or "amigable y profesional",
                time_gap_note=time_gap_note,
                ask_owner=can_ask_owner,
                conversation_key=str(contact.id),
                redis=await get_redis_optional(),
                contact_id=contact.id,
            )
            owner_question = parse_owner_question(reply, fallback_question=body_text) if can_ask_owner else None
            if owner_question:
                asked_owner = True
                reply = await escalate_to_owner(
                    db,
                    advertiser=advertiser,
                    contact_id=contact.id,
                    customer_phone=from_number,
                    customer_name=contact.name or from_number,
                    question=owner_question,
                )
        except Exception:
            logger.exception("[PIPELINE] RAG/Claude error")
            # Escalar en vez de arriesgarse a que el bot siga "adivinando" sin
            # el modelo funcionando — un genérico repetido en cada turno se
            # siente peor que admitir el problema y pasar a un humano.
            biz = advertiser.business_name or "el negocio"
            conv.status = "escalated"
            reply = (
                f"Disculpa, tuve un problema técnico. Ya avisé al equipo de {biz} "
                "para que te atienda directamente en un momento 🙏"
            )
            if get_owner_number(advertiser):
                owner_wa = get_owner_number(advertiser)
                try:
                    await send_owner(owner_wa, f"⚠️ El bot falló respondiéndole a {contact_name} — revisa el Inbox.")
                except Exception:
                    logger.warning("[HANDOFF] Failed to notify owner of bot-error handoff", exc_info=True)

    # Si se habla de UN producto, su link: WhatsApp lo muestra con foto, nombre
    # y precio en el mismo mensaje (sin costo extra) y al tocarlo sigue en la web.
    # Y con número propio, botones "Lo quiero" / "Otra pregunta" en ese mismo
    # mensaje (product_buttons.py); no si se le pasó la pregunta al dueño.
    button_product = None
    if reply and conv.status != "escalated" and not story_ack_reply and not pending_resume:
        try:
            from app.services.product_link_service import (
                link_sent_recently,
                mentioned_product,
                with_product_link,
            )

            product = await mentioned_product(db, advertiser.id, audio_transcription or body_text, reply)
            if product and not link_sent_recently(product, conv.messages or []):
                reply = with_product_link(reply, product)
            if product and send_buttons is not None and not asked_owner:
                button_product = product
        except Exception:
            logger.warning("[PIPELINE] product link failed", exc_info=True)

    # Bot Closer — si el lead está "hot" y el anunciante lo activó, el bot añade
    # una oferta con caducidad REAL (un Coupon que de verdad expira) al final de
    # su respuesta. Solo sobre una respuesta real del RAG (no escalada, no acuse
    # de Voces, no resume de envío diferido).
    if (
        reply
        and conv.status != "escalated"
        and not story_ack_reply
        and not pending_resume
        and conv.lead_score == "hot"
    ):
        try:
            from app.services.closer_service import build_closer_offer
            offer = await build_closer_offer(db, advertiser, contact)
            if offer:
                _coupon, offer_text = offer
                reply = f"{reply}\n\n{offer_text}"
        except Exception:
            logger.warning("[CLOSER] build_closer_offer failed", exc_info=True)

    # Invitación a seguir en la web (portal del cliente): una vez al día, al
    # final de una respuesta real del bot — mismo mensaje, sin costo extra —
    # y solo si el negocio ya va cerca de los mensajes gratis de Meta.
    if reply and conv.status != "escalated" and not story_ack_reply and not pending_resume and not asked_owner:
        reply += await _web_invite(db, advertiser, contact, audio_transcription or body_text, reply)

    late = await _late_followups(conv)
    updated_msgs = conv.messages + [{"role": "user", "content": body_text}, *late, {"role": "assistant", "content": reply}]
    conv.messages = updated_msgs[-40:]
    conv.last_activity = func.now()

    out_msg = Message(
        advertiser_id=advertiser.id,
        contact_id=contact.id,
        direction="outbound",
        content=reply,
        status="queued",
    )
    db.add(out_msg)
    await db.commit()
    await publish_conversation_event(advertiser.id, {"type": "message", "contact_id": str(contact.id)})

    from app.workers.tasks import (
        auto_tag_contact_from_conversation,
        send_welcome_cuna,
        trigger_automation_for_contact,
        update_contact_engagement_score,
    )

    if button_product is not None:
        from app.services import product_buttons as pb

        sid, err = await send_buttons(from_number, reply, pb.product_buttons(button_product),
                                      header_image_url=pb.photo_for_header(button_product))
    else:
        sid, err = await send(from_number, reply)
    if sid:
        out_msg.status = "sent"
        out_msg.wa_message_id = sid
        out_msg.sent_at = datetime.now(timezone.utc)
    else:
        out_msg.status = "failed"
        out_msg.error_code = err
    await db.commit()
    await publish_conversation_event(advertiser.id, {"type": "message", "contact_id": str(contact.id)})

    try:
        update_contact_engagement_score.apply_async(
            args=[str(contact.id)],
            queue="whatsapp",
            countdown=10,
        )
    except Exception:
        logger.warning("[PIPELINE] Failed to queue engagement score update")

    if _is_new_contact and advertiser.business_name:
        try:
            send_welcome_cuna.apply_async(
                kwargs={
                    "advertiser_id": str(advertiser.id),
                    "to": from_number,
                    "business_name": advertiser.business_name,
                },
                queue="whatsapp",
                countdown=2,
            )
        except Exception:
            logger.warning("[PIPELINE] Failed to queue welcome cuna")
        try:
            trigger_automation_for_contact.apply_async(
                args=[str(contact.id), str(advertiser.id), "new_contact"],
                queue="whatsapp",
                countdown=15,
            )
        except Exception:
            logger.warning("[PIPELINE] Failed to queue automation")
    else:
        try:
            trigger_automation_for_contact.apply_async(
                args=[str(contact.id), str(advertiser.id), "keyword", body_text],
                queue="whatsapp",
                countdown=5,
            )
        except Exception:
            logger.warning("[PIPELINE] Failed to queue automation")

    try:
        auto_tag_contact_from_conversation.apply_async(
            args=[str(contact.id)],
            queue="whatsapp",
            countdown=30,
        )
    except Exception:
        logger.warning("[PIPELINE] Failed to queue auto-tag")

    if new_story_id is not None:
        try:
            from app.workers.tasks import classify_story_sentiment
            classify_story_sentiment.apply_async(
                args=[str(new_story_id)],
                queue="whatsapp",
                countdown=5,
            )
        except Exception:
            logger.warning("[VOCES] Failed to queue sentiment classification")

    return {"message": "ok"}
