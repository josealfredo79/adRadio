"""Widget embebible — /api/v1/widget"""
import json
import logging
import uuid as uuid_module
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from redis.asyncio import Redis as AsyncRedis

from app.api.idempotency import idempotent_post, store_idempotency_response
from app.core.rate_limiter import limiter
from app.core.redis import get_redis_optional

logger = logging.getLogger(__name__)
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.config import settings
from app.models.contact import Contact
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.user import User
from app.schemas.contact import validate_phone_e164

router = APIRouter(prefix="/widget", tags=["widget"])

CHAT_REDIS_PREFIX = "widget_chat:"
CHAT_REDIS_TTL = 1800
CHAT_MAX_HISTORY = 20
WEB_STOP_WORDS = {"baja", "stop"}
# El chat ya saludó al abrir: si el cliente solo contesta "hola", la IA volvía a
# saludar casi igual. Se le contesta fijo (sin IA) y se le invita a tocar.
_GREETING_WORDS = {"hola", "buenas", "buenos", "buen", "dia", "dias", "tardes", "noches",
                   "que", "tal", "hey", "saludos", "ola", "hi", "hello"}
_GREETING_CORE = {"hola", "buenas", "buenos", "buen", "hey", "saludos", "ola", "hi", "hello"}
GREETING_FOLLOWUP = "¿Qué te gustaría saber? Toca una opción de abajo 👇 o escríbeme."


