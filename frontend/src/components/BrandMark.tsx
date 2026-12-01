import { RobotGlyph, type RobotExpression } from '@/components/RobotGlyph'

// Marca de IaRadio: el robot-radio (RobotGlyph). Misma geometría que
// public/favicon.svg, los íconos PNG de public/ y docs/brand/ — si cambias una,
// cambia las demás. Para el personaje animado (voz, pensando…) usa RobotFace.
export type BrandMood = RobotExpression

export default function BrandMark({
  className = 'h-8 w-8',
  mood = 'contento',
  label = 'IaRadio',
}: {
  className?: string
  mood?: BrandMood
  label?: string
}) {
  return (
    <svg viewBox="0 0 150 150" className={className} role="img" aria-label={label} overflow="visible">
      <RobotGlyph expression={mood} />
    </svg>
  )
}
