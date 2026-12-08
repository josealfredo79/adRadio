"""Contacto "proveedor" — una prueba por caso de docs/specs/2026-12-08-contacto-proveedor.md.

Base y Redis reales; Meta (envío de WhatsApp) e IA simulados."""
import uuid
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import redis.asyncio as aioredis
from sqlalchemy import delete, select

from app.api.v1.contacts import update_contact
from app.config import settings
from app.database import AsyncSessionLocal, engine
from app.models.campaign import Campaign
from app.models.contact import Contact
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.user import User
from app.schemas.contact import ContactUpdate
from app.services import coexistence_service as coex
from app.services import supplier_service
from app.services.campaign_reach import recipients_query
from app.services.inbound_pipeline import InboundMessage, process_inbound_message
from tests.test_coexistence import _echo
from tests.test_followup import NOON, _World
from tests.test_followup import _seed as _seed_followup


async def _seed(roles=(None,), **user_kw):
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        user = User(email=f"{uuid.uuid4()}@test.com", password_hash="x", business_name="CityCell",
                    phone="+5219531110000", **user_kw)
        db.add(user)
        await db.flush()
        ids = []
        for i, role in enumerate(roles):
            c = Contact(advertiser_id=user.id, name=f"Contacto {i}", phone=f"+52195300000{i:02d}", contact_role=role)
            db.add(c)
            await db.flush()
            ids.append(c.id)
        await db.commit()
        return user.id, ids


async def _cleanup(user_id):
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        for model in (Message, Conversation, Campaign, Contact):
            await db.execute(delete(model).where(model.advertiser_id == user_id))
        await db.execute(delete(User).where(User.id == user_id))
        await db.commit()
    await engine.dispose()


def _pipeline_db(mock_db, contact):
    none = MagicMock()
    none.scalar_one_or_none.return_value = None
    found = MagicMock()
    found.scalar_one_or_none.return_value = contact
    # idempotencia, contacto, conversación escalada (no hay)
    mock_db.execute.side_effect = [none, found, none]


class TestBotStaysOut:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("role", ["supplier", "ask"])
    async def test_caso1_y_5_proveedor_o_por_confirmar_escribe_y_el_bot_no_contesta(self, mock_db, test_user, role):
        test_user.meta_coexistence = False
        contact = MagicMock(id="contact-1", contact_role=role)
        _pipeline_db(mock_db, contact)
        conv = MagicMock(messages=[])
        send = AsyncMock()
        notify = AsyncMock()
        with patch("app.services.web_conversation.open_conversation", AsyncMock(return_value=conv)), \
                patch("app.services.inbound_pipeline.publish_conversation_event", AsyncMock()), \
                patch("app.services.supplier_service.notify_supplier_message", notify), \
                patch("app.services.inbound_pipeline.answer_with_rag", new=AsyncMock()) as rag:
            out = await process_inbound_message(mock_db, InboundMessage(
                advertiser=test_user, from_number="+5219530000000", body_text="Ya llegó tu pedido de fundas",
                external_message_id="wamid.P1"), send=send, send_owner=send)
        assert out == {"message": "ok"}
        send.assert_not_called()
        rag.assert_not_called()
        assert mock_db.add.call_args.args[0].content == "Ya llegó tu pedido de fundas"  # queda en el Inbox
        assert conv.messages[-1] == {"role": "user", "content": "Ya llegó tu pedido de fundas"}
        notify.assert_awaited_once()


class TestOwnerMarksIt:
    @pytest.mark.asyncio
    async def test_caso2_y_3_marcar_proveedor_y_volver_a_cliente(self):
        user_id, [cid] = await _seed()
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                out = await update_contact(cid, ContactUpdate(contact_role="supplier"), db, user)
                assert out.contact_role == "supplier"
                out = await update_contact(cid, ContactUpdate(contact_role="customer"), db, user)
                assert out.contact_role is None
                # Otro cambio (etiquetas) no le quita la marca.
                await update_contact(cid, ContactUpdate(contact_role="supplier"), db, user)
                out = await update_contact(cid, ContactUpdate(tags=["mayoreo"]), db, user)
                assert out.contact_role == "supplier"
        finally:
            await _cleanup(user_id)

    def test_caso3_solo_acepta_proveedor_o_cliente(self):
        with pytest.raises(ValueError):
            ContactUpdate(contact_role="jefe")


class TestNoPromos:
    @pytest.mark.asyncio
    async def test_caso4_promo_no_va_a_proveedores_ni_por_confirmar(self):
        user_id, [cliente, proveedor, por_confirmar] = await _seed(roles=(None, "supplier", "ask"))
        try:
            async with AsyncSessionLocal() as db:
                camp = Campaign(advertiser_id=user_id, name="", type="promo", message_text="", segment={})
                got = {c.id for c in (await db.execute(recipients_query(camp))).scalars().all()}
                assert got == {cliente}
                # Ni eligiéndolo a mano.
                camp.segment = {"specific_contacts": [str(proveedor), str(por_confirmar)]}
                assert (await db.execute(recipients_query(camp))).scalars().all() == []
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_caso4_seguimiento_no_le_escribe_a_un_proveedor(self):
        user_id, ana = await _seed_followup()
        try:
            async with AsyncSessionLocal() as db:
                (await db.get(Contact, ana)).contact_role = "supplier"
                await db.commit()
            world = _World(push_contacts={ana})
            assert await world.run() == {"web": 0, "whatsapp": 0, "owner": 0}
            assert world.push.await_count == 0 and world.whatsapp.await_count == 0
            assert (await world.run(NOON + timedelta(days=4))) == {"web": 0, "whatsapp": 0, "owner": 0}
        finally:
            from tests.test_followup import _cleanup as _cleanup_followup
            await _cleanup_followup(user_id)


