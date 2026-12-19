<script lang="ts">
  import { tr } from './i18n.svelte'
  import Devices from './Devices.svelte'
  import BodyOptions from './BodyOptions.svelte'
  import { CloudEditor, isLocal } from './cloud.svelte'
  import { untrack } from 'svelte'
  import { confirm } from './prompts.svelte'
  import { ChevronDown, ChevronRight, Play } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import { formatTime, parseTime, toRequest, zh, type Topic, type Vision } from './api'
  let q = $derived(s.form!)
  let asset = $derived(s.asset!)
  let image = $derived(asset.kind === 'image')
  let visual = $derived(q.channels.includes('visual'))
  let audio = $derived(q.channels.includes('audio'))
  let tracks = $derived(asset.channels)
  let advanced = $state(true),
    storage = $state(true)
  // Reversible switches hide options without overwriting a previous choice.
  // Only the first opt-in for a session with no history seeds the defaults.
  let initialized = untrack(() => q.retention.signals)
  let keepText = $state(
    untrack(() =>
      q.retention.signals && q.modules.includes('speech.text')
        ? q.retention.transcript
        : !!s.settings?.save_transcript,
    ),
  )
  const writeText = $derived(q.retention.signals && audio && q.modules.includes('speech.text') && keepText)
  const editor = new CloudEditor()
  let interval = $state<5 | 10>(10)
  let auto = $state(false)
  $effect(() => {
    if (!image && s.dialog === 'none') untrack(() => void editor.load())
  })
  let from = $state(''),
    to = $state('')
  let start = $derived(from ? parseTime(from) : q.range.from_ms)
  let end = $derived(to ? parseTime(to) : (q.range.to_ms ?? asset.duration_ms))
  let calls = $derived(Math.max(0, Math.ceil((end - start) / (interval * 1000))))
  let invalid = $derived(
    !image && (!Number.isFinite(start) || !Number.isFinite(end) || end <= start || end > asset.duration_ms),
  )
  function setChannels(v: boolean, a: boolean, newVision?: Vision) {
    const body = q.modules.includes('body.action')
    const wasText = q.modules.includes('speech.text'),
      hadAudio = audio
    const next = toRequest(
      { ...s.settings!, vision: newVision ?? q.vision, enable_body: body },
      q.source,
      v,
      a,
      q.mode,
      image,
    )
    q.channels = next.channels
    q.modules = next.modules
    if (a && hadAudio) setModule('speech.text', wasText)
    q.vision = next.vision
    if (!a || !v) q.attribution = 'unknown'
    s.play = false
  }
  function setModule(k: Topic, enabled: boolean) {
    q.modules = enabled ? [...new Set([...q.modules, k])] : q.modules.filter((t) => t !== k)
    if (k === 'body.action') setModule('body.motion', enabled)
  }
  async function run() {
    if (!image) {
      q.range.from_ms = start
      q.range.to_ms = end === asset.duration_ms ? null : end
    }
    s.automatic = undefined
    if (auto && editor.active && !image) {
      const profile = editor.active
      if (
        !(await confirm(
          tr("向 {0}（{1}）发送选区内已播放的台词、发言人编号和声画统计。每 {2} 秒一次，最多 {3} 段和 1 次总评，可能计费。", profile.model, profile.base_url, interval, calls),
          { title: tr('开启本次分段分析？'), okLabel: tr('开启并分析'), cancelLabel: tr('返回') },
        ))
      )
        return
      s.automatic = { interval, profile }
    }
    // forAsset clamps media and mesh to enabled channels and history on
    // the submitted copy. Keep this draft intact if submission is cancelled.
    q.retention.transcript = writeText
    await s.startFile()
  }
</script>

