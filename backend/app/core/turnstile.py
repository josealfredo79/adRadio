"""Verificación de Cloudflare Turnstile (spec docs/specs/2026-12-10-turnstile.md).

Turnstile distingue personas de robots, casi siempre sin que la persona haga
nada. El navegador obtiene un "token" de un solo uso y aquí se le pregunta a
Cloudflare si es bueno. Va donde un robot cuesta: códigos por WhatsApp (los
cobra Meta), "dejar mis datos" y el primer mensaje de un chat anónimo (IA).

- Sin TURNSTILE_SECRET_KEY: apagado, siempre deja pasar (caso 1).
- Cloudflare caído o lento: deja pasar y lo anota (caso 6, decisión del dueño:
  un cliente real nunca se queda trabado por Cloudflare; siguen el campo
  trampa y los topes por día de bot_guard.py).
"""
import logging

import httpx
from fastapi import HTTPException, Request

from app.config import settings

logger = logging.getLogger(__name__)

VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
TIMEOUT_S = 5.0
TOKEN_FIELD = "turnstile_token"
NOT_HUMAN = "No pudimos confirmar que eres persona. Recarga la página e intenta otra vez."


def enabled() -> bool:
    return bool(settings.TURNSTILE_SECRET_KEY and settings.TURNSTILE_SITE_KEY)


async def verify(token: str | None, ip: str | None, where: str) -> bool:
    if not enabled():
        return True
    # Sin token también se le pregunta a Cloudflare: si el navegador no pudo
    # sacarlo porque Cloudflare está caído, aquí tampoco contesta y se deja
    # pasar (caso 6); si Cloudflare sí contesta, lo rechaza.
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
            r = await client.post(VERIFY_URL, data={
                # Sin remoteip: detrás de Railway la IP del request se puede inventar.
                "secret": settings.TURNSTILE_SECRET_KEY, "response": token or "",
            })
        if r.status_code >= 500:
            raise httpx.HTTPStatusError("cloudflare 5xx", request=r.request, response=r)
        data = r.json()
    except Exception as e:
        logger.warning("[TURNSTILE] Cloudflare no respondió en %s (%s): se deja pasar", where, type(e).__name__)
        return True
    if data.get("success"):
        return True
    logger.warning("[TURNSTILE] verificación rechazada en %s desde %s: %s", where, ip or "?", data.get("error-codes"))
    return False


def client_ip(request: Request | None) -> str | None:
    return request.client.host if request and request.client else None


async def require_human(body: dict, request: Request | None, where: str) -> None:
    """Corta con 400 y un mensaje claro si la verificación no pasa."""
    if not await verify(str(body.get(TOKEN_FIELD) or "") or None, client_ip(request), where):
        raise HTTPException(status_code=400, detail=NOT_HUMAN)
