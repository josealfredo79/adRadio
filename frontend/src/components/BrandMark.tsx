// Marca de IaRadio: el robot-radio "Contento" (bocina a la izquierda, ojo-dial
// con aguja naranja, sonrisa y antena naranja). Misma geometría que
// public/favicon.svg, los íconos PNG de public/ y docs/brand/ — si cambias una,
// cambia las demás. Regla de marca: la cabeza, la bocina y la antena naranja
// nunca cambian; solo el ojo-dial y la boca (expresiones).
export default function BrandMark({ className = 'h-8 w-8' }: { className?: string }) {
  return (
    <svg viewBox="0 0 150 150" className={className} role="img" aria-label="IaRadio">
      <path d="M75 50 106 11" stroke="#2BD46B" strokeWidth="7.5" strokeLinecap="round" />
      <circle cx="106" cy="11" r="10" fill="#FF5A36" />
      <rect x="6" y="44.5" width="137.5" height="104" rx="24" fill="#2BD46B" />
      <circle cx="46.75" cy="94" r="26.25" fill="#0B1F12" />
      <circle cx="46.75" cy="94" r="19.25" fill="#2BD46B" />
      <circle cx="46.75" cy="94" r="15.25" fill="#0B1F12" />
      <circle cx="46.75" cy="94" r="7" fill="#2BD46B" />
      <circle cx="106" cy="81.5" r="15.5" fill="#0B1F12" />
      <path d="M106 81.5 115.5 72" stroke="#FF5A36" strokeWidth="4.5" strokeLinecap="round" />
      <path d="M88 113Q107 131 126 113" stroke="#0B1F12" strokeWidth="7" strokeLinecap="round" fill="none" />
    </svg>
  )
}
