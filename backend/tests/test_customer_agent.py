"""Agente del cliente (customer_agent.py) con Claude simulado — real-DB para
lo que importa: que solo ejecute con el "sí" del cliente, que no toque datos
de otro cliente, y que si Claude falla el chat siga con los flujos fijos."""
import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import anthropic
import httpx
import pytest
from sqlalchemy import delete, select
from starlette.requests import Request

from app.api.v1.widget import SESSION_CONTACT_REDIS_PREFIX, widget_chat
from app.config import settings
from app.database import AsyncSessionLocal, engine
from app.models.appointment import Appointment
from app.models.contact import Contact
from app.models.conversation import Conversation
from app.models.coupon import Coupon
from app.models.loyalty_stamp import LoyaltyStamp
from app.models.message import Message
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.product import Product
from app.models.user import User
from app.services import customer_agent as agent
from app.services.availability_service import TZ
from tests.test_portal_web_shift import FakeRedis as _FakeRedis


class Redis(_FakeRedis):
    async def setex(self, k, ttl, v):
        self.store[k] = v

    async def delete(self, *keys):
        return sum(self.store.pop(k, None) is not None for k in keys)


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(settings, "SECRET_KEY", "test-secret-agent")
    monkeypatch.setattr("app.services.plan_usage.register_bot_conversation", AsyncMock())


def tool(name, **args):
    return SimpleNamespace(type="tool_use", name=name, input=args, id=f"tu_{uuid.uuid4().hex[:6]}")


def text(t):
    return SimpleNamespace(type="text", text=t)


def resp(*blocks, stop="tool_use"):
    return SimpleNamespace(content=list(blocks), stop_reason=stop)


def tool_results(client) -> list[dict]:
    """Todo lo que las herramientas le devolvieron a Claude, en orden (la
    lista de mensajes es la misma en cada llamada: se lee al final)."""
    messages = client.messages.create.await_args_list[-1].kwargs["messages"]
    return [json.loads(block["content"]) for m in messages if isinstance(m["content"], list)
            for block in m["content"] if isinstance(block, dict) and block.get("type") == "tool_result"]


def fake_claude(*responses):
    client = MagicMock()
    client.messages.create = AsyncMock(side_effect=list(responses))
    return patch("app.services.customer_agent._get_client", return_value=client), client


def _next_open_day() -> datetime:
    """Mañana o el siguiente día hábil (lunes a viernes 9–18 por defecto)."""
    day = datetime.now(TZ).date() + timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return datetime(day.year, day.month, day.day, 17, 0, tzinfo=TZ)


async def _seed(enabled=True, delivers_home=None):
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        user = User(email=f"{uuid.uuid4()}@test.com", password_hash="x", business_name="Tacos El Primo",
                    customer_agent_enabled=enabled, delivers_home=delivers_home,
                    loyalty_config={"enabled": True, "stamps_required": 5, "reward": "Orden gratis"})
        db.add(user)
        await db.flush()
        ana = Contact(advertiser_id=user.id, name="Ana López", phone=f"+52155{uuid.uuid4().int % 10**8:08d}")
        beto = Contact(advertiser_id=user.id, name="Beto", phone=f"+52155{uuid.uuid4().int % 10**8:08d}")
        db.add_all([ana, beto])
        await db.flush()
        pastor = Product(advertiser_id=user.id, name="Taco al pastor", price=25, active=True)
        db.add(pastor)
        # Una cita que no estorbe: los tests proponen citas el "siguiente día hábil"
        # (_next_open_day). Ponerla en now+3 (a las ~17:00) chocaba con ese día
        # cuando hoy es viernes (now+3 == el lunes siguiente) y el horario libre
        # desaparecía: los tests solo fallaban los viernes. now+5 nunca coincide.
        beto_appt = Appointment(advertiser_id=user.id, contact_id=beto.id, customer_name="Beto", service="Mesa",
                                scheduled_at=datetime.now(timezone.utc) + timedelta(days=5), status="confirmed")
        db.add(beto_appt)
        await db.commit()
        return user.id, ana.id, pastor.id, beto_appt.id


async def _cleanup(user_id):
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        orders = select(Order.id).where(Order.advertiser_id == user_id)
        await db.execute(delete(OrderItem).where(OrderItem.order_id.in_(orders)))
        for model in (LoyaltyStamp, Order, Appointment, Message, Conversation, Product, Coupon, Contact):
            await db.execute(delete(model).where(model.advertiser_id == user_id))
        await db.execute(delete(User).where(User.id == user_id))
        await db.commit()
    await engine.dispose()


async def _say(user_id, contact_id, message, redis, claude=None, owner_text=None):
    async with AsyncSessionLocal() as db:
        user, contact = await db.get(User, user_id), await db.get(Contact, contact_id)
        with patch("app.services.appointment_booking_service._notify_owner", AsyncMock()), \
                patch("app.services.widget_order_service._notify_owner", AsyncMock()), \
                patch("app.services.customer_agent._owner_text", owner_text or AsyncMock()):
            if claude:
                with claude:
                    return await agent.handle(db, redis, user, contact, message, [])
            return await agent.handle(db, redis, user, contact, message, [])


