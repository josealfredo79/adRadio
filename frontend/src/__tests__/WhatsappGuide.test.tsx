import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import api from '@/lib/api'
import WhatsappGuide from '@/components/WhatsappGuide'
import WhatsappGuideCard from '@/components/WhatsappGuideCard'
import WhatsappWizard from '@/components/WhatsappWizard'
import { GUIDE } from '@/lib/whatsappGuideScript'

// docs/specs/2026-12-08-conectar-whatsapp-guiado.md — la guía con la mascota.
vi.mock('@/lib/api', () => ({
  default: { get: vi.fn(() => new Promise(() => {})), post: vi.fn(() => Promise.resolve({ data: {} })) },
  getApiError: (_e: unknown, fallback: string) => fallback,
}))
const speak = vi.hoisted(() => vi.fn(() => Promise.resolve()))
const muted = vi.hoisted(() => ({ value: false }))
vi.mock('@/lib/useSpeaker', () => ({
  useSpeaker: () => ({
    speak, stop: vi.fn(), unlock: vi.fn(), speaking: false, muted: muted.value,
    setMuted: (v: boolean) => { muted.value = v }, level: () => 0,
  }),
}))
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { role: 'advertiser' } }) }))
// three.js no corre en jsdom: la mascota se cambia por una que enseña su cara.
vi.mock('@/components/Mascot3D', () => ({
  default: ({ mood }: { mood: string }) => <div data-testid="mascot3d">{mood}</div>,
}))

function renderGuide(props: Partial<Parameters<typeof WhatsappGuide>[0]> = {}) {
  const connect = props.connect ?? vi.fn(() => Promise.resolve())
  const onClose = props.onClose ?? vi.fn()
  render(
    <MemoryRouter>
      <WhatsappGuide connect={connect} onClose={onClose} initialStep={props.initialStep} />
    </MemoryRouter>,
  )
  return { connect, onClose }
}

const mood = async () => (await screen.findByTestId('mascot3d')).textContent
const tap = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))

beforeEach(() => {
  speak.mockClear()
  muted.value = false
  vi.mocked(api.post).mockReset()
  vi.mocked(api.post).mockResolvedValue({ data: {} })
})

