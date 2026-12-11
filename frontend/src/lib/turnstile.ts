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
const WAIT_MS = 15000 // si Cloudflare pide tocar algo, darle tiempo

let siteKey: Promise<string> | null = null
let script: Promise<TurnstileApi> | null = null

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

/** Token nuevo de un solo uso, o undefined si está apagado o no se pudo. */
export async function getTurnstileToken(): Promise<string | undefined> {
  const key = await getSiteKey()
  if (!key) return undefined
  let ts: TurnstileApi
  try {
    ts = await loadScript()
  } catch {
    return undefined
  }
  return new Promise((resolve) => {
    const box = document.createElement('div')
    box.style.position = 'fixed'
    box.style.bottom = '8px'
    box.style.right = '8px'
    box.style.zIndex = '2147483647'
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
    const timer = setTimeout(() => done(undefined), WAIT_MS)
    try {
      id = ts.render(box, {
        sitekey: key,
        // Solo aparece si Cloudflare necesita que la persona toque algo.
        appearance: 'interaction-only',
        language: 'es',
        callback: (token: string) => done(token),
        'error-callback': () => done(undefined),
        'expired-callback': () => done(undefined),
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
}
