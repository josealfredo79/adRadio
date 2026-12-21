"""Permiso para promociones de IaRadio (spec docs/specs/2026-12-14-permiso-promociones.md).

Solo recibe promociones quien dijo Sí de forma explícita, con fecha y origen
guardados. Base y Redis reales; Meta simulado."""
import json
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import delete, func, select, update
from starlette.responses import Response

from app.api.v1.auth import register
from app.api.v1.owner_whatsapp_auth import signup
from app.api.v1.profile import update_profile
from app.database import AsyncSessionLocal, engine
from app.models.contact import Contact
from app.models.message import Message
from app.models.product import Product
from app.models.user import User
from app.schemas.auth import RegisterRequest
from app.schemas.profile import ProfileUpdate
from app.services import promo_consent as pc
from tests.test_owner_signup_chat import (
    PROFILE,
    MemRedis,
    _code,
    _on,  # noqa: F401  (prende las cuentas por WhatsApp)
    _phone,
    _request,
)


async def _cleanup_phone(phone):
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        users = (await db.execute(select(User.id).where(User.phone == f"+52{phone}"))).scalars().all()
        if users:
            await db.execute(delete(Product).where(Product.advertiser_id.in_(users)))
            await db.execute(delete(User).where(User.id.in_(users)))
        await db.commit()
    await engine.dispose()


async def _signup(phone, redis, **extra) -> User:
    code = await _code(phone, redis)
    async with AsyncSessionLocal() as db:
        await signup(request=_request(), response=Response(), db=db, redis=redis,
                     body={"phone": phone, "code": code, "name": "Tacos El Güero", "profile": PROFILE, **extra})
    async with AsyncSessionLocal() as db:
        return (await db.execute(select(User).where(User.phone == f"+52{phone}"))).scalar_one()


@pytest.mark.asyncio
async def test_signup_chat_sin_casilla_sin_permiso():
    phone, redis = _phone(), MemRedis()
    try:
        user = await _signup(phone, redis)
        assert user.promo_consent is None and user.promo_consent_at is None
    finally:
        await _cleanup_phone(phone)


@pytest.mark.asyncio
async def test_signup_chat_con_casilla_guarda_permiso():
    phone, redis = _phone(), MemRedis()
    try:
        user = await _signup(phone, redis, promos=True)
        assert user.promo_consent == "yes" and user.promo_consent_source == "alta_chat"
        assert user.promo_consent_at is not None
    finally:
        await _cleanup_phone(phone)


@pytest.mark.asyncio
async def test_register_con_casilla_guarda_permiso():
    emails = [f"promo-{uuid.uuid4().hex[:8]}@ejemplo.com" for _ in range(2)]
    redis = MemRedis()
    try:
        with patch("app.api.v1.auth.send_verification_email", AsyncMock()):
            for email, promos in zip(emails, (True, False)):
                async with AsyncSessionLocal() as db:
                    await register(request=_request("/api/v1/auth/register"), db=db, redis=redis,
                                   body=RegisterRequest(email=email, password="Segura123!", business_name="Tienda",
                                                        promos=promos))
        async with AsyncSessionLocal() as db:
            yes = (await db.execute(select(User).where(User.email == emails[0]))).scalar_one()
            no = (await db.execute(select(User).where(User.email == emails[1]))).scalar_one()
        assert yes.promo_consent == "yes" and yes.promo_consent_source == "registro"
        assert no.promo_consent is None
    finally:
        await engine.dispose()
        async with AsyncSessionLocal() as db:
            await db.execute(delete(User).where(User.email.in_(emails)))
            await db.commit()
        await engine.dispose()


@pytest.mark.asyncio
async def test_configuracion_interruptor_promos():
    email = f"promo-{uuid.uuid4().hex[:8]}@ejemplo.com"
    await engine.dispose()
    try:
        async with AsyncSessionLocal() as db:
            user = User(email=email, password_hash="x", business_name="Tienda")
            db.add(user)
            await db.commit()
            out = await update_profile(body=ProfileUpdate(promos=True), db=db, current_user=user)
            assert out.promo_consent == "yes"
            assert user.promo_consent_source == "configuracion" and user.promo_consent_at is not None
            out = await update_profile(body=ProfileUpdate(promos=False), db=db, current_user=user)
            assert out.promo_consent == "no"
            # Cambiar otra cosa no toca el permiso.
            out = await update_profile(body=ProfileUpdate(city="Tlaxiaco"), db=db, current_user=user)
            assert out.promo_consent == "no" and out.city == "Tlaxiaco"
    finally:
        await engine.dispose()
        async with AsyncSessionLocal() as db:
            await db.execute(delete(User).where(User.email == email))
            await db.commit()
        await engine.dispose()


