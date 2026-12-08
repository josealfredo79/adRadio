"""Conectar WhatsApp guiado — un test por caso de servidor de
docs/specs/2026-12-08-conectar-whatsapp-guiado.md. BD y Redis de verdad; solo el
envío por WhatsApp (Meta) se simula."""
import uuid
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import delete

from app.config import settings
from app.database import AsyncSessionLocal, engine
from app.models.user import User
from app.services import coexistence_service as coex
from app.services import wa_guide_service as guide

TODAY = date(2026, 12, 8)
PILOT = "piloto@negocio.mx"


@pytest.fixture(autouse=True)
def _pilot_on(monkeypatch):
    monkeypatch.setattr(settings, "META_APP_ID", "123")
    monkeypatch.setattr(settings, "META_EMBEDDED_SIGNUP_CONFIG_ID", "cfg")
    monkeypatch.setattr(settings, "META_EMBEDDED_SIGNUP_ENABLED", True)
    monkeypatch.setattr(settings, "META_EMBEDDED_SIGNUP_ADMINS_ONLY", True)
    monkeypatch.setattr(settings, "META_EMBEDDED_SIGNUP_TEST_EMAILS", f"otro@x.mx, {PILOT.upper()}")
    monkeypatch.setattr(settings, "IARADIO_WA_PHONE_NUMBER_ID", "central-1")


@pytest.fixture
def notify():
    with patch("app.services.owner_notify.notify_owner", AsyncMock(return_value="central")) as m:
        yield m


async def _seed(email=None, **kw):
    await engine.dispose()
    tag = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        user = User(email=email or f"{tag}@test.com", password_hash="x", business_name="INVE hogar",
                    meta_phone_number_id="pn-" + tag, meta_waba_id="waba-" + tag, **kw)
        db.add(user)
        await db.commit()
        return user.id


async def _cleanup(*ids):
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        for uid in ids:
            await db.execute(delete(User).where(User.id == uid))
        await db.commit()
    await engine.dispose()


async def _user(uid) -> User:
    async with AsyncSessionLocal() as db:
        return await db.get(User, uid)


async def _post(app):
    from httpx import ASGITransport, AsyncClient

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        return await c.post("/api/v1/me/whatsapp-guide/app-started")


async def _daily():
    async with AsyncSessionLocal() as db:
        return await guide.send_daily_notices(db, TODAY)


async def _account_update(uid, value):
    async with AsyncSessionLocal() as db:
        return await coex.handle_account_update(db, await db.get(User, uid), value)


class TestReadyToConnect:
    @pytest.mark.asyncio
    async def test_caso6_app_started_saves_today(self, notify):
        """Caso 6: al tocar "Ya lo hice" en la guía se guarda la fecha en la base."""
        from fastapi import Depends

        import app.main as main_module
        from app.api.deps import get_current_user
        from app.database import get_db

        uid = await _seed(role="admin")

        async def _db():
            async with AsyncSessionLocal() as db:
                yield db

        async def _current(db=Depends(get_db)):
            return await db.get(User, uid)

        main_module.app.dependency_overrides[get_db] = _db
        main_module.app.dependency_overrides[get_current_user] = _current
        try:
            with patch.object(guide, "_today", return_value=TODAY):
                r = await _post(main_module.app)
            assert r.status_code == 200
            assert r.json()["wa_app_since"] == TODAY.isoformat()
            assert (await _user(uid)).wa_app_since == TODAY
        finally:
            main_module.app.dependency_overrides.clear()
            await _cleanup(uid)

    @pytest.mark.asyncio
    async def test_caso12_app_started_refused_outside_pilot(self, notify):
        from fastapi import Depends

        import app.main as main_module
        from app.api.deps import get_current_user
        from app.database import get_db

        uid = await _seed(role="advertiser")

        async def _db():
            async with AsyncSessionLocal() as db:
                yield db

        async def _current(db=Depends(get_db)):
            return await db.get(User, uid)

        main_module.app.dependency_overrides[get_db] = _db
        main_module.app.dependency_overrides[get_current_user] = _current
        try:
            r = await _post(main_module.app)
            assert r.status_code == 403
            assert (await _user(uid)).wa_app_since is None
        finally:
            main_module.app.dependency_overrides.clear()
            await _cleanup(uid)

    @pytest.mark.asyncio
    async def test_caso8_day7_and_day14_ready_notice_once_each(self, notify):
        uid = await _seed(email=f"{uuid.uuid4().hex[:6]}@x.mx", role="admin",
                          wa_app_since=TODAY - timedelta(days=7))
        try:
            sent = await _daily()
            assert sent["ready"] == 1
            body = notify.call_args.args[1]
            assert "Ya puedes conectar" in body and "/app/settings?guia=whatsapp#whatsapp" in body
            # Panel: tarjeta "ready".
            assert guide.panel_notice(await _user(uid), TODAY) == "ready"
            # Día 8: ya se avisó, no se repite.
            async with AsyncSessionLocal() as db:
                await guide.send_daily_notices(db, TODAY + timedelta(days=1))
            assert notify.await_count == 1
            # Día 14: segundo y último aviso.
            async with AsyncSessionLocal() as db:
                await guide.send_daily_notices(db, TODAY + timedelta(days=7))
            assert notify.await_count == 2
            # Día 21: ya no se insiste.
            async with AsyncSessionLocal() as db:
                await guide.send_daily_notices(db, TODAY + timedelta(days=14))
            assert notify.await_count == 2
        finally:
            await _cleanup(uid)

    @pytest.mark.asyncio
    async def test_caso8_before_day7_no_notice(self, notify):
        uid = await _seed(role="admin", wa_app_since=TODAY - timedelta(days=6))
        try:
            await _daily()
            notify.assert_not_awaited()
            assert guide.panel_notice(await _user(uid), TODAY) is None
        finally:
            await _cleanup(uid)


