"""Real-DB, no-mocks-of-business-logic tests for the catalog Q&A feature —
confirms handle_catalog_query works against real seeded Products, and that
the new additive branches in inbound_pipeline.py (WhatsApp) and widget.py
route to it correctly, before appointment/order, without disturbing those
existing flows."""
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import delete, select
from starlette.requests import Request

from app.api.v1.widget import widget_chat
from app.config import settings
from app.core.redis import close_redis
from app.database import AsyncSessionLocal, engine
from app.models.contact import Contact
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.product import Product
from app.models.user import User
from app.services.catalog_service import handle_catalog_query
from app.services.inbound_pipeline import InboundMessage, process_inbound_message

PHONE = "+525511117777"


def _request() -> Request:
    scope = {
        "type": "http", "method": "POST", "path": "/api/v1/widget/chat/x", "headers": [],
        "client": (f"test-{uuid.uuid4()}", 123), "query_string": b"",
    }
    return Request(scope)


async def _seed_advertiser_and_contact(**user_overrides):
    await engine.dispose()
    await close_redis()
    async with AsyncSessionLocal() as db:
        user = User(email=f"{uuid.uuid4()}@test.com", password_hash="x", **user_overrides)
        db.add(user)
        await db.flush()
        contact = Contact(advertiser_id=user.id, name="Luis", phone=PHONE, source="landing")
        db.add(contact)
        await db.commit()
        return user.id, contact.id


async def _cleanup(user_ids):
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        await db.execute(delete(Message).where(Message.advertiser_id.in_(user_ids)))
        await db.execute(delete(Conversation).where(Conversation.advertiser_id.in_(user_ids)))
        await db.execute(delete(Contact).where(Contact.advertiser_id.in_(user_ids)))
        await db.execute(delete(Product).where(Product.advertiser_id.in_(user_ids)))
        await db.execute(delete(User).where(User.id.in_(user_ids)))
        await db.commit()
    await engine.dispose()
    await close_redis()


async def _send_whatsapp(advertiser, text):
    send = AsyncMock(return_value=(f"wamid.fake-{uuid.uuid4()}", None))
    async with AsyncSessionLocal() as db:
        msg = InboundMessage(advertiser=advertiser, from_number=PHONE, body_text=text)
        result = await process_inbound_message(db, msg, send=send, send_owner=send)
    return result, send


class TestHandleCatalogQueryService:
    @pytest.mark.asyncio
    async def test_returns_none_when_message_is_not_a_catalog_request(self):
        user_id, _ = await _seed_advertiser_and_contact()
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                reply = await handle_catalog_query(db, user, "hola buenas tardes")
            assert reply is None
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_lists_active_products_grouped_by_category(self):
        user_id, _ = await _seed_advertiser_and_contact()
        try:
            async with AsyncSessionLocal() as db:
                db.add(Product(advertiser_id=user_id, name="Taco al pastor", price=25, category="Comida", active=True))
                db.add(Product(advertiser_id=user_id, name="Refresco", price=20, category="Bebidas", active=True))
                db.add(Product(advertiser_id=user_id, name="Descontinuado", price=99, active=False))
                await db.commit()

            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                reply = await handle_catalog_query(db, user, "¿qué venden?")
            assert reply is not None
            assert "Taco al pastor" in reply
            assert "Refresco" in reply
            assert "Descontinuado" not in reply
            assert "Comida" in reply
            assert "Bebidas" in reply
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_no_products_yields_fallback_reply_not_none(self):
        user_id, _ = await _seed_advertiser_and_contact()
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                reply = await handle_catalog_query(db, user, "muéstrame el catálogo")
            assert reply is not None
            assert "no tenemos un catálogo" in reply.lower()
        finally:
            await _cleanup([user_id])


