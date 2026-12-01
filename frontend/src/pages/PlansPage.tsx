import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import api, { getApiError } from '@/lib/api'
import { useAuth } from '@/contexts/AuthContext'
import { useToast } from '@/contexts/ToastContext'
import { CheckCircle, Zap, Sparkles, Rocket, Bot, Send, Bell, Info } from 'lucide-react'
import { ADDONS_CONFIG, INCLUDED_IN_ALL, META_FEES_NOTE, PLANS_CONFIG, planDisplayName, type PlanDefinition } from '@/lib/plans'
import SEO from '@/components/SEO'

interface BackendPlan {
  name: string
  price_mxn: number
  price_usd: number
  messages: number
  days: number
}

interface FounderStatus {
  available: boolean
  slots_left: number
  slots_total: number
  prices: Record<string, { price_mxn: number; price_usd: number }>
}

interface PlanUsage {
  plan: string
  plan_name: string
  conversations: { used: number; limit: number; extra: number; cap: number; economy: boolean }
  messages_remaining: number
  radio_limit: number
  team_limit: number
}

const FOUNDER_ELIGIBLE_PLANS = ['starter', 'growth']
const SALES_EMAIL = 'iaradio@iaradio.online'

export default function PlansPage() {
  const { user } = useAuth()
  const { toast } = useToast()
  const [loading, setLoading] = useState<string | null>(null)
  const [currency, setCurrency] = useState<'MXN' | 'USD'>('MXN')
  const [billingCycle, setBillingCycle] = useState<'monthly' | 'annual'>('monthly')
  const [useFounderPricing, setUseFounderPricing] = useState(false)

  // Precios dinámicos desde el backend (fuente de verdad para montos de Stripe)
  const { data: backendPlans } = useQuery<Record<string, BackendPlan>>({
    queryKey: ['plans'],
    queryFn: () => api.get('/plans').then((r) => r.data),
  })

  const { data: founderStatus } = useQuery<FounderStatus>({
    queryKey: ['founder-status'],
    queryFn: () => api.get('/founder-status').then((r) => r.data),
    staleTime: 30_000,
  })

  const { data: usage } = useQuery<PlanUsage>({
    queryKey: ['plan-usage'],
    queryFn: () => api.get('/usage').then((r) => r.data),
  })

  const handleAddon = async (addon: string) => {
    setLoading(addon)
    try {
      const { data } = await api.post('/checkout/addon', { addon })
      window.location.href = data.checkout_url
    } catch (err: unknown) {
      toast({ title: 'Error', description: getApiError(err, 'Error al iniciar pago'), variant: 'error' })
    } finally {
      setLoading(null)
    }
  }

  const handleSubscribe = async (planKey: string) => {
    setLoading(planKey)
    try {
      const founder = useFounderPricing && FOUNDER_ELIGIBLE_PLANS.includes(planKey)
      const { data } = await api.post('/checkout/create-session', {
        plan: planKey,
        founder,
        billing_cycle: founder ? 'monthly' : billingCycle,
      })
      window.location.href = data.checkout_url
    } catch (err: unknown) {
      toast({ title: 'Error', description: getApiError(err, 'Error al iniciar pago'), variant: 'error' })
    } finally {
      setLoading(null)
    }
  }

  const formatAmount = (mxn: number, usd: number) => {
    if (currency === 'MXN') {
      return new Intl.NumberFormat('es-MX', {
        style: 'currency', currency: 'MXN', maximumFractionDigits: 0,
      }).format(mxn)
    }
    return new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(usd)
  }

  const priceFor = (plan: PlanDefinition) => {
    const bp = backendPlans?.[plan.key]
    const baseMxn = bp?.price_mxn ?? plan.price_mxn
    const baseUsd = bp?.price_usd ?? plan.price_usd

    const isFounderEligible = useFounderPricing && FOUNDER_ELIGIBLE_PLANS.includes(plan.key)
    const founderPrice = founderStatus?.prices?.[plan.key]
    if (isFounderEligible && founderPrice) {
      return { mxn: founderPrice.price_mxn, usd: founderPrice.price_usd, perLabel: '/mes', suffix: '' }
    }
    if (billingCycle === 'annual') {
      return { mxn: baseMxn * 10, usd: baseUsd * 10, perLabel: '/año', suffix: '' }
    }
    return { mxn: baseMxn, usd: baseUsd, perLabel: '/mes', suffix: '' }
  }

  const formatPrice = (plan: PlanDefinition) => {
    const { mxn, usd } = priceFor(plan)
    return formatAmount(mxn, usd)
  }

  return (
    <>
      <SEO title="Planes" description="Panel de control de IaRadio." noIndex />
      <div className="space-y-8">
      {/* Header */}
      <div className="text-center">
        <h1 className="text-3xl font-bold text-gray-900 dark:text-gray-100">Planes IaRadio</h1>
        <p className="mt-2 text-gray-500 dark:text-gray-400">
          Sin contratos. Cancela cuando quieras. ¿Ya tienes plan y quieres cambiarlo? Escríbenos y lo cambiamos sin cobrarte doble.
        </p>

        <div className="mt-4 flex flex-wrap items-center justify-center gap-3">
          {/* Toggle MXN / USD */}
          <div className="inline-flex items-center gap-1 rounded-full border border-gray-200 dark:border-gray-800 bg-gray-50 dark:bg-gray-900 p-1">
            {(['MXN', 'USD'] as const).map((cur) => (
              <button
                key={cur}
                onClick={() => setCurrency(cur)}
                className={`rounded-full px-4 py-1.5 text-sm font-medium transition-colors ${
                  currency === cur ? 'bg-brand-500 dark:bg-brand-600 text-white shadow' : 'text-gray-500 dark:text-gray-400 hover:text-gray-700 dark:hover:text-gray-300'
                }`}
              >
                {cur} $
              </button>
            ))}
          </div>

          {/* Toggle mensual / anual */}
          <div className="inline-flex items-center gap-1 rounded-full border border-gray-200 dark:border-gray-800 bg-gray-50 dark:bg-gray-900 p-1">
            {(['monthly', 'annual'] as const).map((cycle) => (
              <button
                key={cycle}
                onClick={() => setBillingCycle(cycle)}
                disabled={useFounderPricing}
                className={`rounded-full px-4 py-1.5 text-sm font-medium transition-colors disabled:opacity-50 ${
                  billingCycle === cycle ? 'bg-brand-500 dark:bg-brand-600 text-white shadow' : 'text-gray-500 dark:text-gray-400 hover:text-gray-700 dark:hover:text-gray-300'
                }`}
              >
                {cycle === 'monthly' ? 'Mensual' : 'Anual · 2 meses gratis'}
              </button>
            ))}
          </div>
        </div>
      </div>

      {usage && <UsagePanel usage={usage} isActive={user?.subscription_status === 'active'} loading={loading} onAddon={handleAddon} />}

      {/* Banner programa Fundadores */}
      {founderStatus?.available && (
        <div className="rounded-xl border border-amber-300 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/30 p-5 flex flex-col sm:flex-row items-center justify-between gap-4">
          <div className="flex items-start gap-3">
            <Rocket className="h-5 w-5 shrink-0 text-amber-600 dark:text-amber-400 mt-0.5" />
            <div>
              <p className="text-sm font-semibold text-amber-800 dark:text-amber-200">
                Programa Fundadores — quedan {founderStatus.slots_left} de {founderStatus.slots_total} lugares
              </p>
              <p className="mt-1 text-sm text-amber-700 dark:text-amber-300">
                Precio bloqueado por 12 meses en Arranque y Negocio, a cambio de un testimonio o caso de estudio.
              </p>
            </div>
          </div>
          <button
            onClick={() => {
              // Fundadores es siempre mensual — si el usuario ya tenía "Anual"
              // seleccionado, los planes no elegibles (Crecimiento/Empresa)
              // quedarían mostrando precio anual aunque el toggle se vea
              // deshabilitado. Forzar a mensual evita ese estado inconsistente.
              setUseFounderPricing((v) => !v)
              setBillingCycle('monthly')
            }}
            className={`shrink-0 rounded-lg px-4 py-2 text-sm font-semibold transition-colors ${
              useFounderPricing
                ? 'bg-amber-600 text-white hover:bg-amber-700'
                : 'border border-amber-400 dark:border-amber-700 text-amber-700 dark:text-amber-300 hover:bg-amber-100 dark:hover:bg-amber-900/40'
            }`}
          >
            {useFounderPricing ? '✔ Precio de Fundador activo' : 'Usar precio de Fundador'}
          </button>
        </div>
      )}

      {/* Plan cards */}
      <div className="grid grid-cols-1 gap-6 sm:grid-cols-2 xl:grid-cols-4">
        {PLANS_CONFIG.map((plan) => {
          const isPopular = plan.popular
          // Prueba vencida o dado de baja: su plan de antes vuelve a poder elegirse.
          // Suspendido (pago fallido) NO: su suscripción sigue viva en Stripe y
          // pagar otra vez abriría una segunda (cobro doble).
          const isCurrentPlan =
            user?.current_plan === plan.key && !(user?.paused && user?.subscription_status !== 'suspended')

          return (
            <div
              key={plan.key}
              className={`relative flex flex-col rounded-2xl border p-6 transition-shadow ${
                isPopular
                  ? 'border-brand-500 shadow-xl shadow-brand-100 bg-white dark:bg-gray-950'
                  : isCurrentPlan
                  ? 'border-green-400 shadow-lg shadow-green-100 bg-white dark:bg-gray-950'
                  : 'border-gray-200 dark:border-gray-800 bg-white dark:bg-gray-950 shadow-sm hover:shadow-md'
              }`}
            >
              {/* Badge */}
              {isPopular && !isCurrentPlan && (
                <div className="absolute -top-3.5 left-1/2 -translate-x-1/2 whitespace-nowrap">
                  <span className="inline-flex items-center gap-1 rounded-full bg-brand-500 dark:bg-brand-600 px-3 py-1 text-xs font-bold text-white">
                    <Zap className="h-3 w-3" /> MÁS POPULAR
                  </span>
                </div>
              )}
              {isCurrentPlan && (
                <div className="absolute -top-3.5 left-1/2 -translate-x-1/2 whitespace-nowrap">
                  <span className="inline-flex items-center gap-1 rounded-full bg-green-500 dark:bg-green-600 px-3 py-1 text-xs font-bold text-white">
                    ✔ Tu plan actual
                  </span>
                </div>
              )}

              {/* Price block */}
              <div className="mb-3">
                <h3 className="text-lg font-bold text-gray-900 dark:text-gray-100">{plan.name}</h3>
                <p className="mt-0.5 text-xs text-gray-400 dark:text-gray-500">{plan.tagline}</p>
                <div className="mt-3 flex items-baseline gap-1">
                  {plan.custom && <span className="text-sm text-gray-500 dark:text-gray-400">desde</span>}
                  <span className="text-3xl font-extrabold text-gray-900 dark:text-gray-100">{formatPrice(plan)}</span>
                  <span className="text-gray-400 dark:text-gray-500 text-sm">{priceFor(plan).perLabel}</span>
                </div>
                {useFounderPricing && FOUNDER_ELIGIBLE_PLANS.includes(plan.key) && founderStatus?.prices?.[plan.key] && (
                  <p className="mt-0.5 text-xs font-semibold text-amber-600 dark:text-amber-400">
                    🚀 Precio de Fundador, bloqueado 12 meses
                  </p>
                )}
                <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
                  {plan.conversations < 0
                    ? 'Conversaciones y envíos a la medida'
                    : `${plan.conversations.toLocaleString()} conversaciones del bot · ${plan.messages.toLocaleString()} envíos`}
                </p>
              </div>

              {/* Feature list */}
              <ul className="mb-6 flex-1 space-y-2">
                {plan.features.map((feat) => {
                  const isHighlight = plan.highlightFeatures?.includes(feat)
                  return (
                    <li key={feat} className="flex items-start gap-2 text-sm">
                      {isHighlight ? (
                        <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-brand-500 dark:text-brand-400" />
                      ) : (
                        <CheckCircle className="mt-0.5 h-4 w-4 shrink-0 text-green-500" />
                      )}
                      <span className={isHighlight ? 'font-medium text-gray-800 dark:text-gray-200' : 'text-gray-600 dark:text-gray-400'}>
                        {feat}
                      </span>
                    </li>
                  )
                })}
              </ul>

              {/* CTA — Empresa se cotiza, no se compra con un clic */}
              {plan.custom ? (
                <a
                  href={`mailto:${SALES_EMAIL}?subject=${encodeURIComponent('Plan Empresa — IaRadio')}`}
                  className="block w-full rounded-xl border border-gray-300 dark:border-gray-700 py-2.5 text-center text-sm font-semibold text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-900"
                >
                  Hablar con nosotros
                </a>
              ) : (
              <button
                id={`plan-cta-${plan.key}`}
                onClick={() => handleSubscribe(plan.key)}
                disabled={loading === plan.key || isCurrentPlan}
                className={`w-full rounded-xl py-2.5 text-sm font-semibold transition-all disabled:opacity-60 ${
                  isCurrentPlan
                    ? 'bg-green-100 dark:bg-green-900/40 text-green-700 dark:text-green-300 cursor-default'
                    : isPopular
                    ? 'bg-brand-500 dark:bg-brand-600 text-white hover:bg-brand-600 dark:hover:bg-brand-500 shadow-md'
                    : 'border border-gray-300 dark:border-gray-700 text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-900'
                }`}
              >
                {loading === plan.key
                  ? 'Procesando...'
                  : isCurrentPlan
                  ? 'Plan activo'
                  : `Empezar con ${plan.name}`}
              </button>
              )}
            </div>
          )
        })}
      </div>

      {user?.subscription_status === 'active' && <SubscriptionCard />}

      {/* Incluido en todos + transparencia con Meta */}
      <div className="rounded-xl border border-brand-200 dark:border-brand-900 bg-brand-50/60 dark:bg-brand-950/20 p-5">
        <p className="flex items-center gap-2 text-sm font-semibold text-gray-900 dark:text-gray-100">
          <Bell className="h-4 w-4 text-brand-500" /> Incluido en todos los planes, sin límite
        </p>
        <ul className="mt-2 flex flex-wrap gap-x-6 gap-y-1 text-sm text-gray-600 dark:text-gray-400">
          {INCLUDED_IN_ALL.map((f) => (
            <li key={f} className="flex items-center gap-1.5">
              <CheckCircle className="h-4 w-4 text-green-500" /> {f}
            </li>
          ))}
        </ul>
        <p className="mt-3 flex items-start gap-2 text-xs text-gray-500 dark:text-gray-400">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" /> {META_FEES_NOTE}
        </p>
      </div>

      {/* Footer strip */}
      <div className="rounded-xl bg-gray-50 dark:bg-gray-900 border border-gray-200 dark:border-gray-800 p-5 text-center text-sm text-gray-500 dark:text-gray-400">
        💳 Pago seguro con Stripe &nbsp;·&nbsp; 🔒 Sin contratos &nbsp;·&nbsp; ↩️ Devolución en 7 días
      </div>
    </div>
    </>
  )
}

