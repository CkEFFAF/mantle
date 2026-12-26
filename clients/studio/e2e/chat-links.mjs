// Links to every message of mine in a long chat: what is asked for, where a click lands, and what it costs. Offline (0021 §8).
import assert from 'node:assert/strict'
import { mkdirSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fulfillLearningAsset } from './learning-asset.mjs'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000321'
const me = id(1), prefix = 'user:' + me + '/domain:', group = id(120), COUNT = 1200
const bots = [{ name: '研究伙伴', id: id(10), slug: 'research-partner', status: 'active', projects: [], runtime: { kind: 'native' }, allowed_devices: [] }]
const spaces = [['research', '科研', 20], ['learning', '学习', 21], ['daily', '个人日常', 22]].map(([key, title, n]) => ({ id: id(n), key, title, icon: key, scope_id: prefix + key, hub_id: prefix + key + '/project:hub',
  idx: n, hidden: false, version: 1, settings: {}, group_id: n === 20 ? group : null, bot_ids: n === 20 ? [id(10)] : [], bots: n === 20 ? [{ bot_id: id(10), idx: 0, primary: true, pending: 0, running: 0, automations: 0 }] : [] }))
const at = n => new Date(Date.UTC(2026, 11, 20, 0, n)).toISOString()
// Every fourth is mine; the bot's answers are as long and as marked up as real ones.
const say = n => ({ id: id(1000 + n), conversation_id: group, author_kind: n % 4 ? 'bot' : 'user', author_id: n % 4 ? id(10) : me, role: 'user', status: 'complete', reply_to: null, task_id: null, created_at: at(n), edited_at: null, provenance: {},
  content: [{ type: 'text', text: n % 4 ? `## 第 ${n} 步\n\n结论：**有效**，见 \`run_${n}\`。\n\n- 第一点说明\n- 第二点说明\n\n| 指标 | 值 |\n|---|---|\n| mAP | 0.${n} |` : `问题 ${n}：<b>这一步</b>为什么这样做` }] })
const all = Array.from({ length: COUNT }, (_, n) => say(n)), page_ = (rows, url, max) => {
  const before = url.searchParams.get('before'), found = before ? rows.filter(m => m.id < before) : rows
  return found.slice(-Math.min(max, +url.searchParams.get('limit')))
}
const origin = 'https://mantle.invalid', asked = [], errors = []
const fixtures = { '/v1/auth/session': { user_id: me, csrf_token: 'fixture' }, '/v1/me': { username: 'alice' }, '/v1/bots': bots, '/v1/notifications': { items: [] }, '/v1/daily/calendar': { events: [], marks: [] }, '/v1/duties': {},
  '/v1/scopes': { items: [], next_cursor: null }, '/v1/workspaces': spaces, '/v1/workspaces/bootstrap': spaces, '/v1/devices': { items: [] },
  '/v1/conversations': [{ id: group, kind: 'project', scope_id: spaces[0].hub_id, title: '科研群聊', bot_ids: [id(10)], archived_at: null, last_message_at: at(COUNT), version: 1, shared: false, people: 1 }] }