describe('WhatsappGuide', () => {
  it('caso 1: shows the 3D mascot greeting out loud with the 3 WhatsApp kinds', async () => {
    renderGuide()
    expect(await screen.findByTestId('mascot3d')).toBeDefined()
    expect(speak).toHaveBeenCalledWith(GUIDE.start.say)
    expect(screen.getByText(/qué WhatsApp tiene el número/)).toBeDefined()
    for (const b of ['WhatsApp Business', 'WhatsApp normal', 'Chip nuevo sin WhatsApp']) {
      expect(screen.getByRole('button', { name: new RegExp(b) })).toBeDefined()
    }
  })

  it('caso 2: every step is said out loud, shown in the bubble, and has Repetir / No me sale', async () => {
    renderGuide()
    tap(/WhatsApp normal/)
    expect(speak).toHaveBeenLastCalledWith(GUIDE.switchApp.say)
    expect(screen.getByText(GUIDE.switchApp.say)).toBeDefined()
    speak.mockClear()
    tap(/Repetir/)
    expect(speak).toHaveBeenCalledWith(GUIDE.switchApp.say)
    expect(screen.getByRole('button', { name: /No me sale/ })).toBeDefined()
    expect(screen.getByRole('button', { name: /Ya lo hice/ })).toBeDefined()
  })

  it('caso 2: with the voice muted it still works by reading', async () => {
    muted.value = true
    renderGuide()
    expect(screen.getByText(GUIDE.start.say)).toBeDefined()
    expect(screen.getByRole('button', { name: 'Activar la voz' })).toBeDefined()
    tap(/WhatsApp Business/)
    expect(screen.getByText(GUIDE.bizAge.say)).toBeDefined()
  })

  it('caso 3: Business over a week explains the 4 Meta screens and waits thinking while Meta is open', async () => {
    let finish: () => void = () => {}
    const connect = vi.fn(() => new Promise<void>((r) => { finish = r }))
    renderGuide({ connect })
    tap(/WhatsApp Business/)
    tap(/Más de una semana/)
    expect(screen.getByText(/Elige "Conectar tu app WhatsApp Business"/)).toBeDefined()
    expect(screen.getByText(/Acepta en tu celular/)).toBeDefined()
    tap(/Abrir Meta/)
    expect(connect).toHaveBeenCalled()
    expect(screen.getByText(/Aquí te espero/)).toBeDefined()
    expect(await mood()).toBe('thinking')
    await act(async () => finish())
  })

  it('caso 4: back from Meta connected, the mascot is happy and reminds to open the app', async () => {
    renderGuide({ initialStep: 'metaIntro' })
    tap(/Abrir Meta/)
    await screen.findByText(/Tu bot ya contesta en tu WhatsApp/)
    expect(await mood()).toBe('happy')
    expect(screen.getByText(/catorce días/)).toBeDefined()
    expect(screen.getByRole('button', { name: /Compartir mi liga/ })).toBeDefined()
  })

  it('caso 5: closed Meta → confused, explains it in plain words, offers retry / notify / help', async () => {
    const connect = vi.fn(() => Promise.reject(new Error('Cerraste la ventana de Meta antes de terminar.')))
    renderGuide({ initialStep: 'metaIntro', connect })
    tap(/Abrir Meta/)
    await screen.findByText(/No se terminó la conexión/)
    expect(await mood()).toBe('confused')
    expect(screen.getByText(/no cumple la semana/)).toBeDefined()
    for (const b of [/Intentar otra vez/, /Avísame en 7 días/, /Pedir ayuda/]) expect(screen.getByRole('button', { name: b })).toBeDefined()
  })

  it('caso 5: number taken / other errors get their own explanation and help lands in the Inbox', async () => {
    const connect = vi.fn(() => Promise.reject(new Error('Ese número ya está conectado a otra cuenta de IaRadio.')))
    renderGuide({ initialStep: 'metaIntro', connect })
    tap(/Abrir Meta/)
    await screen.findByText(/ya está conectado en otra cuenta/)
    tap(/Pedir ayuda/)
    await screen.findByText(/Te escribimos pronto/)
    expect(api.post).toHaveBeenCalledWith('/me/whatsapp-connection/help')
  })

  it('caso 5: unknown Meta error → generic explanation with the detail', async () => {
    const connect = vi.fn(() => Promise.reject(new Error('Meta reportó un error: X')))
    renderGuide({ initialStep: 'metaIntro', connect })
    tap(/Abrir Meta/)
    await screen.findByText(/Meta no pudo terminar la conexión/)
    expect(screen.getByText(/Detalle: Meta reportó un error: X/)).toBeDefined()
  })

  it('caso 17: "No sé cuál tengo" explains how to tell them apart by the icon and leads to the right path', async () => {
    renderGuide()
    tap(/No sé cuál tengo/)
    expect(speak).toHaveBeenLastCalledWith(GUIDE.whichApp.say)
    expect(screen.getByText(/letra B → WhatsApp Business/)).toBeDefined()
    expect(screen.getByText(/teléfono → WhatsApp normal/)).toBeDefined()
    tap(/WhatsApp Business/)
    expect(screen.getByText(GUIDE.bizAge.say)).toBeDefined()
  })

  it('caso 6: normal WhatsApp → 4 steps to switch without losing chats; "Ya lo hice" saves the date', async () => {
    renderGuide()
    tap(/WhatsApp normal/)
    expect(screen.getByText(/Acepta pasar tus chats: no pierdes nada/)).toBeDefined()
    tap(/Ya lo hice/)
    await screen.findByText(/Te aviso por WhatsApp en siete días/)
    expect(api.post).toHaveBeenCalledWith('/me/whatsapp-guide/app-started')
    expect(screen.getByRole('button', { name: /Intentar de todos modos/ })).toBeDefined()
  })

  it('caso 6: Business under a week also schedules the 7-day notice', async () => {
    renderGuide()
    tap(/WhatsApp Business/)
    tap(/Menos de una semana/)
    await screen.findByText(/Te aviso por WhatsApp en siete días/)
    expect(api.post).toHaveBeenCalledWith('/me/whatsapp-guide/app-started')
  })

  it('caso 7: new chip offers "Con mi celular" first and then "Rápido hoy" by SMS', async () => {
    const { connect } = renderGuide()
    tap(/Chip nuevo/)
    const buttons = screen.getAllByRole('button').map((b) => b.textContent ?? '')
    const phone = buttons.findIndex((t) => t.includes('Con mi celular'))
    const quick = buttons.findIndex((t) => t.includes('Rápido hoy'))
    expect(phone).toBeGreaterThanOrEqual(0)
    expect(phone).toBeLessThan(quick)
    tap(/Rápido hoy/)
    expect(screen.getByText(/NO debe tener WhatsApp/)).toBeDefined()
    expect(screen.getByText(/SMS o llamada/)).toBeDefined()
    tap(/Abrir Meta/)
    await waitFor(() => expect(connect).toHaveBeenCalled())
  })
})

