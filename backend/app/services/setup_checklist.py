"""Las 5 cosas que necesita un negocio para que su bot venda sin inventar
(docs/specs/2026-11-30-copiloto-deja-listo.md). El Copiloto se abre solo en el
panel mientras falte alguna y guía al dueño con botones; al completarlas le
da su link y su QR (`share_links`).
"""
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.product import Product
from app.models.user import User

# Orden en que el Copiloto las pide: primero lo que el cliente pregunta más.
STEPS = (
    ("product", "🛍️ Agregar un producto"),
    ("hours", "🕒 Mi horario"),
    ("location", "📍 Mi ubicación"),
    ("payments", "💳 Formas de pago"),
    ("delivery", "🏠 ¿Entregas a domicilio?"),
)


async def checklist(db: AsyncSession, user: User) -> dict:
    from app.services.owner_signup import instructions_info
    from app.services.voice_setup import _clean_hours

    priced = (await db.execute(
        select(func.count(Product.id)).where(
            Product.advertiser_id == user.id, Product.active.is_(True), Product.price.is_not(None)
        )
    )).scalar_one()
    info, _ = instructions_info(user)
    done = {
        "product": priced > 0,
        "hours": bool(user.business_hours and _clean_hours(user.business_hours)),
        "location": bool((info.get("address") or "").strip()),
        "payments": bool(info.get("payment_methods") or user.payment_link or user.payment_transfer),
        "delivery": user.delivers_home is not None,
    }
    steps = [{"key": key, "label": label, "done": done[key]} for key, label in STEPS]
    return {
        "steps": steps,
        "done": sum(s["done"] for s in steps),
        "total": len(steps),
        "ready": all(s["done"] for s in steps),
    }


def share_links(user: User) -> dict:
    """Link de la página y del QR de mostrador, siempre de los datos del negocio
    (nunca del texto de la IA). Sin slug no hay página: el Copiloto ofrece armarla."""
    if not user.slug:
        return {"has_page": False}
    base = (settings.FRONTEND_URL or "").rstrip("/")
    return {
        "has_page": True,
        "business_name": user.business_name,
        "page_url": f"{base}/sitio/{user.slug}",
        "join_url": f"{base}/q/{user.slug}",
    }
