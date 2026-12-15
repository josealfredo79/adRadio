import { useState } from 'react'
import api, { getApiError } from '@/lib/api'
import { useAuth } from '@/contexts/AuthContext'

// Interruptor "Novedades de IaRadio por WhatsApp" (spec 2026-12-14-permiso-promociones,
// caso 4): se guarda al tocarlo, con fecha y origen "configuracion".
export default function PromoConsentToggle() {
  const { user, setUser } = useAuth()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  if (!user) return null
  const on = user.promo_consent === 'yes'

  const toggle = async () => {
    setBusy(true)
    setError(null)
    try {
      const { data } = await api.patch('/me', { promos: !on })
      setUser({ ...user, promo_consent: data.promo_consent })
    } catch (err) {
      setError(getApiError(err, 'No se pudo guardar'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex items-start justify-between gap-4">
      <div>
        <p className="text-sm font-medium text-foreground">Novedades de IaRadio por WhatsApp</p>
        <p className="mt-0.5 text-xs text-muted-foreground">
          Promociones y funciones nuevas, máximo una por semana. Los avisos de tus pedidos y citas te siguen llegando igual.
        </p>
        {error && <p className="mt-1 text-xs text-red-600">{error}</p>}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={on}
        aria-label="Novedades de IaRadio por WhatsApp"
        disabled={busy}
        onClick={() => void toggle()}
        className={`relative h-6 w-11 shrink-0 rounded-full transition-colors disabled:opacity-60 ${on ? 'bg-brand-500' : 'bg-gray-300 dark:bg-gray-600'}`}
      >
        <span className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-transform ${on ? 'translate-x-5' : 'translate-x-0.5'}`} />
      </button>
    </div>
  )
}
