import { expect, it, vi } from 'vitest'
import { Studio } from './studio.svelte'
import { rpc, type Asset, type Session, type VideoRegion } from './api'

vi.mock('./api', async (original) => ({
  ...(await original<typeof import('./api')>()),
  rpc: vi.fn(),
}))

function video() {
  const s = new Studio()
  s.asset = { path: 'test.mp4', kind: 'video', duration_ms: 60000, channels: ['visual'] } as Asset
  s.item = {
    id: 'video',
    kind: 'video',
    name: 'test.mp4',
    created_ms: 0,
    duration_ms: 60000,
    watermark_seq: 0,
    modules: ['face.expression'],
    dropped: 0,
    backend: {},
    status: 'running',
    segment_id: 1,
    progress_ms: 25000,
    played_segments: { 0: [0, 10000], 1: [20000, 25000] },
    request: {
      source: { kind: 'asset', asset_id: 'test' },
      mode: 'live',
      follow_player: true,
      channels: ['visual'],
      range: { from_ms: 0, to_ms: null },
    } as Session['request'],
  }
  s.segment = 1
  s.position = 22000
  return s
}

it('右键锁定选中时间和所属片段，保存时不改变播放头', async () => {
  const s = video()
  vi.spyOn(s, 'chart').mockImplementation(() => {})
  s.openMarker(s.markerAt(1200.6))
  s.position += 500
  s.markerText = '动作'
  await s.mark()
  expect(rpc).toHaveBeenCalledWith('marker', {
    id: 'video',
    marker: { label: '动作', at_ms: 1201, segment_id: 0 },
  })
  expect(s.position).toBe(22500)
  expect(s.markerDrop).toEqual({ at_ms: 1201, segment_id: 0 })
  expect(s.markerAt(65000).at_ms).toBe(60000)
  expect(s.markerAt(-10).at_ms).toBe(0)
  s.combined = false
  expect(s.markerAt(3000).segment_id).toBe(1)
})

const box: VideoRegion = [0.1, 0.2, 0.3, 0.4]
it('结束采集时短暂显示收束声波，普通视频结束不触发', async () => {
  vi.useFakeTimers()
  try {
    for (const live of [true, false]) {
      const s = video()
      const original = s.item!
      if (live) {
        s.item = {
          ...original,
          request: { ...original.request, source: { kind: 'mic', device_id: 'test' }, channels: ['audio'] },
        }
      }
      vi.spyOn(s, 'refresh').mockResolvedValue()
      vi.mocked(rpc).mockResolvedValueOnce({ ...s.item!, ending: true })
      await s.control('finish')
      expect(s.captureStopped).toBe(live)
      vi.advanceTimersByTime(800)
      expect(s.captureStopped).toBe(false)
    }
  } finally {
    vi.useRealTimers()
  }
})

it('框选时冻结播放，应用选区从当前视频时间切换并清除旧人脸', async () => {
  const s = video()
  const control = vi.spyOn(s, 'control').mockResolvedValue()
  s.play = true
  s.faceChoice = 'F1'
  expect(s.playing).toBe(true)
  s.selectingRegion = true
  expect(s.playing).toBe(false)
  await s.applyVideoRegion(box)
  expect(control).toHaveBeenCalledWith('region', { visual_region: box, at_ms: 22000 }, s.item)
  expect(s.faceChoice).toBe('')
  expect(s.selectingRegion).toBe(false)
  expect(s.play).toBe(true)
  expect(s.seeking).toBe(true)
})

it('已结束会话的选区带入新分析配置，保留原记录，支持恢复全画面', async () => {
  const s = video()
  const item = { ...s.item!, status: 'completed' } as Session
  s.item = item
  const setup = vi.spyOn(s, 'setup').mockResolvedValue()
  await s.applyVideoRegion(box)
  expect(setup).toHaveBeenCalledWith(s.asset, { ...item.request, selected_point: null, visual_region: box })
  expect(item.request.visual_region).toBeUndefined()
  s.item = undefined
  s.form = { ...item.request, visual_region: box }
  await s.applyVideoRegion(null)
  expect(s.form.visual_region).toBeNull()
})
