<script lang="ts">
  import { tr } from './i18n.svelte'
  import RollingNumber from './RollingNumber.svelte'
  import { CloudDownload, FileWarning, LoaderCircle } from '@lucide/svelte'
  import { onDestroy } from 'svelte'
  import { percent, problem, rpc, type Asset } from './api'
  import { studio as s } from './studio.svelte'

  let { asset }: { asset: Asset } = $props()
  let active = $derived(asset.status === 'resolving' || asset.status === 'downloading')
  let selected = $state<number>()
  let submitting = $state(false)
  let error = $state('')
  let alive = true
  onDestroy(() => {
    alive = false
  })

  function current(id: string) {
    return alive && s.asset?.asset_id === id && !s.asset.path
  }
  async function refresh(id: string) {
    try {
      // The asset RPC also grants the player access to the new cache file.
      const next = await rpc<Asset>('asset', { asset_id: id })
      if (current(id)) s.asset = next
    } catch (e) {
      if (current(id)) error = problem(e).message
    }
  }
  async function recover() {
    if (!asset.web_source || active || submitting) return
    const id = asset.asset_id
    submitting = true
    error = ''
    try {
      const request = { asset_id: id, consent: true, once: true }
      const next = await rpc<Asset>('web', selected === undefined ? request : { ...request, index: selected })
      if (!current(id)) return
      selected = undefined
      if (next.status === 'ready') await refresh(id)
      else s.asset = next
    } catch (e) {
      if (current(id)) error = problem(e).message
    } finally {
      submitting = false
    }
  }
  async function cancel() {
    if (submitting) return
    submitting = true
    error = ''
    try {
      await rpc('cancel_asset', { asset_id: asset.asset_id })
    } catch (e) {
      error = problem(e).message
    } finally {
      submitting = false
    }
  }
  $effect(() => {
    if (!active || error) return
    const id = asset.asset_id
    const timer = setTimeout(() => void refresh(id), 500)
    return () => clearTimeout(timer)
  })
</script>

{#if active}
  <LoaderCircle class="spin" size={24} />
  <p role="status">
    {#if error}{tr(error)}{:else if asset.status === 'resolving'}{tr("正在读取视频信息")}{:else}{tr("正在获取视频")} <RollingNumber
        value={percent(asset.progress ?? 0)}
      />{/if}
  </p>
  <div class="row">
    {#if error}<button class="secondary compact" onclick={() => (error = '')}>{tr("刷新进度")}</button>{/if}
    <button class="secondary compact" disabled={submitting} onclick={cancel}>{tr("取消获取")}</button>
  </div>
{:else}
  <FileWarning size={30} strokeWidth={1.5} />
  {#if asset.web_source}
    <p role="status">
      {tr(error || (asset.error?.code !== 'CANCELLED' && asset.error?.message) || '网页素材已清理')}
    </p>
    {#if asset.candidates?.length}
      <select aria-label={tr("选择原视频")} bind:value={selected}>
        <option value={undefined}>{tr("选择原视频")}</option>
        {#each asset.candidates as item}<option value={item.index}>{item.title}</option>{/each}
      </select>
    {/if}
    <button
      class="secondary compact"
      title={tr("从原链接重新获取视频")}
      disabled={submitting || (!!asset.candidates?.length && selected === undefined)}
      onclick={recover}><CloudDownload size={15} />{tr("重新获取")}</button
    >
  {:else}
    <p>{tr("网页素材已清理，此会话未保存原链接")}</p>
  {/if}
{/if}

<style>
  button,
  select {
    color: var(--ink);
    max-width: 100%;
  }
</style>
