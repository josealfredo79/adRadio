import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import api, { getApiError } from '@/lib/api'

// Promociones de IaRadio por WhatsApp (spec 2026-12-14-permiso-promociones,
// casos 11 a 16; backend: services/iaradio_promos.py). Solo llegan a quien dijo Sí.
type Template = { name: string; language: string; body: string }
type Summary = {
  enabled: boolean
  owners_yes: number
  leads_yes: number
  eligible: number
  cost_per_message: number
  estimated_cost: number
  eligible_not_paying: number
  estimated_cost_not_paying: number
  daily_cap: number
  sent_today: number
  active: { name: string; started_at?: string; audience?: Audience } | null
  last_error: { code: number | null; error: string | null; at: string; reason?: string } | null
  templates: Template[]
}

// A quién va: el precio Fundador no les sirve a los que ya pagan (decisión 2026-12-15).
type Audience = 'not_paying' | 'all'

// Pesos sin ".00" cuando son enteros ($73), con centavos si no ($0.73).
const pesos = (n: number) => `$${Number.isInteger(n) ? n : n.toFixed(2)}`

export default function IaRadioPromosCard() {
  const qc = useQueryClient()
  const [pick, setPick] = useState('')
  const [confirming, setConfirming] = useState(false)
  const [audience, setAudience] = useState<Audience>('not_paying')
  const { data, isLoading, isError } = useQuery<Summary>({
    queryKey: ['admin', 'iaradio-promos'],
    queryFn: () => api.get('/admin/iaradio-promos').then((r) => r.data),
  })
  const send = useMutation({
    mutationFn: (t: Template) => api.post('/admin/iaradio-promos', { name: t.name, language: t.language, audience }),
    onSuccess: () => {
      setConfirming(false)
      void qc.invalidateQueries({ queryKey: ['admin', 'iaradio-promos'] })
    },
  })
  if (isLoading) return <div className="h-40 animate-pulse rounded-xl bg-muted" />
  if (isError || !data) return null
  const chosen = data.templates.find((t) => `${t.name}|${t.language}` === pick) ?? null
  const count = audience === 'all' ? data.eligible : data.eligible_not_paying
  const cost = audience === 'all' ? data.estimated_cost : data.estimated_cost_not_paying

  return (
    <div className="rounded-xl border border-border bg-card p-5 shadow-sm">
      <h2 className="text-base font-semibold text-foreground">Promociones de IaRadio</h2>
      <p className="mt-1 text-sm text-muted-foreground">
        Solo llegan a quien dijo Sí, máximo una por semana por persona. Cada mensaje lo cobra Meta a IaRadio
        ({pesos(data.cost_per_message)} c/u).
      </p>

      <div className="mt-4 grid grid-cols-3 gap-3 text-center">
        <div className="rounded-lg bg-muted p-3">
          <p className="text-2xl font-bold text-foreground">{data.owners_yes}</p>
          <p className="text-xs text-muted-foreground">Dueños con Sí</p>
        </div>
        <div className="rounded-lg bg-muted p-3">
          <p className="text-2xl font-bold text-foreground">{data.leads_yes}</p>
          <p className="text-xs text-muted-foreground">Interesados con Sí</p>
        </div>
        <div className="rounded-lg bg-muted p-3">
          <p className="text-2xl font-bold text-foreground">{data.eligible}</p>
          <p className="text-xs text-muted-foreground">Les llegaría hoy (≈ {pesos(data.estimated_cost)})</p>
        </div>
      </div>

      {data.last_error && (
        <p className="mt-4 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-950/40 dark:text-red-400">
          {data.last_error.reason === 'founder_full' ? (
            'El último envío se detuvo solo: se acabaron los lugares de Fundador.'
          ) : (
            <>
              El último envío se detuvo: Meta dijo «{data.last_error.error ?? 'sin respuesta'}»
              {data.last_error.code ? ` (código ${data.last_error.code})` : ''}. Revisa la plantilla en Meta antes de mandar otra.
            </>
          )}
        </p>
      )}

      {data.active ? (
        <p className="mt-4 rounded-lg bg-brand-50 px-3 py-2 text-sm text-foreground dark:bg-brand-950/30">
          Saliendo «{data.active.name}»: {data.sent_today} de {data.daily_cap} hoy. Los demás salen mañana (10 am a 7 pm).
        </p>
      ) : !data.enabled ? (
        <p className="mt-4 text-sm text-muted-foreground">
          Apagado. Para mandar, pon <code>IARADIO_PROMOS_ENABLED=true</code> en Railway (adRadio y worker).
        </p>
      ) : data.templates.length === 0 ? (
        <p className="mt-4 text-sm text-muted-foreground">
          No hay plantillas de Marketing aprobadas (sin variables) en el número central. Créala en el Administrador de
          WhatsApp con el botón rápido «Ya no quiero».
        </p>
      ) : (
        <div className="mt-4 space-y-3">
          <select
            value={pick}
            onChange={(e) => { setPick(e.target.value); setConfirming(false) }}
            aria-label="Plantilla"
            className="w-full rounded-lg border border-border bg-card px-3 py-2 text-sm"
          >
            <option value="">Elige la plantilla…</option>
            {data.templates.map((t) => (
              <option key={`${t.name}|${t.language}`} value={`${t.name}|${t.language}`}>{t.name} ({t.language})</option>
            ))}
          </select>
          {chosen && <p className="whitespace-pre-line rounded-lg bg-muted px-3 py-2 text-sm text-foreground">{chosen.body}</p>}
          <fieldset className="space-y-1 text-sm text-foreground">
            <legend className="mb-1 font-medium">¿A quién?</legend>
            <label className="flex items-center gap-2">
              <input type="radio" name="audience" checked={audience === 'not_paying'}
                onChange={() => { setAudience('not_paying'); setConfirming(false) }} />
              Solo quienes todavía no pagan ({data.eligible_not_paying}) — para precio Fundador
            </label>
            <label className="flex items-center gap-2">
              <input type="radio" name="audience" checked={audience === 'all'}
                onChange={() => { setAudience('all'); setConfirming(false) }} />
              Todos los que dijeron Sí ({data.eligible})
            </label>
          </fieldset>
          {send.isError && <p className="text-sm text-red-600">{getApiError(send.error, 'No se pudo mandar')}</p>}
          {chosen && !confirming && (
            <button type="button" onClick={() => setConfirming(true)} disabled={count === 0}
              className="rounded-lg bg-brand-500 px-4 py-2 text-sm font-medium text-white disabled:opacity-50">
              Mandar a {count} personas
            </button>
          )}
          {chosen && confirming && (
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm text-foreground">
                ¿Seguro? Cuesta ≈ {pesos(cost)} y hoy salen máximo {data.daily_cap}.
              </span>
              <button type="button" onClick={() => send.mutate(chosen)} disabled={send.isPending}
                className="rounded-lg bg-brand-500 px-4 py-2 text-sm font-medium text-white disabled:opacity-50">
                Sí, mandar
              </button>
              <button type="button" onClick={() => setConfirming(false)}
                className="rounded-lg border border-border px-4 py-2 text-sm text-foreground">Cancelar</button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
