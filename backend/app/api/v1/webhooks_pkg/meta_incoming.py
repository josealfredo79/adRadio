"""
Meta WhatsApp Cloud API webhook — handshake (GET) + events (POST).

Replaces twilio_incoming.py + twilio_status.py: Meta sends both inbound
messages and delivery status updates in the same payload shape (unlike
Twilio's separate status callback URL), routed to the right advertiser by
`phone_number_id` rather than by a per-advertiser webhook token, because
this is one central app serving every advertiser's own WABA (each
advertiser calls POST /{waba_id}/subscribed_apps to route their webhooks
here — see meta_connect_service.subscribe_app_to_waba).
"""
import hashlib
import hmac
import json
import logging

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.crypto import EncryptedValue, decrypt_secret
from app.core.rate_limiter import limiter
from app.database import get_db
from app.models.user import User
from app.services import promo_consent
from app.services.central_number_redirect import customer_redirect_reply
from app.services.inbound_pipeline import InboundMessage, process_inbound_message
from app.services.message_status_service import apply_status_update
from app.services.meta_client import download_media
from app.services.meta_quality_service import apply_quality_signal
from app.services.meta_service import (
    send_typing_indicator,
    send_whatsapp,
    send_whatsapp_reply_buttons,
)
from app.services.owner_question_service import (
    handle_owner_message,
    is_registered_owner,
)
from app.services.platform_whatsapp import (
    mark_window_open,
    platform_enabled,
    platform_token,
    send_platform_text,
)
from app.services.storage_service import upload_bytes
from app.services.whisper_service import transcribe_audio_bytes

logger = logging.getLogger(__name__)

# Cuentas oficiales de WhatsApp/Meta que le escriben al número recién conectado
# ("Continue setting up your account"). No son clientes: el bot les contestaba
# y hasta les daba seguimiento (CityCell, 4-nov-2026).
OFFICIAL_WHATSAPP_NUMBERS = {"16465894168"}


def is_official_whatsapp(from_wa_id: str) -> bool:
    return "".join(ch for ch in from_wa_id if ch.isdigit()) in OFFICIAL_WHATSAPP_NUMBERS

router = APIRouter()


async def meta_webhook_verify(
    hub_mode: str = Query("", alias="hub.mode"),
    hub_verify_token: str = Query("", alias="hub.verify_token"),
    hub_challenge: str = Query("", alias="hub.challenge"),
) -> Response:
    """Meta's one-time webhook handshake."""
    if hub_mode == "subscribe" and hub_verify_token and hmac.compare_digest(
        hub_verify_token, settings.META_WEBHOOK_VERIFY_TOKEN
    ):
        return Response(content=hub_challenge, media_type="text/plain")
    logger.warning("[META WEBHOOK] Handshake failed — mode=%s", hub_mode)
    return Response(status_code=403)


_COEXISTENCE_FIELDS = {"smb_message_echoes", "smb_app_state_sync", "history", "account_update"}


async def _handle_coexistence(db: AsyncSession, field: str, waba_id: str | None, value: dict) -> None:
    """Avisos de los números en coexistencia (app WhatsApp Business + IaRadio):
    ver coexistence_service.py. Un número que no es de ningún negocio se ignora."""
    from app.core.redis import get_redis_optional
    from app.services import coexistence_service as coex

    phone_number_id = (value.get("metadata") or {}).get("phone_number_id")
    advertiser = await coex.advertiser_for(db, phone_number_id, waba_id)
    if advertiser is None:
        logger.info("[META WEBHOOK] %s for unknown number/waba — ignored", field)
        return
    if field == "smb_message_echoes":
        await coex.handle_echoes(db, await get_redis_optional(), advertiser, value)
    elif field == "smb_app_state_sync":
        await coex.handle_contacts(db, advertiser, value)
    elif field == "history":
        await coex.handle_history(db, advertiser, value)
    elif field == "account_update":
        await coex.handle_account_update(db, advertiser, value)


def _hmac_matches(secret: str, raw_body: bytes, header: str) -> bool:
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(header[7:], expected)


