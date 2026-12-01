import { useEffect, useState } from 'react'
import { ClipboardPaste } from 'lucide-react'
import { cleanCode } from '@/lib/codeMessages'

// Mientras llega el código por WhatsApp: aviso de que puede tardar, cuenta
// regresiva y "Reenviar código" (el backend deja pedir otro cada 60 s). Visto
// 2026-10-07: el código salió de Meta en 1 s pero el celular lo recibió ~3 min
// después — sin aviso, el cliente cree que no funcionó.
const RESEND_AFTER_S = 60

/** El botón "Copiar código" de WhatsApp deja el código en el portapapeles:
 * aquí se pega con un toque (spec 2026-11-30-iaradio-app-propia, caso 4). */
function PasteCodeButton({ onCode, accent }: { onCode: (code: string) => void; accent: string }) {
  const [failed, setFailed] = useState(false)
  if (typeof navigator === 'undefined' || !navigator.clipboard?.readText) return null
  const paste = async () => {
    try {
      const code = cleanCode(await navigator.clipboard.readText())
      if (code.length === 6) {
        setFailed(false)
        onCode(code)
        return
      }
    } catch {
      // Sin permiso para leer: que lo pegue a mano.
    }
    setFailed(true)
  }
  return (
    <div>
      <button
        type="button"
        onClick={() => void paste()}
        className="inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-sm font-semibold"
        style={{ color: accent, borderColor: accent }}
      >
        <ClipboardPaste size={15} /> Pegar código
      </button>
      {failed && (
        <p className="mt-1 text-xs opacity-70">
          No encontramos el código. En WhatsApp toca "Copiar código" y vuelve a intentar, o escríbelo.
        </p>
      )}
    </div>
  )
}

export default function CodeWait({
  sentAt,
  onResend,
  onCode,
  muted,
  accent,
}: {
  sentAt: number
  onResend: () => void
  /** Con esto aparece "Pegar código". */
  onCode?: (code: string) => void
  muted: string
  accent: string
}) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [])
  const left = Math.max(0, RESEND_AFTER_S - Math.floor((now - sentAt) / 1000))
  return (
    <div className="space-y-1 text-xs" style={{ color: muted }}>
      {onCode && <PasteCodeButton onCode={onCode} accent={accent} />}
      <p>Te llega en unos segundos por WhatsApp. A veces tarda hasta 2 minutos.</p>
      {left > 0 ? (
        <p>¿No te llegó? Puedes pedir otro en {left} s.</p>
      ) : (
        <button type="button" onClick={onResend} className="font-semibold underline" style={{ color: accent }}>
          Reenviar código
        </button>
      )}
    </div>
  )
}
