// The phone screen (760px and narrower): five tabs for chatting, reviewing, watching, learning and the rest.
// Every page is reached by tapping, stays inside the screen and is never covered by the tab bar.
import assert from 'node:assert/strict'
import { existsSync, mkdirSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { extname } from 'node:path'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => '10000000-0000-4000-8000-' + String(n).padStart(12, '0')
const me = id(1), prefix = 'user:' + me + '/domain:'
const bots = [['研究伙伴', 'research-partner'], ['论文解析员', 'paper-reader']].map(([name, slug], i) => ({ id: id(10 + i), name, slug, status: 'active', role: 'research.partner', instructions: '职责', projects: [], runtime: { kind: 'native' }, model_profiles: {}, allowed_devices: [], home_device: null }))
const spaces = [['research', '科研', bots], ['learning', '学习', []], ['daily', '个人日常', []]].map(([key, title, list], idx) => ({ id: id(20 + idx), key, title, icon: key, idx, hidden: false, version: 1, settings: {}, scope_id: prefix + key, hub_id: prefix + key + '/project:hub',
  group_id: list.length ? id(30 + idx) : null, bot_ids: list.map(b => b.id), bots: list.map((b, n) => ({ bot_id: b.id, idx: n, primary: true, pending: 0, running: 0, automations: 0 })) }))
const chat = { scope_id: prefix + 'research/project:hub', archived_at: null, last_message_at: null, version: 1, shared: false, people: 1 }
const chats = [{ ...chat, id: id(30), kind: 'project', title: '科研群聊', bot_ids: bots.map(b => b.id), latest: '第 34 轮评测完成' }, { ...chat, id: id(31), kind: 'direct', title: '', bot_ids: [bots[1].id], latest: '早先的话' }]
const fixtures = { '/v1/auth/session': { user_id: me, csrf_token: 'fixture' }, '/v1/me': { username: 'alice' }, '/v1/bots': bots, '/v1/workspaces': spaces, '/v1/workspaces/bootstrap': spaces, '/v1/conversations': chats, '/v1/notifications': { items: [] }, '/v1/usage/cards': [], '/v1/usage': { items: [] },
  '/v1/scopes': { items: [], next_cursor: null }, '/v1/daily/calendar': { events: [], todos: [], marks: [] }, '/v1/duties': {}, '/v1/devices': { items: [] }, '/v1/devices/pulse': { items: [{ id: id(72), name: '3090 服务器', health: 'online', measured: false, load: null, load_error: 'no_folder', gpu_models: ['NVIDIA GeForce RTX 3090'], job: null }] } }
const dist = new URL('../dist/', import.meta.url), origin = 'https://mantle.invalid', shots = process.env.SHOTS
const TYPE = { '.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'application/javascript', '.mjs': 'application/javascript' }
if (shots) mkdirSync(shots, { recursive: true })

const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  const context = await browser.newContext({ serviceWorkers: 'block', viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true, deviceScaleFactor: 1, colorScheme: process.env.DARK ? 'dark' : 'light' })
  const page = await context.newPage(), errors = []
  let down = true, todos = []
  page.setDefaultTimeout(6000)
  page.on('pageerror', error => errors.push(error.message))
  await page.route('**/*', route => {
    const url = new URL(route.request().url()), path = url.pathname
    if (url.origin !== origin) return route.abort()
    const file = path === '/studio/' ? 'index.html' : path.startsWith('/studio/') ? path.slice(8) : null
    if (file) return existsSync(new URL(file, dist)) ? route.fulfill({ body: readFileSync(new URL(file, dist)), contentType: TYPE[extname(file)] || 'application/octet-stream' }) : route.fulfill({ status: 404 })
    if (path === '/v1/daily/todos') return down ? route.fulfill({ status: 503, json: { error: { code: 'unavailable' } } }) : route.fulfill({ json: todos })
    if (path.endsWith('/messages')) return route.fulfill({ json: [{ id: id(900), author_kind: 'bot', author_id: bots[0].id, status: 'complete', created_at: new Date().toISOString(), content: [{ type: 'text', text: '早先的话' }] }] })
    return route.fulfill({ json: fixtures[path] ?? [] })
  })
  const tab = key => page.locator(`#phnav [data-ph-tab="${key}"]`)
  const fits = async (name, nav = true) => {
    await page.waitForTimeout(250)
    if (shots) await page.screenshot({ path: `${shots}/${name}.png` })
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390, name + ' scrolls sideways')
    assert.equal(await tab('chat').isVisible(), nav, name + ': tab bar')
    if (nav) assert.deepEqual(await page.evaluate(() => {
      const top = document.querySelector('#phnav').getBoundingClientRect().top
      return ['#side', '#main', '#asst', '#phpage'].filter(s => { const e = document.querySelector(s), r = e?.getBoundingClientRect(); return e?.checkVisibility() && r.height && r.bottom - parseFloat(getComputedStyle(e).paddingBottom) > top + 1 })
    }), [], name + ' runs under the tab bar')
  }
  await page.goto(origin + '/studio/')
  await tab('chat').waitFor()
  assert.equal(await page.locator('#phnav [data-ph-tab]').count(), 5)
  await page.locator('#side [data-act=conv]').first().waitFor()
  await fits('chats')

  // A conversation takes the screen, can be written in, and goes back to the list.
  await page.locator('#side [data-act=conv]').first().click()
  await page.locator('#ask').waitFor()
  await fits('chat', await tab('chat').isVisible())
  const box = await page.locator('#ask').boundingBox()
  assert.ok(box.x >= 0 && box.x + box.width <= 390 && box.y + box.height <= 844, 'the message box is on screen')
  await page.locator('.asst-head [data-act=asst]').click()
  await page.locator('#side [data-act=conv]').first().waitFor()

  for (const key of ['review', 'watch', 'learn', 'more', 'chat']) {
    await tab(key).click()
    assert.equal(await page.locator('#phnav [aria-current]').getAttribute('data-ph-tab'), key)
    await fits(key)
  }
  await tab('watch').click()
  await page.locator('#phpage').getByText('3090 服务器').first().waitFor()

  // Panels open from "watch" and "more" and lead back to the page they came from.
  for (const [from, target] of [['watch', 'research:exp'], ['watch', 'research:gpu'], ['more', 'daily:cal'], ['more', 'daily:todo']]) {
    await tab(from).click()
    await page.locator(`[data-ph-open="${target}"]`).first().click()
    await fits(target.replace(':', '-'))
    await page.locator('[data-ph-back]').click()
    await page.locator(`[data-ph-open="${target}"]`).first().waitFor()
  }

  // Samples never pass for the person's own list: a failed read says so, an empty account is marked.
  await tab('more').click()
  await page.locator('[data-ph-open="daily:todo"]').click()
  await page.getByText('个人日常没有读取成功').waitFor()
  assert.equal(await page.getByText('交本周台账').count(), 0)
  down = false
  await page.locator('[data-daily-retry]').click()
  await page.locator('#top [data-sample]').waitFor()
  todos = [{ id: id(300), title: '自己的待办', state: 'open', priority: 1, version: 1, due_kind: 'none', due_at: null, due_date: null, source: null, goal_id: null }]
  await page.reload()
  await tab('more').click()
  await page.locator('[data-ph-open="daily:goals"]').click()
  await page.getByText('还没有目标').waitFor()
  assert.equal(await page.locator('#top [data-sample]').count(), 0)
  await fits('daily-goals')

  // Turning the phone or widening the window gives the desktop back, and narrowing returns the tabs.
  await page.setViewportSize({ width: 1200, height: 800 })
  await page.locator('#phnav').waitFor({ state: 'hidden' })
  assert.ok(await page.locator('#main').isVisible())
  await page.setViewportSize({ width: 390, height: 844 })
  await tab('chat').waitFor()
  assert.deepEqual(errors, [])
  console.log('PASS phone: five tabs, chat, panels and back, nothing sideways or under the tab bar')
} finally { await browser.close() }
