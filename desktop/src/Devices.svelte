<script lang="ts">
  import { tr } from './i18n.svelte'
  import { deviceLabels, type Settings, type Request, type DeviceMap, type Backend } from './api'

  type Policy = Pick<Settings, 'backend' | 'devices' | 'speech_backend'>
  let {
    config,
    set,
    audio = true,
    visual = true,
    video = true,
  }: {
    config: Settings | Request
    set: (patch: Partial<Policy>) => void
    audio?: boolean
    visual?: boolean
    video?: boolean
  } = $props()
  type Key = keyof DeviceMap | 'sensevoice'
  const fields: [Key, string][] = $derived([
    ['decoder', tr('视频解码')],
    ['yunet', tr('YuNet 检测')],
    ['pyfeat', tr('Py-Feat 表情')],
    ['mediapipe', tr('MediaPipe 关键点')],
    ['sface', tr('SFace 分组')],
    ['silero', tr('Silero 语音活动')],
    ['sensevoice', tr('SenseVoice 识别')],
    ['pyannote', tr('pyannote 分段')],
    ['campplus', tr('CAM++ 声纹')],
  ])
  function used(key: Key) {
    if (key === 'decoder') return visual && video
    if (key === 'mediapipe') return visual && config.vision !== 'pyfeat'
    if (key === 'pyfeat' || key === 'yunet') return visual && config.vision !== 'mediapipe'
    return key === 'sface' ? visual : audio
  }
  function choose(key: Key, gpu: boolean) {
    const value = gpu ? 'cuda' : 'cpu'
    if (key === 'sensevoice') set({ speech_backend: value })
    else set({ devices: { ...config.devices, [key]: value } })
  }
</script>

<div class="devices">
  <label class="policy"
    >{tr("推理设备")}
    <select
      aria-label={tr("推理设备")}
      value={config.backend}
      onchange={(e) => set({ backend: e.currentTarget.value as Backend })}
    >
      {#each Object.entries(deviceLabels) as [id, title]}<option value={id}>{tr(title)}</option>{/each}
    </select>
  </label>
  {#if config.backend === 'mixed'}
    <div class="assignments">
      {#each fields.filter(([key]) => used(key)) as [key, label]}
        {@const unavailable = key === 'mediapipe'}
        {@const gpu =
          !unavailable &&
          (key === 'sensevoice' ? config.speech_backend !== 'cpu' : config.devices[key] === 'cuda')}
        <div class="assignment">
          <span>{label}</span>
          <div class="toggle" role="group" aria-label={label}>
            <button type="button" aria-pressed={!gpu} onclick={() => choose(key, false)}>CPU</button>
            <button type="button" aria-pressed={gpu} disabled={unavailable} onclick={() => choose(key, true)}
              >GPU</button
            >
          </div>
        </div>
      {/each}
    </div>
  {/if}
  {#if config.backend !== 'cpu'}
    <small
      >{visual && config.vision !== 'pyfeat' ? tr('Windows 版 MediaPipe 使用 CPU。') : ''}{tr("GPU 不可用时自动回退，实际设备见分析详情。")}</small
    >
  {/if}
</div>

<style>
  .devices {
    display: grid;
    gap: 9px;
  }
  .policy,
  .assignment {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
  }
  .policy select {
    width: min(200px, 61%);
  }
  .assignments {
    display: grid;
    padding: 4px 12px;
    border-radius: 13px;
    border: 1px solid var(--line);
  }
  .assignment {
    min-height: 38px;
    font-size: 13px;
    color: var(--slate);
  }
  .assignment + .assignment {
    border-top: 1px solid var(--line);
  }
  .toggle {
    display: flex;
    background: var(--soft);
    border-radius: 9px;
    padding: 2px;
  }
  .toggle button {
    min-width: 44px;
    padding: 3px 7px;
    font-size: 12px;
    border-radius: 7px;
  }
  .toggle [aria-pressed='true'] {
    color: white;
    background: var(--ink);
  }
  small {
    color: var(--steel);
    font-size: 12px;
  }
</style>
