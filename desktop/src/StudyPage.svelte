<script lang="ts">
  import { tr, observation } from './i18n.svelte'
  import { onMount, tick, untrack } from 'svelte'
  import {
    AudioLines,
    Check,
    Copy,
    Crosshair,
    Hand,
    LoaderCircle,
    ScanFace,
    ChevronRight,
    ChevronLeft,
  } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import { formatTime, parseTime, problem, rpc } from './api'
  import {
    channelNames,
    cueName,
    durationLabel,
    observationText,
    periodNames,
    timeSpan,
    topPair,
    type Inspection,
    type Mark,
    type Reaction,
  } from './reaction'
  import PersonalChange from './PersonalChange.svelte'
  import StatementPanel from './StatementPanel.svelte'
  import ResponseFlow from './ResponseFlow.svelte'

  let { entry: source }: { entry: Inspection } = $props()
  const entry = untrack(() => source)
  const item = s.item!
  const { segment, origin } = entry
  const limits = $derived(
    s.item?.played_segments?.[segment] ?? (item.segment_id ? s.allView.segments?.[segment] : undefined),
  )
  const low = $derived(Math.max(item.request.range.from_ms, limits?.[0] ?? 0))
  const high = $derived(
    Math.min(
      item.request.range.to_ms ?? s.duration,
      limits?.[1] ?? (s.item?.progress_ms || s.duration),
      s.item?.segment_id === segment && s.item?.status !== 'completed'
        ? (s.item?.progress_ms ?? 0)
        : s.duration,
    ),
  )
  let tab = $state<'local' | 'model'>(origin === 'line' ? 'model' : 'local')
  let opened = $state(origin === 'line')
  let context = $state.raw<Inspection>(entry)
  let process = $state(!!entry.episode)
  let data = $state.raw<Reaction>()
  let face = $state(entry.face ?? '')
  let begin = $state(formatTime(entry.from_ms)),
    finish = $state(formatTime(entry.to_ms))
  let start = $derived(parseTime(begin)),
    end = $derived(parseTime(finish))
  let pending = $state(false),
    error = $state(''),
    copied = $state(false)
  let channel = $state<Mark['channel'] | ''>('')
  let selected = $state.raw<Mark>()
  let marks = $derived((data?.marks ?? []).filter((m) => !channel || m.channel === channel))
  let highlight = $derived(data?.marks.find((m) => m.highlight))
  let known = $derived([...new Set([...(data?.faces ?? []), ...(face ? [face] : [])])])
  let following = $state(origin === 'position' && s.isRealtime && segment === item.segment_id)
  let invalid = $derived(
    following && !data && high <= low
      ? ''
      : !(start >= low && end <= high && end > start)
        ? tr('请选择这个连续段内已分析的范围。')
        : end - start > 600000
          ? tr('一次最多查看 10 分钟，请缩短选段。')
          : '',
  )
  let changed = $derived(
    start !== (data?.from_ms ?? context.from_ms) || end !== (data?.to_ms ?? context.to_ms),
  )
  let generation = 0
  let list: HTMLDivElement
  let updating = false
  const anchor = untrack(() => Math.max(low, entry.to_ms - 120000))
  function freeze() {
    if (following && !opened && data) context = { ...entry, from_ms: data.from_ms, to_ms: data.to_ms }
    following = false
  }
  async function advance() {
    if (!following || pending || updating || s.seeking || s.item?.id !== item.id) return
    if (s.item.segment_id !== segment) {
      if (s.segment === s.item.segment_id && tab === 'local') s.inspect(undefined, true)
      return
    }
    if (high <= low || (data && high <= data.to_ms && data.watermark_seq === s.item.watermark_seq)) return
    updating = true
    try {
      await refresh(true)
    } finally {
      updating = false
    }
  }
  const channels = ['face', 'body', 'audio'] as const
  function jump(ms: number) {
    freeze()
    s.play = false
    s.locateSignal(segment, ms)
  }
  function pick(mark: Mark) {
    selected = mark
    jump(mark.at_ms)
  }
  async function refresh(live = false) {
    if (!live && invalid) return
    const seq = ++generation
    pending = !live || !data
    copied = false
    error = ''
    if (!live) {
      selected = undefined
      channel = ''
    }
    const request = {
      segment,
      from_ms: live ? Math.max(anchor, high - 120000) : start,
      to_ms: live ? high : end,
      face: face || undefined,
    }
    if (!live && (start !== context.from_ms || end !== context.to_ms || face !== (context.face ?? ''))) {
      context = { ...request, origin: 'selection' }
      opened = false
      tab = 'local'
    }
    try {
      const result = await rpc<Reaction>('study_observe', { id: item.id, ...request })
      if (seq === generation && (!live || following)) {
        const scroll = live && (!data || list.scrollHeight - list.scrollTop - list.clientHeight < 42)
        if (live) {
          begin = formatTime(result.from_ms)
          finish = formatTime(result.to_ms)
          if (!opened) context = { ...entry, ...request }
        }
        data = result
        s.inspectionFace = result.face ?? ''
        if (scroll) {
          await tick()
          if (list && following) list.scrollTop = list.scrollHeight
        }
      }
    } catch (e) {
      if (seq === generation && (!live || following)) {
        if (!live) {
          data = undefined
          s.inspectionFace = ''
        }
        error = problem(e).message
      }
    } finally {
      if (seq === generation) pending = false
    }
  }
  onMount(() => {
    if (following) void advance()
    else void refresh()
    const timer = setInterval(advance, 1200)
    return () => {
      clearInterval(timer)
      generation++
    }
  })
  async function copy() {
    if (!data) return
    try {
      await navigator.clipboard.writeText(observationText(data))
      copied = true
    } catch {
      error = tr('无法写入剪贴板，请检查系统权限。')
    }
  }
