import { describe, it, expect } from 'vitest'
import { turnPreview } from './turnPreview'
import { pageCues, withinEpisode, type Moment } from './responseMoments'
import { needsResponseRefresh, nearestCue, perspectiveOf, type Episode, type ResponsePage } from './responses'

const mark = (at_ms = 11000, owner = 'f1', patch: Partial<Moment> = {}): Moment => ({
  owner,
  at_ms,
  lane: 'face',
  key: 'corner',
  direction: 1,
  label: '嘴角上扬',
  start_ms: at_ms - 1000,
  end_ms: at_ms + 1000,
  ...patch,
})
const main = (face = 'f1', patch: Partial<Episode> = {}): Episode =>
  ({
    id: 'reply',
    face,
    segment_id: 2,
    speaker_id: 's1',
    from_ms: 9000,
    to_ms: 16000,
    question_ms: 9500,
    question_end_ms: 10000,
    answer_ms: 10000,
    answer_end_ms: 14000,
    pair_status: 'candidate',
    ...patch,
  }) as Episode
const other = (row: Episode) => ({ face: row.face!, at_ms: 11000, changed: false, title: '', episode: row })
const page = (items: Episode[], moments: Moment[] = [mark()]): ResponsePage => ({
  segment: 2,
  left: 0,
  right: 18000,
  from_ms: 10000,
  to_ms: 15000,
  watermark_seq: 1,
  edit_rev: 0,
  selected: null,
  items,
  moments,
})

describe('将新动作并入转折', () => {
  it('有同人的嘴角动作时只调整笑容预览，保留声音和完整顺序', () => {
    const early = mark(11000, 'f1', { key: 'smile', label: '笑容增强' })
    const sound = mark(13000, 's1', { key: 'energy', lane: 'voice', label: '音量增大' })
    const late = mark(14500, 'f1', { key: 'smile', label: '笑容增强' })
    const turns = [early, sound, late]
    const moments = [mark(14000)]
    expect(turnPreview(turns, 'f1', moments)).toEqual([sound, late])
    expect(turnPreview(turns, 'f7', moments)).toEqual([early, sound])
    expect(turnPreview(turns, 'f1', [{ ...moments[0], direction: -1 }])).toEqual([early, sound])
    expect(turnPreview(turns, 'f1', moments, { ...early })).toEqual([early, sound])
    expect(turnPreview([mark(), sound, late], 'f1', moments)).toEqual([mark(), sound])
    expect(turns).toEqual([early, sound, late])
  })
  it('同时有多个动作时，详情保留用户点选的那一项', () => {
    const brow = mark(12000, 'f1', { key: 'brow', label: '眉头收紧' })
    const lips = mark(12000, 'f1', { key: 'press', label: '双唇抿紧' })
    const turns = [mark(10000), brow, lips]
    expect(turnPreview(turns, 'f1', [], lips)).toEqual([turns[0], lips])
  })
  it('同一人同向嘴角和笑容去重，保留反向、其他部位和其他人', () => {
    const old = mark(11500, 'f1', { key: 'smile', label: '笑容增强' })
    const view = main('f1', { transitions: [old] })
    const inputs = page(
      [view],
      [
        mark(),
        mark(11000, 'f1', { key: 'brow', label: '眉头收紧' }),
        mark(11500, 'f2'),
        mark(12000, 'f1', { direction: -1, label: '嘴角回落' }),
      ],
    )
    const copy = structuredClone(inputs)
    const cues = pageCues(inputs)
    expect(cues.map((c) => [c.owner, c.label])).toEqual([
      ['f1', '眉头收紧'],
      ['f1', '笑容增强'],
      ['f2', '嘴角上扬'],
      ['f1', '嘴角回落'],
    ])
    expect(withinEpisode(view, inputs.moments).map((t) => t.label)).toEqual([
      '眉头收紧',
      '笑容增强',
      '嘴角回落',
    ])
    expect(inputs).toEqual(copy)
  })
  it('整秒前后必须在片段内，时点按所属页只显示一次，无对应问答可单独定位', () => {
    const inputs = page([main('f1', { to_ms: 14000 })], [mark(9500), mark(), mark(14500), mark(15000)])
    const cues = pageCues(inputs)
    expect(cues.map((t) => t.at_ms)).toEqual([11000, 14500])
    expect(cues[1].row).toBeUndefined()
    expect(nearestCue(cues, 2, 14700)?.at_ms).toEqual(14500)
    expect(nearestCue(cues, 1, 14700)).toBeUndefined()
    expect(pageCues(undefined)).toEqual([])
    expect(pageCues(page([], []))).toEqual([])
  })
  it('视角和片段必须匹配，直播主视角改变后仍保留原人物', () => {
    const f1 = main()
    const selected = pageCues(page([f1]))[0]
    expect(selected.perspective).toBe('f1')
    const next = main('f7', { others: [other(f1)] })
    expect(perspectiveOf(next, selected.perspective)).toBe(f1)
    expect(pageCues(page([next]))[0].row).toBe(next)
    expect(pageCues(page([next]), 'f7')).toEqual([])
    expect(pageCues(page([main('f7')]))[0].row).toBeUndefined()
    for (const bad of [{ segment_id: 6 }, { id: 'q' }, { to_ms: 11500 }]) {
      const row = main('f7', { others: [other({ ...f1, ...bad })] })
      expect(pageCues(page([row]))[0].row).toBeUndefined()
    }
  })
  it('不把旁人的语音塞入问答，跨人脸只列一次独说变化', () => {
    const voice = mark(11000, 's1', { lane: 'voice', key: 'energy', label: '音量增大' })
    const otherVoice = { ...voice, owner: 's2' }
    const row = main('f1', { others: [other(main('f7'))] })
    expect(withinEpisode(row, [voice, otherVoice])).toEqual([voice])
    expect(pageCues(page([row], [voice, otherVoice])).map((m) => m.row?.id)).toEqual(['reply', undefined])
    expect(pageCues(page([row], [voice]), 'f1')[0].perspective).toBeUndefined()
    expect(pageCues(page([main('f1', { transitions: [voice] })], [voice]))).toHaveLength(1)
    expect(withinEpisode(main('f1', { answer_ms: 10100 }), [voice])).toHaveLength(0)
  })
  it('问答重叠时优先回答本身，无法关联的转折不改变原有问题', () => {
    const a = main('f1', { id: 'q1', answer_end_ms: 10500 }),
      b = main('f1', { id: 'q2' })
    for (const items of [
      [a, b],
      [b, a],
    ])
      expect(pageCues(page(items))[0].row).toBe(b)
  })
  it('跨页后刷新至最后一格完整，兼容未请求新动作的读取', () => {
    const open = { ...page([]), to_ms: 600000, right: 600100 }
    expect(needsResponseRefresh(open, 2, 2, 0)).toBe(true)
    expect(needsResponseRefresh({ ...open, right: 600500 }, 2, 2, 0)).toBe(false)
    expect(needsResponseRefresh({ ...open, to_ms: 600001, right: 600999 }, 2, 2, 0)).toBe(true)
    expect(needsResponseRefresh({ ...open, to_ms: 600001, right: 601000 }, 2, 2, 0)).toBe(false)
    expect(needsResponseRefresh({ ...open, moments: undefined }, 2, 2, 0)).toBe(false)
  })
})
