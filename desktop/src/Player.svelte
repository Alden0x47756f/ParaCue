<script lang="ts">
  import { tr } from './i18n.svelte'
  import { onMount, untrack, tick } from 'svelte'
  import { open, confirm } from './prompts.svelte'
  import {
    Play,
    Pause,
    StepBack,
    StepForward,
    Volume2,
    VolumeX,
    Maximize,
    Minimize,
    FileWarning,
    AudioLines,
    LoaderCircle,
    Subtitles,
    ScanFace,
    Scan,
    Radio,
    MousePointer2,
    LockKeyhole,
    Link2,
    RotateCcw,
    PanelRightOpen,
  } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import WebRecovery from './WebRecovery.svelte'
  import MarkerMenu from './MarkerMenu.svelte'
  import MarkerDrop from './MarkerDrop.svelte'
  import AudioFinish from './AudioFinish.svelte'
  import FrameLock from './FrameLock.svelte'
  import VideoSelection from './VideoSelection.svelte'
  import { current, forFace } from './events'
  import { sourceURL, host, rpc, formatTime, mediaTypes, zh, type Asset } from './api'
  let media = $state<HTMLVideoElement>()
  let viewport = $state<HTMLDivElement>()
  let player = $state<HTMLElement>()
  let canvas = $state<HTMLCanvasElement>()
  let preview = $state<HTMLCanvasElement>()
  let width = $state(0),
    height = $state(0)
  let exact = $state('')
  let frameLoading = $state(false)
  let badMedia = $state(false)
  let expanded = $state(false)
  let mediaW = $state(0),
    mediaH = $state(0)
  let requestNumber = 0
  let fakeTime = 0
  let lastFrameAt = 0
  let live = $derived(s.capturing)
  let asset = $derived(s.asset)
  let req = $derived(s.item?.request ?? s.form)
  let isImage = $derived(asset?.kind === 'image')
  let visual = $derived(!!req?.channels.includes('visual') && (!asset || asset.channels.includes('visual')))
  let sound = $derived(!!req?.channels.includes('audio') && (!asset || asset.channels.includes('audio')))
  let track = $derived(req?.source.audio_track ?? 0)
  let compatible = $derived(
    asset?.preview &&
      asset.preview_track === track &&
      req?.channels.every((c) => asset?.preview_channels?.includes(c))
      ? asset.preview
      : '',
  )
  let otherTrack = $derived(sound && track !== 0 && !compatible)
  let source = $derived(compatible || asset?.path || '')
  let noSource = $derived(!source && !live)
  let showVideo = $derived(!live && !isImage && !!source && !otherTrack && !badMedia)
  let showExact = $derived(!!exact && visual && !s.play && !live)
  let pictureSize = $derived([mediaW || asset?.video?.width || 1, mediaH || asset?.video?.height || 1])
  let box = $derived(s.current['face.box'])
  let highlighted = $derived(s.inspection ? s.inspectionFace : s.faceId)
  let caption = $derived(s.caption)
  let inProgress = $derived(asset?.preview_status === 'working')
  let rangeEnd = $derived(
    (s.running || s.followPlayback) && req?.follow_player ? (req.range.to_ms ?? s.duration) : s.duration,
  )
  let muted = $state(false)
  let choosing = $state(false)
  let lockFeedback = $state(false)
  function showLock() {
    lockFeedback = true
  }
  $effect(() => {
    if (!lockFeedback) return
    const timer = setTimeout(() => (lockFeedback = false), 650)
    return () => clearTimeout(timer)
  })
  let scrub = $state<number | null>(null)
  let scrubWidth = $state(0)
  let markerMenu = $state<MarkerMenu>()

  function markOnScrubber(event: MouseEvent) {
    const input = event.currentTarget as HTMLElement
    const bounds = input.getBoundingClientRect()
    // Account for the native thumb's half-width at either endpoint.
    const ratio = (event.clientX - bounds.left - 6) / Math.max(1, bounds.width - 12)
    markerMenu?.open(event, s.duration * ratio)
  }

  function clearExact() {
    if (exact) {
      URL.revokeObjectURL(exact)
      exact = ''
    }
  }
  function end() {
    if (!s.play && s.position === rangeEnd) return
    s.play = false
    s.tick(rangeEnd, true)
  }
  function progress(ms: number) {
    if (!s.playing || scrub !== null) return
    if (ms >= rangeEnd) {
      end()
      return
    }
    s.tick(ms)
  }
  function onLoaded() {
    if (!media) return
    mediaW = media.videoWidth
    mediaH = media.videoHeight
    media.muted = !sound || muted
    media.volume = s.volume
    media.playbackRate = s.speed
    if (s.position) media.currentTime = s.position / 1000
    if (s.playing)
      void media.play().catch(() => {
        s.play = false
      })
  }
  function toggle() {
    if (s.playLocked || inProgress || live || !s.duration) return
    if (s.position >= rangeEnd - 15 || (s.position < (req?.range.from_ms || 0) && req?.follow_player))
      s.seek(req?.range.from_ms ?? 0)
    if (!s.playing) clearExact()
    s.togglePlayback()
  }
  function xy() {
    const [iw, ih] = pictureSize
    const ratio = Math.min(width / iw, height / ih)
    return { left: (width - iw * ratio) / 2, top: (height - ih * ratio) / 2, w: iw * ratio, h: ih * ratio }
  }
  function draw() {
    if (!canvas || width <= 0 || height <= 0) return
    const dpr = window.devicePixelRatio || 1
    const w = Math.round(width * dpr),
      h = Math.round(height * dpr)
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w
      canvas.height = h
    }
    const ctx = canvas.getContext('2d')!
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, width, height)
    if (!visual) {
      const values = s.allView.series.energy || []
      const samples = Math.min(168, Math.floor(width / 4.4))
      const barW = (width * 0.81) / Math.max(1, samples)
      const peaks = new Array(samples).fill(-90)
      for (const [t, v] of values) {
        if (v === null) continue
        const n = Math.min(samples - 1, Math.floor((t / Math.max(1, s.duration)) * samples))
        peaks[n] = Math.max(peaks[n], v)
      }
      if (values.length)
        for (let i = 0; i < samples; i++) {
          const barHeight = Math.max(3, ((peaks[i] + 70) / 70) * height * 0.38)
          ctx.fillStyle = i / samples <= s.position / Math.max(1, s.duration) ? '#a63cea' : '#b6bbce'
          ctx.beginPath()
          ctx.roundRect(
            width * 0.095 + i * barW,
            height / 2 - barHeight / 2,
            Math.max(2, barW * 0.56),
            barHeight,
            2,
          )
          ctx.fill()
        }
      return
    }
    const bb = xy()
    const mesh =
      s.inspection && s.multi
        ? highlighted
          ? current(forFace(s.personRows, highlighted), s.position)['face.mesh']
          : undefined
        : s.current['face.mesh']
    if (s.mesh && mesh?.status === 'ok' && mesh.data.points) {
      ctx.fillStyle = 'rgba(150,255,249,.92)'
      for (const [x, y] of mesh.data.points) {
        ctx.beginPath()
        ctx.arc(bb.left + x * bb.w, bb.top + y * bb.h, 1.12, 0, Math.PI * 2)
        ctx.fill()
      }
    }
    if (s.box || box?.data.candidates || choosing) {
      const coords = s.multi
        ? s.boxes
        : (box?.data.candidates ?? (box?.data.xywh ? [box.data.xywh] : [])).map((rect) => ({
            id: box?.track_id,
            rect,
          }))
      for (const [i, { id, rect }] of coords.entries()) {
        const active = !s.multi || id === highlighted
        const color = active ? '#70fbda' : '#e5e9ff'
        const [x, y, bw, bh] = rect
        const left = bb.left + x * bb.w,
          top = bb.top + y * bb.h
        ctx.strokeStyle = color
        ctx.lineWidth = active ? 1.9 : 1.1
        ctx.shadowColor = 'rgba(0,0,0,.6)'
        ctx.shadowBlur = 2
        ctx.beginPath()
        ctx.roundRect(left, top, bw * bb.w, bh * bb.h, 5)
        ctx.stroke()
        const name = box?.data.candidates ? tr('选择 ') + (i + 1) : id?.toUpperCase()
        if (name) {
          ctx.shadowBlur = 0
          ctx.font = '600 12px "DM Sans Variable","Microsoft YaHei UI"'
          const labelY = Math.max(bb.top, top - 23)
          ctx.fillStyle = color
          ctx.beginPath()
          ctx.roundRect(left, labelY, ctx.measureText(name).width + 13, 21, 5)
          ctx.fill()
          ctx.fillStyle = '#062e26'
          ctx.fillText(name, left + 6, labelY + 15)
        }
      }
    }
  }
  async function pick(e: MouseEvent) {
    if (s.inspection || !visual || !s.item || (!choosing && !box?.data.candidates) || !viewport) return
    const b = viewport.getBoundingClientRect(),
      r = xy()
    const point = [(e.clientX - b.left - r.left) / r.w, (e.clientY - b.top - r.top) / r.h]
    if (point.some((n) => n < 0 || n > 1)) return
    if (s.multi) {
      const hit = s.boxes
        .filter(
          ({ rect: [x, y, w, h] }) =>
            point[0] >= x && point[0] <= x + w && point[1] >= y && point[1] <= y + h,
        )
        .sort((a, b) => a.rect[2] * a.rect[3] - b.rect[2] * b.rect[3])[0]
      if (hit) {
        s.chooseFace(hit.id)
        showLock()
        choosing = false
      }
      return
    }
    choosing = false
    const at = Math.round(s.position)
    if (s.running) {
      await s.control('select', { point, at_ms: at })
      if (!s.error) showLock()
    } else if (asset) {
      const proceed = await confirm(tr('从当前位置跟踪所选人脸，结果会保存到新会话。'), {
        title: tr('跟踪这张脸？'),
        okLabel: tr('重新分析'),
        cancelLabel: tr('取消'),
      })
      if (proceed) {
        const request = JSON.parse(JSON.stringify(s.item.request))
        request.selected_point = point
        if (!isImage) request.range.from_ms = at
        await s.setup(asset, request)
        await s.startFile()
      }
    }
  }
  async function locate(ms: number, direction = 0) {
    if (!asset?.path || isImage || !visual) return
    const id = ++requestNumber
    frameLoading = true
    try {
      const buf = await host<ArrayBuffer>('source_frame', {
        params: { asset_id: asset.asset_id, at_ms: Math.round(ms), direction },
      })
      if (id !== requestNumber || s.play) return
      const at = Number(new DataView(buf).getBigUint64(0, true))
      if (direction && s.running && req?.follow_player && (at < req.range.from_ms || at > rangeEnd)) return
      clearExact()
      exact = URL.createObjectURL(new Blob([buf.slice(8)], { type: 'image/png' }))
      s.frameAvailable = true
      if (direction) {
        s.position = at
        if (media && Number.isFinite(media.duration)) media.currentTime = at / 1000
        if (req?.follow_player) {
          s.seekPlayback(at)
          s.visit(at)
        }
        if (!s.seeking) void s.windowRows(true)
        s.follow()
      }
    } catch (e) {
      if (id === requestNumber) s.fail(e)
    } finally {
      if (id === requestNumber) frameLoading = false
    }
  }
  async function convert() {
    if (!asset || !req) return
    const consent = await confirm(tr('需要先生成一份临时副本才能播放。退出程序后会自动清理。'), {
      title: tr('生成兼容预览？'),
      okLabel: tr('生成预览'),
      cancelLabel: tr('取消'),
    })
    if (!consent) return
    const aid = asset.asset_id
    await s.task(async () => {
      const a = await rpc<Asset>('preview', {
        asset_id: aid,
        track,
        consent,
        channels: req?.channels.filter((c) => asset?.channels.includes(c)),
      })
      if (asset?.asset_id === aid) s.asset = a
    })
  }
  async function relink() {
    if (asset?.origin !== 'file') return
    const aid = asset.asset_id
    const path = await open({ multiple: false, filters: [{ name: tr('媒体文件'), extensions: mediaTypes }] })
    if (!path || asset?.asset_id !== aid) return
    await s.task(async () => {
      const result = await rpc<Asset>('relink', { asset_id: aid, path })
      if (asset?.asset_id !== aid) return
      s.asset = result
      badMedia = false
    })
  }
  function toggleMesh() {
    s.toggleMesh()
  }
  async function full() {
    if (document.fullscreenElement) await document.exitFullscreen()
    else if (player) await player.requestFullscreen()
  }
  $effect(() => {
    const node = media,
      playing = s.playing,
      volume = s.volume,
      rate = s.speed,
      mute = muted || !sound
    if (!node) return
    node.muted = mute
    node.volume = volume
    node.playbackRate = rate
    if (!playing) node.pause()
    else if (node.readyState > 0 && node.paused)
      void node.play().catch((e) => {
        if (e.name !== 'AbortError') s.play = false
      })
  })
  $effect(() => {
    const path = source
    untrack(() => {
      badMedia = false
      clearExact()
      mediaW = mediaH = 0
      requestNumber++
      if (!path) s.frameAvailable = false
    })
  })
  $effect(() => {
    const target = s.seekTo
    untrack(() => {
      if (media && media.readyState > 0) media.currentTime = target.ms / 1000
      if (visual && !isImage && asset?.path && (target.step || target.accuracy || badMedia))
        void locate(target.ms, target.step)
      else {
        requestNumber++
        clearExact()
        frameLoading = false
      }
    })
  })
  $effect(() => {
    draw()
  })
  $effect(() => {
    if (!inProgress || !asset) return
    const id = asset.asset_id
    const timer = setInterval(async () => {
      try {
        const a = await rpc<Asset>('asset', { asset_id: id })
        if (asset?.asset_id === id) {
          s.asset = a
          if (a.preview_error) s.fail(a.preview_error)
        }
      } catch (e) {
        s.fail(e)
      }
    }, 500)
    return () => clearInterval(timer)
  })
  $effect(() => {
    const node = media
    if (!node || !visual || !node.requestVideoFrameCallback) return
    let handle = 0
    const update = (now: number, meta: VideoFrameCallbackMetadata) => {
      lastFrameAt = now
      if (!node.seeking) progress(meta.mediaTime * 1000)
      handle = node.requestVideoFrameCallback(update)
    }
    handle = node.requestVideoFrameCallback(update)
    return () => node.cancelVideoFrameCallback(handle)
  })
  $effect(() => {
    if (!live || !s.item || !visual || !preview || s.inspectOnly || s.compact) return
    const session = s.item.id
    let fetching = false
    const timer = setInterval(async () => {
      if (fetching || !preview) return
      fetching = true
      try {
        const raw = await host<ArrayBuffer>('source_frame', { params: { id: session } })
        if (raw.byteLength <= 8 || !preview || session !== s.item?.id) return
        const v = new DataView(raw)
        const w = v.getUint32(0, true),
          h = v.getUint32(4, true)
        if (!w || !h || raw.byteLength !== 8 + 4 * w * h) return
        if (w !== mediaW || h !== mediaH) {
          preview.width = w
          preview.height = h
          mediaW = w
          mediaH = h
        }
        preview.getContext('2d')?.putImageData(new ImageData(new Uint8ClampedArray(raw, 8), w, h), 0, 0)
      } catch {
      } finally {
        fetching = false
      }
    }, 80)
    return () => clearInterval(timer)
  })
  onMount(() => {
    const change = () => (expanded = !!document.fullscreenElement)
    document.addEventListener('fullscreenchange', change)
    const timer = setInterval(() => {
      const now = performance.now()
      // A still frame or an audio tail may produce no further video callbacks.
      if (
        s.playing &&
        media &&
        !media.paused &&
        !media.seeking &&
        (!visual || !media.requestVideoFrameCallback || now - lastFrameAt > 150)
      )
        progress(media.currentTime * 1000)
      else if (s.playing && noSource && fakeTime) progress(s.position + (now - fakeTime) * s.speed)
      fakeTime = now
    }, 32)
    return () => {
      clearInterval(timer)
      requestNumber++
      clearExact()
      document.removeEventListener('fullscreenchange', change)
    }
  })
