<script module lang="ts">
  import type { State } from './api'

  // One check per transition, deferred until an in-flight page has settled.
  // Opening a saved session, replacing its snapshot or flipping pending alone
  // must never schedule a second read.
  export function responseCompletion() {
    let prior: State | undefined
    let due = false
    return (status: State | undefined, pending: boolean) => {
      if (status !== prior) {
        due =
          (status === 'completed' || status === 'paused') &&
          (prior === 'running' || prior === 'capturing' || prior === 'paused')
        prior = status
      }
      if (!due || pending) return false
      due = false
      return true
    }
  }
</script>

<script lang="ts">
  import { tr, observation } from './i18n.svelte'
  import { onDestroy, onMount, tick, untrack } from 'svelte'
  import { ChevronLeft, ChevronRight, LocateFixed, RotateCw } from '@lucide/svelte'
  import { formatTime, problem, rpc } from './api'
  import { speakerLabel } from './presentation'
  import { studio as s } from './studio.svelte'
  import ResponseFlow from './ResponseFlow.svelte'
  import { pageCues } from './responseMoments'
  import {
    nearestCue,
    needsResponseRefresh,
    pageTime,
    pairLabels,
    perspectiveOf,
    responseAt,
    responseTailOpen,
    responseRows,
    responseTime,
    type Episode,
    type ResponseFilter,
    type ResponsePage,
  } from './responses'

  type Target = NonNullable<typeof s.responseTarget>
  type Filter = ResponseFilter | 'cue'
  const filters: [Filter, string][] = $derived([
    ['all', tr('全部')],
    ['change', tr('明显变化')],
    ['pair', tr('问答')],
    ['cue', tr('转折')],
  ])
  const id = $derived(s.item?.id)
  const status = $derived(s.item?.status)
  const settled = responseCompletion()
  let page = $state.raw<ResponsePage>()
  let picked = $state.raw<Episode>()
  const perspective = $derived(s.faceChoice ? undefined : s.responseTarget?.perspective)
  const current = $derived(picked && (perspectiveOf(picked, perspective) ?? picked))
  const perspectives = $derived(
    !s.faceChoice && picked?.others?.length
      ? [{ face: picked.face ?? '', title: picked.title }, ...picked.others]
      : undefined,
  )
  let filter = $state<Filter>('all')
  let list = $state<HTMLDivElement>()
  let error = $state('')
  let notice = $state('')
  let pending = $state(false)
  const items = $derived(page?.items ?? [])
  const groups = $derived({
    all: responseRows(items, 'all'),
    change: responseRows(items, 'change'),
    pair: responseRows(items, 'pair'),
  })
  const cues = $derived(pageCues(page, s.faceChoice))
  const shown = $derived(filter === 'cue' ? [] : groups[filter])
  const active = $derived(responseAt(shown, s.segment, s.position)?.id)
  const segments = $derived(
    Object.entries(s.item?.played_segments ?? s.allView.segments ?? {}).filter(
      ([, span]) => span[1] > span[0],
    ),
  )
  let generation = 0
  let lastRead = 0
  let source: { id: string; face: string; target: Target }
  let listOffset: number | undefined
  let pickedCue = $state<string>()
  let pageTurn: string | undefined
  let pageAliases = ''
  const aliases = () => JSON.stringify(Object.entries(s.item?.face_aliases ?? {}).sort())

  // Only explicit navigation changes this target. Playback, temporary face
  // detections and a new copy of the same live session must not reload it.
  function remember(target: Target) {
    source.target = target
    s.responseTarget = target
  }
  function playhead() {
    return { segment: s.segment, at_ms: Math.max(0, Math.round(s.position)) }
  }
  $effect(() => {
    const session = id,
      face = s.faceChoice,
      target = s.responseTarget
    untrack(() => {
      if (!session || (source?.id === session && source.face === face && source.target === target)) return
      if (source?.id !== session || source.target !== target) filter = 'all'
      source = { id: session, face, target: target ?? playhead() }
      void read('open')
    })
  })
  onDestroy(() => {
    generation++
  })
  function refresh(final = false) {
    const item = s.item
    if (!page || pending || !s.showPanel || s.inspection || !item) return
    if (!final && Date.now() - lastRead < 15000) return
    // A quiet tail can extend the media clock without emitting a new signal.
    const extended =
      final &&
      page.segment === item.segment_id &&
      responseTailOpen(page) &&
      Math.min(
        item.progress_ms,
        item.played_segments?.[page.segment]?.[1] ?? Infinity,
        item.request.range.to_ms ?? Infinity,
      ) > page.right
    if (
      extended ||
      aliases() !== pageAliases ||
      needsResponseRefresh(page, item.segment_id, item.watermark_seq, s.overview.edit_rev ?? 0)
    )
      void read(final ? 'final' : 'refresh')
  }
  $effect(() => {
    if (settled(status, pending)) untrack(() => refresh(true))
  })
  onMount(() => {
    const timer = setInterval(refresh, 16000)
    return () => clearInterval(timer)
  })

  async function read(mode: 'open' | 'locate' | 'refresh' | 'final') {
    const { id, face, target } = source
    const grouping = aliases(),
      request = ++generation,
      quiet = mode === 'refresh' || mode === 'final'
    pending = true
    lastRead = Date.now()
    if (!quiet) {
      page = undefined
      picked = undefined
      error = notice = ''
      listOffset = undefined
      pickedCue = undefined
    }
    try {
      const result = await rpc<ResponsePage>('response_process', {
        id,
        face: face || undefined,
        perspectives: true,
        forecast: true,
        segment: target.segment,
        at_ms: target.at_ms,
        turn_id:
          target.turn_id ??
          (mode === 'open' && /^w\d+$/.test(target.selected ?? '') ? target.selected : undefined),
      })
      if (request !== generation) return
      // Picking or backing out of a detail while the final snapshot loads
      // changes only the selection. Apply that page to the latest selection.
      if (
        source.target !== target &&
        !(mode === 'final' && page?.segment === result.segment && page.from_ms === result.from_ms)
      )
        return
      if (result.segment !== target.segment) throw Error(tr('连续段已更改，请重新定位。'))
      error = ''
      if (quiet && page) {
        if (result.watermark_seq < page.watermark_seq || result.edit_rev < page.edit_rev) return
        if (
          result.watermark_seq === page.watermark_seq &&
          result.edit_rev === page.edit_rev &&
          result.right === page.right &&
          result.to_ms === page.to_ms &&
          grouping === pageAliases
        )
          return
      }
      page = result
      pageAliases = grouping
      pageTurn = target.turn_id
      if (quiet) {
        // A finalized exchange can replace a provisional window. Never let
        // review submit the removed row, or silently substitute a new person.
        if (!picked) return
        const prior = current ?? picked
        picked = result.items.find((e) => e.id === prior.id)
        const local = perspective && (s.item?.face_aliases?.[perspective] ?? perspective)
        const lostCue =
          pickedCue && !pageCues(result, face).some((c) => c.id === pickedCue && c.row?.id === prior.id)
        if (!picked || !perspectiveOf(picked, local) || lostCue) {
          picked = undefined
          const watching =
            s.segment === prior.segment_id && s.position >= prior.from_ms && s.position < prior.to_ms
          await updatedList(watching ? s.position : (prior.peak_ms ?? prior.answer_ms))
        } else if (source.target.at_ms !== picked.answer_ms || local !== perspective) {
          remember({ ...source.target, at_ms: picked.answer_ms, perspective: local })
        }
        return
      }
      const selected = target.selected ?? result.selected
      const row = selected && result.items.find((e) => e.id === selected)
      const restore =
        !face && target.perspective
          ? (s.item?.face_aliases?.[target.perspective] ?? target.perspective)
          : undefined
      if (row && perspectiveOf(row, restore)) show(row, false, restore)
      else if (target.selected) await updatedList(target.at_ms)
      else if (selected || target.turn_id) notice = tr('这句暂时没有可查看的反应片段。')
      else if (mode === 'locate') await revealTime(target)
    } catch (err) {
      if (request === generation && source.target === target) error = problem(err).message
    } finally {
      if (request === generation) pending = false
    }
  }

  async function updatedList(at: number) {
    if (!page) return
    notice = page.items.length ? tr('这段反应已更新，请重新选择。') : tr('这段反应已不在当前记录中。')
    remember({
      segment: page.segment,
      at_ms: Math.max(page.from_ms, Math.min(Math.round(at), page.to_ms - 1)),
    })
    await revealTime({ segment: page.segment, at_ms: at })
  }

  function browse(segment: number, at_ms: number, locate = false) {
    remember({ segment, at_ms })
    void read(locate ? 'locate' : 'open')
  }
  function move(step: -1 | 1) {
    if (!page) return
    const at = pageTime(page, step)
    if (at != null) browse(page.segment, at)
  }
  function setFilter(next: Filter) {
    filter = next
    list?.scrollTo(0, 0)
  }
  function locate() {
    const target = playhead()
    if (
      page &&
      target.segment === page.segment &&
      target.at_ms >= page.from_ms &&
      target.at_ms < page.to_ms
    ) {
      void revealTime(target)
    } else browse(target.segment, target.at_ms, true)
  }
  async function revealTime(target: Target) {
    if (filter === 'cue') {
      const cue = nearestCue(cues, target.segment, target.at_ms)
      if (cue) {
        await tick()
        reveal(cue.id)
        return
      }
    }
    const rows = groups.all
    const row =
      responseAt(rows, target.segment, target.at_ms) ??
      rows.reduce<Episode | undefined>(
        (nearest, e) =>
          !nearest ||
          Math.abs(responseTime(e) - target.at_ms) < Math.abs(responseTime(nearest) - target.at_ms)
            ? e
            : nearest,
        undefined,
      )
    if (!row) return
    if (!shown.some((e) => e.id === row.id)) filter = 'all'
    await tick()
    reveal(row.id)
  }
  function reveal(id: string, offset?: number) {
    if (!list) return
    const row = Array.from(list.querySelectorAll<HTMLElement>('[data-response]')).find(
      (r) => r.dataset.response === id,
    )
    if (offset != null) list.scrollTop = offset
    if (
      row &&
      (row.offsetTop < list.scrollTop ||
        row.offsetTop + row.offsetHeight > list.scrollTop + list.clientHeight)
    )
      list.scrollTop = row.offsetTop - (list.clientHeight - row.offsetHeight) / 2
  }
  function show(e: Episode, manual = true, local?: string, cueId?: string) {
    if (manual) listOffset = list?.scrollTop
    pickedCue = cueId
    const turn_id = page?.selected === e.id ? pageTurn : undefined
    picked = e
    notice = ''
    remember({ segment: e.segment_id, at_ms: e.answer_ms, selected: e.id, turn_id, perspective: local })
  }
  function choosePerspective(face: string) {
    if (!s.faceChoice && picked && perspectiveOf(picked, face)) {
      remember({ ...source.target, perspective: face || undefined })
    }
  }
  async function back() {
    if (!picked) return
    const prior = picked
    picked = undefined
    remember({ segment: prior.segment_id, at_ms: prior.answer_ms })
    await tick()
    reveal(pickedCue ?? prior.id, listOffset)
  }
  function inspect(e: Episode) {
    const target = source.target
    s.inspectResponse(e)
    // Non-outlier windows may only be present for a direct turn lookup.
    remember(target)
  }
  function subtitle(e: Episode) {
    const quote = e.question_text || e.answer_text
    if (quote) return quote
    if (e.lanes[0] === 'voice' && e.speaker_id) return speakerLabel(e.speaker_id, s.item?.speaker_names)
    if (e.face) return e.face.toUpperCase()
    return observation(e.meaning)
  }
