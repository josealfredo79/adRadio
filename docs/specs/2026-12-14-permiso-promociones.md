# Permiso para promociones (IaRadio)

Fecha: 2026-12-14 · Estado: DESPLEGADA 5fb191a 2026-12-15 (16 casos con prueba; backend 2427 y web 349 pruebas en verde), pendiente de revisor-dinero y despliegue

## Qué y para quién
IaRadio quiere mandar promociones por WhatsApp a dueños e interesados sin que Meta castigue el número central. Para eso, **solo recibe promociones quien dijo Sí de forma explícita**, con fecha y origen guardados, y se puede salir con un botón. Primera entrega: el permiso de **IaRadio** (dueños + interesados del bot de ventas) y el envío desde el Panel Admin.

Base oficial (revisada el 14-dic-2026): el permiso debe confirmar *"that they wish to receive subsequent messages … from a particular business"* y decir el nombre del negocio; escribir primero no aparece como permiso; Meta recomienda *"separate opt-in by specific message category"*. Fuentes: developers.facebook.com/documentation/business-messaging/whatsapp/getting-opt-in y whatsappbusiness.com/policy.

## Decisiones del dueño
- Alcance → **primero lo de IaRadio**; la regla de los clientes de cada negocio va en la segunda entrega.
- Clientes que ya tienen los negocios (segunda entrega) → **pedirles el Sí**; mientras no lo den, no reciben campañas por plantilla de WhatsApp (sí avisos web).
- Bot de ventas → pregunta **después de contestar la primera duda**, una sola vez por persona.
- Dueños ya registrados → **interruptor en Configuración + el Copiloto les pregunta una vez** con botones.

## Casos (cada uno lleva su prueba)
**Dueños**
1. Si un dueño se da de alta en el chat sin marcar la casilla "Quiero recibir novedades y promociones de IaRadio por WhatsApp", entonces queda sin permiso para promociones y sus avisos de cuenta siguen igual. — ✅ `test_signup_chat_sin_casilla_sin_permiso`
2. Si la marca, entonces queda con permiso, con fecha y origen "alta_chat". — ✅ `test_signup_chat_con_casilla_guarda_permiso`
3. Si se registra por correo (/register) y marca la casilla, entonces queda con permiso con origen "registro". — ✅ `test_register_con_casilla_guarda_permiso`
4. Si en Configuración enciende o apaga "Novedades de IaRadio por WhatsApp", entonces se guarda con fecha y origen "configuracion". — ✅ `test_configuracion_interruptor_promos`
5. Si un dueño que nunca ha contestado (ni Sí ni No) le escribe al Copiloto, entonces, después de contestarle, el Copiloto le pregunta una sola vez "¿Te aviso por aquí de novedades y promociones de IaRadio?" con botones "Sí, avísame" y "No, gracias". — ✅ `test_copiloto_pregunta_una_vez`
6. Si toca "Sí, avísame", entonces queda con permiso (origen "copiloto") y recibe un "Listo" corto; si toca "No, gracias", entonces queda sin permiso y no se le vuelve a preguntar. El botón no le llega al Copiloto como pregunta. — ✅ `test_copiloto_botones_si_no`
7. Si el dueño ya respondió por cualquier vía (casilla, interruptor o botones), entonces el Copiloto no le pregunta. — ✅ `test_copiloto_no_pregunta_si_ya_respondio`

**Interesados (bot de ventas en el número central)**
8. Si alguien que no es dueño ni cliente le escribe al central y el bot de ventas le contesta su primera duda, entonces enseguida le llega la pregunta con botones "Sí, avísame" / "No, gracias", una sola vez por persona. — ✅ `test_bot_ventas_pregunta_tras_primera_duda`
9. Si toca Sí, entonces queda con permiso (origen "bot_ventas"); si toca No, entonces no se le vuelve a preguntar. Los botones no le llegan al bot como pregunta. — ✅ `test_bot_ventas_botones_si_no`
10. Si escribe BAJA (ya existe), entonces queda dado de baja y sin permiso para promociones. — ✅ `test_baja_quita_permiso_promos`

**Promociones desde el Panel Admin**
11. Si el admin abre "Promociones de IaRadio", entonces ve cuántos dueños y cuántos interesados tienen permiso, el costo estimado ($0.73 por mensaje) y las plantillas de Marketing aprobadas en Meta para elegir. — ✅ `test_admin_promos_resumen`
12. Si manda una promoción, entonces solo llega a quien tiene Sí, no está dado de baja y no recibió otra promoción de IaRadio en los últimos 7 días. — ✅ `test_promo_solo_a_quien_dijo_si`
13. Si alguien está registrado o escribió antes pero no dijo Sí, entonces no recibe la promoción. — ✅ `test_promo_no_llega_sin_permiso`
14. Si toca "Ya no quiero" en la promoción, entonces queda sin permiso al momento, recibe una confirmación corta y no le llegan más promociones. — ✅ `test_boton_ya_no_quiero`
15. Si el interruptor general está apagado, entonces el Panel no deja mandar. — ✅ `test_promos_apagado_no_manda`
16. Si un envío pasa del tope diario (empieza en 100 personas), entonces los demás quedan para el día siguiente; si Meta rechaza la plantilla, entonces el envío se detiene, el Panel lo dice y no se reintenta en bucle (no hay cobro doble). — ✅ `test_promo_tope_diario_y_error_meta`

