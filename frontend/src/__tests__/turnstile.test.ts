import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const get = vi.fn()
vi.mock('@/lib/api', () => ({ default: { get: (...a: unknown[]) => get(...a) } }))

import { _resetTurnstileForTests, getTurnstileToken } from '@/lib/turnstile'

// Turnstile falso: cada render entrega un token nuevo (como Cloudflare).
function fakeTurnstile() {
  let n = 0
  const api = {
    render: vi.fn((_el: HTMLElement, opts: Record<string, unknown>) => {
      n += 1
      const token = `tok-${n}`
      setTimeout(() => (opts.callback as (t: string) => void)(token), 0)
      return `w${n}`
    }),
    remove: vi.fn(),
  }
  window.turnstile = api
  return api
}

describe('Turnstile (spec 2026-12-10-turnstile)', () => {
  beforeEach(() => {
    _resetTurnstileForTests()
    get.mockReset()
  })
  afterEach(() => {
    delete window.turnstile
  })

  it('caso 1: without a site key it asks for nothing and loads nothing', async () => {
    get.mockResolvedValue({ data: { site_key: '' } })
    expect(await getTurnstileToken()).toBeUndefined()
    expect(document.querySelector('script[src*="challenges.cloudflare.com"]')).toBeNull()
  })

  it('caso 7: every send gets a fresh single-use token and cleans up', async () => {
    get.mockResolvedValue({ data: { site_key: '0x4AAA' } })
    const ts = fakeTurnstile()
    const a = await getTurnstileToken()
    const b = await getTurnstileToken()
    expect([a, b]).toEqual(['tok-1', 'tok-2'])
    expect(ts.render).toHaveBeenCalledTimes(2)
    expect(ts.render.mock.calls[0][1]).toMatchObject({ sitekey: '0x4AAA', appearance: 'interaction-only' })
    expect(ts.remove).toHaveBeenCalledTimes(2)
    expect(get).toHaveBeenCalledTimes(1) // la llave se pide una vez
  })

  it('caso 6: if the site key cannot be read it sends without a token (the server decides)', async () => {
    get.mockRejectedValue(new Error('red'))
    expect(await getTurnstileToken()).toBeUndefined()
  })
})
