import { useEffect, useState } from 'react'
import { Copy, Download, Printer, Share2 } from 'lucide-react'
import { printQrPoster, qrDataUrl } from '@/lib/qrPoster'
import type { SetupShare } from '@/components/SetupGuide'

// Link y QR para clientes dentro del Copiloto (spec 2026-11-30-copiloto-deja-listo,
// casos 9 a 12). Todo sale de los datos del negocio (get_share_links), nunca
// del texto de la IA: el link de la página para compartir y el cartel QR de
// mostrador (/q/<slug>) para imprimir.
export default function ShareCard({
  share,
  loyalty,
  text,
  card,
  accent,
}: {
  share: SetupShare
  loyalty?: { stamps_required?: number; reward?: string | null } | null
  text: string
  card: string
  accent: string
}) {
  const [qr, setQr] = useState<string | null>(null)
  const [copied, setCopied] = useState<'ok' | 'fail' | null>(null)
  const name = share.business_name || 'Mi negocio'

  useEffect(() => {
    if (!share.join_url) return
    qrDataUrl(share.join_url).then(setQr).catch(() => setQr(null))
  }, [share.join_url])

  if (!share.has_page || !share.page_url) return null
  const pageUrl = share.page_url
  const message = `Mira ${name}: pregunta precios y haz tu pedido aquí 👉 ${pageUrl}`

  const copy = async () => {
    let ok = false
    try {
      await navigator.clipboard.writeText(pageUrl)
      ok = true
    } catch {
      // Sin permiso para el portapapeles moderno: la forma vieja casi siempre pasa.
      const ta = document.createElement('textarea')
      ta.value = pageUrl
      ta.setAttribute('readonly', '')
      ta.style.position = 'fixed'
      ta.style.opacity = '0'
      document.body.appendChild(ta)
      ta.select()
      try {
        ok = document.execCommand('copy')
      } catch {
        ok = false
      }
      ta.remove()
    }
    setCopied(ok ? 'ok' : 'fail')
    setTimeout(() => setCopied(null), ok ? 2000 : 4000)
  }
  const shareIt = async () => {
    if (navigator.share) {
      try {
        await navigator.share({ title: name, text: message, url: pageUrl })
        return
      } catch {
        return // canceló
      }
    }
    // Sin "compartir" del celular (compu): WhatsApp con el mensaje ya escrito.
    window.open(`https://wa.me/?text=${encodeURIComponent(message)}`, '_blank', 'noopener')
  }

  const btn = 'inline-flex items-center justify-center gap-1.5 rounded-xl border px-3 py-2 text-[13px] font-semibold'
  return (
    <div className="w-full rounded-2xl border border-white/10 p-3" style={{ background: card, color: text }} data-testid="share-card">
      <p className="text-xs font-semibold uppercase tracking-wide" style={{ color: accent }}>
        Tu link para compartir
      </p>
      <p className="mt-1 select-all break-all text-sm">{pageUrl}</p>
      {copied === 'fail' && (
        <p className="mt-1 text-xs opacity-80" role="status">
          No se pudo copiar solo. Mantén presionado el link de arriba para copiarlo.
        </p>
      )}
      <div className="mt-2 grid grid-cols-2 gap-2">
        <button type="button" onClick={() => void copy()} className={btn} style={{ borderColor: accent, color: accent }}>
          <Copy size={15} /> {copied === 'ok' ? '¡Copiado!' : 'Copiar'}
        </button>
        <button type="button" onClick={() => void shareIt()} className={btn} style={{ background: accent, borderColor: accent, color: '#0b0d16' }}>
          <Share2 size={15} /> Compartir
        </button>
      </div>

      <p className="mt-4 text-xs font-semibold uppercase tracking-wide" style={{ color: accent }}>
        Cartel para tu mostrador
      </p>
      <div className="mt-2 flex items-center gap-3">
        {qr && <img src={qr} alt={`QR de ${name}`} className="h-24 w-24 rounded-lg bg-white p-1" />}
        <div className="grid flex-1 gap-2">
          {qr && (
            <a href={qr} download={`qr-${name}.png`} className={btn} style={{ borderColor: accent, color: accent }}>
              <Download size={15} /> Descargar
            </a>
          )}
          <button
            type="button"
            disabled={!qr}
            onClick={() => qr && printQrPoster({ qr, name, loyalty })}
            className={`${btn} disabled:opacity-50`}
            style={{ borderColor: accent, color: accent }}
          >
            <Printer size={15} /> Imprimir
          </button>
        </div>
      </div>
    </div>
  )
}