</script>

<section class="trace" aria-label={tr("动作与变化")}>
  <header>
    <strong>{tr("动作与变化")}</strong>
    {#if data}
      <nav class="filters" aria-label={tr("观察类别")}>
        <button
          aria-pressed={!channel}
          onclick={() => {
            channel = ''
            selected = undefined
          }}>{tr("全部")} {data.marks.length}</button
        >
        {#each channels as key}
          {#if data.counts[key]}<button
              aria-pressed={channel === key}
              onclick={() => {
                channel = key
                selected = undefined
              }}>{tr(channelNames[key])} {data.counts[key]}</button
            >{/if}
        {/each}
      </nav>
    {/if}
    <span class="spacer"></span>
    {#if s.isRealtime}
      <button
        class="text-button follow"
        aria-pressed={following}
        onclick={() => (following ? freeze() : s.inspect(undefined, true))}
      >
        {following ? tr('停止跟随') : tr('跟随分析')}
      </button>
    {/if}
    {#if data}<small class="span time" title={timeSpan(data.from_ms, data.to_ms)}
        >{formatTime(data.from_ms, false)} – {formatTime(data.to_ms, false)}</small
      >{/if}
  </header>
  <div class="marks" bind:this={list}>
    {#if pending}
      <p class="empty"><LoaderCircle size={17} class="spin" /> {tr("正在读取")}</p>
    {:else if marks.length}
      {#each marks as m}
        <button
          class="mark"
          class:selected={selected === m}
          onclick={() => pick(m)}
          title={timeSpan(m.from_ms, m.to_ms) + tr('　') + tr(m.tip)}
        >
          <span class="time">{formatTime(m.at_ms)}</span>
          {#if m.channel === 'face'}<ScanFace size={15} color="var(--visual)" />
          {:else if m.channel === 'body'}<Hand size={15} color="var(--control,var(--visual))" />
          {:else}<AudioLines size={15} color="var(--audio)" />{/if}
          <b>{cueName(m.kind)}{m.brief ? tr(' 短时') : m.continued ? tr(' 延续') : ''}</b>
          <small>{durationLabel(m)}</small>
          <span class="tip ellipsis">{m === selected ? timeSpan(m.from_ms, m.to_ms) : tr(m.tip)}</span>
          <ChevronRight size={14} />
        </button>
        {#if m === selected}<p class="selected-tip">{tr(m.tip)}</p>{/if}
      {/each}
    {:else}
      <p class="empty">
        {data?.flags.includes('multiple') && !data.face
          ? tr('在本地观察中选择要查看的人脸。')
          : data
            ? tr('选段内没有记录到动作或明显的语气变化。')
            : tr('请选择已分析的片段。')}
      </p>
    {/if}
  </div>
</section>

<section class="study-pane" aria-label={tr("测谎模式")}>
  <header>
    <nav class="methods" aria-label={tr("复核方式")}>
      <button class:active={tab === 'local'} onclick={() => (tab = 'local')}>{tr("本地观察")}</button>
      <button
        class:active={tab === 'model'}
        onclick={() => {
          opened = true
          tab = 'model'
        }}>{tr("大模型复核")}</button
      >
    </nav>
    <span class="spacer"></span>
    {#if tab === 'local'}
      {#if context.episode}
        <button class="text-button" onclick={() => (process = !process)}>
          {process ? tr('选段观察') : tr('反应过程')}
        </button>
      {/if}
      <button
        class="text-button follow"
        onclick={() => s.inspect(undefined, true)}
        title={tr("以当前播放位置重新选段")}><Crosshair size={15} />{tr("按播放位置")}</button
      >
    {/if}
  </header>
  {#if tab === 'local' && context.episode && process}
    {@const e = context.episode}
    <ResponseFlow
      episode={e}
      position={s.segment === e.segment_id ? s.position : -1}
      speakerNames={s.item?.speaker_names}
      {jump}
      replay={s.asset?.path && !s.capturing ? () => s.replayResponse(e) : undefined}
      replaying={s.replayingResponse(e)}
      replayDisabled={!s.canReplayResponse(e)}
      back={() => s.leaveInspection()}
    />
  {:else if tab === 'local'}
    <div class="content">
      <div class="range">
        {#if item.segment_id}<small>{tr("片段")} {segment + 1}</small>{/if}
        <input
          class="time"
          aria-label={tr("观察起点")}
          oninput={freeze}
          bind:value={begin}
          onkeydown={(e) => {
            if (e.key === 'Enter') void refresh()
          }}
        />
        <span>{tr("至")}</span>
        <input
          class="time"
          aria-label={tr("观察终点")}
          oninput={freeze}
          bind:value={finish}
          onkeydown={(e) => {
            if (e.key === 'Enter') void refresh()
          }}
        />
        <button
          class="secondary compact"
          disabled={!!invalid || pending}
          onclick={() => {
            freeze()
            void refresh()
          }}>{changed ? tr('应用') : tr('刷新')}</button
        >
      </div>
      {#if invalid || error}<div class="risk" role="alert">{tr(invalid || error)}</div>
      {:else if changed}<p class="muted">{tr("应用后更新选段。")}</p>{/if}
      {#if known.length || data?.face}
        <div class="row">
          <label
            >{tr("观察对象")}
            <select
              aria-label={tr("本地观察人脸")}
              value={face}
              disabled={pending || !!invalid}
              onchange={(e) => {
                freeze()
                face = e.currentTarget.value
                void refresh()
              }}
            >
              <option value="">{tr("自动")}{!face && data?.face ? ' ' + data.face.toUpperCase() : ''}</option>
              {#each known as f}<option value={f}>{tr("人脸")} {f.toUpperCase()}</option>{/each}
            </select>
          </label>
          {#if data?.flags.includes('absent')}<small>{tr("选段内没有这张脸")}</small>
          {:else if data?.flags.includes('gap')}<small>{tr("画面有中断")}</small>{/if}
        </div>
      {/if}
      {#if data && !pending && !changed}
        <article>
          <div class="row">
            <h2>{observation(data.title)}</h2>
            <span class="spacer"></span>
            {#if highlight}<button
                class="text-button time"
                title={tr("定位到这次变化")}
                onclick={() => {
                  if (highlight) {
                    channel = ''
                    pick(highlight)
                  }
                }}>{formatTime(highlight.at_ms)} ↗</button
              >{/if}
          </div>
          <p>{observation(data.meaning)}</p>
        </article>
        <div>
          <div class="row">
            <strong>{tr("前后对照")}</strong><span class="spacer"></span>
            {#if data.phases.some((p) => p.pitch_hz)}<small>{tr("音高取自全音轨")}</small>{/if}
          </div>
          {#each data.phases as p, i}
            <button
              class="phase"
              class:focus={i === 1}
              disabled={p.to_ms <= p.from_ms}
              title={timeSpan(p.from_ms, p.to_ms) + ' ' + p.n + tr(' 帧')}
              onclick={() => jump(p.from_ms)}
            >
              <span>{tr(periodNames[i])}</span><span>{topPair(p.scores)}</span><span
                >{p.pitch_hz ? p.pitch_hz + ' Hz' : '—'}</span
              >
            </button>
          {/each}
        </div>
        {#if data.personal}<PersonalChange data={data.personal} />{/if}
        {#if data.face && !item.request.modules.includes('body.action')}<small>{tr("本次未启用肢体动作。")}</small
          >{/if}
        <div class="row bottom">
          <button class="text-button" onclick={() => s.leaveInspection()}
            ><ChevronLeft size={14} />{tr("返回情绪分析")}</button
          >
          <span class="spacer"></span>
          <button class="secondary compact" onclick={copy}
            >{#if copied}<Check size={14} />{tr("已复制")}{:else}<Copy size={14} />{tr("复制观察")}{/if}</button
          >
        </div>
      {:else if pending}<p class="empty"><LoaderCircle size={16} class="spin" /> {tr("正在读取")}</p>{/if}
    </div>
  {/if}
  {#if opened}
    <div class="model" hidden={tab !== 'model'}>
      {#key context}<StatementPanel
          entry={context}
          liveEnd={following && tab === 'model' ? high : undefined}
          {low}
          {high}
          {jump}
          close={() => (tab = 'local')}
        />{/key}
    </div>
  {/if}
</section>

<style>
  section {
    display: flex;
    flex-direction: column;
    background: white;
    border: 1px solid var(--line);
    border-radius: 16px;
    min-width: 0;
    min-height: 0;
    overflow: hidden;
    font-size: 14px;
  }
  .trace {
    grid-column: 1;
    grid-row: 2;
  }
  .study-pane {
    grid-column: 2;
    grid-row: 1/-1;
  }
  header {
    display: flex;
    align-items: center;
    flex: none;
    padding: 0 17px;
    min-height: 50px;
    gap: 12px;
    border-bottom: 1px solid var(--line);
  }
  .trace header {
    min-height: 43px;
  }
  .methods,
  .filters {
    display: flex;
    align-items: center;
    gap: 18px;
  }
  .methods button {
    height: 49px;
    font-weight: 500;
    color: var(--steel);
    font-size: 15px;
    border-bottom: 2px solid transparent;
    border-radius: 0;
  }
  .methods .active {
    color: var(--ink);
    border-color: var(--ink);
    font-weight: 650;
  }
  .methods button:hover,
  .filters button:hover {
    color: var(--ink);
  }
  .filters {
    gap: 3px;
  }
  .filters button {
    padding: 4px 9px;
    font-size: 12px;
    color: var(--steel);
  }
  .filters button[aria-pressed='true'] {
    background: var(--accent-soft);
    color: var(--control, var(--visual));
    font-weight: 550;
  }
  .model {
    min-height: 0;
    overflow: hidden;
    flex: 1;
  }
  .marks,
  .content {
    min-height: 0;
    overflow: auto;
    flex: 1;
  }
  .marks {
    padding: 5px 9px;
  }
  .mark {
    display: grid;
    grid-template-columns: 83px 18px max-content 56px minmax(0, 1fr) 14px;
    align-items: center;
    gap: 7px;
    padding: 10px;
    border-radius: 9px;
    text-align: left;
    font-size: 13px;
    width: 100%;
  }
  .mark:hover,
  .phase:hover {
    background: var(--surface);
  }
  .mark.selected,
  .phase.focus {
    background: var(--accent-soft);
  }
  .mark b {
    font-weight: 550;
  }
  .time,
  .tip,
  small {
    color: var(--steel);
    font-size: 12px;
  }
  .selected-tip {
    margin: 4px 10px 9px;
    padding-left: 90px;
    line-height: 1.65;
    color: var(--slate);
    font-size: 13px;
  }
  .empty {
    display: flex;
    gap: 8px;
    align-items: center;
    justify-content: center;
    height: 100%;
    font-size: 13px;
    color: var(--steel);
  }
  .content {
    display: flex;
    flex-direction: column;
    gap: 16px;
    padding: 17px 19px 20px;
  }
  .content > * {
    flex: none;
  }
  .range,
  label {
    display: flex;
    gap: 8px;
    align-items: center;
    color: var(--slate);
    font-size: 13px;
    flex-wrap: wrap;
  }
  .range input {
    width: 110px;
    text-align: center;
    color: var(--ink);
    font-size: 13px;
    padding: 7px 6px;
  }
  select {
    width: 150px;
    padding: 6px 10px;
    font-size: 13px;
  }
  article {
    background: var(--surface);
    padding: 15px 16px;
    border-radius: 12px;
  }
  h2 {
    font-size: 17px;
    font-weight: 600;
    letter-spacing: -0.2px;
  }
  article p {
    line-height: 1.78;
    margin: 6px 0 0;
    color: var(--slate);
    font-size: 14px;
  }
  .phase {
    display: grid;
    grid-template-columns: 46px minmax(0, 1fr) 60px;
    text-align: left;
    border-radius: 8px;
    width: 100%;
    padding: 9px 10px;
    gap: 5px;
    font-size: 13px;
    font-variant-numeric: tabular-nums;
  }
  :global(html[lang='en']) .phase {
    grid-template-columns: 72px minmax(0, 1fr) 60px;
  }
  .phase span:last-child {
    text-align: right;
    color: var(--slate);
  }
  .row + .phase {
    margin-top: 6px;
  }
  .bottom {
    margin-top: auto;
    padding-top: 14px;
    border-top: 1px solid var(--line);
  }
  .follow,
  .bottom .text-button {
    gap: 5px;
    font-size: 13px;
  }
  @media (max-width: 1170px) {
    .trace .span,
    .tip {
      display: none;
    }
    .mark {
      grid-template-columns: 83px 18px 1fr 62px 14px;
    }
    .filters button {
      padding: 4px 6px;
    }
    .trace header {
      gap: 6px;
      padding: 0 11px;
    }
  }
</style>
