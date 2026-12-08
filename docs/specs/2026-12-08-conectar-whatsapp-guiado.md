# Conectar WhatsApp guiado por la mascota (su propio número)

Fecha: 2026-12-08 · Estado: construida

## Qué y para quién
Para el dueño del negocio: conectar SU WhatsApp con los menos pasos posibles, con la mascota 3D guiándolo en voz alta
paso a paso. Camino principal: su mismo número en la app WhatsApp Business (coexistencia: sigue usando su celular y el
bot contesta por el mismo número). Camino rápido: chip nuevo con código por SMS. IaRadio cuenta los días que pide Meta,
le avisa cuando ya puede conectar, lo cuida para que Meta no lo desconecte y se reconecta solo cuando Meta lo permite.
Meta no hace nada de esto: es lo que nos diferencia.

## Reglas oficiales de Meta (revisadas 2026-12-08)
- Coexistencia solo con números ya en la app **WhatsApp Business** (versión 2.24.17+). El WhatsApp normal no se puede
  sin borrar la cuenta. Fuente: developers.facebook.com/…/embedded-signup/onboarding-business-app-users
- Proveedores coinciden en **~7 días** de uso de la app antes de que Meta ofrezca la opción (el 3-nov con el chip recién
  dado de alta de CityCell Meta no la ofreció). México sí está permitido.
- Si el celular principal no abre la app en **~14 días**, Meta lo desconecta: `account_update` `PARTNER_REMOVED` con
  `disconnection_info.reason = PRIMARY_INACTIVITY`.
- Si cambia de celular, reinstala o re-registra: `ACCOUNT_OFFBOARDED`; Meta lo **reconecta solo** en minutos y manda
  `ACCOUNT_RECONNECTED` (mismo WABA). Mientras tanto no se puede enviar. Fuente: …/reconnect-offboarded-coexistence-clients
- Desde el 1-oct-2026: 1,000 respuestas gratis al mes por número, después Meta cobra cada una (el texto actual ya lo
  dice). No hace falta tarjeta para contestar (el texto actual ya lo dice).
- Hoy el código, al recibir `ACCOUNT_OFFBOARDED`, apaga el bot y **nunca lo vuelve a prender** (no maneja
  `ACCOUNT_RECONNECTED`). Se arregla aquí.

## Decisiones del dueño
- Cómo guía la mascota → paso a paso con botones, textos fijos (sin IA).
- Avisos de "ya puedes conectar", "abre tu app" y "se desconectó" → WhatsApp por el número central + panel, con tope.
- Chip nuevo → las dos opciones, primero "Con mi celular (en 7 días)", luego "Rápido hoy".
- Arranque → solo el piloto (admins + cuentas de prueba del botón de Meta); al pasar la prueba real se abre a todos.

## Casos (cada uno lleva su prueba)
1. Si un dueño del piloto sin WhatsApp conectado toca "Conectar mi WhatsApp", entonces aparece la mascota 3D grande,
   saluda en voz alta y pregunta "¿Qué WhatsApp tiene el número que quieres conectar?" con 3 botones con su ícono:
   **WhatsApp Business**, **WhatsApp normal**, **Chip nuevo sin WhatsApp**. — prueba: `caso 1: shows the 3D mascot…`, `caso 1: "Conectar mi WhatsApp" opens the mascot guide` (WhatsappGuide.test.tsx) ✅
2. En cada paso la mascota dice el texto en voz alta moviendo la boca, el mismo texto se ve en su burbuja, y abajo hay
   botones ("Ya lo hice", "Repetir", "No me sale"). Con la voz silenciada todo funciona igual leyendo. — prueba: `caso 2: every step is said out loud…`, `caso 2: with the voice muted…` ✅
3. Si elige WhatsApp Business y dice que lo usa desde hace más de una semana, entonces la mascota explica en 4 pasos lo
   que verá en Meta (entrar con Facebook, revisar datos ya llenos, elegir "conectar mi app WhatsApp Business", aceptar en
   su celular) y muestra "Abrir Meta"; mientras la ventana de Meta está abierta pone cara de pensando y dice "Aquí te
   espero". — prueba: `caso 3: Business over a week explains the 4 Meta screens…` ✅
4. Si regresa de Meta conectado, entonces la mascota se pone feliz, dice "¡Listo! Tu bot ya contesta en tu WhatsApp",
   le recuerda abrir su app al menos cada semana y muestra el botón de compartir su liga. — prueba: `caso 4: back from Meta connected…` ✅
5. Si regresa de Meta sin conectar, entonces la mascota pone cara de confundida y explica en palabras simples qué pasó
   según el error (lo cerró; Meta no ofreció conectar la app; el número ya está en otra cuenta; otro), con botones
   "Intentar otra vez" y "Pedir ayuda" (la ayuda que ya existe y cae en el Inbox de IaRadio). — prueba: `caso 5: closed Meta → confused…`, `caso 5: number taken…`, `caso 5: unknown Meta error…` ✅
