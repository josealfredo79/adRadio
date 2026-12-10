"""Real-DB tests for widget_order_service.py — the widget's own order state
machine (collecting_name → collecting_address → collecting_payment →
confirmed), independent of WhatsApp's inbound_pipeline.py state machine."""
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import delete, select

from app.database import AsyncSessionLocal, engine
from app.models.contact import Contact
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.product import Product
from app.models.user import User
from app.services.widget_order_service import NEEDS_CONTACT_REPLY, handle_widget_order
from tests.test_owner_notify import central_wa


async def _seed_user(**overrides):
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        user = User(email=f"{uuid.uuid4()}@test.com", password_hash="x", **overrides)
        db.add(user)
        await db.commit()
        return user.id


async def _seed_contact(advertiser_id, **overrides):
    async with AsyncSessionLocal() as db:
        contact = Contact(
            advertiser_id=advertiser_id, name="Ana Torres", phone="+525511112222", **overrides
        )
        db.add(contact)
        await db.commit()
        return contact.id


async def _seed_product(advertiser_id, **overrides):
    overrides.setdefault("name", "Pizza Pepperoni")
    overrides.setdefault("active", True)
    async with AsyncSessionLocal() as db:
        product = Product(advertiser_id=advertiser_id, **overrides)
        db.add(product)
        await db.commit()
        return product.id


async def _cleanup(user_ids):
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        order_ids = (
            await db.execute(select(Order.id).where(Order.advertiser_id.in_(user_ids)))
        ).scalars().all()
        if order_ids:
            await db.execute(delete(OrderItem).where(OrderItem.order_id.in_(order_ids)))
        await db.execute(delete(Order).where(Order.advertiser_id.in_(user_ids)))
        await db.execute(delete(Product).where(Product.advertiser_id.in_(user_ids)))
        await db.execute(delete(Contact).where(Contact.advertiser_id.in_(user_ids)))
        await db.execute(delete(User).where(User.id.in_(user_ids)))
        await db.commit()
    await engine.dispose()