# ── Número central: Copiloto (dueños) y bot de ventas (interesados) ───────────



def _button(number: str, reply_id: str, title: str = "Sí, avísame") -> dict:
    return {"from": number, "id": f"w-{uuid.uuid4().hex[:6]}", "type": "interactive",
            "interactive": {"type": "button_reply", "button_reply": {"id": reply_id, "title": title}}}


class _Central:
    """Cuenta de IaRadio (dueña del central) + un dueño + un interesado, en la base real."""

    async def __aenter__(self):
        await engine.dispose()
        self.owner_number = "52" + str(uuid.uuid4().int)[:10]
        self.lead_number = "52" + str(uuid.uuid4().int)[:10]
        async with AsyncSessionLocal() as db:
            self.account = User(email=f"central-{uuid.uuid4().hex[:6]}@ejemplo.com", password_hash="x",
                                business_name="IaRadio")
            self.owner = User(email=f"dueno-{uuid.uuid4().hex[:6]}@ejemplo.com", password_hash="x",
                              business_name="Tacos", phone=f"+{self.owner_number}")
            db.add_all([self.account, self.owner])
            await db.flush()
            self.lead = Contact(advertiser_id=self.account.id, phone=f"+{self.lead_number}", name="Ana")
            db.add(self.lead)
            await db.commit()
        self.buttons = AsyncMock(return_value=("wamid", None))
        self.text = AsyncMock(return_value=("wamid", None))
        self._p = [patch("app.services.platform_whatsapp.send_platform_buttons", self.buttons),
                   patch("app.services.platform_whatsapp.send_platform_text", self.text)]
        for p in self._p:
            p.start()
        return self

    async def __aexit__(self, *exc):
        for p in self._p:
            p.stop()
        await engine.dispose()
        async with AsyncSessionLocal() as db:
            await db.execute(delete(Message).where(Message.advertiser_id == self.account.id))
            await db.execute(delete(Contact).where(Contact.advertiser_id == self.account.id))
            await db.execute(delete(User).where(User.id.in_([self.account.id, self.owner.id])))
            await db.commit()
        await engine.dispose()

    async def reload(self, obj):
        async with AsyncSessionLocal() as db:
            return await db.get(type(obj), obj.id)

    async def bot_replied(self):
        async with AsyncSessionLocal() as db:
            db.add(Message(advertiser_id=self.account.id, contact_id=self.lead.id, direction="inbound",
                           content="¿cuánto cuesta?", status="received"))
            await db.commit()  # en la vida real, la respuesta se guarda después
        async with AsyncSessionLocal() as db:
            db.add(Message(advertiser_id=self.account.id, contact_id=self.lead.id, direction="outbound",
                           content="Desde $299 al mes", status="sent"))
            await db.commit()


@pytest.mark.asyncio
async def test_copiloto_pregunta_una_vez():
    async with _Central() as c:
        async with AsyncSessionLocal() as db:
            await pc.maybe_ask_owner(db, f"+{c.owner_number}")
            await pc.maybe_ask_owner(db, f"+{c.owner_number}")  # el siguiente mensaje ya no pregunta
        assert c.buttons.await_count == 1
        to, body, buttons = c.buttons.await_args.args
        assert to == f"+{c.owner_number}" and "novedades y promociones de IaRadio" in body
        assert [t for _, t in buttons] == ["Sí, avísame", "No, gracias"]
        assert (await c.reload(c.owner)).promo_asked_at is not None


@pytest.mark.asyncio
async def test_copiloto_botones_si_no():
    async with _Central() as c:
        async with AsyncSessionLocal() as db:
            assert await pc.handle_central_reply(db, _button(c.owner_number, pc.YES), is_owner=True,
                                                 account_id=c.account.id)
        owner = await c.reload(c.owner)
        assert owner.promo_consent == "yes" and owner.promo_consent_source == "copiloto"
        assert c.text.await_args.args == (f"+{c.owner_number}", pc.REPLY_YES)
        async with AsyncSessionLocal() as db:
            assert await pc.handle_central_reply(db, _button(c.owner_number, pc.NO, "No, gracias"), is_owner=True,
                                                 account_id=c.account.id)
            await pc.maybe_ask_owner(db, f"+{c.owner_number}")
        assert (await c.reload(c.owner)).promo_consent == "no"
        c.buttons.assert_not_awaited()  # dijo que no: no se le vuelve a preguntar
        # Un mensaje normal no es respuesta de permiso: sigue al Copiloto.
        async with AsyncSessionLocal() as db:
            assert not await pc.handle_central_reply(
                db, {"from": c.owner_number, "type": "text", "text": {"body": "Sí"}}, is_owner=True,
                account_id=c.account.id)