class TestKeepAppAlive:
    @pytest.mark.asyncio
    async def test_caso9_ten_days_without_owner_messages_reminds_once_a_week(self, notify):
        old = datetime.now(timezone.utc) - timedelta(days=11)
        uid = await _seed(role="admin", meta_connection_status="connected", meta_coexistence=True,
                          wa_app_owner_seen_at=old)
        try:
            assert (await _daily())["app_inactive"] == 1
            assert "Abre hoy tu WhatsApp Business" in notify.call_args.args[1]
            assert guide.panel_notice(await _user(uid), TODAY) == "app_inactive"
            # Caso 13: la tarea corre otra vez y no se repite en la semana.
            assert (await _daily())["app_inactive"] == 0
            assert notify.await_count == 1
        finally:
            await _cleanup(uid)

    @pytest.mark.asyncio
    async def test_caso9_owner_echo_resets_the_clock(self, notify):
        old = datetime.now(timezone.utc) - timedelta(days=11)
        uid = await _seed(role="admin", meta_connection_status="connected", meta_coexistence=True,
                          wa_app_owner_seen_at=old)
        try:
            now_ts = int(datetime.now(timezone.utc).timestamp())
            with patch("app.services.realtime.publish_conversation_event", AsyncMock()):
                async with AsyncSessionLocal() as db:
                    user = await db.get(User, uid)
                    await coex.handle_echoes(db, None, user, {"message_echoes": [{
                        "from": "5219531112233", "to": "5219535550001", "id": f"wamid.{uuid.uuid4().hex}",
                        "timestamp": str(now_ts), "type": "text", "text": {"body": "Ya voy"}}]})
            user = await _user(uid)
            assert user.wa_app_owner_seen_at > old
            assert guide.panel_notice(user, TODAY) is None
            assert (await _daily())["app_inactive"] == 0
        finally:
            await _cleanup(uid)