async def _advertiser_app_secret(db: AsyncSession, payload: dict) -> str | None:
    """The App Secret of the advertiser's OWN Meta App, for events that come
    from an app connected via the self-service manual flow (not IaRadio's
    central app). Resolved by the WABA id / phone_number_id in the payload."""
    waba_ids: set[str] = set()
    phone_number_ids: set[str] = set()
    for entry in payload.get("entry", []):
        if entry.get("id"):
            waba_ids.add(str(entry["id"]))
        for change in entry.get("changes", []):
            pn = change.get("value", {}).get("metadata", {}).get("phone_number_id")
            if pn:
                phone_number_ids.add(str(pn))
    if not waba_ids and not phone_number_ids:
        return None

    from sqlalchemy import or_
    conds = []
    if waba_ids:
        conds.append(User.meta_waba_id.in_(waba_ids))
    if phone_number_ids:
        conds.append(User.meta_phone_number_id.in_(phone_number_ids))
    result = await db.execute(
        select(User).where(or_(*conds), User.meta_app_secret_cipher.is_not(None))
    )
    advertiser = result.scalars().first()
    if not advertiser or not advertiser.meta_app_secret_cipher:
        return None
    try:
        return decrypt_secret(EncryptedValue(
            cipher=advertiser.meta_app_secret_cipher,
            iv=advertiser.meta_app_secret_iv,
            tag=advertiser.meta_app_secret_tag,
        ))
    except Exception:
        logger.error("[META WEBHOOK] app secret decrypt failed for advertiser=%s", advertiser.id)
        return None


async def _validate_signature(db: AsyncSession, raw_body: bytes, header: str, payload: dict) -> bool:
    """Validate X-Hub-Signature-256 against every secret that could have signed
    this: the advertiser's own App Secret (manual flow) and/or the global
    META_APP_SECRET (central app / Embedded Signup). If neither is available,
    fall back to trusting the URL being unlisted (legacy behavior)."""
    # Central app / Embedded Signup: the global secret signs everything —
    # check it first and skip the DB lookup on the common path.
    if settings.META_APP_SECRET and _hmac_matches(settings.META_APP_SECRET, raw_body, header):
        return True

    # Manual self-service flow: the event is signed with the advertiser's own
    # App Secret. Only worth the DB lookup when there's a signature to check.
    per_advertiser = await _advertiser_app_secret(db, payload) if header else None
    if per_advertiser and _hmac_matches(per_advertiser, raw_body, header):
        return True

    # No secret we can check against — neither the global one nor a stored
    # per-advertiser one — fall back to trusting the URL being unlisted
    # (unchanged legacy behavior; Railway runs with META_APP_SECRET empty).
    return not settings.META_APP_SECRET and per_advertiser is None


def _extract_body_text(msg: dict) -> tuple[str, str | None]:
    """Return (body_text, media_id) for supported message types."""
    msg_type = msg.get("type", "")
    if msg_type == "text":
        return msg.get("text", {}).get("body", "").strip(), None
    if msg_type == "audio":
        return "", msg.get("audio", {}).get("id")
    if msg_type == "button":
        btn = msg.get("button", {})
        return (btn.get("text") or btn.get("payload") or "").strip(), None
    if msg_type == "interactive":
        interactive = msg.get("interactive", {})
        itype = interactive.get("type")
        if itype in ("button_reply", "list_reply"):
            reply = interactive.get(itype, {})
            # "¿Para cuál negocio?" (central_account_picker): el id dice la cuenta
            # aunque WhatsApp recorte dos nombres parecidos al mismo título.
            # "🛒 Lo quiero" (product_buttons): el id dice cuál producto.
            if str(reply.get("id", "")).startswith(("pick:", "want:")):
                return reply["id"], None
            return reply.get("title", "").strip(), None
        return f"[interactive:{itype}]", None
    return f"[media:{msg_type}]", None


# Meta no manda el color (GREEN/YELLOW/RED) en este webhook, solo el evento
# que lo causó — YELLOW solo se puede saber vía polling del Graph API (ver
# tasks.poll_meta_quality_ratings). FLAGGED es la señal de riesgo real.
_QUALITY_EVENT_TO_RATING = {"FLAGGED": "RED", "UNFLAGGED": "GREEN"}


