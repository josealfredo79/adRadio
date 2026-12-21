"""Chequeo diario 8:00 am (spec docs/specs/2026-12-02-vigilancia-y-autoarreglo.md, Fase B, casos 6-11).

Prueba de verdad lo que el bot necesita para contestar: cada servicio de IA
con una pregunta mínima, la búsqueda (Voyage), la llave y la calidad del
número central de Meta, la calidad de los números de los negocios, y cuenta
los errores del día anterior (error_counter.py). Si algo está raro, le manda
el resumen al dueño de IaRadio por el número central; si todo está bien, no
manda nada, salvo los lunes un "✅ IaRadio bien esta semana".
"""
import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core import error_counter
from app.models.appointment import Appointment
from app.models.message import Message
from app.models.order import Order
from app.models.user import User

logger = logging.getLogger(__name__)

TZ = ZoneInfo("America/Mexico_City")
PROBE_TIMEOUT_S = 25.0
RETRY_WAIT_S = 5  # antes de volver a preguntarle a una IA que no contestó
MIN_AI_WORKING = 2  # caso 7: con menos, el bot está a una falla de quedarse sin IA
SENT_KEY = "health:daily_sent:{}"

# Variable de Railway de cada servicio, para decir cuál cambiar.
AI_KEY_VARS = {
    "Groq": "GROQ_API_KEY", "Cloudflare": "CLOUDFLARE_API_TOKEN", "Gemini": "GEMINI_API_KEY",
    "Mistral": "MISTRAL_API_KEY", "OpenRouter": "OPENROUTER_API_KEY", "Anthropic": "ANTHROPIC_API_KEY",
}
_QUALITY = {"YELLOW": "amarilla 🟡", "RED": "roja 🔴"}


@dataclass
class Report:
    problems: list[str] = field(default_factory=list)
    urgent: bool = False
    ai_ok: list[str] = field(default_factory=list)
    ai_total: int = 0
    errors: int = 0


def _is_auth_error(e: Exception) -> bool:
    import anthropic
    from openai import AuthenticationError

    if isinstance(e, anthropic.BadRequestError) and "credit balance" in str(e).lower():
        return True  # Anthropic sin saldo contesta 400, no 401
    return isinstance(e, (AuthenticationError, anthropic.AuthenticationError, anthropic.PermissionDeniedError))


def _ai_probes() -> list[tuple[str, object]]:
    """(nombre, función sin argumentos que pregunta algo mínimo) de cada
    servicio de IA con llave puesta. Sin llave no se prueba: no es una falla."""
    from app.services import llm_client

    msgs = [{"role": "user", "content": "Contesta solo: OK"}]
    probes = []
    for name, configured, call in llm_client.free_chain():
        if configured():
            probes.append((name, lambda call=call: call(msgs, None, 200, 0)))
    if settings.ANTHROPIC_API_KEY:
        async def anthropic_probe():
            client = llm_client._get_anthropic_client()
            await client.messages.create(model=settings.CUSTOMER_AGENT_MODEL, max_tokens=5, messages=msgs)
        probes.append(("Anthropic", anthropic_probe))
    return probes


async def _probe(fn) -> Exception | None:
    try:
        await asyncio.wait_for(fn(), timeout=PROBE_TIMEOUT_S)
        return None
    except Exception as e:
        return e


async def check_ai(report: Report) -> None:
    probes = _ai_probes()
    results = list(await asyncio.gather(*(_probe(fn) for _, fn in probes)))
    # Una falla de red pasajera no es aviso: se pregunta otra vez (Gemini
    # "no contestó" el 11 y el 20-dic y al día siguiente sí). Llave mala, no.
    retry = [i for i, e in enumerate(results) if e is not None and not _is_auth_error(e)]
    if retry:
        await asyncio.sleep(RETRY_WAIT_S)
        again = await asyncio.gather(*(_probe(probes[i][1]) for i in retry))
        for i, error in zip(retry, again, strict=True):
            results[i] = error
    report.ai_total = len(probes)
    for (name, _), error in zip(probes, results, strict=True):
        if error is None:
            report.ai_ok.append(name)
        elif _is_auth_error(error):
            report.problems.append(f"{name}: la llave no sirve (o se acabó el saldo). "
                                   f"Cámbiala o quítala en Railway ({AI_KEY_VARS.get(name, name)}).")
        else:
            report.problems.append(f"{name}: no contestó ({type(error).__name__}).")
    if len(report.ai_ok) < MIN_AI_WORKING:
        report.urgent = True
        report.problems.insert(0, f"Solo {len(report.ai_ok)} servicio(s) de IA funcionando: "
                                  "el bot puede quedarse sin contestar. Revisa las llaves en Railway.")


async def check_voyage(report: Report) -> None:
    if not settings.VOYAGE_API_KEY:
        return
    from app.services.embedding_service import get_embedding

    error = await _probe(lambda: get_embedding("prueba de salud", live=True))
    if error is not None:
        report.problems.append(f"Búsqueda en la base de conocimiento (Voyage) falló ({type(error).__name__}): "
                               "el bot contesta sin buscar. Revisa VOYAGE_API_KEY en Railway.")