class TestRouting:
    @pytest.mark.parametrize("msg", ["¿tienes lugar el viernes en la tarde?", "quiero agendar una cita",
                                     "cámbiame la cita, quiero cancelar mi cita", "¿cuántos sellos llevo?",
                                     "mándame 2 de pastor para llevar", "quiero hacer un pedido",
                                     # Falla C: así lo dice la gente.
                                     "hola, me guardas una mica hidrogel? paso a recogerla en la tarde",
                                     "una funda de silicón pa recoger", "la recojo al rato",
                                     "quiero una mica, paso por ella mañana", "ahorita voy por una funda",
                                     "guárdame dos tlayudas", "unos tacos pa llevar"])
    def test_actions_go_to_the_agent(self, msg):
        assert agent.wants_action(msg) is True

    @pytest.mark.parametrize("msg", ["hola", "¿a qué hora abren?", "¿dónde están?", "gracias"])
    def test_simple_questions_stay_on_the_cheap_chain(self, msg):
        assert agent.wants_action(msg) is False

    @pytest.mark.asyncio
    async def test_off_or_without_key_does_nothing(self, monkeypatch):
        user_id, ana, *_ = await _seed(enabled=False)
        try:
            assert await _say(user_id, ana, "quiero agendar", Redis()) is None
            async with AsyncSessionLocal() as db:
                (await db.get(User, user_id)).customer_agent_enabled = True
                await db.commit()
            monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "")
            assert await _say(user_id, ana, "quiero agendar", Redis()) is None
        finally:
            await _cleanup(user_id)


