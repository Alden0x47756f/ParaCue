import { sineInOut } from 'svelte/easing'
import type { TransitionConfig } from 'svelte/transition'

// Keep the native dialog in the top layer until the outro finishes.
export function dialogMotion(_node: HTMLDialogElement): TransitionConfig {
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return { duration: 0 }
  return {
    duration: 170,
    easing: sineInOut,
    css: (t, u) => `opacity: ${t}; transform: translateY(${7 * u}px) scale(${1 - 0.018 * u})`,
  }
}
