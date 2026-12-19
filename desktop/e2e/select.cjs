// Exercise the actual top-layer WebView2 picker in each theme, without saving changes.
const { openApp } = require('./window.cjs')
const assert = require('node:assert/strict')

async function test() {
  const { page, errors, shot, quit } = await openApp()
  const btn = (name) => page.getByRole('button', { name, exact: true })
  const dialog = page.getByRole('dialog', { name: '设置' })
  try {
    for (const theme of ['studio', 'coral', 'pine']) {
      await btn('设置').click()
      await btn('外观').click()
      // A scrollbar gutter change used to restart the height animation indefinitely.
      const geometry = await dialog.locator('.themes').evaluate(async (grid) => {
        const widths = new Set()
        const settled = new Set()
        const start = performance.now()
        do {
          await new Promise(requestAnimationFrame)
          widths.add(grid.offsetWidth)
          if (performance.now() - start > 500) {
            const card = grid.lastElementChild.getBoundingClientRect()
            settled.add([card.left, card.top, card.width, card.height].join(','))
          }
        } while (performance.now() - start < 900)
        return [widths.size, settled.size]
      })
      assert.deepEqual(geometry, [1, 1], 'Appearance cards must stay in place once the tab opens')
      await dialog.locator('.theme[data-skin="' + theme + '"]').click()
      await btn('分析').click()
      const select = dialog.getByLabel('视觉模型')
      const initial = await select.inputValue()
      const option = select.locator('option[value="hybrid"]')
      await select.click()
      await option.waitFor()
      await option.hover()
      assert(
        await select.evaluate((el) => {
          const menu = getComputedStyle(el, '::picker(select)')
          return el.matches(':open') && parseFloat(menu.borderRadius) > 0 && menu.boxShadow !== 'none'
        }),
      )
      await shot('select-' + theme)
      await page.keyboard.press('Escape')
      await option.waitFor({ state: 'hidden' })
      assert(await dialog.isVisible())
      assert.equal(await select.inputValue(), initial)
      await select.focus()
      await page.keyboard.press('Space')
      await option.waitFor()
      await page.keyboard.press('Home')
      await page.keyboard.press('ArrowDown')
      await page.keyboard.press('Enter')
      assert.equal(await select.inputValue(), 'hybrid')
      await select.click()
      await select.locator('option[value="pyfeat"]').click()
      assert.equal(await select.inputValue(), 'pyfeat')
      await btn('取消').click()
      await dialog.waitFor({ state: 'detached' })
    }
    assert.deepEqual(errors, [])
    console.log('Three themed dropdowns, mouse, keyboard, Escape and dialog focus PASS')
  } catch (e) {
    await shot('select-error').catch(() => {})
    throw e
  } finally {
    await quit()
  }
}
test().catch((error) => {
  console.error(error)
  process.exitCode = 1
})
