import { useEffect, useState } from 'react'
import { Zap, Clock, Shield, ArrowRight, Lock } from 'lucide-react'
import { PLANS_MAP } from '@/lib/plans'

interface FounderStatus {
  available: boolean
  slots_left: number
  slots_total: number
  prices: Record<string, { price_mxn: number }>
}

/** Cupo real del programa Fundadores (GET /founder-status, público). Si no
 * carga o ya no hay lugares, no se muestra nada: nunca una oferta inventada. */
function useFounderStatus() {
  const [status, setStatus] = useState<FounderStatus | null>(null)
  useEffect(() => {
    fetch(`${import.meta.env.VITE_API_URL ?? ''}/api/v1/founder-status`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => data && setStatus(data))
      .catch(() => {})
  }, [])
  return status?.available ? status : null
}

const TRUST_BADGES = [
  { label: 'Pagos seguros', sublabel: 'Stripe', icon: '💳' },
  { label: 'WhatsApp Business', sublabel: 'Meta Cloud API', icon: '💬' },
  { label: 'Asistente con IA', sublabel: 'Contesta con tu información', icon: '🤖' },
  { label: 'Datos cifrados', sublabel: 'SSL + bcrypt', icon: '🔒' },
]

export default function CtaSection() {
  const founder = useFounderStatus()

  return (
    <section id="fundadores" className="px-5 py-28 relative overflow-hidden scroll-mt-20">
      <div className="pointer-events-none absolute inset-0 mesh-bg" />
      <div className="pointer-events-none absolute inset-0" style={{ background: 'radial-gradient(ellipse 60% 60% at 50% 50%, rgba(99,102,241,0.18) 0%, transparent 70%)' }} />

      <div className="relative mx-auto max-w-3xl text-center">
        {/* Badge */}
        <div className="mb-6 inline-flex items-center gap-2 rounded-full border border-indigo-500/30 bg-indigo-500/10 px-4 py-1.5 text-sm font-medium text-indigo-300">
          <Zap className="h-3.5 w-3.5" />
          15 días gratis · Sin tarjeta
        </div>

        {/* Headline */}
        <h2 className="mb-6 text-5xl font-black leading-tight sm:text-6xl">
          Que ningún cliente<br />
          <span className="text-shimmer">se quede sin respuesta</span>
        </h2>
        <p className="mb-8 text-xl text-gray-400">
          Arma tu página con asistente en 10 minutos y pruébala 15 días gratis.
        </p>

        {founder && (
          <div className="mb-8 inline-block rounded-2xl border border-indigo-500/20 bg-indigo-500/5 px-8 py-5">
            <p className="text-sm font-semibold text-indigo-200 mb-2">
              Precio Fundadores: quedan {founder.slots_left} de {founder.slots_total} lugares
            </p>
            <p className="text-base text-white">
              {(['starter', 'growth'] as const).map((key, i) => (
                <span key={key}>
                  {i > 0 && ' · '}
                  {PLANS_MAP[key].name} <strong>${founder.prices[key]?.price_mxn}</strong>{' '}
                  <span className="text-gray-500 line-through">${PLANS_MAP[key].price_mxn}</span>
                </span>
              ))}
              <span className="text-gray-400"> al mes</span>
            </p>
            <p className="mt-2 text-xs text-indigo-400/70">Precio fijo por 12 meses, solo en pago mensual. Lo eliges al activar tu plan y el lugar se aparta cuando pagas.</p>
          </div>
        )}

        {/* CTA button */}
        <div className="mb-6">
          <a
            href="#pruebalo"
            className="inline-flex items-center gap-3 rounded-2xl bg-gradient-to-r from-[#674CC4] to-[#6366F1] px-10 py-5 text-lg font-black text-white shadow-2xl shadow-indigo-500/40 hover:shadow-indigo-500/60 hover:scale-105 transition-all glow-purple"
          >
            Arma tu página gratis
            <ArrowRight className="h-5 w-5" />
          </a>
        </div>

        {/* Trust micro-text */}
        <div className="mb-10 flex flex-wrap justify-center gap-5 text-sm text-gray-600">
          <span className="flex items-center gap-1.5"><Clock className="h-4 w-4" />Sin tarjeta de crédito</span>
          <span className="flex items-center gap-1.5"><Shield className="h-4 w-4" />Datos seguros</span>
          <span className="flex items-center gap-1.5"><Zap className="h-4 w-4" />Listo en 10 minutos</span>
          <span className="flex items-center gap-1.5"><Lock className="h-4 w-4" />Cancela cuando quieras</span>
        </div>

        {/* Trust badges */}
        <div className="border-t border-white/5 pt-8">
          <p className="text-xs text-gray-600 uppercase tracking-widest mb-5">Tecnología en la que confías</p>
          <div className="flex flex-wrap justify-center gap-4">
            {TRUST_BADGES.map(b => (
              <div key={b.label} className="flex items-center gap-2.5 rounded-xl border border-white/8 bg-white/4 px-4 py-2.5 backdrop-blur-sm">
                <span className="text-lg">{b.icon}</span>
                <div className="text-left">
                  <div className="text-[11px] font-semibold text-gray-300">{b.label}</div>
                  <div className="text-[10px] text-gray-500">{b.sublabel}</div>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  )
}
