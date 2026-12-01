# IaRadio como app propia (estilo Telegram)

Fecha: 2026-11-30 · Estado: aprobada (2026-11-30)

## Qué y para quién
Que un negocio quede funcionando en minutos sin conectar nada de Meta. El cliente entra a IaRadio (`/mi`) con su
número, encuentra negocios y platica con su bot; el dueño atiende desde su panel y recibe los avisos como
notificación en su celular. WhatsApp queda solo para mandar el código de entrada (ya construido, $0.0085 c/u) y para
los negocios que ya lo tienen conectado.

## Lo que ya existe (no se rehace)
- `/mi` instalable ("IaRadio — Mis negocios"): lista de chats con no leídos, pestaña Descubrir, unirse a un negocio
  (`POST /public/me/connect`), chat a pantalla completa (`/c/:token`) con el bot completo (catálogo, pedidos, citas).
- Alta del dueño en el chat de la landing con su número + código por WhatsApp (`owner_whatsapp_auth.py`).
- Código por WhatsApp con topes por número, por día y global (`customer_account.issue_code`, `OTP_GLOBAL_DAILY_MAX`).
- Campos de número con `autocomplete="tel"` y de código con `autocomplete="one-time-code"` (el celular ya sugiere).
- Notificaciones web para clientes (`web_push.py`, `portal-sw.js`, tabla `push_subscriptions`).
- Límites por IP reales (uvicorn con `--proxy-headers` en `start.sh`).

## Lo que falta (el hueco real)
1. `/mi` solo manda código a quien YA es cliente de algún negocio → un cliente nuevo no puede entrar.
2. Un cliente nuevo entra como "Cliente" (sin nombre) al unirse desde Descubrir.
3. El código llega por WhatsApp con botón "Copiar código", pero en la página hay que pegarlo a mano.
4. El dueño no tiene notificaciones: todos sus avisos van por WhatsApp del central (los paga IaRadio). Hay dos
   salidas: `owner_notify.notify_owner` (pedidos y citas) y `owner_alerts._send` (mensajes web con bot pausado,
   clientes nuevos, bot caído, resumen de las 8 am).

## Decisiones del dueño
- Código de entrada → por WhatsApp, como hoy (ya construido). Sin SMS.
- "Que tome el número del celular" → ninguna página web puede leer el chip; el celular ya sugiere el número con un
  toque y se agrega "Pegar código". Leerlo sin tocar = app de Play Store (fuera de alcance).
- Negocios con WhatsApp (CityCell) → siguen igual.
- Arranque → apagado, se enciende para la cuenta del dueño y CityCell, luego para todos.
- Pedidos con aviso por notificación → solo notificación (sin WhatsApp), con botón "Mandarme un aviso de prueba".
 
- Tope de números nuevos por conexión → 5 al día.

## Fases (cada una se sube y se prueba por separado)

### Fase 0 — Railway antes del 1-dic (requisito, sin código de la función)
Hallazgo 2026-11-30 (`railway config pull --json`, solo lectura): en el panel los tres servicios tienen builder
RAILPACK y ni healthcheck ni política de reinicio; todo eso sale de `railway.json`. Worker y beat usan el MISMO
`Dockerfile` y `start.sh` decide por `SERVICE_ROLE` (la sección "services" del archivo no la usa Railway). Lo que hay
que pasar al panel: builder Dockerfile (`Dockerfile`) en los tres, healthcheck `/health` en adRadio, reinicio
"On Failure" con 3 intentos en los tres.
`railway.json` deja de leerse el 1-dic y la herramienta automática pierde worker y beat. El dueño pasa a mano en el
panel de Railway lo que dice el archivo (Dockerfile, comando y reinicios de adRadio, worker y beat); luego se borra
`railway.json` en un commit y la skill `deploy` verifica los tres servicios. Sin esto, la Fase 2 (que toca el worker)
no se sube.

### Fase 1 — El cliente entra con cualquier número (solo web, sin base nueva, sin worker)
Pantallas:
```
┌ /mi ─────────────────────┐   ┌ código ──────────────────┐   ┌ primera vez ─────────────┐
│ IaRadio                  │   │ Te mandamos un código    │   │ ¿Cómo te llamas?         │
│ Entra con tu número      │   │ por WhatsApp             │   │ [ Ana López          ]   │
│ [ 953 123 4567  ] ← el   │   │ [ _ _ _ _ _ _ ]          │   │ Así te verán los         │
│   celular lo sugiere     │   │ [ 📋 Pegar código ]      │   │ negocios.  [Listo]       │
│ [ Recibir código ]       │   │ ¿No llegó? Reenviar 0:59 │   └──────────────────────────┘
└──────────────────────────┘   └──────────────────────────┘
┌ Chats (vacío) ───────────┐
│ Aún no platicas con      │
│ ningún negocio.          │
│ [ 🔎 Descubrir negocios ]│
└──────────────────────────┘
```

