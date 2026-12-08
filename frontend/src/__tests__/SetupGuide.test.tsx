import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import OwnerAssistant from '@/components/OwnerAssistant'
import { CopilotProvider } from '@/contexts/CopilotContext'

// El Copiloto deja listo el negocio (docs/specs/2026-11-30-copiloto-deja-listo.md).
const post = vi.fn()
const get = vi.fn()
vi.mock('@/lib/api', () => ({
  default: { post: (...a: unknown[]) => post(...a), get: (...a: unknown[]) => get(...a) },
  getApiError: (_e: unknown, fallback: string) => fallback,
}))
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: { role: 'advertiser', business_name: 'Tacos El Primo' }, setUser: vi.fn() }),
}))
vi.mock('@/components/MascotSmart', () => ({ default: () => <span /> }))
vi.mock('@/lib/qrPoster', () => ({ qrDataUrl: () => Promise.resolve('data:image/png;base64,QR'), printQrPoster: vi.fn() }))

const SHARE = {
  has_page: true,
  business_name: 'Tacos El Primo',
  page_url: 'https://www.iaradio.online/sitio/tacos-primo',
  join_url: 'https://www.iaradio.online/q/tacos-primo',
}
const steps = (done: string[]) =>
  (['product', 'hours', 'location', 'payments', 'delivery'] as const).map((key) => ({
    key,
    done: done.includes(key),
    label: { product: '🛍️ Agregar un producto', hours: '🕒 Mi horario', location: '📍 Mi ubicación',
      payments: '💳 Formas de pago', delivery: '🏠 ¿Entregas a domicilio?' }[key],
  }))
const checklist = (done: string[]) => ({ steps: steps(done), done: done.length, total: 5, ready: done.length === 5, share: SHARE })

let current = checklist(['product', 'hours'])

function LocationProbe() {
  const { pathname, search, hash } = useLocation()
  return <span data-testid="location">{pathname + search + hash}</span>
}

function renderPanel() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/app/dashboard']}>
        <CopilotProvider>
          <OwnerAssistant />
          <LocationProbe />
        </CopilotProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  sessionStorage.clear()
  current = checklist(['product', 'hours'])
  get.mockImplementation((url: string) => Promise.resolve({ data: url === '/copilot/setup-checklist' ? current : {} }))
  post.mockResolvedValue({ data: { reply: 'Va.', actions: [], pending_confirmation: null } })
})

describe('casos 1 a 3: se abre solo mientras falte algo', () => {
  it('caso 1: opens by itself with what is missing and the 2 of 5 bar', async () => {
    renderPanel()
    expect(await screen.findByText(/te faltan 3 cosas/)).toBeDefined()
    expect(screen.getByText('2 de 5')).toBeDefined()
    expect(screen.getByText('📍 Mi ubicación')).toBeDefined()
    expect(screen.queryByText('🕒 Mi horario')).toBeNull() // ya está
  })

  it('caso 2: closing it means no auto-open again today', async () => {
    const first = renderPanel()
    await screen.findByText(/te faltan 3 cosas/)
    fireEvent.click(screen.getByLabelText('Cerrar asistente'))
    first.unmount()
    renderPanel()
    await waitFor(() => expect(get.mock.calls.filter((c) => c[0] === '/copilot/setup-checklist')).toHaveLength(2))
    expect(screen.queryByLabelText('Asistente IaRadio')).toBeNull()
    expect(screen.getByLabelText('Abrir asistente IaRadio')).toBeDefined()
  })

  it('caso 3: a ready business is not interrupted', async () => {
    current = checklist(['product', 'hours', 'location', 'payments', 'delivery'])
    renderPanel()
    await waitFor(() => expect(get).toHaveBeenCalled())
    expect(screen.queryByLabelText('Asistente IaRadio')).toBeNull()
  })
})

describe('casos 4 a 8: cada cosa con botones', () => {
  const lastMessage = () => (post.mock.calls.at(-1)?.[1] as { message: string }).message

  it('caso 6: ubicación le pide la dirección al Copiloto', async () => {
    renderPanel()
    fireEvent.click(await screen.findByText('📍 Mi ubicación'))
    await waitFor(() => expect(lastMessage()).toBe('Quiero poner mi ubicación'))
  })

  it('caso 5: un horario común se manda tal cual; "Otro" lo pregunta', async () => {
    current = checklist(['product'])
    renderPanel()
    fireEvent.click(await screen.findByText('🕒 Mi horario'))
    fireEvent.click(screen.getByText('Lun a Sáb, 9 a 7'))
    await waitFor(() => expect(lastMessage()).toMatch(/lunes a sábado de 9 de la mañana a 7 de la noche/))
  })

  it('caso 7: formas de pago se marcan y "Listo" las manda juntas', async () => {
    renderPanel()
    fireEvent.click(await screen.findByText('💳 Formas de pago'))
    fireEvent.click(screen.getByText('Transferencia'))
    fireEvent.click(screen.getByText('Listo'))
    await waitFor(() => expect(lastMessage()).toBe('Acepto efectivo y transferencia'))
  })

  it('caso 8: domicilio con Sí / Solo para recoger', async () => {
    renderPanel()
    fireEvent.click(await screen.findByText('🏠 ¿Entregas a domicilio?'))
    fireEvent.click(screen.getByText('Solo para recoger'))
    await waitFor(() => expect(lastMessage()).toMatch(/^No entrego a domicilio/))
  })

  it('caso 4: producto abre la plática para darlo de alta', async () => {
    current = checklist([])
    renderPanel()
    fireEvent.click(await screen.findByText('🛍️ Agregar un producto'))
    await waitFor(() => expect(lastMessage()).toBe('Quiero agregar un producto'))
  })
})

