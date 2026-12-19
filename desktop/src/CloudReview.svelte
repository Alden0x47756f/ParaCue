<script lang="ts">
  import { tr } from './i18n.svelte'
  import { onMount, onDestroy } from 'svelte'
  import { Cloud, LoaderCircle, ArrowUpRight, Settings2 } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import { CloudEditor, cancelCloud, protocols } from './cloud.svelte'
  import { rpc, formatTime, parseTime, problem } from './api'
  import CloudForm from './CloudForm.svelte'
  import IntervalReport from './IntervalReport.svelte'
  import Captions from './CaptionRepair.svelte'
  let { close }: { close: () => void } = $props()
  const editor = new CloudEditor()
  const item = s.item!
  const segment = s.selectionSegment
  const previous =
    s.review?.segment === segment &&
    (!s.selection || (s.selection[0] === s.review.from_ms && s.selection[1] === s.review.to_ms))
      ? s.review
      : undefined
  const limits = item.segment_id ? s.allView.segments?.[segment] : undefined
  const low = Math.max(item.request.range.from_ms, limits?.[0] ?? 0)
  const high = Math.min(
    item.request.range.to_ms ?? s.duration,
    s.duration,
    limits?.[1] ?? (item.progress_ms || s.duration),
  )
  const from = Math.max(low, Math.min(s.position - 30000, high - 600000))
  const range = s.selection ?? [from, Math.min(high, from + 600000)]
  let begin = $state(formatTime(range[0]))
  let finish = $state(formatTime(range[1]))
  let left = $derived(parseTime(begin)),
    right = $derived(parseTime(finish))
  let validation = $derived(
    !(left >= low && right <= high && right > left)
      ? limits
        ? tr('请选择同一连续片段内的范围。')
        : tr('请选择有效的时间范围。')
      : right - left > 600000
        ? tr('单次最多分析 10 分钟')
        : '',
  )
  let report = $state.raw(s.fromTimeline ? undefined : previous)
  let ticket = $state('')
  let editing = $state(false)
  let saving = $state(false)
  let error = $state('')
  let lines = $state<number>()
  let lineError = $state('')
  let repairing = $derived(!!s.item?.repairing)
  let waitingForSpeech = $derived(s.running && (s.item?.ready_ms ?? 0) < right)
  $effect(() => {
    if (
      editing ||
      report ||
      validation ||
      ticket ||
      !editor.active ||
      !item.request.channels.includes('audio') ||
      (item.model_run && s.reportPage === 'intervals')
    )
      return
    const from_ms = left,
      to_ms = right
    // Count only whole finalized utterances, including data outside the watched overlay.
    // Refresh a running selection when committed speech catches up.
    const pending = waitingForSpeech
    let current = true
    lines = undefined
    lineError = ''
    if (repairing) return
    const timer = setTimeout(
      () => {
        void rpc<unknown[]>('cloud', { action: 'research_lines', id: item.id, segment, from_ms, to_ms })
          .then((rows) => {
            if (current) lines = rows.length
          })
          .catch((e) => {
            if (!current) return
            if (problem(e).code === 'EMPTY') lines = 0
            else lineError = problem(e).message
          })
      },
      pending ? 120 : 70,
    )
    return () => {
      current = false
      clearTimeout(timer)
    }
  })
  let alive = true
  onMount(() => {
    void editor.load()
  })
  onDestroy(() => {
    alive = false
    cancelCloud(ticket)
  })
  async function save() {
    if (saving || editor.ticket) return
    saving = true
    error = ''
    try {
      if (!editor.dirty && !editor.active) throw Error(tr('请填写模型名称和接口地址。'))
      await editor.save()
      await editor.load()
      editing = false
    } catch (e) {
      error = problem(e).message
    } finally {
      saving = false
    }
  }
  async function run() {
    if (ticket || !editor.active || validation) return
    const profile = editor.active
    const from_ms = left,
      to_ms = right
    ticket = crypto.randomUUID()
    error = ''
    try {
      const data = await rpc<Pick<import('./cloud.svelte').Report, 'summary' | 'moments' | 'speech_count'>>(
        'cloud',
        {
          action: 'review',
          ticket,
          id: item.id,
          segment,
          from_ms,
          to_ms,
          consent: true,
          profile,
        },
      )
      if (!alive || s.item?.id !== item.id || s.dialog !== 'cloud') return
      report = { ...data, model: profile.model, from_ms, to_ms, segment }
      s.review = report
    } catch (e) {
      if (problem(e).code !== 'CANCELLED') error = problem(e).message
    } finally {
      ticket = ''
    }
  }
  function jump(at: number, partSegment = segment) {
    s.locateSignal(partSegment, at)
    close()
  }
</script>

