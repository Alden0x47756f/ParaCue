import { expect, it, vi } from 'vitest'
import { forAsset, rpc, toRequest, type Asset, type Settings } from './api'
import { emptyView, Studio } from './studio.svelte'
import type { Episode } from './responses'

vi.mock('./api', async (original) => ({
  ...(await original<typeof import('./api')>()),
  rpc: vi.fn(async () => true),
}))

const asset = {
  asset_id: 'interview',
  kind: 'video',
  path: 'synthetic.mp4',
  duration_ms: 20000,
  channels: ['visual', 'audio'],
  audio_tracks: [{}],
  cache: false,
} as Asset
const settings = {
  vision: 'hybrid',
  history: true,
  enable_transcript: true,
  save_transcript: true,
  subject: 'multi',
} as Settings
const request = () => toRequest(settings, { kind: 'asset', asset_id: asset.asset_id }, true, true)
const clip = {
  id: 'first',
  segment_id: 0,
  from_ms: 5000,
  answer_ms: 6200,
  to_ms: 9000,
  face: 'f1',
} as Episode

function saved() {
  const s = new Studio()
  s.asset = asset
  s.item = {
    id: 'saved',
    name: 'synthetic',
    created_ms: 0,
    watermark_seq: 1,
    modules: [],
    dropped: 0,
    backend: {},
    status: 'completed',
    request: request(),
    kind: 'video',
    segment_id: 1,
    duration_ms: 20000,
    progress_ms: 18000,
    played_segments: { 0: [0, 9000], 1: [4000, 18000] },
  }
  s.allView = { ...emptyView(), segments: s.item.played_segments }
  s.segment = 1
  s.faceChoice = 'f7'
  vi.spyOn(s, 'windowRows').mockResolvedValue(undefined)
  vi.spyOn(s, 'chart').mockImplementation(() => {})
  return s
}

it('重播已保存的重叠段保持原段到终点，之后普通播放恢复默认选择', () => {
  const s = saved()
  s.replayResponse(clip)
  expect(s.replayingResponse(clip)).toBe(true)
  expect(s.segment).toBe(0)
  s.tick(6500)
  s.follow()
  expect(s.segment).toBe(0)
  s.tick(9070)
  expect(s.position).toBe(9000)
  expect(s.segment).toBe(0)
  expect(s.replayTo).toBeNull()
  expect(s.play).toBe(false)
  s.togglePlayback()
  s.tick(9150)
  expect(s.segment).toBe(1)
  expect(s.faceChoice).toBe('f7')
})

it('暂停分析时可直接复看完整的已播区间，不触发后台跳转或推进时钟', async () => {
  const s = saved()
  s.item!.status = 'paused'
  expect(s.playLocked).toBe(true)
  expect(s.canReplayResponse({ ...clip, to_ms: 9001 })).toBe(false)
  expect(s.canReplayResponse(clip)).toBe(true)
  vi.mocked(rpc).mockClear()
  s.replayResponse(clip)
  expect(s.playing).toBe(true)
  s.tick(7200, true)
  s.tick(9050, true)
  await s.savePlayback()
  expect(s.position).toBe(9000)
  expect(s.segment).toBe(0)
  expect(s.seeking).toBe(false)
  expect(s.item?.status).toBe('paused')
  expect(vi.mocked(rpc).mock.calls.some(([method]) => method === 'control')).toBe(false)
})

it('校订问答仅打开本轮第一句回答，校订器只打开一次，返回反应时保留局部人物', () => {
  const s = saved()
  const e = {
    ...clip,
    answer_ids: ['first', 'continuation'],
    speaker_id: 's2',
    answer_text: 'Yes, I agree.',
    pair_status: 'exchange' as const,
  }
  const t = {
    id: 'first',
    segment_id: 0,
    start_ms: 6100,
    end_ms: 7000,
    speaker_id: 's2',
    text: 'Yes,',
    stamp: 'recent',
    members: [],
    metrics: {},
    pair_status: null,
    question_id: null,
    latency_ms: null,
    overlap_ms: null,
  }
  s.allView = { ...s.allView, edit_rev: 2, turns: [t] }
  s.responseTarget = { segment: 0, at_ms: e.answer_ms, selected: e.id, perspective: 'f3' }
  vi.mocked(rpc).mockClear()
  s.editResponse(e, 2)
  expect(s.panel).toBe('text')
  expect(s.position).toBe(6100)
  expect(s.focus?.turn).toEqual(t)
  expect(s.takeResponseEdit(s.focus!)).toBe(true)
  expect(s.takeResponseEdit(s.focus!)).toBe(false)
  s.showResponses(s.focus!)
  expect(s.responseTarget?.turn_id).toBe('first')
  expect(s.responseTarget?.perspective).toBe('f3')
  expect(s.faceChoice).toBe('f7')
  expect(vi.mocked(rpc).mock.calls.some(([method]) => method === 'edit_turn')).toBe(false)
  for (const patch of [
    { segment_id: 1 },
    { speaker_id: 's1' },
    { answer_ids: ['missing'] },
    { answer_text: '' },
    { answer_text: 'No, I disagree.' },
    { answer_ids: ['first'] },
    { pair_status: 'window' as const },
  ])
    expect(s.responseAnswer({ ...e, ...patch }, 2)).toBeUndefined()
  expect(s.responseAnswer(e, 1)).toBeUndefined()
  expect(s.responseAnswer({ ...e, answer_text: t.text, answer_ids: [t.id] }, 2)?.id).toBe(t.id)
  s.editResponse(e, 2)
  s.item!.repairing = true
  expect(s.takeResponseEdit(s.focus!)).toBe(false)
  s.item!.repairing = false
  s.editResponse(e, 2)
  s.allView = { ...s.allView, turns: [{ ...t, stamp: 'replacement' }] }
  expect(s.takeResponseEdit(s.focus!)).toBe(false)
  s.allView = { ...s.allView, turns: [{ ...t, stale: true }] }
  expect(s.responseAnswer(e, 2)).toBeUndefined()
})

