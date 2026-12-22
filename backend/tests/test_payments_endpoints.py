"""Tests for payments.py — plan catalog and the pricing-strategy features
built on top of it (tier Micro, programa Fundadores, pago anual, referidos)."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select

from app.api.deps import PLAN_ORDER, PLAN_RADIO_LIMITS, check_feature_access
from app.api.v1.payments import (
    FOUNDER_PRICES,
    PLAN_MESSAGES,
    PLANS,
    CheckoutSessionBody,
    _claim_founder_slot,
    create_checkout_session,
    founder_status,
)
from app.core.security import generate_referral_code, hash_password
from app.database import AsyncSessionLocal, engine
from app.models.founder_program import FounderProgram
from app.models.user import User


async def _seed_user(current_plan: str = "trial", **kwargs):
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        user = User(
            email=f"{uuid.uuid4()}@test.com", password_hash=hash_password("x"),
            current_plan=current_plan, subscription_status="active",
            **kwargs,
        )
        db.add(user)
        await db.commit()
        return user.id


async def _cleanup(user_ids):
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        await db.execute(delete(User).where(User.id.in_(user_ids)))
        await db.commit()
    await engine.dispose()


async def _set_founder_slots(total: int, used: int):
    """Overwrite the singleton founder_program row for a deterministic test scenario."""
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(FounderProgram).limit(1))
        program = result.scalar_one()
        original = (program.slots_total, program.slots_used)
        program.slots_total = total
        program.slots_used = used
        await db.commit()
    return original


async def _restore_founder_slots(original: tuple[int, int]):
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(FounderProgram).limit(1))
        program = result.scalar_one()
        program.slots_total, program.slots_used = original
        await db.commit()
    await engine.dispose()


def _fake_request():
    req = AsyncMock()
    req.headers.get.return_value = "fake_sig"
    req.body = AsyncMock(return_value=b"{}")
    return req


class TestMicroPlan:
    def test_micro_plan_exists_below_starter_price(self):
        assert "micro" in PLANS
        assert PLANS["micro"]["price_mxn"] < PLANS["starter"]["price_mxn"]
        assert PLANS["micro"]["messages"] < PLANS["starter"]["messages"]

    def test_micro_plan_messages_in_plan_messages_map(self):
        assert PLAN_MESSAGES["micro"] == PLANS["micro"]["messages"]

    def test_micro_is_ordered_below_starter(self):
        assert PLAN_ORDER.index("micro") < PLAN_ORDER.index("starter")
        assert PLAN_ORDER.index("trial") < PLAN_ORDER.index("micro")

    def test_micro_has_no_radio_ads(self):
        assert PLAN_RADIO_LIMITS["micro"] == 0

    @pytest.mark.asyncio
    async def test_micro_user_does_not_get_rag_feature(self):
        user_id = await _seed_user(current_plan="micro")
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                assert check_feature_access(user, "rag") is False
        finally:
            await _cleanup([user_id])


class TestFounderProgram:
    def test_founder_prices_only_cover_starter_and_growth(self):
        assert set(FOUNDER_PRICES.keys()) == {"starter", "growth"}
        for plan_key, founder_price in FOUNDER_PRICES.items():
            assert founder_price["price_mxn"] < PLANS[plan_key]["price_mxn"]

    @pytest.mark.asyncio
    async def test_claim_slot_succeeds_and_increments(self):
        original = await _set_founder_slots(total=5, used=2)
        try:
            async with AsyncSessionLocal() as db:
                claimed = await _claim_founder_slot(db)
            assert claimed is True
            async with AsyncSessionLocal() as db:
                result = await db.execute(select(FounderProgram).limit(1))
                assert result.scalar_one().slots_used == 3
        finally:
            await _restore_founder_slots(original)

    @pytest.mark.asyncio
    async def test_claim_slot_fails_when_exhausted(self):
        original = await _set_founder_slots(total=5, used=5)
        try:
            async with AsyncSessionLocal() as db:
                claimed = await _claim_founder_slot(db)
            assert claimed is False
            async with AsyncSessionLocal() as db:
                result = await db.execute(select(FounderProgram).limit(1))
                assert result.scalar_one().slots_used == 5  # unchanged, not oversold
        finally:
            await _restore_founder_slots(original)

    @pytest.mark.asyncio
    async def test_concurrent_claims_never_oversell(self):
        """The atomic UPDATE...WHERE...RETURNING must let exactly N claims
        succeed out of N+extra concurrent attempts, never more."""
        original = await _set_founder_slots(total=3, used=0)
        try:
            async def claim():
                async with AsyncSessionLocal() as db:
                    return await _claim_founder_slot(db)

            results = await asyncio.gather(*[claim() for _ in range(8)])
            assert sum(1 for r in results if r) == 3
            async with AsyncSessionLocal() as db:
                result = await db.execute(select(FounderProgram).limit(1))
                assert result.scalar_one().slots_used == 3
        finally:
            await _restore_founder_slots(original)

    @pytest.mark.asyncio
    async def test_founder_status_reflects_real_slots(self):
        original = await _set_founder_slots(total=25, used=20)
        try:
            async with AsyncSessionLocal() as db:
                out = await founder_status(db)
            assert out == {
                "available": True, "slots_left": 5, "slots_total": 25, "prices": FOUNDER_PRICES,
            }
        finally:
            await _restore_founder_slots(original)

    @pytest.mark.asyncio
    async def test_founder_status_unavailable_when_exhausted(self):
        original = await _set_founder_slots(total=25, used=25)
        try:
            async with AsyncSessionLocal() as db:
                out = await founder_status(db)
            assert out["available"] is False
            assert out["slots_left"] == 0
        finally:
            await _restore_founder_slots(original)

    @pytest.mark.asyncio
    async def test_checkout_rejects_founder_on_ineligible_plan(self):
        user_id = await _seed_user()
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                with patch("app.api.v1.payments.settings.STRIPE_SECRET_KEY", "sk_test_fake"), \
                        pytest.raises(HTTPException) as exc_info:
                    await create_checkout_session(
                        request=_fake_request(),
                        body=CheckoutSessionBody(plan="pro", founder=True),
                        current_user=user, db=db, _=None, redis=None,
                    )
                assert exc_info.value.status_code == 400
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_checkout_rejects_founder_plus_annual_combo(self):
        user_id = await _seed_user()
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                with pytest.raises(HTTPException) as exc_info:
                    await create_checkout_session(
                        request=_fake_request(),
                        body=CheckoutSessionBody(plan="starter", founder=True, billing_cycle="annual"),
                        current_user=user, db=db, _=None, redis=None,
                    )
                assert exc_info.value.status_code == 400
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_checkout_returns_409_when_slots_exhausted(self):
        user_id = await _seed_user()
        original = await _set_founder_slots(total=1, used=1)
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                with patch("app.api.v1.payments.settings.STRIPE_SECRET_KEY", "sk_test_fake"), \
                        pytest.raises(HTTPException) as exc_info:
                    await create_checkout_session(
                        request=_fake_request(),
                        body=CheckoutSessionBody(plan="starter", founder=True),
                        current_user=user, db=db, _=None, redis=None,
                    )
                assert exc_info.value.status_code == 409
        finally:
            await _restore_founder_slots(original)
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_checkout_uses_founder_price_and_does_not_double_claim_on_retry(self):
        """The 'No such customer' retry path must not claim a second slot
        for the same request — this was a real bug caught during review."""
        user_id = await _seed_user()
        original = await _set_founder_slots(total=5, used=0)
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)

                fake_session = MagicMock(url="https://checkout.stripe.com/fake")
                with patch("app.api.v1.payments._resolve_stripe_customer", new=AsyncMock(return_value="cus_fake")), \
                     patch("app.api.v1.payments.stripe_lib.checkout.Session.create", return_value=fake_session) as mock_create, \
                     patch("app.api.v1.payments.settings") as mock_settings, \
                     patch("app.api.v1.payments.store_idempotency_response", new=AsyncMock()):
                    mock_settings.STRIPE_SECRET_KEY = "sk_test_fake"
                    mock_settings.FRONTEND_URL = "https://iaradio.online"
                    out = await create_checkout_session(
                        request=_fake_request(),
                        body=CheckoutSessionBody(plan="starter", founder=True),
                        current_user=user, db=db, _=None, redis=None,
                    )
            assert out == {"checkout_url": "https://checkout.stripe.com/fake"}
            call_kwargs = mock_create.call_args.kwargs
            assert call_kwargs["line_items"][0]["price_data"]["unit_amount"] == FOUNDER_PRICES["starter"]["price_mxn"] * 100
            assert call_kwargs["metadata"]["founder"] == "true"

            async with AsyncSessionLocal() as db:
                result = await db.execute(select(FounderProgram).limit(1))
                assert result.scalar_one().slots_used == 1  # claimed exactly once
        finally:
            await _restore_founder_slots(original)
            await _cleanup([user_id])

    async def _slots_used(self):
        async with AsyncSessionLocal() as db:
            return (await db.execute(select(FounderProgram.slots_used).limit(1))).scalar_one()

    async def _checkout_failing(self, user_id, *errors):
        import stripe as stripe_lib

        async with AsyncSessionLocal() as db:
            user = await db.get(User, user_id)
            with patch("app.api.v1.payments._resolve_stripe_customer", new=AsyncMock(return_value="cus_fake")), \
                 patch("app.api.v1.payments.stripe_lib.checkout.Session.create",
                       side_effect=[stripe_lib.error.InvalidRequestError(e, None) if e.startswith("No such")
                                    else stripe_lib.error.APIConnectionError(e) for e in errors]), \
                 patch("app.api.v1.payments.settings") as mock_settings, \
                 patch("app.api.v1.payments.store_idempotency_response", new=AsyncMock()):
                mock_settings.STRIPE_SECRET_KEY = "sk_test_fake"
                mock_settings.FRONTEND_URL = "https://iaradio.online"
                with pytest.raises(HTTPException) as exc:
                    await create_checkout_session(
                        request=_fake_request(), body=CheckoutSessionBody(plan="starter", founder=True),
                        current_user=user, db=db, _=None, redis=None,
                    )
        return exc.value.status_code

    @pytest.mark.asyncio
    async def test_checkout_that_fails_gives_the_founder_slot_back(self):
        """Si Stripe no abre la página de pago, el lugar apartado regresa
        (antes se perdía para siempre). Con el reintento "No such customer"
        también regresa una sola vez, no dos."""
        user_id = await _seed_user()
        original = await _set_founder_slots(total=5, used=2)
        try:
            assert await self._checkout_failing(user_id, "Stripe caído") == 502
            assert await self._slots_used() == 2
            assert await self._checkout_failing(user_id, "No such customer: cus_fake", "Stripe caído") == 502
            assert await self._slots_used() == 2
        finally:
            await _restore_founder_slots(original)
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_failure_after_stripe_created_the_page_keeps_the_slot(self):
        """Si la página ya existe en Stripe y luego falla algo (Redis), el lugar
        NO regresa aquí: lo regresa el aviso de "caducó". Si no, contaría doble."""
        user_id = await _seed_user()
        original = await _set_founder_slots(total=5, used=2)
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                with patch("app.api.v1.payments._resolve_stripe_customer", new=AsyncMock(return_value="cus_fake")), \
                     patch("app.api.v1.payments.stripe_lib.checkout.Session.create",
                           return_value=MagicMock(url="https://checkout.stripe.com/fake")), \
                     patch("app.api.v1.payments.settings") as mock_settings, \
                     patch("app.api.v1.payments.store_idempotency_response",
                           new=AsyncMock(side_effect=ConnectionError("redis"))):
                    mock_settings.STRIPE_SECRET_KEY = "sk_test_fake"
                    mock_settings.FRONTEND_URL = "https://iaradio.online"
                    with pytest.raises(HTTPException):
                        await create_checkout_session(
                            request=_fake_request(), body=CheckoutSessionBody(plan="starter", founder=True),
                            current_user=user, db=db, _=None, redis=None,
                        )
            assert await self._slots_used() == 3
        finally:
            await _restore_founder_slots(original)
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_expired_founder_checkout_gives_the_slot_back_once(self):
        """La página de pago de Fundador caducó sin pagarse: el lugar regresa,
        una sola vez aunque Stripe repita el aviso. Una página normal no toca
        los lugares, y sin Redis no se regresa (mejor perder uno que vender de más)."""
        from app.api.v1.webhooks_pkg.stripe import stripe_webhook
        from tests.test_customer_account import MemRedis

        def event(session_id, founder):
            return {"id": f"evt_{session_id}", "type": "checkout.session.expired", "data": {"object": {
                "id": session_id, "object": "checkout.session", "customer": "cus_x",
                "metadata": {"plan": "starter", "founder": founder}}}}

        async def deliver(evt, redis):
            async with AsyncSessionLocal() as db:
                with patch("app.api.v1.webhooks_pkg.stripe.settings") as mock_settings, \
                     patch("stripe.Webhook.construct_event", return_value=evt):
                    mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
                    return await stripe_webhook(_fake_request(), db, redis)

        original = await _set_founder_slots(total=5, used=3)
        redis = MemRedis()
        try:
            assert await deliver(event("cs_1", "true"), redis) == {"received": True}
            assert await self._slots_used() == 2
            await deliver(event("cs_1", "true"), redis)  # Stripe lo repite
            assert await self._slots_used() == 2
            await deliver(event("cs_2", "false"), redis)
            await deliver(event("cs_3", "true"), None)
            assert await self._slots_used() == 2
            await _set_founder_slots(total=5, used=0)
            await deliver(event("cs_4", "true"), redis)
            assert await self._slots_used() == 0  # nunca baja de cero
        finally:
            await _restore_founder_slots(original)

    @pytest.mark.asyncio
    async def test_webhook_checkout_completed_sets_is_founder(self):
        from app.api.v1.webhooks_pkg.stripe import stripe_webhook

        user_id = await _seed_user()
        try:
            mock_event = {
                "id": "evt_founder_1",
                "type": "checkout.session.completed",
                "data": {"object": {
                    "customer": "cus_founder_test",
                    "metadata": {"plan": "starter", "user_id": str(user_id), "founder": "true", "billing_cycle": "monthly"},
                    "amount_total": 34900,
                    "currency": "mxn",
                    "payment_intent": f"pi_founder_{uuid.uuid4()}",
                }},
            }
            async with AsyncSessionLocal() as db:
                u = await db.get(User, user_id)
                u.stripe_customer_id = "cus_founder_test"
                await db.commit()

            with patch("app.api.v1.webhooks_pkg.stripe.settings") as mock_settings, \
                 patch("stripe.Webhook.construct_event", return_value=mock_event):
                mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
                async with AsyncSessionLocal() as db:
                    await stripe_webhook(_fake_request(), db)

            async with AsyncSessionLocal() as db:
                reloaded = await db.get(User, user_id)
                assert reloaded.is_founder is True
                assert reloaded.current_plan == "starter"
        finally:
            await _cleanup([user_id])


class TestAnnualBilling:
    @pytest.mark.asyncio
    async def test_checkout_annual_uses_10x_monthly_price_and_year_interval(self):
        user_id = await _seed_user()
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                fake_session = MagicMock(url="https://checkout.stripe.com/fake")
                with patch("app.api.v1.payments._resolve_stripe_customer", new=AsyncMock(return_value="cus_fake")), \
                     patch("app.api.v1.payments.stripe_lib.checkout.Session.create", return_value=fake_session) as mock_create, \
                     patch("app.api.v1.payments.settings") as mock_settings, \
                     patch("app.api.v1.payments.store_idempotency_response", new=AsyncMock()):
                    mock_settings.STRIPE_SECRET_KEY = "sk_test_fake"
                    mock_settings.FRONTEND_URL = "https://iaradio.online"
                    await create_checkout_session(
                        request=_fake_request(),
                        body=CheckoutSessionBody(plan="growth", billing_cycle="annual"),
                        current_user=user, db=db, _=None, redis=None,
                    )
            call_kwargs = mock_create.call_args.kwargs
            price_data = call_kwargs["line_items"][0]["price_data"]
            assert price_data["unit_amount"] == PLANS["growth"]["price_mxn"] * 10 * 100
            assert price_data["recurring"]["interval"] == "year"
            assert call_kwargs["metadata"]["billing_cycle"] == "annual"
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_webhook_checkout_completed_annual_sets_billing_cycle_and_refill(self):
        from app.api.v1.webhooks_pkg.stripe import stripe_webhook

        user_id = await _seed_user()
        try:
            mock_event = {
                "id": "evt_annual_1",
                "type": "checkout.session.completed",
                "data": {"object": {
                    "customer": "cus_annual_test",
                    "metadata": {"plan": "growth", "user_id": str(user_id), "founder": "false", "billing_cycle": "annual"},
                    "amount_total": 59000 * 10,
                    "currency": "mxn",
                    "payment_intent": f"pi_annual_{uuid.uuid4()}",
                }},
            }
            async with AsyncSessionLocal() as db:
                u = await db.get(User, user_id)
                u.stripe_customer_id = "cus_annual_test"
                await db.commit()

            before = datetime.now(timezone.utc)
            with patch("app.api.v1.webhooks_pkg.stripe.settings") as mock_settings, \
                 patch("stripe.Webhook.construct_event", return_value=mock_event):
                mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
                async with AsyncSessionLocal() as db:
                    await stripe_webhook(_fake_request(), db)

            async with AsyncSessionLocal() as db:
                reloaded = await db.get(User, user_id)
                assert reloaded.billing_cycle == "annual"
                assert reloaded.messages_refill_at is not None
                assert before + timedelta(days=29) < reloaded.messages_refill_at < before + timedelta(days=31)
                # plan_expires_at debe cubrir el año completo, no solo 30 días
                assert reloaded.plan_expires_at > before + timedelta(days=300)
        finally:
            await _cleanup([user_id])

    def test_replenish_annual_message_quota_tops_up_and_advances_cycle(self):
        # Plain sync test (not @pytest.mark.asyncio): replenish_annual_message_quota()
        # manages its own event loop internally via run_async/asyncio.run, which
        # cannot be called from inside a loop pytest-asyncio already has running —
        # so seeding/cleanup each get their own separate asyncio.run() call.
        from app.workers.tasks import replenish_annual_message_quota

        past_due = datetime.now(timezone.utc) - timedelta(hours=1)
        user_id = asyncio.run(_seed_user(
            current_plan="growth", billing_cycle="annual",
            messages_remaining=10, messages_refill_at=past_due,
        ))
        try:
            asyncio.run(engine.dispose())
            with patch("app.database.CeleryAsyncSessionLocal", AsyncSessionLocal), \
                 patch("app.workers.tasks.run_async", side_effect=lambda coro: asyncio.run(coro)):
                replenish_annual_message_quota()

            async def _check():
                await engine.dispose()
                async with AsyncSessionLocal() as db:
                    return await db.get(User, user_id)
            reloaded = asyncio.run(_check())
            assert reloaded.messages_remaining == 10 + PLANS["growth"]["messages"]
            assert reloaded.messages_refill_at > datetime.now(timezone.utc) + timedelta(days=29)
        finally:
            asyncio.run(_cleanup([user_id]))

    def test_replenish_skips_monthly_billing_users(self):
        from app.workers.tasks import replenish_annual_message_quota

        past_due = datetime.now(timezone.utc) - timedelta(hours=1)
        # billing_cycle stays "monthly" (default) even though messages_refill_at
        # is technically set/past — should never happen in practice, but confirms
        # the query filters on billing_cycle, not just the timestamp.
        user_id = asyncio.run(_seed_user(
            current_plan="growth", messages_remaining=10, messages_refill_at=past_due,
        ))
        try:
            asyncio.run(engine.dispose())
            with patch("app.database.CeleryAsyncSessionLocal", AsyncSessionLocal), \
                 patch("app.workers.tasks.run_async", side_effect=lambda coro: asyncio.run(coro)):
                replenish_annual_message_quota()

            async def _check():
                await engine.dispose()
                async with AsyncSessionLocal() as db:
                    return await db.get(User, user_id)
            reloaded = asyncio.run(_check())
            assert reloaded.messages_remaining == 10  # untouched
        finally:
            asyncio.run(_cleanup([user_id]))


class TestReferrals:
    def test_generate_referral_code_charset_and_length(self):
        code = generate_referral_code()
        assert len(code) == 6
        assert code.isalnum() and code.isupper()
        for ambiguous in "0O1IL":
            assert ambiguous not in code

    @pytest.mark.asyncio
    async def test_register_generates_unique_referral_code(self):
        from httpx import ASGITransport, AsyncClient

        from app.main import app

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            email = f"{uuid.uuid4()}@test.com"
            resp = await client.post("/api/v1/auth/register", json={
                "email": email, "password": "TestPass123!", "business_name": "Referral Test",
            })
        assert resp.status_code == 201

        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(select(User).where(User.email == email))
                user = result.scalar_one()
                assert user.referral_code is not None
                assert len(user.referral_code) == 6
                assert user.referred_by_id is None
        finally:
            await _cleanup([user.id])

    @pytest.mark.asyncio
    async def test_register_with_valid_ref_sets_referred_by(self):
        from httpx import ASGITransport, AsyncClient

        from app.main import app

        referrer_id = await _seed_user(referral_code="TESTR1")
        try:
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                email = f"{uuid.uuid4()}@test.com"
                resp = await client.post("/api/v1/auth/register", json={
                    "email": email, "password": "TestPass123!", "business_name": "Referred Test",
                    "ref": "testr1",  # minúsculas — debe normalizar a mayúsculas
                })
            assert resp.status_code == 201

            async with AsyncSessionLocal() as db:
                result = await db.execute(select(User).where(User.email == email))
                referred = result.scalar_one()
                assert referred.referred_by_id == referrer_id
        finally:
            await _cleanup([referrer_id, referred.id])

    @pytest.mark.asyncio
    async def test_register_with_invalid_ref_does_not_fail(self):
        from httpx import ASGITransport, AsyncClient

        from app.main import app

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            email = f"{uuid.uuid4()}@test.com"
            resp = await client.post("/api/v1/auth/register", json={
                "email": email, "password": "TestPass123!", "business_name": "No Ref Test",
                "ref": "NOTREAL",
            })
        assert resp.status_code == 201

        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(select(User).where(User.email == email))
                user = result.scalar_one()
                assert user.referred_by_id is None
        finally:
            await _cleanup([user.id])

    @pytest.mark.asyncio
    async def test_reward_referral_credits_both_and_marks_rewarded(self):
        from app.api.v1.webhooks_pkg.stripe import _reward_referral

        referrer_id = await _seed_user(stripe_customer_id="cus_referrer")
        referred_id = await _seed_user(referred_by_id=referrer_id, stripe_customer_id="cus_referred")
        try:
            async with AsyncSessionLocal() as db:
                referred = await db.get(User, referred_id)
                with patch("stripe.Customer.create_balance_transaction") as mock_credit:
                    await _reward_referral(db, referred, amount_total_cents=34900)

            assert mock_credit.call_count == 2
            credited_customers = {c.args[0] for c in mock_credit.call_args_list}
            assert credited_customers == {"cus_referrer", "cus_referred"}
            for call in mock_credit.call_args_list:
                assert call.kwargs["amount"] == -34900
                assert call.kwargs["currency"] == "mxn"

            async with AsyncSessionLocal() as db:
                reloaded = await db.get(User, referred_id)
                assert reloaded.referral_rewarded is True
        finally:
            await _cleanup([referrer_id, referred_id])

    @pytest.mark.asyncio
    async def test_reward_referral_is_noop_when_already_rewarded(self):
        from app.api.v1.webhooks_pkg.stripe import _reward_referral

        referrer_id = await _seed_user(stripe_customer_id="cus_referrer")
        referred_id = await _seed_user(
            referred_by_id=referrer_id, stripe_customer_id="cus_referred", referral_rewarded=True,
        )
        try:
            async with AsyncSessionLocal() as db:
                referred = await db.get(User, referred_id)
                with patch("stripe.Customer.create_balance_transaction") as mock_credit:
                    await _reward_referral(db, referred, amount_total_cents=34900)
            mock_credit.assert_not_called()
        finally:
            await _cleanup([referrer_id, referred_id])

    @pytest.mark.asyncio
    async def test_reward_referral_is_noop_without_referrer(self):
        from app.api.v1.webhooks_pkg.stripe import _reward_referral

        user_id = await _seed_user(stripe_customer_id="cus_solo")
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                with patch("stripe.Customer.create_balance_transaction") as mock_credit:
                    await _reward_referral(db, user, amount_total_cents=34900)
            mock_credit.assert_not_called()
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_reward_referral_skips_credit_but_marks_rewarded_when_referrer_has_no_stripe_customer(self):
        from app.api.v1.webhooks_pkg.stripe import _reward_referral

        referrer_id = await _seed_user()  # sin stripe_customer_id
        referred_id = await _seed_user(referred_by_id=referrer_id, stripe_customer_id="cus_referred")
        try:
            async with AsyncSessionLocal() as db:
                referred = await db.get(User, referred_id)
                with patch("stripe.Customer.create_balance_transaction") as mock_credit:
                    await _reward_referral(db, referred, amount_total_cents=34900)
            mock_credit.assert_called_once_with(
                "cus_referred", amount=-34900, currency="mxn",
                description="Recompensa por referido — 1 mes gratis (IARadio)",
            )
            async with AsyncSessionLocal() as db:
                reloaded = await db.get(User, referred_id)
                assert reloaded.referral_rewarded is True
        finally:
            await _cleanup([referrer_id, referred_id])

    @pytest.mark.asyncio
    async def test_referral_stats_endpoint(self):
        from app.api.v1.profile import get_referral_stats

        referrer_id = await _seed_user(referral_code="STATS1")
        referred_ids = [
            await _seed_user(referred_by_id=referrer_id),
            await _seed_user(referred_by_id=referrer_id, referral_rewarded=True),
        ]
        try:
            async with AsyncSessionLocal() as db:
                referrer = await db.get(User, referrer_id)
                out = await get_referral_stats(db=db, current_user=referrer)
            assert out == {"code": "STATS1", "referred_count": 2, "paying_referrals": 1}
        finally:
            await _cleanup([referrer_id] + referred_ids)


# docs/specs/2026-10-12-cobro-en-pesos.md — se cobra exactamente lo anunciado, en pesos.
class TestChargedInPesos:
    async def _checkout(self, plan, cycle="monthly", founder=False):
        user_id = await _seed_user()
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                with patch("app.api.v1.payments._resolve_stripe_customer", new=AsyncMock(return_value="cus_fake")), \
                     patch("app.api.v1.payments._claim_founder_slot", new=AsyncMock(return_value=True)), \
                     patch("app.api.v1.payments.stripe_lib.checkout.Session.create",
                           return_value=MagicMock(url="https://checkout.stripe.com/x")) as create, \
                     patch("app.api.v1.payments.settings") as s, \
                     patch("app.api.v1.payments.store_idempotency_response", new=AsyncMock()):
                    s.STRIPE_SECRET_KEY = "sk_test_fake"
                    s.FRONTEND_URL = "https://iaradio.online"
                    await create_checkout_session(
                        request=_fake_request(),
                        body=CheckoutSessionBody(plan=plan, billing_cycle=cycle, founder=founder),
                        current_user=user, db=db, _=None, redis=None,
                    )
            return create.call_args.kwargs["line_items"][0]["price_data"]
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    @pytest.mark.parametrize("plan,pesos", [("starter", 449), ("growth", 899), ("pro", 1799), ("enterprise", 4999)])
    async def test_caso1_monthly_plan_is_the_advertised_price_in_pesos(self, plan, pesos):
        price = await self._checkout(plan)
        assert (price["currency"], price["unit_amount"]) == ("mxn", pesos * 100)
        assert price["recurring"]["interval"] == "month"

    @pytest.mark.asyncio
    async def test_caso2_annual_is_ten_months_in_pesos(self):
        price = await self._checkout("starter", cycle="annual")
        assert (price["currency"], price["unit_amount"]) == ("mxn", 4490 * 100)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("plan,pesos", [("starter", 319), ("growth", 629)])
    async def test_caso3_founder_price_in_pesos(self, plan, pesos):
        price = await self._checkout(plan, founder=True)
        assert (price["currency"], price["unit_amount"]) == ("mxn", pesos * 100)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("addon,pesos", [("conversations_500", 149), ("messages_500", 99)])
    async def test_caso4_addons_in_pesos(self, addon, pesos):
        from app.api.v1.payments import AddonCheckoutBody, create_addon_checkout

        user_id = await _seed_user(current_plan="growth")
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
                with patch("app.api.v1.payments._resolve_stripe_customer", new=AsyncMock(return_value="cus_fake")), \
                     patch("app.api.v1.payments.stripe_lib.checkout.Session.create",
                           return_value=MagicMock(url="https://checkout.stripe.com/x")) as create, \
                     patch("app.api.v1.payments.settings") as s:
                    s.STRIPE_SECRET_KEY = "sk_test_fake"
                    s.FRONTEND_URL = "https://iaradio.online"
                    await create_addon_checkout(body=AddonCheckoutBody(addon=addon), current_user=user, db=db)
            price = create.call_args.kwargs["line_items"][0]["price_data"]
            assert (price["currency"], price["unit_amount"]) == ("mxn", pesos * 100)
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_caso5_referral_credit_uses_the_payment_currency(self):
        from app.api.v1.webhooks_pkg.stripe import _reward_referral

        referred = MagicMock(referred_by_id=uuid.uuid4(), referral_rewarded=False, stripe_customer_id="cus_b")
        referrer = MagicMock(stripe_customer_id="cus_a")
        db = AsyncMock()
        db.get = AsyncMock(return_value=referrer)
        with patch("stripe.Customer.create_balance_transaction") as credit:
            await _reward_referral(db, referred, amount_total_cents=44900, currency="MXN")
        assert {c.kwargs["currency"] for c in credit.call_args_list} == {"mxn"}
        assert {c.kwargs["amount"] for c in credit.call_args_list} == {-44900}


class TestNoDoubleSubscription:
    """Un negocio que ya tiene una suscripción viva en Stripe (pagando, o con el
    último cobro fallido que Stripe sigue reintentando) no puede abrir otro
    pago: el sistema no cancela la anterior y quedaría pagando dos planes."""

    @staticmethod
    def _subs(*statuses):
        return MagicMock(data=[MagicMock(status=s) for s in statuses])

    async def _checkout(self, user_id, *, subs=None, founder=False, list_error=None):
        fake_session = MagicMock(url="https://checkout.stripe.com/fake")
        async with AsyncSessionLocal() as db:
            user = await db.get(User, user_id)
            with patch("app.api.v1.payments._resolve_stripe_customer", new=AsyncMock(return_value="cus_live")), \
                 patch("app.api.v1.payments.stripe_lib.Subscription.list", return_value=subs, side_effect=list_error) as mock_list, \
                 patch("app.api.v1.payments.stripe_lib.checkout.Session.create", return_value=fake_session) as mock_create, \
                 patch("app.api.v1.payments.settings") as mock_settings, \
                 patch("app.api.v1.payments.store_idempotency_response", new=AsyncMock()):
                mock_settings.STRIPE_SECRET_KEY = "sk_test_fake"
                mock_settings.FRONTEND_URL = "https://iaradio.online"
                try:
                    out = await create_checkout_session(
                        request=_fake_request(),
                        body=CheckoutSessionBody(plan="growth", founder=founder),
                        current_user=user, db=db, _=None, redis=None,
                    )
                    return out, None, mock_create, mock_list
                except HTTPException as e:
                    return None, e, mock_create, mock_list

    @pytest.mark.asyncio
    async def test_active_owner_choosing_another_plan_is_not_charged_twice(self):
        user_id = await _seed_user(current_plan="starter", stripe_customer_id="cus_live")
        try:
            out, err, mock_create, mock_list = await self._checkout(user_id, subs=self._subs("active"))
            assert out is None and err.status_code == 409
            assert "plan activo" in err.detail
            mock_create.assert_not_called()
            assert mock_list.call_args.kwargs["customer"] == "cus_live"
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_failed_payment_owner_cannot_open_second_subscription(self):
        user_id = await _seed_user(current_plan="starter", stripe_customer_id="cus_live")
        try:
            for status in ("past_due", "unpaid"):
                out, err, mock_create, _ = await self._checkout(user_id, subs=self._subs("canceled", status))
                assert out is None and err.status_code == 409
                assert "cobro no pasó" in err.detail
                mock_create.assert_not_called()
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_owner_whose_old_subscription_ended_can_pay_again(self):
        user_id = await _seed_user(current_plan="starter", stripe_customer_id="cus_live")
        try:
            out, err, mock_create, _ = await self._checkout(user_id, subs=self._subs("canceled", "incomplete_expired"))
            assert err is None and out == {"checkout_url": "https://checkout.stripe.com/fake"}
            mock_create.assert_called_once()
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_blocked_checkout_does_not_use_up_a_founder_slot(self):
        user_id = await _seed_user(current_plan="starter", stripe_customer_id="cus_live")
        original = await _set_founder_slots(total=5, used=0)
        try:
            _out, err, _, _ = await self._checkout(user_id, subs=self._subs("active"), founder=True)
            assert err.status_code == 409
            async with AsyncSessionLocal() as db:
                result = await db.execute(select(FounderProgram).limit(1))
                assert result.scalar_one().slots_used == 0
        finally:
            await _restore_founder_slots(original)
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_owner_without_stripe_account_skips_the_check(self):
        """Sin cliente en Stripe no puede haber suscripción: no se le pregunta a Stripe."""
        user_id = await _seed_user()
        try:
            out, err, _, mock_list = await self._checkout(user_id, subs=self._subs("active"))
            assert err is None and out is not None
            mock_list.assert_not_called()
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_unknown_stripe_customer_counts_as_no_subscription(self):
        """Cliente que Stripe ya no reconoce (llaves test→live): no tiene nada que cobrar."""
        import stripe
        user_id = await _seed_user(current_plan="starter", stripe_customer_id="cus_old")
        try:
            err_in = stripe.error.InvalidRequestError("No such customer: 'cus_old'", param="customer")
            out, err, mock_create, _ = await self._checkout(user_id, list_error=err_in)
            assert err is None and out is not None
            mock_create.assert_called_once()
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_stripe_down_does_not_open_a_payment(self):
        """Si no se puede saber si ya paga, no se abre otro pago (mejor 502 que cobro doble)."""
        import stripe
        user_id = await _seed_user(current_plan="starter", stripe_customer_id="cus_live")
        try:
            out, err, mock_create, _ = await self._checkout(user_id, list_error=stripe.error.APIConnectionError("down"))
            assert out is None and err.status_code == 502
            mock_create.assert_not_called()
        finally:
            await _cleanup([user_id])

    @pytest.mark.asyncio
    async def test_old_checkout_page_expires_in_30_minutes(self):
        import time
        user_id = await _seed_user()
        try:
            before = int(time.time())
            _out, err, mock_create, _ = await self._checkout(user_id)
            assert err is None
            expires = mock_create.call_args.kwargs["expires_at"]
            assert before + 30 * 60 <= expires <= int(time.time()) + 30 * 60
        finally:
            await _cleanup([user_id])


class TestFounderPriceNotFromUrl:
    """Bug viejo: `_founder_slot_claimed` era parámetro de la ruta y FastAPI lo leía
    de la URL: ?_founder_slot_claimed=true daba precio Fundador sin gastar lugar."""

    def test_founder_flag_is_not_a_route_parameter(self):
        import inspect

        from app.main import app
        assert "_founder_slot_claimed" not in inspect.signature(create_checkout_session).parameters
        op = app.openapi()["paths"]["/api/v1/checkout/create-session"]["post"]
        names = {p["name"] for p in op.get("parameters", [])}
        assert not any("founder" in n for n in names)

    @pytest.mark.asyncio
    async def test_founder_price_from_url_needs_a_free_slot(self):
        """Con los lugares agotados, pedir precio Fundador por la ruta real da 409."""
        from httpx import ASGITransport, AsyncClient

        from app.api.deps import get_current_user
        from app.main import app
        user_id = await _seed_user()
        original = await _set_founder_slots(total=1, used=1)
        try:
            async with AsyncSessionLocal() as db:
                user = await db.get(User, user_id)
            app.dependency_overrides[get_current_user] = lambda: user
            with patch("app.api.v1.payments.settings") as mock_settings, \
                 patch("app.api.v1.payments.stripe_lib.checkout.Session.create") as mock_create:
                mock_settings.STRIPE_SECRET_KEY = "sk_test_fake"
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
                    resp = await c.post(
                        "/api/v1/checkout/create-session?_founder_slot_claimed=true",
                        json={"plan": "starter", "founder": True},
                    )
            assert resp.status_code == 409
            mock_create.assert_not_called()
        finally:
            app.dependency_overrides.pop(get_current_user, None)
            await _restore_founder_slots(original)
            await _cleanup([user_id])
