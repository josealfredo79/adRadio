import type { FaceMood } from '@/components/BotFace'

// Guion fijo de la mascota para conectar el WhatsApp del dueño
// (docs/specs/2026-12-08-conectar-whatsapp-guiado.md). Sin IA: siempre dice lo
// mismo, no cuesta y no puede inventar pasos de Meta. Cada paso: lo que dice en
// voz alta, su cara, la lista que se ve y los botones.

export type GuideStep =
  | 'start' | 'bizAge' | 'metaIntro' | 'waiting' | 'done'
  | 'failCancel' | 'failTaken' | 'failOther'
  | 'switchApp' | 'scheduled' | 'chipChoice' | 'quickIntro' | 'helpSent' | 'whichApp'

export type GuideAction =
  | { go: GuideStep }
  | { do: 'openMeta' | 'appStarted' | 'help' | 'repeat' | 'close' | 'share' }

export interface GuideButton {
  label: string
  icon?: string
  action: GuideAction
  primary?: boolean
}

export interface GuideScreen {
  say: string
  mood: FaceMood
  bullets?: string[]
  buttons: GuideButton[]
}

const REPEAT: GuideButton = { label: 'Repetir', icon: '🔁', action: { do: 'repeat' } }
const HELP: GuideButton = { label: 'No me sale', icon: '🙋', action: { do: 'help' } }
const CLOSE: GuideButton = { label: 'Cerrar', action: { do: 'close' } }

