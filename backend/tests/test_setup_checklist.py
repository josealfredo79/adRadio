"""El Copiloto deja listo el negocio (docs/specs/2026-11-30-copiloto-deja-listo.md):
las 5 cosas para que el bot venda, y el link/QR que sale de los datos del
negocio (nunca del texto de la IA). BD real."""
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from app.config import settings
from app.database import AsyncSessionLocal, engine
from app.models.product import Product
from app.models.user import User
from app.services import copilot_business_tools as biz
from app.services.copilot_service import _tools_for
from app.services.setup_checklist import checklist, share_links

WEEK = {d: ["09:00", "19:00"] for d in ("mon", "tue", "wed", "thu", "fri", "sat")} | {"sun": None}
FULL_INSTRUCTIONS = "Ubicación: Av. Independencia 12, Tlaxiaco\n\nFormas de pago: efectivo, transferencia"


async def _seed(products: list[Decimal | None] = (), **overrides) -> uuid.UUID:
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        user = User(email=f"{uuid.uuid4()}@test.com", password_hash="x", business_name="Tacos El Primo", **overrides)
        db.add(user)
        await db.flush()
        for i, price in enumerate(products):
            db.add(Product(advertiser_id=user.id, name=f"Producto {i}", price=price))
        await db.commit()
        return user.id


async def _check(user_id) -> dict:
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one()
        return await checklist(db, user)


async def _cleanup(user_id):
    await engine.dispose()
    async with AsyncSessionLocal() as db:
        await db.execute(delete(Product).where(Product.advertiser_id == user_id))
        await db.execute(delete(User).where(User.id == user_id))
        await db.commit()


@pytest.mark.asyncio
async def test_caso1_new_business_misses_the_five_in_order():
    uid = await _seed()
    try:
        out = await _check(uid)
        assert [s["key"] for s in out["steps"]] == ["product", "hours", "location", "payments", "delivery"]
        assert (out["done"], out["total"], out["ready"]) == (0, 5, False)
        assert out["steps"][0]["label"] == "🛍️ Agregar un producto"
    finally:
        await _cleanup(uid)


@pytest.mark.asyncio
async def test_caso3_complete_business_is_ready():
    uid = await _seed([Decimal(120)], business_hours=WEEK, city="Tlaxiaco",
                      bot_instructions=FULL_INSTRUCTIONS, delivers_home=False)
    try:
        out = await _check(uid)
        assert (out["done"], out["ready"]) == (5, True)
    finally:
        await _cleanup(uid)


@pytest.mark.asyncio
async def test_caso1_half_done_counts_right():
    # Producto sin precio no cuenta; solo la ciudad no es una ubicación;
    # el link de pago o la cuenta para transferir sí son formas de pago.
    uid = await _seed([None], business_hours=WEEK, city="Tlaxiaco",
                      bot_instructions="Ubicación: Tlaxiaco", payment_transfer="CLABE 0123")
    try:
        out = await _check(uid)
        done = {s["key"]: s["done"] for s in out["steps"]}
        assert done == {"product": False, "hours": True, "location": False, "payments": True, "delivery": False}
        assert out["done"] == 2
    finally:
        await _cleanup(uid)


def test_caso10_share_links_come_from_the_business(monkeypatch):
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://www.iaradio.online/")
    user = User(business_name="Tacos El Primo", slug="tacos-primo")
    assert share_links(user) == {
        "has_page": True,
        "business_name": "Tacos El Primo",
        "page_url": "https://www.iaradio.online/sitio/tacos-primo",
        "join_url": "https://www.iaradio.online/q/tacos-primo",
    }


def test_caso11_without_page_there_is_no_link():
    assert share_links(User(business_name="Sin página", slug=None)) == {"has_page": False}


@pytest.mark.asyncio
async def test_caso12_the_tool_returns_the_card_data_not_ai_text(monkeypatch):
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://www.iaradio.online")
    user = User(business_name="Tacos El Primo", slug="tacos-primo")
    assert "get_share_links" in biz.READ_TOOLS
    data = await biz.run_read_tool(None, user, "get_share_links", {})
    assert data["page_url"] == "https://www.iaradio.online/sitio/tacos-primo"
    assert biz.summarize("get_share_links", data) == "Tu link y tu QR para clientes."


def test_caso10_card_only_in_the_panel():
    # Por WhatsApp no hay tarjeta: ahí el link lo da open_page_builder.
    assert "get_share_links" in {t["name"] for t in _tools_for("panel")}
    assert "get_share_links" not in {t["name"] for t in _tools_for("whatsapp")}


@pytest.mark.asyncio
async def test_caso1_route_gives_checklist_and_share_card(monkeypatch):
    from app.api.v1.copilot import setup_checklist

    monkeypatch.setattr(settings, "FRONTEND_URL", "https://www.iaradio.online")
    uid = await _seed([Decimal(50)], slug=f"t-{uuid.uuid4().hex[:8]}")
    try:
        async with AsyncSessionLocal() as db:
            user = (await db.execute(select(User).where(User.id == uid))).scalar_one()
            out = await setup_checklist(db=db, current_user=user)
        assert out["done"] == 1 and out["share"]["has_page"] is True
        assert out["share"]["join_url"].endswith(f"/q/{user.slug}")
    finally:
        await _cleanup(uid)
