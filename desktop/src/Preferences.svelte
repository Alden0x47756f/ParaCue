<script lang="ts">
  import { tr } from './i18n.svelte'
  import { onDestroy, tick, untrack } from 'svelte'
  import ThemeArt from './ThemeArt.svelte'
  import CloudForm from './CloudForm.svelte'
  import { CloudEditor } from './cloud.svelte'
  import { appearance, themes, previewTheme, saveTheme } from './theme.svelte'
  import Devices from './Devices.svelte'
  import BodyOptions from './BodyOptions.svelte'
  import { gpuBatchEnabled } from './api'
  import GpuBatch from './GpuBatch.svelte'
  import { open } from './prompts.svelte'
  import { ChevronRight, FolderOpen, Gauge, Terminal, RefreshCcw } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import { rpc, problem, bytes, type Caps, type Settings } from './api'
  let { close }: { close: () => void } = $props()
  const initial = JSON.stringify(s.settings)
  const cloud = new CloudEditor()
  let settings = $state<Settings>(JSON.parse(initial))
  let tab = $state('analysis')
  let selected = $state('analysis')
  let pane: HTMLDivElement
  let fade: Animation | undefined
  let resize: Animation | undefined
  let revision = 0
  const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches

  // The scrollport keeps its natural height and gutter. Only the outer clip
  // moves, so the animation cannot resize the cards and retrigger itself.
  function fitPage(node: HTMLElement) {
    const wrapper = node.parentElement!
    let height: number | undefined
    const observer = new ResizeObserver(([entry]) => {
      const next = entry.borderBoxSize[0].blockSize
      if (next === height) return
      const from = resize?.playState === 'running' ? parseFloat(getComputedStyle(wrapper).height) : height
      height = next
      resize?.cancel()
      if (reduced() || !from || from === next) return
      resize = wrapper.animate([{ height: from + 'px' }, { height: next + 'px' }], {
        duration: 265,
        easing: 'cubic-bezier(.22,.78,.2,1)',
      })
    })
    observer.observe(node, { box: 'border-box' })
    return { destroy: () => observer.disconnect() }
  }
  async function switchPage(key: string) {
    if (selected === key) return
    const version = ++revision
    selected = key
    if (key === 'cloud' && !cloud.saved) void cloud.load()
    if (key === 'models') void models()
    const motion = !reduced()
    const blurred = { filter: 'blur(5px)', opacity: 0.14 }
    const clear = { filter: 'blur(0px)', opacity: 1 }
    const current = getComputedStyle(pane)
    const start = { filter: current.filter, opacity: current.opacity }
    fade?.cancel()
    if (motion) {
      fade = pane.animate([start, blurred], { duration: 85, easing: 'ease-in', fill: 'forwards' })
      await fade.finished.catch(() => {})
      if (version !== revision) return
    }
    tab = key
    await tick()
    if (version !== revision) return
    pane.parentElement!.scrollTop = 0
    fade?.cancel()
    if (motion)
      fade = pane.animate([blurred, clear], {
        duration: 210,
        delay: 30,
        easing: 'ease-out',
        fill: 'backwards',
      })
  }
  let waiting = $state(false)
  let savedTheme = untrack(() => appearance.theme)
  onDestroy(() => {
    revision++
    fade?.cancel()
    resize?.cancel()
    if (appearance.theme !== savedTheme) previewTheme(savedTheme)
  })
  let tabs = $derived([
    ['analysis', tr('分析')],
    ['data', tr('存储与联网')],
    ['models', tr('模型')],
    ['cloud', tr('大模型')],
    ['theme', tr('外观')],
  ])
  async function models() {
    waiting = true
    try {
      s.caps = await rpc<Caps>('capabilities')
    } catch (e) {
      s.fail(e)
    } finally {
      waiting = false
    }
  }
  async function apply() {
    if (waiting || cloud.ticket) return
    waiting = true
    try {
      try {
        await cloud.save()
      } catch (e) {
        void switchPage('cloud')
        cloud.message = problem(e).message
        return
      }
      // An appearance-only change does not need to recheck models or register shortcuts.
      if (JSON.stringify(settings) !== initial) await s.configure(settings)
      if (appearance.theme !== savedTheme) {
        saveTheme(appearance.theme)
        savedTheme = appearance.theme
      }
      close()
    } catch (e) {
      s.fail(e)
    } finally {
      waiting = false
    }
  }
  async function choose() {
    const path = await open({ directory: true, multiple: false })
    if (path) settings.model_dir = path
  }
