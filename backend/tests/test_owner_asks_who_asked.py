"""El dueño pregunta "¿quién es?" sobre una pregunta de cliente pendiente
(owner_question_service.who_asked_reply) — BD real.

Caso real 2026-12-02: un cliente preguntó por un producto que no estaba en la
base de conocimiento; el dueño escribió "quien sera puedes darme detalles" sin
citar el aviso y el Copiloto le contestó "No hay ninguna cita agendada para hoy"."""
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import delete, select

from app.database import AsyncSessionLocal, engine
from app.models.contact import Contact
from app.models.owner_question import OwnerQuestion
from app.models.user import User
from app.services import owner_question_service as svc


async def _setup(hours_ago: float = 1, second: bool = False):
    await engine.dispose()
    owner_phone = f"+52155{uuid.uuid4().int % 10**8:08d}"
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        user = User(email=f"{uuid.uuid4()}@test.com", password_hash="x", business_name="CityCell",
                    whatsapp_number=owner_phone)
        db.add(user)
        await db.flush()
        ana = Contact(advertiser_id=user.id, name="Ana 👑", phone="+5215500000001")
        db.add(ana)
        await db.flush()
        q = OwnerQuestion(advertiser_id=user.id, contact_id=ana.id, customer_phone=ana.phone,
                          question="¿Tienen fundas de colores?", owner_wamid=f"wamid.{uuid.uuid4().hex}",
                          created_at=now - timedelta(hours=hours_ago))
        db.add(q)
        if second:
            luis = Contact(advertiser_id=user.id, name="Luis", phone="+5215500000002")
            db.add(luis)
            await db.flush()
            db.add(OwnerQuestion(advertiser_id=user.id, contact_id=luis.id, customer_phone=luis.phone,
                                 question="¿Abren el domingo?", owner_wamid=f"wamid.{uuid.uuid4().hex}",
                                 created_at=now - timedelta(minutes=5)))
        await db.commit()
        return user.id, owner_phone, q.id, q.owner_wamid


async def _cleanup(uid):
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        for model in (OwnerQuestion, Contact):
            await db.execute(delete(model).where(model.advertiser_id == uid))
        await db.execute(delete(User).where(User.id == uid))
        await db.commit()
    await engine.dispose()


async def _owner_says(owner_phone, text, context_wamid=None):
    """Lo que el dueño escribe al central. Devuelve (lo que le contestamos, Copiloto, envío al cliente)."""
    sent = AsyncMock(return_value=("wamid.x", None))
    copilot = AsyncMock()
    to_customer = AsyncMock(return_value=("wamid.c", None))
    with (
        patch.object(svc, "send_platform_text", sent),
        patch.object(svc, "send_whatsapp", to_customer),
        patch.object(svc, "_compose_customer_reply", AsyncMock(side_effect=lambda adv, q, a: a)),
        patch.object(svc, "learn_answer", AsyncMock()),
        patch.object(svc, "_answers_question", AsyncMock(return_value=False)),
        patch.object(svc, "publish_conversation_event", AsyncMock()),
        patch("app.services.catalog_reminder.catalog_reminder", AsyncMock(return_value=None)),
        patch("app.services.copilot_whatsapp_service.handle_owner_command", copilot),
        patch("app.services.copilot_whatsapp_service.has_open_builder", AsyncMock(return_value=False)),
        patch("app.services.copilot_whatsapp_service.has_pending_confirmation", AsyncMock(return_value=False)),
    ):
        async with AsyncSessionLocal() as db:
            await svc.handle_owner_message(db, from_number=owner_phone, text=text, context_wamid=context_wamid)
    replies = [c.args[1] for c in sent.await_args_list]
    return replies, copilot, to_customer


async def _status(qid):
    async with AsyncSessionLocal() as db:
        return (await db.execute(select(OwnerQuestion.status).where(OwnerQuestion.id == qid))).scalar_one()


class TestWhoAsked:
    async def test_the_real_message_gets_who_asked_not_appointments(self):
        uid, owner, qid, _ = await _setup()
        try:
            replies, copilot, to_customer = await _owner_says(owner, "quien sera puedes darme detalles")
            copilot.assert_not_awaited()
            to_customer.assert_not_awaited()
            assert len(replies) == 1
            r = replies[0]
            assert "Ana 👑" in r and "+5215500000001" in r
            assert "fundas de colores" in r
            assert "/app/inbox?buscar=5215500000001" in r
            assert "Puedes contestarle por aquí hasta" in r
            assert "escríbeme aquí la respuesta" in r
            assert await _status(qid) == "pending"  # sigue esperando su respuesta
        finally:
            await _cleanup(uid)

    async def test_quoting_the_notice_to_ask_who_is_never_sent_to_the_customer(self):
        uid, owner, qid, wamid = await _setup()
        try:
            replies, _, to_customer = await _owner_says(owner, "¿Quién es?", context_wamid=wamid)
            to_customer.assert_not_awaited()
            assert "Ana 👑" in replies[0]
            assert await _status(qid) == "pending"
        finally:
            await _cleanup(uid)

    async def test_a_quoted_real_answer_that_says_detalles_still_reaches_the_customer(self):
        uid, owner, qid, wamid = await _setup()
        try:
            answer = "Sí tenemos, a $250, pásate a la tienda y te damos más detalles del modelo"
            _, _, to_customer = await _owner_says(owner, answer, context_wamid=wamid)
            to_customer.assert_awaited_once()
            assert to_customer.await_args.args[1] == answer
            assert await _status(qid) == "answered"
        finally:
            await _cleanup(uid)

    @pytest.mark.parametrize("text", ["¿quién tiene cita mañana?", "dame detalles de la campaña",
                                      "¿cuántas ventas hice hoy?"])
    async def test_copilot_questions_still_go_to_the_copilot(self, text):
        uid, owner, qid, _ = await _setup()
        try:
            _, copilot, to_customer = await _owner_says(owner, text)
            copilot.assert_awaited_once()
            to_customer.assert_not_awaited()
            assert await _status(qid) == "pending"
        finally:
            await _cleanup(uid)

    async def test_after_24_hours_it_says_to_write_directly(self):
        uid, owner, _, _ = await _setup(hours_ago=30)
        try:
            replies, _, _ = await _owner_says(owner, "¿quién es?")
            assert "Ya pasaron 24 horas" in replies[0]
            assert "escríbele tú directo" in replies[0]
        finally:
            await _cleanup(uid)

    async def test_several_pending_lists_them_newest_first(self):
        uid, owner, _, _ = await _setup(second=True)
        try:
            replies, _, _ = await _owner_says(owner, "¿quién me escribió?")
            r = replies[0]
            assert r.startswith("Tienes 2 preguntas")
            assert r.index("Luis") < r.index("Ana")
            assert "mantén presionado su aviso" in r
        finally:
            await _cleanup(uid)