@pytest.mark.asyncio
async def test_copiloto_no_pregunta_si_ya_respondio():
    async with _Central() as c:
        async with AsyncSessionLocal() as db:
            owner = await db.get(User, c.owner.id)
            pc.apply(owner, True, "configuracion")
            await db.commit()
            await pc.maybe_ask_owner(db, f"+{c.owner_number}")
        c.buttons.assert_not_awaited()


@pytest.mark.asyncio
async def test_bot_ventas_pregunta_tras_primera_duda():
    async with _Central() as c:
        async with AsyncSessionLocal() as db:
            await pc.maybe_ask_contact(db, c.account.id, f"+{c.lead_number}")
        c.buttons.assert_not_awaited()  # el bot todavía no le contesta nada
        await c.bot_replied()
        async with AsyncSessionLocal() as db:
            await pc.maybe_ask_contact(db, c.account.id, f"+{c.lead_number}")
            await pc.maybe_ask_contact(db, c.account.id, f"+{c.lead_number}")
        assert c.buttons.await_count == 1
        assert (await c.reload(c.lead)).promo_asked_at is not None


@pytest.mark.asyncio
async def test_bot_ventas_no_pregunta_a_baja_ni_proveedor():
    async with _Central() as c:
        await c.bot_replied()
        async with AsyncSessionLocal() as db:
            lead = await db.get(Contact, c.lead.id)
            lead.contact_role = "supplier"
            await db.commit()
            await pc.maybe_ask_contact(db, c.account.id, f"+{c.lead_number}")
        c.buttons.assert_not_awaited()


@pytest.mark.asyncio
async def test_bot_ventas_botones_si_no():
    async with _Central() as c:
        async with AsyncSessionLocal() as db:
            await pc.handle_central_reply(db, _button(c.lead_number, pc.YES), is_owner=False, account_id=c.account.id)
        lead = await c.reload(c.lead)
        assert lead.promo_consent == "yes" and lead.promo_consent_source == "bot_ventas"
        async with AsyncSessionLocal() as db:
            await pc.handle_central_reply(db, _button(c.lead_number, pc.NO, "No, gracias"), is_owner=False,
                                          account_id=c.account.id)
        assert (await c.reload(c.lead)).promo_consent == "no"
        # El dueño no cambió: cada quien su permiso.
        assert (await c.reload(c.owner)).promo_consent is None


@pytest.mark.asyncio
async def test_baja_quita_permiso_promos():
    from app.services.inbound_pipeline import unsubscribe

    async with _Central() as c:
        async with AsyncSessionLocal() as db:
            lead = await db.get(Contact, c.lead.id)
            pc.apply(lead, True, "bot_ventas")
            await unsubscribe(db, lead)
            await db.commit()
        lead = await c.reload(c.lead)
        assert lead.status == "unsubscribed"
        assert lead.promo_consent == "no" and lead.promo_consent_source == "baja"


@pytest.mark.asyncio
async def test_boton_ya_no_quiero():
    async with _Central() as c:
        async with AsyncSessionLocal() as db:
            lead = await db.get(Contact, c.lead.id)
            pc.apply(lead, True, "bot_ventas")
            await db.commit()
            # Botón rápido de la plantilla de promoción: llega como tipo "button".
            msg = {"from": c.lead_number, "id": "w9", "type": "button",
                   "button": {"text": "Ya no quiero", "payload": "Ya no quiero"}}
            assert await pc.handle_central_reply(db, msg, is_owner=False, account_id=c.account.id)
        lead = await c.reload(c.lead)
        assert lead.promo_consent == "no" and lead.promo_consent_source == "boton_promo"
        assert c.text.await_args.args == (f"+{c.lead_number}", pc.REPLY_STOP)