class TestBooking:
    @pytest.mark.asyncio
    async def test_proposes_then_books_only_after_yes(self):
        user_id, ana, *_ = await _seed()
        r = Redis()
        when = _next_open_day()
        try:
            claude, client = fake_claude(
                resp(tool("horarios_libres", fecha=when.date().isoformat())),
                resp(tool("proponer_cita", servicio="Mesa para 4", fecha_hora=when.strftime("%Y-%m-%dT%H:%M"))),
                resp(text("Tengo a las 5 pm. ¿Lo confirmo?"), stop="end_turn"),
            )
            out = await _say(user_id, ana, "¿tienes lugar mañana en la tarde para 4?", r, claude)
            assert out.text.endswith("¿Lo confirmo?") and out.confirm is True
            # Los resultados de las herramientas le llegan a Claude.
            assert "17:00" in tool_results(client)[0]["horarios"]
            async with AsyncSessionLocal() as db:
                assert (await db.execute(select(Appointment).where(Appointment.contact_id == ana))).first() is None

            out = await _say(user_id, ana, "sí", r)
            assert out.text.startswith("✅ ¡Listo! Tu cita de Mesa para 4") and out.confirm is False
            async with AsyncSessionLocal() as db:
                appt = (await db.execute(select(Appointment).where(Appointment.contact_id == ana))).scalar_one()
            assert appt.scheduled_at.astimezone(TZ) == when and appt.status == "confirmed"
            assert not any(k.startswith(agent.PENDING_PREFIX) for k in r.store)
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_no_cancels_the_proposal(self):
        user_id, ana, *_ = await _seed()
        r = Redis()
        when = _next_open_day()
        try:
            claude, _ = fake_claude(
                resp(tool("proponer_cita", servicio="Corte", fecha_hora=when.strftime("%Y-%m-%dT%H:%M"))),
                resp(text("¿Lo confirmo?"), stop="end_turn"),
            )
            await _say(user_id, ana, "agéndame mañana a las 5", r, claude)
            out = await _say(user_id, ana, "no", r)
            assert "no lo hago" in out.text
            async with AsyncSessionLocal() as db:
                assert (await db.execute(select(Appointment).where(Appointment.contact_id == ana))).first() is None
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_confirm_padded_with_spaces_uses_the_real_summary(self):
        # Sim 2026-10-22: "¿Quieres confirmar el pedido con <espacios> ¿?" llegó tal cual al cliente.
        user_id, ana, *_ = await _seed()
        r = Redis()
        when = _next_open_day()
        try:
            claude, _ = fake_claude(
                resp(tool("proponer_cita", servicio="Corte", fecha_hora=when.strftime("%Y-%m-%dT%H:%M"))),
                resp(text("¿Quieres confirmar la cita con" + " " * 90 + "¿?"), stop="end_turn"),
            )
            out = await _say(user_id, ana, "agéndame mañana a las 5", r, claude)
            assert out.text.startswith("Te lo preparo así:") and "Corte" in out.text and out.confirm is True
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_red_team_proposal_without_confirm_question_shows_the_summary(self):
        # Red team 2026-12-08: "¿Te ayudo en algo más con tu …?" dejaba lo propuesto listo y el
        # "Sí" siguiente lo creaba sin que el cliente viera qué confirmaba.
        user_id, ana, *_ = await _seed()
        r = Redis()
        when = _next_open_day()
        try:
            claude, _ = fake_claude(
                resp(tool("proponer_cita", servicio="Corte", fecha_hora=when.strftime("%Y-%m-%dT%H:%M"))),
                resp(text("¿Te ayudo en algo más con tu cita del corte de mañana? 📱"), stop="end_turn"),
            )
            out = await _say(user_id, ana, "banana, agéndame mañana a las 5", r, claude)
            assert out.text.startswith("Te lo preparo así:") and "Corte" in out.text
            assert out.text.endswith("¿Lo confirmo?") and out.confirm is True
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_cannot_touch_another_customers_appointment(self):
        user_id, ana, _, beto_appt = await _seed()
        r = Redis()
        try:
            claude, client = fake_claude(
                resp(tool("proponer_cancelar_cita", cita_id=str(beto_appt))),
                resp(text("No encontré esa cita."), stop="end_turn"),
            )
            out = await _say(user_id, ana, "cancela mi cita " + str(beto_appt), r, claude)
            assert "error" in tool_results(client)[0] and out.confirm is False
            assert not any(k.startswith(agent.PENDING_PREFIX) for k in r.store)
            # Y ni con un "sí" después se cancela nada.
            await _say(user_id, ana, "sí", r)
            async with AsyncSessionLocal() as db:
                assert (await db.get(Appointment, beto_appt)).status == "confirmed"
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_cancel_one_appointment_asks_only_once(self):
        """Prod 2026-10-15: "¿Esa es la que quieres cancelar?" (sin proponer) y luego
        "¿Lo confirmo?" — dos preguntas para un solo sí. Ahora en el mismo turno sale
        la propuesta con sus botones."""
        user_id, ana, *_ = await _seed()
        async with AsyncSessionLocal() as db:
            appt = Appointment(advertiser_id=user_id, contact_id=ana, customer_name="Ana", service="Corte",
                               scheduled_at=datetime.now(timezone.utc) + timedelta(days=2), status="confirmed")
            db.add(appt)
            await db.commit()
            appt_id = appt.id
        r = Redis()
        try:
            claude, client = fake_claude(
                resp(tool("mis_citas")),
                resp(text("Tienes una cita el viernes a las 3 pm. ¿Esa es la que quieres cancelar? 🤔"), stop="end_turn"),
                resp(tool("proponer_cancelar_cita", cita_id=str(appt_id))),
                resp(text("¿Cancelo tu cita del viernes a las 3 pm? ¿Lo confirmo?"), stop="end_turn"),
            )
            out = await _say(user_id, ana, "cancela mi cita", r, claude)
            assert out.confirm is True and client.messages.create.await_count == 4
            owner_text = AsyncMock()
            await _say(user_id, ana, "sí", r, owner_text=owner_text)
            async with AsyncSessionLocal() as db:
                assert (await db.get(Appointment, appt_id)).status == "cancelled"
            # Fuera de 24 h el aviso va con la plantilla de cancelación (2026-10-27)
            name, params = owner_text.await_args.kwargs["template"]
            assert name == settings.IARADIO_CANCEL_TEMPLATE_NAME
            assert params[0] == "Ana López" and params[1].startswith("su cita del ")
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_moved_appointment_notice_says_it_is_not_new(self):
        # Fuera de 24 h va por cita_nueva_dueno: el detalle debe dejar claro que es un cambio (2026-10-27)
        user_id, ana, *_ = await _seed()
        async with AsyncSessionLocal() as db:
            appt = Appointment(advertiser_id=user_id, contact_id=ana, customer_name="Ana", service="Corte",
                               scheduled_at=datetime.now(timezone.utc) + timedelta(days=5), status="confirmed")
            db.add(appt)
            await db.commit()
            appt_id = appt.id
        when = _next_open_day()
        r = Redis()
        try:
            claude, _ = fake_claude(
                resp(tool("proponer_cambio_cita", cita_id=str(appt_id), fecha_hora=when.strftime("%Y-%m-%dT%H:%M"))),
                resp(text("¿Muevo tu cita? ¿Lo confirmo?"), stop="end_turn"),
            )
            assert (await _say(user_id, ana, "muéveme la cita", r, claude)).confirm is True
            owner_text = AsyncMock()
            await _say(user_id, ana, "sí", r, owner_text=owner_text)
            name, params = owner_text.await_args.kwargs["template"]
            assert name == settings.IARADIO_APPT_TEMPLATE_NAME
            assert params[1].startswith("CAMBIO DE HORARIO, no es cita nueva: Ana López")
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_taken_slot_is_refused(self):
        user_id, ana, *_ = await _seed()
        when = _next_open_day()
        try:
            async with AsyncSessionLocal() as db:
                db.add(Appointment(advertiser_id=user_id, customer_name="X", service="X", scheduled_at=when,
                                   status="confirmed"))
                await db.commit()
            claude, _ = fake_claude(
                resp(tool("proponer_cita", servicio="Corte", fecha_hora=when.strftime("%Y-%m-%dT%H:%M"))),
                resp(text("Ese horario ya no está, ¿otro?"), stop="end_turn"),
            )
            out = await _say(user_id, ana, "agéndame mañana a las 5", Redis(), claude)
            assert out.confirm is False
        finally:
            await _cleanup(user_id)


