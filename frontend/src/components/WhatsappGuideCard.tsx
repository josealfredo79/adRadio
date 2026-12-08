import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { MessageCircle } from 'lucide-react'
import api from '@/lib/api'

// Tarjeta del panel de la guía para conectar WhatsApp
// (docs/specs/2026-12-08-conectar-whatsapp-guiado.md, casos 8 a 11). El servidor
// decide cuál toca (guide_notice) y solo para el piloto.
const CARDS: Record<string, { text: string; cta?: string }> = {
  ready: { text: '🎉 ¡Ya puedes conectar tu WhatsApp! Ya pasó la semana que pide Meta.', cta: 'Conectar con mi asistente →' },
  app_inactive: { text: '📱 Abre hoy tu WhatsApp Business (con abrirlo basta): si pasan 14 días sin abrirlo, Meta desconecta a tu bot.' },
  reconnecting: { text: '🔄 Tu WhatsApp se está reconectando solo. Tarda unos minutos; no tienes que hacer nada.' },
  disconnected: { text: '⚠️ Meta desconectó tu WhatsApp. Tu bot sigue atendiendo en tu página y tu QR.', cta: 'Volver a conectarlo →' },
}

export default function WhatsappGuideCard() {
  const { data } = useQuery<{ guide_notice?: string | null }>({
    queryKey: ['whatsapp-connection'],
    queryFn: () => api.get('/me/whatsapp-connection').then((r) => r.data),
  })
  const card = data?.guide_notice ? CARDS[data.guide_notice] : undefined
  if (!card) return null
  return (
    <div className="flex items-start gap-3 rounded-xl border border-amber-200 bg-amber-50 px-5 py-4 dark:border-amber-800 dark:bg-amber-950/30">
      <MessageCircle className="mt-0.5 h-6 w-6 shrink-0 text-amber-600" />
      <div className="min-w-0 flex-1">
        <p className="text-sm text-foreground">{card.text}</p>
        {card.cta && (
          <Link
            to="/app/settings?guia=whatsapp#whatsapp"
            className="mt-2 inline-flex text-sm font-medium text-amber-800 hover:underline dark:text-amber-300"
          >
            {card.cta}
          </Link>
        )}
      </div>
    </div>
  )
}
