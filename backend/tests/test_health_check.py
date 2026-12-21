"""Chequeo diario 8 am (spec docs/specs/2026-12-02-vigilancia-y-autoarreglo.md, Fase B, casos 6-11).

Base y Redis reales; solo se simulan las llamadas que salen (IA, Voyage, Meta)."""
import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import anthropic
import httpx
import pytest
import redis.asyncio as aioredis
from sqlalchemy import delete

from app.config import settings
from app.core import error_counter
from app.database import AsyncSessionLocal, engine
from app.models.user import User
from app.services import health_check as hc
from app.workers.celery_app import celery_app

TUESDAY = datetime(2026, 12, 15, 14, 0, tzinfo=timezone.utc)  # 8:00 am en México
MONDAY = datetime(2026, 12, 14, 14, 0, tzinfo=timezone.utc)


def _auth_error():
    return anthropic.AuthenticationError(
        "invalid x-api-key", response=httpx.Response(401, request=httpx.Request("POST", "https://x")), body=None)


def _probes(**result):
    """{nombre: None (contesta) | excepción}."""
    def make(error):
        async def fn():
            if error is not None:
                raise error
        return fn
    return patch.object(hc, "_ai_probes", lambda: [(n, make(e)) for n, e in result.items()])


@pytest.fixture(autouse=True)
def no_retry_wait(monkeypatch):
    monkeypatch.setattr(hc, "RETRY_WAIT_S", 0)


@pytest.fixture
async def redis():
    client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    keys = [hc.SENT_KEY.format(d) for d in ("2026-12-14", "2026-12-15")]
    keys += [error_counter.day_key(TUESDAY - timedelta(days=n)) for n in range(8)]
    await client.delete(*keys)
    yield client
    await client.delete(*keys)
    await client.aclose()


@pytest.fixture
def quiet_outside():
    """Voyage y Meta contestan bien; nada sale de verdad."""
    with patch("app.services.embedding_service.get_embedding", AsyncMock(return_value=[0.1])), \
            patch("app.services.platform_whatsapp.platform_token", AsyncMock(return_value="tok")), \
            patch("app.services.meta_client.graph_request", AsyncMock(return_value={"quality_rating": "GREEN"})), \
            patch("app.services.platform_whatsapp.send_platform_text",
                  AsyncMock(return_value=("wamid", None))) as send:
        yield send


async def _run(redis, now=TUESDAY):
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        return await hc.daily_check(db, redis, now=now)


@pytest.mark.asyncio
async def test_daily_check_reports_dead_ai_key(redis, quiet_outside, monkeypatch):
    monkeypatch.setattr(settings, "VOYAGE_API_KEY", "")
    with _probes(Groq=None, Gemini=None, Anthropic=_auth_error(), Mistral=TimeoutError()):
        text = await _run(redis)
    assert "Anthropic: la llave no sirve" in text and "ANTHROPIC_API_KEY" in text
    assert "Mistral: no contestó (TimeoutError)" in text
    assert "IA funcionando: 2 de 4 (Groq, Gemini)" in text and not text.startswith("🔴")


@pytest.mark.asyncio
async def test_ai_that_fails_once_is_asked_again_before_alarming():
    """Gemini "no contestó" el 20-dic y al día siguiente sí: una falla de red
    pasajera se vuelve a preguntar; una llave mala no (no va a cambiar)."""
    calls = {"Gemini": 0, "Anthropic": 0}

    def flaky(name, error_first, error_after):
        async def fn():
            calls[name] += 1
            raise_ = error_first if calls[name] == 1 else error_after
            if raise_ is not None:
                raise raise_
        return fn

    probes = [("Groq", AsyncMock(return_value=None)),
              ("Gemini", flaky("Gemini", ConnectionError("blip"), None)),
              ("Anthropic", flaky("Anthropic", _auth_error(), _auth_error()))]
    report = hc.Report()
    with patch.object(hc, "_ai_probes", lambda: probes):
        await hc.check_ai(report)
    assert calls == {"Gemini": 2, "Anthropic": 1}
    assert report.ai_ok == ["Groq", "Gemini"]
    assert len(report.problems) == 1 and report.problems[0].startswith("Anthropic: la llave no sirve")


