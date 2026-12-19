import { expect, test } from 'vitest'
import { captionAt, changes, displayReadings, expressionAt, splitCaption, speakerIds } from './presentation'
import type { Signal } from './api'
import { current } from './events'

function signal(topic: Signal['topic'], start_ms: number, end_ms: number, data: Signal['data'] = {}) {
  return { topic, start_ms, end_ms, data, status: 'ok', track_id: 'f1', segment_id: 1 } as Signal
}

test('readout, cursor and confirmed voice comparison follow the selected expression without editing events', () => {
  const face = signal('face.expression', 242600, 242600, {
    top: 'neutral',
    scores: { neutral: 0.42, sad: 0.32, surprise: 0.26 },
    valence: -0.18,
    arousal: 0.27,
    temporal: {
      model: 'conv16-v1',
      from_ms: 238600,
      to_ms: 242600,
      top: 'sad',
      scores: { sad: 0.51, neutral: 0.49 },
    },
  })
  face.event_id = 'face'
  const sound = signal('audio.expression', 242500, 243000, { label: 'sad' })
  sound.event_id = 'voice'
  const mood = signal('state.expression', 242600, 242600, {
    attribution: 'confirmed_single',
    basis: ['face', 'voice'],
    conflict: true,
  })
  const rows = [sound, face, mood]
  const exact = current(rows, 242633)
  const view = displayReadings(rows, exact, 242633, 1)
  expect(view['face.expression']?.data).toMatchObject({ top: 'sad', valence: -0.18, arousal: 0.27 })
  expect(view['state.expression']?.data).toMatchObject({ top: 'sad', conflict: false })
  expect(view['face.expression']).toEqual(expressionAt(rows, 242633, 1, false))
  expect(displayReadings(rows, exact, 242633, 1, false, true)['face.expression']).toBe(face)
  expect(expressionAt(rows, 242633, 1, true)).toBe(face)
  expect(expressionAt(rows, 242633, 2, false)).toBeUndefined()
  expect(expressionAt(rows, 242599, 1, false)).toBeUndefined()
  expect(expressionAt(rows, 243101, 1, false)).toBeUndefined()
  expect(exact['face.expression']?.data.top).toBe('neutral')
  expect(mood.data.conflict).toBe(true)
  face.data.temporal!.to_ms++
  expect(displayReadings(rows, exact, 242633, 1)['face.expression']).toBe(face)
})

test('a switch after warmup never becomes a change in the events list', () => {
  const changesShown = changes([
    [0, 700, [1, 0, 0, 0, 0, 0, 0], 'f1'],
    [700, 1300, [0, 0, 0, 1, 0, 0, 0], 'f1', true],
    [1300, 2000, [0, 1, 0, 0, 0, 0, 0], 'f1', true],
  ])
  expect(changesShown.map((item) => item.previous)).toEqual([undefined, undefined, 'sad'])
})

