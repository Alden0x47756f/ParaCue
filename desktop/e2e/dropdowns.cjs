// Real workbench controls and a short, isolated fixture. Do not change saved preferences.
const { openApp } = require('./window.cjs')
const assert = require('node:assert/strict')

async function test() {
  const { page, importFile, shot, quit, errors } = await openApp()
  const btn = (name) => page.getByRole('button', { name, exact: true })
  const field = (name) => page.getByLabel(name, { exact: true })
  const key = (name) => page.keyboard.press(name)
  const assertMenu = async (control) => {
    await control.locator('option:checked').waitFor()
    assert(
      await control.evaluate((el) => {
        const picker = getComputedStyle(el, '::picker(select)')
        const option = el.selectedOptions[0].getBoundingClientRect()
        return (
          el.matches(':open') &&
          picker.appearance === 'base-select' &&
          parseFloat(picker.borderRadius) > 0 &&
          picker.boxShadow !== 'none' &&
          option.top >= 0 &&
          option.bottom <= innerHeight &&
          option.left >= 0 &&
          option.right <= innerWidth
        )
      }),
    )
  }
  try {
    await importFile('.dev/samples/中文 访谈样片.mp4')
    await btn('更多选项').click()
    await page.getByLabel('视觉模型').selectOption('pyfeat')
    await btn('开始分析').click()
    await page.getByText('已完成', { exact: true }).first().waitFor({ timeout: 90000 })
    const au = field('动作单元曲线')
    const video = page.locator('video').first()
    await page.waitForFunction(() => document.querySelector('video')?.readyState >= 2)
    const time = await video.evaluate((v) => v.currentTime)
    const initial = await au.inputValue()
    const zoom = await page.locator('.timeline .ratio').innerText()
    assert(await au.evaluate((el) => el.clientHeight <= el.parentElement.clientHeight + 1))
    await au.click()
    await assertMenu(au)
    assert(
      await au.evaluate((el) => {
        const menuHeight = parseFloat(getComputedStyle(el, '::picker(select)').height)
        return menuHeight <= 248 && menuHeight < el.options.length * el.options[0].offsetHeight
      }),
    )
    await au.locator('option:checked').hover()
    await page.locator('.unit-tip:popover-open').waitFor()
    await shot('workbench-au')
    await key('End')
    await key('Escape')
    assert.equal(await au.inputValue(), initial)
    await page.locator('.unit-tip').waitFor({state:'hidden'})
    await au.press('Space')
    await assertMenu(au)
    await key('Home')
    await key('ArrowDown')
    await key('Enter')
    assert.equal(await au.inputValue(), 'AU02')
    await au.click()
    await au.locator('option[value="AU43"]').click()
    assert.equal(await au.inputValue(), 'AU43')
    await au.click()
    await assertMenu(au)
    await key('Escape')
    assert.equal(await btn('详细曲线').getAttribute('aria-pressed'), 'true')
    for (const name of ['表情曲线', '声音曲线', '播放速度']) {
      const control = field(name)
      await control.click()
      await assertMenu(control)
      await key('Escape')
    }
    const sound = field('声音曲线')
    await sound.click()
    await sound.locator('option[value="pitch"]').click()
    assert.equal(await sound.inputValue(), 'pitch')
    assert.equal(await page.locator('.timeline .ratio').innerText(), zoom)
    assert.equal(await video.evaluate((v) => v.currentTime), time)
    assert(await video.evaluate((v) => v.paused))
    assert.deepEqual(errors, [])
    console.log('Workbench AU picker, scrolling, keyboard, voice metric and speed PASS')
  } catch (error) {
    await shot('dropdowns-error').catch(() => {})
    throw error
  } finally {
    await quit()
  }
}
test().catch((error) => {
  console.error(error)
  process.exitCode = 1
})
