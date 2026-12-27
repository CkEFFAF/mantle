// What refreshes by itself never moves the reader: nothing new draws nothing, and when something did
// change, every panel, the lists inside it and the full screen stay where they were. Real shell, offline.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => '12345678-0000-4000-8000-' + String(n).padStart(12, '0')
const me = id(1), root = 'user:' + me, parent = root + '/domain:research', hub = parent + '/project:hub', origin = 'https://mantle.invalid', dist = new URL('../dist/', import.meta.url)
const spaces = ['research', 'daily', 'learning'].map(key => ({ key, title: key, scope_id: root + '/domain:' + key, hub_id: root + '/domain:' + key + '/project:hub', group_id: null, bot_ids: [], created: [] }))
const metrics = Object.fromEntries(Array.from({ length: 60 }, (_, i) => ['val/指标' + i, 40 + i / 10]))
const baselines = Array.from({ length: 12 }, (_, i) => ({ id: id(30 + i), scope_id: hub, source: 'reported', method: '方法 ' + i, run_id: null, checkpoint_rule: 'final', code: 'B-' + i, citation: 'Table 2', step: null, split: '', eval_set: 'val', metrics, version: 1 }))
const types = { js: 'application/javascript', css: 'text/css', html: 'text/html; charset=utf-8' }
const lay = { root: { t: 'split', id: 's', dir: 'row', r: .5, a: { t: 'grp', id: 'a', tabs: ['todo'], act: 'todo' }, b: { t: 'grp', id: 'b', tabs: ['base'], act: 'base' } }, name: 'x' }
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  const context = await browser.newContext({ serviceWorkers: 'block', viewport: { width: 1400, height: 520 } })
  const page = await context.newPage(), errors = []
  page.setDefaultTimeout(6000)
  page.on('pageerror', e => errors.push(e.message))
  let round = 0, reads = 0
  await page.addInitScript(lay => { localStorage.setItem('mwb.lay13.research', JSON.stringify(lay)); localStorage.setItem('mwb.asst', 'false') }, lay)
  await page.route('**/*', async route => {
    const u = new URL(route.request().url()), p = u.pathname, name = p === '/' ? 'index.html' : p.replace('/studio/', '')
    if (u.origin !== origin) return route.abort()
    const asset = fulfillLearningAsset(route)
    if (asset) return asset
    if (/\.(js|css|html)$/.test(name) && existsSync(new URL(name, dist))) return route.fulfill({ body: readFileSync(new URL(name, dist)), contentType: types[name.split('.').at(-1)] })
    const reply = json => route.fulfill({ json })
    if (p === '/v1/daily/checkins') reads++
    if (p === '/v1/daily/todos') return reply(Array.from({ length: 60 }, (_, i) => ({ id: id(500 + i), title: `待办 ${i} 第 ${round} 版`, state: 'open', priority: 1, version: 1, due_at: new Date().toISOString(), due_kind: 'date' })))
    return reply({ '/v1/auth/session': { user_id: me, csrf_token: 'fixture' }, '/v1/me': { username: 'fixture' }, '/v1/workspaces/bootstrap': spaces, '/v1/notifications': { items: [] },
      '/v1/daily/calendar': { events: [], marks: [], todos: [] }, '/v1/duties': {}, '/v1/research/baselines': baselines,
      '/v1/scopes': { items: [{ id: hub, kind: 'project', parent_id: parent, owner_kind: 'user', owner_id: me, status: 'active', title: '项目' }], next_cursor: null } }[p] ?? [])
  })
  await page.clock.install()
  await page.goto(origin + '/')
  const main = page.locator('#main'), todo = main.locator('.grp[data-g=a] > .gbody'), base = main.locator('.grp[data-g=b] > .gbody'), full = main.locator('.fsov > .gbody')
  const top = el => el.evaluate(e => Math.round(e.scrollTop)), put = (el, y) => el.evaluate((e, y) => { e.scrollTop = y }, y)
  // One turn of the timer that reads everything again, to its end.
  const turn = async () => { const was = reads; await page.clock.runFor(61000); for (let i = 0; i < 50 && reads === was; i++) await page.waitForTimeout(50); assert.ok(reads > was, 'the timer read again'); await page.waitForTimeout(200) }
  const mark = () => main.evaluate(m => { m.firstElementChild.marked = true }), marked = () => main.evaluate(m => !!m.firstElementChild.marked)
  await todo.getByText('待办 3 第 0 版').waitFor()
  await base.locator('.bkeys').first().waitFor({ state: 'attached' })
  await page.clock.runFor(3000); await page.waitForTimeout(300)
  await main.evaluate(m => m.querySelectorAll('details').forEach(d => { d.open = true }))
  const inner = base.locator('.bkeys').first()

  // Nothing new: the panels are the very same elements.
  await turn(); await mark()
  await put(todo, 400); await put(base, 300); await put(inner, 90)
  assert.deepEqual([await top(todo), await top(base), await top(inner)], [400, 300, 90])
  await turn()
  assert.equal(await marked(), true, 'an unchanged refresh redraws nothing')
  assert.deepEqual([await top(todo), await top(base), await top(inner)], [400, 300, 90])

  // Something new: drawn again, in place.
  round = 1; await turn()
  await todo.getByText('待办 3 第 1 版').waitFor({ state: 'attached' })
  assert.equal(await marked(), false)
  assert.deepEqual([await top(todo), await top(base), await top(inner)], [400, 300, 90], 'panels and the list inside one')

  // The same on the full screen, and back from it.
  await main.locator('.grp[data-g=a] [data-act=fsOn]').click()
  assert.equal(await top(full), 400, 'the full screen opens where the panel was')
  await put(full, 700); round = 2; await turn()
  await full.getByText('待办 3 第 2 版').waitFor({ state: 'attached' })
  assert.equal(await top(full), 700, 'full screen')
  await page.keyboard.press('Escape')
  assert.equal(await top(todo), 700)

  assert.deepEqual(errors, [])
  console.log('keep-place ok')
} finally { await browser.close() }
