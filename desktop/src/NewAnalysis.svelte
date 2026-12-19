<script lang="ts">
  import { tr } from './i18n.svelte'
  import { Scan, Camera, Mic, Link2, ArrowUpRight, ArrowRight, Upload } from '@lucide/svelte'
  import { studio as s } from './studio.svelte'
  import { appearance } from './theme.svelte'
  import SourceArt from './SourceArt.svelte'
  import Film from './Film.svelte'
  const sources = $derived([
    { icon: Scan, key: 'roi', title: tr('屏幕选区') },
    { icon: Camera, key: 'camera', title: tr('摄像头') },
    { icon: Mic, key: 'mic', title: tr('录制声音') },
    { icon: Link2, key: 'url', title: tr('网页视频') },
  ])
  let { dragging = false }: { dragging?: boolean } = $props()
  let skin = $derived(appearance.theme)
</script>

{#snippet dropBorder()}
  <svg class="drop-border" aria-hidden="true">
    <rect width="100%" height="100%" rx="13" />
  </svg>
{/snippet}

{#snippet tip()}
  <span class="tip">
    <span aria-hidden={dragging}>{tr("拖入视频、音频或图片")}</span>
    <span class="release" aria-hidden={!dragging}>{tr("松开即可导入")}</span>
  </span>
{/snippet}

<section class="welcome {skin}" class:dragging>
  {#if skin !== 'pine'}
    <header>
      <h1>{tr("新建分析")}</h1>
      {#if skin === 'coral'}<p>{@render tip()}</p>{/if}
    </header>
  {/if}
  {#if skin === 'pine'}
    <div class="feature">
      {@render dropBorder()}
      <Film />
      <h1>{tr("新建分析")}</h1>
      <p>{@render tip()}</p>
      <button class="primary" onclick={() => s.choose()} disabled={!s.settings || !!s.busy}
        ><Upload size={16} />{tr("导入文件")}</button
      >
    </div>
  {:else if skin === 'studio'}
    <button class="drop" aria-label={tr("导入文件")} onclick={() => s.choose()} disabled={!s.settings || !!s.busy}>
      {@render dropBorder()}
      <svg class="paper" aria-hidden="true" viewBox="0 0 138 78" fill="none">
        <defs>
          <linearGradient id="still" x2="0.12" y2="1">
            <stop stop-color="#99b5f4" /><stop offset="1" stop-color="#eaf2ff" />
          </linearGradient>
        </defs>
        <g transform="rotate(-14 48 40)">
          <rect x="16" y="12" width="65" height="49" rx="7" fill="#fff" stroke="#c7d1dd" />
          <rect x="21" y="17" width="55" height="39" rx="4" fill="#f6d4ae" />
          <circle cx="31" cy="27" r="5" fill="#fff7e2" />
          <path d="M21 48L34 38L56 54H21Z" fill="#e28a6e" />
        </g>
        <g transform="rotate(14 92 45)">
          <rect x="68" y="11" width="55" height="50" rx="7" fill="#fff" stroke="#c7d1dd" />
          <path d="M102 25L115 21V39" stroke="#6557aa" stroke-width="2.5" />
          <ellipse cx="111.6" cy="39" rx="4.7" ry="3.7" fill="#6557aa" />
        </g>
        <rect x="34" y="20" width="70" height="52" rx="8" fill="white" stroke="#bec9db" />
        <rect x="39" y="25" width="60" height="42" rx="5" fill="url(#still)" />
        <path d="M39 48Q52 41 73 53L99 47V62Q99 67 94 67H44Q39 67 39 62Z" fill="#7994d4" />
        <path d="M39 60Q62 60 75 50Q89 41 99 42V62Q99 67 94 67H44Q39 67 39 62Z" fill="#446cbc" />
        <path d="M64 38Q64 36 66 37L79 45Q80 46 79 47L66 55Q64 56 64 54Z" fill="white" />
      </svg>
      <span class="import"><Upload size={17} />{tr("导入文件")}</span>
      <span class="hint">{@render tip()}</span>
    </button>
  {:else}
    <button class="source file" onclick={() => s.choose()} disabled={!s.settings || !!s.busy}>
      {@render dropBorder()}
      <span class="art"><SourceArt kind="file" /></span>
      <span class="name">{tr("导入文件")}</span>
      <ArrowUpRight class="go" size={18} />
    </button>
  {/if}
  {#each sources as tile}
    <button
      class="source"
      onclick={() => {
        s.captureKind = tile.key
        s.dialog = tile.key === 'url' ? 'url' : 'capture'
      }}
      disabled={!s.settings}
    >
      {#if skin === 'coral'}<span class="art"><SourceArt kind={tile.key} /></span>
      {:else}<span class="symbol"><tile.icon size={skin === 'pine' ? 21 : 23} strokeWidth={1.65} /></span
        >{/if}
      <span class="name">{tile.title}</span>
      {#if skin === 'pine'}<ArrowRight class="go" size={17} />{:else}<ArrowUpRight
          class="go"
          size={17}
        />{/if}
    </button>
  {/each}
</section>

<style>
  .welcome {
    --drop-color: #5179c7;
    --release-color: #355da8;
    display: grid;
    gap: 16px;
    margin-bottom: clamp(36px, 5.8vh, 64px);
  }
  header {
    grid-column: 1/-1;
    margin-bottom: 5px;
  }
  h1 {
    font-size: 28px;
    line-height: 1.25;
    font-weight: 650;
    letter-spacing: -0.7px;
  }
  p,
  .hint {
    font-size: 14px;
    color: var(--steel);
    font-weight: 400;
  }
  .source {
    position: relative;
    justify-content: flex-start;
    text-align: left;
    border-radius: 17px;
    border: 1px solid var(--line);
    font-size: 16px;
    font-weight: 550;
    gap: 16px;
    padding: 0 clamp(16px, 2vw, 32px);
    transition:
      background 170ms,
      border-color 170ms,
      box-shadow 170ms;
  }
  .source:enabled:hover {
    border-color: #c8cdd5;
    background: var(--surface);
  }
  .source :global(.go) {
    margin-left: auto;
    color: var(--steel);
    transition: transform 170ms;
  }
  .source:enabled:hover :global(.go) {
    transform: translate(2px, -2px);
    color: var(--ink);
  }
  .symbol {
    display: grid;
    place-items: center;
    background: var(--surface);
    width: 44px;
    height: 44px;
    border-radius: 13px;
  }
  .studio {
    grid-template-columns: 1.7fr repeat(2, 1fr);
    grid-template-rows: auto repeat(2, clamp(112px, 14vh, 139px));
  }
  .drop {
    position: relative;
    grid-row: span 2;
    display: flex;
    flex-direction: column;
    background:
      radial-gradient(ellipse, #f6f8fc 30%, transparent 90%),
      radial-gradient(#d6dce7 0.85px, transparent 1px) center/13px 13px,
      #f6f8fc;
    border: 1px solid #e3e7ef;
    border-radius: 18px;
    gap: 14px;
  }
  .drop:hover:enabled {
    border-color: #aabbd6;
  }
  .drop-border {
    position: absolute;
    inset: 6px;
    width: calc(100% - 12px);
    height: calc(100% - 12px);
    overflow: visible;
    pointer-events: none;
    opacity: 0;
    transform: scale(0.975);
    transition:
      opacity 150ms,
      transform 220ms cubic-bezier(0.22, 0.8, 0.36, 1);
  }
  .drop-border rect {
    stroke: var(--drop-color);
    fill: var(--drop-color);
    fill-opacity: 0.055;
    stroke-width: 1.8;
    stroke-linecap: round;
    stroke-dasharray: 7 8;
    animation: march 780ms linear infinite paused;
  }
  .dragging .drop-border {
    opacity: 1;
    transform: none;
  }
  .dragging .drop-border rect {
    animation-play-state: running;
  }
  @keyframes march {
    to {
      stroke-dashoffset: -15;
    }
  }
  .tip {
    display: inline-grid;
    vertical-align: top;
    pointer-events: none;
  }
  .tip > span {
    grid-area: 1 / 1;
    transition:
      opacity 140ms,
      transform 220ms cubic-bezier(0.22, 0.8, 0.36, 1),
      filter 160ms;
  }
  .release {
    color: var(--release-color);
    font-weight: 550;
  }
  .tip > [aria-hidden='true'] {
    opacity: 0;
    transform: translateY(-7px);
    filter: blur(2px);
    visibility: hidden;
    transition:
      opacity 100ms,
      transform 160ms,
      filter 120ms,
      visibility 0s 160ms;
  }
  .tip > .release[aria-hidden='true'] {
    transform: translateY(7px);
  }
  .studio .tip {
    text-align: center;
  }
  .paper {
    width: 124px;
    filter: drop-shadow(0 5px 5px #38558218);
    transition: transform 200ms;
  }
  .dragging .paper,
  .drop:enabled:hover .paper,
  .coral .source:hover .art {
    transform: translateY(-3px);
  }
  .import {
    display: inline-flex;
    align-items: center;
    gap: 9px;
    color: white;
    background: var(--ink);
    border-radius: 36px;
    padding: 11px 22px;
    font-size: 15px;
    font-weight: 600;
  }
  .drop:hover .import {
    background: #303034;
  }
  .hint {
    font-size: 13px;
  }
  .coral {
    --drop-color: var(--accent);
    --release-color: #b82042;
    grid-template-columns: repeat(5, 1fr);
    gap: 18px;
  }
  .coral header {
    display: flex;
    align-items: baseline;
    gap: 20px;
    margin-bottom: 9px;
  }
  .coral h1 {
    font-size: 27px;
    font-weight: 600;
  }
  .coral .source {
    background: white;
    border-color: #e7e7e7;
    border-radius: 18px;
    align-items: flex-start;
    justify-content: space-between;
    flex-direction: column;
    padding: clamp(18px, 1.8vw, 26px);
    height: clamp(150px, 19vh, 184px);
    font-size: 16px;
    font-weight: 550;
    box-shadow: 0 2px 5px #2d231906;
  }
  .art {
    display: block;
    width: 65px;
    height: 65px;
    margin: -3px 0 0 -5px;
    transition: transform 200ms;
  }
  .coral .file {
    background: #fff3ef;
    border-color: #ffddd4;
    color: #b82042;
  }
  .coral .source:enabled:hover {
    box-shadow: var(--shadow);
    border-color: #dfdfdf;
  }
  .coral .file:enabled:hover {
    border-color: #ffafaf;
  }
  .coral .source :global(.go) {
    position: absolute;
    right: 18px;
    top: 20px;
  }
  .coral .file :global(.go) {
    color: var(--accent);
  }
  .pine {
    --drop-color: #9cf5cc;
    --release-color: #b6ffdf;
    grid-template-columns: 1.85fr 1fr;
    grid-template-rows: repeat(4, clamp(61px, 8vh, 84px));
    gap: 0 36px;
  }
  .feature {
    grid-row: span 4;
    display: flex;
    align-items: flex-start;
    justify-content: center;
    flex-direction: column;
    position: relative;
    isolation: isolate;
    overflow: hidden;
    background: #003c33;
    color: white;
    border-radius: 20px;
    padding: 0 clamp(26px, 3.2vw, 46px);
  }
  .feature h1 {
    font-size: clamp(33px, 3.45vw, 51px);
    font-family: var(--display);
    font-weight: 400;
  }
  .feature p {
    color: #d7e9df;
    margin: 12px 0 28px;
  }
  .welcome .feature .primary {
    background: white;
    color: #15211d;
    height: 43px;
    padding: 0 22px;
  }
  .welcome .feature .primary:hover:enabled {
    background: var(--accent-soft);
  }
  .pine .source {
    border-radius: 0;
    border: 0;
    border-bottom: 1px solid var(--line);
    font-weight: 500;
    padding: 0 10px;
    gap: 14px;
  }
  .pine .source:nth-child(2) {
    border-top: 1px solid var(--line);
  }
  .pine .symbol {
    background: transparent;
    color: #003c33;
    width: 28px;
  }
  .pine .source:enabled:hover {
    background: var(--surface);
    border-color: var(--line);
  }
  .pine .source:enabled:hover :global(.go) {
    transform: translateX(4px);
  }
  @media (max-width: 1000px) {
    .welcome {
      gap: 12px;
    }
    .source {
      gap: 10px;
      padding: 0 16px;
      font-size: 15px;
    }
    .symbol {
      width: 34px;
      height: 36px;
    }
    .pine {
      gap: 0 24px;
    }
    .feature p {
      font-size: 13px;
    }
    .hint {
      font-size: 12px;
    }
    .coral .source {
      padding: 17px;
    }
  }
</style>
