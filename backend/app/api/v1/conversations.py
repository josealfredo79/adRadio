"""
Conversations router — /api/v1/conversations
Exposes the inbox of WhatsApp conversations for each advertiser.
"""
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from redis.asyncio import Redis as AsyncRedis
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.api.deps import get_current_user, get_current_user_sse
from app.api.idempotency import idempotent_post, store_idempotency_response
from app.core.redis import get_redis_optional
from app.database import get_db
from app.models.contact import Contact
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.order import Order
from app.models.user import User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/conversations", tags=["conversations"])


def _preview_text(content: str | None) -> str | None:
    """Friendly inbox preview for internal message markers. A campaign whose
    24h window was closed queues its real content as `[PENDING:<kind>] {json}`
    (see campaign_ops._offer_or_queue) until the contact replies — don't show
    that raw JSON blob as the conversation's last message."""
    if content is None:
        return None
    if content.startswith("[PENDING:"):
        return "⏳ Contenido en espera de que el cliente responda"
    return content


class StatusUpdateBody(BaseModel):
    status: Literal["active", "escalated", "closed"]


class LeadScoreUpdateBody(BaseModel):
    lead_score: Literal["hot", "warm", "cold"] | None = None


class ReplyBody(BaseModel):
    text: str
    # "auto": por la web si el cliente la usa (gratis), si no por WhatsApp.
    # "whatsapp": forzar WhatsApp (ej. el cliente no ha vuelto a la web).
    channel: Literal["auto", "whatsapp"] = "auto"