class TestOwnerWritesFirst:
    async def _contacts(self, user_id):
        async with AsyncSessionLocal() as db:
            return (await db.execute(select(Contact).where(Contact.advertiser_id == user_id))).scalars().all()

    async def _echo(self, user_id, to):
        async with AsyncSessionLocal() as db:
            user = await db.get(User, user_id)
            with patch("app.services.realtime.publish_conversation_event", AsyncMock()):
                await coex.handle_echoes(db, None, user, {"message_echoes": [_echo(to=to)]})

    @pytest.mark.asyncio
    async def test_caso5_dueno_escribe_primero_a_numero_nuevo_queda_por_confirmar(self):
        user_id, _ = await _seed(roles=(), meta_coexistence=True)
        try:
            await self._echo(user_id, "5219539998877")
            [contact] = await self._contacts(user_id)
            assert contact.contact_role == "ask"
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_caso6_si_ya_era_cliente_no_cambia(self):
        user_id, [cid] = await _seed(meta_coexistence=True)
        try:
            await self._echo(user_id, "5219530000000")
            [contact] = await self._contacts(user_id)
            assert contact.id == cid and contact.contact_role is None
        finally:
            await _cleanup(user_id)


class TestOwnerNotice:
    async def _clear(self, contact):
        r = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
        await r.delete(f"supplier_notice:{contact.id}")
        await r.aclose()

    @pytest.mark.asyncio
    async def test_caso7_sin_app_conectada_avisa_una_vez_por_hora(self):
        adv = MagicMock(meta_coexistence=False)
        contact = MagicMock(id=uuid.uuid4(), contact_role="supplier", phone="+5219530000000")
        contact.name = "Distribuidora Pérez"
        await self._clear(contact)
        try:
            with patch("app.services.owner_notify.notify_owner", AsyncMock(return_value="central")) as notify:
                assert await supplier_service.notify_supplier_message(adv, contact, "¿Te mando 20 fundas?") == "central"
                assert await supplier_service.notify_supplier_message(adv, contact, "¿sí o no?") is None
            assert notify.await_count == 1
            body = notify.await_args.args[1]
            assert "Distribuidora Pérez" in body and "¿Te mando 20 fundas?" in body
        finally:
            await self._clear(contact)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("coexistence", "role"), [(True, "supplier"), (False, "ask")])
    async def test_caso8_con_app_conectada_o_por_confirmar_no_avisa(self, coexistence, role):
        adv = MagicMock(meta_coexistence=coexistence)
        contact = MagicMock(id=uuid.uuid4(), contact_role=role)
        await self._clear(contact)
        with patch("app.services.owner_notify.notify_owner", AsyncMock()) as notify:
            assert await supplier_service.notify_supplier_message(adv, contact, "hola") is None
        notify.assert_not_called()

    @pytest.mark.asyncio
    async def test_caso7_sin_redis_no_avisa(self):
        adv = MagicMock(meta_coexistence=False)
        contact = MagicMock(id=uuid.uuid4(), contact_role="supplier")
        with patch("app.services.supplier_service.get_redis_optional", AsyncMock(return_value=None)), \
                patch("app.services.owner_notify.notify_owner", AsyncMock()) as notify:
            assert await supplier_service.notify_supplier_message(adv, contact, "hola") is None
        notify.assert_not_called()


class TestOwnCap:
    """revisor-dinero: los avisos de proveedor no gastan el tope de pedidos y citas."""

    @pytest.mark.asyncio
    async def test_caso7_avisos_de_proveedor_tienen_tope_propio_y_no_bloquean_pedidos(self):
        from app.services import owner_notify

        adv = MagicMock(id=uuid.uuid4(), meta_coexistence=False)
        contacts = [MagicMock(id=uuid.uuid4(), contact_role="supplier", phone="+5219530000000") for _ in range(12)]
        r = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
        keys = [f"supplier_notice:{c.id}" for c in contacts]
        keys += [owner_notify._key(adv, "supplier_notice"), owner_notify._key(adv)]
        await r.delete(*keys)
        send = AsyncMock(return_value=("wamid.x", None))
        try:
            with patch("app.services.owner_question_service.owner_number", return_value="+5219531110000"), \
                    patch("app.services.meta_service._connection", return_value=None), \
                    patch("app.services.platform_whatsapp.platform_enabled", return_value=True), \
                    patch("app.services.platform_whatsapp.send_platform_text", send):
                outs = [await supplier_service.notify_supplier_message(adv, c, "hola") for c in contacts]
                assert outs.count("central") == owner_notify.SUPPLIER_DAILY_CAP
                assert outs[-2:] == [None, None]
                # Sin mensaje de "ya te mandé N avisos".
                assert all(call.args[1].startswith("🚚") for call in send.await_args_list)
                # El aviso de un pedido sale igual: su contador no se tocó.
                assert await owner_notify.notify_owner(adv, "🛒 Pedido nuevo") == "central"
            assert await r.get(owner_notify._key(adv)) == "1"
        finally:
            await r.delete(*keys)
            await r.aclose()
