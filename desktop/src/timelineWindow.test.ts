import { expect, it, vi } from 'vitest'
import { rpc } from './api'
import { emptyView, Studio } from './studio.svelte'

vi.mock('./api', async (original) => ({
  ...(await original<typeof import('./api')>()),
  rpc: vi.fn(),
}))

function timeline() {
  const s = new Studio()
  vi.spyOn(s, 'chart').mockImplementation(() => {})
  vi.spyOn(s, 'windowRows').mockResolvedValue(undefined)
  s.asset = { duration_ms: 3000000 } as Studio['asset']
  s.axisLow = 10000
  s.axisHigh = 2410000
  s.start = s.axisLow
  s.position = 2200000
  return s
}

it('keeps fractional cursor time at its original pixel across playback and segment refresh', () => {
  const s = timeline()
  const at = 983456.123
  const fraction = (at - s.start) / s.span
  for (const zoom of [2, 20, 111, 90]) {
    s.setZoom(zoom, at)
    s.follow()
    expect(s.start + fraction * s.span).toBeCloseTo(at)
  }
})

it('pins a zoomed window to playback across zoom and seek, then lets the user browse', () => {
  const s = timeline()
  expect(s.followLatest).toBe(false)
  s.toggleFollowLatest()
  s.setZoom(20, 800000, true)
  expect([s.start, s.span]).toEqual([2080000, 120000])
  s.seek(900000)
  expect(s.start + s.span).toBe(900000)
  s.setZoom(40, 840000)
  expect([s.start, s.span]).toEqual([840000, 60000])
  s.seek(12000)
  expect(s.start).toBe(s.axisLow)
  s.seek(900000)
  s.panWindow(-1)
  expect(s.followLatest).toBe(false)
  s.tick(1100000)
  expect(s.start).toBe(834000)
  s.toggleFollowLatest()
  expect(s.start + s.span).toBe(1100000)
  s.toggleFollowLatest()
  s.tick(1300000)
  expect(s.start).toBe(1040000)
  s.toggleFollowLatest()
  s.clear()
  expect(s.followLatest).toBe(false)
})

it('keeps slow overview results while following, but discards them after manual pan', async () => {
  const s = timeline()
  s.item = {
    id: 'live',
    status: 'running',
    request: { mode: 'live', source: { kind: 'asset' }, range: { from_ms: 10000 }, channels: [] },
    segment_id: 1,
    progress_ms: 2410000,
    played_segments: { 0: [10000, 1200000], 1: [1250000, 2410000] },
    watermark_seq: 1,
  } as unknown as Studio['item']
  vi.mocked(rpc).mockImplementation(async () => emptyView())
  s.setZoom(20)
  s.toggleFollowLatest()
  s.tick(2200200)
  const first = s.loadChart(false)
  s.tick(2200400)
  await first
  expect(s.start + s.span).toBe(2200200)
  await s.loadChart(false)
  expect(s.start + s.span).toBe(2200400)
  s.tick(2410300)
  vi.mocked(s.chart).mockClear()
  await s.loadChart(false)
  expect(s.error).toBeNull()
  expect(s.start + s.span).toBe(2410300)
  expect(s.span).toBe(120000)
  expect(s.chart).not.toHaveBeenCalled()
  const pending = s.loadChart(false)
  s.panTo(1700000)
  await pending
  expect(s.start).toBe(1700000)
  expect(s.followLatest).toBe(false)
})

it('moves by 12s for a two minute window, clamping without seeking or resizing', () => {
  const s = timeline()
  s.setZoom(20, 800000, true)
  expect(s.start).toBe(740000)
  s.panWindow(1)
  s.follow()
  expect(s.start).toBe(752000)
  s.panWindow(-1)
  expect(s.start).toBe(740000)
  s.panTo(-1)
  expect(s.start).toBe(s.axisLow)
  s.panTo(3000000)
  expect(s.start + s.span).toBe(s.axisHigh)
  expect(s.span).toBe(120000)
  expect(s.position).toBe(2200000)
  s.seek(100000)
  expect(s.start).toBeLessThanOrEqual(s.position)
  expect(s.start + s.span).toBeGreaterThan(s.position)
})

it('keeps width as the live range grows and ignores stale responses after manual pan', async () => {
  const s = timeline()
  s.item = {
    id: 'live',
    request: { range: { from_ms: 10000, to_ms: 3000000 }, channels: [] },
    segment_id: 0,
    progress_ms: 2510000,
    watermark_seq: 1,
  } as unknown as Studio['item']
  s.setZoom(20, 800000, true)
  vi.mocked(rpc).mockImplementation(async () => emptyView())
  const stale = s.loadChart(false)
  s.panWindow(1)
  await stale
  expect(s.start).toBe(752000)
  await s.loadChart(false)
  expect(s.axisHigh).toBe(2510000)
  expect(s.span).toBe(120000)
  expect(s.start).toBe(752000)
})

it('keeps a refresh deadline under continuous playback and coalesces slow responses', async () => {
  vi.useFakeTimers()
  try {
    const s = new Studio()
    s.item = { id: 'test', request: { range: { from_ms: 0 } }, progress_ms: 10000 } as Studio['item']
    let resolve!: () => void
    const load = vi.spyOn(s, 'loadChart').mockImplementation(
      () =>
        new Promise<void>((done) => {
          resolve = done
        }),
    )
    for (let i = 0; i < 30; i++) {
      s.chart()
      await vi.advanceTimersByTimeAsync(33)
    }
    expect(load).toHaveBeenCalledTimes(1)
    resolve()
    await vi.advanceTimersByTimeAsync(100)
    expect(load).toHaveBeenCalledTimes(2)
    resolve()
  } finally {
    vi.useRealTimers()
  }
})

it('tracks the advancing right edge without changing the zoomed duration', async () => {
  const s = timeline()
  s.item = {
    id: 's',
    status: 'running',
    request: { mode: 'live', source: { kind: 'asset' }, range: { from_ms: 10000 }, channels: [] },
    segment_id: 0,
    progress_ms: 2410600,
    watermark_seq: 3,
  } as unknown as Studio['item']
  s.zoom = 20
  s.start = s.axisHigh - s.span
  s.position = s.axisHigh + 400
  s.follow()
  expect(s.chart).not.toHaveBeenCalled()
  vi.mocked(rpc).mockImplementation(async () => emptyView())
  await s.loadChart(false)
  expect(s.start + s.span).toBe(2410600)
  expect(s.span).toBe(120000)
})

it('leaves live playback running on entering observation, pausing only for a fixed selection', () => {
  const s = timeline()
  s.item = {
    id: 's',
    status: 'running',
    request: { mode: 'live', source: { kind: 'asset' }, range: { from_ms: 10000 }, channels: [] },
    segment_id: 0,
    progress_ms: 2410600,
    watermark_seq: 3,
  } as unknown as Studio['item']
  s.play = true
  s.inspect()
  expect(s.play).toBe(true)
  expect(s.inspection?.origin).toBe('position')
  s.selection = [2200000, 2300000]
  s.inspect()
  expect(s.play).toBe(false)
  expect(s.inspection?.origin).toBe('selection')
})
