import { describe, expect, it } from 'vitest'
import type { Signal } from './api'
import { rankScores } from './expressionChart'
import { expressionHeadline, expressionReadout, currentSmile } from './expressionHeadline'
import { displayReadings } from './presentation'
import { current } from './events'

describe('当前表情标题', () => {
  it('连续笑容优先显示，时序和单帧分类独立保留，切换不改笑容分数', () => {
    const rows = rankScores([0.2, 0.04, 0, 0.319, 0.04, 0.08, 0.321], true)
    expect(expressionReadout(rows, 0.83)).toMatchObject({
      primary: '有笑容',
      score: '83%',
      secondary: '厌恶 32% 悲伤 32%',
    })
    expect(expressionReadout(rows)).toMatchObject({
      primary: '暂难区分',
      score: undefined,
      secondary: '厌恶 32% 悲伤 32%',
    })
    const single = rankScores([0.15, 0.8, 0.05, 0, 0, 0, 0])
    expect(expressionReadout(single, 0.83)).toMatchObject({
      primary: '有笑容',
      score: '83%',
      secondary: '愉快 80%',
    })
    expect(expressionReadout(single)).toMatchObject({
      primary: '愉快',
      score: '80%',
      secondary: undefined,
    })
    expect(expressionReadout([])).toBeUndefined()
  })
  it('厌恶 32% 和悲伤 31% 并列，原分数、排序与曲线不变', () => {
    const rows = rankScores([0.21, 0.04, 0, 0.31, 0.04, 0.08, 0.32], true)
    const before = structuredClone(rows)
    expect(expressionHeadline(rows)).toEqual({
      text: '厌恶 / 悲伤',
      paired: true,
      tip: '厌恶 32% 悲伤 31% 分数接近',
    })
    expect(rows).toEqual(before)
    expect(expressionHeadline([])).toBeUndefined()
  })
  it('使用未取整分数，弱首选与前两项接近分别触发，等于阈值不触发', () => {
    expect(expressionHeadline(rankScores([0.449, 0.3, 0, 0.1, 0.05, 0.05, 0.051]))?.tip).toContain(
      '首选分数低',
    )
    expect(expressionHeadline(rankScores([0.5, 0.381, 0, 0.1, 0.019, 0, 0]))?.tip).toContain('分数接近')
    expect(expressionHeadline(rankScores([0.45, 0.33, 0, 0.1, 0.12, 0, 0]))?.paired).toBe(false)
    expect(expressionHeadline(rankScores([0.2, 0.8, 0, 0, 0, 0, 0]))?.text).toBe('愉快')
  })
})

function expr(start_ms: number, smile: number, patch: Partial<Signal> = {}): Signal {
  return {
    session_id: 'video',
    seq: start_ms,
    event_id: 'frame' + start_ms,
    segment_id: 1,
    topic: 'face.expression',
    source: 'pyfeat',
    status: 'ok',
    quality: null,
    track_id: 'f40',
    start_ms,
    end_ms: start_ms,
    data: {
      top: 'disgust',
      dynamics: {
        model: 'deep32-anchored-v1',
        from_ms: 0,
        to_ms: start_ms,
        scores: {},
        smile,
        direction: [0, 0, 0],
        adjusted_smile: 0.1,
      },
    },
    ...patch,
  }
}
describe('笑容独立读数', () => {
  const first = expr(1000, 0.7),
    second = expr(1260, 0.84)
  it('归并到同一显示编号的两条短轨不能凑够连续笑容，当前轨迹有两点后才恢复', () => {
    const a = { ...first, source_track_id: 'f75' }
    const b = { ...second, source_track_id: 'f88' }
    const c = expr(1340, 0.78, { source_track_id: 'f88' })
    expect(currentSmile([a, b], b, 1260, 1)).toBeUndefined()
    expect(currentSmile([a, second], second, 1260, 1)).toBeUndefined()
    expect(currentSmile([a, b, c], c, 1340, 1)).toBe(0.78)
    const box = expr(1350, 0.9, { topic: 'face.box', source_track_id: 'f211' })
    expect(currentSmile([b, c, box], c, 1350, 1)).toBeUndefined()
  })
  it('同人同段连续两点达标才显示最后一帧分数，不改原分类，也不读未来', () => {
    const rows = [first, second, expr(1280, 0.1)]
    expect(currentSmile(rows, second, 1260, 1)).toBe(0.84)
    expect(second.data.top).toBe('disgust')
    expect(currentSmile(rows, second, 1259, 1)).toBeUndefined()
    expect(currentSmile(rows, second, 1280, 1)).toBeUndefined()
    expect(currentSmile([second], second, 1260, 1)).toBeUndefined()
    expect(currentSmile([expr(1000, 0.6999), second], second, 1260, 1)).toBeUndefined()
    expect(currentSmile([expr(999, 0.99), second], second, 1260, 1)).toBeUndefined()
    expect(currentSmile([first, second], second, 1521, 1)).toBeUndefined()
  })
  it('换人、切镜、丢脸、连续段变化和中间低分均重置，音频空白不影响面部', () => {
    const rows = [first, second]
    expect(currentSmile(rows, second, 1260, 0)).toBeUndefined()
    expect(currentSmile([{ ...first, segment_id: 0 }, second], second, 1260, 1)).toBeUndefined()
    expect(currentSmile([{ ...first, track_id: 'f41' }, second], second, 1260, 1)).toBeUndefined()
    expect(
      currentSmile(rows, second, 1260, 1, [
        [1000, 1100],
        [1200, 1261],
      ]),
    ).toBeUndefined()
    const cut = expr(1100, 1, { topic: 'system.quality', status: 'gap', reason: 'scene_cut', track_id: null })
    for (const reset of [
      cut,
      expr(1100, 0.1),
      expr(1100, 0.8, { topic: 'face.box', track_id: 'f41' }),
      expr(1100, 0.9, { reason: 'face_lost', status: 'unavailable' }),
      expr(1100, 0.99, { data: {} }),
    ])
      expect(currentSmile([first, reset, second], second, 1260, 1)).toBeUndefined()
    expect(currentSmile([first, { ...cut, reason: 'audio_gap' }, second], second, 1260, 1)).toBe(0.84)
  })
  it('旧会话、无效窗口与掉帧时的 UI 表情回填都不显示笑容', () => {
    const old = expr(1260, 1, { data: { top: 'disgust' } })
    expect(currentSmile([first, old], old, 1260, 1)).toBeUndefined()
    const stale = expr(1260, 0.98)
    stale.data.dynamics!.to_ms = 1100
    expect(currentSmile([first, stale], stale, 1260, 1)).toBeUndefined()
    const rows = [first, second, expr(1300, 0.9, { status: 'unavailable', reason: 'low_quality' })]
    const retained = displayReadings(rows, current(rows, 1300), 1300, 1)['face.expression']
    expect(retained?.event_id).toBe(second.event_id)
    expect(currentSmile(rows, retained, 1300, 1)).toBeUndefined()
  })
})
