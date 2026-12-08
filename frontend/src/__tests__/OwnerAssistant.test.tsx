import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import OwnerAssistant from '@/components/OwnerAssistant'
import { CopilotProvider, useCopilot } from '@/contexts/CopilotContext'

const post = vi.fn()
const get = vi.fn()
vi.mock('@/lib/api', () => ({
  default: { post: (...a: unknown[]) => post(...a), get: (...a: unknown[]) => get(...a) },
  getApiError: (_e: unknown, fallback: string) => fallback,
}))

const setUser = vi.fn()
let currentUser: Record<string, unknown> = { role: 'advertiser', business_name: 'Barbería Don Pepe' }
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: currentUser, setUser }),
}))
vi.mock('@/components/MascotSmart', () => ({ default: () => <span /> }))

const PENDING = {
  reply: 'Voy a agregar el producto. ¿Confirmas?',
  actions: [],
  pending_confirmation: { confirmation_id: 'tok-1', tool: 'create_product', summary: 'Agregar "Tinte" al catálogo a $450.' },
}

function LocationProbe() {
  const { pathname, search, hash } = useLocation()
  return <span data-testid="location">{pathname + search + hash}</span>
}

function BuilderProbe() {
  return <span>{useCopilot().pageBuilderOpen ? 'armador abierto' : 'armador cerrado'}</span>
}

