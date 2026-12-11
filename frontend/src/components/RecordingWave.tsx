import { useCallback, useEffect, useRef } from 'react'

/**
 * Ondas de la voz mientras se graba, como en WhatsApp: barritas que suben con
 * el volumen y avanzan hacia la izquierda, para que se VEA que sí está
 * escuchando. El volumen llega por `levelRef` (lo llena `useVoiceLevel` desde
 * el medidor de voiceRecorder.ts) y se dibuja en un canvas con su propio
 * ciclo: sin re-renders de React 60 veces por segundo.
 */
// eslint-disable-next-line react-refresh/only-export-components -- el hook va con su componente
export function useVoiceLevel() {
  const levelRef = useRef(0)
  const onVolume = useCallback((level: number) => {
    // Pico con caída suave: una sílaba se ve aunque caiga entre dos muestras.
    levelRef.current = Math.max(level, levelRef.current * 0.85)
  }, [])
  return { levelRef, onVolume }
}

const BAR = 3
const GAP = 2
const SAMPLE_MS = 70

export default function RecordingWave({ levelRef, color, className = '' }: {
  levelRef: React.MutableRefObject<number>
  color: string
  className?: string
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null)

  useEffect(() => {
    const canvas = canvasRef.current
    const ctx = canvas?.getContext('2d')
    if (!canvas || !ctx) return
    const samples: number[] = []
    let raf = 0
    let last = 0

    const draw = (now: number) => {
      raf = requestAnimationFrame(draw)
      if (now - last < SAMPLE_MS) return
      last = now
      const dpr = window.devicePixelRatio || 1
      const w = canvas.clientWidth
      const h = canvas.clientHeight
      if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
        canvas.width = Math.round(w * dpr)
        canvas.height = Math.round(h * dpr)
      }
      const max = Math.max(1, Math.floor(w / (BAR + GAP)))
      samples.push(Math.min(1, levelRef.current))
      levelRef.current *= 0.6
      while (samples.length > max) samples.shift()

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      ctx.clearRect(0, 0, w, h)
      ctx.fillStyle = color
      // Lo más nuevo a la derecha; al llenarse, todo corre a la izquierda.
      const start = w - samples.length * (BAR + GAP)
      samples.forEach((level, i) => {
        const bh = Math.max(3, level * h)
        ctx.globalAlpha = 0.45 + level * 0.55
        ctx.beginPath()
        const x = start + i * (BAR + GAP)
        if (ctx.roundRect) ctx.roundRect(x, (h - bh) / 2, BAR, bh, BAR / 2)
        else ctx.rect(x, (h - bh) / 2, BAR, bh)
        ctx.fill()
      })
    }
    raf = requestAnimationFrame(draw)
    return () => cancelAnimationFrame(raf)
  }, [levelRef, color])

  return <canvas ref={canvasRef} aria-hidden="true" className={`h-7 min-w-0 flex-1 ${className}`} />
}
