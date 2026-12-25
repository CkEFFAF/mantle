// What one can do with a book on the shelf: rename it, put it away, bring it back, delete it for good.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`, SPACE = id(1), shots = process.env.SHOTS
let shelf = [['MySQL 面试 <img src=x onerror=alert(1)>', 'done'], ['Kafka 入门', 'generating']].map(([title, status], i) => ({ id: id(10 + i), space_id: SPACE, title, status, goal: 'interview', depth: 'system', desc: '从磁盘页讲起。', version: 1, created_at: '2026-12-24T08:00:00Z' }))
const writes = [], errors = [], dist = new URL('../dist/', import.meta.url)
const data = {
  '/v1/auth/session': { user_id: 'owner', csrf_token: 'fixture' }, '/v1/me': { username: 'fixture' }, '/v1/daily/calendar': { events: [], marks: [] },
  '/v1/bots': [{ id: 'codex', name: 'Codex', status: 'active', runtime: { kind: 'native' }, model_profiles: { chat: [{ model: 'local' }] } }],
  '/v1/workspaces/bootstrap': ['research', 'daily', 'learning'].map(key => ({ key, bot_ids: key === 'learning' ? ['codex'] : [], scope_id: key, hub_id: key })),
  '/v1/duties': {}, '/v1/learning/spaces': [{ id: SPACE, title: 'MySQL', kind: 'interview', version: 1 }],
  '/v1/learning/graph': { nodes: [], memberships: [], links: [], suggestions: [] },
}
let conflict = false
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  const page = await (await browser.newContext({ offline: true, serviceWorkers: 'block', viewport: { width: 1440, height: 900 } })).newPage()
  page.setDefaultTimeout(8000)
  page.on('pageerror', e => { errors.push(e.message); console.error(e.stack) })
  await page.route('**/*', route => {
    const req = route.request(), { origin, pathname: path } = new URL(req.url()), verb = req.method()
    if (origin !== 'https://mantle.invalid') return route.abort()
    const asset = fulfillLearningAsset(route); if (asset) return asset
    if (path === '/studio/boot.js') return route.fulfill({ body: '', contentType: 'application/javascript' })
    const file = path === '/' ? 'index.html' : path.startsWith('/studio/') ? path.slice(8) : ''
    if (file && existsSync(new URL(file, dist))) return route.fulfill({ body: readFileSync(new URL(file, dist)), contentType: file.endsWith('html') ? 'text/html; charset=utf-8' : file.endsWith('css') ? 'text/css' : 'application/javascript' })
    if (path === '/v1/learning/shelf') return route.fulfill({ json: shelf })
    const sp = path.startsWith('/v1/learning/spaces/') && data['/v1/learning/spaces'][0]
    if (sp && verb === 'PATCH') { const body = req.postDataJSON(); assert.equal(body.version, sp.version); sp.version++; sp.title = body.title; return route.fulfill({ json: sp }) }
    if (sp && verb === 'DELETE') { assert.equal(path.split('/')[4], SPACE); data['/v1/learning/spaces'] = []; return route.fulfill({ status: 204 }) }
    const b = path.startsWith('/v1/learning/books/') && shelf.find(x => x.id === path.split('/')[4])
    if (b && verb !== 'GET') {
      const body = req.postDataJSON(); writes.push([verb, b.id, body])
      if (conflict) { conflict = false; b.version++; return route.fulfill({ status: 409, json: {} }) }
      if (verb === 'DELETE') { shelf = shelf.filter(x => x !== b); return route.fulfill({ status: 204 }) }
      assert.equal(body.version, b.version); b.version++
      if (body.title) b.title = body.title
      if ('archived' in body) b.status = body.archived ? 'archived' : 'done'
      return route.fulfill({ json: b })
    }
    return route.fulfill({ json: data[path] ?? [] })
  })
  await page.goto('https://mantle.invalid/#learning/shelf')
  const row = text => page.locator('.shelf .tli', { hasText: text }), tab = page.getByRole('button', { name: /^已删除 \d/ })
  await row('Kafka').waitFor()
  assert.equal(await tab.count(), 0)
  assert.equal(await page.locator('.shelf img').count(), 0)
  await row('Kafka').getByRole('button', { name: /更多操作/ }).click()
  await page.getByRole('menuitem', { name: '改名' }).waitFor()
  assert.deepEqual((await page.getByRole('menuitem').allInnerTexts()).map(x => x.trim()), ['去读', '生成工坊', '改名', '删除'])
  await page.waitForFunction(() => getComputedStyle(document.getElementById('sidemenu')).position === 'fixed'); await page.waitForTimeout(100)
  const [dots, menu] = await Promise.all([row('Kafka').getByRole('button', { name: /更多操作/ }), page.getByRole('menu')].map(x => x.boundingBox()))
  assert.ok(Math.abs(menu.y - dots.y) < 60 && Math.abs(menu.x + menu.width / 2 - dots.x) < 220, 'the menu opens at its button')
  if (shots) await page.screenshot({ path: shots + '/shelf-menu.png' })
  await page.getByRole('menuitem', { name: '改名' }).click()
  await page.getByLabel('名称').fill('Kafka 从零到懂')
  await page.getByRole('button', { name: '保存' }).click()
  await row('Kafka 从零到懂').waitFor()
  assert.deepEqual(writes.at(-1), ['PATCH', id(11), { version: 1, title: 'Kafka 从零到懂' }])
  // A right click offers the same. A book that changed meanwhile is read again, and the next try works.
  await row('Kafka').click({ button: 'right' })
  await page.getByRole('menuitem', { name: '删除' }).click()
  const ask = page.locator('#shelf-away')
  assert.match(await ask.innerText(), /可以恢复[\s\S]*写作会停下[\s\S]*公开页会下线/)
  conflict = true
  await ask.getByRole('button', { name: '删除', exact: true }).click()
  await ask.getByText('它刚刚有变化，请再试一次').waitFor()
  await ask.getByRole('button', { name: '删除', exact: true }).click()
  await ask.waitFor({ state: 'detached' })
  await tab.waitFor()
  assert.equal(await row('Kafka').count(), 0)
  assert.equal(await page.locator('.navbooks .nb').count(), 1)
  await tab.click()
  assert.equal(await row('MySQL').count(), 0)
  if (shots) await page.screenshot({ path: shots + '/shelf-gone.png' })
  await row('Kafka').getByRole('button', { name: '恢复' }).click()
  await page.getByText('这里是空的').waitFor()
  await page.locator('.shelf').getByRole('button', { name: '全部', exact: true }).click()
  await row('Kafka').waitFor()
  // For good: asked again, and what stays is named.
  await row('MySQL').getByRole('button', { name: /更多操作/ }).click()
  await page.getByRole('menuitem', { name: '删除' }).click()
  await ask.getByRole('button', { name: '删除', exact: true }).click()
  await tab.click()
  await row('MySQL').getByRole('button', { name: '彻底删除' }).click()
  const last = page.locator('#shelf-erase')
  assert.match(await last.innerText(), /不能恢复[\s\S]*会保留/)
  await last.getByRole('button', { name: '彻底删除' }).click()
  await page.getByText('这里是空的').waitFor()
  assert.deepEqual(writes.at(-1).slice(0, 2), ['DELETE', id(10)])
  // A learning space is renamed and deleted from its own menu, but not while a book is in it.
  const more = page.locator('.km2h').getByRole('button', { name: /更多操作/ }), erase = page.locator('#space-erase')
  await page.goto('about:blank'); await page.goto('https://mantle.invalid/#learning/kmap')
  await more.click()
  await page.getByRole('menuitem', { name: '删除学习空间' }).click()
  assert.match(await erase.innerText(), /还有 1 本书：《Kafka 从零到懂》/)
  await erase.getByRole('button', { name: '取消' }).click()
  shelf.forEach(b => { b.status = 'archived' })
  await page.goto('about:blank'); await page.goto('https://mantle.invalid/#learning/kmap')
  await more.click()
  await page.getByRole('menuitem', { name: '改名' }).click()
  await page.locator('#space-rename').getByLabel('名称').fill('数据库 <b>')
  await page.locator('#space-rename').getByRole('button', { name: '保存' }).click()
  await page.locator('.km2t', { hasText: '数据库' }).waitFor()
  await page.locator('.km2t').click({ button: 'right' })
  await page.getByRole('menuitem', { name: '删除学习空间' }).click()
  assert.match(await erase.innerText(), /「已删除」里的 1 本书[\s\S]*不能恢复[\s\S]*会保留/)
  if (shots) await page.screenshot({ path: shots + '/space-erase.png' })
  await erase.getByRole('button', { name: '删除', exact: true }).click()
  await erase.waitFor({ state: 'detached' })
  assert.equal(data['/v1/learning/spaces'].length, 0)
  assert.equal(await more.count(), 0)
  await page.setViewportSize({ width: 390, height: 844 })
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  assert.deepEqual(errors, [])
  console.log('learning shelf ok')
} finally { await browser.close() }
