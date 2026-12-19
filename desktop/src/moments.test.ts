import { describe, expect, it } from 'vitest'
import { collectMoments, boundFace, replayBounds, turnPause, voiceChange, quoteBounds } from './moments'
import { captionAt, editedMembers, playbackRows } from './presentation'
import { restrict, type Span } from './coverage'
import type { Signal, Turn, Overview } from './api'

function turn(id: string, start_ms: number, end_ms: number, text: string, patch: Partial<Turn> = {}): Turn {
  return {
    id,
    stamp: id,
    segment_id: 0,
    start_ms,
    end_ms,
    text,
    speaker_id: 's1',
    members: [{ id, start_ms, end_ms, rev: 1 }],
    metrics: {},
    latency_ms: null,
    overlap_ms: null,
    question_id: null,
    pair_status: null,
    ...patch,
  }
}
function action(event_id: string, peak_ms: number, kind: string, track_id = 'f1', segment_id = 0): Signal {
  return {
    session_id: 'talk',
    seq: 1,
    topic: 'face.action',
    source: 'test',
    quality: null,
    status: 'ok',
    event_id,
    track_id,
    segment_id,
    start_ms: peak_ms - 100,
    end_ms: peak_ms + 60,
    data: { kind, peak_ms },
  }
}
function view(turns: Turn[], events: Signal[] = []): Overview {
  return { turns, events, transcript: [], series: {}, speech: [], gaps: [], watermark_seq: 1 }
}
const q = turn('q', 37408, 39488, "What's your name?")
const a = turn('a', 40192, 40704, 'Paul Miller.', {
  speaker_id: 's2',
  question_id: 'q',
  latency_ms: 736,
  pair_status: 'candidate',
})
describe('用原话回放变化', () => {
  it('同一发言连续两分钟，迟到字幕只补对应原话，不吞掉前面的变化', () => {
    const events = [500, 4100, 4900, 71000, 125500].map((at, i) => action('e' + i, at, 'nod'))
    const transcript = [0, 4500, 70000, 125000].map((start_ms, i): Signal => ({
      ...action('t' + i, 0, 'nod'),
      topic: 'speech.text',
      start_ms,
      end_ms: [4500, 70000, 125000, 128000][i],
      data: { text: '第' + i + '句', speaker_id: 's1' },
    }))
    const line = turn('t0', 0, 128000, '第0句第1句第2句第3句', {
      members: transcript.map((r) => ({ id: r.event_id, rev: 1, start_ms: r.start_ms, end_ms: r.end_ms })),
    })
    const initial = collectMoments(view([], events))
    const current = collectMoments({ ...view([line], events), transcript })
    expect(current.changes.map((m) => m.at)).toEqual([500, 4100, 4900, 71000, 125500])
    expect(current.changes.map((m) => m.quote)).toEqual(['第0句', '第0句', '第1句', '第2句', '第3句'])
    expect(current.changes.length).toBeGreaterThanOrEqual(initial.changes.length)
    expect(current.lines).toHaveLength(1)
    expect(current.byId.get('t2')?.turn).toBe(line)
    expect(current.byId.get('e4')?.start).toBe(125400)
    expect(current.byId.get('e4')?.end).toBe(125560)
    const gap = collectMoments({ ...view([], events), transcript }, [
      [0, 4500],
      [125000, 128000],
    ])
    expect(gap.changes.find((m) => m.at === 71000)?.quote).toBeUndefined()
    const live = collectMoments({ ...view([], events), transcript }, [[0, 5200]])
    expect(live.changes.find((m) => m.at === 4900)?.quote).toBe('第1句')
  })
  it('变化与播放器使用同一条字幕的分句时间，校订后不再展示旧文字', () => {
    const text = '这是第一句话，包含完整的原始文字。这是第二句话，和前半句的内容完全不同。'
    const raw: Signal = {
      ...action('t', 0, 'nod'),
      topic: 'speech.text',
      start_ms: 0,
      end_ms: 10000,
      data: { text },
    }
    const events = [action('early', 500, 'nod'), action('late', 9100, 'smile')]
    const line = turn('t', 0, 10000, text)
    const { changes } = collectMoments({ ...view([line], events), transcript: [raw] })
    expect(changes[0].quote).not.toEqual(changes[1].quote)
    expect(changes[1].quote).toBe(captionAt([raw], 9100, 0, false))
    const edited = { ...line, edited: true, original: text, text: '已校订' }
    expect(collectMoments({ ...view([edited], events), transcript: [raw] }).changes[1].quote).toBe('已校订')
  })
  it('局部选区补齐整句，不扩展到边界外或其他片段', () => {
    const extra = turn('x', 0, 70000, '另一段', { segment_id: 1 })
    expect(quoteBounds([q, a, extra], 0, 40300, 40500)).toEqual([40192, 40704])
    expect(quoteBounds([q, a], 0, 39000, 40300)).toEqual([37408, 40704])
    expect(quoteBounds([q, a], 0, 39488, 40192)).toEqual([39488, 40192])
    expect(quoteBounds([q, a], 0, 39000, 639000)).toEqual([39000, 639000])
  })
  it('短答的入口保留问题，按原片位置回放，裁在已看边界', () => {
    const { changes, lines } = collectMoments(view([q, a]))
    expect(changes).toHaveLength(1)
    expect(changes[0].title).toBe(q.text)
    expect(changes[0].at).toBe(40192)
    expect(turnPause(a)).toBe('间隔 0.74 秒')
    expect(turnPause({ ...a, latency_ms: null, overlap_ms: 350 })).toBe('重叠 0.35 秒')
    expect(replayBounds(changes[0], 0, 90000)).toEqual([37008, 41254])
    expect(replayBounds(changes[0], 0, 90000, [[37400, 40900]])).toEqual([37400, 40900])
    expect(lines[0].next).toBe(a)
  })
  it('未看部分不补全回答，快进缺口不连成问答，不跨片段', () => {
    const data = view([q, a])
    const ranges: Span[] = [
      [36000, 39700],
      [40100, 42100],
    ]
    expect(collectMoments(restrict(data, [[36000, 40200]])).lines.map((m) => m.id)).toEqual(['q'])
    const replay = collectMoments(restrict(data, ranges), ranges)
    expect(replay.byId.get('a')?.previous).toBeUndefined()
    expect(replay.byId.get('a')?.question).toBeUndefined()
    expect(collectMoments(view([q, { ...a, segment_id: 1 }])).changes).toEqual([])
  })
  it('单次眨眼留在详细事件，未确认的同框人脸不归入发言人', () => {
    const blink = action('blink', 1000, 'blink')
    const f1 = action('nod', 40400, 'nod'),
      f2 = action('listener', 40450, 'smile', 'f2')
    const answer = { ...a, face_id: 'f1', face_ranges: [[40300, 40410] as Span] }
    const { changes, byId } = collectMoments(view([q, answer], [blink, f1, f2]))
    expect(changes).toHaveLength(1)
    expect(byId.get('blink')?.title).toBe('')
    expect(byId.get('nod')).toBe(byId.get('a'))
    const [first, other] = changes[0].cues
    expect(boundFace(answer, first)).toBe(true)
    expect(boundFace(answer, other)).toBe(false)
    expect(boundFace(answer, { ...first, at: 40410 })).toBe(false)
  })
  it('没有台词时也能从动作回放，保留静音片段和多轨区分', () => {
    const rows = [
      action('one', 700, 'nod'),
      action('two', 900, 'smile'),
      action('three', 1000, 'nod', 'f2'),
      action('next', 1120, 'nod', 'f1', 1),
    ]
    const { changes } = collectMoments(view([], rows))
    expect(changes.map((m) => m.cues.length)).toEqual([2, 1, 1])
    expect(replayBounds(changes[0], 500, 1350)).toEqual([500, 1350])
  })
  it('人工校订的整句与字幕一致，原始时间戳和文字未改写', () => {
    const raw: Signal[] = [0, 1].map((n) => ({
      ...action('c' + n, 0, 'nod'),
      topic: 'speech.text',
      track_id: 'a1',
      start_ms: n * 800,
      end_ms: n * 800 + 750,
      data: { text: n ? '去过。' : '没有', speaker_id: 's1' },
    }))
    const edited = turn('c0', 0, 1550, '没有去过那里。', {
      edited: true,
      original: '没有去过。',
      speaker_id: 's2',
      members: raw.map((r) => ({ id: r.event_id, rev: 1, start_ms: r.start_ms, end_ms: r.end_ms })),
    })
    const corrected = playbackRows(raw, editedMembers([edited]))
    expect(corrected).toHaveLength(1)
    expect(captionAt(corrected, 1000, 0, false, {}, true)).toBe('发言人 2　没有去过那里。')
    expect(captionAt(raw, 1000, 0, false, {}, true)).toBe('发言人 1　去过。')
    const whoOnly = playbackRows(raw, editedMembers([{ ...edited, text: '没有去过。' }]))
    expect(whoOnly.map((r) => r.start_ms)).toEqual([0, 800])
    expect(whoOnly[0].data.speaker_id).toBe('s2')
    expect(playbackRows(raw, new Map())).toBe(raw)
  })
  it('句内变化与个人历史分开，有可靠历史才显示增量', () => {
    const t = turn('u', 0, 2000, '声音测试。', {
      contour: { key: 'pitch', from: 130, to: 175, start_ms: 100, at_ms: 1320 },
    })
    expect(voiceChange(t)).toBe('音高上扬')
    expect(collectMoments(view([t])).changes[0].at).toBe(1320)
    t.metrics.pitch = {
      n: 6,
      personal: true,
      status: 'ok',
      coverage: 1,
      valid_ms: 2000,
      value: 150,
      delta: -33,
      changed: true,
    }
    expect(voiceChange(t)).toBe('音高 -33 Hz')
  })
})
