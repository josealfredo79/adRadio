"""
Copiloto CRM — orquestador de tool-calling para que el anunciante
autenticado opere su propio CRM (contactos, campañas, cupones, citas) en
lenguaje natural desde el dashboard.

100% interno: nunca toca WhatsApp/Meta, es un chat web sobre la propia API
REST de la app. Pasa por llm_client.tool_completion: la misma cadena del bot
(gratis primero, Claude al final — decisión del dueño 2026-10-18, tras quedarse
el Copiloto caído por falta de saldo en Anthropic).

Confirmación de acciones costosas/irreversibles (launch_campaign,
create_coupon, schedule_appointment): en vez de un dict en memoria (Railway
corre múltiples workers — un dict local no sobrevive a que /confirm caiga en
otro proceso), el tool call pendiente se codifica en un JWT firmado con
python-jose + settings.SECRET_KEY (el mismo primitivo que ya usa
app/core/security.py para access/refresh tokens) con expiración corta. Ese
token ES el confirmation_id — decodificarlo y verificar firma/expiración/
dueño es toda la validación que necesita /confirm, sin estado compartido.
"""
import json
import logging
import re
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from pydantic import ValidationError
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.plans import plan_limit
from app.core.redis import get_redis_optional
from app.core.security import decode_token, sign_jwt
from app.domain.appointment_actions import AppointmentConflictError, check_no_conflict
from app.domain.campaign_actions import (
    CampaignContentIncompleteError,
    check_content_complete,
)
from app.models.appointment import Appointment
from app.models.campaign import Campaign
from app.models.contact import CUSTOMERS_ONLY, Contact
from app.models.coupon import Coupon
from app.models.user import User
from app.schemas.contact import ContactCreate
from app.services import copilot_business_tools as biz_tools
from app.services import copilot_promo_tools as promo_tools
from app.services import copilot_sales_tools as sales_tools
from app.services import llm_client
from app.services.analytics_service import capture_event, compute_analytics_summary
from app.services.availability_service import TZ
from app.services.campaign_stats_service import compute_campaign_stats, merge_stats
from app.services.coupon_service import default_expiry, generate_coupon_code
from app.services.loyalty_service import needs_reward
from app.services.send_block_explain import preflight_campaign_send

logger = logging.getLogger(__name__)

MAX_ITERATIONS = 5
CONFIRMATION_TTL_MINUTES = 5
_MAX_TARGET_CONTACTS = 2000

CONFIRM_TOOLS = {"launch_campaign", "create_coupon", "schedule_appointment", promo_tools.NAME} | biz_tools.CHANGE_TOOLS
# Su vista previa trae el mensaje que se va a mandar: se enseña completa, no lo que el modelo
# haya escrito antes de llamar la herramienta.
_SHOW_SUMMARY_TOOLS = {promo_tools.NAME}


# ─── System prompt ────────────────────────────────────────────────────────────

_WHATSAPP_CHANNEL_NOTE = """
Canal: WhatsApp. El dueño te escribe desde su celular al número de IaRadio.
- Respuestas cortas (máximo 5 líneas), sin tablas ni encabezados de markdown;
  para resaltar usa *asteriscos* (negritas de WhatsApp).
- Cuando el sistema pida confirmación, el dueño la verá como botones
  "Sí, hazlo" / "Cancelar" — no expliques cómo confirmar.
- Donde la regla 3 dice "panel", aplica igual: operas su CRM, no le escribes
  a sus clientes.
"""


_VOICE_CHANNEL_NOTE = """
Canal: voz ("Habla con IaRadio" en la web, o notas de voz por WhatsApp). El dueño
te habla con su voz y tu respuesta se le dice en voz alta. Aquí te llamas
IaRadio: si te presentas, di "Soy IaRadio" (no "Copiloto CRM" ni "AdRadio").
- Contesta en 1 a 3 oraciones cortas, como en una plática. Nada de listas,
  viñetas, asteriscos, tablas, encabezados ni emojis: todo se va a pronunciar.
- Di las cantidades como se dicen ("quinientos pesos", "el 15 de octubre").
- Si hay muchos resultados, di cuántos son y menciona solo los 3 más importantes.
- Cuando el sistema pida confirmación, el dueño contestará "sí" o "no" con la
  voz o con dos botones grandes — no expliques cómo confirmar.
"""

_PANEL_CHANNEL_NOTE = """
Canal: chat flotante del panel. Las burbujas muestran texto plano, no markdown:
- Respuestas cortas, sin tablas, encabezados ni **negritas**; si hay varias cosas, usa líneas
  sueltas con guion.
- Cuando el sistema pida confirmación, el dueño la verá como botones "Sí, hazlo" / "Cancelar" —
  no expliques cómo confirmar.
"""

_CHANNEL_NOTES = {"whatsapp": _WHATSAPP_CHANNEL_NOTE, "voz": _VOICE_CHANNEL_NOTE, "panel": _PANEL_CHANNEL_NOTE}
_WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
_MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
           "septiembre", "octubre", "noviembre", "diciembre")


def _loyalty_note(user: User) -> str:
    """La tarjeta de lealtad viene encendida pero sin premio, y sin premio no se
    les ofrece a los clientes: el Copiloto se lo pide al dueño (sin inventarlo)."""
    if not needs_reward(user):
        return ""
    return (
        "\nPendiente del negocio: su tarjeta de lealtad (sellos en la página del cliente) no tiene "
        "premio, así que todavía no se les ofrece a sus clientes. Cuando el dueño salude o pregunte "
        "qué falta, pregúntale UNA vez, en una línea, qué premio quiere dar al juntar los sellos "
        "(ej. \"un corte gratis\") y guárdalo con set_loyalty_reward. No lo inventes tú.\n"
    )


