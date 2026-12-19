<script lang="ts">
  import { tr } from './i18n.svelte'
  import { tick, untrack } from 'svelte'
  import {
    AudioLines,
    Clock3,
    ScanFace,
    Flag,
    MessagesSquare,
    Search,
    ChevronRight,
    ListFilter,
    Play,
    Cloud,
    Hand,
  } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import { formatTime, type Turn } from './api'
  import { speakerLabel } from './presentation'
  import { turnPause, type Moment } from './moments'
  import { sourceTrack } from './faceGroups'
  import CaptionRepair from './CaptionRepair.svelte'
  import TurnDetail from './TurnDetail.svelte'

  let {
    speaker,
    face,
    faceTip,
    voice,
    action,
    body,
    open,
  }: {
    speaker: string
    face: string
    faceTip?: string
    voice: string
    action?: string
    body?: string
    open: (name: 'events' | 'current' | 'text' | 'actions') => void
  } = $props()
  let text = $derived(s.panel === 'text')
  const currentTrack = $derived(sourceTrack(s.current['face.box'] ?? s.current['face.expression']))
  let query = $state('')
  let needle = $derived(query.trim().toLowerCase())
  let container = $state<HTMLDivElement>()
  let size = $state(100)
  let entries = $derived.by(() => {
    if (!text) return s.moments.changes
    return s.moments.lines.filter(
      (m) =>
        (!speaker || m.turn?.speaker_id === speaker) &&
        (!needle || m.turn!.text.toLowerCase().includes(needle)),
    )
  })
  let active = $derived.by(() => {
    const at = s.position
    let lo = 0,
      hi = entries.length
    while (lo < hi) {
      const mid = (lo + hi) >> 1
      if ((text ? entries[mid].start : entries[mid].at) <= at) lo = mid + 1
      else hi = mid
    }
    return lo - 1
  })
  let manualUntil = 0
  let index = $derived(entries.findIndex((m) => m.id === s.focusId))
  const who = (t: Turn) => (t.speaker_id ? speakerLabel(t.speaker_id, s.item?.speaker_names) : tr('发言人待定'))
  function jump(m: Moment) {
    manualUntil = 0
    s.focusOn(m, text ? m.start : m.at)
  }
  function center(el: HTMLElement, idx: number) {
    const row = el.querySelector<HTMLElement>('[data-index="' + idx + '"]')
    if (!row) return
    const top = row.offsetTop - el.scrollTop
    if (top < 0 || top + row.offsetHeight > el.clientHeight)
      el.scrollTop = row.offsetTop - Math.max(0, (el.clientHeight - row.offsetHeight) * 0.45)
  }
  $effect(() => {
    const pos = active
    const el = container
    const editing = s.focusId
    if (el && !editing && pos >= 0 && performance.now() >= manualUntil) {
      if (pos >= untrack(() => size)) size = pos + 60
      void tick().then(() => {
        if (container === el) center(el, pos)
      })
    }
  })
  function next(direction: number) {
    if (entries[index + direction]) jump(entries[index + direction])
  }
  let matches = $derived(!!s.focus && (text ? !!s.focus.turn?.text : true))
</script>