describe('WhatsappGuideCard', () => {
  function renderCard(notice: string | null) {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
    qc.setQueryData(['whatsapp-connection'], { status: 'not_connected', guide_notice: notice })
    return render(
      <QueryClientProvider client={qc}>
        <MemoryRouter><WhatsappGuideCard /></MemoryRouter>
      </QueryClientProvider>,
    )
  }

  it('caso 8: "ya puedes conectar" opens the guide', () => {
    renderCard('ready')
    expect(screen.getByText(/Ya puedes conectar tu WhatsApp/)).toBeDefined()
    expect(screen.getByRole('link').getAttribute('href')).toBe('/app/settings?guia=whatsapp#whatsapp')
  })

  it('caso 9: reminds to open WhatsApp Business', () => {
    renderCard('app_inactive')
    expect(screen.getByText(/Abre hoy tu WhatsApp Business/)).toBeDefined()
  })

  it('casos 10 y 11: reconnecting says nothing to do; disconnected offers to reconnect', () => {
    const { unmount } = renderCard('reconnecting')
    expect(screen.getByText(/se está reconectando solo/)).toBeDefined()
    expect(screen.queryByRole('link')).toBeNull()
    unmount()
    renderCard('disconnected')
    expect(screen.getByRole('link', { name: /Volver a conectarlo/ })).toBeDefined()
  })

  it('caso 12: no card when the server sends none (not in the pilot)', () => {
    const { container } = renderCard(null)
    expect(container.textContent).toBe('')
  })
})

describe('WhatsappWizard abre la guía', () => {
  function renderWizard(enabled: boolean, url = '/app/settings', conn: Record<string, unknown> = {}) {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
    qc.setQueryData(['whatsapp-connection'], { status: 'not_connected', ...conn })
    qc.setQueryData(['whatsapp-embedded-config'], { app_id: '1', config_id: 'c', enabled })
    return render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={[url]}><WhatsappWizard /></MemoryRouter>
      </QueryClientProvider>,
    )
  }

  it('caso 1: "Conectar mi WhatsApp" opens the mascot guide', async () => {
    renderWizard(true)
    tap(/Conectar mi WhatsApp/)
    expect(await screen.findByRole('dialog', { name: 'Conectar mi WhatsApp' })).toBeDefined()
    expect(screen.getByText(GUIDE.start.say)).toBeDefined()
  })

  it('caso 8: the notice link (?guia=whatsapp) opens the guide right at the Meta step', async () => {
    renderWizard(true, '/app/settings?guia=whatsapp', { wa_app_since: '2026-12-01', guide_notice: 'ready' })
    expect(await screen.findByText(GUIDE.metaIntro.say)).toBeDefined()
  })

  it('caso 12: outside the pilot there is no guide button', () => {
    renderWizard(false)
    expect(screen.queryByRole('button', { name: /Conectar mi WhatsApp/ })).toBeNull()
    expect(screen.getByText(/Quiero conectar mi WhatsApp/)).toBeDefined()
  })
})
