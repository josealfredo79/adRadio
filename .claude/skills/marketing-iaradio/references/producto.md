# Lo que IaRadio hace hoy (para no prometer de más)

**Revisado en el código el 14 de diciembre de 2026.** Fuente de verdad de los precios: `backend/app/core/plans.py` (espejo en `frontend/src/lib/plans.ts`). Si cambian, actualiza esta nota.

## Promesa
Un asistente con IA que atiende a los clientes del negocio **en su página web y por WhatsApp**, con sus precios, su catálogo y su horario. Toma pedidos, agenda citas, avisa al dueño lo importante y le pregunta lo que no sabe. El dueño lo configura platicando, por voz o por escrito.

## Precios (MXN al mes; los cargos de Meta van aparte)
| Plan | Precio | Conversaciones del bot | Envíos por WhatsApp | Usuarios |
|---|---|---|---|---|
| Arranque | $449 | 300 | 150 | 1 |
| Negocio (el más popular) | $899 | 1,000 | 500 | 2 |
| Crecimiento | $1,799 | 3,000 | 1,500 | 5 |
| Empresa | desde $4,999 (se cotiza) | sin límite | 5,000 | sin límite |

- **Prueba de 15 días sin tarjeta** (300 conversaciones, 50 envíos). Avisa a 3 días y a 1 día de que termine. Si el negocio lo usó, se alarga 5 días, una vez. Si no lo usó, queda en pausa sin borrar nada.
- **Fundadores:** Arranque $319 y Negocio $629, solo pago mensual, **25 lugares** contados en la base de datos (`GET /founder-status` es público y dice cuántos quedan). La portada lo muestra y se esconde cuando se acaban.
- **Pago anual:** 12 meses al precio de 10.
- **Se paga solo con tarjeta** (Stripe, `payment_method_types=["card"]`): no hay OXXO ni transferencia. Puede frenar el pago de negocios chicos.
- **Paquetes extra:** 500 conversaciones por $149 y 500 envíos por $99.
- **Si se pasa de su cuota, el bot no se apaga:** sigue contestando en modo económico.
- **Referidos:** quien recomienda y quien llega reciben 1 mes gratis cuando el nuevo paga. Solo cuenta con el registro web por correo (`/register?ref=CODIGO`), todavía no con el alta en el chat.

## Sí existe (encendido en producción)
- Página del negocio `/sitio/<slug>` con chat, catálogo con fotos, botones y agente con herramientas.
- Citas, pedidos, entrega a domicilio (si el dueño la activa), tarjeta de lealtad (si pone premio) y cupones.
- Portal del cliente, `/mi` y el **QR de mostrador** (encendidos desde oct-2026).
- Avisos al celular del cliente (web push), "🔔 Avísame" y seguimiento automático a ~20 h.
- Promociones por aviso web, sin costo por mensaje. El Copiloto ayuda a crearlas.
- Avisos al dueño por WhatsApp desde el número central: pedidos, citas, preguntas y "tu prueba vence".
- "Déjame preguntarle al dueño": si el bot no sabe, pregunta, y aprende la respuesta si el dueño toca Guardar.
- Copiloto del dueño por WhatsApp con voz. Configuración por voz y mascota 3D.
- "Cobrar": registra monto + quién. **No procesa pagos ni es punto de venta.**
- Cuñas de radio con IA desde el plan Negocio (Arranque y la prueba tienen 1 de prueba).
- Conectar el WhatsApp propio del negocio: abierto a todos desde el 10-dic-2026, con guía de la mascota y coexistencia (que Meta ofrezca coexistencia en México solo se sabe al intentarlo).
- Alta en el chat de la página: el dueño cuenta su negocio, deja su WhatsApp y recibe un código. Tarda unos 10 minutos.

## NO existe o está apagado (no prometerlo)
- Alta dentro de una plática de WhatsApp: el alta es en la página.
- **Casilla de permiso** para que IaRadio le mande WhatsApp al dueño (ni en el registro ni en el alta por chat). Hay que construirla antes de mandar promociones de IaRadio a dueños.
- Mandar promociones de IaRadio a los dueños desde el Panel Admin: no hay botón ni plantilla de marketing.
- Campañas de secuencia, saga o de varios días: ocultas, no funcionan.
- Multi-número de WhatsApp.
- Enlace "¿Quieres una así?" en las páginas de los negocios: hoy solo dicen "Página hecha con IaRadio", sin enlace (`PublicSitePage.tsx`).
- Clientes que le escriben por WhatsApp a un negocio **sin número propio**: no se puede. Se le atiende en su página. Esos negocios tampoco mandan campañas por WhatsApp, solo por aviso web.
- Cambiar de plan desde el panel: se hace por correo.
- Testimonios o casos reales: todavía no hay. CityCell es un negocio **de prueba**, no un testimonio.
- Cifras de resultados (porcentajes de ventas, canje o entrega): no hay datos propios.

## Medición disponible
Panel Admin → Piloto: registrados, verificaron, en prueba, pagando, abrieron el pago y no pagaron, cancelaron, % de prueba a pago, altas por semana y uso por negocio (chats, citas, pedidos, campañas, ventas). **No mide:** el canal de alta, los referidos ni las visitas a `/sitio`.
