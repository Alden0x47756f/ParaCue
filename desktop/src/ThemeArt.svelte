<script lang="ts">
  import type { Theme } from './theme.svelte'
  let { theme }: { theme: Theme } = $props()
</script>

<svg viewBox="0 0 172 84" aria-hidden="true">
  <rect width="172" height="84" fill="white" rx="5" />
  {#if theme === 'pine'}
    <rect x="7" y="7" width="98" height="51" rx="4" fill="#003c33" />
    <path d="M15 20H43M15 26H56" stroke="white" stroke-width="2" />
    <rect x="15" y="38" width="19" height="7" rx="4" fill="white" />
    <g transform="rotate(12,80,32)">
      <rect x="65" y="11" width="29" height="42" fill="#092321" />
      {#each ['#f8b084', '#9689c3'] as fill, i}
        <rect x="68" y={13 + 20 * i} width="23" height="18" {fill} />
        <circle cx="82" cy={21 + i * 20} r="3" fill="#ffe4bb" />
        <path
          d="M68 22L81 27L91 21V31H68Z"
          transform={'translate(0 ' + 20 * i + ')'}
          fill={i ? '#514675' : '#a44942'}
        />
      {/each}
    </g>
    {#each [0, 1, 2, 3] as i}
      <rect x="112" y={12 + 13 * i} width="5" height="5" fill="#003c33" rx="1" />
      <path d="M121 15H144M112 20H165" transform={'translate(0 ' + 13 * i + ')'} stroke="#c6cecb" />
    {/each}
  {:else}
    <rect x="7" y="9" width="32" height="4" rx="2" fill="#222" />
    {#if theme === 'coral'}
      {#each ['#ff385c', '#6697dc', '#53525e', '#ab91d8', '#57b49b'] as fill, i}
        <g transform={'translate(' + (7 + 32 * i) + ' 20)'}>
          <rect
            width="29"
            height="31"
            rx="4"
            fill={i ? 'white' : '#fff3ef'}
            stroke={i ? '#e9e9e9' : '#ffddd4'}
          />
          <rect x="4" y="5" width="11" height="10" rx="3" {fill} />
          <rect x="4" y="22" width="17" height="2" rx="1" fill="#4e4c4a" />
        </g>
      {/each}
    {:else}
      <rect x="7" y="19" width="69" height="38" rx="3" fill="#f1f4fa" stroke="#e3e7ef" />
      <rect x="33" y="24" width="17" height="12" rx="2" fill="#a4bef4" />
      <path d="M40 27L45 30 40 33Z" fill="white" />
      <rect x="28" y="40" width="27" height="7" rx="4" fill="#14171b" />
      {#each [0, 1, 2, 3] as i}
        <g transform={'translate(' + (80 + 44 * (i % 2)) + ' ' + (19 + 21 * Math.floor(i / 2)) + ')'}>
          <rect width="41" height="17" rx="3" fill="white" stroke="#dfe1e4" />
          <circle cx="8" cy="8.5" r="3.5" fill="#a8afba" />
          <rect x="15" y="7" width="15" height="3" rx="1" fill="#575d65" />
        </g>
      {/each}
    {/if}
  {/if}
  <rect x="7" y="65" width="20" height="3" rx="1" fill="#555" />
  <path d="M7 74H165M7 79H165" stroke="#e6e6e6" />
</svg>

<style>
  svg {
    display: block;
    width: 100%;
  }
</style>
