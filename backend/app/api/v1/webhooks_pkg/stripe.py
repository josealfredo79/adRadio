"""
Stripe webhook handler — subscription and payment events.
"""
import logging
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.payments import PLAN_MESSAGES, PLANS
from app.config import settings
from app.core.rate_limiter import limiter
from app.core.redis import get_redis_optional
from app.database import get_db
from app.models.transaction import Transaction
from app.models.user import User
from app.services.analytics_service import capture_event

logger = logging.getLogger(__name__)


async def _lookup_user(customer_id: str | None, db: AsyncSession) -> User | None:
    if not customer_id:
        return None
    result = await db.execute(
        select(User).where(User.stripe_customer_id == customer_id)
    )
    return result.scalar_one_or_none()


async def _reward_referral(db: AsyncSession, referred_user: User, amount_total_cents: int, currency: str = "mxn") -> None:
    """1 mes gratis para quien refirió y para quien llegó referido — se acredita
    como balance de Stripe (se descuenta de la siguiente factura de cada uno,
    no reembolsa el cargo que se acaba de hacer). Solo se aplica una vez por
    usuario referido, controlado por referral_rewarded (no basta con la
    idempotencia por payment_intent porque este bloque corre dentro del mismo
    evento checkout.session.completed que ya pasó esa verificación)."""
    if not referred_user.referred_by_id or referred_user.referral_rewarded or amount_total_cents <= 0:
        return

    referrer = await db.get(User, referred_user.referred_by_id)
    if not referrer:
        return

    import stripe as stripe_lib  # type: ignore

    for target in (referrer, referred_user):
        if not target.stripe_customer_id:
            logger.warning("[REFERRAL] Usuario %s sin stripe_customer_id, no se pudo acreditar", target.id)
            continue
        try:
            stripe_lib.Customer.create_balance_transaction(
                target.stripe_customer_id,
                amount=-amount_total_cents,
                # La moneda del pago: el saldo de un cliente de Stripe es de una
                # sola moneda y rechaza abonos en otra.
                currency=currency.lower(),
                description="Recompensa por referido — 1 mes gratis (IARadio)",
            )
        except stripe_lib.error.StripeError as e:
            logger.error("[REFERRAL] Error acreditando balance a usuario %s: %s", target.id, e)

    referred_user.referral_rewarded = True
    await db.commit()
    logger.info(
        "[REFERRAL] Recompensa aplicada — referidor=%s referido=%s monto=%s centavos USD",
        referrer.id, referred_user.id, amount_total_cents,
    )


async def _apply_addon(
    db: AsyncSession, customer_id: str | None, addon_key: str, payment_intent: str, amount_total: int, currency: str,
) -> None:
    """Paquete extra pagado (payments.py:/checkout/addon): conversaciones del
    bot (no vencen) o envíos de campaña (se suman al saldo)."""
    from app.core.plans import ADDONS

    addon = ADDONS.get(addon_key)
    user = await _lookup_user(customer_id, db)
    if addon is None or user is None:
        logger.warning("[WEBHOOK] addon %s for unknown user/addon (customer=%s)", addon_key, customer_id)
        return
    user.bot_conv_extra = (user.bot_conv_extra or 0) + addon.get("conversations", 0)
    user.messages_remaining = (user.messages_remaining or 0) + addon.get("messages", 0)
    db.add(Transaction(
        advertiser_id=user.id,
        stripe_payment_id=payment_intent,
        amount=amount_total / 100,
        currency=currency.upper(),
        # "+conversations_500": transactions.plan es varchar(20) en la BD.
        plan=f"+{addon_key}"[:20],
        status="succeeded",
    ))
    await db.commit()
    logger.info("[WEBHOOK] Addon %s applied for user %s", addon_key, user.id)
    capture_event("addon_purchased", user_id=user.id, properties={"addon": addon_key, "amount": amount_total / 100})