<div class="setup">
  <div class="inside">
    <div class="row">
      <h2>{tr("分析设置")}</h2>
      <span class="spacer"></span><span class="small-text"
        >{asset.kind === 'image'
          ? tr('单图快照')
          : q.backend === 'cpu'
            ? 'CPU'
            : q.backend === 'mixed'
              ? tr('混合推理')
              : 'GPU'}</span
      >
    </div>
    <div class="field">
      <h3>{tr("分析内容")}</h3>
      <div class="row">
        {#if tracks.includes('visual')}
          <label class="check"
            ><input
              type="checkbox"
              checked={visual}
              disabled={!audio}
              onchange={(e) => setChannels(e.currentTarget.checked, audio)}
            />{tr("画面")}</label
          >
        {/if}
        {#if tracks.includes('audio')}
          <label class="check"
            ><input
              type="checkbox"
              checked={audio}
              disabled={!visual}
              onchange={(e) => setChannels(visual, e.currentTarget.checked)}
            />{tr("声音")}</label
          >
        {/if}
        {#if audio}
          <label class="check"
            ><input
              type="checkbox"
              aria-label={tr("生成本地字幕")}
              checked={q.modules.includes('speech.text')}
              onchange={(e) => setModule('speech.text', e.currentTarget.checked)}
            />{tr("字幕")}</label
          >
        {/if}
      </div>
      {#if audio && asset.audio_tracks.length > 1}
        <select aria-label={tr("选择音轨")} bind:value={q.source.audio_track}
          >{#each asset.audio_tracks as track, i}<option value={i}
              >{tr("音轨")} {i + 1} {track.language === 'und' ? tr('未标注语言') : track.language} {track.codec.toUpperCase()}</option
            >{/each}</select
        >
      {/if}
      {#if visual}
        <label class="pair"
          >{tr("人脸分析")}<select
            bind:value={q.subject}
            onchange={() => {
              q.attribution = 'unknown'
              q.selected_point = null
            }}
          >
            <option value="single">{tr("单人跟踪")}</option><option value="multi">{tr("多人分别分析")}</option>
          </select></label
        >
        {#if !image}
          {#if asset.kind === 'video'}
            <button
              class="text-button"
              aria-pressed={s.selectingRegion}
              onclick={() => (s.selectingRegion = !s.selectingRegion)}
              >{q.visual_region ? tr('调整画面选区') : tr('框选画面')}</button
            >
          {/if}
          <BodyOptions
            enabled={q.modules.includes('body.action')}
            change={(enabled) => setModule('body.action', enabled)}
            bind:model={q.body_model}
          />
        {/if}
      {/if}
    </div>
    {#if !image}
      <div class="field">
        <div class="row">
          <label class="check"><input type="checkbox" bind:checked={auto} />{tr("分段情绪分析")}</label>
          <span class="spacer"></span>
          {#if auto && editor.active}<select class="interval" aria-label={tr("分段间隔")} bind:value={interval}
              ><option value={5}>{tr("每 5 秒")}</option><option value={10}>{tr("每 10 秒")}</option></select
            >{/if}
        </div>
        {#if auto && editor.active}
          <small
            >{isLocal(editor.active.base_url) ? tr('本机模型') : tr('远程模型')} {editor.active
              .model}{tr("，最多两段并发")}</small
          >
          {#if !invalid}<small>{tr("最多")} {calls} {tr("段，跳过的区间不会发送。播完后整体核对 1 次。")}</small>{/if}
        {:else if auto}
          <small>{tr("请先在「设置 → 大模型」中配置服务。")}</small>
        {/if}
      </div>
    {/if}
    <div class="field">
      <button
        class="advanced-trigger"
        aria-label={tr("本地保存")}
        aria-expanded={storage}
        onclick={() => (storage = !storage)}
      >
        {tr("本地保存")}<span class="spacer"></span>
        <span class="small-text ellipsis"
          >{q.retention.signals
            ? [tr('结果'), writeText ? tr('字幕') : '', q.retention.media ? tr('原片') : ''].filter(Boolean).join(tr('、'))
            : tr('仅本次')}</span
        >
        {#if storage}<ChevronDown size={15} />{:else}<ChevronRight size={15} />{/if}
      </button>
      {#if storage}
        <label class="check"
          ><input
            type="checkbox"
            bind:checked={q.retention.signals}
            onchange={(e) => {
              if (e.currentTarget.checked && !initialized) {
                initialized = true
                q.retention.media = true
                q.retention.mesh = visual
              }
            }}
          />{tr("保留分析结果")}</label
        >
        {#if q.retention.signals && audio && q.modules.includes('speech.text')}
          <label class="check"><input type="checkbox" bind:checked={keepText} />{tr("将字幕写入会话记录")}</label>
        {/if}
        {#if q.retention.signals && !asset.archived}<label class="check"
            ><input type="checkbox" bind:checked={q.retention.media} />{asset.origin === 'recording'
              ? tr('保留录制以便回看')
              : asset.cache
                ? tr('退出后保留网页素材')
                : tr('保存原片副本以便回看')}</label
          >{/if}
      {/if}
      {#if asset.origin === 'web' && asset.web_source === false && q.retention.signals && !q.retention.media}
        <small>{tr("原链接未保存。如需回看，请勾选「退出后保留网页素材」。")}</small>
      {/if}
      {#if q.retention.signals && !writeText && audio && q.modules.includes('speech.text')}
        <small>{tr("退出后字幕及含台词的分析不会保留。")}</small>
      {/if}
    </div>
    <div class="field advanced">
      <button class="advanced-trigger" onclick={() => (advanced = !advanced)} aria-expanded={advanced}
        >{tr("更多选项")} <span class="spacer"
        ></span>{#if !advanced && !image && (q.range.from_ms || q.range.to_ms || from || to)}<span
            class="ellipsis small-text"
            >{invalid ? tr('检查时间范围') : formatTime(start, false) + ' – ' + formatTime(end, false)}</span
          >{/if}{#if advanced}<ChevronDown size={15} />{:else}<ChevronRight size={15} />{/if}</button
      >
      {#if advanced}
        {#if !image}
          <label class="small-text" for="start">{tr("时间范围（分:秒.毫秒）")}</label>
          <div class="range">
            <input
              id="start"
              aria-label={tr("开始时间")}
              bind:value={from}
              placeholder={formatTime(q.range.from_ms)}
            /><span>{tr("至")}</span><input
              aria-label={tr("结束时间")}
              bind:value={to}
              placeholder={formatTime(q.range.to_ms ?? asset.duration_ms)}
            />
          </div>
          {#if invalid}<small class="error">{tr("起点需早于终点，且不超过片长。")}</small>{/if}
        {/if}
        {#if audio && visual && q.subject !== 'multi'}
          <label class="check"
            ><input
              type="checkbox"
              checked={q.attribution === 'confirmed_single'}
              onchange={(e) => (q.attribution = e.currentTarget.checked ? 'confirmed_single' : 'unknown')}
            />{tr("已确认画面与声音来自同一人")}</label
          >
        {/if}
        <Devices config={q} {audio} {visual} video={!image} set={(v) => Object.assign(q, v)} />
        {#if visual}
          <label class="pair"
            >{tr("视觉模型")}<select
              value={q.vision}
              onchange={(e) => setChannels(visual, audio, e.currentTarget.value as Vision)}
            >
              <option value="pyfeat">YuNet + Py-Feat{image ? '' : ' + Conv16'}</option><option value="hybrid"
                >MediaPipe + Py-Feat{image ? '' : ' + Conv16'}</option
              ><option value="mediapipe">{tr("仅 MediaPipe")}</option></select
            ></label
          >

          {#if !image}
            <label class="pair"
              >{tr("追踪频率")}<select bind:value={q.sampling.vision_hz}
                >{#each [5, 10, 15, 24, 30, 60, 120] as hz}<option value={hz}>{hz} Hz</option>{/each}<option
                  value="native">{tr("原片帧率")}</option
                ></select
              ></label
            >
            {#if q.vision !== 'mediapipe'}<label class="pair"
                >{tr("表情频率")}<select bind:value={q.sampling.expression_hz}
                  >{#each [2, 4, 5, 10, 15, 24, 30, 60] as hz}<option value={hz}>{hz} Hz</option
                    >{/each}<option value="native">{tr("每个采样点")}</option></select
                ></label
              >{#if !image && q.sampling.expression_hz !== 'native' && q.sampling.expression_hz < 5}
                <small>{tr("时序判断建议选择 5 Hz 或更高，采样过稀时显示单帧。")}</small>
              {/if}{/if}
            <label class="check"
              ><input type="checkbox" bind:checked={q.sampling.optical_flow} />{tr("高质量画面使用局部光流")}</label
            >
          {/if}
          {#if q.retention.signals}<label class="check"
              ><input type="checkbox" bind:checked={q.retention.mesh} />{tr("保存完整人脸网格")}</label
            >
            {#if q.retention.mesh}<small>{tr("网格包含面部几何信息，长视频会占用较多空间。")}</small>{/if}
          {/if}
        {/if}
      {/if}
    </div>
  </div>
  <footer>
    <button
      class="primary"
      disabled={invalid || s.selectingRegion || !!s.busy || (auto && !editor.active)}
      onclick={run}><Play size={15} fill="currentColor" />{tr("开始分析")}</button
    >
  </footer>
</div>

<style>
  .setup {
    display: flex;
    flex-direction: column;
    min-height: 0;
    overflow: hidden;
    height: 100%;
  }
  .inside {
    padding: 22px;
    flex: 1;
    min-height: 0;
    overflow: auto;
  }
  .field {
    display: flex;
    gap: 10px;
    flex-direction: column;
    padding: 15px 0;
    border-bottom: 1px solid var(--line);
  }
  .interval {
    width: auto;
    padding-block: 4px;
  }
  small {
    overflow-wrap: anywhere;
  }
  h2 {
    font-size: 18px;
  }
  h3 {
    font-size: 14px;
  }
  small {
    font-size: 12px;
    color: var(--steel);
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .row .check {
    margin-right: 14px;
  }
  .check {
    font-size: 13px;
  }
  .advanced {
    border: 0;
    padding-bottom: 0;
  }
  .advanced-trigger,
  .pair {
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 13px;
  }
  .advanced-trigger {
    font-weight: 550;
  }
  .range {
    display: grid;
    grid-template-columns: 1fr 16px 1fr;
    gap: 8px;
    align-items: center;
  }
  .range input,
  select {
    font-size: 13px;
  }
  .pair select {
    width: 61%;
    font-size: 13px;
  }
  footer {
    border-top: 1px solid var(--line);
    display: flex;
    flex-direction: column;
    padding: 16px 20px;
    gap: 12px;
  }
  footer .primary {
    height: 42px;
  }
  .error {
    color: var(--error);
  }
</style>
