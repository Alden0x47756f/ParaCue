<span class="finish-wave" aria-hidden="true">
  {#each [7, 13, 8, 18, 14, 23, 12, 20, 24, 10, 21, 14, 18, 8, 13, 7] as h, i}
    <i style:height={h + 'px'} style:animation-delay={Math.round(270 - Math.abs(i - 7.5) * 32) + 'ms'}></i>
  {/each}
</span>

<style>
  .finish-wave {
    display: none;
  }
  @media (prefers-reduced-motion: no-preference) {
    .finish-wave {
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 2px;
      position: absolute;
      pointer-events: none;
      z-index: 4;
      top: 14px;
      left: 14px;
      height: 32px;
      padding: 0 11px;
      border-radius: 16px;
      color: #8ef4dc;
      background: #111c;
      animation: fade 780ms both;
    }
    i {
      width: 3px;
      border-radius: 3px;
      background: currentColor;
      animation: close 420ms ease-in-out both;
    }
    @keyframes close {
      from {
        transform: scaleY(0.75);
      }
      28% {
        transform: scaleY(1);
      }
      to {
        height: 2px;
        transform: scaleX(1.75);
      }
    }
    @keyframes fade {
      0%,
      100% {
        opacity: 0;
      }
      12%,
      84% {
        opacity: 1;
      }
    }
  }
</style>