</script>

{#if current}
  {@const row = current}
  <ResponseFlow
    episode={row}
    moments={page?.moments}
    focus={cues.find((c) => c.id === pickedCue && (c.lane === 'voice' || c.owner === row.face))}
    {perspectives}
    {choosePerspective}
    position={s.segment === row.segment_id ? s.position : -1}
    speakerNames={s.item?.speaker_names}
    jump={(ms) => s.locateSignal(row.segment_id, ms)}
    replay={s.asset?.path && !s.capturing ? () => s.replayResponse(row) : undefined}
    replaying={s.replayingResponse(row)}
    replayDisabled={!s.canReplayResponse(row)}
    editAnswer={s.responseAnswer(row, page?.edit_rev) ? () => s.editResponse(row, page?.edit_rev) : undefined}
    editFragment={(id) =>
      s.responseFragment(row, page?.edit_rev, id) ? () => s.editResponse(row, page?.edit_rev, id) : undefined}
    openStudy={() => inspect(row)}
    {back}
  />
{:else if page}
  <div class="pager">
    <button
      class="icon small"
      aria-label={tr("上一页")}
      title={tr("上一页")}
      disabled={pageTime(page, -1) == null}
      onclick={() => move(-1)}><ChevronLeft size={16} /></button
    >
    <span class="time ellipsis">{formatTime(page.from_ms, false)} – {formatTime(page.to_ms, false)}</span>
    <button
      class="icon small"
      aria-label={tr("下一页")}
      title={tr("下一页")}
      disabled={pageTime(page, 1) == null}
      onclick={() => move(1)}><ChevronRight size={16} /></button
    >
    <span class="spacer"></span>
    {#if segments.length > 1}
      <select
        aria-label={tr("连续段")}
        value={page.segment}
        onchange={(event) => {
          const span = segments.find(([key]) => Number(key) === Number(event.currentTarget.value))
          if (span) browse(Number(span[0]), span[1][0])
        }}
      >
        {#each segments as [key, span]}
          <option value={Number(key)} title={formatTime(span[0], false) + ' – ' + formatTime(span[1], false)}
            >{tr("段")} {Number(key) + 1}</option
          >
        {/each}
      </select>
    {/if}
    <button
      class="text-button locate"
      aria-label={tr("定位当前播放位置")}
      title={tr("定位当前播放位置")}
      onclick={locate}
    >
      <LocateFixed size={15} /><span>{tr("当前")}</span>
    </button>
  </div>
  {#if items.length || cues.length}
    <div class="filters" role="group" aria-label={tr("筛选反应")}>
      {#each filters as [key, label]}
        <button aria-pressed={filter === key} onclick={() => setFilter(key)}
          >{label}<span>{key === 'cue' ? cues.length : groups[key].length}</span></button
        >
      {/each}
      {#if s.faceChoice}<small class="ellipsis" title={tr("当前选定人脸")}>{s.faceChoice.toUpperCase()}</small>{/if}
    </div>
  {/if}
  {#if error}
    <div class="message">
      <span class="ellipsis" title={tr(error)}>{tr("更新失败，")}{tr(error)}</span>
      <button class="text-button" disabled={pending} onclick={() => read('refresh')}>{tr("重试")}</button>
    </div>
  {:else if notice && items.length}
    <div class="message">{notice}</div>
  {/if}
  {#if filter === 'cue' && cues.length}
    <div class="history" bind:this={list} role="region" aria-label={tr("片段内转折")}>
      {#each cues as cue (cue.id)}
        {@const who =
          cue.lane === 'voice'
            ? cue.owner
              ? speakerLabel(cue.owner, s.item?.speaker_names)
              : tr('音轨')
            : cue.owner.toUpperCase() || tr('画面')}
        <button
          class="record alternate cue"
          data-response={cue.id}
          class:active={cue.segment === s.segment && cue.start_ms <= s.position && s.position < cue.end_ms}
          title={formatTime(cue.at_ms) + ' ' + who + ' ' + observation(cue.label)}
          onclick={() => {
            if (cue.row)
              show(
                cue.row,
                true,
                s.faceChoice ? undefined : (cue.perspective ?? cue.row.face ?? undefined),
                cue.id,
              )
            s.locateSignal(cue.segment, cue.at_ms)
          }}
        >
          <span class="time">{formatTime(cue.at_ms)}</span>
          <span class="ellipsis owner">{who}</span>
          <span class="ellipsis label">{observation(cue.label)}</span>
          {#if cue.row}<ChevronRight size={15} />{/if}
        </button>
      {/each}
    </div>
  {:else if shown.length}
    <div class="history" bind:this={list}>
      {#each shown as row (row.id)}
        {@const at = responseTime(row)}
        {@const context = subtitle(row)}
        {@const changed = row.status === 'change'}
        <div class="record" data-response={row.id} class:active={active === row.id}>
          <div class="row" class:changed>
            <button
              class="stamp time"
              title={tr('定位到 ') + formatTime(at)}
              aria-label={tr('定位到 ') + formatTime(at)}
              onclick={() => s.locateSignal(row.segment_id, at)}>{formatTime(at, false)}</button
            >
            <button
              class="entry"
              onclick={() => show(row)}
              title={observation(row.title) + (context ? ' ' + context : '')}
            >
              <span>
                <b class="ellipsis">{observation(row.title)}</b>
                <small class="ellipsis">{tr(pairLabels[row.pair_status])}{context ? ' ' + context : ''}</small>
              </span>
              <ChevronRight size={15} />
            </button>
          </div>
          {#each !s.faceChoice ? (row.others ?? []) : [] as other}
            <button
              type="button"
              class="alternate"
              title={tr('查看 ') +
                other.face.toUpperCase() +
                ' ' +
                observation(other.title) +
                ' ' +
                formatTime(other.at_ms)}
              onclick={() => {
                show(row, true, other.face)
                s.locateSignal(row.segment_id, other.at_ms)
              }}
            >
              <span class="time">{formatTime(other.at_ms, false)}</span>
              <span class="ellipsis">{tr("另见")} {other.face.toUpperCase()} {observation(other.title)}</span>
            </button>
          {/each}
        </div>
      {/each}
    </div>
  {:else}
    <div class="empty">
      {#if items.length}
        <span
          >{filter === 'cue' ? tr('本页暂无转折') : filter === 'pair' ? tr('本页暂无问答') : tr('本页暂无明显变化')}</span
        >
        <button class="text-button" onclick={() => setFilter('all')}>{tr("查看全部")}</button>
      {:else}
        <span
          >{notice ||
            (s.running && page.segment === s.item?.segment_id && page.to_ms >= page.right
              ? tr('正在积累反应记录')
              : tr('本页暂无可比较的反应'))}</span
        >
      {/if}
    </div>
  {/if}
{:else}
  <div class="empty" role="status">
    {#if error}
      <b>{tr("反应记录读取失败")}</b>
      <span>{tr(error)}</span>
      <button class="text-button" onclick={() => read('open')}><RotateCw size={14} />{tr("重试")}</button>
      <button class="text-button" onclick={locate}>{tr("回到当前播放位置")}</button>
    {:else}
      <span>{tr("正在整理反应记录…")}</span>
    {/if}
  </div>
{/if}

<style>
  .pager,
  .filters,
  .message,
  .row {
    display: flex;
    align-items: center;
    min-width: 0;
    font-size: 12px;
    color: var(--steel);
    flex: none;
  }
  .pager {
    padding: 6px 13px 4px 7px;
    gap: 3px;
  }
  .pager .time {
    font-weight: 500;
    color: var(--slate);
  }
  .pager select {
    flex: none;
    font-size: 12px;
    height: 27px;
    min-width: 0;
    width: 67px;
    padding: 0 16px 0 7px;
    color: var(--slate);
    border: 0;
    margin-right: 4px;
    background-color: var(--surface);
  }
  .text-button {
    font-size: 12px;
    gap: 4px;
  }
  .filters {
    flex-wrap: wrap;
    gap: 3px;
    padding: 0 12px 8px;
    border-bottom: 1px solid var(--line);
  }
  .filters button {
    font-size: 12px;
    gap: 4px;
    padding: 5px 7px;
  }
  .filters button:hover,
  .row:hover {
    background: var(--surface);
  }
  .filters button[aria-pressed='true'] {
    background: var(--soft);
    color: var(--ink);
    font-weight: 600;
  }
  .filters span {
    color: var(--steel);
    font-weight: 450;
  }
  .filters small {
    margin-left: auto;
    font-size: 12px;
  }
  .message {
    padding: 5px 14px;
    justify-content: space-between;
    gap: 5px;
  }
  .history {
    flex: 1;
    min-height: 0;
    position: relative;
    overflow: auto;
    overscroll-behavior: contain;
    padding: 5px 8px;
  }
  .row {
    gap: 3px;
    border-radius: 10px;
    padding: 0 8px 0 5px;
    align-items: stretch;
  }
  .record {
    border-radius: 10px;
    min-width: 0;
  }
  .record.active {
    background: var(--accent-soft);
  }
  .alternate {
    display: flex;
    width: 100%;
    min-width: 0;
    justify-content: flex-start;
    padding: 3px 10px 6px;
    border-radius: 7px;
    font-size: 12px;
    color: var(--slate);
  }
  .alternate .time {
    color: var(--steel);
    flex: none;
    font-weight: 400;
  }
  .alternate:hover {
    color: var(--control, var(--visual));
    background: var(--surface);
  }
  .cue {
    padding: 10px 8px;
    gap: 8px;
    text-align: left;
  }
  .cue .owner {
    max-width: 32%;
    color: var(--steel);
  }
  .cue .label {
    flex: 1;
    font-size: 13px;
    font-weight: 500;
  }
  .stamp {
    color: var(--steel);
    font-size: 12px;
    flex: none;
    align-items: flex-start;
    padding: 9px 5px;
    border-radius: 7px;
    line-height: 21px;
  }
  .stamp:hover,
  .active .stamp,
  .entry:hover {
    color: var(--control, var(--visual));
  }
  .entry {
    flex: 1;
    min-width: 0;
    padding: 8px 0;
    border-radius: 7px;
    text-align: left;
    color: var(--slate);
    font-weight: 400;
  }
  .entry > span {
    flex: 1;
    min-width: 0;
  }
  .entry b,
  .entry small {
    display: block;
    font-size: 13px;
    line-height: 21px;
    font-weight: 500;
  }
  .changed b {
    color: var(--ink);
    font-weight: 600;
  }
  .entry small {
    color: var(--steel);
    font-size: 12px;
    font-weight: 400;
    line-height: 19px;
  }
  .empty {
    display: flex;
    flex: 1;
    min-height: 0;
    overflow: auto;
    padding: 16px;
    flex-direction: column;
    align-items: center;
    justify-content: safe center;
    gap: 7px;
    color: var(--steel);
    font-size: 13px;
    line-height: 1.55;
    text-align: center;
    overflow-wrap: anywhere;
  }
  @container (max-width:345px) {
    .pager:has(select) .locate span {
      display: none;
    }
    .pager:has(select) .locate {
      width: 25px;
    }
    .filters {
      gap: 2px;
    }
    .filters button {
      padding-inline: 5px;
    }
  }
  @container (max-width:300px) {
    .pager {
      gap: 0;
      padding-inline: 5px;
    }
    .pager .locate span {
      display: none;
    }
    .pager .locate {
      width: 23px;
    }
    .pager .icon {
      width: 23px;
    }
    .filters {
      padding-inline: 7px;
    }
    .filters button {
      padding-inline: 4px;
      gap: 3px;
    }
    .cue {
      gap: 5px;
      padding-inline: 4px;
    }
  }
</style>
