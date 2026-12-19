<script lang="ts">
  import { tr } from './i18n.svelte'
  import { onDestroy } from 'svelte'
  import { LoaderCircle, Plug, Trash2 } from '@lucide/svelte'
  import { protocols, cancelCloud, type Protocol, type CloudEditor } from './cloud.svelte'
  let { editor }: { editor: CloudEditor } = $props()
  onDestroy(() => cancelCloud(editor.ticket))
</script>

{#if editor.saved}
  <fieldset disabled={!!editor.ticket} class="stack cloud-fields" oninput={() => (editor.message = '')}>
    <label
      >{tr("模型配置")}
      <select
        aria-label={tr("模型配置")}
        value={editor.slot}
        onchange={(e) => editor.choose(e.currentTarget.value)}
      >
        {#each Object.entries(protocols) as [id, label]}
          <option value={id}>{editor.saved.profiles[id]?.model || label}</option>
        {/each}
        {#each Object.entries(editor.saved.profiles).filter(([, p]) => p.slot) as [id, entry]}
          <option value={id}>{entry.label} {entry.model}</option>
        {/each}
        {#if editor.draft.slot && !editor.previous}<option value={editor.slot}>{tr("新建自定义配置")}</option>{/if}
        <option value="new">{tr("＋ 添加第三方模型")}</option>
      </select>
    </label>
    {#if editor.draft.slot}
      <label
        >{tr("配置名称")}<input
          maxlength="48"
          autocomplete="off"
          placeholder={tr("选填，方便切换服务")}
          bind:value={editor.draft.label}
        /></label
      >
    {/if}
    <label
      >{tr("接口协议")}
      <select
        value={editor.draft.protocol}
        onchange={(e) => editor.protocol(e.currentTarget.value as Protocol)}
      >
        {#each Object.entries(protocols) as [key, label]}<option value={key}>{label}</option>{/each}
      </select>
    </label>
    <label
      >{tr("接口地址")}<input
        type="url"
        spellcheck="false"
        autocomplete="off"
        bind:value={editor.draft.base_url}
        placeholder={tr("https://…/v1 或 http://127.0.0.1:端口/v1")}
        oninput={() => {
          editor.key = ''
          editor.clearKey = false
        }}
      /></label
    >
    <label
      >{tr("模型名称")}<input
        spellcheck="false"
        autocomplete="off"
        bind:value={editor.draft.model}
        placeholder={tr("填写服务商提供的模型 ID")}
        maxlength="200"
      /></label
    >
    <label
      >{tr("API 密钥")}<input
        type="password"
        autocomplete="new-password"
        spellcheck="false"
        bind:value={editor.key}
        disabled={editor.clearKey}
        placeholder={editor.reuseKey
          ? tr('已保存，留空沿用')
          : editor.local
            ? tr('本机模型无需鉴权可留空')
            : tr('填写当前地址的密钥')}
      /></label
    >
    {#if editor.local && editor.sameEndpoint && !editor.previous?.anonymous}
      <label class="clear"
        ><input
          type="checkbox"
          bind:checked={editor.clearKey}
          onchange={() => (editor.key = '')}
        />{tr("移除此配置的密钥")}</label
      >
    {/if}
  </fieldset>
  <div class="row">
    {#if editor.ticket}
      <button type="button" class="secondary compact" onclick={() => cancelCloud(editor.ticket)}
        ><LoaderCircle class="spin" size={14} />{tr("取消测试")}</button
      >
    {:else}
      <button
        type="button"
        class="secondary compact"
        title={tr("发送测试文本，可能会产生少量费用")}
        onclick={() => editor.test()}><Plug size={14} />{tr("测试连接")}</button
      >
    {/if}
    {#if editor.success && editor.message}<span class="ok small-text" role="status">{tr(editor.message)}</span
      >{/if}
    <span class="spacer"></span>
    {#if editor.previous}<button
        type="button"
        class="text-button"
        disabled={!!editor.ticket}
        onclick={() => editor.remove()}><Trash2 size={14} />{tr("清除配置")}</button
      >{/if}
  </div>
{:else if editor.invalid}
  <button type="button" class="secondary compact" onclick={() => editor.remove()}>{tr("重置模型配置")}</button>
{:else}
  <LoaderCircle size={16} class="spin" />
{/if}
{#if editor.message && !editor.success}<div class="risk" role="alert">{tr(editor.message)}</div>{/if}

<style>
  fieldset {
    margin: 0;
    border: 0;
    padding: 0;
    min-width: 0;
    gap: 15px;
  }
  .cloud-fields label {
    font-size: 14px;
    display: grid;
    grid-template-columns: 92px minmax(0, 1fr);
    align-items: center;
    gap: 12px;
  }
  .cloud-fields label select {
    width: 100%;
    font-size: 14px;
  }
  .cloud-fields label.clear {
    display: flex;
    margin-left: 104px;
    font-size: 13px;
    gap: 8px;
  }
  .ok {
    color: var(--success);
  }
</style>
