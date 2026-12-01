# El Copiloto deja listo el negocio (guía tras el alta + link y QR)

Fecha: 2026-11-30 · Estado: construida (2026-11-30)

## Qué y para quién
Para el dueño recién dado de alta: que su negocio quede vendiendo en minutos platicando con el Copiloto y tocando
botones, sin buscar pantallas. guetabingui e INVE se dieron de alta y se quedaron sin horario, ubicación ni pagos.
Parte de "IaRadio como app propia" (docs/specs/2026-11-30-iaradio-app-propia.md).

## Lo que ya existe (se reusa)
- Copiloto flotante en todo el panel (`OwnerAssistant.tsx`) con confirmación "¿Lo hago?" firmada.
- Herramientas que guardan todo lo necesario: `create_product`, `update_business_hours`, `update_bot_info`
  (dirección, ciudad, formas de pago), `set_home_delivery`, `open_page_builder`.
- `get_bot_status` ya calcula qué le falta al bot (pero solo si el dueño pregunta).
- Cartel QR de mostrador (`CounterQrCard.tsx`, hoy escondido en Configuración).

## Decisiones del dueño
- Link para clientes → link de su página (`/sitio/<slug>`, ver y platicar sin registrarse) + cartel QR de mostrador.
- Dónde guía → solo en el panel web (sin mensajes de Meta).
- "Listo" = 5 cosas: al menos 1 producto con precio, horario, ubicación, formas de pago, y si entrega a domicilio.

## Pantallas
```
┌ Copiloto (se abre solo) ───────────────────┐   ┌ al terminar ───────────────────────────┐
│ ¡Hola, Tacos El Primo! Tu negocio ya       │   │ 🎉 ¡Tu negocio está listo!             │
│ atiende en tu página. Para que tu bot      │   │ Compártelo para que te escriban:       │
│ venda bien te faltan 3 cosas:   ▓▓░░░ 2/5  │   │ ┌────────────────────────────────────┐ │
│ [🕒 Mi horario]  [💳 Formas de pago]       │   │ │ iaradio.online/sitio/tacos-primo   │ │
│ [🏠 ¿Entregas a domicilio?]                │   │ │ [📋 Copiar] [📤 Compartir]          │ │
└────────────────────────────────────────────┘   │ │ ▦ QR  [⬇️ Descargar] [🖨️ Imprimir]  │ │
 🕒 → [Lun a Sáb 9 a 7] [Lun a Vie 9 a 6]         │ └────────────────────────────────────┘ │
      [Todos los días 8 a 9] [Otro, te lo digo]   └────────────────────────────────────────┘
 💳 → [✓ Efectivo] [Transferencia] [Tarjeta] [Listo]
 🏠 → [Sí, entrego] [Solo para recoger]
```

## Casos (cada uno lleva su prueba)
1. Si el dueño abre su panel y a su negocio le falta alguna de las 5 cosas, entonces el Copiloto se abre solo con
   "Para que tu bot venda bien te faltan N cosas", la barrita "X de 5" y un botón por cada cosa que falta. — prueba: `test_caso1_*` (3, backend) + `caso 1: opens by itself…` ✅
2. Si el dueño cierra el Copiloto, entonces ese día ya no se abre solo (sigue el botón flotante de siempre). — prueba: `caso 2: closing it means no auto-open again today` ✅
3. Si el negocio ya tiene las 5, entonces el Copiloto no se abre solo ni muestra la lista. — prueba: `test_caso3_complete_business_is_ready` + `caso 3: a ready business is not interrupted` ✅
4. Si toca "🛍️ Agregar un producto", entonces el Copiloto le pide nombre y precio (y foto si quiere), lo guarda
   tras "Sí, hazlo" y la lista se actualiza. — prueba: `caso 4: producto abre la plática…`; IA real: pide nombre y precio ✅
5. Si toca "🕒 Mi horario" y luego un horario común, entonces el Copiloto le propone ese horario con "¿Lo hago?";
   con "Otro, te lo digo" se lo pregunta. — prueba: `caso 5: un horario común…`; IA real → update_business_hours ✅
