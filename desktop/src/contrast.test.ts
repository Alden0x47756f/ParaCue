import { describe, expect, it } from 'vitest'
import { around, fits, summary, type Comparison } from './contrast'
const result: Comparison = {
  segment: 0,
  from_ms: 0,
  to_ms: 5000,
  track: 1,
  visual: 'ok',
  smile: true,
  cue: true,
  voice_share: 0.72,
  baseline: [0.4, 0.1, 0.5],
  adjusted: [0.554, 0.1, 0.346],
  branches: { V: [0.05, 0.1, 0.85], AT: [0.75, 0.1, 0.15], A: [0.5, 0.2, 0.3], T: [0.7, 0.1, 0.2] },
}
describe('声画对照', () => {
  it('keeps nearby windows inside the actual segment', () => {
    expect(around(3000, 1000, 40000)).toEqual([1000, 6000])
    expect(around(12000, 1000, 40000)).toEqual([9500, 14500])
    expect(around(40000, 1000, 40000)).toEqual([35000, 40000])
    expect(around(40, 0, 1550)).toEqual([0, 1550])
  })
  it('rejects empty, oversized and out-of-segment times', () => {
    expect(fits(10, 90000, 10, 510)).toBe(true)
    expect(fits(10, 90000, 10, 30010)).toBe(true)
    for (const [a, b] of [
      [0, 1500],
      [10, 509],
      [10, 30011],
      [NaN, 900],
      [10, Infinity],
      [85000, 90001],
    ])
      expect(fits(10, 90000, a, b)).toBe(false)
  })
  it('switches without changing the cached scores or the visible smile', () => {
    expect(summary(result, false)).toMatchObject({ weight: 0.5, title: '正向' })
    expect(summary(result, true)).toMatchObject({ weight: 0.72, title: '负向', previous: '正向' })
    expect(summary(result, false).title).toBe('正向')
    expect(result.smile).toBe(true)
  })
  it('distinguishes unknown tone, conflicting input, and agreement', () => {
    const steady = { ...result, cue: false, adjusted: result.baseline, voice_share: 0.5 }
    expect(summary({ ...steady, tone_known: false }, true).reason).toContain('没有识别')
    expect(summary({ ...steady, tone_known: true }, true).reason).toContain('线索不足')
    const same = { ...steady.branches, AT: steady.branches.V }
    expect(summary({ ...steady, branches: same }, true).reason).toContain('一致')
    const mixed = { ...same, V: steady.branches.AT }
    expect(summary({ ...steady, branches: mixed }, true).reason).toContain('未偏负')
  })
  it('shows fallback rather than a fake voice weight', () => {
    const fallback = {
      ...result,
      voice_share: null,
      adjusted: result.baseline,
      branches: { V: result.branches.V },
    }
    expect(summary(fallback, true)).toMatchObject({ weight: null, source: '仅画面', title: '正向' })
    expect(
      summary({ ...fallback, visual: 'multiple', branches: { AT: result.branches.AT } }, false).why,
    ).toContain('多人')
  })
})