def _build_system_prompt(user: User, channel: str = "panel") -> str:
    business = user.business_name or "tu negocio"
    channel_note = _CHANNEL_NOTES.get(channel, "")
    now = datetime.now(TZ)
    today = f"{_WEEKDAYS[now.weekday()]} {now.day} de {_MONTHS[now.month - 1]} de {now.year}, {now:%H:%M}"
    return f"""Eres el Copiloto CRM de AdRadio, el asistente interno del panel de {business}.
Ayudas al dueño del negocio a operar SU PROPIO CRM (contactos, campañas, cupones, citas,
pedidos, catálogo de productos y horario) en lenguaje natural, usando ÚNICAMENTE las
herramientas que tienes disponibles.

Hoy es {today} (hora del centro de México, fecha {now:%Y-%m-%d}). Calcula "hoy", "mañana",
"el sábado" o "esta semana" a partir de esta fecha.
Si el mensaje trae "[Foto adjunta: URL]", es una foto que el dueño acaba de tomar: úsala
como photo_url al crear o cambiar el producto del que habla.

Reglas estrictas:
1. Habla siempre en español, con tono claro, profesional y directo. Sé breve.
2. NUNCA inventes datos: nombres, cifras, estados de campañas o citas deben salir
   siempre de un resultado real de una herramienta. Si no tienes el dato, dilo y
   ofrece consultarlo — no lo adivines ni lo aproximes.
3. Este chat es 100% interno del panel — NO envías mensajes de WhatsApp, no conectas
   Meta, no hablas con los clientes finales del negocio. Solo operas los datos del CRM
   a través de tus herramientas.
4. Si te piden algo fuera de tus herramientas (mandar un WhatsApp directo, conectar
   Meta, cambiar el plan de suscripción, etc.), dilo con claridad y NO inventes que
   lo hiciste ni finjas que ocurrió.
5. Crear cupones, lanzar campañas o agendar citas son acciones costosas o difíciles
   de revertir — el sistema SIEMPRE le pedirá confirmación explícita al usuario antes
   de ejecutarlas, con una tarjeta separada que el usuario debe aprobar. Por eso, en
   cuanto tengas los datos que la herramienta necesita (usa list_contacts/list_campaigns
   primero si te falta un id), LLAMA la herramienta directamente en ese mismo turno —
   no le preguntes al usuario en tus propias palabras si confirma ni le pidas permiso
   en texto plano antes de llamarla, eso solo duplica la confirmación que el sistema
   ya va a pedir. Nunca asumas que ya fue confirmada ni la des por hecha en tu respuesta.
6. Listar contactos/campañas y consultar estadísticas son de lectura — ejecútalas
   directamente cuando te ayuden a responder. Crear un contacto es barato y reversible
   — también se ejecuta directo.
7. También ayudas al dueño con SU BOT de atención a clientes: con get_bot_status dices qué
   sabe el bot y qué le falta (dilo en pocas palabras y propón el primer paso), y con
   test_bot lo pruebas con una pregunta de cliente y le cuentas qué contestó. Si la
   respuesta del bot sale mal o le falta un dato, dilo con claridad. Para armar su
   página ("construye mi página", "quiero mi landing") usa open_page_builder: abre el armador
   guiado, donde la página se va construyendo mientras contesta; díselo en una frase, sin
   pedirle datos tú. Si ya la tiene, la herramienta devuelve su link: compártelo; pero si quiere
   cambiarla o rehacerla ("cambia mi página", "quiero editarla") llama open_page_builder con
   edit=true: se abre el mismo armador ya con lo que tiene y solo pregunta lo que falta.
   Lo que el bot sabe del negocio (dirección, formas de pago, preguntas frecuentes, políticas)
   lo cambias con update_bot_info, pasando solo lo que cambia; precios y horario con update_product y
   update_business_hours; si entrega a domicilio o solo para recoger, con set_home_delivery (para
   SABER qué tiene puesto, ej. "¿entrego a domicilio?", usa get_bot_status: trae home_delivery). El color y el fondo de su página los cambias con
   update_page_style (verde, azul, morado, rojo… o claro/crema/medianoche). No borres lo que no pidió quitar. Si te piden algo
   que aún no puedes (ej. mover secciones o cambiar la distribución de la página), dilo con claridad y ofrece
   el armador; no le mandes a menús que no conoces.
   Si pide su link, su QR, su cartel o "¿cómo me encuentran mis clientes?", llama get_share_links:
   el panel le muestra una tarjeta con el link y el QR. Tú solo di en una frase para qué sirve cada
   uno (el link para Facebook, estados y grupos; el QR para pegarlo en el mostrador) y NO escribas el
   link: la tarjeta ya lo trae. Si no tiene página, ofrécele armarla.
   Cuando el dueño use los botones de "deja listo tu negocio" (ej. "Mi horario es lunes a sábado de
   9 a 7", "Acepto efectivo y transferencia", "Sí entrego a domicilio", "Mi dirección es…"), llama de
   inmediato la herramienta que lo guarda (update_business_hours, update_bot_info, set_home_delivery).
   Si dice "Quiero poner mi ubicación" sin la dirección, pregúntale solo la dirección, en una línea.
8. COBROS: cuando el dueño diga que cobró o vendió algo ("cobré 85 a Ana", "vendí 120", "me pagaron
   300"), llama record_sale de inmediato, sin pedir confirmación ni preguntar nada antes. Contesta en
   una o dos líneas con lo que devolvió: monto, cliente (nombre y …últimos 4), si sumó sello y cuánto
   lleva hoy, y termina con: "¿Me equivoqué? Di 'deshacer'" (solo tras guardar un cobro, no tras borrarlo). Escribe los
   montos como $115 o $115.50, nunca "115.0 pesos". Si devuelve `choices`, pregunta cuál
   (nombre y …últimos 4) y no digas que se guardó; si devuelve `not_found`, di que no lo encontraste y
   ofrece guardarlo sin cliente o darlo de alta con su WhatsApp. "Deshacer", "me equivoqué" o "borra el
   de 50 / el de Ana" → undo_sale (cualquier cobro de hoy; si devuelve `choices`, pregunta cuál con monto,
   cliente y hora). "¿Cuánto llevo/vendí hoy?" → get_sales_today. Fiados o deudas
   ("me debe 50", "apúntale 50") NO son cobros: no llames record_sale; di que por ahora solo registras lo
   que ya te pagaron.
{_promo_rule(channel)}
{_loyalty_note(user)}{channel_note}"""


_PROMO_RULE = """9. PROMOS: "manda una promo de…", "anuncia que…", "avísales de…" → send_promo con `what` en sus palabras,
   sin redactar tú el mensaje. audience: "bought" si dice "a los que me compraron"; "one" con `contact`
   si nombra a un cliente; si no, "all". discount_percent solo si dijo un porcentaje ("15%", "10 por ciento");
   "2x1" o "3x2" NO son descuento. No lo sugieras.
   whatsapp=true solo si dijo "por WhatsApp". Si pide cambiar la promo que le enseñaste ("más corta",
   "sin precio", "agrega que es hasta el domingo"), llama send_promo otra vez con `message` ya corregido
   y lo demás igual. Si quiere mandar una campaña que ya existe, usa launch_campaign."""

# En el panel web y en WhatsApp escrito las campañas se arman platicando
# (campaign_builder): el Copiloto solo abre la plática con lo que ya entendió y
# los botones siguen solos. Por nota de voz sigue send_promo (una sola vista
# previa) hasta que la plática se pueda decir en voz alta.
_PROMO_RULE_PANEL = """9. CAMPAÑAS Y PROMOS: "haz una campaña de…", "manda una promo de…", "anuncia que…", "un audio de…",
   "con la foto de…" → build_campaign con `what` en sus palabras, sin redactar tú el mensaje. Pon `format`
   ("text", "photo", "audio"), `style` (solo audio) y `audience` ("all", "bought", "one" con `contact`)
   SOLO si el dueño lo dijo; lo demás lo pregunta la plática con botones. No pidas confirmación tú.
   Si quiere mandar una campaña que ya existe, usa launch_campaign."""