function renderAt(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <CopilotProvider>
          <OwnerAssistant />
          <BuilderProbe />
          <LocationProbe />
        </CopilotProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('OwnerAssistant (bot flotante del panel)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    sessionStorage.clear()
    currentUser = { role: 'advertiser', business_name: 'Barbería Don Pepe' }
    get.mockResolvedValue({ data: { role: 'advertiser', slug: 'barberia' } })
  })

  it('shows for every role except on the Copilot page', () => {
    currentUser = { role: 'admin' }
    const { unmount } = renderAt('/app/dashboard')
    expect(screen.getByLabelText('Abrir asistente IaRadio')).toBeDefined()
    unmount()
    currentUser = { role: 'advertiser' }
    const second = renderAt('/app/copilot')
    expect(screen.queryByLabelText('Abrir asistente IaRadio')).toBeNull()
    second.unmount()
    renderAt('/app/dashboard')
    expect(screen.getByLabelText('Abrir asistente IaRadio')).toBeDefined()
  })

  it('a promo shows the campaign chat with buttons, and a button continues the same draft', async () => {
    const step = {
      campaign_id: 'camp-1', step: 'format', text: '¿Cómo se lo mando?', input: null, preview: null, done: false,
      choices: [{ id: 'f:text', label: 'Texto' }, { id: 'f:photo', label: 'Con foto' }, { id: 'f:audio', label: 'Audio de radio' }],
    }
    post.mockImplementation((url: string) => {
      if (url === '/copilot/chat') {
        return Promise.resolve({ data: { reply: step.text, actions: [{ tool: 'build_campaign', summary: step.text, data: { builder: step } }], pending_confirmation: null } })
      }
      return Promise.resolve({ data: { ...step, step: 'photo', text: '¿Tomas una foto?', choices: [{ id: 'p:none', label: 'Sin foto' }] } })
    })
    renderAt('/app/dashboard')
    fireEvent.click(screen.getByLabelText('Abrir asistente IaRadio'))
    fireEvent.change(screen.getByLabelText('Escribe lo que necesitas'), { target: { value: 'Manda una promo: cargador a $100' } })
    fireEvent.click(screen.getByLabelText('Enviar'))
    // El chat de campañas se baja aparte (lazy): con la máquina cargada tarda más de 1 s.
    fireEvent.click(await screen.findByRole('button', { name: /Con foto/ }, { timeout: 5000 }))
    await screen.findByText('¿Tomas una foto?', undefined, { timeout: 5000 })
    const builderCall = post.mock.calls.find((c) => c[0] === '/campaigns/builder')
    expect(builderCall?.[1]).toMatchObject({ campaign_id: 'camp-1', choice: 'f:photo' })
    // No volvió a empezar la promo por el chat del Copiloto.
    expect(post.mock.calls.filter((c) => c[0] === '/copilot/chat')).toHaveLength(1)
  })

  it('asking for the page opens the page builder and steps aside', async () => {
    post.mockResolvedValue({
      data: {
        reply: 'Va, armemos tu página.',
        actions: [{ tool: 'open_page_builder', summary: 'Abrí el armador de tu página.', data: { has_page: false } }],
        pending_confirmation: null,
      },
    })
    renderAt('/app/dashboard')
    fireEvent.click(screen.getByLabelText('Abrir asistente IaRadio'))
    fireEvent.change(screen.getByLabelText('Escribe lo que necesitas'), { target: { value: 'construye mi página web' } })
    fireEvent.click(screen.getByLabelText('Enviar'))
    await screen.findByText('armador abierto')
    expect(screen.queryByLabelText('Asistente IaRadio')).toBeNull()
  })

  it('whatsapp guía caso 14: "quiero conectar mi WhatsApp" closes the chat and opens the mascot guide', async () => {
    post.mockResolvedValue({
      data: {
        reply: '¡Claro! Te abro tu asistente para conectar tu WhatsApp.',
        actions: [{ tool: 'open_whatsapp_guide', summary: 'Abrí la guía para conectar tu WhatsApp.', data: {} }],
        pending_confirmation: null,
      },
    })
    renderAt('/app/dashboard')
    fireEvent.click(screen.getByLabelText('Abrir asistente IaRadio'))
    fireEvent.change(screen.getByLabelText('Escribe lo que necesitas'), { target: { value: '¿cómo conecto mi WhatsApp?' } })
    fireEvent.click(screen.getByLabelText('Enviar'))
    await waitFor(() => expect(screen.getByTestId('location').textContent).toBe('/app/settings?guia=whatsapp#whatsapp'))
    expect(screen.queryByLabelText('Asistente IaRadio')).toBeNull()
  })

  it('whatsapp guía caso 14: quick button "Conectar mi WhatsApp" only when the guide is available and not connected', async () => {
    get.mockImplementation((url: string) => Promise.resolve({ data:
      url === '/me/whatsapp-embedded-config' ? { enabled: true }
        : url === '/me/whatsapp-connection' ? { status: 'not_connected' }
          : { role: 'advertiser', slug: 'barberia' } }))
    post.mockResolvedValue({ data: { reply: 'ok', actions: [], pending_confirmation: null } })
    const { unmount } = renderAt('/app/dashboard')
    fireEvent.click(screen.getByLabelText('Abrir asistente IaRadio'))
    fireEvent.click(await screen.findByRole('button', { name: /Conectar mi WhatsApp/ }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/copilot/chat', expect.objectContaining({ message: 'Quiero conectar mi WhatsApp' }), expect.anything()))
    unmount()
    sessionStorage.clear() // la plática anterior escondería los botones rápidos

    get.mockImplementation((url: string) => Promise.resolve({ data:
      url === '/me/whatsapp-embedded-config' ? { enabled: true }
        : url === '/me/whatsapp-connection' ? { status: 'connected' }
          : { role: 'advertiser', slug: 'barberia' } }))
    renderAt('/app/dashboard')
    fireEvent.click(screen.getByLabelText('Abrir asistente IaRadio'))
    await screen.findByText(/Prueba mi bot/)
    expect(screen.queryByRole('button', { name: /Conectar mi WhatsApp/ })).toBeNull()
  })

  it('a published page only reopens the builder when the owner wants to edit it', async () => {
    const reply = (data: object) => post.mockResolvedValue({
      data: { reply: 'ok', actions: [{ tool: 'open_page_builder', summary: 's', data }], pending_confirmation: null },
    })
    reply({ has_page: true, page_url: 'https://x/sitio/pepe' })
    const { unmount } = renderAt('/app/dashboard')
    fireEvent.click(screen.getByLabelText('Abrir asistente IaRadio'))
    fireEvent.change(screen.getByLabelText('Escribe lo que necesitas'), { target: { value: 'dame mi link' } })
    fireEvent.click(screen.getByLabelText('Enviar'))
    await screen.findByText('ok')
    expect(screen.getByText('armador cerrado')).toBeDefined()
    unmount()

    reply({ has_page: true, page_url: 'https://x/sitio/pepe', edit: true })
    renderAt('/app/dashboard')
    fireEvent.click(screen.getByLabelText('Abrir asistente IaRadio'))
    fireEvent.change(screen.getByLabelText('Escribe lo que necesitas'), { target: { value: 'quiero cambiar mi página' } })
    fireEvent.click(screen.getByLabelText('Enviar'))
    await screen.findByText('armador abierto')
  })

  it('a product photo is uploaded and goes with the next request', async () => {
    URL.createObjectURL = vi.fn(() => 'blob:preview')
    URL.revokeObjectURL = vi.fn()
    post.mockImplementation((url: string) => {
      if (url === '/copilot/photo') return Promise.resolve({ data: { url: 'https://x/api/v1/radio/audio/products/u1/a.jpg' } })
      if (url === '/copilot/voice') return Promise.resolve({ data: PENDING })
      return Promise.resolve({ data: {} })
    })
    const { container } = renderAt('/app/dashboard')
    fireEvent.click(screen.getByLabelText('Abrir asistente IaRadio'))
    const input = container.querySelector('input[type=file]') as HTMLInputElement
    fireEvent.change(input, { target: { files: [new File(['jpg'], 'tinte.jpg', { type: 'image/jpeg' })] } })
    await screen.findByText('Foto lista: dime qué producto es.')

    fireEvent.change(screen.getByLabelText('Escribe lo que necesitas'), { target: { value: 'agrega este producto, tinte a 450' } })
    fireEvent.click(screen.getByLabelText('Enviar'))
    await screen.findByText('¿Lo hago?')
    const form = post.mock.calls.find(([u]) => u === '/copilot/voice')?.[1] as FormData
    expect(form.get('text')).toBe('agrega este producto, tinte a 450')
    expect(form.get('photo_url')).toBe('https://x/api/v1/radio/audio/products/u1/a.jpg')
    expect(post).not.toHaveBeenCalledWith('/copilot/chat', expect.anything(), expect.anything())
    expect(screen.queryByText('Foto lista: dime qué producto es.')).toBeNull()
  })

  it('writes data only after the owner says "Sí, hazlo"', async () => {
    post.mockImplementation((url: string) => {
      if (url === '/copilot/chat') return Promise.resolve({ data: PENDING })
      if (url === '/copilot/confirm') {
        return Promise.resolve({
          data: { reply: 'Listo, ya está en tu catálogo.', actions: [{ tool: 'create_product', summary: 'Producto "Tinte" agregado ($450).' }], pending_confirmation: null },
        })
      }
      return Promise.resolve({ data: {} })
    })
    renderAt('/app/dashboard')
    fireEvent.click(screen.getByLabelText('Abrir asistente IaRadio'))
    expect(screen.getByText(/Hola, Barbería Don Pepe/)).toBeDefined()

    fireEvent.change(screen.getByLabelText('Escribe lo que necesitas'), { target: { value: 'agrega tinte a 450' } })
    fireEvent.click(screen.getByLabelText('Enviar'))
    await screen.findByText('Agregar "Tinte" al catálogo a $450.')
    expect(post).toHaveBeenCalledWith('/copilot/chat', { message: 'agrega tinte a 450', history: [] }, { timeout: 45000 })
    expect(post).not.toHaveBeenCalledWith('/copilot/confirm', expect.anything())

    fireEvent.click(screen.getByText('Sí, hazlo'))
    await screen.findByText('Listo, ya está en tu catálogo.')
    expect(post).toHaveBeenCalledWith('/copilot/confirm', { confirmation_id: 'tok-1', approve: true })
    expect(screen.getByText(/Producto "Tinte" agregado/)).toBeDefined()
    expect(screen.queryByText('¿Lo hago?')).toBeNull()
    await waitFor(() => expect(setUser).toHaveBeenCalledWith({ role: 'advertiser', slug: 'barberia' }))
  })

  it('"Cancelar" discards the pending change', async () => {
    post.mockImplementation((url: string) =>
      Promise.resolve({
        data: url === '/copilot/chat' ? PENDING : { reply: 'Cancelado, no cambié nada.', actions: [], pending_confirmation: null },
      }),
    )
    renderAt('/app/dashboard')
    fireEvent.click(screen.getByLabelText('Abrir asistente IaRadio'))
    fireEvent.click(screen.getByText('Agregar un producto'))
    await screen.findByText('¿Lo hago?')
    fireEvent.click(screen.getByText('Cancelar'))
    await screen.findByText('Cancelado, no cambié nada.')
    expect(post).toHaveBeenCalledWith('/copilot/confirm', { confirmation_id: 'tok-1', approve: false })
    // Nada se guardó: no se vuelve a pedir el perfil (la lista de "deja listo" sí se lee al abrir).
    expect(get).not.toHaveBeenCalledWith('/me')
  })

  it('a new promo shows the full preview with "Sí, mándala" / "Cambiar"; "Cambiar" sends nothing and asks what to change', async () => {
    const summary = 'Promo para todos tus clientes:\n\n«2x1 en fundas»\n\nLe llega: 3 clientes la ven en su chat.'
    post.mockResolvedValue({
      data: { reply: summary, actions: [], pending_confirmation: { confirmation_id: 'tok-p', tool: 'send_promo', summary } },
    })
    renderAt('/app/dashboard')
    fireEvent.click(screen.getByLabelText('Abrir asistente IaRadio'))
    fireEvent.change(screen.getByLabelText('Escribe lo que necesitas'), { target: { value: 'manda una promo de 2x1 en fundas' } })
    fireEvent.click(screen.getByLabelText('Enviar'))
    await screen.findByText('Sí, mándala')
    fireEvent.click(screen.getByText('Cambiar'))
    await screen.findByText(/¿Qué le cambio\?/)
    expect(screen.queryByText('Sí, mándala')).toBeNull()
    expect(post).not.toHaveBeenCalledWith('/copilot/confirm', expect.anything())
    expect((screen.getByLabelText('Escribe lo que necesitas') as HTMLInputElement).disabled).toBe(false)
  })
})
