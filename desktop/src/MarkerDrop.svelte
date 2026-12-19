<script lang="ts">
  let { x, y }: { x: number; y: number } = $props()
</script>

<span class="pin" style:left={x + 'px'} style:top={y + 'px'} aria-hidden="true">
  <svg width="11" height="14" viewBox="0 0 11 14">
    <path
      d="M1 14V1Q3 0 5 1T10 1V7Q8 8 5 7T1 7"
      stroke="currentColor"
      fill="currentColor"
      stroke-width="1.5"
    />
  </svg>
</span>

<style>
  .pin {
    display: none;
  }
  @media (prefers-reduced-motion: no-preference) {
    .pin {
      display: block;
      position: absolute;
      pointer-events: none;
      z-index: 2;
      color: #e35138;
    }
    svg {
      position: absolute;
      bottom: 0;
      left: -1px;
      transform-origin: bottom left;
      animation: land 430ms both;
    }
    .pin::after {
      content: '';
      position: absolute;
      left: -3px;
      top: -3px;
      width: 6px;
      height: 6px;
      border: 1px solid;
      border-radius: 50%;
      animation: ring 240ms 190ms ease-out both;
    }
    @keyframes land {
      from {
        opacity: 0;
        transform: translateY(-15px);
        animation-timing-function: ease-in;
      }
      45% {
        opacity: 1;
        transform: translateY(0) scaleY(0.84);
      }
      64% {
        transform: translateY(-3px);
      }
      80% {
        transform: none;
        opacity: 1;
      }
      to {
        opacity: 0;
      }
    }
    @keyframes ring {
      from {
        opacity: 0.95;
        transform: scale(0.5);
      }
      to {
        opacity: 0;
        transform: scale(3.6);
      }
    }
  }
</style>
