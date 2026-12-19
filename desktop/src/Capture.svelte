<script lang="ts">
  import { tr } from './i18n.svelte'
  import { type Subject, type BodyModel } from './api'
  import BodyOptions from './BodyOptions.svelte'
  import { onMount, untrack } from 'svelte'
  import { listen } from '@tauri-apps/api/event'
  import WindowCrop from './WindowCrop.svelte'
  import { LoaderCircle, Radio } from '@lucide/svelte'
  import { host, toRequest, windowAction, zh, type Device, type Target, type Session, type Rect } from './api'
  import { studio as s } from './studio.svelte'
  let { close }: { close: () => void } = $props()
  const kind = s.captureKind
  let devices = $state<Device[]>([])
  let display = $state(''),
    cam = $state(''),
    source = $state(kind === 'mic' ? 'mic' : 'off'),
    audioId = $state('')
  let area = $state<Rect>()
  type WindowInfo = { id: string; name: string; minimized: boolean }
  let windows = $state<WindowInfo[]>([])
  let preview = $state.raw<ArrayBuffer>()
  let windowSize = $state<[number, number]>()
  let loadingFrame = $state(false)
  const anchored = $derived(display.startsWith('window:'))
  let shortcut = $derived(s.settings?.shortcuts.region?.trim())
  let mounted = false
  let subject = $state<Subject>(s.settings?.subject ?? 'single')
  let body = $state(!!s.settings?.enable_body && s.bodyAvailable)
  let bodyModel = $state<BodyModel>(s.settings?.body_model ?? 'temporal')
  let keep = $state(!!s.settings?.history),
    confirmed = $state(false)
  let transcript = $state(!!s.settings?.enable_transcript)
  let saveText = $state(!!s.settings?.save_transcript)
  let working = $state(true)
  let monitors = $derived(devices.filter((d) => d.kind === 'display'))
  let cameras = $derived(devices.filter((d) => d.kind === 'camera'))
  let inputs = $derived(devices.filter((d) => d.kind === source))
  let available = $derived(source === 'off' || !!inputs.find((i) => i.device_id === audioId))
  const visual = kind !== 'mic'
  let valid = $derived(
    !working &&
      !loadingFrame &&
      !preview &&
      available &&
      (kind === 'mic' ? source !== 'off' : kind === 'camera' ? !!cam : !!area) &&
      !s.active,
  )
  const audioOptions = $derived([
    ['off', tr('不收音')],
    ['process', tr('指定应用')],
    ['mic', tr('麦克风')],
    ['loopback', tr('系统回放')],
  ])
  function resetAudio(next: string) {
    source = next
    audioId = next === 'process' ? '' : (devices.find((d) => d.kind === next)?.device_id ?? '')
    confirmed = false
  }
  async function refresh(initial = false) {
    working = true
    try {
      const [availableDevices, targets] = await Promise.all([
        host<Device[]>('capture_devices'),
        kind === 'roi' ? host<WindowInfo[]>('capture_windows') : Promise.resolve([]),
      ])
      devices = availableDevices
      windows = targets
      if (initial) {
        cam = cameras[0]?.device_id ?? ''
        resetAudio(source)
      } else {
        area = undefined
        windowSize = undefined
        confirmed = false
        if (!monitors.some((d) => d.device_id === display) && !windows.some((w) => w.id === display))
          display = ''
        if (!cameras.some((d) => d.device_id === cam)) cam = ''
        if (!available) audioId = ''
      }
    } catch (e) {
      s.fail(e)
    } finally {
      working = false
    }
  }
  function selectTarget(id: string) {
    area = undefined
    windowSize = undefined
    confirmed = false
    display = id
    s.error = null
  }
  async function choose(request?: { target: string | null }) {
    try {
      if (loadingFrame || preview || s.active) return
      loadingFrame = true
      if (request?.target && !display) {
        if (!windows.some((w) => w.id === request.target))
          windows = await host<WindowInfo[]>('capture_windows')
        if (!mounted) return
        selectTarget(windows.find((w) => w.id === request.target)?.id ?? '')
      }
      if (!mounted || s.dialog !== 'capture' || s.active) return
      s.error = null
      if (anchored || !display) {
        if (request) await windowAction('show')
        if (!display || !mounted) return
        const id = display
        const frame = await host<ArrayBuffer>('window_preview', { id })
        if (mounted && s.dialog === 'capture' && id === display) preview = frame
      } else {
        await host('pick_region', { displayId: display })
      }
    } catch (e) {
      if (mounted) {
        s.fail(e)
        await windowAction('show').catch(s.fail)
      }
    } finally {
      if (mounted) {
        loadingFrame = false
        s.regionRequest = null
      }
    }
  }
  // A shortcut pressed while devices are loading is consumed once the
  // result listener and target list are both ready.
  $effect(() => {
    const request = s.regionRequest
    if (kind === 'roi' && request && s.dialog === 'capture' && !working && !loadingFrame)
      untrack(() => void choose(request))
  })
  async function start() {
    if (!valid || !s.settings) return
    const audio = source === 'off' ? undefined : { kind: source, device_id: audioId }
    const target: Target =
      kind === 'camera'
        ? { kind: 'camera', device_id: cam, audio }
        : kind === 'roi'
          ? { kind: 'roi', display_id: display, rect_px: area, audio }
          : audio!
    const req = toRequest(
      { ...s.settings, enable_body: body && s.bodyAvailable, body_model: bodyModel },
      target,
      visual,
      !!audio,
      'live',
    )
    if (visual) req.subject = subject
    if (confirmed && subject === 'single' && visual && audio) req.attribution = 'confirmed_single'
    req.modules = req.modules.filter((t) => t !== 'speech.text')
    if (audio && transcript) req.modules.push('speech.text')
    req.retention.transcript = !!audio && transcript && saveText && req.retention.signals
    req.retention.media = keep && req.retention.signals
    req.retention.allow_spool = req.retention.media
    await s.task(async () => {
      const item = await host<Session>('capture_start', { request: req, windowSize })
      close()
      await s.openJob(item)
      await s.refresh()
    }, tr('正在连接所选设备'))
  }
  onMount(() => {
    mounted = true
    if (kind !== 'roi') {
      void refresh(true)
      return
    }
    const unregister = listen<Rect>('roi-picked', (e) => (area = e.payload))
    void unregister
      .then(() => {
        if (mounted) return refresh(true)
      })
      .catch((e) => {
        if (!mounted) return
        s.regionRequest = null
        working = false
        s.fail(e)
        void windowAction('show').catch(s.fail)
      })
    return () => {
      mounted = false
      s.regionRequest = null
      void unregister.then(
        (fn) => fn(),
        () => {},
      )
    }
  })
