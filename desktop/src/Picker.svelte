<script lang="ts" module>
  const recent: Record<string, string> = {}
  const collator = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' })
</script>

<script lang="ts">
  import { tr } from './i18n.svelte'
  import { onMount, tick } from 'svelte'
  import {
    ArrowLeft,
    ArrowUp,
    Folder,
    HardDrive,
    FileVideo,
    FileText,
    Download,
    Image,
    Music,
    Monitor,
    House,
    Search,
    Check,
    LoaderCircle,
  } from '@lucide/svelte'
  import { host, bytes, date, problem } from './api'
  import { dismiss, type Picker } from './prompts.svelte'
  type Entry = { name: string; folder: boolean; modified: number; bytes: number }
  type Listing = {
    path: string
    parent: string | null
    places: [string, string][]
    entries: Entry[]
    file: string | null
  }
  let { request }: { request: Picker } = $props()
  let saving = $derived(request.kind === 'save')
  let folder = $derived(request.kind === 'folder')
  let label = $derived(saving ? tr('保存') : folder ? tr('选择文件夹') : tr('打开'))
  let result = $state.raw<Listing>()
  let loading = $state(false)
  let error = $state('')
  let path = $state('')
  let search = $state('')
  let name = $state('')
  let previous = $state<string[]>([])
  let selected = $state.raw<string[]>([])
  let anchor = -1
  let list: HTMLDivElement
  let count = $state(120)
  let items = $derived.by(() => {
    const needle = search.toLocaleLowerCase().trim()
    const entries = result?.entries || []
    return needle ? entries.filter((e) => e.name.toLocaleLowerCase().includes(needle)) : entries
  })
  let group = $derived(new Set(selected))
  let chosenFolder = $derived(selected.length === 1 && items.some((i) => i.folder && i.name === selected[0]))
  let changedPath = $derived(path !== result?.path)
  const shortcuts: Record<string, typeof House> = {
    桌面: Monitor,
    下载: Download,
    视频: FileVideo,
    音乐: Music,
    图片: Image,
    文档: FileText,
    主目录: House,
  }
  function join(file: string) {
    return (result?.path ?? '').replace(/[\\/]$/, '') + '\\' + file
  }
  async function load(target?: string, back = false) {
    if (loading) return
    loading = true
    error = ''
    try {
      let next: Listing
      try {
        next = await host<Listing>('browse_folder', {
          path: target?.trim().replace(/^"|"$/g, '') || null,
          extensions: request.filter?.extensions ?? [],
          saving,
        })
      } catch (e) {
        if (result || !target) throw e
        next = await host<Listing>('browse_folder', {
          path: null,
          extensions: request.filter?.extensions ?? [],
          saving,
        })
      }
      if (back) previous.pop()
      else if (result && result.path !== next.path) previous.push(result.path)
      next.entries.sort((a, b) => Number(b.folder) - Number(a.folder) || collator.compare(a.name, b.name))
      result = next
      path = next.path
      search = ''
      clearSelection()
      if (next.file) {
        const index = next.entries.findIndex((e) => e.name === next.file)
        if (index < 0 || folder) error = folder ? tr('请选择文件夹。') : tr('请选择支持的文件格式。')
        else {
          if (saving) name = next.file
          selected = [next.file]
          anchor = index
          count = Math.max(count, index + 1)
        }
      }
      await tick()
      list.scrollTop = 0
      list.querySelector('.chosen')?.scrollIntoView({ block: 'nearest' })
    } catch (e) {
      error = problem(e).message
    } finally {
      loading = false
    }
  }
  function clearSelection() {
    selected = []
    anchor = -1
    count = 120
    error = ''
    list.scrollTop = 0
  }
  function select(entry: Entry, index: number, e: MouseEvent) {
    if (loading || !result) return
    error = ''
    path = result.path
    if (!request.multiple || entry.folder) {
      selected = [entry.name]
      if (saving && !entry.folder) name = entry.name
    } else if (e.shiftKey && anchor >= 0) {
      const picked = items
        .slice(Math.min(index, anchor), Math.max(index, anchor) + 1)
        .filter((i) => !i.folder)
        .map((i) => i.name)
      selected = e.ctrlKey && !chosenFolder ? [...new Set([...selected, ...picked])] : picked
      return
    } else if ((e.ctrlKey || e.metaKey || (e.target as Element).closest('.tick')) && !chosenFolder) {
      selected = group.has(entry.name) ? selected.filter((n) => n !== entry.name) : [...selected, entry.name]
    } else selected = [entry.name]
    anchor = index
  }
  function activate(entry: Entry) {
    if (entry.folder) void load(join(entry.name))
    else if (!saving) finish([join(entry.name)])
  }
  function finish(paths: string[]) {
    if (result) recent[request.kind] = result.path
    request.resolve(paths)
  }
  function submit() {
    if (loading) return
    if (changedPath || !result) {
      void load(path)
      return
    }
    if (folder) {
      finish([chosenFolder ? join(selected[0]) : result.path])
      return
    }
    if (chosenFolder) {
      void load(join(selected[0]))
      return
    }
    if (saving) {
      const ext = '.' + request.filter!.extensions[0]
      const base = name.trim()
      if (
        !base ||
        /[<>:"/\\|?*\x00-\x1f]/.test(base) ||
        /\.$/.test(base) ||
        /^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(base)
      ) {
        error = tr('请换一个文件名。')
        return
      }
      const file = base.toLowerCase().endsWith(ext) ? base : base + ext
      if (result.entries.some((e) => e.name.toLowerCase() === file.toLowerCase())) {
        error = tr('已有同名文件，请换一个文件名。')
        return
      }
      finish([join(file)])
    } else if (selected.length) finish(selected.map(join))
  }
  function keydown(e: KeyboardEvent) {
    if (e.target instanceof HTMLInputElement || loading) return
    const buttons = Array.from(list.querySelectorAll<HTMLButtonElement>('button'))
    const index = buttons.indexOf(e.target as HTMLButtonElement)
    if (e.key === 'Backspace' && result?.parent) void load(result.parent)
    else if (e.ctrlKey && e.code === 'KeyA' && request.multiple)
      selected = items.filter((i) => !i.folder).map((i) => i.name)
    else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      const to = Math.max(0, Math.min(index + (e.key === 'ArrowDown' ? 1 : -1), buttons.length - 1))
      buttons[to]?.focus()
    } else if (e.key === 'Enter' && index >= 0) {
      if (group.has(items[index].name) && !items[index].folder && !saving) submit()
      else activate(items[index])
    } else return
    e.preventDefault()
  }
  onMount(() => {
    name = request.name || ''
    void load(recent[request.kind])
  })