@router.get("")
async def list_conversations(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status_filter: str | None = Query(None, alias="status"),
    has_plan_request: bool | None = Query(None, alias="has_plan_request"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    """List all conversations for the current advertiser, newest activity first."""
    msg_count = (
        select(Message.contact_id, func.count(Message.id).label("cnt"))
        .where(Message.advertiser_id == current_user.id)
        .group_by(Message.contact_id)
        .subquery()
    )

    latest_msg = (
        select(
            Message.contact_id,
            Message.content,
            Message.direction,
            func.row_number().over(
                partition_by=Message.contact_id,
                order_by=Message.created_at.desc(),
            ).label("rn"),
        )
        .where(Message.advertiser_id == current_user.id)
        .subquery()
    )

    q = (
        select(
            Conversation,
            Contact,
            func.coalesce(msg_count.c.cnt, 0).label("message_count"),
            latest_msg.c.content,
            latest_msg.c.direction,
        )
        .outerjoin(Contact, Conversation.contact_id == Contact.id)
        .outerjoin(msg_count, Conversation.contact_id == msg_count.c.contact_id)
        .outerjoin(
            latest_msg,
            (Conversation.contact_id == latest_msg.c.contact_id)
            & (latest_msg.c.rn == 1),
        )
        .where(Conversation.advertiser_id == current_user.id)
        .options(defer(Conversation.messages))
    )
    if status_filter:
        q = q.where(Conversation.status == status_filter)

    if has_plan_request:
        orders_subq = (
            select(Order.contact_id)
            .where(
                Order.advertiser_id == current_user.id,
                Order.state == "plan_pending_confirmation",
            )
            .subquery()
        )
        q = q.where(Conversation.contact_id.in_(orders_subq))

    q = q.order_by(desc(Conversation.last_activity)).offset((page - 1) * page_size).limit(page_size)
    result = await db.execute(q)
    rows = result.all()

    return [
        {
            "id": str(conv.id),
            "status": conv.status,
            "lead_score": conv.lead_score,
            "tags": conv.tags,
            "last_activity": conv.last_activity,
            "message_count": message_count,
            "last_message": {"role": "assistant" if direction == "outbound" else "user", "content": _preview_text(content)}
            if content else None,
            "contact": {
                "id": str(contact.id) if contact else None,
                "name": contact.name if contact else "Desconocido",
                "phone": contact.phone if contact else None,
                "engagement_score": contact.engagement_score if contact else 0,
            "contact_role": contact.contact_role if contact else None,
            },
        }
        for conv, contact, message_count, content, direction in rows
    ]


@router.get("/events")
async def conversation_events(current_user: User = Depends(get_current_user_sse)):
    """
    SSE stream of real-time inbox events for the current advertiser (new
    messages, status updates). Registered BEFORE /{conversation_id} so the
    literal path "events" isn't swallowed by that route's UUID matcher.
    """
    from fastapi.responses import StreamingResponse

    from app.services.realtime import conversation_channel

    async def event_stream():
        redis = await get_redis_optional()
        if not redis:
            yield ": redis unavailable\n\n"
            return

        pubsub = redis.pubsub()
        channel = conversation_channel(current_user.id)
        await pubsub.subscribe(channel)
        try:
            while True:
                try:
                    message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=25.0)
                except Exception:
                    logger.warning("[SSE] pubsub error for advertiser=%s, closing stream", current_user.id, exc_info=True)
                    break
                if message and message.get("type") == "message":
                    yield f"data: {message['data']}\n\n"
                else:
                    yield ": ping\n\n"
        finally:
            try:
                await pubsub.unsubscribe(channel)
                await pubsub.aclose()
            except Exception:
                logger.debug("[SSE] pubsub cleanup failed for advertiser=%s", current_user.id, exc_info=True)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


async def _with_delivery(db: AsyncSession, advertiser_id, contact_id, turns: list[dict]) -> list[dict]:
    """Le pone a cada respuesta por WhatsApp su estado de Meta (enviado,
    entregado, leído, no se entregó), como las palomitas de WhatsApp.

    La plática (conv.messages) no guarda el id del mensaje; el estado vive en
    la tabla messages. Se emparejan por texto de la más nueva a la más vieja:
    cada fila se usa una sola vez, así dos "Gracias" iguales no comparten
    estado."""
    rows = (await db.execute(
        select(Message.content, Message.status)
        .where(
            Message.advertiser_id == advertiser_id,
            Message.contact_id == contact_id,
            Message.direction == "outbound",
            Message.channel.is_(None),
        )
        .order_by(Message.created_at.desc())
        .limit(200)
    )).all()
    pool: dict[str, list[str]] = {}
    for content, status in rows:
        pool.setdefault(content, []).append(status)

    out: list[dict] = []
    for turn in reversed(turns):
        if (
            isinstance(turn, dict)
            and turn.get("role") == "assistant"
            and not turn.get("channel")
            and pool.get(turn.get("content"))
        ):
            turn = {**turn, "delivery": pool[turn["content"]].pop(0)}
        out.append(turn)
    out.reverse()
    return out


@router.get("/{conversation_id}")
async def get_conversation(
    conversation_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Return full conversation history for a single conversation."""
    result = await db.execute(
        select(Conversation, Contact)
        .outerjoin(Contact, Conversation.contact_id == Contact.id)
        .where(
            Conversation.id == conversation_id,
            Conversation.advertiser_id == current_user.id,
        )
    )
    row = result.first()
    if not row:
        raise HTTPException(status_code=404, detail="Conversación no encontrada")

    conv, contact = row

    active_closer_offer = None
    if contact:
        from datetime import datetime, timezone

        from app.models.coupon import Coupon
        offer = (await db.execute(
            select(Coupon).where(
                Coupon.contact_id == contact.id,
                Coupon.source == "closer",
                Coupon.redeemed_at.is_(None),
                Coupon.expires_at > datetime.now(timezone.utc),
            ).order_by(Coupon.created_at.desc()).limit(1)
        )).scalar_one_or_none()
        if offer:
            active_closer_offer = {"code": offer.code, "expires_at": offer.expires_at}

    messages = conv.messages or []
    if contact:
        messages = await _with_delivery(db, current_user.id, contact.id, messages)

    return {
        "id": str(conv.id),
        "status": conv.status,
        "lead_score": conv.lead_score,
        "tags": conv.tags,
        "last_activity": conv.last_activity,
        "messages": messages,
        "active_closer_offer": active_closer_offer,
        "contact": {
            "id": str(contact.id) if contact else None,
            "name": contact.name if contact else "Desconocido",
            "phone": contact.phone if contact else None,
            "engagement_score": contact.engagement_score if contact else 0,
            "contact_role": contact.contact_role if contact else None,
        },
    }


@router.patch("/{conversation_id}/status")
async def update_conversation_status(
    conversation_id: uuid.UUID,
    body: StatusUpdateBody,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, str]:
    """Manually escalate or close a conversation."""
    result = await db.execute(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.advertiser_id == current_user.id,
        )
    )
    conv = result.scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="Conversación no encontrada")

    conv.status = body.status
    await db.commit()
    if conv.contact_id:
        from app.services.realtime import publish_conversation_event
        await publish_conversation_event(current_user.id, {"type": "status", "contact_id": str(conv.contact_id)})
    return {"message": f"Estado actualizado a {body.status}"}


@router.patch("/{conversation_id}/lead-score")
async def update_lead_score(
    conversation_id: uuid.UUID,
    body: LeadScoreUpdateBody,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, str]:
    """Manually set lead score: hot, warm, cold, or null to clear."""
    result = await db.execute(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.advertiser_id == current_user.id,
        )
    )
    conv = result.scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="Conversación no encontrada")

    conv.lead_score = body.lead_score
    await db.commit()
    return {"message": f"Lead score actualizado a {body.lead_score}"}


@router.post("/{conversation_id}/reply")
async def reply_to_conversation(
    conversation_id: uuid.UUID,
    request: Request,
    body: ReplyBody,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(idempotent_post),
    redis: AsyncRedis | None = Depends(get_redis_optional),
) -> dict[str, str]:
    """Send a manual reply from the dashboard to a WhatsApp contact."""
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Mensaje vacío")
    if len(text) > 4096:
        raise HTTPException(status_code=400, detail="Mensaje demasiado largo")

    # Load conversation + contact
    result = await db.execute(
        select(Conversation, Contact)
        .outerjoin(Contact, Conversation.contact_id == Contact.id)
        .where(
            Conversation.id == conversation_id,
            Conversation.advertiser_id == current_user.id,
        )
    )
    row = result.first()
    if not row:
        raise HTTPException(status_code=404, detail="Conversación no encontrada")

    conv, contact = row
    if not contact:
        raise HTTPException(status_code=400, detail="Contacto sin número de teléfono")

    # ¿Por la web? Si tiene los avisos activados o está platicando en el chat
    # del portal ahorita. Cada respuesta por ahí es un WhatsApp que no se paga.
    from app.services.web_conversation import push_owner_reply, recently_on_web
    from app.services.web_push import contacts_with_push

    channel = "whatsapp"
    if body.channel == "auto":
        on_web = await recently_on_web(db, contact.id)
        has_push = bool(await contacts_with_push(db, [contact.id]))
        if has_push:
            accepted = await push_owner_reply(db, current_user.business_name or "", contact.id, text)
            if accepted or on_web:
                channel = "web"
        elif on_web:
            channel = "web"
    if channel == "whatsapp" and not contact.phone:
        raise HTTPException(status_code=400, detail="Contacto sin número de teléfono")

    msg = Message(
        advertiser_id=current_user.id,
        contact_id=contact.id,
        direction="outbound",
        content=text,
        status="sent" if channel == "web" else "queued",
        channel="web" if channel == "web" else None,
        sender="owner",
    )
    db.add(msg)

    turn = {"role": "assistant", "content": text, "sender": "owner"}
    if channel == "web":
        turn["channel"] = "web"
    messages = list(conv.messages or [])
    messages.append(turn)
    conv.messages = messages
    conv.last_activity = datetime.now(timezone.utc)

    # Si el bot le había preguntado al dueño por el central lo de este cliente,
    # esa pregunta queda contestada: el central ya no la espera.
    from app.services.owner_question_service import close_for_inbox_reply
    await close_for_inbox_reply(db, current_user.id, contact.id, text)

    await db.commit()
    await db.refresh(msg)

    from app.services.realtime import publish_conversation_event
    await publish_conversation_event(current_user.id, {"type": "message", "contact_id": str(contact.id)})

    if channel == "whatsapp":
        from app.workers.tasks import send_whatsapp_message
        send_whatsapp_message.apply_async(
            args=[str(msg.id), contact.phone, text],
            countdown=1,
        )

    out = {"message": "ok", "msg_id": str(msg.id), "channel": channel}
    await store_idempotency_response(request, redis, out)
    return out


# ─── El bot aprende de lo que el dueño contesta (inbox_learning.py) ─────────

class LearnSuggestionBody(BaseModel):
    msg_id: uuid.UUID


class LearnBody(BaseModel):
    question: str
    answer: str
    replace_ids: list[uuid.UUID] = []


async def _own_conversation(db: AsyncSession, conversation_id: uuid.UUID, user: User) -> Conversation:
    conv = (await db.execute(
        select(Conversation).where(Conversation.id == conversation_id, Conversation.advertiser_id == user.id)
    )).scalar_one_or_none()
    if not conv:
        raise HTTPException(status_code=404, detail="Conversación no encontrada")
    return conv


@router.post("/{conversation_id}/learn-suggestion")
async def learn_suggestion(
    conversation_id: uuid.UUID,
    body: LearnSuggestionBody,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Después de contestar desde el Inbox: ¿eso le sirve al bot? La tarjeta
    "¿Guardo esto para que el bot lo sepa?" sale solo si hay sugerencia."""
    conv = await _own_conversation(db, conversation_id, current_user)
    msg = await db.get(Message, body.msg_id)
    if (msg is None or msg.advertiser_id != current_user.id or msg.contact_id != conv.contact_id
            or msg.sender != "owner"):
        raise HTTPException(status_code=404, detail="Mensaje no encontrado")
    from app.services.inbox_learning import suggest

    return {"suggestion": await suggest(db, msg)}


@router.post("/{conversation_id}/learn")
async def learn_from_reply(
    conversation_id: uuid.UUID,
    body: LearnBody,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """El dueño tocó Guardar: se guarda lo que dejó escrito en la tarjeta."""
    from app.services.inbox_learning import MAX_FIELD, save

    conv = await _own_conversation(db, conversation_id, current_user)
    question, answer = body.question.strip(), body.answer.strip()
    if not question or not answer:
        raise HTTPException(status_code=400, detail="Falta la pregunta o la respuesta")
    if len(question) > MAX_FIELD * 2 or len(answer) > MAX_FIELD * 2:
        raise HTTPException(status_code=400, detail="Texto demasiado largo")
    replaced = await save(db, current_user.id, question, answer, body.replace_ids[:10])
    # Si el cliente volvió a preguntar lo mismo mientras tanto, esa pregunta
    # ya no se queda esperando en el central. Nunca frena el Guardar.
    from app.services.owner_question_service import close_for_learned_answer
    from app.services.realtime import publish_conversation_event
    try:
        if await close_for_learned_answer(db, current_user, conv.contact_id, question, answer):
            await db.commit()
            await publish_conversation_event(current_user.id, {"type": "message", "contact_id": str(conv.contact_id)})
    except Exception:
        await db.rollback()
        logger.warning("[INBOX LEARN] closing pending questions failed conv=%s", conv.id, exc_info=True)
    from app.services.catalog_reminder import catalog_reminder

    reminder = await catalog_reminder(db, current_user.id, question, answer)
    return {"saved": True, "replaced": replaced, "reminder": reminder}