</script>

{#if preview}
  <WindowCrop
    frame={preview}
    cancel={() => (preview = undefined)}
    confirm={(rect, size) => {
      area = rect
      windowSize = size
      confirmed = false
      preview = undefined
    }}
  />
{:else}
  <div class="stack capture">
    {#if working}
      <div class="row"><LoaderCircle size={16} class="spin" />{tr("读取可用设备")}</div>
    {:else}
      {#if kind === 'roi'}
        <label class="pair"
          >{tr("画面来源")}
          <select
            value={display}
            disabled={loadingFrame}
            onchange={(e) => {
              selectTarget(e.currentTarget.value)
              if (anchored) void choose()
            }}
            ><option value="">{tr("选择窗口")}</option>
            <optgroup label={tr("跟随窗口")}>
              {#each windows as target}<option value={target.id}
                  >{target.name}{target.minimized ? tr('（已最小化）') : ''}</option
                >{/each}
            </optgroup>
            <optgroup label={tr("固定屏幕位置")}>
              {#each monitors as d}<option value={d.device_id}>{tr(d.name)} {d.w}×{d.h}</option>{/each}
            </optgroup></select
          >
        </label>
        <div class="pick row">
          {#if loadingFrame}<LoaderCircle size={15} class="spin" />{tr("读取窗口画面")}
          {:else if display}
            <span
              >{anchored ? tr('跟随窗口') : tr('固定屏幕位置')}{area
                ? ' ' + area.w + ' × ' + area.h + ' px'
                : ''}</span
            >
            <span class="spacer"></span>
            <button class="text-button" onclick={() => choose()} disabled={!!s.active}
              >{area ? tr('重新框选') : tr('框选画面')}</button
            >
            {#if shortcut && !s.failedKeys.includes(shortcut)}<kbd>{shortcut}</kbd>{/if}
          {:else if shortcut && !s.failedKeys.includes(shortcut)}
            {tr("也可切到目标窗口，按")} <kbd>{shortcut}</kbd> {tr("框选")}
          {:else}{tr("选择窗口后，在预览中框选画面。")}{/if}
        </div>
      {:else if kind === 'camera'}
        <label class="pair"
          >{tr("视频来源")}<select bind:value={cam} onchange={() => (confirmed = false)}
            >{#if !cam && cameras.length}<option value="">{tr("选择摄像头")}</option>{/if}{#each cameras as d}<option
                value={d.device_id}>{d.name}</option
              >{:else}<option value="">{tr("未发现摄像头")}</option>{/each}</select
          ></label
        >
      {/if}
      <label class="pair"
        >{tr("声音来源")}
        <select value={source} onchange={(e) => resetAudio(e.currentTarget.value)}>
          {#each audioOptions as [key, name]}{#if key !== 'off' || visual}<option value={key}>{name}</option
              >{/if}{/each}
        </select>
      </label>
      {#if source !== 'off'}
        <label class="pair"
          >{zh(source)}
          <select bind:value={audioId} onchange={() => (confirmed = false)}>
            <option value="">{inputs.length ? tr('选择音频来源') : tr('暂无可用设备')}</option>
            {#each inputs as d}<option value={d.device_id}>{d.name}</option>{/each}
          </select>
        </label>
        {#if source === 'process'}<p class="risk">{tr("浏览器可能录入其他标签页的声音。")}</p>
        {:else if source === 'loopback'}<p class="risk">{tr("包括其他应用播放的声音。")}</p>{/if}
        {#if visual && subject === 'single'}<label class="check"
            ><input type="checkbox" bind:checked={confirmed} />{tr("画面与声音来自同一人")}</label
          >{/if}
        <div class="row">
          <label class="check"><input type="checkbox" bind:checked={transcript} />{tr("生成字幕")}</label>
          {#if transcript && s.settings?.history}<label class="check"
              ><input type="checkbox" bind:checked={saveText} />{tr("保存字幕")}</label
            >{/if}
        </div>
      {/if}
      {#if visual}
        <label class="pair"
          >{tr("人脸分析")}<select bind:value={subject} onchange={() => (confirmed = false)}>
            <option value="single">{tr("单人跟踪")}</option><option value="multi">{tr("多人分别分析")}</option>
          </select></label
        >
        <BodyOptions enabled={body} change={(enabled) => (body = enabled)} bind:model={bodyModel} />
      {/if}
      <div class="segment"></div>
      {#if s.settings?.history}
        <label class="check"><input type="checkbox" bind:checked={keep} />{tr("保存本次录制")}</label>
      {/if}
      {#if keep}
        <p class="risk">{tr("缓存上限")} {s.settings?.cache_limit_mb} {tr("MB，存满时自动停止录制。")}</p>
      {/if}
      {#if s.active}<p class="risk">{tr("请先结束正在进行的任务。")}</p>{/if}
    {/if}
  </div>
  <footer>
    <button class="text-button" onclick={() => refresh()} disabled={working || loadingFrame}>{tr("刷新设备")}</button
    ><span class="spacer"></span>
    <button class="secondary" onclick={close}>{tr("取消")}</button>
    <button class="primary" disabled={!valid || !!s.busy} onclick={start}
      ><Radio size={16} />{keep ? tr('录制并分析') : tr('开始采集')}</button
    >
  </footer>
{/if}

<style>
  .capture {
    min-height: 148px;
  }
  .capture .pair select {
    width: 310px;
  }
  .pick {
    font-size: 13px;
    line-height: 2;
  }
  kbd {
    background: var(--soft);
    padding: 4px 8px;
    border-radius: 6px;
    font:
      13px Consolas,
      monospace;
    white-space: nowrap;
  }
  .capture .segment {
    margin: 3px 0;
  }
</style>
