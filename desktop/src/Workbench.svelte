<script lang="ts">
  import { tr } from './i18n.svelte'
  import RollingNumber from './RollingNumber.svelte'
  import {
    PictureInPicture2,
    PanelRightOpen,
    PanelRightClose,
    Download,
    Cloud,
    ScanFace,
    Play,
    Pause,
    Square,
    X,
    ChartSpline,
    LoaderCircle,
    ArrowLeft,
    Info,
    ChevronDown,
    SlidersHorizontal,
    AudioLines,
  } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import { completion, zh, percent, formatTime, bytes } from './api'
  import Player from './Player.svelte'
  import ReanalyzeButton from './ReanalyzeButton.svelte'
  import Setup from './Setup.svelte'
  import Readout from './Readout.svelte'
  import Timeline from './Timeline.svelte'
  import StudyPage from './StudyPage.svelte'
  let container = $state<HTMLDivElement>()
  let sidebar = $state(352),
    bottom = $state(29)
  let tools = $state<HTMLElement>()
  function openTool(name: 'cloud' | 'study' | 'behavior' | 'contrast' | 'diagnostics', fromTimeline = false) {
    tools?.hidePopover()
    if (name === 'study') return s.inspect()
    s.contrastTurn = undefined
    s.fromTimeline = fromTimeline
    if (name === 'cloud' && s.selection) s.reportPage = 'review'
    if (name !== 'diagnostics') s.play = false
    s.dialog = name
  }
  let sideDragging = $state(false),
    bottomDragging = $state(false)
  let item = $derived(s.item)
  let src = $derived(s.asset)
  let form = $derived(s.form)
  let visible = $derived(!!item && !s.inspection && item.kind !== 'image' && s.showTimeline)
  $effect(() => {
    const next = !s.inspection && s.visibleTrack
    if (!next || next === s.overview.face_track) return
    // Changing the chart is relatively expensive. Ignore transient detections.
    const timer = setTimeout(() => {
      if (s.visibleTrack === next && s.overview.face_track !== next) s.chart(true)
    }, 90)
    return () => clearTimeout(timer)
  })
  let req = $derived(item?.request ?? form)
  let percentDone = $derived(item ? completion(item) : 0)
  let remaining = $derived(
    item && item.speed && item.duration_ms
      ? ((item.request.range.to_ms ?? item.duration_ms) - item.progress_ms) / item.speed
      : 0,
  )
  function adjust(e: PointerEvent) {
    if (!container) return
    const bb = container.getBoundingClientRect()
    if (sideDragging) sidebar = Math.max(278, Math.min(bb.width * 0.46, bb.right - e.clientX))
    if (bottomDragging) bottom = Math.max(22, Math.min(58, ((bb.bottom - e.clientY) / bb.height) * 100))
  }
</script>