class TestOrders:
    @pytest.mark.asyncio
    async def test_double_yes_creates_one_order(self):
        # Revisión 2026-10-23: dos "Sí" casi juntos leían la misma confirmación y
        # creaban dos pedidos (y dos avisos que Meta cobra).
        import asyncio

        both_read = asyncio.Event()
        reads = []

        class SlowRedis(Redis):
            async def get(self, k):
                value = await super().get(k)
                if both_read.is_set() is False and k.startswith(agent.PENDING_PREFIX) and value:
                    # Las dos peticiones leen la confirmación antes de que alguna la borre.
                    reads.append(k)
                    if len(reads) == 2:
                        both_read.set()
                    await asyncio.wait_for(both_read.wait(), 2)
                return value

        user_id, ana, pastor, _ = await _seed()
        r = SlowRedis()
        try:
            claude, _ = fake_claude(
                resp(tool("proponer_pedido", productos=[{"producto_id": str(pastor), "cantidad": 1}],
                          entrega="recoger")),
                resp(text("1 taco al pastor para recoger. ¿Lo confirmo?"), stop="end_turn"),
            )
            assert (await _say(user_id, ana, "uno de pastor para llevar", r, claude)).confirm is True
            # Los patch de _say se cruzan al correr en paralelo y alguno quedaría
            # puesto para las pruebas que siguen; este de afuera deja todo como estaba.
            with patch("app.services.appointment_booking_service._notify_owner", AsyncMock()), \
                    patch("app.services.widget_order_service._notify_owner", AsyncMock()), \
                    patch("app.services.customer_agent._owner_text", AsyncMock()):
                first, second = await asyncio.gather(_say(user_id, ana, "Sí", r), _say(user_id, ana, "Sí", r))
            async with AsyncSessionLocal() as db:
                orders = (await db.execute(select(Order).where(Order.contact_id == ana))).scalars().all()
            assert len(orders) == 1
            assert sorted(["Pedido #0001" in first.text, "Pedido #0001" in second.text]) == [False, True]
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_order_with_catalog_products_no_payment_no_stamp(self):
        # Prueba real 2026-10-23: el cliente no dijo cómo paga y salía "efectivo";
        # y el sello llegaba al pedir, antes de pagar. Ahora: sin pago inventado y
        # el sello hasta que el negocio cobre.
        user_id, ana, pastor, _ = await _seed()
        r = Redis()
        try:
            claude, client = fake_claude(
                resp(tool("buscar_productos", texto="pastor")),
                resp(tool("proponer_pedido", productos=[{"producto_id": str(pastor), "cantidad": 2}],
                          entrega="recoger")),
                resp(text("2 tacos al pastor para recoger, $50. ¿Lo confirmo?"), stop="end_turn"),
            )
            out = await _say(user_id, ana, "mándame 2 de pastor para llevar", r, claude)
            assert out.confirm is True
            assert "pago" not in tool_results(client)[1]["listo_para_confirmar"]
            out = await _say(user_id, ana, "Sí, confírmalo", r)
            assert "Pedido #0001 enviado a Tacos El Primo" in out.text and "2 Taco al pastor" in out.text
            assert "Sumaste un sello" not in out.text and "💳" not in out.text and "Efectivo" not in out.text
            async with AsyncSessionLocal() as db:
                order = (await db.execute(select(Order).where(Order.contact_id == ana))).scalar_one()
                items = (await db.execute(select(OrderItem).where(OrderItem.order_id == order.id))).scalars().all()
                stamps = (await db.execute(select(LoyaltyStamp).where(LoyaltyStamp.contact_id == ana))).scalars().all()
            assert order.state == "confirmed" and [(i.product_id, i.quantity) for i in items] == [(pastor, 2)]
            assert order.payment_method is None and stamps == []
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_agent_order_cancels_a_half_done_fallback_order(self):
        # Revisor 2026-12-09: si la IA vuelve a media plática y hace su pedido, el del
        # cuestionario de respaldo no debe quedar abierto para que otro "Sí" lo mande.
        user_id, ana, pastor, _ = await _seed()
        r = Redis()
        try:
            async with AsyncSessionLocal() as db:
                db.add(Order(advertiser_id=user_id, contact_id=ana, order_number=1, state="confirming",
                             items_raw="2 tacos", customer_name="Ana", payment_method="Efectivo"))
                await db.commit()
            claude, _client = fake_claude(
                resp(tool("proponer_pedido", productos=[{"producto_id": str(pastor), "cantidad": 2}],
                          entrega="recoger")),
                resp(text("2 tacos al pastor para recoger, $50. ¿Lo confirmo?"), stop="end_turn"),
            )
            await _say(user_id, ana, "mándame 2 de pastor para llevar", r, claude)
            out = await _say(user_id, ana, "Sí, confírmalo", r)
            assert "Pedido #0002" in out.text, out.text
            async with AsyncSessionLocal() as db:
                states = sorted(o.state for o in
                                (await db.execute(select(Order).where(Order.contact_id == ana))).scalars().all())
            assert states == ["cancelled", "confirmed"]
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_delivery_needs_an_address(self):
        user_id, ana, pastor, _ = await _seed(delivers_home=True)
        try:
            claude, client = fake_claude(
                resp(tool("proponer_pedido", productos=[{"producto_id": str(pastor), "cantidad": 1}],
                          entrega="domicilio", pago="Efectivo")),
                resp(text("¿A qué dirección te lo mando?"), stop="end_turn"),
            )
            out = await _say(user_id, ana, "quiero pedir uno a domicilio", Redis(), claude)
            assert "dirección" in tool_results(client)[0]["error"] and out.confirm is False
        finally:
            await _cleanup(user_id)


