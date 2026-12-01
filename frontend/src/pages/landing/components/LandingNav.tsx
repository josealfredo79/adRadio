import { Link } from 'react-router-dom'
import BrandMark from '@/components/BrandMark'

export default function LandingNav() {
  return (
    <nav className="sticky top-0 z-50 glass">
      <div className="mx-auto flex max-w-6xl items-center justify-between gap-2 px-3 py-4 sm:px-5">
        <div className="flex min-w-0 items-center gap-2 sm:gap-2.5">
          <BrandMark className="h-8 w-8 shrink-0 sm:h-9 sm:w-9 drop-shadow-[0_4px_14px_rgba(43,212,107,0.35)]" />
          <span className="text-lg font-black tracking-tight">IaRadio</span>
        </div>
        <div className="hidden items-center gap-7 text-sm text-gray-400 sm:flex">
          <a href="#pruebalo" className="font-semibold text-indigo-300 hover:text-white transition-colors">🎤 Pruébalo</a>
          <a href="#como-funciona" className="hover:text-white transition-colors">Cómo funciona</a>
          <a href="#precios" className="hover:text-white transition-colors">Precios</a>
          <a href="#faq" className="hover:text-white transition-colors">FAQ</a>
        </div>
        <div className="flex shrink-0 items-center gap-2 sm:gap-3">
          {/* En celular el menú se oculta: la demo de voz no debe perderse. */}
          <a
            href="#pruebalo"
            aria-label="Pruébalo con tu voz"
            className="sm:hidden flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-white/10 text-base"
          >
            🎤
          </a>
          <Link to="/login" className="whitespace-nowrap text-sm text-gray-400 hover:text-white transition-colors">
            {/* En celular no cabe completo junto al botón: "Entrar" dice lo mismo. */}
            <span className="sm:hidden">Entrar</span>
            <span className="hidden sm:inline">Iniciar sesión</span>
          </Link>
          <a
            href="#pruebalo"
            className="rounded-xl bg-gradient-to-r from-[#674CC4] to-[#6366F1] px-3 py-2 text-[13px] whitespace-nowrap sm:px-5 sm:text-sm font-bold text-white shadow-lg shadow-indigo-500/30 hover:shadow-indigo-500/50 hover:scale-105 transition-all"
          >
            Prueba gratis<span className="hidden sm:inline"> →</span>
          </a>
        </div>
      </div>
    </nav>
  )
}
