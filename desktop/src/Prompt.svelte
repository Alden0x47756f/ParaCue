<script lang="ts">
  import { tr } from './i18n.svelte'
  import { onMount } from 'svelte'
  import { X, ArrowRight } from '@lucide/svelte'
  import { dismiss, prompts } from './prompts.svelte'
  import Picker from './Picker.svelte'
  import { dialogMotion } from './dialogMotion'
  let dialog: HTMLDialogElement
  const current = prompts.current!
  let intro = $derived(current.kind === 'intro')
  let title = $derived(
    'title' in current
      ? current.title
      : current.kind === 'folder'
        ? tr('选择文件夹')
        : current.kind === 'save'
          ? tr('保存分析结果')
          : current.multiple
            ? tr('导入文件')
            : tr('选择文件'),
  )
  onMount(() => {
    dialog.showModal()
    const button = dialog.querySelector<HTMLElement>('[data-focus]')
    button?.focus({ preventScroll: true })
  })
</script>

<dialog
  bind:this={dialog}
  transition:dialogMotion|global
  onoutroend={() => dialog?.close()}
  class:intro
  class:picker={!('message' in current)}
  aria-label={intro ? tr('首次使用') : title}
  oncancel={(e) => {
    e.preventDefault()
    if (!dialog.inert) dismiss()
  }}
>
  {#if intro}
    <div class="art" aria-hidden="true">
      <svg viewBox="0 0 240 135" fill="none">
        <defs>
          <linearGradient id="gauge-tint" x1="0%" y1="50%" x2="100%" y2="50%">
            <stop stop-color="#36a1f5" /><stop offset=".34" stop-color="#4764ef" />
            <stop offset=".6" stop-color="#9e4de8" /><stop offset=".83" stop-color="#f0599d" />
            <stop offset="1" stop-color="#ff773b" />
          </linearGradient>
        </defs>
        <path
          d="M 26 119 A 94 94 0 0 1 214 119"
          stroke="url(#gauge-tint)"
          stroke-width="14"
          stroke-linecap="round"
        />
        {#each Array(33) as _, i}
          <path
            d={i % 4 ? 'M120 42v5' : 'M120 41v10'}
            stroke="#353d5f"
            stroke-width={i % 4 ? '1.1' : '2'}
            opacity={i % 4 ? '.27' : '.65'}
            transform={'rotate(' + ((i * 180) / 32 - 90) + ' 120 119)'}
          />
        {/each}
        <g class="needle">
          <path fill="#171b29" d="M114 119L120 42L126 119Z" />
          <circle cx="120" cy="119" r="10" fill="#171b29" />
          <circle cx="120" cy="119" r="4" fill="#fff" />
        </g>
      </svg>
    </div>
  {/if}
  <header>
    <h2>{title}</h2>
    <button class="icon small" aria-label={tr("关闭")} onclick={dismiss}><X size={18} /></button>
  </header>
  {#if 'message' in current}
    {@const prompt = current}
    <p>{tr(current.message)}</p>
    <footer>
      <button class={intro ? 'text-button' : 'secondary'} onclick={dismiss} data-focus={!intro || undefined}
        >{current.cancelLabel}</button
      >
      <button class="primary" onclick={() => prompt.resolve(true)} data-focus={intro || undefined}>
        {current.okLabel}{#if intro}<ArrowRight size={16} />{/if}
      </button>
    </footer>
  {:else}
    <Picker request={current} />
  {/if}
</dialog>

<style>
  dialog {
    padding: 24px;
    width: min(438px, 94vw);
  }
  dialog.picker {
    width: min(790px, 94vw);
    overflow: hidden;
  }
  header,
  footer {
    display: flex;
    align-items: center;
    gap: 12px;
  }
  header {
    justify-content: space-between;
    margin-bottom: 12px;
  }
  footer {
    justify-content: flex-end;
    margin-top: 24px;
  }
  p {
    color: var(--slate);
    line-height: 1.75;
    overflow-wrap: anywhere;
  }
  .intro {
    width: min(436px, 94vw);
    padding: 0 30px 28px;
    text-align: center;
  }
  .intro header {
    justify-content: center;
    margin-bottom: 8px;
  }
  .intro h2 {
    font-size: 23px;
  }
  .intro .icon {
    position: absolute;
    right: 14px;
    top: 14px;
  }
  .intro footer {
    justify-content: center;
    gap: 28px;
  }
  .intro .primary {
    height: 42px;
    padding: 0 22px;
  }
  .intro .text-button {
    padding: 0 14px;
  }
  .art {
    position: relative;
    isolation: isolate;
    margin: 0 -30px 16px;
    padding-top: 22px;
  }
  .art::before {
    content: '';
    position: absolute;
    inset: 0;
    z-index: -1;
    background: linear-gradient(115deg, #9ed4ff66, #aea4ff55, #ffadd766);
    mask-image: linear-gradient(#000, transparent);
  }
  .art svg {
    width: 203px;
    display: block;
    margin: 0 auto;
  }
  .needle {
    transform-origin: 120px 119px;
    transform: rotate(46deg);
  }
  @media (prefers-reduced-motion: no-preference) {
    .needle {
      animation: turn 770ms cubic-bezier(0.22, 1, 0.36, 1);
    }
    @keyframes turn {
      from {
        transform: rotate(-75deg);
      }
    }
  }
</style>