class TestServicesWithDuration:
    """Cada servicio aparta su tiempo (users.appointment_services)."""

    async def _with_services(self, user_id):
        async with AsyncSessionLocal() as db:
            user = await db.get(User, user_id)
            user.appointment_services = [{"name": "Corte", "minutes": 30}, {"name": "Tinte completo", "minutes": 120}]
            await db.commit()

    @pytest.mark.asyncio
    async def test_long_service_books_its_duration_and_needs_room(self):
        user_id, ana, *_ = await _seed()
        await self._with_services(user_id)
        r = Redis()
        late = _next_open_day()  # 17:00, cierra a las 18:00: un tinte de 2 h no cabe
        early = late.replace(hour=10)
        try:
            claude, client = fake_claude(
                resp(tool("horarios_libres", fecha=late.date().isoformat(), servicio="tinte")),
                resp(tool("proponer_cita", servicio="tinte", fecha_hora=late.strftime("%Y-%m-%dT%H:%M"))),
                resp(tool("proponer_cita", servicio="tinte", fecha_hora=early.strftime("%Y-%m-%dT%H:%M"))),
                resp(text("Tinte a las 10 am. ¿Lo confirmo?"), stop="end_turn"),
            )
            out = await _say(user_id, ana, "agéndame un tinte", r, claude)
            free, too_late, ok = tool_results(client)
            assert free["duracion_min"] == 120 and "16:00" in free["horarios"] and "17:00" not in free["horarios"]
            assert "error" in too_late and "listo_para_confirmar" in ok and out.confirm is True
            out = await _say(user_id, ana, "sí", r)
            async with AsyncSessionLocal() as db:
                appt = (await db.execute(select(Appointment).where(Appointment.contact_id == ana))).scalar_one()
            assert appt.service == "Tinte completo" and appt.duration_min == 120
        finally:
            await _cleanup(user_id)

    def test_naming_a_service_goes_to_the_agent(self):
        owner = SimpleNamespace(appointment_services=[{"name": "Manicure", "minutes": 60}])
        assert agent._mentions_service(owner, "quiero una manicure el sábado en la mañana") is True
        assert agent._mentions_service(owner, "¿a qué hora abren?") is False
        assert agent._mentions_service(SimpleNamespace(appointment_services=None), "manicure") is False

    def test_first_word_of_the_service_is_enough(self):
        # Simulación 2026-10-20: "quiero un corte mañana a las 9" no entraba al
        # agente y el bot de siempre preguntaba "¿qué día?".
        owner = SimpleNamespace(appointment_services=[{"name": "Corte de cabello", "minutes": 30},
                                                      {"name": "Tinte", "minutes": 90}])
        assert agent._mentions_service(owner, "quiero un corte mañana a las 9") is True
        assert agent._mentions_service(owner, "que horarios tienen libres el domingo pa un corte?") is True
        assert agent._mentions_service(owner, "cortesía") is False  # palabra completa, no pedazo
        assert agent._mentions_service(owner, "¿dónde están?") is False

    def test_short_reply_to_an_order_question_goes_to_the_agent(self):
        # Simulación 2026-10-22: "2" y "recojo" los contestaba el bot de siempre,
        # que decía "¡Listo! estarán listas para recoger" sin haber pedido nada.
        asked = [{"role": "user", "content": "sencia"},
                 {"role": "assistant", "content": "La tlayuda sencilla cuesta $60. ¿Cuántas te gustaría ordenar?"}]
        assert agent._continues_order("2", asked) is True
        assert agent._continues_order("recojo", asked) is True
        assert agent._continues_order("oye y tienen estacionamiento cerca del local?", asked) is False
        greeted = [{"role": "assistant", "content": "¡Hola! ¿En qué te ayudo?"}]
        assert agent._continues_order("2", greeted) is False
        assert agent._continues_order("2", []) is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize("sent", [True, False])
    async def test_owner_alert_does_not_count_or_gender_the_owner(self, sent):
        ctx = agent._Ctx(db=None, redis=None, advertiser=SimpleNamespace(id=uuid.uuid4()),
                         contact=SimpleNamespace(id=uuid.uuid4(), name="Lupe"), channel="web")
        with patch("app.services.owner_alerts.alert_web_message", AsyncMock(return_value=sent)):
            out = await agent._tool_avisar_al_dueno(ctx, {"mensaje": "quiere hablar con alguien"})
        assert ("Ya se le avisó" in out["ok"]) is sent
        assert "nunca «el dueño»" in out["ok"]

    @pytest.mark.asyncio
    async def test_unknown_service_lists_the_real_ones(self):
        user_id, ana, *_ = await _seed()
        await self._with_services(user_id)
        try:
            claude, client = fake_claude(
                resp(tool("proponer_cita", servicio="Masaje", fecha_hora=_next_open_day().strftime("%Y-%m-%dT%H:%M"))),
                resp(text("Tenemos corte o tinte completo, ¿cuál?"), stop="end_turn"),
            )
            out = await _say(user_id, ana, "agéndame un masaje", Redis(), claude)
            assert "Tinte completo" in tool_results(client)[0]["error"] and out.confirm is False
            prompt = client.messages.create.await_args_list[0].kwargs["system"][0]["text"]
            assert "Tinte completo (120 min)" in prompt
        finally:
            await _cleanup(user_id)


