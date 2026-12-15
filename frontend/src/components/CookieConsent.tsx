import { useState, useEffect } from 'react'

type Consent = 'all' | 'necessary' | null

// Lo que ve el cliente final (/mi, su chat /c/, la página del negocio /sitio,
// productos /p/, registro /q/) solo guarda lo necesario para funcionar (sesión,
// chats vistos, el link de recomendación) y no carga analítica ni cookies de
// terceros: ahí el aviso no aplica y estorbaba (tapaba la caja de escribir y el
// botón del chat). Su aviso de privacidad va en la pantalla de entrada de /mi.
const CUSTOMER_APP = /^\/(mi|c|sitio|p|q)(\/|$)/

export default function CookieConsent() {
  const [consent, setConsent] = useState<Consent>(null)
  // Vive fuera del router (main.tsx): la ruta se lee directo.
  const pathname = typeof window !== 'undefined' ? window.location.pathname : ''

  useEffect(() => {
    const stored = localStorage.getItem('cookie_consent') as Consent | null
    if (stored === 'all' || stored === 'necessary') {
      setConsent(stored)
    }
  }, [])

  const accept = (value: 'all' | 'necessary') => {
    localStorage.setItem('cookie_consent', value)
    setConsent(value)
  }

  if (consent) return null

  if (CUSTOMER_APP.test(pathname)) return null

  return (
    <div className="cookie-banner pointer-events-none fixed bottom-0 left-0 right-0 z-[100]">
      <div className="mx-auto max-w-5xl px-2 pb-2 sm:px-4 sm:pb-4">
        <div className="pointer-events-auto rounded-t-2xl bg-card/90 backdrop-blur-md border border-border shadow-lg px-4 py-2.5 sm:px-6 sm:py-4 flex flex-col sm:flex-row sm:items-center gap-2 sm:gap-4">
          <p className="text-xs sm:text-sm text-muted-foreground flex-1 text-center sm:text-left">
            🍪 Usamos cookies propias y de terceros para mejorar tu experiencia. Al continuar navegando, aceptas su uso.
          </p>
          <div className="flex gap-2 shrink-0 w-full sm:w-auto">
            <button
              onClick={() => accept('necessary')}
              className="flex-1 sm:flex-none rounded-lg border border-gray-300 px-3 py-1.5 sm:px-4 sm:py-2 text-xs sm:text-sm text-gray-600 hover:bg-gray-50 dark:border-gray-600 dark:text-gray-400 dark:hover:bg-gray-800 transition-colors"
            >
              Solo necesarias
            </button>
            <button
              onClick={() => accept('all')}
              className="flex-1 sm:flex-none rounded-lg bg-brand-500 px-3 py-1.5 sm:px-4 sm:py-2 text-xs sm:text-sm font-medium text-white hover:bg-brand-600 transition-colors"
            >
              Aceptar todas
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
