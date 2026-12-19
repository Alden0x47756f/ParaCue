import { tr } from './i18n.svelte'
import { open, save, confirm } from './prompts.svelte'
import { untrack } from 'svelte'
import {
  host,
  rpc,
  subscribe,
  ended,
  modelBusy,
  problem,
  toRequest,
  mediaTypes,
  windowAction,
  formatTime,
  zh,
  type Asset,
  type Session,
  type Settings,
  type Signal,
  type Overview,
  type Page,
  type Topic,
  type Turn,
  type Fault,
  type Request,
  type VideoRegion,
  type Caps,
  type Dict,
} from './api'
import { visibleChoices } from './faceGroups'
import { withArmMovements } from './body'
import { merge, current, faceBoxes, forFace } from './events'
import {
  captionAt,
  displayReadings,
  speakerIds,
  editedMembers,
  playbackRows,
  temporalFor,
} from './presentation'
import { forAsset } from './api'
import {
  bounds,
  include,
  restrict,
  covers,
  nearby,
  segmentCoverage,
  segmentForRange,
  type Span,
} from './coverage'
import { Study, type SavedStudy } from './study.svelte'
import { currentSpan, type Inspection } from './reaction'
import type { Episode } from './responses'
import { groupFaces } from './events'
import { collectMoments, replayBounds, type Moment } from './moments'
import type { Profile, Report, Part, SavedReport, Behavior } from './cloud.svelte'

export type Modal =
  | 'settings'
  | 'cloud'
  | 'behavior'
  | 'contrast'
  | 'capture'
  | 'url'
  | 'export'
  | 'marker'
  | 'close'
  | 'help'
  | 'diagnostics'
  | 'delete'
  | 'api'
  | 'benchmark'
  | 'selection'
  | 'none'
