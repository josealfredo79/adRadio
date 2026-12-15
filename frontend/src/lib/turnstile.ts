import api from '@/lib/api'

// Cloudflare Turnstile (spec docs/specs/2026-12-10-turnstile.md): verificación
// invisible de que es persona, antes de pedir un código por WhatsApp, dejar
// datos o mandar el primer mensaje de un chat anónimo. La llave pública la
// da el servidor (vacía = apagado): así se prende o apaga desde Railway sin
// volver a compilar. Cada token sirve una sola vez, por eso se saca uno nuevo
// en cada envío (caso 7). Si algo falla aquí se manda sin token: el servidor
// decide (si Cloudflare está caído, deja pasar).

interface TurnstileApi {
  render: (el: HTMLElement, opts: Record<string, unknown>) => string
  remove: (id: string) => void
}

declare global {
  interface Window {
    turnstile?: TurnstileApi
  }
}

const SCRIPT = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit'
// Cloudflare a veces tarda 8–15 s en dar el token (visto en prod 14-dic): con
// 15 s se cortaba y salía "No pudimos confirmar que eres persona".
const WAIT_MS = 30000
// Si Cloudflare pide tocar la casilla, la persona tiene hasta 2 min para hacerlo.
const INTERACTIVE_WAIT_MS = 120000
// Un token dura 300 s en Cloudflare; uno sacado antes se usa solo si es más nuevo que esto.
const PREFETCH_MAX_AGE_MS = 240000

let siteKey: Promise<string> | null = null
let script: Promise<TurnstileApi> | null = null
let ready: { token: Promise<string | undefined>; at: number } | null = null

function getSiteKey(): Promise<string> {
  siteKey ??= Promise.resolve()
    .then(() => api.get('/widget/turnstile'))
    .then((r) => (r.data?.site_key as string) || '')
    .catch(() => {
      siteKey = null // se reintenta en el siguiente envío
      return ''
    })
  return siteKey
}

function loadScript(): Promise<TurnstileApi> {
  script ??= new Promise<TurnstileApi>((resolve, reject) => {
    if (window.turnstile) return resolve(window.turnstile)
    const s = document.createElement('script')
    s.src = SCRIPT
    s.async = true
    s.onload = () => (window.turnstile ? resolve(window.turnstile) : reject(new Error('turnstile')))
    s.onerror = () => {
      script = null
      s.remove()
      reject(new Error('turnstile'))
    }
    document.head.appendChild(s)
  })
  return script
}

/** Empieza a sacar el token desde que se abre el chat: así, cuando la persona
 * manda su primer mensaje, ya está listo y no espera a Cloudflare. */
export function prefetchTurnstileToken(): void {
  if (ready && Date.now() - ready.at < PREFETCH_MAX_AGE_MS) return
  ready = { token: freshToken(), at: Date.now() }
}

/** Token de un solo uso (el sacado antes si sigue bueno, si no uno nuevo), o
 * undefined si está apagado o no se pudo. */
export async function getTurnstileToken(): Promise<string | undefined> {
  const pending = ready
  ready = null // cada token sirve una sola vez
  if (pending && Date.now() - pending.at < PREFETCH_MAX_AGE_MS) {
    const token = await pending.token
    if (token) return token
  }
  return freshToken()
}

async function freshToken(): Promise<string | undefined> {
  const key = await getSiteKey()
  if (!key) return undefined
  let ts: TurnstileApi
  try {
    ts = await loadScript()
  } catch {
    return undefined
  }
  return new Promise((resolve) => {
    // Casi siempre Cloudflare decide solo y no se ve nada. Si pide tocar la
    // casilla, se muestra al centro con un aviso (antes salía en una esquina,
    // fuera del chat: nadie la veía, se acababa el tiempo y salía el error).
    const box = document.createElement('div')
    Object.assign(box.style, {
      position: 'fixed', left: '50%', transform: 'translateX(-50%)',
      bottom: 'calc(env(safe-area-inset-bottom, 0px) + 150px)', zIndex: '2147483647',
    })
    const label = document.createElement('div')
    label.textContent = 'Toca la casilla para seguir 👇'
    label.style.display = 'none'
    label.style.marginBottom = '6px'
    const slot = document.createElement('div')
    box.append(label, slot)
    document.body.appendChild(box)
    let id: string | undefined
    const done = (token?: string) => {
      clearTimeout(timer)
      try {
        if (id) ts.remove(id)
      } catch {
        // ya se quitó
      }
      box.remove()
      resolve(token)
    }
    let timer = setTimeout(() => done(undefined), WAIT_MS)
    try {
      id = ts.render(slot, {
        sitekey: key,
        // Solo aparece si Cloudflare necesita que la persona toque algo.
        appearance: 'interaction-only',
        language: 'es',
        callback: (token: string) => done(token),
        'error-callback': () => done(undefined),
        'expired-callback': () => done(undefined),
        'unsupported-callback': () => done(undefined),
        'before-interactive-callback': () => {
          // Le toca a la persona: se le avisa y se le da más tiempo.
          label.style.display = 'block'
          Object.assign(box.style, {
            background: '#fff', color: '#111', borderRadius: '16px', padding: '10px 12px 6px', textAlign: 'center',
            boxShadow: '0 8px 30px rgba(0,0,0,.35)', font: '600 14px system-ui, sans-serif',
          })
          clearTimeout(timer)
          timer = setTimeout(() => done(undefined), INTERACTIVE_WAIT_MS)
        },
      })
    } catch {
      done(undefined)
    }
  })
}

/** Solo para pruebas: olvida la llave y el script cargados. */
export function _resetTurnstileForTests() {
  siteKey = null
  script = null
  ready = null
}