</script>

<section class="player" bind:this={player} class:expanded aria-label={tr("素材播放器")}>
  <div
    class="viewport"
    class:dark={visual}
    class:choosing={!s.inspection && (choosing || !!box?.data.candidates)}
    bind:this={viewport}
    bind:clientWidth={width}
    bind:clientHeight={height}
  >
    {#if isImage && source}
      <img
        src={sourceURL(source)}
        alt={tr("原图")}
        onerror={() => (badMedia = true)}
        onload={(e) => {
          const image = e.currentTarget as HTMLImageElement
          mediaW = image.naturalWidth
          mediaH = image.naturalHeight
        }}
      />
    {:else if showVideo}
      <!-- svelte-ignore a11y_media_has_caption -->
      <video
        class:hidden={!visual || showExact}
        src={sourceURL(source)}
        playsinline
        preload="auto"
        bind:this={media}
        onloadedmetadata={onLoaded}
        onended={end}
        onerror={() => {
          badMedia = true
          s.play = false
          if (visual) void locate(s.position)
        }}
      ></video>
    {:else if live && visual}
      <canvas class="live" class:hidden={s.inspectOnly} bind:this={preview}></canvas>
    {/if}
    {#if showExact}<img src={exact} alt={tr("按原始时间戳解码的画面")} />{/if}
    {#if !visual && !s.allView.series.energy?.length && !badMedia && !noSource}
      <div class="audio-title">
        <AudioLines size={52} strokeWidth={1.35} /><strong>{asset?.name ?? s.item?.name}</strong><small
          >{asset?.audio_tracks?.[track]?.sample_rate
            ? asset.audio_tracks[track].sample_rate / 1000 +
              ' kHz ' +
              asset.audio_tracks[track].codec.toUpperCase()
            : zh(s.item?.kind)}</small
        >
      </div>
    {/if}
    <canvas class="overlay" class:hidden={visual && (noSource || (live && s.inspectOnly))} bind:this={canvas}
    ></canvas>
    {#if !s.inspection && !s.selectingRegion && !noSource && !s.inspectOnly && (choosing || box?.data.candidates)}
      <button class="select-face" aria-label={tr("点击画面选择跟踪对象")} onclick={pick}></button>
    {/if}
    {#if live}
      {#if s.inspectOnly && visual}<div class="fallback">{tr("查看历史读数，实时画面未保存")}</div>{/if}
      <span class="live-tag"
        ><i></i>{s.item?.status === 'capturing'
          ? tr('录制中')
          : s.item?.status === 'paused'
            ? tr('已暂停')
            : tr('实时采集')}</span
      >
      {#if s.inspectOnly}<button
          class="secondary compact return"
          onclick={() => {
            s.returnLive()
          }}>{tr("回到实时")}</button
        >{/if}
    {/if}
    {#if s.captureStopped}<AudioFinish />{/if}
    {#if noSource}
      <div class="fallback">
        {#if asset?.origin === 'web'}
          {#key asset.asset_id}<WebRecovery {asset} />{/key}
        {:else}
          <FileWarning size={30} strokeWidth={1.5} />
          <p>{s.isDevice ? tr('本次只保留了分析结果') : tr('原始素材不可用')}</p>
          {#if asset?.origin === 'file'}<button class="secondary compact" onclick={relink}
              ><Link2 size={14} />{tr("重新关联")}</button
            >{/if}
        {/if}
      </div>
    {:else if inProgress || otherTrack || badMedia}
      <div class="fallback" class:with-frame={showExact}>
        {#if inProgress}
          <LoaderCircle class="spin" size={20} />{tr("正在生成兼容预览")}
          <button
            class="secondary compact"
            onclick={() => s.task(() => rpc('cancel_asset', { asset_id: asset?.asset_id }))}>{tr("取消")}</button
          >
        {:else}
          <span
            >{otherTrack
              ? tr('所选音轨需要兼容预览')
              : isImage
                ? tr('图片无法显示')
                : tr('播放器无法直接播放此格式')}</span
          >
          {#if !isImage}<button class="secondary compact" onclick={convert}>{tr("生成兼容预览")}</button>{/if}
          {#if asset?.origin === 'file'}<button class="secondary compact" onclick={relink}>{tr("重新关联")}</button
            >{/if}
        {/if}
      </div>
    {/if}
    {#if visual && s.item && !noSource && !s.selectingRegion}
      <div class="tools">
        <button
          class="glass"
          class:on={s.box}
          title={tr("人脸框")}
          aria-label={tr("人脸框")}
          aria-pressed={s.box}
          onclick={() => (s.box = !s.box)}><Scan size={16} /></button
        >
        <button
          class="glass"
          class:on={s.mesh}
          title={tr("人脸网格")}
          aria-label={tr("人脸网格")}
          aria-pressed={s.mesh}
          onclick={toggleMesh}><ScanFace size={16} /></button
        >
        {#if !s.inspection}<button
            class="glass"
            class:on={choosing}
            title={s.multi ? tr('点选切换人脸') : tr('点选跟踪对象')}
            aria-label={s.multi ? tr('点选切换人脸') : tr('点选跟踪对象')}
            onclick={() => (choosing = !choosing)}><MousePointer2 size={16} /></button
          >{/if}
        {#if !s.inspection && !s.multi && s.running && s.item.backend?.sface}
          <button
            class="glass on"
            title={s.item.backend.sface.reason ? tr('暂时无法自动找回，点击取消锁定') : tr('取消锁定跟踪对象')}
            aria-label={tr("取消锁定跟踪对象")}
            onclick={() => s.control('unselect')}><LockKeyhole size={16} /></button
          >
        {/if}
      </div>
    {/if}
    {#if !s.inspection && !s.selectingRegion && (box?.data.candidates || choosing) && !noSource}<span
        class="hint">{tr("点击画面中的人脸")}</span
      >{/if}
    {#if visual && asset?.kind === 'video' && !noSource && !s.inspection}
      <VideoSelection frame={xy()} />
    {/if}
    {#if lockFeedback && !s.selectingRegion && s.box}
      {@const faceRect = s.multi ? s.boxes.find((row) => row.id === highlighted)?.rect : box?.data.xywh}
      {@const bounds = xy()}
      {#if faceRect}
        <div
          class="lock-feedback"
          style:left={bounds.left + 'px'}
          style:top={bounds.top + 'px'}
          style:width={bounds.w + 'px'}
          style:height={bounds.h + 'px'}
        >
          <FrameLock rect={faceRect} />
        </div>
      {/if}
    {/if}
    {#if s.subtitles && sound && caption && !s.selectingRegion}<div class="caption">
        <span>{caption}</span>
      </div>{/if}
    {#if frameLoading}<span class="loading"><LoaderCircle class="spin" size={16} /></span>{/if}
  </div>
  {#if !isImage}
    <div class="transport">
      {#if !live}
        <div
          class="scrubber"
          role="presentation"
          bind:clientWidth={scrubWidth}
          oncontextmenu={markOnScrubber}
        >
          {#if s.markerDrop}
            {#key s.markerDrop}<MarkerDrop
                x={6 + ((scrubWidth - 12) * s.markerDrop.at_ms) / Math.max(1, s.duration)}
                y={9}
              />{/key}
          {/if}
          <input
            class="scrub"
            type="range"
            min="0"
            max={s.duration || 1}
            step="1"
            value={scrub ?? s.position}
            aria-label={tr("播放位置")}
            disabled={s.playLocked && !s.seeking && s.item?.status !== 'paused'}
            style={'--fill:' + ((scrub ?? s.position) / Math.max(1, s.duration)) * 100 + '%'}
            oninput={(e) => (scrub = Number(e.currentTarget.value))}
            onchange={(e) => {
              s.seek(Number(e.currentTarget.value))
              scrub = null
            }}
          />
          {#each s.overview.marker_times ?? [] as stamp}
            <i class="marker" style:left={`calc(6px + (100% - 12px) * ${stamp / Math.max(1, s.duration)})`}
            ></i>
          {/each}
        </div>
        <MarkerMenu bind:this={markerMenu} />
      {/if}
      <div class="controls">
        {#if live}
          <span class="time">{formatTime(s.position)}</span>
        {:else}
          <button
            class="icon playing"
            title={s.playLocked
              ? s.item?.status === 'paused'
                ? tr('请先恢复分析')
                : tr('正在准备播放')
              : tr('播放或暂停（空格）')}
            aria-label={s.buffering ? tr('立即播放') : s.playbackRequested ? tr('暂停播放') : tr('播放')}
            disabled={s.playLocked || !s.duration || inProgress || otherTrack || badMedia}
            onclick={toggle}
          >
            {#if s.playbackRequested}<Pause size={16} fill="currentColor" />{:else}<Play
                size={16}
                fill="currentColor"
              />{/if}
          </button>
          {#if visual && source}
            <button
              class="icon small"
              title={tr("上一帧（←）")}
              aria-label={tr("上一帧")}
              disabled={frameLoading || s.playLocked}
              onclick={() => s.seek(s.position, -1)}><StepBack size={17} /></button
            >
            <button
              class="icon small"
              title={tr("下一帧（→）")}
              aria-label={tr("下一帧")}
              disabled={frameLoading || s.playLocked}
              onclick={() => s.seek(s.position, 1)}><StepForward size={17} /></button
            >
          {/if}
          <span class="time"
            >{formatTime(scrub ?? s.position)}
            <span class="muted"> / {formatTime(s.duration, false)}</span></span
          >
        {/if}
        <span class="spacer"></span>
        {#if sound && req?.modules.includes('speech.text')}<button
            class="icon small"
            class:selected={s.subtitles}
            aria-pressed={s.subtitles}
            title={tr("字幕")}
            aria-label={tr("字幕")}
            onclick={() => (s.subtitles = !s.subtitles)}><Subtitles size={18} /></button
          >{/if}
        {#if sound && !live && source}
          <button class="icon small" aria-label={tr("静音")} title={tr("静音")} onclick={() => (muted = !muted)}>
            {#if muted || s.volume === 0}<VolumeX size={17} />{:else}<Volume2 size={17} />{/if}
          </button>
          <input
            class="volume"
            aria-label={tr("音量")}
            type="range"
            min="0"
            max="1"
            step=".01"
            bind:value={s.volume}
            oninput={() => (muted = false)}
          />
        {/if}
        {#if !live}
          <select class="speed" bind:value={s.speed} title={tr("播放速度")} aria-label={tr("播放速度")}>
            {#each [0.25, 0.5, 0.75, 1, 1.25, 1.5, 2] as speed}<option value={speed}>{speed}×</option>{/each}
          </select>
        {/if}
        <button class="icon small" aria-label={tr("全屏")} title={tr("全屏")} onclick={full}
          >{#if expanded}<Minimize size={16} />{:else}<Maximize size={16} />{/if}</button
        >
      </div>
    </div>
  {/if}
</section>

<style>
  .player {
    position: relative;
    min-width: 0;
    min-height: 0;
    display: flex;
    flex-direction: column;
    background: white;
    border-radius: 16px;
    border: 1px solid var(--line);
    overflow: hidden;
  }
  .player.expanded {
    border: 0;
    border-radius: 0;
  }
  .viewport {
    flex: 1;
    min-height: 0;
    background: var(--surface);
    position: relative;
    display: grid;
    place-items: center;
    overflow: hidden;
    isolation: isolate;
  }
  .viewport.dark {
    background: #111214;
    color: white;
  }
  .viewport img,
  .viewport video,
  .live,
  .overlay {
    display: block;
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: contain;
    pointer-events: none;
  }
  .viewport .hidden {
    visibility: hidden;
  }
  .overlay {
    z-index: 1;
  }
  .select-face {
    position: absolute;
    inset: 0;
    cursor: crosshair;
    z-index: 2;
    border-radius: 0;
  }
  .tools {
    position: absolute;
    right: 12px;
    top: 12px;
    display: flex;
    gap: 6px;
    z-index: 3;
  }
  .glass {
    height: 30px;
    width: 30px;
    display: grid;
    place-items: center;
    background: #1119;
    color: #fffc;
    backdrop-filter: blur(10px);
  }
  .glass.on {
    background: #fff;
    color: #141415;
  }
  .glass:hover {
    outline: 1px solid white;
  }
  .hint,
  .live-tag,
  .loading {
    position: absolute;
    padding: 5px 12px;
    background: #111a;
    color: white;
    border-radius: 999px;
    font-size: 12px;
    top: 14px;
    left: 50%;
    transform: translateX(-50%);
    z-index: 2;
    pointer-events: none;
  }
  .live-tag {
    left: 14px;
    transform: none;
  }
  .live-tag {
    display: flex;
    align-items: center;
    gap: 7px;
  }
  .live-tag i {
    background: #ff6248;
    border-radius: 50%;
    width: 7px;
    height: 7px;
  }
  .return {
    position: absolute;
    right: 14px;
    bottom: 14px;
    z-index: 3;
    color: var(--ink);
  }
  .caption {
    position: absolute;
    bottom: 3%;
    text-align: center;
    max-width: min(88%, 32em);
    overflow-wrap: anywhere;
    text-wrap: balance;
    z-index: 3;
    pointer-events: none;
    font-size: clamp(15px, 1.38vw, 23px);
    line-height: 1.8;
  }
  .caption span {
    color: white;
    background: #080b0dc9;
    box-decoration-break: clone;
    padding: 3px 10px;
    border-radius: 5px;
  }
  .transport {
    padding: 13px 14px 10px;
    display: flex;
    flex-direction: column;
    gap: 10px;
    flex-shrink: 0;
  }
  .scrubber {
    position: relative;
    display: flex;
    align-items: center;
    height: 18px;
    margin: -7px 0;
  }
  .lock-feedback {
    position: absolute;
    pointer-events: none;
    overflow: hidden;
    z-index: 3;
  }
  .scrub:disabled {
    pointer-events: none;
  }
  .marker {
    pointer-events: none;
    position: absolute;
    width: 2px;
    height: 10px;
    background: #e35138;
    transform: translateX(-1px);
  }
  .scrub {
    appearance: none;
    background: transparent;
    width: 100%;
    height: 18px;
    margin: 0;
  }
  .scrub::-webkit-slider-runnable-track {
    background: linear-gradient(90deg, #101112 var(--fill), #e7e9ef var(--fill));
    height: 4px;
    border-radius: 9px;
  }
  .scrub::-webkit-slider-thumb {
    -webkit-appearance: none;
    margin-top: -4px;
    height: 12px;
    width: 12px;
    background: var(--ink);
    border: 2px solid white;
    box-shadow: 0 0 0 1px #15171b35;
    border-radius: 50%;
  }
  .controls {
    display: flex;
    align-items: center;
    gap: 3px;
  }
  .controls .playing {
    color: white;
    background: var(--ink);
    height: 34px;
    width: 34px;
    margin-right: 3px;
  }
  .controls .playing:disabled {
    background: #a0a5ae;
    opacity: 1;
    cursor: default;
  }
  .controls .playing:hover:enabled {
    background: #303034;
  }
  .controls .time {
    font-size: 13px;
    margin-left: 8px;
  }
  .speed {
    font-weight: 550;
    font-size: 13px;
    appearance: none;
    cursor: pointer;
    background: transparent;
    text-align: center;
    border: none;
    padding: 5px 7px;
  }
  @supports (appearance: base-select) and selector(select::picker(select)) {
    .speed {
      appearance: base-select;
      width: 56px;
      justify-content: center;
    }
    .speed::picker-icon {
      display: none;
    }
  }
  .speed:hover {
    background: var(--surface);
  }
  .volume {
    width: 62px;
    height: 4px;
    margin-right: 4px;
  }
  .audio-title,
  .fallback {
    position: absolute;
    inset: 0;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    text-align: center;
    gap: 12px;
    padding: 18px;
    color: var(--slate);
  }
  .audio-title strong {
    font-size: 17px;
    color: var(--ink);
    overflow-wrap: anywhere;
  }
  .audio-title small {
    color: var(--steel);
  }
  .fallback {
    z-index: 3;
    color: inherit;
  }
  .with-frame {
    inset: auto 10px 10px 10px;
    flex-direction: row;
    background: #1119;
    border-radius: 10px;
    padding: 8px;
    font-size: 12px;
  }
  .fallback button {
    color: var(--ink);
  }
  @media (max-width: 1100px) {
    .volume {
      display: none;
    }
    .controls .time {
      font-size: 12px;
      margin-left: 2px;
    }
    .controls {
      gap: 1px;
    }
  }
</style>