it('未归属短句单独校订，仅允许打开本轮中版本仍匹配的原句', () => {
  const s = saved()
  const fragment = { id: 'unknown', start_ms: 6900, end_ms: 7470, stamp: 'v1' }
  const e = { ...clip, answer_end_ms: 8600, unattributed: [fragment] }
  const t = {
    ...fragment,
    segment_id: 0,
    speaker_id: null,
    text: 'A.',
    members: [],
    metrics: {},
    pair_status: null,
    question_id: null,
    latency_ms: null,
    overlap_ms: null,
  }
  s.allView = { ...s.allView, edit_rev: 2, turns: [t] }
  expect(s.responseFragment(e, 2, fragment.id)?.turn).toEqual(t)
  expect(s.responseFragment(e, 1, fragment.id)).toBeUndefined()
  expect(s.responseFragment(e, 2, 'different')).toBeUndefined()
  expect(s.responseFragment({ ...e, segment_id: 1 }, 2, fragment.id)).toBeUndefined()
  s.editResponse(e, 2, fragment.id)
  expect(s.position).toBe(fragment.start_ms)
  expect(s.takeResponseEdit(s.focus!)).toBe(true)
  s.allView = { ...s.allView, turns: [{ ...t, stamp: 'v2' }] }
  expect(s.responseFragment(e, 2, fragment.id)).toBeUndefined()
  s.allView = { ...s.allView, turns: [{ ...t, speaker_id: 's1' }] }
  expect(s.responseFragment(e, 2, fragment.id)).toBeUndefined()
})

it('分段视图先切换实际读数，换问答或相同编号的另一段直接重播，原条再次点击暂停', () => {
  const s = saved()
  s.combined = false
  s.replayResponse(clip)
  expect(s.segment).toBe(0)
  expect(s.chart).toHaveBeenCalledWith(true)
  const next = { ...clip, id: 'second', from_ms: 5800 }
  s.replayResponse(next)
  expect(s.position).toBe(5800)
  expect(s.replayingResponse(clip)).toBe(false)
  const other = { ...next, segment_id: 1 }
  s.replayResponse(other)
  expect(s.segment).toBe(1)
  expect(s.replayingResponse(other)).toBe(true)
  expect(s.replayingResponse(next)).toBe(false)
  s.replayResponse(other)
  expect(s.play).toBe(false)
  expect(s.replayTo).toBeNull()
})

it('手动拖动、普通播放、进入复核都清除本次回放，复核返回仍保留所选条目', () => {
  const s = saved()
  s.replayResponse(clip)
  s.seek(5700)
  expect(s.segment).toBe(1)
  expect(s.replayTo).toBeNull()
  s.replayResponse(clip)
  s.togglePlayback()
  s.togglePlayback()
  s.tick(6100)
  expect(s.segment).toBe(1)
  s.replayResponse(clip)
  s.inspectResponse(clip)
  expect(s.replayTo).toBeNull()
  expect(s.inspection?.segment).toBe(0)
  s.leaveInspection()
  expect(s.responseTarget).toEqual({ segment: 0, at_ms: 6200, selected: clip.id })
  expect(s.faceChoice).toBe('f7')
})

it('重新分析沿用旧会话明确的保存偏好，已有原片副本继续引用，原记录保持原样', async () => {
  const s = new Studio()
  s.settings = settings
  const prior = request()
  prior.retention.media = prior.retention.mesh = prior.retention.transcript = false
  await s.setup(asset, prior)
  expect(s.form?.retention).toEqual(prior.retention)
  await s.setup({ ...asset, archived: true }, prior)
  expect(s.form?.retention).toEqual({ ...prior.retention, media: true })
  expect(prior.retention.media).toBe(false)
  s.settings = { ...settings, save_transcript: false }
  await s.setup(asset, request())
  expect(s.form?.retention.transcript).toBe(true)
})

it('新会话沿用字幕默认值，关闭保留结果时提交副本不保留任何原片、字幕或网格', async () => {
  const s = new Studio()
  s.settings = { ...settings, save_transcript: false }
  await s.setup(asset)
  expect(s.form?.retention).toMatchObject({ signals: true, media: true, transcript: false })
  const draft = request()
  draft.retention.signals = false
  expect(forAsset(draft, asset)?.retention).toMatchObject({
    signals: false,
    media: false,
    transcript: false,
    mesh: false,
  })
  expect(draft.retention).toMatchObject({ media: true, transcript: true, mesh: true })
})
