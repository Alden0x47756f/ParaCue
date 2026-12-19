import { expect, test } from 'vitest'
import {
  currentSpan,
  topPair,
  changeLabel,
  durationLabel,
  observationText,
  type Reaction,
  type Mark,
} from './reaction'
import { visibleChoices } from './faceGroups'

test('the local clip stops at both media-time limits, including a live playhead', () => {
  expect(currentSpan(15000, 6000, 19000)).toEqual([11000, 17000])
  expect(currentSpan(5000, 6000, 19000)).toEqual([6000, 8000])
  expect(currentSpan(50000, 6000, 19000)).toEqual([15000, 19000])
  expect(currentSpan(300, 300, 300)).toEqual([300, 300])
})

test('face options retain active and manually selected tracks, plus stable reappearances', () => {
  const list = ['f1', 'f2', 'f4', 'f5', 'f33', 'f66'].map((id, i) => ({
    id,
    frames: i < 4 ? 32 : 2,
    start_ms: i * 1000,
    last_ms: i * 1000 + 300,
  }))
  const options = visibleChoices(list, ['f2', 'f4'], 'f66', [{ id: 'f33' }])
  expect(options.map((f) => f.id)).toEqual(['f2', 'f4', 'f33', 'f66'])
  expect(visibleChoices(list, undefined, '', []).map((f) => f.id)).toEqual(['f1', 'f2', 'f4', 'f5'])
  expect(visibleChoices(list, ['f99'], '', [])).toEqual(visibleChoices(list, undefined, '', []))
  expect(visibleChoices(list.slice(-1), [], '', [])).toHaveLength(1)
  expect(list).toHaveLength(6)
})

test('a copied observation keeps times, comparable readings, and the action source', () => {
  const mark: Mark = {
    from_ms: 12200,
    to_ms: 12600,
    at_ms: 12350,
    kind: 'nod',
    channel: 'face',
    continued: false,
    brief: true,
    tip: '对照说话节奏。',
  }
  const obs: Reaction = {
    segment: 1,
    face: 'f5',
    faces: ['f5'],
    speakers: [],
    flags: [],
    from_ms: 12000,
    to_ms: 15000,
    watermark_seq: 207,
    title: '点头',
    meaning: '头部出现了短时变化。',
    marks: [mark],
    counts: { face: 1 },
    phases: [
      { from_ms: 12000, to_ms: 12000, n: 0, scores: {}, pitch_hz: null },
      { from_ms: 12000, to_ms: 15000, n: 18, scores: { neutral: 0.38, sad: 0.4 }, pitch_hz: 134 },
    ],
    personal: {
      n: 6,
      from_ms: 5000,
      to_ms: 11000,
      center: { smile: 0.1 },
      current: { smile: 0.52 },
      changes: [{ key: 'smile', from: 0.1, to: 0.52, delta: 0.42 }],
    },
  }
  expect(topPair(obs.phases[1].scores)).toEqual('悲伤 40% 中性 38%')
  expect(changeLabel(obs.personal!.changes[0])).toBe('笑容 10% → 52%')
  expect(durationLabel(mark)).toBe('400 ms')
  expect(durationLabel({ ...mark, to_ms: 14200 })).toBe('2.0 秒')
  const copy = observationText(obs)
  for (const s of [
    '片段 2',
    '观察轨迹 F5',
    '全音轨 134 Hz',
    '笑容 10% → 52%',
    '面部',
    '短时',
    '对照说话节奏。',
  ])
    expect(copy).toContain(s)
  expect(copy).not.toContain('之前')
  expect(copy).not.toContain('watermark')
})
