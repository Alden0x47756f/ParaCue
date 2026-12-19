<script lang="ts">
  import { tr } from './i18n.svelte'
  import { tick, untrack } from 'svelte'
  import { ChevronRight, Hand, Pause, Play } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import { describe, formatTime, zh } from './api'
  import { bodyAt, bodyTitle, durationText, spansOf, type BodyRow, type BodyStatus } from './body'
  import { sourceTrack } from './faceGroups'

  let {
    rows,
    status,
    now,
    active,
    recentId,
  }: {
    rows: BodyRow[]
    status: BodyStatus
    now: string
    active: boolean
    recentId?: string
  } = $props()
  let selected = $state('')
  let list = $state<HTMLDivElement>()
  let limit = $state(80)
  let manualUntil = 0
  const counts = $derived.by(() => {
    const byKind = new Map<string, number>()
    for (const row of rows) {
      const key = row.data.kind!
      byKind.set(key, (byKind.get(key) ?? 0) + 1)
    }
    return byKind
  })
  const kind = $derived(counts.has(selected) ? selected : '')
  const shown = $derived(kind ? rows.filter((r) => r.data.kind === kind) : rows)
  const index = $derived(
    s.pendingFrame
      ? -1
      : recentId
        ? shown.findLastIndex((r) => r.event_id === recentId)
        : bodyAt(
            shown,
            s.position,
            s.segment,
            sourceTrack(s.current['face.box'] ?? s.current['face.expression']),
          ),
  )
  const canPrepare = $derived(!s.running && s.bodyAvailable && s.asset?.kind === 'video' && !!s.asset.path)
  function prepare() {
    if (!s.item || !s.asset || !canPrepare) return
    const req = s.item.request
    // Open setup with body enabled for this one video. The user still
    // starts analysis explicitly. Never change the saved session or defaults.
    void s.setup(s.asset, {
      ...req,
      body_model: req.body_model ?? s.settings?.body_model ?? 'temporal',
      modules: [...new Set([...req.modules, 'body.action' as const, 'body.motion' as const])],
    })
  }
  function reset() {
    limit = 80
    manualUntil = 0
    list?.scrollTo(0, 0)
  }
  // An explicit click on another action in the timeline must reveal the
  // selected record. Ordinary playback continues to respect the filter.
  $effect(() => {
    const seek = s.seekTo
    if (!seek.accuracy) return
    untrack(() => {
      if (
        kind &&
        rows.some(
          (row) =>
            row.data.kind !== kind &&
            (row.segment_id ?? 0) === s.segment &&
            spansOf(row).some(([start]) => start === seek.ms),
        )
      ) {
        selected = ''
        reset()
      }
    })
  })
  function locate(row: BodyRow, start: number) {
    manualUntil = 0
    s.locateSignal(row.segment_id ?? 0, start, row.track_id)
  }
  function replay(row: BodyRow, start: number, end: number) {
    if (s.replayTo === end && s.playing && (row.segment_id ?? 0) === s.segment) {
      s.replayTo = null
      s.play = false
      return
    }
    locate(row, start)
    s.replayTo = end
    s.play = true
  }
  $effect(() => {
    const position = index
    const el = list
    if (!el || position < 0 || performance.now() < manualUntil) return
    if (position >= untrack(() => limit)) limit = position + 40
    void tick().then(() => {
      if (el !== list) return
      const item = el.querySelector<HTMLElement>('[data-action-index="' + position + '"]')
      if (
        item &&
        (item.offsetTop < el.scrollTop || item.offsetTop + item.offsetHeight > el.scrollTop + el.clientHeight)
      ) {
        el.scrollTop = item.offsetTop - (el.clientHeight - item.offsetHeight) * 0.4
      }
    })
  })
</script>

