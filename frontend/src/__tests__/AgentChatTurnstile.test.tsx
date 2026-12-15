import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import AgentChat from '@/components/AgentChat'
import { getSiteTheme } from '@/pages/publicSite/theme'

// Turnstile en el chat (docs/specs/2026-12-10-turnstile.md, caso 5 y el arreglo del revisor):
// solo el primer mensaje anónimo lleva verificación; si la plática venció (30 min) y el
// servidor la pide otra vez, el chat saca una nueva y reintenta solo.

const post = vi.fn()
vi.mock('@/lib/api', () => ({
  default: { get: vi.fn(() => Promise.resolve({ data: {} })), post: (...a: unknown[]) => post(...a) },
  getApiError: () => 'error',
}))
const token = vi.hoisted(() => ({ n: 0 }))
vi.mock('@/lib/turnstile', () => ({ getTurnstileToken: vi.fn(async () => `ts-${++token.n}`), prefetchTurnstileToken: vi.fn() }))
vi.mock('@/components/MascotSmart', () => ({ default: () => null }))
vi.mock('@/components/Mascot3D', () => ({ default: () => null }))
vi.mock('@/lib/useSpeaker', () => ({
  useSpeaker: () => ({ speak: vi.fn(), unlock: vi.fn(), stop: vi.fn(), speaking: false, muted: false, toggleMute: vi.fn() }),
}))

const BUSINESS = { advertiser_id: 'a1', name: 'CityCell', agent: 'Asistente', color: '#7c3aed', greeting: '' }

function renderChat() {
  return render(
    <AgentChat business={BUSINESS} theme={getSiteTheme('medianoche')} voiceBase="/public/site/citycell"
      joinPath="/q/citycell" customerName="" prefill={null} onClose={() => {}} layout="screen" />,
  )
}

async function ask(text: string) {
  fireEvent.change(await screen.findByPlaceholderText('Mensaje'), { target: { value: text } })
  fireEvent.click(screen.getByLabelText('Enviar'))
}

const chatCalls = () => post.mock.calls.filter((c) => String(c[0]).startsWith('/widget/chat/'))

describe('Turnstile en el chat anónimo', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    token.n = 0
    Element.prototype.scrollTo = vi.fn()
    Element.prototype.scrollIntoView = vi.fn()
  })

  it('only the first anonymous message carries a token', async () => {
    post.mockResolvedValue({ data: { reply: 'Hola', session_id: 's1', cards: [] } })
    renderChat()
    await ask('hola')
    await screen.findByText('Hola')
    await ask('¿y mañana?')
    await waitFor(() => expect(chatCalls()).toHaveLength(2))
    expect(chatCalls()[0][1]).toMatchObject({ session_id: null, turnstile_token: 'ts-1' })
    expect(chatCalls()[1][1]).toMatchObject({ session_id: 's1', turnstile_token: undefined })
  })

  it('an expired chat gets a fresh token and retries once, without showing the error', async () => {
    post
      .mockResolvedValueOnce({ data: { reply: 'Hola', session_id: 's1', cards: [] } })
      .mockResolvedValueOnce({ data: { reply: 'No pudimos confirmar que eres persona.', session_id: 's1', cards: [], turnstile: true } })
      .mockResolvedValueOnce({ data: { reply: 'Mañana abrimos a las 9', session_id: 's2', cards: [] } })
    renderChat()
    await ask('hola')
    await screen.findByText('Hola')
    await ask('¿y mañana?')
    expect(await screen.findByText('Mañana abrimos a las 9')).toBeDefined()
    expect(screen.queryByText(/confirmar que eres persona/)).toBeNull()
    expect(chatCalls()[2][1]).toMatchObject({ session_id: null, turnstile_token: 'ts-2' })
  })
})
