import { describe, expect, it } from 'vitest'
import type { Overview, Session, Signal } from './api'
import {
  bodyAt,
  bodyBlocks,
  bodyReadout,
  bodyRecords,
  bodyStatus,
  bodyTitle,
  durationText,
  spansOf,
  visibleBody,
  withArmMovements,
} from './body'
import { restrict } from './coverage'
import { collectMoments } from './moments'

function action(patch: Partial<Signal> = {}): Signal {
  return {
    session_id: 'interview',
    event_id: 'hold',
    segment_id: 1,
    seq: 1,
    rev: 1,
    topic: 'body.action',
    track_id: 'f40',
    start_ms: 100,
    end_ms: 3000,
    status: 'ok',
    quality: null,
    source: 'posture-v1',
    data: { kind: 'hand_at_chin' },
    ...patch,
  }
}
function view(events: Signal[]): Overview {
  return { events, series: {}, speech: [], gaps: [], transcript: [], watermark_seq: 12 }
}

describe('肢体动作记录', () => {
  it('手臂移动覆盖动作页、时间轴和变化，按已看范围和人物裁剪', () => {
    const data = withArmMovements(
      {
        ...view([]),
        arm_movements: [
          {
            event_id: 'arm-1',
            seq: 100,
            track_id: 'f1',
            segment_id: 0,
            start_ms: 60760,
            end_ms: 61520,
          },
        ],
      },
      'example',
    )
    const shown = restrict(data, [[61000, 61200]])
    const rows = bodyRecords(shown.events, 'f1', 0)
    expect(bodyAt(rows, 61080, 0, 'f1')).toBe(0)
    expect(bodyBlocks(rows, 60000, 62000)[0]).toMatchObject({ start: 61000, end: 61200 })
    expect(collectMoments(shown).changes[0].title).toBe('手臂移动')
    expect(bodyRecords(shown.events, 'f2', 0)).toHaveLength(0)
  })
  it('归并后在同一人下保留每条短轨，动作、持续时间与“刚才”互不串用', () => {
    const a = action({ event_id: 'a', source_track_id: 'f101', end_ms: 620 })
    const b = action({ event_id: 'b', source_track_id: 'f138', start_ms: 720, end_ms: 1300 })
    const rows = bodyRecords([a, b], 'f40', 1)
    expect(rows).toEqual([a, b])
    expect(collectMoments(view(rows)).changes.map((m) => [m.start, m.end])).toEqual([
      [100, 620],
      [720, 1300],
    ])
    expect(bodyReadout(rows, 560, 1, 'f138')).toBeUndefined()
    expect(bodyReadout(rows, 650, 1, 'f138')).toBeUndefined()
    expect(bodyReadout(rows, 650, 1, 'f101', false)).toBeUndefined()
    expect(bodyReadout(rows, 650, 1, 'f101')).toEqual({ row: a, recent: true })
    expect(bodyReadout(rows, 730, 1, 'f138')).toEqual({ row: b, recent: false })
    expect(bodyAt(rows, 750, 1, 'f101')).toBe(-1)
    expect(bodyBlocks(rows, 0, 1510)).toHaveLength(2)
    expect(bodyTitle(b)).toContain('F40 原 F138')
  })
  it('变化列表和动作页共享最新修订，不把另一条轨迹的动作归给当前人物', () => {
    const latest = action({ rev: 3, end_ms: 5200 })
    const full = view([latest, action(), action({ track_id: 'f42', event_id: 'other' })])
    const { changes } = collectMoments({ ...full, face_track: 'f40' })
    expect(changes).toHaveLength(1)
    expect(changes[0].cues).toHaveLength(1)
    expect(changes[0].cues[0]).toMatchObject({ body: true, id: 'hold', face: 'f40', segment: 1, end: 5200 })
  })
  it('先选最高修订号，再按同修订的最新序号、人物与连续段筛选', () => {
    const latest = action({ rev: 2, seq: 4, end_ms: 4500 })
    const other = action({ event_id: 'other', track_id: 'f4' })
    const seek = action({ event_id: 'seek', segment_id: 2 })
    const rows = [
      latest,
      action({ seq: 5 }),
      action({ rev: 2, seq: 3 }),
      other,
      seek,
      action({ event_id: 'lost', status: 'gap' }),
      action({ event_id: 'empty', end_ms: 100 }),
      action({ event_id: 'face', topic: 'face.action' }),
    ]
    expect(bodyRecords(rows, 'f40', 1)).toEqual([latest])
    expect(bodyRecords(rows, 'f40', null)).toEqual([seek, latest])
    expect(bodyRecords(rows, 'f4', 1)).toEqual([other])
    expect(bodyRecords([action(), action({ rev: 2, track_id: 'f8' })], 'f40', 1)).toEqual([])
    expect(bodyRecords([action(), action({ rev: 2, status: 'unavailable' })], '', null)).toEqual([])
  })
  it('同一动作只计一次，跳播空白不连线，也不丢失进入已持续动作的区间', () => {
    const row = action({ rev: 2, seq: 3 })
    const live = restrict(view([action(), row]), [
      [200, 500],
      [1000, 1800],
    ])
    const rows = bodyRecords(live.events, 'f40', 1)
    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({ event_id: 'hold', rev: 2, start_ms: 200, end_ms: 500 })
    expect(spansOf(rows[0])).toEqual([
      [200, 500],
      [1000, 1800],
    ])
    expect(bodyAt(rows, 200, 1)).toBe(0)
    expect(bodyAt(rows, 500, 1)).toBe(-1)
    expect(bodyAt(rows, 999, 1)).toBe(-1)
    expect(bodyAt(rows, 1000, 1)).toBe(0)
    expect(bodyReadout(rows, 1100, 1)?.row).toMatchObject({ start_ms: 1000, end_ms: 1800 })
    expect(bodyAt(rows, 1000, 2)).toBe(-1)
    expect(bodyAt(rows, 1800, 1)).toBe(-1)
    expect(bodyBlocks(rows, 500, 1000)).toEqual([])
    expect(bodyBlocks(rows, 1600, 1900)).toEqual([{ row: rows[0], start: 1000, end: 1800 }])
    expect(visibleBody(rows[0], [[501, 999]])).toBeUndefined()
    expect(row).toEqual(action({ rev: 2, seq: 3 }))
    expect(bodyTitle(rows[0])).toContain('F40 手靠下巴')
    expect(durationText(200, 500)).toBe('0.30 秒')
  })
  it('实时点只在同人同段短暂显示“刚才”，不能延长记录和回放', () => {
    const row = action()
    expect(bodyReadout([row], 2999, 1)).toEqual({ row, recent: false })
    expect(bodyReadout([row], 3000, 1)).toBeUndefined()
    expect(bodyReadout([row], 3600, 1, 'f40')).toEqual({ row, recent: true })
    expect(bodyReadout([row], 3150, 2, 'f40')).toBeUndefined()
    expect(bodyReadout([row], 3150, 1, 'f4')).toBeUndefined()
    expect(bodyReadout([row], 3601, 1, 'f40')).toBeUndefined()
    expect(row.end_ms).toBe(3000)
  })
  it('区分未开启、模型不可用与已启用无动作，时序降级仍可查看几何输出', () => {
    const on = { request: { modules: ['body.action'] } } as Session
    expect(bodyStatus({ request: { modules: ['face.expression'] } } as Session)).toBe('off')
    expect(bodyStatus(on)).toBe('on')
    expect(bodyStatus({ ...on, backend: { body: { backend: 'off', version: '' } } })).toBe('unavailable')
    expect(bodyStatus({ ...on, failures: [['body.action', 'body_unavailable']] })).toBe('unavailable')
    expect(bodyStatus({ ...on, failures: [['body.action', 'body_temporal_unavailable']] })).toBe('on')
  })
})