{#if status !== 'on' && !rows.length}
  <div class="empty">
    <Hand size={24} />
    {#if status === 'unavailable'}
      <b>{tr("本次肢体模型不可用")}</b>
      <span>{tr("请在「设置 → 模型」检查姿态和手部。")}</span>
    {:else}
      <b>{tr("本次未开启肢体动作")}</b>
      {#if canPrepare}
        <button class="text-button" onclick={prepare}>{tr("在重新分析时开启")}<ChevronRight size={14} /></button>
      {:else if !s.bodyAvailable}
        <span>{tr("缺少姿态或手部模型。")}</span>
      {:else}
        <button class="text-button" onclick={() => (s.dialog = 'settings')}
          >{tr("在设置中默认开启")}<ChevronRight size={14} /></button
        >
      {/if}
    {/if}
  </div>
{:else}
  <div class="controls">
    {#if s.multi && s.faceTracks.length}
      <select
        aria-label={tr("肢体动作人脸")}
        value={s.faceChoice}
        onchange={(e) => {
          if (!['more', 'less'].includes(e.currentTarget.value)) {
            selected = ''
            reset()
          }
          s.pickFaceOption(e.currentTarget)
        }}
      >
        <option value="">{tr("自动")}{s.faceId ? ' ' + s.faceId.toUpperCase() : ''}</option>
        {#each s.faceOptions as f (f.id)}
          <option value={f.id}>{f.id.toUpperCase()} {formatTime(f.start_ms, false)}</option>
        {/each}
        {#if s.faceOptions.length < s.faceTracks.length}
          <option value="more">{tr("显示其余轨迹（")}{s.faceTracks.length - s.faceOptions.length}{tr("）")}</option>
        {:else if s.includeBrief}<option value="less">{tr("收起其余轨迹")}</option>{/if}
      </select>
    {/if}
    {#if counts.size > 1}
      <select
        aria-label={tr("动作类型")}
        value={kind}
        onchange={(e) => {
          selected = e.currentTarget.value
          reset()
        }}
      >
        <option value="">{tr("全部动作（")}{rows.length}{tr("）")}</option>
        {#each counts as [key, count]}
          <option value={key}>{zh(key)}{tr("（")}{count}{tr("）")}</option>
        {/each}
      </select>
    {:else}
      <span class="total">{counts.size ? zh([...counts.keys()][0]) : tr('动作记录')} {rows.length}</span>
    {/if}
  </div>
  <div class="state" class:active>
    <Hand size={15} />
    <span class="ellipsis">{now}</span>
    <span class="time">{formatTime(s.position)}</span>
  </div>
  {#if shown.length}
    <div class="history" bind:this={list} onwheel={() => (manualUntil = performance.now() + 6500)}>
      {#each shown.slice(0, limit) as row, i (row.event_id)}
        {@const spans = spansOf(row)}
        <div
          class="record"
          class:hot={i === index}
          data-action-index={i}
          data-id={row.event_id}
          data-rev={row.rev}
        >
          <button class="headline" title={bodyTitle(row)} onclick={() => locate(row, row.start_ms)}>
            <b>{describe(row)}</b>
            <small
              >{row.track_id?.toUpperCase()}{#if s.combined && s.item?.segment_id}
                {' '}{tr("片段")} {(row.segment_id ?? 0) + 1}{/if}</small
            >
          </button>
          {#each spans as [a, b]}
            {@const replaying = s.replayTo === b && s.playing && (row.segment_id ?? 0) === s.segment}
            <div
              class="part"
              class:playing={spans.length > 1 && i === index && a <= s.position && s.position < b}
            >
              <button class="jump" title={bodyTitle(row, a, b)} onclick={() => locate(row, a)}>
                <span class="time">{formatTime(a)} – {formatTime(b)}</span>
                <span>{durationText(a, b)}</span>
              </button>
              {#if s.asset?.path && !s.capturing}
                <button
                  class="play"
                  disabled={s.playLocked}
                  onclick={() => replay(row, a, b)}
                  aria-label={(replaying ? tr('暂停') : tr('回放')) + describe(row) + ' ' + formatTime(a)}
                >
                  {#if replaying}<Pause size={13} />{:else}<Play fill="currentColor" size={13} />{/if}
                </button>
              {/if}
            </div>
          {/each}
        </div>
      {/each}
      {#if shown.length > limit}<button class="text-button more" onclick={() => (limit += 80)}
          >{tr("加载更多（剩余")} {shown.length - limit} {tr("条）")}</button
        >{/if}
    </div>
  {:else}
    <div class="empty">
      <span
        >{s.multi && s.faceId ? s.faceId.toUpperCase() + ' ' : ''}{s.item?.backend?.body?.backend === 'cpu'
          ? tr('模型已加载，暂无动作记录')
          : tr('暂无动作记录')}</span
      >
    </div>
  {/if}
{/if}

<style>
  .controls,
  .state,
  .headline,
  .part,
  .jump {
    display: flex;
    align-items: center;
  }
  .controls,
  .state {
    padding: 9px 14px;
    gap: 8px;
    font-size: 13px;
    flex: none;
  }
  .controls select {
    flex: 1;
    min-width: 0;
    height: 32px;
    font-size: 13px;
    border: 0;
    padding: 0 8px;
    color: var(--slate);
    background: var(--surface);
    text-overflow: ellipsis;
    white-space: nowrap;
    overflow: hidden;
  }
  @supports (appearance: base-select) and selector(select::picker(select)) {
    .controls select {
      padding-right: 24px;
      line-height: 30px;
    }
  }
  .total {
    font-weight: 550;
  }
  @container (max-width: 300px) {
    .controls {
      gap: 6px;
      padding-inline: 10px;
    }
    .controls select {
      font-size: 12px;
    }
  }
  .state {
    padding-top: 2px;
    color: var(--steel);
    border-bottom: 1px solid var(--line);
  }
  .state.active,
  .hot b,
  .playing .jump {
    color: var(--success);
  }
  .state .time {
    margin-left: auto;
    flex: none;
  }
  .history {
    min-height: 0;
    overflow: auto;
    flex: 1;
    overscroll-behavior: contain;
    position: relative;
    padding: 6px 8px;
  }
  .record {
    border-radius: 10px;
    padding: 9px 9px 7px 10px;
    line-height: 1.5;
    font-variant-numeric: tabular-nums;
  }
  .record:hover {
    background: var(--surface);
  }
  .record.hot {
    background: color-mix(in srgb, var(--success) 9%, transparent);
  }
  .headline {
    gap: 8px;
    justify-content: flex-start;
    width: 100%;
    font-size: 14px;
  }
  .headline b {
    font-weight: 550;
  }
  .headline small,
  .time,
  .jump,
  .play,
  .more,
  .total {
    font-size: 12px;
    color: var(--steel);
  }
  .jump {
    flex: 1;
    justify-content: space-between;
    min-height: 27px;
    gap: 4px;
    flex-wrap: wrap;
    padding: 2px 0;
    text-align: left;
    border-radius: 4px;
    font-variant-numeric: tabular-nums;
  }
  .headline:hover,
  .jump:hover,
  .jump:hover .time,
  .play:hover {
    color: var(--success);
  }
  .play {
    flex: none;
    width: 24px;
    height: 26px;
    margin-left: 3px;
  }
  .more {
    display: flex;
    margin: 12px auto;
  }
  .empty {
    display: flex;
    flex: 1;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 9px;
    padding: 16px;
    text-align: center;
    color: var(--steel);
    font-size: 13px;
  }
  .empty b {
    color: var(--slate);
    font-size: 14px;
    font-weight: 550;
  }
  .empty button {
    font-size: 13px;
    gap: 3px;
  }
</style>
