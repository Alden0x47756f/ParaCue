<script lang="ts">
  import { tr, locale } from './i18n.svelte'
  import MarkerDrop from './MarkerDrop.svelte'
  import {
    ZoomIn,
    ZoomOut,
    ChevronsRight,
    ChartNoAxesCombined,
    ScanLine,
    ChevronDown,
    ArrowLeftRight,
    ScanFace,
    AudioLines,
    BookOpenCheck,
    Cloud,
    X,
  } from '@lucide/svelte'
  import {
    drawStack,
    expressionColors,
    expressionKeys,
    pointAt,
    rankScores,
    stackPoints,
  } from './expressionChart'
  import { studio as s } from './studio.svelte'
  import MarkerMenu from './MarkerMenu.svelte'
  import { bodyBlocks, bodyRecords, bodyStatus, bodyTitle, type Block } from './body'
  import type { Moment } from './moments'
  import { expressionAt, speakerLabel, temporalFor } from './presentation'
  import { formatTime, percent, describe, zh, eventTime, type Series, type Signal } from './api'
  import { unitHints } from './units'
  let { openTool }: { openTool: (name: 'behavior' | 'study' | 'cloud' | 'contrast') => void } = $props()
  let rangeTools: HTMLDivElement
  let unitTip: HTMLDivElement
  let canvas = $state<HTMLCanvasElement>()
  let overlay = $state<HTMLCanvasElement>()
  let chart = $state<HTMLCanvasElement>()
  let chartCursor = $state<HTMLCanvasElement>()
  let chartWidth = $state(0)
  let width = $state(0),
    height = $state(0)
  let soundMetric = $state('energy')
  let markerMenu: MarkerMenu
  let drag = $state<'seek' | 'select' | 'pan' | ''>('')
  let gesture: {
    id: number
    clientX: number
    anchor: number
    scale: number
    origin: number
    from: number
    to: number
    original: [number, number] | null
  } | null = null
  let hover = $state<{
    x: number
    y: number
    ms: number
    row?: Signal
    body?: Block
    moment?: Moment
    full: boolean
    mix: boolean
  } | null>(null)
  let markers: { x: number; y: number; w: number; row: Signal }[] = []
  let bodyMarks: { x: number; right: number; labelEnd: number; block: Block }[] = []
  let labels: { x: number; w: number; y: number; moment: Moment }[] = []
  let metrics = $derived([
    'happy',
    'neutral',
    'sad',
    'angry',
    'fear',
    'disgust',
    ...(s.singleFrame ? ['surprise'] : []),
    'valence',
    'arousal',
  ])
  const units = Object.keys(unitHints)
  let audio = $derived(s.item?.request.channels.includes('audio'))
  let visual = $derived(s.item?.request.channels.includes('visual'))
  let expression = $derived(visual && s.item?.request.modules.includes('face.expression'))
  const gestures = $derived(bodyRecords(s.overview.events, s.faceId, s.combined ? null : s.segment))
  const body = $derived(!!s.item && visual && (bodyStatus(s.item) === 'on' || gestures.length > 0))
  let split = $derived(expression && s.curves)
  let showMap = $derived(s.curves || s.zoom > 1)
  let laneTop = $derived(showMap ? 47 : 25)
  let tracks = $derived(
    !s.curves
      ? [
          ...(expression ? ['faceBand'] : []),
          ...(audio ? ['speechBand'] : []),
          ...(body ? ['body'] : []),
          'moments',
        ]
      : [
          ...(expression ? ['expression'] : []),
          ...(visual && s.item?.request.modules.includes('face.au') ? ['au'] : []),
          ...(audio ? ['vad', soundMetric] : []),
          ...(body ? ['body'] : []),
          'events',
        ],
  )
  let rowH = $derived((height - laneTop - 1) / tracks.length)
  let left = $derived(s.curves ? (width < 600 && locale.language !== 'en' ? 88 : 112) : (locale.language === 'en' ? 82 : 56))
  const right = 10
  function showActions(block?: Block) {
    hover = null
    s.showPanel = true
    s.focusId = ''
    s.panel = 'actions'
    if (block) s.locateSignal(block.row.segment_id ?? 0, block.start, block.row.track_id)
  }
  let axis = $derived(Math.max(1, width - left - right))
  const xAt = (at: number) => left + ((at - s.start) / s.span) * axis
  const fullX = (at: number) => left + ((at - s.axisLow) / s.axisLength) * axis
  const mixLeft = 42,
    mixRight = 10
  let mixAxis = $derived(Math.max(1, chartWidth - mixLeft - mixRight))
  const mixX = (at: number) => mixLeft + ((at - s.start) / s.span) * mixAxis
  let displayed = $derived((s.curves && s.smooth ? s.overview.trend : null) ?? s.overview.emotions ?? [])
  let points = $derived(stackPoints(displayed, s.curves && s.smooth))
  let chartTime = $derived(hover && !hover.full ? hover.ms : s.position)
  let at = $derived(pointAt(points, chartTime))
  let inspected = $derived.by(() => {
    if (at?.run != null) return
    if (!hover || hover.full || hover.ms === s.position) return s.readings['face.expression']
    if (!at || (s.curves && s.smooth)) return
    const face = expressionAt(s.faceRows, chartTime, s.segment, s.singleFrame)
    if (
      face &&
      (!at.track || face.track_id === at.track) &&
      !!temporalFor(face, s.singleFrame) === at.temporal
    )
      return face
  })
  let ranked = $derived.by(() => {
    if (at?.run != null) return rankScores(at.values, at.temporal)
    const live = inspected
    if (live?.status === 'ok' && live.segment_id === s.segment && live.data.scores) {
      const scores = live.data.scores
      return rankScores(
        expressionKeys.map((key) => scores[key] ?? 0),
        !!temporalFor(live, s.singleFrame),
      )
    }
    if (
      (!hover || hover.full) &&
      (s.current['face.expression'] || s.current['face.box']?.status === 'unavailable')
    )
      return []
    return rankScores(at?.values, at?.temporal)
  })
  let slots = $derived(Math.max(1, Math.floor((chartWidth - 58) / 92)))
  let legend = $derived.by(() => {
    if (!ranked.length) return [{ key: '', percent: null }]
    if (slots >= ranked.length || slots === 1) return ranked.slice(0, slots)
    const primary = ranked.slice(0, slots - 1)
    return [...primary, { key: 'other', percent: 100 - primary.reduce((sum, row) => sum + row.percent, 0) }]
  })
  const nice = [
    50, 100, 200, 500, 1000, 2000, 5000, 10000, 15000, 30000, 60000, 120000, 300000, 600000, 1800000, 3600000,
  ]
  function scaleY(value: number, kind: string) {
    if (kind === 'energy') return (value + 65) / 65
    if (kind === 'pitch') return (value - 70) / 320
    if (kind === 'expression' && (s.metric === 'valence' || s.metric === 'arousal')) return (value + 1) / 2
    return value
  }
  function prepare(node: HTMLCanvasElement, w = width) {
    const ratio = window.devicePixelRatio || 1
    if (node.width !== Math.round(w * ratio) || node.height !== Math.round(height * ratio)) {
      node.width = Math.round(w * ratio)
      node.height = Math.round(height * ratio)
    }
    const ctx = node.getContext('2d')!
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
    ctx.clearRect(0, 0, w, height)
    ctx.font = '12px "DM Sans Variable", "Microsoft YaHei UI"'
    ctx.textBaseline = 'middle'
    return ctx
  }
  function rect(
    ctx: CanvasRenderingContext2D,
    x: number,
    y: number,
    w: number,
    h: number,
    color: string,
    r = 0,
  ) {
    ctx.fillStyle = color
    if (r) {
      ctx.beginPath()
      ctx.roundRect(x, y, w, h, r)
      ctx.fill()
    } else ctx.fillRect(x, y, w, h)
  }
  function curve(
    ctx: CanvasRenderingContext2D,
    tracks: Series | undefined,
    y: number,
    h: number,
    color: string,
    kind: string,
    full = false,
  ) {
    if (!tracks?.length) return
    let prev: number | null = null
    ctx.strokeStyle = color
    ctx.lineWidth = full ? 1.25 : 1.65
    ctx.lineJoin = 'round'
    ctx.lineCap = 'round'
    ctx.beginPath()
    for (const [time, val] of tracks) {
      if (val == null) {
        prev = null
        continue
      }
      const x = full ? fullX(time) : xAt(time),
        py = y + h * (1 - Math.min(1, Math.max(0, scaleY(val, kind))))
      if (prev === null || time - prev > Math.max(500, ((full ? s.axisLength : s.span) / axis) * 2.6)) {
        ctx.moveTo(x, py)
        ctx.lineTo(x + 0.6, py)
      } else ctx.lineTo(x, py)
      prev = time
    }
    ctx.stroke()
  }
  function ticks(c: CanvasRenderingContext2D, mix = false) {
    const project = mix ? mixX : xAt
    const begin = mix ? mixLeft : left
    const w = mix ? chartWidth : width
    const spanPx = split ? Math.min(mixAxis, axis) : axis
    const step =
      nice.find((n) => n >= (s.span * (s.duration >= 3600000 ? 106 : 84)) / spanPx) ??
      Math.ceil(s.span / 36000000) * 3600000
    let lastLabel = -1
    for (let t = Math.ceil(s.start / step) * step; t <= s.start + s.span; t += step) {
      const px = project(t)
      rect(c, px, laneTop, 1, height - laneTop, '#edf0f5')
      const name = formatTime(t, step < 1000)
      const labelWidth = c.measureText(name).width
      const lx = Math.min(w - labelWidth - 6, Math.max(begin, px - labelWidth / 2))
      if (lx > lastLabel + 4) {
        c.fillStyle = '#727986'
        c.fillText(name, lx, laneTop - 13)
        lastLabel = lx + labelWidth
      }
    }
    for (const time of s.overview.marker_times ?? []) {
      if (time < s.start || time > s.start + s.span) continue
      const x = project(time)
      rect(c, x, laneTop - 8, 1.5, 9, '#e35138')
      rect(c, x, laneTop - 8, 6, 4, '#e35138')
    }
  }
  function drawDistribution() {
    if (!split || !chart || chartWidth <= 0 || height < 65) return
    const c = prepare(chart, chartWidth)
    const top = 47,
      bottom = height - 7
    rect(c, mixLeft, top, mixAxis, bottom - top, '#f7f8fa', 4)
    // Leave longer gaps empty. A brief loss is shaded, without assigning it
    // a score or treating an unrelated camera cut as an interpolation.
    if (s.smooth) {
      const rows = displayed
      for (let i = 0; i < rows.length;) {
        if (rows[i][2]) {
          i++
          continue
        }
        const a = rows[i][0]
        while (i < rows.length && !rows[i][2]) i++
        const b = rows[i - 1][1]
        if (b - a >= 500 && b - a <= 1500) rect(c, mixX(a), top, mixX(b) - mixX(a), bottom - top, '#9ca3af1f')
      }
    }
    ticks(c, true)
    const count = bottom - top < 92 ? 2 : 4
    for (let i = 0; i <= count; i++) {
      const y = bottom - (i / count) * (bottom - top)
      c.textAlign = 'right'
      c.fillStyle = '#727986'
      c.fillText((i * 100) / count + '%', mixLeft - 9, y)
      rect(c, mixLeft, y, mixAxis, 1, '#e8ebf1')
    }
    drawStack(c, points, mixX, mixLeft, mixLeft + mixAxis, top, bottom, zh)
    if (!points.length && !s.running) {
      c.fillStyle = '#727986'
      c.textAlign = 'center'
      c.fillText(tr('暂无表情数据'), mixLeft + mixAxis / 2, (top + bottom) / 2)
    }
  }
  function drawBody(c: CanvasRenderingContext2D, y: number) {
    const blocks = bodyBlocks(gestures, s.start, s.start + s.span)
    const mid = y + rowH / 2
    const h = Math.max(2, Math.min(17, rowH - 4))
    if (!blocks.length && rowH >= 14) {
      c.fillStyle = '#777f8d'
      c.fillText(tr('本段暂无动作'), left + 5, mid)
    }
    for (const [i, block] of blocks.entries()) {
      const x = Math.max(left, xAt(block.start))
      const last = Math.min(width - right, xAt(block.end))
      const next = blocks[i + 1] ? xAt(blocks[i + 1].start) : width - right
      const w = Math.max(2, last - x)
      const title = zh(block.row.data.kind)
      const labelWidth = c.measureText(title).width + 12
      const color = block.row.data.kind === 'arms_folded' ? '#176680' : '#0d806e'
      const inside = w >= labelWidth && next - x > labelWidth && rowH >= 15
      const outside = !inside && next - last > labelWidth + 4 && rowH >= 15
      // Only the colored strip indicates elapsed time. Labels on narrow
      // actions sit outside the strip so a brief touch cannot look sustained.
      if (inside) {
        rect(c, x, mid - h / 2, w, h, color + '1d', 3)
        rect(c, x, mid + h / 2 - 2, w, 2, color, 1)
      } else {
        const bar = Math.min(h, 10)
        rect(c, x, mid - bar / 2, w, bar, color, Math.min(3, w / 2))
      }
      if (inside || outside) {
        c.fillStyle = color
        c.fillText(title, inside ? x + 6 : x + w + 5, mid - (inside ? 1 : 0))
      }
      bodyMarks.push({ x, right: x + w, labelEnd: x + w + (outside ? labelWidth : 0), block })
    }
  }
  function pickBody(x: number) {
    // Prefer the actual interval over neighboring labels at a dense zoom.
    let winner: Block | undefined
    let nearest = Infinity
    for (const item of bodyMarks) {
      const distance = x < item.x ? item.x - x : Math.max(0, x - item.right)
      if (distance > 4 && x > item.labelEnd) continue
      if (x < item.x - 4) break
      if (distance < nearest || (distance === nearest && item.block.row.segment_id === s.segment)) {
        nearest = distance
        winner = item.block
      }
    }
    return winner
  }
  function draw() {
    if (!canvas || width <= 0 || height < 65) return
    const c = prepare(canvas)
    markers = []
    bodyMarks = []
    labels = []
    const overview = s.overview,
      all = s.allView
    if (showMap) {
      rect(c, left, 2, axis, 18, '#f1f3f7', 5)
      const k = all.series.expression ? 'expression' : 'energy'
      curve(c, all.series[k], 5, 12, '#a3afc4', k, true)
      // The map used to depend on occasional action events. Also show
      // measured expression coverage, including the latest visible samples.
      const coverage = (view: typeof all) => {
        for (const [a, b, scores] of view.emotions ?? []) {
          if (scores) rect(c, fullX(a), 17, Math.max(1, fullX(b) - fullX(a)), 2, '#5278c1')
        }
      }
      coverage(all)
      if (overview !== all) coverage(overview)
      for (const row of all.events)
        rect(c, fullX(eventTime(row)), 6, 2, 11, row.topic === 'user.marker' ? '#eb5937' : '#535962')
      const x = fullX(s.start),
        len = axis / s.zoom
      rect(c, x, 2, len, 18, '#1f293710', 4)
      c.strokeStyle = '#9da4ad'
      c.lineWidth = 1
      c.beginPath()
      c.roundRect(x + 0.5, 2.5, Math.max(2, len - 1), 17, 4)
      c.stroke()
    }
    ticks(c)
    for (let i = 0; i < tracks.length; i++) {
      const track = tracks[i],
        y = laneTop + i * rowH
      rect(c, 0, y, width, 1, '#eff1f5')
      c.save()
      c.beginPath()
      c.rect(left, y + 1, axis, rowH - 1)
      c.clip()
      const h = Math.max(3, rowH - 6)
      if (track === 'faceBand') {
        // Adjacent samples with the same winning expression share one label.
        const hh = Math.min(25, h * 0.88)
        for (let j = 0; j < points.length;) {
          const p = points[j]
          let k = j + 1
          while (k < points.length && !points[k].start && points[k].top === p.top) k++
          const name = expressionKeys[p.top]
          const a = xAt(p.from),
            b = xAt(points[k - 1].to)
          const yy = y + rowH / 2
          rect(
            c,
            a,
            yy - hh / 2,
            Math.max(0.9, b - a - 1),
            hh,
            expressionColors[name] + 'ad',
            Math.min(5, (b - a) / 2),
          )
          if (b - a >= 48 && hh >= 15) {
            c.textAlign = 'center'
            c.fillStyle = '#202e48'
            c.fillText(zh(name), (a + b) * 0.5, yy)
          }
          j = k
        }
      } else if (track === 'speechBand') {
        const hh = Math.min(34, h)
        const mid = y + rowH / 2
        for (const [a, b] of overview.speech)
          rect(c, xAt(a), mid - hh / 2, Math.max(1, xAt(b) - xAt(a)), hh, '#f4edf9', 4)
        const bars = new Map<number, number>()
        for (const [t, v] of overview.series.energy ?? []) {
          if (v == null) continue
          const px = left + Math.floor((xAt(t) - left) / 3) * 3
          const scaled = Math.min(1, Math.max(0.03, (v + 60) / 46))
          bars.set(px, Math.max(bars.get(px) ?? 0, scaled))
        }
        for (const [x, v] of bars) rect(c, x, mid - hh * v * 0.5, 2, Math.max(1, hh * v), '#a974c7', 1)
      } else if (track === 'moments') {
        const changes = s.moments.changes.filter(
          (m) =>
            m.at >= s.start &&
            m.at < s.start + s.span &&
            // The body lane already labels isolated gestures. Keep the
            // mixed moments and replies where their context matters.
            (!body || m.turn || m.cues.some((cue) => !cue.body)),
        )
        const yy = y + rowH / 2
        for (let j = 0; j < changes.length; j++) {
          const m = changes[j],
            a = xAt(m.at)
          const available = Math.min(152, (changes[j + 1] ? xAt(changes[j + 1].at) : width) - a - 6)
          const color =
            m.cues[0]?.kind === 'marker'
              ? '#bb521f'
              : m.question
                ? '#16735b'
                : m.cues.some((v) => v.face)
                  ? '#235fcf'
                  : '#8d40ac'
          const text = m.question ? tr('问答') : m.title.split(tr('、'))[0]
          const w = c.measureText(text).width + 16
          const fit = w <= available && rowH >= 20
          if (fit) {
            rect(c, a, yy - 10, w, 20, color + '12', 5)
            c.fillStyle = color
            c.fillText(text, a + 8, yy)
          }
          rect(c, a, yy - 6, 3, 12, color, 1.5)
          labels.push({ x: a, w: fit ? w : 3, y: yy, moment: m })
        }
      } else if (track === 'body') {
        drawBody(c, y)
      } else if (track === 'events') {
        let occupied = -1
        const events = overview.events
          .filter((r) => r.topic !== 'body.action')
          .sort((a, b) => eventTime(a) - eventTime(b))
        events.forEach((r, i) => {
          const a = xAt(eventTime(r)),
            yy = y + rowH / 2
          const color =
            r.topic === 'user.marker' ? '#dd5334' : r.topic === 'face.action' ? '#1d4ed8' : '#9940bc'
          const note = describe(r) || tr('标记')
          const max = Math.min(146, (i + 1 < events.length ? xAt(eventTime(events[i + 1])) : width) - a - 7)
          const length = Math.min(max, c.measureText(note).width + 22)
          if (a < left - 8 || a > width) return
          if (length >= 47 && a > occupied) {
            rect(c, a, yy - 10, length, 20, color + '13', 5)
            rect(c, a, yy - 8, 2, 16, color, 2)
            c.fillStyle = color
            let text = note
            while (c.measureText(text).width > length - 13 && text.length > 1) text = text.slice(0, -1)
            c.fillText(text === note ? text : text.slice(0, -1) + '…', a + 7, yy + 0.5)
            occupied = a + length
          } else {
            c.fillStyle = color
            c.beginPath()
            c.arc(a, yy, 3, 0, 2 * Math.PI)
            c.fill()
          }
          markers.push({ x: a, y: yy, w: length >= 47 ? length : 6, row: r })
        })
      } else if (track === 'vad') {
        for (const [a, b] of overview.speech) {
          const hh = Math.min(14, rowH * 0.48)
          rect(c, xAt(a), y + (rowH - hh) / 2, Math.max(2, xAt(b) - xAt(a)), hh, '#ac65d1', 4)
        }
      } else {
        if (track === 'expression' || track === 'au') {
          for (const [a, b, reason] of overview.gaps) {
            if (reason === 'audio_gap') continue
            const start = xAt(a),
              w = Math.max(2, xAt(b) - start)
            rect(c, start, y + 2, w, rowH - 3, '#9ca3af1f')
            if (track === 'expression' && w > 94) {
              c.fillStyle = '#757d87'
              c.fillText(zh(reason), start + 6, y + rowH / 2)
            }
          }
        }
        if (track === 'expression' && ['valence', 'arousal'].includes(s.metric))
          rect(c, left, y + rowH / 2, axis, 1, '#d9e0ed')
        curve(
          c,
          overview.series[track],
          y + 3,
          h,
          track === 'expression' ? '#2161ec' : track === 'au' ? '#4191c2' : '#9841b4',
          track,
        )
      }
      c.restore()
    }
  }
  function cursor(mix = false) {
    const node = mix ? chartCursor : overlay
    const w = mix ? chartWidth : width
    if (!node || w <= 0 || height < 65) return
    const c = prepare(node, w)
    const project = mix ? mixX : xAt
    const start = mix ? mixLeft : left
    const length = mix ? mixAxis : axis
    const bottom = mix ? height - 7 : height
    c.save()
    c.beginPath()
    c.rect(start - 1, 0, length + 2, bottom)
    c.clip()
    if (s.focus && !s.selection) {
      const a = project(s.focus.question?.start_ms ?? s.focus.start),
        b = project(s.focus.end)
      rect(c, a, laneTop, b - a, height - laneTop, '#1c50e211')
      rect(c, a, laneTop, b - a, 2, '#3564da')
    }
    if (s.selection) {
      const a = project(s.selection[0]),
        b = project(s.selection[1])
      rect(c, a, laneTop - 4, b - a, height - laneTop + 4, mix ? '#ffffff72' : '#2563eb16')
      rect(c, a, laneTop - 4, 1, height, '#2865ea')
      rect(c, b, laneTop - 4, 1, height, '#2865ea')
    }
    if (s.running && s.item && s.item.request.mode === 'batch') {
      const px = project(s.item.progress_ms)
      rect(c, px, laneTop - 1, Math.max(0, w - px), height, '#f6f8fa9c')
      rect(c, start, laneTop - 4, Math.max(0, px - start), 2, '#67738c')
    }
    const t = drag === 'seek' && hover ? hover.ms : s.position
    // The player moves between overview requests. Keep the playhead visible
    // at the growing right edge without moving the data or the hover target.
    const shown =
      s.followLatest && !drag
        ? Math.max(s.start, Math.min(t, s.start + s.span))
        : s.ahead && s.zoom === 1
          ? Math.min(t, s.axisHigh)
          : t
    const px = project(shown)
    if (!mix && showMap) rect(c, fullX(shown), 2, 1.6, 18, '#17191d')
    rect(c, px, laneTop - 5, 1.4, height - laneTop + 5, '#151518')
    c.restore()
    if (px >= start - 0.1 && px <= start + length + 1) {
      c.fillStyle = '#111114'
      c.beginPath()
      c.moveTo(px - 4.5, laneTop - 7)
      c.lineTo(px + 4.5, laneTop - 7)
      c.lineTo(px, laneTop + 1)
      c.fill()
    }
    if (hover && !drag && !hover.full) {
      const cross = project(hover.ms)
      c.setLineDash([3, 4])
      c.strokeStyle = mix ? '#283653' : '#80889b'
      c.beginPath()
      c.moveTo(cross, laneTop - 3)
      c.lineTo(cross, bottom)
      c.stroke()
    }
  }
  function valueAt(pos: NonNullable<typeof hover>) {
    if (pos.body) return bodyTitle(pos.body.row, pos.body.start, pos.body.end)
    if (pos.row) return describe(pos.row)
    if (pos.full || pos.y < laneTop) return ''
    const track = tracks[Math.floor((pos.y - laneTop) / rowH)]
    if (pos.moment) {
      const t = pos.moment.turn
      return track === 'speechBand' && t
        ? (t.speaker_id ? speakerLabel(t.speaker_id, s.item?.speaker_names) + tr('　') : '') + t.text
        : pos.moment.title
    }
    if (track === 'faceBand') {
      const top = ranked[0]
      const temporal = inspected ? !!temporalFor(inspected, s.singleFrame) : at?.temporal
      return top ? zh(top.key) + ' ' + top.percent + '%' + (temporal ? tr(' 时序') : tr(' 单帧')) : '—'
    }
    if (track === 'expression' && inspected) {
      if (s.metric === 'valence' || s.metric === 'arousal') return inspected.data[s.metric]?.toFixed(2) ?? '—'
      return percent(inspected.data.scores?.[s.metric], 1)
    }
    if (track === 'expression' && !['valence', 'arousal'].includes(s.metric) && s.smooth) {
      if (!at) return '—'
      const index = expressionKeys.findIndex((key) => key === s.metric)
      return percent(at.values[index], 1) + (at.estimated ? tr('（含插值）') : '')
    }
    if (!track || ['events', 'speechBand', 'moments', 'body'].includes(track)) return ''
    if (track === 'vad') {
      if (s.overview.gaps.some(([a, b, r]) => r === 'audio_gap' && a <= pos.ms && pos.ms < b)) return tr('缺失')
      return s.overview.speech.some(([a, b]) => a <= pos.ms && pos.ms < b) ? tr('有人声') : '—'
    }
    const series = s.overview.series[track]
    if (!series?.length) return '—'
    let lo = 0,
      hi = series.length
    while (lo < hi) {
      const mid = (lo + hi) >>> 1
      if (series[mid][0] < pos.ms) lo = mid + 1
      else hi = mid
    }
    const b = series[lo],
      a = series[lo - 1]
    const hit = !b || (a && pos.ms - a[0] <= b[0] - pos.ms) ? a : b
    if (!hit || hit[1] == null || Math.abs(pos.ms - hit[0]) > Math.max(500, (s.span / axis) * 2)) return '—'
    const v = hit[1]
    if (track === 'energy') return v.toFixed(1) + ' dBFS'
    if (track === 'pitch') return Math.round(v) + ' Hz'
    if (track === 'expression' && ['valence', 'arousal'].includes(s.metric)) return v.toFixed(2)
    return percent(v, 1)
  }
  function point(e: MouseEvent) {
    const node = e.currentTarget as HTMLCanvasElement
    const mix = node === chartCursor
    const start = mix ? mixLeft : left,
      length = mix ? mixAxis : axis
    const bounds = node.getBoundingClientRect(),
      x = Math.max(start, Math.min(start + length, e.clientX - bounds.left)),
      y = e.clientY - bounds.top
    const full = showMap && !mix && y >= 0 && y <= 23,
      frac = (x - start) / length
    // A pixel can span several observations. Resolve a hover on the playhead
    // to its exact time, while keeping actual seek and drag continuous.
    const onHead =
      !full && !drag && e.type === 'pointermove' && Math.abs(x - (mix ? mixX : xAt)(s.position)) <= 1
    const stamp = full ? s.axisLow + frac * s.axisLength : onHead ? s.position : s.start + frac * s.span
    const track = tracks[Math.floor((y - laneTop) / rowH)]
    const picked =
      !mix && !s.curves && track === 'moments'
        ? labels.find((l) => x >= l.x - 3 && x <= l.x + l.w + 2)
        : undefined
    const moment =
      picked?.moment ??
      (!mix && !s.curves && track === 'speechBand'
        ? s.moments.lines.find((m) => m.start <= stamp && m.end > stamp)
        : undefined)
    const marker =
      !mix &&
      track === 'events' &&
      markers.find((m) => x >= m.x - 5 && x <= m.x + m.w + 2 && Math.abs(y - m.y) < 13)
    const body = !mix && track === 'body' ? pickBody(x) : undefined
    return {
      x,
      y,
      ms: Math.round(marker ? eventTime(marker.row) : (picked?.moment.at ?? stamp)),
      stamp,
      moment,
      row: marker ? marker.row : undefined,
      body,
      full,
      mix,
    }
  }
  function down(e: PointerEvent) {
    if (e.button !== 0 || !e.isPrimary || gesture) return
    const node = e.currentTarget as HTMLCanvasElement
    hover = point(e)
    const offset = hover.mix ? mixLeft : left
    if (e.clientX - node.getBoundingClientRect().left < offset) return
    node.setPointerCapture(e.pointerId)
    const from = hover.full ? s.axisLow : s.start
    const span = hover.full ? s.axisLength : s.span
    const scale = span / (hover.mix ? mixAxis : axis)
    // Selection measures source time. Only clicks snap to words and event markers.
    gesture = {
      id: e.pointerId,
      clientX: e.clientX,
      anchor: from + (hover.x - offset) * scale,
      scale,
      origin: s.start,
      from,
      to: from + span,
      original: s.selection,
    }
    drag = hover.full && s.zoom > 1 ? 'pan' : e.shiftKey ? 'select' : 'seek'
  }
  function selectRange(e: PointerEvent) {
    if (!gesture || gesture.id !== e.pointerId || drag === 'pan') return
    const { clientX, anchor, from, to, scale } = gesture
    const delta = e.clientX - clientX
    if (drag === 'seek' && Math.abs(delta) < 5) return
    drag = 'select'
    const end = Math.max(from, Math.min(to, anchor + delta * scale))
    s.selection = [Math.round(Math.min(anchor, end)), Math.round(Math.max(anchor, end))]
  }
  function move(e: PointerEvent) {
    if (gesture && gesture.id !== e.pointerId) return
    hover = point(e)
    if (drag === 'pan' && gesture) {
      s.panTo(gesture.origin + (e.clientX - gesture.clientX) * gesture.scale)
    } else selectRange(e)
  }
  function up(e: PointerEvent) {
    if (!gesture || gesture.id !== e.pointerId) return
    selectRange(e)
    const p = point(e)
    if (drag === 'seek') {
      const m = p.moment ?? (p.row ? s.moments.byId.get(p.row.event_id) : undefined)
      if (p.body) showActions(p.body)
      else if (m) s.focusOn(m, p.ms)
      else {
        s.focusId = ''
        s.seek(p.ms, 0, !!p.row)
      }
    }
    if (drag === 'select' && s.selection) {
      if (s.selection[0] === s.selection[1]) s.selection = gesture.original
      else {
        s.play = false
        // WebView2 light-dismisses a popover on the click after pointerup.
        // Wait for that click before showing the range actions.
        const selected = s.selection
        requestAnimationFrame(() => {
          if (gesture || selected !== s.selection || !rangeTools?.isConnected || s.dialog !== 'none') return
          rangeTools.showPopover()
          const { offsetWidth: w, offsetHeight: h } = rangeTools
          rangeTools.style.left = Math.max(8, Math.min(window.innerWidth - w - 8, e.clientX + 8)) + 'px'
          rangeTools.style.top = Math.max(8, Math.min(window.innerHeight - h - 8, e.clientY - h / 2)) + 'px'
          rangeTools.querySelector<HTMLButtonElement>('button:enabled')?.focus({ preventScroll: true })
        })
      }
    }
    if (drag === 'pan' && Math.abs(gesture.clientX - e.clientX) < 3) {
      s.panTo(gesture.anchor - s.span / 2)
    }
    drag = ''
    hover = null
    gesture = null
  }
  function cancelGesture() {
    if (!gesture) return
    if (drag === 'select') s.selection = gesture.original
    gesture = null
    drag = ''
    hover = null
  }
  function analyze(name: 'behavior' | 'study' | 'cloud' | 'contrast') {
    rangeTools.hidePopover()
    if (s.selection) openTool(name)
  }
  function explainUnit(target: HTMLOptionElement) {
    const box = target.getBoundingClientRect()
    if (!box.width || !target.closest('select')?.matches(':open')) return
    unitTip.textContent = tr(unitHints[target.value])
    unitTip.showPopover()
    const x = box.right + 26
    unitTip.style.left =
      (x + unitTip.offsetWidth < window.innerWidth - 8
        ? x
        : Math.max(8, box.left - unitTip.offsetWidth - 14)) + 'px'
    unitTip.style.top =
      Math.max(
        8,
        Math.min(
          window.innerHeight - unitTip.offsetHeight - 8,
          box.top + (box.height - unitTip.offsetHeight) / 2,
        ),
      ) + 'px'
  }
  function hideUnit() {
    unitTip?.hidePopover()
  }
  function wheel(e: WheelEvent) {
    e.preventDefault()
    if (gesture) return
    const p = point(e)
    if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
      s.panTo(s.start + ((e.deltaX || e.deltaY) * s.span) / (p.mix ? mixAxis : axis))
    } else if (e.deltaY) s.setZoom(s.zoom * (e.deltaY < 0 ? 1.4 : 1 / 1.4), p.stamp, p.full)
    hover = null
  }
  const interactions = {
    oncontextmenu: (e: MouseEvent) => {
      if (gesture) return
      const p = point(e)
      hover = null
      markerMenu.open(e, p.stamp)
    },
    onpointerdown: down,
    onpointermove: move,
    onpointerup: up,
    onpointercancel: cancelGesture,
    onlostpointercapture: cancelGesture,
    onpointerleave: () => {
      if (!drag) hover = null
    },
    onwheel: wheel,
    onkeydown: (e: KeyboardEvent) => {
      if (gesture && e.key === 'Escape') {
        e.stopPropagation()
        cancelGesture()
        return
      }
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        e.stopPropagation()
        e.preventDefault()
        s.seek(s.position + (e.key === 'ArrowLeft' ? -100 : 100))
      }
    },
  }
  $effect(() => {
    // The pointer can remain still while A/D moves the time underneath it.
    void s.start
    if (!drag) hover = null
  })
  $effect(() => {
    void locale.language
    draw()
  })
  $effect(() => {
    drawDistribution()
  })
  $effect(() => {
    cursor()
    if (split) cursor(true)
  })
