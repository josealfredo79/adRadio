import { fireEvent, render, screen } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import AgentChat from '@/components/AgentChat'
import { getSiteTheme } from '@/pages/publicSite/theme'

// Catálogo en el chat web (2026-12-11): sin links largos en el texto (la
// tarjeta ya lleva al producto) y "Ver catálogo completo" si no cupieron todos.

const get = vi.fn()
const post = vi.fn()
vi.mock('@/lib/api', () => ({
  default: { get: (...a: unknown[]) => get(...a), post: (...a: unknown[]) => post(...a) },
  getApiError: () => 'error',
}))
vi.mock('@/components/MascotSmart', () => ({ default: () => null }))
vi.mock('@/components/Mascot3D', () => ({ default: () => null }))
vi.mock('@/lib/useSpeaker', () => ({
  useSpeaker: () => ({ speak: vi.fn(), unlock: vi.fn(), stop: vi.fn(), speaking: false, muted: false, toggleMute: vi.fn() }),
}))

const BUSINESS = { advertiser_id: 'a1', name: 'CityCell', agent: 'Asistente', color: '#7c3aed', greeting: '' }
const ID = '7b3ea3ec-0d04-479f-b956-0a675d8c1df4'
const LINK = `https://www.iaradio.online/p/${ID}/f65e50e7-987c-4afa-bc0b-a985ba75e279`
const CARD = { name: 'Cargador marca', price: '$120', url: `/p/${ID}/x`, photo_url: '' }

function renderChat(onClose = vi.fn()) {
  render(
    <AgentChat
      business={BUSINESS}
      theme={getSiteTheme('medianoche')}
      voiceBase="/public/site/citycell"
      prefill={null}
      onClose={onClose}
      layout="screen"
    />,
  )
  return onClose
}

async function ask(text: string) {
  fireEvent.change(await screen.findByPlaceholderText('Mensaje'), { target: { value: text } })
  fireEvent.click(screen.getByLabelText('Enviar'))
}

function reply(data: Record<string, unknown>) {
  post.mockImplementation((url: string) =>
    Promise.resolve({ data: url.endsWith('/chat-session') ? { session_id: 's1' } : { session_id: 's1', ...data } }),
  )
}

describe('Catálogo en el chat web', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    Element.prototype.scrollTo = vi.fn()
    Element.prototype.scrollIntoView = vi.fn()
    get.mockResolvedValue({ data: { messages: [] } })
  })

  it('hides_product_links_when_cards_show_them', async () => {
    reply({ reply: `📋 Nuestro catálogo:\n\n• Cargador marca — $120\n  ${LINK}`, cards: [CARD] })
    renderChat()
    await ask('¿Qué productos tienen?')
    expect(await screen.findByText(/Cargador marca — \$120/)).toBeInTheDocument()
    expect(screen.queryByText(/iaradio\.online\/p\//)).not.toBeInTheDocument()
    expect(screen.queryByText('Ver catálogo completo')).not.toBeInTheDocument()
  })

  it('keeps_links_without_cards', async () => {
    reply({ reply: `Mira: ${LINK}`, cards: [] })
    renderChat()
    await ask('hola')
    expect(await screen.findByText(/iaradio\.online\/p\//)).toBeInTheDocument()
  })

  it('full_catalog_button_closes_chat_and_scrolls_on_the_same_page', async () => {
    window.history.pushState({}, '', '/sitio/citycell')
    const section = document.createElement('section')
    section.id = 'catalogo'
    document.body.appendChild(section)
    reply({ reply: `📋 Tenemos *100 productos*. Aquí van algunos:\n\n• Cargador marca — $120\n  ${LINK}`,
      cards: [CARD], catalog_url: '/sitio/citycell#catalogo' })
    const onClose = renderChat()
    await ask('¿Qué productos tienen?')
    const btn = await screen.findByText('Ver catálogo completo')
    expect(btn.closest('a')).toHaveAttribute('href', '/sitio/citycell#catalogo')
    fireEvent.click(btn)
    expect(onClose).toHaveBeenCalled()
    expect(section.scrollIntoView).toHaveBeenCalled()
    section.remove()
  })
})
