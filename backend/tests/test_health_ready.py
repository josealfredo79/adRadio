"""/health/ready (para el monitoreo externo) revisa base de datos, Redis y la
señal de vida del worker de verdad, y contesta 503 si alguno falla — /health
solo dice que el proceso vive."""
import time
from unittest.mock import AsyncMock, patch

import pytest

from app.config import settings
from app.core.redis import get_redis
from app.main import health_ready
from app.services import heartbeat


@pytest.fixture
async def worker_alive():
    heartbeat.record_sync(settings.REDIS_URL)
    yield
    await (await get_redis()).delete(heartbeat.KEY)


@pytest.mark.asyncio
async def test_ready_when_database_and_redis_answer(worker_alive):
    assert await health_ready() == {"status": "ok"}


@pytest.mark.asyncio
async def test_health_ready_reports_stale_worker():
    """Caso 4 de la spec 2026-12-02-vigilancia-y-autoarreglo: worker o beat parados."""
    redis = await get_redis()
    await redis.set(heartbeat.KEY, str(int(time.time()) - heartbeat.STALE_AFTER - 60))
    try:
        out = await health_ready()
        assert out.status_code == 503
        assert b'"failing":["worker"]' in out.body
    finally:
        await redis.delete(heartbeat.KEY)


@pytest.mark.asyncio
async def test_health_ready_reports_worker_that_never_started():
    await (await get_redis()).delete(heartbeat.KEY)
    out = await health_ready()
    assert b'"failing":["worker"]' in out.body


def test_worker_heartbeat_task_and_schedule():
    from app.workers.celery_app import celery_app
    from app.workers.tasks import worker_heartbeat

    entry = celery_app.conf.beat_schedule["worker-heartbeat"]
    assert entry["task"] == "app.workers.tasks.worker_heartbeat" and entry["schedule"] <= 300
    # Beat publica en "campaigns" (el worker no atiende la cola por defecto).
    assert celery_app.conf.task_routes["app.workers.tasks.worker_heartbeat"] == {"queue": "campaigns"}
    worker_heartbeat()


@pytest.mark.asyncio
async def test_503_naming_what_fails_without_details():
    broken = AsyncMock()
    broken.ping.side_effect = ConnectionError("redis caído, con datos internos")
    with patch("app.core.redis.get_redis", AsyncMock(return_value=broken)):
        out = await health_ready()
    assert out.status_code == 503
    assert b'"failing":["redis"]' in out.body
    assert b"internos" not in out.body


@pytest.mark.asyncio
async def test_worker_heartbeat_task_records_fresh_signal():
    redis = await get_redis()
    await redis.delete(heartbeat.KEY)
    from app.workers.tasks import worker_heartbeat

    worker_heartbeat()
    assert not await heartbeat.is_stale(redis)
    await redis.delete(heartbeat.KEY)
