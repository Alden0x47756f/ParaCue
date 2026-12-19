// Matches the order of the seven scores in Overview.emotions. The chart never
// mixes the independent voice tags (which have no probability distribution).
export const expressionKeys = ['neutral', 'happy', 'surprise', 'sad', 'angry', 'fear', 'disgust'] as const
export const expressionColors: Record<string, string> = {
  neutral: '#9fb6e8',
  happy: '#ffb94f',
  surprise: '#39cbbb',
  sad: '#5786e9',
  angry: '#ff756a',
  fear: '#a989e7',
  disgust: '#df79b6',
}
// Smoothed bins include a run id (before person clustering) and a flag
// indicating that the interval includes a short, bracketed dropout.
export type ExpressionBin = [number, number, number[] | null, string?, boolean?, number?, boolean?]
export type StackPoint = {
  from: number
  to: number
  track?: string
  values: number[]
  heights: number[]
  top: number
  start: boolean
  temporal: boolean
  run?: number
  estimated: boolean
}

function normalize(scores: number[] | null) {
  if (scores?.length !== expressionKeys.length || scores.some((v) => !Number.isFinite(v) || v < 0)) return
  const total = scores.reduce((sum, value) => sum + value, 0)
  if (total > 0) return scores.map((v) => v / total)
}

export function stackPoints(rows: ExpressionBin[], smooth: boolean): StackPoint[] {
  const result: StackPoint[] = []
  let previous: StackPoint | undefined
  let lastTrack: string | undefined
  for (const [from, to, scores, track, temporal = false, run, estimated = false] of rows) {
    const values = normalize(scores)
    if (!values || to < from) {
      previous = undefined
      continue
    }
    const linked =
      previous &&
      previous.run === run &&
      (run != null || previous.temporal === temporal) &&
      lastTrack === track &&
      previous.to >= from - 1
        ? previous
        : undefined
    // Legacy projections contain raw observations only.
    if (smooth && run == null && linked && from - linked.from < 400) {
      for (let j = 0; j < values.length; ++j) values[j] = values[j] * 0.36 + linked.values[j] * 0.64
    }
    let sum = 0
    const heights = values.map((value) => (sum += value))
    const top = values.indexOf(Math.max(...values))
    previous = { from, to, track, values, heights, top, start: !linked, temporal, run, estimated }
    lastTrack = track
    result.push(previous)
  }
  return result
}

export function pointAt(points: StackPoint[], ms: number) {
  let lo = 0,
    hi = points.length
  while (lo < hi) {
    const mid = (lo + hi) >>> 1
    if (points[mid].from <= ms) lo = mid + 1
    else hi = mid
  }
  const hit = points[lo - 1]
  return hit && (ms < hit.to || ms === hit.from) ? hit : undefined
}

// Allocate integer percentage points by largest remainder. Keep equal-score
// ties in the same order as the stacked areas.
export function rankScores(scores?: number[], temporal = false) {
  const values = normalize(scores ?? null)
  if (!values) return []
  const rows = values.map((v, i) => ({ key: expressionKeys[i], value: v, percent: Math.floor(v * 100) }))
  const remainder = 100 - rows.reduce((sum, r) => sum + r.percent, 0)
  const parts = [...rows].sort((a, b) => b.value * 100 - b.percent - (a.value * 100 - a.percent))
  for (let i = 0; i < remainder; i++) parts[i].percent++
  return rows.filter((r) => !temporal || r.key !== 'surprise').sort((a, b) => b.value - a.value)
}

export function drawStack(
  ctx: CanvasRenderingContext2D,
  points: StackPoint[],
  x: (time: number) => number,
  left: number,
  right: number,
  top: number,
  bottom: number,
  label: (key: string) => string,
) {
  const height = bottom - top
  ctx.save()
  ctx.beginPath()
  ctx.rect(left, top, right - left, height)
  ctx.clip()
  // Draw one ribbon at a time. Both edges share the same interpolation so
  // even fast changes in the winner cannot make neighbouring bands overlap.
  for (let k = 0; k < expressionKeys.length; k++) {
    const upper = (p: StackPoint) => bottom - height * p.heights[k]
    const lower = (p: StackPoint) => (k ? bottom - height * p.heights[k - 1] : bottom)
    ctx.fillStyle = expressionColors[expressionKeys[k]]
    ctx.beginPath()
    for (let a = 0; a < points.length;) {
      let b = a
      while (b + 1 < points.length && !points[b + 1].start) b++
      ctx.moveTo(x(points[a].from), upper(points[a]))
      for (let i = a + 1; i <= b; i++) {
        const prev = points[i - 1],
          current = points[i]
        const mid = x((prev.from + current.from) / 2)
        ctx.bezierCurveTo(mid, upper(prev), mid, upper(current), x(current.from), upper(current))
      }
      const end = Math.max(x(points[a].from) + 0.8, x(points[b].to))
      ctx.lineTo(end, upper(points[b]))
      ctx.lineTo(end, lower(points[b]))
      ctx.lineTo(x(points[b].from), lower(points[b]))
      for (let i = b - 1; i >= a; i--) {
        const prev = points[i + 1],
          current = points[i]
        const mid = x((prev.from + current.from) / 2)
        ctx.bezierCurveTo(mid, lower(prev), mid, lower(current), x(current.from), lower(current))
      }
      ctx.closePath()
      a = b + 1
    }
    ctx.fill()
  }

  // Only label sustained, wide runs. Short changes remain inspectable at
  // the crosshair, without forcing a text change every few pixels.
  ctx.textAlign = 'center'
  ctx.font = '600 12px "DM Sans Variable", "Microsoft YaHei UI"'
  ctx.fillStyle = '#12213c'
  ctx.lineWidth = 2.8
  ctx.strokeStyle = '#ffffff88'
  ctx.lineJoin = 'round'
  for (let a = 0; a < points.length;) {
    const k = points[a].top
    let b = a
    while (b + 1 < points.length && !points[b + 1].start && points[b + 1].top === k) b++
    const x0 = Math.max(left, x(points[a].from)),
      x1 = Math.min(right, x(points[b].to))
    if (x1 - x0 >= 78) {
      const mid = (x0 + x1) / 2
      let i = a
      while (i < b && x(points[i + 1].from) < mid) i++
      const p = points[i]
      if (height * p.values[k] >= 24) {
        const y = bottom - height * (p.heights[k] - p.values[k] / 2)
        const name = label(expressionKeys[k])
        ctx.strokeText(name, mid, y)
        ctx.fillText(name, mid, y)
      }
    }
    a = b + 1
  }
  ctx.restore()
}