{#if !editing && item.model_run}
  <nav class="tabs modes" aria-label={tr("情绪分析模式")}>
    <button
      class:active={s.reportPage === 'review'}
      disabled={!!ticket || !!editor.ticket}
      onclick={() => {
        s.reportPage = 'review'
        error = ''
      }}>{tr("片段概览")}</button
    >
    <button
      class:active={s.reportPage === 'intervals'}
      disabled={!!ticket || !!editor.ticket}
      onclick={() => {
        s.reportPage = 'intervals'
        error = ''
      }}>{tr("分段与整体")}</button
    >
  </nav>
{/if}
{#snippet inferenceNote()}
  <p class="small-text inference-note">{tr("内容根据台词、表情、动作和语气推测，请酌情参考。")}</p>
{/snippet}
{#if !editing && item.model_run && s.reportPage === 'intervals'}
  <IntervalReport {jump} {close} {inferenceNote} />
{:else if report && !editing}
  {#if report.moments.length}{@render inferenceNote()}{/if}
  <div class="report">
    <div class="small-text">
      {report.model} {formatTime(report.from_ms)} – {formatTime(
        report.to_ms,
      )}{#if report.speech_count !== undefined}
        {' '}{report.speech_count} {tr("条完整台词")}{/if}
    </div>
    {#if !report.moments.length}
      <p>{tr("没有筛出值得回看的片段。")}</p>
    {:else if report.moments.length !== 1 || report.summary !== report.moments[0].interpretation}
      <p>{report.summary}</p>
    {/if}
    {#each report.moments as moment}
      <button class="moment" onclick={() => jump(moment.from_ms, moment.segment)}>
        <span class="time">{formatTime(moment.from_ms, false)}<ArrowUpRight size={14} /></span>
        <span
          >{moment.interpretation ||
            moment.observation}{#if moment.interpretation && moment.interpretation !== moment.observation}<small
              >{moment.observation}</small
            >{/if}</span
        >
      </button>
    {/each}
  </div>
  <footer>
    <button class="secondary" onclick={() => (report = undefined)}>{tr("更换范围")}</button>
    <button class="primary" onclick={close}>{tr("完成")}</button>
  </footer>
{:else if !editor.saved && !editor.invalid}
  <LoaderCircle size={18} class="spin" />
{:else if editing || !editor.active}
  <div class="stack">
    <CloudForm {editor} />
    {#if error}<div class="risk" role="alert">{tr(error)}</div>{/if}
  </div>
  <footer>
    <button
      class="secondary"
      onclick={() => {
        if (editor.active) {
          editor.choose(editor.active?.slot ?? editor.active?.protocol ?? 'openai')
          editing = false
          error = ''
        } else close()
      }}>{tr("取消")}</button
    >
    <button class="primary" disabled={!!editor.ticket || saving || editor.invalid} onclick={save}
      >{tr("保存配置")}</button
    >
  </footer>
{:else}
  <div class="stack">
    <button
      class="service"
      disabled={!!ticket}
      onclick={() => {
        editing = true
        error = ''
      }}
      title={tr("更改模型配置")}
    >
      <Cloud size={20} />
      <span class="destination"
        ><strong>{editor.active.model}</strong><small
          >{protocols[editor.active.protocol]} {editor.active.base_url}</small
        ></span
      >
      <span class="spacer"></span><Settings2 size={16} />
    </button>
    <div class="row range">
      {s.selection ? tr('时间轴选区') : tr('分析范围')}{#if item.segment_id > 0}
        {' '}{tr("片段")} {segment + 1}{/if}
      <span class="spacer"></span>
      <input disabled={!!ticket} aria-label={tr("分析起点")} bind:value={begin} />{tr("至")}
      <input disabled={!!ticket} aria-label={tr("分析终点")} bind:value={finish} />
    </div>
    <p class="small-text">
      {#if lines === 0}{tr("选区内暂无完整台词，将仅发送已有声画统计。")}{:else if lines !== undefined}{tr("将发送")} {lines} {tr("条完整台词、发言人编号和声画统计。")}{:else}{tr("将发送选区内的完整台词、发言人编号和声画统计。")}{/if}{tr("原始音视频留在本机。")}
    </p>
    {#if lines === 0 || repairing}<Captions {segment} />{/if}
    {#if error || validation || lineError}<div class="risk" role="alert">
        {tr(error || validation || lineError)}
      </div>{/if}
  </div>
  <footer>
    {#if ticket}
      <LoaderCircle size={16} class="spin" />{tr("正在分析")}
      <button class="secondary" onclick={() => cancelCloud(ticket)}>{tr("取消请求")}</button>
    {:else}
      <button class="secondary" onclick={close}>{tr("取消")}</button>
      <button class="primary" disabled={!!validation || s.item?.repairing} onclick={run}>{tr("发送并分析")}</button>
    {/if}
  </footer>
{/if}

<style>
  .inference-note {
    margin-bottom: 14px;
  }
  .modes {
    margin-bottom: 18px;
  }
  .service,
  .moment {
    justify-content: flex-start;
    text-align: left;
    line-height: 1.55;
    white-space: normal;
    overflow-wrap: anywhere;
    width: 100%;
    font-weight: 400;
    gap: 14px;
    border-radius: 14px;
    padding: 14px 16px;
  }
  .service {
    background: var(--surface);
    border: 1px solid var(--line);
  }
  .destination {
    min-width: 0;
  }
  small {
    display: block;
    font-size: 12px;
    color: var(--steel);
    margin-top: 3px;
    overflow-wrap: anywhere;
  }
  .range {
    margin-top: 10px;
  }
  .range input {
    font-variant-numeric: tabular-nums;
    width: 126px;
    text-align: center;
  }
  .report {
    line-height: 1.8;
    overflow-wrap: anywhere;
  }
  .report p {
    margin: 10px 0 14px;
  }
  .moment {
    align-items: flex-start;
    margin-bottom: 4px;
    background: color-mix(in srgb, var(--glass-tint) 75%, transparent);
  }
  .moment:hover,
  .service:hover {
    background: var(--accent-soft);
  }
  .moment small {
    font-size: 13px;
  }
  .time {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    flex: none;
    color: var(--control, var(--visual));
    font-size: 13px;
    font-weight: 600;
  }
</style>
