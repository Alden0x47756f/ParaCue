 <script lang="ts">
  import { tr } from './i18n.svelte'
  import {
    Scan,
    Camera,
    Mic,
    ArrowRight,
    Search,
    Video,
    AudioLines,
    Image,
    Trash2,
    History,
    Pause,
    Play,
    Square,
    Clock3,
    LoaderCircle,
    FilePlus2,
  } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import { completion, date, ended, formatTime, percent, zh, modelBusy, type Session } from './api'
  import NewAnalysis from './NewAnalysis.svelte'
  let { dragging = false }: { dragging?: boolean } = $props()
  let search = $state('')
  let filter = $state('all')
  let history = $derived(s.page === 'history')
  let space = $state(0)
  const rowHeight = 67
  let capacity = $derived(Math.max(0, Math.floor((space - 1) / rowHeight)))
  let filtered = $derived(
    history
      ? s.jobs.filter(
          (j) =>
            j.name.toLowerCase().includes(search.trim().toLowerCase()) &&
            (filter === 'all' ||
              (filter === 'active' && (!ended(j) || j.repairing || modelBusy(j))) ||
              filter === j.kind ||
              (filter === 'audio' && ['mic', 'process', 'loopback'].includes(j.kind)) ||
              (filter === 'video' && ['roi', 'camera'].includes(j.kind))),
        )
      : s.jobs.slice(0, capacity),
  )
  function remove(item: Session) {
    s.deleteItem = item
    s.dialog = 'delete'
  }
</script>