class TestHandleWidgetOrder:
    @pytest.mark.asyncio
    async def test_no_order_intent_returns_none(self):
        user_id = await _seed_user()
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                reply = await handle_widget_order(db, user, None, "¿cuál es su horario?")
            assert reply is None
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_order_intent_without_contact_invites_to_leave_data(self):
        user_id = await _seed_user()
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                reply = await handle_widget_order(db, user, None, "quiero pedir 2 pizzas")
            assert reply == NEEDS_CONTACT_REPLY
            async with AsyncSessionLocal() as db:
                count = (await db.execute(select(Order).where(Order.advertiser_id == user_id))).scalars().all()
            assert count == []  # no Order created without a contact to attach it to
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_order_intent_with_contact_starts_order(self):
        user_id = await _seed_user()
        contact_id = await _seed_contact(user_id)
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                contact = await db.get(Contact, contact_id)
                reply = await handle_widget_order(db, user, contact, "quiero pedir 2 pizzas de pepperoni")
            assert "nombre" in reply.lower()

            async with AsyncSessionLocal() as db:
                order = (
                    (await db.execute(select(Order).where(Order.advertiser_id == user_id))).scalars().first()
                )
            assert order.state == "collecting_name"
            assert order.items_raw == "quiero pedir 2 pizzas de pepperoni"
            assert order.contact_id == contact_id
            assert order.order_number == 1
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_full_state_progression_to_confirmed(self):
        user_id = await _seed_user(business_name="Tacos El Primo", delivers_home=True)
        contact_id = await _seed_contact(user_id)
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                contact = await db.get(Contact, contact_id)
                await handle_widget_order(db, user, contact, "quiero pedir 2 pizzas")

            with patch("app.core.email.send_new_order_email", new_callable=AsyncMock) as mock_email:
                async with AsyncSessionLocal() as db:
                    user = await db.get(User, user_id)
                    contact = await db.get(Contact, contact_id)
                    reply1 = await handle_widget_order(db, user, contact, "Ana Torres")
                assert "dirección" in reply1.lower()

                async with AsyncSessionLocal() as db:
                    user = await db.get(User, user_id)
                    contact = await db.get(Contact, contact_id)
                    reply2 = await handle_widget_order(db, user, contact, "Calle Falsa 123")
                assert "pagar" in reply2.lower()

                async with AsyncSessionLocal() as db:
                    user = await db.get(User, user_id)
                    contact = await db.get(Contact, contact_id)
                    summary = await handle_widget_order(db, user, contact, "Efectivo")
                assert "¿Lo confirmo?" in summary and "Ana Torres" in summary and "Calle Falsa 123" in summary
                assert not mock_email.called  # nada sale antes del Sí

                async with AsyncSessionLocal() as db:
                    user = await db.get(User, user_id)
                    contact = await db.get(Contact, contact_id)
                    reply3 = await handle_widget_order(db, user, contact, "Sí, confírmalo")
                assert "enviado a tacos el primo" in reply3.lower() and "confirmado" not in reply3.lower()
                assert "#0001" in reply3

                # asyncio.create_task fires the email in the background — give it a tick
                import asyncio
                await asyncio.sleep(0.05)
                assert mock_email.called
                assert mock_email.call_args.kwargs["customer_phone"] == "+525511112222"
                assert mock_email.call_args.kwargs["payment_method"] == "Efectivo"

            async with AsyncSessionLocal() as db:
                order = (
                    (await db.execute(select(Order).where(Order.advertiser_id == user_id))).scalars().first()
                )
            assert order.state == "confirmed"
            assert order.customer_name == "Ana Torres"
            assert order.delivery_address == "Calle Falsa 123"
            assert order.payment_method == "Efectivo"
            assert order.confirmed_at is not None
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_pending_order_takes_priority_over_new_intent_detection(self):
        """Once an order is in progress, every message advances the state
        machine — 'quiero pedir X' never re-triggers detection (a second order)."""
        user_id = await _seed_user(delivers_home=True)
        contact_id = await _seed_contact(user_id)
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                contact = await db.get(Contact, contact_id)
                await handle_widget_order(db, user, contact, "quiero ordenar tacos")
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                contact = await db.get(Contact, contact_id)
                reply = await handle_widget_order(db, user, contact, "quiero pedir que me lo lleven a mi casa")
            # No arranca otro pedido, y una frase de pedido no se guarda como nombre.
            assert "nombre" in reply.lower()

            async with AsyncSessionLocal() as db:
                orders = (await db.execute(select(Order).where(Order.advertiser_id == user_id))).scalars().all()
            assert len(orders) == 1
            assert orders[0].customer_name is None and orders[0].state == "collecting_name"
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_notifies_owner_via_whatsapp(self):
        user_id = await _seed_user(whatsapp_number="+525500001111")
        contact_id = await _seed_contact(user_id)
        try:
            with patch("app.core.email.send_new_order_email", new_callable=AsyncMock), \
                 central_wa() as mock_wa:
                mock_wa.return_value = ("wamid.x", None)
                async with AsyncSessionLocal() as db:
                    user = await db.get(User, user_id)
                    contact = await db.get(Contact, contact_id)
                    await handle_widget_order(db, user, contact, "quiero pedir 1 pizza")
                async with AsyncSessionLocal() as db:
                    user = await db.get(User, user_id)
                    contact = await db.get(Contact, contact_id)
                    await handle_widget_order(db, user, contact, "Ana")
                async with AsyncSessionLocal() as db:
                    user = await db.get(User, user_id)
                    contact = await db.get(Contact, contact_id)
                    await handle_widget_order(db, user, contact, "Calle Falsa 123")
                async with AsyncSessionLocal() as db:
                    user = await db.get(User, user_id)
                    contact = await db.get(Contact, contact_id)
                    await handle_widget_order(db, user, contact, "Efectivo")
                async with AsyncSessionLocal() as db:
                    user = await db.get(User, user_id)
                    contact = await db.get(Contact, contact_id)
                    await handle_widget_order(db, user, contact, "Sí")

                import asyncio
                await asyncio.sleep(0.05)
                mock_wa.assert_called_once()
                assert mock_wa.call_args.args[0] == "+525500001111"
        finally:
            await _cleanup([user_id])


