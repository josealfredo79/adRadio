import { useEffect, useRef } from 'react'
import type { FaceMood } from '@/components/BotFace'
import { BRAND_GREEN, RobotGlyph, type RobotExpression } from '@/components/RobotGlyph'

// El robot-radio vivo: el personaje de IaRadio en el chat, la voz y la portada
// (spec docs/specs/2026-12-01-robot-en-todos-lados.md). Recibe el mismo `mood`
// que usaba la mascota redonda y lo traduce a las 4 expresiones de la marca:
//   idle / listening → contento (escuchando: las ondas siguen el micrófono)
//   thinking / confused → pensando (la aguja va y viene, como cargando)
//   speaking → al aire, con la boca abriéndose según la voz real (getLevel)
//   happy → guiño
// Es SVG + CSS: pesa casi nada y no necesita 3D.

const STYLES = `
.rf-float { animation: rf-float 3.2s ease-in-out infinite; transform-origin: 50% 60%; }
@keyframes rf-float { 0%,100% { transform: translateY(0) } 50% { transform: translateY(-3%) } }
.rf-tilt { animation: rf-tilt 2.4s ease-in-out infinite; transform-origin: 50% 70%; }
@keyframes rf-tilt { 0%,100% { transform: rotate(-3deg) } 50% { transform: rotate(3deg) } }
.rf-pop { animation: rf-pop .5s cubic-bezier(.34,1.56,.64,1); transform-origin: 50% 60%; }
@keyframes rf-pop { from { transform: scale(.85) } to { transform: scale(1) } }
.rf-needle { animation: rf-needle 1.1s ease-in-out infinite alternate; transform-box: view-box; transform-origin: 106px 81.5px; }
@keyframes rf-needle { from { transform: rotate(-40deg) } to { transform: rotate(40deg) } }
.rf-talk { animation: rf-talk .32s ease-in-out infinite alternate; transform-box: fill-box; transform-origin: center; }
@keyframes rf-talk { from { transform: scaleY(.3) } to { transform: scaleY(1) } }
.rf-waves { animation: rf-waves 1.2s ease-in-out infinite alternate; }
@keyframes rf-waves { from { opacity: .35 } to { opacity: 1 } }
@media (prefers-reduced-motion: reduce) {
  .rf-float, .rf-tilt, .rf-pop, .rf-needle, .rf-waves { animation: none !important; }
}
`

// Lo que oye un lector de pantalla: "<nombre> <estado>" (mismos estados que la mascota redonda).
const STATE: Record<FaceMood, string> = {
  idle: 'sonriendo',
  listening: 'escuchando',
  thinking: 'pensando',
  speaking: 'hablando',
  happy: 'contento',
  confused: 'con duda',
}

export function expressionFor(mood: FaceMood): RobotExpression {
  if (mood === 'happy') return 'guino'
  if (mood === 'thinking' || mood === 'confused') return 'pensando'
  if (mood === 'speaking') return 'alaire'
  return 'contento'
}

export default function RobotFace({
  mood,
  volume = 0,
  getLevel,
  size = 168,
  color = BRAND_GREEN,
  label = 'Asistente',
}: {
  mood: FaceMood
  /** 0–1: volumen del micrófono mientras escucha (las ondas crecen con él) */
  volume?: number
  /** 0–1 en cada cuadro: qué tan fuerte suena la voz que habla (mueve la boca) */
  getLevel?: () => number
  size?: number
  /** Color de la cabeza (el del negocio en su página). La antena siempre es naranja. */
  color?: string
  label?: string
}) {
  const expression = expressionFor(mood)
  const mouthRef = useRef<SVGEllipseElement>(null)
  const levelRef = useRef(getLevel)
  levelRef.current = getLevel
  const lipSync = mood === 'speaking' && !!getLevel

  // La boca sigue la voz real cuadro por cuadro, sin volver a dibujar React.
  useEffect(() => {
    if (!lipSync) return
    let raf = 0
    let smooth = 0
    const tick = () => {
      const raw = levelRef.current?.() ?? 0
      const level = Math.max(0, Math.min(1, Number.isFinite(raw) ? raw : 0))
      smooth = smooth * 0.55 + level * 0.45
      mouthRef.current?.setAttribute('ry', (2.5 + smooth * 9).toFixed(2))
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [lipSync])

  const listening = mood === 'listening'
  const v = Math.max(0, Math.min(1, volume))
  const bodyClass = expression === 'pensando' ? 'rf-tilt' : expression === 'guino' ? 'rf-pop' : 'rf-float'

  return (
    <svg
      viewBox="-8 -14 166 166"
      width={size}
      height={size}
      role="img"
      aria-label={`${label} ${STATE[mood] ?? ''}`.trim()}
      overflow="visible"
      data-mood={mood}
    >
      <style>{STYLES}</style>
      <g className={bodyClass} key={expression}>
        <RobotGlyph
          expression={expression}
          head={color}
          waves={expression === 'alaire' || listening}
          wavesClassName={listening ? undefined : 'rf-waves'}
          wavesStyle={listening ? { opacity: 0.25 + v * 0.75, transform: `scale(${0.9 + v * 0.25})`, transformBox: 'view-box', transformOrigin: '106px 11px' } : undefined}
          needleClassName={expression === 'pensando' ? 'rf-needle' : undefined}
          mouthClassName={mood === 'speaking' && !lipSync ? 'rf-talk' : undefined}
          mouthRef={mouthRef}
        />
      </g>
    </svg>
  )
}
