<script lang="ts">
  import { tr } from './i18n.svelte'
  import RollingNumber from './RollingNumber.svelte'
  import { Globe, LoaderCircle } from '@lucide/svelte'
  import { onMount } from 'svelte'
  import { rpc, percent, type Asset } from './api'
  import { studio as s } from './studio.svelte'
  import { videoUrl } from './videoUrl'
  let { close }: { close: () => void } = $props()
  let active = $derived(s.urlAsset && ['resolving', 'downloading'].includes(s.urlAsset.status))
  let selected = $state<number>()
  let submitting = $state(false)
  let alive = true
  let valid = $derived(videoUrl(s.url))
  async function fetchMedia() {
    if (!valid || !s.settings || submitting) return
    submitting = true
    s.error = null
    s.urlAsset = undefined
    await s.task(async () => {
      const value = await rpc<Asset>('web', { url: valid, consent: true, index: selected, once: true })
      if (alive && s.dialog === 'url') s.urlAsset = value
      else await rpc('cancel_asset', { asset_id: value.asset_id })
    })
    submitting = false
  }
  async function stop() {
    close()
  }
  onMount(() => {
    let busy = false
    const timer = setInterval(async () => {
      if (busy || !s.urlAsset || s.dialog !== 'url') return
      busy = true
      try {
        const aid = s.urlAsset.asset_id
        if (active) {
          const latest = await rpc<Asset>('asset', { asset_id: aid })
          if (!alive || s.dialog !== 'url' || s.urlAsset?.asset_id !== aid) return
          s.urlAsset = latest
        }
        if (s.urlAsset.status === 'ready') {
          const asset = s.urlAsset
          s.urlAsset = undefined
          s.url = ''
          await s.setup(asset)
        }
      } catch (e) {
        s.fail(e)
      } finally {
        busy = false
      }
    }, 500)
    return () => {
      alive = false
      clearInterval(timer)
      const item = s.urlAsset
      if (item && ['resolving', 'downloading'].includes(item.status)) {
        void rpc('cancel_asset', { asset_id: item.asset_id }).catch(s.fail)
      }
      s.urlAsset = undefined
      s.url = ''
    }
  })
</script>

<div class="stack">
  <input
    type="text"
    inputmode="url"
    aria-label={tr("网页地址")}
    placeholder={tr("粘贴视频链接")}
    disabled={!!active || submitting}
    bind:value={s.url}
    onkeydown={(e) => {
      if (e.key === 'Enter' && !s.urlAsset?.candidates?.length) void fetchMedia()
    }}
    oninput={() => {
      s.urlAsset = undefined
      selected = undefined
      s.error = null
    }}
  />
  {#if active}
    <div class="row">
      <LoaderCircle class="spin" size={16} />{s.urlAsset?.status === 'resolving'
        ? tr('正在读取视频信息')
        : tr('正在获取视频')} <span class="spacer"></span>{#if s.urlAsset?.progress != null}<RollingNumber
          value={percent(s.urlAsset.progress)}
        />{/if}
    </div>
    <div class="track"><i style:width={percent(s.urlAsset?.progress || 0)}></i></div>
  {:else}
    {#if s.url.trim() && !valid}<p class="small-text">{tr("请检查视频链接。")}</p>{/if}
    {#if s.urlAsset?.status === 'failed'}<p class="risk">{tr(s.urlAsset.error?.message)}</p>{/if}
    {#if s.urlAsset?.candidates?.length}
      <label class="stack"
        >{tr("请选择一条视频")}<select bind:value={selected}
          ><option value={undefined}>{tr("选择单条资源")}</option>{#each s.urlAsset.candidates as entry}<option
              value={entry.index}>{entry.title}</option
            >{/each}</select
        ></label
      >
    {/if}
  {/if}
</div>
<footer>
  <button class="secondary" onclick={stop}>{active ? tr('取消获取') : tr('取消')}</button>
  {#if !active}<button
      class="primary"
      disabled={submitting || !valid || !!(s.urlAsset?.candidates?.length && !selected)}
      onclick={fetchMedia}><Globe size={15} />{tr("获取视频")}</button
    >{/if}
</footer>
