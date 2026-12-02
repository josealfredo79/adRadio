"""
"Déjame preguntarle al dueño" — el bot se completa solo con el uso.

1. Un cliente pregunta algo que no está en la base de conocimiento.
2. escalate_to_owner(): se guarda la pregunta, al dueño le llega por el número
   central de IaRadio ("Un cliente pregunta X, ¿qué le digo?") y al cliente
   se le dice que se va a confirmar.
3. El dueño contesta como siempre (texto o nota de voz) → handle_owner_message():
   el bot redacta la respuesta en su tono, se la manda al cliente desde el
   número del negocio y la guarda en la base de conocimiento, así la
   siguiente vez ya no pregunta.
4. Si el dueño mejor le contesta al cliente desde el Inbox,
   close_for_inbox_reply() cierra sus preguntas pendientes (status "inbox"):
   así el central no toma su siguiente mensaje como respuesta a ese cliente.
5. Si el dueño guarda en la tarjeta "¿Guardo esto?" una respuesta que contesta
   una pregunta que el cliente hizo después, close_for_learned_answer() la
   cierra y, si el cliente no ha vuelto a escribir, le manda la respuesta.
"""
import logging
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.redis import get_redis_optional
from app.models.contact import Contact
from app.models.knowledge_base import KnowledgeBase
from app.models.message import Message
from app.models.owner_question import OwnerQuestion
from app.models.user import User
from app.services import central_account_picker as picker
from app.services.embedding_service import get_embedding
from app.services.llm_client import chat_completion
from app.services.meta_service import send_whatsapp
from app.services.platform_whatsapp import send_platform_text
from app.services.realtime import publish_conversation_event

logger = logging.getLogger(__name__)

# filename de los chunks que salen de respuestas del dueño — así se ven
# agrupados en la Base de conocimiento y se pueden revisar o borrar.
OWNER_ANSWERS_FILENAME = "respuestas-del-dueño"
# Pregunta que el dueño contestó desde el Inbox (no por el central).
ANSWERED_IN_INBOX = "inbox"
ALREADY_ANSWERED_IN_INBOX = (
    "Esa pregunta ya la contestaste desde el Inbox ✅ "
    "Si quieres agregarle algo, escríbele al cliente desde ahí."
)


def _last10(number: str) -> str:
    return "".join(ch for ch in number if ch.isdigit())[-10:]


def owner_number(advertiser: User) -> str | None:
    """A dónde avisarle al dueño. `phone` (Configuración → Teléfono) es su
    celular; `whatsapp_number` suele ser el número PÚBLICO del negocio (el de
    los links wa.me del sitio). Nunca el número conectado del bot: sería
    mandarle al negocio sus propios avisos — con coexistencia caerían en el
    chat del cliente IaRadio, y sin ella el bot los contestaría."""
    business = _last10(advertiser.meta_display_phone_number or "")
    for candidate in (advertiser.phone, advertiser.whatsapp_number):
        if candidate and (not business or _last10(candidate) != business):
            return candidate
    return None


def _number_variants(number: str) -> list[str]:
    """Todas las formas en que el número del dueño puede estar guardado:
    con/sin '+', y con/sin el '1' móvil de México (521 vs 52)."""
    digits = number.lstrip("+").replace(" ", "")
    bases = {digits}
    if digits.startswith("521"):
        bases.add("52" + digits[3:])
    elif digits.startswith("52"):
        bases.add("521" + digits[2:])
    return sorted({v for b in bases for v in (b, "+" + b)})


async def is_registered_owner(db: AsyncSession, number: str) -> bool:
    """¿Este número es el de un dueño con cuenta en IaRadio? (mismo criterio
    que handle_owner_message para encontrar su cuenta)."""
    variants = _number_variants(number)
    found = await db.execute(
        select(User.id).where(or_(User.whatsapp_number.in_(variants), User.phone.in_(variants))).limit(1)
    )
    return found.first() is not None


