"""Palomitas de WhatsApp en el Inbox (get_conversation + _with_delivery) —
real-DB: el dueño ve si su respuesta por WhatsApp quedó enviada, entregada,
leída o no llegó, y se actualiza cuando Meta avisa."""
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import delete

from app.api.v1.conversations import get_conversation
from app.database import AsyncSessionLocal, engine
from app.models.contact import Contact
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.user import User
from app.services.message_status_service import apply_status_update


async def _seed():
    await engine.dispose()
    t0 = datetime.now(timezone.utc) - timedelta(hours=1)
    async with AsyncSessionLocal() as db:
        user = User(email=f"{uuid.uuid4()}@test.com", password_hash="x", business_name="CityCell")
        db.add(user)
        await db.flush()
        contact = Contact(advertiser_id=user.id, name="Ana", phone=f"+52155{uuid.uuid4().int % 10**8:08d}")
        db.add(contact)
        await db.flush()
        conv = Conversation(advertiser_id=user.id, contact_id=contact.id, status="active", messages=[
            {"role": "assistant", "content": "Mensaje viejo sin registro"},
            {"role": "user", "content": "hola"},
            {"role": "assistant", "content": "¡Gracias!"},
            {"role": "user", "content": "¿tienen fundas?"},
            {"role": "assistant", "content": "¡Gracias!"},
            {"role": "assistant", "content": "Por la web", "channel": "web"},
            {"role": "assistant", "content": "Te lo aparto", "sender": "owner"},
        ])
        db.add(conv)
        wamid = f"wamid.{uuid.uuid4().hex}"
        for i, (content, status, channel, wa) in enumerate([
            ("¡Gracias!", "read", None, None),
            ("¡Gracias!", "delivered", None, wamid),
            ("Por la web", "sent", "web", None),
            ("Te lo aparto", "failed", None, None),
        ]):
            db.add(Message(advertiser_id=user.id, contact_id=contact.id, direction="outbound", content=content,
                           status=status, channel=channel, wa_message_id=wa,
                           created_at=t0 + timedelta(minutes=i)))
        await db.commit()
        return user.id, conv.id, wamid


async def _cleanup(user_id):
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        for model in (Message, Conversation, Contact):
            await db.execute(delete(model).where(model.advertiser_id == user_id))
        await db.execute(delete(User).where(User.id == user_id))
        await db.commit()
    await engine.dispose()


async def _deliveries(user_id, conv_id):
    async with AsyncSessionLocal() as db:
        user = await db.get(User, user_id)
        out = await get_conversation(conv_id, db=db, current_user=user)
    return [m.get("delivery") for m in out["messages"]]


class TestInboxDeliveryTicks:
    @pytest.mark.asyncio
    async def test_each_whatsapp_reply_gets_its_own_status(self):
        user_id, conv_id, _ = await _seed()
        try:
            assert await _deliveries(user_id, conv_id) == [
                None,          # sin fila en messages (plática vieja): sin palomitas
                None,          # lo que escribió el cliente
                "read",        # el primer "¡Gracias!" se emparejó con su propia fila
                None,
                "delivered",   # el segundo "¡Gracias!" con la suya, no con la del primero
                None,          # por la web: Meta no lo entrega, no lleva palomitas
                "failed",      # respuesta del dueño que no le llegó
            ]
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_meta_read_receipt_turns_the_ticks_blue(self):
        user_id, conv_id, wamid = await _seed()
        try:
            with patch("app.services.message_status_service.publish_conversation_event", AsyncMock()) as pub:
                async with AsyncSessionLocal() as db:
                    await apply_status_update(db, wamid, "read")
            pub.assert_awaited_once()  # el Inbox abierto se refresca solo
            assert (await _deliveries(user_id, conv_id))[4] == "read"
        finally:
            await _cleanup(user_id)