async def test_webhook_el_boton_no_llega_al_copiloto(monkeypatch):
    """El botón Sí/No se atrapa antes del Copiloto y del bot de ventas."""
    import json
    from unittest.mock import MagicMock

    from starlette.requests import Request

    from app.api.v1.webhooks_pkg import meta_incoming as mi

    monkeypatch.setattr(mi.settings, "IARADIO_WA_PHONE_NUMBER_ID", "999")
    monkeypatch.setattr(mi.settings, "IARADIO_WA_TOKEN", "tok")
    body = json.dumps({"entry": [{"id": "waba", "changes": [{"field": "messages", "value": {
        "metadata": {"phone_number_id": "999"},
        "messages": [_button("5215511111111", pc.YES), _button("5215522222222", pc.NO, "No, gracias")],
    }}]}]}).encode()

    async def receive():
        return {"type": "http.request", "body": body}

    request = Request({"type": "http", "method": "POST", "path": "/", "headers": [], "client": ("t", 1),
                       "query_string": b""}, receive)
    result = MagicMock()
    result.first.return_value = ("bot-user-id",)
    db = MagicMock()
    db.execute = AsyncMock(return_value=result)
    handled = AsyncMock(return_value=True)
    with (
        patch.object(mi, "_validate_signature", AsyncMock(return_value=True)),
        patch.object(mi, "is_registered_owner", AsyncMock(side_effect=lambda _db, n: n == "+5215511111111")),
        patch.object(mi, "_handle_platform_message", AsyncMock()) as hpm,
        patch.object(mi, "process_inbound_message", AsyncMock()) as pipeline,
        patch.object(mi.promo_consent, "handle_central_reply", handled),
        patch.object(mi, "mark_window_open", AsyncMock()),
    ):
        await mi.meta_incoming.__wrapped__(request, db=db)
    hpm.assert_not_awaited()
    pipeline.assert_not_awaited()
    assert [c.kwargs["is_owner"] for c in handled.await_args_list] == [True, False]


# ── Promociones desde el Panel Admin ──────────────────────────────────────────

from datetime import datetime, timedelta, timezone

from app.config import settings
from app.services import iaradio_promos as ip
from app.services.meta_templates import TemplateSummary
from tests.test_customer_account import MemRedis as PlainRedis

NOON_MX = datetime(2026, 12, 15, 18, 0, tzinfo=timezone.utc)  # 12:00 en México


def _tpl(name, status="APPROVED", category="MARKETING", body="¡Prueba IaRadio 15 días gratis!"):
    return TemplateSummary(id=name, name=name, language="es_MX", category=category, status=status, body=body)


class _Promos:
    """Central de IaRadio en la base real con: dueño con Sí, dueño sin respuesta,
    dueño con No, interesado con Sí, interesado con Sí pero dado de baja,
    interesado con Sí que recibió promoción hace 3 días."""

    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch

    def _num(self):
        return "52" + str(uuid.uuid4().int)[:10]

    async def __aenter__(self):
        await engine.dispose()
        mp = self.monkeypatch
        self.pnid = f"pn-{uuid.uuid4().hex[:8]}"
        mp.setattr(settings, "IARADIO_WA_PHONE_NUMBER_ID", self.pnid)
        mp.setattr(settings, "IARADIO_WA_TOKEN", "tok")
        mp.setattr(settings, "IARADIO_PROMOS_ENABLED", True)
        mp.setattr(settings, "IARADIO_PROMO_DAILY_CAP", 100)
        self.n = {k: self._num() for k in ("owner_yes", "owner_none", "owner_no", "lead_yes", "lead_baja", "lead_recent")}
        async with AsyncSessionLocal() as db:
            self.account = User(email=f"central-{uuid.uuid4().hex[:6]}@ejemplo.com", password_hash="x",
                                business_name="IaRadio", meta_phone_number_id=self.pnid, meta_waba_id="waba-1")
            owners = []
            for key, consent in (("owner_yes", "yes"), ("owner_none", None), ("owner_no", "no")):
                u = User(email=f"{key}-{uuid.uuid4().hex[:6]}@ejemplo.com", password_hash="x",
                         business_name=key, phone=f"+{self.n[key]}", promo_consent=consent)
                owners.append(u)
            db.add_all([self.account, *owners])
            await db.flush()
            self.owner_ids = [u.id for u in owners]
            now = datetime.now(timezone.utc)
            db.add_all([
                Contact(advertiser_id=self.account.id, phone=f"+{self.n['lead_yes']}", promo_consent="yes"),
                Contact(advertiser_id=self.account.id, phone=f"+{self.n['lead_baja']}", promo_consent="yes",
                        status="unsubscribed"),
                Contact(advertiser_id=self.account.id, phone=f"+{self.n['lead_recent']}", promo_consent="yes",
                        last_promo_at=now - timedelta(days=3)),
            ])
            await db.commit()
        self.redis = PlainRedis()
        self.send = AsyncMock(return_value=("wamid.x", None, None))
        mp.setattr("app.services.platform_whatsapp.send_platform_template", self.send)
        mp.setattr("app.services.meta_templates.list_templates", AsyncMock(return_value=(
            [_tpl("promo_diciembre"), _tpl("pendiente", status="PENDING"), _tpl("aviso", category="UTILITY"),
             _tpl("con_variable", body="Hola {{1}}")], None)))
        return self

    async def __aexit__(self, *exc):
        await engine.dispose()
        async with AsyncSessionLocal() as db:
            await db.execute(delete(Message).where(Message.advertiser_id == self.account.id))
            await db.execute(delete(Contact).where(Contact.advertiser_id == self.account.id))
            await db.execute(delete(User).where(User.id.in_([self.account.id, *self.owner_ids])))
            await db.commit()
        await engine.dispose()

    def sent_to(self):
        return {c.args[0].lstrip("+") for c in self.send.await_args_list}