test('speaker labels follow the caption being shown, including late and unnamed cues', () => {
  const rows = [
    signal('speech.text', 0, 900, { text: '试音。', speaker_id: 's2' }),
    signal('speech.text', 1000, 2100, { text: '确认。', speaker_id: 's10' }),
    signal('speech.text', 2300, 3000, { text: '好。' }),
  ]
  const names = { s2: '主持人' }
  expect(speakerIds(rows, [signal('audio.expression', 0, 900, { speaker_id: 's2' })])).toEqual(['s2', 's10'])
  expect(captionAt(rows, 995, 1, false, names, true)).toBe('主持人　试音。')
  expect(captionAt(rows, 1000, 1, false, names, true)).toBe('发言人 10　确认。')
  expect(captionAt(rows, 2200, 1, true, names, true)).toBe('发言人 10　确认。')
  expect(captionAt(rows, 2400, 1, false, names, true)).toBe('好。')
  expect(captionAt(rows, 1000, 1, false, names, false)).toBe('确认。')
})
test('a short phrase stays legible and gives way to the next one at its onset', () => {
  const rows = [
    signal('speech.text', 600, 790, { text: '好。' }),
    signal('speech.text', 1200, 2600, { text: '继续吧。' }),
  ]
  expect(captionAt(rows, 599, 1, false)).toBe('')
  expect(captionAt(rows, 1199, 1, false)).toBe('好。')
  expect(captionAt(rows, 1200, 1, false)).toBe('继续吧。')
  expect(captionAt(rows, 1250, 2, false)).toBe('')
  expect(captionAt(rows, 2959, 1, false)).toBe('继续吧。')
  expect(captionAt(rows, 2960, 1, false)).toBe('')
  const gap = { ...signal('system.quality', 2600, 2900), reason: 'audio_gap' } as Signal
  expect(captionAt([...rows, gap], 2650, 1, false)).toBe('')
})
test('token timestamps drive long subtitle changes and delayed capture retains the whole sentence', () => {
  const first = '我们已经走到了小河的对岸。',
    second = '接下来还要穿过一片树林。'
  const row = signal('speech.text', 1000, 6900, {
    text: first + second,
    tokens: ['我', '接'],
    timestamps_ms: [1000, 3550],
  })
  expect(splitCaption(row)).toEqual([
    { start: 1000, text: first },
    { start: 3550, text: second },
  ])
  expect(captionAt([row], 3549, 1, false)).toBe(first)
  expect(captionAt([row], 3550, 1, false)).toBe(second)
  expect(captionAt([row], 7150, 1, true)).toBe(first + second)
  const english = 'A typical sentence with several words and a short pause in the middle.'
  expect(splitCaption(signal('speech.text', 0, 1200, { text: english }))[0].text).toBe(english)
})
test('brief pitch dropouts do not clear the meter or modify the exact snapshot', () => {
  const a = signal('audio.prosody', 0, 32, { f0_hz: 153, rms_dbfs: -23 })
  const b = signal('audio.prosody', 32, 64, { rms_dbfs: -32 })
  const vad = signal('audio.vad', 32, 64, { speech: true })
  const rows = [a, b, vad]
  const exact = current(rows, 40)
  expect(displayReadings(rows, exact, 40, 1)['audio.prosody']?.data).toEqual({ f0_hz: 153, rms_dbfs: -32 })
  expect(exact['audio.prosody']?.data.f0_hz).toBeUndefined()
  expect(displayReadings(rows, {}, 120, 1)['audio.vad']).toBe(vad)
  expect(displayReadings(rows, {}, 230, 1)['audio.vad']).toBeUndefined()
  expect(displayReadings(rows, {}, 120, 2)['audio.prosody']).toBeUndefined()
})
test('a missed frame can reuse the same face briefly but cuts and track changes clear it', () => {
  const face = signal('face.expression', 0, 0, { top: 'happy' })
  const lost = { ...signal('face.expression', 55, 55), reason: 'face_lost', status: 'unavailable' } as Signal
  const rows = [face, lost]
  expect(displayReadings(rows, current(rows, 70), 70, 1)['face.expression']).toBe(face)
  expect(displayReadings(rows, current(rows, 220), 220, 1)['face.expression']).toBe(lost)
  const other = { ...signal('face.box', 60, 60), track_id: 'f2' }
  expect(
    displayReadings([...rows, other], current([...rows, other], 70), 70, 1)['face.expression'],
  ).toBeUndefined()
  const cut = { ...lost, reason: 'scene_cut' } as Signal
  expect(displayReadings([face, cut], current([face, cut], 80), 80, 1)['face.expression']).toBe(cut)
})
test('expression intervals use duration weighted scores and break on gaps or new subjects', () => {
  const a = [0.8, 0.2, 0, 0, 0, 0, 0],
    b = [0.1, 0.9, 0, 0, 0, 0, 0]
  const result = changes([
    [0, 100, a, 'f1'],
    [100, 400, [0.6, 0.4, 0, 0, 0, 0, 0], 'f1'],
    [400, 850, b, 'f1'],
    [850, 900, a, 'f1'],
    [900, 1350, b, 'f1'],
    [1350, 1800, null],
    [1800, 2300, a, 'f1'],
    [2300, 2800, b, 'f2'],
  ])
  expect(result.map((r) => r.name)).toEqual(['neutral', 'happy', 'neutral', 'happy'])
  expect(result.map((r) => r.previous)).toEqual([undefined, 'neutral', undefined, undefined])
  expect(result[0].score).toBeCloseTo(0.65)
  expect(result[1].end_ms).toBe(1350)
})