</script>

<svelte:window onkeydown={keydown} />
<div class="row toolbar">
  <button
    class="icon small"
    title={tr("返回")}
    aria-label={tr("返回")}
    disabled={!previous.length || loading}
    onclick={() => load(previous.at(-1), true)}><ArrowLeft size={16} /></button
  >
  <button
    class="icon small"
    title={tr("上一级")}
    aria-label={tr("上一级")}
    disabled={!result?.parent || loading}
    onclick={() => load(result?.parent ?? undefined)}><ArrowUp size={16} /></button
  >
  <div class="address">
    <input
      aria-label={tr("文件夹路径")}
      bind:value={path}
      placeholder={tr("输入文件夹路径")}
      disabled={loading}
      onfocus={(e) => e.currentTarget.select()}
      onkeydown={(e) => {
        if (e.key === 'Enter' && !e.isComposing) {
          e.preventDefault()
          void load(path)
        }
      }}
    />
  </div>
  <label class="search-box">
    <Search size={14} /><input
      aria-label={tr("搜索当前文件夹")}
      placeholder={tr("搜索")}
      bind:value={search}
      oninput={clearSelection}
    />
  </label>
</div>
<div class="browse">
  <nav aria-label={tr("常用位置")}>
    {#each result?.places ?? [] as [key, dir]}
      {@const Icon = shortcuts[key] || HardDrive}
      <button title={dir} class:active={dir === result?.path} disabled={loading} onclick={() => load(dir)}>
        <Icon size={16} />{tr(key)}
      </button>
    {/each}
  </nav>
  <div
    class="entries"
    bind:this={list}
    onscroll={() => {
      if (list.scrollTop + list.clientHeight + 200 >= list.scrollHeight && count < items.length) count += 120
    }}
  >
    {#if loading && !result}
      <div class="blank"><LoaderCircle class="spin" size={19} /></div>
    {:else}
      {#each items.slice(0, count) as file, i (file.name)}
        <button
          aria-label={file.name}
          title={file.name}
          aria-pressed={group.has(file.name)}
          class:chosen={group.has(file.name)}
          onclick={(e) => select(file, i, e)}
          ondblclick={() => activate(file)}
          disabled={loading}
        >
          {#if request.multiple && !file.folder}<span class="tick"
              >{#if group.has(file.name)}<Check size={12} />{/if}</span
            >{/if}
          {#if file.folder}<Folder size={17} color="#a88032" fill="#ffe6ad" />
          {:else if saving}<FileText size={16} />{:else}<FileVideo size={16} />{/if}
          <span class="ellipsis filename">{file.name}</span>
          <span class="meta">{file.folder ? '' : bytes(file.bytes)}</span>
          <span class="meta modified">{file.modified ? date(file.modified) : ''}</span>
        </button>
      {:else}
        <div class="blank">
          {error ? '' : search ? tr('没有匹配的文件') : folder ? tr('没有子文件夹') : tr('这个文件夹里没有可选文件')}
        </div>
      {/each}
    {/if}
  </div>
</div>
{#if error}<p role="alert">{tr(error)}</p>{/if}
<footer>
  {#if saving}
    <label class="row file"
      >{tr("文件名")} <input
        aria-label={tr("文件名")}
        bind:value={name}
        maxlength="240"
        oninput={() => {
          selected = []
          error = ''
        }}
        onkeydown={(e) => {
          if (e.key === 'Enter' && !e.isComposing) submit()
        }}
      /></label
    >
  {:else}
    <span class="ellipsis summary"
      >{selected.length > 1
        ? tr('已选 ') + selected.length + tr(' 个文件')
        : (selected[0] ?? (folder ? result?.path : request.filter?.name))}</span
    >
  {/if}
  <button class="secondary" onclick={dismiss}>{tr("取消")}</button>
  <button
    class="primary"
    onclick={submit}
    disabled={loading || (!changedPath && (saving ? !name.trim() : !folder && !selected.length))}
  >
    {changedPath ? tr('前往') : chosenFolder && !folder ? tr('打开') : label}
  </button>
</footer>

<style>
  .toolbar {
    gap: 6px;
    margin: 2px 0 14px;
  }
  .address,
  .search-box {
    display: flex;
    position: relative;
    align-items: center;
    min-width: 0;
    color: var(--slate);
  }
  .address {
    flex: 1;
  }
  input {
    width: 100%;
    font-size: 13px;
  }
  .search-box {
    width: 160px;
    margin-left: 4px;
  }
  .search-box :global(svg) {
    position: absolute;
    left: 12px;
  }
  .search-box input {
    padding-left: 34px;
  }
  .browse {
    display: flex;
    flex: 1 1 min(390px, 52vh);
    min-height: 120px;
    border: 1px solid var(--line);
    border-radius: 12px;
    overflow: hidden;
  }
  nav,
  .entries {
    padding: 7px;
    overflow: auto;
    overscroll-behavior: contain;
  }
  nav {
    width: 132px;
    background: var(--surface);
    border-right: 1px solid var(--line);
  }
  .entries {
    flex: 1;
    min-width: 0;
  }
  nav button,
  .entries button {
    width: 100%;
    height: 36px;
    font-size: 13px;
    justify-content: flex-start;
    gap: 9px;
    border-radius: 7px;
    padding: 0 10px;
    color: var(--slate);
    user-select: none;
  }
  nav button:hover,
  .entries button:hover {
    background: var(--soft);
    color: var(--ink);
  }
  nav button.active,
  .entries button.chosen {
    background: #eaf1ff;
    color: #194aa9;
  }
  .filename {
    color: var(--ink);
    text-align: left;
    flex: 1;
    min-width: 0;
  }
  .meta {
    color: var(--steel);
    font-size: 12px;
    font-weight: 400;
  }
  .modified {
    min-width: 92px;
    text-align: right;
  }
  .tick {
    border: 1px solid #d8dee5;
    border-radius: 4px;
    width: 15px;
    height: 15px;
    display: grid;
    place-items: center;
  }
  .tick :global(svg) {
    pointer-events: none;
  }
  .chosen .tick {
    background: var(--visual);
    border-color: transparent;
    color: white;
  }
  .blank {
    height: 100%;
    display: grid;
    place-items: center;
    color: var(--steel);
  }
  footer {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-top: 18px;
  }
  .file,
  .summary {
    flex: 1;
    min-width: 0;
    white-space: nowrap;
    color: var(--slate);
    font-size: 13px;
  }
  .file input {
    flex: 1;
    margin-right: 8px;
  }
  p {
    font-size: 13px;
    margin-top: 10px;
    color: var(--error);
  }
</style>
