<script lang="ts">
  import { tr, locale } from './i18n.svelte'
  import { onMount } from 'svelte'
  import { open } from './prompts.svelte'
  import { Copy, FolderOpen, Globe, Terminal, ChevronRight } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import { rpc, zh, type Topic } from './api'
  let { close }: { close: () => void } = $props()
  let tab = $state('api'),
    port = $state(s.settings?.api.port ?? 18765)
  let session = $state(s.item?.id ?? s.jobs[0]?.id ?? '')
  let root = $state('')
  let ttl = $state(15)
  let rights = $state<string[]>(['read'])
  let topics = $state<Topic[]>([
    'face.expression',
    'face.action',
    'audio.vad',
    'audio.prosody',
    'audio.expression',
    'state.expression',
    'system.quality',
  ])
  let cliRights = $state<string[]>([...(s.settings?.cli.permissions ?? ['read'])])
  let cliTopics = $state<Topic[]>([...(s.settings?.cli.topics ?? [])])
  let cliRoot = $state(s.settings?.cli.import_root ?? '')
  let active = $state<number | null>(null),
    token = $state(''),
    expires = $state(0),
    copied = $state(false)
  let sample = $state('face.expression')
  const perms = ['read', 'create', 'control', 'export', 'delete', 'transcript', 'mesh', 'notes', 'turns']
  const neededTopics: Topic[] = [
    'speech.text',
    'audio.expression',
    'audio.vad',
    'audio.prosody',
    'system.quality',
    'face.box',
  ]
  const currentRights = $derived(tab === 'api' ? rights : cliRights)
  const missing = $derived([
    ...['read', 'transcript'].filter((k) => !currentRights.includes(k)).map((k) => zh(k)),
    ...neededTopics
      .filter((k) => !(tab === 'api' ? topics : cliTopics).includes(k))
      .map((k) => s.caps?.modules.find((m) => m.id === k)?.label ?? k),
  ])
  function grantDialogue() {
    const allowed = [...new Set([...currentRights, 'read', 'transcript'])]
    const required = [...new Set([...(tab === 'api' ? topics : cliTopics), ...neededTopics])]
    if (tab === 'api') {
      rights = allowed
      topics = required
    } else {
      cliRights = allowed
      cliTopics = required
    }
  }
  async function grant() {
    await s.task(async () => {
      const selected = s.jobs.find((j) => j.id === session)
      const result = await rpc<{ port: number; token: string; expires: number }>('http_on', {
        port,
        permissions: rights.filter(
          (p) => p !== 'fetch' || (rights.includes('create') && s.settings?.network === 'fetch_only'),
        ),
        topics,
        sessions: session ? [session] : [],
        roots: root ? [root] : [],
        assets: selected?.asset_id ? [selected.asset_id] : [],
        ttl: ttl * 60,
      })
      active = result.port
      token = result.token
      expires = result.expires
      copied = false
    })
  }
  async function copy() {
    try {
      await navigator.clipboard.writeText(token)
      copied = true
      setTimeout(() => (copied = false), 2500)
    } catch (e) {
      s.fail(e)
    }
  }
  onMount(() => {
    const sync = () =>
      void rpc<{ port: number | null }>('http_status')
        .then((r) => {
          active = r.port
          if (!r.port) token = ''
        })
        .catch(s.fail)
    sync()
    const timer = setInterval(() => {
      if (active) sync()
    }, 2500)
    return () => clearInterval(timer)
  })
</script>

<div class="tabs">
  <button class:active={tab === 'api'} onclick={() => (tab = 'api')}>{tr("本机 API")}</button><button
    class:active={tab === 'cli'}
    onclick={() => (tab = 'cli')}>{tr("命令行")}</button
  ><button class:active={tab === 'modules'} onclick={() => (tab = 'modules')}>{tr("主题与样本")}</button>
