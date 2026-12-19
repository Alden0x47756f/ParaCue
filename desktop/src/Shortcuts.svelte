<script lang="ts">
  import { studio as s } from './studio.svelte'
  import { host, rpc, zh, type Settings } from './api'
  let { close }: { close: () => void } = $props()
  let keys = $state({ ...s.settings?.shortcuts })
  let failed = $state([...s.failedKeys])
  let unavailable = $derived(Object.values(keys).filter((key) => key && failed.includes(key.trim())))
  let saving = $state(false)
  const local = [
    ['Ctrl + O', '导入文件'],
    ['空格', '播放或暂停'],
    ['←  /  →', '逐帧查看'],
    ['Shift + ←  /  →', '前后移动 5 秒'],
    ['鼠标滚轮', '以指针位置缩放时间轴'],
    ['A  /  D', '左右平移可见范围的 10%'],
    ['左键拖动', '在时间轴选择时段'],
    ['右键', '在进度条或时间轴当前位置添加标记'],
    ['M', '添加带备注的标记'],
    ['Esc', '关闭弹窗或取消选区'],
  ]

  function record(e: KeyboardEvent, name: string) {
    if (e.isComposing || e.key === 'Tab' || e.key === 'Escape') return
    if (e.ctrlKey && !e.altKey && !e.shiftKey && ['KeyA', 'KeyC', 'KeyV', 'KeyX', 'KeyZ'].includes(e.code))
      return
    if (e.key === 'Backspace' || e.key === 'Delete') {
      e.preventDefault()
      keys[name] = ''
      return
    }
    if (!/^(Key[A-Z]|Digit[0-9]|F\d{1,2}|Space|Arrow(Left|Right|Up|Down))$/.test(e.code)) return
    if (!(e.altKey || e.ctrlKey || e.metaKey || /^F\d/.test(e.code))) return
    e.preventDefault()
    keys[name] = [
      e.ctrlKey && 'Ctrl',
      e.altKey && 'Alt',
      e.shiftKey && 'Shift',
      e.metaKey && 'Super',
      e.code.replace(/^(Key|Digit)/, ''),
    ]
      .filter(Boolean)
      .join('+')
  }
  async function save() {
    if (!s.settings || saving) return
    saving = true
    const previous = s.settings.shortcuts
    const shortcuts = Object.fromEntries(Object.entries(keys).map(([id, key]) => [id, key.trim()]))
    const values = Object.values(shortcuts)
      .filter(Boolean)
      .map((k) => k.toLowerCase())
    s.error = null
    if (new Set(values).size !== values.length) {
      s.fail(new Error('两个操作用了同一组按键，请更换其中一个。'))
      saving = false
      return
    }
    try {
      failed = await host<string[]>('shortcuts', { keys: shortcuts })
      if (
        Object.keys(shortcuts).some((id) => previous[id] !== shortcuts[id] && failed.includes(shortcuts[id]))
      ) {
        s.failedKeys = await host<string[]>('shortcuts', { keys: previous })
        return
      }
      s.settings = await rpc<Settings>('configure', { changes: { shortcuts } })
      s.failedKeys = [...failed]
      close()
    } catch (e) {
      s.failedKeys = await host<string[]>('shortcuts', { keys: previous }).catch(() => s.failedKeys)
      s.fail(e)
    } finally {
      saving = false
    }
  }
</script>

<form
  onsubmit={(e) => {
    e.preventDefault()
    void save()
  }}
>
  <h3>全局快捷键</h3>
  {#each Object.keys(keys) as name}
    <label class="pair"
      >{zh(name)}
      <input
        type="text"
        bind:value={keys[name]}
        aria-invalid={unavailable.includes(keys[name])}
        aria-describedby={unavailable.includes(keys[name]) ? 'key-error' : undefined}
        oninput={() => (s.error = null)}
        placeholder="未设置"
        disabled={saving}
        onfocus={(e) => e.currentTarget.select()}
        onkeydown={(e) => record(e, name)}
      />
    </label>
  {/each}
  {#if unavailable.length && !s.error}<p id="key-error">标出的按键不可用，请更换或清空。</p>{/if}
  <details>
    <summary>工作台操作</summary>
    {#each local as [key, name]}
      <div class="row">{name}<span class="spacer"></span><kbd>{key}</kbd></div>
    {/each}
  </details>
  <footer>
    <button type="button" class="secondary" onclick={close}>取消</button>
    <button class="primary" disabled={saving || !s.settings}>保存</button>
  </footer>
</form>

<style>
  h3 {
    font-size: 14px;
  }
  label,
  .row {
    margin-top: 10px;
  }
  input[aria-invalid='true'] {
    border-color: #d09270;
    background: #fff9f5;
  }
  p {
    color: #974528;
    font-size: 12px;
    margin-top: 10px;
  }
  details {
    border-top: 1px solid var(--line);
    margin-top: 20px;
    padding-top: 16px;
    font-size: 14px;
  }
  kbd {
    font:
      12px Consolas,
      monospace;
    background: var(--surface);
    padding: 4px 8px;
    border-radius: 7px;
    color: var(--slate);
  }
</style>
