"""Catalog Q&A — channel-agnostic, shared between WhatsApp and the widget.

Purely additive: only answers "what do you sell" style questions with the
real Product catalog. Never touches Order/the pedido free-text flow, and
never creates any row — this is a read-only reply, same spirit as
availability_service.py's read-only slot lookup.
"""
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.product import Product
from app.models.user import User
from app.services.claude_service import detect_catalog_intent

NO_CATALOG_REPLY = "Por ahora no tenemos un catálogo publicado, pero puedes preguntarme directamente lo que buscas 😊"

_STOPWORDS: frozenset[str] = frozenset(["de", "la", "el", "los", "las", "un", "una", "y", "con"])
_QUANTITY_RE = re.compile(r"\d+")


async def get_active_products(db: AsyncSession, advertiser_id) -> list[Product]:
    result = await db.execute(
        select(Product)
        .where(Product.advertiser_id == advertiser_id, Product.active.is_(True))
        .order_by(Product.category, Product.name)
    )
    return list(result.scalars().all())


def _format_price(price) -> str:
    # $120, no $120.00 (criterio del dueño); los centavos reales se quedan.
    return f"${price:,.2f}".removesuffix(".00") if price is not None else "Cotizar"


def format_catalog_text(products: list[Product], advertiser_id) -> str:
    """Each line links to that product's individual shareable page (with
    photo) — keyed by advertiser_id (not slug), so the link works whether
    or not this advertiser ever published a landing page (see
    public_site.py's product_router docstring). Built 2026-08-13: before
    this, the WhatsApp catalog reply was text-only and never showed photos
    even when the advertiser had uploaded one for every product."""
    lines = ["📋 *Nuestro catálogo:*\n"]
    current_category: str | None = "__unset__"
    for p in products:
        category = p.category or None
        if category != current_category:
            if category:
                lines.append(f"\n*{category}*")
            current_category = category
        link = f"{settings.BASE_URL}/p/{advertiser_id}/{p.id}"
        lines.append(f"• {p.name} — {_format_price(p.price)}\n  {link}")
    return "\n".join(lines)


CATALOG_HIGHLIGHTS = 3
# Chat web: hasta aquí cabe todo (cada producto sale como tarjeta); con más, solo
# estos y el botón "Ver catálogo completo" (catalog_page_url).
CATALOG_WEB_CARDS = 5


def format_catalog_web(products: list[Product], advertiser_id) -> str:
    """Chat web con muchos productos: antes salían TODOS en texto (100 líneas
    con su link largo) y solo 5 tarjetas. Ahora unos cuantos, primero los que
    tienen foto (la tarjeta se ve mejor); el chat convierte cada link en
    tarjeta y no muestra el link."""
    if len(products) <= CATALOG_WEB_CARDS:
        return format_catalog_text(products, advertiser_id)
    shown = sorted(products, key=lambda p: not p.photo_url)[:CATALOG_WEB_CARDS]
    lines = [f"📋 Tenemos *{len(products)} productos*. Aquí van algunos:\n"]
    for p in shown:
        lines.append(f"• {p.name} — {_format_price(p.price)}\n  {settings.BASE_URL}/p/{advertiser_id}/{p.id}")
    return "\n".join(lines)


def catalog_page_url(advertiser: User, product_count: int) -> str | None:
    """A dónde lleva "Ver catálogo completo" en el chat web: solo si no
    cupieron todos y el negocio tiene página publicada."""
    if product_count <= CATALOG_WEB_CARDS or not advertiser.slug:
        return None
    return f"/sitio/{advertiser.slug}#catalogo"


def format_catalog_whatsapp(products: list[Product], advertiser: User) -> str:
    """Por WhatsApp: UN link al catálogo en la web (la vista previa sale con la
    portada del negocio) y 2–3 productos de muestra. Antes eran N links y
    WhatsApp solo previsualiza el primero: se veía desordenado y casi nadie
    tocaba los demás. Cada mensaje cuesta igual con o sin link; la plática
    sigue gratis en la web. Sin página publicada (sin slug), la lista de siempre."""
    if not advertiser.slug:
        return format_catalog_text(products, advertiser.id)
    link = f"{settings.BASE_URL}/sitio/{advertiser.slug}#catalogo"
    sample = "\n".join(f"• {p.name} — {_format_price(p.price)}" for p in products[:CATALOG_HIGHLIGHTS])
    more = len(products) - CATALOG_HIGHLIGHTS
    extra = f"\n…y {more} más" if more > 0 else ""
    return (
        f"📋 *Nuestro catálogo*, con fotos y precios:\n{link}\n\n"
        f"Algunos:\n{sample}{extra}\n\n"
        "¿Te interesa alguno? Pregúntame y te paso los detalles 😊"
    )


async def handle_catalog_query(
    db: AsyncSession, advertiser: User, message: str, *, channel: str = "web",
) -> str | None:
    """Returns the catalog reply if *message* asks for it, or None (caller
    keeps going with its normal flow: pedidos, citas, RAG, etc.).

    channel="web": un link por producto (el chat los convierte en tarjetas con
    foto), máximo CATALOG_WEB_CARDS. channel="whatsapp": un solo link al
    catálogo en la web."""
    if not detect_catalog_intent(message):
        return None
    products = await get_active_products(db, advertiser.id)
    if not products:
        return NO_CATALOG_REPLY
    if channel == "whatsapp":
        return format_catalog_whatsapp(products, advertiser)
    return format_catalog_web(products, advertiser.id)


def _significant_words(name: str) -> list[str]:
    return [w for w in name.lower().split() if w not in _STOPWORDS]


def _extract_quantity(text_lower: str, word: str) -> int:
    """Best-effort: grabs the first number near *word* in *text_lower*,
    defaults to 1. No attempt to parse spelled-out numbers ("una", "dos")."""
    idx = text_lower.find(word)
    if idx == -1:
        return 1
    window = text_lower[max(0, idx - 15):idx]
    match = _QUANTITY_RE.search(window)
    return int(match.group()) if match else 1


def match_products_in_text(products: list[Product], text: str) -> list[tuple[Product, int]]:
    """Best-effort, $0-cost match of free-text order items (e.g. "2 pizzas de
    pepperoni") against the advertiser's active catalog — same
    keyword-substring style as detect_order_intent/detect_catalog_intent, no
    LLM call.

    Deliberately substring-based (not whole-word) so a product word like
    "pizza" matches inside the customer's "pizzas" without real
    lemmatization. Known limitation: single-word product names can match
    loosely (e.g. a product named "Coca" matches any message containing that
    substring). This only feeds the "most sold" counter — it never changes
    what the advertiser sees/fulfills, which always reads Order.items_raw
    directly, so a bad match here can never break an actual order.
    """
    text_lower = text.lower()
    matches: list[tuple[Product, int]] = []
    for product in products:
        words = _significant_words(product.name)
        if not words:
            continue
        if all(word in text_lower for word in words):
            matches.append((product, _extract_quantity(text_lower, words[0])))
    return matches
