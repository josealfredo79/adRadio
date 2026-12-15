import { createContext, useContext, useEffect, useState, ReactNode } from 'react'
import axios from 'axios'
import api, { setAccessToken } from '@/lib/api'

interface User {
  id: string
  email: string
  role: string
  business_name: string | null
  business_category: string | null
  city: string | null
  country: string
  phone: string | null
  whatsapp_number: string | null
  meta_connection_status: string
  language: string
  bot_name: string | null
  bot_personality: string | null
  bot_instructions: string | null
  subscription_status: string
  current_plan: string
  cancel_at_period_end?: boolean | null
  plan_expires_at?: string | null
  // Prueba gratis (backend: trial_lifecycle.py)
  paused?: boolean
  trial_days_left?: number | null
  trial_extended_at?: string | null
  messages_remaining: number
  email_verified: boolean
  logo_url: string | null
  hero_image_url: string | null
  site_photos?: string[] | null
  site_about?: string | null
  widget_color: string
  widget_greeting: string
  widget_position: string
  slug: string | null
  landing_tagline: string | null
  site_theme: string
  landing_sections: string[] | null
  business_hours: Record<string, [string, string] | null> | null
  closer_config: CloserConfig | null
  loyalty_config: LoyaltyConfig | null
  directory_listed: boolean
  customer_agent_enabled: boolean
  delivers_home?: boolean | null
  followup_enabled?: boolean
  appointment_services?: { name: string; minutes: number }[] | null
  staff?: { name: string; services: string[] }[] | null
  payment_link?: string | null
  payment_transfer?: string | null
  // Permiso para novedades de IaRadio por WhatsApp: 'yes' | 'no' | null (nunca respondió).
  promo_consent?: string | null
}

export interface LoyaltyConfig {
  enabled: boolean
  stamps_required: number
  reward: string
}

export interface CloserConfig {
  enabled: boolean
  hold_hours: number
  discount_type: 'percentage' | 'fixed'
  discount_value: number
  label: string
  message: string | null
}

interface AuthContextType {
  user: User | null
  loading: boolean
  login: (email: string, password: string) => Promise<void>
  logout: () => Promise<void>
  register: (email: string, password: string, businessName?: string, promos?: boolean) => Promise<void>
  setUser: (user: User) => void
  // Vuelve a leer /me: el plan cambia por fuera (aviso de Stripe tras pagar,
  // cancelación) y el letrero del plan se quedaba como al abrir la pestaña.
  refreshUser?: () => Promise<void>
}

const AuthContext = createContext<AuthContextType | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    // Evitar llamar /refresh en páginas públicas — el backend responde 401
    // y eso genera ruido en consola aunque se maneje el error.
    const publicPaths = ['/', '/login', '/register', '/forgot-password', '/reset-password', '/verify-email', '/terms', '/privacy', '/data-deletion', '/customer-stories']
    if (publicPaths.includes(window.location.pathname)) {
      setLoading(false)
      return
    }
    // Restore session using httpOnly cookie — no localStorage needed
    const baseUrl = import.meta.env.VITE_API_URL ?? ''
    axios
      .post(`${baseUrl}/api/v1/auth/refresh`, null, { withCredentials: true, timeout: 5000 })
      .then(({ data }) => {
        setAccessToken(data.access_token)
        return api.get('/me')
      })
      .then((res) => setUser(res.data))
      .catch(() => setUser(null))
      .finally(() => setLoading(false))
  }, [])

  const login = async (email: string, password: string) => {
    const { data } = await api.post('/auth/login', { email, password })
    setAccessToken(data.access_token)
    // refresh_token is now set as httpOnly cookie by the backend
    const me = await api.get('/me')
    setUser(me.data)
  }

  const refreshUser = async () => {
    try {
      setUser((await api.get('/me')).data)
    } catch {
      // sin sesión o sin red: se queda lo que había
    }
  }

  const logout = async () => {
    await api.post('/auth/logout').catch(() => {})
    setAccessToken(null)
    setUser(null)
  }

  const register = async (email: string, password: string, businessName?: string, promos = false) => {
    // Código de referido, si el visitante llegó con un link tipo /register?ref=ABC123
    const ref = new URLSearchParams(window.location.search).get('ref') || undefined
    await api.post('/auth/register', {
      email,
      password,
      business_name: businessName,
      ref,
      promos,
    })
  }

  return (
    <AuthContext.Provider value={{ user, loading, login, logout, register, setUser, refreshUser }}>
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth() {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider')
  return ctx
}
