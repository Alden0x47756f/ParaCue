import { tr, locale } from './i18n.svelte'
import { invoke, convertFileSrc, Channel } from '@tauri-apps/api/core'
import type { SignalEvent, Topic } from './event.generated'

export type { Topic }
export type Dict<T = unknown> = Record<string, T>
export interface Signal extends SignalEvent {
  source_track_id?: string
  data: {
    speaker_id?: string
    top?: string | null
    scores?: Dict<number>
    temporal?: {
      model: 'conv16-v1'
      from_ms: number
      to_ms: number
      top: string
      scores: Dict<number>
    } | null
    dynamics?: {
      model: 'deep32-anchored-v1'
      from_ms: number
      to_ms: number
      scores: Dict<number>
      smile: number
      direction: [number, number, number]
      adjusted_smile: number
    } | null
    valence?: number | null
    arousal?: number | null
    xywh?: number[]
    candidates?: number[][]
    points?: number[][]
    weights?: Dict<number>
    values?: Dict<number>
    yaw_deg?: number
    arm_speed?: number
    joints?: number
    pitch_deg?: number
    roll_deg?: number
    label?: string
    score?: number | null
    kind?: string
    text?: string
    tokens?: string[]
    timestamps_ms?: number[]
    language?: string
    peak_ms?: number
    strength?: number
    evidence?: string[]
    speech?: boolean
    p_speech?: number
    f0_hz?: number | null
    rms_dbfs?: number | null
    pause_ms?: number
    events?: string[]
    attribution?: string
    conflict?: boolean
    basis?: string[]
    raw_label?: string
    [k: string]: unknown
  }
}
export type State =
  'queued' | 'preparing' | 'capturing' | 'running' | 'paused' | 'completed' | 'failed' | 'cancelled'