export const emptyView = (): Overview => ({
  series: {},
  events: [],
  speech: [],
  gaps: [],
  transcript: [],
  watermark_seq: 0,
})
export class Studio {
  settings = $state<Settings>()
  caps = $state<Caps>()
  bodyAvailable = $derived(!!this.caps?.modules.find((m) => m.id === 'body.action')?.available)
  jobs = $state<Session[]>([])
  page = $state<'home' | 'history' | 'work'>('home')
  dialog = $state<Modal>('none')
  fromTimeline = false
  review = $state.raw<Report>()
  study = $state.raw<Study>()
  inspection = $state.raw<Inspection>()
  inspectionFace = $state('')
  behavior = $state.raw<Behavior>()
  global = $state.raw<Report>()
  parts = $state.raw<Part[]>([])
  automatic = $state<{ interval: 5 | 10; profile: Profile }>()
  reportPage = $state<'review' | 'intervals'>('review')
  private reportStamp = -1
  error = $state<Fault | null>(null)
  busy = $state('')
  exportRows = $state(0)
  private exportTicket = ''
  asset = $state<Asset>()
  item = $state<Session>()
  contrastTurn = $state.raw<Turn | undefined>()
  canRecompute = $derived(
    !!this.caps?.local_contrast &&
      this.item?.kind === 'video' &&
      !!this.item.asset_id &&
      this.item.request.channels.includes('visual') &&
      this.item.request.channels.includes('audio'),
  )
  canReadSignals = $derived(
    !!this.caps?.signal_contrast &&
      !!this.item &&
      this.item.kind !== 'image' &&
      this.item.request.channels.includes('visual') &&
      this.item.request.channels.includes('audio'),
  )
  canCompare = $derived(this.canReadSignals || this.canRecompute)
  compareTurn(t: Turn) {
    this.play = false
    this.contrastTurn = t
    this.fromTimeline = false
    this.dialog = 'contrast'
  }
  private selectSegment(segment: number) {
    if (!this.item) return
    if (this.focus && this.focus.segment !== segment) this.focusId = ''
    if (this.item.segment_id && this.segment !== segment) {
      this.segment = segment
      this.loaded = [-1, -1]
      this.pointRows = []
      if (!this.combined) this.chart(true)
    }
  }
  locateSignal(segment: number, at: number, face?: string | null) {
    if (!this.item) return
    this.selectSegment(segment)
    if (face) this.chooseFace(face)
    this.seek(at, 0, true, segment)
  }
  form = $state<Request>()
  active = $derived(
    this.jobs.find((j) => ['preparing', 'capturing', 'running'].includes(j.status)) ??
      this.jobs.find((j) => !ended(j) && !j.interrupted),
  )
  running = $derived(!!this.item && !ended(this.item))
  isDevice = $derived(!!this.item && this.item.request.source.kind !== 'asset')
  capturing = $derived(this.isDevice && this.running && !this.item?.asset_id)
  isRealtime = $derived(this.running && (this.item?.request.mode === 'live' || this.capturing))
  liveFile = $derived(this.item?.request.mode === 'live' && !!this.item.request.follow_player)
  private reviewSegment = $state<number | null>(null)
  private nextStart: number | null = null
  private catchingUp = $state(false)
  ahead = $derived(this.item?.request.mode === 'batch' && !!this.item.request.follow_player)
  showAll = $state(false)
  followPlayback = $derived(this.ahead && !this.showAll)
  watched = $state.raw<Span[]>([])
  combined = $state(true)
  axisLow = $state(0)
  axisHigh = $state(1)
  axisLength = $derived(Math.max(1, this.axisHigh - this.axisLow))
  selectedParts = $derived(this.parts.filter((part) => part.summary?.trim()))
  visibleParts = $derived(
    this.followPlayback
      ? this.selectedParts.filter((p) => covers(this.watched, p.from_ms, p.to_ms))
      : this.selectedParts,
  )
  private lastSave = 0
  private viewWrite = Promise.resolve()
  private pendingView = false
  liveHead = $state(0)
  duration = $derived(
    Math.max(
      this.asset?.duration_ms || this.item?.duration_ms || 0,
      this.item?.progress_ms || 0,
      this.capturing ? this.liveHead : 0,
    ),
  )
  position = $state(0)
  // The playhead may be restored (or explicitly moved) beyond the last committed frame.
  // Keep that exact target. It is not a reading from the edge of the analysis.
  pendingFrame = $derived(
    this.ahead &&
      this.running &&
      !!this.item &&
      this.position >= this.item.progress_ms &&
      this.item.progress_ms < (this.item.request.range.to_ms ?? this.duration),
  )
  nearPart = $derived(nearby(this.parts, this.position, this.followPlayback ? this.watched : undefined))
  currentInsight = $derived.by(() => {
    if (!this.global) return this.nearPart?.summary
    const moment = nearby(this.global.moments, this.position, this.followPlayback ? this.watched : undefined)
    return moment?.interpretation || moment?.observation
  })
  segment = $state(0)
  inspectOnly = $state(false)
  pointRows = $state.raw<Signal[]>([])
  overview = $state.raw<Overview>(emptyView())
  allView = $state.raw<Overview>(emptyView())
  panel = $state<'changes' | 'current' | 'text' | 'events' | 'actions' | 'responses'>('changes')
  responseTarget = $state.raw<{
    segment: number
    at_ms: number
    turn_id?: string
    selected?: string
    perspective?: string
  }>()
  private editOnOpen?: { id: string; segment: number; stamp: string; revision: number }
  responseAnswer(e: Episode, revision?: number) {
    if (
      !this.item ||
      this.item.repairing ||
      e.pair_status === 'window' ||
      !e.answer_text.trim() ||
      !e.answer_ids.length ||
      revision !== (this.allView.edit_rev ?? 0)
    )
      return
    const m = this.moments.byId.get(e.answer_ids[0])
    const t = m?.turn
    // A live transcript can replace a line before the page catches up,
    // even when no manual edit has advanced the edit revision.
    const first = t?.text.trim()
    if (
      m &&
      t?.stamp &&
      !t.stale &&
      first &&
      (e.answer_ids.length === 1
        ? e.answer_text.trim() === first
        : e.answer_text.trimStart().startsWith(first)) &&
      t.id === e.answer_ids[0] &&
      t.segment_id === e.segment_id &&
      t.speaker_id === e.speaker_id &&
      t.start_ms <= e.answer_ms &&
      e.answer_ms < t.end_ms
    )
      return m
  }
  responseFragment(e: Episode, revision: number | undefined, id: string) {
    const part = e.unattributed?.find((p) => p.id === id)
    if (!part?.stamp || !this.item || this.item.repairing || revision !== (this.allView.edit_rev ?? 0)) return
    const m = this.moments.byId.get(part.id)
    const t = m?.turn
    if (
      t &&
      !t.speaker_id &&
      !t.stale &&
      t.id === part.id &&
      t.stamp === part.stamp &&
      t.segment_id === e.segment_id &&
      t.start_ms === part.start_ms &&
      t.end_ms === part.end_ms &&
      e.answer_ms <= t.start_ms &&
      t.end_ms <= e.answer_end_ms
    )
      return m
  }
  editResponse(e: Episode, revision?: number, fragment?: string) {
    const m = fragment ? this.responseFragment(e, revision, fragment) : this.responseAnswer(e, revision)
    if (!m?.turn || revision == null) return
    this.panel = 'text'
    this.focusOn(m, m.start)
    this.editOnOpen = { id: m.id, segment: m.segment, stamp: m.turn.stamp, revision }
  }
  takeResponseEdit(m: Moment) {
    const ticket = this.editOnOpen
    this.editOnOpen = undefined
    return (
      !!ticket &&
      !this.item?.repairing &&
      !m.turn?.stale &&
      this.panel === 'text' &&
      this.focusId === m.id &&
      ticket.id === m.id &&
      ticket.segment === m.segment &&
      ticket.stamp === m.turn?.stamp &&
      ticket.revision === (this.allView.edit_rev ?? 0)
    )
  }
  showResponses(moment?: Moment) {
    if (!this.item || this.item.kind === 'image') return
    this.focusId = ''
    this.responseTarget = {
      segment: moment?.segment ?? this.segment,
      at_ms: moment?.at ?? this.position,
      turn_id: moment?.turn?.id,
      perspective:
        moment?.turn &&
        this.responseTarget?.segment === moment.segment &&
        this.responseTarget.selected === moment.turn.id
          ? this.responseTarget.perspective
          : undefined,
    }
    this.showPanel = true
    this.panel = 'responses'
  }
  replayingResponse(e: Episode) {
    const clip = this.replayClip
    return this.play && clip?.id === e.id && clip.segment === e.segment_id
  }
  canReplayResponse(e: Episode) {
    if (!this.item || !this.asset?.path || this.capturing) return false
    // A paused player clock locks advancing the analysis. Replaying a
    // complete recorded span enters local review without restarting it.
    if (this.liveFile && this.item.status === 'paused') {
      const span = this.item.played_segments?.[e.segment_id]
      return !this.seeking && !!span && e.from_ms >= span[0] && e.to_ms <= span[1]
    }
    return !this.playLocked
  }
  replayResponse(e: Episode) {
    if (!this.canReplayResponse(e)) return
    if (this.replayingResponse(e)) {
      this.play = false
      this.replayTo = null
      return
    }
    this.selectSegment(e.segment_id)
    this.seek(e.from_ms, 0, false, e.segment_id)
    this.replayClip = { to: e.to_ms, id: e.id, segment: e.segment_id }
    this.play = true
  }
  inspectResponse(e: Episode) {
    if (!this.item || this.item.kind === 'image') return
    this.play = false
    this.replayTo = null
    this.fromTimeline = false
    this.dialog = 'none'
    this.responseTarget = { segment: e.segment_id, at_ms: e.answer_ms, selected: e.id }
    this.inspectionFace = e.face ?? ''
    this.inspection = {
      segment: e.segment_id,
      from_ms: e.from_ms,
      to_ms: e.to_ms,
      face: e.face ?? undefined,
      origin: 'response',
      episode: e,
    }
  }
  curves = $state(true)
  moments = $derived(
    collectMoments(this.allView, this.followPlayback ? untrack(() => this.watched) : undefined),
  )
  focusId = $state('')
  focus = $derived(this.moments.byId.get(this.focusId))
  // An explicit response replay owns its segment for the whole clip. Existing
  // seeks, normal playback and other tools clear or replace it via replayTo.
  private replayClip = $state.raw<{ to: number; id?: string; segment?: number }>()
  get replayTo() {
    return this.replayClip?.to ?? null
  }
  set replayTo(to: number | null) {
    this.replayClip = to == null ? undefined : { to }
  }
  focusOn(m: Moment, at = m.at) {
    if (!this.item) return
    this.editOnOpen = undefined
    this.showPanel = true
    if (this.panel !== 'text' || !m.turn?.text) this.panel = 'changes'
    this.selectSegment(m.segment)
    this.focusId = m.id
    this.seek(at, 0, true, m.segment)
  }
  replay(m: Moment) {
    if (!this.item || this.capturing || this.playLocked) return
    if (this.replayTo != null && this.playing) {
      this.replayTo = null
      this.play = false
      return
    }
    const limits = this.allView.segments?.[m.segment]
    const [a, b] = replayBounds(
      m,
      Math.max(this.item.request.range.from_ms, limits?.[0] ?? 0),
      Math.min(this.duration, this.item.request.range.to_ms ?? this.duration, limits?.[1] ?? this.duration),
      this.followPlayback ? this.watched : undefined,
    )
    if (a >= b) return
    this.seek(a, 0, false, m.segment)
    this.replayTo = b
    this.play = true
  }
  async correct(edit: Dict) {
    const id = this.item?.id
    if (!id) return
    const rev = await rpc<number>('edit_turn', { id, edit })
    if (id !== this.item?.id) return
    this.chartSequence++
    await this.loadChart(true)
    if (this.study?.target?.grouped && this.study.target.id === id)
      await this.study.refreshLines().catch(() => {})
    return rev
  }
  inspect(moment?: Moment, atPlayhead = false) {
    const item = this.item
    if (!item || item.kind === 'image') return
    if (!this.isRealtime || moment || (!atPlayhead && this.selection)) this.play = false
    this.dialog = 'none'
    this.fromTimeline = false
    this.inspectionFace = ''
    const selected = !atPlayhead && !moment ? this.selection : undefined
    const segment = moment?.segment ?? (selected ? this.selectionSegment : this.segment)
    const bounds =
      item.played_segments?.[segment] ?? (item.segment_id ? this.allView.segments?.[segment] : undefined)
    const lo = Math.max(item.request.range.from_ms, bounds?.[0] ?? 0)
    const hi = Math.min(
      item.request.range.to_ms ?? this.duration,
      bounds?.[1] ?? (item.progress_ms || this.duration),
    )
    const [from_ms, to_ms] = moment
      ? [moment.start, moment.end]
      : (selected ?? currentSpan(this.position, lo, hi))
    this.inspection = {
      segment,
      from_ms,
      to_ms,
      face: moment?.turn?.face_id || this.faceChoice || undefined,
      origin: moment ? 'line' : selected ? 'selection' : 'position',
    }
  }
  leaveInspection() {
    this.inspection = undefined
    this.inspectionFace = ''
  }
  async reviewTurn(moment: Moment) {
    if (!this.item || !moment.turn) return
    const id = this.item.id
    const line = moment.turn
    const saved = this.study
    const generation = this.version
    const study = new Study()
    const first = moment.question ?? moment.previous ?? moment.turn
    const bounds = this.allView.segments?.[moment.segment]
    const from_ms = Math.max(
      bounds?.[0] ?? 0,
      this.item.request.range.from_ms,
      first.start_ms - 3000,
      moment.end - 590000,
    )
    const to_ms = Math.min(
      from_ms + 600000,
      bounds?.[1] ?? (this.item.progress_ms || this.duration),
      this.item.request.range.to_ms ?? this.duration,
      (moment.next?.end_ms ?? moment.end) + 3000,
    )
    this.play = false
    await this.task(async () => {
      await study.load(
        { id, segment: moment.segment, from_ms, to_ms, grouped: true },
        moment.start,
        moment.turn?.face_id || 'auto',
      )
      if (generation !== this.version || id !== this.item?.id) return
      const selected = study.lines.find((l) => l.from_ms === moment.start && l.to_ms === moment.end)
      if (!selected) throw Error(tr('台词已更新，请重新选择。'))
      if (saved?.target?.id === id && saved.target.segment === moment.segment && saved.preview) {
        const old = saved.preview.data.records.A
        if (
          selected.ref === saved.choice.answer &&
          !saved.stale &&
          (!saved.choice.prior || study.lines.some((l) => l.ref === saved.choice.prior))
        ) {
          this.inspect(moment)
          return
        }
        if (old && 'from_ms' in old && old.from_ms === moment.start && old.to_ms === moment.end) {
          study.choice.sources = saved.choice.sources.map((r) => ({ ...r, relation: 'unclear' }))
        }
      }
      study.choice.answer = selected.ref
      study.choice.linked =
        !!line.face_id && !!line.face_ranges?.some(([a, b]) => a === moment.start && b === moment.end)
      study.choice.prior = study.lines.find((l) => l.from_ms === moment.question?.start_ms)?.ref ?? ''
      this.study = study
      this.inspect(moment)
    })
  }
  multi = $derived(this.item?.request.subject === 'multi')
  faceChoice = $state('')
  faceTracks = $derived(this.overview.face_tracks ?? [])
  includeBrief = $state(false)
  faceOptions = $derived.by(() =>
    this.includeBrief || this.item?.kind === 'image'
      ? this.faceTracks
      : visibleChoices(this.faceTracks, this.item?.face_confirmed, this.faceId, this.boxes),
  )
  pickFaceOption(input: HTMLSelectElement) {
    if (input.value === 'more' || input.value === 'less') {
      this.includeBrief = input.value === 'more'
      input.value = this.faceChoice
      return
    }
    this.chooseFace(input.value)
  }
  personRows = $derived(groupFaces(this.pointRows, this.item?.face_aliases))
  boxes = $derived(this.multi ? faceBoxes(this.personRows, this.position) : [])
  // A cut can leave the first face of an interview off-screen for minutes.
  // Track the sole visible ID unless the user has explicitly pinned a face.
  visibleTrack = $derived(this.multi && !this.faceChoice && this.boxes.length === 1 ? this.boxes[0].id : '')
  faceId = $derived(
    this.multi
      ? this.faceChoice || this.visibleTrack || this.overview.face_track || this.boxes[0]?.id || ''
      : '',
  )
  faceRows = $derived(forFace(this.personRows, this.faceId))
  current = $derived(current(this.faceRows, this.position))
  singleFrame = $state(false)
  canUseTemporal = $derived(
    this.item?.kind !== 'image' && !!this.item?.request.modules?.includes('face.expression'),
  )
  setSingleFrame(single: boolean) {
    if (this.singleFrame === single) return
    this.singleFrame = single
    if (!single && this.metric === 'surprise') this.metric = 'happy'
    this.chartSequence++
    this.chart(true)
  }
  chooseFace(id: string) {
    if (!this.multi || id === this.faceChoice) return
    this.focusId = ''
    this.faceChoice = id
    this.chartSequence++
    this.chart(true)
  }
  readings = $derived(
    displayReadings(
      this.faceRows,
      this.current,
      this.position,
      this.segment,
      this.capturing && !this.inspectOnly,
      this.singleFrame,
    ),
  )
  temporalActive = $derived(!!temporalFor(this.readings['face.expression'], this.singleFrame))
  speakers = $derived(speakerIds(this.allView.events, this.allView.transcript))
  edits = $derived(editedMembers(this.allView.turns))
  captionRows = $derived(playbackRows(this.pointRows, this.edits))
  caption = $derived(
    captionAt(
      this.captionRows,
      this.position,
      this.segment,
      this.capturing && !this.inspectOnly,
      this.item?.speaker_names,
      this.speakers.length > 1,
    ),
  )
  action = $derived.by(() => {
    const current = this.current['face.action']
    if (current || !this.isRealtime || this.inspectOnly) return current
    const now = this.position,
      track = this.current['face.box']
    if (track?.status !== 'ok') return
    return this.faceRows.findLast(
      (r) =>
        r.topic === 'face.action' &&
        r.track_id === track.track_id &&
        (r.source_track_id ?? r.track_id) === (track.source_track_id ?? track.track_id) &&
        r.segment_id === this.segment &&
        r.end_ms <= now &&
        now - r.end_ms <= 1250,
    )
  })
  metric = $state('happy')
  au = $state('AU12')
  smooth = $state(true)
  zoom = $state(1)
  followLatest = $state(false)
  private manualView = false
  start = $state(0)
  span = $derived(Math.max(1, Math.round(this.axisLength / this.zoom)))
  selection = $state<[number, number] | null>(null)
  selectionSegment = $derived(
    this.combined && this.item?.segment_id
      ? segmentForRange(this.allView.segments, this.selection, this.segment)
      : this.segment,
  )
  captureKind = $state('roi')
  regionRequest = $state<{ target: string | null } | null>(null)
  jobLimit = $state(120)
  hasMore = $state(false)
  deleteItem = $state<Session>()
  markerText = $state('')
  markerTarget = $state<{ at_ms: number; segment_id: number }>()
  markerDrop = $state.raw<{ at_ms: number; segment_id: number }>()
  captureStopped = $state(false)
  private stopTimer?: ReturnType<typeof setTimeout>
  private markerTimer?: ReturnType<typeof setTimeout>
  private showCaptureEnd() {
    if (!this.capturing || !this.item?.request.channels.includes('audio')) return
    this.captureStopped = true
    clearTimeout(this.stopTimer)
    this.stopTimer = setTimeout(() => (this.captureStopped = false), 800)
  }
  selectingRegion = $state(false)
  url = $state('')
  urlAsset = $state<Asset>()
  failedKeys = $state<string[]>([])
  play = $state(false)
  seeking = $state(false)
  playLocked = $derived(
    !!this.item &&
      this.running &&
      (this.item.status === 'queued' ||
        this.item.status === 'preparing' ||
        (this.item.request.follow_player &&
          (this.seeking ||
            (this.item.status === 'paused' &&
              this.reviewSegment === null &&
              (!this.ahead || this.pendingFrame))))),
  )
  private bufferSince = 0
  buffering = $state(false)
  playbackRequested = $derived(this.play && !this.playLocked && !this.buffering)
  playing = $derived(
    this.playbackRequested && !this.pendingFrame && !this.catchingUp && !this.selectingRegion,
  )
  togglePlayback() {
    this.replayTo = null
    if (this.buffering) {
      this.buffering = false
      this.play = true
      return
    }
    this.play = !this.play
    if (!this.play && this.item?.request.follow_player) this.visit(this.position)
  }
  seekTo = $state<{ ms: number; step?: number; accuracy?: boolean; serial: number }>({ ms: 0, serial: 0 })
  box = $state(true)
  mesh = $state(false)
  subtitles = $state(true)
  showPanel = $state(true)
  showTimeline = $state(true)
  compact = $state(false)
  frameAvailable = $state(false)
  volume = $state(0.75)
  speed = $state(1)
  private watchID = ''
  private version = 0
  private polling = false
  private lastChart = 0
  private chartSequence = 0
  private chartTimer?: ReturnType<typeof setTimeout>
  private fetchSeq = 0
  private loaded: [number, number] = [-1, -1]
  private lastClock = 0
  private subscription = 0
  private recovered = false
  private seekTimer?: ReturnType<typeof setTimeout>
  private lastPoll = 0
  private deleting = new Set<string>()
  private listVersion = 0
  private controlVersion = 0

