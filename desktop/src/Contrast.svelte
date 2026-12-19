<script lang="ts">
  import { tr } from './i18n.svelte'
  import { onMount } from 'svelte'
  import { LoaderCircle } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import { formatTime, parseTime, percent, problem, rpc } from './api'
  import {
    around,
    fits,
    evidenceText,
    preference,
    summary,
    requestSignals,
    type Comparison,
  } from './contrast'
  import { SignalReader } from './signalReader.svelte'
  import AlignedEvidence from './AlignedEvidence.svelte'

  let { close }: { close: () => void } = $props()
  const item = s.item!
  const turn = s.contrastTurn
  const segment = turn?.segment_id ?? s.selectionSegment
  const limit = item.segment_id ? s.allView.segments?.[segment] : undefined
  const low = Math.max(item.request.range.from_ms, limit?.[0] ?? 0)
  const high = Math.min(s.duration, item.request.range.to_ms ?? s.duration, limit?.[1] ?? s.duration)
  const nearby = around(s.position, low, high)
  const initial = turn ? [turn.start_ms, turn.end_ms] : (s.selection ?? nearby)
  let recorded = $state(s.canReadSignals)
  let face = $state(turn?.face_id || s.faceChoice)
  let from = $state(formatTime(initial[0]))
  let to = $state(formatTime(initial[1]))
  let start = $derived(parseTime(from)),
    end = $derived(parseTime(to))
  let valid = $derived(fits(low, high, start, end))
  const reader = new SignalReader(() =>
    recorded && valid ? requestSignals(item.id, segment, start, end, face, turn) : null,
  )
  let latest = $state.raw<Comparison | null>(null)
  let report = $derived(
    recorded
      ? reader.result
      : latest?.segment === segment && latest.from_ms === start && latest.to_ms === end
        ? latest
        : null,
  )
  let voice = $state(false)
  let busy = $state(false)
  let error = $state('')
  let pending = $state('')
  let view = $derived(report ? summary(report, voice) : null)
  let message = $derived(recorded ? reader.error : error)
  let alive = true
  const branches = $derived([
    ['V', tr('画面')],
    ['A', tr('声音')],
    ['T', tr('转写')],
    ['AT', tr('声文合判')],
  ] as const)

  function useRange(a: number, b: number) {
    from = formatTime(a)
    to = formatTime(b)
    error = ''
  }
  function setVoice(enabled: boolean) {
    voice = enabled
    try {
      localStorage.setItem(preference, enabled ? '1' : '0')
    } catch {
      /* Keep this dialog usable without storage. */
    }
  }
  function cancel() {
    if (!pending) return
    const ticket = pending
    pending = ''
    busy = false
    void rpc('compare_segment', { id: item.id, action: 'cancel', ticket }).catch(() => {})
  }
  onMount(() => {
    try {
      voice = localStorage.getItem(preference) === '1'
    } catch {
      /* Equal weights by default. */
    }
    if (s.canRecompute)
      void rpc<Comparison | null>('compare_segment', { id: item.id, action: 'last' })
        .then((saved) => {
          if (alive && saved && !latest && !busy) latest = saved
        })
        .catch(() => {})
    return () => {
      alive = false
      cancel()
    }
  })
  async function run() {
    if (recorded || !valid || busy || report) return
    const ticket = crypto.randomUUID()
    pending = ticket
    busy = true
    error = ''
    try {
      const result = await rpc<Comparison>('compare_segment', {
        action: 'run',
        ticket,
        id: item.id,
        segment,
        from_ms: start,
        to_ms: end,
      })
      if (alive && pending === ticket && s.item?.id === item.id) latest = result
    } catch (e) {
      if (alive && pending === ticket) error = problem(e).message
    } finally {
      if (pending === ticket) {
        busy = false
        pending = ''
      }
    }
  }
</script>