def holding_reply(business_name: str) -> str:
    return (
        f"Déjame confirmarlo con el equipo de {business_name} y te respondo "
        "en un momento 🙏"
    )


def no_info_reply(business_name: str) -> str:
    """Lo que el bot decía antes de esta función — se usa si el aviso al dueño
    no se pudo mandar, para no dejar al cliente esperando algo que no llegará."""
    return f"No tengo ese dato a la mano 🙏 ¿Te ayudo con algo más de {business_name}?"


async def escalate_to_owner(
    db: AsyncSession,
    *,
    advertiser: User,
    contact_id,
    customer_phone: str,
    customer_name: str,
    question: str,
) -> str:
    """Reenvía `question` al dueño y devuelve lo que el bot le contesta al cliente."""
    business_name = advertiser.business_name or "el negocio"
    to = owner_number(advertiser)
    if not to:
        return no_info_reply(business_name)
    # Tope diario propio (no el de pedidos y citas): fuera de la ventana de
    # 24h cada pregunta es una plantilla que Meta cobra.
    from app.services.owner_notify import QUESTION_DAILY_CAP, _count_central

    n = await _count_central(advertiser, "owner_q")
    if n is not None and n > QUESTION_DAILY_CAP:
        logger.info("[OWNER Q] advertiser=%s reached the daily cap, not escalating", advertiser.id)
        return no_info_reply(business_name)

    oq = OwnerQuestion(
        advertiser_id=advertiser.id,
        contact_id=contact_id,
        customer_phone=customer_phone,
        question=question,
    )
    db.add(oq)
    await db.flush()

    notice = (
        f"❓ Un cliente de *{business_name}* ({customer_name}) pregunta:\n\n"
        f"“{question}”\n\n"
        "Contéstame aquí con la respuesta (texto o nota de voz) y se la paso. "
        "Me la aprendo para la próxima vez 🧠"
    )
    template = (settings.IARADIO_QUESTION_TEMPLATE_NAME, [business_name, f"{customer_name} pregunta: {question}"])
    wamid, err = await send_platform_text(to, notice, template=template)
    if not wamid:
        logger.warning("[OWNER Q] Could not reach owner of advertiser=%s: %s", advertiser.id, err)
        oq.status = "undeliverable"
        await db.commit()
        return no_info_reply(business_name)

    oq.owner_wamid = wamid
    await db.commit()
    return holding_reply(business_name)


async def _compose_customer_reply(advertiser: User, question: str, owner_answer: str) -> str:
    """El dueño contesta seco ("sí, 50 pesos"); el cliente debe recibirlo en el
    tono del bot. Si el LLM falla, se manda la respuesta del dueño tal cual —
    es información correcta, solo menos pulida."""
    system = (
        f"Eres {advertiser.bot_name or 'el asistente'} de {advertiser.business_name or 'el negocio'}, "
        f"con personalidad {advertiser.bot_personality or 'amigable y profesional'}. "
        "Un cliente hizo una pregunta que confirmaste con el dueño. Escríbele al cliente "
        "la respuesta del dueño como mensaje de WhatsApp: cálido, máximo 3 oraciones, "
        "1 emoji como mucho. Usa SOLO lo que dijo el dueño: no agregues datos, precios "
        "ni promesas. Devuelve solo el mensaje."
    )
    prompt = f"Pregunta del cliente: {question}\nRespuesta del dueño: {owner_answer}"
    try:
        text = await chat_completion(
            [{"role": "user", "content": prompt}], system=system, max_tokens=300, temperature=0.3
        )
        return text.strip() or owner_answer
    except Exception:
        logger.warning("[OWNER Q] compose failed — sending owner's answer verbatim", exc_info=True)
        return owner_answer