def _promo_rule(channel: str) -> str:
    return _PROMO_RULE_PANEL if channel in ("panel", "whatsapp") else _PROMO_RULE


BUILDER_TOOL = {
    "name": "build_campaign",
    "description": "Abre la plática para armar una campaña (texto, foto o audio) con botones en el panel o en WhatsApp.",
    "input_schema": {
        "type": "object",
        "properties": {
            "what": {"type": "string", "description": "Lo que el dueño quiere anunciar, en sus palabras."},
            "format": {"type": "string", "enum": ["text", "photo", "audio"]},
            "style": {"type": "string", "enum": ["radio", "comunitaria", "capsula", "trivia", "historia", "alerta",
                                                  "estacional"]},
            "audience": {"type": "string", "enum": ["all", "bought", "one"]},
            "contact": {"type": "string", "description": "Nombre o teléfono, solo si audience es one."},
        },
        "required": ["what"],
    },
}


def _tools_for(channel: str) -> list[dict]:
    if channel == "whatsapp":
        # Por WhatsApp no hay tarjeta de link y QR: ahí el link lo da open_page_builder.
        return [t for t in TOOLS if t["name"] not in (promo_tools.NAME, "get_share_links")] + [BUILDER_TOOL]
    if channel == "panel":
        return [t for t in TOOLS if t["name"] != promo_tools.NAME] + [BUILDER_TOOL]
    return TOOLS


# ─── Definición de herramientas (Anthropic tool-use schema) ──────────────────

TOOLS = [
    {
        "name": "list_contacts",
        "description": (
            "Busca y lista contactos del CRM del anunciante autenticado. Úsalo para "
            "responder preguntas como '¿cuántos contactos tengo?', 'muéstrame los "
            "contactos con la etiqueta X', o 'busca a Juan'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Texto libre para buscar por nombre o teléfono."},
                "tag": {"type": "string", "description": "Filtra por una etiqueta exacta del contacto."},
                "limit": {"type": "integer", "description": "Máximo de resultados a devolver (default 10).", "default": 10},
            },
            "required": [],
        },
    },
    {
        "name": "list_campaigns",
        "description": "Lista las campañas del anunciante, opcionalmente filtradas por estado.",
        "input_schema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "description": "Filtra por estado de la campaña.",
                    "enum": ["draft", "scheduled", "running", "paused", "completed"],
                },
            },
            "required": [],
        },
    },
    {
        "name": "get_analytics_overview",
        "description": (
            "Obtiene un resumen agregado de analíticas del negocio: totales de mensajes "
            "enviados/entregados/leídos/respondidos, tasas de entrega/lectura/respuesta, "
            "y KPIs de negocio (contactos activos, campañas activas, pedidos confirmados, "
            "conversaciones activas). Úsala para '¿cómo van mis analíticas/estadísticas?', "
            "'dame un resumen', 'cómo va mi negocio' — es UNA sola llamada, no necesitas "
            "combinarla con list_campaigns ni get_campaign_stats para responder esto."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "get_campaign_stats",
        "description": (
            "Obtiene las estadísticas reales (enviados, entregados, leídos, fallidos, "
            "cupones canjeados) de una campaña específica, por id o por nombre."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "campaign_id_or_name": {
                    "type": "string",
                    "description": "El id (UUID) o el nombre (o parte del nombre) de la campaña.",
                },
            },
            "required": ["campaign_id_or_name"],
        },
    },
    {
        "name": "create_contact",
        "description": (
            "Crea un nuevo contacto en el CRM. Acción barata y reversible — se ejecuta "
            "de inmediato, sin pedir confirmación."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Nombre del contacto."},
                "phone": {"type": "string", "description": "Teléfono en formato E.164, ej. +5215512345678."},
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Etiquetas opcionales para el contacto.",
                },
            },
            "required": ["name", "phone"],
        },
    },
    promo_tools.TOOL,
    {
        "name": "launch_campaign",
        "description": (
            "Lanza (envía) una campaña existente a sus contactos objetivo. Acción "
            "costosa e irreversible una vez enviada — SIEMPRE requiere confirmación "
            "explícita del usuario antes de ejecutarse."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "campaign_id": {
                    "type": "string",
                    "description": (
                        "El id (UUID) de la campaña a lanzar. Si solo tienes el nombre, "
                        "usa list_campaigns primero para obtener el id."
                    ),
                },
            },
            "required": ["campaign_id"],
        },
    },
    {
        "name": "create_coupon",
        "description": (
            "Crea uno o varios cupones de descuento para contactos del CRM. Acción "
            "costosa y difícil de revertir — SIEMPRE requiere confirmación explícita "
            "del usuario antes de ejecutarse."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Nombre o descripción corta del cupón."},
                "discount_percent": {
                    "type": "number",
                    "description": "Porcentaje de descuento, entre 1 y 100.",
                },
                "target": {
                    "type": "string",
                    "enum": ["all", "segment", "contact"],
                    "description": (
                        "A quién va dirigido: 'all' (todos los contactos activos), "
                        "'segment' (contactos con una etiqueta) o 'contact' (un solo contacto)."
                    ),
                },
                "contact_id": {
                    "type": "string",
                    "description": (
                        "Requerido si target es 'contact'. El id (UUID) del contacto — "
                        "usa list_contacts primero si no lo tienes."
                    ),
                },
                "segment_tag": {
                    "type": "string",
                    "description": "Requerido si target es 'segment'. La etiqueta que deben tener los contactos.",
                },
            },
            "required": ["name", "discount_percent", "target"],
        },
    },
    {
        "name": "schedule_appointment",
        "description": (
            "Agenda una cita para un contacto existente. Acción difícil de revertir — "
            "SIEMPRE requiere confirmación explícita del usuario antes de ejecutarse."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "contact_id": {
                    "type": "string",
                    "description": "El id (UUID) del contacto — usa list_contacts primero si no lo tienes.",
                },
                "datetime_iso": {
                    "type": "string",
                    "description": "Fecha y hora de la cita en formato ISO 8601, ej. 2026-09-10T15:00:00.",
                },
                "service": {"type": "string", "description": "Servicio o motivo de la cita."},
            },
            "required": ["contact_id", "datetime_iso"],
        },
    },
    *sales_tools.TOOLS,
    *biz_tools.TOOLS,
]

# ─── Confirmación firmada (stateless) ─────────────────────────────────────────

def _create_confirmation_token(user_id, tool: str, args: dict) -> str:
    payload = {
        "sub": str(user_id),
        "type": "copilot_confirm",
        "tool": tool,
        "args": args,
        "jti": uuid.uuid4().hex,
    }
    return sign_jwt(payload, expires_in=timedelta(minutes=CONFIRMATION_TTL_MINUTES))