class TestCatalogViaWhatsApp:
    @pytest.mark.asyncio
    async def test_catalog_question_replies_with_products_and_creates_no_order_or_appointment(self):
        user_id, _contact_id = await _seed_advertiser_and_contact()
        try:
            async with AsyncSessionLocal() as db:
                db.add(Product(advertiser_id=user_id, name="Pastel de chocolate", price=250, active=True))
                await db.commit()
                advertiser = await db.get(User, user_id)

            result, send = await _send_whatsapp(advertiser, "¿qué productos tienen?")
            assert result == {"message": "ok"}
            reply_text = send.call_args.args[1]
            assert "Pastel de chocolate" in reply_text

            from app.models.order import Order
            async with AsyncSessionLocal() as db:
                orders = (await db.execute(delete(Order).where(Order.advertiser_id == user_id).returning(Order.id))).all()
                await db.commit()
            assert orders == []  # confirms the catalog branch never touched Order at all
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_real_order_message_is_unaffected_by_the_new_catalog_branch(self):
        """Regression guard: adding the catalog branch before the order
        state machine must not swallow a genuine order-intent message."""
        user_id, _contact_id = await _seed_advertiser_and_contact()
        try:
            async with AsyncSessionLocal() as db:
                advertiser = await db.get(User, user_id)
            result, send = await _send_whatsapp(advertiser, "quiero pedir 2 pizzas")
            assert result == {"message": "ok"}
            reply_text = send.call_args.args[1].lower()
            # WhatsApp's order flow starts with the pending_confirmation Sí/No
            # gate (unlike the widget's, which skips straight to collecting_name)
            assert "responde" in reply_text and ("sí" in reply_text or "si" in reply_text)
        finally:
            await _cleanup([user_id])


class TestCatalogViaWidget:
    @pytest.mark.asyncio
    async def test_catalog_question_is_routed_before_rag(self):
        user_id, _ = await _seed_advertiser_and_contact()
        try:
            async with AsyncSessionLocal() as db:
                db.add(Product(advertiser_id=user_id, name="Corte de cabello", price=150, active=True))
                await db.commit()

            with patch("app.services.rag_service.answer_with_rag", new_callable=AsyncMock) as mock_rag:
                async with AsyncSessionLocal() as db:
                    out = await widget_chat(
                        request=_request(), advertiser_id=user_id,
                        body={"message": "¿tienen catálogo?"}, db=db, redis=None,
                    )
            assert "Corte de cabello" in out["reply"]
            mock_rag.assert_not_called()
        finally:
            await _cleanup([user_id])


class TestCatalogWebManyProducts:
    """2026-12-11: con 100 productos el chat web escribía los 100 (cada uno con
    su link largo) y solo salían 5 tarjetas. Ahora 5 tarjetas y un botón a la
    página con el catálogo completo; precios sin ".00"."""

    @pytest.mark.asyncio
    async def test_many_products_show_five_and_link_to_full_catalog(self):
        user_id, _ = await _seed_advertiser_and_contact(slug=f"tienda-{uuid.uuid4().hex[:8]}")
        try:
            async with AsyncSessionLocal() as db:
                for n in range(12):
                    db.add(Product(advertiser_id=user_id, name=f"Funda {n:02d}", price=120, active=True,
                                   photo_url="https://x/f.jpg" if n == 11 else None))
                await db.commit()

            with patch("app.services.rag_service.answer_with_rag", new_callable=AsyncMock) as mock_rag:
                async with AsyncSessionLocal() as db:
                    out = await widget_chat(
                        request=_request(), advertiser_id=user_id,
                        body={"message": "¿qué productos tienen?"}, db=db, redis=None,
                    )
            mock_rag.assert_not_called()
            assert "12 productos" in out["reply"]
            assert out["reply"].count("/p/") == 5
            assert len(out["cards"]) == 5
            # El que tiene foto va primero aunque por nombre sería el último.
            assert out["cards"][0]["name"] == "Funda 11"
            assert "$120" in out["reply"] and "$120.00" not in out["reply"]
            async with AsyncSessionLocal() as db:
                slug = (await db.get(User, user_id)).slug
            assert out["catalog_url"] == f"/sitio/{slug}#catalogo"
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_few_products_show_all_without_button(self):
        user_id, _ = await _seed_advertiser_and_contact(slug=f"tienda-{uuid.uuid4().hex[:8]}")
        try:
            async with AsyncSessionLocal() as db:
                db.add(Product(advertiser_id=user_id, name="Cargador marca", price=120, active=True))
                await db.commit()

            with patch("app.services.rag_service.answer_with_rag", new_callable=AsyncMock):
                async with AsyncSessionLocal() as db:
                    out = await widget_chat(
                        request=_request(), advertiser_id=user_id,
                        body={"message": "¿qué productos tienen?"}, db=db, redis=None,
                    )
            assert "Cargador marca — $120\n" in out["reply"]
            assert len(out["cards"]) == 1
            assert out["catalog_url"] is None
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_many_products_without_page_has_no_button(self):
        user_id, _ = await _seed_advertiser_and_contact()
        try:
            async with AsyncSessionLocal() as db:
                for n in range(8):
                    db.add(Product(advertiser_id=user_id, name=f"Mica {n}", price=50, active=True))
                await db.commit()

            with patch("app.services.rag_service.answer_with_rag", new_callable=AsyncMock):
                async with AsyncSessionLocal() as db:
                    out = await widget_chat(
                        request=_request(), advertiser_id=user_id,
                        body={"message": "¿qué venden?"}, db=db, redis=None,
                    )
            assert len(out["cards"]) == 5
            assert out["catalog_url"] is None
        finally:
            await _cleanup([user_id])


