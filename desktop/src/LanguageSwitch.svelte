<script lang="ts">
  import { locale, setLanguage, tr } from './i18n.svelte'
  import { host } from './api'

  const english = $derived(locale.language === 'en')
  $effect(() => {
    void host('tray_language', { english }).catch(() => {})
  })
</script>

<button
  class:english
  role="switch"
  aria-checked={english}
  aria-label={tr('语言')}
  onclick={() => setLanguage(english ? 'zh-CN' : 'en')}
>
  <span>CN</span><span>EN</span>
</button>

<style>
  button {
    position: relative;
    display: grid;
    grid-template-columns: 1fr 1fr;
    flex: none;
    width: 68px;
    height: 28px;
    padding: 3px;
    margin-right: 4px;
    border-radius: 20px;
    background: var(--soft);
    color: var(--steel);
    font-size: 11px;
    font-weight: 650;
    font-variant: normal;
  }
  button::before {
    content: '';
    position: absolute;
    inset: 3px 50% 3px 3px;
    border-radius: inherit;
    background: white;
    box-shadow: 0 1px 4px #10233f26, 0 0 0 1px #10233f05;
    transition: transform 240ms cubic-bezier(.25, .9, .3, 1.1);
  }
  button.english::before {
    transform: translateX(100%);
  }
  span {
    position: relative;
    align-self: center;
    text-align: center;
    transition: color 160ms ease;
  }
  button:not(.english) span:first-child,
  button.english span:last-child {
    color: var(--ink);
  }
  @media (prefers-reduced-motion: reduce) {
    button::before, span { transition: none; }
  }
</style>