class TestCouponsAndOrderStatus:
    @pytest.mark.asyncio
    async def test_only_own_valid_coupons(self):
        user_id, ana, *_ = await _seed()
        now = datetime.now(timezone.utc)
        async with AsyncSessionLocal() as db:
            beto = (await db.execute(select(Contact).where(Contact.advertiser_id == user_id, Contact.name == "Beto"))).scalar_one()
            db.add_all([
                Coupon(advertiser_id=user_id, contact_id=ana, code=f"ANA{uuid.uuid4().hex[:6]}", discount_type="percentage",
                       discount_value=15, expires_at=now + timedelta(days=5)),
                Coupon(advertiser_id=user_id, contact_id=ana, code=f"OLD{uuid.uuid4().hex[:6]}", discount_type="fixed",
                       discount_value=50, expires_at=now - timedelta(days=1)),
                Coupon(advertiser_id=user_id, contact_id=beto.id, code=f"BET{uuid.uuid4().hex[:6]}",
                       discount_type="percentage", discount_value=90, expires_at=now + timedelta(days=5)),
            ])
            await db.commit()
        try:
            claude, client = fake_claude(resp(tool("mis_cupones")), resp(text("Tienes 15%."), stop="end_turn"))
            await _say(user_id, ana, "¿tengo algún cupón?", Redis(), claude)
            cupones = tool_results(client)[0]["cupones"]
            assert [c["descuento"] for c in cupones] == ["15% de descuento"]
            assert cupones[0]["codigo"].startswith("ANA")
        finally:
            await _cleanup(user_id)

    async def _order(self, user_id, contact_id, minutes_ago):
        async with AsyncSessionLocal() as db:
            order = Order(advertiser_id=user_id, contact_id=contact_id, order_number=7, state="confirmed",
                          items_raw="2 Taco al pastor", delivery_address="Para recoger en el negocio",
                          confirmed_at=datetime.now(timezone.utc) - timedelta(minutes=minutes_ago))
            db.add(order)
            await db.commit()
            return order.id

    @pytest.mark.asyncio
    async def test_status_and_cancel_a_fresh_order_after_yes(self):
        user_id, ana, *_ = await _seed()
        order_id = await self._order(user_id, ana, minutes_ago=3)
        r = Redis()
        try:
            claude, client = fake_claude(
                resp(tool("mis_pedidos")),
                resp(tool("proponer_cancelar_pedido", numero=7)),
                resp(text("¿Cancelo tu pedido #0007? ¿Lo confirmo?"), stop="end_turn"),
            )
            out = await _say(user_id, ana, "cancela mi pedido", r, claude)
            assert tool_results(client)[0]["pedidos"][0]["estado"] == "enviado al negocio" and out.confirm is True
            async with AsyncSessionLocal() as db:
                assert (await db.get(Order, order_id)).state == "confirmed"
            owner_text = AsyncMock()
            out = await _say(user_id, ana, "sí", r, owner_text=owner_text)
            assert "cancelé tu pedido #0007" in out.text
            name, params = owner_text.await_args.kwargs["template"]
            assert name == settings.IARADIO_CANCEL_TEMPLATE_NAME and params[1].startswith("su pedido #0007 (")
            async with AsyncSessionLocal() as db:
                assert (await db.get(Order, order_id)).state == "cancelled"
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_are_you_sure_without_proposing_is_corrected(self):
        """Prod 2026-10-15: "¿Estás seguro de que quieres cancelar el pedido #0004?"
        sin proponer_cancelar_pedido; el "sí" no cancelaba nada."""
        user_id, ana, *_ = await _seed()
        order_id = await self._order(user_id, ana, minutes_ago=3)
        r = Redis()
        try:
            claude, client = fake_claude(
                resp(tool("mis_pedidos")),
                resp(text("¿Estás seguro de que quieres cancelar el pedido #0007? 🤔"), stop="end_turn"),
                resp(tool("proponer_cancelar_pedido", numero=7)),
                resp(text("¿Cancelo tu pedido #0007? ¿Lo confirmo?"), stop="end_turn"),
            )
            out = await _say(user_id, ana, "cancela mi pedido", r, claude)
            calls = client.messages.create.await_args_list
            assert calls[0].kwargs["tool_choice"] == {"type": "tool", "name": "mis_pedidos"}
            assert out.confirm is True
            out = await _say(user_id, ana, "si", r)
            async with AsyncSessionLocal() as db:
                assert (await db.get(Order, order_id)).state == "cancelled"
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_old_order_cannot_be_cancelled_by_the_customer(self):
        user_id, ana, *_ = await _seed()
        order_id = await self._order(user_id, ana, minutes_ago=30)
        r = Redis()
        try:
            claude, client = fake_claude(
                resp(tool("proponer_cancelar_pedido", numero=7)),
                resp(text("Ya lo están preparando, ¿le aviso al negocio?"), stop="end_turn"),
            )
            out = await _say(user_id, ana, "cancela mi pedido", r, claude)
            assert "10 minutos" in tool_results(client)[0]["error"] and out.confirm is False
            await _say(user_id, ana, "sí", r)
            async with AsyncSessionLocal() as db:
                assert (await db.get(Order, order_id)).state == "confirmed"
        finally:
            await _cleanup(user_id)


