<script lang="ts">
  import { tr } from './i18n.svelte'
  import { onMount } from 'svelte'
  import {
    X,
    LoaderCircle,
    Download,
    Trash2,
    FileJson,
    Check,
    Flag,
    AlertTriangle,
    ShieldCheck,
    ArrowUpRight,
    Clock3,
    FileText,
    Settings2,
  } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import {
    windowAction,
    modelBusy,
    zh,
    formatTime,
    date,
    percent,
    bytes,
    rpc,
    type Topic,
    type Session,
    type Signal,
  } from './api'
  import GpuBatch from './GpuBatch.svelte'
  import StageTimes from './StageTimes.svelte'
  import Shortcuts from './Shortcuts.svelte'
  import Preferences from './Preferences.svelte'
  import { deviceLabels } from './api'
  import CloudReview from './CloudReview.svelte'
  import FocusTitle from './FocusTitle.svelte'
  import RollingNumber from './RollingNumber.svelte'
  import Behavior from './Behavior.svelte'
  import Contrast from './Contrast.svelte'
  import Capture from './Capture.svelte'
  import ImportWeb from './ImportWeb.svelte'
  import Profiler from './Profiler.svelte'
  import Developer from './Developer.svelte'
  import { dialogMotion } from './dialogMotion'
  import { faceGroupRows, matchingGroups } from './faceGroups'
  let { testOnOpen = false }: { testOnOpen?: boolean } = $props()
  const captureTitles: Record<string, string> = $derived({ roi: tr('屏幕选区'), camera: tr('摄像头'), mic: tr('录制声音') })
  const titles: Record<string, string> = $derived({
    settings: tr('设置'),
    cloud: tr('情绪分析'),
    behavior: tr('行为对照'),
    contrast: tr('声画对照'),
    url: tr('导入网页视频'),
    export: tr('导出分析结果'),
    marker: tr('添加标记'),
    close: tr('仍有任务在运行'),
    help: tr('快捷键'),
    diagnostics: tr('分析详情'),
    delete: tr('删除会话'),
    api: tr('开发者接口'),
    benchmark: tr('本机性能测试'),
  })
  let dialog = $state<HTMLDialogElement>()
  let selected = $state<Topic[]>([])
  let kind = $state('jsonl')
  let only = $state(!!s.selection)
  let item = $derived(s.item!)
  let faceQuery = $state('')
  const grouped = $derived(faceGroupRows(item?.face_aliases))
  const searchGroups = $derived(grouped.merged > 24)
  let exported = $derived(s.caps?.modules.filter((x) => item?.modules.includes(x.id)) || [])
  let wide = $derived(
    ['settings', 'cloud', 'behavior', 'api', 'capture', 'diagnostics', 'benchmark'].includes(s.dialog),
  )
  function close() {
    if (s.dialog === 'marker') s.markerTarget = undefined
    s.fromTimeline = false
    s.contrastTurn = undefined
    s.dialog = 'none'
    s.error = null
  }
  function leave() {
    if (s.dialog === 'close') s.dialog = 'none'
    else close()
  }
  function updateExport(what: string) {
    kind = what
    if (kind === 'csv') selected = [selected[0] ?? exported[0]?.id]
  }
  function removeError() {
    s.error = null
  }
  onMount(() => {
    s.error = null
    selected = exported
      .filter((x) =>
        [
          'face.expression',
          'face.action',
          'body.action',
          'audio.expression',
          'audio.vad',
          'user.marker',
        ].includes(x.id),
      )
      .map((x) => x.id)
    if (!selected.length && exported.length) selected = [exported[0].id]
    dialog?.showModal()
    if (s.dialog === 'marker') dialog?.querySelector('input')?.focus()
  })
</script>

<dialog
  bind:this={dialog}
  transition:dialogMotion|global
  onoutroend={() => dialog?.close()}
  class:wide
  oncancel={(e) => {
    e.preventDefault()
    if (!dialog?.inert) leave()
  }}
  aria-labelledby="dialog-title"