class TestMetaDisconnects:
    @pytest.mark.asyncio
    async def test_caso10_offboarded_pauses_and_reconnected_restores(self, notify):
        from app.core.crypto import encrypt_secret
        from app.services.meta_service import _connection

        enc = encrypt_secret("EAAtoken")
        uid = await _seed(role="admin", meta_connection_status="connected", meta_coexistence=True,
                          meta_token_cipher=enc.cipher, meta_token_iv=enc.iv, meta_token_tag=enc.tag)
        try:
            assert await _account_update(uid, {"event": "ACCOUNT_OFFBOARDED"}) is True
            user = await _user(uid)
            assert user.meta_connection_status == "reconnecting"
            assert _connection(user) is None  # el bot no manda mientras
            assert guide.panel_notice(user, TODAY) == "reconnecting"
            notify.assert_not_awaited()  # sin aviso: se arregla solo

            assert await _account_update(uid, {"event": "ACCOUNT_RECONNECTED"}) is True
            user = await _user(uid)
            assert (user.meta_connection_status, user.meta_coexistence) == ("connected", True)
            assert _connection(user) is not None
        finally:
            await _cleanup(uid)

    @pytest.mark.asyncio
    async def test_caso10_reconnected_without_offboard_changes_nothing(self, notify):
        uid = await _seed(role="admin", meta_connection_status="not_connected")
        try:
            assert await _account_update(uid, {"event": "ACCOUNT_RECONNECTED"}) is False
            assert (await _user(uid)).meta_connection_status == "not_connected"
        finally:
            await _cleanup(uid)

    @pytest.mark.asyncio
    async def test_caso11_partner_removed_disconnects_and_notifies(self, notify):
        uid = await _seed(role="admin", meta_connection_status="connected", meta_coexistence=True)
        try:
            assert await _account_update(uid, {
                "event": "PARTNER_REMOVED",
                "disconnection_info": {"reason": "PRIMARY_INACTIVITY", "initiated_by": "SYSTEM"}}) is True
            user = await _user(uid)
            assert (user.meta_connection_status, user.meta_coexistence) == ("disconnected", False)
            assert guide.panel_notice(user, TODAY) == "disconnected"
            notify.assert_awaited_once()
            assert "Meta desconectó tu WhatsApp" in notify.call_args.args[1]
        finally:
            await _cleanup(uid)


class TestOnlyPilot:
    @pytest.mark.asyncio
    async def test_caso12_non_pilot_gets_no_notices_nor_cards(self, notify):
        old = datetime.now(timezone.utc) - timedelta(days=11)
        a = await _seed(role="advertiser", wa_app_since=TODAY - timedelta(days=7))
        b = await _seed(role="advertiser", meta_connection_status="connected", meta_coexistence=True,
                        wa_app_owner_seen_at=old)
        try:
            assert await _daily() == {"ready": 0, "app_inactive": 0, "disconnected": 0}
            notify.assert_not_awaited()
            assert guide.panel_notice(await _user(a), TODAY) is None
            assert guide.panel_notice(await _user(b), TODAY) is None
            # Meta lo quita: el estado sí cambia, pero sin aviso.
            await _account_update(b, {"event": "PARTNER_REMOVED"})
            notify.assert_not_awaited()
        finally:
            await _cleanup(a, b)

    @pytest.mark.asyncio
    async def test_caso12_tester_email_is_pilot(self, notify):
        uid = await _seed(email=f"{uuid.uuid4().hex[:4]}x@x.mx", role="advertiser")
        try:
            user = await _user(uid)
            assert guide.pilot_enabled(user) is False
            user.email = PILOT
            assert guide.pilot_enabled(user) is True
        finally:
            await _cleanup(uid)


class TestWeeklyCap:
    @pytest.mark.asyncio
    async def test_caso13_same_notice_twice_in_a_week_goes_once(self, notify):
        uid = await _seed(role="admin", meta_connection_status="connected")
        try:
            user = await _user(uid)
            assert await guide.send_notice(user, "disconnected") == "central"
            assert await guide.send_notice(user, "disconnected") is None
            assert notify.await_count == 1
        finally:
            await _cleanup(uid)