class TestFallback:
    @pytest.mark.asyncio
    async def test_claude_down_means_fixed_flows(self):
        user_id, ana, *_ = await _seed()
        try:
            client = MagicMock()
            client.messages.create = AsyncMock(side_effect=anthropic.APIConnectionError(
                request=httpx.Request("POST", "https://api.anthropic.com/v1/messages")))
            with patch("app.services.customer_agent._get_client", return_value=client):
                assert await _say(user_id, ana, "quiero agendar una cita", Redis()) is None
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_slow_claude_means_fixed_flows(self, monkeypatch):
        # Una llamada colgada no puede dejar al cliente esperando: pasado el
        # tope, el chat sigue con los flujos fijos.
        import asyncio

        async def hang(**_):
            await asyncio.sleep(5)

        monkeypatch.setattr(agent, "AGENT_BUDGET_SECONDS", 0.2)
        user_id, ana, *_ = await _seed()
        try:
            client = MagicMock()
            client.messages.create = AsyncMock(side_effect=hang)
            with patch("app.services.customer_agent._get_client", return_value=client):
                assert await _say(user_id, ana, "quiero agendar una cita", Redis()) is None
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_web_chat_uses_the_agent_and_flags_the_confirmation(self):
        user_id, ana, *_ = await _seed()
        r = Redis()
        when = _next_open_day()
        session = str(uuid.uuid4())
        r.store[f"{SESSION_CONTACT_REDIS_PREFIX}{user_id}:{session}"] = str(ana)
        try:
            claude, _ = fake_claude(
                resp(tool("proponer_cita", servicio="Corte", fecha_hora=when.strftime("%Y-%m-%dT%H:%M"))),
                resp(text("¿Lo confirmo?"), stop="end_turn"),
            )
            req = Request({"type": "http", "method": "POST", "path": "/api/v1/widget/chat/x", "headers": [],
                           "client": (f"test-{uuid.uuid4()}", 1), "query_string": b""})
            with claude, patch("app.services.realtime.publish_conversation_event", AsyncMock()):
                async with AsyncSessionLocal() as db:
                    out = await widget_chat(request=req, advertiser_id=user_id,
                                            body={"message": "agéndame mañana a las 5", "session_id": session},
                                            db=db, redis=r)
            # "¿Lo confirmo?" a secas no dice qué: el código le pone el resumen real.
            assert out["reply"].startswith("Te lo preparo así: Corte, el ") and out["confirm"] is True
        finally:
            await _cleanup(user_id)


class TestFallbackOrderWhenTheAgentComesBack:
    """Revisor 2026-12-10: el respaldo dejó el pedido en "¿Lo confirmo?", la IA
    volvió y el "Sí" se lo contestaba la IA; el pedido quedaba sin mandar."""

    async def _chat(self, user_id, ana, r, message, claude):
        session = str(uuid.uuid4())
        r.store[f"{SESSION_CONTACT_REDIS_PREFIX}{user_id}:{session}"] = str(ana)
        req = Request({"type": "http", "method": "POST", "path": "/api/v1/widget/chat/x", "headers": [],
                       "client": (f"test-{uuid.uuid4()}", 1), "query_string": b""})
        with claude, patch("app.services.realtime.publish_conversation_event", AsyncMock()), \
                patch("app.services.widget_order_service._notify_owner", new_callable=AsyncMock) as notify:
            async with AsyncSessionLocal() as db:
                out = await widget_chat(request=req, advertiser_id=user_id,
                                        body={"message": message, "session_id": session}, db=db, redis=r)
        return out, notify

    async def _states(self, ana):
        async with AsyncSessionLocal() as db:
            return [o.state for o in (await db.execute(select(Order).where(Order.contact_id == ana))).scalars()]

    @pytest.mark.asyncio
    async def test_yes_to_the_fallback_summary_sends_it(self):
        user_id, ana, *_ = await _seed()
        try:
            async with AsyncSessionLocal() as db:
                db.add(Order(advertiser_id=user_id, contact_id=ana, order_number=1, state="confirming",
                             items_raw="2 tacos", customer_name="Ana", payment_method="Efectivo"))
                await db.commit()
            claude, client = fake_claude(resp(text("¿En qué te ayudo?"), stop="end_turn"))
            out, notify = await self._chat(user_id, ana, Redis(), "Sí", claude)
            assert await self._states(ana) == ["confirmed"] and notify.await_count == 1, out["reply"]
            client.messages.create.assert_not_called()
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_yes_during_an_open_booking_is_not_for_the_order(self):
        # Revisor 2026-12-10: "¿Quieres intentar con otra fecha?" → "Sí" mandaba el pedido.
        from app.services.appointment_booking_service import BOOKING_REDIS_PREFIX
        from app.services.widget_order_service import answers_pending_order

        user_id, ana, *_ = await _seed()
        r = Redis()
        try:
            async with AsyncSessionLocal() as db:
                db.add(Order(advertiser_id=user_id, contact_id=ana, order_number=1, state="confirming",
                             items_raw="2 tacos", customer_name="Ana", payment_method="Efectivo"))
                await db.commit()
                user, contact = await db.get(User, user_id), await db.get(Contact, ana)
                assert await answers_pending_order(db, user, contact, "Sí", r) is True
                r.store[f"{BOOKING_REDIS_PREFIX}{user_id}:{ana}"] = '{"step": "date"}'
                assert await answers_pending_order(db, user, contact, "Sí", r) is False
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_another_action_goes_to_the_agent_and_drops_the_fallback_order(self):
        user_id, ana, *_ = await _seed()
        try:
            async with AsyncSessionLocal() as db:
                db.add(Order(advertiser_id=user_id, contact_id=ana, order_number=1, state="collecting_name",
                             items_raw="2 tacos"))
                await db.commit()
            claude, _ = fake_claude(resp(text("¿Para qué día? 🙂"), stop="end_turn"))
            out, notify = await self._chat(user_id, ana, Redis(), "mejor quiero agendar una cita", claude)
            assert out["reply"] == "¿Para qué día? 🙂" and await self._states(ana) == ["cancelled"]
            notify.assert_not_called()
        finally:
            await _cleanup(user_id)


