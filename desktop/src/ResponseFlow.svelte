<script lang="ts">
  import { tr, observation } from './i18n.svelte'
  import {
    ArrowLeft,
    ArrowRight,
    AudioLines,
    BookOpenCheck,
    ChevronDown,
    Hand,
    Pause,
    Play,
    ScanFace,
  } from '@lucide/svelte'
  import { formatTime } from './api'
  import { withinEpisode, type Moment, type Transition } from './responseMoments'
  import { turnPreview } from './turnPreview'
  import { speakerLabel } from './presentation'
  import { pairLabels, type Deviation, type Episode, type Lane } from './responses'

  let {
    episode,
    moments,
    focus,
    position,
    jump,
    replay,
    replaying,
    replayDisabled,
    speakerNames,
    openStudy,
    editAnswer,
    editFragment,
    perspectives,
    choosePerspective,
    back,
  }: {
    episode: Episode
    moments?: Moment[]
    focus?: Transition
    position: number
    jump: (ms: number) => void
    replay?: () => void
    replaying?: boolean
    replayDisabled?: boolean
    speakerNames?: Record<string, string>
    openStudy?: () => void
    editAnswer?: () => void
    editFragment?: (id: string) => (() => void) | undefined
    perspectives?: { face: string; title: string }[]
    choosePerspective?: (face: string) => void
    back?: () => void
  } = $props()

  const names = $derived({ face: tr('面部'), voice: tr('声音'), body: tr('肢体') })
  const icons = { face: ScanFace, voice: AudioLines, body: Hand }
  const channels: Lane[] = ['face', 'voice', 'body']
  const number = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2, useGrouping: false })
  const who = (id: string) => (id ? speakerLabel(id, speakerNames) : tr('发言人未定'))
  const span = $derived(Math.max(1, episode.to_ms - episode.from_ms))
  const standalone = $derived(episode.pair_status === 'window')
  const exchange = $derived(episode.pair_status === 'exchange')
  const historyLength = (d: Deviation) => tr(d.basis) || (d.n ? tr('此前 ') + d.n + tr(' 个有效样本') : tr('个人参照积累中'))
  const moment = (a: number, b: number) => formatTime(a) + ' – ' + formatTime(b)
  const inside = (a: number, b: number) => position >= a && position < b
  const owner = (lane: Lane) =>
    lane === 'voice'
      ? episode.speaker_id
        ? who(episode.speaker_id)
        : tr('音轨')
      : episode.face?.toUpperCase() || tr('画面')
  const timing = $derived(episode.phases.find((p) => p.key === 'gap' || p.key === 'overlap'))
  const points = $derived([
    { name: tr('起点'), at: episode.onset_ms },
    { name: tr('峰值'), at: episode.peak_ms },
    { name: tr('回到常态'), at: episode.recovery_ms },
  ])
  const warnings = $derived.by(() => {
    const notes = [...new Set(episode.flags.filter(Boolean))]
    if (
      episode.face &&
      episode.speaker_id &&
      !episode.linked &&
      !notes.some((v) => /人脸|声画|归属/.test(v) && /尚未|未确认|不明|未核对/.test(v))
    )
      notes.unshift(episode.face.toUpperCase() + tr(' 与') + who(episode.speaker_id) + tr(' 的对应关系未确认'))
    if (episode.clipped && !notes.some((v) => /截断|截取|不完整/.test(v))) notes.push(tr('只显示已观察部分'))
    return notes.map(observation)
  })
  const previewCount = $derived(Math.min(2, Math.max(1, episode.deviations.filter((d) => d.changed).length)))
  let textId = $state<string>()
  let allId = $state<string>()
  let transitionsId = $state<string>()
  const showText = $derived(textId === episode.id)
  const showAll = $derived(allId === episode.id)
  const transitions = $derived(withinEpisode(episode, moments))
  const showTransitions = $derived(transitionsId === episode.id)
  const visibleTurns = $derived(
    showTransitions
      ? transitions
      : turnPreview(
          transitions,
          episode.face,
          moments?.filter((m) => m.start_ms >= episode.from_ms && m.end_ms <= episode.to_ms),
          focus,
        ),
  )
  const transitionTip = $derived(tr('点击回看这段变化'))
  let hover = $state<number>()
  const features = $derived(showAll ? episode.deviations : episode.deviations.slice(0, previewCount))

  function deltaText(ms: number) {
    if (!ms) return tr('无间隔')
    const amount = Math.abs(ms)
    const elapsed = amount < 100 ? amount + tr(' 毫秒') : number.format(amount / 1000) + tr(' 秒')
    return (ms < 0 ? tr('重叠 ') : tr('间隔 ')) + elapsed
  }
  function value(v: number, unit: string) {
    if (!Number.isFinite(v)) return '—'
    return number.format(v) + (unit && !/^[%°]/.test(unit) ? ' ' : '') + tr(unit).trim()
  }

  // All lanes share media time. Draw a rectangle for each measured interval:
  // connecting samples would invent motion through missing data. One unit
  // equals the threshold of the measured feature, not a likelihood.
  const x = (ms: number) => Math.max(0, Math.min(1000, (1000 * (ms - episode.from_ms)) / span))
  function trace(lane: Lane) {
    let low = '',
      high = ''
    for (const bin of episode.series[lane] ?? []) {
      const left = x(bin.start_ms),
        right = x(bin.end_ms)
      if (left >= right || !Number.isFinite(bin.ratio)) continue
      const top = 18 - 6 * Math.min(3, Math.max(0, bin.ratio))
      const bar = 'M' + left + ' 20V' + top + 'H' + right + 'V20Z'
      if (bin.ratio >= 1) high += bar
      else low += bar
    }
    return { lane, low, high }
  }
  const traces = $derived(channels.map(trace).filter((line) => line.low || line.high))
  const dialogue = $derived([
    { label: exchange ? tr('前句') : tr('提问'), a: episode.question_ms, b: episode.question_end_ms },
    { label: exchange ? tr('后句') : tr('回答'), a: episode.answer_ms, b: episode.answer_end_ms },
  ])
  const inView = $derived(inside(episode.from_ms, episode.to_ms))
  function timeAt(event: MouseEvent) {
    const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
    const fraction = Math.max(0, Math.min(1, (event.clientX - rect.left) / Math.max(1, rect.width)))
    return Math.min(episode.to_ms - 1, episode.from_ms + Math.floor(fraction * span))
  }
