import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { HelmetProvider } from 'react-helmet-async'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanCode } from '@/lib/codeMessages'

// IaRadio como app propia (docs/specs/2026-11-30-iaradio-app-propia.md).
const get = vi.fn()
const post = vi.fn()
vi.mock('@/lib/api', () => ({
  default: { get: (...a: unknown[]) => get(...a), post: (...a: unknown[]) => post(...a) },
  getApiError: (_e: unknown, fallback: string) => fallback,
}))
const navigate = vi.fn()
vi.mock('react-router-dom', async (orig) => ({
  ...(await orig<typeof import('react-router-dom')>()),
  useNavigate: () => navigate,
}))
vi.mock('@/lib/useIsDesktop', () => ({ useIsDesktop: () => false }))

import MyAccountPage from '@/pages/MyAccountPage'

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <HelmetProvider>
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <MyAccountPage />
        </MemoryRouter>
      </QueryClientProvider>
    </HelmetProvider>,
  )
}

const TACOS = { slug: 'tacos', name: 'Tacos El Primo', city: 'Tlaxiaco', tagline: '', logo_url: null, color: '#f60', reward: null }

beforeEach(() => {
  localStorage.clear()
  get.mockReset()
  post.mockReset()
  navigate.mockReset()
})
afterEach(() => vi.unstubAllGlobals())

describe('caso 4: pegar el código', () => {
  it('keeps only the 6 digits of a pasted WhatsApp message', () => {
    expect(cleanCode('123456 es tu código de verificación. Por tu seguridad, no lo compartas.')).toBe('123456')
    expect(cleanCode('Tu código: 654 321')).toBe('654321')
    expect(cleanCode('12a34')).toBe('1234')
    expect(cleanCode('1234567')).toBe('123456')
  })

  it('"Pegar código" fills the code from the clipboard and logs in by itself', async () => {
    get.mockResolvedValue({ data: { available: true, open: true } })
    post.mockImplementation((url: string) =>
      Promise.resolve(url.endsWith('/code') ? { data: { message: 'Te mandamos un código por WhatsApp.' } } : { data: { token: 't1' } }),
    )
    Object.assign(navigator, { clipboard: { readText: vi.fn().mockResolvedValue('Tu código es 482913. No lo compartas.') } })
    renderPage()
    expect(await screen.findByText('Platica con los negocios de tu ciudad')).toBeDefined()
    fireEvent.change(screen.getByPlaceholderText('55 1234 5678'), { target: { value: '953 123 4567' } })
    fireEvent.click(screen.getByRole('button', { name: /mandarme el código/i }))
    fireEvent.click(await screen.findByRole('button', { name: /pegar código/i }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/public/me/verify', { phone: '953 123 4567', code: '482913' }))
  })
})

describe('casos 5 y 6: cliente nuevo sin chats', () => {
  beforeEach(() => {
    localStorage.setItem('iaradio_account_token', 'tok')
    get.mockImplementation((url: string) =>
      Promise.resolve(url.endsWith('/businesses') ? { data: { businesses: [] } } : { data: { businesses: [TACOS] } }),
    )
    post.mockResolvedValue({ data: { portal_path: '/c/abc' } })
  })

  it('caso 6: with no chats it invites to discover businesses', async () => {
    renderPage()
    expect(await screen.findByText('Todavía no tienes chats con ningún negocio.')).toBeDefined()
    fireEvent.click(screen.getByRole('button', { name: /descubre negocios/i }))
    expect(await screen.findByText('Tacos El Primo')).toBeDefined()
  })

  it('caso 5: asks the name once before joining and sends it', async () => {
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: /descubre negocios/i }))
    fireEvent.click(await screen.findByRole('button', { name: /unirme y escribir/i }))
    expect(screen.getByText('¿Cómo te llamas?')).toBeDefined()
    expect(post).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('Tu nombre'), { target: { value: 'Ana López' } })
    fireEvent.click(screen.getByRole('button', { name: 'Listo' }))
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith('/public/me/connect', { slug: 'tacos', name: 'Ana López' }, expect.anything()),
    )
    expect(navigate).toHaveBeenCalledWith('/c/abc')
    expect(localStorage.getItem('iaradio_my_name')).toBe('Ana López')
  })
})
