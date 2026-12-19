import { tr } from './i18n.svelte'
import { percent, zh, type Signal } from './api'
import { covers, type Span } from './coverage'
import type { rankScores } from './expressionChart'
import { sourceTrack } from './faceGroups'

function scoreText(rows: ReturnType<typeof rankScores>, count: number) {
  return rows
    .slice(0, count)
    .map((r) => zh(r.key) + ' ' + r.percent + '%')
    .join(' ')
}

// This changes the heading only, never the event, timeline or analysis inputs.
export function expressionHeadline(rows: ReturnType<typeof rankScores>) {
  const [first, second] = rows
  if (!first) return
  // Rank on unrounded scores. Leave the boundary itself outside the rule,
  // including after normalization of a floating-point distribution.
  const close = second && first.value - second.value < 0.12 - Number.EPSILON
  const weak = first.value < 0.45 - Number.EPSILON
  if (!second || (!close && !weak)) return { text: zh(first.key), paired: false, tip: undefined }
  const a = zh(first.key),
    b = zh(second.key)
  return {
    text: a + ' / ' + b,
    paired: true,
    tip: scoreText(rows, 2) + ' ' + (close ? tr('分数接近') : tr('首选分数低')),
  }
}

// The smile score is an independent observation. Keep the classifier labels
// available even when they disagree with the visible cue.
export function expressionReadout(rows: ReturnType<typeof rankScores>, smile?: number) {
  const heading = expressionHeadline(rows)
  if (!heading) return
  return {
    ...heading,
    primary: smile != null ? tr('有笑容') : heading.paired ? tr('暂难区分') : heading.text,
    score: smile != null ? percent(smile) : heading.paired ? undefined : rows[0].percent + '%',
    secondary: smile != null || heading.paired ? scoreText(rows, heading.paired ? 2 : 1) : undefined,
  }
}

function smileScore(row: Signal) {
  const point = row.data.dynamics
  if (
    row.status === 'ok' &&
    point?.model === 'deep32-anchored-v1' &&
    point.to_ms === row.start_ms &&
    point.from_ms < point.to_ms &&
    Number.isFinite(point.smile) &&
    point.smile >= 0.7 &&
    point.smile <= 1
  )
    return point.smile
}

// Inspect the two most recent *raw* expression samples on the selected track.
// displayReadings may temporarily retain a previous distribution on a weak
// frame. It must not turn that fallback or a skipped interval into a smile.
export function currentSmile(
  rows: Signal[],
  face: Signal | undefined,
  now: number,
  segment: number,
  watched?: Span[],
) {
  if (
    !face?.track_id ||
    (face.segment_id ?? 0) !== segment ||
    face.start_ms > now ||
    now - face.start_ms > 260
  )
    return
  const score = smileScore(face)
  if (score == null) return
  let found = false
  for (let i = rows.length - 1; i >= 0; --i) {
    const r = rows[i]
    if (r.start_ms > now) continue
    if (face.start_ms - r.start_ms > 260) break
    if ((r.segment_id ?? 0) !== segment) continue
    if (
      r.reason === 'scene_cut' ||
      r.reason === 'track_changed' ||
      r.reason === 'face_lost' ||
      (r.topic === 'system.quality' && r.status === 'gap' && r.reason !== 'audio_gap')
    )
      return
    if (r.topic !== 'face.box' && r.topic !== 'face.expression') continue
    if (r.track_id !== face.track_id || sourceTrack(r) !== sourceTrack(face) || r.status !== 'ok') return
    if (r.topic === 'face.box') continue
    if (!found) {
      if (r.event_id !== face.event_id || smileScore(r) == null) return
      found = true
      continue
    }
    if (
      r.start_ms >= face.start_ms ||
      smileScore(r) == null ||
      (watched && !covers(watched, r.start_ms, now + 1))
    )
      return
    return score
  }
}
