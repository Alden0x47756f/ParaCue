<script lang="ts">
  const frames = [
    ['#91c9c1', '#ffead3', '#f6b879', '#69ac98', '#437d68', '#163c36'],
    ['#f7a986', '#fce2ad', '#fff0bc', '#d17850', '#a44942', '#572f3a'],
    ['#a193c9', '#ebc5b6', '#fff4cb', '#8477aa', '#514675', '#222849'],
    ['#223652', '#567c8a', '#ecf6c8', '#385669', '#273c4b', '#102432'],
  ]
</script>

<svg aria-hidden="true" viewBox="0 0 240 544" class="film">
  <defs>
    <pattern id="perforation" width="12" height="17" patternUnits="userSpaceOnUse">
      <rect x="2" y="3" width="8" height="10" rx="2" fill="#185649" />
    </pattern>
    <clipPath id="cell"><rect width="198" height="122" rx="4" /></clipPath>
  </defs>
  <rect width="240" height="544" fill="#092321" />
  {#each [4, 224] as x}<rect {x} width="12" height="544" fill="url(#perforation)" />{/each}
  {#each frames as colors, i}
    <g transform={'translate(21,' + (7 + i * 136) + ')'} clip-path="url(#cell)">
      <linearGradient id={'dusk' + i} x2="0" y2="1">
        <stop stop-color={colors[0]} /><stop offset="1" stop-color={colors[1]} />
      </linearGradient>
      <rect width="198" height="122" fill={'url(#dusk' + i + ')'} />
      <circle cx={62 + i * 31} cy={i === 3 ? 28 : 22 + i * 17} r={i === 3 ? 9 : 20} fill={colors[2]} />
      <path d="M-1 50L22 56 38 54 68 65 85 63 123 75 165 55 200 53V123H-1Z" fill={colors[3]} />
      <path d="M0 82L35 77 63 81 109 72 175 47 200 44V123H0Z" fill={colors[4]} />
      <path d="M0 62Q33 64 80 91T210 98V125H0Z" fill={colors[5]} />
      {#if i < 3}
        <path
          d="M37 35q4 0 5 3q2-4 6-4m12 7q3 0 4 2q1-3 4-3"
          stroke={colors[5]}
          fill="none"
          stroke-width="1.25"
          stroke-linecap="round"
          transform={'translate(' + i * 20 + ' ' + (5 - i * 9) + ')'}
        />
      {/if}
      <path d="M100 100L123 100 140 97 177 97 162 99 146 100 136 105Z" fill={colors[1]} opacity=".6" />
    </g>
  {/each}
</svg>

<style>
  .film {
    position: absolute;
    z-index: -1;
    top: 50%;
    right: 9%;
    width: 31%;
    transform: translateY(-50%) rotate(13deg);
    filter: drop-shadow(0 10px 13px #001c193d);
  }
  @media (max-width: 1000px) {
    .film {
      right: 6%;
      width: 32%;
    }
  }
</style>