class TestMoneyReviewFindings:
    """Hallazgos del revisor-dinero: ningún aviso cobrado falso o repetido."""

    @pytest.mark.asyncio
    async def test_already_connected_before_deploy_gets_no_false_app_reminder(self, notify):
        # Conectado hace mucho y sin dato de su app: no "abre tu app"; el reloj empieza hoy.
        uid = await _seed(role="admin", meta_connection_status="connected", meta_coexistence=True,
                          meta_connected_at=datetime.now(timezone.utc) - timedelta(days=60))
        try:
            assert guide.panel_notice(await _user(uid), TODAY) is None
            assert (await _daily())["app_inactive"] == 0
            notify.assert_not_awaited()
            assert (await _user(uid)).wa_app_owner_seen_at is not None
        finally:
            await _cleanup(uid)

    @pytest.mark.asyncio
    async def test_reconnecting_or_disconnected_never_get_ready_notice(self, notify):
        a = await _seed(role="admin", meta_connection_status="reconnecting", wa_app_since=TODAY - timedelta(days=15))
        b = await _seed(role="admin", meta_connection_status="disconnected", wa_app_since=TODAY - timedelta(days=15))
        try:
            assert (await _daily())["ready"] == 0
            for uid in (a, b):
                assert guide.panel_notice(await _user(uid), TODAY) != "ready"
            notify.assert_not_awaited()
        finally:
            await _cleanup(a, b)

    @pytest.mark.asyncio
    async def test_partner_removed_twice_notifies_once(self, notify):
        uid = await _seed(role="admin", meta_connection_status="connected", meta_coexistence=True)
        try:
            assert await _account_update(uid, {"event": "PARTNER_REMOVED"}) is True
            assert await _account_update(uid, {"event": "PARTNER_REMOVED"}) is False
            assert notify.await_count == 1
        finally:
            await _cleanup(uid)

    @pytest.mark.asyncio
    async def test_redis_down_sends_nothing(self, notify):
        uid = await _seed(role="admin", wa_app_since=TODAY - timedelta(days=7))
        try:
            with patch("app.core.redis.get_redis_optional", AsyncMock(return_value=None)):
                assert (await _daily())["ready"] == 0
            notify.assert_not_awaited()
        finally:
            await _cleanup(uid)

    @pytest.mark.asyncio
    async def test_stuck_reconnecting_after_a_day_becomes_disconnected_and_notifies(self, notify):
        from app.core.redis import get_redis_optional

        uid = await _seed(role="admin", meta_connection_status="connected", meta_coexistence=True)
        try:
            await _account_update(uid, {"event": "ACCOUNT_OFFBOARDED"})
            # Al rato: sigue esperando, sin aviso.
            assert (await _daily())["disconnected"] == 0
            assert (await _user(uid)).meta_connection_status == "reconnecting"
            # Pasó más de un día sin ACCOUNT_RECONNECTED.
            redis = await get_redis_optional()
            old = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
            await redis.set(f"wa_guide_reconnecting:{uid}", old)
            assert (await _daily())["disconnected"] == 1
            assert (await _user(uid)).meta_connection_status == "disconnected"
            assert "Meta desconectó tu WhatsApp" in notify.call_args.args[1]
        finally:
            await _cleanup(uid)


class TestCopilotOpensGuide:
    """Casos 14-16: el Copiloto abre la guía de la mascota."""

    def _user(self, **kw):
        base = {"email": "a@x.mx", "role": "admin", "meta_connection_status": "not_connected"}
        base.update(kw)
        return User(**base)

    async def _chat(self, user, message, channel="panel"):
        from app.services import copilot_service

        llm = AsyncMock(side_effect=AssertionError("no debía llamar a la IA"))
        with patch.object(copilot_service, "_over_daily_limit", AsyncMock(return_value=False)), \
                patch.object(copilot_service.llm_client, "tool_completion", llm):
            try:
                return await copilot_service.handle_chat(None, user, message, [], channel=channel), llm
            except AssertionError:
                return None, llm

    @pytest.mark.asyncio
    @pytest.mark.parametrize("msg", [
        "¿Cómo conecto mi WhatsApp?", "quiero que el bot conteste en mi wasap",
        "ayúdame a vincular mi whats", "Quiero conectar mi WhatsApp",
    ])
    async def test_caso14_panel_and_voice_open_the_guide_without_ai(self, msg):
        for channel in ("panel", "voz"):
            result, llm = await self._chat(self._user(), msg, channel)
            assert result is not None, msg
            llm.assert_not_awaited()
            assert result["actions"][0]["tool"] == "open_whatsapp_guide"
            assert "te guía paso a paso" in result["reply"]

    @pytest.mark.asyncio
    async def test_caso15_by_whatsapp_sends_the_link(self):
        result, llm = await self._chat(self._user(), "¿cómo conecto mi whatsapp?", "whatsapp")
        llm.assert_not_awaited()
        assert result["actions"] == []
        assert "/app/settings?guia=whatsapp#whatsapp" in result["reply"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("user_kw,msg", [
        ({"role": "advertiser"}, "¿Cómo conecto mi WhatsApp?"),  # fuera del piloto
        ({"meta_connection_status": "connected"}, "¿Cómo conecto mi WhatsApp?"),  # ya conectado
        ({}, "¿Cuántos clientes me escribieron por WhatsApp?"),  # pidió otra cosa
        ({}, "Agrega un producto: funda de $150"),
    ])
    async def test_caso16_otherwise_the_ai_answers_as_always(self, user_kw, msg):
        _result, llm = await self._chat(self._user(**user_kw), msg)
        llm.assert_awaited()  # se fue a la IA como siempre