@pytest.mark.asyncio
async def test_admin_promos_resumen(monkeypatch):
    async with _Promos(monkeypatch) as p:
        async with AsyncSessionLocal() as db:
            out = await ip.summary(db, p.redis)
            templates = await ip.approved_templates(db)
        assert out["owners_yes"] >= 1 and out["leads_yes"] == 2  # la de baja no cuenta
        assert out["eligible"] >= 2 and out["cost_per_message"] == 0.73
        assert out["estimated_cost"] == round(out["eligible"] * 0.73, 2)
        # Solo Marketing aprobadas y sin variables.
        assert [t["name"] for t in templates] == ["promo_diciembre"]


@pytest.mark.asyncio
async def test_promo_solo_a_quien_dijo_si(monkeypatch):
    async with _Promos(monkeypatch) as p:
        async with AsyncSessionLocal() as db:
            await ip.start(db, p.redis, "promo_diciembre", "es_MX")
            result = await ip.run(db, p.redis, now=NOON_MX)
        assert result["status"] == "sending"
        mine = p.sent_to() & set(p.n.values())
        assert mine == {p.n["owner_yes"], p.n["lead_yes"]}
        assert p.send.await_args.args[1:] == ("promo_diciembre", "es_MX", [])
        # La siguiente vuelta ya no les vuelve a mandar (máximo una por semana) y termina.
        p.send.reset_mock()
        async with AsyncSessionLocal() as db:
            again = await ip.run(db, p.redis, now=NOON_MX + timedelta(hours=1))
        assert not (p.sent_to() & set(p.n.values()))
        assert again["status"] in ("done", "sending")


@pytest.mark.asyncio
async def test_promo_no_llega_sin_permiso(monkeypatch):
    async with _Promos(monkeypatch) as p:
        async with AsyncSessionLocal() as db:
            await ip.start(db, p.redis, "promo_diciembre", "es_MX")
            await ip.run(db, p.redis, now=NOON_MX)
        for key in ("owner_none", "owner_no", "lead_baja", "lead_recent"):
            assert p.n[key] not in p.sent_to(), key


@pytest.mark.asyncio
async def test_promos_apagado_no_manda(monkeypatch):
    async with _Promos(monkeypatch) as p:
        monkeypatch.setattr(settings, "IARADIO_PROMOS_ENABLED", False)
        async with AsyncSessionLocal() as db:
            with pytest.raises(ip.PromoError):
                await ip.start(db, p.redis, "promo_diciembre", "es_MX")
            # Aunque hubiera una activa de antes, el worker no manda.
            await p.redis.set(ip.ACTIVE_KEY, '{"name": "promo_diciembre", "language": "es_MX"}')
            assert (await ip.run(db, p.redis, now=NOON_MX))["status"] == "disabled"
        p.send.assert_not_awaited()


@pytest.mark.asyncio
async def test_promo_no_acepta_plantilla_no_aprobada(monkeypatch):
    async with _Promos(monkeypatch) as p, AsyncSessionLocal() as db:
        for name in ("pendiente", "aviso", "con_variable", "inventada"):
            with pytest.raises(ip.PromoError):
                await ip.start(db, p.redis, name, "es_MX")


@pytest.mark.asyncio
async def test_promo_tope_diario_y_error_meta(monkeypatch):
    async with _Promos(monkeypatch) as p:
        monkeypatch.setattr(settings, "IARADIO_PROMO_DAILY_CAP", 1)
        async with AsyncSessionLocal() as db:
            await ip.start(db, p.redis, "promo_diciembre", "es_MX")
            first = await ip.run(db, p.redis, now=NOON_MX)
            same_day = await ip.run(db, p.redis, now=NOON_MX + timedelta(hours=2))
        assert first["sent"] == 1 and same_day["status"] == "cap_reached"
        assert p.send.await_count == 1
        # Fuera de horario no manda; al día siguiente sigue.
        async with AsyncSessionLocal() as db:
            night = await ip.run(db, p.redis, now=NOON_MX + timedelta(hours=10))  # 10 pm
            assert night["status"] == "outside_hours"
            # Meta rechaza la plantilla: se detiene todo, sin reintentos.
            p.send.return_value = (None, 132015, "Template is paused")
            stopped = await ip.run(db, p.redis, now=NOON_MX + timedelta(days=1))
            assert stopped["status"] == "stopped" and stopped["code"] == 132015
            assert await p.redis.get(ip.ACTIVE_KEY) is None
            summary = await ip.summary(db, p.redis)
            assert summary["last_error"]["code"] == 132015 and summary["active"] is None
            calls = p.send.await_count
            assert (await ip.run(db, p.redis, now=NOON_MX + timedelta(days=1, hours=1)))["status"] == "idle"
        assert p.send.await_count == calls  # no se reintenta en bucle
        # A quien se le intentó ya quedó marcado: un reintento no le cobra dos veces.
        async with AsyncSessionLocal() as db:
            marked = (await db.execute(select(func.count()).select_from(User).where(
                User.id.in_(p.owner_ids), User.last_promo_at.is_not(None)))).scalar_one()
            marked += (await db.execute(select(func.count()).select_from(Contact).where(
                Contact.advertiser_id == p.account.id, Contact.last_promo_at > NOON_MX - timedelta(days=1),
                # lead_recent trae una fecha del reloj real: desde el 18-dic caía en la ventana.
                Contact.phone != f"+{p.n['lead_recent']}"))).scalar_one()
        assert marked == 2