6. Si elige WhatsApp normal, o WhatsApp Business con menos de una semana, entonces la mascota guía en 4 pasos cómo
   pasarse a WhatsApp Business con el mismo número sin perder sus chats; al tocar "Ya lo hice" IaRadio guarda la fecha y
   la mascota dice "Te aviso en 7 días; mientras, tu bot ya atiende en tu página y tu QR". Hay un botón "Intentar de
   todos modos" que lleva al paso de Meta. — prueba: `caso 6: normal WhatsApp → 4 steps…`, `caso 6: Business under a week…`, `test_caso6_app_started_saves_today` ✅
7. Si elige chip nuevo, entonces ve primero "Con mi celular (en 7 días)" (la guía del caso 6 con el chip) y luego
   "Rápido hoy": la mascota explica que el chip no debe tener WhatsApp, que llega un código por SMS o llamada y que las
   pláticas las verá en el Inbox de IaRadio, y abre Meta. — prueba: `caso 7: new chip offers "Con mi celular" first…` ✅
8. Si pasaron 7 días desde la fecha guardada y no ha conectado, entonces le llega un WhatsApp por el número central
   ("¡Ya puedes conectar tu WhatsApp!") con la liga, y en su panel aparece una tarjeta que abre la guía directo en el
   paso de Meta. Si no conecta, un segundo y último aviso a los 14 días. — prueba: `test_caso8_day7_and_day14_ready_notice_once_each`, `test_caso8_before_day7_no_notice`, `caso 8: "ya puedes conectar" opens the guide`, `caso 8: the notice link…` ✅
9. Si está conectado en coexistencia y en 10 días no ha mandado nada desde su app, entonces le llega por WhatsApp
   (central) y en el panel "Abre tu WhatsApp Business para que Meta no lo desconecte (con abrirlo basta)". Máximo uno
   por semana. — prueba: `test_caso9_ten_days_without_owner_messages_reminds_once_a_week`, `test_caso9_owner_echo_resets_the_clock`, `caso 9: reminds to open WhatsApp Business` ✅
10. Si Meta avisa `ACCOUNT_OFFBOARDED` (cambió de celular o reinstaló), entonces el bot deja de mandar por ese número,
    el panel dice "Tu WhatsApp se está reconectando solo" y no se manda aviso; cuando llega `ACCOUNT_RECONNECTED` vuelve
    a quedar conectado sin que el dueño haga nada. — prueba: `test_caso10_offboarded_pauses_and_reconnected_restores`, `test_caso10_reconnected_without_offboard_changes_nothing`, `casos 10 y 11` (tarjeta) ✅
11. Si Meta avisa `PARTNER_REMOVED` (por inactividad u otra razón), entonces queda desconectado, le llega por WhatsApp
    (central) y en el panel "Se desconectó tu WhatsApp" con un botón que abre la guía en el paso de Meta. — prueba: `test_caso11_partner_removed_disconnects_and_notifies`, `test_caso10_business_disconnected_from_its_app` (test_coexistence, ahora "disconnected") ✅
12. Si el dueño no está en el piloto, entonces ve todo como hoy (el botón "Quiero conectar mi WhatsApp" que pide ayuda)
    y no recibe ninguno de estos avisos. — prueba: `test_caso12_non_pilot_gets_no_notices_nor_cards`, `test_caso12_tester_email_is_pilot`, `test_caso12_app_started_refused_outside_pilot`, `caso 12` (tarjeta y botón) ✅
