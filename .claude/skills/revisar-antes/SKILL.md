---
name: revisar-antes
description: Revisar el estado REAL y actualizado de IaRadio (código, cambios recientes, especificaciones, documentos, producción y fuentes oficiales de Meta/ley) ANTES de contestar o proponer algo. Úsalo siempre que vayas a decir qué hace o no hace IaRadio ("¿ya tenemos…?", "¿se puede…?", "¿existe…?"), proponer una función, estrategia, plan de marketing o arreglo, dar una regla, un costo o un límite de Meta, Google, Stripe o la ley, o corregir algo que dijiste antes, aunque la pregunta parezca sencilla o creas que ya sabes la respuesta. No lo uses para charlas sin afirmaciones sobre el producto ni para tareas ya verificadas en este mismo turno.
---

# Revisar antes de contestar (IaRadio)

El usuario decide con lo que le dices: si afirmas algo sin revisarlo, toma malas decisiones. Ya pasó varias veces que se dijo "no existe" cuando sí existía, se recomendó un servicio "gratis" que no lo era, o se dio por bueno un permiso que la regla oficial no da. **La memoria y lo que "sabes" son pistas, no pruebas.** Todo lo que vayas a afirmar se revisa en la fuente.

## 1. Lista lo que vas a afirmar
Antes de buscar, escribe para ti las afirmaciones de las que depende tu respuesta: "existe X", "no existe Y", "Meta permite Z", "cuesta $N", "está encendido en producción". Cada una necesita su fuente.

## 2. Revisa cada afirmación en su fuente
| Tipo de afirmación | Fuente que manda | Cómo |
|---|---|---|
| Qué hace o no hace el producto | **El código** | `grep -rn` con palabras en español e inglés y sinónimos (permiso: `consent`, `opt_in`, `baja`, `unsubscribe`). Lee la función completa, no solo la línea. Cita `archivo:línea`. |
| Qué cambió hace poco | `git log`, `docs/specs/` | Corre `bash .claude/skills/revisar-antes/scripts/estado.sh` |
| Qué dicen los documentos | `LAUNCH-PLAN.md`, `PLANTILLAS_WHATSAPP.md`, `docs/*.md` | Mira su fecha (la imprime `estado.sh`). **Si no coinciden con el código, manda el código** y dilo. |
| Qué está encendido en producción | Registros de Railway (skill `revisar-prod`) o preguntarle al usuario | Los valores de `config.py` son solo los de inicio: Railway puede tener otros. **Nunca leas `backend/.env`** (es producción) ni concluyas el estado de producción por la configuración local. |
| Reglas, costos y límites de Meta, Google, Stripe o la ley | **Página oficial, leída hoy** | Subagente `web-fetch` con la URL oficial: pide citas textuales. Si la página no lo dice, la respuesta es "no lo dice", no tu suposición. Blogs y proveedores solo como pista. |
| Lo que dicen las notas de la skill `marketing-iaradio` | `references/` | Revisa la fecha de verificación. Si pasó más de 3 meses o el dato es la base de tu respuesta, vuelve a la fuente oficial. |
| Lo que dice la memoria | Pista, nada más | Revísalo en el código o en la fuente antes de repetirlo. Si estaba mal, corrige la memoria. |

Busca también **lo contrario** de lo que crees: si vas a decir "no existe", busca con varias palabras antes de afirmarlo; si vas a decir "sí se puede", busca la regla que lo prohibiría.

## 3. Mapa rápido del código
- Precios y planes: `backend/app/core/plans.py` (espejo en `frontend/src/lib/plans.ts`); cuotas en `services/plan_usage.py`; prueba gratis en `services/trial_lifecycle.py`; pagos en `api/v1/payments.py`.
- Número central: `api/v1/webhooks_pkg/meta_incoming.py` (el central es a la vez el bot de la cuenta de IaRadio, el Copiloto de los dueños y el que redirige a los clientes); redirección en `services/central_number_redirect.py`; avisos al dueño en `services/owner_notify.py`.
- Bot del negocio: `services/inbound_pipeline.py` (BAJA, permiso del contacto, botones) y `services/customer_agent.py`; cadena de modelos en `services/llm_client.py`.
- Plantillas y campañas: nombres en `config.py` (`*_TEMPLATE_NAME`), `services/meta_templates.py`, `workers/task_helpers/campaign_ops.py`; permiso del contacto en `models/contact.py` (`consent_status`, `status`).
- Frontend: portada en `frontend/src/pages/landing/`, alta en el chat en `frontend/src/components/OnboardingFlow.tsx`, página del negocio en `frontend/src/pages/PublicSitePage.tsx`.

(Todas las rutas del backend son relativas a `backend/app/`.)

## 4. Clasifica antes de escribir
- ✅ **Verificado:** con su fuente (`archivo:línea`, commit o URL oficial con cita).
- ⚠️ **No verificado:** dilo así y di cómo se verificaría. Nunca lo presentes como hecho.
- ❌ **Lo que creías y resultó falso:** dilo, sobre todo si se lo habías dicho antes al usuario.

## 5. Hasta entonces, propón
- Arranca la respuesta con **"Lo que revisé"**: de 3 a 6 renglones con lo encontrado y su fuente.
- La propuesta usa lo que **ya existe** (dilo) y solo agrega lo que falta.
- Si lo que revisaste contradice algo que dijiste antes, corrígelo primero y en claro.
- Si encontraste un riesgo que el usuario no preguntó (legal, de dinero, de Meta), menciónalo en una línea.
- Español sencillo, sin jerga. Las decisiones grandes van con la skill `nueva-funcion`.
