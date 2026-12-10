# Vigilancia y autoarreglo de IaRadio

Fecha: 2026-12-02 · Estado: aprobada · Fases A y B construidas

## Qué y para quién
Para el dueño de IaRadio: enterarse **antes que sus clientes** cuando algo se cae o está por
fallar, que lo que se puede revivir sin riesgo se reviva solo, y que los errores de código
lleguen con el arreglo ya preparado, esperando solo su OK. Hoy la única alarma es un issue en
GitHub que nadie ve.

## Decisiones del dueño
- ¿Por dónde enterarse si se cae? → **WhatsApp + correo** (el aviso sale desde GitHub, fuera de Railway).
- ¿Revivirlo solo? → **Sí, reiniciar 1 vez por caída** y avisar.
- Resumen del chequeo diario → **solo si hay algo raro**, más un "todo bien" los lunes.
- Errores de código → **preparar el arreglo y preguntarle**; nada se sube sin su OK.

## Casos (cada uno lleva su prueba)

### Fase A — Nivel 1: caídas (GitHub Actions, cada 10 min, ya existe `uptime.yml`)
1. Si el sitio o `/health/ready` fallan 3 intentos seguidos por primera vez, entonces se reinicia
   **una vez** el servicio afectado (web; worker si solo falla el worker) y se le manda al dueño
   WhatsApp y correo: qué falla, que se intentó reiniciar y la hora. — prueba: `uptime.yml` paso "Caída" (revisión línea a línea; se prueba de verdad en la primera caída) ✅
2. Si a los 10 min sigue caído, entonces **no** se reinicia otra vez ni se repite el WhatsApp;
   se vuelve a avisar solo cada hora mientras siga caído. — prueba: `uptime.yml` paso "Caída", rama de issue abierto ✅
3. Si vuelve a funcionar, entonces llega "✅ Volvió a funcionar" con cuánto duró la caída. — prueba: `uptime.yml` paso "Volvió" + simulacro ✅
4. Si el worker dejó de trabajar (no ha dado señal de vida en 15 min), entonces `/health/ready`
   lo reporta y aplica 1–3 con el worker. — prueba: `test_health_ready_reports_stale_worker`, `test_health_ready_reports_worker_that_never_started`, `test_worker_heartbeat_task_records_fresh_signal` ✅
5. Si falla el WhatsApp (Meta caído o llave vencida), entonces el correo llega igual. — prueba: `avisar.sh` contra servidor falso (WhatsApp 401 → correo igual sale; sin secretos → sale con error) ✅

