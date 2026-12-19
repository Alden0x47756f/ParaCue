<script lang="ts">
  import { tr } from './i18n.svelte'
  import { onMount } from 'svelte'
  import { open } from './prompts.svelte'
  import { LoaderCircle, FolderOpen, Gauge } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import { rpc, percent, mediaTypes, zh, type Dict, type Speed } from './api'
  let { close, testOnOpen = false }: { close: () => void; testOnOpen?: boolean } = $props()
  type Report = {
    status: string
    progress: number
    message?: string
    cold_ms?: Dict<number>
    skipped?: number
    frames?: number
    synthetic?: boolean
    suggestion?: Speed
    ram_mb?: number
    vram_mb?: number
    backend?: string
    metrics?: Dict<{ p50_ms: number; p95_ms: number; hz: number; samples: number }>
  }
  let data = $state<Report>()
  let path = $state('')
  let active = $derived(data?.status === 'running')
  let reports: Dict<string> = $derived({
    tracking: tr('人脸定位'),
    expression: tr('多任务推理'),
    speech: tr('语音识别'),
    vad: tr('语音活动'),
    pipeline: tr('完整视觉步骤'),
    decode: tr('解码与预处理'),
  })
  async function start() {
    await s.task(async () => {
      data = await rpc<Report>('benchmark', { path: path || null })
    })
  }
  async function select() {
    const file = await open({ multiple: false, filters: [{ name: tr('本地素材'), extensions: mediaTypes }] })
    if (file) path = file
  }
  onMount(() => {
    const poll = () =>
      void rpc<Report>('benchmark_status')
        .then((d) => (data = d))
        .catch(s.fail)
    if (testOnOpen) void start()
    else poll()
    const timer = setInterval(() => {
      if (active) poll()
    }, 700)
    return () => clearInterval(timer)
  })
</script>

<div class="stack">
  <p>{tr("测试约需 60 秒。")}</p>
  <div class="row">
    <button class="secondary compact" disabled={active} onclick={select}
      ><FolderOpen size={14} />{tr("选择测试素材")}</button
    >{#if path}<span class="small-text ellipsis">{path.split(/[\\/]/).pop()}</span>{/if}
  </div>
  {#if active}
    <div class="row">
      <LoaderCircle class="spin" size={17} />{data?.message ?? tr('正在测试')}<span class="spacer"
      ></span>{percent(data?.progress)}
    </div>
    <div class="track"><i style:width={percent(data?.progress ?? 0)}></i></div>
  {:else if data?.status === 'failed'}
    <p class="risk">{tr(data.message)}</p>
  {:else if data?.status === 'completed'}
    <table>
      <thead><tr><th>{tr("步骤")}</th><th>P50</th><th>P95</th><th>{tr("样本数")}</th></tr></thead>
      <tbody
        >{#each Object.entries(data.metrics ?? {}) as [k, m]}<tr
            ><td>{reports[k] ?? k}</td><td>{m.p50_ms} ms</td><td>{m.p95_ms} ms</td><td>{m.samples}</td></tr
          >{/each}</tbody
      >
    </table>
    <p class="small-text">
      {data.backend} {tr("峰值内存")} {data.ram_mb} MB{data.vram_mb ? tr(' 模型显存 ') + data.vram_mb + ' MB' : ''}
    </p>
    {#if data.cold_ms}<p class="small-text">
        {tr("初次加载")}　{#if data.cold_ms.visual != null}{tr("画面")} {data.cold_ms.visual} ms　{/if}{#if data.cold_ms.audio != null}{tr("声音")}
          {data.cold_ms.audio} ms{/if}
      </p>{/if}
    {#if data.frames}<p class="small-text">
        {data.synthetic ? tr('内置样例') : tr('本地素材')}{tr("，共")} {data.frames} {tr("帧")}{#if data.skipped}{tr("，跳过")} {data.skipped}
          {tr("帧")}{/if}
      </p>{/if}
    <strong>{tr("建议使用")}{data.suggestion === 'light' ? tr('轻量') : tr('标准')}{tr("档")}</strong>
  {/if}
</div>
<footer>
  {#if active}<button class="secondary" onclick={() => s.task(() => rpc('cancel_benchmark'))}>{tr("停止测试")}</button
    >
  {:else}
    <button class="secondary" onclick={close}>{tr("返回")}</button><button class="primary" onclick={start}
      ><Gauge size={16} />{data?.status === 'completed' ? tr('再次测试') : tr('开始测试')}</button
    >
    {#if data?.status === 'completed'}<button
        class="primary"
        onclick={() =>
          s.task(async () => {
            await s.configure({ speed: data?.suggestion, benchmark_seen: true })
            close()
          })}>{tr("应用建议")}</button
      >{/if}
  {/if}
</footer>

<style>
  table {
    border-collapse: collapse;
    font-size: 13px;
  }
  td,
  th {
    padding: 7px;
    border-bottom: 1px solid var(--line);
    text-align: left;
  }
  th {
    color: var(--steel);
    font-weight: 500;
  }
  p {
    line-height: 1.65;
  }
</style>
