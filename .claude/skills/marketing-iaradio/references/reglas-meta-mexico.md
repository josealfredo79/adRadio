# Reglas de Meta, costos y ley mexicana

**Verificado el 14 de diciembre de 2026** en fuentes oficiales. Si pasan más de 3 meses, o una pieza depende de un número de aquí, vuelve a revisar la fuente.

## Permiso (opt-in): obligatorio
- Política de WhatsApp Business: *"You may only contact people on WhatsApp if: (a) they have given you their mobile phone number or username; and (b) you have received opt-in permission from the recipient"*. Fuente: https://whatsappbusiness.com/policy/ (business.whatsapp.com/policy redirige ahí).
- El permiso debe confirmar *"that they wish to receive subsequent messages or calls from a particular business"* y *"clearly state the business's name"*. Puede ser general, no solo para WhatsApp. Ejemplos oficiales: SMS, sitio web, teléfono (IVR), en persona o en papel; *"It is up to businesses to determine the method of opt-in"*. Fuente: https://developers.facebook.com/documentation/business-messaging/whatsapp/getting-opt-in
- **Que la persona escriba primero NO aparece como permiso** en la página oficial ni en la política (revisado el 14-dic-2026): solo abre la ventana de 24 h. Para promociones después, pide el permiso explícito.
- Meta recomienda *"Obtaining separate opt-in by specific message category"* (avisos de cuenta por un lado, promociones por otro) para que no te bloqueen. Es recomendación, no prohibición.
- Bajas: *"You must respect all requests (either on or off WhatsApp) by a person to block, discontinue, or otherwise opt out"* y *"Do not … spam, or surprise people"*. Política actualizada el 23-sep-2026: https://whatsappbusiness.com/policy/
- **Ojo en el producto:** `inbound_pipeline.py` marca `consent_status="confirmed"` a cualquier contacto que contestó una vez, y eso le permite recibir campañas por plantilla. Es más flojo que la regla oficial (riesgo para todos los negocios y para la cuenta de IaRadio).
- Para escribir primero hay que usar una plantilla aprobada. Fuera de la ventana de 24 h solo salen plantillas. La ventana se abre o se reinicia cuando la persona escribe **o llama**.
- La política sanciona *"enviar mensajes a las personas a gran escala sin la debida autorización"*.

## Costos en México (por mensaje entregado, vigentes desde el 1-oct-2026 y sin cambio el 1-ene-2027)
| Categoría | MXN | USD |
|---|---|---|
| Marketing | $0.7298 | 0.0397 |
| Utilidad | $0.1565 | 0.0085 |
| Autenticación | $0.1565 | 0.0085 |
| Servicio (después de los 1,000 gratis al mes) | $0.1565 | 0.0085 |

- Desde el 1-oct-2026 Meta cobra las respuestas normales (servicio) **después de 1,000 al mes por número**, y las plantillas de utilidad dentro de la ventana. **Sin método de pago en el Billing Hub, los mensajes de servicio dejan de entregarse** al pasar de 1,000. El número central reparte esas 1,000 entre todos los negocios.
- La facturación en MXN existe desde el 1-ene-2026. Una vez elegida la moneda, no se puede cambiar.
- Los envíos de marketing deben pasar a la "Marketing Messages API" antes del 13-oct-2027.
- Fuente: https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing y sus archivos de tarifas.

## Anuncios clic-a-WhatsApp (ventana gratis)
- Cuando la persona escribe desde el anuncio, **en la app de Android o iPhone** (en computadora no cuenta), y el negocio contesta dentro de 24 h, se abre una ventana gratis de **hasta 7 días**. En ella son gratis los mensajes de marketing, utilidad, autenticación y servicio. Fuente: la misma página de precios, sección "free entry point window".
- Segmentación: con un pin o una dirección se puede elegir un radio de **1 a 80 km**; con una ciudad, solo de 17 a 80 km. Para una ciudad chica usa el pin. Fuente: https://developers.facebook.com/documentation/ads-commerce/marketing-api/audiences/reference/basic-targeting
- Presupuesto mínimo diario en MXN: **no verificado** en fuente oficial. Revísalo en el Administrador de anuncios.

## Límites y calidad
- Un portafolio nuevo puede escribirle primero a 250 personas distintas cada 24 h. El límite es **por portafolio** y lo comparten todos sus números. Sube a 2,000 con el negocio verificado (IaRadio ya lo está), y después a 10K, 100K e ilimitado si la calidad es alta y se usa al menos la mitad. Fuente: https://developers.facebook.com/documentation/business-messaging/whatsapp/messaging-limits
- Las plantillas de marketing tienen un tope por persona que depende de cuánto las lee (error **131049**: espera 24 h). "No me interesa" baja ese tope y "Detener" bloquea los envíos.
- Una plantilla en rojo se pausa 3 h, la segunda vez 6 h, y **la tercera se desactiva**. Las plantillas malas repetidas pueden afectar al número.

## Google Maps
- *"Customer will not export, extract, or otherwise scrape Google Maps Content for use outside the Services."* Solo se puede guardar el place_id (las coordenadas, 30 días). **Los teléfonos no.** Fuente: https://cloud.google.com/maps-platform/terms
- Usar el mapa para planear una ruta de visitas en persona sí está bien.

## Ley mexicana
- **LFPDPPP** (nueva, DOF del 20-mar-2025, reformada el 14-nov-2025). Autoridad: **Secretaría Anticorrupción y Buen Gobierno**. Cualquier uso de datos personales necesita consentimiento, que puede ser tácito si se dio el aviso de privacidad y la persona no se opone. Un uso nuevo necesita un consentimiento nuevo. **El aviso de privacidad es obligatorio** y debe decir si se usará para promociones. El teléfono del dueño es dato personal. Fuente: https://www.diputados.gob.mx/LeyesBiblio/ref/lfpdppp.htm
- **REPEP de Profeco:** cubre llamadas y SMS publicitarios. La empresa tiene 30 días para dejar de molestar a quien se inscribe. No menciona WhatsApp. La Ley Federal de Protección al Consumidor (art. 17 y 18 bis) prohíbe enviar publicidad a quien dijo que no o está inscrito, y pide nombre, domicilio y teléfono del anunciante. Fuente: https://www.gob.mx/profeco y https://www.diputados.gob.mx/LeyesBiblio/doc/LFPC.doc
- **Publicidad engañosa:** testimonios, cifras o descuentos inventados exponen a sanciones de Profeco.

## Otros
- Desde el 15-ene-2026 Meta solo permite asistentes de IA **del negocio** (no de propósito general). El bot de IaRadio debe presentarse como asistente de cada negocio.
- La app gratis de WhatsApp Business: las difusiones solo llegan a quien guardó tu número. Hay pruebas de topes mensuales reportadas por la prensa, no confirmadas por Meta.