class TestWidgetAgentCatalogCards:
    """Prueba real CityCell 13-dic: el cliente identificado preguntó "¿qué
    productos tienen?", la IA contestó con sus palabras ("Redmi Note modelo
    15…") y solo salió la tarjeta del cargador (el único nombre que escribió
    igual). Ahora salen las tarjetas de los productos reales."""

    async def _ask(self, user_id, contact_id, message, agent_text):
        from types import SimpleNamespace

        from app.services.portal_service import make_portal_token

        agent = AsyncMock(return_value=SimpleNamespace(text=agent_text, confirm=False))
        with patch("app.services.customer_agent.handle", agent):
            async with AsyncSessionLocal() as db:
                return await widget_chat(
                    request=_request(), advertiser_id=user_id,
                    body={"message": message, "portal_token": make_portal_token(contact_id)},
                    db=db, redis=None,
                )

    @pytest.mark.asyncio
    async def test_agent_catalog_answer_gets_every_product_card(self):
        user_id, contact_id = await _seed_advertiser_and_contact(slug=f"tienda-{uuid.uuid4().hex[:8]}")
        try:
            async with AsyncSessionLocal() as db:
                for name, price in (("Redmi Note 15", 15000), ("Poco X65", 3000), ("Cargador marca", 120)):
                    db.add(Product(advertiser_id=user_id, name=name, price=price, active=True))
                await db.commit()

            async with AsyncSessionLocal() as db:
                charger = (await db.execute(select(Product).where(
                    Product.advertiser_id == user_id, Product.name == "Cargador marca"))).scalar_one()
            out = await self._ask(user_id, contact_id, "que productos tiene??",
                                  "Tenemos el Redmi Note modelo 15, el Poco 65 y cargadores de marca a $120. "
                                  f"{settings.BASE_URL}/p/{user_id}/{charger.id}")
            assert sorted(c["name"] for c in out["cards"]) == ["Cargador marca", "Poco X65", "Redmi Note 15"]
            assert out["catalog_url"] is None
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_agent_catalog_answer_with_many_products_adds_button(self):
        user_id, contact_id = await _seed_advertiser_and_contact(slug=f"tienda-{uuid.uuid4().hex[:8]}")
        try:
            async with AsyncSessionLocal() as db:
                for n in range(9):
                    db.add(Product(advertiser_id=user_id, name=f"Funda {n}", price=80, active=True))
                await db.commit()

            out = await self._ask(user_id, contact_id, "¿Qué venden?", "Vendemos fundas de muchos modelos.")
            assert len(out["cards"]) == 5
            assert out["catalog_url"] and out["catalog_url"].endswith("#catalogo")
        finally:
            await _cleanup([user_id])