</script>

<section
  class="timeline"
  aria-label={tr("分析时间轴")}
  data-from={s.axisLow}
  data-to={s.axisHigh}
  data-mode={s.singleFrame ? 'frame' : 'temporal'}
>
  <div class="toolbar">
    <h3>{tr("时间轴")}</h3>
    {#if s.ahead}
      <button
        class="pill scope"
        aria-label={tr("切换时间轴范围")}
        aria-pressed={s.showAll}
        title={s.showAll ? tr('只看已播放的区间') : tr('显示全部已解析区间')}
        onclick={() => s.toggleScope()}>{s.showAll ? tr('全部结果') : tr('已播区间')}</button
      >
    {/if}
    {#if s.multi}
      <select
        class="pill subject"
        title={tr("切换人脸、表情曲线及肢体动作")}
        aria-label={tr("分析人脸")}
        value={s.faceChoice}
        disabled={!s.faceTracks.length}
        onchange={(e) => {
          s.pickFaceOption(e.currentTarget)
          hover = null
        }}
      >
        <option value=""
          >{s.faceTracks.length
            ? tr('自动') + (s.faceId ? ' ' + s.faceId.toUpperCase() : '')
            : tr('暂无人脸')}</option
        >
        {#each s.faceOptions as face}<option value={face.id}
            >{tr("人脸")} {face.id.toUpperCase()} {formatTime(face.start_ms, false)}</option
          >
        {/each}
        {#if s.faceOptions.length < s.faceTracks.length}
          <option value="more">{tr("显示其余轨迹（")}{s.faceTracks.length - s.faceOptions.length}{tr("）")}</option>
        {:else if s.includeBrief}<option value="less">{tr("收起其余轨迹")}</option>{/if}
      </select>
    {/if}
    {#if s.item && s.item.segment_id > 0}
      <select
        class="pill"
        aria-label={tr("连续段")}
        value={s.combined ? -1 : s.segment}
        onchange={(e) => {
          s.combined = e.currentTarget.value === '-1'
          s.focusId = ''
          if (!s.combined) s.segment = Number(e.currentTarget.value)
          s.faceChoice = ''
          s.pointRows = []
          s.setZoom(1)
          s.follow()
          s.selection = null
          hover = null
          if (s.capturing) s.inspectOnly = true
          s.chart(true)
          void s.windowRows(true)
        }}
      >
        <option value={-1}>{tr("全部片段")}</option>
        {#each Array(s.item.segment_id + 1) as _, i}<option value={i}>{tr("片段")} {i + 1}</option>{/each}
      </select>
    {/if}

    {#if s.selection}
      <button class="badge" title={tr("取消选区")} onclick={() => (s.selection = null)}
        >{formatTime(s.selection[0])} – {formatTime(s.selection[1])}<X size={12} /></button
      >
    {/if}
    <span class="spacer"></span>
    <button
      class="mini follow"
      class:selected={s.followLatest}
      aria-pressed={s.followLatest}
      title={s.followLatest ? tr('停止跟随，保留当前窗口') : tr('放大后让窗口右端跟随播放位置')}
      onclick={() => {
        hover = null
        s.toggleFollowLatest()
      }}><ChevronsRight size={15} />{tr("跟随播放")}</button
    >
    {#if s.canUseTemporal}
      <button
        class="mini"
        aria-label={tr("切换时间轴表情来源")}
        aria-pressed={!s.singleFrame}
        title={s.singleFrame ? tr('Py-Feat 单帧，切换到时序判断') : tr('Conv16 时序，切换到原始单帧')}
        onclick={() => {
          hover = null
          s.setSingleFrame(!s.singleFrame)
        }}><ArrowLeftRight size={14} />{s.singleFrame ? tr('单帧') : tr('时序')}</button
      >
    {/if}
    <button
      class="mini"
      class:selected={s.curves}
      aria-pressed={s.curves}
      aria-label={tr("详细曲线")}
      title={tr("切换详细曲线")}
      onclick={() => {
        s.curves = !s.curves
        hover = null
        s.chart(true)
      }}><ChartNoAxesCombined size={15} />{tr("曲线")}</button
    >
    {#if s.curves}
      <button
        class="mini"
        class:selected={s.smooth}
        aria-pressed={s.smooth}
        title={tr("按时间平滑表情趋势，同一轨迹短暂丢失后可插值。关闭查看原始分数")}
        onclick={() => {
          s.smooth = !s.smooth
          s.chart(true)
        }}>{s.smooth ? tr('平滑中') : tr('平滑')}</button
      >{/if}
    {#if visual && s.asset?.kind === 'video' && s.asset.path && (!s.running || s.liveFile)}
      <button
        class="mini"
        class:selected={s.selectingRegion || !!s.item?.request.visual_region}
        aria-pressed={s.selectingRegion}
        title={tr("在视频画面上框选人脸检测范围")}
        disabled={s.seeking}
        onclick={() => (s.selectingRegion = !s.selectingRegion)}><ScanLine size={15} />{tr("选区")}</button
      >
    {/if}
    <span class="divider"></span>
    <button
      class="icon small"
      title={tr("缩小")}
      aria-label={tr("缩小")}
      disabled={s.zoom <= 1}
      onclick={() => s.setZoom(s.zoom / 1.6)}><ZoomOut size={16} /></button
    >
    <button class="ratio time" title={tr("查看全程")} onclick={() => s.setZoom(1)}
      >{s.zoom.toFixed(s.zoom > 10 ? 0 : 1)}×</button
    >
    <button class="icon small" title={tr("放大")} aria-label={tr("放大")} onclick={() => s.setZoom(s.zoom * 1.6)}
      ><ZoomIn size={16} /></button
    >
    <button
      class="icon small"
      title={tr("隐藏时间轴")}
      aria-label={tr("隐藏时间轴")}
      onclick={() => (s.showTimeline = false)}><ChevronDown size={16} /></button
    >
  </div>
  <div class="plots" class:split>
    {#if split}
      <div class="distribution" bind:clientWidth={chartWidth}>
        {#if s.markerDrop && s.markerDrop.at_ms >= s.start && s.markerDrop.at_ms <= s.start + s.span}
          {#key s.markerDrop}<MarkerDrop x={mixX(s.markerDrop.at_ms)} y={laneTop} />{/key}
        {/if}
        <canvas class="base" bind:this={chart}></canvas>
        <canvas
          class="mix-cursor"
          role="slider"
          aria-label={tr("表情变化")}
          aria-valuenow={s.position}
          aria-valuemin={0}
          aria-valuemax={s.duration}
          aria-valuetext={ranked.length
            ? formatTime(chartTime) + ' ' + zh(ranked[0].key) + ' ' + ranked[0].percent + '%'
            : formatTime(chartTime)}
          tabindex="0"
          bind:this={chartCursor}
          {...interactions}
        ></canvas>
        <div class="legend">
          <strong>{tr("表情分数")}</strong>
          {#each legend as row}
            <span>
              <i style:background={expressionColors[row.key] ?? '#dbe1e9'}></i>
              {row.key === 'other' ? tr('其他') : zh(row.key)}
              <b>{row.percent == null ? '' : row.percent + '%'}</b>
            </span>
          {/each}
        </div>
        {#if hover?.mix && !drag}
          <div
            class="mix-tip time"
            style:left={Math.max(
              0,
              Math.min(chartWidth - 222, hover.x + 235 > chartWidth ? hover.x - 234 : hover.x + 12),
            ) + 'px'}
            style:top={Math.max(0, Math.min(height - 120, hover.y - 55)) + 'px'}
          >
            <strong
              >{formatTime(hover.ms)}{at?.estimated ? tr('　含短时插值') : !at ? tr('　暂无表情数据') : ''}</strong
            >
            {#each ranked as row}
              <span
                ><i style:background={expressionColors[row.key]}></i>{zh(row.key)} <b>{row.percent}%</b></span
              >
            {/each}
          </div>
        {/if}
      </div>
    {/if}
    <div class="lanes" bind:clientWidth={width} bind:clientHeight={height}>
      {#if s.markerDrop && s.markerDrop.at_ms >= s.start && s.markerDrop.at_ms <= s.start + s.span}
        {#key s.markerDrop}<MarkerDrop x={xAt(s.markerDrop.at_ms)} y={laneTop} />{/key}
      {/if}
      <canvas class="base" bind:this={canvas}></canvas>
      <canvas
        class="interactive"
        role="slider"
        aria-label={tr("移动播放头")}
        aria-valuenow={s.position}
        aria-valuemin={0}
        aria-valuemax={s.duration}
        aria-valuetext={formatTime(s.position)}
        tabindex="0"
        bind:this={overlay}
        {...interactions}
      ></canvas>
      {#if showMap}<span class="whole">{tr("已解析")}</span>{/if}
      {#each tracks as track, i}
        <div class="lane-label" style:height={rowH + 'px'} style:top={laneTop + rowH * i + 'px'}>
          {#if track === 'faceBand'}{tr("表情")}
          {:else if track === 'speechBand'}{tr("声音")}
          {:else if track === 'moments'}{tr("变化")}
          {:else if track === 'body'}
            <button
              class="body-link"
              aria-label={tr("查看肢体动作记录")}
              title={tr("查看肢体动作记录")}
              onclick={() => showActions()}
            >
              {s.curves ? tr('肢体动作') : tr('肢体')}{#if gestures.length}<span>{gestures.length}</span>{/if}
            </button>
          {:else if track === 'expression'}
            <select class="curve" aria-label={tr("表情曲线")} bind:value={s.metric} onchange={() => s.chart(true)}>
              {#each metrics as m}<option value={m}>{zh(m)}</option>{/each}
            </select>
          {:else if track === 'au'}
            <select
              class="curve"
              aria-label={tr("动作单元曲线")}
              title={tr(unitHints[s.au])}
              bind:value={s.au}
              onchange={() => {
                hideUnit()
                s.chart(true)
              }}
              onblur={hideUnit}
              onkeydown={(e) => {
                if (e.key === 'Escape') hideUnit()
              }}
            >
              {#each units as u}<option
                  value={u}
                  aria-label={u + ' ' + tr(unitHints[u])}
                  onpointerenter={(e) => explainUnit(e.currentTarget)}
                  onpointerleave={hideUnit}
                  onfocus={(e) => explainUnit(e.currentTarget)}
                  onblur={hideUnit}>{u}</option
                >{/each}
            </select>
          {:else if track === 'vad'}{tr("语音活动")}
          {:else if track === 'pitch' || track === 'energy'}
            <select class="curve" aria-label={tr("声音曲线")} bind:value={soundMetric}>
              <option value="energy">{tr("能量 dBFS")}</option>
              <option value="pitch">{tr("音高 Hz")}</option>
            </select>
          {:else}{tr("事件")}{/if}
        </div>
      {/each}
      {#if hover && !hover.mix && !drag}
        <div
          class="tip time"
          style:left={Math.max(
            0,
            Math.min(width - (hover.body ? 360 : 298), Math.max(left + 10, hover.x - 48)),
          ) + 'px'}
          class:body-tip={!!hover.body}
          style:top={Math.max(0, hover.y - 36) + 'px'}
        >
          {#if !hover.body}{formatTime(hover.ms)}{/if}
          {valueAt(hover)}
        </div>
      {/if}
    </div>
  </div>
  <MarkerMenu bind:this={markerMenu} />
  <div id="range-tools" popover="auto" bind:this={rangeTools} role="group" aria-label={tr("分析选区")}>
    {#if visual}<button onclick={() => analyze('behavior')}><ScanFace size={16} />{tr("行为对照")}</button>{/if}
    {#if s.canCompare}<button onclick={() => analyze('contrast')}><AudioLines size={16} />{tr("声画对照")}</button
      >{/if}
    {#if audio || visual}<button onclick={() => analyze('study')}
        ><BookOpenCheck size={16} />{tr("转到测谎模式")}</button
      >{/if}
    <button onclick={() => analyze('cloud')}><Cloud size={16} />{tr("情绪分析")}</button>
  </div>
  <div class="unit-tip" bind:this={unitTip} role="tooltip" popover="manual"></div>
</section>

<style>
  #range-tools,
  .unit-tip {
    position: fixed;
    inset: auto;
    margin: 0;
    border-radius: 13px;
    box-shadow: 0 8px 30px #10203524;
  }
  #range-tools {
    background: var(--glass-tint);
    color: var(--ink);
    padding: 5px;
    border: 1px solid var(--line);
  }
  #range-tools button {
    display: flex;
    width: 100%;
    font-size: 14px;
    justify-content: flex-start;
    border-radius: 8px;
    padding: 10px 14px;
  }
  #range-tools button:hover {
    background: var(--soft);
  }
  .unit-tip {
    font-size: 13px;
    line-height: 1.5;
    border: 0;
    padding: 7px 11px;
    border-radius: 9px;
    color: white;
    background: #12161df2;
    pointer-events: none;
    max-width: 240px;
  }
  .timeline {
    --picker-area: block-start span-inline-end;
    --picker-height: 248px;
    --chevron-inset: 8px;
    display: flex;
    flex-direction: column;
    min-height: 0;
    border: 1px solid var(--line);
    border-radius: 16px;
    background: white;
    padding: 8px 16px 10px;
    overflow: hidden;
  }
  .toolbar {
    display: flex;
    align-items: center;
    gap: 5px;
    min-height: 38px;
    overflow-x: auto;
    scrollbar-width: thin;
    margin-bottom: 6px;
  }
  .toolbar h3 {
    margin-right: 10px;
    white-space: nowrap;
  }
  .toolbar :is(button, select) {
    flex-shrink: 0;
  }
  .toolbar .mini {
    height: 29px;
    font-size: 12px;
    gap: 5px;
    color: var(--slate);
    padding: 0 9px;
  }
  .mini:hover,
  .mini.selected,
  .ratio:hover {
    background: var(--soft);
    color: var(--ink);
  }
  .toolbar .follow.selected {
    color: var(--control, var(--visual));
    background: var(--accent-soft);
  }
  .ratio {
    font-size: 12px;
    min-width: 40px;
    padding: 5px;
    color: var(--slate);
  }
  .pill {
    font-size: 12px;
    border-radius: 99px;
    padding: 3px 7px;
  }
  .subject {
    max-width: 148px;
  }
  .scope {
    background: var(--accent-soft);
    color: var(--control, var(--visual));
    font-weight: 600;
  }
  .scope:hover {
    text-decoration: underline;
  }
  .plots {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    flex: 1;
    min-height: 0;
  }
  .plots.split {
    grid-template-columns: minmax(0, 46fr) minmax(0, 54fr);
    gap: clamp(20px, 1.6vw, 36px);
  }
  .lanes,
  .distribution {
    position: relative;
    min-height: 0;
    min-width: 0;
    font-size: 12px;
  }
  .distribution:after {
    content: '';
    position: absolute;
    top: 0;
    bottom: 0;
    right: clamp(-15px, -0.65vw, -7px);
    width: 1px;
    background: var(--line);
  }
  .legend,
  .mix-tip {
    position: absolute;
    pointer-events: none;
    font-variant-numeric: tabular-nums;
  }
  .legend {
    display: flex;
    align-items: center;
    height: 22px;
    gap: 14px;
    color: var(--slate);
    white-space: nowrap;
  }
  .legend strong {
    color: var(--ink);
    font-size: 13px;
    font-weight: 600;
    margin-right: 4px;
  }
  .legend span,
  .mix-tip span {
    display: flex;
    align-items: center;
    gap: 5px;
  }
  .legend span {
    display: grid;
    grid-template-columns: 9px 25px 34px;
    gap: 4px;
  }
  .legend span:first-of-type,
  .legend span:first-of-type b {
    color: var(--ink);
    font-weight: 650;
  }
  .legend b,
  .mix-tip b {
    font-weight: 500;
    width: 34px;
  }
  .distribution i {
    width: 9px;
    height: 9px;
    border-radius: 50%;
  }
  .mix-tip {
    background: #12161df2;
    border-radius: 10px;
    box-shadow: 0 5px 18px #151c2a20;
    color: white;
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 3px 16px;
    padding: 8px 12px;
    width: 222px;
  }
  .mix-tip strong {
    grid-column: 1 / -1;
  }
  .mix-tip b {
    margin-left: auto;
    text-align: right;
  }
  canvas {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    touch-action: none;
  }
  .base {
    pointer-events: none;
  }
  .interactive,
  .mix-cursor {
    cursor: crosshair;
  }
  .whole,
  .lane-label {
    position: absolute;
    display: flex;
    align-items: center;
    left: 0;
    width: 86px;
    line-height: 1.2;
    color: var(--slate);
    font-size: 12px;
    pointer-events: none;
  }
  .whole {
    height: 22px;
    color: var(--steel);
  }
  .body-link {
    pointer-events: auto;
    color: var(--success);
    gap: 4px;
    border-radius: 4px;
    max-width: 100%;
    height: 100%;
    font-size: 12px;
  }
  .body-link span {
    font-size: 11px;
    font-variant-numeric: tabular-nums;
  }
  .body-link:hover {
    text-decoration: underline;
  }
  .lane-label select {
    font-size: 12px;
    color: var(--slate);
    pointer-events: auto;
    cursor: pointer;
    padding: 2px 0;
    border: none;
    background: none;
    max-width: 99%;
    margin-left: -3px;
    width: 80px;
  }
  @supports (appearance: base-select) and selector(select::picker(select)) {
    .pill {
      padding-inline: 9px 24px;
    }
    .lane-label select {
      height: min(26px, 100%);
      min-height: 0;
      align-items: center;
      width: 84px;
      padding: 0 18px 0 4px;
      border-radius: 6px;
      font-variant-numeric: tabular-nums;
    }
    .lane-label select:is(:hover, :open) {
      background: var(--soft);
      color: var(--ink);
    }
  }
  :global(html[lang='en']) .lane-label,
  :global(html[lang='en']) .lane-label select {
    width: 108px;
  }
  .tip {
    position: absolute;
    max-width: 282px;
    background: #111d;
    color: white;
    font-size: 12px;
    border-radius: 8px;
    padding: 5px 10px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    pointer-events: none;
  }
  .tip.body-tip {
    max-width: min(100%, 356px);
  }
</style>
