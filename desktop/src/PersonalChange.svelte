<script lang="ts">
  import { tr } from './i18n.svelte'
  import { changeLabel, timeSpan, type Personal } from './reaction'
  let { data }: { data: Personal } = $props()
  const entries = $derived(Object.entries(data.center).filter(([key]) => data.current[key] != null))
</script>

{#if entries.length}
  <details class="personal">
    <summary>{tr("个人参照")}　{data.changes.length ? changeLabel(data.changes[0]) : tr('未见明显偏移')}</summary>
    <p>
      {data.from_ms != null && data.to_ms != null
        ? timeSpan(data.from_ms, data.to_ms) + ' '
        : ''}{tr("同一轨迹此前")} {data.n} {tr("个有效秒的中位数 → 选段均值")}
    </p>
    <div>
      {#each entries as [key, from]}
        <span class:changed={data.changes.some((d) => d.key === key)}
          >{changeLabel({ key, from, to: data.current[key] })}</span
        >
      {/each}
    </div>
  </details>
{:else}
  <p class="hint">{tr("个人参照还缺少连续读数，需在同一轨迹上积累至少 5 个有效秒。")}</p>
{/if}

<style>
  .personal {
    font-size: 13px;
    font-variant-numeric: tabular-nums;
    line-height: 1.6;
  }
  summary {
    font-weight: 550;
    cursor: pointer;
  }
  div {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(146px, 1fr));
    gap: 5px;
    color: var(--slate);
  }
  .changed {
    color: var(--control, var(--visual));
    font-weight: 550;
  }
  p {
    font-size: 12px;
    line-height: 1.6;
    color: var(--steel);
    margin: 6px 0;
  }
</style>
