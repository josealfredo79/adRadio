"""Promociones de IaRadio por WhatsApp (spec docs/specs/2026-12-14-permiso-promociones.md, casos 11 a 16).

Solo a quien dijo Sí (dueños y interesados del bot de ventas), que no se dio de
baja y que no recibió otra en 7 días. Cada mensaje es una plantilla de Marketing
que IaRadio paga (~$0.73 MXN), así que:

- Se marca a la persona (last_promo_at) ANTES de mandar: si el worker se cae o
  se reintenta, nadie recibe la misma promoción dos veces (sin cobro doble).
- Tope por día (IARADIO_PROMO_DAILY_CAP); los demás quedan para el día siguiente.
- Si Meta rechaza la plantilla o limita el número, se detiene todo y el Panel lo
  dice; no se reintenta en bucle.
- Solo de 10 am a 7 pm (hora de México).
"""
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.contact import Contact
from app.models.message import Message
from app.models.user import User

logger = logging.getLogger(__name__)

TZ = ZoneInfo("America/Mexico_City")
COST_MXN = 0.73  # Marketing México, por mensaje entregado (precio de Meta, 2026)
WEEK = timedelta(days=7)
SEND_HOURS = range(10, 19)  # 10:00 a 18:59 hora de México

ACTIVE_KEY = "iaradio_promo:active"  # JSON {name, language, started_at}
ERROR_KEY = "iaradio_promo:last_error"
SENT_KEY = "iaradio_promo:sent:{}"  # por fecha de México
LOCK_KEY = "iaradio_promo:lock"

# Errores de Meta que son de la plantilla o del número (no de una persona): se para todo.
STOP_CODES = {
    132000, 132001, 132005, 132007, 132012, 132015, 132016, 132068, 132069,  # plantilla
    131048,  # número limitado por spam
    131031, 368,  # cuenta bloqueada
    190, 10, 200,  # token o permisos
    131042,  # problema de pago de la cuenta
}


class PromoError(Exception):
    pass


async def central_account(db: AsyncSession) -> User | None:
    if not settings.IARADIO_WA_PHONE_NUMBER_ID:
        return None
    return (await db.execute(
        select(User).where(User.meta_phone_number_id == settings.IARADIO_WA_PHONE_NUMBER_ID).limit(1)
    )).scalar_one_or_none()


def _cutoff(now: datetime, started_at: datetime | None) -> datetime:
    """Quien recibió algo después de esto queda fuera: 7 días y, durante una
    promoción, también quien ya recibió esta misma (aunque dure más de 7 días)."""
    week_ago = now - WEEK
    return min(week_ago, started_at) if started_at else week_ago


# A quién va la promoción (decisión del dueño 2026-12-15): "all" o "not_paying"
# (precio Fundador: a quien ya paga no le sirve, no puede tener otra suscripción).
AUDIENCES = ("all", "not_paying")


def _paying():
    return or_(User.subscription_status == "active", User.is_founder.is_(True))


def _owner_filter(now: datetime, account_id=None, started_at: datetime | None = None, audience: str = "all"):
    cutoff = _cutoff(now, started_at)
    conds = [
        User.promo_consent == "yes",
        User.subscription_status != "suspended",
        or_(User.phone.is_not(None), User.whatsapp_number.is_not(None)),
        or_(User.last_promo_at.is_(None), User.last_promo_at < cutoff),
    ]
    if account_id is not None:
        conds.append(User.id != account_id)
    if audience == "not_paying":
        conds.append(~_paying())
    return conds


async def _paying_phones(db: AsyncSession) -> set[str]:
    """Números de dueños que pagan: con "not_paying" tampoco les llega como interesados."""
    from app.services.customer_account import canonical_phone

    rows = (await db.execute(select(User.phone, User.whatsapp_number).where(_paying()))).all()
    return {p for p in (canonical_phone(n) for row in rows for n in row if n) if p}


