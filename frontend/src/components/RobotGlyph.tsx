import type { Ref } from 'react'

// El robot-radio de IaRadio, dibujado una sola vez (docs/brand/, spec
// docs/specs/2026-12-01-robot-en-todos-lados.md). Lo usan el logo (BrandMark)
// y el personaje animado (RobotFace). Coordenadas trazadas del arte de marca,
// viewBox 0 0 150 150.
//
// Regla de marca: la cabeza, la bocina y la antena naranja NUNCA cambian; solo
// el ojo-dial y la boca. Expresiones:
//   contento  por defecto: logo, botón del asistente
//   guino     éxito: pedido recibido, cupón creado, algo guardado
//   pensando  cargando o la IA está respondiendo
//   alaire    audio sonando (sale con ondas en la antena)
export type RobotExpression = 'contento' | 'guino' | 'pensando' | 'alaire'

export const BRAND_GREEN = '#2BD46B'
export const BRAND_DARK = '#0B1F12'
export const BRAND_ORANGE = '#FF5A36'

function luminance(hex: string): number | null {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim())
  if (!m) return null
  const n = parseInt(m[1], 16)
  const ch = (v: number) => {
    const c = v / 255
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * ch((n >> 16) & 255) + 0.7152 * ch((n >> 8) & 255) + 0.0722 * ch(n & 255)
}

/** Color de ojos y boca para una cabeza de este color: oscuro o blanco, el que
 * más contraste dé (con el verde de la marca sale el oscuro de siempre). */
export function inkFor(head: string): string {
  const l = luminance(head)
  if (l == null) return BRAND_DARK
  const dark = luminance(BRAND_DARK) as number
  const vsDark = (l + 0.05) / (dark + 0.05)
  const vsWhite = 1.05 / (l + 0.05)
  return vsDark >= vsWhite ? BRAND_DARK : '#FFFFFF'
}

const NEEDLE: Record<Exclude<RobotExpression, 'guino'>, string> = {
  contento: 'M106 81.5 115.5 72',
  pensando: 'M106 82 106 70.5',
  alaire: 'M105.5 82 117.5 78',
}

export function RobotGlyph({
  expression,
  head = BRAND_GREEN,
  ink,
  waves = expression === 'alaire',
  wavesClassName,
  wavesStyle,
  needleClassName,
  mouthClassName,
  mouthRef,
}: {
  expression: RobotExpression
  head?: string
  ink?: string
  waves?: boolean
  wavesClassName?: string
  wavesStyle?: React.CSSProperties
  needleClassName?: string
  mouthClassName?: string
  mouthRef?: Ref<SVGEllipseElement>
}) {
  const inkColor = ink ?? inkFor(head)
  return (
    <g data-expression={expression}>
      <path d="M75 50 106 11" stroke={head} strokeWidth="7.5" strokeLinecap="round" />
      <circle cx="106" cy="11" r="10" fill={BRAND_ORANGE} />
      {waves && (
        <g stroke={BRAND_ORANGE} strokeWidth="5" strokeLinecap="round" fill="none" className={wavesClassName} style={wavesStyle} data-part="waves">
          <path d="M122.5 -1.9A21 21 0 0 1 122.5 23.9" />
          <path d="M134.3 -9.6A35 35 0 0 1 134.3 31.6" opacity=".55" />
        </g>
      )}
      <rect x="6" y="44.5" width="137.5" height="104" rx="24" fill={head} />
      <circle cx="46.75" cy="94" r="26.25" fill={inkColor} />
      <circle cx="46.75" cy="94" r="19.25" fill={head} />
      <circle cx="46.75" cy="94" r="15.25" fill={inkColor} />
      <circle cx="46.75" cy="94" r="7" fill={head} />
      {expression === 'guino' ? (
        <path d="M93.5 86Q106 71 118.5 86" stroke={inkColor} strokeWidth="7" strokeLinecap="round" fill="none" />
      ) : (
        <>
          <circle cx="106" cy="81.5" r="15.5" fill={inkColor} />
          <path
            d={NEEDLE[expression]}
            stroke={BRAND_ORANGE}
            strokeWidth="4.5"
            strokeLinecap="round"
            className={needleClassName}
            data-part="needle"
          />
        </>
      )}
      {expression === 'pensando' ? (
        <path d="M91.5 119.5H119.5" stroke={inkColor} strokeWidth="7" strokeLinecap="round" data-part="mouth" />
      ) : expression === 'alaire' ? (
        <ellipse
          ref={mouthRef}
          cx="106.5"
          cy="119"
          rx="10.5"
          ry="8.5"
          fill={inkColor}
          className={mouthClassName}
          data-part="mouth"
        />
      ) : expression === 'guino' ? (
        <path d="M85.5 111.5Q106 135 126.5 111.5" stroke={inkColor} strokeWidth="7" strokeLinecap="round" fill="none" data-part="mouth" />
      ) : (
        <path d="M88 113Q107 131 126 113" stroke={inkColor} strokeWidth="7" strokeLinecap="round" fill="none" data-part="mouth" />
      )}
    </g>
  )
}
