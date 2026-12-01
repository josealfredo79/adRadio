# El robot-radio reemplaza a la mascota redonda en todos lados

Fecha: 2026-12-01 · Estado: REVERTIDA 2026-12-01 (el dueño prefirió la mascota 3D; se quedan el logo, la imagen de compartir y el volante)

## Qué y para quién
IaRadio ya tiene su personaje oficial: el robot-radio (cabeza, bocina, ojo-dial, antena naranja) con 4
expresiones. Hoy conviven dos personajes: el robot (logo y Copiloto) y la mascota redonda vieja
("radiecito"). Esto deja uno solo, el robot, en la portada, el panel, la página de cada negocio, la app
de los clientes (/mi) y el volante. Para el dueño de IaRadio (marca reconocible) y para los clientes
finales (el asistente del negocio se ve igual en todos lados).

## Decisiones del dueño
- ¿Cómo va el robot en la página de cada negocio? → Robot con la cabeza del color del negocio (misma forma).
- ¿Qué pasa con la prueba A/B de la mascota (3D vs fija)? → Terminarla: todos ven el robot animado; los
  resultados que ya hay se quedan en el panel admin.
- ¿Volante? → Rehacerlo con el robot y "Desde $449/mes" (plan Arranque) + 15 días gratis.

## Casos (cada uno lleva su prueba)
1. Si el robot está en reposo, entonces se ve "Contento" y flota suave. — prueba: `robot_reposo_es_contento` ✅
2. Si el asistente está pensando o no entendió, entonces se ve "Pensando" (aguja vertical, boca recta) y la
   aguja se mueve como cargando. — prueba: `robot_pensando` ✅
3. Si el asistente habla con voz, entonces se ve "Al aire" (ondas en la antena) y la boca se abre y cierra
   siguiendo el volumen real de la voz. — prueba: `robot_habla_mueve_boca_con_la_voz` ✅
4. Si habla pero no hay medidor de volumen, entonces la boca se mueve sola (no se queda quieta). —
   prueba: `robot_habla_sin_medidor_anima_boca` ✅
5. Si el asistente escucha al micrófono, entonces las ondas de la antena crecen con el volumen de quien
   habla. — prueba: `robot_escucha_ondas_con_volumen` ✅
6. Si algo salió bien ("feliz"), entonces el robot guiña. — prueba: `robot_feliz_guina` ✅
7. Si el robot va en la página de un negocio, entonces la cabeza toma el color del negocio, la antena sigue
   naranja, y los ojos y la boca se ven (oscuros en colores claros, blancos en colores oscuros). —
   prueba: `robot_color_del_negocio_con_contraste` ✅
8. Si un visitante abre la página de un negocio, entonces ya no se le sortea variante ni se cuentan eventos
   de la prueba A/B. — prueba: `sitio_sin_prueba_ab_mascota` ✅
9. En la portada (personaje junto al título, demo de voz "mascota", chat de ventas y alta), el panel
   (tarjeta "Hablar", /app/hablar, modo voz del Copiloto) y el chat de los negocios (/sitio, /mi, tarjeta
   /c/), sale el robot y ya no la mascota redonda. — prueba: `ya_no_queda_mascota_vieja` ✅ (ningún archivo
   usa MascotSmart, MascotStatic ni Mascot3D)
10. Si el visitante pidió menos movimiento en su teléfono, entonces el robot no flota ni mueve la aguja
    (la boca sí sigue la voz). — prueba: `robot_respeta_menos_movimiento` ✅ (CSS)
11. El volante dice "Desde $449/mes", "15 días gratis" y trae el robot. — revisión visual del PNG ✅

## Fuera de alcance
- Las caras humanas de la demo de voz ("puntos" y "cabeza 3D") se quedan: son otra cosa, no la mascota.
- El panel admin con resultados de la prueba A/B y el endpoint del backend no se tocan (solo se deja de
  mandar datos).
- No se cambian colores de la portada, textos ni el diseño de las páginas de los negocios.
- No hay animaciones nuevas más allá de las 4 expresiones de la marca.

## Riesgos y costos
- Sin costo de Meta ni de IA. Solo frontend: un push redepliega web (worker y beat no cambian).
- Las páginas de los negocios tienen clientes reales: el robot reemplaza al botón del chat; si algo falla
  ahí, el cliente no puede abrir el chat. Se prueba en navegador antes de subir.
- Se borran componentes que quedan sin uso (Mascot3D, MascotSmart, MascotStatic, lib/mascotAb.ts): la
  página pesa menos.

## Plan técnico
- `frontend/src/components/RobotGlyph.tsx` (nuevo): la geometría del robot una sola vez (expresión,
  color de cabeza, color de rasgos, ondas). `BrandMark` lo usa.
- `frontend/src/components/RobotFace.tsx` (nuevo): el robot vivo. Recibe el mismo `mood` de antes
  (idle/listening/thinking/speaking/happy/confused), `volume`, `getLevel`, `size`, `color`.
  idle→contento, happy→guiño, thinking/confused→pensando, speaking→al aire con boca por volumen
  (requestAnimationFrame, sin re-render), listening→contento con ondas según el micrófono.
  Contraste: rasgos oscuros o blancos según el color de la cabeza.
- Reemplazos: `HeroSection`, `VoiceDemoSection` (opción mascota), `ChatWidget`, `LandingSignup`,
  `DashboardPage`, `VoiceSetupPage`, `OwnerAssistant` (modo voz), `AgentChat`, `PublicSitePage`
  (botón del chat, sin A/B).
- Borrar `Mascot3D`, `MascotSmart`, `MascotStatic`, `lib/mascotAb.ts`; quitar `mascot3d`/`onEvent` de
  `AgentChat` si quedan sin uso.
- `scripts/flyer_iaradio.html` + `flyer_iaradio.png` nuevos; se quita `scripts/generate_flyer.py` (dibujaba
  el diseño viejo con $499).

## Prueba real (la hace el dueño)
1. En tu celular abre www.iaradio.online: junto al título y en el chat de ventas (abajo a la derecha) debe
   salir el robot verde.
2. Abre www.iaradio.online/sitio/citycell: el botón del chat es el robot morado (color de CityCell).
   Tócalo y escribe "hola": mientras contesta, el robot de arriba pone cara de "Pensando".
3. En tu panel, toca el robot del Copiloto y usa el micrófono: mientras te contesta con voz, la boca del
   robot se mueve con la voz.

## Resultado (2026-12-01)
- Pruebas en `frontend/src/__tests__/RobotFace.test.tsx` (10). Frontend completo: 310/310, tsc y build OK.
- Revisado en navegador con datos públicos de producción (sin mandar nada): portada (robot junto al
  título y botón del chat de ventas), /sitio/citycell (botón del chat y cabecera en morado CityCell),
  sin errores de JavaScript. Galería de las 6 expresiones con 5 colores: rasgos siempre visibles.
- Nota: la demo de voz (`VoiceDemoSection`) ya no está montada en la portada (“Pruébalo” abre el chat);
  se cambió igual por consistencia. `/app/hablar` y el modo voz del Copiloto se cubren con sus pruebas
  (no se vieron en navegador: requieren sesión).