export const GUIDE: Record<GuideStep, GuideScreen> = {
  start: {
    mood: 'speaking',
    say: '¡Hola! Te ayudo a conectar tu WhatsApp para que tu bot conteste ahí. Primero dime: ¿qué WhatsApp tiene el número que quieres conectar?',
    buttons: [
      { label: 'WhatsApp Business', icon: '🅱️', action: { go: 'bizAge' }, primary: true },
      { label: 'WhatsApp normal', icon: '💬', action: { go: 'switchApp' } },
      { label: 'Chip nuevo sin WhatsApp', icon: '📶', action: { go: 'chipChoice' } },
      { label: 'No sé cuál tengo', icon: '🤔', action: { go: 'whichApp' } },
    ],
  },
  whichApp: {
    mood: 'speaking',
    say: 'Fíjate en el ícono de WhatsApp en tu celular. Si el globito verde trae una letra B, es WhatsApp Business. Si trae un teléfono, es el WhatsApp normal. Y si ese número nunca ha tenido WhatsApp, es un chip nuevo.',
    bullets: [
      'Globito verde con una letra B → WhatsApp Business.',
      'Globito verde con un teléfono → WhatsApp normal.',
      'El número nunca ha tenido WhatsApp → chip nuevo.',
      'Si tienes las dos apps, elige la que usa el número de tu negocio.',
    ],
    buttons: [
      { label: 'WhatsApp Business', icon: '🅱️', action: { go: 'bizAge' }, primary: true },
      { label: 'WhatsApp normal', icon: '💬', action: { go: 'switchApp' } },
      { label: 'Chip nuevo sin WhatsApp', icon: '📶', action: { go: 'chipChoice' } },
      REPEAT,
    ],
  },
  bizAge: {
    mood: 'speaking',
    say: '¿Desde hace cuánto usas WhatsApp Business con ese número? Meta pide por lo menos una semana.',
    buttons: [
      { label: 'Más de una semana', action: { go: 'metaIntro' }, primary: true },
      { label: 'Menos de una semana', action: { do: 'appStarted' } },
    ],
  },
  metaIntro: {
    mood: 'speaking',
    say: 'Vamos a abrir una ventana de Meta. Vas a ver cuatro cosas. Uno: entra con tu Facebook. Dos: revisa tus datos, ya van llenos. Tres: elige conectar tu app WhatsApp Business. Cuatro: acepta en tu celular el aviso que te llega a WhatsApp. Si te pide tarjeta, toca Omitir.',
    bullets: [
      'Entra con tu Facebook.',
      'Revisa tus datos: ya van llenos con los de IaRadio.',
      'Elige "Conectar tu app WhatsApp Business".',
      'Acepta en tu celular el aviso que te llega a WhatsApp.',
      'Si te pide tarjeta, toca "Omitir": para contestar no se necesita.',
    ],
    buttons: [{ label: 'Abrir Meta', icon: '➡️', action: { do: 'openMeta' }, primary: true }, REPEAT, HELP],
  },
  waiting: {
    mood: 'thinking',
    say: 'Aquí te espero. Cuando termines en la ventana de Meta, regresa aquí.',
    buttons: [],
  },
  done: {
    mood: 'happy',
    say: '¡Listo! Tu bot ya contesta en tu WhatsApp. Un consejo: abre tu WhatsApp Business por lo menos una vez a la semana. Si pasan catorce días sin abrirlo, Meta lo desconecta.',
    buttons: [{ label: 'Compartir mi liga', icon: '📣', action: { do: 'share' }, primary: true }, CLOSE],
  },
  failCancel: {
    mood: 'confused',
    say: 'No se terminó la conexión. Si cerraste la ventana, intenta otra vez. Si Meta no te mostró la opción de conectar tu app WhatsApp Business, es porque tu número todavía no cumple la semana: te aviso cuando esté listo.',
    buttons: [
      { label: 'Intentar otra vez', icon: '🔄', action: { go: 'metaIntro' }, primary: true },
      { label: 'Avísame en 7 días', icon: '⏰', action: { do: 'appStarted' } },
      { label: 'Pedir ayuda', icon: '🙋', action: { do: 'help' } },
    ],
  },
  failTaken: {
    mood: 'confused',
    say: 'Ese número ya está conectado en otra cuenta de IaRadio. Si es tuyo, pide ayuda y lo revisamos contigo.',
    buttons: [
      { label: 'Pedir ayuda', icon: '🙋', action: { do: 'help' }, primary: true },
      { label: 'Intentar otra vez', icon: '🔄', action: { go: 'metaIntro' } },
    ],
  },
  failOther: {
    mood: 'confused',
    say: 'Meta no pudo terminar la conexión. No te preocupes: tu bot sigue atendiendo en tu página y tu QR. Intenta otra vez o pide ayuda.',
    buttons: [
      { label: 'Intentar otra vez', icon: '🔄', action: { go: 'metaIntro' }, primary: true },
      { label: 'Pedir ayuda', icon: '🙋', action: { do: 'help' } },
    ],
  },
  switchApp: {
    mood: 'speaking',
    say: 'Te ayudo a pasar tu número a WhatsApp Business sin perder tus chats. Uno: descarga WhatsApp Business, es gratis. Dos: ábrelo y pon tu número; si te pregunta si quieres usar el número de tu WhatsApp, di que sí. Tres: acepta pasar tus chats. Cuatro: pon el nombre, la foto y el horario de tu negocio.',
    bullets: [
      'Descarga WhatsApp Business de la Play Store o App Store. Es gratis.',
      'Ábrelo y pon tu número. Si te pregunta si quieres usar el número de tu WhatsApp, di que sí.',
      'Acepta pasar tus chats: no pierdes nada.',
      'Pon el nombre, la foto y el horario de tu negocio.',
    ],
    buttons: [{ label: 'Ya lo hice', icon: '✅', action: { do: 'appStarted' }, primary: true }, REPEAT, HELP],
  },
  scheduled: {
    mood: 'happy',
    say: '¡Muy bien! Meta pide que lo uses una semana. Te aviso por WhatsApp en siete días para conectarlo. Mientras, tu bot ya atiende en tu página y tu QR.',
    buttons: [{ label: 'Intentar de todos modos', action: { go: 'metaIntro' } }, { ...CLOSE, primary: true }],
  },
  chipChoice: {
    mood: 'speaking',
    say: 'Con un chip nuevo tienes dos caminos. Con tu celular: le pones WhatsApp Business al chip y en siete días lo conectamos; así ves tus chats en tu celular. O rápido hoy: el chip queda solo para el bot y tus chats los ves en IaRadio.',
    buttons: [
      { label: 'Con mi celular (en 7 días)', icon: '📱', action: { go: 'switchApp' }, primary: true },
      { label: 'Rápido hoy', icon: '⚡', action: { go: 'quickIntro' } },
    ],
  },
  quickIntro: {
    mood: 'speaking',
    say: 'Para el camino rápido, el chip no debe tener WhatsApp. Ten el chip puesto en un celular. En la ventana de Meta: entra con tu Facebook, revisa tus datos, escribe el número del chip y pon el código que te llega por mensaje o llamada. Si te pide tarjeta, toca Omitir.',
    bullets: [
      'El chip NO debe tener WhatsApp, y tenlo puesto en un celular a la mano.',
      'Entra con tu Facebook y revisa tus datos: ya van llenos.',
      'Escribe el número del chip y el código que te llega por SMS o llamada.',
      'Si te pide tarjeta, toca "Omitir".',
      'Tus pláticas las verás en el Inbox de IaRadio.',
    ],
    buttons: [{ label: 'Abrir Meta', icon: '➡️', action: { do: 'openMeta' }, primary: true }, REPEAT, HELP],
  },
  helpSent: {
    mood: 'happy',
    say: 'Listo, ya le avisé al equipo de IaRadio. Te escribimos pronto para ayudarte.',
    buttons: [{ ...CLOSE, primary: true }],
  },
}

/** Qué pantalla de error toca según lo que dijo Meta o el servidor. */
export function failStep(message: string): GuideStep {
  const m = message.toLowerCase()
  if (m.includes('cerraste') || m.includes('cancelaste')) return 'failCancel'
  if (m.includes('ya está conectado')) return 'failTaken'
  return 'failOther'
}
