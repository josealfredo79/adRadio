# Contacto "proveedor": el bot no se mete

Fecha: 2026-12-08 · Estado: construida

## Qué y para quién
El dueño (sobre todo con su WhatsApp Business conectado) platica con su proveedor, familia o amigos desde el mismo
número que atiende el bot. Hoy el bot les contestaría como a clientes y les mandaría promos. Con esto el dueño
marca "🚚 Es mi proveedor" y el bot nunca le contesta ni le manda nada; los mensajes siguen en el Inbox.

## Decisiones del dueño
- Qué quiere con el proveedor → platicar con él sin que el bot se meta (no pedidos automáticos).
- Dónde se marca → botón en la plática del Inbox y también en Contactos; se puede quitar igual.
- Si el dueño escribe PRIMERO desde su celular a un número nuevo → preguntarle con botón; mientras no conteste, el bot
  no le contesta a ese número.
- Si el proveedor escribe y el dueño no tiene su app conectada → avisarle por WhatsApp como los pedidos (mismo canal y
  tope diario).

## Casos (cada uno lleva su prueba)
1. Si un contacto está marcado como proveedor y escribe por WhatsApp, entonces el bot no contesta y el mensaje aparece
   en el Inbox. — prueba: `test_caso1_y_5_proveedor_o_por_confirmar_escribe_y_el_bot_no_contesta` ✅
2. Si el dueño toca "🚚 Es mi proveedor" en la plática del Inbox, entonces queda marcado; si toca "Es cliente",
   el bot vuelve a atenderlo. — prueba: `test_caso2_y_3_marcar_proveedor_y_volver_a_cliente`, SupplierBar.test.tsx caso 2 ✅
3. Si el dueño edita el contacto en Contactos, entonces puede marcarlo o desmarcarlo como proveedor. — prueba: `test_caso3_solo_acepta_proveedor_o_cliente`, SupplierBar.test.tsx caso 3 ✅
4. Si se manda una promo/campaña o corre el seguimiento automático, entonces los proveedores no la reciben ni cuentan. — prueba: `test_caso4_promo_no_va_a_proveedores_ni_por_confirmar`, `test_caso4_seguimiento_no_le_escribe_a_un_proveedor` ✅
5. Si, con su WhatsApp Business conectado, el dueño le escribe primero a un número que no estaba en sus contactos,
   entonces ese contacto queda "por confirmar": el bot no le contesta, ni le llegan promos, y en su plática del Inbox
   sale "¿Es tu proveedor o alguien personal? El bot no le contestará" con "Sí, no es cliente" / "Es cliente". — prueba: `test_caso5_dueno_escribe_primero_a_numero_nuevo_queda_por_confirmar`, SupplierBar.test.tsx caso 5 ✅
6. Si el contacto ya existía (era cliente) y el dueño le escribe desde su celular, entonces no cambia nada (sigue la
   regla de hoy: el bot se calla 30 min). — prueba: `test_caso6_si_ya_era_cliente_no_cambia` ✅
7. Si un proveedor escribe y el dueño NO tiene su app conectada, entonces le llega un aviso "🚚 <nombre> te escribió:
   <mensaje>" por el mismo canal que los pedidos, máximo uno por proveedor cada hora. — prueba: `test_caso7_sin_app_conectada_avisa_una_vez_por_hora`, `test_caso7_sin_redis_no_avisa`, `test_caso7_avisos_de_proveedor_tienen_tope_propio_y_no_bloquean_pedidos` ✅
8. Si el dueño SÍ tiene su app conectada, entonces no se manda aviso (ya lo ve en su celular). — prueba: `test_caso8_con_app_conectada_o_por_confirmar_no_avisa` ✅

## Fuera de alcance
- Chat web (`/sitio`, `/mi`): un proveedor casi nunca entra por ahí; no se cambia.
- Contactos que llegan con el historial de 6 meses al conectar: entran como clientes, como hoy.
- Que el bot le haga pedidos al proveedor, o directorio de proveedores entre negocios IaRadio.

## Riesgos y costos
- Aviso del caso 7: si no hay ventana de 24 h va por plantilla `aviso_dueno` del central (centavos), con el tope
  diario de `owner_notify` + candado de 1 h por proveedor. Lo revisa `revisor-dinero`.
- Riesgo del caso 5: si el número nuevo era un cliente al que el dueño escribió primero, el bot no lo atiende hasta que
  el dueño toque "Es cliente". Por eso el botón sale en la plática.
- Migración aditiva: `contacts.contact_role` (texto, nullable). Deploy web + worker.

## Plan técnico
- Migración 0079 + `Contact.contact_role`: `NULL` = cliente, `supplier`, `ask` (por confirmar).
- `inbound_pipeline.py`: junto al "bot en pausa", si `contact_role` no es NULL → guardar en Inbox, no contestar, y
  caso 7 (aviso con candado Redis).
- `coexistence_service._contact`: cuando el eco crea el contacto → `contact_role="ask"`.
- `campaign_reach.recipients_query` y `followup_service`: excluir `contact_role` no NULL.
- API: `contact_role` en `ContactUpdate`/salida (valores `supplier`, `ask`, NULL) y en la plática del Inbox.
- Frontend: barra en la plática del Inbox (botón / pregunta del caso 5) y casilla en editar contacto.

## Prueba real (la hace el dueño)
1. Con CityCell: desde otro celular (que haga de proveedor) escribe al número de CityCell → el bot contesta (es cliente).
2. En el Inbox abre esa plática y toca "🚚 Es mi proveedor".
3. Vuelve a escribir desde ese celular → el bot ya NO contesta, el mensaje sale en el Inbox y a tu WhatsApp de dueño
   llega "🚚 … te escribió".
4. Toca "Es cliente" → el bot vuelve a contestar.

## Revisión de cobros (revisor-dinero)
- Avisos de proveedor con contador propio (10/día, sin aviso de tope): no gastan el tope de pedidos y citas.
- Automatizaciones ya empezadas se cancelan si el contacto pasa a proveedor (`tasks.py`).
