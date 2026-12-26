// "@" in a group with many bots: the devices are in sight as well (0015 §5.2), offline.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fulfillLearningAsset } from './learning-asset.mjs'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000123'
const owner = id(1), prefix = 'user:' + owner + '/domain:'
const names = ['研究伙伴', '实验员', '代码助手', '论文解析员', 'Codex', 'Claude']
const bots = names.map((name, i) => ({ name, slug: 'bot-' + i, id: id(i + 2), status: 'active', projects: [prefix + 'research/project:hub'], runtime: { kind: 'native' }, allowed_devices: [] }))
const space = (key, num, ids) => ({ id: id(num), key, title: key, icon: key, scope_id: prefix + key, hub_id: prefix + key + '/project:hub', idx: num, hidden: false, version: 1, settings: {}, group_id: ids.length ? id(num + 20) : null, bot_ids: ids,
  bots: ids.map((bot_id, i) => ({ bot_id, primary: true, idx: i, pending: 0, running: 0, automations: 0 })) })
const spaces = [space('research', 10, bots.map(b => b.id)), space('learning', 11, []), space('daily', 12, [])]
const devices = ['SSG3090 GPU', '3090GPU服务器2', 'VPS服务器', 'EFFAF Windows Laptop', '云服务器', '工位', 'Mantle Windows Laptop']
  .map((name, i) => ({ id: id(60 + i), name, status: i === 6 ? 'offline' : 'online', shared_by: null, revoked_at: null }))
const fixtures = { '/v1/auth/session': { user_id: owner, csrf_token: 'fixture' }, '/v1/me': { username: 'fixture' }, '/v1/bots': bots, '/v1/devices': { items: devices, next_cursor: null },
  '/v1/notifications': { items: [] }, '/v1/daily/calendar': { events: [], marks: [] }, '/v1/duties': {}, '/v1/scopes': { items: [], next_cursor: null }, '/v1/workspaces': spaces, '/v1/workspaces/bootstrap': spaces }
const origin = 'https://mantle.invalid', shots = process.env.SHOTS
const files = new Map([['/', 'index.html'], ...['boot.js', 'app.js', 'app.css', 'chat-activity.js', 'desk-windows.js', 'chat-asks.js', 'group-chat.js', 'group-chat.css'].map(f => ['/studio/' + f, f])])
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  for (const [width, height] of [[1500, 920], [390, 780]]) {
    const context = await browser.newContext({ offline: true, serviceWorkers: 'block', viewport: { width: 1500, height: 920 } }), page = await context.newPage(), errors = []
    page.setDefaultTimeout(6000)
    page.on('pageerror', e => errors.push(e.message))
    await page.addInitScript(() => { window.WebSocket = class { send() {} close() {} } })
    await page.route('**/*', async route => {
      const url = new URL(route.request().url()), path = url.pathname
      if (url.origin !== origin) return route.abort()
      const asset = fulfillLearningAsset(route)
      if (asset) return asset
      if (files.has(path)) return route.fulfill({ body: readFileSync(new URL('../dist/' + files.get(path), import.meta.url)), contentType: path === '/' ? 'text/html; charset=utf-8' : path.endsWith('.css') ? 'text/css' : 'application/javascript' })
      return route.fulfill({ json: fixtures[path] ?? [] })
    })
    await page.goto(origin + '/', { waitUntil: 'networkidle' })
    const ask = page.locator('#ask'), list = page.locator('#askAt'), option = list.locator('[role=option]')
    await ask.click(); await page.setViewportSize({ width, height }); await ask.focus(); await ask.pressSequentially('@')
    await list.getByText('SSG3090 GPU').waitFor({ state: 'attached' })
    if (shots) await page.screenshot({ path: `${shots}/at-${width}.png` })
    // Every device is listed, and seen without scrolling, below six bots and 所有人.
    assert.equal(await option.count(), 14)
    const seen = await list.evaluate(box => [...box.querySelectorAll('[role=option]')].filter(o => { const r = o.getBoundingClientRect(), hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2); return o.contains(hit) }).map(o => o.querySelector('b').textContent))
    assert.deepEqual(devices.map(d => d.name).filter(n => !seen.includes(n)), [], 'devices out of sight; seen: ' + seen)
    // The keyboard keeps its choice in sight.
    await ask.press('ArrowUp')
    assert.equal(await list.locator('[aria-selected=true] b').innerText(), 'Mantle Windows Laptop')
    for (let i = 0; i < 6; i++) await ask.press('ArrowDown')
    const chosen = list.locator('[aria-selected=true]')
    assert.equal(await chosen.evaluate(o => { const r = o.getBoundingClientRect(); return o.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)) }), true)
    // Typing finds a device by part of its name.
    await ask.pressSequentially('3090')
    assert.deepEqual(await option.locator('b').allInnerTexts(), ['SSG3090 GPU', '3090GPU服务器2'])
    assert.deepEqual(errors, [])
    await context.close()
  }
  console.log('devices behind @ ok')
} finally { await browser.close() }