async def close_for_inbox_reply(db: AsyncSession, advertiser_id, contact_id, text: str) -> int:
    """El dueño le contestó a este cliente desde el Inbox: sus preguntas
    pendientes del central quedan cerradas. No hace commit (va con la respuesta)."""
    result = await db.execute(
        update(OwnerQuestion)
        .where(
            OwnerQuestion.advertiser_id == advertiser_id,
            OwnerQuestion.contact_id == contact_id,
            OwnerQuestion.status == "pending",
        )
        .values(status=ANSWERED_IN_INBOX, answer=text, answered_at=datetime.now(timezone.utc))
    )
    return result.rowcount or 0


async def close_for_learned_answer(
    db: AsyncSession, advertiser: User, contact_id, question: str, answer: str
) -> int:
    """El dueño tocó Guardar en la tarjeta del Inbox. Las preguntas de este
    cliente que siguen pendientes en el central y que esa respuesta contesta
    se cierran; si el cliente no volvió a escribir después de preguntar, se le
    manda la respuesta (siempre dentro de la ventana de 24 h, sin plantilla).
    No hace commit. Regresa cuántas cerró."""
    pending = (await db.execute(
        select(OwnerQuestion).where(
            OwnerQuestion.advertiser_id == advertiser.id,
            OwnerQuestion.contact_id == contact_id,
            OwnerQuestion.status == "pending",
        ).order_by(OwnerQuestion.created_at)
        # Dos Guardar seguidos: el segundo no ve las que el primero está cerrando.
        .with_for_update(skip_locked=True)
    )).scalars().all()
    closed = 0
    for oq in pending:
        if not await _learned_answers(oq.question, question, answer):
            continue
        now = datetime.now(timezone.utc)
        oq.status, oq.answer, oq.answered_at = ANSWERED_IN_INBOX, answer, now
        closed += 1
        wrote_again = (await db.execute(
            select(Message.id).where(
                Message.advertiser_id == advertiser.id,
                Message.contact_id == contact_id,
                Message.direction == "inbound",
                Message.created_at > oq.created_at,
            ).limit(1)
        )).first()
        # Si el cliente siguió platicando, quizá ya tuvo respuesta: no se repite.
        # Más de 23 h: fuera de la ventana sería una plantilla que Meta cobra.
        if wrote_again is not None or oq.created_at < now - timedelta(hours=23):
            continue
        reply = await _compose_customer_reply(advertiser, oq.question, answer)
        wamid, err = await send_whatsapp(oq.customer_phone, reply, advertiser=advertiser)
        db.add(Message(
            advertiser_id=advertiser.id,
            contact_id=contact_id,
            direction="outbound",
            content=reply,
            status="sent" if wamid else "failed",
            wa_message_id=wamid,
            error_code=None if wamid else err,
            sent_at=now if wamid else None,
        ))
    return closed


async def learn_answer(db: AsyncSession, advertiser_id, question: str, answer: str) -> None:
    chunk = f"Pregunta: {question}\nRespuesta: {answer}"
    try:
        embedding = await get_embedding(chunk)
    except Exception:
        # Sin embedding el chunk no aparece en la búsqueda, pero guardarlo igual
        # deja el registro visible en la Base de conocimiento.
        logger.warning("[OWNER Q] embedding failed — saving answer without it", exc_info=True)
        embedding = None
    db.add(
        KnowledgeBase(
            advertiser_id=advertiser_id,
            filename=OWNER_ANSWERS_FILENAME,
            file_type="txt",
            raw_text=chunk,
            chunk_text=chunk,
            embedding=embedding,
            processing_status="done",
            is_active=True,
        )
    )


async def _learned_answers(pending: str, question: str, answer: str) -> bool:
    """¿La respuesta que el dueño guardó contesta esta pregunta pendiente?
    Al revés que _answers_question: si la IA falla se asume que NO, para no
    mandarle al cliente una respuesta de otra cosa."""
    system = (
        "Un cliente le hizo una pregunta a un negocio. El dueño acaba de guardar una "
        "respuesta para otra pregunta. Decide si esa respuesta guardada contesta la "
        "pregunta del cliente. Responde solo SI o NO."
    )
    prompt = (f"Pregunta del cliente: {pending}\n"
              f"Pregunta guardada: {question}\nRespuesta guardada: {answer}")
    try:
        verdict = await chat_completion(
            [{"role": "user", "content": prompt}], system=system, max_tokens=5, temperature=0
        )
    except Exception:
        logger.warning("[OWNER Q] learned-answer classifier failed — leaving it pending", exc_info=True)
        return False
    return verdict.strip().upper().startswith("SI") or verdict.strip().upper().startswith("SÍ")