@pytest.mark.asyncio
async def test_promo_fundador_se_frena_sin_lugares(monkeypatch):
    """Una promoción que ofrece el precio Fundador no empieza sin lugares, y si
    se acaban mientras sale, se detiene sola: no se promete un precio que ya
    no existe (Profeco). Las demás promociones no dependen de los lugares."""
    async with _Promos(monkeypatch) as p:
        monkeypatch.setattr("app.services.meta_templates.list_templates", AsyncMock(return_value=(
            [_tpl("promo_diciembre"), _tpl("novedades_fundadores", body="Precio Fundador: $299 (normal $449)")],
            None)))
        slots = AsyncMock(return_value=0)
        monkeypatch.setattr(ip, "founder_slots_left", slots)
        async with AsyncSessionLocal() as db:
            with pytest.raises(ip.PromoError, match="lugares de Fundador"):
                await ip.start(db, p.redis, "novedades_fundadores", "es_MX")
            assert (await ip.start(db, p.redis, "promo_diciembre", "es_MX"))["founder"] is False
            assert (await ip.run(db, p.redis, now=NOON_MX))["sent"] == 2  # sin lugares, la otra sale igual
            await p.redis.delete(ip.ACTIVE_KEY)

            slots.return_value = 3
            assert (await ip.start(db, p.redis, "novedades_fundadores", "es_MX"))["founder"] is True
            slots.return_value = 0  # alguien pagó el último lugar antes de que saliera
            calls = p.send.await_count
            stopped = await ip.run(db, p.redis, now=NOON_MX + timedelta(days=8))
            assert stopped == {"status": "stopped", "sent": 0, "reason": "founder_full"}
            assert p.send.await_count == calls
            assert await p.redis.get(ip.ACTIVE_KEY) is None
            assert (await ip.summary(db, p.redis))["last_error"]["reason"] == "founder_full"


@pytest.mark.asyncio
async def test_promo_fundador_se_frena_a_media_tanda(monkeypatch):
    """Si alguien toma el último lugar mientras sale la tanda, a los que faltan
    ya no se les manda (ni se les marca: no pierden su turno)."""
    async with _Promos(monkeypatch) as p:
        monkeypatch.setattr("app.services.meta_templates.list_templates", AsyncMock(return_value=(
            [_tpl("novedades_fundadores", body="Precio Fundador: $299 (normal $449)")], None)))
        left = iter([1, 1, 1, 0])  # start, inicio de tanda, 1er mensaje, 2º mensaje
        monkeypatch.setattr(ip, "founder_slots_left", AsyncMock(side_effect=lambda db: next(left)))
        async with AsyncSessionLocal() as db:
            await ip.start(db, p.redis, "novedades_fundadores", "es_MX")
            result = await ip.run(db, p.redis, now=NOON_MX)
        assert result == {"status": "stopped", "sent": 1, "reason": "founder_full"}
        assert p.send.await_count == 1
        async with AsyncSessionLocal() as db:
            marked = (await db.execute(select(func.count()).select_from(Contact).where(
                Contact.advertiser_id == p.account.id, Contact.last_promo_at == NOON_MX))).scalar_one()
            marked += (await db.execute(select(func.count()).select_from(User).where(
                User.id.in_(p.owner_ids), User.last_promo_at == NOON_MX))).scalar_one()
        assert marked == 1


@pytest.mark.asyncio
async def test_promo_fundador_activa_sin_marca_se_reconoce_por_nombre(monkeypatch):
    async with _Promos(monkeypatch) as p:
        monkeypatch.setattr(ip, "founder_slots_left", AsyncMock(return_value=0))
        await p.redis.set(ip.ACTIVE_KEY, json.dumps({"name": "novedades_fundadores", "language": "es_MX",
                                                     "started_at": NOON_MX.isoformat()}))
        async with AsyncSessionLocal() as db:
            assert (await ip.run(db, p.redis, now=NOON_MX))["reason"] == "founder_full"
        p.send.assert_not_awaited()


