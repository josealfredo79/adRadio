"""
Shared pytest fixtures for IaRadio backend tests.
Provides mock DB sessions, test settings, and test user factories
that work WITHOUT a real PostgreSQL database.
"""
from pathlib import Path

from dotenv import load_dotenv

# Los tests usan SIEMPRE una base local (Docker en la compu, el servicio de
# Postgres en el CI) — nunca Neon. La rama de pruebas de Neon vivía en el mismo
# proyecto que producción y compartía su cuota de cómputo: correr la suite
# agotó la cuota y tumbó producción (2026-09-19). .env.test (local, no va al
# repo) se carga antes de cualquier import de app.*; scripts/test_local.sh
# levanta Postgres y Redis en Docker y corre la suite.
load_dotenv(Path(__file__).resolve().parent.parent / ".env.test", override=True)

import os

# Que la app no lea backend/.env (producción) en los tests: solo .env.test y el entorno.
os.environ["APP_ENV_FILE"] = ""

_LOCAL_DB_HOSTS = ("@localhost", "@127.0.0.1", "@postgres:", "@db:")
_db_url = os.environ.get("DATABASE_URL", "")
if not any(h in _db_url for h in _LOCAL_DB_HOSTS):
    raise RuntimeError(
        "Los tests solo corren contra una base LOCAL (localhost). DATABASE_URL apunta a otro lado "
        f"({_db_url.split('@')[-1].split('/')[0] or 'sin definir'}). Usa scripts/test_local.sh."
    )

# Fake encryption key so tests never depend on (or use) production's from
# backend/.env, and work in CI where there is no .env at all. Env vars beat the
# .env file in pydantic-settings, so this wins over the production value.
os.environ.setdefault("ENCRYPTION_KEY", "dGVzdC1rZXktdGVzdC1rZXktdGVzdC1rZXktMzJieXQ=")

import logging
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

logger = logging.getLogger(__name__)


@pytest.fixture(autouse=True)
async def _reset_async_singletons():
    """
    Force fresh DB/Redis connections bound to the *current* test's event loop.

    `app.database.engine` and `app.core.redis._redis_pool` are lazy
    module-level singletons that pool live connections tied to whichever
    event loop was running when they were first created. That's fine in
    production (one process = one long-lived loop), but under
    pytest-asyncio each test function gets its own event loop, so a
    connection pooled during one integration test raises "Event loop is
    closed" / "attached to a different loop" the moment a later test in
    the session tries to reuse it. Disposing/clearing here avoids that.
    """
    try:
        from app.database import engine
        await engine.dispose()
    except Exception:
        logger.debug("Engine dispose failed during test reset", exc_info=True)
    try:
        import app.core.redis as redis_module
        if redis_module._redis_pool is not None:
            try:
                await redis_module._redis_pool.aclose()
            except Exception:
                logger.debug("Redis pool close failed during test reset", exc_info=True)
            redis_module._redis_pool = None
    except Exception:
        logger.debug("Redis pool reset failed during test reset", exc_info=True)
    # Llaves marcadas como muertas (llm_client) no deben pasar de una prueba a otra.
    try:
        from app.services import llm_client
        llm_client._dead_keys.clear()
    except Exception:
        logger.debug("LLM dead-key reset failed during test reset", exc_info=True)
    # Rate-limit counters (e.g. register's 3/minute) would otherwise carry over
    # between tests that all come from the same test-client IP.
    try:
        from app.core.rate_limiter import limiter
        limiter.reset()
    except Exception:
        logger.debug("Rate limiter reset failed during test reset", exc_info=True)
    yield


@pytest.fixture
def mock_db():
    """Returns a mock AsyncSession for service-layer tests."""
    db = AsyncMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.refresh = AsyncMock()
    db.delete = AsyncMock()
    db.execute = AsyncMock()
    return db


@pytest.fixture
def test_user():
    """Returns a mock advertiser User for use in service tests."""
    from app.models.user import User

    user = MagicMock(spec=User)
    user.id = uuid.uuid4()
    user.email = "test@example.com"
    user.business_name = "Test Business"
    user.business_category = "restaurant"
    user.city = "Test City"
    user.country = "MX"
    user.role = "advertiser"
    user.email_verified = True
    user.subscription_status = "active"
    user.current_plan = "growth"
    user.messages_remaining = 500
    user.whatsapp_number = "+525511111111"
    user.whatsapp_number_source = "shared"
    user.language = "es"
    user.bot_personality = "professional"
    user.bot_name = "Asistente"
    user.bot_instructions = None
    user.widget_color = "#25D366"
    user.widget_greeting = "¡Hola!"
    user.widget_position = "right"
    user.white_label = {}
    user.logo_url = None
    user.phone = None
    user.stripe_customer_id = None
    user.cancel_at_period_end = False
    user.google_refresh_token = None
    user.google_calendar_connected = False
    user.plan_expires_at = None
    user.meta_waba_id = None
    user.meta_phone_number_id = None
    user.meta_display_phone_number = None
    user.meta_verified_name = None
    user.meta_token_cipher = None
    user.meta_token_iv = None
    user.meta_token_tag = None
    user.meta_connection_status = "not_connected"
    user.meta_app_id = None
    user.meta_app_secret_cipher = None
    user.meta_app_secret_iv = None
    user.meta_app_secret_tag = None
    user.meta_webhook_configured = False
    user.meta_verification_status = "not_started"
    user.meta_pin_cipher = None
    user.meta_pin_iv = None
    user.meta_pin_tag = None
    user.closer_config = None
    user.business_hours = None
    user.meta_utility_template_status = "not_configured"
    user.meta_utility_template_name = None
    user.meta_appointment_template_name = None
    user.wa_app_since = None
    user.wa_app_owner_seen_at = None
    user.meta_radio_invite_template_name = None
    user.meta_quality_rating = None
    user.meta_messaging_tier = None
    user.meta_send_throttle_per_hour = 60
    user.meta_connected_at = None
    user.meta_coexistence = False
    user.billing_exempt = False
    user.trial_extended_at = None
    user.last_seen_at = None
    return user


@pytest.fixture
def test_admin():
    """Returns a mock admin User."""
    from app.models.user import User

    user = MagicMock(spec=User)
    user.id = uuid.uuid4()
    user.email = "admin@iaradio.app"
    user.role = "admin"
    user.subscription_status = "active"
    user.current_plan = "enterprise"
    return user


@pytest.fixture
def mock_redis():
    """Returns a mock async Redis client."""
    redis = AsyncMock()
    redis.get = AsyncMock(return_value=None)
    redis.setex = AsyncMock()
    redis.set = AsyncMock()
    redis.delete = AsyncMock()
    redis.ping = AsyncMock(return_value=True)
    redis.keys = AsyncMock(return_value=[])
    return redis


@pytest.fixture(autouse=True)
def no_posthog():
    """Disable PostHog during tests by clearing the API key."""
    with patch("app.services.analytics_service.settings") as mock:
        mock.POSTHOG_API_KEY = ""
        yield