async def _answers_question(question: str, message: str) -> bool:
    """¿El mensaje del dueño responde la pregunta pendiente, o es otra cosa
    ("¿cuántas citas tengo?")? Si el clasificador falla, se asume que sí
    responde: es lo que el aviso le pidió, y equivocarse hacia el Copiloto
    dejaría al cliente sin respuesta."""
    system = (
        "Clasificas mensajes de un dueño de negocio. Tiene pendiente contestar una "
        "pregunta de un cliente. Decide si su mensaje ES la respuesta a esa pregunta "
        "(aunque sea corta: 'sí', '50 pesos', 'no, solo en local') o si es otra cosa "
        "(una instrucción, una consulta sobre su negocio, un saludo). "
        "Responde solo SI o NO."
    )
    prompt = f"Pregunta del cliente: {question}\nMensaje del dueño: {message}"
    try:
        verdict = await chat_completion(
            [{"role": "user", "content": prompt}], system=system, max_tokens=5, temperature=0
        )
    except Exception:
        logger.warning("[OWNER Q] classifier failed — treating as an answer", exc_info=True)
        return True
    return not verdict.strip().upper().startswith("NO")


# "¿Quién será?", "dame detalles", "¿qué cliente es?" con una pregunta de
# cliente pendiente: quiere saber quién preguntó, no es una orden para el
# Copiloto (2-dic-2026: "quien sera puedes darme detalles" acabó en "No hay
# citas para hoy"). Si menciona citas, pedidos, ventas… sí es para el Copiloto.
_ASKS_WHO = re.compile(
    r"\bqui[eé]n(es)?\s+(es|era|ser[aá]|fue|pregunt\w*|escrib\w*|me\s+escrib\w*)\b"
    r"|\bqui[eé]n\s*\?|\bdetalles?\b|\bm[aá]s\s+(datos|informaci[oó]n|info)\b|\bsus\s+datos\b"
    r"|\bsu\s+(n[uú]mero|tel[eé]fono|cel(ular)?|nombre)\b|\b(qu[eé]|cu[aá]l)\s+cliente\b",
    re.IGNORECASE,
)
_COPILOT_TOPIC = re.compile(
    r"\b(citas?|pedidos?|ventas?|vend\w+|cobr\w+|campa[ñn]as?|promos?|promociones?|cupon(es)?|cup[oó]n"
    r"|contactos|clientes\s+tengo|productos?|cat[aá]logo|horario)\b",
    re.IGNORECASE,
)
_MX = timezone(timedelta(hours=-6))
_WINDOW = timedelta(hours=24)


def asks_who_asked(message: str) -> bool:
    # Corto: una respuesta de verdad puede decir "detalles" ("sí, más detalles en
    # tienda") y esa sí le tiene que llegar al cliente.
    return (len(message.split()) <= 8 and bool(_ASKS_WHO.search(message))
            and not _COPILOT_TOPIC.search(message))


def _when(dt: datetime, now: datetime) -> str:
    local, today = dt.astimezone(_MX), now.astimezone(_MX).date()
    day = ("hoy" if local.date() == today else "ayer" if local.date() == today - timedelta(days=1)
           else f"el {local.day}/{local.month}")
    return f"{day} a las {local:%H:%M}"


