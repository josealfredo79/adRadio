import { useState } from 'react'

// "Deja listo tu negocio" dentro del Copiloto (spec 2026-11-30-copiloto-deja-listo):
// las 5 cosas que necesita el bot para vender, con un botón por cada una que
// falta. Cada botón manda al Copiloto lo que el dueño diría; él lo guarda con
// su "¿Lo hago?" de siempre. Backend: GET /copilot/setup-checklist.

export interface SetupStep {
  key: 'product' | 'hours' | 'location' | 'payments' | 'delivery'
  label: string
  done: boolean
}

export interface SetupShare {
  has_page: boolean
  business_name?: string | null
  page_url?: string
  join_url?: string
}

export interface SetupChecklist {
  steps: SetupStep[]
  done: number
  total: number
  ready: boolean
  share: SetupShare
}

const HOURS = [
  { label: 'Lun a Sáb, 9 a 7', text: 'Mi horario es de lunes a sábado de 9 de la mañana a 7 de la noche; domingo cerrado' },
  { label: 'Lun a Vie, 9 a 6', text: 'Mi horario es de lunes a viernes de 9 de la mañana a 6 de la tarde; sábado y domingo cerrado' },
  { label: 'Todos los días, 8 a 9', text: 'Abro todos los días de 8 de la mañana a 9 de la noche' },
]
const PAYMENTS = ['Efectivo', 'Transferencia', 'Tarjeta']

/** "efectivo y transferencia", "efectivo, transferencia y tarjeta". */
function joinNice(items: string[]): string {
  const low = items.map((x) => x.toLowerCase())
  return low.length > 1 ? `${low.slice(0, -1).join(', ')} y ${low[low.length - 1]}` : (low[0] ?? '')
}

export default function SetupGuide({
  setup,
  onSend,
  busy,
  text,
  card,
  accent,
  paused = false,
}: {
  setup: SetupChecklist
  onSend: (text: string) => void
  busy: boolean
  text: string
  card: string
  accent: string
  paused?: boolean
}) {
  const [active, setActive] = useState<SetupStep['key'] | null>(null)
  const [paid, setPaid] = useState<string[]>(['Efectivo'])
  const missing = setup.steps.filter((s) => !s.done)

  const chip = (label: string, onClick: () => void, selected = false) => (
    <button
      key={label}
      type="button"
      disabled={busy}
      onClick={onClick}
      className="rounded-full border px-3 py-1.5 text-[13px] font-semibold disabled:opacity-50"
      style={selected ? { background: accent, borderColor: accent, color: '#0b0d16' } : { borderColor: accent, color: accent }}
    >
      {label}
    </button>
  )

  const pick = (step: SetupStep['key']) => {
    if (step === 'product') return onSend('Quiero agregar un producto')
    if (step === 'location') return onSend('Quiero poner mi ubicación')
    setActive(active === step ? null : step)
  }
  const say = (t: string) => {
    setActive(null)
    onSend(t)
  }

  return (
    <div className="rounded-2xl border border-white/10 p-3" style={{ background: card, color: text }} data-testid="setup-guide">
      <p className="text-sm leading-snug">
        {paused ? 'Tu página está en pausa, pero puedes dejar todo listo para cuando la reactives.' : 'Tu negocio ya atiende en tu página.'} Para que tu bot venda bien te {missing.length === 1 ? 'falta 1 cosa' : `faltan ${missing.length} cosas`}:
      </p>
      <div className="mt-2 flex items-center gap-2" aria-label={`${setup.done} de ${setup.total} listas`}>
        <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-white/10">
          <div className="h-full rounded-full" style={{ width: `${(setup.done / setup.total) * 100}%`, background: accent }} />
        </div>
        <span className="text-xs opacity-70">
          {setup.done} de {setup.total}
        </span>
      </div>
      <div className="mt-3 flex flex-wrap gap-2">
        {missing.map((s) => chip(s.label, () => pick(s.key), active === s.key))}
      </div>

      {active === 'hours' && (
        <div className="mt-3 flex flex-wrap gap-2">
          {HOURS.map((h) => chip(h.label, () => say(h.text)))}
          {chip('Otro, te lo digo', () => say('Quiero cambiar mi horario'))}
        </div>
      )}
      {active === 'payments' && (
        <div className="mt-3 flex flex-wrap gap-2">
          {PAYMENTS.map((p) =>
            chip(`${paid.includes(p) ? '✓ ' : ''}${p}`, () => setPaid((cur) => (cur.includes(p) ? cur.filter((x) => x !== p) : [...cur, p])), paid.includes(p)),
          )}
          {paid.length > 0 && chip('Listo', () => say(`Acepto ${joinNice(paid)}`))}
        </div>
      )}
      {active === 'delivery' && (
        <div className="mt-3 flex flex-wrap gap-2">
          {chip('Sí, entrego', () => say('Sí entrego a domicilio'))}
          {chip('Solo para recoger', () => say('No entrego a domicilio, solo para recoger en mi local'))}
        </div>
      )}
    </div>
  )
}
