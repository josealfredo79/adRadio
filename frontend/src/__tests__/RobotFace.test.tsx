import { act, render } from '@testing-library/react'
import { readFileSync, readdirSync, statSync } from 'fs'
import { join } from 'path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import RobotFace from '@/components/RobotFace'
import { BRAND_DARK, BRAND_GREEN, BRAND_ORANGE, inkFor } from '@/components/RobotGlyph'

// El robot-radio reemplaza a la mascota redonda (docs/specs/2026-12-01-robot-en-todos-lados.md).

const expr = (c: HTMLElement) => c.querySelector('[data-expression]')?.getAttribute('data-expression')
const part = (c: HTMLElement, p: string) => c.querySelector(`[data-part="${p}"]`)

afterEach(() => vi.restoreAllMocks())

describe('RobotFace', () => {
  it('robot_reposo_es_contento', () => {
    const { container } = render(<RobotFace mood="idle" />)
    expect(expr(container)).toBe('contento')
    expect(container.querySelector('.rf-float')).not.toBeNull()
    expect(part(container, 'waves')).toBeNull()
  })

  it('robot_pensando', () => {
    for (const mood of ['thinking', 'confused'] as const) {
      const { container, unmount } = render(<RobotFace mood={mood} />)
      expect(expr(container)).toBe('pensando')
      expect(part(container, 'needle')?.getAttribute('class')).toContain('rf-needle')
      expect(part(container, 'mouth')?.getAttribute('d')).toBe('M91.5 119.5H119.5')
      unmount()
    }
  })

  it('robot_habla_mueve_boca_con_la_voz', () => {
    let frame: FrameRequestCallback | null = null
    vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => {
      frame = cb
      return 1
    })
    vi.spyOn(window, 'cancelAnimationFrame').mockImplementation(() => {})
    let level = 0
    const { container } = render(<RobotFace mood="speaking" getLevel={() => level} />)
    expect(expr(container)).toBe('alaire')
    expect(part(container, 'waves')).not.toBeNull()
    const mouth = part(container, 'mouth') as SVGEllipseElement
    const run = (n: number) => {
      for (let i = 0; i < n; i++) act(() => frame?.(performance.now()))
    }
    run(10)
    const closed = Number(mouth.getAttribute('ry'))
    level = 1
    run(10)
    const open = Number(mouth.getAttribute('ry'))
    expect(closed).toBeLessThan(3.5)
    expect(open).toBeGreaterThan(10)
    // Con medidor, la boca no lleva la animación fija.
    expect(mouth.getAttribute('class') ?? '').not.toContain('rf-talk')
  })

  it('robot_habla_sin_medidor_anima_boca', () => {
    const { container } = render(<RobotFace mood="speaking" />)
    expect(part(container, 'mouth')?.getAttribute('class')).toContain('rf-talk')
  })

  it('robot_escucha_ondas_con_volumen', () => {
    const { container, rerender } = render(<RobotFace mood="listening" volume={0} />)
    const quiet = Number((part(container, 'waves') as SVGGElement).style.opacity)
    rerender(<RobotFace mood="listening" volume={1} />)
    const loud = Number((part(container, 'waves') as SVGGElement).style.opacity)
    expect(expr(container)).toBe('contento')
    expect(loud).toBeGreaterThan(quiet)
  })

  it('robot_feliz_guina', () => {
    const { container } = render(<RobotFace mood="happy" />)
    expect(expr(container)).toBe('guino')
    expect(part(container, 'needle')).toBeNull()
  })

  it('robot_color_del_negocio_con_contraste', () => {
    // CityCell (morado oscuro): cabeza morada, rasgos blancos, antena naranja.
    const { container } = render(<RobotFace mood="idle" color="#7048e8" />)
    expect(container.querySelector('rect')?.getAttribute('fill')).toBe('#7048e8')
    expect(container.querySelector('circle[r="10"]')?.getAttribute('fill')).toBe(BRAND_ORANGE)
    expect(container.querySelector('circle[r="15.5"]')?.getAttribute('fill')).toBe('#FFFFFF')
    // Colores claros y el verde de la marca: rasgos oscuros.
    expect(inkFor('#ffd43b')).toBe(BRAND_DARK)
    expect(inkFor(BRAND_GREEN)).toBe(BRAND_DARK)
    expect(inkFor('#1e3a8a')).toBe('#FFFFFF')
    // Color raro: no se rompe.
    expect(inkFor('rojo')).toBe(BRAND_DARK)
  })

  it('robot_respeta_menos_movimiento', () => {
    const { container } = render(<RobotFace mood="thinking" />)
    const css = container.querySelector('style')?.textContent ?? ''
    const reduced = css.slice(css.indexOf('prefers-reduced-motion'))
    for (const cls of ['.rf-float', '.rf-tilt', '.rf-needle']) expect(reduced).toContain(cls)
  })
})

describe('ya no queda la mascota vieja', () => {
  const src = join(__dirname, '..')
  const files = (dir: string): string[] =>
    readdirSync(dir).flatMap((f) => {
      const p = join(dir, f)
      if (statSync(p).isDirectory()) return f === '__tests__' ? [] : files(p)
      return /\.(tsx?|css)$/.test(f) ? [p] : []
    })

  it('ya_no_queda_mascota_vieja', () => {
    const offenders = files(src).filter((f) => /MascotSmart|MascotStatic|Mascot3D/.test(readFileSync(f, 'utf8')))
    expect(offenders).toEqual([])
  })

  it('sitio_sin_prueba_ab_mascota', () => {
    const offenders = files(src).filter((f) => /mascotAb|trackMascot|iaradio_mascot_ab/.test(readFileSync(f, 'utf8')))
    expect(offenders).toEqual([])
  })
})