{#if matches && s.focus}
  {#key s.focus.id}
    <TurnDetail
      moment={s.focus}
      {next}
      prevDisabled={index <= 0}
      nextDisabled={index < 0 || index >= entries.length - 1}
    />
  {/key}
{:else}
  {#if text}
    {#if s.moments.lines.length}
      <label class="find">
        <Search size={14} /><input
          type="search"
          placeholder={tr("搜索台词")}
          aria-label={tr("搜索台词")}
          bind:value={query}
          oninput={() => {
            manualUntil = 0
            container?.scrollTo(0, 0)
          }}
        />
        {#if needle}<span>{entries.length}</span>{/if}
      </label>
    {/if}
  {:else}
    <button class="now" onclick={() => open('current')} title={tr("展开当前读数")}>
      {#if s.pendingFrame}
        <span class="live-face"><Clock3 size={16} />{tr("当前画面待解析")}</span>
      {:else}
        {#if face}<span class="live-face" class:paired={!!faceTip} title={faceTip}
            ><ScanFace size={16} /><b class="ellipsis">{face}</b></span
          >{/if}
        {#if voice}<span class="live-sound"><AudioLines size={16} /><b class="ellipsis">{voice}</b></span
          >{/if}
      {/if}
      <ChevronRight size={14} />
    </button>
    {#if body}
      <button class="live-body" onclick={() => open('actions')} title={tr("查看肢体动作记录")}>
        <Hand size={15} /><b>{body}</b><span class="spacer"></span><ChevronRight size={14} />
      </button>
    {/if}
    {#if s.item?.model_run}
      <button
        class="generated"
        onclick={() => {
          s.play = false
          s.reportPage = 'intervals'
          s.dialog = 'cloud'
        }}
      >
        <Cloud size={14} /><span
          >{s.currentInsight ??
            (s.item.model_run.state === 'failed'
              ? tr('模型请求中断')
              : s.global
                ? tr('查看整体核对')
                : tr('分段分析 ') + s.item.model_run.done + ' / ' + s.item.model_run.total)}</span
        ><ChevronRight size={13} />
      </button>
    {/if}
  {/if}
  <div class="stream" bind:this={container} onwheel={() => (manualUntil = performance.now() + 6500)}>
    {#if s.item?.status === 'failed' && s.item.error}<p class="risk">{tr(s.item.error.message)}</p>{/if}
    {#if entries.length}
      {#each entries.slice(0, size) as m, i (m.id)}
        {@const afterQuestion = m.question && entries[i - 1]?.turn === m.question}
        {@const marked = m.cues.some((c) => c.kind === 'marker')}
        {@const onFace =
          m.cues.find((c) => c.face && !c.minor)?.face ?? (!m.turn ? m.cues[0]?.face : undefined)}
        {@const current =
          i === active &&
          m.segment === s.segment &&
          s.position < m.end + (text ? 0 : 900) &&
          (!!m.turn || !currentTrack || !m.cues[0]?.source || m.cues[0].source === currentTrack)}
        {@const gesture = m.cues.some((c) => c.body)}
        {@const Icon = marked
          ? Flag
          : m.question
            ? MessagesSquare
            : gesture
              ? Hand
              : onFace
                ? ScanFace
                : AudioLines}
        <div
          class="entry"
          class:hot={current}
          data-index={i}
          data-at={text ? m.start : m.at}
          data-segment={m.segment}
        >
          <button class="open-moment" onclick={() => jump(m)} title={formatTime(text ? m.start : m.at)}>
            <span class="stamp time">{formatTime(text ? m.start : m.at, false)}</span>
            <span class="copy">
              {#if text && m.turn}
                <span class="by">{who(m.turn)}{m.turn.edited ? tr(' 已校订') : ''}</span>
                <span class="line">{m.turn.text}</span>
              {:else}
                <span class="headline">
                  <span
                    class="symbol"
                    class:gold={marked}
                    class:vocal={!marked && !m.question && !onFace}
                    class:dialogue={m.question}
                    class:gesture={gesture && !m.question}
                  >
                    <Icon size={15} />
                  </span>
                  <b class="ellipsis">{afterQuestion && m.turn ? who(m.turn) : m.title}</b>
                  {#if afterQuestion && m.turn && turnPause(m.turn)}<small class="pause"
                      >{turnPause(m.turn)}</small
                    >{/if}
                  {#if onFace && s.multi && !m.question && !m.cues.some((c) => c.face && c.face !== onFace && !c.minor)}<small
                      >{onFace.toUpperCase()}</small
                    >{/if}
                </span>
                {#if m.quote}
                  <span class="quote"
                    >{#if m.turn?.speaker_id && s.speakers.length > 1}{who(
                        m.turn,
                      )}　{/if}{#if m.turn && m.question && !afterQuestion && turnPause(m.turn)}<small
                        class="pause">{turnPause(m.turn)}</small
                      >{/if}{m.quote}</span
                  >
                {/if}
              {/if}
            </span>
          </button>
          {#if s.asset?.path && !s.capturing}
            <button
              class="listen"
              title={m.question ? tr('回放问答') : tr('回放这段')}
              aria-label={tr('回放 ') + formatTime(m.start)}
              disabled={s.playLocked}
              onclick={() => {
                jump(m)
                s.replay(m)
              }}><Play size={13} fill="currentColor" /></button
            >
          {/if}
        </div>
      {/each}
      {#if entries.length > size}<button class="text-button extra" onclick={() => (size += 100)}
          >{tr("显示更多")}</button
        >{/if}
    {:else}
      <div class="empty">
        {#if text}
          {#if needle}{tr("没有匹配的台词")}{:else if speaker}{tr("该发言人暂无台词")}{:else}<CaptionRepair />{/if}
        {:else if s.running || (s.followPlayback && s.position < s.duration)}
          {#if action}<strong>{action}</strong>{:else if !body}{tr("等待下一处变化")}{/if}
        {:else}
          {tr("暂无明显变化")}
        {/if}
      </div>
    {/if}
  </div>
  {#if !text}
    <div class="foot">
      <button onclick={() => open('events')}><ListFilter size={14} />{tr("全部事件")}</button>
      {#if s.followPlayback && (s.item?.progress_ms ?? 0) > s.axisHigh + 500}<button
          onclick={() => s.toggleScope()}>{tr("查看全部结果")} <ChevronRight size={13} /></button
        >{/if}
    </div>
  {/if}
{/if}

<style>
  .now,
  .find,
  .generated,
  .foot {
    border-radius: 0;
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex: none;
    gap: 12px;
    font-size: 13px;
    padding: 0 16px;
    min-height: 46px;
    border-bottom: 1px solid var(--line);
    color: var(--steel);
  }
  .now span,
  .generated {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .now span {
    flex: 1;
  }
  .now .paired {
    flex: 1.65;
  }
  .live-body {
    display: flex;
    align-items: center;
    border-radius: 0;
    flex: none;
    min-height: 34px;
    gap: 8px;
    border-bottom: 1px solid var(--line);
    padding: 0 16px;
    font-size: 13px;
    color: var(--success);
  }
  .live-body b {
    font-weight: 550;
  }
  .live-body:hover {
    background: var(--surface);
  }
  .live-body :global(svg:last-child) {
    color: var(--steel);
  }
  .now b {
    font-weight: 550;
    color: var(--ink);
  }
  .now:hover,
  .generated:hover {
    background: var(--surface);
  }
  .live-face {
    color: var(--visual);
  }
  .live-sound {
    color: var(--audio);
  }
  .generated {
    font-size: 12px;
    color: var(--control, var(--visual));
    background: var(--accent-soft);
    white-space: normal;
    text-align: left;
    padding: 8px 16px;
  }
  .generated span {
    flex: 1;
    display: -webkit-box;
    -webkit-line-clamp: 3;
    line-clamp: 3;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .find {
    gap: 6px;
    min-height: 38px;
  }
  .find input {
    width: 100%;
    border: none;
    box-shadow: none;
    padding: 6px 0;
  }
  .stream {
    flex: 1;
    min-height: 0;
    overflow: auto;
    overscroll-behavior: contain;
    padding: 7px;
    position: relative;
    scrollbar-gutter: stable;
  }
  .entry {
    display: flex;
    align-items: center;
    position: relative;
    border-radius: 10px;
    padding-right: 6px;
  }
  .open-moment {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr);
    align-items: baseline;
    text-align: start;
    gap: 12px;
    padding: 11px 6px 11px 10px;
    border-radius: 10px;
    flex: 1;
    font-size: 13px;
    white-space: normal;
  }
  .stamp,
  .by,
  small,
  .foot button {
    color: var(--steel);
    font-size: 12px;
    font-weight: 450;
  }
  .headline {
    display: flex;
    align-items: center;
    gap: 7px;
  }
  .headline b {
    font-size: 14px;
    font-weight: 600;
  }
  .copy {
    min-width: 0;
    line-height: 1.55;
  }
  .quote,
  .line {
    display: -webkit-box;
    overflow: hidden;
    overflow-wrap: anywhere;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    margin-top: 3px;
  }
  .quote {
    color: var(--slate);
    font-size: 13px;
  }
  .pause {
    color: var(--success);
    margin-right: 8px;
  }
  .line {
    font-size: 14px;
    -webkit-line-clamp: 4;
    line-clamp: 4;
  }
  .symbol {
    color: var(--visual);
    display: inline-flex;
  }
  .symbol.vocal {
    color: var(--audio);
  }
  .symbol.gold {
    color: var(--mark);
  }
  .symbol.dialogue,
  .symbol.gesture {
    color: var(--success);
  }
  .entry:hover {
    background: var(--surface);
  }
  .entry.hot {
    background: var(--accent-soft);
  }
  .entry.hot .stamp {
    color: var(--control, var(--visual));
  }
  .listen {
    width: 26px;
    height: 26px;
    color: var(--slate);
    opacity: 0;
    flex: none;
  }
  .entry:hover .listen,
  .entry:focus-within .listen,
  .hot .listen {
    opacity: 1;
  }
  .listen:hover {
    background: var(--ink);
    color: white;
  }
  .foot {
    border-bottom: 0;
    border-top: 1px solid var(--line);
    min-height: 38px;
  }
  .foot button {
    gap: 6px;
  }
  .foot button:hover {
    color: var(--ink);
  }
  .extra {
    display: flex;
    margin: 14px auto;
    font-size: 13px;
  }
  .empty {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    padding: 20px;
    text-align: center;
    height: 100%;
    gap: 14px;
    font-size: 13px;
    color: var(--steel);
  }
</style>