### Fase 2 — Avisos al dueño en su celular (base nueva + worker)
```
┌ Panel → Inicio ──────────────────────────┐   notificación:
│ 🔔 Recibe tus pedidos en este celular    │   ┌──────────────────────────────┐
│ Gratis, al instante.                     │   │ IaRadio · Nuevo pedido #0008 │
│ [ Activar avisos ]  [ Ahora no ]         │   │ Ana López · Cargador $120    │
│ (iPhone: "Primero agrega IaRadio a tu    │   └──────────────────────────────┘
│  pantalla de inicio" con los 3 pasos)    │   tocar → /app/orders
│ Activados → [ Mandarme un aviso de prueba ]
└──────────────────────────────────────────┘
```
Regla de salida de cada aviso: si el dueño tiene avisos activos y al menos un celular suyo lo aceptó → listo, sin
WhatsApp. Si no → WhatsApp como hoy (mismos topes y mismo silencio de 9 pm a 8 am).

### Fase 3 — Encender para todos (después de las pruebas reales)
Interruptores a "all"; ajustar textos de la landing/alta ("no necesitas WhatsApp Business").

## Casos (cada uno lleva su prueba)
Fase 1:
1. Si alguien que no es cliente de ningún negocio pone su número en `/mi` con el interruptor encendido para él,
   entonces le llega el código por WhatsApp y entra. — prueba: `test_caso1_a_stranger_gets_a_code_and_gets_in`, `test_caso1_open_only_for_listed_test_numbers` ✅
2. Si el interruptor está apagado, entonces `/mi` sigue como hoy (código solo a clientes de algún negocio, mismo
   mensaje exista o no el número). — prueba: `test_caso2_switched_off_strangers_get_nothing` + pruebas previas de /mi ✅
3. Si desde una misma conexión piden código para más de 5 números NUEVOS en un día, entonces ya no se mandan más
   (sin gastar WhatsApp) y se le dice que intente mañana; los clientes existentes no cuentan en ese tope. — prueba: `test_caso3_too_many_new_numbers_from_one_connection` ✅
4. Si en la pantalla del código toca "Pegar código" (o pega el mensaje completo de WhatsApp), entonces quedan solo los
   6 dígitos y entra solo. — prueba: `caso 4: …` (MyAccountOpen.test.tsx, 2 pruebas) ✅
5. Si entra por primera vez y ningún negocio lo conoce, entonces antes de unirse a un negocio se le pregunta una sola
   vez "¿Cómo te llamas?", y ese nombre es el que ve el dueño. — prueba: `test_caso5_a_stranger_joins_with_the_name_he_typed`, `caso 5: asks the name once…` ✅
6. Si no tiene chats, entonces ve "Aún no platicas con ningún negocio" con el botón "Descubrir negocios". — prueba: `caso 6: with no chats it invites to discover businesses` (ya existía la pantalla) ✅

Fase 2:
7. Si el dueño toca "Activar avisos" y acepta, entonces su celular queda guardado y "Mandarme un aviso de prueba" le
   llega. — prueba: pendiente
8. Si tiene iPhone sin la app agregada a la pantalla de inicio, entonces en vez del botón ve los pasos para agregarla. — prueba: pendiente
9. Si llega un pedido o una cita y el dueño tiene avisos activos, entonces le llega la notificación y NO sale el
   WhatsApp del central; al tocarla abre Pedidos o Citas. — prueba: pendiente
10. Si un cliente le escribe con el bot pausado, o llega un cliente nuevo, y tiene avisos activos, entonces le llega
    notificación (con los mismos topes y silencio nocturno de hoy) en lugar del WhatsApp. — prueba: pendiente
11. Si no tiene avisos activos o ningún celular suyo aceptó la notificación (celular borrado, permiso quitado),
    entonces el aviso sale por WhatsApp como hoy y la suscripción muerta se borra. — prueba: pendiente
12. Si el interruptor de avisos está apagado para ese dueño, entonces todo sigue por WhatsApp como hoy. — prueba: pendiente
13. Si el negocio tiene WhatsApp conectado, entonces el cliente puede platicar por WhatsApp y por la app, y en el Inbox
    es el mismo contacto (se reconoce por su número). — prueba: `test_caso13_whatsapp_finds_the_contact_made_in_the_app` ✅