async def who_asked_reply(db: AsyncSession, pending: list[OwnerQuestion], owners: list[User],
                          now: datetime | None = None) -> str:
    """Quién hizo cada pregunta pendiente: nombre, teléfono, cuándo, hasta
    cuándo se le puede contestar por WhatsApp y la liga a su plática."""
    now = now or datetime.now(timezone.utc)
    names = dict((await db.execute(
        select(Contact.id, Contact.name).where(Contact.id.in_([q.contact_id for q in pending if q.contact_id]))
    )).all()) if any(q.contact_id for q in pending) else {}
    by_id = {o.id: o for o in owners}
    base = (settings.FRONTEND_URL or "https://www.iaradio.online").rstrip("/")
    blocks = []
    for q in pending[:3]:
        name = names.get(q.contact_id) or "Un cliente"
        lines = [f"👤 *{name}* · {q.customer_phone}"]
        if len(owners) > 1 and by_id.get(q.advertiser_id):
            lines.append(f"🏪 {by_id[q.advertiser_id].business_name or 'tu negocio'}")
        lines.append(f"❓ “{q.question}”")
        deadline = q.created_at + _WINDOW
        if deadline > now:
            lines.append(f"🕐 Preguntó {_when(q.created_at, now)}. Puedes contestarle por aquí hasta "
                         f"{_when(deadline, now)}.")
        else:
            lines.append(f"🕐 Preguntó {_when(q.created_at, now)}. Ya pasaron 24 horas: WhatsApp no deja "
                         "mandarle la respuesta desde el negocio; escríbele tú directo.")
        lines.append(f"💬 Su plática: {base}/app/inbox?buscar={re.sub(r'[^0-9]', '', q.customer_phone)}")
        blocks.append("\n".join(lines))
    head = ("Te preguntó esto:" if len(pending) == 1
            else f"Tienes {len(pending)} preguntas de clientes sin contestar"
                 + (" (te muestro las 3 más nuevas)" if len(pending) > 3 else "") + ":")
    tail = ("Para contestarle, escríbeme aquí la respuesta 👇" if len(pending) == 1
            else "Para contestar una, mantén presionado su aviso, toca *Responder* y escribe ahí.")
    return f"{head}\n\n" + "\n\n".join(blocks) + f"\n\n{tail}"


def _business(owner: User, several: bool) -> str | None:
    """Nombre del negocio para "Se manda a los clientes de X" (solo con varias cuentas)."""
    return (owner.business_name or "tu negocio").strip() if several else None