async def _handle_quality_update(db: AsyncSession, waba_id: str | None, value: dict) -> None:
    if not waba_id:
        return
    result = await db.execute(select(User).where(User.meta_waba_id == waba_id))
    advertiser = result.scalar_one_or_none()
    if not advertiser:
        logger.warning("[META WEBHOOK] phone_number_quality_update for unknown WABA=%s", waba_id)
        return

    event = value.get("event", "")
    current_limit = value.get("current_limit")
    logger.warning(
        "[META WEBHOOK] Quality update advertiser=%s event=%s current_limit=%s",
        advertiser.id, event, current_limit,
    )
    await apply_quality_signal(db, advertiser, _QUALITY_EVENT_TO_RATING.get(event), current_limit)


async def _handle_account_alert(db: AsyncSession, waba_id: str | None, value: dict) -> None:
    logger.warning(
        "[META WEBHOOK] account_alerts waba=%s alert_type=%s description=%s",
        waba_id, value.get("alert_type"), value.get("alert_description"),
    )


async def _send_platform_owner(to: str, body: str) -> tuple[str | None, str | None]:
    return await send_platform_text(to, body)


async def _handle_platform_message(db: AsyncSession, msg: dict) -> None:
    """Mensaje al número central: el dueño contesta una pregunta de un
    cliente o le pide algo al Copiloto — por texto, nota de voz o foto (la
    foto de un producto, con o sin texto)."""
    photo = None
    if msg.get("type") == "image":
        image = msg.get("image") or {}
        body_text = (image.get("caption") or "").strip()
        token = await platform_token()
        downloaded = await download_media(image["id"], token) if image.get("id") and token else None
        photo = downloaded  # (bytes, mime) o None si no se pudo bajar
        if photo is None:
            body_text = body_text or "[media:image]"
        voice = False
    else:
        body_text, media_id = _extract_body_text(msg)
        voice = bool(media_id)
        if media_id:
            token = await platform_token()
            downloaded = await download_media(media_id, token) if token else None
            transcription = None
            if downloaded:
                audio_bytes, mime_type = downloaded
                transcription = await transcribe_audio_bytes(audio_bytes, mime_type)
            body_text = transcription or "[audio: transcripción no disponible]"
    await handle_owner_message(
        db,
        from_number=f"+{msg.get('from', '')}",
        text=body_text,
        context_wamid=(msg.get("context") or {}).get("id"),
        voice=voice,
        photo=photo,
    )


