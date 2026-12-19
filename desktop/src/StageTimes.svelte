<script lang="ts">
  import { tr } from './i18n.svelte'
  import { type Session } from './api'
  let { job }: { job: Session } = $props()
  const stages = $derived.by(() => {
    const c = job.costs_ms ?? {}
    const split = c.yunet_ms != null || c.model_ms != null
    const both = job.backend.mediapipe && job.backend.pyfeat
    const rows: [string, number][] = [
      [tr('人脸检测 YuNet'), c.yunet_ms],
      [both ? tr('表情与动作单元') : tr('关键点与表情'), c.model_ms],
      [tr('时序表情 Conv16'), c.conv16_ms],
      [tr('片段表情 Deep32'), c.deep32_ms],
      [tr('关键点 MediaPipe'), split && job.backend.mediapipe ? c.tracking_ms : 0],
      [tr('人脸追踪'), split ? 0 : c.tracking_ms],
      [tr('表情分析'), split ? 0 : c.classification_ms],
      [tr('选脸与切镜检测'), c.association_ms],
      [tr('光流与动作'), c.motion_ms],
      [tr('肢体动作'), c.body_ms],
      [tr('语音识别'), c.speech_ms],
      [tr('语音活动与韵律'), c.vad_ms],
      [
        job.request.source.kind === 'asset' || job.request.mode === 'batch' ? tr('解码与预处理') : tr('等待采集'),
        c.decode_ms,
      ],
      [tr('结果写入'), c.storage_ms],
    ]
    return rows.filter((r) => r[1] > 0 && Number.isFinite(r[1])).sort((a, b) => b[1] - a[1])
  })
  function elapsed(ms: number) {
    if (ms < 1000) return Math.round(ms) + ' ms'
    if (ms < 60000) return (ms / 1000).toFixed(2) + tr(' 秒')
    return Math.floor(ms / 60000) + tr(' 分 ') + Math.round((ms % 60000) / 1000) + tr(' 秒')
  }
</script>

{#if stages.length}
  <details>
    <summary>{tr("各环节累计耗时")}</summary>
    <div class="times">
      {#each stages as row}
        <span>{row[0]}</span><span class="bar"><i style:width={(100 * row[1]) / stages[0][1] + '%'}></i></span
        >
        <span class="cost">{elapsed(row[1])}</span>
      {/each}
    </div>
    <p class="small-text">{tr("各环节可同时运行，累计时间之和可能超过任务用时。")}</p>
  </details>
{/if}

<style>
  details {
    color: var(--slate);
    font-size: 13px;
  }
  summary {
    cursor: pointer;
  }
  .times {
    display: grid;
    grid-template-columns: auto minmax(24px, 1fr) auto;
    gap: 9px 14px;
    align-items: center;
    margin: 14px 0;
  }
  .bar {
    height: 5px;
    background: var(--soft);
    border-radius: 3px;
  }
  .bar i {
    height: 100%;
    display: block;
    border-radius: inherit;
    background: #abb7c7;
    min-width: 2px;
  }
  .bar:first-of-type i,
  .times > :nth-child(2) i {
    background: var(--visual);
  }
  .cost {
    font-variant-numeric: tabular-nums;
    text-align: right;
  }
</style>