export type Kind = 'video' | 'audio' | 'image' | 'camera' | 'mic' | 'roi' | 'process' | 'loopback'
export interface Fault {
  code: string
  message: string
  details?: unknown[]
  retryable?: boolean
}
export interface Asset {
  asset_id: string
  name: string
  status: string
  origin: string
  kind: Kind
  path?: string
  preview?: string
  preview_status?: string
  preview_error?: Fault
  preview_track?: number
  preview_channels?: string[]
  duration_ms: number
  size_bytes: number
  channels: ('visual' | 'audio')[]
  cache: boolean
  web_source?: boolean
  archived?: boolean
  audio_tracks: {
    index: number
    offset_ms: number
    language: string
    codec: string
    sample_rate: number
    channels: number
  }[]
  video: null | { width: number; height: number; fps: number; codec: string; offset_ms: number }
  progress?: number
  error?: Fault
  candidates?: { index: number; title: string }[]
}
export type Mode = 'batch' | 'live'
export type Vision = 'hybrid' | 'mediapipe' | 'pyfeat'
export type Speed = 'standard' | 'light' | 'native'
export type Backend = 'auto' | 'mixed' | 'cpu'
export type SpeechBackend = 'auto' | 'cpu' | 'cuda'
export type Subject = 'single' | 'multi'
export type BodyModel = 'classic' | 'temporal' | 'temporal_filtered'
export const deviceLabels = { auto: '全部 GPU', mixed: '混合', cpu: '全部 CPU' }
export const defaultDevices = {
  decoder: 'cuda',
  yunet: 'cuda',
  pyfeat: 'cuda',
  mediapipe: 'cpu',
  sface: 'cpu',
  silero: 'cpu',
  pyannote: 'cpu',
  campplus: 'cpu',
} as const
export type DeviceMap = Record<keyof typeof defaultDevices, 'cuda' | 'cpu'>
export function gpuBatchEnabled(q: Settings | Request) {
  return (
    q.vision !== 'mediapipe' &&
    (q.backend === 'auto' || (q.backend === 'mixed' && q.devices.pyfeat === 'cuda'))
  )
}
export interface Settings {
  version: number
  backend: Backend
  devices: DeviceMap
  subject: Subject
  enable_body: boolean
  body_model: BodyModel
  model_dir: string
  vision: Vision
  gpu_batch: number
  speech_backend: SpeechBackend
  speed: Speed
  history: boolean
  save_transcript: boolean
  enable_transcript: boolean
  cache_limit_mb: number
  cache_ttl_hours: number
  network: 'local_only' | 'fetch_only'
  benchmark_seen: boolean
  shortcuts: Dict<string>
  api: { enabled: boolean; port: number }
  cli: { permissions: string[]; topics: Topic[]; import_root?: string | null }
}
export interface Target {
  kind: string
  device_id?: string
  asset_id?: string
  audio_track?: number
  rect_px?: Rect
  display_id?: string
  audio?: Target
}
export type Rect = { x: number; y: number; w: number; h: number }
export type Device = {
  kind: string
  name: string
  device_id: string
  w?: number
  h?: number
  x?: number
  y?: number
  scale?: number
}
export interface Request {
  source: Target
  channels: ('visual' | 'audio')[]
  modules: Topic[]
  mode: Mode
  backend: Backend
  devices: DeviceMap
  subject: Subject
  body_model: BodyModel
  vision: Vision
  gpu_batch: number
  speech_backend: SpeechBackend
  sampling: { vision_hz: number | 'native'; expression_hz: number | 'native'; optical_flow: boolean }
  retention: { signals: boolean; transcript: boolean; mesh: boolean; media: boolean; allow_spool: boolean }
  attribution: 'confirmed_single' | 'unknown'
  range: { from_ms: number; to_ms: number | null }
  follow_player: boolean
  selected_point: number[] | null
  visual_region?: VideoRegion | null
}
export type VideoRegion = [number, number, number, number]
export interface Session {
  id: string
  speaker_names?: Dict<string>
  asset_id?: string
  status: State
  kind: Kind
  name: string
  created_ms: number
  ended_ms?: number
  progress_ms: number
  duration_ms: number
  segment_id: number
  watermark_seq: number
  request: Request
  modules: Topic[]
  error?: Fault
  dropped: number
  vision_hz?: number
  coverage?: number
  backend: Dict<{
    backend: string
    reason?: string
    version: string
    cpu_threads?: number
    gpu?: string
    cuda?: string
    batch_requested?: number
    batch_limit?: number
    batch_peak?: number
    batch_runs?: number
    segments?: number
    batch_reductions?: number
    batch_reason?: string
  }>
  speed?: number
  elapsed_ms?: number
  cold_ms?: number
  p95_step_ms?: number
  p95_asr_ms?: number
  paused_reason?: string
  recording_stopped?: string
  record_bytes?: number
  checkpoint_ms?: number
  vision_counts?: Dict<number>
  face_aliases?: Record<string, string>
  face_confirmed?: string[]
  face_samples?: number
  costs_ms?: Dict<number>
  failures?: [string, string][]
  interrupted?: boolean
  ending?: boolean
  playback?: { at_ms: number; ranges: [number, number][]; all: boolean }
  played_segments?: Record<string, [number, number]>
  ready_ms?: number
  repairing?: boolean
  repair_progress?: number
  repair_error?: string
  model_run?: ModelRun
}
export interface ModelRun {
  state: 'waiting' | 'running' | 'checking' | 'completed' | 'failed' | 'interrupted' | 'stopped'
  model: string
  interval: 5 | 10
  total: number
  done: number
  failed: number
  skipped: number
  compact?: boolean
  error?: string
}
export const modelBusy = (item?: Session) =>
  !!item?.model_run && ['waiting', 'running', 'checking'].includes(item.model_run.state)