function UsageBar({ used, cap }: { used: number; cap: number }) {
  const pct = cap > 0 ? Math.min(100, Math.round((used / cap) * 100)) : 0
  const color = pct >= 100 ? 'bg-rose-500' : pct >= 80 ? 'bg-amber-500' : 'bg-brand-500'
  return (
    <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800">
      <div className={`h-full rounded-full ${color} transition-all`} style={{ width: `${pct}%` }} />
    </div>
  )
}

// Uso del mes — para que el dueño vea lo que lleva antes de que se le acabe,
// y pueda comprar un paquete sin cambiar de plan.
function UsagePanel({
  usage,
  isActive,
  loading,
  onAddon,
}: {
  usage: PlanUsage
  isActive: boolean
  loading: string | null
  onAddon: (addon: string) => void
}) {
  const conv = usage.conversations
  const unlimited = conv.cap < 0
  return (
    <div className="rounded-2xl border border-gray-200 dark:border-gray-800 bg-white dark:bg-gray-950 p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-base font-bold text-gray-900 dark:text-gray-100">Tu uso este mes</h2>
        <span className="text-sm text-gray-500 dark:text-gray-400">Plan {planDisplayName(usage.plan)}</span>
      </div>
      <div className="mt-4 grid gap-5 sm:grid-cols-2">
        <div>
          <p className="flex items-center gap-2 text-sm font-medium text-gray-700 dark:text-gray-300">
            <Bot className="h-4 w-4 text-brand-500" /> Conversaciones del bot
          </p>
          <p className="mt-1 text-2xl font-extrabold text-gray-900 dark:text-gray-100">
            {conv.used.toLocaleString()}
            <span className="text-sm font-medium text-gray-500 dark:text-gray-400">
              {unlimited ? ' · sin límite' : ` de ${conv.cap.toLocaleString()}`}
            </span>
          </p>
          {!unlimited && <UsageBar used={conv.used} cap={conv.cap} />}
          {conv.extra > 0 && (
            <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">Incluye {conv.extra.toLocaleString()} de paquetes extra</p>
          )}
          {conv.economy && (
            <p className="mt-2 text-xs font-medium text-amber-600 dark:text-amber-400">
              Tu bot sigue contestando, con un modelo más económico hasta el próximo mes.
            </p>
          )}
        </div>
        <div>
          <p className="flex items-center gap-2 text-sm font-medium text-gray-700 dark:text-gray-300">
            <Send className="h-4 w-4 text-brand-500" /> Envíos de campaña disponibles
          </p>
          <p className="mt-1 text-2xl font-extrabold text-gray-900 dark:text-gray-100">{usage.messages_remaining.toLocaleString()}</p>
          <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
            Los clientes con notificaciones web reciben tus campañas gratis y no gastan envíos.
          </p>
        </div>
      </div>
      {isActive && (
        <div className="mt-5 flex flex-wrap gap-2 border-t border-gray-100 dark:border-gray-800 pt-4">
          {ADDONS_CONFIG.map((a) => (
            <button
              key={a.key}
              onClick={() => onAddon(a.key)}
              disabled={loading === a.key}
              className="rounded-lg border border-gray-300 dark:border-gray-700 px-3 py-2 text-sm font-medium text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-900 disabled:opacity-60"
            >
              {loading === a.key ? 'Procesando…' : `${a.name} · $${a.price_mxn} MXN`}
              <span className="ml-1 text-xs text-gray-400">({a.note})</span>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}


const longDate = (iso: string) =>
  new Intl.DateTimeFormat('es-MX', { day: 'numeric', month: 'long', timeZone: 'America/Mexico_City' }).format(new Date(iso))

// Cancelar desde aquí, donde el dueño lo busca (antes solo estaba en
// Configuración). Cancela al final del periodo: sigue activo lo que ya pagó.
function SubscriptionCard() {
  const { user, refreshUser } = useAuth()
  const { toast } = useToast()
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)
  if (!user) return null
  const until = user.plan_expires_at ? longDate(user.plan_expires_at) : null

  const cancel = async () => {
    setBusy(true)
    try {
      await api.post('/cancel-subscription')
      await refreshUser?.()
      setConfirming(false)
      toast({ title: 'Suscripción cancelada', description: until ? `Sigues con tu plan hasta el ${until}.` : undefined, variant: 'success' })
    } catch {
      toast({ title: 'No se pudo cancelar', description: 'Intenta de nuevo en un momento.', variant: 'error' })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="rounded-xl border border-gray-200 dark:border-gray-800 p-5">
      <p className="text-sm font-semibold text-gray-900 dark:text-gray-100">Tu suscripción: {planDisplayName(user.current_plan)}</p>
      {user.cancel_at_period_end ? (
        <p className="mt-1 text-sm text-gray-600 dark:text-gray-400">
          Cancelada. Sigues con tu plan{until ? ` hasta el ${until}` : ' hasta el final del periodo pagado'}; no se te volverá a cobrar.
        </p>
      ) : confirming ? (
        <div className="mt-3 flex flex-col gap-3 sm:flex-row sm:items-center">
          <p className="flex-1 text-sm text-red-700 dark:text-red-300">
            ¿Cancelar? Sigues con tu plan{until ? ` hasta el ${until}` : ' hasta el final del periodo pagado'} y ya no se te cobra el siguiente mes.
          </p>
          <div className="flex gap-2">
            <button onClick={() => setConfirming(false)} className="rounded-lg border border-gray-300 dark:border-gray-700 px-3 py-2 text-sm">
              No, seguir
            </button>
            <button onClick={() => void cancel()} disabled={busy} className="rounded-lg bg-red-600 px-3 py-2 text-sm font-semibold text-white disabled:opacity-60">
              {busy ? 'Cancelando…' : 'Sí, cancelar'}
            </button>
          </div>
        </div>
      ) : (
        <div className="mt-1 flex flex-wrap items-center justify-between gap-3">
          <p className="text-sm text-gray-600 dark:text-gray-400">{until ? `Se renueva el ${until}.` : 'Se renueva cada mes.'}</p>
          <button onClick={() => setConfirming(true)} className="text-sm font-medium text-red-600 hover:underline dark:text-red-400">
            Cancelar suscripción
          </button>
        </div>
      )}
    </div>
  )
}