const names = new Set(['boot.js', 'app.js', 'app.css', 'library-view.js', 'library-view.css', 'chat-activity.js', 'marks.js', 'notices.js', 'papers.js', 'papers.css'])
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true }), shots = process.env.SHOTS
if (shots) mkdirSync(shots, { recursive: true })
try {
  const page = await (await browser.newContext({ serviceWorkers: 'block', viewport: { width: 1500, height: 900 } })).newPage()
  page.setDefaultTimeout(8000)
  await page.addInitScript(() => { window.sockets = []; window.WebSocket = class { constructor() { this.readyState = 0; sockets.push(this); setTimeout(() => { this.readyState = 1; this.onopen?.() }) } send() {} close() {} } })
  page.on('pageerror', e => errors.push(e.stack))
  let broken = false
  await page.route('**/*', route => {
    const url = new URL(route.request().url()), path = url.pathname
    if (url.origin !== origin) return route.abort()
    const asset = fulfillLearningAsset(route); if (asset) return asset
    const file = path === '/' ? 'index.html' : path.slice(8)
    if (path === '/' || names.has(file)) return route.fulfill({ body: readFileSync(new URL('../dist/' + file, import.meta.url)), contentType: path === '/' ? 'text/html; charset=utf-8' : file.endsWith('.css') ? 'text/css' : 'application/javascript' })
    if (route.request().method() === 'DELETE') return route.fulfill({ status: 204 })
    if (path.endsWith('/messages') || path.endsWith('/sent')) asked.push(path.split('/').pop() + url.search)
    if (path.endsWith('/messages')) return route.fulfill({ json: page_(all, url, 200) })
    if (path.endsWith('/sent')) return broken ? route.fulfill({ status: 503 }) : route.fulfill({ json: page_(all.filter(m => m.author_kind === 'user'), url, 200).map(m => ({ id: m.id, text: m.content[0].text, created_at: m.created_at })) })
    return route.fulfill({ json: fixtures[path] ?? [] })
  })
  await page.goto(origin + '/')
  const rail = page.locator('#askRail'), list = page.locator('#askRailList'), marks = rail.locator('.rlt i')
  await marks.nth(9).waitFor()
  assert.equal(await marks.count(), 10)              // the forty loaded messages have ten of mine
  assert.equal(await rail.locator('.rlt i.on').getAttribute('data-to'), id(1000 + 1196))
  assert.equal(asked.filter(a => a.startsWith('sent')).length, 0, 'the list is not asked for before it is looked at')

  assert.equal(await page.locator('#asst .ctx').count(), 0)   // the sample line from before signing in is gone
  // Looking at the links brings the earlier ones: one light request, asked again once it failed.
  broken = true
  await marks.first().hover()
  await list.getByText('更早的没有读到').click()
  broken = false
  await list.getByText('更早的没有读到').click()
  await page.waitForFunction(() => document.querySelectorAll('#askRailList [data-to]').length === 210)
  assert.ok(await list.locator('[aria-current]').isVisible())
  assert.equal(await list.locator('b').count(), 0)
  assert.equal(await marks.count(), 24)
  if (shots) await page.screenshot({ path: shots + '/links.png' })

  // A near one needs nothing more. The chat moves there and the link is marked.
  const lands = async n => {
    await page.waitForFunction(m => { const e = document.querySelector(`#abody [data-m="${m}"]`), b = document.getElementById('abody'); return e && Math.abs(e.getBoundingClientRect().top - b.getBoundingClientRect().top) < 12 }, id(1000 + n))
    await page.waitForFunction(m => document.querySelector('.rlt i.on')?.dataset.to === m, id(1000 + n))
  }
  const before = asked.length
  await list.locator(`[data-to="${id(1000 + 1168)}"]`).click()
  await lands(1168)
  assert.equal(await list.isVisible(), false)
  assert.equal(asked.length, before)

  // A far one loads the part of the chat up to it in large pages, then lands on it.
  await page.mouse.move(700, 500)
  await marks.first().hover()
  const far = list.locator(`[data-to="${id(1000 + 400)}"]`)
  await far.scrollIntoViewIfNeeded()
  const from = Date.now()
  await far.click()
  await lands(400)
  const took = Date.now() - from, loads = asked.filter(a => /^messages.*before/.test(a))
  assert.equal(loads.length, 4)
  // A message that arrives meanwhile neither moves the reader nor leaves a hole in the chat.
  const top = await page.evaluate(() => document.getElementById('abody').scrollTop)
  all.push(say(COUNT), say(COUNT + 1))
  await page.evaluate(ch => sockets.at(-1).onmessage({ data: JSON.stringify({ ch, type: 'message.created' }) }), 'conversation:' + group)
  await page.locator(`#abody [data-m="${id(1000 + COUNT)}"]`).waitFor({ state: 'attached' })
  const shown = await page.evaluate(() => [...document.querySelectorAll('#abody [data-m]')].map(e => parseInt(e.dataset.m, 16) - 1000))
  assert.deepEqual(shown, Array.from({ length: shown.length }, (_, i) => shown[0] + i))
  assert.ok(Math.abs(await page.evaluate(() => document.getElementById('abody').scrollTop) - top) < 4)
  await lands(400)

  // What it costs with a thousand messages in the chat: following the scroll, and drawing the chat again.
  const cost = await page.evaluate(async ch => {
    const box = document.getElementById('abody'), long = []
    new PerformanceObserver(l => long.push(...l.getEntries().map(e => e.duration))).observe({ type: 'longtask' })
    for (let i = 0; i < 60; i++) { box.scrollTop += 300; await new Promise(requestAnimationFrame) }
    await new Promise(done => setTimeout(done, 100))
    const scroll = long.splice(0)
    return { scroll, rows: document.querySelectorAll('#abody [data-m]').length }
  }, group)
  const draw = await page.evaluate(async () => { const from = performance.now(); document.querySelector('[data-act=atab][data-t=chat]').click(); document.body.offsetHeight; return Math.round(performance.now() - from) })
  console.log(`far jump ${took} ms, ${cost.rows} messages; drawing ${draw} ms; long tasks while scrolling: ${cost.scroll.map(Math.round).join(', ') || 'none'}`)
  assert.ok(cost.scroll.every(ms => ms < 200))

  // Keyboard: the marks open the list, arrows move in it, Escape goes back.
  await page.mouse.move(700, 500)
  await rail.locator('.rlt').focus()
  await page.keyboard.press('Enter')
  await page.waitForFunction(() => document.activeElement.dataset.to)
  const start = await page.evaluate(() => document.activeElement.dataset.to)
  await page.keyboard.press('ArrowUp')
  assert.ok(await page.evaluate(() => document.activeElement.dataset.to) < start)
  await page.keyboard.press('Escape')
  assert.equal(await list.isVisible(), false)
  assert.ok(await rail.locator('.rlt').evaluate(e => e === document.activeElement))
  // Withdrawing one from the older part shows at once, and earlier messages come in above without moving the reader.
  page.on('dialog', d => d.accept())
  await page.locator(`#abody [data-m="${id(1000 + 400)}"]`).hover()
  await page.locator(`#abody [data-m="${id(1000 + 400)}"] [data-chat=redact]`).click()
  await page.locator('#abody .cvgone').waitFor()
  await page.evaluate(() => { document.getElementById('abody').scrollTop = 0 })
  const count = () => page.locator('#abody [data-m]').count(), had = await count(), topOf = () => page.evaluate(m => document.querySelector(`#abody [data-m="${m}"]`).getBoundingClientRect().top, id(1000 + 360))
  const place = await topOf()
  await page.locator('[data-chat=older]').click()
  await page.waitForFunction(n => document.querySelectorAll('#abody [data-m]').length === n, had + 40)
  await page.waitForTimeout(100)
  assert.ok(Math.abs(await topOf() - place) < 4, 'the reader stays')
  assert.deepEqual(errors, [])
  console.log('Chat links browser checks passed')
} catch (e) {
  console.log(errors.slice(0, 2), asked.slice(-6)); throw e
} finally { await browser.close() }
