import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const get = vi.fn()
vi.mock('@/lib/api', () => ({ default: { get: (...a: unknown[]) => get(...a) } }))

import { _resetTurnstileForTests, getTurnstileToken, prefetchTurnstileToken } from '@/lib/turnstile'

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

  it('a token fetched when the chat opens is used on the first send, only once', async () => {
    get.mockResolvedValue({ data: { site_key: '0x4AAA' } })
    const ts = fakeTurnstile()
    prefetchTurnstileToken()
    prefetchTurnstileToken() // abrir dos veces no saca dos
    expect(await getTurnstileToken()).toBe('tok-1')
    expect(await getTurnstileToken()).toBe('tok-2') // el adelantado ya se gastó
    expect(ts.render).toHaveBeenCalledTimes(2)
  })

  it('an old prefetched token is not reused (Cloudflare expires them)', async () => {
    get.mockResolvedValue({ data: { site_key: '0x4AAA' } })
    fakeTurnstile()
    const now = vi.spyOn(Date, 'now').mockReturnValue(1_000_000)
    prefetchTurnstileToken()
    now.mockReturnValue(1_000_000 + 250_000)
    expect(await getTurnstileToken()).toBe('tok-2')
    now.mockRestore()
  })

  it('if the prefetch failed it tries again on send', async () => {
    get.mockResolvedValue({ data: { site_key: '0x4AAA' } })
    let n = 0
    window.turnstile = {
      render: vi.fn((_el: HTMLElement, opts: Record<string, unknown>) => {
        n += 1
        const k = n
        setTimeout(() => (k === 1 ? (opts['error-callback'] as () => void)() : (opts.callback as (t: string) => void)('tok-ok')), 0)
        return `w${k}`
      }),
      remove: vi.fn(),
    }
    prefetchTurnstileToken()
    expect(await getTurnstileToken()).toBe('tok-ok')
  })

  it('when Cloudflare asks to tap the box it shows a hint and waits longer than 30 s', async () => {
    vi.useFakeTimers()
    try {
      get.mockResolvedValue({ data: { site_key: '0x4AAA' } })
      let opts: Record<string, unknown> = {}
      window.turnstile = {
        render: vi.fn((_el: HTMLElement, o: Record<string, unknown>) => {
          opts = o
          return 'w1'
        }),
        remove: vi.fn(),
      }
      const p = getTurnstileToken()
      await vi.advanceTimersByTimeAsync(0)
      ;(opts['before-interactive-callback'] as () => void)()
      expect(document.body.textContent).toContain('Toca la casilla para seguir')
      await vi.advanceTimersByTimeAsync(60000) // ya pasaron los 30 s normales
      ;(opts.callback as (t: string) => void)('tok-tocado')
      expect(await p).toBe('tok-tocado')
      expect(document.body.textContent).not.toContain('Toca la casilla')
    } finally {
      vi.useRealTimers()
    }
  })
})