class TestOrderItemMatching:
    @pytest.mark.asyncio
    async def test_start_creates_order_items_for_matched_products(self):
        user_id = await _seed_user()
        contact_id = await _seed_contact(user_id)
        product_id = await _seed_product(user_id, name="Pizza Pepperoni")
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                contact = await db.get(Contact, contact_id)
                await handle_widget_order(db, user, contact, "quiero pedir 2 pizzas de pepperoni")

            async with AsyncSessionLocal() as db:
                order = (
                    (await db.execute(select(Order).where(Order.advertiser_id == user_id))).scalars().first()
                )
                items = (
                    (await db.execute(select(OrderItem).where(OrderItem.order_id == order.id))).scalars().all()
                )
            assert len(items) == 1
            assert items[0].product_id == product_id
            assert items[0].product_name_snapshot == "Pizza Pepperoni"
            assert items[0].quantity == 2
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_start_creates_no_order_items_when_nothing_matches(self):
        user_id = await _seed_user()
        contact_id = await _seed_contact(user_id)
        await _seed_product(user_id, name="Pizza Pepperoni")
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                contact = await db.get(Contact, contact_id)
                await handle_widget_order(db, user, contact, "quiero pedir un corte de cabello")

            async with AsyncSessionLocal() as db:
                order = (
                    (await db.execute(select(Order).where(Order.advertiser_id == user_id))).scalars().first()
                )
                items = (
                    (await db.execute(select(OrderItem).where(OrderItem.order_id == order.id))).scalars().all()
                )
            assert items == []
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_start_ignores_inactive_products(self):
        user_id = await _seed_user()
        contact_id = await _seed_contact(user_id)
        await _seed_product(user_id, name="Pizza Pepperoni", active=False)
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                contact = await db.get(Contact, contact_id)
                await handle_widget_order(db, user, contact, "quiero pedir una pizza de pepperoni")

            async with AsyncSessionLocal() as db:
                order = (
                    (await db.execute(select(Order).where(Order.advertiser_id == user_id))).scalars().first()
                )
                items = (
                    (await db.execute(select(OrderItem).where(OrderItem.order_id == order.id))).scalars().all()
                )
            assert items == []
        finally:
            await _cleanup([user_id])


class TestStalePendingOrder:
    """Un pedido a medias abandonado no debe "comerse" el siguiente mensaje —
    bug visto 2026-10-01 en el portal del cliente: "Me interesa la promo" se
    guardó como dirección de entrega de un pedido viejo."""

    async def _seed_pending(self, user_id, contact_id, age):
        from datetime import datetime, timezone
        async with AsyncSessionLocal() as db:
            order = Order(
                advertiser_id=user_id, contact_id=contact_id, order_number=1,
                state="collecting_address", items_raw="Aceite para barba",
                created_at=datetime.now(timezone.utc) - age,
            )
            db.add(order)
            await db.commit()
            return order.id

    @pytest.mark.asyncio
    async def test_stale_order_is_not_resumed(self):
        from datetime import timedelta
        user_id = await _seed_user()
        try:
            contact_id = await _seed_contact(user_id)
            order_id = await self._seed_pending(user_id, contact_id, timedelta(days=3))
            with patch("app.services.widget_order_service.detect_order_intent", return_value=False):
                async with AsyncSessionLocal() as db:
                    user = await db.get(User, user_id)
                    contact = await db.get(Contact, contact_id)
                    reply = await handle_widget_order(db, user, contact, "Me interesa la promo del viernes")
            assert reply is None
            async with AsyncSessionLocal() as db:
                order = await db.get(Order, order_id)
                assert order.state == "collecting_address"
                assert order.delivery_address is None
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_recent_order_is_still_resumed(self):
        from datetime import timedelta
        user_id = await _seed_user()
        try:
            contact_id = await _seed_contact(user_id)
            order_id = await self._seed_pending(user_id, contact_id, timedelta(minutes=10))
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                contact = await db.get(Contact, contact_id)
                reply = await handle_widget_order(db, user, contact, "Calle Reforma 123")
            assert reply is not None and "pagar" in reply
            async with AsyncSessionLocal() as db:
                order = await db.get(Order, order_id)
                assert order.delivery_address == "Calle Reforma 123"
                assert order.state == "collecting_payment"
        finally:
            await _cleanup([user_id])