export type Series = [number, number | null][]
export type MetricKey = 'pitch' | 'energy' | 'rate' | 'response'
export type Measure = {
  value: number
  valid_ms: number
  coverage: number
  personal: boolean
  n: number
  status: 'ok' | 'warming_up' | 'unavailable' | 'insufficient_coverage' | 'flat_reference'
  center?: number
  delta?: number
  changed?: boolean
  sample_ids?: string[]
}
export interface Turn {
  id: string
  segment_id: number
  start_ms: number
  end_ms: number
  stamp: string
  text: string
  speaker_id: string | null
  members: { id: string; rev: number; start_ms: number; end_ms: number }[]
  metrics: Partial<Record<MetricKey, Measure>>
  contour?: { key: 'pitch' | 'energy'; from: number; to: number; start_ms: number; at_ms: number }
  speech_ms?: [number, number]
  question_id: string | null
  pair_status: 'candidate' | 'confirmed' | null
  latency_ms: number | null
  overlap_ms: number | null
  original?: string
  original_speaker?: string | null
  edited?: boolean
  manual_pair?: boolean
  stale?: boolean
  face_id?: string
  face_ranges?: [number, number][]
  face_changed?: boolean
  face_range?: [number, number] | null
}
export interface Transition {
  event_id: string
  segment_id: number
  track_id: string
  source_track_id?: string
  start_ms: number
  end_ms: number
  previous: string
  name: string
}
export interface Overview {
  arm_movements?: Pick<
    Signal,
    'segment_id' | 'track_id' | 'source_track_id' | 'seq' | 'event_id' | 'start_ms' | 'end_ms'
  >[]
  marker_times?: number[]
  transitions?: Transition[]
  turns?: Turn[]
  edit_rev?: number
  segments?: Dict<[number, number]>
  face_tracks?: { id: string; start_ms: number; last_ms: number; frames: number }[]
  face_track?: string | null
  emotions?: import('./expressionChart').ExpressionBin[]
  trend?: import('./expressionChart').ExpressionBin[] | null
  series: Dict<Series>
  speech: [number, number][]
  gaps: [number, number, string][]
  events: Signal[]
  transcript: Signal[]
  watermark_seq: number
}
export interface Page {
  data: Signal[]
  meta: { watermark_seq: number; next_cursor: string | null; after_seq?: number }
  error?: Fault
}
export interface Module {
  id: Topic
  label: string
  description: string
  available: boolean
  fields: string[]
  ttl_ms: number
  example: Dict
}
export interface Caps {
  local_contrast?: boolean
  signal_contrast?: boolean
  startup_notice?: string
  models: Dict<{ version: string; ready: boolean; sha256: string; reason?: string }>
  modules: Module[]
  cache: { quota_mb: number; used_bytes: number }
}
export const rpc = <T = unknown>(method: string, params: object = {}) => invoke<T>('rpc', { method, params })
export const sourceURL = (path: string) => convertFileSrc(path)
export const host = <T = unknown>(name: string, params: Dict = {}) => invoke<T>(name, params)
export const windowAction = (action: string) => host('window_action', { action })
export function subscribe(id: string, after: number, topics: Topic[], receive: (page: Page) => void) {
  const events = new Channel<Page>()
  events.onmessage = receive
  return invoke<void>('watch', { id, after, topics, events })
}
export const ended = (s?: Session | null) => !!s && ['failed', 'cancelled', 'completed'].includes(s.status)
export function formatTime(ms: number, precise = true) {
  const n = Math.max(0, Math.round(ms || 0)),
    hours = Math.floor(n / 3600000)
  const part = (v: number) => Math.floor(v).toString().padStart(2, '0')
  return (
    (hours ? part(hours) + ':' : '') +
    part((n / 60000) % 60) +
    ':' +
    part((n / 1000) % 60) +
    (precise ? '.' + String(n % 1000).padStart(3, '0') : '')
  )
}
export function parseTime(value: string) {
  const parts = value.trim().split(/[:：]/)
  if (
    parts.length > 3 ||
    parts.some(
      (s, i) =>
        !(i === parts.length - 1 ? /^\d+(\.\d{1,3})?$/ : /^\d+$/).test(s) || (i > 0 && Number(s) >= 60),
    )
  )
    return NaN
  return Math.round(parts.map(Number).reduce((a, v) => a * 60 + v, 0) * 1000)
}
export function forAsset(form: Request, asset: Asset): Request | null {
  const req = structuredClone(form)
  req.channels = asset.channels.filter((c) => form.channels.includes(c))
  if (!req.channels.length) return null
  const audio = req.channels.includes('audio'),
    visual = req.channels.includes('visual')
  const image = asset.kind === 'image'
  const track = audio ? Math.min(req.source.audio_track ?? 0, Math.max(0, asset.audio_tracks.length - 1)) : 0
  req.source = { kind: 'asset', asset_id: asset.asset_id, audio_track: track }
  req.modules = req.modules.filter(
    (m) =>
      (!m.startsWith('face.') || visual) &&
      ((!m.startsWith('audio.') && !m.startsWith('speech.')) || audio) &&
      !(image && m === 'face.action') &&
      (!m.startsWith('body.') || (visual && !image)) &&
      (m !== 'state.expression' || audio || req.vision !== 'mediapipe'),
  )
  if (req.modules.includes('body.action') && !req.modules.includes('body.motion'))
    req.modules.push('body.motion')
  if (image) req.range = { from_ms: 0, to_ms: null }
  if (!visual) req.subject = 'single'
  if (req.subject === 'multi' || !visual) req.selected_point = null
  if (!visual || asset.kind !== 'video') delete req.visual_region
  if (!audio || !visual || req.subject === 'multi') req.attribution = 'unknown'
  req.retention.allow_spool = asset.cache
  req.retention.media &&= req.retention.signals
  req.retention.transcript &&= audio && req.retention.signals && req.modules.includes('speech.text')
  req.retention.mesh &&= visual && req.retention.signals
  req.follow_player = !image
  req.mode = image ? 'batch' : 'live'
  return req
}
export function completion(item: Session) {
  const range = item.request.range
  return Math.max(
    0,
    Math.min(
      1,
      (item.progress_ms - range.from_ms) / Math.max(1, (range.to_ms ?? item.duration_ms) - range.from_ms),
    ),
  )
}
export const percent = (n: number | undefined | null, decimals = 0) =>
  n == null ? '—' : (n * 100).toFixed(decimals) + '%'