@limiter.limit("60/minute")
async def meta_incoming(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    raw_body = await request.body()
    signature = request.headers.get("X-Hub-Signature-256", "")

    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError:
        # Meta disables the subscription after repeated non-200s — always ack.
        logger.warning("[META WEBHOOK] Malformed JSON payload")
        return {"received": True}

    if not await _validate_signature(db, raw_body, signature, payload):
        logger.warning("[META WEBHOOK] Invalid signature")
        return {"received": True}

    for entry in payload.get("entry", []):
        waba_id = entry.get("id")
        for change in entry.get("changes", []):
            field = change.get("field")

            if field == "phone_number_quality_update":
                try:
                    await _handle_quality_update(db, waba_id, change.get("value", {}))
                except Exception:
                    logger.exception("[META WEBHOOK] Failed to process quality update")
                continue

            if field == "account_alerts":
                try:
                    await _handle_account_alert(db, waba_id, change.get("value", {}))
                except Exception:
                    logger.exception("[META WEBHOOK] Failed to process account alert")
                continue

            if field in _COEXISTENCE_FIELDS:
                try:
                    await _handle_coexistence(db, field, waba_id, change.get("value", {}))
                except Exception:
                    logger.exception("[META WEBHOOK] Failed to process %s", field)
                continue

            if field != "messages":
                continue
            value = change.get("value", {})
            phone_number_id = value.get("metadata", {}).get("phone_number_id")
            if not phone_number_id:
                continue

            for status_evt in value.get("statuses", []):
                error_code = None
                errors = status_evt.get("errors") or []
                if not errors and platform_enabled() and phone_number_id == settings.IARADIO_WA_PHONE_NUMBER_ID:
                    # Número central (códigos de /mi, avisos al dueño): poco volumen,
                    # y saber si quedó "delivered" o solo "sent" resuelve "no me llegó".
                    logger.info("[META WEBHOOK] central %s wamid=%s to=...%s", status_evt.get("status"),
                                status_evt.get("id"), str(status_evt.get("recipient_id", ""))[-4:])
                if errors:
                    error_code = str(errors[0].get("code", ""))
                    # Un mensaje que Meta no entregó (ej. el código de /mi): el
                    # motivo exacto solo viene aquí, y sin esto no quedaba rastro.
                    logger.warning(
                        "[META WEBHOOK] %s wamid=%s to=...%s code=%s %s", status_evt.get("status"),
                        status_evt.get("id"), str(status_evt.get("recipient_id", ""))[-4:], error_code,
                        (errors[0].get("title") or errors[0].get("message") or "")[:200],
                    )
                try:
                    await apply_status_update(
                        db, status_evt.get("id", ""), status_evt.get("status", ""), error_code
                    )
                except Exception:
                    logger.warning("[META WEBHOOK] Failed to apply status update", exc_info=True)

            messages = value.get("messages", [])
            official = [m for m in messages if is_official_whatsapp(m.get("from", ""))]
            if official:
                logger.info("[META WEBHOOK] ignoring %d message(s) from an official WhatsApp account", len(official))
                messages = [m for m in messages if m not in official]
            if not messages:
                continue

            if platform_enabled() and phone_number_id == settings.IARADIO_WA_PHONE_NUMBER_ID:
                # Número central de IaRadio. Si escribe un DUEÑO registrado, es
                # su Copiloto (no entra al pipeline del bot). Si escribe el
                # CLIENTE de algún negocio (le llegó su código por aquí), se le
                # manda a su negocio. Cualquier otra persona, si este número
                # también es el bot de una cuenta (la de IaRadio, que atiende a
                # interesados), le contesta ese bot como siempre.
                for msg in messages:
                    await mark_window_open(msg.get("from", ""), msg.get("timestamp"))
                bot_owner = (await db.execute(
                    select(User.id).where(User.meta_phone_number_id == phone_number_id)
                )).first()
                others = []
                for msg in messages:
                    from_number = f"+{msg.get('from', '')}"
                    is_owner = await is_registered_owner(db, from_number)
                    # Botones del permiso para promociones o «Ya no quiero» de una
                    # promoción: se guardan y no le llegan al Copiloto ni al bot.
                    try:
                        if await promo_consent.handle_central_reply(
                            db, msg, is_owner=is_owner, account_id=bot_owner[0] if bot_owner else None
                        ):
                            continue
                    except Exception:
                        logger.exception("[META WEBHOOK] Promo consent reply failed for wamid=%s", msg.get("id"))
                        continue
                    if bot_owner and not is_owner:
                        try:
                            redirect = await customer_redirect_reply(db, from_number, central_account_id=bot_owner[0])
                        except Exception:
                            logger.exception("[META WEBHOOK] Customer redirect lookup failed for wamid=%s", msg.get("id"))
                            redirect = None
                        if redirect:
                            logger.info("[META WEBHOOK] central: customer ...%s sent to their business", from_number[-4:])
                            try:
                                await send_platform_text(from_number, redirect)
                            except Exception:
                                logger.exception("[META WEBHOOK] Customer redirect send failed for wamid=%s", msg.get("id"))
                        else:
                            others.append(msg)
                        continue
                    try:
                        await _handle_platform_message(db, msg)
                    except Exception:
                        logger.exception("[META WEBHOOK] Owner channel failed for wamid=%s", msg.get("id"))
                        continue
                    try:
                        await promo_consent.maybe_ask_owner(db, from_number)
                    except Exception:
                        logger.exception("[META WEBHOOK] Promo consent question failed for wamid=%s", msg.get("id"))
                if not others:
                    continue
                messages = others

            result = await db.execute(select(User).where(User.meta_phone_number_id == phone_number_id))
            advertiser = result.scalar_one_or_none()
            if not advertiser:
                logger.warning("[META WEBHOOK] Unknown phone_number_id=%s — dropping %d message(s)", phone_number_id, len(messages))
                continue

            token = None
            if advertiser.meta_token_cipher:
                try:
                    token = decrypt_secret(
                        EncryptedValue(
                            cipher=advertiser.meta_token_cipher,
                            iv=advertiser.meta_token_iv,
                            tag=advertiser.meta_token_tag,
                        )
                    )
                except Exception:
                    # Broad catch is deliberate: any decrypt failure should
                    # degrade to "no media download", never crash the webhook.
                    logger.error("[META WEBHOOK] Token decrypt failed for advertiser=%s", advertiser.id)

            # Nombre de perfil de WhatsApp de cada remitente, por wa_id.
            profile_names = {
                c.get("wa_id"): (c.get("profile") or {}).get("name")
                for c in value.get("contacts", [])
                if c.get("wa_id")
            }

            for msg in messages:
                from_number = f"+{msg.get('from', '')}"
                wamid = msg.get("id")

                if wamid:
                    # Fired as early as possible (before the potentially-slow
                    # media download/transcription and RAG/Claude call below)
                    # to maximize how much of Meta's 25s typing-indicator
                    # window is actually visible to the customer.
                    try:
                        await send_typing_indicator(wamid, advertiser=advertiser)
                    except Exception:
                        logger.warning("[META WEBHOOK] Failed to send typing indicator", exc_info=True)

                body_text, media_id = _extract_body_text(msg)
                audio_transcription: str | None = None
                media_url: str | None = None

                if media_id and token:
                    downloaded = await download_media(media_id, token)
                    if downloaded:
                        audio_bytes, mime_type = downloaded
                        audio_transcription = await transcribe_audio_bytes(audio_bytes, mime_type)
                        # Re-host to a permanent URL — Meta's resolved media
                        # URL expires in minutes, too short-lived to store
                        # for later playback (e.g. Voces del Barrio).
                        ext = "ogg" if "ogg" in mime_type else "mp3" if "mpeg" in mime_type else "m4a"
                        media_url = await upload_bytes(
                            audio_bytes, f"wa_media/{advertiser.id}/{media_id}.{ext}", mime_type
                        )
                    body_text = audio_transcription or "[audio: transcripción no disponible]"

                inbound = InboundMessage(
                    advertiser=advertiser,
                    from_number=from_number,
                    body_text=body_text,
                    audio_transcription=audio_transcription,
                    media_url=media_url,
                    external_message_id=wamid,
                    profile_name=profile_names.get(msg.get("from")),
                )

                async def _send(to: str, body: str, advertiser=advertiser) -> tuple[str | None, str | None]:
                    return await send_whatsapp(to, body, advertiser=advertiser)

                # Avisos al dueño: por el número central de IaRadio si está
                # configurado — desde el número del negocio solo llegan si el
                # dueño le escribió en las últimas 24h, y con coexistencia
                # nunca (el celular del dueño ES el número del negocio).
                _send_owner = _send_platform_owner if platform_enabled() else _send

                async def _send_buttons(to: str, body: str, buttons: list[str], advertiser=advertiser,
                                        header_image_url: str | None = None) -> tuple[str | None, str | None]:
                    return await send_whatsapp_reply_buttons(to, body, buttons, advertiser=advertiser,
                                                             header_image_url=header_image_url)

                # El agente del cliente (botones Sí/No) solo en el número propio
                # del negocio; el central de IaRadio sigue con su bot de ventas.
                is_central = platform_enabled() and phone_number_id == settings.IARADIO_WA_PHONE_NUMBER_ID

                try:
                    await process_inbound_message(db, inbound, send=_send, send_owner=_send_owner,
                                                  send_buttons=None if is_central else _send_buttons)
                except Exception:
                    logger.exception("[META WEBHOOK] Pipeline failed for advertiser=%s wamid=%s", advertiser.id, wamid)
                    continue
                if is_central:
                    # Interesado del bot de ventas: tras su primera respuesta, ¿quiere promociones?
                    try:
                        await promo_consent.maybe_ask_contact(db, advertiser.id, from_number)
                    except Exception:
                        logger.exception("[META WEBHOOK] Promo consent question failed for wamid=%s", wamid)

    return {"received": True}