13. Ningún negocio recibe más de un aviso de cada tipo por semana, aunque la tarea corra varias veces. — prueba: `test_caso13_same_notice_twice_in_a_week_goes_once`, y la repetición dentro de `test_caso9_…` ✅
14. Si el dueño le pide al Copiloto conectar su WhatsApp (escrito o por voz: "¿cómo conecto mi WhatsApp?", "que el bot
    conteste en mi wasap"), entonces el Copiloto contesta con texto fijo (sin IA), se cierra y abre la guía de la mascota;
    y si su cuenta tiene la guía y no ha conectado, el Copiloto muestra el botón rápido "📲 Conectar mi WhatsApp". —
    prueba: `test_caso14_panel_and_voice_open_the_guide_without_ai`, `whatsapp guía caso 14: …` (OwnerAssistant.test.tsx, 2) ✅
15. Si se lo pide al Copiloto por WhatsApp, entonces le contesta con la liga que abre la guía. — prueba:
    `test_caso15_by_whatsapp_sends_the_link` ✅
16. Si no es del piloto, ya está conectado o pidió otra cosa ("¿cuántos clientes me escribieron por WhatsApp?"), entonces
    el Copiloto contesta con la IA como siempre. — prueba: `test_caso16_otherwise_the_ai_answers_as_always` ✅
17. Si en la guía toca "No sé cuál tengo", entonces la mascota le explica cómo distinguirlos por el ícono (globito con B =
    Business; con teléfono = normal; nunca ha tenido WhatsApp = chip nuevo) y le deja elegir. — prueba: `caso 17: "No sé
    cuál tengo"…` ✅
18. Si el dueño termina "Deja listo tu negocio" (las 5 cosas) y su cuenta tiene la guía, entonces después de la
    felicitación el Copiloto le ofrece "¿Quieres que tu bot conteste también en tu WhatsApp?" con un botón que abre la
    guía; si no la tiene, no se ofrece. La tarjeta de "5 clientes por tu página" también abre la guía. — prueba:
    `whatsapp guía caso 18: …` (SetupGuide.test.tsx, 2), `WhatsappUpgradeCard.test.tsx` (liga) ✅

## Fuera de alcance
- Número de IaRadio compartido (opción A): en pausa.
- Preguntarle a la IA dentro de la guía.
- Abrir el botón a todos (va después de la prueba real del piloto).
- Agregar WhatsApp como paso 6 de "Deja listo tu negocio" (se decidió ofrecerlo al terminar, caso 18).
- Que la mascota "vea" dentro de la ventana de Meta (Meta no lo permite).

## Riesgos y costos
- Mensajes cobrados por Meta: avisos por el central con la plantilla `aviso_dueno` (ya aprobada; unos centavos cada
  uno fuera de la ventana de 24 h). Máximo ~1 por semana por negocio y solo del piloto. Pasa por `revisor-dinero`.
- Migración nueva (0078): dos columnas opcionales en `users` (fecha en que empezó con WhatsApp Business; última vez que
  el dueño mandó algo desde su app). No borra nada.
- Tarea diaria en Celery: se despliegan web, worker y beat.
- La señal de "no ha usado su app" solo ve lo que el dueño MANDA, no si solo la abre: puede avisar de más; el texto lo
  aclara ("con abrirlo basta").
- Depende de que la app de IaRadio en Meta reciba `account_update`, `history`, `smb_app_state_sync`,
  `smb_message_echoes` (revisar con `~/adradio-ops/revisar_coexistencia.py` antes de la prueba real).

## Plan técnico
- `frontend/src/components/WhatsappGuide.tsx` (nuevo) + `frontend/src/lib/whatsappGuideScript.ts` (guion fijo por
  paso: texto, cara, botones): usa `Mascot3D` (carga diferida) y `useSpeaker`.
- `frontend/src/components/WhatsappWizard.tsx`: "Conectar mi WhatsApp" abre la guía si el botón de Meta está
  habilitado; estado "reconectando"; errores de Meta → palabras simples (`fbSdk.ts`).
- `frontend/src/pages/DashboardPage.tsx`: tarjeta "Ya puedes conectar" / "Abre tu app" / "Se desconectó".
- `backend/alembic/versions/0078_*`: `users.wa_app_since` (date), `users.wa_app_owner_seen_at` (timestamptz).
- `backend/app/api/v1/meta_whatsapp.py`: `POST /me/whatsapp-guide/app-started`; la conexión expone el aviso pendiente.
- `backend/app/services/coexistence_service.py`: los ecos actualizan `wa_app_owner_seen_at` (máx. una escritura por
  hora); `ACCOUNT_OFFBOARDED` → `reconnecting`; `ACCOUNT_RECONNECTED` → `connected`; `PARTNER_REMOVED` →
  `not_connected` + aviso.
- `backend/app/workers/` + beat: tarea diaria (9 am México) con los avisos 8 y 9, tope semanal en Redis, vía
  `owner_notify.notify_owner`.

## Prueba real (la hace el dueño)
1. Antes: correr `revisar_coexistencia.py` y que los 4 avisos digan OK; agregar el correo del negocio piloto a
   `META_EMBEDDED_SIGNUP_TEST_EMAILS` en Railway.
2. Con el dueño piloto (en la visita): Configuración → Tu WhatsApp → "Conectar mi WhatsApp". Debe salir la mascota
   hablando y las 3 opciones.
3. Si usa WhatsApp normal: seguir la guía para pasarse a WhatsApp Business; la mascota debe decir "Te aviso en 7 días".
4. Día 7: al dueño le llega el WhatsApp "¡Ya puedes conectar!"; tocar la liga, seguir la guía y aceptar en su app.
5. Debe ver la mascota feliz; un cliente le escribe a su número y el bot contesta; lo que el dueño contesta desde su
   celular aparece en el Inbox.