</script>

{#snippet quote(index: number, id: string, words: string)}
  {@const d = dialogue[index]}
  <button class="quote" class:live={inside(d.a, d.b)} title={moment(d.a, d.b)} onclick={() => jump(d.a)}>
    <span class="tag">{observation(d.label)}</span>
    <span class="who ellipsis" title={who(id)}>{who(id)}</span>
    <span class:ellipsis={!showText}>{words || tr('无转写')}</span>
  </button>
{/snippet}

{#snippet feature(d: Deviation)}
  {@const Icon = icons[d.lane]}
  <div class="feature" class:changed={d.changed} class:live={inside(d.start_ms, d.end_ms)}>
    <button class="metric" title={moment(d.start_ms, d.end_ms)} onclick={() => jump(d.at_ms)}>
      <span class="channel" data-lane={d.lane} title={names[d.lane]}><Icon size={14} /></span>
      <span class="metric-name"><small>{owner(d.lane)}</small> {tr(d.name)}</span>
      <span class="values time">
        {#if d.n > 0 && Number.isFinite(d.baseline)}
          <span title={tr("个人参照")}>{value(d.baseline, d.unit)}</span>
          <ArrowRight size={13} />
        {/if}
        <b>{value(d.value, d.unit)}</b>
      </span>
    </button>
    <div class="reference">
      {#if d.samples.length}
        <details>
          <summary title={tr("查看个人参照样本")}>{historyLength(d)} <ChevronDown size={13} /></summary>
          <div class="samples">
            {#each d.samples as ms}
              <button class="time" title={tr("查看参照样本")} onclick={() => jump(ms)}>{formatTime(ms)}</button>
            {/each}
          </div>
        </details>
      {:else}<small>{historyLength(d)}</small>{/if}
      <button class="time stamp" title={tr("跳到这项变化最明显的时刻")} onclick={() => jump(d.at_ms)}>
        {formatTime(d.at_ms)}
      </button>
    </div>
    {#if d.supported === false}
      <small class="reference">{tr("形态读数未同步，未计入提示")}</small>
    {/if}
  </div>
{/snippet}

<div class="response">
  <div class="head">
    {#if back}
      <button class="icon small" aria-label={tr("返回列表")} onclick={back}><ArrowLeft size={16} /></button>
    {/if}
    <b title={moment(episode.from_ms, episode.to_ms)}>{tr(pairLabels[episode.pair_status])}</b>
    <span class="spacer"></span>
    {#if openStudy}
      <button class="text-button" onclick={openStudy}
        ><BookOpenCheck size={14} />{standalone ? tr('复核片段') : tr('核对原话')}</button
      >
    {/if}
    {#if replay}
      <button
        class="primary compact"
        disabled={replayDisabled}
        onclick={replay}
        title={moment(episode.from_ms, episode.to_ms)}
      >
        {#if replaying}<Pause size={12} />{tr("暂停")}{:else}<Play size={12} fill="currentColor" />{tr("回放")}{/if}
      </button>
    {/if}
  </div>
  {#if perspectives?.length && choosePerspective}
    <div class="perspectives" role="group" aria-label={tr("本段画面人物")}>
      <small>{tr("画面人物")}</small>
      {#each perspectives as view}
        <button
          type="button"
          aria-pressed={(episode.face ?? '') === view.face}
          title={observation(view.title)}
          onclick={() => choosePerspective?.(view.face)}>{view.face.toUpperCase() || tr('自动')}</button
        >
      {/each}
    </div>
  {/if}
  {#key episode.id + '/' + episode.face}
    <div class="content">
      {#if !standalone}
        <section class="quotes">
          {@render quote(0, episode.question_speaker, episode.question_text)}
          <div class="pause">
            {#if episode.gap_ms != null}
              <button
                onclick={() => jump(timing?.start_ms ?? Math.min(episode.question_end_ms, episode.answer_ms))}
              >
                {deltaText(episode.gap_ms)}
              </button>
            {/if}
            <span class="spacer"></span>
            {#if editAnswer}
              <button type="button" onclick={editAnswer} title={tr("校订本句发言人、原话与回应哪句")}
                >{tr("校订问答")}</button
              >
            {/if}
            {#if episode.question_text || episode.answer_text}
              <button aria-expanded={showText} onclick={() => (textId = showText ? undefined : episode.id)}>
                {showText ? tr('收起') : tr('展开原话')}<ChevronDown size={12} />
              </button>
            {/if}
          </div>
          {@render quote(1, episode.speaker_id, episode.answer_text)}
          {#each episode.unattributed ?? [] as line}
            {@const correct = editFragment?.(line.id)}
            <div class="pause">
              <button
                type="button"
                onclick={() => jump(line.start_ms)}
                title={moment(line.start_ms, line.end_ms)}
              >
                {formatTime(line.start_ms, false)}  {tr("发言人未明")}
              </button>
              <span class="spacer"></span>
              {#if correct}
                <button type="button" onclick={correct}>{tr("校订短句")}</button>
              {/if}
            </div>
          {/each}
        </section>
      {/if}
      <section class="reading">
        {#if focus}
          <h3>{owner(focus.lane)} {observation(focus.label)}</h3>
          {#if episode.status === 'change' && !episode.title.includes(focus.label)}
            <p>{tr("本段主要变化")} {observation(episode.title)}</p>
          {/if}
        {:else}
          <h3>{observation(episode.title)}</h3>
        {/if}
        {#if episode.meaning && episode.meaning !== episode.title}<p>{observation(episode.meaning)}</p>{/if}
        {#if warnings.length}
          <small class="note">{warnings.join(tr('，'))}</small>
        {/if}
        {#if episode.status === 'change' || points.some((p) => p.at != null)}
          <div class="landmarks">
            {#each points as point, i}
              {#if point.at != null}
                {@const ms = point.at}
                <button class:live={position === ms} onclick={() => jump(ms)}>
                  <small>{tr(point.name)}</small>
                  <b class="time">{formatTime(ms)}</b>
                </button>
              {:else}
                <div>
                  <small>{tr(point.name)}</small>
                  <span>{i === 0 && episode.peak_ms != null ? tr('起始已偏离') : tr('未观察到')}</span>
                </div>
              {/if}
            {/each}
          </div>
        {/if}
      </section>
      {#if transitions.length}
        <section class="turning" aria-label={tr("片段内转折")} title={transitionTip}>
          <div class="caption">
            <b>{tr("片段内转折")}</b>
            {#if transitions.length > 2}
              <span class="spacer"></span>
              <button
                class="more"
                aria-expanded={showTransitions}
                onclick={() => (transitionsId = showTransitions ? undefined : episode.id)}
              >
                {showTransitions ? tr('收起') : tr('查看全部 ') + transitions.length + tr(' 条')}<ChevronDown size={13} />
              </button>
            {/if}
          </div>
          {#each visibleTurns as t}
            <button
              class="transition"
              class:live={inside(t.start_ms, t.end_ms)}
              onclick={() => jump(t.at_ms)}
              title={owner(t.lane) + ' ' + observation(t.label) + '\n' + transitionTip}
            >
              <small class="time">{formatTime(t.at_ms)}</small>
              <small class="who ellipsis">{owner(t.lane)}</small>
              <span>{observation(t.label)}</span>
            </button>
          {/each}
        </section>
      {/if}
      {#if episode.phases.length}
        <section class="phases" aria-label={tr("分阶段观察")}>
          {#each episode.phases as phase}
            <button
              title={moment(phase.start_ms, phase.end_ms)}
              class:live={inside(phase.start_ms, phase.end_ms)}
              onclick={() => jump(phase.start_ms)}
            >
              <span class="phase-label">{tr(phase.label)}</span>
              <span class="description">{observation(phase.summary) || tr('暂无读数')}</span>
              <small class="time">{formatTime(phase.start_ms, false)}</small>
            </button>
          {/each}
        </section>
      {/if}
      {#if episode.smile_share || features.length || traces.length}
        <details class="readings">
          <summary>{tr("查看读数")}<ChevronDown size={14} /></summary>
          {#if episode.smile_share}
            {@const share = episode.smile_share}
            <p
              class="smile-share"
              title={tr("只计入有笑容读数的画面，每半秒取中位数。笑容分数达到 70% 计入占比。")}
            >
              {standalone ? tr('片段') : exchange ? tr('后句') : tr('回答')}{tr("期间")} {episode.face?.toUpperCase()} {tr("有效画面")} {share.visible_ms /
                1000} {tr("秒，笑容占")} {share.percent}%{#if share.prior_percent != null}{tr("，此前")} {share.prior_ms /
                  1000} {tr("秒占")}
                {share.prior_percent}%{/if}{tr("。")}
            </p>
          {/if}
          {#if features.length}
            <section class="features" aria-label={tr("个人参照与当前读数")}>
              {#each features as d}
                {@render feature(d)}
              {/each}
              {#if episode.deviations.length > previewCount}
                <button
                  class="more"
                  aria-expanded={showAll}
                  onclick={() => (allId = showAll ? undefined : episode.id)}
                >
                  {showAll ? tr('收起指标') : tr('查看全部 ') + episode.deviations.length + tr(' 项指标')}<ChevronDown
                    size={13}
                  />
                </button>
              {/if}
            </section>
          {/if}
          {#if traces.length}
            <section class="chart">
              <div class="caption">
                <b>{tr("偏离个人参照")}</b>
                <span class="spacer"></span>
                {#if hover != null}<span class="time">{formatTime(hover)}</span>
                {:else}<small
                    class="legend"
                    title={tr("柱高按各项提示门槛折算，深色表示达到门槛，空白处没有可比读数")}>{tr("提示门槛")}</small
                  >{/if}
              </div>
              <div class="graph">
                <div class="names">
                  {#if !standalone}
                    {#each dialogue as d}<span>{observation(d.label)}</span>{/each}
                  {/if}
                  {#each traces as t}<span data-lane={t.lane}>{names[t.lane]}</span>{/each}
                </div>
                <button
                  class="plot"
                  aria-label={tr("按时间定位，按回车跳到峰值或片段起点")}
                  onpointermove={(event) => (hover = timeAt(event))}
                  onpointerleave={() => (hover = undefined)}
                  onclick={(event) =>
                    jump(event.detail ? timeAt(event) : (episode.peak_ms ?? episode.from_ms))}
                >
                  {#if !standalone}
                    {#each dialogue as d, i}
                      <svg class="speech" viewBox="0 0 1000 14" preserveAspectRatio="none" aria-hidden="true">
                        <rect
                          x={x(d.a)}
                          y="4"
                          height="6"
                          width={Math.max(0, x(d.b) - x(d.a))}
                          rx="2"
                          fill={i ? 'var(--slate)' : '#a4adbc'}
                        />
                      </svg>
                    {/each}
                  {/if}
                  {#each traces as line}
                    <svg
                      data-lane={line.lane}
                      viewBox="0 0 1000 22"
                      preserveAspectRatio="none"
                      aria-hidden="true"
                    >
                      <path d={line.low} fill="currentColor" opacity=".34" />
                      <path d={line.high} fill="currentColor" />
                      <line
                        x1="0"
                        y1="12"
                        x2="1000"
                        y2="12"
                        stroke="var(--steel)"
                        stroke-dasharray="3 3"
                        vector-effect="non-scaling-stroke"
                        opacity=".55"
                      />
                      {#if line.lane !== 'voice'}
                        {#each episode.gaps as gap}
                          {#if gap.start_ms < episode.to_ms && (gap.end_ms > episode.from_ms || gap.start_ms === episode.from_ms)}
                            <rect
                              x={x(gap.start_ms)}
                              y="0"
                              height="22"
                              width={Math.max(4, x(gap.end_ms) - x(gap.start_ms))}
                              fill="var(--glass-tint, white)"
                            />
                          {/if}
                        {/each}
                      {/if}
                    </svg>
                  {/each}
                  {#if inView}<i style:left={x(position) / 10 + '%'}></i>{/if}
                  {#if hover != null}<i class="hover" style:left={x(hover) / 10 + '%'}></i>{/if}
                </button>
                <small class="time axes">
                  <span>{formatTime(episode.from_ms)}</span>
                  <span>{formatTime(episode.to_ms)}</span>
                </small>
              </div>
            </section>
          {/if}
        </details>
      {/if}
      {#if episode.observations.length}
        <details class="observations">
          <summary>{tr("观察记录（")}{episode.observations.length}{tr("）")}<ChevronDown size={14} /></summary>
          {#each episode.observations as obs}
            {@const Icon = icons[obs.lane]}
            <button
              class:live={inside(obs.start_ms, obs.end_ms)}
              title={moment(obs.start_ms, obs.end_ms)}
              onclick={() => jump(obs.at_ms)}
            >
              <span class="channel" data-lane={obs.lane}><Icon size={14} /></span>
              <span class="description"
                ><small>{obs.lane === 'voice' ? tr('音轨') : owner(obs.lane)}</small> {observation(obs.label)}</span
              >
              <small class="time">{formatTime(obs.at_ms)}</small>
            </button>
          {/each}
        </details>
      {/if}
    </div>
  {/key}
</div>

<style>
  .response {
    flex: 1;
    min-height: 0;
    min-width: 0;
    display: flex;
    flex-direction: column;
    font-size: 13px;
    line-height: 1.55;
    container-type: inline-size;
  }
  .head,
  .pause,
  .caption,
  .metric,
  .values,
  .reference,
  summary {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .head {
    flex: none;
    padding: 6px 12px 6px 9px;
    border-bottom: 1px solid var(--line);
  }
  .head .text-button {
    font-size: 12px;
    margin-right: 4px;
  }
  .head .primary {
    height: 29px;
    padding: 0 11px;
    font-size: 12px;
  }
  .perspectives {
    display: flex;
    align-items: center;
    gap: 3px;
    padding: 5px 14px;
    border-bottom: 1px solid var(--line);
    flex-wrap: wrap;
  }
  .perspectives small {
    margin-right: 4px;
  }
  .perspectives button {
    font-size: 12px;
    color: var(--slate);
    padding: 3px 10px;
    min-height: 24px;
  }
  .perspectives button:hover {
    background: var(--soft);
  }
  .perspectives button[aria-pressed='true'] {
    font-weight: 600;
    color: var(--control, var(--visual));
    background: var(--accent-soft);
  }
  .content {
    min-height: 0;
    flex: 1;
    overflow: auto;
    overscroll-behavior: contain;
    overflow-wrap: anywhere;
  }
  b {
    font-weight: 600;
  }
  small,
  .who,
  .pause,
  summary,
  .more,
  .reference {
    font-size: 12px;
    color: var(--steel);
  }
  .readings > summary {
    padding: 10px 14px;
    cursor: pointer;
    color: var(--slate);
  }
  .readings[open] > summary :global(svg) {
    transform: rotate(180deg);
  }
  .readings .smile-share {
    margin: 0 14px 8px;
    font-size: 12px;
    color: var(--slate);
  }
  section,
  .readings,
  .observations {
    padding: 10px 14px;
    border-bottom: 1px solid var(--line);
  }
  .readings {
    padding: 0;
  }
  .readings > section:last-child {
    border-bottom: 0;
  }
  .content > :last-child {
    border-bottom: 0;
  }
  .quote,
  .metric,
  .transition,
  .phases button,
  .observations button {
    width: 100%;
    padding: 5px 6px;
    border-radius: 7px;
    text-align: left;
    justify-content: flex-start;
    white-space: normal;
  }
  .quotes,
  .features,
  .turning,
  .phases {
    padding: 7px 8px;
  }
  .quote {
    display: grid;
    grid-template-columns: auto auto minmax(0, 1fr);
    gap: 8px;
    align-items: baseline;
    font-weight: 450;
  }
  .tag {
    font-weight: 600;
  }
  .who {
    max-width: 28cqw;
  }
  .pause {
    margin: 0 6px;
    flex-wrap: wrap;
  }
  .pause button {
    gap: 4px;
    height: 22px;
  }
  .pause button:first-child {
    color: var(--success);
  }
  .pause::before {
    content: '';
    margin: 0 7px 0 12px;
    height: 15px;
    border-left: 1px solid var(--line);
  }
  .live {
    background: var(--accent-soft, #edf3ff);
  }
  .quote:hover,
  .metric:hover,
  .transition:hover,
  .observations button:hover,
  .phases button:hover,
  .landmarks button:hover,
  .samples button:hover {
    background: var(--soft);
  }
  .pause button:hover,
  .more:hover,
  .reference button:hover,
  summary:hover {
    color: var(--control, var(--visual));
  }
  .reading h3 {
    line-height: 1.45;
  }
  .reading p {
    margin-top: 3px;
    color: var(--slate);
  }
  .note {
    display: block;
    margin-top: 4px;
  }
  .landmarks {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    background: var(--surface);
    border-radius: 9px;
    margin-top: 9px;
  }
  .landmarks > * {
    display: flex;
    flex-direction: column;
    gap: 1px;
    align-items: center;
    justify-content: center;
    border-radius: 8px;
    font-size: 12px;
    padding: 6px 0;
    color: var(--steel);
  }
  .landmarks b {
    color: var(--control, var(--visual));
    font-weight: 550;
  }
  .feature {
    border-radius: 8px;
    padding: 2px 0 4px;
  }
  .feature + .feature {
    margin-top: 4px;
  }
  .feature:not(.changed) b {
    color: var(--slate);
    font-weight: 500;
  }
  [data-lane='face'] {
    color: var(--visual);
  }
  [data-lane='voice'] {
    color: var(--audio);
  }
  [data-lane='body'] {
    color: var(--success);
  }
  .channel {
    display: flex;
    flex: none;
  }
  .metric {
    padding-block: 3px;
  }
  .metric-name {
    flex: 1;
    min-width: 0;
  }
  .values {
    flex-wrap: wrap;
    max-width: 62%;
    justify-content: flex-end;
    color: var(--steel);
    font-size: 12px;
  }
  .values b {
    color: var(--ink);
    font-size: 13px;
  }
  .reference {
    padding: 0 6px 0 26px;
    align-items: baseline;
  }
  .reference details {
    min-width: 0;
  }
  .stamp {
    margin-left: auto;
    flex: none;
  }
  summary {
    cursor: pointer;
    list-style: none;
    gap: 3px;
  }
  details[open] > summary :global(svg),
  button[aria-expanded='true'] :global(svg) {
    transform: rotate(180deg);
  }
  .samples {
    display: flex;
    gap: 3px;
    flex-wrap: wrap;
    max-height: 108px;
    overflow: auto;
    margin-top: 4px;
  }
  .samples button {
    padding: 3px 6px;
    background: var(--surface);
    border-radius: 5px;
  }
  .more {
    margin: 4px 6px;
    gap: 4px;
  }
  .turning .caption {
    margin: 0 6px 2px;
  }
  .turning .more {
    margin: 0;
  }
  .transition {
    padding-block: 3px;
    font-weight: 450;
  }
  .transition .time {
    flex: none;
  }
  .caption {
    min-height: 20px;
    font-size: 12px;
    margin-bottom: 6px;
  }
  .legend::before {
    content: '';
    display: inline-block;
    width: 18px;
    border-top: 1px dashed var(--steel);
    vertical-align: middle;
    margin-right: 5px;
  }
  .graph {
    display: grid;
    grid-template-columns: 35px minmax(0, 1fr);
  }
  .names span {
    display: block;
    line-height: 14px;
    font-size: 12px;
    color: var(--steel);
  }
  .names span[data-lane] {
    line-height: 22px;
    color: var(--slate);
  }
  .plot {
    position: relative;
    display: block;
    cursor: crosshair;
    border-radius: 0;
    overflow: hidden;
  }
  .plot:active {
    transform: none;
  }
  .plot svg {
    display: block;
    width: 100%;
    height: 22px;
  }
  .plot .speech {
    height: 14px;
  }
  .plot i {
    position: absolute;
    inset-block: 0;
    width: 1px;
    background: var(--ink);
    pointer-events: none;
  }
  .plot i.hover {
    opacity: 0.44;
  }
  .axes {
    grid-column: 2;
    display: flex;
    justify-content: space-between;
    margin-top: 2px;
  }
  .phases button,
  .observations button {
    display: flex;
    align-items: baseline;
  }
  .phase-label {
    flex: 0 0 42px;
    font-weight: 550;
  }
  .description {
    color: var(--slate);
    flex: 1;
    font-weight: 400;
  }
  .observations summary {
    color: var(--slate);
    font-size: 13px;
    justify-content: space-between;
  }
  .observations button {
    padding-inline: 0;
    align-items: center;
  }
  .observations button:first-of-type {
    margin-top: 7px;
  }
  @container (max-width: 330px) {
    .pause {
      gap: 4px;
    }
    .pause::before {
      margin: 0 3px 0 5px;
    }
    .head {
      gap: 3px;
    }
    .landmarks .time {
      font-size: 11px;
    }
    .values {
      gap: 3px;
    }
    .quote {
      gap: 6px;
    }
  }
</style>
