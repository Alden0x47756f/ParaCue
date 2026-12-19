<script lang="ts">
  import { tr } from './i18n.svelte'
  import { untrack } from 'svelte'
  import {
    ArrowLeft,
    Activity,
    ChevronUp,
    ChevronDown,
    Play,
    Pause,
    Pencil,
    ScanFace,
    AudioLines,
    Flag,
    BookOpenCheck,
    CornerUpLeft,
    Hand,
    ChevronRight,
  } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import { formatTime, zh, type Turn, type MetricKey } from './api'
  import { attribution, evidenceText, requestSignals, type AlignedAction } from './contrast'
  import { SignalReader } from './signalReader.svelte'
  import { durationText } from './body'
  import { speakerLabel } from './presentation'
  import { boundFace, measure, metricName, turnPause, type Moment } from './moments'
  import TurnEdit from './TurnEdit.svelte'
  let {
    moment: m,
    next,
    prevDisabled,
    nextDisabled,
  }: { moment: Moment; next: (step: number) => void; prevDisabled: boolean; nextDisabled: boolean } = $props()
  let editing = $state(untrack(() => s.takeResponseEdit(m)))
  const t = $derived(m.turn)
  const prior = $derived(m.question)
  const name = (v: Turn) => (v.speaker_id ? speakerLabel(v.speaker_id, s.item?.speaker_names) : tr('发言人待定'))
  const play = $derived(s.replayTo != null && s.playing)
  const metricKeys = $derived(Object.keys(t?.metrics ?? {}) as MetricKey[])
  const known = $derived(metricKeys.filter((k) => t?.metrics[k]?.center != null))
  const stats = $derived(t?.contour)
  const context = $derived([m.previous, m.next].filter((v): v is Turn => !!v?.text && v !== prior))
  const available = $derived(
    s.canReadSignals && t && t.end_ms - t.start_ms >= 500 && t.end_ms - t.start_ms <= 30000,
  )
  const reader = new SignalReader(() =>
    available && !editing && s.item && t
      ? requestSignals(s.item.id, t.segment_id, t.start_ms, t.end_ms, t.face_id || s.faceChoice, t)
      : null,
  )
  const report = $derived(reader.result)
  const aligned = $derived(report?.alignment)
  const cues = $derived(m.cues.filter((c) => !c.body || !aligned?.actions.some((a) => a.event_id === c.id)))
  function owner(action: AlignedAction, turn: Turn) {
    const linked = action.links.some(
      (l) => l.turn_id === turn.id && l.start_ms === action.start_ms && l.end_ms === action.end_ms,
    )
    return action.track_id.toUpperCase() + (linked && turn.speaker_id ? ' ' + name(turn) : '')
  }
  let history = $state<MetricKey>()
  const historyRows = $derived(
    history
      ? t?.metrics[history]?.sample_ids
          ?.map((id) => s.moments.byId.get(id)?.turn)
          .filter((v): v is Turn => !!v)
      : undefined,
  )
  function go(ms: number) {
    s.seek(ms, 0, true)
  }
  function back() {
    if (editing) editing = false
    else s.focusId = ''
  }
</script>