def _contact_filter(now: datetime, account_id, started_at: datetime | None = None):
    cutoff = _cutoff(now, started_at)
    return [
        Contact.advertiser_id == account_id,
        Contact.promo_consent == "yes",
        Contact.status == "active",
        Contact.contact_role.is_(None),
        or_(Contact.last_promo_at.is_(None), Contact.last_promo_at < cutoff),
    ]


async def _phones_saying_no(db: AsyncSession, account_id) -> set[str]:
    """Números con un No en cualquiera de sus registros (dueño o interesado):
    a esos no se les manda aunque otro registro suyo diga Sí."""
    from app.services.customer_account import canonical_phone

    rows = (await db.execute(select(User.phone, User.whatsapp_number).where(User.promo_consent == "no"))).all()
    raw = [n for row in rows for n in row if n]
    if account_id:
        raw += (await db.execute(select(Contact.phone).where(
            Contact.advertiser_id == account_id,
            or_(Contact.promo_consent == "no", Contact.status != "active"),
        ))).scalars().all()
    return {p for p in (canonical_phone(n) for n in raw) if p}


async def summary(db: AsyncSession, redis) -> dict:
    """Caso 11: lo que ve el admin antes de mandar."""
    now = datetime.now(timezone.utc)
    account = await central_account(db)
    account_id = account.id if account else None
    owners_yes = (await db.execute(select(func.count()).select_from(User).where(User.promo_consent == "yes"))).scalar_one()
    leads_yes = 0
    eligible = (await db.execute(select(func.count()).select_from(User).where(*_owner_filter(now, account_id)))).scalar_one()
    eligible_owners_not_paying = (await db.execute(select(func.count()).select_from(User).where(
        *_owner_filter(now, account_id, audience="not_paying")))).scalar_one()
    leads_eligible = 0
    if account_id:
        leads_yes = (await db.execute(select(func.count()).select_from(Contact).where(
            Contact.advertiser_id == account_id, Contact.promo_consent == "yes", Contact.status == "active",
        ))).scalar_one()
        leads_eligible = (await db.execute(select(func.count()).select_from(Contact).where(
            *_contact_filter(now, account_id)))).scalar_one()
    eligible += leads_eligible
    # Aproximado: un interesado con el número de un dueño que paga no cuenta al mandar.
    eligible_not_paying = eligible_owners_not_paying + leads_eligible
    active = await _get_json(redis, ACTIVE_KEY)
    return {
        "enabled": settings.IARADIO_PROMOS_ENABLED,
        "owners_yes": owners_yes,
        "leads_yes": leads_yes,
        "eligible": eligible,
        "cost_per_message": COST_MXN,
        "estimated_cost": round(eligible * COST_MXN, 2),
        "eligible_not_paying": eligible_not_paying,
        "estimated_cost_not_paying": round(eligible_not_paying * COST_MXN, 2),
        "daily_cap": settings.IARADIO_PROMO_DAILY_CAP,
        "sent_today": await _sent_today(redis),
        "active": active,
        "last_error": await _get_json(redis, ERROR_KEY),
    }


def is_founder_promo(body: str | None) -> bool:
    """La plantilla ofrece el precio Fundador (solo vale mientras haya lugares)."""
    return "fundador" in (body or "").lower()


async def founder_slots_left(db: AsyncSession) -> int:
    from app.models.founder_program import FounderProgram

    # Solo columnas, no el objeto: con expire_on_commit=False la sesión
    # devolvería el objeto guardado con los números viejos.
    row = (await db.execute(select(FounderProgram.slots_total, FounderProgram.slots_used).limit(1))).first()
    return max(row.slots_total - row.slots_used, 0) if row else 0


async def approved_templates(db: AsyncSession) -> list[dict]:
    """Plantillas de Marketing aprobadas en el central y sin variables (se mandan
    tal cual: una con {{1}} sin llenar la rechaza Meta y pararía el envío)."""
    from app.services.meta_templates import list_templates
    from app.services.platform_whatsapp import platform_token

    account = await central_account(db)
    token = await platform_token()
    if account is None or not account.meta_waba_id or not token:
        return []
    templates, _error = await list_templates(account.meta_waba_id, token)
    return [
        {"name": t.name, "language": t.language, "body": t.body}
        for t in templates or []
        if t.status == "APPROVED" and t.category == "MARKETING" and "{{" not in (t.body or "")
    ]


