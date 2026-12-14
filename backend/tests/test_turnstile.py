"""Cloudflare Turnstile (spec docs/specs/2026-12-10-turnstile.md). Base y Redis
reales donde aplica; solo se simula a Cloudflare (MockTransport) y el envío del WhatsApp."""
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import HTTPException

from app.api.v1.customer_account import request_code
from app.api.v1.join import join_code
from app.api.v1.widget import turnstile_config, widget_capture_lead, widget_chat
from app.config import settings
from app.core import turnstile
from app.database import AsyncSessionLocal
from tests.test_customer_account import MemRedis
from tests.test_customer_account import _request as _mereq
from tests.test_join import _cleanup as _cleanup_join
from tests.test_join import _on, _request, _seed  # noqa: F401  (_on: fixture autouse)
from tests.test_portal_web_shift import FakeRedis
from tests.test_widget_endpoints import _cleanup, _seed_user
from tests.test_widget_endpoints import _request as _wreq

GOOD, BAD = "token-bueno", "token-malo"


@pytest.fixture
def on(monkeypatch):
    """Turnstile prendido y Cloudflare simulado: GOOD pasa, lo demás no."""
    monkeypatch.setattr(settings, "TURNSTILE_SITE_KEY", "0x4AAA-sitio")
    monkeypatch.setattr(settings, "TURNSTILE_SECRET_KEY", "0x4AAA-secreta")
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        form = dict(x.split("=", 1) for x in req.content.decode().split("&"))
        seen.append(form)
        ok = form.get("response") == GOOD and form.get("secret") == "0x4AAA-secreta"
        return httpx.Response(200, json={"success": ok, "error-codes": [] if ok else ["invalid-input-response"]})

    real = httpx.AsyncClient
    with patch.object(turnstile.httpx, "AsyncClient",
                      lambda **kw: real(transport=httpx.MockTransport(handler), **kw)):
        yield seen


@pytest.mark.asyncio
async def test_caso1_without_keys_nothing_changes():
    assert await turnstile.verify(None, "1.2.3.4", "x") is True
    assert await turnstile_config() == {"site_key": ""}


@pytest.mark.asyncio
async def test_caso1_site_key_is_served_only_when_on(on):
    assert await turnstile_config() == {"site_key": "0x4AAA-sitio"}


@pytest.mark.asyncio
async def test_caso2_portal_code_needs_a_human(on, monkeypatch):
    monkeypatch.setattr(settings, "CUSTOMER_ACCOUNT_OPEN", "all")
    send = AsyncMock(return_value=True)
    with patch("app.api.v1.customer_account.send_code", send):
        for token in (None, BAD):
            with pytest.raises(HTTPException) as e:
                async with AsyncSessionLocal() as db:
                    await request_code(request=_mereq(), body={"phone": "55 0000 0002", "turnstile_token": token},
                                       db=db, redis=MemRedis())
            assert e.value.status_code == 400 and "persona" in e.value.detail
        send.assert_not_awaited()
        async with AsyncSessionLocal() as db:
            await request_code(request=_mereq(), body={"phone": "55 0000 0002", "turnstile_token": GOOD},
                               db=db, redis=MemRedis())
    send.assert_awaited_once()
    assert on[-1]["response"] == GOOD


@pytest.mark.asyncio
async def test_caso3_join_code_needs_a_human(on):
    uid, slug = await _seed()
    try:
        send = AsyncMock(return_value=True)
        with patch("app.api.v1.join.send_code", send):
            with pytest.raises(HTTPException):
                async with AsyncSessionLocal() as db:
                    await join_code(request=_request(), slug=slug, body={"name": "Ana", "phone": "5511112222"},
                                    db=db, redis=MemRedis())
            send.assert_not_awaited()
            async with AsyncSessionLocal() as db:
                await join_code(request=_request(), slug=slug,
                                body={"name": "Ana", "phone": "5511112222", "turnstile_token": GOOD},
                                db=db, redis=MemRedis())
        send.assert_awaited_once()
    finally:
        await _cleanup_join(uid)


@pytest.mark.asyncio
async def test_caso4_leaving_data_needs_a_human(on):
    uid = await _seed_user(business_name="Tacos")
    try:
        with pytest.raises(HTTPException) as e:
            async with AsyncSessionLocal() as db:
                await widget_capture_lead(request=_wreq(method="POST"), advertiser_id=uid,
                                          body={"name": "Bot", "phone": "+5215511112222"}, db=db, redis=FakeRedis())
        assert e.value.status_code == 400
    finally:
        await _cleanup([uid])


@pytest.mark.asyncio
async def test_caso5_first_anonymous_message_needs_a_human_the_rest_do_not(on):
    uid = await _seed_user(business_name="Tacos")
    redis = FakeRedis()
    try:
        rag = AsyncMock(return_value="¡Hola! Abrimos a las 9.")
        with patch("app.services.rag_service.answer_with_rag", rag):
            async with AsyncSessionLocal() as db:
                out = await widget_chat(request=_wreq(method="POST"), advertiser_id=uid,
                                        body={"message": "¿a qué hora abren?", "session_id": "s-bot"}, db=db, redis=redis)
            assert out["reply"] == turnstile.NOT_HUMAN and out["turnstile"] is True and rag.await_count == 0
            replies = []
            for body in ({"message": "¿a qué hora abren?", "session_id": "s1", "turnstile_token": GOOD},
                         {"message": "¿y mañana?", "session_id": "s1"}):
                async with AsyncSessionLocal() as db:
                    replies.append((await widget_chat(request=_wreq(method="POST"), advertiser_id=uid,
                                                      body=body, db=db, redis=redis))["reply"])
        assert replies == ["¡Hola! Abrimos a las 9."] * 2 and len(on) == 2  # el del bot y el 1º con token; el 2º mensaje ya no pregunta
    finally:
        await _cleanup([uid])


@pytest.mark.asyncio
async def test_caso6_cloudflare_down_lets_people_through(monkeypatch):
    monkeypatch.setattr(settings, "TURNSTILE_SITE_KEY", "s")
    monkeypatch.setattr(settings, "TURNSTILE_SECRET_KEY", "k")
    real = httpx.AsyncClient

    def down(req):
        raise httpx.ConnectTimeout("sin red", request=req)

    for transport in (httpx.MockTransport(down), httpx.MockTransport(lambda r: httpx.Response(503))):
        with patch.object(turnstile.httpx, "AsyncClient", lambda transport=transport, **kw: real(transport=transport, **kw)):
            assert await turnstile.verify("lo-que-sea", "1.2.3.4", "x") is True
            # El navegador tampoco pudo sacar la verificación: pasa igual.
            assert await turnstile.verify(None, "1.2.3.4", "x") is True


def test_caso8_both_content_policies_allow_cloudflare():
    root = Path(__file__).resolve().parents[2]
    html = (root / "frontend" / "index.html").read_text()
    main = (root / "backend" / "app" / "main.py").read_text()
    csp = next(line for line in html.splitlines() if "Content-Security-Policy" in line)
    for directive in ("script-src", "frame-src"):
        part = csp.split(directive, 1)[1].split(";", 1)[0]
        assert "https://challenges.cloudflare.com" in part, directive
    assert main.count("https://challenges.cloudflare.com") >= 3
