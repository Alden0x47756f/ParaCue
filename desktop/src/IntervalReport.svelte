<script lang="ts">
  import { tr } from './i18n.svelte'
  import FocusTitle from './FocusTitle.svelte'
  import type { Snippet } from 'svelte'
  import { studio as s } from './studio.svelte'
  import { formatTime, modelBusy, rpc } from './api'
  import { ArrowUpRight } from '@lucide/svelte'
  let {
    jump,
    close,
    inferenceNote,
  }: { jump: (ms: number, segment?: number) => void; close: () => void; inferenceNote: Snippet } = $props()
  let run = $derived(s.item!.model_run!)
  let expanded = $state(false)
  let count = $state(60)
  let showDrafts = $state(false)
  let highlights = $derived(expanded ? s.selectedParts : s.visibleParts)
  let failure = $derived(s.parts.find((p) => p.error)?.error)
  const labels = $derived({
    waiting: tr('等待解析'),
    running: tr('分段分析中'),
    checking: tr('整体核对中'),
    completed: tr('整体核对完成'),
    failed: tr('分析中断'),
    interrupted: tr('上次退出时中断'),
    stopped: tr('已停止'),
  })
  const stop = () =>
    s.task(async () => {
      await rpc('cloud', { action: 'stop_intervals', id: s.item!.id })
      await s.refresh()
    })
</script>

{#if s.global?.moments.length || ((!s.global || showDrafts) && highlights.length)}
  {@render inferenceNote()}
{/if}
<section class="stack" aria-label={tr("分段与整体")}>
  <div class="row">
    <strong
      >{#if run.state === 'completed'}<FocusTitle text={labels[run.state]} />{:else}{labels[
          run.state
        ]}{/if}</strong
    ><span class="spacer"></span>
    <span class="small-text">{run.model} {tr("每")} {run.interval} {tr("秒")} {run.done} / {run.total}</span>
  </div>
  {#if run.failed || run.skipped}
    <small
      >{[run.failed && tr("请求失败 {0} 段", run.failed), run.skipped && tr("缺少观测 {0} 段", run.skipped)]
        .filter(Boolean)
        .join(tr('，'))}{#if failure && !run.error}
        {tr("，")}{tr(failure)}{/if}</small
    >
  {/if}
  {#if run.error}<p class="risk">{tr(run.error)}</p>{/if}
  {#if run.compact}<small>{tr("整体核对使用了压缩后的分段线索。")}</small>{/if}
  {#if s.global}
    {#if s.global.moments.length}
      <article>
        {#if s.global.moments.length !== 1 || s.global.summary !== s.global.moments[0].interpretation}
          <p>{s.global.summary}</p>
        {/if}
        {#each s.global.moments as m}
          <button class="result" onclick={() => jump(m.from_ms, m.segment)}>
            <b>{formatTime(m.from_ms, false)}<ArrowUpRight size={13} /></b>
            <span
              >{m.interpretation ||
                m.observation}{#if m.interpretation && m.interpretation !== m.observation}<small
                  >{m.observation}</small
                >{/if}</span
            >
          </button>
        {/each}
      </article>
    {:else}
      <p>{tr("没有筛出值得回看的片段。")}</p>
    {/if}
  {/if}
  {#if s.selectedParts.length}
    <div class="row">
      {#if s.global}
        <button class="text-button" aria-expanded={showDrafts} onclick={() => (showDrafts = !showDrafts)}>
          {showDrafts ? tr('收起分段初判') : tr('查看分段初判')}
        </button>
      {:else if highlights.length}
        <strong>{tr("分段初判")}</strong>
      {/if}
      <span class="spacer"></span>
      {#if (!s.global || showDrafts) && s.visibleParts.length !== s.selectedParts.length}
        <button
          class="text-button"
          onclick={() => {
            expanded = !expanded
            count = 60
          }}>{expanded ? tr('只看已播放') : tr('显示全部分段')}</button
        >
      {/if}
    </div>
    {#if !s.global || showDrafts}
      {#each highlights.slice(0, count) as p (p.from_ms)}
        <button class="result" class:current={p === s.nearPart} onclick={() => jump(p.from_ms, p.segment)}>
          <b>{formatTime(p.from_ms, false)}<ArrowUpRight size={13} /></b>
          <span
            >{p.summary}{#if p.observation && p.observation !== p.summary}<small>{p.observation}</small
              >{/if}</span
          >
        </button>
      {/each}
      {#if count < highlights.length}
        <button class="text-button" onclick={() => (count += 60)}>{tr("查看更多")}</button>
      {/if}
    {/if}
  {/if}
</section>
<footer>
  {#if modelBusy(s.item)}<button class="secondary" onclick={stop}>{tr("停止模型请求")}</button>{/if}
  <button class="primary" onclick={close}>{tr("关闭")}</button>
</footer>

<style>
  section {
    line-height: 1.65;
    overflow-wrap: anywhere;
  }
  article {
    background: var(--surface);
    border-radius: 14px;
    padding: 14px 16px;
  }
  p {
    margin-bottom: 8px;
  }
  .result {
    display: flex;
    align-items: flex-start;
    justify-content: flex-start;
    gap: 14px;
    font-size: 14px;
    text-align: left;
    white-space: normal;
    font-weight: 400;
    padding: 10px 12px;
    width: 100%;
    border-radius: 12px;
    line-height: 1.55;
  }
  .result:hover,
  .current {
    background: var(--accent-soft);
  }
  b {
    display: flex;
    align-items: center;
    gap: 3px;
    color: var(--control, var(--visual));
    font-size: 13px;
    flex: none;
    font-variant-numeric: tabular-nums;
  }
  small {
    display: block;
    font-size: 12px;
    color: var(--steel);
    margin-top: 4px;
  }
</style>