<div class="detail">
  <div class="head">
    <button class="icon small" aria-label={tr("返回列表")} onclick={back}><ArrowLeft size={16} /></button>
    <span class="time">{formatTime(m.start)} – {formatTime(m.end)}</span>
    <span class="spacer"></span>
    {#if !editing}
      <button class="icon small" aria-label={tr("上一条")} disabled={prevDisabled} onclick={() => next(-1)}
        ><ChevronUp size={16} /></button
      >
      <button class="icon small" aria-label={tr("下一条")} disabled={nextDisabled} onclick={() => next(1)}
        ><ChevronDown size={16} /></button
      >
    {/if}
  </div>
  <div class="body">
    {#if editing && t}
      <TurnEdit
        turn={t}
        close={() => {
          editing = false
          history = undefined
        }}
      />
    {:else}
      {#if t?.text}
        <section class="quotes">
          {#if prior}
            <button class="question" onclick={() => go(prior!.start_ms)}>
              <span class="caption">{t.pair_status === 'confirmed' ? tr('提问') : tr('上句')} {name(prior)}</span>
              <span class="word">{prior.text}</span>
            </button>
            {#if t.latency_ms != null || t.overlap_ms != null}
              <button
                class="gap"
                title={tr("跳到问答交界")}
                onclick={() =>
                  go(
                    Math.max(
                      prior!.start_ms,
                      Math.min(prior!.speech_ms?.[1] ?? prior!.end_ms, t!.start_ms) - 150,
                    ),
                  )}
              >
                <CornerUpLeft size={13} />{turnPause(t)}
              </button>
            {/if}
          {/if}
          <div class="row">
            <button class="caption" onclick={() => go(t!.start_ms)}
              >{name(t)}{t.edited ? tr(' 已校订') : ''}</button
            >
            <span class="spacer"></span>
            <button
              class="plain"
              onclick={() => {
                s.play = false
                editing = true
              }}><Pencil size={13} />{tr("校订")}</button
            >
          </div>
          <button class="word answer" onclick={() => go(t!.start_ms)}>{t.text}</button>
          {#if t.stale}<small>{tr("原话已更新，需重新核对。")}</small>{/if}
          {#if t.face_changed}<small>{tr("人脸轨迹有变化，请重新核对范围。")}</small>{/if}
          {#if t.face_id && t.face_ranges}
            <button
              class="link"
              title={t.face_ranges.map(([a, b]) => formatTime(a) + ' – ' + formatTime(b)).join(tr('、'))}
              onclick={() => go(t!.face_ranges![0][0])}
            >
              <ScanFace size={14} />{t.face_id.toUpperCase()} {tr("已确认")} {(
                t.face_ranges.reduce((total, [a, b]) => total + b - a, 0) / 1000
              ).toFixed(2)} {tr("秒")}
            </button>
          {/if}
        </section>
      {/if}
      {#if t && available}
        <section class="signals">
          <button
            class="cue contrast"
            onclick={() => s.compareTurn(t!)}
            aria-label={tr("这句的声画对照")}
            title={tr("查看这句的声画对照")}
          >
            <span>
              <b>{(report && evidenceText(report)) || tr('声画对照')}</b>
              {#if aligned}
                <small
                  >{[aligned.face_id?.toUpperCase(), attribution(aligned), report?.smile && tr('有笑容')]
                    .filter(Boolean)
                    .join(' ')}</small
                >
              {/if}
            </span>
            <ChevronRight size={15} />
          </button>
          {#each aligned?.actions ?? [] as action (action.event_id)}
            <button
              class="cue"
              title={formatTime(action.start_ms) + ' – ' + formatTime(action.end_ms)}
              onclick={() => s.locateSignal(m.segment, action.start_ms, action.track_id)}
            >
              <Hand size={15} color="var(--success)" />
              <span><span class="who">{owner(action, t)}</span>{zh(action.kind)}</span>
              <small class="time"
                >{formatTime(action.start_ms)}<br />{durationText(action.start_ms, action.end_ms)}</small
              >
            </button>
          {/each}
        </section>
      {/if}
      {#if cues.length || stats}
        <section class="signals">
          {#if stats}
            <button class="cue" onclick={() => go(stats!.at_ms)}>
              <AudioLines size={15} color="var(--audio)" />
              <span
                >{tr(metricName[stats.key])}
                {stats.key === 'pitch' ? Math.round(stats.from) : stats.from.toFixed(1)} → {measure(
                  stats.key,
                  stats.to,
                )}</span
              >
              <small>{tr("句首至句尾")}</small>
            </button>
          {/if}
          {#each cues as c}
            <button
              class="cue"
              title={c.body ? formatTime(c.start) + ' – ' + formatTime(c.end) : formatTime(c.at)}
              onclick={() => (c.body ? s.locateSignal(c.segment, c.at, c.face) : go(c.at))}
            >
              {#if c.body}<Hand size={15} color="var(--success)" />
              {:else if c.face}<ScanFace size={15} color="var(--visual)" />
              {:else if c.kind === 'marker'}<Flag size={15} color="var(--mark)" />
              {:else}<AudioLines size={15} color="var(--audio)" />{/if}
              <span
                >{#if c.face}<span class="who"
                    >{c.face.toUpperCase()}{t && boundFace(t, c) ? ' ' + name(t) : ''}</span
                  >
                {/if}{c.text}</span
              >
              <small class="time"
                >{formatTime(c.at)}{#if c.body}<br />{durationText(c.start, c.end)}{/if}</small
              >
            </button>
          {/each}
        </section>
      {/if}
      {#if t && metricKeys.length}
        <section class="stats">
          <details open={known.length > 0}>
            <summary>{known.length ? tr('与本人此前对比') : tr('声音读数')}</summary>
            {#each metricKeys as k}
              {@const value = t.metrics[k]!}
              <button
                class="values"
                disabled={!value.n}
                onclick={() => (history = history === k ? undefined : k)}
              >
                <span>{tr(metricName[k])}</span>
                <b>{measure(k, value.value)}</b>
                {#if value.delta != null}<span class:strong={value.changed}
                    >{measure(k, value.delta, true)}</span
                  >
                {:else if value.status === 'insufficient_coverage'}<small>{tr("覆盖不足")}</small>
                {:else if value.status === 'warming_up'}<small>{tr("积累中")}</small>{/if}
                {#if value.n}<small>{tr("前")} {value.n} {tr("次")}</small>{/if}
              </button>
              {#if history === k && historyRows?.length}
                <div class="past">
                  {#if value.center != null}{tr("中位数")} {measure(k, value.center)}{/if}
                  {#each historyRows as sample}
                    <button onclick={() => s.focusOn(s.moments.byId.get(sample.id)!, sample.start_ms)}>
                      <span class="time">{formatTime(sample.start_ms, false)}</span>
                      <span class="ellipsis">{sample.text || name(sample)}</span>
                      <b>{measure(k, sample.metrics[k]!.value)}</b>
                    </button>
                  {/each}
                </div>
              {/if}
            {/each}
          </details>
        </section>
      {/if}
      {#if context.length}
        <section>
          <details>
            <summary>{tr("前后文")}</summary>
            {#each context as line}
              <button class="related" onclick={() => s.focusOn(s.moments.byId.get(line.id)!, line.start_ms)}>
                <small>{formatTime(line.start_ms, false)} {name(line)}</small>{line.text}
              </button>
            {/each}
          </details>
        </section>
      {/if}
    {/if}
  </div>
  {#if !editing}
    <div class="actions">
      {#if t}
        <button class="plain" onclick={() => s.showResponses(m)}><Activity size={15} />{tr("反应过程")}</button>
      {/if}
      {#if t?.text}
        <button class="plain" onclick={() => s.reviewTurn(m)}><BookOpenCheck size={15} />{tr("核对原话")}</button>
      {/if}
      <span class="spacer"></span>
      {#if s.asset?.path && !s.capturing}
        <button class="primary compact" disabled={s.playLocked} onclick={() => s.replay(m)}>
          {#if play}<Pause size={13} />{tr("暂停")}{:else}<Play size={13} fill="currentColor" />{prior
              ? tr('回放问答')
              : tr('回放这段')}{/if}
        </button>
      {:else}<button class="secondary compact" onclick={() => go(m.at)}>{tr("定位")}</button>{/if}
    </div>
  {/if}
</div>

<style>
  .detail {
    display: flex;
    flex: 1;
    flex-direction: column;
    min-height: 0;
  }
  .head,
  .actions {
    display: flex;
    align-items: center;
    padding: 7px 10px;
    flex: none;
    gap: 4px;
    border-bottom: 1px solid var(--line);
  }
  .actions {
    border-bottom: 0;
    border-top: 1px solid var(--line);
    padding: 10px 16px;
  }
  .body {
    overflow: auto;
    flex: 1;
    min-height: 0;
    overflow-wrap: anywhere;
    font-size: 13px;
    line-height: 1.55;
  }
  .head .time,
  small,
  .caption,
  .plain,
  .who,
  .past {
    font-size: 12px;
    color: var(--steel);
  }
  .plain {
    gap: 5px;
  }
  .plain:hover,
  .caption:hover,
  .word:hover {
    color: var(--control, var(--visual));
  }
  section {
    border-bottom: 1px solid var(--line);
    padding: 12px 16px;
  }
  section:last-child {
    border: 0;
  }
  .quotes {
    padding-top: 14px;
  }
  .word,
  .related,
  .question {
    display: block;
    text-align: left;
    white-space: normal;
    overflow-wrap: anywhere;
    border-radius: 4px;
  }
  .question {
    color: var(--slate);
  }
  .question .caption {
    display: block;
    text-align: left;
  }
  .question .word {
    margin: 3px 0 9px;
    font-size: 14px;
  }
  .answer {
    font-size: 16px;
    line-height: 1.55;
    font-weight: 550;
    margin: 4px 0;
  }
  .gap,
  .link {
    color: var(--success);
    font-size: 12px;
    gap: 5px;
    margin-bottom: 9px;
  }
  .link {
    margin: 8px 0 0;
  }
  .signals,
  .stats {
    padding: 8px 10px;
  }
  .cue,
  .values,
  .past button {
    width: 100%;
    border-radius: 8px;
    display: flex;
    gap: 8px;
    padding: 7px;
    text-align: left;
    align-items: center;
    font-size: 13px;
    justify-content: flex-start;
    font-variant-numeric: tabular-nums;
  }
  .cue span {
    white-space: normal;
    overflow-wrap: anywhere;
  }
  .cue .who {
    margin-right: 6px;
  }
  .cue small.time {
    text-align: right;
  }
  .contrast {
    justify-content: space-between;
  }
  .contrast b {
    font-weight: 550;
  }
  .contrast span small {
    display: block;
    margin: 2px 0 0;
  }
  .cue small,
  .past b {
    flex: none;
    margin-left: auto;
    font-variant-numeric: tabular-nums;
  }
  .cue:hover,
  .values:enabled:hover,
  .past button:hover {
    background: var(--surface);
  }
  .values:disabled {
    opacity: 1;
    cursor: default;
  }
  .values {
    font-size: 12px;
    justify-content: space-between;
  }
  .values b,
  .past b {
    font-weight: 550;
  }
  .strong {
    color: var(--control, var(--visual));
    font-weight: 550;
  }
  .past {
    padding: 5px 7px;
    background: var(--surface);
    border-radius: 9px;
  }
  .past button {
    font-size: 12px;
    padding: 5px 2px;
  }
  .past button:hover {
    color: var(--ink);
  }
  summary {
    cursor: pointer;
    color: var(--slate);
    font-size: 13px;
  }
  .stats summary {
    padding: 4px 6px;
  }
  .related {
    margin-top: 9px;
  }
  .related small {
    display: block;
    text-align: left;
  }
</style>