async def start(db: AsyncSession, redis, name: str, language: str, audience: str = "all") -> dict:
    """El admin manda una promoción: queda activa y el worker la reparte."""
    if not settings.IARADIO_PROMOS_ENABLED:
        raise PromoError("Las promociones están apagadas (IARADIO_PROMOS_ENABLED).")
    if redis is None:
        raise PromoError("Sin Redis no se puede mandar.")
    if audience not in AUDIENCES:
        raise PromoError("¿A quién le mando? Elige todos o solo quienes todavía no pagan.")
    if await _get_json(redis, ACTIVE_KEY):
        raise PromoError("Ya hay una promoción saliendo. Espera a que termine.")
    template = next((t for t in await approved_templates(db) if t["name"] == name and t["language"] == language), None)
    if template is None:
        raise PromoError("Esa plantilla no está aprobada como Marketing en Meta (o lleva variables).")
    founder = is_founder_promo(template["body"])
    if founder and await founder_slots_left(db) <= 0:
        raise PromoError("Ya no quedan lugares de Fundador: esa promoción ofrecería un precio que ya no existe.")
    active = {"name": name, "language": language, "audience": audience, "founder": founder,
              "started_at": datetime.now(timezone.utc).isoformat()}
    await redis.set(ACTIVE_KEY, json.dumps(active))
    await redis.delete(ERROR_KEY)
    logger.info("[PROMO] promoción %s (%s) activada", name, language)
    return active


async def run(db: AsyncSession, redis, now: datetime | None = None) -> dict:
    """Celery (cada hora y al mandar): reparte la promoción activa respetando
    horario y tope diario. Devuelve qué hizo (para registros y pruebas)."""
    now = now or datetime.now(timezone.utc)
    active = await _get_json(redis, ACTIVE_KEY)
    if not active:
        return {"status": "idle"}
    if not settings.IARADIO_PROMOS_ENABLED:
        return {"status": "disabled"}
    if now.astimezone(TZ).hour not in SEND_HOURS:
        return {"status": "outside_hours"}
    token = uuid.uuid4().hex
    if not await redis.set(LOCK_KEY, token, nx=True, ex=7200):
        return {"status": "busy"}
    try:
        return await _send_batch(db, redis, active, now)
    finally:
        if await redis.get(LOCK_KEY) == token:  # si venció y otro lo tomó, no se lo quita
            await redis.delete(LOCK_KEY)


