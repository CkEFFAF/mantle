// The experiment board: templates with a live picture, settings, saving, card menus and undo, in the packaged shell.
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
const origin = 'https://mantle.invalid', dist = new URL('../dist/', import.meta.url), shots = process.env.SHOTS
const type = { html: 'text/html; charset=utf-8', css: 'text/css', js: 'application/javascript' }
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000000', now = '2026-12-22T08:00:00Z'
const user = id(1), parent = 'user:' + user + '/domain:research', hub = parent + '/project:sgg', bare = parent + '/project:bare', me = { kind: 'user', id: user }
const project = (scope, title) => ({ id: scope, parent_id: parent, owner_id: user, owner_kind: 'user', kind: 'project', status: 'active', title, settings: {}, created_at: now, updated_at: now })
const names = ['baseline', 'edge-pool', 'edge-pool-v2', 'wide-context', 'no-gating']
const variant = (n, slug) => ({ id: id(10 + n), slug, title: slug, idea_id: id(2), parent_id: n ? id(10) : null, status: 'queued', change_summary: '', result_summary: '', config: {}, key_metric: null, code_refs: [], created_by: me, version: 1, created_at: now })
const idea = { id: id(2), scope_id: hub, slug: 'pooling', title: '边特征池化', origin: '', tags: [], created_by: me, created_at: now, updated_at: now, version: 1, status: 'active', conclusion: '', variants: names.map((s, n) => variant(n, s)) }
const keys = ['val/mR@50', 'val/R@50', 'val/loss', 'train/loss', 'val/latency_ms', 'val/mR@100']
const run = n => ({ experiment_id: id(20 + n), variant_id: id(10 + n), queue_item_id: null, launched_by: me, snapshot: {}, end_reason: 'finished', end_note: '', outcome: null, outcome_note: '', stop_rule_id: null, updated_at: now })
const value = (n, k) => k.endsWith('loss') ? .9 - n * .07 : k.includes('latency') ? 21 + n * 3.3 : k.includes('mR') ? 24.1 + [0, 1.6, 3.2, 2.1, -.8][n] : 55 + n * .9
const curve = (n, k) => Array.from({ length: 40 }, (_, i) => [i, k.endsWith('loss') ? value(n, k) + 2.2 * Math.exp(-i / (7 + n)) + Math.sin(i * 1.7 + n) * .05 : value(n, k) * (1 - Math.exp(-i / (6 + n)))])
let boards = [], calls = [], conflict = false, broken = false
const compute = q => {
  const refs = q.select.rows?.map(r => names.indexOf(r.variant?.split('/')[1])) || names.map((_, n) => n), row = n => 'pooling/' + names[n]
  if (q.point?.mode === 'series') return { kind: 'series', axis: q.point.axis, encode: q.encode || {}, view: q.view, series: refs.flatMap(n => q.metrics.map(metric => ({ label: row(n), run_id: id(20 + n), metric, points: curve(n, metric) }))) }
  if (q.result) return { kind: 'results', view: q.view, items: [{ label: row(2), at: { step: 39 }, kind: 'array', payload: { axes: [{ labels: ['人', '车', '树'] }, { labels: ['人', '车', '树'] }], values: [[.8, .1, .1], [.2, .7, .1], [.05, .15, .8]] }, top: [{ labels: ['人', '人'], value: .8 }] }] }
  let rows = refs.map(n => ({ label: row(n), run_id: id(20 + n), variant_id: id(10 + n), runs: 1, at: { step: 39 }, values: Object.fromEntries(q.metrics.map(k => [k, value(n, k)])), grades: {} }))
  for (const t of q.transforms || []) {
    if (t.op === 'delta') rows.slice(1).forEach(r => q.metrics.forEach(k => { const d = r.values[k] - rows[0].values[k], good = d * (t.goals?.[k] === 'min' ? -1 : 1); r.values[k + ':delta'] = d; r.grades[k] = { code: good > 0 ? 'up1' : 'down1', label: good > 0 ? '更优' : '更差' } }))
    if (t.op === 'sort') rows.sort((a, b) => (a.values[t.by] - b.values[t.by]) * (t.desc === false ? 1 : -1))
    if (t.op === 'top') rows = rows.slice(0, t.n)
  }
  return { kind: 'frame', view: q.view, title: q.title, encode: q.encode || {}, columns: q.metrics, rows }
}
const reply = (method, path, body, url) => {
  const scope = url.searchParams.get('scope')
  if (path === '/v1/scopes' && url.searchParams.get('parent') === parent) return { items: [project(hub, '3DSSG 场景图'), project(bare, '空课题')], next_cursor: null }
  if (path === '/v1/research/ideas') return scope === hub ? [idea] : []
  if (path === '/v1/research/runs') return names.map((_, n) => run(n)).filter(r => url.searchParams.getAll('variant_id').includes(r.variant_id))
  if (path === '/v1/research/queue') return { scope_id: scope, revision: 1, backfill: false, allowed_devices: [], recent: [], running: [], queued: [] }
  if (path === '/v1/research/baselines') return scope === hub ? [{ id: id(40), scope_id: hub, method: 'SGFN', version: 1, code: 'B-01', source: 'reported', eval_set: 'val', checkpoint_rule: 'final', step: 9, metrics: { 'val/mR@50': 25 }, split: 'official', citation: 'paper' }] : []
  if (path === '/v1/research/board-catalog') return scope === hub ? { metrics: keys.map(key => ({ key, runs: 5 })), axes: ['step', 'epoch'], results: [{ key: 'confusion', kind: 'array', axes: [{ size: 3 }, { size: 3 }] }] } : { metrics: [], axes: ['step'], results: [] }
  if (path === '/v1/research/board-query') { calls.push(body); assert.equal(body.scope, hub); return compute(body.query) }
  if (path === '/v1/research/boards' && method === 'GET') return boards.filter(b => b.scope_id === scope)
  if (path === '/v1/research/boards') { const b = { id: id(60 + calls.push('create')), scope_id: body.scope, name: body.name, definition: body.definition, baseline_id: body.baseline_id, designed_by: me, revision: 1, version: 1, updated_at: now }; boards = [b, ...boards]; return b }
  const board = boards.find(b => path.startsWith('/v1/research/boards/' + b.id))
  if (board && path.endsWith('/refresh')) return { revision: board.revision, widgets: board.definition.widgets.map(compute) }
  if (board && method === 'PUT') { if (conflict || body.version !== board.version) return 409; Object.assign(board, { name: body.name, definition: body.definition, version: board.version + 1, revision: board.revision + 1 }); return board }
  if (board && method === 'DELETE') { assert.equal(url.searchParams.get('version'), String(board.version)); boards = boards.filter(b => b !== board); return null }
  return path === '/v1/auth/session' ? { user_id: user, csrf_token: 'fixture' } : path === '/v1/me' ? { username: 'fixture' } :
    path === '/v1/workspaces/bootstrap' ? ['research', 'daily', 'learning'].map(key => ({ key, title: key, scope_id: 'user:' + user + '/domain:' + key, hub_id: 'user:' + user + '/domain:' + key + '/project:hub', bot_ids: [], group_id: null, created: [] })) :
    path === '/v1/daily/calendar' ? { events: [], marks: [] } : path === '/v1/scopes' ? { items: [], next_cursor: null } : path === '/v1/duties' ? {} : path === '/v1/notifications' ? { items: [] } : []
}
try {
  const page = await browser.newPage({ offline: true, serviceWorkers: 'block', viewport: { width: 1500, height: 940 } })
  page.setDefaultTimeout(6000)
  const errors = [], shot = name => shots && page.screenshot({ path: `${shots}/${name}.png` })
  page.on('pageerror', e => { errors.push(e.message); console.error(e.stack) })
  await page.addInitScript(() => { localStorage.setItem('mantle.board.page', 'board'); window.copied = []; Object.defineProperty(navigator, 'clipboard', { value: { writeText: async t => window.copied.push(t) } }) })
  await page.route('**/*', async route => {
    const url = new URL(route.request().url()), path = url.pathname
    if (url.origin !== origin) return route.abort()
    if (path.startsWith('/studio/')) {
      const at = new URL(path.slice(8) || 'index.html', dist)
      if (broken && path.endsWith('board-view.js')) return route.fulfill({ status: 503, body: '' })
      return existsSync(at) ? route.fulfill({ body: readFileSync(at), contentType: type[at.pathname.split('.').pop()] }) : route.fulfill({ status: 404, body: '' })
    }
    const json = reply(route.request().method(), path, route.request().postDataJSON(), url)
    return json === null ? route.fulfill({ status: 204, body: '' }) : json === 409 ? route.fulfill({ status: 409, json: { error: { code: 'version_conflict' } } }) : route.fulfill({ json })
  })
  await page.goto(origin + '/studio/')
  const scopes = page.locator('#top select[data-research-project]'), panel = page.locator('[data-live-board]'), win = page.locator('.bdwin'), item = name => page.getByRole('menuitem', { name })
  await scopes.selectOption(hub)
  await page.locator('[data-act=actTab][data-pid=exp]').click()

  assert.ok(await panel.locator('[data-hand="board:new"]').waitFor().then(() => true))
  // An empty project leads to the window, with a name ready and pictures to choose from.
  await panel.getByRole('button', { name: '新建看板' }).click()
  await win.waitFor()
  assert.equal(await win.locator('[data-bname]').inputValue(), '3DSSG 场景图 看板')
  await win.getByText('想看什么？').waitFor()
  assert.equal(await win.locator('[data-btpl]').count(), 7)
  await shot('board-new')
  const before = await win.boundingBox(), grip = [before.x + before.width / 2 + 60, before.y + 24]
  await page.mouse.move(...grip); await page.mouse.down(); await page.mouse.move(grip[0] + 60, grip[1] + 40, { steps: 4 }); await page.mouse.up()
  const after = await win.boundingBox()
  assert.ok(Math.abs(after.x - before.x - 60) < 2 && Math.abs(after.y - before.y - 40) < 2)

  // Choosing one draws it at once with the project's own runs.
  await win.getByRole('button', { name: '变体对比表' }).click()
  await win.locator('.bdmain tbody tr').nth(4).waitFor()
  assert.equal(await win.locator('.bdmain thead th').count(), 6)
  assert.deepEqual(calls.at(-1).query.transforms, [{ op: 'delta', ref: 'parent', goals: { 'val/loss': 'min', 'val/latency_ms': 'min' } }])
  await shot('board-table')
  await win.locator('[data-unpick="val/latency_ms"]').click()
  await win.locator('.bdmain thead th').nth(4).waitFor()
  assert.equal(await win.locator('.bdmain thead th').count(), 5)
  await win.locator('[data-find]').fill('laten')
  assert.equal(await win.locator('[data-pick]').count(), 1)
  await win.locator('[data-pick="val/latency_ms"]').click()
  await win.locator('[data-unpick="val/latency_ms"]').waitFor()

  // A second one: two metrics are two plots, and the pointer reads every line at one step.
  await win.getByRole('button', { name: '添加部件' }).click()
  await win.getByRole('button', { name: '训练曲线' }).click()
  await win.locator('.bdmain figure').nth(1).waitFor()
  assert.equal(await win.locator('.bdmain figure').first().locator('polyline').count(), 5)
  const plot = await win.locator('.bdmain svg[data-plot]').first().boundingBox()
  await page.mouse.move(plot.x + plot.width / 2, plot.y + plot.height / 2)
  await page.locator('.bdtip').waitFor()
  assert.equal(await page.locator('.bdtip span').count(), 5)
  await shot('board-line')
  await win.locator('[data-k=smooth]').fill('0.3')
  await page.waitForTimeout(350)
  assert.equal(calls.at(-1).query.encode.smooth, .3)
  // Another picture of the same data takes a single value again.
  await win.getByRole('radio', { name: '柱状' }).click()
  await win.locator('.bdmain .hbar').first().waitFor()
  assert.equal(calls.at(-1).query.point.mode, 'last')
  await win.getByRole('radio', { name: '曲线' }).click()
  await win.locator('.bdmain polyline').first().waitFor()

  for (const name of ['指标卡', '结果矩阵', '两个指标的关系']) { await win.locator('[data-badd]').click(); await win.locator('[data-btpl]', { hasText: name }).click(); await win.locator('.bdmain .bdw header').waitFor(); await page.waitForTimeout(120) }
  await win.locator('.bdmain circle').first().waitFor()
  await shot('board-scatter')
  // What is missing is said before anything is sent.
  await win.locator('[data-unpick]').first().click()
  await win.locator('.bdmain').getByText('散点需要两个指标').waitFor()
  await win.locator('[data-bsave]').click()
  await win.locator('.bdnote').getByText('还没配好').waitFor()
  assert.equal(boards.length, 0)
  await win.locator('[data-pick]').first().click()
  await win.locator('[data-bgo="4"]').click({ button: 'right' })
  await item('往前移').click()
  await win.locator('[data-bname]').press('Escape')
  await win.getByText('改动还没有保存').waitFor()
  await win.locator('[data-bstay]').click()
  await win.locator('[data-bsave]').click()
  await win.waitFor({ state: 'detached' })
  assert.deepEqual(boards[0].definition.widgets.map(w => w.view), ['table', 'line', 'tile', 'scatter', 'heatmap'])

  // The board itself: every row of cards is full, and a card has a menu.
  await panel.locator('[data-bw="4"]').waitFor()
  await page.mouse.move(5, 5)
  await shot('board-panel')
  assert.ok((await panel.locator('.bdhead').boundingBox()).height < 60)
  const full = page.locator('.grp', { has: panel }).locator('[data-act=maxG]')
  await full.click(); await page.waitForTimeout(150)
  await shot('board-full')
  const cards = await panel.locator('[data-bw]').evaluateAll(els => els.map(e => +e.style.getPropertyValue('--w')))
  let used = 0
  for (const w of cards) { used += w; assert.ok(used <= 12); if (used === 12) used = 0 }
  assert.equal(used, 0)
  await panel.locator('[data-bw="0"]').click({ button: 'right', position: { x: 30, y: 14 } })
  assert.ok(await item('登记 pooling / baseline 第 39 步为基线').count())
  await shot('board-menu')
  await item('复制数据').click()
  assert.match((await page.evaluate(() => window.copied))[0], /^\tval\/mR@50/)
  await panel.locator('[data-bw="2"] [data-bw-menu]').click()
  await item('删除部件').click()
  await panel.getByText('已删除部件「当前最好」').waitFor()
  assert.equal(boards[0].definition.widgets.length, 4)
  await panel.locator('[data-board-undo]').click()
  await page.waitForFunction(() => document.querySelectorAll('[data-live-board] [data-bw]').length === 5)
  assert.equal(boards[0].definition.widgets[2].view, 'tile')

  // Editing opens the card that was asked for; a board changed elsewhere is not overwritten.
  await panel.locator('[data-bw="1"]').click({ button: 'right', position: { x: 30, y: 14 } })
  await item('编辑这个部件').click()
  await win.locator('.bdli[aria-current] b', { hasText: '训练过程' }).waitFor()
  await win.locator('[data-k=title]').fill('收敛')
  assert.match(await win.locator('.bdlist').innerText(), /收敛/)
  conflict = true
  await win.locator('[data-bsave]').click()
  await win.getByText('看板刚被别处改过').waitFor()
  conflict = false
  await win.locator('[data-bsave]').click()
  await win.waitFor({ state: 'detached' })
  assert.equal(boards[0].definition.widgets[1].title, '收敛')

  await panel.getByRole('button', { name: '看板操作' }).click()
  await item('删除看板').click()
  await panel.getByText('这个项目还没有看板').waitFor()
  assert.equal(boards.length, 0)

  // A project without experiments says what comes first.
  await scopes.selectOption(bare)
  await panel.getByRole('button', { name: '新建看板' }).click()
  await win.getByText('还没有实验记录').waitFor()
  assert.equal(await win.locator('[data-btpl]:enabled').count(), 0)
  await win.locator('[data-bclose]').click()

  await page.getByRole('button', { name: '收起助手' }).click()
  await page.setViewportSize({ width: 390, height: 844 })
  await scopes.selectOption(hub)
  await panel.getByRole('button', { name: '新建看板' }).click()
  await win.getByRole('button', { name: '排名柱状图' }).click()
  await win.locator('.bdmain .hbar').first().waitFor()
  await shot('board-phone')
  assert.ok(await win.evaluate(el => el.scrollWidth <= innerWidth))
  assert.deepEqual(errors, [])
  console.log('ok research-board')
} finally { await browser.close() }