def is_bare_greeting(message: str) -> bool:
    """"hola", "Holaaa!!", "buenas tardes", "hola, qué tal 👋": solo un saludo."""
    import re
    import unicodedata

    text = unicodedata.normalize("NFKD", message.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    words = [re.sub(r"(.)\1+$", r"\1", w) for w in re.findall(r"[a-z]+", text)]
    if not words or len(words) > 4 or re.search(r"\d", text):
        return False
    return all(w in _GREETING_WORDS for w in words) and any(w in _GREETING_CORE for w in words)
# Links a widget session to the Contact created via POST /widget/lead, so a
# later /widget/chat call in the same session (same session_id) knows a real
# Contact already exists and can hand off to widget_order_service.
SESSION_CONTACT_REDIS_PREFIX = "widget_session_contact:"
# Sesión ligada con "Dejar mis datos" (nombre + número que nadie verificó):
# puede pedir y agendar, pero NUNCA recibe el link de la tarjeta (/c/...) ni
# datos del cliente — si no, cualquiera escribiría el número de otro y vería
# sus citas y su plática. Las del portal (link firmado) no llevan esta marca.
UNVERIFIED_SESSION_PREFIX = "widget_unverified:"


def _strip_portal_links(reply: str) -> str:
    """Quita las líneas con link al portal (pie de confirmaciones, invitación)."""
    return "\n".join(line for line in reply.split("\n") if "/c/" not in line).rstrip()


@router.get("/snippet")
async def get_widget_snippet(
    current_user: User = Depends(get_current_user),
) -> dict:
    """Return the embeddable HTML/JS snippet for this advertiser's website widget."""
    wa_number = current_user.whatsapp_number or ""
    business = (current_user.business_name or "Nosotros").replace("'", "\\'")
    bot_name = (current_user.bot_name or "Asistente").replace("'", "\\'")
    greeting = (current_user.widget_greeting or "¡Hola! ¿En qué puedo ayudarte?").replace("'", "\\'")
    color = current_user.widget_color or "#25D366"

    widget_base = (settings.WIDGET_URL or "https://www.iaradio.online").rstrip("/")
    snippet = f"""<!-- IaRadio Widget -->
<link rel="stylesheet" href="{widget_base}/widget/widget.css">
<script>
  window.IaRadioWidget = {{
    advertiserId: '{current_user.id}',
    apiBase: '{widget_base}/api/v1',
    phone: '{wa_number}',
    business: '{business}',
    agent: '{bot_name}',
    greeting: '{greeting}',
    color: '{color}',
  }};
</script>
<script src="{widget_base}/widget/widget.js" defer></script>
<!-- Fin IaRadio Widget -->"""

    return {"snippet": snippet}


ANON_SESSION_MAX_MESSAGES = 60
ANON_LIMIT_REPLY = (
    "Ahora mismo tenemos muchísimas consultas 🙏 Déjanos tus datos o escríbenos "
    "por WhatsApp y te atendemos en cuanto podamos."
)


async def _anon_chat_over_limit(redis, advertiser_id, session_id: str, *, new_session: bool) -> bool:
    """Si Redis falla o responde raro, no se bloquea a nadie (mejor dejar pasar
    a un bot que cerrarle el chat a un cliente real)."""
    try:
        return await _anon_chat_counts(redis, advertiser_id, session_id, new_session=new_session)
    except Exception:
        logger.warning("[BOT] anon chat limit check failed", exc_info=True)
        return False


async def _anon_chat_counts(redis, advertiser_id, session_id: str, *, new_session: bool) -> bool:
    import time as _time

    if new_session:
        day_key = f"webchat_anon:{advertiser_id}:{_time.strftime('%Y-%m-%d')}"
        started = int(await redis.incr(day_key))
        if started == 1:
            await redis.expire(day_key, 24 * 3600)
        if started > settings.WEB_ANON_CHATS_DAILY_MAX:
            if started == settings.WEB_ANON_CHATS_DAILY_MAX + 1:
                logger.warning("[BOT] negocio %s llegó al tope de chats anónimos del día", advertiser_id)
            return True
    sess_key = f"webchat_anon_msgs:{advertiser_id}:{session_id}"
    sent = int(await redis.incr(sess_key))
    if sent == 1:
        await redis.expire(sess_key, 24 * 3600)
    return sent > ANON_SESSION_MAX_MESSAGES


async def _contact_from_portal_token(db: AsyncSession, advertiser_id: UUID, token) -> Contact | None:
    """El cliente del link firmado, solo si es de este negocio y no está bloqueado."""
    if not token or not isinstance(token, str):
        return None
    from app.services.portal_service import read_portal_token

    contact_id = read_portal_token(token)
    if contact_id is None:
        return None
    contact = await db.get(Contact, contact_id)
    if contact is None or contact.advertiser_id != advertiser_id or contact.status == "blocked":
        return None
    return contact


@router.post("/chat/{advertiser_id}")
@limiter.limit("15/minute")
async def widget_chat(
    request: Request,
    advertiser_id: UUID,
    body: dict,
    db: AsyncSession = Depends(get_db),
    redis: AsyncRedis | None = Depends(get_redis_optional),
) -> dict:
    """Public endpoint: a website visitor chats directly with *advertiser_id*'s
    bot, scoped to that business's own knowledge base — no WhatsApp involved
    at all. Session history is ephemeral (Redis, 30min TTL), mirroring
    /chat/demo's pattern rather than writing to Contact/Conversation/Message,
    since a widget visitor isn't a WhatsApp contact."""
    message = (body.get("message") or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="message is required")
    if len(message) > 500:
        raise HTTPException(status_code=400, detail="message too long (max 500 chars)")

    result = await db.execute(select(User).where(User.id == advertiser_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="Widget no encontrado")

    session_id = body.get("session_id") or str(uuid_module.uuid4())
    from app.services.trial_lifecycle import is_paused, paused_reply

    if is_paused(user):
        # Prueba vencida sin pagar: sin IA (costo cero), solo un aviso fijo.
        return {"reply": paused_reply(user), "session_id": session_id, "cards": []}
    redis_key = f"{CHAT_REDIS_PREFIX}{advertiser_id}:{session_id}"
    history: list[dict] = []
    promo_note = ""

    # Cliente con su link (/c/{token}): el chat manda el token en cada mensaje.
    # La sesión en Redis vence a los 30 min y, sin esto, una pestaña que se
    # quedó abierta volvía al cliente anónimo: sus mensajes ya no se guardaban
    # y el bot olvidaba lo platicado por WhatsApp.
    contact = await _contact_from_portal_token(db, advertiser_id, body.get("portal_token"))
    unverified = False
    session_contact_key = f"{SESSION_CONTACT_REDIS_PREFIX}{advertiser_id}:{session_id}"
    unverified_key = f"{UNVERIFIED_SESSION_PREFIX}{advertiser_id}:{session_id}"
    if contact is None and redis:
        contact_id_raw = await redis.get(session_contact_key)
        if contact_id_raw:
            contact_id_str = contact_id_raw.decode() if isinstance(contact_id_raw, bytes) else contact_id_raw
            contact = await db.get(Contact, UUID(contact_id_str))
            unverified = bool(contact and await redis.get(unverified_key))
            # Mientras siga platicando, la sesión no vence.
            await redis.expire(session_contact_key, CHAT_REDIS_TTL)
            if unverified:
                await redis.expire(unverified_key, CHAT_REDIS_TTL)

    if contact is None and redis:
        # Visitante anónimo: su única memoria es la sesión del navegador.
        raw = await redis.get(redis_key)
        if raw:
            try:
                history = json.loads(raw)
            except json.JSONDecodeError:
                history = []
        # Primer mensaje de un chat anónimo: verificación de Turnstile (spec
        # 2026-12-10, caso 5); los siguientes de la misma plática ya no.
        if not raw:
            from app.core.turnstile import NOT_HUMAN, TOKEN_FIELD, client_ip, verify

            if not await verify(str(body.get(TOKEN_FIELD) or "") or None, client_ip(request), "anon_chat"):
                # "turnstile": el chat saca una verificación nueva y reintenta solo
                # (p. ej. la plática venció tras 30 min con la pestaña abierta).
                return {"reply": NOT_HUMAN, "session_id": session_id, "cards": [], "turnstile": True}
        # Contra bots: cada mensaje llama a la IA (cuesta y gasta la cuota de
        # conversaciones del negocio). Tope de chats anónimos nuevos al día por
        # negocio y de mensajes por chat. Los clientes verificados no cuentan.
        if await _anon_chat_over_limit(redis, advertiser_id, session_id, new_session=not raw):
            return {"reply": ANON_LIMIT_REPLY, "session_id": session_id, "cards": []}

    if contact is not None:
        from app.services.web_conversation import log_turns, open_conversation

        conv = await open_conversation(db, user.id, contact.id)
        # BAJA por la web, igual que por WhatsApp (aunque el dueño esté atendiendo).
        # Solo "baja"/"stop": aquí "no quiero" o "salir" suelen contestar algo del chat.
        # Solo el cliente verificado: nadie da de baja un número ajeno tecleándolo.
        if not unverified and message.lower().rstrip(".!¡¿? ") in WEB_STOP_WORDS:
            from app.services.inbound_pipeline import UNSUBSCRIBED_REPLY, unsubscribe

            await unsubscribe(db, contact)
            asked_at = datetime.now(timezone.utc)
            db.add(Message(advertiser_id=user.id, contact_id=contact.id, direction="inbound",
                           content=message, status="delivered", channel="web", created_at=asked_at))
            db.add(Message(advertiser_id=user.id, contact_id=contact.id, direction="outbound",
                           content=UNSUBSCRIBED_REPLY, status="delivered", channel="web",
                           created_at=asked_at + timedelta(milliseconds=1)))
            log_turns(conv, {"role": "user", "content": message, "channel": "web"},
                      {"role": "assistant", "content": UNSUBSCRIBED_REPLY, "channel": "web"})
            await db.commit()
            return {"reply": UNSUBSCRIBED_REPLY, "session_id": session_id, "cards": []}
        # Cliente conocido: la memoria es su plática completa (WhatsApp + web),
        # igual que en WhatsApp. Si no, el bot no sabía lo que ya contestó por
        # WhatsApp y lo repetía en la web.
        history = list(conv.messages or [])[-CHAT_MAX_HISTORY:]
        # "¡La quiero!" de una promo (burbuja del chat o página de la promo): el
        # bot solo conoce la base de conocimiento, no las campañas. Sin esto
        # contestaba "¿en qué te ayudo?" a quien acababa de decir "la quiero".
        # Solo para el bot; lo que queda en la plática es el mensaje del cliente.
        if body.get("promo_id") and not unverified:
            from app.api.v1.portal import _promo_context

            promo_context = await _promo_context(db, contact, user, body.get("promo_id"))
            if promo_context:
                history = [*history, {"role": "assistant", "content": promo_context}]
                promo_note = (
                    "PROMOCIÓN QUE ESTE CLIENTE QUIERE APROVECHAR (dato real del negocio, úsalo): "
                    f"{promo_context.strip('()')}. Confírmale con gusto la promo y su cupón (si tiene) "
                    "y pregúntale si la quiere apartar o cuándo pasa por ella."
                )
        # El dueño pausó el bot para atender en persona: en la web tampoco
        # contesta el bot — el mensaje le llega al dueño al Inbox, igual que
        # en WhatsApp, y él responde desde ahí (ver web_conversation.py).
        if conv.status == "escalated":
            db.add(Message(advertiser_id=user.id, contact_id=contact.id, direction="inbound",
                           content=message, status="delivered", channel="web"))
            log_turns(conv, {"role": "user", "content": message, "channel": "web"})
            await db.commit()
            from app.services.realtime import publish_conversation_event

            await publish_conversation_event(user.id, {"type": "message", "contact_id": str(contact.id)})
            from app.services.owner_alerts import alert_web_message

            await alert_web_message(redis, user, contact.id, contact.name or "Un cliente", message)
            return {"reply": "", "handoff": True, "session_id": session_id, "cards": []}

    from app.services.appointment_booking_service import handle_appointment_booking
    from app.services.catalog_service import handle_catalog_query
    from app.services.widget_order_service import (
        answers_pending_order,
        drop_pending_orders,
        handle_widget_order,
    )

    # Catalog query is checked first — narrowest, read-only, never creates a
    # row. Appointment intent is checked before order intent — some
    # appointment keywords ("pedir cita") would otherwise also match the
    # order keyword "pedir" on its own.
    # Agente con herramientas (customer_agent.py): solo con el cliente
    # verificado (link del portal) y si el negocio lo encendió. Si no aplica
    # o falla, sigue la cadena de siempre.
    channel_reply = None
    confirm = False
    from_order = False
    # Pedido del respaldo a medias (la IA falló antes) y el cliente contesta su
    # paso: lo termina el respaldo, no la IA, que no sabe de ese pedido.
    if await answers_pending_order(db, user, contact, message, redis):
        channel_reply = await handle_widget_order(db, user, contact, message)
        from_order = channel_reply is not None
    if channel_reply is None and not promo_note and is_bare_greeting(message):
        channel_reply = GREETING_FOLLOWUP
    if channel_reply is None and contact is not None and not unverified:
        from app.services.customer_agent import handle as agent_handle

        agent_reply = await agent_handle(db, redis, user, contact, message, history)
        if agent_reply is not None:
            channel_reply, confirm = agent_reply.text, agent_reply.confirm
            await drop_pending_orders(db, user, contact)
    from_catalog = False
    if channel_reply is None:
        channel_reply = await handle_catalog_query(db, user, message)
        from_catalog = channel_reply is not None
    if channel_reply is None:
        channel_reply = await handle_appointment_booking(db, user, contact, message, redis, channel="widget")
    if channel_reply is None:
        channel_reply = await handle_widget_order(db, user, contact, message)
        from_order = channel_reply is not None

    if channel_reply is not None:
        reply = channel_reply
    else:
        from app.services.rag_service import answer_with_rag

        try:
            reply = await answer_with_rag(
                advertiser_id=str(advertiser_id),
                query=message,
                conversation_history=history,
                db=db,
                business_name=user.business_name or "el negocio",
                bot_name=user.bot_name or "Asistente",
                bot_personality=user.bot_personality or "amigable y profesional",
                conversation_key=str(contact.id) if contact else f"session:{session_id}",
                redis=redis,
                contact_id=contact.id if contact and not unverified else None,
                extra_note=promo_note,
            )
        except Exception:
            logger.exception("[WIDGET-CHAT] advertiser=%s", advertiser_id)
            reply = "Gracias por tu mensaje. En breve un asesor te atenderá. 😊"

    if unverified:
        reply = _strip_portal_links(reply)
    # El bot necesita sus datos para pedir o agendar: el chat ofrece registrarse.
    from app.services.appointment_booking_service import (
        NEEDS_CONTACT_REPLY as NEEDS_CONTACT_APPT,
    )
    from app.services.widget_order_service import (
        NEEDS_CONTACT_REPLY as NEEDS_CONTACT_ORDER,
    )

    needs_contact = contact is None and reply in (NEEDS_CONTACT_APPT, NEEDS_CONTACT_ORDER)

    if contact is None and redis:
        history.append({"role": "user", "content": message})
        history.append({"role": "assistant", "content": reply})
        await redis.setex(redis_key, CHAT_REDIS_TTL, json.dumps(history[-CHAT_MAX_HISTORY:]))

    if contact is not None:
        # Cliente que entró desde su portal (/c/...): la plática queda en su
        # historial (el dueño la ve en el Inbox) marcada como "web" — cada
        # respuesta aquí es un mensaje de WhatsApp que no se pagó.
        # Hora explícita: con el default de la BD (inicio de la transacción) la
        # pregunta y la respuesta empataban y el chat a veces ponía la respuesta arriba.
        asked_at = datetime.now(timezone.utc)
        db.add(Message(advertiser_id=user.id, contact_id=contact.id, direction="inbound",
                       content=message, status="delivered", channel="web", created_at=asked_at))
        db.add(Message(advertiser_id=user.id, contact_id=contact.id, direction="outbound",
                       content=reply, status="delivered", channel="web",
                       created_at=asked_at + timedelta(milliseconds=1)))
        try:
            conv = await open_conversation(db, user.id, contact.id)
            # Igual que en WhatsApp (inbound_pipeline): sin esto un "¡La quiero!"
            # por la web dejaba al cliente en "Frío" en el Inbox.
            from app.services.lead_score import calculate_lead_score

            new_score = calculate_lead_score(message, len(conv.messages or []))
            if new_score:
                conv.lead_score = new_score
            log_turns(
                conv,
                {"role": "user", "content": message, "channel": "web"},
                {"role": "assistant", "content": reply, "channel": "web"},
            )
            await db.commit()
            from app.services.realtime import publish_conversation_event

            await publish_conversation_event(user.id, {"type": "message", "contact_id": str(contact.id)})
        except Exception:
            await db.rollback()
            logger.warning("[WIDGET-CHAT] Could not save web chat turn for contact=%s", contact.id, exc_info=True)

    from app.services.claude_service import detect_catalog_intent
    from app.services.product_card_service import extract_product_cards, product_card
    try:
        cards = await extract_product_cards(reply, db)
        if not from_catalog and detect_catalog_intent(message):
            # Preguntó qué venden y la IA lo contestó con sus palabras: tarjetas de
            # los productos reales, no solo el que trajo link o nombró igual.
            from app.services.catalog_service import (
                CATALOG_WEB_CARDS,
                get_active_products,
            )

            products = await get_active_products(db, user.id)
            shown = sorted(products, key=lambda p: not p.photo_url)[:CATALOG_WEB_CARDS]
            if len(shown) > len(cards):
                cards = [product_card(p) for p in shown]
                from_catalog = True
        if not cards and channel_reply is None:
            # Respuesta del bot que habla de UN producto sin traer su link: su tarjeta con foto.
            from app.services.product_link_service import mentioned_product

            product = await mentioned_product(db, user.id, message, reply)
            if product:
                cards = [product_card(product)]
    except Exception:
        logger.warning("[WIDGET-CHAT] Failed to extract product cards", exc_info=True)
        cards = []

    # Botones para el paso de la cita en curso (qué día, a qué nombre).
    quick_replies: list[dict] = []
    if contact is not None and not unverified:
        try:
            from app.services.appointment_booking_service import booking_quick_replies

            quick_replies = await booking_quick_replies(db, user, contact, redis)
        except Exception:
            logger.warning("[WIDGET-CHAT] quick replies failed", exc_info=True)
    if from_order and not quick_replies:
        # Pedido del respaldo (sin IA): pago, nombre y Sí/No con botones.
        try:
            from app.services.widget_order_service import order_quick_replies

            quick_replies, order_confirm = await order_quick_replies(db, user, contact)
            confirm = confirm or order_confirm
        except Exception:
            logger.warning("[WIDGET-CHAT] order quick replies failed", exc_info=True)

    # No cupieron todos los productos: botón a la página con el catálogo completo.
    catalog_url = None
    if from_catalog:
        try:
            from app.services.catalog_service import (
                catalog_page_url,
                get_active_products,
            )

            catalog_url = catalog_page_url(user, len(await get_active_products(db, user.id)))
        except Exception:
            logger.warning("[WIDGET-CHAT] catalog url failed", exc_info=True)

    return {"reply": reply, "session_id": session_id, "cards": cards, "needs_contact": needs_contact,
            "confirm": confirm, "quick_replies": quick_replies, "catalog_url": catalog_url}


@router.post("/lead/{advertiser_id}")
@limiter.limit("10/minute")
async def widget_capture_lead(
    request: Request,
    advertiser_id: UUID,
    body: dict,
    db: AsyncSession = Depends(get_db),
    redis: AsyncRedis | None = Depends(get_redis_optional),
) -> dict:
    """A widget visitor chooses to leave their name/phone. Materializes what
    was an ephemeral Redis-only chat into a real Contact (source='widget') +
    Conversation, so the advertiser sees it in Contacts/Inbox exactly like a
    WhatsApp lead — pulling in whatever transcript exists for *session_id*."""
    name = (body.get("name") or "").strip()
    phone_raw = (body.get("phone") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name is required")
    if not phone_raw:
        raise HTTPException(status_code=400, detail="phone is required")
    try:
        phone = validate_phone_e164(phone_raw)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    from app.core.bot_guard import is_honeypot_hit

    if is_honeypot_hit(body, request, "widget_lead"):
        return {"message": "ok", "session_id": body.get("session_id") or str(uuid_module.uuid4())}
    from app.core.turnstile import require_human

    await require_human(body, request, "widget_lead")

    result = await db.execute(select(User).where(User.id == advertiser_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="Widget no encontrado")

    from app.services.customer_account import canonical_phone, contact_phone_canonical

    canonical = canonical_phone(phone)
    contact_result = await db.execute(
        select(Contact).where(
            Contact.advertiser_id == advertiser_id,
            contact_phone_canonical() == canonical if canonical else Contact.phone == phone,
        ).limit(1)
    )
    contact = contact_result.scalar_one_or_none()
    is_new_contact = contact is None
    if not is_new_contact:
        # Ese número ya es cliente: sin verificar, ligar esta sesión a su
        # contacto le daría a quien lo escribió su tarjeta y su plática. Que
        # entre con su código (/q/{slug}) o desde el link que le llega por WhatsApp.
        return {
            "message": "Ese número ya está registrado con nosotros. Entra con el código que te llega por WhatsApp.",
            "existing": True,
            "session_id": body.get("session_id") or str(uuid_module.uuid4()),
        }
    if not contact:
        # Número sin verificar (cualquiera puede escribir uno ajeno, o un bot
        # inventarlo): sin consentimiento confirmado no recibe campañas en frío
        # hasta que escriba por WhatsApp (campaign_ops / inbound_pipeline).
        contact = Contact(advertiser_id=advertiser_id, name=name, phone=phone, source="widget",
                          consent_status="unconfirmed")
        db.add(contact)
        await db.flush()

    conv_result = await db.execute(
        select(Conversation).where(
            Conversation.advertiser_id == advertiser_id, Conversation.contact_id == contact.id
        )
    )
    conv = conv_result.scalar_one_or_none()
    if not conv:
        conv = Conversation(advertiser_id=advertiser_id, contact_id=contact.id, messages=[])
        db.add(conv)
        await db.flush()

    # A visitor can leave their data before ever sending a chat message —
    # widget.js's session_id is still null at that point. Generate one here
    # so we can hand it back and link it to this Contact regardless.
    session_id = body.get("session_id") or str(uuid_module.uuid4())

    # Pull whatever transcript exists in Redis for this session and turn it
    # into real rows — both Conversation.messages (what the Inbox thread view
    # reads) and Message rows (what the Inbox list's count/preview reads).
    if redis and body.get("session_id"):
        raw = await redis.get(f"{CHAT_REDIS_PREFIX}{advertiser_id}:{session_id}")
        if raw:
            try:
                transcript = json.loads(raw)
            except json.JSONDecodeError:
                transcript = []
            # Se platicó en la web: sin la marca "web" salía como WhatsApp en el
            # chat del cliente y contaba como respuesta de WhatsApp del mes.
            transcript = [{**turn, "channel": "web"} for turn in transcript]
            existing = list(conv.messages or [])
            conv.messages = existing + transcript
            for turn in transcript:
                direction = "inbound" if turn.get("role") == "user" else "outbound"
                db.add(Message(
                    advertiser_id=advertiser_id, contact_id=contact.id,
                    direction=direction, content=turn.get("content", ""), status="delivered",
                    channel="web",
                ))

    conv.last_activity = datetime.now(timezone.utc)
    await db.commit()

    if redis and session_id:
        await redis.setex(
            f"{SESSION_CONTACT_REDIS_PREFIX}{advertiser_id}:{session_id}", CHAT_REDIS_TTL, str(contact.id)
        )
        await redis.setex(f"{UNVERIFIED_SESSION_PREFIX}{advertiser_id}:{session_id}", CHAT_REDIS_TTL, "1")

    if is_new_contact:
        from app.services.webhook_dispatcher import dispatch_webhook_event
        await dispatch_webhook_event(
            "contact.created",
            {"id": str(contact.id), "name": contact.name, "phone": contact.phone, "source": "widget"},
            db,
            advertiser_id=advertiser_id,
        )

    return {"message": "ok", "contact_id": str(contact.id), "session_id": session_id}


@router.get("/preview/{advertiser_id}", include_in_schema=False)
@limiter.limit("10/minute")
async def widget_preview(request: Request, advertiser_id: UUID, db: AsyncSession = Depends(get_db)) -> dict:
    """Public endpoint to load widget config for a given advertiser (used by widget.js)."""
    result = await db.execute(select(User).where(User.id == advertiser_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404)
    return {
        "phone": user.whatsapp_number or "",
        "business": user.business_name or "",
        "agent": user.bot_name or "Asistente",
        "greeting": user.widget_greeting or "¡Hola! ¿En qué puedo ayudarte?",
        "color": user.widget_color or "#25D366",
        "position": user.widget_position or "right",
    }


@router.put("/config")
async def update_widget_config(
    request: Request,
    body: dict,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(idempotent_post),
    redis: AsyncRedis | None = Depends(get_redis_optional),
) -> dict:
    """Update widget customization settings for the current advertiser."""
    if "color" in body:
        color = body["color"]
        if not color.startswith("#") or len(color) not in (4, 7):
            raise HTTPException(status_code=400, detail="Color debe ser hex válido (ej. #25D366)")
        current_user.widget_color = color
    if "greeting" in body:
        if len(body["greeting"]) > 200:
            raise HTTPException(status_code=400, detail="Saludo demasiado largo (máx 200 caracteres)")
        current_user.widget_greeting = body["greeting"]
    if "position" in body:
        if body["position"] not in ("left", "right"):
            raise HTTPException(status_code=400, detail="Posición debe ser 'left' o 'right'")
        current_user.widget_position = body["position"]

    await db.commit()
    logger.info("Widget config updated for user %s", current_user.id)
    out = {"message": "Widget actualizado"}
    await store_idempotency_response(request, redis, out)
    return out


@router.get("/turnstile")
async def turnstile_config() -> dict:
    """Llave pública de Turnstile para el navegador (vacía = apagado). Se pide
    en vivo para prender o apagar sin volver a compilar el frontend."""
    from app.core.turnstile import enabled

    return {"site_key": settings.TURNSTILE_SITE_KEY if enabled() else ""}


@router.get("/config")
async def get_widget_config(
    current_user: User = Depends(get_current_user),
) -> dict:
    """Return the current widget configuration."""
    return {
        "color": current_user.widget_color or "#25D366",
        "greeting": current_user.widget_greeting or "¡Hola! ¿En qué puedo ayudarte?",
        "position": current_user.widget_position or "right",
    }