async def _say(user_id, contact_id, text):
    async with AsyncSessionLocal() as db:
        user = await db.get(User, user_id)
        contact = await db.get(Contact, contact_id)
        return await handle_widget_order(db, user, contact, text)


async def _only_order(user_id):
    async with AsyncSessionLocal() as db:
        [order] = (await db.execute(select(Order).where(Order.advertiser_id == user_id))).scalars().all()
        return order


async def _buttons(user_id, contact_id):
    from app.services.widget_order_service import order_quick_replies

    async with AsyncSessionLocal() as db:
        user = await db.get(User, user_id)
        contact = await db.get(Contact, contact_id)
        return await order_quick_replies(db, user, contact)


class TestFallbackDoesNotTakeAnything:
    """Simulación con modelos reales 2026-12-09: sin IA (cuota agotada) el
    respaldo creó un pedido con nombre "mejor que sean 2 micas", pago "Sí" y
    sin preguntar "¿Lo confirmo?"."""

    @pytest.mark.asyncio
    async def test_the_simulated_conversation_no_longer_sends_garbage(self):
        user_id = await _seed_user(business_name="Cel Mixteca")
        contact_id = await _seed_contact(user_id)
        await _seed_product(user_id, name="Mica", price=80)
        try:
            with patch("app.services.widget_order_service._notify_owner", new_callable=AsyncMock) as notify:
                await _say(user_id, contact_id, "quiero apartar una mica")
                reply = await _say(user_id, contact_id, "mejor que sean 2 micas")
                assert "nombre" in reply.lower() and "cancelar" in reply
                assert (await _only_order(user_id)).customer_name is None
                reply = await _say(user_id, contact_id, "Sí")
                assert "nombre" in reply.lower()
                assert (await _buttons(user_id, contact_id))[0] == [{"label": "Ana Torres", "value": "Ana Torres"}]

                reply = await _say(user_id, contact_id, "Ana Torres")
                assert "pagar" in reply
                buttons, confirm = await _buttons(user_id, contact_id)
                assert [b["value"] for b in buttons] == ["Efectivo", "Tarjeta", "Transferencia"] and not confirm
                reply = await _say(user_id, contact_id, "Sí")
                assert "Efectivo" in reply and (await _only_order(user_id)).payment_method is None

                reply = await _say(user_id, contact_id, "en efectivo porfa")
                assert reply.endswith("¿Lo confirmo?") and "Ana Torres" in reply and "Efectivo" in reply
                assert "$80" in reply  # total con el precio del catálogo
                assert (await _buttons(user_id, contact_id)) == ([], True)
                assert (await _only_order(user_id)).state == "confirming"
                notify.assert_not_called()

                reply = await _say(user_id, contact_id, "¿a qué hora abren?")
                assert "¿Lo confirmo?" in reply and (await _only_order(user_id)).state == "confirming"

                reply = await _say(user_id, contact_id, "No, gracias")
            order = await _only_order(user_id)
            assert order.state == "cancelled" and order.confirmed_at is None
            notify.assert_not_called()
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_yes_sends_it_once(self):
        user_id = await _seed_user()
        contact_id = await _seed_contact(user_id)
        try:
            with patch("app.services.widget_order_service._notify_owner", new_callable=AsyncMock) as notify:
                for text in ("quiero pedir 2 tacos", "Ana", "Tarjeta"):
                    await _say(user_id, contact_id, text)
                reply = await _say(user_id, contact_id, "Sí, confírmalo")
                assert "#0001 enviado" in reply
                # Un Sí de más: no hay otro pedido ni otro aviso, solo "ya está enviado".
                assert "#0001 ya está enviado" in await _say(user_id, contact_id, "Sí, confírmalo")
            order = await _only_order(user_id)
            assert order.state == "confirmed" and order.payment_method == "Tarjeta"
            notify.assert_awaited_once()
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_vague_order_asks_what_with_product_buttons(self):
        user_id = await _seed_user()
        contact_id = await _seed_contact(user_id)
        await _seed_product(user_id, name="Pizza Pepperoni")
        try:
            reply = await _say(user_id, contact_id, "quiero hacer un pedido")
            assert "qué te gustaría pedir" in reply.lower()
            order = await _only_order(user_id)
            assert order.state == "collecting_items" and order.items_raw is None
            buttons, _ = await _buttons(user_id, contact_id)
            assert buttons == [{"label": "Pizza Pepperoni", "value": "Pizza Pepperoni"}]

            assert "qué te gustaría" in (await _say(user_id, contact_id, "sí")).lower()
            reply = await _say(user_id, contact_id, "Pizza Pepperoni")
            assert "nombre" in reply.lower()
            order = await _only_order(user_id)
            assert order.items_raw == "Pizza Pepperoni" and order.state == "collecting_name"
            async with AsyncSessionLocal() as db:
                items = (await db.execute(select(OrderItem).where(OrderItem.order_id == order.id))).scalars().all()
            assert [i.product_name_snapshot for i in items] == ["Pizza Pepperoni"]
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_cancel_at_any_step(self):
        user_id = await _seed_user()
        contact_id = await _seed_contact(user_id)
        try:
            await _say(user_id, contact_id, "quiero pedir 2 tacos")
            reply = await _say(user_id, contact_id, "cancelar")
            assert "cancelé" in reply
            assert (await _only_order(user_id)).state == "cancelled"
            assert await _say(user_id, contact_id, "Ana") is None
        finally:
            await _cleanup([user_id])

    def test_names(self):
        from app.services.widget_order_service import _looks_like_name

        for ok in ("Ana", "Ana Torres", "José Ñúñez", "María de los Ángeles"):
            assert _looks_like_name(ok), ok
        for bad in ("Sí", "ok", "mejor que sean 2 micas", "mejor que sean dos micas", "¿cuánto cuesta?",
                    "quiero pedir otra", "5512345678", "", "efectivo", "jaja", "jajaja", "Jejeje", "xD", "mmm",
                    "ahh", "jaja ok"):
            assert not _looks_like_name(bad), bad


class TestConfirmLock:
    @pytest.mark.asyncio
    async def test_two_yes_at_the_same_time_notify_the_owner_once(self):
        import asyncio

        user_id = await _seed_user()
        contact_id = await _seed_contact(user_id)
        try:
            for text in ("quiero pedir 2 tacos", "Ana", "Efectivo"):
                await _say(user_id, contact_id, text)
            with patch("app.services.widget_order_service._notify_owner", new_callable=AsyncMock) as notify:
                replies = await asyncio.gather(_say(user_id, contact_id, "Sí"), _say(user_id, contact_id, "Sí"))
            # La otra petición ya no encuentra pedido abierto (None) o ve que ya salió.
            assert sum("#0001 enviado" in (r or "") for r in replies) == 1
            notify.assert_awaited_once()
            assert (await _only_order(user_id)).state == "confirmed"
        finally:
            await _cleanup([user_id])