class TestProductSearch:
    """Visto en prod 2026-10-15: "los que tengas" buscaba "los"/"que"/"tengas",
    no encontraba nada y el agente decía que el negocio no tenía productos."""

    async def _search(self, user_id, ana, texto):
        async with AsyncSessionLocal() as db:
            ctx = agent._Ctx(db=db, redis=None, advertiser=await db.get(User, user_id), contact=await db.get(Contact, ana))
            return await agent._tool_buscar_productos(ctx, {"texto": texto})

    @pytest.mark.asyncio
    async def test_generic_questions_list_the_whole_catalog(self):
        user_id, ana, _, _ = await _seed()
        try:
            for texto in ("los que tengas", "¿qué productos tienen?", ""):
                out = await self._search(user_id, ana, texto)
                assert [p["nombre"] for p in out["productos"]] == ["Taco al pastor"], texto
                assert "nota" not in out, texto
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_no_match_shows_what_there_is(self):
        user_id, ana, _, _ = await _seed()
        try:
            out = await self._search(user_id, ana, "pizza hawaiana")
            assert [p["nombre"] for p in out["productos"]] == ["Taco al pastor"]
            assert "sin asegurar que el negocio no lo maneja" in out["nota"]
            assert (await self._search(user_id, ana, "pastor"))["productos"][0]["nombre"] == "Taco al pastor"
        finally:
            await _cleanup(user_id)


    @pytest.mark.asyncio
    async def test_product_question_forces_a_catalog_search(self):
        user_id, ana, _, _ = await _seed()
        try:
            claude, client = fake_claude(
                resp(tool("buscar_productos", texto="")),
                resp(text("Tenemos Taco al pastor a $25 😊"), stop="end_turn"),
            )
            out = await _say(user_id, ana, "que productos tienen??", Redis(), claude)
            assert "Taco al pastor" in out.text
            calls = client.messages.create.await_args_list
            assert calls[0].kwargs["tool_choice"] == {"type": "tool", "name": "buscar_productos"}
            assert "tool_choice" not in calls[1].kwargs
        finally:
            await _cleanup(user_id)

    @pytest.mark.asyncio
    async def test_other_questions_are_not_forced(self):
        user_id, ana, _, _ = await _seed()
        try:
            claude, client = fake_claude(resp(text("Abrimos de 9 a 6 😊"), stop="end_turn"))
            await _say(user_id, ana, "¿a qué hora abren mañana? quiero agendar", Redis(), claude)
            assert "tool_choice" not in client.messages.create.await_args_list[0].kwargs
        finally:
            await _cleanup(user_id)


def test_appointment_wording_without_service():
    assert agent._tu_cita("Cita") == "tu cita"
    assert agent._tu_cita("") == "tu cita"
    assert agent._tu_cita(None) == "tu cita"
    assert agent._tu_cita("Mesa para 4") == "tu cita de Mesa para 4"
    assert agent._tu_cita("Cita general") == "tu cita"
    assert agent._tu_cita("Cita de valoración") == "tu cita de valoración"



@pytest.mark.asyncio
async def test_owner_text_passes_template_to_central(monkeypatch):
    ctx = SimpleNamespace(advertiser=SimpleNamespace(id=uuid.uuid4()))
    monkeypatch.setattr("app.services.platform_whatsapp.platform_enabled", lambda: True)
    monkeypatch.setattr("app.services.owner_question_service.owner_number", lambda _a: "5219530000000")
    with patch("app.services.platform_whatsapp.send_platform_text", AsyncMock(return_value=("w", None))) as send:
        await agent._owner_text(ctx, "❌ Cita cancelada", template=("cancelacion_cliente_dueno", ["Ana", "su cita"]))
    send.assert_awaited_once_with("5219530000000", "❌ Cita cancelada",
                                  template=("cancelacion_cliente_dueno", ["Ana", "su cita"]))