@pytest.mark.asyncio
async def test_daily_check_urgent_when_ai_chain_thin(redis, quiet_outside, monkeypatch):
    monkeypatch.setattr(settings, "VOYAGE_API_KEY", "")
    with _probes(Groq=None, Gemini=TimeoutError()):
        text = await _run(redis)
    assert text.startswith("🔴 URGENTE") and "Solo 1 servicio(s) de IA funcionando" in text


@pytest.mark.asyncio
async def test_daily_check_voyage_meta_quality(redis, quiet_outside, monkeypatch):
    monkeypatch.setattr(settings, "VOYAGE_API_KEY", "v")
    monkeypatch.setattr(settings, "IARADIO_WA_PHONE_NUMBER_ID", "123")
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        shop = User(email=f"{uuid.uuid4()}@test.com", password_hash="x", business_name="Celulares Uno",
                    meta_phone_number_id=f"pn-{uuid.uuid4()}", meta_quality_rating="RED")
        db.add(shop)
        await db.commit()
    try:
        with _probes(Groq=None, Gemini=None), \
                patch("app.services.embedding_service.get_embedding", AsyncMock(side_effect=TimeoutError())), \
                patch("app.services.meta_client.graph_request", AsyncMock(return_value={"quality_rating": "YELLOW"})):
            text = await _run(redis)
        assert "Voyage) falló (TimeoutError)" in text
        assert "Número central de IaRadio: calidad amarilla" in text
        assert "Número de Celulares Uno: calidad roja" in text

        await redis.delete(hc.SENT_KEY.format("2026-12-15"))
        with _probes(Groq=None, Gemini=None), patch("app.services.meta_client.graph_request",
                                                    AsyncMock(side_effect=RuntimeError("401"))):
            text = await _run(redis)
        assert text.startswith("🔴") and "Número central de Meta: la llave no funciona" in text
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(User).where(User.id == shop.id))
            await db.commit()


@pytest.mark.asyncio
async def test_daily_check_groups_errors(redis, quiet_outside, monkeypatch):
    monkeypatch.setattr(settings, "VOYAGE_API_KEY", "")
    handler = error_counter.ErrorCounter(settings.REDIS_URL)
    log = logging.getLogger("app.services.prueba")
    log.addHandler(handler)
    log.propagate = False  # que no lo cuente también el contador del logger raíz
    try:
        with patch.object(error_counter, "day_key", lambda day=None: error_counter.KEY.format("2026-12-14")):
            for _ in range(3):
                try:
                    raise ValueError("el cliente +5215512345678 dijo algo")
                except ValueError:
                    log.exception("falló con Ana López +5215512345678")
            for i in range(2):
                log.error("otro error de %s", f"+52155{i}")
            log.warning("esto no cuenta")
    finally:
        log.removeHandler(handler)
        log.propagate = True
    await redis.hincrby(error_counter.day_key(TUESDAY - timedelta(days=1)), "x.py:1 A", 1)
    with _probes(Groq=None, Gemini=None):
        text = await _run(redis)
    assert "Errores del sistema ayer: 6." in text
    assert "3× app.services.prueba test_health_check.py:" in text and "ValueError" in text
    assert "+52155" not in text and "Ana" not in text


@pytest.mark.asyncio
async def test_daily_check_silent_when_ok(redis, quiet_outside, monkeypatch):
    monkeypatch.setattr(settings, "VOYAGE_API_KEY", "v")
    with _probes(Groq=None, Gemini=None, Mistral=None), patch.object(hc, "check_meta", AsyncMock()), \
            patch.object(hc, "send_summary", AsyncMock(return_value=1)) as send:
        assert await _run(redis) is None
        send.assert_not_called()
        text = await _run(redis, now=MONDAY)
        # La misma mañana no se repite aunque beat lo dispare otra vez.
        assert await _run(redis, now=MONDAY) is None
    assert text.startswith("✅ IaRadio bien esta semana") and "IA funcionando: 3 de 3" in text
    assert "Mensajes de clientes:" in text and send.await_count == 1