export const bytes = (b: number) =>
  b >= 1073741824
    ? (b / 1073741824).toFixed(1) + ' GB'
    : b >= 1048576
      ? (b / 1048576).toFixed(1) + ' MB'
      : Math.ceil(b / 1024) + ' KB'
export const date = (ms: number) =>
  new Date(ms).toLocaleString(locale.language === 'en' ? 'en-US' : 'zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
export const label: Dict<string> = {
  neutral: '中性',
  happy: '愉快',
  sad: '悲伤',
  angry: '生气',
  fear: '恐惧',
  disgust: '厌恶',
  surprise: '惊讶',
  unknown: '未确定',
  emo_unknown: '未确定',
  blink: '眨眼',
  brow_raise: '抬眉',
  lip_press: '抿嘴',
  mouth_corner_raise: '嘴角上扬',
  mouth_corner_drop: '嘴角下垂',
  turn: '转头',
  nod: '点头',
  Laughter: '笑声',
  BGM: '背景音乐',
  Applause: '掌声',
  Music: '音乐',
  Cough: '咳嗽',
  Cry: '哭声',
  Sneeze: '喷嚏',
  face_lost: '未检测到人脸',
  select_face: '请在画面中选人',
  scene_cut: '镜头切换',
  track_changed: '跟踪对象变化',
  source_conflict: '声画线索不一致',
  silent: '静音',
  low_quality: '画面质量不足',
  unmatched_face: '人脸未能匹配',
  multiple_faces: '多人画面',
  no_voice_label: '暂无声音标签',
  classifier_unavailable: '表情模型不可用',
  conv16: 'Conv16 时序表情',
  deep32: '片段表情',
  'deep32-anchored-v1': 'Deep32 笑容与变化',
  deep32_unavailable: 'Deep32 不可用，片段对照改用已有表情和动作单元',
  body: '肢体动作',
  body_unavailable: '姿态或手部模型不可用，已跳过肢体动作',
  arms_folded: '双臂交叉',
  arm_movement: '手臂移动',
  hand_at_chin: '手靠下巴',
  hand_at_cheek: '手靠侧脸',
  hand_at_mouth: '手靠嘴边',
  hand_near_face: '手靠近脸',
  body_temporal_unavailable: '时序模型不可用，已使用原版规则',
  body_filter_unavailable: '持物过滤不可用，已继续时序分析',
  'posture-v1': '时序融合 v1',
  'posture-v1 + EfficientDet Lite0': '时序融合 v1 过滤持物',
  conv16_unavailable: '时序模型不可用，使用单帧分数',
  frames_dropped: '采集缺口',
  late_frame: '跳过过期帧',
  audio_gap: '声音缺口',
  mediapipe_gpu_unsupported: '此系统的 MediaPipe 仅支持 CPU',
  gpu_init_failed: 'GPU 初始化失败',
  cuda_unavailable: '未检测到可用 CUDA',
  cuda_failed: 'CUDA 运行失败',
  cuda_init_failed: 'CUDA 初始化失败',
  cuda_memory_low: '显存不足',
  speech_reduced: '已减少并行语音片段',
  decoder: '视频解码',
  nvdec_failed: '硬件解码不可用，已使用 CPU',
  batch_reduced: '显存不足，已减少并行帧数',
  yunet_fallback: '人脸检测已改用 CPU',
  cuda_oom: '显存不足，已改用 CPU',
  cpu_int8: '本地量化模型',
  lower_rate: '已降低推理频率',
  lower_resolution: '已降低分析分辨率',
  use_batch: '实时处理较慢，建议降低采样频率',
  queued: '排队中',
  preparing: '加载模型',
  running: '分析中',
  paused: '已暂停',
  capturing: '录制中',
  completed: '已完成',
  failed: '分析中断',
  cancelled: '已取消',
  video: '视频',
  image: '图片',
  audio: '声音',
  visual: '画面',
  mic: '麦克风',
  camera: '摄像头',
  roi: '屏幕选区',
  process: '应用声音',
  loopback: '系统声音',
  hybrid: '双路分析',
  pyfeat: 'Py-Feat',
  mediapipe: 'MediaPipe',
  silero: 'Silero VAD',
  sensevoice: 'SenseVoice',
  campplus: 'CAM++ 发言人区分',
  pyannote: 'pyannote 换人检测',
  speaker_failed: '发言人区分不可用',
  yunet: 'YuNet',
  sface: 'SFace 人脸跟踪',
  face_groups: '同人归并',
  face_limit: '同时最多分析画面中较大的四张脸',
  face_uncertain: '无法区分相似人脸',
  sface_unavailable: '暂时无法自动找回跟踪对象',
  valence: '效价',
  arousal: '唤醒度',
  batch: '离线任务',
  live: '实时分析',
  vision: '画面',
  region: '框选窗口',
  pause: '暂停或恢复',
  marker: '添加标记',
  finish: '结束分析',
  transcript: '字幕',
  mesh: '完整网格',
  read: '读取',
  control: '控制任务',
  notes: '人工标记',
  turns: '对话与校订',
  create: '创建',
  export: '导出',
  fetch: '网页取源',
  delete: '删除',
}
export const zh = (key?: string | null) => (key ? (Object.hasOwn(label, key) ? tr(label[key]) : key) : '—')
export const describe = (r: Signal) =>
  r.topic === 'speech.text'
    ? r.data.text
    : r.topic === 'face.action' || r.topic === 'body.action'
      ? zh(r.data.kind)
      : r.topic === 'audio.expression'
        ? [r.data.label, ...(r.data.events || [])]
            .filter((v) => v && !/^(?:emo_)?unknown$|^event_unk$/i.test(v))
            .map(zh)
            .join(tr('、'))
        : r.data.label || zh(r.reason)
export const eventTime = (r: Signal) => r.data.peak_ms ?? r.start_ms
export const mediaTypes = [
  'mp4',
  'mov',
  'mkv',
  'webm',
  'avi',
  'm4v',
  'wmv',
  'ogv',
  'mpg',
  'mpeg',
  'ts',
  'm2ts',
  'mts',
  'mp3',
  'wav',
  'm4a',
  'flac',
  'aac',
  'opus',
  'ogg',
  'mka',
  'wma',
  'ac3',
  'aiff',
  'png',
  'jpg',
  'jpeg',
  'webp',
  'bmp',
  'tif',
  'tiff',
]
export function problem(error: unknown): Fault {
  if (error && typeof error === 'object' && 'message' in error) return error as Fault
  return { code: 'HOST', message: typeof error === 'string' ? error : tr('操作失败，请重试。') }
}
export function toRequest(
  settings: Settings,
  source: Target,
  visual: boolean,
  audio: boolean,
  mode: Mode = 'live',
  still = false,
): Request {
  const { vision, backend, speed } = settings
  const channels: Request['channels'] = []
  const modules: Topic[] = []
  if (visual) {
    channels.push('visual')
    modules.push('face.box', 'face.shape', 'face.mesh', 'face.pose')
    if (vision !== 'mediapipe') modules.push('face.au', 'face.expression')
    if (!still) modules.push('face.action')
    if (!still && settings.enable_body) modules.push('body.action', 'body.motion')
  }
  if (audio) {
    channels.push('audio')
    modules.push('audio.vad', 'audio.prosody', 'audio.expression')
    if (settings.enable_transcript) modules.push('speech.text')
  }
  if (audio || (visual && vision !== 'mediapipe')) modules.push('state.expression')
  modules.push('system.quality', 'user.marker')
  return {
    source,
    channels,
    modules,
    mode,
    backend,
    devices: { ...defaultDevices, ...settings.devices },
    subject: visual ? (settings.subject ?? 'single') : 'single',
    body_model: settings.body_model ?? 'temporal',
    vision,
    gpu_batch: settings.gpu_batch ?? 1,
    speech_backend: settings.speech_backend ?? 'auto',
    follow_player: source.kind === 'asset' && mode === 'live',
    sampling: {
      vision_hz: speed === 'light' ? 15 : speed === 'native' ? 'native' : 30,
      // 4 Hz on a 15 Hz tracker repeatedly exceeds Conv16's 260 ms gap limit.
      expression_hz: speed === 'light' ? 5 : 10,
      optical_flow: speed !== 'light',
    },
    retention: {
      signals: settings.history,
      media: source.kind === 'asset' && settings.history,
      mesh: visual && settings.history,
      transcript: audio && settings.enable_transcript && settings.history && settings.save_transcript,
      allow_spool: false,
    },
    range: { from_ms: 0, to_ms: null },
    attribution: 'unknown',
    selected_point: null,
  }
}
