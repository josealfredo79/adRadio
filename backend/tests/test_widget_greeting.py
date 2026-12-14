"""El chat web ya saluda al abrir: si el cliente solo dice "hola", se le
contesta fijo (sin IA) para que no salgan dos saludos casi iguales."""
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import delete
from starlette.requests import Request

from app.api.v1.widget import GREETING_FOLLOWUP, is_bare_greeting, widget_chat
from app.core.redis import close_redis
from app.database import AsyncSessionLocal, engine
from app.models.user import User


@pytest.mark.parametrize("text", ["hola", "Holaaa!!", "buenas tardes", "hola, qué tal 👋", "Buenos días", "ola"])
def test_bare_greetings(text):
    assert is_bare_greeting(text)


@pytest.mark.parametrize("text", ["hola tienen fundas?", "hola quiero 2", "que tal", "", "hola buenas tardes quiero una funda"])
def test_greeting_with_a_question_goes_to_the_bot(text):
    assert not is_bare_greeting(text)


def _request() -> Request:
    return Request({"type": "http", "method": "POST", "path": "/api/v1/widget/chat/x", "headers": [],
                    "client": (f"test-{uuid.uuid4()}", 123), "query_string": b""})


@pytest.mark.asyncio
async def test_hola_gets_fixed_reply_without_ai():
    await engine.dispose()
    await close_redis()
    async with AsyncSessionLocal() as db:
        user = User(email=f"{uuid.uuid4()}@test.com", password_hash="x", business_name="CityCell")
        db.add(user)
        await db.commit()
        user_id = user.id
    try:
        with patch("app.services.rag_service.answer_with_rag", new_callable=AsyncMock) as rag:
            async with AsyncSessionLocal() as db:
                out = await widget_chat(request=_request(), advertiser_id=user_id,
                                        body={"message": "Hola!"}, db=db, redis=None)
            rag.assert_not_called()
            assert out["reply"] == GREETING_FOLLOWUP

            async with AsyncSessionLocal() as db:
                await widget_chat(request=_request(), advertiser_id=user_id,
                                  body={"message": "hola, ¿tienen fundas?"}, db=db, redis=None)
            rag.assert_called_once()
    finally:
        await engine.dispose()
        async with AsyncSessionLocal() as db:
            await db.execute(delete(User).where(User.id == user_id))
            await db.commit()
        await engine.dispose()
        await close_redis()
