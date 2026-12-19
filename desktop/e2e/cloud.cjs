// Use only the dedicated development sandbox and a disposable loopback service.
const { openApp, scratch } = require('./window.cjs')
const assert = require('node:assert/strict')
const path = require('node:path')
const http = require('node:http')

async function test() {
  assert.equal(process.env.EMOTIONSCOPE_QA_EXE, path.join(scratch, 'work-qa016', 'EmotionScope.exe'))
  const { page, rpc, shot, importFile, quit, errors } = await openApp()
  const button = (name) => page.getByRole('button', { name, exact: true })
  const field = (name) => page.getByLabel(name, { exact: true })
  const calls = []
  const server = http.createServer(async (req, res) => {
    let raw = ''
    for await (const chunk of req.setEncoding('utf8')) raw += chunk
    const body = JSON.parse(raw)
    const text = body.input ?? body.messages.at(-1).content
    const points = text === 'Reply OK.' ? null : JSON.parse(text)
    calls.push({ path: req.url, points })
    const message = !points
      ? 'OK'
      : JSON.stringify({
          summary: '本机模拟服务已收到选区内的分析数据。',
          moments: [{ id: points[0].id, observation: '点击此处查看片段。' }],
        })
    const result = req.url.endsWith('/messages')
      ? { content: [{ type: 'text', text: message }] }
      : req.url.endsWith('/responses')
        ? { output: [{ type: 'message', content: [{ type: 'output_text', text: message }] }] }
        : { choices: [{ message: { content: message } }] }
    res.writeHead(200, { 'content-type': 'application/json' })
    res.end(JSON.stringify(result))
  })
  let cleanup = false
  try {
    const before = await rpc('cloud', { action: 'profiles' })
    assert.deepEqual(before.profiles, {})
    cleanup = true
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    const address = 'http://127.0.0.1:' + server.address().port + '/v1'
    const configure = async (protocol) => {
      await page.getByLabel('接口协议').selectOption(protocol)
      await field('接口地址').fill(address)
      await field('模型名称').fill('loopback-demo')
      await field('API 密钥').fill('demo-key-' + protocol)
      await button('测试连接').click()
      await page.getByText('连接正常', { exact: true }).waitFor()
    }
    await button('设置').click()
    await button('大模型').click()
    await configure('openai')
    await shot('cloud-settings')
    await button('保存设置').click()
    await page.getByRole('dialog').waitFor({ state: 'detached' })
    await importFile(process.env.EMOTIONSCOPE_DISCUSSION || '.dev/llm-eval015/discussion.mkv')
    await button('更多选项').click()
    await field('结束时间').fill('00:10.000')
    await button('开始分析').click()
    await page.getByText('已完成', { exact: true }).first().waitFor({ timeout: 90000 })
    for (const [protocol, endpoint] of [
      ['openai', 'chat/completions'],
      ['responses', 'responses'],
      ['anthropic', 'messages'],
    ]) {
      await button('分析工具').click()
      await button('大模型情绪分析').click()
      if (protocol !== 'openai') {
        await button('更换范围').click()
        await page.locator('.service').click()
        await configure(protocol)
        await button('保存配置').click()
      }
      await field('分析起点').fill('00:00.700')
      assert.equal(calls.at(-1).points, null)
      if (protocol === 'openai') await shot('cloud-range')
      await button('发送并分析').click()
      await page.locator('.moment').first().waitFor()
      const call = calls.at(-1)
      assert.equal(call.path, '/v1/' + endpoint)
      assert.equal(call.points[0].from_ms, 700)
      assert(call.points[0].faces)
      assert(!/[-.]mp4|speaker_name|mesh|demo-key/.test(JSON.stringify(call.points)))
      await page.locator('.moment').first().click()
      await page.waitForFunction(() => Math.abs(document.querySelector('video').currentTime - 0.7) < 0.1)
      await page.getByRole('dialog').waitFor({ state: 'detached' })
    }
    assert.equal(calls.length, 6)
    const profiles = await rpc('cloud', { action: 'profiles' })
    assert.equal(profiles.active, 'anthropic')
    assert(!JSON.stringify(profiles).includes('demo-key'))
    assert.deepEqual(errors, [])
    console.log('Cloud UI, saved profiles, 3 loopback protocols, range and playback jump PASS')
  } catch (error) {
    await shot('cloud-error').catch(() => {})
    throw error
  } finally {
    if (cleanup) await rpc('cloud', { action: 'reset' }).catch(() => {})
    server.close()
    await quit()
  }
}
test().catch((error) => {
  console.error(error)
  process.exitCode = 1
})