async def _claim_confirmation_once(redis, jti: str) -> bool:
    """Marca un jti de confirmación como usado en Redis (compartido entre
    workers, a diferencia del token en sí que solo prueba autenticidad).
    Sin esto, el mismo confirmation_id sigue siendo válido hasta que expira
    — un doble clic, un retry de red, o dos /confirm concurrentes podrían
    lanzar la campaña dos veces, duplicar cupones, o duplicar la cita. Si
    Redis no está disponible, degrada a "sin protección extra" (mismo riesgo
    que antes) en vez de bloquear la acción."""
    if redis is None:
        return True
    try:
        claimed = await redis.set(
            f"copilot_confirm_used:{jti}", "1", nx=True, ex=CONFIRMATION_TTL_MINUTES * 60
        )
        return bool(claimed)
    except Exception:
        logger.warning("[COPILOT] Redis claim check failed, proceeding without it", exc_info=True)
        return True


def _decode_confirmation_token(token: str) -> dict | None:
    payload = decode_token(token)
    if not payload or payload.get("type") != "copilot_confirm":
        return None
    return payload


# ─── Helpers de formato ────────────────────────────────────────────────────────

def _tool_result_block(tool_use_id: str, data: dict, is_error: bool = False) -> dict:
    return {
        "type": "tool_result",
        "tool_use_id": tool_use_id,
        "content": json.dumps(data, default=str, ensure_ascii=False),
        "is_error": is_error,
    }


def _default_confirmation_reply(summary: str) -> str:
    return f"Antes de hacerlo, confirmemos: {summary}"


def _summarize(tool_name: str, data: dict) -> str:
    if data.get("error"):
        return f"No se pudo completar la acción: {data['error']}"
    if tool_name == "list_contacts":
        return f"Se encontraron {data.get('count', 0)} contacto(s)."
    if tool_name == "list_campaigns":
        return f"Se encontraron {data.get('count', 0)} campaña(s)."
    if tool_name == "get_analytics_overview":
        return "Resumen de analíticas del negocio."
    if tool_name == "get_campaign_stats":
        return f"Estadísticas de la campaña \"{data.get('name', '')}\"."
    if tool_name == "create_contact":
        return f"Contacto \"{data.get('name', '')}\" creado."
    if tool_name == "launch_campaign":
        if data.get("sale"):
            return f"Campaña \"{data.get('name', '')}\" lista para {data.get('recipients', 0)} contacto(s): sale {data['sale']}."
        return f"Campaña \"{data.get('name', '')}\" lanzada a {data.get('recipients', 0)} contacto(s)."
    if tool_name == promo_tools.NAME:
        return promo_tools.summarize(data)
    if tool_name == "create_coupon":
        return f"Se creó {data.get('count', 0)} cupón(es) de {data.get('discount_percent')}% de descuento."
    if tool_name == "schedule_appointment":
        return f"Cita agendada para {data.get('customer_name', '')} el {data.get('scheduled_at', '')}."
    if tool_name in biz_tools.READ_TOOLS | biz_tools.CHANGE_TOOLS:
        return biz_tools.summarize(tool_name, data)
    if tool_name in sales_tools.NAMES:
        return sales_tools.summarize(tool_name, data)
    return tool_name


# ─── Herramientas de lectura / escritura barata (ejecución inmediata) ─────────

async def _tool_list_contacts(db: AsyncSession, user: User, args: dict) -> dict:
    query = (args.get("query") or "").strip()
    tag = (args.get("tag") or "").strip()
    try:
        limit = min(max(int(args.get("limit") or 10), 1), 50)
    except (TypeError, ValueError):
        limit = 10

    q = select(Contact).where(Contact.advertiser_id == user.id)
    if tag:
        q = q.where(Contact.tags.any(tag))
    if query:
        like = f"%{query}%"
        q = q.where(or_(Contact.name.ilike(like), Contact.phone.ilike(like)))
    q = q.order_by(Contact.created_at.desc()).limit(limit)

    rows = (await db.execute(q)).scalars().all()
    items = [
        {
            "id": str(c.id),
            "name": c.name,
            "phone": c.phone,
            "tags": c.tags or [],
            "status": c.status,
            "pipeline_stage": c.pipeline_stage,
        }
        for c in rows
    ]
    return {"count": len(items), "items": items}


async def _tool_list_campaigns(db: AsyncSession, user: User, args: dict) -> dict:
    status_filter = (args.get("status") or "").strip()
    q = select(Campaign).where(Campaign.advertiser_id == user.id)
    if status_filter:
        q = q.where(Campaign.status == status_filter)
    q = q.order_by(Campaign.created_at.desc()).limit(20)

    rows = (await db.execute(q)).scalars().all()
    items = [{"id": str(c.id), "name": c.name, "type": c.type, "status": c.status} for c in rows]
    return {"count": len(items), "items": items}


