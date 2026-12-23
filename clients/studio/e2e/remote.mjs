// Terminal, browser and desktop windows of a device, offline: a scripted gateway answers the page.
import assert from 'node:assert/strict'
import { existsSync, mkdirSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { extname } from 'node:path'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000777'
const me = id(1), lab = id(2), win = id(3), at = '2026-12-22T01:00:00Z', origin = 'https://mantle.invalid', prefix = 'user:' + me + '/domain:'
const device = (key, name, family) => ({ device: { id: key, name, status: 'online', revoked_at: null, shared_by: null, enrolled_at: at, last_seen_at: at, certificate_expires_at: '2027-12-22T01:00:00Z' }, health: 'online', flags: [], links: [], job: null, current_job: null,
  inventory_summary: { family, os: family, gpus: [] } })
const spaces = ['research', 'learning', 'daily'].map((key, n) => ({ id: id(90 + n), key, title: key, icon: key, scope_id: prefix + key, hub_id: prefix + key + '/project:hub', idx: n, hidden: false, version: 1, settings: {}, group_id: null, bot_ids: [], bots: [] }))
const picture = readFileSync(new URL('./fixtures-office/screen.jpg', import.meta.url)).toString('base64')
const TYPE = { '.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'application/javascript' }
const csp = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; media-src 'self' blob: data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true }), shots = process.env.SHOTS
if (shots) mkdirSync(shots, { recursive: true })
try {
  const page = await (await browser.newContext({ serviceWorkers: 'block', viewport: { width: 1360, height: 860 } })).newPage()
  page.setDefaultTimeout(5000)
  const errors = [], started = [], sockets = [], got = []
  let stepped = false, consent = false, refuse = null, dead = false
  page.on('pageerror', e => errors.push(e.message))
  await page.routeWebSocket(/remote-sessions/, ws => {
    if (dead) return ws.close({ code: 4404 })
    sockets.push(ws)
    ws.onMessage(raw => { const m = JSON.parse(raw); got.push(...(m.items || [m])) })
  })
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname, reply = (json, status = 200) => route.fulfill({ json, status })
    if (url.origin !== origin) return route.abort()
    const file = path === '/studio/' ? 'index.html' : path.startsWith('/studio/') ? path.slice(8) : null
    if (file) { const from = new URL('../dist/' + file, import.meta.url); return existsSync(from) ? route.fulfill({ body: readFileSync(from), contentType: TYPE[extname(file)] || 'application/octet-stream', headers: file === 'index.html' ? { 'content-security-policy': csp } : {} }) : route.fulfill({ status: 404 }) }
    if (path === '/v1/auth/session') return reply({ user_id: me, csrf_token: 'x' })
    if (path === '/v1/me') return reply({ user_id: me, username: 'alice' })
    if (path.startsWith('/v1/workspaces')) return reply(spaces)
    if (path === '/v1/scopes' || path === '/v1/notifications') return reply({ items: [], next_cursor: null })
    if (path === '/v1/daily/calendar') return reply({ events: [], marks: [] })
    if (path === '/v1/devices/overview') return reply({ items: [device(lab, '3090 服务器', 'linux'), device(win, '工位', 'windows')] })
    if (path === '/v1/devices/pulse') return reply({ items: [{ id: lab, name: '3090 服务器', family: 'linux', health: 'online', measured: true, load: null, gpu_models: [], job: null }, { id: win, name: '工位', family: 'windows', health: 'online', measured: true, load: null, gpu_models: [], job: null }] })
    if (path === '/v1/auth/step-up') { stepped = true; return route.fulfill({ status: 204, headers: { 'X-CSRF-Token': 'y' } }) }
    if (path.endsWith('/remote/consent')) return reply({ allowed: consent })
    if (path.endsWith('/remote-sessions')) {
      if (!stepped) return reply({ error: { code: 'step_up_required' } }, 401)
      if (refuse) return reply({ error: { code: 'state_conflict', details: { reason: refuse } } }, 409)
      started.push([path.split('/')[3], request.postDataJSON()])
      return reply({ id: id(100 + started.length), expires_at: at, idle_seconds: 900 }, 201)
    }
    return reply([])
  })
  const until = async (found, what) => { for (let i = 0; i < 100; i++) { if (found()) return; await page.waitForTimeout(40) } assert.fail('waited for ' + what) }
  const shot = name => shots && page.screenshot({ path: `${shots}/remote-${name}.png` })
  const tell = (...events) => sockets.at(-1).send(JSON.stringify({ events }))
  await page.goto(origin + '/studio/?settings=account')

  // The card of each device has its own entries; a desktop only where there can be one.
  const card = name => page.locator('#mgmt .dvcard', { hasText: name })
  await card('工位').waitFor()
  assert.deepEqual((await card('3090 服务器').locator('.dvacts button').allInnerTexts()).map(t => t.trim()), ['文件', '终端', '浏览器'])
  assert.deepEqual((await card('工位').locator('.dvacts button').allInnerTexts()).map(t => t.trim()), ['文件', '终端', '浏览器', '桌面'])
  await shot('cards')
  await page.locator('#side .sdl > li').first().waitFor({ state: 'attached' })
  await page.waitForTimeout(300)
  await card('工位').click({ button: 'right', position: { x: 90, y: 60 } })
  assert.match(await page.locator('#sidemenu').innerText(), /打开终端[\s\S]*打开浏览器[\s\S]*打开桌面/)
  await page.keyboard.press('Escape')

  // A session starts only after the password was confirmed again; refusing closes the window.
  await card('3090 服务器').getByRole('button', { name: '终端' }).click()
  await page.locator('#vstep').waitFor()
  await page.locator('#vstep [data-vclose]').first().click()
  await until(() => true); await page.waitForTimeout(100)
  assert.equal(await page.locator('.rmwin').count(), 0)
  await card('3090 服务器').getByRole('button', { name: '终端' }).click()
  await page.locator('#vsu').fill('synthetic')
  await page.locator('#vstep [type=submit]').click()
  const shell = page.locator('.rm-terminal')
  await shell.getByText('已连接').waitFor()
  assert.equal(started[0][0], lab)
  assert.equal(started[0][1].kind, 'terminal')
  assert.ok(started[0][1].cols > 60 && started[0][1].rows > 15)
  tell({ t: 'data', d: Buffer.from('\x1b[32mme@lab\x1b[0m:~$ 中文 ok').toString('base64') })
  await shell.locator('.xterm-rows', { hasText: '中文 ok' }).waitFor()
  await page.keyboard.type('ls -l')
  await page.keyboard.press('Enter')
  await until(() => got.filter(m => m.t === 'data').map(m => m.d).join('') === 'ls -l\r', 'typed keys')
  await shot('terminal')
  const before = got.length
  await shell.getByRole('button', { name: '放大' }).click()
  await until(() => got.slice(before).some(m => m.t === 'size' && m.cols > started[0][1].cols), 'a new size')
  await shell.getByRole('button', { name: '放大' }).click()

  // The page's own connection breaks and comes back to the same session.
  const count = sockets.length
  await sockets.at(-1).close({ code: 1006 > 4999 ? 1000 : 4000 })
  await until(() => sockets.length === count + 1, 'a new connection')
  await shell.getByText('已连接').waitFor()
  assert.equal(started.length, 1)
  sockets.at(-1).send('{"t":"waiting"}')
  await shell.getByText('设备暂时断开').waitFor()
  sockets.at(-1).send('{"t":"end","reason":"idle"}')
  await shell.getByText('15 分钟没有操作').waitFor()
  assert.ok(await shell.locator('.xterm-rows', { hasText: '中文 ok' }).isVisible())
  await shell.getByRole('button', { name: '断开并关闭' }).click()

  // The browser: address, tabs, pointer and keys in the coordinates of the picture.
  await card('工位').getByRole('button', { name: '浏览器' }).click()
  const web = page.locator('.rm-browser')
  await web.getByText('已连接').waitFor()
  tell({ t: 'tabs', active: 'a', tabs: [{ id: 'a', title: 'about:blank', url: 'about:blank' }] })
  await web.locator('[name=url]').fill('localhost:6006')
  await page.keyboard.press('Enter')
  await until(() => got.some(m => m.t === 'go' && m.url === 'localhost:6006'), 'the address')
  tell({ t: 'tabs', active: 'b', tabs: [{ id: 'a', title: '资料', url: 'https://example.com/' }, { id: 'b', title: 'TensorBoard <i>', url: 'http://localhost:6006/' }] }, { t: 'frame', d: picture, w: 800, h: 500 })
  await web.locator('img').waitFor()
  assert.deepEqual((await web.locator('.rmtab').allInnerTexts()).map(t => t.trim()), ['资料', 'TensorBoard <i>'])
  const box = await web.locator('img').boundingBox()
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2)
  await until(() => got.some(m => m.k === 'up' && m.t === 'mouse'), 'a click')
  const down = got.findLast(m => m.t === 'mouse' && m.k === 'down')
  assert.ok(Math.abs(down.x - 400) <= 1 && Math.abs(down.y - 250) <= 1 && down.b === 'left' && down.c === 1)
  await page.keyboard.press('a')
  await page.keyboard.press('Escape')
  await until(() => got.some(m => m.t === 'key' && m.key === 'Escape'), 'Escape')
  assert.deepEqual((({ text, vk, code }) => ({ text, vk, code }))(got.find(m => m.t === 'key' && m.key === 'a' && m.k === 'down')), { text: 'a', vk: 65, code: 'KeyA' })
  assert.ok(await web.isVisible() && await card('工位').isVisible(), 'Escape belongs to the device')
  await shot('browser')
  await web.getByRole('button', { name: '关闭标签页 资料' }).click()
  await until(() => got.some(m => m.t === 'tab_close' && m.id === 'a'), 'closing a tab')
  await web.locator('.rmh').focus()
  const was = await web.boundingBox()
  await page.keyboard.press('ArrowLeft')
  assert.ok((await web.boundingBox()).x < was.x)

  // The desktop has to be allowed on that computer first.
  refuse = 'ask'
  await web.getByRole('button', { name: '断开并关闭' }).click()
  await card('工位').getByRole('button', { name: '桌面' }).click()
  const desk = page.locator('.rm-desktop')
  await desk.getByText('需要先在那台电脑上允许一次').waitFor()
  await shot('ask')
  await desk.getByRole('button', { name: '在那台电脑上询问' }).click()
  await desk.getByText('没有得到允许').waitFor()
  consent = true; refuse = null
  await desk.getByRole('button', { name: '再问一次' }).click()
  await desk.getByText('已连接').waitFor()
  tell({ t: 'screen', locked: true, screens: 2, at: 0 })
  await desk.getByText('已锁屏').waitFor()
  tell({ t: 'screen', locked: false, screens: 2, at: 0 }, { t: 'frame', d: picture, w: 800, h: 500 })
  await desk.locator('img').waitFor()
  await shot('desktop')
  await desk.getByRole('button', { name: '屏幕 2' }).click()
  await until(() => got.some(m => m.t === 'screen' && m.at === 1), 'the second screen')
  dead = true
  await sockets.at(-1).close({ code: 4000 })
  await desk.getByText('连接断开，会话已结束').waitFor()
  await desk.getByRole('button', { name: '断开并关闭' }).click()

  // Each obstacle says what to do.
  for (const [reason, kind, text] of [['old_client', '终端', '0.3.6'], ['off', '终端', 'mantle device remote allow terminal'], ['missing', '浏览器', '安装 Chrome'], ['root', '浏览器', '普通用户']]) {
    refuse = reason
    await card('工位').getByRole('button', { name: kind }).click()
    await page.locator('.rmcard', { hasText: text }).waitFor()
    await page.locator('.rmwin').getByRole('button', { name: '断开并关闭' }).click()
  }

  // Small windows keep everything reachable, and the phone has no entries.
  refuse = null; dead = false
  await page.setViewportSize({ width: 820, height: 560 })
  await card('工位').getByRole('button', { name: '浏览器' }).click()
  await web.getByText('已连接').waitFor()
  const small = await web.boundingBox()
  assert.ok(small.x >= 0 && small.y >= 0 && small.x + small.width <= 820 && small.y + small.height <= 560)
  await shot('small')
  await web.getByRole('button', { name: '断开并关闭' }).click()
  await page.setViewportSize({ width: 390, height: 844 })
  assert.ok(!await page.locator('.rmgo').first().isVisible())
  assert.ok(got.filter(m => m.close).length >= 3)
  assert.deepEqual(errors, [])
  console.log('remote windows ok')
} finally { await browser.close() }
