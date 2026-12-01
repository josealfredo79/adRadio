// Cartel QR para imprimir y pegar en el mostrador. Lo usan Configuración
// (CounterQrCard) y la tarjeta de link y QR del Copiloto (ShareCard).
import QRCode from 'qrcode'

const escapeHtml = (s: string) =>
  s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!)

export function qrDataUrl(url: string): Promise<string> {
  return QRCode.toDataURL(url, { width: 640, margin: 1, errorCorrectionLevel: 'M' })
}

export function printQrPoster({
  qr,
  name: rawName,
  loyalty,
}: {
  qr: string
  name: string
  loyalty?: { stamps_required?: number; reward?: string | null } | null
}) {
  const name = escapeHtml(rawName)
  const pitch = loyalty
    ? `Escanea y gana tu primer sello 🎁<br><small>Junta ${loyalty.stamps_required} y te llevas: ${escapeHtml(loyalty.reward ?? '')}</small>`
    : 'Escanea y hazte cliente<br><small>Agenda, pide y recibe promociones desde tu celular</small>'
  const html = `<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Cartel QR — ${name}</title>
<style>
@page { size: letter; margin: 18mm }
body { font-family: system-ui, -apple-system, Segoe UI, sans-serif; text-align: center; color: #111; margin: 0 }
h1 { font-size: 42px; margin: 24px 0 8px }
p { font-size: 30px; font-weight: 700; margin: 16px 0 }
small { display: block; font-size: 20px; font-weight: 500; color: #444; margin-top: 8px }
img { width: 120mm; height: 120mm; margin: 12px auto; display: block }
footer { font-size: 14px; color: #777; margin-top: 18px }
</style></head><body>
<h1>${name}</h1><p>${pitch}</p><img src="${qr}" alt="QR"><footer>Apunta la cámara de tu celular al código</footer>
</body></html>`
  // Sin <script> dentro: la ventana nueva hereda la CSP del sitio (sin
  // 'unsafe-inline') y lo bloquearía. Imprimimos desde aquí, ya con el QR cargado.
  const w = window.open('', '_blank')
  if (w) {
    w.document.write(html)
    w.document.close()
    whenImagesLoad(w.document, () => {
      w.focus()
      w.print()
    })
    return
  }
  // Ventana bloqueada por el navegador: imprimimos desde un marco oculto.
  const frame = document.createElement('iframe')
  frame.setAttribute('aria-hidden', 'true')
  frame.style.cssText = 'position:fixed;right:0;bottom:0;width:0;height:0;border:0'
  document.body.appendChild(frame)
  const fw = frame.contentWindow
  if (!fw) {
    frame.remove()
    return
  }
  fw.document.write(html)
  fw.document.close()
  whenImagesLoad(fw.document, () => {
    fw.focus()
    fw.print()
    setTimeout(() => frame.remove(), 60_000)
  })
}

function whenImagesLoad(doc: Document, run: () => void) {
  const pending = Array.from(doc.images).filter((img) => !img.complete)
  if (!pending.length) return void setTimeout(run, 50)
  let left = pending.length
  const done = () => {
    left -= 1
    if (left === 0) run()
  }
  pending.forEach((img) => {
    img.addEventListener('load', done, { once: true })
    img.addEventListener('error', done, { once: true })
  })
}