@pytest.mark.asyncio
async def test_daily_check_sends_to_admin(redis, quiet_outside, monkeypatch):
    monkeypatch.setattr(settings, "VOYAGE_API_KEY", "")
    phone = f"+52155{uuid.uuid4().int % 10**8:08d}"
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        admin = User(email=f"{uuid.uuid4()}@test.com", password_hash="x", role="admin", phone=phone)
        db.add(admin)
        await db.commit()
    try:
        with _probes(Groq=None, Gemini=TimeoutError()):
            text = await _run(redis)
        calls = [c for c in quiet_outside.await_args_list if c.args[0] == phone]
        assert len(calls) == 1 and calls[0].args[1] == text
        assert calls[0].kwargs["template"] == ("alerta_iaradio", [text])
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(User).where(User.id == admin.id))
            await db.commit()


def test_daily_check_runs_at_8am_mexico():
    entry = celery_app.conf.beat_schedule["daily-health-check"]
    assert entry["task"] == "app.workers.tasks.daily_health_check"
    assert entry["schedule"].hour == {14} and entry["schedule"].minute == {0}


@pytest.mark.asyncio
async def test_daily_check_falls_back_to_email_when_whatsapp_fails(redis, quiet_outside, monkeypatch):
    # Revisor 2026-12-10: si se vence la llave del central, el aviso urgente no puede perderse.
    monkeypatch.setattr(settings, "VOYAGE_API_KEY", "")
    quiet_outside.return_value = (None, "token vencido")
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        admin = User(email=f"{uuid.uuid4()}@test.com", password_hash="x", role="admin",
                     phone=f"+52155{uuid.uuid4().int % 10**8:08d}")
        db.add(admin)
        await db.commit()
    try:
        with _probes(Groq=None, Gemini=TimeoutError()), \
                patch("app.core.email.send_email", AsyncMock(return_value=True)) as mail:
            text = await _run(redis)
        sent_to = [c.args[0] for c in mail.await_args_list]
        assert admin.email in sent_to and "Chequeo diario" in mail.await_args.args[1]
        assert "Gemini: no contestó" in text
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(User).where(User.id == admin.id))
            await db.commit()


def test_error_counter_pauses_when_redis_is_down():
    handler = error_counter.ErrorCounter("redis://127.0.0.1:1/0")  # nadie escucha ahí
    record = logging.LogRecord("app.x", logging.ERROR, __file__, 1, "falló", None, None)
    handler.emit(record)  # no truena
    assert handler._paused_until > 0
    with patch.object(handler, "_redis") as r:
        handler.emit(record)
        r.assert_not_called()


def test_anthropic_without_credit_counts_as_dead_key():
    e = anthropic.BadRequestError(
        "Your credit balance is too low to access the Anthropic API.",
        response=httpx.Response(400, request=httpx.Request("POST", "https://x")), body=None)
    assert hc._is_auth_error(e) is True


def test_worker_code_uses_the_worker_engine():
    """platform_token y el conteo del plan corren en la web y en el worker: en
    el worker, el grupo de conexiones de la web tronaba con "Event loop is
    closed" al cerrar una conexión de un asyncio.run anterior (19-dic)."""
    from app.database import ContextSessionLocal, _get_celery_engine
    from app.database import engine as web_engine
    from app.workers.task_helpers.common import run_async

    async def bind():
        session = ContextSessionLocal()
        try:
            return session.bind
        finally:
            await session.close()

    assert run_async(bind()) is _get_celery_engine()
    assert asyncio.run(bind()) is web_engine