## Fuera de alcance
- Código por SMS.
- Leer el número del chip sin tocar nada (app de Play Store / App Store).
- Juntar la app del dueño y la del cliente en una sola.
- Contestar "preguntas sin respuesta" desde la notificación (siguen por WhatsApp del central y el Inbox).
- Apagar o esconder WhatsApp a los negocios actuales.

## Riesgos y costos
- Fase 1 abre el envío de códigos (WhatsApp de autenticación, $0.0085) a números desconocidos → tope de 5 números
  nuevos por IP al día + el tope global existente. Peor caso diario = OTP_GLOBAL_DAILY_MAX × $0.0085.
- revisor-dinero (Fase 1, 2026-11-30): "Subir con el interruptor apagado o en lista; no 'all' sin arreglar 1 y 2".
  Arreglado: (1) la IP sale de la ÚLTIMA de X-Forwarded-For (la agrega Railway; el dominio va directo a Railway,
  sin Cloudflare) + tope propio de 150 números nuevos al día (`OTP_NEW_NUMBERS_DAILY_MAX`) para que los clientes
  existentes siempre tengan cupo; (2) números nuevos solo +52; (3) con la IP al tope, la misma respuesta para clientes
  y no clientes; (4) SADD y luego contar (sin pasarse con peticiones simultáneas); (5) el nombre se guarda sin links
  ni @ (sale en el aviso al dueño). Pruebas: `TestOpenAbuse`, `test_caso5_name_without_links`.
- Fase 2 AHORRA WhatsApps del central (hoy los paga IaRadio). Riesgo: notificación aceptada pero el dueño la tiene
  silenciada → no se entera de un pedido. Mitigación: aviso de prueba y el pedido sigue visible en el panel.
- iPhone: notificaciones solo con la app agregada a la pantalla de inicio (caso 8 / caso 11 cae a WhatsApp).
- Producción sin staging: todo detrás de interruptores apagados.
- Fase 2 toca la base (tabla nueva) y los workers (avisos salen desde tareas) → migración + deploy de web, worker y beat.

## Plan técnico
Fase 1 (web):
- `backend/app/config.py`: `CUSTOMER_ACCOUNT_OPEN` = "" (apagado) | "all" | lista de teléfonos;
  `OTP_NEW_NUMBERS_PER_IP_DAILY` = 5.
- `backend/app/api/v1/customer_account.py`: `/code` manda código a números nuevos si está abierto para ese número,
  con tope por IP en Redis; `/connect` acepta `name` (solo si no lo conocen); `/status` dice si está abierto.
- `frontend/src/pages/MyAccountPage.tsx`: botón "Pegar código" (lee portapapeles, extrae 6 dígitos; también al pegar
  en el campo), pregunta de nombre antes del primer `connect`, estado vacío con "Descubrir negocios".
- Reusar el mismo "Pegar código" en `JoinPage.tsx` y `OnboardingFlow.tsx` (componente compartido).

Fase 2 (base + worker):
- Migración `0078_owner_push_subscriptions` (tabla nueva, no toca datos; bajar = borrar la tabla) — skill `migracion`.
- `backend/app/models/owner_push_subscription.py`; `web_push.push_to_owner(db, advertiser_id, ...)` reusando `_send_one`.
- `backend/app/api/v1/owner_push.py`: `GET /me/push` (llave pública + estado), `POST subscribe|unsubscribe|test`.
- `backend/app/config.py`: `OWNER_PUSH_ENABLED` = "" | "all" | lista de correos.
- `owner_notify.notify_owner` y `owner_alerts._send`: notificación primero; WhatsApp solo si nadie la aceptó.
  Se les pasa título y link (`/app/orders`, `/app/appointments`, `/app/inbox`).
- `frontend/public/app-sw.js` (alcance `/app/`), `frontend/src/components/OwnerPushCard.tsx` en el Inicio del panel.

## Cómo se trabaja (skills y reglas)
- Pruebas: una por caso; backend con `scripts/test_local.sh` (Postgres y Redis reales en Docker, Meta simulado);
  frontend con tsc, eslint y vitest. E2E local con navegador real (receta en memoria "Correr la app en local") para
  pegar código, nombre y notificación del dueño.
- `revisor-dinero` antes de subir cada fase (Fase 1 manda códigos que Meta cobra; Fase 2 cambia cuándo sale el
  WhatsApp del central).
- `cliente-simulado` en Fase 1: cliente nuevo entra por Descubrir y hace un pedido.
- `migracion` en Fase 2; `deploy` en cada fase (web; y web+worker+beat en Fase 2); `revisar-prod` después.
- Interruptores en Railway los pone el dueño; nada contra producción desde local; `git add` por nombre (repo público).

## Prueba real (la hace el dueño)
Se escribe al terminar cada fase, siguiendo `references/prueba-real.md`.
