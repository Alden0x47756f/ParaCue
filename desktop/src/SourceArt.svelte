<script lang="ts">
  let { kind }: { kind: string } = $props()
  const id = $props.id()
  const paint = (name: string) => 'url(#' + id + name + ')'
</script>

{#snippet finish(name: string, light: string, middle: string, dark: string)}
  <linearGradient id={id + name} x1=".25" y1="0" x2=".7" y2="1">
    <stop stop-color={light} />
    <stop offset=".55" stop-color={middle} />
    <stop offset="1" stop-color={dark} />
  </linearGradient>
{/snippet}

<svg viewBox="0 0 64 64" width="100%" height="100%" fill="none" aria-hidden="true" style="display:block">
  <defs>
    <radialGradient id={id + 'shade'}>
      <stop stop-color="#1c2649" stop-opacity=".22" />
      <stop offset="1" stop-color="#1c2649" stop-opacity="0" />
    </radialGradient>
  </defs>
  <ellipse cx="32" cy="55" rx={kind === 'mic' ? 20 : 29} ry="5.5" fill={paint('shade')} />

  {#if kind === 'file'}
    <defs>
      {@render finish('pocket', '#ffab94', '#ff6866', '#f03958')}
      {@render finish('sky', '#81b8ff', '#b0dcff', '#e4eaff')}
    </defs>
    <path
      fill="#d42e49"
      d="M6 50V17a5 5 0 0 1 5-5h9c4 0 6 6 10 6h21a5 5 0 0 1 5 5v27a5 5 0 0 1-5 5H11a5 5 0 0 1-5-5Z"
    />
    <path fill="#ff7168" d="M6 23v-6a5 5 0 0 1 5-5h9c4 0 6 6 10 6h21a5 5 0 0 1 5 5v1H6Z" />
    <rect x="12" y="16" width="32" height="25" rx="3" fill="#ffddd6" transform="rotate(-9 12 16)" />
    <g transform="rotate(9 39 22)">
      <rect
        x="21"
        y="7"
        width="33"
        height="31"
        rx="3"
        fill="#fff"
        stroke="#526398"
        stroke-opacity=".19"
        stroke-width=".6"
      />
      <rect x="24" y="10" width="27" height="23" rx="1.6" fill={paint('sky')} />
      <circle cx="31" cy="15.5" r="2.8" fill="#ffe499" />
      <path d="M24 27l7-7 4 3 8-9 8 8v11H24Z" fill="#5688da" />
    </g>
    <path
      fill={paint('pocket')}
      stroke="#ed4d57"
      stroke-width=".5"
      d="M4 33a4 4 0 0 1 4-4h17c5 0 5-4 10-4h21a4 4 0 0 1 4 4l-3 20a6 6 0 0 1-6 5H13a6 6 0 0 1-6-5Z"
    />
    <path
      d="M5.5 31.5Q6.5 30 9 30h16c5 0 5-4 10-4h21"
      stroke="#fff"
      stroke-opacity=".54"
      stroke-linecap="round"
    />
    <rect x="13" y="43" width="13" height="3" rx="1.5" fill="#ffded5" />
  {:else if kind === 'roi'}
    <defs>
      {@render finish('case', '#8dc8ff', '#477cde', '#3154a6')}
      {@render finish('screen', '#6bcfff', '#458bfa', '#494be2')}
      {@render finish('stand', '#506fb0', '#9fbfee', '#6891d4')}
    </defs>
    <path d="M27 45h10l2 9H25Z" fill={paint('stand')} />
    <rect x="19" y="53" width="26" height="3.5" rx="1.75" fill="#587fc8" />
    <rect x="19" y="52" width="26" height="3" rx="1.5" fill="#a2c9ff" />
    <rect x="4" y="10" width="56" height="38" rx="6" fill="#315db0" />
    <rect x="4" y="9" width="56" height="38" rx="6" fill={paint('case')} />
    <rect x="7" y="12" width="50" height="30" rx="3.5" fill={paint('screen')} stroke="#3056ab" />
    <path d="M11 12.5h32L15 41.5h-4q-3.5 0-3.5-3.5V16q0-3.5 3.5-3.5Z" fill="#fff" fill-opacity=".13" />
    <path d="M30 44.5h4" stroke="#b7e4ff" stroke-width="1.5" stroke-linecap="round" />
    <path
      d="M23 18h-5v5m23-5h5v5M18 30v5h5m18 0h5v-5"
      stroke="white"
      stroke-width="2.3"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <path
      d="M36 27l15 7-6.5 2.5L42 43Z"
      fill="#fff"
      stroke="#2960c9"
      stroke-width="1.2"
      stroke-linejoin="round"
    />
  {:else if kind === 'camera'}
    <defs>
      {@render finish('metal', '#878e9b', '#4d5462', '#282c36')}
      {@render finish('rim', '#d5dfed', '#6b7484', '#959bab')}
      {@render finish('lens', '#7fb9fc', '#262f5a', '#8672e3')}
    </defs>
    <rect x="10" y="13" width="10" height="6" rx="2" fill="#444958" />
    <rect x="10" y="13" width="10" height="3" rx="1.5" fill="#ff8373" />
    <path
      d="M5 23a6 6 0 0 1 6-6h10c3 0 3-7 7-7h11c4 0 4 7 7 7h7a6 6 0 0 1 6 6v23a7 7 0 0 1-7 7H12a7 7 0 0 1-7-7Z"
      fill={paint('metal')}
    />
    <path d="M5 27h54v19a7 7 0 0 1-7 7H12a7 7 0 0 1-7-7Z" fill="#333744" />
    <rect x="8" y="28" width="8" height="22" rx="3" fill={paint('metal')} opacity=".6" />
    <rect x="28" y="13" width="11" height="4" rx="1.4" fill="#e1e7ed" />
    <circle cx="52" cy="22" r="2" fill="#ffb29a" />
    <circle cx="34" cy="35.5" r="17" fill="#1c202a" />
    <circle cx="34" cy="34" r="16" fill={paint('rim')} />
    <circle cx="34" cy="34" r="14" fill="#222732" />
    <circle cx="34" cy="34" r="11" fill={paint('lens')} />
    <circle cx="34" cy="34" r="7" fill="#121c39" />
    <ellipse cx="30" cy="29" rx="4.2" ry="2.6" transform="rotate(-37 30 29)" fill="#cbf2ff" opacity=".83" />
    <circle cx="39" cy="38" r="1.6" fill="#ac96ff" />
  {:else if kind === 'mic'}
    <defs>
      {@render finish('mount', '#bcabff', '#9174e3', '#654bb3')}
      <linearGradient id={id + 'grille'}>
        <stop stop-color="#ac87e5" />
        <stop offset=".25" stop-color="#e5d9ff" />
        <stop offset=".6" stop-color="#cab0ff" />
        <stop offset="1" stop-color="#9367d8" />
      </linearGradient>
    </defs>
    <rect x="29" y="44" width="6" height="11" rx="1" fill={paint('grille')} />
    <rect x="19" y="52" width="26" height="5.5" rx="2.75" fill={paint('mount')} />
    <path d="M14 24v4a18 18 0 0 0 36 0v-4" stroke={paint('mount')} stroke-width="5" stroke-linecap="round" />
    <rect
      x="18.5"
      y="5"
      width="27"
      height="35"
      rx="13.5"
      fill={paint('grille')}
      stroke="#956fd7"
      stroke-width=".8"
    />
    <path d="M21 16q2-9 12-9" stroke="#fff" stroke-width="1.7" stroke-linecap="round" opacity=".65" />
    <path
      d="M27 14h10m-12 5h14m-14 5h14m-12 5h10"
      stroke="#68459e"
      stroke-width="2.6"
      stroke-linecap="round"
    />
    <circle cx="32" cy="35" r="1.8" fill="#fff" />
    <circle cx="14" cy="25" r="1.4" fill="#e6dcff" />
    <circle cx="50" cy="25" r="1.4" fill="#e6dcff" />
  {:else if kind === 'url'}
    <defs>
      {@render finish('mint', '#7df1d8', '#24c0a7', '#0f9688')}
      {@render finish('teal', '#62dfdd', '#18b6ba', '#087e92')}
      <g id={id + 'link'}>
        <rect x="4" y="21" width="35" height="22" rx="11" stroke="#116e75" stroke-width="8.5" />
        <rect x="4" y="21" width="35" height="22" rx="11" stroke={paint('mint')} stroke-width="7.8" />
        <path
          d="M2 32a13 13 0 0 1 13-13h13q6 0 10 5"
          stroke="#fff"
          stroke-opacity=".52"
          stroke-width="1.5"
          stroke-linecap="round"
        />
      </g>
      <clipPath id={id + 'over'}><rect x="-1" y="32" width="46" height="20" /></clipPath>
    </defs>
    <g transform="rotate(-45 32 32)">
      <use href={'#' + id + 'link'} />
      <rect x="25" y="21" width="35" height="22" rx="11" stroke="#08677d" stroke-width="8.5" />
      <rect x="25" y="21" width="35" height="22" rx="11" stroke={paint('teal')} stroke-width="7.8" />
      <path
        d="M23 32a13 13 0 0 1 13-13h13q6 0 10 5"
        stroke="#fff"
        stroke-opacity=".53"
        stroke-width="1.5"
        stroke-linecap="round"
      />
      <use href={'#' + id + 'link'} clip-path={paint('over')} />
    </g>
  {/if}
</svg>
