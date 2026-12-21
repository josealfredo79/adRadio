import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter } from 'react-router-dom'
import { HelmetProvider } from 'react-helmet-async'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import api from '@/lib/api'
import PromoConsentToggle from '@/components/PromoConsentToggle'
import IaRadioPromosCard from '@/pages/admin/IaRadioPromosCard'
import RegisterPage from '@/pages/RegisterPage'

// Permiso para promociones (spec docs/specs/2026-12-14-permiso-promociones.md): la parte web.
const setUser = vi.fn()
const register = vi.fn()
const auth = vi.hoisted(() => ({ consent: null as string | null }))
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: { promo_consent: auth.consent }, setUser, register, loading: false }),
}))

function wrap(node: React.ReactNode) {
  return render(
    <HelmetProvider>
      <BrowserRouter>
        <QueryClientProvider client={new QueryClient()}>{node}</QueryClientProvider>
      </BrowserRouter>
    </HelmetProvider>,
  )
}

const SUMMARY = {
  enabled: true, owners_yes: 3, leads_yes: 7, eligible: 10, cost_per_message: 0.73, estimated_cost: 7.3,
  eligible_not_paying: 8, estimated_cost_not_paying: 5.84,
  daily_cap: 100, sent_today: 0, active: null, last_error: null,
  templates: [{ name: 'promo_diciembre', language: 'es_MX', body: '¡15 días gratis!' }],
}

describe('Permiso para promociones (web)', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    setUser.mockReset()
    register.mockReset()
  })

  it('caso 3: register sends promos only when the box is ticked (it starts unticked)', async () => {
    register.mockResolvedValue(undefined)
    wrap(<RegisterPage />)
    const box = screen.getByRole('checkbox', { name: /novedades y promociones de IaRadio/i }) as HTMLInputElement
    expect(box.checked).toBe(false)
    fireEvent.change(screen.getByPlaceholderText('Ej: Restaurante La Paloma'), { target: { value: 'Tacos', name: 'businessName' } })
    fireEvent.change(screen.getByPlaceholderText('tu@negocio.com'), { target: { value: 'a@b.com', name: 'email' } })
    fireEvent.change(screen.getByPlaceholderText(/Mín. 8 caracteres/), { target: { value: 'Segura123', name: 'password' } })
    fireEvent.click(box)
    fireEvent.click(screen.getByRole('button', { name: /crear cuenta gratis/i }))
    await waitFor(() => expect(register).toHaveBeenCalledWith('a@b.com', 'Segura123', 'Tacos', true))
  })

  it('caso 4: the Settings switch saves the choice', async () => {
    auth.consent = null
    const patch = vi.spyOn(api, 'patch').mockResolvedValue({ data: { promo_consent: 'yes' } })
    wrap(<PromoConsentToggle />)
    const sw = screen.getByRole('switch', { name: /novedades de iaradio/i })
    expect(sw.getAttribute('aria-checked')).toBe('false')
    fireEvent.click(sw)
    await waitFor(() => expect(patch).toHaveBeenCalledWith('/me', { promos: true }))
    expect(setUser).toHaveBeenCalledWith(expect.objectContaining({ promo_consent: 'yes' }))
  })

  it('caso 11: the admin card shows counts and cost, and asks before sending', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ data: SUMMARY })
    const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { active: { name: 'promo_diciembre' } } })
    wrap(<IaRadioPromosCard />)
    expect(await screen.findByText('Dueños con Sí')).toBeDefined()
    expect(screen.getByText(/≈ \$7\.30/)).toBeDefined()
    fireEvent.change(screen.getByLabelText('Plantilla'), { target: { value: 'promo_diciembre|es_MX' } })
    // Por defecto solo a quien todavía no paga (precio Fundador).
    fireEvent.click(screen.getByRole('button', { name: 'Mandar a 8 personas' }))
    expect(post).not.toHaveBeenCalled() // primero confirma
    expect(screen.getByText(/≈ \$5\.84/)).toBeDefined()
    fireEvent.click(screen.getByRole('button', { name: 'Sí, mandar' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/admin/iaradio-promos',
      { name: 'promo_diciembre', language: 'es_MX', audience: 'not_paying' }))
  })

  it('the admin can send to everyone who said yes', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ data: SUMMARY })
    const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { active: { name: 'promo_diciembre' } } })
    wrap(<IaRadioPromosCard />)
    fireEvent.change(await screen.findByLabelText('Plantilla'), { target: { value: 'promo_diciembre|es_MX' } })
    fireEvent.click(screen.getByLabelText(/Todos los que dijeron Sí/))
    fireEvent.click(screen.getByRole('button', { name: 'Mandar a 10 personas' }))
    fireEvent.click(screen.getByRole('button', { name: 'Sí, mandar' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/admin/iaradio-promos',
      { name: 'promo_diciembre', language: 'es_MX', audience: 'all' }))
  })

  it('caso 15: switched off, the card does not offer to send', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ data: { ...SUMMARY, enabled: false } })
    wrap(<IaRadioPromosCard />)
    expect(await screen.findByText(/Apagado/)).toBeDefined()
    expect(screen.queryByLabelText('Plantilla')).toBeNull()
  })

  it('caso 16: a stopped send says why', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ data: { ...SUMMARY, last_error: { code: 132015, error: 'Template is paused', at: '' } } })
    wrap(<IaRadioPromosCard />)
    expect(await screen.findByText(/se detuvo/)).toBeDefined()
    expect(screen.getByText(/132015/)).toBeDefined()
  })

  it('a send stopped because the Founder spots ran out says so, not "Meta said"', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ data: { ...SUMMARY, last_error: {
      code: null, error: 'Se acabaron los lugares de Fundador', at: '', reason: 'founder_full' } } })
    wrap(<IaRadioPromosCard />)
    expect(await screen.findByText(/se acabaron los lugares de Fundador/)).toBeDefined()
    expect(screen.queryByText(/Meta dijo/)).toBeNull()
  })
})
