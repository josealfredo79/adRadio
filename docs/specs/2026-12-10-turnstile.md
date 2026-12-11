# Protección contra robots con Cloudflare Turnstile

Fecha: 2026-12-10 · Estado: construida

## Qué y para quién
Para el dueño de IaRadio: que un robot no pueda gastar mensajes de Meta (códigos por WhatsApp) ni IA (chat anónimo)
ni llenar la lista de contactos de un negocio con basura. Turnstile es la verificación gratuita de Cloudflare que casi
siempre es invisible: la persona no hace nada. Se suma a lo que ya existe (campo trampa, topes por día, límites por IP;
ver `app/core/bot_guard.py`, spec de seguridad 2026-10-07).

## Decisiones del dueño
- Dónde → **solo donde cuesta**: pedir código del portal `/mi`, pedir código para unirse a un negocio, "dejar mis
  datos" y el primer mensaje de un chat anónimo. Registro e inicio de sesión del dueño quedan igual.
- Si Cloudflare no responde (caído o tarda) → **dejar pasar**: un cliente real nunca se queda trabado por Cloudflare.

## Casos (cada uno lleva su prueba)
1. Si no hay llave de Turnstile en Railway, entonces todo funciona igual que hoy y la página no carga nada de Cloudflare. — prueba: `test_caso1_without_keys_nothing_changes`, `test_caso1_site_key_is_served_only_when_on`, `caso 1` (turnstile.test.ts) ✅
2. Si hay llave y alguien pide el código de `/mi` sin una verificación válida, entonces no se manda el WhatsApp y ve
   "No pudimos confirmar que eres persona. Recarga la página e intenta otra vez."; con verificación válida, se manda. — prueba: `test_caso2_portal_code_needs_a_human` ✅
3. Lo mismo al pedir el código para unirse a un negocio (página de unirse y el formulario dentro del chat). — prueba: `test_caso3_join_code_needs_a_human` ✅
4. Lo mismo en "dejar mis datos" del widget: sin verificación no se guarda el contacto. — prueba: `test_caso4_leaving_data_needs_a_human` ✅
5. Si hay llave, el primer mensaje de un chat anónimo necesita verificación; los siguientes de esa misma plática no.
   Un chat de cliente ya identificado (`/mi`, liga del portal) no la necesita. — prueba: `test_caso5_first_anonymous_message_needs_a_human_the_rest_do_not` ✅
6. Si Cloudflare no contesta o tarda más de 5 s, entonces se deja pasar y queda anotado en los registros. Si el navegador no pudo sacar la verificación, el servidor le pregunta a Cloudflare igual: si no contesta, pasa. — prueba: `test_caso6_cloudflare_down_lets_people_through`, `caso 6` (turnstile.test.ts) ✅
7. Cada verificación sirve una sola vez: si la persona vuelve a pedir el código, la página saca una nueva sola. — prueba: `caso 7` (turnstile.test.ts) ✅
8. Las dos listas de sitios permitidos de la página (la del servidor y la de `index.html`) dejan cargar a Cloudflare. — prueba: `test_caso8_both_content_policies_allow_cloudflare` ✅

## Fuera de alcance
- Registro e inicio de sesión del dueño (`/auth/whatsapp/code`).
- El widget viejo para pegar en otras páginas (`/widget/widget.js`): Cloudflare solo funciona en dominios registrados.
  La app ya no lo ofrece y no tuvo visitas en los últimos 3 días; con la llave puesta deja de aceptar chats anónimos
  y "dejar mis datos". Si un negocio lo necesita, se ve aparte.

## Riesgos y costos
- Gratis (Cloudflare Turnstile, plan gratuito).
- Si la llave del sitio y la secreta no coinciden, todos fallarían la verificación: por eso el chequeo con la prueba
  real antes de dar por hecho, y quitar las variables lo apaga al instante.
- Sin migración. Solo cambia la web (adRadio); worker y beat no usan esto.

## Plan técnico
- `backend/app/core/turnstile.py` (nuevo): `verify(token, ip, where)` contra `siteverify`, tope 5 s, deja pasar si
  falla la red; sin `TURNSTILE_SECRET_KEY` siempre deja pasar.
- `app/config.py`: `TURNSTILE_SITE_KEY`, `TURNSTILE_SECRET_KEY` (vacías = apagado).
- `GET /api/v1/widget/turnstile` → `{site_key}` para que el frontend sepa si pedirla (sin volver a compilar).
- Endpoints: `customer_account.py /code`, `join.py /{slug}/code`, `widget.py /lead` y `/chat` (sesión anónima nueva).
- `frontend/src/lib/turnstile.ts` (nuevo): carga el script solo si hay llave, `getTurnstileToken()` invisible y de un
  solo uso. Se usa en `MyAccountPage`, `JoinPage`, `InlineJoin`, `AgentChat` (primer mensaje anónimo).
- CSP: `https://challenges.cloudflare.com` en `script-src` y `frame-src` (main.py e `index.html`).

## Prueba real (la hace el dueño)
1. En Cloudflare → Turnstile → agregar sitio `iaradio.online` (y `www.iaradio.online`), modo "Invisible".
2. En Railway, servicio adRadio: `TURNSTILE_SITE_KEY` y `TURNSTILE_SECRET_KEY` (la secreta sin mostrarla).
3. Desde tu celular: entra a `/mi` de un negocio y pide tu código: debe llegar igual que antes.
4. Abre la página de un negocio en ventana privada y escríbele al chat: debe contestar igual que antes.

## Verificación con Cloudflare real (2026-12-10)
Con las claves de prueba públicas de Cloudflare: en Chromium, la página `/mi` (con la CSP de `index.html`) cargó el
script y sacó el token de prueba en cada envío, sin dejar iframes; `verify()` contra `siteverify` real: secreta "siempre
pasa" → con token True / sin token False; secreta "siempre falla" → False / False.