@pytest.mark.asyncio
async def test_lugares_fundador_se_leen_frescos():
    from app.models.founder_program import FounderProgram

    async with AsyncSessionLocal() as db:
        before = await ip.founder_slots_left(db)
        program = (await db.execute(select(FounderProgram).limit(1))).scalar_one()
        total = program.slots_total
        async with AsyncSessionLocal() as other:
            await other.execute(update(FounderProgram).values(slots_total=FounderProgram.slots_used))
            await other.commit()
        try:
            assert before > 0 and await ip.founder_slots_left(db) == 0
        finally:
            async with AsyncSessionLocal() as other:
                await other.execute(update(FounderProgram).values(slots_total=total))
                await other.commit()


@pytest.mark.asyncio
async def test_admin_promos_rutas(monkeypatch):
    """El Panel: resumen con plantillas y mandar (409 si está apagado)."""
    from fastapi import HTTPException

    from app.api.v1.admin import (
        IaRadioPromoBody,
        iaradio_promos_send,
        iaradio_promos_summary,
    )

    async with _Promos(monkeypatch) as p:
        delay = AsyncMock()
        monkeypatch.setattr("app.workers.tasks.send_iaradio_promos.apply_async", delay)
        async with AsyncSessionLocal() as db:
            out = await iaradio_promos_summary(db=db, redis=p.redis)
            assert out["enabled"] is True and [t["name"] for t in out["templates"]] == ["promo_diciembre"]
            sent = await iaradio_promos_send(IaRadioPromoBody(name="promo_diciembre", language="es_MX"),
                                             db=db, redis=p.redis)
            assert sent["active"]["name"] == "promo_diciembre" and delay.called
            with pytest.raises(HTTPException) as e:  # ya hay una saliendo
                await iaradio_promos_send(IaRadioPromoBody(name="promo_diciembre", language="es_MX"),
                                          db=db, redis=p.redis)
            assert e.value.status_code == 409


# ── Arreglos del revisor-dinero (2026-12-15) ──────────────────────────────────

@pytest.mark.asyncio
async def test_ya_no_quiero_vale_para_duenio_e_interesado_con_el_mismo_numero(monkeypatch):
    """Juan dijo Sí como interesado, se dio de alta y luego tocó «Ya no quiero»:
    no le vuelve a llegar por ninguno de sus dos registros."""
    async with _Promos(monkeypatch) as p:
        number = p.n["lead_yes"]
        async with AsyncSessionLocal() as db:
            juan = User(email=f"juan-{uuid.uuid4().hex[:6]}@ejemplo.com", password_hash="x", business_name="Juan",
                        phone=f"+{number}", promo_consent="yes")
            db.add(juan)
            await db.commit()
            p.owner_ids.append(juan.id)
            msg = {"from": number, "id": "w1", "type": "button", "button": {"text": "Ya no quiero", "payload": "Ya no quiero"}}
            with patch("app.services.platform_whatsapp.send_platform_text", AsyncMock(return_value=("w", None))):
                await pc.handle_central_reply(db, msg, is_owner=True, account_id=p.account.id)
        async with AsyncSessionLocal() as db:
            assert (await db.get(User, juan.id)).promo_consent == "no"
            lead = (await db.execute(select(Contact).where(Contact.phone == f"+{number}"))).scalar_one()
            assert lead.promo_consent == "no"
            await ip.start(db, p.redis, "promo_diciembre", "es_MX")
            await ip.run(db, p.redis, now=NOON_MX)
        assert number not in p.sent_to()


@pytest.mark.asyncio
async def test_un_no_en_otro_registro_gana_al_enviar(monkeypatch):
    """Interesado con BAJA y cuenta de dueño con la casilla marcada: no se le manda."""
    async with _Promos(monkeypatch) as p:
        number = p.n["lead_baja"]
        async with AsyncSessionLocal() as db:
            dueno = User(email=f"baja-{uuid.uuid4().hex[:6]}@ejemplo.com", password_hash="x", business_name="B",
                         phone=f"+{number}", promo_consent="yes")
            db.add(dueno)
            await db.commit()
            p.owner_ids.append(dueno.id)
            await ip.start(db, p.redis, "promo_diciembre", "es_MX")
            await ip.run(db, p.redis, now=NOON_MX)
        assert number not in p.sent_to()