async def check_meta(db: AsyncSession, report: Report) -> None:
    from app.services.meta_client import graph_request
    from app.services.platform_whatsapp import platform_enabled, platform_token

    if platform_enabled():
        try:
            token = await platform_token()
            if not token:
                raise RuntimeError("sin token")
            data = await asyncio.wait_for(graph_request(
                settings.IARADIO_WA_PHONE_NUMBER_ID, token=token, params={"fields": "quality_rating"},
            ), timeout=PROBE_TIMEOUT_S)
            rating = (data.get("quality_rating") or "").upper()
            if rating in _QUALITY:
                report.problems.append(f"Número central de IaRadio: calidad {_QUALITY[rating]} en Meta.")
        except Exception as e:
            report.urgent = True
            report.problems.append(f"Número central de Meta: la llave no funciona ({type(e).__name__}). "
                                   "No salen avisos a los dueños.")

    rows = (await db.execute(
        select(User.business_name, User.meta_quality_rating)
        .where(User.meta_phone_number_id.is_not(None), User.meta_quality_rating.in_(list(_QUALITY)))
    )).all()
    for name, rating in rows:
        report.problems.append(f"Número de {name or 'un negocio'}: calidad {_QUALITY[rating]} en Meta.")


async def check_errors(redis, report: Report, now: datetime) -> None:
    counts = await error_counter.counts(redis, days=1, now=now)
    report.errors = sum(counts.values())
    if not counts:
        return
    top = sorted(counts.items(), key=lambda kv: -kv[1])[:3]
    detail = "; ".join(f"{n}× {sig}" for sig, n in top)
    report.problems.append(f"Errores del sistema ayer: {report.errors}. Los más frecuentes: {detail}.")


async def run_checks(db: AsyncSession, redis, now: datetime | None = None) -> Report:
    now = now or datetime.now(timezone.utc)
    report = Report()
    for name, check in (("IA", check_ai(report)), ("Voyage", check_voyage(report)), ("Meta", check_meta(db, report)),
                        ("errores", check_errors(redis, report, now))):
        try:
            await check
        except Exception as e:  # una revisión rota no tapa las demás
            logger.warning("[HEALTH] la revisión de %s falló", name, exc_info=True)
            report.problems.append(f"No pude revisar {name} ({type(e).__name__}).")
    return report


async def _week_numbers(db: AsyncSession, now: datetime) -> dict[str, int]:
    since = now - timedelta(days=7)

    async def count(model, *where):
        return (await db.execute(select(func.count()).select_from(model).where(model.created_at >= since, *where))
                ).scalar() or 0

    return {
        "mensajes": await count(Message, Message.direction == "inbound"),
        "pedidos": await count(Order, Order.state == "confirmed"),
        "citas": await count(Appointment),
    }


def compose(report: Report, *, monday: bool, week: dict[str, int] | None = None,
            week_errors: int = 0) -> str | None:
    if report.problems:
        head = "🔴 URGENTE — Chequeo diario de IaRadio" if report.urgent else "🟡 Chequeo diario de IaRadio"
        lines = [head, ""] + [f"• {p}" for p in report.problems]
        lines += ["", f"IA funcionando: {len(report.ai_ok)} de {report.ai_total}"
                      + (f" ({', '.join(report.ai_ok)})" if report.ai_ok else "") + "."]
        return "\n".join(lines)
    if not monday:
        return None
    week = week or {}
    return "\n".join([
        "✅ IaRadio bien esta semana",
        "",
        f"• Mensajes de clientes: {week.get('mensajes', 0)}",
        f"• Pedidos enviados: {week.get('pedidos', 0)}",
        f"• Citas: {week.get('citas', 0)}",
        f"• Errores del sistema: {week_errors}",
        f"• IA funcionando: {len(report.ai_ok)} de {report.ai_total}",
    ])


async def _admins(db: AsyncSession) -> list[User]:
    return list((await db.execute(select(User).where(User.role == "admin"))).scalars().all())


async def send_summary(db: AsyncSession, text: str) -> int:
    """Caso 11: por el número central; texto libre si el dueño escribió en
    24 h, si no la plantilla de alertas (send_platform_text decide)."""
    from app.services.owner_question_service import owner_number
    from app.services.platform_whatsapp import send_platform_text

    admins = await _admins(db)
    sent = 0
    for to in dict.fromkeys(n for n in (owner_number(u) for u in admins) if n):
        wamid, error = await send_platform_text(to, text, template=(settings.IARADIO_ALERT_TEMPLATE_NAME, [text]))
        if wamid:
            sent += 1
        else:
            logger.error("[HEALTH] no se pudo mandar el chequeo diario por WhatsApp: %s", error)
    if sent == 0:
        # Sin WhatsApp (justo cuando falla la llave del central, el caso más
        # grave): por correo, para que el aviso no se pierda en silencio.
        from html import escape

        from app.core.email import send_email

        html = "<pre style='font-family:sans-serif;white-space:pre-wrap'>" + escape(text) + "</pre>"
        for email in dict.fromkeys(u.email for u in admins if u.email):
            if await send_email(email, "Chequeo diario de IaRadio", html, _retries=1):
                sent += 1
    if sent == 0:
        logger.error("[HEALTH] el chequeo diario no llegó por ningún canal")
    return sent


async def daily_check(db: AsyncSession, redis, now: datetime | None = None) -> str | None:
    """Corre el chequeo y manda el resumen si toca. Devuelve el texto mandado."""
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(TZ)
    # Una vez al día aunque beat lo dispare de más (reinicio a la hora justa).
    if not await redis.set(SENT_KEY.format(local.date().isoformat()), "1", nx=True, ex=2 * 24 * 3600):
        return None
    report = await run_checks(db, redis, now)
    monday = local.weekday() == 0
    week, week_errors = None, 0
    if monday and not report.problems:
        week = await _week_numbers(db, now)
        week_errors = sum((await error_counter.counts(redis, days=7, now=now)).values())
    text = compose(report, monday=monday, week=week, week_errors=week_errors)
    logger.info("[HEALTH] chequeo diario: %d problema(s), IA %d/%d, %s",
                len(report.problems), len(report.ai_ok), report.ai_total, "se manda" if text else "sin aviso")
    if text:
        await send_summary(db, text)
    return text