</script>

<nav class="tabs">
  {#each tabs as [key, name]}<button class:active={selected === key} onclick={() => switchPage(key)}
      >{name}</button
    >{/each}
</nav>
<form
  onsubmit={(e) => {
    e.preventDefault()
    void apply()
  }}
>
  <div class="reveal">
    <div class="viewport" use:fitPage>
      <div class="stack body" bind:this={pane} class:appearance={tab === 'theme'}>
        {#if tab === 'analysis'}
          <Devices config={settings} set={(v) => Object.assign(settings, v)} />
          <label class="pair"
            >{tr("默认人脸分析")}<select bind:value={settings.subject}>
              <option value="single">{tr("单人跟踪")}</option><option value="multi">{tr("多人分别分析")}</option>
            </select></label
          >
          <BodyOptions
            preference
            enabled={settings.enable_body}
            change={(enabled) => (settings.enable_body = enabled)}
            bind:model={settings.body_model}
          />
          <label class="pair"
            >{tr("视觉模型")}<select bind:value={settings.vision}
              ><option value="pyfeat">YuNet + Py-Feat + Conv16</option><option value="hybrid"
                >MediaPipe + Py-Feat + Conv16</option
              ><option value="mediapipe">{tr("仅 MediaPipe")}</option></select
            ></label
          >
          {#if gpuBatchEnabled(settings)}<GpuBatch bind:value={settings.gpu_batch} help />{/if}
          <label class="pair"
            >{tr("默认采样")}<select bind:value={settings.speed}
              ><option value="standard">{tr("标准  追踪 30 / 表情 10 Hz")}</option><option value="light"
                >{tr("轻量  追踪 15 / 表情 5 Hz")}</option
              ><option value="native">{tr("原片  逐帧追踪")}</option></select
            ></label
          >
          {#if settings.vision === 'mediapipe'}<p class="small-text">
              {tr("仅跟踪面部动作，不生成表情占比图。")}
            </p>{/if}

          <label class="check"
            ><input type="checkbox" bind:checked={settings.enable_transcript} />{tr("默认生成本地字幕")}</label
          >
          <div class="segment"></div>
          <button type="button" class="link" onclick={() => (s.dialog = 'benchmark')}
            ><Gauge size={17} />{tr("本机性能测试")} <span class="spacer"></span><span class="small-text">{tr("60 秒")}</span
            ><ChevronRight size={16} /></button
          >
          <button type="button" class="link" onclick={() => (s.dialog = 'api')}
            ><Terminal size={17} />{tr("开发者接口")} <span class="spacer"></span><ChevronRight size={16} /></button
          >
        {:else if tab === 'cloud'}
          <CloudForm editor={cloud} />
        {:else if tab === 'theme'}
          <div class="themes" role="radiogroup" aria-label={tr("界面主题")}>
            {#each themes as theme}
              <label class="theme" data-skin={theme.id}>
                <span class="thumbnail" aria-hidden="true">
                  <ThemeArt theme={theme.id} />
                </span>
                <span class="choice">
                  {tr(theme.name)}
                  <input
                    type="radio"
                    name="theme"
                    value={theme.id}
                    checked={appearance.theme === theme.id}
                    disabled={waiting}
                    onchange={() => previewTheme(theme.id)}
                  />
                </span>
              </label>
            {/each}
          </div>
        {:else if tab === 'data'}
          <label class="check"
            ><input type="checkbox" bind:checked={settings.history} />{tr("默认保留分析结果")}</label
          >
          <label class="check"
            ><input
              type="checkbox"
              bind:checked={settings.save_transcript}
              disabled={!settings.history}
            />{tr("默认将转写内容保存到历史")}</label
          >
          {#if settings.history}
            <p class="small-text">
              {tr("新会话默认保留素材副本，可在分析或采集前取消。会话文件保存在本机，删除会话时一并清理。")}
            </p>
          {/if}
          <div class="segment"></div>
          <label class="pair"
            >{tr("缓存上限（MB）")}<input
              required
              type="number"
              min="64"
              max="262144"
              step="1"
              bind:value={settings.cache_limit_mb}
            /></label
          >
          <label class="pair"
            >{tr("未使用缓存保留时间（小时）")}<input
              type="number"
              min="1"
              max="720"
              bind:value={settings.cache_ttl_hours}
              required
            /></label
          >
          <label class="pair"
            >{tr("网页导入权限")}<select bind:value={settings.network}
              ><option value="local_only">{tr("仅本机")}</option><option value="fetch_only"
                >{tr("允许按次获取网页素材")}</option
              ></select
            ></label
          >
          <p class="small-text">{tr("缓存已用")} {bytes(s.caps?.cache.used_bytes || 0)}</p>
        {:else if tab === 'models'}
          <div class="row">
            <span>{tr("离线模型目录")}</span><span class="spacer"></span><button
              type="button"
              class="text-button"
              onclick={models}><RefreshCcw size={14} class={waiting ? 'spin' : ''} />{tr("重新校验")}</button
            >
          </div>
          <div class="row">
            <input class="path" bind:value={settings.model_dir} required aria-label={tr("模型目录")} /><button
              type="button"
              class="secondary compact"
              onclick={choose}><FolderOpen size={15} />{tr("选择目录")}</button
            >
          </div>
          {#if settings.model_dir !== s.settings?.model_dir}<p class="small-text">
              {tr("保存后会检查新目录的文件。下表显示当前生效的目录。")}
            </p>{/if}
          {#each Object.entries(s.caps?.models || {}) as [file, model]}
            <div class="file-item">
              <span class:bad={!model.ready}>{model.ready ? tr('已校验') : tr('缺失或损坏')}</span>
              <code>{file}</code><span class="spacer"></span><small>{model.version}</small>
            </div>
          {/each}
        {/if}
      </div>
    </div>
  </div>
  <footer>
    <span class="small-text">ParaCue 0.2.1</span><span class="spacer"></span><button
      type="button"
      class="secondary"
      onclick={close}>{tr("取消")}</button
    ><button class="primary" disabled={waiting || !!cloud.ticket}>{tr("保存设置")}</button>
  </footer>
</form>

<style>
  .reveal {
    overflow: clip;
    /* Leave room for focus rings and the 8px scrollbar outside the form columns. */
    margin: 0 -13px -5px -5px;
  }
  .viewport {
    max-height: max(145px, calc(90vh - 213px));
    overflow: hidden auto;
    scrollbar-gutter: stable;
    padding: 0 5px 5px;
  }
  .body {
    padding-top: 22px;
    min-height: 260px;
    gap: 15px;
  }
  .body.appearance {
    min-height: 0;
  }
  :global(html[lang='en']) .body select {
    width: min(60%, 310px);
    max-width: 100%;
  }
  .themes {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 14px;
  }
  .theme {
    border: 1px solid var(--line);
    border-radius: 15px;
    background: white;
    padding: 7px;
    cursor: pointer;
    transition:
      border-color 140ms,
      box-shadow 140ms;
  }
  .theme:hover {
    border-color: var(--steel);
  }
  .theme:has(input:checked) {
    border-color: var(--accent);
    box-shadow: 0 0 0 1px var(--accent);
  }
  .theme:focus-within:has(:focus-visible) {
    outline: 2px solid var(--visual);
    outline-offset: 3px;
  }
  .choice {
    display: flex;
    padding: 12px 6px 4px;
    align-items: center;
    justify-content: space-between;
    font-weight: 550;
  }
  .thumbnail {
    display: block;
    background: var(--surface);
    border-radius: 9px;
    overflow: hidden;
    padding: 6px;
  }
  .link {
    display: flex;
    gap: 10px;
    justify-content: flex-start;
    min-height: 34px;
  }
  .link:hover {
    color: var(--steel);
  }
  .segment {
    margin: 5px 0;
  }
  .path {
    flex: 1;
    font-size: 13px;
  }
  .file-item {
    display: flex;
    align-items: center;
    gap: 14px;
    color: var(--slate);
    font-size: 12px;
  }
  .file-item > span:first-child {
    color: var(--success);
    font-size: 12px;
  }
  .file-item > span.bad:first-child {
    color: var(--error);
  }
</style>
