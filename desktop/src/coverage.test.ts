import { describe, expect, it } from 'vitest'
import type { Overview, Signal } from './api'
import {
  bounds,
  include,
  intersects,
  restrict,
  segmentCoverage,
  segmentForRange,
  nearby,
  type Span,
} from './coverage'

describe('同步观看的源时间覆盖', () => {
  it('从合并时间轴选择片段时按范围定位，重叠处保留当前片段，跨空白区交由弹窗校验', () => {
    const spans: Overview['segments'] = { 0: [0, 4000], 1: [10000, 15000], 2: [12000, 16000] }
    expect(segmentForRange(spans, [100, 4000], 2)).toBe(0)
    expect(segmentForRange(spans, [13000, 14000], 1)).toBe(1)
    expect(segmentForRange(spans, [13000, 14000], 0)).toBe(2)
    expect(segmentForRange(spans, [3000, 12000], 1)).toBe(1)
    expect(segmentForRange(spans, null, 2)).toBe(2)
  })
  const ranges: Span[] = [
    [0, 5000],
    [10000, 15000],
  ]
  it('后台先出结果时，播放到段尾再显示，不借用跳过区间', () => {
    const parts = [0, 5000, 10000].map((t) => ({ from_ms: t, to_ms: t + 5000 }))
    expect(nearby(parts, 2300, [[0, 2301]])).toBeUndefined()
    expect(nearby(parts, 5200, [[0, 5201]])).toBe(parts[0])
    expect(
      nearby(parts, 10200, [
        [0, 5400],
        [10000, 10201],
      ]),
    ).toBeUndefined()
    expect(nearby(parts, 10300, ranges)).toBe(parts[2])
    expect(nearby(parts, 9600)).toBe(parts[1])
  })
  it('旧会话先看后段再回到开头，也能合并全部片段', () => {
    const segments = { 0: [10000, 15000] as Span, 1: [0, 5000] as Span, 2: [0, 2000] as Span }
    expect(segmentCoverage(segments, null)).toEqual(ranges)
    expect(segmentCoverage(segments, 0)).toEqual([[10000, 15000]])
    expect(segmentCoverage(segments, 1)).toEqual([[0, 5000]])
    expect(segmentCoverage(segments, 3)).toEqual([])
  })
  it('初期已看两秒占满轴，快进留下空段，回看按并集补齐', () => {
    expect(bounds([[0, 2000]], 0, 90000)).toEqual([0, 2000])
    expect(bounds([[12000, 14000]], 0, 30000)).toEqual([12000, 14000])
    expect(bounds(ranges, 0, 90000)).toEqual([0, 15000])
    expect(bounds(ranges, 0, 12000)).toEqual([0, 12000])
    expect(bounds(ranges, 0, 9200)).toEqual([0, 5000])
    expect(include([[10000, 15000]], 0, 5000)).toEqual(ranges)
    expect(include(ranges, 2000, 4000)).toEqual(ranges)
    expect(include(ranges, 5000, 10000)).toEqual([[0, 15000]])
    expect(include(ranges, 4000, 14000)).toEqual([[0, 15000]])
    expect(include(ranges, 6000, 7000)).toEqual([
      [0, 5000],
      [6000, 7000],
      [10000, 15000],
    ])
    expect(intersects(ranges, 5000, 10000)).toEqual(false)
  })
  it('语音、表情和曲线均不跨越空段，保留跨界台词和动作峰值', () => {
    function event(start_ms: number, end_ms: number, peak_ms?: number) {
      return { start_ms, end_ms, data: { peak_ms } } as Signal
    }
    const a = event(4900, 6000, 5010),
      b = event(9900, 10300, 10200),
      c = event(6000, 6400)
    const input: Overview = {
      watermark_seq: 4,
      series: {
        pitch: [
          [30, 1],
          [4950, 2],
          [5000, 3],
          [8990, 3],
          [10500, 4],
          [14900, 5],
          [15000, 6],
        ],
      },
      speech: [[2500, 12300]],
      gaps: [[6500, 7000, 'lost']],
      emotions: [[4000, 12000, [0.4, 0.6]]],
      trend: [[4000, 12000, [0.5, 0.5], 'f1', true, 2, false]],
      events: [a, b, c],
      transcript: [a, b, c],
    }
    const result = restrict(input, ranges)
    expect(result.speech).toEqual([
      [2500, 5000],
      [10000, 12300],
    ])
    expect(result.emotions).toEqual([
      [4000, 5000, [0.4, 0.6]],
      [10000, 12000, [0.4, 0.6]],
    ])
    expect(result.gaps).toEqual([])
    expect(result.trend).toEqual([
      [4000, 5000, [0.5, 0.5], 'f1', true, 2, false],
      [10000, 12000, [0.5, 0.5], 'f1', true, 2, false],
    ])
    expect(result.events).toEqual([b])
    expect(result.transcript).toEqual([a, b])
    expect(result.series.pitch).toEqual([
      [30, 1],
      [4950, 2],
      [5000, null],
      [10500, 4],
      [14900, 5],
      [15000, null],
    ])
    expect(input.speech).toEqual([[2500, 12300]])
  })
})