6. Si toca "📍 Mi ubicación", entonces el Copiloto le pregunta la dirección y la guarda tras confirmar. — prueba: `caso 6: ubicación…`; IA real: pregunta la dirección ✅
7. Si toca "💳 Formas de pago", marca las que acepta y toca "Listo", entonces el Copiloto le propone guardar esas
   formas de pago. — prueba: `caso 7: formas de pago…`; IA real → update_bot_info(payment_methods) ✅
8. Si toca "🏠 ¿Entregas a domicilio?" y "Sí, entrego" o "Solo para recoger", entonces el Copiloto le propone ese
   cambio. — prueba: `caso 8: domicilio…`; IA real → set_home_delivery(true/false) ✅
9. Si con un cambio se completan las 5, entonces el Copiloto dice "🎉 ¡Tu negocio está listo!" y muestra la tarjeta
   de link y QR. — prueba: `caso 9: completing the last one congratulates…` ✅
10. Si el dueño pide "mi link", "mi QR", "¿cómo me encuentran mis clientes?" o similar, entonces el Copiloto muestra
    la tarjeta: link de su página con Copiar y Compartir, y el cartel QR con Descargar e Imprimir. — prueba: `test_caso10_*` (2) + `caso 10: asking for the link shows the card…`; IA real 3/3 → get_share_links ✅
11. Si todavía no tiene página publicada, entonces en lugar del link le ofrece armarla. — prueba: `test_caso11_without_page_there_is_no_link` + `caso 11: …offers to build one` ✅
12. El Copiloto nunca inventa un link: la tarjeta sale de los datos del negocio, no del texto de la IA. — prueba: `test_caso12_the_tool_returns_the_card_data_not_ai_text`; IA real sin "http" en su texto ✅

- Prueba con IA real (scratchpad probar_copiloto_guia.py, 2026-11-30): 10/10, todas respondidas por Gemini (en local
  la llave de Groq puede estar vieja); en producción contesta primero Groq → revisar en la prueba real.
- Por WhatsApp el Copiloto NO tiene get_share_links (no hay tarjeta): ahí el link lo da open_page_builder.

## Fuera de alcance
- Guía por WhatsApp del número central.
- Activar avisos desde el chat (va con la Fase 2 de la app propia).
- Botón para conectar WhatsApp propio.
- Ubicación con mapa o GPS (la escribe o la dice).
- Documentos de conocimiento.

## Riesgos y costos
- Sin mensajes de Meta, sin base nueva, sin worker: solo web.
- Cada paso usa el Copiloto (IA de la cadena gratis), con el tope diario que ya existe.
- Abrirse solo puede molestar → una vez al día y nunca si ya está listo.
- Cambia el prompt del Copiloto (nueva herramienta de link/QR) → prueba con IA real (`probar_ia.py`).

## Plan técnico
- `backend/app/services/setup_checklist.py`: `checklist(db, user)` → 5 pasos `{key, label, done}` (productos con
  precio, `business_hours`, dirección/ciudad y formas de pago de `instructions_info`, `delivers_home is not None`).
- `GET /me/setup-checklist` (junto a las rutas del Copiloto).
- `copilot_business_tools.py`: herramienta de lectura `get_share_links` → `{has_page, page_url, join_url}` desde
  `slug`; regla en el prompt del Copiloto para link/QR.
- `frontend/src/components/SetupGuide.tsx`: lista con barrita y botones; botones por paso (horarios comunes, pagos
  para marcar, sí/no domicilio) que mandan el texto al Copiloto; se refresca tras cada acción.
- `frontend/src/components/ShareCard.tsx`: link (Copiar / Compartir con `navigator.share`) + QR (Descargar /
  Imprimir), sacando de `CounterQrCard.tsx` el dibujo del cartel a `lib/` para no repetirlo.
- `OwnerAssistant.tsx`: abrirse solo (una vez al día, si falta algo), pintar `SetupGuide` y la tarjeta cuando la acción
  es `get_share_links` o al completar el 5/5.

## Prueba real (la hace el dueño)
Se escribe al terminar, siguiendo `references/prueba-real.md` (con una cuenta nueva dada de alta desde la landing).
