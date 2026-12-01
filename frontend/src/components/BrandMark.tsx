// Marca de IaRadio: el robot-radio (bocina a la izquierda, ojo-dial con aguja
// naranja, boca y antena naranja). Misma geometría que public/favicon.svg, los
// íconos PNG de public/ y docs/brand/ — si cambias una, cambia las demás.
//
// Regla de marca: la cabeza, la bocina y la antena naranja NUNCA cambian; solo
// el ojo-dial y la boca. Expresiones:
//   contento  por defecto: logo, botón del asistente
//   guino     éxito: pedido recibido, cupón creado, algo guardado
//   pensando  cargando o la IA está respondiendo
//   alaire    campaña enviada, audio sonando (sale con ondas en la antena)
export type BrandMood = 'contento' | 'guino' | 'pensando' | 'alaire'

const GREEN = '#2BD46B'
const DARK = '#0B1F12'
const ORANGE = '#FF5A36'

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
      <path d="M75 50 106 11" stroke={GREEN} strokeWidth="7.5" strokeLinecap="round" />
      <circle cx="106" cy="11" r="10" fill={ORANGE} />
      {mood === 'alaire' && (
        <g stroke={ORANGE} strokeWidth="5" strokeLinecap="round" fill="none">
          <path d="M122.5 -1.9A21 21 0 0 1 122.5 23.9" />
          <path d="M134.3 -9.6A35 35 0 0 1 134.3 31.6" opacity=".55" />
        </g>
      )}
      <rect x="6" y="44.5" width="137.5" height="104" rx="24" fill={GREEN} />
      <circle cx="46.75" cy="94" r="26.25" fill={DARK} />
      <circle cx="46.75" cy="94" r="19.25" fill={GREEN} />
      <circle cx="46.75" cy="94" r="15.25" fill={DARK} />
      <circle cx="46.75" cy="94" r="7" fill={GREEN} />
      {mood === 'guino' ? (
        <path d="M93.5 86Q106 71 118.5 86" stroke={DARK} strokeWidth="7" strokeLinecap="round" fill="none" />
      ) : (
        <>
          <circle cx="106" cy="81.5" r="15.5" fill={DARK} />
          <path
            d={mood === 'pensando' ? 'M106 82 106 70.5' : mood === 'alaire' ? 'M105.5 82 117.5 78' : 'M106 81.5 115.5 72'}
            stroke={ORANGE}
            strokeWidth="4.5"
            strokeLinecap="round"
          />
        </>
      )}
      {mood === 'pensando' ? (
        <path d="M91.5 119.5H119.5" stroke={DARK} strokeWidth="7" strokeLinecap="round" />
      ) : mood === 'alaire' ? (
        <ellipse cx="106.5" cy="119" rx="10.5" ry="8.5" fill={DARK} />
      ) : mood === 'guino' ? (
        <path d="M85.5 111.5Q106 135 126.5 111.5" stroke={DARK} strokeWidth="7" strokeLinecap="round" fill="none" />
      ) : (
        <path d="M88 113Q107 131 126 113" stroke={DARK} strokeWidth="7" strokeLinecap="round" fill="none" />
      )}
    </svg>
  )
}