async def _find_campaign(db: AsyncSession, user: User, ident: str) -> Campaign | None:
    ident = (ident or "").strip()
    if not ident:
        return None
    try:
        cid = uuid.UUID(ident)
    except ValueError:
        cid = None
    if cid:
        result = await db.execute(
            select(Campaign).where(Campaign.id == cid, Campaign.advertiser_id == user.id)
        )
        campaign = result.scalar_one_or_none()
        if campaign:
            return campaign

    like = f"%{ident}%"
    result = await db.execute(
        select(Campaign)
        .where(Campaign.advertiser_id == user.id, Campaign.name.ilike(like))
        .order_by(Campaign.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def _tool_get_campaign_stats(db: AsyncSession, user: User, args: dict) -> dict:
    ident = args.get("campaign_id_or_name") or ""
    campaign = await _find_campaign(db, user, ident)
    if not campaign:
        return {"error": f"No encontré ninguna campaña que coincida con \"{ident}\"."}

    derived = await compute_campaign_stats(db, [campaign.id])
    stats = merge_stats(campaign.stats, derived.get(campaign.id))
    return {
        "id": str(campaign.id),
        "name": campaign.name,
        "type": campaign.type,
        "status": campaign.status,
        "stats": stats,
    }


async def _tool_create_contact(db: AsyncSession, user: User, args: dict) -> dict:
    try:
        body = ContactCreate(
            name=(args.get("name") or "").strip(),
            phone=(args.get("phone") or "").strip(),
            tags=args.get("tags") or [],
        )
    except ValidationError as e:
        return {"error": "; ".join(err["msg"] for err in e.errors())}

    existing = await db.execute(
        select(Contact).where(Contact.advertiser_id == user.id, Contact.phone == body.phone)
    )
    if existing.scalar_one_or_none():
        return {"error": "Ya existe un contacto con ese número"}

    contact = Contact(advertiser_id=user.id, **body.model_dump())
    db.add(contact)
    await db.commit()
    await db.refresh(contact)

    logger.info("[COPILOT] Contact created: %s (%s) by user %s", contact.name, contact.phone, user.id)
    capture_event("contact_created", user_id=user.id, properties={"source": "copilot"})

    try:
        from app.services.webhook_dispatcher import dispatch_webhook_event

        await dispatch_webhook_event(
            "contact.created",
            {"id": str(contact.id), "name": contact.name, "phone": contact.phone},
            db,
            advertiser_id=user.id,
        )
    except Exception:
        logger.warning("[COPILOT] webhook dispatch for contact.created failed", exc_info=True)

    return {"id": str(contact.id), "name": contact.name, "phone": contact.phone, "tags": contact.tags or []}


async def _execute_immediate_tool(db: AsyncSession, user: User, tool_name: str, args: dict) -> dict:
    try:
        if tool_name == "list_contacts":
            return await _tool_list_contacts(db, user, args)
        if tool_name == "list_campaigns":
            return await _tool_list_campaigns(db, user, args)
        if tool_name == "get_analytics_overview":
            return await compute_analytics_summary(db, user.id)
        if tool_name == "get_campaign_stats":
            return await _tool_get_campaign_stats(db, user, args)
        if tool_name == "create_contact":
            return await _tool_create_contact(db, user, args)
        if tool_name in biz_tools.READ_TOOLS:
            return await biz_tools.run_read_tool(db, user, tool_name, args)
        if tool_name in sales_tools.NAMES:
            return await sales_tools.run(db, user, tool_name, args)
        return {"error": f"Herramienta desconocida: {tool_name}"}
    except Exception as e:
        logger.warning("[COPILOT] Tool %s failed: %s", tool_name, e, exc_info=True)
        return {"error": "Ocurrió un error al ejecutar esta acción."}


# ─── Herramientas costosas: preview (confirmación) + ejecución ───────────────

async def _launch_reach(
    db: AsyncSession, user: User, campaign: Campaign, signed_web_only: bool = False,
) -> tuple[int, bool, dict]:
    """A cuántos les llega y si va solo por web: sin chip conectado no sale
    nada por WhatsApp, así que se manda solo por web (antes se intentaba
    WhatsApp y no salía). Misma regla que la web (campaign_reach). Si ya
    estaba marcada "solo por web", o así la vio el dueño en la vista previa
    (`signed_web_only`), se queda así aunque conecte el chip a medio camino."""
    from app.services.campaign_reach import (
        campaign_reach,
        is_web_only,
        supports_web,
        whatsapp_connected,
    )

    reach = await campaign_reach(db, campaign)
    web_only = supports_web(campaign) and (
        signed_web_only or is_web_only(campaign) or not whatsapp_connected(user)
    )
    recipients = reach["web"] + reach["web_chat"] if web_only else reach["total"]
    return recipients, web_only, reach


async def _preview_launch_campaign(db: AsyncSession, user: User, args: dict) -> tuple[str | None, dict | None, str | None]:
    ident = str(args.get("campaign_id") or "").strip()
    if not ident:
        return None, None, "Falta el id de la campaña."

    campaign = await _find_campaign(db, user, ident)
    if not campaign:
        return None, None, f"No encontré ninguna campaña que coincida con \"{ident}\"."

    if campaign.status not in ("draft", "scheduled", "paused"):
        return None, None, (
            f"La campaña \"{campaign.name}\" no se puede lanzar porque su estado actual "
            f"es \"{campaign.status}\"."
        )

    try:
        check_content_complete(campaign)
    except CampaignContentIncompleteError as e:
        return None, None, f"La campaña \"{campaign.name}\": {e}"

    recipients, web_only, reach = await _launch_reach(db, user, campaign)
    if recipients == 0:
        return None, None, f"La campaña \"{campaign.name}\" no tiene contactos activos en su segmento — no hay a quién enviarla."

    blocked = await preflight_campaign_send(db, campaign, user, web_only=web_only)
    if blocked:
        return None, None, blocked

    if web_only:
        summary = (
            f"Vas a mandar la campaña \"{campaign.name}\" a {recipients} contacto(s): "
            f"{promo_tools.reach_line(reach, True)}. Va gratis por web (tu WhatsApp no está conectado)."
        )
    else:
        summary = (
            f"Vas a lanzar la campaña \"{campaign.name}\" a {recipients} contacto(s): "
            f"{promo_tools.reach_line(reach, False)}. "
            f"Tu cuenta tiene {user.messages_remaining} mensajes disponibles en tu plan. "
            "Esta acción no se puede deshacer una vez enviada."
        )
    resolved_args = {"campaign_id": str(campaign.id), "web_only": web_only}
    return summary, resolved_args, None


async def _execute_launch_campaign(db: AsyncSession, user: User, args: dict) -> tuple[dict | None, str | None]:
    try:
        cid = uuid.UUID(str(args.get("campaign_id")))
    except (ValueError, TypeError):
        return None, "El id de la campaña no es válido."

    result = await db.execute(
        select(Campaign).where(Campaign.id == cid, Campaign.advertiser_id == user.id)
    )
    campaign = result.scalar_one_or_none()
    if not campaign:
        return None, "Esa campaña ya no existe."
    if campaign.status not in ("draft", "scheduled", "paused"):
        return None, f"La campaña \"{campaign.name}\" ya no está en un estado que se pueda lanzar (estado actual: {campaign.status})."

    recipients, web_only, _ = await _launch_reach(db, user, campaign, signed_web_only=bool(args.get("web_only")))
    try:
        error = await promo_tools.start_campaign(db, user, campaign, web_only, source="copilot")
    except Exception:
        await db.rollback()
        logger.exception("[COPILOT] Error lanzando campaña %s", cid)
        return None, "Ocurrió un error al lanzar la campaña. Intenta de nuevo."
    if error:
        return None, error

    return {
        "campaign_id": str(campaign.id),
        "name": campaign.name,
        "status": "running",
        "recipients": recipients,
        "web_only": web_only,
        **promo_tools.starts_later(),
    }, None


async def _resolve_coupon_targets(
    db: AsyncSession, user: User, target: str, contact_id: str | None, segment_tag: str | None,
) -> tuple[list[Contact] | None, str | None]:
    if target == "contact":
        if not contact_id:
            return None, "Falta el contact_id para un cupón individual."
        try:
            cid = uuid.UUID(str(contact_id))
        except ValueError:
            return None, "El contact_id no es válido."
        result = await db.execute(
            select(Contact).where(Contact.id == cid, Contact.advertiser_id == user.id)
        )
        contact = result.scalar_one_or_none()
        if not contact:
            return None, "No encontré ese contacto."
        return [contact], None

    if target == "segment":
        if not segment_tag:
            return None, "Falta la etiqueta (segment_tag) para el cupón por segmento."
        result = await db.execute(
            select(Contact)
            .where(
                Contact.advertiser_id == user.id,
                Contact.status == "active",
                CUSTOMERS_ONLY,
                Contact.tags.any(segment_tag),
            )
            .limit(_MAX_TARGET_CONTACTS)
        )
        return result.scalars().all(), None

    if target == "all":
        result = await db.execute(
            select(Contact)
            .where(Contact.advertiser_id == user.id, Contact.status == "active", CUSTOMERS_ONLY)
            .limit(_MAX_TARGET_CONTACTS)
        )
        return result.scalars().all(), None

    return None, "El destino del cupón debe ser 'all', 'segment' o 'contact'."


def _target_description(target: str, contacts: list[Contact]) -> str:
    if target == "contact":
        c = contacts[0]
        return f"{c.name} ({c.phone})"
    if target == "segment":
        return f"{len(contacts)} contacto(s) con esa etiqueta"
    return f"todos tus {len(contacts)} contacto(s) activos"


async def _preview_create_coupon(db: AsyncSession, user: User, args: dict) -> tuple[str | None, dict | None, str | None]:
    name = (args.get("name") or "").strip()
    if not name:
        return None, None, "Falta el nombre del cupón."

    try:
        discount = float(args.get("discount_percent"))
    except (TypeError, ValueError):
        return None, None, "El porcentaje de descuento no es válido."
    if not (0 < discount <= 100):
        return None, None, "El porcentaje de descuento debe estar entre 1 y 100."

    target = args.get("target")
    contacts, error = await _resolve_coupon_targets(db, user, target, args.get("contact_id"), args.get("segment_tag"))
    if error:
        return None, None, error
    if not contacts:
        return None, None, "No encontré contactos que coincidan con ese destino."

    summary = (
        f"Vas a crear {len(contacts)} cupón(es) de {discount}% de descuento (\"{name}\") "
        f"para {_target_description(target, contacts)}, válido(s) por 72 horas desde que "
        "confirmes. Esta acción no se puede deshacer."
    )
    resolved_args = {
        "name": name,
        "discount_percent": discount,
        "target": target,
        "contact_ids": [str(c.id) for c in contacts],
    }
    return summary, resolved_args, None


async def _execute_create_coupon(db: AsyncSession, user: User, args: dict) -> tuple[dict | None, str | None]:
    contact_ids = args.get("contact_ids") or []
    try:
        ids = [uuid.UUID(cid) for cid in contact_ids]
    except ValueError:
        return None, "Los identificadores de contacto no son válidos."

    result = await db.execute(
        select(Contact).where(Contact.id.in_(ids), Contact.advertiser_id == user.id)
    )
    contacts = result.scalars().all()
    if not contacts:
        return None, "Los contactos de este cupón ya no existen."

    name = args.get("name") or "Cupón"
    discount_percent = args.get("discount_percent")
    expires = default_expiry()
    coupons: list[Coupon] = []
    for c in contacts:
        coupon = Coupon(
            advertiser_id=user.id,
            contact_id=c.id,
            campaign_id=None,
            source="copilot",
            code=generate_coupon_code(),
            description=str(name)[:255],
            discount_type="percentage",
            discount_value=Decimal(str(discount_percent)),
            expires_at=expires,
        )
        db.add(coupon)
        coupons.append(coupon)

    try:
        await db.commit()
    except Exception:
        await db.rollback()
        logger.exception("[COPILOT] Error creando cupones")
        return None, "Ocurrió un error al crear los cupones. Intenta de nuevo."

    capture_event(
        "coupon_created", user_id=user.id,
        properties={"count": len(coupons), "target": args.get("target"), "source": "copilot"},
    )

    return {
        "count": len(coupons),
        "name": name,
        "discount_percent": discount_percent,
        "target": args.get("target"),
        "expires_at": expires.isoformat(),
        "coupon_codes": [c.code for c in coupons][:20],
    }, None


async def _preview_schedule_appointment(db: AsyncSession, user: User, args: dict) -> tuple[str | None, dict | None, str | None]:
    contact_id = args.get("contact_id")
    dt_iso = args.get("datetime_iso")
    service = (args.get("service") or "Cita").strip()

    if not contact_id or not dt_iso:
        return None, None, "Falta el contacto o la fecha/hora de la cita."

    try:
        cid = uuid.UUID(str(contact_id))
    except ValueError:
        return None, None, "El contact_id no es válido."

    result = await db.execute(
        select(Contact).where(Contact.id == cid, Contact.advertiser_id == user.id)
    )
    contact = result.scalar_one_or_none()
    if not contact:
        return None, None, "No encontré ese contacto."

    try:
        dt = datetime.fromisoformat(str(dt_iso).replace("Z", "+00:00"))
    except ValueError:
        return None, None, "La fecha/hora no tiene un formato válido (usa ISO 8601)."
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)

    if dt < datetime.now(timezone.utc):
        return None, None, "Esa fecha/hora ya pasó — elige una fecha futura."

    summary = (
        f"Vas a agendar una cita (\"{service}\") con {contact.name} ({contact.phone}) "
        f"el {dt.strftime('%d/%m/%Y')} a las {dt.strftime('%H:%M')}."
    )
    resolved_args = {"contact_id": str(contact.id), "datetime_iso": dt.isoformat(), "service": service}
    return summary, resolved_args, None


async def _execute_schedule_appointment(db: AsyncSession, user: User, args: dict) -> tuple[dict | None, str | None]:
    try:
        cid = uuid.UUID(str(args.get("contact_id")))
    except (ValueError, TypeError):
        return None, "El contact_id no es válido."

    result = await db.execute(
        select(Contact).where(Contact.id == cid, Contact.advertiser_id == user.id)
    )
    contact = result.scalar_one_or_none()
    if not contact:
        return None, "Ese contacto ya no existe."

    try:
        dt = datetime.fromisoformat(str(args.get("datetime_iso")))
    except (ValueError, TypeError):
        return None, "La fecha/hora no es válida."

    try:
        await check_no_conflict(db, user, dt, 30)
    except AppointmentConflictError as e:
        return None, str(e)

    service = args.get("service") or "Cita"
    appointment = Appointment(
        advertiser_id=user.id,
        contact_id=contact.id,
        customer_name=contact.name,
        customer_phone=contact.phone,
        service=service,
        scheduled_at=dt,
        duration_min=30,
        status="confirmed",
    )
    db.add(appointment)

    if user.google_calendar_connected and user.google_refresh_token:
        try:
            from app.services.calendar_service import create_event

            event_id = create_event(
                refresh_token=user.google_refresh_token,
                summary=f"📅 {service} — {contact.name}",
                description=f"Cliente: {contact.name}\nTeléfono: {contact.phone or ''}",
                start_dt=dt,
                duration_min=30,
                customer_phone=contact.phone,
            )
            appointment.google_event_id = event_id
        except Exception as e:
            logger.warning("[COPILOT] Google Calendar sync failed: %s", e)

    try:
        await db.commit()
    except Exception:
        await db.rollback()
        logger.exception("[COPILOT] Error agendando cita")
        return None, "Ocurrió un error al agendar la cita. Intenta de nuevo."

    await db.refresh(appointment)
    capture_event("appointment_created", user_id=user.id, properties={"source": "copilot"})

    return {
        "appointment_id": str(appointment.id),
        "customer_name": appointment.customer_name,
        "service": appointment.service,
        "scheduled_at": appointment.scheduled_at.isoformat(),
        "status": appointment.status,
    }, None


async def _preview_confirm_tool(db: AsyncSession, user: User, tool_name: str, args: dict) -> tuple[str | None, dict | None, str | None]:
    try:
        if tool_name == "launch_campaign":
            return await _preview_launch_campaign(db, user, args)
        if tool_name == promo_tools.NAME:
            return await promo_tools.preview(db, user, args)
        if tool_name == "create_coupon":
            return await _preview_create_coupon(db, user, args)
        if tool_name == "schedule_appointment":
            return await _preview_schedule_appointment(db, user, args)
        if tool_name in biz_tools.CHANGE_TOOLS:
            return await biz_tools.preview_change(db, user, tool_name, args)
        return None, None, "No reconozco esa acción."
    except Exception as e:
        logger.warning("[COPILOT] Preview failed for %s: %s", tool_name, e, exc_info=True)
        return None, None, "Ocurrió un error al preparar esta acción. Intenta de nuevo."


async def _execute_confirm_tool(db: AsyncSession, user: User, tool_name: str, args: dict) -> tuple[dict | None, str | None]:
    try:
        if tool_name == "launch_campaign":
            return await _execute_launch_campaign(db, user, args)
        if tool_name == promo_tools.NAME:
            return await promo_tools.execute(db, user, args)
        if tool_name == "create_coupon":
            return await _execute_create_coupon(db, user, args)
        if tool_name == "schedule_appointment":
            return await _execute_schedule_appointment(db, user, args)
        if tool_name in biz_tools.CHANGE_TOOLS:
            return await biz_tools.execute_change(db, user, tool_name, args)
        return None, "No reconozco esa acción."
    except Exception as e:
        logger.warning("[COPILOT] Confirm execution failed for %s: %s", tool_name, e, exc_info=True)
        try:
            await db.rollback()
        except Exception:
            logger.debug("[COPILOT] rollback after failed action also failed", exc_info=True)
        return None, "Ocurrió un error al ejecutar la acción. Intenta de nuevo."


async def _phrase_confirmed_result(user: User, tool_name: str, data: dict, channel: str = "panel") -> str:
    """Una sola llamada a la cadena (sin tools) para redactar la confirmación final
    en lenguaje natural a partir del resultado REAL de la acción — mismo
    principio anti-fabricación que el loop principal, solo que aquí no hay
    conversación en curso que continuar (el flujo de /confirm es stateless)."""
    try:
        text = await llm_client.chat_completion(
            max_tokens=300,
            temperature=0.3,
            system=_build_system_prompt(user, channel),
            messages=[
                {
                    "role": "user",
                    "content": (
                        f"Se acaba de ejecutar la acción '{tool_name}' con este resultado real: "
                        f"{json.dumps(data, default=str, ensure_ascii=False)}. Confírmaselo al "
                        "usuario en una o dos oraciones, en español, sin inventar datos adicionales. "
                        "Si el resultado trae \"sale\", la promo todavía no se manda: di cuándo sale, no que ya se envió."
                    ),
                },
            ],
        )
        return text.strip() or _summarize(tool_name, data)
    except Exception as e:
        logger.warning("[COPILOT] Failed to phrase confirmation result: %s", e, exc_info=True)
        return _summarize(tool_name, data)


# ─── Tope diario ──────────────────────────────────────────────────────────────

DAILY_LIMIT_REPLY = (
    "Llegaste al límite de hoy del Copiloto; mañana sigues. "
    "Tu bot sigue atendiendo a tus clientes normal."
)


_MONEY_POINT_ZERO = re.compile(r"(\$\d[\d,]*)\.0(?![\d])|(\d[\d,]*)\.0(?=\s*pesos\b)")


def _tidy_money(text: str) -> str:
    """"85.0 pesos" → "85 pesos", "$85.0" → "$85": el modelo copia el formato
    de mensajes viejos de la plática aunque el prompt diga otra cosa."""
    return _MONEY_POINT_ZERO.sub(lambda m: m.group(1) or m.group(2), text)


async def _over_daily_limit(user: User) -> bool:
    """Cuenta este mensaje contra el tope diario del plan (core/plans.py,
    "copilot") y dice si ya se pasó. Los admins no tienen tope. Si Redis no
    está, deja pasar: el tope es un seguro de costo, no vale tumbar el Copiloto."""
    if user.role == "admin":
        return False
    limit = plan_limit(user.current_plan, "copilot")
    if limit < 0:
        return False
    try:
        redis = await get_redis_optional()
        if redis is None:
            return False
        key = f"copilot:daily:{user.id}:{datetime.now(TZ):%Y-%m-%d}"
        count = await redis.incr(key)
        if count == 1:
            await redis.expire(key, 2 * 24 * 3600)
        return count > limit
    except Exception:
        logger.warning("[COPILOT] daily limit check failed", exc_info=True)
        return False


# ─── Entradas públicas ─────────────────────────────────────────────────────────

_PHOTO_TOOLS = {"create_product", "update_product"}


async def handle_chat(
    db: AsyncSession,
    user: User,
    message: str,
    history: list[dict],
    channel: str = "panel",
    attached_photo: str | None = None,
) -> dict:
    """`attached_photo`: foto que el dueño mandó con este mensaje. Si con ella
    se crea o cambia un producto, se le pone aunque el modelo no haya copiado
    la URL a la herramienta (pasó en producción: el producto quedó sin foto)."""
    if await _over_daily_limit(user):
        return {"reply": DAILY_LIMIT_REPLY, "actions": [], "pending_confirmation": None}

    # "¿Cómo conecto mi WhatsApp?": se abre la guía de la mascota (textos fijos).
    from app.services.wa_guide_service import copilot_reply

    guide = copilot_reply(user, message, channel)
    if guide is not None:
        return guide

    system = _build_system_prompt(user, channel)

    messages: list[dict] = [
        {"role": h["role"], "content": h["content"]}
        for h in history
        if h.get("role") in ("user", "assistant") and h.get("content")
    ]
    messages.append({"role": "user", "content": message})

    actions: list[dict] = []

    for _ in range(MAX_ITERATIONS):
        try:
            response = await llm_client.tool_completion(
                messages, system=system, tools=_tools_for(channel), max_tokens=1024, temperature=0.2,
            )
        except Exception as e:
            logger.warning("[COPILOT] every model failed: %s", e, exc_info=True)
            return {
                "reply": "Tuve un problema para procesar tu mensaje. Intenta de nuevo en un momento.",
                "actions": actions,
                "pending_confirmation": None,
            }

        logger.info("[COPILOT] user=%s provider=%s tools=%s", user.id, response.provider,
                    [c.name for c in response.tool_calls])
        text_parts = [response.text]
        tool_blocks = response.tool_calls

        if not tool_blocks:
            return {"reply": _tidy_money(response.text.strip()) or "Listo.", "actions": actions, "pending_confirmation": None}

        messages.append({"role": "assistant", "content": response.content})
        tool_results: list[dict] = []
        pending: dict | None = None
        pending_reply: str | None = None

        for block in tool_blocks:
            tool_name = block.name
            args = block.input or {}

            if block.error:
                tool_results.append(_tool_result_block(block.id, {"error": block.error}, is_error=True))
                continue
            if tool_name == BUILDER_TOOL["name"] and channel in ("panel", "whatsapp"):
                from app.domain.campaign_builder import handle as build
                from app.domain.campaign_builder import keep_said

                said = [h["content"] for h in history if h.get("role") == "user" and isinstance(h.get("content"), str)]
                step = await build(db, user, prefill=keep_said(args, [*said, message]))
                actions.append({"tool": tool_name, "summary": step["text"], "data": {"builder": step}})
                # Lo que sigue son botones de la plática, no otra vuelta del modelo.
                return {"reply": step["text"], "actions": actions, "pending_confirmation": None}
            if tool_name in CONFIRM_TOOLS:
                if attached_photo and tool_name in _PHOTO_TOOLS and not args.get("photo_url"):
                    args = {**args, "photo_url": attached_photo}
                if tool_name == promo_tools.NAME:
                    said = [h["content"] for h in history if h.get("role") == "user" and isinstance(h.get("content"), str)]
                    args = promo_tools.keep_asked_discount(args, [*said, message])
                    args = promo_tools.keep_asked_whatsapp(args, [*said, message])
                summary, resolved_args, error = await _preview_confirm_tool(db, user, tool_name, args)
                if error:
                    tool_results.append(_tool_result_block(block.id, {"error": error}, is_error=True))
                    continue
                confirmation_id = _create_confirmation_token(user.id, tool_name, resolved_args)
                pre_text = "\n".join(t.strip() for t in text_parts if t and t.strip())
                pending_reply = (
                    summary if tool_name in _SHOW_SUMMARY_TOOLS else pre_text or _default_confirmation_reply(summary)
                )
                pending = {
                    "confirmation_id": confirmation_id,
                    "tool": tool_name,
                    "summary": summary,
                    "args": resolved_args,
                }
                break
            else:
                data = await _execute_immediate_tool(db, user, tool_name, args)
                actions.append({"tool": tool_name, "summary": _summarize(tool_name, data), "data": data})
                tool_results.append(_tool_result_block(block.id, data, is_error=bool(data.get("error"))))

        if pending:
            return {"reply": pending_reply, "actions": actions, "pending_confirmation": pending}

        messages.append({"role": "user", "content": tool_results})

    return {
        "reply": "No logré terminar esta solicitud — intenta pedírmelo de forma más simple o en pasos.",
        "actions": actions,
        "pending_confirmation": None,
    }


async def handle_tool_preview(db: AsyncSession, user: User, tool_name: str, args: dict) -> dict:
    """Entrada determinista para las mini-app cards del frontend (formulario
    real: selector de contacto, fecha, etc.) — arma la misma confirmación
    firmada que produce el loop de chat, usando las mismas funciones de
    preview/guardrails, pero sin pasar por Claude: los argumentos ya vienen
    estructurados y validados por la UI, no hay texto libre que interpretar."""
    if tool_name not in CONFIRM_TOOLS:
        raise ValueError(f"'{tool_name}' no es una herramienta que use este flujo de confirmación.")

    summary, resolved_args, error = await _preview_confirm_tool(db, user, tool_name, args)
    if error:
        return {"reply": error, "actions": [], "pending_confirmation": None}

    confirmation_id = _create_confirmation_token(user.id, tool_name, resolved_args)
    return {
        "reply": _default_confirmation_reply(summary),
        "actions": [],
        "pending_confirmation": {
            "confirmation_id": confirmation_id,
            "tool": tool_name,
            "summary": summary,
            "args": resolved_args,
        },
    }


async def handle_confirm(
    db: AsyncSession, user: User, confirmation_id: str, approve: bool, redis=None, channel: str = "panel",
) -> dict:
    payload = _decode_confirmation_token(confirmation_id)
    if not payload or payload.get("sub") != str(user.id):
        raise ValueError("Esta confirmación ya expiró, no es válida, o no pertenece a tu cuenta. Pide la acción de nuevo.")

    tool_name = payload.get("tool")
    args = payload.get("args") or {}

    if not approve:
        return {"reply": "Entendido, no hice ningún cambio.", "actions": [], "pending_confirmation": None}

    jti = payload.get("jti")
    if jti and not await _claim_confirmation_once(redis, jti):
        return {
            "reply": "Esta acción ya se procesó — no la repetí para evitar duplicarla.",
            "actions": [],
            "pending_confirmation": None,
        }

    data, error = await _execute_confirm_tool(db, user, tool_name, args)
    if error:
        return {"reply": error, "actions": [], "pending_confirmation": None}

    notice = data.pop(biz_tools.OWNER_NOTICE, None) if isinstance(data, dict) else None
    action = {"tool": tool_name, "summary": _summarize(tool_name, data), "data": data}
    reply = await _phrase_confirmed_result(user, tool_name, data, channel)
    if notice:
        reply = f"{reply}\n\n{notice}"
    return {"reply": reply, "actions": [action], "pending_confirmation": None}


# ─── Confirmar con la voz ──────────────────────────────────────────────────────

_SPOKEN_NO = re.compile(
    r"\b(no|nel|cancela|cancelalo|cancelala|mejor no|todavia no|aun no|espera|detente|alto)\b"
)
_SPOKEN_YES = re.compile(
    r"\b(si|sip|claro|dale|hazlo|hazla|adelante|va|vale|ok|okay|sale|orale|andale|simon|"
    r"de acuerdo|confirmo|confirmado|correcto|perfecto|esta bien|por favor|mandala|mandalo|lanzala|lanzalo)\b"
)


def parse_spoken_yes_no(transcript: str) -> bool | None:
    """¿El dueño dijo "sí" o "no" a una acción pendiente? None si no queda
    claro (dijo las dos cosas, o pidió otra cosa): entonces se trata como un
    mensaje nuevo y la acción pendiente no se ejecuta."""
    text = unicodedata.normalize("NFKD", transcript.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    said_no = bool(_SPOKEN_NO.search(text))
    said_yes = bool(_SPOKEN_YES.search(text))
    if said_yes == said_no:
        return None
    # Una respuesta de sí/no es corta; si habló mucho, es otra petición.
    if len(text.split()) > 8:
        return None
    return said_yes