</div>
<div class="stack dev">
  {#if tab === 'api' && active}
    <div class="row"><Globe size={17} />{tr("本机接口正在运行")}</div>
    <code>http://127.0.0.1:{active}/api/v1</code>
    {#if token}
      <p class="small-text">
        {tr("临时 Bearer 令牌")} {new Date(expires * 1000).toLocaleTimeString(locale.language)} {tr("失效。关闭窗口后无法再次查看。")}
      </p>
      <div>
        <button class="secondary compact" onclick={copy}
          ><Copy size={14} />{copied ? tr('已复制到剪贴板') : tr('复制临时令牌')}</button
        >
      </div>
    {:else}<p class="small-text">{tr("如需新令牌，请先关闭接口再重新授权。")}</p>{/if}
    <footer>
      <button class="secondary" onclick={close}>{tr("返回")}</button><button
        class="primary"
        onclick={() =>
          s.task(async () => {
            await rpc('http_off')
            active = null
            token = ''
          })}>{tr("关闭接口并撤销授权")}</button
      >
    </footer>
  {:else if tab === 'api' || tab === 'cli'}
    {#if tab === 'api'}
      <p class="small-text">{tr("仅监听 127.0.0.1，默认关闭。访问范围限所选会话和临时授权期间新建的任务。")}</p>
      <label class="pair"
        >{tr("授权会话")}<select bind:value={session}
          ><option value="">{tr("不授权已有任务")}</option>{#each s.jobs as row}<option value={row.id}
              >{row.name} {row.id.slice(-5)}</option
            >{/each}</select
        ></label
      >
      <div class="row">
        <label class="row"
          >{tr("端口")} <input aria-label={tr("端口")} type="number" min="1024" max="65535" bind:value={port} /></label
        >
        <span class="spacer"></span><label class="row"
          >{tr("有效期")} <select bind:value={ttl}
            >{#each [5, 15, 30, 60] as m}<option value={m}>{m} {tr("分钟")}</option>{/each}</select
          ></label
        >
      </div>
    {:else}
      <code>paracue-cli.exe capabilities --json</code>
      <p class="risk">{tr("命令行权限对本机同一用户下的所有会话生效。")}</p>
    {/if}
    <strong>{tr("允许的操作")}</strong>
    <div class="grid">
      {#each perms as p}
        {#if tab === 'api'}<label class="check"
            ><input type="checkbox" value={p} bind:group={rights} />{zh(p)}</label
          >
        {:else if !['delete', 'control'].includes(p)}<label class="check"
            ><input type="checkbox" value={p} bind:group={cliRights} />{zh(p)}</label
          >{/if}
      {/each}
    </div>
    {#if tab === 'cli' && cliRights.includes('create')}
      <div class="row">
        <button
          class="secondary compact"
          onclick={async () => {
            const p = await open({ directory: true, multiple: false })
            if (p) cliRoot = p
          }}><FolderOpen size={15} />{tr("批处理目录")}</button
        ><span class="ellipsis small-text" title={cliRoot}>{cliRoot || tr('仅限已导入的素材 ID')}</span>
        {#if cliRoot}<button class="text-button" onclick={() => (cliRoot = '')}>{tr("移除")}</button>{/if}
      </div>
      <small>{tr("命令行批处理需要读取和创建权限。选定目录后，可导入该目录及子目录中的素材。")}</small>
    {:else if tab === 'api' && rights.includes('create')}
      <div class="row">
        <button
          class="secondary compact"
          onclick={async () => {
            const p = await open({ directory: true, multiple: false })
            if (p) root = p
          }}><FolderOpen size={15} />{tr("授权目录")}</button
        ><span class="ellipsis small-text">{root || tr('仅限已选会话的素材')}</span>
      </div>
      {#if s.settings?.network === 'fetch_only'}<label class="check"
          ><input type="checkbox" value="fetch" bind:group={rights} />{tr("允许获取公开网页视频")}</label
        >{/if}
    {/if}
    <strong>{tr("输出主题")}</strong>
    <div class="grid">
      {#each s.caps?.modules ?? [] as m}
        {#if tab === 'api'}<label class="check"
            ><input type="checkbox" value={m.id} bind:group={topics} />{tr(m.label)}</label
          >
        {:else}<label class="check"
            ><input type="checkbox" value={m.id} bind:group={cliTopics} />{tr(m.label)}</label
          >{/if}
      {/each}
    </div>
    {#if currentRights.includes('turns')}
      {#if missing.length}
        <div class="row">
          <small>{tr("对话还需要")}{[...new Set(missing)].join(tr('、'))}</small><span class="spacer"></span><button
            class="text-button"
            onclick={grantDialogue}>{tr("补齐勾选")}</button
          >
        </div>
      {/if}
    {:else}
      <small>{tr("转写、网格与标记需要同时勾选对应操作和主题。")}</small>
    {/if}
    <footer>
      <button class="secondary" onclick={close}>{tr("取消")}</button>
      {#if tab === 'api'}<button
          class="primary"
          disabled={!port || port < 1024 || port > 65535}
          onclick={grant}>{tr("临时启用")}</button
        >
      {:else}<button
          class="primary"
          onclick={() =>
            s.task(async () => {
              await s.configure({
                cli: {
                  permissions: cliRights,
                  topics: cliTopics,
                  import_root: cliRights.includes('create') && cliRoot ? cliRoot : null,
                },
              })
              close()
            })}>{tr("保存命令行权限")}</button
        >{/if}
    </footer>
  {:else}
    <select aria-label={tr("输出主题")} bind:value={sample}
      >{#each s.caps?.modules ?? [] as m}<option value={m.id}>{m.id} {tr(m.label)}</option>{/each}</select
    >
    {#each s.caps?.modules ?? [] as m}
      {#if m.id === sample}
        <p>{tr(m.description)}</p>
        <pre>{JSON.stringify(m.example, null, 2)}</pre>
        <span class="small-text"
          >{tr("合成示例  点值有效期")} {m.ttl_ms} ms {m.available ? tr('模型可用') : tr('模块不可用')}</span
        >
      {/if}
    {/each}
    <footer><button class="primary" onclick={close}>{tr("完成")}</button></footer>
  {/if}
</div>

<style>
  .dev {
    margin-top: 22px;
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 12px;
  }
  .check {
    font-size: 13px;
  }
  pre,
  code {
    display: block;
    padding: 14px;
    border-radius: 12px;
    background: var(--surface);
    overflow: auto;
    font:
      13px/1.6 Consolas,
      monospace;
    margin: 0;
  }
  pre {
    max-height: 225px;
  }
  .pair select {
    max-width: 280px;
  }
  input[type='number'] {
    width: 120px;
  }
</style>