<section class="stack">
  {#if s.canReadSignals && s.canRecompute}
    <div class="row options">
      <div class="tabs" role="group" aria-label={tr("声画来源")}>
        <button
          class:active={recorded}
          disabled={busy}
          aria-pressed={recorded}
          onclick={() => (recorded = true)}>{tr("会话读数")}</button
        >
        <button
          class:active={!recorded}
          disabled={busy}
          aria-pressed={!recorded}
          onclick={() => (recorded = false)}>{tr("原片复算")}</button
        >
      </div>
      {#if turn}
        <button class="text-button" disabled={busy} onclick={() => useRange(turn.start_ms, turn.end_ms)}
          >{tr("按这句台词")}</button
        >
      {/if}
    </div>
  {/if}
  <div class="row range">
    <input aria-label={tr("声画起点")} bind:value={from} disabled={busy} oninput={() => (error = '')} />
    <span class="muted">{tr("至")}</span>
    <input aria-label={tr("声画终点")} bind:value={to} disabled={busy} oninput={() => (error = '')} />
    <span class="spacer"></span>
    <button class="text-button" disabled={busy} onclick={() => useRange(...nearby)}>{tr("按播放位置")}</button>
  </div>
  {#if !recorded || view?.weight != null || face || (report?.alignment?.faces.length ?? 0) > 1}
    <div class="row options">
      {#if !recorded || view?.weight != null}
        <div class="tabs" role="group" aria-label={tr("声画策略")}>
          <button class:active={!voice} aria-pressed={!voice} onclick={() => setVoice(false)}>{tr("等权")}</button>
          <button class:active={voice} aria-pressed={voice} onclick={() => setVoice(true)}>{tr("按语气加权")}</button>
        </div>
      {/if}
      {#if recorded && (face || (report?.alignment?.faces.length ?? 0) > 1)}
        <select aria-label={tr("画面人物")} bind:value={face}>
          <option value="">{tr("自动选脸")}</option>
          {#each [...new Set([...(report?.alignment?.faces ?? []), ...(face ? [face] : [])])] as id}
            <option value={id}>{id.toUpperCase()}</option>
          {/each}
        </select>
        {#if view?.weight == null && (report?.alignment?.faces.length ?? 0) > 1}
          <small>{tr("选择要查看的人脸")}</small>
        {/if}
      {:else if !recorded}
        <small>{tr("原片主脸 本机 CUDA")}</small>
      {/if}
    </div>
  {/if}
  {#if !valid}
    <p class="risk">{tr("请在当前片段内选择 0.5 到 30 秒。")}</p>
  {:else if busy}
    <div role="status" class="row working">
      <LoaderCircle class="spin" size={16} />{tr("正在读取选区画面和原声…")}
    </div>
  {:else if recorded && reader.loading && !report}
    <div role="status" class="row working"><LoaderCircle class="spin" size={16} />{tr("正在对齐会话读数…")}</div>
  {:else if view && report}
    <div class="read" aria-live="polite">
      <div class="row">
        {#if view.values}<span class="muted">{tr("整段倾向")}</span>{/if}<strong>{view.title}</strong>
        <span class="spacer"></span>
        {#if report.smile}<span class="badge">{tr("画面有笑容")}</span>{/if}
      </div>
      {#if view.weight !== null}
        <div class="row mix">
          <span>{tr("画面")} {percent(1 - view.weight)}</span><span class="spacer"></span>
          <span>{tr("声文")} {percent(view.weight)}</span>
        </div>
        <div class="bar"><i style:width={percent(1 - view.weight)}></i></div>
      {/if}
      {#if view.values || view.separate}
        <small>
          {#if !view.separate && view.why}
            {view.why} {view.source}
          {:else}
            {evidenceText(report)}
          {/if}
          {#if view.weight === 0.72}
            <br />
            {tr("声音有生气或悲伤线索，声文偏负。")}{view.previous === view.title
              ? tr('加权后倾向不变。')
              : tr('等权时为') + view.previous + tr('。')}
          {:else if voice && view.weight != null}
            <br />
            {view.reason}{tr("，沿用等权。")}
          {/if}
        </small>
      {/if}
    </div>
    {#if report.alignment}
      <AlignedEvidence info={report.alignment} {segment} {close} />
    {/if}
    {#if Object.keys(report.branches).length}
      <details>
        <summary>{tr("分路读数")}</summary>
        <table>
          <thead><tr><th>{tr("输入")}</th><th>{tr("负向")}</th><th>{tr("中性")}</th><th>{tr("正向")}</th></tr></thead>
          <tbody>
            {#each branches as [key, name]}
              {@const row = report.branches[key]}
              {#if row}<tr
                  ><th>{name}</th>{#each row as v}<td class:best={v === Math.max(...row)}>{percent(v, 1)}</td
                    >{/each}</tr
                >{/if}
            {/each}
            {#if view.values}
              {@const total = view.values}
              <tr class="total"
                ><th>{tr("整段")}</th>{#each total as v}<td class:best={v === Math.max(...total)}>{percent(v, 1)}</td
                  >{/each}</tr
              >
            {/if}
          </tbody>
        </table>
        {#if report.alignment}
          {@const a = report.alignment}
          <small class="meta">
            {#if a.face_id}{a.face_id.toUpperCase()} {report.vision_model ?? tr('画面不足')} {a.visual
                .samples} {tr("帧")}
              {#if a.visual.history_ms}
                {tr("，含选区前")} {(a.visual.history_ms / 1000).toFixed(2)} {tr("秒时序信息")}{/if}<br />{/if}
            {#if a.sound.edited}{tr("使用已校订台词，")}
            {/if}{#if a.sound.partial}{tr("仅用能定位的台词，")}
            {/if}
            {a.body_state === 'off'
              ? tr('未开启肢体分析')
              : a.body_state === 'unavailable'
                ? tr('肢体模型不可用')
                : tr('肢体动作仅供对照，不改变分数')}
          </small>
        {/if}
      </details>
    {/if}
  {:else if !recorded}
    <small
      >{voice
        ? tr('画面与声文分歧时，若声文偏负且有明显生气或悲伤语气，声文占比提高到 72%。')
        : tr('将画面和声文各按 50% 合并，判断整段的表达倾向。')}</small
    >
  {/if}
  {#if !recorded && !report && latest && !busy && latest.segment === segment}
    <button class="text-button previous" onclick={() => latest && useRange(latest.from_ms, latest.to_ms)}>
      {tr("上次结果")}　{formatTime(latest.from_ms)} – {formatTime(latest.to_ms)}
    </button>
  {/if}
  {#if valid && message}<p class="risk" role="alert">{tr(message)}</p>{/if}
</section>
<footer>
  {#if busy}<button class="secondary" onclick={cancel}>{tr("取消分析")}</button>
  {:else if recorded || report}<button class="primary" onclick={close}>{tr("完成")}</button>
  {:else}
    <button class="secondary" onclick={close}>{tr("关闭")}</button>
    <button class="primary" onclick={run} disabled={!valid}>{tr("分析选区")}</button>
  {/if}
</footer>

<style>
  section {
    line-height: 1.6;
  }
  .range,
  .options {
    flex-wrap: wrap;
  }
  .options {
    justify-content: space-between;
  }
  .options select {
    width: auto;
    min-width: 94px;
    font-size: 13px;
  }
  .meta {
    display: block;
    margin-top: 8px;
  }
  .range input:not([type='checkbox']) {
    flex: 0 1 116px;
    min-width: 0;
    width: 116px;
    text-align: center;
    font-variant-numeric: tabular-nums;
  }
  .read,
  .working {
    border-radius: 14px;
    padding: 14px 16px;
    background: var(--soft);
  }
  .read strong {
    font-size: 23px;
  }
  .read small {
    display: block;
    margin-top: 8px;
  }
  .mix {
    font-size: 13px;
    margin-top: 14px;
  }
  .bar {
    height: 6px;
    border-radius: 4px;
    overflow: hidden;
    background: var(--audio);
    margin: 6px 0 12px;
  }
  .bar i {
    display: block;
    height: 100%;
    background: var(--visual);
  }
  summary {
    cursor: pointer;
    font-size: 13px;
    color: var(--steel);
  }
  .previous {
    align-self: flex-start;
  }
  table {
    margin-top: 8px;
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
    font-variant-numeric: tabular-nums;
  }
  th,
  td {
    font-weight: 400;
    padding: 4px 0;
    text-align: right;
    color: var(--steel);
  }
  th:first-child {
    text-align: left;
  }
  .total {
    border-top: 1px solid var(--line);
  }
  .best,
  .total th {
    font-weight: 600;
    color: var(--ink);
  }
</style>
