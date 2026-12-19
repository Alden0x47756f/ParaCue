<script lang="ts">
  import { tr } from './i18n.svelte'
  let {
    value = $bindable(1),
    help = false,
    commit,
  }: { value?: number; help?: boolean; commit?: (n: number) => void } = $props()
  const stops = [1, 2, 4, 8, 16, 32, 64]
  const step = $derived(Math.max(0, stops.indexOf(value)))
</script>

<div class="gpu-batch">
  <label>
    <span>{tr("GPU 并行帧数")} <strong>{value} {tr("帧")}</strong></span>
    <input
      type="range"
      aria-label={tr("GPU 并行帧数")}
      aria-valuetext={value + tr(' 帧')}
      min="0"
      max="6"
      step="1"
      value={step}
      oninput={(e) => (value = stops[e.currentTarget.valueAsNumber])}
      onchange={(e) => commit?.(stops[e.currentTarget.valueAsNumber])}
    />
  </label>
  <div class="stops" aria-hidden="true">
    {#each stops as n, i}
      <span class:current={n === value} style:left={(i / 6) * 100 + '%'}>{n}</span>
    {/each}
  </div>
  {#if help}<p class="small-text">
      {tr("实时播放最多合并 8 帧，采集逐帧处理。命令行批处理使用所选上限，显存不足时自动降档。")}
    </p>{/if}
</div>

<style>
  .gpu-batch {
    font-size: 13px;
    min-width: 0;
  }
  label {
    display: flex;
    flex-direction: column;
    gap: 7px;
  }
  label span {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
  }
  strong {
    font-size: 13px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
  }
  input {
    width: 100%;
    height: 18px;
    margin: 0;
  }
  .stops {
    position: relative;
    height: 18px;
    margin: 3px 8px 0;
    color: var(--steel);
    font-size: 11px;
  }
  .stops span {
    position: absolute;
    transform: translateX(-50%);
  }
  .stops .current {
    font-weight: 700;
    color: var(--ink);
  }
  p {
    margin: 6px 0 0;
  }
</style>