async def _send_batch(db: AsyncSession, redis, active: dict, now: datetime) -> dict:
    from app.services.customer_account import canonical_phone
    from app.services.platform_whatsapp import send_platform_template

    room = settings.IARADIO_PROMO_DAILY_CAP - await _sent_today(redis, now)
    if room <= 0:
        return {"status": "cap_reached", "sent": 0}
    # Una promo activada antes de que existiera la marca "founder" se reconoce por el nombre.
    founder = active.get("founder", is_founder_promo(active.get("name")))
    if founder and await founder_slots_left(db) <= 0:
        return await _stop_founder_full(redis, active, now, 0)
    account = await central_account(db)
    account_id = account.id if account else None
    started = _parse_dt(active.get("started_at"))
    audience = active.get("audience") or "all"
    people: list = list((await db.execute(
        select(User).where(*_owner_filter(now, account_id, started, audience)).order_by(User.promo_consent_at)
    )).scalars().all())
    if account_id:
        people += list((await db.execute(
            select(Contact).where(*_contact_filter(now, account_id, started)).order_by(Contact.promo_consent_at)
        )).scalars().all())
    if not people:
        await redis.delete(ACTIVE_KEY)
        logger.info("[PROMO] promoción %s terminada", active["name"])
        return {"status": "done", "sent": 0}

    sent, seen = 0, await _phones_saying_no(db, account_id)
    if audience == "not_paying":
        seen |= await _paying_phones(db)
    day_key = SENT_KEY.format(now.astimezone(TZ).date().isoformat())
    for person in people:
        if sent >= room:
            break
        raw = (person.whatsapp_number or person.phone) if isinstance(person, User) else person.phone
        phone = canonical_phone(raw)
        # Mismo número como dueño y como interesado: una sola promoción.
        if phone is None or phone in seen:
            person.last_promo_at = now
            await db.commit()
            continue
        seen.add(phone)
        # Antes de cada mensaje, no solo al empezar la tanda: alguien puede
        # tomar el último lugar mientras sale (la tanda es de hasta 100).
        if founder and await founder_slots_left(db) <= 0:
            return await _stop_founder_full(redis, active, now, sent)
        # Primero se marca y se guarda, de un jalón y solo si nadie más lo marcó
        # (otra tanda, un reintento): así nunca se le manda dos veces (sin cobro doble).
        model = type(person)
        cutoff = _cutoff(now, started)
        claimed = await db.execute(
            update(model)
            .where(model.id == person.id, or_(model.last_promo_at.is_(None), model.last_promo_at < cutoff))
            .values(last_promo_at=now)
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        if claimed.rowcount != 1:
            continue
        try:
            wamid, code, error = await send_platform_template(f"+{phone}", active["name"], active["language"], [])
        except Exception as e:  # red caída, Meta sin contestar: se para (sin reintentos en bucle)
            wamid, code, error = None, None, f"{type(e).__name__}: {str(e)[:150]}"
        if wamid:
            sent += 1
            await redis.incr(day_key)
            await redis.expire(day_key, 3 * 24 * 3600)
            if isinstance(person, Contact):
                db.add(Message(advertiser_id=person.advertiser_id, contact_id=person.id, direction="outbound",
                               content=f"[PROMO IaRadio] {active['name']}", status="sent", wa_message_id=wamid,
                               sent_at=now, channel="whatsapp"))
                await db.commit()
            continue
        if code in STOP_CODES or code is None:
            # La plantilla o el número tienen un problema (o Meta no contestó): se para todo.
            await redis.set(ERROR_KEY, json.dumps({"code": code, "error": error, "at": now.isoformat()}))
            await redis.delete(ACTIVE_KEY)
            logger.error("[PROMO] envío detenido: %s (código %s)", error, code)
            return {"status": "stopped", "sent": sent, "code": code}
        if code == 131050:
            # La persona bloqueó el marketing de IaRadio en WhatsApp: cuenta como No.
            from app.services.promo_consent import apply as apply_promo_consent

            apply_promo_consent(person, False, "meta_bloqueo")
            await db.commit()
        logger.warning("[PROMO] no se pudo a ...%s: %s (%s)", phone[-4:], error, code)
    return {"status": "sending", "sent": sent}


async def _stop_founder_full(redis, active: dict, now: datetime, sent: int) -> dict:
    """Se llenaron los lugares: seguir ofreciendo el precio Fundador sería
    prometer algo que ya no existe (Profeco). A nadie se le marcó ni cobró."""
    await redis.set(ERROR_KEY, json.dumps({"code": None, "reason": "founder_full",
                                           "error": "Se acabaron los lugares de Fundador", "at": now.isoformat()}))
    await redis.delete(ACTIVE_KEY)
    logger.info("[PROMO] promoción %s detenida: sin lugares de Fundador (%d enviados)", active["name"], sent)
    return {"status": "stopped", "sent": sent, "reason": "founder_full"}


async def _sent_today(redis, now: datetime | None = None) -> int:
    if redis is None:
        return 0
    raw = await redis.get(SENT_KEY.format((now or datetime.now(timezone.utc)).astimezone(TZ).date().isoformat()))
    return int(raw or 0)


async def _get_json(redis, key: str) -> dict | None:
    if redis is None:
        return None
    raw = await redis.get(key)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def _parse_dt(raw) -> datetime | None:
    try:
        return datetime.fromisoformat(raw) if raw else None
    except (TypeError, ValueError):
        return None