  fail = (e: unknown) => {
    this.error = problem(e)
    this.busy = ''
  }
  async task<T>(fn: () => Promise<T>, busy = '') {
    if (busy) this.busy = busy
    this.error = null
    try {
      return await fn()
    } catch (e) {
      this.fail(e)
    } finally {
      if (busy) this.busy = ''
    }
  }
  async init() {
    await this.task(async () => {
      this.settings = await rpc<Settings>('settings')
      await this.listJobs()
      this.failedKeys = await host<string[]>('shortcuts', { keys: this.settings.shortcuts })
      this.caps = await rpc<Caps>('capabilities')
      if (this.caps.startup_notice) this.error = { code: 'CONFIG', message: this.caps.startup_notice }
      const files = await host<string[]>('startup_files')
      if (files.length && this.page === 'home' && this.dialog === 'none') await this.importPaths(files)
    })
  }
  async listJobs() {
    const version = ++this.listVersion
    const count = this.page === 'history' ? this.jobLimit : 120
    const jobs: Session[] = []
    while (jobs.length < count + 1) {
      const limit = Math.min(1000, count + 1 - jobs.length)
      const part = await rpc<Session[]>('sessions', { limit, offset: jobs.length })
      jobs.push(...part)
      if (part.length < limit) break
    }
    if (version !== this.listVersion) return
    this.hasMore = jobs.length > count
    this.jobs = jobs.slice(0, count).filter((j) => !this.deleting.has(j.id))
    this.lastPoll = performance.now()
  }
  async loadMore() {
    this.jobLimit += 120
    await this.task(() => this.listJobs())
  }
  async poll() {
    if (
      !this.active &&
      !this.running &&
      !this.item?.repairing &&
      !modelBusy(this.item) &&
      performance.now() - this.lastPoll < 3200
    )
      return
    await this.refresh()
  }
  async configure(changes: Partial<Settings>) {
    const updated = await rpc<Settings>('configure', { changes })
    this.settings = updated
    if (changes.shortcuts) this.failedKeys = await host<string[]>('shortcuts', { keys: updated.shortcuts })
    if (changes.model_dir) this.caps = await rpc<Caps>('capabilities')
  }
  async refresh() {
    if (this.polling || !this.settings) return
    this.polling = true
    try {
      const intent = this.controlVersion
      await this.listJobs()
      if (intent !== this.controlVersion) return
      const items = this.jobs
      if (this.recovered) {
        this.error = null
        this.recovered = false
      }
      const item = this.item
      if (!item || this.page !== 'work') return
      const latest = items.find((j) => j.id === item.id) ?? (await rpc<Session>('status', { id: item.id }))
      if (item.id !== this.item?.id || intent !== this.controlVersion) return
      const justEnded = !ended(item) && ended(latest)
      if (this.compact && (ended(latest) || latest.asset_id)) await this.setCompact(false)
      if (!item.ending && (justEnded || latest.asset_id)) this.showCaptureEnd()
      const changed = latest.watermark_seq !== item.watermark_seq || latest.progress_ms !== item.progress_ms
      const wasPending = this.pendingFrame
      this.item = latest
      if (
        latest.face_aliases &&
        Object.keys(latest.face_aliases).length !== Object.keys(item.face_aliases ?? {}).length
      ) {
        this.faceChoice = latest.face_aliases[this.faceChoice] ?? this.faceChoice
        this.inspectionFace = latest.face_aliases[this.inspectionFace] ?? this.inspectionFace
        this.chartSequence++
        this.chart(true)
      }
      // Keep a slow CPU from trailing playback indefinitely. The worker publishes
      // clock progress across silent gaps, so a pause here cannot strand a seek.
      const lag = this.position - latest.progress_ms
      this.catchingUp =
        this.liveFile &&
        this.reviewSegment === null &&
        !this.seeking &&
        latest.status === 'running' &&
        lag > (this.catchingUp ? 150 : 1400)
      if (wasPending && !this.pendingFrame && !justEnded) {
        // A paused seek may never get another player tick. Fetch the now-committed
        // samples even if the stream skipped them while the view was closed.
        this.chart(true)
        await this.windowRows(true)
        if (latest.id !== this.item?.id || intent !== this.controlVersion) return
      }
      if (this.buffering && (latest.status === 'running' || ended(latest))) {
        if (!this.bufferSince) this.bufferSince = performance.now()
        const lead = latest.model_run ? latest.model_run.interval * 1000 : 3000
        const usable = latest.model_run
          ? Math.max(latest.ready_ms ?? 0, latest.progress_ms - 4000)
          : latest.progress_ms
        if (ended(latest) || usable >= this.position + lead || performance.now() - this.bufferSince > 12000)
          this.buffering = false
      }
      if (
        latest.model_run &&
        (item.model_run?.done !== latest.model_run.done || item.model_run?.state !== latest.model_run.state)
      ) {
        await this.loadReports(latest.id)
        if (latest.id !== this.item?.id) return
      }
      if (item.repairing && !latest.repairing) {
        this.chart(true)
        await this.windowRows(true)
      }
      if (
        latest.segment_id !== item.segment_id &&
        this.reviewSegment === null &&
        (this.nextStart === null ||
          !this.liveFile ||
          latest.played_segments?.[latest.segment_id]?.[0] === this.nextStart)
      ) {
        this.segment = latest.segment_id
        this.nextStart = null
        this.faceChoice = ''
        this.inspectOnly = false
        this.seeking = false
        this.pointRows = []
        this.loaded = [-1, -1]
        if (!this.combined) this.allView = this.overview = emptyView()
        this.chartSequence++
        this.chart(true)
        await this.windowRows(true)
        if (latest.id !== this.item?.id) return
      }
      if (this.capturing && !this.inspectOnly) {
        this.position = Math.max(latest.progress_ms, this.liveHead)
        this.follow()
      }
      if (!item.asset_id && latest.asset_id) {
        this.position = 0
        this.inspectOnly = false
        this.manualView = false
        this.zoom = 1
        this.start = 0
        this.liveHead = 0
      }
      if (latest.asset_id && (!this.asset || this.asset.asset_id !== latest.asset_id || justEnded)) {
        const asset = await rpc<Asset>('asset', { asset_id: latest.asset_id })
        if (this.item?.id === latest.id) this.asset = asset
      }
      if (justEnded) {
        this.reviewSegment = null
        this.nextStart = null
        this.seeking = false
        this.stopWatch()
        if (latest.status === 'failed' && latest.error) this.fail(latest.error)
        if (this.isDevice || (latest.request.follow_player && !this.ahead) || latest.status !== 'completed') {
          this.play = false
          this.position = Math.min(this.duration, this.position)
        }
        await this.windowRows(true)
        this.chart(true)
      } else if (changed) this.chart()
      if (!ended(latest) && this.watchID !== latest.id) void this.watch(latest.id, latest.watermark_seq)
    } catch (e) {
      if (!this.recovered) {
        this.recovered = true
        this.fail(e)
      }
    } finally {
      this.polling = false
    }
  }
  stopWatch() {
    this.subscription++
    this.watchID = ''
    void host('unwatch').catch(() => {})
  }
  toggleMesh() {
    this.mesh = !this.mesh
    if (this.running && this.item) {
      this.watchID = ''
      void this.watch(this.item.id, this.item.watermark_seq)
    }
    void this.windowRows(true)
  }
  private async watch(id: string, after: number) {
    if (this.watchID === id) return
    this.watchID = id
    const ticket = ++this.subscription
    const topics: Topic[] = [
      'face.expression',
      'face.box',
      'face.pose',
      'face.au',
      'face.action',
      'body.action',
      'audio.expression',
      'audio.prosody',
      'audio.vad',
      'state.expression',
      'speech.text',
      'system.quality',
    ]
    if (this.mesh) topics.push('face.mesh')
    try {
      await subscribe(id, after, topics, (page) => {
        if (this.item?.id !== id || this.watchID !== id || ticket !== this.subscription) return
        if (page.error) {
          this.stopWatch()
          void this.windowRows(true)
          return
        }
        if (this.seeking) return
        if (this.capturing) {
          for (const r of page.data)
            if (r.segment_id === this.item.segment_id) this.liveHead = Math.max(this.liveHead, r.start_ms)
          if (!this.inspectOnly) this.position = Math.max(this.position, this.liveHead)
        }
        const fresh = page.data.filter((r) => r.segment_id === this.segment)
        if (this.isRealtime && !this.inspectOnly && this.reviewSegment === null) {
          const now = this.position
          this.pointRows = merge(
            this.pointRows.filter(
              (r) =>
                r.end_ms > now - (this.mesh && r.topic === 'face.mesh' ? 1200 : 5500) &&
                r.start_ms < now + 3500,
            ),
            fresh,
          ).slice(-3200)
          if (this.capturing && this.zoom > 1) this.follow()
          if (performance.now() - this.lastChart >= 220 && fresh.some((r) => r.topic === 'face.expression'))
            this.chart()
        } else if (fresh.some((r) => r.start_ms <= this.position + 1500 && r.end_ms >= this.position - 500)) {
          this.pointRows = merge(
            this.pointRows,
            fresh.filter((r) => r.start_ms < this.position + 3000 && r.end_ms >= this.position - 500),
          ).slice(-1900)
        }
      })
    } catch (e) {
      this.watchID = ''
      this.fail(e)
    }
  }
  async setCompact(on: boolean) {
    if (on === this.compact) return
    await this.task(async () => {
      if (on && this.inspectOnly) this.returnLive()
      await windowAction(on ? 'compact' : 'restore')
      this.compact = on
    })
  }
  async choose() {
    await this.task(async () => {
      const path = await open({
        multiple: false,
        directory: false,
        filters: [{ name: tr('音视频与图片'), extensions: mediaTypes }],
      })
      if (path) await this.importPaths([path])
    })
  }
  singleFileOnly() {
    this.error = { code: 'SINGLE_FILE', message: tr('一次只能导入一个文件。') }
  }
  async importPaths(paths: string[]) {
    if (!paths.length) return
    if (paths.length !== 1) return this.singleFileOnly()
    if (this.isRealtime) {
      this.error = { code: 'BUSY', message: tr('请先结束当前实时分析。') }
      return
    }
    await this.task(async () => {
      const asset = await rpc<Asset>('import', { path: paths[0] })
      await this.setup(asset)
    }, tr('读取素材'))
  }
  clear() {
    void this.savePlayback()
    this.fetchSeq++
    this.chartSequence++
    this.review = undefined
    this.study = undefined
    this.leaveInspection()
    this.behavior = undefined
    this.global = undefined
    this.automatic = undefined
    this.parts = []
    this.reportStamp = -1
    this.reportPage = 'review'
    this.watched = []
    this.showAll = false
    this.pendingView = false
    this.combined = true
    this.axisLow = 0
    this.axisHigh = 1
    this.includeBrief = false
    this.version++
    this.stopWatch()
    this.item = undefined
    this.asset = undefined
    this.form = undefined
    this.position = 0
    this.play = false
    this.replayTo = null
    this.panel = 'changes'
    this.focusId = ''
    this.responseTarget = undefined
    this.editOnOpen = undefined
    this.buffering = false
    this.bufferSince = 0
    this.seeking = false
    this.reviewSegment = null
    this.nextStart = null
    this.catchingUp = false
    this.controlVersion++
    this.segment = 0
    this.faceChoice = ''
    this.singleFrame = false
    if (this.metric === 'surprise') this.metric = 'happy'
    this.pointRows = []
    this.overview = emptyView()
    this.allView = emptyView()
    this.start = 0
    this.followLatest = false
    this.manualView = false
    this.zoom = 1
    this.markerTarget = undefined
    this.markerDrop = undefined
    this.captureStopped = false
    clearTimeout(this.stopTimer)
    clearTimeout(this.markerTimer)
    this.markerText = ''
    this.selectingRegion = false
    this.selection = null
    this.contrastTurn = undefined
    this.fromTimeline = false
    this.loaded = [-1, -1]
    this.error = null
    this.dialog = 'none'
    this.inspectOnly = false
    this.liveHead = 0
    this.lastClock = 0
    this.frameAvailable = false
    clearTimeout(this.chartTimer)
    this.chartTimer = undefined
    this.chartFlight = undefined
    clearTimeout(this.seekTimer)
    this.chartSequence++
    this.fetchSeq++
    this.seekTo = { ms: 0, serial: this.seekTo.serial + 1 }
  }
  async navigate(page: 'home' | 'history') {
    if (!(await this.leave())) return
    this.clear()
    this.page = page
    await this.refresh()
  }
  async leave() {
    await this.savePlayback()
    if (this.running && this.isRealtime) {
      const ok = await confirm(tr('离开会结束分析，已完成的部分会保留。'), {
        title: tr('离开当前分析？'),
        okLabel: tr('结束并离开'),
        cancelLabel: tr('继续分析'),
      })
      if (!ok) return false
      await this.control('finish')
    }
    return true
  }
  async setup(asset: Asset, prior?: Request) {
    if (!this.settings) return
    if (this.isRealtime && !(await this.leave())) return
    this.clear()
    this.asset = asset
    const channels = asset.channels
    const visual = channels.includes('visual'),
      audio = channels.includes('audio')
    this.form = prior
      ? JSON.parse(JSON.stringify(prior))
      : toRequest(
          this.settings,
          { kind: 'asset', asset_id: asset.asset_id, audio_track: 0 },
          visual,
          audio,
          asset.kind === 'image' ? 'batch' : 'live',
          asset.kind === 'image',
        )
    if (this.form) {
      this.form.source = {
        kind: 'asset',
        asset_id: asset.asset_id,
        audio_track: prior?.source.audio_track || 0,
      }
      this.form.gpu_batch ??= this.settings.gpu_batch
      this.form.subject ??= 'single'
      this.form.body_model ??= this.form.modules.includes('body.action')
        ? 'classic'
        : (this.settings.body_model ?? 'temporal')
      if (!this.bodyAvailable || asset.kind !== 'video')
        this.form.modules = this.form.modules.filter((m) => !m.startsWith('body.'))
      else if (this.form.modules.includes('body.action') && !this.form.modules.includes('body.motion'))
        this.form.modules.push('body.motion')
      this.form.devices ??= { ...this.settings.devices }
      this.form.speech_backend ??= this.settings.speech_backend
      this.form.retention.allow_spool = asset.cache
      // Reopening the settings of a historic CLI/background job must never
      // create a second background job from the desktop.
      this.form.mode = asset.kind === 'image' ? 'batch' : 'live'
      this.form.follow_player = asset.kind !== 'image'
      if (prior && this.form.retention.signals) {
        // Reuse an existing library copy, but never opt a previous analysis
        // into a new copy or subtitle storage just because defaults changed.
        this.form.retention.media = !!asset.archived || (this.form.retention.media ?? true)
        this.form.retention.transcript =
          audio &&
          this.form.modules.includes('speech.text') &&
          (this.form.retention.transcript ?? this.settings.save_transcript)
      }
    }
    this.page = 'work'
    this.showPanel = true
  }
  async startFile() {
    if (!this.form || !this.asset || !this.settings) return
    const form = $state.snapshot(this.form) as Request
    const req = forAsset(form, this.asset)
    await this.task(async () => {
      if (!req) throw new Error(tr('未找到与所选通道匹配的文件。'))
      const job = await rpc<Session>('create', { request: req })
      let modelFailure: Fault | undefined
      if (this.automatic) {
        try {
          job.model_run = await rpc('cloud', {
            action: 'intervals',
            id: job.id,
            consent: true,
            ...this.automatic,
          })
        } catch (e) {
          modelFailure = problem(e)
        }
      }
      await this.openJob(job)
      await this.refresh()
      if (modelFailure)
        this.error = { ...modelFailure, message: tr('本地解析已开始，分段请求未启动。') + modelFailure.message }
    }, tr('正在提交'))
  }
  async openJob(item: Session) {
    if (item.id !== this.item?.id && !(await this.leave())) return
    this.clear()
    const generation = this.version
    await this.task(async () => {
      // A history row can predate both the last playback write and a background commit.
      if (item.request.follow_player && (item.request.mode === 'batch' || item.playback)) {
        await this.viewWrite
        if (this.version !== generation) return
        item = await rpc<Session>('status', { id: item.id })
      }
      if (this.version !== generation) return
      const asset = item.asset_id ? await rpc<Asset>('asset', { asset_id: item.asset_id }) : undefined
      if (this.version !== generation) return
      this.page = 'work'
      this.item = item
      this.asset = asset
      if (item.kind === 'image') this.panel = 'current'
      this.segment = item.segment_id
      this.showPanel = window.innerWidth >= 880 || item.kind === 'image'
      this.position = this.capturing ? item.progress_ms : (item.playback?.at_ms ?? item.request.range.from_ms)
      if (this.liveFile && item.played_segments) {
        this.segment = this.recordedAt(this.position) ?? item.segment_id
      }
      this.watched = item.playback?.ranges ?? []
      this.showAll = item.playback?.all ?? ended(item)
      if (this.ahead && !this.watched.length && !this.showAll) this.visit(this.position)
      if (item.model_run) this.reportPage = 'intervals'
      if (this.capturing) this.liveHead = item.progress_ms
      this.seekTo = { ms: this.position, serial: this.seekTo.serial + 1 }
      if (this.running) void this.watch(item.id, item.watermark_seq)
      const autoplay =
        item.request.follow_player && this.running && item.status !== 'paused' && !item.interrupted
      this.buffering = autoplay && this.ahead && !item.playback
      this.play = autoplay
      await Promise.all([this.windowRows(true), this.loadChart(true), this.loadReports(item.id)])
    })
  }
  async loadReports(id: string) {
    const generation = this.version
    const after = this.reportStamp
    const rows = await rpc<SavedReport[]>('cloud', { action: 'results', id, after })
    if (generation !== this.version || id !== this.item?.id || after !== this.reportStamp) return
    const more: Part[] = []
    let savedStudy: SavedStudy | undefined
    for (const row of rows) {
      this.reportStamp = Math.max(this.reportStamp, row.stamp)
      if (row.kind === 'interval') more.push(row.body)
      if (row.kind === 'global') this.global = row.body
      if (row.kind === 'review') this.review = row.body
      if (row.kind === 'behavior') this.behavior = row.body
      if (row.kind === 'study') savedStudy = row.body
    }
    if (id !== this.item?.id) return
    if (more.length) this.parts = [...this.parts, ...more].sort((a, b) => a.from_ms - b.from_ms)
    if (savedStudy) await this.restoreStudy(savedStudy)
  }
  async restoreStudy(saved: SavedStudy) {
    const generation = this.version
    const study = new Study()
    try {
      await study.restore(saved)
      if (generation === this.version && this.item?.id === saved.target.id && !this.study) this.study = study
    } catch {
      /* A saved reference can be unavailable after an older private session expires. */
    }
  }
  async repair(segment = this.segment) {
    const item = this.item
    if (!item || item.repairing) return
    await this.task(async () => {
      const updated = await rpc<Session>('repair_captions', { id: item.id, segment })
      if (this.item?.id === item.id) this.item = updated
    })
  }
  savePlayback() {
    if (!this.item?.request.follow_player || !this.pendingView) return this.viewWrite
    this.pendingView = false
    this.lastSave = performance.now()
    const record = {
      id: this.item.id,
      at_ms: Math.round(this.position),
      ranges: this.watched,
      all: this.showAll,
    }
    this.viewWrite = this.viewWrite
      .then(async () => {
        await rpc('playback', record)
      })
      .catch((e) => {
        if (this.item?.id === record.id) {
          this.pendingView = true
          this.fail(e)
        }
      })
    return this.viewWrite
  }
  visit(at: number, from = at, force = true) {
    if (!this.item?.request.follow_player) return
    const r = this.item.request.range
    const end = r.to_ms ?? this.duration
    this.watched = include(this.watched, Math.max(r.from_ms, from), Math.min(end, at + 1))
    this.pendingView = true
    if (force || performance.now() - this.lastSave >= 1400) void this.savePlayback()
    if (!this.ahead) return
    if (
      (this.followPlayback && (force || performance.now() - this.lastChart > 280)) ||
      (force && (this.pendingFrame || this.axisHigh > this.item.progress_ms + 1))
    )
      this.chart(true)
  }
  returnToAnalysis() {
    if (!this.item || !this.pendingFrame) return
    this.play = false
    this.seek(Math.max(this.item.request.range.from_ms, this.item.progress_ms - 150))
  }
  toggleScope() {
    this.showAll = !this.showAll
    this.manualView = false
    this.zoom = 1
    this.visit(this.position)
    this.chart(true)
  }
  async control(action: string, extra: Dict = {}, item = this.item) {
    if (!item || ended(item)) return
    if (action !== 'clock') this.controlVersion++
    await this.task(async () => {
      const updated = await rpc<Session>('control', {
        id: item.id,
        ...(action === 'region' ? { segment: item.segment_id } : {}),
        command: { action, ...extra },
      })
      if (this.item?.id === item.id) {
        if (action === 'clock') return
        this.controlVersion++
        if (this.compact && ended(updated)) await this.setCompact(false)
        if (action === 'finish' || action === 'cancel') this.showCaptureEnd()
        if (!ended(updated) && updated.segment_id === this.item.segment_id) this.item = updated
        if (['pause', 'cancel', 'finish', 'resume'].includes(action)) this.replayTo = null
        if (['pause', 'cancel', 'finish'].includes(action)) this.play = false
        if (action === 'resume' && item.request.follow_player) this.play = true
      }
      void this.refresh()
    })
  }
  async remove() {
    const item = this.deleteItem
    if (!item || this.deleting.has(item.id)) return
    const id = item.id
    this.deleting.add(id)
    this.deleteItem = undefined
    this.dialog = 'none'
    this.jobs = this.jobs.filter((j) => j.id !== id)
    try {
      await rpc('delete', { id })
      if (this.item?.id === id) {
        this.clear()
        if (this.page === 'work') this.page = 'history'
      }
    } catch (e) {
      this.jobs = [...this.jobs, item].sort((a, b) => b.created_ms - a.created_ms)
      this.error = problem(e)
    } finally {
      // Discard polls started before the commit, including overlapping deletes.
      this.listVersion++
      this.deleting.delete(id)
      this.lastPoll = -Infinity
    }
  }
  async windowRows(force = false) {
    const item = this.item
    if (!item) return
    const t = this.position
    const played = item.played_segments?.[this.segment]
    const skipped = ended(item) && !!item.played_segments && (!played || t < played[0] || t > played[1])
    if (this.pendingFrame || skipped || this.seeking) {
      // An empty query ahead of the worker must never count as a cached window.
      this.fetchSeq++
      this.loaded = [-1, -1]
      if (this.pointRows.length) this.pointRows = []
      return
    }
    if (
      !force &&
      ((this.isRealtime &&
        !this.inspectOnly &&
        this.reviewSegment === null &&
        this.segment === item.segment_id) ||
        (t >= this.loaded[0] && t < this.loaded[1]))
    )
      return
    const seq = ++this.fetchSeq
    this.loaded = [Math.max(0, t - 500), t + (this.mesh ? 950 : 2500)]
    const topics: Topic[] = [
      'face.expression',
      'face.box',
      'face.pose',
      'face.action',
      'body.action',
      'audio.expression',
      'audio.prosody',
      'audio.vad',
      'state.expression',
      'speech.text',
      'system.quality',
      'face.au',
    ]
    if (this.mesh) topics.push('face.mesh')
    const q = {
      from_ms: Math.max(0, Math.round(t - 1150)),
      to_ms: Math.round(t + (this.mesh ? 1450 : 3250)),
      topics,
      segment_id: this.segment,
      limit: this.mesh ? 220 : 900,
    }
    try {
      let cursor: string | null = null
      const rows: Signal[] = []
      let watermark = 0
      do {
        const page: Page = await rpc<Page>('events', { id: item.id, query: { ...q, cursor } })
        if (seq !== this.fetchSeq) return
        cursor = page.meta.next_cursor
        watermark = page.meta.watermark_seq
        rows.push(...page.data)
      } while (cursor)
      this.pointRows = merge(
        rows,
        this.pointRows.filter((r) => r.segment_id === q.segment_id && r.seq > watermark),
      )
    } catch (e) {
      if (seq === this.fetchSeq) {
        this.loaded = [-1, -1]
        this.fail(e)
      }
    }
  }
  private chartFlight?: object
  private chartQueued = false
  private mapRefresh = 0
  chart(force = false) {
    if (!this.item) return
    // A fast playhead can cross the last loaded pixel every frame. Keep
    // the first deadline and consume the newest state when it fires.
    if (!force && this.chartTimer !== undefined) return
    if (!force && this.chartFlight) {
      this.chartQueued = true
      return
    }
    this.lastChart = performance.now()
    clearTimeout(this.chartTimer)
    this.chartTimer = setTimeout(
      () => {
        this.chartTimer = undefined
        this.chartQueued = false
        const flight = (this.chartFlight = {})
        void this.loadChart(force).finally(() => {
          if (this.chartFlight !== flight) return
          this.chartFlight = undefined
          if (this.chartQueued) this.chart()
        })
      },
      force ? 0 : 95,
    )
  }
  async loadChart(force: boolean) {
    const item = this.item
    if (!item) return
    const seq = ++this.chartSequence
    const range = item.request.range
    const low = range.from_ms
    const head = Math.min(range.to_ms ?? this.duration, Math.max(low + 1, item.progress_ms, this.liveHead))
    const watched = this.followPlayback ? this.watched : null
    let [lo, hi] = watched ? bounds(watched, low, head) : [low, head]
    const segment = item.segment_id > 0 && this.combined ? null : this.segment
    const stored =
      item.segment_id > 0 ? segmentCoverage(item.played_segments ?? this.allView.segments, segment) : []
    if (stored.length) {
      lo = stored[0][0]
      hi = stored.at(-1)![1]
    }
    const dataHigh = hi
    const pinned = this.followLatest && this.zoom > 1
    // The video clock can lead the newest committed sample. The added portion
    // of the axis stays empty until the readings arrive.
    if (pinned && this.isRealtime && (segment === null || segment === item.segment_id))
      hi = Math.max(hi, this.position)
    // Include an explicitly requested, still-pending position on both scales.
    // The gap stays empty. Previously the cursor disappeared beyond the right edge.
    if (this.pendingFrame) hi = Math.max(hi, this.position + 1)
    hi = Math.max(lo + 1, hi)
    // The live recording grows, but a zoomed window keeps its duration.
    const span = this.zoom > 1 ? Math.min(hi - lo, this.span) : hi - lo
    const atEdge =
      !this.manualView &&
      this.isRealtime &&
      this.zoom > 1 &&
      this.position >= this.start + span - 1 &&
      this.start + span >= this.axisHigh - 1
    const target = pinned ? this.position - span : atEdge ? hi - span : this.start
    const begin = Math.max(lo, Math.min(hi - span, Math.round(target)))
    const view = {
      begin,
      end: Math.max(1, begin + span),
      segment,
      track: this.multi ? this.faceId || null : null,
      metric: this.metric,
      au: this.au,
      smoothing: this.curves && this.smooth,
      single_frame: this.singleFrame,
      pixels: 1250,
    }
    try {
      const result = withArmMovements(await rpc<Overview>('overview', { id: item.id, view }), item.id)
      if (seq !== this.chartSequence) return
      this.axisLow = lo
      this.axisHigh = hi
      this.zoom = (hi - lo) / span
      this.start = begin
      if (item.played_segments) result.segments = item.played_segments
      const spans =
        item.played_segments || item.segment_id > 0 ? segmentCoverage(result.segments, segment) : []
      const clip = watched ?? (item.played_segments || spans.length > 1 ? spans : null)
      this.overview = clip ? restrict(result, clip) : result
      if (
        this.multi &&
        result.face_track &&
        this.faceChoice &&
        this.faceChoice !== result.face_track &&
        !this.running
      )
        this.faceChoice = result.face_track
      if (this.zoom === 1) this.allView = this.overview
      else if (
        force ||
        !this.allView.watermark_seq ||
        (!ended(item) &&
          item.watermark_seq > this.allView.watermark_seq &&
          performance.now() - this.mapRefresh >= 950)
      ) {
        const whole = withArmMovements(
          await rpc<Overview>('overview', {
            id: item.id,
            view: { ...view, begin: lo, end: hi, pixels: 900 },
          }),
          item.id,
        )
        if (item.played_segments) whole.segments = item.played_segments
        if (seq === this.chartSequence) {
          this.allView = clip ? restrict(whole, clip) : whole
          this.mapRefresh = performance.now()
        }
      }
      if (item.segment_id > 0 && seq === this.chartSequence) {
        if (!this.pendingFrame && spans.length && (spans[0][0] !== lo || spans.at(-1)![1] !== dataHigh)) {
          this.allView = { ...this.allView, segments: result.segments }
          if (!stored.length && !this.isRealtime && this.position < spans[0][0]) this.seek(spans[0][0])
          this.chart(true)
        }
        const previous = this.segment
        this.follow()
        if (this.segment !== previous) void this.windowRows(true)
      }
    } catch (e) {
      if (seq === this.chartSequence) this.fail(e)
    }
  }
  returnLive() {
    this.manualView = false
    this.inspectOnly = false
    this.position = Math.max(this.liveHead, this.item?.progress_ms ?? 0)
    this.segment = this.item?.segment_id ?? this.segment
    this.follow()
    void this.windowRows(true)
  }
  follow(selectedSegment?: number) {
    if (this.combined && this.item?.segment_id && !this.isRealtime) {
      const focused =
        selectedSegment ?? (this.play ? this.replayClip?.segment : undefined) ?? this.focus?.segment
      const matches = Object.entries(this.allView.segments ?? {}).filter(
        ([id, r]) =>
          r[0] <= this.position &&
          (this.position < r[1] || (this.position === r[1] && Number(id) === selectedSegment)),
      )
      const hit = matches.find(([id]) => Number(id) === focused) ?? matches.at(-1)
      if (hit && this.segment !== Number(hit[0])) {
        this.segment = Number(hit[0])
        this.loaded = [-1, -1]
        this.pointRows = []
      }
    }
    if (this.followLatest && this.zoom > 1) {
      // Playback ticks must not invalidate the in-flight result. The queued
      // request reads the newest clock when it actually starts.
      if (
        this.clampStart(this.position - this.span) !== this.start ||
        (this.position > this.axisHigh &&
          this.isRealtime &&
          (this.combined || this.segment === this.item?.segment_id))
      )
        this.chart()
      return
    }
    if (
      !this.manualView &&
      this.zoom > 1 &&
      (this.position < this.start || this.position > this.start + this.span)
    ) {
      const next = this.clampStart(this.position - this.span * 0.25)
      if (next === this.start) return
      this.start = next
      this.chartSequence++
      this.chart()
    }
  }
  clampStart(value: number) {
    return Math.max(this.axisLow, Math.min(this.axisHigh - this.span, value))
  }
  toggleFollowLatest() {
    this.followLatest = !this.followLatest
    this.manualView = !this.followLatest && this.zoom > 1
    if (this.zoom <= 1) return
    if (this.followLatest) this.start = this.clampStart(this.position - this.span)
    this.chartSequence++
    this.chart(true)
  }
  panTo(start: number) {
    const target = this.clampStart(Math.round(start))
    if (target === this.start) return
    this.followLatest = false
    this.manualView = this.zoom > 1
    this.start = target
    this.chartSequence++
    this.chart()
  }
  panWindow(direction: -1 | 1) {
    this.panTo(this.start + direction * Math.round(this.span / 10))
  }
  setZoom(next: number, anchor?: number, full = false) {
    const visible = this.position >= this.start && this.position <= this.start + this.span
    const at = anchor ?? (visible ? this.position : this.start + this.span / 2)
    const relative = full ? 0.5 : (at - this.start) / this.span
    this.zoom = Math.max(1, Math.min(next, this.axisLength / 400))
    this.start = this.clampStart(this.followLatest ? this.position - this.span : at - this.span * relative)
    this.manualView =
      !this.followLatest &&
      this.zoom > 1 &&
      (this.manualView || this.position < this.start || this.position > this.start + this.span)
    this.chartSequence++
    this.chart()
  }
  private recordedAt(at: number, preferred?: number) {
    const spans = this.item?.played_segments
    if (!spans) return null
    const inside = (id: number) => {
      const r = spans[id]
      return r && r[0] <= at && at <= r[1]
    }
    if (preferred !== undefined && inside(preferred)) return preferred
    if (inside(this.segment)) return this.segment
    return Object.keys(spans).map(Number).findLast(inside) ?? null
  }
  seekPlayback(at: number, selectedSegment?: number) {
    if (!this.liveFile || !this.running) return
    clearTimeout(this.seekTimer)
    this.catchingUp = false
    this.nextStart = null
    // A recorded point is a local replay. Keep its identity and let the worker
    // wait at the previous clock until playback reaches an unanalysed position.
    this.reviewSegment = this.recordedAt(at, selectedSegment)
    this.seeking = this.reviewSegment === null
    if (this.reviewSegment !== null) {
      this.segment = this.reviewSegment
      this.loaded = [-1, -1]
      this.pointRows = []
      return
    }
    this.nextStart = at
    this.pointRows = []
    this.loaded = [-1, -1]
    this.seekTimer = setTimeout(() => void this.syncSeek(at), 35)
  }
  tick(ms: number, force = false) {
    if (this.replayClip && ms >= this.replayClip.to) {
      const { to: end, segment } = this.replayClip
      this.play = false
      if (this.ahead) this.visit(end, this.position)
      this.seek(end, 0, false, segment)
      return
    }
    const before = this.position
    this.position = Math.min(this.duration, Math.max(0, Math.round(ms)))
    if (this.item?.request.follow_player) {
      this.visit(this.position, before, force || this.pendingFrame)
      if (this.pendingFrame && this.item?.status === 'paused') this.play = false
    }
    if (this.liveFile && this.running && this.reviewSegment !== null && this.item) {
      const span = this.item.played_segments?.[this.reviewSegment]
      if (!span || this.position > span[1]) {
        if (this.reviewSegment === this.item.segment_id) {
          this.reviewSegment = null
          this.lastClock = 0
        } else if (this.item.status === 'paused') {
          this.play = false
          this.seek(span?.[1] ?? before, 0, false, this.reviewSegment)
          return
        } else {
          this.seekPlayback(this.position)
        }
      }
    }
    this.follow()
    if (
      this.running &&
      !this.ahead &&
      !this.seeking &&
      this.reviewSegment === null &&
      this.item?.request.follow_player &&
      (force || performance.now() - this.lastClock >= 32)
    ) {
      this.lastClock = performance.now()
      const r = this.item.request.range
      const at = Math.min(r.to_ms ?? this.duration, Math.max(r.from_ms, this.position))
      void rpc('control', {
        id: this.item.id,
        segment: this.item.segment_id,
        command: { action: 'clock', at_ms: at },
      }).catch(() => {})
    }
    void this.windowRows()
  }
  seek(ms: number, step = 0, accuracy = false, selectedSegment?: number) {
    this.manualView = false
    this.replayTo = null
    this.buffering = false
    const range = this.item?.request.range
    const lo =
      (this.running || this.followPlayback) && this.item?.request.follow_player ? (range?.from_ms ?? 0) : 0
    const hi =
      (this.running || this.followPlayback) && this.item?.request.follow_player
        ? (range?.to_ms ?? this.duration)
        : this.duration
    this.position = Math.min(hi, Math.max(lo, Math.round(ms)))
    if (this.followLatest && this.zoom > 1) {
      this.start = this.clampStart(this.position - this.span)
      this.chartSequence++
      this.chart()
    }
    if (this.capturing) this.inspectOnly = true
    if (step || accuracy) this.play = false
    this.seekTo = { ms: this.position, step, accuracy, serial: this.seekTo.serial + 1 }
    if (!step && this.item?.request.follow_player) {
      this.visit(this.position)
      this.seekPlayback(this.position, selectedSegment)
    }
    this.follow(selectedSegment)
    if (!this.seeking) void this.windowRows(true)
  }
  private async syncSeek(at: number) {
    if (!this.liveFile || !this.running || this.nextStart !== at) return
    this.seeking = true
    this.lastClock = 0
    await this.control('seek', { at_ms: at })
    if (this.error || !this.running) this.seeking = false
  }
  async renameSpeaker(speaker_id: string, name: string) {
    const id = this.item?.id
    if (!id) return false
    return this.task(async () => {
      const names = await rpc<Dict<string>>('rename_speaker', { id, speaker: { speaker_id, name } })
      if (this.item?.id !== id) return false
      this.controlVersion++
      this.item.speaker_names = names
      return true
    })
  }
  async applyVideoRegion(region: VideoRegion | null) {
    const item = this.item,
      asset = this.asset
    if (!asset?.path || asset.kind !== 'video') return
    if (!item && this.form) {
      this.form.visual_region = region
      this.form.selected_point = null
      this.selectingRegion = false
      return
    }
    if (!item) return
    if (ended(item)) {
      await this.setup(asset, { ...item.request, selected_point: null, visual_region: region })
      return
    }
    if (!this.liveFile || this.seeking) return
    const at = Math.round(this.position)
    clearTimeout(this.seekTimer)
    const previous = this.reviewSegment
    this.reviewSegment = null
    this.nextStart = null
    this.seeking = true
    this.lastClock = 0
    await this.control('region', { visual_region: region, at_ms: at }, item)
    if (this.item?.id !== item.id) return
    if (this.error || !this.running) {
      this.seeking = false
      this.reviewSegment = previous
      return
    }
    this.replayTo = null
    this.focusId = ''
    this.faceChoice = ''
    this.selection = null
    this.pointRows = []
    this.loaded = [-1, -1]
    this.selectingRegion = false
  }
  markerAt(ms: number) {
    const at = Math.round(Math.max(0, Math.min(ms, this.duration)))
    const segments = this.item?.played_segments ?? this.allView.segments
    const segment = this.combined ? segmentForRange(segments, [at, at + 1], this.segment) : this.segment
    return { at_ms: at, segment_id: segment }
  }
  openMarker(target = this.markerAt(this.position)) {
    this.markerTarget = target
    this.markerText = ''
    this.dialog = 'marker'
  }
  async mark(target = this.markerTarget ?? this.markerAt(this.position)) {
    if (!this.item) return
    const id = this.item.id
    await this.task(async () => {
      await rpc('marker', {
        id,
        marker: {
          ...target,
          label: this.markerText.trim() || tr('标记 ') + formatTime(target.at_ms, false),
        },
      })
      if (this.item?.id !== id) return
      this.markerDrop = { ...target }
      clearTimeout(this.markerTimer)
      this.markerTimer = setTimeout(() => (this.markerDrop = undefined), 510)
      this.markerTarget = undefined
      this.dialog = 'none'
      this.markerText = ''
      this.chart(true)
    })
  }
  async exportFile(format: string, topics: Topic[], interval: [number, number] | null) {
    if (!this.item || this.exportTicket) return
    const id = this.item.id
    const dest = await save({
      defaultPath: 'ParaCue-' + this.item.id.slice(2, 10) + '.' + format,
      filters: [{ name: format.toUpperCase(), extensions: [format] }],
    })
    if (!dest || this.item?.id !== id || this.exportTicket) return
    const query = {
      topics,
      segment_id: this.segment,
      ...(interval ? { from_ms: Math.round(interval[0]), to_ms: Math.round(interval[1]) } : {}),
    }
    await this.task(async () => {
      const ticket = (this.exportTicket = crypto.randomUUID())
      this.exportRows = 0
      const progress = async () => {
        const rows = await rpc<number>('export_progress', { ticket }).catch(() => 0)
        if (this.exportTicket !== ticket) return
        this.exportRows = Math.max(this.exportRows, rows)
        timer = setTimeout(progress, 450)
      }
      let timer = setTimeout(progress, 320)
      try {
        await rpc('export', { id, format, target: dest, query, ticket })
        if (this.item?.id === id && this.dialog === 'export') this.dialog = 'none'
      } finally {
        this.exportTicket = ''
        clearTimeout(timer)
        this.exportRows = 0
      }
    }, tr('导出中'))
  }
  async shortcut(name: string, target: string | null = null) {
    if (this.dialog === 'help') return
    const active = this.active
    if (name === 'region') {
      const key = this.settings?.shortcuts.region?.trim()
      if (!key || this.failedKeys.includes(key) || active || this.busy || this.regionRequest) return
      if (this.dialog === 'none') {
        this.captureKind = 'roi'
        this.regionRequest = { target }
        this.dialog = 'capture'
      } else if (this.dialog === 'capture' && this.captureKind === 'roi') {
        this.regionRequest = { target }
      }
      return
    }
    if (!active) return
    if (name === 'marker') {
      if (this.item?.id === active.id) {
        this.markerText = ''
        await this.mark(this.markerAt(this.position))
      } else
        await rpc('marker', {
          id: active.id,
          marker: { at_ms: active.progress_ms, segment_id: active.segment_id, label: tr('标记') },
        })
    } else await this.control(name === 'pause' && active.status === 'paused' ? 'resume' : name, {}, active)
  }
}
export const studio = new Studio()
