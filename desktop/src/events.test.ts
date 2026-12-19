import { test, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { merge, current, visible, forFace, faceBoxes, groupFaces } from './events'
import { atCurrentTrack, faceGroupRows, matchingGroups, sourceTrack } from './faceGroups'
import { captionAt } from './presentation'
import {
  parseTime,
  formatTime,
  forAsset,
  completion,
  toRequest,
  type Asset,
  type Session,
  type Settings,
} from './api'
import type { Signal } from './api'
const rows = readFileSync(new URL('../../tests/fixtures/session.jsonl', import.meta.url), 'utf8')
  .trim()
  .split(/\r?\n/)
  .map((s) => JSON.parse(s) as Signal)
test('six arrivals, five logical events and one subtitle', () => {
  const all = merge([], rows.slice().reverse())
  expect(all).toHaveLength(5)
  const at = current(all, 12400)
  expect(at['speech.text']?.data.text).toBe('我想再看一遍。')
  expect(at['face.action']?.data.peak_ms).toBe(12400)
  expect(current(all, 12800)['speech.text']).toBeUndefined()
  expect(current(all, 13000)['face.expression']?.status).toBe('unavailable')
  expect(visible(all, 12540, 13000)).toHaveLength(2)
})
test('timestamp round trip', () => {
  for (const x of [0, 1, 50, 62319, 3690413, 360000000]) expect(parseTime(formatTime(x))).toBe(x)
  for (const t of ['9秒', '01:60', '00:60:01', '0.5:43', '1:2:3:4', '1.1234']) expect(parseTime(t)).toBeNaN()
  expect(parseTime('80：09.8')).toBe(4809800)
})
test('delayed captions are bounded by media time and segment, independent of the snapshot', () => {
  const line = rows.find((r) => r.topic === 'speech.text')!
  expect(captionAt([line], line.end_ms + 600, line.segment_id!, true)).toBe(line.data.text)
  expect(current([line], line.end_ms + 600)['speech.text']).toBeUndefined()
  expect(captionAt([line], line.end_ms + 600, line.segment_id! + 1, true)).toBe('')
  expect(captionAt([line], line.end_ms + 2700, line.segment_id!, true)).toBe('')
  expect(captionAt([line], line.start_ms - 1, line.segment_id!, true)).toBe('')
})
test('light preset fits the temporal sample window and keeps the original Py-Feat channels', () => {
  const settings = { vision: 'pyfeat', speed: 'light' } as Settings
  const form = toRequest(settings, { kind: 'asset', asset_id: 'x' }, true, false)
  expect(form.sampling).toMatchObject({ vision_hz: 15, expression_hz: 5 })
  expect(form.modules).toEqual(expect.arrayContaining(['face.au', 'face.expression']))
})
test('desktop files always use the player clock, including reanalysis of a historic batch', () => {
  const settings = {
    vision: 'hybrid',
    backend: 'auto',
    speed: 'standard',
    history: true,
    enable_transcript: true,
    save_transcript: true,
  } as Settings
  const form = toRequest(settings, { kind: 'asset', asset_id: 'x', audio_track: 1 }, true, true, 'live')
  expect(form.modules).not.toContain('body.action')
  expect(form.modules).not.toContain('body.motion')
  form.modules.push('body.action')
  form.range = { from_ms: 2400, to_ms: 3950 }
  form.retention.mesh = true
  form.attribution = 'confirmed_single'
  const pic = {
    asset_id: '1',
    kind: 'image',
    channels: ['visual'],
    cache: false,
    audio_tracks: [],
  } as unknown as Asset
  const audio = {
    asset_id: '2',
    kind: 'audio',
    channels: ['audio'],
    cache: false,
    audio_tracks: [{}],
  } as Asset
  const clip = {
    asset_id: '3',
    kind: 'video',
    channels: ['visual', 'audio'],
    cache: false,
    audio_tracks: [{}, {}],
  } as Asset
  form.mode = 'batch'
  form.follow_player = false
  const im = forAsset(form, pic)!,
    wave = forAsset(form, audio)!,
    video = forAsset(form, clip)!
  expect(im.modules).toContain('face.expression')
  expect(im.modules).not.toContain('face.action')
  expect(im.modules).not.toContain('body.action')
  expect(wave.modules).not.toContain('body.action')
  expect(video.modules).toContain('body.action')
  expect(video.modules).toContain('body.motion')
  expect(wave.modules).not.toContain('body.motion')
  expect(im.modules).not.toContain('body.motion')
  expect(im.modules).not.toContain('audio.vad')
  expect(im.retention.transcript).toBe(false)
  expect(wave.retention.mesh).toBe(false)
  expect(wave.modules).not.toContain('face.expression')
  expect(wave.modules).toContain('speech.text')
  expect(wave.source.audio_track).toBe(0)
  expect(video.source.audio_track).toBe(1)
  expect(im).toMatchObject({ mode: 'batch', follow_player: false, range: { from_ms: 0, to_ms: null } })
  expect(wave).toMatchObject({ mode: 'live', follow_player: true, attribution: 'unknown' })
  expect(video).toMatchObject({
    mode: 'live',
    follow_player: true,
    attribution: 'confirmed_single',
    range: form.range,
  })
  expect(forAsset({ ...form, channels: ['audio'] }, pic)).toBeNull()
  expect(forAsset(form, clip)?.range).toEqual(form.range)
  expect(completion({ request: form, progress_ms: 3175, duration_ms: 20000 } as Session)).toBe(0.5)
})

test('姿态修订延长同一事件，只在本人和实际持续时段显示', () => {
  const action = {
    ...rows[0],
    topic: 'body.action',
    track_id: 'f1',
    start_ms: 100,
    end_ms: 601,
    rev: 1,
  } as Signal
  const extended = { ...action, end_ms: 851, rev: 2 }
  const data = merge([extended], [action])
  expect(data).toEqual([extended])
  expect(current(forFace(data, 'f1'), 850)['body.action']).toBe(extended)
  expect(current(forFace(data, 'f1'), 851)['body.action']).toBeUndefined()
  expect(current(forFace(data, 'f2'), 400)['body.action']).toBeUndefined()
})
test('changing face filters expression rows while retaining the shared audio and captions', () => {
  const audio = rows.find((r) => r.topic === 'speech.text')!
  const sample = rows.find((r) => r.topic === 'face.expression')!
  const a = { ...sample, track_id: 'f1' }
  const b = { ...sample, track_id: 'f2' }
  const multi = [a, b, audio]
  expect(forFace(multi, 'f2')).toEqual([b, audio])
  expect(forFace(multi, 'f3')).toEqual([audio])
  expect(forFace(multi, '')).toEqual(multi)
})

test('a face box expires independently and cannot be restored by a future frame', () => {
  const a: Signal = {
    ...rows[0],
    topic: 'face.box',
    track_id: 'f1',
    start_ms: 100,
    status: 'ok',
    data: { xywh: [0, 0, 0.2, 0.2] },
  }
  const b: Signal = { ...a, track_id: 'f2', start_ms: 110 }
  const lost: Signal = { ...a, status: 'unavailable', start_ms: 150 }
  const multi = [a, b, lost, { ...a, start_ms: 900 }]
  expect(faceBoxes(multi, 120).map((x) => x.id)).toEqual(['f1', 'f2'])
  expect(faceBoxes(multi, 170).map((x) => x.id)).toEqual(['f2'])
  expect(faceBoxes(multi, 400)).toEqual([])
})

test('同人归并只投影画面，同一原编号再次归并后还能追溯，不改原事件和声音', () => {
  const topics = [
    'face.box',
    'face.expression',
    'face.au',
    'face.action',
    'body.action',
    'body.motion',
    'state.expression',
    'speech.text',
    'audio.vad',
    'user.marker',
  ] as const
  const original = topics.map((topic, i): Signal => ({
    ...rows[0],
    track_id: 'f40',
    topic,
    seq: i,
    event_id: 'e' + i,
  }))
  expect(groupFaces(original)).toBe(original)
  expect(groupFaces(original, {})).toBe(original)
  const grouped = groupFaces(original, { f40: 'f4' })
  const again = groupFaces(grouped, { f40: 'f2', f4: 'f2' })
  for (const [i, row] of again.entries()) {
    if (i < 7) {
      expect(row).toMatchObject({ track_id: 'f2', source_track_id: 'f40', event_id: 'e' + i })
      expect(sourceTrack(row)).toBe('f40')
      expect(atCurrentTrack(row, again[0])).toBe(row)
    } else expect(row).toBe(original[i])
  }
  expect(original.every((r) => r.track_id === 'f40' && !r.source_track_id)).toBe(true)
  expect(forFace(again, 'f2')).toHaveLength(original.length)
  expect(forFace(again, 'f40')).toHaveLength(3)
  expect(atCurrentTrack(again[1], { ...again[0], source_track_id: 'f51' })).toBeUndefined()
  expect(atCurrentTrack(again[3], { ...again[0], segment_id: 123 })).toBeUndefined()
})

test('详情按显示编号和原编号数值排序，查找大批归并记录时不把 F4 命中 F40', () => {
  expect(faceGroupRows()).toEqual({ merged: 0, groups: [] })
  const aliases = { f40: 'f2', f9: 'f2', f13: 'f11', f4: 'f2', f2: 'f2' }
  const { merged, groups } = faceGroupRows(aliases)
  expect(merged).toBe(4)
  expect(groups).toEqual([
    { id: 'F2', sources: ['F4', 'F9', 'F40'] },
    { id: 'F11', sources: ['F13'] },
  ])
  expect(matchingGroups(groups, ' f4 ')).toEqual([{ id: 'F2', sources: ['F4'] }])
  expect(matchingGroups(groups, '2')).toEqual([groups[0]])
  expect(matchingGroups(groups, '  ')).toEqual(groups)
  expect(matchingGroups(groups, '8')).toEqual([])
  const many = faceGroupRows(
    Object.fromEntries(Array.from({ length: 1000 }, (_, i) => ['f' + (i + 10), 'f1'])),
  )
  expect(many.merged).toBe(1000)
  expect(matchingGroups(many.groups, 'F1007')).toEqual([{ id: 'F1', sources: ['F1007'] }])
})