async def handle_owner_message(
    db: AsyncSession,
    *,
    from_number: str,
    text: str,
    context_wamid: str | None,
    voice: bool = False,
    photo: tuple[bytes, str] | None = None,
) -> None:
    """Mensaje que un dueño le mandó al número central de IaRadio. `voice`:
    llegó como nota de voz (se le contesta igual). `photo`: (bytes, mime) de
    una foto que mandó — para el Copiloto (un producto) o para la campaña que
    está armando por WhatsApp (campaign_builder)."""
    variants = _number_variants(from_number)
    owners = (
        await db.execute(
            select(User).where(or_(User.whatsapp_number.in_(variants), User.phone.in_(variants)))
            .order_by(User.created_at, User.id)
        )
    ).scalars().all()
    if not owners:
        await send_platform_text(
            from_number,
            "Hola 👋 Este es el número de avisos de IaRadio para dueños de negocio. "
            "No encontré una cuenta con tu número — revisa que sea el mismo que "
            "registraste en IaRadio.",
        )
        return

    message = text.strip()
    # Un dueño con varios negocios con el mismo celular escoge para cuál es
    # (central_account_picker); las preguntas de clientes se contestan en
    # cualquiera sin preguntar.
    primary: User | None = owners[0]
    several = False
    redis = None
    if len(owners) > 1:
        redis = await get_redis_optional()
        if redis is None:
            logger.warning("[OWNER] %d accounts share ...%s and Redis is down — using the first", len(owners), from_number[-4:])
        else:
            several = True
            if photo is None and picker.is_switch(message):
                await picker.forget(redis, from_number)
                await picker.release(redis, from_number)
                await picker.hold(redis, from_number, {})  # sin nada pendiente: solo escoger
                await picker.ask(from_number, owners)
                return
            primary = await picker.current(redis, from_number, owners)
            # Tocó un botón de "¿Para cuál negocio?" (aunque ya haya pasado la hora
            # en que se guarda lo que había pedido).
            request = await picker.held(redis, from_number) if primary is None else None
            # Un botón de "¿Para cuál negocio?" cambia de cuenta aunque ya haya una escogida.
            picked = (picker.match(owners, message, asking=request is not None)
                      if photo is None and (primary is None or message.startswith("pick:")) else None)
            if picked is not None:
                request = request or {}
                await picker.choose(redis, from_number, picked)
                await picker.release(redis, from_number)
                await send_platform_text(from_number, picker.chosen_text(picked))
                if request.get("photo"):
                    await send_platform_text(from_number, "Mándame otra vez la foto 📷")
                    return
                if request.get("confirm"):
                    # Un "Sí" de antes de escoger nunca se aplica solo a la cuenta escogida.
                    from app.services.copilot_whatsapp_service import (
                        has_pending_confirmation,
                    )

                    if await has_pending_confirmation(picked):
                        await send_platform_text(
                            from_number, "Para hacerlo en este negocio, toca otra vez *Sí* en el mensaje de confirmación.",
                        )
                    return
                if request.get("builder"):
                    # Tocó un botón de una campaña a medio armar: nada sale solo al
                    # escoger; se le vuelve a mostrar ese paso para que lo confirme.
                    from app.services.copilot_whatsapp_service import (
                        handle_owner_command,
                        has_open_builder,
                    )

                    if await has_open_builder(picked):
                        await handle_owner_command(db, owner=picked, from_number=from_number, text="",
                                                   business=_business(picked, True))
                    return
                if not request.get("text"):
                    return
                primary, message, voice, context_wamid = picked, request["text"], bool(request.get("voice")), None

    if photo is not None:
        from app.services.copilot_whatsapp_service import (
            handle_owner_command,
            save_owner_photo,
        )

        if primary is None:
            await picker.hold(redis, from_number, {"photo": True})
            await picker.ask(from_number, owners)
            return
        photo_url = await save_owner_photo(primary, *photo)
        if not photo_url:
            await send_platform_text(from_number, "No pude guardar esa foto 🙏 Mándala de nuevo como foto (JPG o PNG).")
            return
        await handle_owner_command(db, owner=primary, from_number=from_number, text=message, photo_url=photo_url,
                                   business=_business(primary, several))
        return
    if not message or message.startswith(("[audio", "[media:", "[interactive:")):
        # Nota de voz sin transcripción, sticker, foto… — no hay qué procesar.
        await send_platform_text(
            from_number,
            "No alcancé a entenderte 🙏 ¿Me lo mandas por escrito o en otra nota de voz?",
        )
        return

    owner_ids = [o.id for o in owners]
    base = select(OwnerQuestion).where(
        OwnerQuestion.advertiser_id.in_(owner_ids), OwnerQuestion.status == "pending"
    )
    oq = None
    if context_wamid:
        # Respondió citando el aviso: sabemos exactamente a qué pregunta contesta.
        oq = (await db.execute(base.where(OwnerQuestion.owner_wamid == context_wamid))).scalar_one_or_none()
        if oq is not None and asks_who_asked(message):
            # Citó el aviso para preguntar quién es: eso no se le manda al cliente.
            await send_platform_text(from_number, await who_asked_reply(db, [oq], list(owners)))
            return
        if oq is None:
            # Citó el aviso de una pregunta que ya contestó desde el Inbox: no
            # se le vuelve a mandar nada al cliente ni va al Copiloto.
            closed = (await db.execute(
                select(OwnerQuestion.id).where(
                    OwnerQuestion.advertiser_id.in_(owner_ids),
                    OwnerQuestion.owner_wamid == context_wamid,
                    OwnerQuestion.status == ANSWERED_IN_INBOX,
                )
            )).first()
            if closed is not None:
                await send_platform_text(from_number, ALREADY_ANSWERED_IN_INBOX)
                return

    if oq is None:
        from app.services.copilot_whatsapp_service import (
            handle_owner_command,
            has_open_builder,
            has_pending_confirmation,
            parse_decision,
        )

        async def command(builder: bool = False, confirm: bool = False) -> None:
            if primary is None:
                # Todavía no escoge negocio: se le pregunta y lo que pidió espera.
                await picker.hold(redis, from_number,
                                  {"text": message, "voice": voice, "builder": builder, "confirm": confirm})
                await picker.ask(from_number, owners)
                return
            await handle_owner_command(db, owner=primary, from_number=from_number, text=message, voice=voice,
                                       business=_business(primary, several))

        # La plática de campañas está abierta: "Sí"/"No"/"1" son respuestas del
        # armador, no de un cliente (aunque haya preguntas de clientes pendientes).
        # Sin negocio escogido se revisan todas: un botón viejo del armador nunca
        # debe tomarse como respuesta a un cliente; se le pregunta el negocio.
        for owner in [primary] if primary is not None else owners:
            if await has_open_builder(owner):
                await command(builder=True)
                return

            # "Sí"/"No" a una acción que el Copiloto le pidió confirmar.
            if parse_decision(message) is not None and await has_pending_confirmation(owner):
                await command(confirm=True)
                return

        pending = (await db.execute(base.order_by(OwnerQuestion.created_at.desc()))).scalars().all()
        if pending and asks_who_asked(message):
            await send_platform_text(from_number, await who_asked_reply(db, list(pending), list(owners)))
            return
        if not pending or not await _answers_question(pending[0].question, message):
            # No contesta a un cliente: es una instrucción para el Copiloto.
            await command()
            return
        if len(pending) > 1:
            await send_platform_text(
                from_number,
                f"Tienes {len(pending)} preguntas pendientes 🙌 Para saber cuál contestas, "
                "mantén presionado el aviso de la pregunta, toca *Responder* y escribe ahí.",
            )
            return
        oq = pending[0]

    answer = message
    advertiser = next(o for o in owners if o.id == oq.advertiser_id)
    customer_reply = await _compose_customer_reply(advertiser, oq.question, answer)

    wamid, err = await send_whatsapp(oq.customer_phone, customer_reply, advertiser=advertiser)
    now = datetime.now(timezone.utc)
    oq.answer = answer
    oq.answered_at = now
    oq.status = "answered" if wamid else "undeliverable"
    if oq.contact_id:
        db.add(
            Message(
                advertiser_id=advertiser.id,
                contact_id=oq.contact_id,
                direction="outbound",
                content=customer_reply,
                status="sent" if wamid else "failed",
                wa_message_id=wamid,
                error_code=None if wamid else err,
                sent_at=now if wamid else None,
            )
        )
    await learn_answer(db, advertiser.id, oq.question, answer)
    await db.commit()
    if oq.contact_id:
        await publish_conversation_event(advertiser.id, {"type": "message", "contact_id": str(oq.contact_id)})

    if wamid:
        confirm = "✅ Listo, ya se lo mandé al cliente y me lo aprendí para la próxima."
    else:
        confirm = (
            "Me lo aprendí para la próxima 🧠, pero no pude mandárselo al cliente — "
            "probablemente ya pasaron más de 24 horas desde su último mensaje. "
            f"Escríbele tú directamente al {oq.customer_phone}."
        )
    from app.services.catalog_reminder import catalog_reminder

    # "¿Tienen fundas?" y las fundas no están en el Catálogo: que las suba (mismo mensaje).
    reminder = await catalog_reminder(db, advertiser.id, oq.question, answer)
    if reminder:
        confirm = f"{confirm}\n\n{reminder}"
    await send_platform_text(from_number, confirm)
