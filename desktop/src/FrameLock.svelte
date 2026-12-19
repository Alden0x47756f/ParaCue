<script lang="ts">
  let { rect }: { rect: number[] } = $props()
</script>

<div
  class="trace"
  aria-hidden="true"
  style:left={rect[0] * 100 + '%'}
  style:top={rect[1] * 100 + '%'}
  style:width={rect[2] * 100 + '%'}
  style:height={rect[3] * 100 + '%'}
>
  <svg width="100%" height="100%"><rect x="0" y="0" width="100%" height="100%" rx="3" pathLength="1" /></svg>
  <i></i><i></i><i></i><i></i>
</div>

<style>
  .trace {
    display: none;
  }
  @media (prefers-reduced-motion: no-preference) {
    .trace {
      display: block;
      position: absolute;
      pointer-events: none;
      color: #70fbda;
      animation: fade 610ms both;
    }
    svg {
      overflow: visible;
      display: block;
    }
    rect {
      stroke: currentColor;
      fill: none;
      stroke-width: 2;
      stroke-dasharray: 1;
      animation: draw 460ms ease-out both;
    }
    i {
      position: absolute;
      width: min(24px, 28%);
      height: min(24px, 28%);
      border: solid currentColor;
      border-width: 3px 0 0 3px;
      border-top-left-radius: 5px;
      animation: lock 460ms both;
    }
    i:nth-of-type(1) {
      top: 0;
      left: 0;
    }
    i:nth-of-type(2) {
      top: 0;
      right: 0;
      scale: -1 1;
    }
    i:nth-of-type(3) {
      bottom: 0;
      right: 0;
      rotate: 180deg;
    }
    i:nth-of-type(4) {
      bottom: 0;
      left: 0;
      scale: 1 -1;
    }
    @keyframes draw {
      from {
        stroke-dashoffset: 1;
      }
      to {
        stroke-dashoffset: 0;
      }
    }
    @keyframes lock {
      from {
        transform: translate(-14px, -14px);
      }
      60% {
        transform: translate(2px, 2px);
      }
      to {
        transform: none;
      }
    }
    @keyframes fade {
      0%,
      100% {
        opacity: 0;
      }
      12%,
      75% {
        opacity: 1;
      }
    }
  }
</style>