>
  <header>
    <h2 id="dialog-title">
      {#if s.dialog === 'cloud' && s.review && (!item?.model_run || s.reportPage === 'review')}
        {#key s.review}<FocusTitle text={titles.cloud} />{/key}
      {:else}
        {s.dialog === 'capture' ? captureTitles[s.captureKind] : titles[s.dialog]}
      {/if}
    </h2>
    <button class="icon small" aria-label={tr("关闭")} onclick={leave}><X size={19} /></button>
  </header>
  <div class="dialog-body">
    {#if s.dialog === 'settings'}<Preferences {close} />
    {:else if s.dialog === 'cloud' && item}<CloudReview {close} />
    {:else if s.dialog === 'behavior' && item}<Behavior {close} />
    {:else if s.dialog === 'contrast' && item}<Contrast {close} />
    {:else if s.dialog === 'capture'}
      {#key s.captureKind}<Capture {close} />{/key}
    {:else if s.dialog === 'url'}<ImportWeb {close} />
    {:else if s.dialog === 'benchmark'}<Profiler {close} {testOnOpen} />
    {:else if s.dialog === 'api'}<Developer {close} />
    {:else if s.dialog === 'close'}
      <p>
        {#if s.active && s.active.request.source.kind !== 'asset' && !s.active.asset_id}
		  {tr("退出会丢弃当前录制。放到托盘可继续录制。")}
		  {:else if s.jobs.some(modelBusy)}
		  {tr("退出会中断分段分析或整体核对，缩小到托盘可继续处理。")}
		  {:else if s.jobs.some((j) => j.repairing)}
		  {tr("退出会中断本地补转写，缩小到托盘可继续处理。")}
		  {:else if s.active?.request.mode === 'live'}
		  {tr("退出会结束当前分析，缩小到托盘可继续运行。")}
		  {:else}
		  {tr("缩小到托盘可继续处理当前任务。")}
		  {/if}
	  </p>
      <footer>
        <button class="text-button" onclick={leave}>{tr("返回")}</button><span class="spacer"></span><button
          class="secondary"
          onclick={async () => {
            await s.savePlayback()
            await windowAction('exit')
          }}>{tr("退出程序")}</button
        ><button
          class="primary"
          onclick={() => {
            close()
            void windowAction('hide')
          }}>{tr("放到托盘")}</button
        >
      </footer>
    {:else if s.dialog === 'delete'}
      <p>
        {tr("删除“")}{s.deleteItem
          ?.name}{tr("”的分析结果、字幕、标记和报告？其他会话未使用的本地副本、下载、录制和预览文件也会一并删除。")}
      </p>
      <footer>
        <button class="secondary" onclick={close}>{tr("取消")}</button><button
          class="danger"
          onclick={() => s.remove()}><Trash2 size={15} />{tr("删除会话")}</button
        >
      </footer>
    {:else if s.dialog === 'marker'}
      <form
        onsubmit={(e) => {
          e.preventDefault()
          void s.mark()
        }}
      >
        <label class="stack"
          ><span class="time">{tr("位置")} {formatTime(s.markerTarget?.at_ms ?? s.position)}</span>
          <input maxlength={160} placeholder={tr("写下需要复核的内容")} bind:value={s.markerText} /></label
        >
        <footer>
          <button class="secondary" type="button" onclick={close}>{tr("取消")}</button><button
            class="primary"
            type="submit"><Flag size={15} />{tr("保存标记")}</button
          >
        </footer>
      </form>
    {:else if s.dialog === 'export' && item}
      <div class="stack">
        <div class="row">
          <strong>{tr("导出格式")}</strong><span class="spacer"></span>
          <div class="tabs">
            <button class:active={kind === 'jsonl'} onclick={() => updateExport('jsonl')}>JSONL</button
            ><button class:active={kind === 'csv'} onclick={() => updateExport('csv')}>CSV</button>
          </div>
        </div>
        {#if kind === 'csv'}<p class="small-text">{tr("CSV 每次导出一项。")}</p>{/if}
        {#if s.selection}<label class="check"
            ><input type="checkbox" bind:checked={only} />{tr("仅导出选区")}  {formatTime(s.selection[0])} – {formatTime(
              s.selection[1],
            )}</label
          >{/if}
        {#if item.segment_id > 0}<span>{tr("当前片段")} {s.segment + 1}</span>{/if}
        <div class="export-list">
          {#each exported as module}
            <label class="check" title={module.id + '  ' + module.description}>
              {#if kind === 'csv'}
                <input
                  type="radio"
                  name="csv"
                  checked={selected[0] === module.id}
                  onchange={() => (selected = [module.id])}
                />
              {:else}
                <input type="checkbox" bind:group={selected} value={module.id} />
              {/if}
              {tr(module.label)}</label
            >
          {/each}
        </div>
      </div>
      <footer>
        {#if s.busy === tr('导出中')}<span class="row" role="status"
            ><LoaderCircle class="spin" size={15} />{tr("导出中")} {#if s.exportRows}<RollingNumber
                value={String(s.exportRows)}
              /> {tr("条")}{/if}</span
          >{/if}
        <button class="secondary" onclick={close}>{tr("取消")}</button><button
          class="primary"
          disabled={!selected.length || !!s.busy}
          onclick={() => s.exportFile(kind, selected, only ? s.selection : null)}
          ><Download size={15} />{tr("选择保存位置")}</button
        >
      </footer>
    {:else if s.dialog === 'diagnostics' && item}
      <div class="stack">
        <div>
          <h3>{item.name}</h3>
          <span class="small-text"
            >{date(item.created_ms)}  {zh(item.status)}  {item.request.follow_player
              ? tr('同步观看')
              : zh(item.request.mode)}</span
          >
        </div>
        <div class="grid">
          <div>{tr("已提交事件")}<strong>{item.watermark_seq}</strong></div>
          <div>{tr("画面采样")}<strong>{item.vision_counts?.frames ?? '—'}</strong></div>
          <div>{tr("检出人脸比例")}<strong>{percent(item.coverage, 1)}</strong></div>
          <div>{tr("跳过帧数")}<strong>{item.dropped ?? 0}</strong></div>
          <div>
            {item.backend.pyfeat?.batch_peak && item.backend.pyfeat.batch_peak > 1
              ? tr('批次均摊每帧 P95')
              : tr('视觉处理 P95')}<strong>{item.p95_step_ms != null ? item.p95_step_ms + ' ms' : '—'}</strong>
          </div>
          <div>{tr("模型初始化")}<strong>{item.cold_ms != null ? item.cold_ms + ' ms' : '—'}</strong></div>
        </div>
        {#if item.request.channels.includes('visual')}<p class="small-text">
            {tr("追踪")} {item.request.sampling.vision_hz === 'native'
              ? tr('按原帧')
              : item.request.sampling.vision_hz + ' Hz'}{#if item.request.vision !== 'mediapipe'}
              {' '}{tr("表情")} {item.request.sampling.expression_hz === 'native'
                ? tr('按采样点')
                : item.request.sampling.expression_hz + ' Hz'}  {tr("设备")} {tr(deviceLabels[
                item.request.backend
              ])}{/if}
          </p>{/if}
        {#if item.request.mode === 'batch' && item.kind !== 'image' && item.backend.pyfeat?.backend === 'cuda' && ['paused', 'running'].includes(item.status) && !item.ending}
          <GpuBatch
            value={item.request.gpu_batch ?? 1}
            commit={(n) => void s.control('parallel', { gpu_batch: n }, item)}
          />
          <p class="small-text">{tr("从下一批开始生效，仅调整当前任务。")}</p>
        {/if}
        {#if grouped.merged}
          <details class="face-groups">
            <summary>
              {tr("同人归并")}
              <span class="small-text">
                {tr("已归并")} {grouped.merged} {tr("个编号")}{#if item.face_samples}
                   {tr("采样")} {item.face_samples} {tr("次")}{/if}
              </span>
            </summary>
            {#if item.face_confirmed?.length}
              <p class="small-text">{tr("稳定编号")}　{item.face_confirmed.map((k) => k.toUpperCase()).join(tr('　'))}</p>
            {/if}
            {#if searchGroups}
              <input
                type="search"
                bind:value={faceQuery}
                aria-label={tr("查找人脸编号")}
                placeholder={tr("查找编号，如 F40")}
              />
            {/if}
            <div class="group-list">
              <table>
                <thead>
                  <tr><th scope="col">{tr("显示编号")}</th><th scope="col">{tr("并入的原编号")}</th></tr>
                </thead>
                <tbody>
                  {#each matchingGroups(grouped.groups, searchGroups ? faceQuery : '') as group (group.id)}
                    <tr><th scope="row"><span>{group.id}</span></th><td>{group.sources.join(tr('　'))}</td></tr>
                  {:else}
                    <tr><td colspan="2">{tr("未找到归并记录")}</td></tr>
                  {/each}
                </tbody>
              </table>
            </div>
          </details>
        {:else if item.face_samples}
          <p class="small-text">{tr("同人归并  采样")} {item.face_samples} {tr("次，暂无合并编号")}</p>
        {/if}
        <h3>{tr("实际运行设备")}</h3>
        {#if item.backend.pyfeat?.gpu}<p class="small-text">
            {item.backend.pyfeat.gpu}  CUDA {item.backend.pyfeat.cuda}  {tr("Py-Feat 辅助 CPU 线程")} {item.backend
              .pyfeat.cpu_threads}
          </p>{/if}
        {#if item.request.mode === 'batch' && item.kind !== 'image' && item.backend.pyfeat?.batch_requested && item.backend.pyfeat?.batch_peak}
          {@const gpu = item.backend.pyfeat}
          <p class="small-text">
            {#if item.request.gpu_batch !== gpu.batch_requested && item.status === 'running'}{tr("正在切换批次")}
            {:else}{tr("当前上限")} {gpu.batch_limit} {tr("帧")}
            {/if} {tr("实际最大")} {gpu.batch_peak} {tr("帧  已处理")} {gpu.batch_runs} {tr("批")}
          </p>
        {/if}
        {#if item.backend.pyfeat?.batch_reductions && item.backend.pyfeat?.backend === 'cuda'}
          <p class="risk">{tr("显存不足，本次任务已降至每批")} {item.backend.pyfeat.batch_limit} {tr("帧。")}</p>
        {/if}
        {#if item.backend.sensevoice?.backend === 'cuda' && item.backend.sensevoice.batch_peak}
          <p class="small-text">
            {tr("语音已识别")} {item.backend.sensevoice.segments} {tr("段  每批最多")} {item.backend.sensevoice.batch_peak} {tr("段")}
          </p>
        {/if}
        {#each Object.entries(item.backend) as [name, backend]}
          <div class="row">
            <strong>{zh(name)}</strong><span class="muted"
              >{name === 'body' ? zh(backend.version) : backend.version}</span
            ><span class="spacer"></span>
            {#if backend.reason}<span class="small-text">{zh(backend.reason)}</span>{/if}
            <span class="badge">{backend.backend.toUpperCase()}</span>
          </div>
        {:else}<span class="muted">{tr("未加载分析模型")}</span>{/each}
        {#each item.failures ?? [] as f}<div class="risk">{zh(f[0])}  {zh(f[1])}</div>{/each}
        {#if item.error}<div class="risk">{tr(item.error.message)} <code>{item.error.code}</code></div>{/if}
        <StageTimes job={item} />
        <details>
          <summary>{tr("技术参数")}</summary>
          <pre>{JSON.stringify(
              {
                sampling: item.request.sampling,
                costs_ms: item.costs_ms,
                counts: item.vision_counts,
                error: item.error,
              },
              null,
              2,
            )}</pre>
        </details>
      </div>
      <footer>
        <button class="secondary" onclick={() => (s.dialog = 'api')}>{tr("开发者接口")}</button><button
          class="primary"
          onclick={close}>{tr("完成")}</button
        >
      </footer>
    {:else if s.dialog === 'help'}
      <Shortcuts {close} />
    {/if}
  </div>
  {#if s.error}<div class="error" role="alert">
      <AlertTriangle size={16} /><span>{tr(s.error.message)}</span><button
        class="icon small"
        onclick={removeError}
        aria-label={tr("关闭错误")}><X size={14} /></button
      >
    </div>{/if}
</dialog>

<style>
  dialog {
    width: min(490px, 94vw);
    overflow: hidden;
    padding: 0;
  }
  dialog.wide {
    width: min(660px, 94vw);
  }
  dialog.wide:has(:global(.window-crop)) {
    width: min(1120px, 94vw);
  }
  header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 21px 24px 16px;
    flex: none;
  }
  h2 {
    font-size: 21px;
  }
  .dialog-body {
    padding: 2px 24px 24px;
    overflow: auto;
    min-height: 0;
  }
  .dialog-body :global(footer) {
    display: flex;
    justify-content: flex-end;
    align-items: center;
    gap: 10px;
    margin-top: 24px;
  }
  .dialog-body :global(.risk) {
    background: #fff5ee;
    color: #974528;
    font-size: 13px;
    line-height: 1.65;
    padding: 12px 14px;
    border-radius: 10px;
  }
  .dialog-body :global(.pair) {
    display: flex;
    align-items: center;
    gap: 16px;
    justify-content: space-between;
    font-size: 14px;
    min-height: 36px;
  }
  .dialog-body :global(.pair input:not([type='checkbox'])),
  .dialog-body :global(.pair select) {
    width: 200px;
    font-size: 13px;
  }
  .dialog-body :global(details summary) {
    cursor: pointer;
    color: var(--slate);
  }
  .face-groups summary span {
    margin-left: 6px;
  }
  .face-groups input {
    width: min(100%, 220px);
    margin-top: 10px;
    font-size: 13px;
    padding: 6px 10px;
  }
  .group-list {
    max-height: min(27vh, 184px);
    margin-top: 8px;
    overflow: auto;
    overscroll-behavior: contain;
    border-radius: 10px;
    background: var(--surface);
  }
  .face-groups table {
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
    font-variant-numeric: tabular-nums;
    text-align: left;
    color: var(--slate);
  }
  .face-groups th,
  .face-groups td {
    vertical-align: top;
    padding: 5px 12px;
    line-height: 1.65;
    overflow-wrap: anywhere;
  }
  .face-groups th {
    font-weight: 550;
  }
  .face-groups th:first-child {
    width: 92px;
    white-space: nowrap;
  }
  .face-groups thead {
    position: sticky;
    top: 0;
    z-index: 1;
    background: var(--surface);
    color: var(--steel);
    font-size: 12px;
  }
  .face-groups th span {
    position: sticky;
    top: 35px;
    display: block;
  }
  p {
    line-height: 1.7;
    overflow-wrap: anywhere;
    color: var(--slate);
  }
  .export-list {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 14px 20px;
    margin-top: 10px;
  }
  code {
    font:
      12px Consolas,
      monospace;
    background: var(--surface);
    padding: 4px 8px;
    border-radius: 7px;
    color: var(--slate);
  }
  pre {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    max-height: 200px;
    overflow: auto;
    background: var(--surface);
    padding: 15px;
    border-radius: 12px;
    font-size: 12px;
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 12px;
    padding: 14px;
    border-radius: 12px;
    background: var(--surface);
    color: var(--slate);
    font-size: 12px;
  }
  .grid strong {
    display: block;
    color: var(--ink);
    font-size: 17px;
  }
  .error {
    margin: 4px 22px 16px;
    background: #fff1f0;
    color: var(--error);
    padding: 6px 10px 6px 14px;
    display: flex;
    gap: 8px;
    border-radius: 12px;
    align-items: center;
    font-size: 13px;
  }
  .error span {
    flex: 1;
    overflow-wrap: anywhere;
  }
</style>