<main class="home" class:history style:--row-height={rowHeight + 'px'}>
  {#if !history}<NewAnalysis {dragging} />{/if}
  <section class="recent">
    <div class="section-head">
      {#if history}
        <h1>{tr("会话记录")}</h1>
        <button class="primary" onclick={() => s.choose()}><FilePlus2 size={16} />{tr("导入文件")}</button>
      {:else}
        <h2>{tr("最近会话")}</h2>
        {#if s.jobs.length}<button class="text-button" onclick={() => s.navigate('history')}
            >{tr("查看全部")} <ArrowRight size={15} /></button
          >{/if}
      {/if}
    </div>
    {#if history}
      <div class="filters">
        <div class="tabs">
          {#each [['all', tr('全部')], ['active', tr('进行中')], ['video', tr('视频')], ['audio', tr('声音')], ['image', tr('图片')]] as [val, title]}
            <button class:active={filter === val} onclick={() => (filter = val)}>{title}</button>
          {/each}
        </div>
        <label class="search"
          ><Search size={16} /><input
            type="search"
            bind:value={search}
            placeholder={tr("搜索会话名称")}
            aria-label={tr("搜索会话")}
          /></label
        >
      </div>
    {/if}
    <div class="records" bind:clientHeight={space}>
      {#if filtered.length}
        <div class="list">
          {#each filtered as job (job.id)}
            {@const active = !ended(job)}
            {@const Icon =
              job.kind === 'image'
                ? Image
                : job.kind === 'audio'
                  ? AudioLines
                  : job.kind === 'roi'
                    ? Scan
                    : job.kind === 'camera'
                      ? Camera
                      : job.kind === 'video'
                        ? Video
                        : Mic}
            <div class="row" class:running={active}>
              <button class="row-open" onclick={() => s.openJob(job)} title={job.name}>
                <span class="kind-icon"><Icon size={18} /></span>
                <span class="row-title ellipsis">{job.name}</span>
                <span class="duration"
                  >{job.duration_ms ? formatTime(job.duration_ms, false) : zh(job.kind)}</span
                >
                <span class="state" class:failed={job.status === 'failed'}>
                  {#if (active && job.status !== 'paused') || job.repairing || modelBusy(job)}<LoaderCircle
                      class="spin"
                      size={14}
                    />{/if}
                  {job.interrupted
                    ? tr('等待恢复')
                    : job.repairing
                      ? tr('补转写中')
                      : !active && modelBusy(job)
                        ? job.model_run?.state === 'checking'
                          ? tr('整体核对中')
                          : tr('分段分析中')
                        : zh(job.status)}
                  {#if active && job.duration_ms > 0 && job.request.mode === 'batch'}
                    {percent(completion(job))}
                  {/if}
                </span>
                <span class="created">{date(job.created_ms)}</span>
              </button>
              <div class="row-actions">
                {#if active}
                  <button
                    class="icon"
                    aria-label={job.status === 'paused' ? tr('恢复任务') : tr('暂停任务')}
                    title={job.status === 'paused' ? tr('恢复') : tr('暂停')}
                    onclick={() => s.control(job.status === 'paused' ? 'resume' : 'pause', {}, job)}
                  >
                    {#if job.status === 'paused'}<Play size={15} />{:else}<Pause size={15} />{/if}
                  </button>
                  <button
                    class="icon"
                    aria-label={tr("取消任务")}
                    title={tr("取消任务")}
                    onclick={() => s.control('cancel', {}, job)}><Square size={15} /></button
                  >
                {:else}
                  <button
                    class="icon trash"
                    title={tr("删除会话")}
                    aria-label={tr("删除会话")}
                    onclick={() => remove(job)}><Trash2 size={16} /></button
                  >
                {/if}
              </div>
            </div>
          {/each}
        </div>
      {:else if !history && !capacity}{:else if s.settings}
        <div class="empty-list">
          {#if s.jobs.length}<Search size={24} />{tr("没有匹配的会话")}
          {:else}<Clock3 size={23} strokeWidth={1.6} />{tr("暂无会话记录")}{/if}
        </div>
      {:else if !s.error}
        <div class="empty-list"><LoaderCircle class="spin" size={19} />{tr("正在打开本机引擎")}</div>
      {/if}
      {#if history && s.hasMore}
        <button class="secondary compact more" onclick={() => s.loadMore()}>{tr("加载更多会话")}</button>
      {/if}
    </div>
  </section>
</main>

<style>
  .home {
    flex: 1;
    width: min(1120px, 90%);
    margin: 0 auto;
    padding: clamp(30px, 6vh, 76px) 0 44px;
    display: flex;
    flex-direction: column;
  }
  .more {
    margin: 18px auto;
    display: flex;
  }
  .home:not(.history) {
    height: 100%;
  }
  .home:not(.history) .recent {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
  }
  .home:not(.history) .records {
    flex: 1;
    overflow: clip;
    min-height: 0;
  }
  .home:not(.history) .row {
    height: var(--row-height);
  }
  h1 {
    font-size: 32px;
    letter-spacing: -0.9px;
    font-weight: 650;
  }
  .kind-icon {
    display: grid;
    place-items: center;
    background: var(--surface);
    border-radius: 12px;
    width: 40px;
    height: 40px;
  }
  .section-head,
  .filters {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 20px;
  }
  .section-head {
    margin-bottom: 18px;
  }
  h2 {
    font-size: 20px;
    font-weight: 650;
    letter-spacing: -0.5px;
  }
  .filters {
    margin: 12px 0 22px;
  }
  .search {
    display: flex;
    align-items: center;
    background: var(--surface);
    border-radius: 99px;
    padding: 0 14px;
    gap: 8px;
    color: var(--steel);
  }
  .search input {
    background: none;
    border: 0;
    padding: 9px 0;
    width: 184px;
  }
  .search input:focus {
    box-shadow: none;
    outline: none;
  }
  .empty-list {
    border-top: 1px solid var(--line);
    padding: 44px;
    display: flex;
    color: var(--steel);
    font-size: 14px;
    justify-content: center;
    align-items: center;
    gap: 10px;
  }
  .empty-list :global(svg) {
    color: #9ca2ac;
  }
  .list {
    border-top: 1px solid var(--line);
  }
  .row {
    display: flex;
    align-items: center;
    gap: 8px;
    border-bottom: 1px solid #eef0f3;
  }
  .row:hover {
    background: #fafbfc;
  }
  .row-open {
    flex: 1;
    min-width: 0;
    display: grid;
    grid-template-columns: 36px minmax(120px, 1fr) 88px 128px 132px;
    text-align: left;
    gap: 14px;
    align-items: center;
    font-size: 13px;
    min-height: 66px;
    border-radius: 0;
    color: var(--steel);
    padding: 0 8px;
  }
  .row-title {
    font-size: 14px;
    font-weight: 550;
    color: var(--ink);
  }
  .kind-icon {
    width: 34px;
    height: 34px;
    border-radius: 10px;
    color: var(--slate);
  }
  .row-actions {
    width: 78px;
    display: flex;
    justify-content: flex-end;
    margin-right: 4px;
  }
  .row-actions .trash {
    opacity: 0.35;
  }
  .row:hover .trash,
  .row-actions .trash:focus-visible {
    opacity: 1;
  }
  .state {
    display: flex;
    gap: 5px;
    align-items: center;
  }
  .failed {
    color: var(--error);
  }
  .duration,
  .created {
    font-variant-numeric: tabular-nums;
  }
  @media (max-width: 1000px) {
    .row-open {
      grid-template-columns: 34px minmax(120px, 1fr) 70px 92px 110px;
    }
    .home {
      width: 92%;
    }
  }
</style>
