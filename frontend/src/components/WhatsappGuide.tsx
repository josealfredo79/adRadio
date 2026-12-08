import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Volume2, VolumeX, X } from 'lucide-react'
import api from '@/lib/api'
import { useSpeaker } from '@/lib/useSpeaker'
import BotFace from '@/components/BotFace'
import { failStep, GUIDE, type GuideButton, type GuideStep } from '@/lib/whatsappGuideScript'

// La mascota 3D guía al dueño, paso a paso y en voz alta, para conectar su
// WhatsApp (docs/specs/2026-12-08-conectar-whatsapp-guiado.md). Textos fijos en
// whatsappGuideScript.ts; la ventana de Meta la abre `connect` (WhatsappWizard).

// three.js solo se baja cuando se abre la guía.
const Mascot3D = lazy(() => import('@/components/Mascot3D'))
const GREEN = '#25D366'

export default function WhatsappGuide({
  initialStep = 'start',
  connect,
  onClose,
}: {
  initialStep?: GuideStep
  /** Abre Meta y guarda la conexión; lanza un Error con el motivo si no quedó. */
  connect: () => Promise<void>
  onClose: () => void
}) {
  const navigate = useNavigate()
  const speaker = useSpeaker({ robot: true })
  const [step, setStep] = useState<GuideStep>(initialStep)
  const [detail, setDetail] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const screen = GUIDE[step]
  const spokenFor = useRef<GuideStep | null>(null)

  // useSpeaker devuelve un objeto nuevo en cada render: los efectos usan la ref
  // para no cortar la voz con cada cambio.
  const speakerRef = useRef(speaker)
  speakerRef.current = speaker

  // Cada pantalla nueva se dice en voz alta una vez.
  useEffect(() => {
    if (spokenFor.current === step) return
    spokenFor.current = step
    void speakerRef.current.speak(GUIDE[step].say)
  }, [step])

  useEffect(() => () => speakerRef.current.stop(), [])

  const go = (next: GuideStep) => {
    setDetail(null)
    setStep(next)
  }

  const run = async (btn: GuideButton) => {
    speaker.unlock() // dentro del toque: iPhone deja hablar después
    const a = btn.action
    if ('go' in a) return go(a.go)
    switch (a.do) {
      case 'repeat':
        void speaker.speak(screen.say)
        return
      case 'close':
        speaker.stop()
        onClose()
        return
      case 'share':
        speaker.stop()
        onClose()
        navigate('/app/widget')
        return
      case 'appStarted':
        setBusy(true)
        try {
          await api.post('/me/whatsapp-guide/app-started')
          go('scheduled')
        } catch {
          go('failOther')
        } finally {
          setBusy(false)
        }
        return
      case 'help':
        setBusy(true)
        try {
          await api.post('/me/whatsapp-connection/help')
          go('helpSent')
        } catch {
          setDetail('No pudimos mandar tu pedido de ayuda. Intenta otra vez en un momento.')
        } finally {
          setBusy(false)
        }
        return
      case 'openMeta':
        go('waiting')
        try {
          await connect()
          go('done')
        } catch (err) {
          const message = err instanceof Error ? err.message : ''
          setStep(failStep(message))
          setDetail(message || null)
        }
        return
    }
  }

  const mood = speaker.speaking ? 'speaking' : screen.mood === 'speaking' ? 'idle' : screen.mood

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Conectar mi WhatsApp"
      className="fixed inset-0 z-[120] flex items-end justify-center bg-black/60 sm:items-center"
    >
      <div className="relative flex max-h-[100dvh] w-full max-w-md flex-col overflow-y-auto rounded-t-2xl bg-[#0b0d16] px-4 pb-[max(1.5rem,env(safe-area-inset-bottom))] pt-2 text-white sm:rounded-2xl">
        <div className="flex items-center justify-between">
          <button
            type="button"
            onClick={() => speaker.setMuted(!speaker.muted)}
            aria-label={speaker.muted ? 'Activar la voz' : 'Silenciar la voz'}
            className="rounded-full p-2 text-white/70 hover:bg-white/10"
          >
            {speaker.muted ? <VolumeX className="h-5 w-5" /> : <Volume2 className="h-5 w-5" />}
          </button>
          <button
            type="button"
            onClick={() => { speaker.stop(); onClose() }}
            aria-label="Cerrar"
            className="rounded-full p-2 text-white/70 hover:bg-white/10"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="mx-auto" data-testid="guide-mascot" data-mood={mood}>
          <Suspense fallback={<BotFace mood={mood} size={100} />}>
            <Mascot3D mood={mood} getLevel={speaker.level} size={150} color={GREEN} />
          </Suspense>
        </div>

        <p className="mt-2 rounded-2xl bg-white/10 px-4 py-3 text-base leading-snug">{screen.say}</p>

        {screen.bullets && (
          <ol className="mt-3 list-decimal space-y-1.5 pl-6 text-sm text-white/85">
            {screen.bullets.map((b) => <li key={b}>{b}</li>)}
          </ol>
        )}

        {detail && <p className="mt-3 text-xs text-white/60">Detalle: {detail}</p>}

        <div className="mt-4 flex flex-col gap-2">
          {screen.buttons.map((btn) => (
            <button
              key={btn.label}
              type="button"
              disabled={busy}
              onClick={() => void run(btn)}
              className={
                btn.primary
                  ? 'flex items-center justify-center gap-2 rounded-xl bg-[#25D366] px-4 py-3.5 text-base font-semibold text-[#0b0d16] disabled:opacity-50'
                  : 'flex items-center justify-center gap-2 rounded-xl border border-white/20 px-4 py-3 text-base font-medium text-white hover:bg-white/10 disabled:opacity-50'
              }
            >
              {btn.icon && <span aria-hidden="true">{btn.icon}</span>}
              {btn.label}
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}