{#if item || src}
  <main class="work">
    <div class="strip">
      <button class="icon back" title={tr("返回工作台")} aria-label={tr("返回工作台")} onclick={() => s.navigate('home')}
        ><ArrowLeft size={18} /></button
      >
      {#if item && item.kind !== 'image'}
        <nav class="work-modes" aria-label={tr("分析页面")}>
          <button aria-pressed={!s.inspection} onclick={() => s.leaveInspection()}>{tr("情绪分析")}</button>
          <button
            aria-pressed={!!s.inspection}
            onclick={() => {
              if (!s.inspection) s.inspect()
            }}>{tr("测谎模式")}<small>Beta</small></button
          >
        </nav>
      {/if}
      <div class="file">
        <h2 class="ellipsis" title={src?.name ?? item?.name}>{src?.name ?? item?.name}</h2>
        <span class="meta ellipsis"
          >{zh(src?.kind || item?.kind)}{#if src?.video}
            {' '}{src.video.width} × {src.video.height}{#if src.video.fps}
              {' '}{Number(src.video.fps.toFixed(2))} fps{/if}{/if}{#if src?.duration_ms}
            {' '}{formatTime(src.duration_ms, false)}{/if}{#if src?.size_bytes}
            {' '}{bytes(src.size_bytes)}{/if}</span
        >
      </div>
      <span class="spacer"></span>
      {#if item}
        {#if s.running}
          {#if item.ending || (item.status !== 'paused' && (s.ahead || !item.request.follow_player || item.status !== 'running'))}
            <div class="running-info">
              <span class="row"
                >{#if item.status === 'preparing' || item.status === 'queued'}<LoaderCircle
                    class="spin"
                    size={15}
                  />{/if}
                {item.ending
                  ? tr('正在结束')
                  : s.ahead && item.status === 'running'
                    ? s.buffering
                      ? tr('预解析中')
                      : s.pendingFrame
                        ? tr('等待解析，已到')
                        : tr('已解析至')
                    : zh(item.status)}
                {#if s.ahead && item.status === 'running'}{formatTime(item.progress_ms, false)}
                {:else if item.duration_ms && item.request.mode === 'batch'}<RollingNumber
                    value={percent(percentDone)}
                  />
                {:else if item.status === 'running'}
                  {' '}{formatTime(item.progress_ms, false)}{/if}</span
              >
              {#if item.duration_ms && item.request.mode === 'batch'}<div class="track">
                  <i style:width={percent(percentDone)}></i>
                </div>{/if}
            </div>
          {/if}
          {#if !item.ending}
            {#if s.capturing}<button
                class="icon small"
                title={tr("置顶小窗")}
                aria-label={tr("置顶小窗")}
                onclick={() => s.setCompact(true)}><PictureInPicture2 size={18} /></button
              >{/if}
            <button
              class="secondary compact"
              onclick={() => s.control(item?.status === 'paused' ? 'resume' : 'pause')}
            >
              {#if item.status === 'paused'}<Play size={14} />{tr("恢复")}{:else}<Pause size={14} />{tr("暂停")}{/if}
            </button>
            {#if s.isRealtime}<button class="primary compact" onclick={() => s.control('finish')}
                ><Square size={13} fill="currentColor" />{tr("结束")}</button
              >
            {:else}<button
                class="icon small"
                onclick={() => s.control('cancel')}
                aria-label={tr("取消分析")}
                title={tr("取消分析")}><X size={16} /></button
              >{/if}
          {/if}
        {:else if src?.path && !s.inspection}
          {#key item.id}
            <ReanalyzeButton
              status={zh(item.status)}
              onclick={() => {
                if (src?.path && item && !s.running) void s.setup(src, item.request)
              }}
            />
          {/key}
        {:else}
          <span class="badge">{zh(item.status)}</span>
        {/if}
        {#if !s.inspection}
          <button class="secondary compact tools" popovertarget="analysis-tools" aria-label={tr("分析工具")}>
            <SlidersHorizontal size={15} />{tr("分析工具")}<ChevronDown size={13} />
          </button>
          <div id="analysis-tools" bind:this={tools} popover="auto">
            {#if item.kind !== 'image'}
              {#if item.request.channels.includes('visual')}
                <button disabled={!item.watermark_seq} onclick={() => openTool('behavior')}
                  ><ScanFace size={16} />{tr("行为对照")}</button
                >
              {/if}
              {#if s.canCompare}
                <button onclick={() => openTool('contrast')}><AudioLines size={16} />{tr("声画对照")}</button>
              {/if}
              <button
                aria-label={tr("大模型情绪分析")}
                disabled={!item.watermark_seq && !item.model_run}
                onclick={() => openTool('cloud')}
              >
                <Cloud size={16} />{tr("情绪分析")}
              </button>
              <hr />
            {/if}
            <button onclick={() => openTool('diagnostics')}><Info size={16} />{tr("分析详情")}</button>
          </div>
          <button
            class="icon small"
            aria-label={tr("导出")}
            title={tr("导出")}
            disabled={!item.watermark_seq}
            onclick={() => (s.dialog = 'export')}
          >
            <Download size={17} />
          </button>
          {#if !s.showTimeline && item.kind !== 'image'}<button
              class="icon small"
              title={tr("显示时间轴")}
              aria-label={tr("显示时间轴")}
              onclick={() => (s.showTimeline = true)}><ChartSpline size={17} /></button
            >{/if}
          <button
            class="icon small"
            title={s.showPanel ? tr('收起侧栏') : tr('显示侧栏')}
            aria-label={tr("切换侧栏")}
            aria-expanded={s.showPanel}
            onclick={() => (s.showPanel = !s.showPanel)}
            >{#if s.showPanel}<PanelRightClose size={17} />{:else}<PanelRightOpen size={17} />{/if}</button
          >
        {/if}
      {/if}
    </div>
    <div
      class="layout"
      bind:this={container}
      class:adjusting={sideDragging || bottomDragging}
      style:grid-template-rows={visible
        ? 'minmax(0,1fr) 12px minmax(' +
          (s.curves ? '208' : '172') +
          'px,' +
          (s.curves ? Math.max(35, bottom) : bottom) +
          '%)'
        : 'minmax(0,1fr)'}
    >
      <div
        class="upper"
        class:withPanel={!!item && !s.inspection}
        class:folded={!!item && !s.showPanel}
        style:--rail-width="92px"
        style:--panel-width={sidebar + 'px'}
        class:investigating={!!s.inspection}
        style:grid-template-columns={s.inspection
          ? 'minmax(0,1fr) clamp(414px,42%,650px)'
          : item || form
            ? 'minmax(0,1fr) 12px ' + (item && !s.showPanel ? 'var(--rail-width)' : 'var(--panel-width)')
            : 'minmax(0,1fr)'}
      >
        {#key item?.id ?? src?.asset_id}<Player />{/key}
        {#if s.inspection}
          {#key s.inspection}<StudyPage entry={s.inspection} />{/key}
        {:else if item || form}
          <button
            class="split side"
            disabled={!!item && !s.showPanel}
            title={tr("拖动调整侧栏宽度")}
            aria-label={tr("调整侧栏宽度")}
            onpointerdown={(e) => {
              e.currentTarget.setPointerCapture(e.pointerId)
              sideDragging = true
            }}
            onpointermove={adjust}
            onpointerup={() => (sideDragging = false)}
            onpointercancel={() => (sideDragging = false)}
            ondblclick={() => (sidebar = 352)}
          ></button>
          <aside>
            {#if item}{#key item.id}<Readout />{/key}
            {:else if form && src}{#key src.asset_id}<Setup />{/key}{/if}
          </aside>
        {/if}
      </div>
      {#if visible}
        <button
          class="split horiz"
          title={tr("拖动调整时间轴高度")}
          aria-label={tr("调整时间轴高度")}
          onpointerdown={(e) => {
            e.currentTarget.setPointerCapture(e.pointerId)
            bottomDragging = true
          }}
          onpointermove={adjust}
          onpointerup={() => (bottomDragging = false)}
          onpointercancel={() => (bottomDragging = false)}
          ondblclick={() => (bottom = s.curves ? 35 : 29)}
        ></button>
        <Timeline openTool={(name) => openTool(name, true)} />
      {/if}
    </div>
    {#if s.running || item?.recording_stopped || item?.paused_reason}
      <footer>
        {#if item}
          {#if item.paused_reason === 'recording_slow'}<span class="risk"
              >{tr("录制跟不上输入，已暂停并标记缺口。请降低负载后恢复。")}</span
            >{/if}
          {#if item.recording_stopped === 'cache_full'}<span class="risk"
              >{tr("暂存空间不足，已停止录制并保留已录片段的分析结果。")}</span
            >{/if}
          {#if item.status === 'capturing' && item.record_bytes}<span>{tr("录制")} {bytes(item.record_bytes)}</span
            >{/if}
          <span>{s.ahead ? tr('同步观看') : zh(item.request.mode)}</span>
          {#if item.backend.pyfeat}<span
              >{item.backend.pyfeat.backend === 'cuda'
                ? 'CUDA'
                : 'CPU'}{#if item.request.mode === 'batch' && item.backend.pyfeat.backend === 'cuda' && item.kind !== 'image' && item.backend.pyfeat.batch_limit}
                {' '}{item.backend.pyfeat.batch_reductions ? tr('已降至 ') : ''}{item.backend.pyfeat.batch_limit} {tr("帧/批")}{:else}
                {' '}Py-Feat{/if}</span
            >{/if}
          {#if req?.channels.includes('visual') && item.kind !== 'image' && item.vision_hz}<span
              >{item.vision_hz.toFixed(1)} Hz</span
            >{/if}
          {#if item.dropped}<span>{tr("跳过")} {item.dropped} {tr("帧")}</span>{/if}
          {#if item.speed && item.kind !== 'image' && item.request.mode === 'batch'}<span
              >{item.speed.toFixed(2)}×</span
            >{/if}
          {#if s.running && remaining > 1000 && item.request.mode === 'batch'}<span
              >{tr("约剩")} {formatTime(remaining, false)}</span
            >{/if}
          <span class="spacer"></span>
          <button onclick={() => (s.dialog = 'diagnostics')}>{tr("详情")} <Info size={13} /></button>
        {/if}
      </footer>
    {:else}<div class="foot-space"></div>{/if}
  </main>
{/if}

<style>
  .work {
    display: flex;
    flex-direction: column;
    min-height: 0;
    flex: 1;
    min-width: 0;
    background: var(--surface);
    padding: 0 clamp(16px, 2vw, 36px);
  }
  .strip {
    display: flex;
    align-items: center;
    gap: 12px;
    min-height: 62px;
    flex: none;
  }
  .foot-space {
    height: 16px;
    flex: none;
  }
  .work-modes {
    display: flex;
    flex: none;
    align-items: stretch;
    background: #e9edf4;
    padding: 3px;
    border-radius: 11px;
    gap: 2px;
  }
  .work-modes button {
    padding: 7px 13px;
    border-radius: 9px;
    color: var(--slate);
    font-size: 14px;
    font-weight: 550;
    gap: 5px;
  }
  .work-modes button[aria-pressed='true'] {
    background: white;
    color: var(--ink);
    box-shadow: 0 1px 3px #1322431a;
  }
  .work-modes button:hover {
    color: var(--visual);
  }
  .work-modes small {
    font-size: 10px;
    color: var(--steel);
  }
  .investigating {
    grid-template-rows: minmax(0, 1fr) clamp(165px, 32%, 300px);
    gap: 12px;
  }
  .tools {
    anchor-name: --tool-anchor;
    font-weight: 550;
  }
  #analysis-tools {
    position: fixed;
    position-anchor: --tool-anchor;
    position-area: block-end span-inline-start;
    position-try-fallbacks: flip-block, flip-inline;
    margin: 6px 0;
    inset: auto;
    width: 196px;
    background: white;
    color: var(--ink);
    border: 1px solid var(--line);
    border-radius: 14px;
    padding: 5px;
    box-shadow: 0 8px 30px #10203520;
  }
  #analysis-tools button {
    justify-content: flex-start;
    width: 100%;
    padding: 10px 12px;
    border-radius: 9px;
    gap: 10px;
    font-size: 14px;
  }
  #analysis-tools button:hover {
    background: var(--surface);
  }
  #analysis-tools hr {
    border: 0;
    border-top: 1px solid var(--line);
    margin: 4px 8px;
  }
  .back {
    background: white;
    border: 1px solid var(--line);
  }
  .file {
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 1px;
    max-width: 61%;
  }
  h2 {
    font-size: 16px;
    font-weight: 600;
    letter-spacing: -0.2px;
  }
  .meta {
    font-size: 12px;
    color: var(--steel);
    font-variant-numeric: tabular-nums;
  }
  .layout {
    display: grid;
    flex: 1;
    min-height: 0;
  }
  .upper {
    display: grid;
    min-height: 0;
    min-width: 0;
  }
  .adjusting {
    user-select: none;
  }
  @media (prefers-reduced-motion: no-preference) {
    .layout:not(.adjusting) .upper.withPanel {
      transition: grid-template-columns 400ms cubic-bezier(0.22, 0.78, 0.18, 1);
    }
    .layout:not(.adjusting) .upper.withPanel.folded {
      transition: grid-template-columns 340ms cubic-bezier(0.45, 0, 0.18, 1) 45ms;
    }
  }
  .side:disabled {
    visibility: hidden;
  }
  aside {
    position: relative;
    min-width: 0;
    background: white;
    border-radius: 16px;
    min-height: 0;
    overflow: hidden;
    border: 1px solid var(--line);
  }
  .split {
    border: 0;
    background: none;
    min-height: 0;
    align-self: stretch;
    touch-action: none;
  }
  .side {
    cursor: col-resize;
  }
  .horiz {
    cursor: row-resize;
  }
  .split:after {
    content: '';
    display: block;
    border-radius: 9px;
    background: #c9ced7;
    opacity: 0;
    transition: opacity 0.2s;
  }
  .split:hover:after,
  .split:active:after {
    opacity: 1;
  }
  .side:after {
    width: 3px;
    height: 48px;
  }
  .horiz:after {
    height: 3px;
    width: 48px;
  }
  footer {
    display: flex;
    align-items: center;
    gap: 18px;
    min-height: 35px;
    font-size: 12px;
    color: var(--steel);
    font-variant-numeric: tabular-nums;
    flex: none;
  }
  footer button:hover {
    color: var(--ink);
  }
  .running-info {
    display: flex;
    flex-direction: column;
    gap: 5px;
    min-width: 86px;
    font-size: 12px;
  }
  .running-info .track {
    height: 3px;
  }
  @media (max-height: 720px) {
    .strip {
      min-height: 57px;
    }
    footer {
      min-height: 29px;
    }
  }
  @media (max-width: 1120px) {
    .strip {
      gap: 6px;
    }
    .strip .compact {
      font-size: 12px;
      padding: 0 10px;
    }
    .file {
      max-width: 38%;
    }
    .work {
      padding: 0 14px;
    }
  }
</style>