### Fase B — Nivel 2: chequeo diario 8:00 am (Celery Beat, en el worker)
Construida 2026-12-10 (`backend/app/services/health_check.py`, `backend/app/core/error_counter.py`,
pruebas en `backend/tests/test_health_check.py`). Notas: el resumen va a los usuarios con rol admin
(su teléfono de Configuración); los errores se agrupan por logger + archivo:línea + tipo de error,
sin el texto del mensaje (puede traer datos de clientes); se manda una sola vez por día.
6. Si un servicio de IA (Groq, Cloudflare, Gemini, Mistral) no contesta una pregunta mínima o su
   llave no sirve, entonces aparece en el resumen con qué hacer ("cambia la llave de X en
   Railway"). — prueba: `test_daily_check_reports_dead_ai_key` ✅
7. Si quedan **menos de 2** servicios de IA funcionando, entonces es 🔴 urgente. — prueba: `test_daily_check_urgent_when_ai_chain_thin` ✅
8. Si la búsqueda (Voyage), la llave del número central de Meta o la calidad de algún número
   (amarillo/rojo) fallan, entonces aparecen en el resumen. — prueba: `test_daily_check_voyage_meta_quality` ✅
9. Si en las últimas 24 h hubo errores del sistema, entonces el resumen dice cuántos, agrupados
   por tipo (los 3 más frecuentes), **sin datos de clientes**. — prueba: `test_daily_check_groups_errors` ✅
10. Si todo está bien y no es lunes, entonces **no se manda nada**. Si es lunes, llega
    "✅ IaRadio bien esta semana" con los números de la semana. — prueba: `test_daily_check_silent_when_ok` ✅
11. Si algo falla, el resumen llega por el número central (texto libre si le escribió en 24 h;
    si no, con la plantilla de alertas). — prueba: `test_daily_check_sends_to_admin` ✅

### Fase C — Nivel 3: arreglos preparados
12. Si el chequeo diario encuentra un error de código nuevo (no uno de servicio externo), entonces
    abre un issue en GitHub "auto-arreglo" con el tipo de error y dónde pasó, **limpio de datos
    personales** (sin teléfonos, correos, nombres ni textos de clientes: el repo es público), y no
    duplica uno abierto con el mismo error. — prueba: `test_error_issue_is_scrubbed_and_deduplicated`
13. Si hay un issue "auto-arreglo" abierto, entonces un Claude programado (cada mañana, 8:30) lo
    reproduce con una prueba, prepara el arreglo en una rama y abre un PR **sin subirlo**; si no
    lo puede reproducir, comenta el issue y no inventa arreglos. — prueba: revisión del primer PR real
14. Si se abre ese PR y las pruebas de GitHub pasan, entonces le llega WhatsApp al dueño:
    "Preparé un arreglo para *X*. Para subirlo contesta: SUBIR 12". — prueba: `test_pr_notice`
15. Si el dueño contesta "SUBIR 12" desde su número de administrador, entonces se sube **solo si**
    el PR es de auto-arreglo, sus pruebas pasaron y se puede unir; luego se le confirma y el
    monitoreo de la Fase A vigila el despliegue. Cualquier otra persona o PR → se rechaza. — prueba: `test_owner_approves_fix`
16. Si contesta "NO 12", el PR se cierra y el issue queda para verlo con Claude. — prueba: `test_owner_rejects_fix`

## Fuera de alcance
- Subir arreglos **sin** el OK del dueño (no hay staging y hay clientes reales).
- Arreglar solos pagos, cuotas o bloqueos (Neon, Railway, Stripe, Meta): solo se avisan.
- Leer los registros de Railway desde la app (se cuentan los errores dentro de la app).
- Saldo/consumo de Neon y Railway (requieren llaves de sus APIs; se puede después).
- Avisos de caída a los dueños de los negocios (solo al dueño de IaRadio).

## Riesgos y costos
- **Plantilla nueva en Meta** (`alerta_iaradio`, Utilidad): la crea el dueño; si Meta la manda a
  Marketing cuesta más (~$1 MXN por aviso). Avisos esperados: pocos al mes.
- **Llaves nuevas en GitHub** (las pone el dueño, te guío): token fijo de Meta (usuario del
  sistema), número central, su WhatsApp, Resend + correo destino, token de Railway (reinicio).
  Ninguna se escribe en el chat ni en el repo.
- **Fase C**: una llave de GitHub en Railway que puede unir PRs → limitada a este repo, y la app
  solo une PRs con etiqueta `auto-arreglo`, autor permitido y pruebas en verde.
- **Repo público**: los issues son públicos → todo texto de error pasa por el limpiador del caso 12.
- Deploy: web + worker + beat (nuevas tareas de Beat).
- Reinicio automático: si la causa es Neon o un pago, reiniciar no ayuda pero no daña (1 vez por caída).

## Plan técnico
- `.github/workflows/uptime.yml`: reinicio 1 vez por caída (Railway CLI con `RAILWAY_TOKEN`),
  aviso por WhatsApp (Graph API directo, plantilla `alerta_iaradio`) y correo (Resend); avisos
  repetidos cada hora; mensaje de vuelta con duración. Estado en el issue `caida` (ya existe).
- `backend/app/main.py` `/health/ready`: agrega `worker` (señal de vida en Redis de más de 15 min).
- `backend/app/workers/tasks.py` + `celery_app.py`: `worker_heartbeat` (cada 5 min) y
  `daily_health_check` (8:00 MX = 14:00 UTC).
- `backend/app/services/health_check.py` (nuevo): pruebas mínimas de cada IA, Voyage, token y
  calidad de Meta, conteo de errores; arma el resumen; decide si mandarlo.
- `backend/app/core/error_counter.py` (nuevo): handler de logging que cuenta ERROR por firma
  (tipo + archivo:línea) en Redis por día, con el último traceback **ya limpio**.
- `backend/app/services/auto_fix.py` (nuevo, Fase C): abre/deduplica issues; "SUBIR n"/"NO n"
  desde el central (solo admin) → verifica y une/cierra el PR por API de GitHub.
- `.github/workflows/auto-fix-notice.yml` (Fase C): PR con etiqueta `auto-arreglo` y CI verde →
  WhatsApp al dueño.
- Claude programado (skill `schedule`, Fase C): instrucciones para tomar issues `auto-arreglo`.
- `docs/NUMERO_CENTRAL_IARADIO.md`: texto de la plantilla `alerta_iaradio`.

## Prueba real (la hace el dueño)
1. **Fase A:** en GitHub → Actions → Uptime → "Run workflow" con la opción *simulacro*: debe
   llegarte el WhatsApp y el correo de caída y luego el de "volvió" (sin reiniciar nada de verdad).
2. **Fase B:** al día siguiente del despliegue, 8:00 am: si OpenRouter/Anthropic siguen con llave
   muerta, debe llegarte el resumen diciéndolo. Si cambias esas llaves o las quitas, el siguiente
   lunes debe llegar "✅ IaRadio bien esta semana".
3. **Fase C:** cuando llegue el primer "Preparé un arreglo…", ábrelo con Claude para revisarlo
   juntos la primera vez y luego contesta "SUBIR n" desde tu WhatsApp.
