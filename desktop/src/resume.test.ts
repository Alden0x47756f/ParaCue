import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { emptyView, Studio } from './studio.svelte'
import { rpc, type Session, type Settings } from './api'

vi.mock('./api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api')>()),
  rpc: vi.fn(),
  subscribe: vi.fn(async () => {}),
  host: vi.fn(async () => null),
}))

function session(progress: number, all = false): Session {
  return {
    id: 'resume',
    status: 'running',
    kind: 'video',
    duration_ms: 332138,
    progress_ms: progress,
    segment_id: 0,
    watermark_seq: 42,
    request: {
      mode: 'batch',
      source: { kind: 'asset' },
      range: { from_ms: 0, to_ms: null },
      follow_player: true,
    },
    playback: {
      at_ms: 224833,
      all,
      ranges: [
        [0, 72668],
        [140833, 142234],
        [198389, 224834],
      ],
    },
  } as Session
}

let studio: Studio, latest: Session
beforeEach(() => {
  vi.stubGlobal('window', { innerWidth: 1300 })
  vi.useFakeTimers()
  studio = new Studio()
  studio.settings = {} as Settings
  latest = session(146581)
  vi.mocked(rpc)
    .mockReset()
    .mockImplementation(async (method) => {
      switch (method) {
        case 'status':
          return latest
        case 'sessions':
          return [latest]
        case 'cloud':
          return []
        case 'playback':
          return true
        case 'control':
          return latest
        case 'overview':
          return {
            ...emptyView(),
            series: {
              energy: [
                [2000, -30],
                [90000, -16],
                [141000, -12],
                [224832, -8],
              ].filter(([at]) => at < latest.progress_ms),
            },
          }
        case 'events':
          return {
            meta: { next_cursor: null, watermark_seq: 42 },
            data: [
              {
                seq: 1,
                event_id: 'f',
                topic: 'face.expression',
                segment_id: 0,
                start_ms: 224800,
                end_ms: 224800,
                status: 'ok',
                data: { top: 'neutral' },
              },
              {
                seq: 2,
                event_id: 'a',
                topic: 'audio.prosody',
                segment_id: 0,
                start_ms: 224832,
                end_ms: 224864,
                status: 'ok',
                data: { f0_hz: 166.5 },
              },
            ].filter((row) => row.start_ms < latest.progress_ms),
          }
        default:
          throw Error(method)
      }
    })
})
afterEach(() => {
  studio.clear()
  vi.clearAllTimers()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

function realtime() {
  latest = session(12000)
  latest.request.mode = 'live'
  latest.playback = undefined
  latest.segment_id = 1
  latest.played_segments = {
    0: [0, 3400],
    1: [10000, 12000],
  }
}

function controls() {
  return vi
    .mocked(rpc)
    .mock.calls.filter(([method]) => method === 'control')
    .map(([, args]) => args)
}

it('拖入多个文件不会导入首个文件，也不新建后台队列', async () => {
  await studio.importPaths(['first.mp4', 'second.mp4'])
  expect(studio.error?.code).toBe('SINGLE_FILE')
  expect(rpc).not.toHaveBeenCalled()
})

it('回看动作复用原来的人物和连续段，直到第一次进入未分析区间才请求跳转', async () => {
  realtime()
  await studio.openJob(latest)
  expect(studio.liveFile).toBe(true)
  expect(studio.ahead).toBe(false)
  studio.locateSignal(0, 800, 'f1')
  expect(studio.segment).toBe(0)
  expect(studio.seeking).toBe(false)
  expect(studio.play).toBe(false)
  studio.togglePlayback()
  studio.tick(2200, true)
  await vi.advanceTimersByTimeAsync(65)
  expect(controls()).toEqual([])
  studio.tick(3430, true)
  expect(studio.seeking).toBe(true)
  await vi.advanceTimersByTimeAsync(70)
  expect(controls()).toEqual([{ id: latest.id, command: { action: 'seek', at_ms: 3430 } }])
  latest = {
    ...latest,
    progress_ms: 3430,
    segment_id: 2,
    played_segments: { ...latest.played_segments, 2: [3430, 3430] },
  }
  await studio.refresh()
  expect(studio.segment).toBe(2)
  expect(studio.seeking).toBe(false)
  studio.tick(3470, true)
  expect(controls().at(-1)).toEqual({ id: latest.id, segment: 2, command: { action: 'clock', at_ms: 3470 } })
})

it('取消尚未提交的连续拖动，回看同段时不重算，追上已播位置后继续发时钟', async () => {
  realtime()
  await studio.openJob(latest)
  studio.seek(7800)
  studio.seek(11900)
  expect(studio.segment).toBe(1)
  studio.tick(11980, true)
  await vi.advanceTimersByTimeAsync(70)
  expect(controls()).toEqual([])
  studio.tick(12050, true)
  expect(controls()).toEqual([{ id: latest.id, segment: 1, command: { action: 'clock', at_ms: 12050 } }])
})

it('模型明显落后时等待处理，暂停期间不自动恢复播放', async () => {
  realtime()
  await studio.openJob(latest)
  studio.tick(13600, true)
  await studio.refresh()
  expect(studio.playing).toBe(false)
  expect(studio.playbackRequested).toBe(true)
  studio.togglePlayback()
  latest = { ...latest, progress_ms: 13500 }
  await studio.refresh()
  expect(studio.playing).toBe(false)
  studio.togglePlayback()
  expect(studio.playing).toBe(true)
})

it('已结束的实时会话重开后，跳过的空白区不借用预读结果', async () => {
  realtime()
  latest.status = 'completed'
  await studio.openJob(latest)
  vi.mocked(rpc).mockClear()
  studio.seek(3610)
  await vi.advanceTimersByTimeAsync(40)
  expect(studio.pointRows).toEqual([])
  expect(vi.mocked(rpc).mock.calls.some(([method]) => method === 'events')).toBe(false)
  studio.seek(11200)
  expect(studio.segment).toBe(1)
  expect(vi.mocked(rpc).mock.calls.some(([method]) => method === 'events')).toBe(true)
  expect(controls()).toEqual([])
})

it.each([false, true])('播放位置超前时保留光标，解析追上时补读当前帧，全部结果 %s', async (all) => {
  latest = session(146581, all)
  await studio.openJob(latest)
  expect(studio.error).toBeNull()
  expect(studio.pendingFrame).toBe(true)
  expect(studio.playing).toBe(false)
  expect(studio.axisHigh).toBeGreaterThan(studio.position)
  expect(studio.overview.series.energy.some(([at]) => at === 90000)).toBe(all)
  expect(studio.overview.series.energy.some(([at]) => at >= 146581)).toBe(false)
  expect(vi.mocked(rpc).mock.calls.filter(([method]) => method === 'events')).toHaveLength(0)
  latest = session(230000, all)
  await studio.refresh()
  await vi.advanceTimersByTimeAsync(120)
  expect(studio.playing).toBe(true)
  expect(studio.axisHigh).toBe(all ? 230000 : 224834)
  expect(studio.readings['face.expression']?.data.top).toBe('neutral')
  expect(studio.readings['audio.prosody']?.data.f0_hz).toBe(166.5)
})

it('退出后重开以刚写入的进度和播放位置为准，后台暂停也能回看已解析部分', async () => {
  const stale = session(146581)
  stale.playback = { at_ms: 72667, all: true, ranges: [[0, 72668]] }
  latest = { ...session(330651), status: 'paused', interrupted: true }
  await studio.openJob(stale)
  expect(studio.position).toBe(224833)
  expect(studio.axisHigh).toBe(224834)
  expect(studio.readings['audio.prosody']?.data.f0_hz).toBe(166.5)
  expect(studio.playLocked).toBe(false)
  studio.togglePlayback()
  expect(studio.playing).toBe(true)
  studio.toggleScope()
  await vi.advanceTimersByTimeAsync(10)
  expect(studio.axisHigh).toBe(330651)
  expect(studio.overview.series.energy.some(([ms]) => ms === 90000)).toBe(true)
  expect(studio.watched).toEqual(latest.playback!.ranges)
  expect(vi.mocked(rpc).mock.calls.some(([method]) => method === 'control')).toBe(false)
})

it('等待时主动暂停不会自动播放，跳回已解析位置无需等待', async () => {
  await studio.openJob(latest)
  studio.togglePlayback()
  latest = session(230000)
  await studio.refresh()
  expect(studio.playing).toBe(false)
  expect(studio.readings['audio.prosody']?.data.f0_hz).toBe(166.5)
  studio.seek(258000)
  expect(studio.pendingFrame).toBe(true)
  expect(studio.pointRows).toEqual([])
  studio.returnToAnalysis()
  expect(studio.pendingFrame).toBe(false)
  expect(studio.position).toBeLessThan(230000)
  expect(studio.playing).toBe(false)
})

it('切换来源会更新全部和跟随视图，旧请求不能覆盖新读数，重开默认时序', async () => {
  latest = { ...session(330651), status: 'paused' }
  latest.request.modules = ['face.expression', 'face.au']
  await studio.openJob(latest)
  expect(studio.singleFrame).toBe(false)
  expect(studio.canUseTemporal).toBe(true)
  let finish!: (view: ReturnType<typeof emptyView>) => void
  vi.mocked(rpc).mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)))
  const slow = studio.loadChart(true)
  studio.setSingleFrame(true)
  await vi.advanceTimersByTimeAsync(10)
  const lastView = () =>
    vi
      .mocked(rpc)
      .mock.calls.filter(([method]) => method === 'overview')
      .at(-1)?.[1]
  expect(lastView()).toMatchObject({ view: { single_frame: true } })
  studio.toggleScope()
  await vi.advanceTimersByTimeAsync(10)
  expect(lastView()).toMatchObject({ view: { single_frame: true } })
  expect(studio.axisHigh).toBe(330651)
  finish({ ...emptyView(), watermark_seq: 999 })
  await slow
  expect(studio.overview.watermark_seq).not.toBe(999)
  studio.metric = 'surprise'
  studio.setSingleFrame(false)
  await vi.advanceTimersByTimeAsync(10)
  expect(lastView()).toMatchObject({ view: { single_frame: false } })
  expect(studio.metric).not.toBe('surprise')
  studio.setSingleFrame(true)
  studio.clear()
  await studio.openJob(latest)
  expect(studio.singleFrame).toBe(false)
})