async def stripe_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
    redis=None,
) -> dict[str, bool]:
    """Handle Stripe webhook events."""
    import stripe as stripe_lib  # type: ignore

    payload = await request.body()
    sig_header = request.headers.get("stripe-signature", "")

    if not settings.STRIPE_WEBHOOK_SECRET:
        logger.error("[WEBHOOK] STRIPE_WEBHOOK_SECRET is not configured")
        raise HTTPException(status_code=500, detail="Webhook secret not configured")

    try:
        event = stripe_lib.Webhook.construct_event(
            payload, sig_header, settings.STRIPE_WEBHOOK_SECRET
        )
    except ValueError:
        logger.warning("[WEBHOOK] Invalid payload")
        raise HTTPException(status_code=400, detail="Payload inválido")
    except stripe_lib.error.SignatureVerificationError:
        logger.warning("[WEBHOOK] Invalid signature")
        raise HTTPException(status_code=400, detail="Firma Stripe inválida")

    # stripe-python 15 entrega un StripeObject que ya no es dict (sin .get):
    # cada pago real tronaba con 500 y el plan nunca se activaba (13-oct,
    # primera prueba real de cobro). Las pruebas no lo veían porque simulaban
    # construct_event con un dict.
    if hasattr(event, "to_dict"):
        event = event.to_dict()
    event_id = event.get("id", "unknown")
    event_type = event["type"]
    data = event["data"]["object"]
    customer_id = data.get("customer")

    logger.info("[WEBHOOK] event=%s id=%s customer=%s", event_type, event_id, customer_id)

    if event_type == "checkout.session.completed":
        metadata = data.get("metadata", {})
        plan = metadata.get("plan")
        amount_total = data.get("amount_total", 0)
        currency = data.get("currency", "mxn")
        payment_intent = data.get("payment_intent") or data.get("id")
        if not payment_intent:
            logger.warning("[WEBHOOK] checkout.session.completed missing payment_intent")
            return {"received": True}

        # Idempotency — skip if already processed
        existing = await db.execute(
            select(Transaction).where(
                Transaction.stripe_payment_id == payment_intent
            )
        )
        if existing.scalar_one_or_none():
            logger.info("[WEBHOOK] Duplicate checkout event %s, skipped", payment_intent)
            return {"received": True}

        addon_key = metadata.get("addon")
        if addon_key:
            await _apply_addon(db, customer_id, addon_key, payment_intent, amount_total, currency)
            return {"received": True}

        is_founder = metadata.get("founder") == "true"
        billing_cycle = metadata.get("billing_cycle", "monthly")

        user = await _lookup_user(customer_id, db)
        if user and plan:
            plan_days = 365 if billing_cycle == "annual" else PLANS.get(plan, {}).get("days", 30)
            user.subscription_status = "active"
            user.current_plan = plan
            user.cancel_at_period_end = False
            user.messages_remaining = (user.messages_remaining or 0) + PLAN_MESSAGES.get(plan, 0)
            user.plan_expires_at = datetime.now(timezone.utc) + timedelta(days=plan_days)
            user.billing_cycle = billing_cycle
            user.messages_refill_at = (
                datetime.now(timezone.utc) + timedelta(days=30) if billing_cycle == "annual" else None
            )
            if is_founder:
                user.is_founder = True

            txn = Transaction(
                advertiser_id=user.id,
                stripe_payment_id=payment_intent,
                amount=amount_total / 100,
                currency=currency.upper(),
                plan=plan,
                status="succeeded",
            )
            db.add(txn)
            await db.commit()
            logger.info("[WEBHOOK] Checkout completed for user %s, plan %s", user.id, plan)
            capture_event("subscription_started", user_id=user.id, properties={"plan": plan, "amount": amount_total / 100})

            await _reward_referral(db, user, amount_total, currency)

    elif event_type == "invoice.payment_succeeded":

        # La factura del primer pago ya la acreditó checkout.session.completed:
        # sin esto, con una API que sí trae payment_intent, se sumaban dos veces
        # los mensajes del plan.
        if data.get("billing_reason") == "subscription_create":
            logger.info("[WEBHOOK] First invoice %s already credited by checkout", data.get("id"))
            return {"received": True}
        # Desde la API 2025-03-31 la factura ya no trae payment_intent: sin el
        # id de la factura como respaldo, ninguna renovación mensual se
        # acreditaba (ni mensajes ni vigencia del plan).
        payment_intent = data.get("payment_intent") or data.get("id")
        if not payment_intent:
            logger.warning("[WEBHOOK] invoice.payment_succeeded missing payment_intent and id")
            return {"received": True}

        # Idempotency
        existing = await db.execute(
            select(Transaction).where(
                Transaction.stripe_payment_id == payment_intent
            )
        )
        if existing.scalar_one_or_none():
            logger.info("[WEBHOOK] Duplicate invoice event %s, skipped", payment_intent)
            return {"received": True}

        user = await _lookup_user(customer_id, db)
        if user and user.current_plan:
            plan_days = 365 if user.billing_cycle == "annual" else PLANS.get(user.current_plan, {}).get("days", 30)
            user.messages_remaining = (user.messages_remaining or 0) + PLAN_MESSAGES.get(user.current_plan, 0)
            user.subscription_status = "active"
            user.cancel_at_period_end = False
            user.plan_expires_at = datetime.now(timezone.utc) + timedelta(days=plan_days)
            if user.billing_cycle == "annual":
                # Renovación anual de Stripe — reinicia también el ciclo mensual
                # interno de recarga de mensajes (ver replenish_annual_message_quota).
                user.messages_refill_at = datetime.now(timezone.utc) + timedelta(days=30)

            txn = Transaction(
                advertiser_id=user.id,
                stripe_payment_id=payment_intent,
                amount=data.get("amount_paid", 0) / 100,
                currency=data.get("currency", "mxn").upper(),
                plan=user.current_plan,
                invoice_pdf_url=data.get("invoice_pdf"),
                status="succeeded",
            )
            db.add(txn)
            await db.commit()
            logger.info("[WEBHOOK] Invoice paid for user %s, plan %s", user.id, user.current_plan)
            capture_event("invoice_paid", user_id=user.id, properties={"plan": user.current_plan})

    elif event_type == "invoice.payment_failed":

        payment_intent = data.get("payment_intent")
        user = await _lookup_user(customer_id, db)
        if user and payment_intent:
            # Idempotency
            existing = await db.execute(
                select(Transaction).where(
                    Transaction.stripe_payment_id == payment_intent
                )
            )
            if existing.scalar_one_or_none():
                logger.info("[WEBHOOK] Duplicate payment_failed event %s, skipped", payment_intent)
                return {"received": True}

            amount = data.get("amount_due", 0) / 100
            currency = data.get("currency", "mxn").upper()

            txn = Transaction(
                advertiser_id=user.id,
                stripe_payment_id=payment_intent,
                amount=amount,
                currency=currency,
                plan=user.current_plan,
                status="failed",
            )
            db.add(txn)
            await db.commit()
            logger.warning(
                "[WEBHOOK] Payment failed for user %s, amount=%s %s",
                user.id, amount, currency,
            )

    elif event_type == "customer.subscription.updated":
        status = data.get("status")
        user = await _lookup_user(customer_id, db)
        if not user:
            return {"received": True}

        # Idempotency — skip if no meaningful change
        cancel = data.get("cancel_at_period_end", False)
        target_status = None
        if status == "active":
            target_status = "active"
        elif status in ("past_due", "incomplete", "unpaid"):
            target_status = "suspended"
        elif status == "canceled":
            target_status = "churned"

        status_unchanged = (
            target_status and
            user.subscription_status == target_status and
            user.cancel_at_period_end == cancel
        )
        if status_unchanged:
            logger.info(
                "[WEBHOOK] Duplicate subscription.updated event %s skipped (already %s)",
                event_id, target_status,
            )
            return {"received": True}

        changed = False

        # Sync cancel_at_period_end from Stripe
        if cancel != user.cancel_at_period_end:
            user.cancel_at_period_end = cancel
            changed = True
            logger.info("[WEBHOOK] Synced cancel_at_period_end=%s for user %s", cancel, user.id)

        if status == "active":
            if user.subscription_status == "suspended":
                user.subscription_status = "active"
                user.messages_remaining = max(user.messages_remaining or 0, 1)
                changed = True
                logger.info("[WEBHOOK] Subscription reactivated for user %s", user.id)
        elif status in ("past_due", "incomplete", "unpaid"):
            user.subscription_status = "suspended"
            user.messages_remaining = 0
            await db.commit()
            logger.warning(
                "[WEBHOOK] Subscription adverse for user %s — status=%s",
                user.id, status,
            )
        elif status == "canceled":
            user.subscription_status = "churned"
            user.messages_remaining = 0
            user.cancel_at_period_end = False
            await db.commit()
            logger.info("[WEBHOOK] Subscription canceled for user %s", user.id)
            capture_event("subscription_cancelled", user_id=user.id)

        if changed and status == "active":
            await db.commit()

    elif event_type == "customer.subscription.deleted":
        user = await _lookup_user(customer_id, db)
        if not user:
            return {"received": True}
        if user.subscription_status == "churned":
            logger.info("[WEBHOOK] Duplicate subscription.deleted event %s skipped", event_id)
            return {"received": True}
        user.subscription_status = "churned"
        user.messages_remaining = 0
        user.cancel_at_period_end = False
        await db.commit()
        logger.info("[WEBHOOK] Subscription deleted for user %s", user.id)

    elif event_type == "checkout.session.expired":
        # La página de pago caducó (30 min) sin pagarse: el lugar de Fundador
        # que se apartó al abrirla regresa. Una vez por página aunque Stripe
        # repita el aviso; sin Redis no se regresa (mejor perder un lugar que
        # vender más de los anunciados).
        if (data.get("metadata") or {}).get("founder") == "true":
            session_id = data.get("id")
            if redis is None or not session_id:
                logger.warning("[FOUNDER] página %s caducó pero sin Redis no se regresa el lugar", session_id)
            elif await redis.set(f"founder_release:{session_id}", "1", nx=True, ex=90 * 24 * 3600):
                from app.api.v1.payments import release_founder_slot

                await release_founder_slot(db)
                logger.info("[FOUNDER] lugar regresado: la página de pago %s caducó sin pagar", session_id)

    elif event_type in ("charge.refunded", "charge.dispute.created"):

        payment_intent = data.get("payment_intent")
        if payment_intent:
            result = await db.execute(
                select(Transaction).where(
                    Transaction.stripe_payment_id == payment_intent
                )
            )
            txn = result.scalar_one_or_none()
            if txn:
                txn.status = "refunded"
                await db.commit()
                logger.info("[WEBHOOK] Transaction %s updated to refunded", payment_intent)

    return {"received": True}


# Rate-limited route wrapper (tests call stripe_webhook directly)
@limiter.limit("20/minute")
async def stripe_webhook_route(
    request: Request,
    db: AsyncSession = Depends(get_db),
    redis=Depends(get_redis_optional),
) -> dict[str, bool]:
    """Rate-limited wrapper for stripe_webhook."""
    return await stripe_webhook(request, db, redis)