describe('casos 9 a 11: link y QR', () => {
  it('caso 10: asking for the link shows the card with copy, share, download and print', async () => {
    current = checklist(['product', 'hours', 'location', 'payments', 'delivery'])
    post.mockResolvedValue({
      data: { reply: 'Aquí está.', actions: [{ tool: 'get_share_links', summary: 'Tu link y tu QR para clientes.', data: SHARE }], pending_confirmation: null },
    })
    renderPanel()
    fireEvent.click(screen.getByLabelText('Abrir asistente IaRadio'))
    fireEvent.change(screen.getByLabelText('Escribe lo que necesitas'), { target: { value: 'pásame mi link' } })
    fireEvent.click(screen.getByLabelText('Enviar'))
    expect(await screen.findByText(SHARE.page_url)).toBeDefined()
    for (const b of ['Copiar', 'Compartir', 'Imprimir']) expect(screen.getByRole('button', { name: new RegExp(b) })).toBeDefined()
    expect(await screen.findByRole('link', { name: /Descargar/ })).toBeDefined()
  })

  it('caso 11: without a page it offers to build one instead of a link', async () => {
    current = checklist(['product', 'hours', 'location', 'payments', 'delivery'])
    post.mockResolvedValueOnce({
      data: { reply: 'Aún no tienes página.', actions: [{ tool: 'get_share_links', summary: 'Todavía no tienes página publicada.', data: { has_page: false } }], pending_confirmation: null },
    })
    renderPanel()
    fireEvent.click(screen.getByLabelText('Abrir asistente IaRadio'))
    fireEvent.change(screen.getByLabelText('Escribe lo que necesitas'), { target: { value: 'mi QR' } })
    fireEvent.click(screen.getByLabelText('Enviar'))
    fireEvent.click(await screen.findByText('🧱 Armar mi página'))
    await waitFor(() => expect(post).toHaveBeenLastCalledWith('/copilot/chat', expect.objectContaining({ message: 'Quiero construir mi página' }), expect.anything()))
  })

  it('caso 9: completing the last one congratulates and shows the card', async () => {
    current = checklist(['product', 'hours', 'location', 'payments'])
    post.mockImplementation(() => {
      current = checklist(['product', 'hours', 'location', 'payments', 'delivery'])
      return Promise.resolve({ data: { reply: 'Listo.', actions: [{ tool: 'set_home_delivery', summary: 'Listo: entregas a domicilio.', data: { delivers: true } }], pending_confirmation: null } })
    })
    renderPanel()
    fireEvent.click(await screen.findByText('🏠 ¿Entregas a domicilio?'))
    fireEvent.click(screen.getByText('Sí, entrego'))
    expect(await screen.findByText(/Tu negocio está listo/)).toBeDefined()
    expect(await screen.findByText(SHARE.page_url)).toBeDefined()
    expect(screen.queryByTestId('setup-guide')).toBeNull()
  })

  it('whatsapp guía caso 18: finishing "Deja listo" offers to connect WhatsApp and the button opens the guide', async () => {
    get.mockImplementation((url: string) => Promise.resolve({ data:
      url === '/copilot/setup-checklist' ? current
        : url === '/me/whatsapp-embedded-config' ? { enabled: true }
          : url === '/me/whatsapp-connection' ? { status: 'not_connected' } : {} }))
    current = checklist(['product', 'hours', 'location', 'payments'])
    post.mockImplementation(() => {
      current = checklist(['product', 'hours', 'location', 'payments', 'delivery'])
      return Promise.resolve({ data: { reply: 'Listo.', actions: [{ tool: 'set_home_delivery', summary: 'Listo.', data: { delivers: true } }], pending_confirmation: null } })
    })
    renderPanel()
    fireEvent.click(await screen.findByText('🏠 ¿Entregas a domicilio?'))
    fireEvent.click(screen.getByText('Sí, entrego'))
    expect(await screen.findByText(/Tu negocio está listo/)).toBeDefined()
    expect(await screen.findByText(/conteste también en tu WhatsApp/)).toBeDefined()
    fireEvent.click(screen.getByRole('button', { name: /📲 Conectar mi WhatsApp/ }))
    await waitFor(() => expect(screen.getByTestId('location').textContent).toBe('/app/settings?guia=whatsapp#whatsapp'))
  })

  it('whatsapp guía caso 18: no offer when the guide is not available for the account', async () => {
    current = checklist(['product', 'hours', 'location', 'payments'])
    post.mockImplementation(() => {
      current = checklist(['product', 'hours', 'location', 'payments', 'delivery'])
      // Con una acción guardada el panel vuelve a leer la lista y ve que ya quedó.
      return Promise.resolve({ data: { reply: 'Listo.', actions: [{ tool: 'set_home_delivery', summary: 'Listo.', data: { delivers: true } }], pending_confirmation: null } })
    })
    renderPanel()
    fireEvent.click(await screen.findByText('🏠 ¿Entregas a domicilio?'))
    fireEvent.click(screen.getByText('Sí, entrego'))
    expect(await screen.findByText(/Tu negocio está listo/)).toBeDefined()
    expect(screen.queryByText(/conteste también en tu WhatsApp/)).toBeNull()
  })
})
