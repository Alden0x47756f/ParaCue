<script lang="ts">
  import { tr } from './i18n.svelte'
  import type { BodyModel } from './api'
  import { studio as s } from './studio.svelte'

  let {
    enabled,
    change,
    model = $bindable(),
    preference = false,
  }: {
    enabled: boolean
    change: (enabled: boolean) => void
    model: BodyModel
    preference?: boolean
  } = $props()
  let available = $derived(s.bodyAvailable)
  let filter = $derived(!!s.caps?.models?.['efficientdet_lite0.tflite']?.ready)
  const help = $derived({
    temporal: tr('结合连续画面中的脸、手腕和手指位置，合并同一次近脸动作。'),
    temporal_filtered: tr('额外检查杯子、手机等物品。可减少持物干扰，也可能截断连续动作。'),
    classic: tr('按手腕与脸的位置判断，连续三次识别到同一部位才记录。'),
  })
</script>

<div class="posture" class:preference>
  <label class="check" title={available ? tr('记录手臂移动、双臂交叉和手靠近脸部的动作') : tr('缺少姿态或手部模型')}>
    <input
      type="checkbox"
      disabled={!available}
      checked={enabled}
      onchange={(e) => change(e.currentTarget.checked)}
    />
    {preference ? tr('默认分析肢体动作') : tr('肢体动作')}
  </label>
  {#if enabled || preference}
    <select
      aria-label={preference ? tr('默认肢体模型') : tr('肢体模型')}
      title={help[model]}
      bind:value={model}
      disabled={!available}
    >
      <option value="temporal" title={help.temporal}>{tr("时序融合")}</option>
      <option
        value="temporal_filtered"
        disabled={!filter}
        title={filter ? help.temporal_filtered : tr('缺少或损坏的持物检测模型')}>{tr("时序融合 过滤持物")}</option
      >
      <option value="classic" title={help.classic}>{tr("原版规则")}</option>
    </select>
  {/if}
</div>
{#if enabled && available && model === 'temporal_filtered' && !filter}
  <small>{tr("持物检测模型不可用，本次仅使用时序融合。")}</small>
{/if}

<style>
  .posture {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
    font-size: 13px;
  }
  .check {
    white-space: nowrap;
  }
  select {
    width: 61%;
    font-size: inherit;
  }
  .preference {
    font-size: inherit;
  }
  .preference select {
    width: min(55%, 260px);
  }
  small {
    color: var(--steel);
  }
</style>