## Fuera de alcance
- **Segunda entrega:** pedir el Sí a los clientes de cada negocio y cambiar la regla "contestó una vez = permiso" (`inbound_pipeline.py:903`) por "tocó Sí" para campañas por plantilla.
- Crear la plantilla de promoción en Meta: la hace el dueño en el Administrador de WhatsApp (categoría Marketing, con botón rápido "Ya no quiero"). Aquí van los pasos.
- Promociones por texto libre, SMS o correo. Solo plantillas aprobadas.
- Campañas de varios pasos o programadas.

## Riesgos y costos
- **Cada promoción cuesta $0.73 MXN por persona y la paga IaRadio.** Hace falta método de pago en el Billing Hub de Meta.
- **Calidad del número central** (avisos a todos los dueños, códigos y Copiloto): por eso hay tope diario, máximo una por semana por persona, botón para salir y un interruptor general **apagado** al subir.
- La plantilla de Marketing debe estar aprobada por Meta antes de mandar.
- Cambio en la base: columnas nuevas, opcionales y reversibles (skill `migracion`). No se borra nada.
- Toca workers de Celery (el envío): se despliegan web, worker y beat juntos.
- El aviso de privacidad debe decir que las promociones solo llegan con permiso (LFPDPPP).
- Revisión de `revisor-dinero` (mensajes que Meta cobra) antes de entregar.

## Plan técnico
- Migración `0080`: `users` y `contacts` ganan `promo_consent` ('yes'/'no'/null), `promo_consent_at`, `promo_consent_source`, `promo_asked_at` y `last_promo_at`.
- `services/promo_consent.py` (nuevo): guardar permiso (dueño o contacto), "¿hay que preguntar?", ids de los botones (`promo_yes`, `promo_no`, `promo_stop`).
- `api/v1/owner_whatsapp_auth.py` (`/signup`) y `api/v1/auth.py` (`/register`): aceptan `promos: bool`.
- `api/v1/profile.py`: leer y cambiar el interruptor.
- `api/v1/webhooks_pkg/meta_incoming.py`: en el central, atrapar los botones de permiso y "Ya no quiero" (mensajes `interactive` y `button`) antes del Copiloto o del bot de ventas; después de contestar, preguntar una sola vez (con `send_platform_buttons`, que ya existe).
- `services/platform_whatsapp.py`: `send_platform_template(to, nombre, variables)` para la promoción.
- `services/iaradio_promos.py` + tarea de Celery: armar la lista (Sí, sin baja, 7 días, tope diario), mandar, guardar `last_promo_at` y detenerse al primer rechazo de plantilla.
- `api/v1/admin.py`: resumen, plantillas aprobadas (con `meta_templates.list_templates`) y botón de enviar (solo admins).
- `config.py`: `IARADIO_PROMOS_ENABLED=False` y `IARADIO_PROMO_DAILY_CAP=100`.
- Frontend: casilla en `OnboardingFlow.tsx` y en `RegisterPage.tsx` (sin marcar), interruptor en `SettingsPage.tsx`, tarjeta nueva en el Panel Admin y una línea en `PrivacyPage.tsx`.

## Prueba real (la hace el dueño)
1. En Meta (Administrador de WhatsApp), crear la plantilla de Marketing de IaRadio con el botón rápido "Ya no quiero" y esperar a que la aprueben.
2. Con tu WhatsApp personal (eres dueño), escríbele al Copiloto: debe preguntarte una vez por las novedades. Toca "Sí, avísame".
3. Desde otro celular que no sea dueño, escríbele al central una pregunta de IaRadio: después de la respuesta debe llegar la pregunta con botones.
4. Encender el interruptor general en Railway y, desde el Panel Admin, mandar la promoción: debe llegar solo a los que tocaron Sí.
5. Tocar "Ya no quiero" en la promoción: debe llegar la confirmación y, en el Panel, bajar en uno la cuenta de personas con permiso.

## Resultado (2026-12-15)
- Backend: `backend/tests/test_promo_consent.py` (20 pruebas: los 16 casos + no preguntar a baja/proveedor, plantilla no aprobada, rutas del Panel, el botón no llega al Copiloto).
- Web: `frontend/src/__tests__/PromoConsent.test.tsx` (registro, interruptor, tarjeta del Panel apagada/con error).
- Decisión al construir: la casilla sin marcar NO cuenta como "No": el Copiloto le pregunta una vez después.
- Solo se aceptan plantillas de Marketing aprobadas **sin variables**; se manda de 10 am a 7 pm (México).