@pytest.mark.asyncio
async def test_promo_larga_no_se_repite_a_los_8_dias(monkeypatch):
    async with _Promos(monkeypatch) as p:
        monkeypatch.setattr(settings, "IARADIO_PROMO_DAILY_CAP", 1)
        async with AsyncSessionLocal() as db:
            await p.redis.set(ip.ACTIVE_KEY, json.dumps(
                {"name": "promo_diciembre", "language": "es_MX", "started_at": NOON_MX.isoformat()}))
            await ip.run(db, p.redis, now=NOON_MX)
            first = set(p.sent_to())
            p.send.reset_mock()
            await ip.run(db, p.redis, now=NOON_MX + timedelta(days=8))
        assert not (p.sent_to() & first)  # al primero no le repite la misma promoción


@pytest.mark.asyncio
async def test_bloqueo_de_marketing_en_whatsapp_cuenta_como_no(monkeypatch):
    async with _Promos(monkeypatch) as p:
        p.send.return_value = (None, 131050, "User has stopped marketing messages")
        async with AsyncSessionLocal() as db:
            await ip.start(db, p.redis, "promo_diciembre", "es_MX")
            out = await ip.run(db, p.redis, now=NOON_MX)
        assert out["status"] == "sending"  # es de una persona: el envío sigue
        async with AsyncSessionLocal() as db:
            lead = (await db.execute(select(Contact).where(Contact.phone == f"+{p.n['lead_yes']}"))).scalar_one()
        assert lead.promo_consent == "no" and lead.promo_consent_source == "meta_bloqueo"


@pytest.mark.asyncio
async def test_si_no_salen_los_botones_no_se_manda_como_texto(monkeypatch):
    from app.services import platform_whatsapp as pw
    from app.services.meta_client import MetaApiError

    monkeypatch.setattr(pw.settings, "IARADIO_WA_PHONE_NUMBER_ID", "999")
    monkeypatch.setattr(pw.settings, "IARADIO_WA_TOKEN", "tok")
    text = AsyncMock(return_value=("w", None))
    monkeypatch.setattr(pw, "graph_request", AsyncMock(side_effect=MetaApiError("bad", status=400, code=131009)))
    monkeypatch.setattr(pw, "send_platform_text", text)
    wamid, error = await pw.send_platform_buttons("+5215511111111", pc.QUESTION, pc.BUTTONS, fallback=False)
    assert wamid is None and error
    text.assert_not_awaited()


@pytest.mark.asyncio
async def test_promo_solo_a_quien_no_paga(monkeypatch):
    """Precio Fundador (decisión 2026-12-15): no les llega a los que ya pagan ni a
    los Fundadores, tampoco por su registro de interesado."""
    async with _Promos(monkeypatch) as p:
        paga, fundador = p._num(), p._num()
        async with AsyncSessionLocal() as db:
            payer = User(email=f"paga-{uuid.uuid4().hex[:6]}@ejemplo.com", password_hash="x", business_name="Paga",
                         phone=f"+{paga}", promo_consent="yes", subscription_status="active")
            founder = User(email=f"fund-{uuid.uuid4().hex[:6]}@ejemplo.com", password_hash="x", business_name="F",
                           phone=f"+{fundador}", promo_consent="yes", is_founder=True)
            db.add_all([payer, founder,
                        Contact(advertiser_id=p.account.id, phone=f"+{paga}", promo_consent="yes")])
            await db.commit()
            p.owner_ids += [payer.id, founder.id]
            summary = await ip.summary(db, p.redis)
            assert summary["eligible_not_paying"] <= summary["eligible"] - 2
            with pytest.raises(ip.PromoError):
                await ip.start(db, p.redis, "promo_diciembre", "es_MX", audience="nadie")
            active = await ip.start(db, p.redis, "promo_diciembre", "es_MX", audience="not_paying")
            assert active["audience"] == "not_paying"
            await ip.run(db, p.redis, now=NOON_MX)
        sent = p.sent_to()
        assert p.n["owner_yes"] in sent and p.n["lead_yes"] in sent  # en prueba e interesado sí
        assert paga not in sent and fundador not in sent


@pytest.mark.asyncio
async def test_promo_a_todos_incluye_a_quien_paga(monkeypatch):
    async with _Promos(monkeypatch) as p:
        paga = p._num()
        async with AsyncSessionLocal() as db:
            payer = User(email=f"paga-{uuid.uuid4().hex[:6]}@ejemplo.com", password_hash="x", business_name="Paga",
                         phone=f"+{paga}", promo_consent="yes", subscription_status="active")
            db.add(payer)
            await db.commit()
            p.owner_ids.append(payer.id)
            await ip.start(db, p.redis, "promo_diciembre", "es_MX")
            await ip.run(db, p.redis, now=NOON_MX)
        assert paga in p.sent_to()
