// The board, the baselines and the experiment records follow one another, and single metrics have their own weight (0024 §2.1, §3.3).
import assert from 'node:assert/strict'
import { readFileSync, existsSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const origin = 'https://mantle.invalid', dist = new URL('../dist/', import.meta.url), shots = process.env.SHOTS
const id = n => '12345678-0000-4000-8000-' + String(n).padStart(12, '0')
const owner = id(1), root = 'user:' + owner, parent = root + '/domain:research', hub = parent + '/project:hub'
const workspaces = ['research', 'daily', 'learning'].map(key => ({ key, title: key, scope_id: root + '/domain:' + key, hub_id: root + '/domain:' + key + '/project:hub', group_id: null, bot_ids: [], created: [] }))
// About as large as a real project: 60 variants of six ideas with a run each, 60 metrics, and side jobs without any.
const many = 60, runOf = n => id(n + 5000), sideRun = v => ({ variant_id: v, experiment_id: v.replace(/0(?=\d{4}$)/, '9'), end_reason: 'finished', updated_at: '2026-12-28T09:00:00Z', snapshot: {} }), ideaOf = n => 10 + n % 6
const variant = n => ({ id: id(100 + n), idea_id: id(ideaOf(n)), parent_id: n === 7 ? id(101) : n ? id(100) : null, slug: n ? 'arm-' + n : 'control', title: '第 ' + n + ' 个 <img src=x>', status: 'done', code_refs: [], change_summary: '', result_summary: '' })
const ideas = Array.from({ length: 6 }, (_, i) => ({ id: id(10 + i), scope_id: hub, title: '想法 ' + i, slug: 'idea-' + i, status: 'active', tags: [], origin: '', variants: Array.from({ length: many }, (_, n) => n).filter(n => ideaOf(n) === 10 + i).map(variant) }))
ideas.push({ id: id(20), scope_id: hub, title: '后台任务', slug: 'ops', status: 'active', tags: ['运维'], origin: '', variants: Array.from({ length: 90 }, (_, n) => ({ ...variant(0), id: id(2000 + n), idea_id: id(20), slug: 'side-' + n })) })
const keys = [...['mRecall', 'Recall'].flatMap(m => ['triplet', 'pred', 'obj'].flatMap(k => [20, 50, 100].map(n => `val/${m}_at_${n}_${k}`))),
  ...['SGcls', 'Predcls'].flatMap(k => ['w', 'w_mean', 'wo', 'wo_mean'].flatMap(m => [20, 50, 100].map(n => `val/${k}_${m}_at_${n}`))),
  ...['head', 'body', 'tail'].flatMap(k => [1, 3, 5].map(n => `val/3d_${k}_mean_Acc_at_${n}`)), ...['', 'non-', 'all-'].flatMap(k => [50, 100].map(n => `val/${k}zero-shot_recall_at_${n}`)), 'train/loss']
const steps = Array.from({ length: 20 }, (_, i) => 5 + i * 5), wo = k => /_wo_/.test(k)
// Arm 1 is better everywhere but in the metrics "without constraint"; arm 2 is only better in those.
const lift = (n, k) => n === 1 ? wo(k) ? -4 : 4 : n === 2 ? wo(k) ? 9 : 0 : n % 7 === 3 ? -3 : n % 5 === 4 ? .04 : 0
const value = (k, n, s) => k === 'train/loss' ? 1 : +(40 + keys.indexOf(k) * .3 + Math.sin(s * 1.3 + keys.indexOf(k)) * .3 + (n ? lift(n, k) : 0)).toFixed(4)
const main = 'val/mRecall_at_50_triplet', level = k => 40 + keys.indexOf(k) * .3
const baselines = [{ id: id(30), scope_id: hub, source: 'reported', method: '作者权重', run_id: null, checkpoint_rule: 'final', code: 'B-01', citation: '5 种子均值', step: null, split: '', eval_set: 'val', metrics: Object.fromEntries(keys.slice(0, -1).map(k => [k.slice(4).replace('_at_', '@'), +(level(k) + 1).toFixed(3)])) },
  { id: id(31), scope_id: hub, source: 'reported', method: '另一篇', run_id: null, checkpoint_rule: 'final', code: 'B-02', citation: '', step: null, split: '', eval_set: 'val', metrics: { 'mRecall@50_triplet': 60 } }]
const series = rows => ({ type: 'query', view: 'line', title: '主指标 随轮次', point: { axis: 'step', mode: 'series' }, select: { rows }, metrics: [main] })
let board = { id: id(40), scope_id: hub, name: '手工看板', version: 1, revision: 'r1', baseline_id: null, definition: { widgets: [series([{ label: '对照', variant: 'idea-0/control' }]), { type: 'query', view: 'table', title: '只看基线', point: { axis: 'step', mode: 'last' }, select: { rows: [{ baseline: 'B-01' }] }, metrics: [main] }] } }
let custom = []
let common = { score: { order: ['triplet', 'SGcls', 'Predcls', 'zero-shot', 'obj', 'pred'], mean: 2 }, version: 1 }
const spec = { spec: { primary: main, metrics: [{ key: main, goal: 'max', tier: 'main' }, { key: 'val/SGcls_w_mean_at_50', goal: 'max', tier: 'target' }, { key: 'val/zero-shot_recall_at_50', goal: 'max', tier: 'target' }, { key: 'val/Recall_at_50_obj', goal: 'max', tier: 'guard' }] }, version: 1 }
const PAPER = [{"name":"Object · Predicate · Triplet","parts":[{"name":"Object","rows":[{"key":"Recall@K obj","label":"A","leaf":"A","ks":[50,100]},{"key":"mRecall@K obj","label":"mA","leaf":"mA"},{"key":"mRecallA@K obj","label":"mA","leaf":"mA"}]},{"name":"Predicate","rows":[{"key":"Recall@K pred","label":"A","leaf":"A","ks":[50,100]},{"key":"mRecall@K pred","label":"mA","leaf":"mA","ks":[50,100]},{"key":"mRecallc@K pred","label":"mA","leaf":"mA","ks":[50,100]}]},{"name":"Triplet","rows":[{"key":"Recall@K triplet","label":"A","leaf":"A","ks":[50,100]},{"key":"mRecall@K triplet","label":"mA","leaf":"mA","ks":[50,100]}]}]},{"name":"SGCls · PredCls","parts":[{"name":"SGCls","rows":[{"key":"SGcls w@K","label":"w R","leaf":"R","ks":[50,100]},{"key":"SGcls w mean@K","label":"w mR","leaf":"mR","ks":[50,100]},{"key":"SGcls wo@K","label":"wo R","leaf":"R"},{"key":"SGcls wo mean@K","label":"wo mR","leaf":"mR"}]},{"name":"PredCls","rows":[{"key":"Predcls w@K","label":"w R","leaf":"R","ks":[50,100]},{"key":"Predcls w mean@K","label":"w mR","leaf":"mR","ks":[50,100]},{"key":"Predcls wo@K","label":"wo R","leaf":"R"},{"key":"Predcls wo mean@K","label":"wo mR","leaf":"mR"}]}],"digits":1},{"name":"Head · Body · Tail · Unseen · Seen","parts":[{"name":"Head","over":"Predicate","rows":[{"key":"3d head mean Acc@K","label":"mA","leaf":"mA","ks":[3,5]}]},{"name":"Body","over":"Predicate","rows":[{"key":"3d body mean Acc@K","label":"mA","leaf":"mA","ks":[3,5]}]},{"name":"Tail","over":"Predicate","rows":[{"key":"3d tail mean Acc@K","label":"mA","leaf":"mA","ks":[3,5]}]},{"name":"Unseen","over":"Triplet","rows":[{"key":"zero-shot recall@K","label":"A","leaf":"A","ks":[50,100]}]},{"name":"Seen","over":"Triplet","rows":[{"key":"non-zero-shot recall@K","label":"A","leaf":"A","ks":[50,100]}]},{"name":"All","over":"Triplet","rows":[{"key":"all-zero-shot recall@K","label":"A","leaf":"A"}]}]}]
const types = { js: 'application/javascript', css: 'text/css', html: 'text/html; charset=utf-8' }, writes = []
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  const context = await browser.newContext({ offline: true, serviceWorkers: 'block', viewport: { width: 1680, height: 1000 } })
  const page = await context.newPage(), errors = []
  page.setDefaultTimeout(8000)
  page.on('pageerror', e => errors.push(e.message))
  await page.addInitScript(() => {
    localStorage.setItem('mwb.lay13.research', JSON.stringify({ root: { t: 'split', id: 'split', dir: 'row', r: .56, a: { t: 'grp', id: 'left', tabs: ['exp', 'base', 'queue'], act: 'exp' }, b: { t: 'grp', id: 'right', tabs: ['exprec'], act: 'exprec' } }, name: '自定义' }))
    localStorage.setItem('mwb.asst', 'false')
  })
  await page.route('**/*', async route => {
    const req = route.request(), u = new URL(req.url()), p = u.pathname, name = p === '/' ? 'index.html' : p.replace('/studio/', ''), reply = (json, status = 200) => route.fulfill({ json, status })
    if (u.origin !== origin) return route.abort()
    if (/\.(js|css|html)$/.test(name) && existsSync(new URL(name, dist))) return route.fulfill({ body: readFileSync(new URL(name, dist)), contentType: types[name.split('.').at(-1)] })
    if (p === '/v1/research/ideas') return reply(ideas)
    if (p === '/v1/research/runs') return reply(u.searchParams.getAll('variant_id').flatMap(v => { const n = Number(v.slice(-12)) - 100; return n >= 1900 ? [sideRun(v)] : n < 0 || n >= many ? [] : [{ variant_id: v, experiment_id: runOf(n), end_reason: n === 5 ? null : 'finished', updated_at: '2026-12-28T08:00:00Z', snapshot: { command: 'python train.py --x ' + n } }] }))
    if (p === '/v1/research/runs/curves') return reply(u.searchParams.getAll('run_id').map(r => ({ run_id: r, series: [...keys, ...custom].map(key => ({ key, steps, values: steps.map(s => value(key, Number(r.slice(-12)) - 5000, s)) })) })))
    if (p === '/v1/research/baselines') return reply(baselines)
    if (p === '/v1/research/boards') return reply([board])
    if (p === '/v1/research/boards/' + board.id + '/refresh') return reply({ revision: board.revision, widgets: board.definition.widgets.map(w => w.view === 'line' ? { kind: 'series', axis: 'step', series: w.select.rows.map(r => ({ label: r.label, metric: main, points: [[1, 1], [2, 2]] })), warnings: [] } : { kind: 'frame', view: 'table', columns: [main], rows: [], warnings: [] }) })
    if (p === '/v1/research/boards/' + board.id) { const b = req.postDataJSON(); writes.push(['board', b]); board = { ...board, ...b, version: board.version + 1, revision: 'r' + (board.version + 1) }; return reply(board) }
    if (p === '/v1/research/scoring') { if (req.method() === 'PUT') { const b = req.postDataJSON(); writes.push(['scoring', b]); common = { score: b.score, version: common.version + 1 } } return reply(common) }
    if (p === '/v1/research/record-template') return reply(spec)
    if (p === '/v1/research/metric-names') return reply(keys)
    if (p === '/v1/research/exports/table') { const b = req.postDataJSON(); writes.push(['export', b]); return reply({ text: b.format + ' of ' + b.spec.metrics.length, warnings: ['different_steps'], cells: b.spec.rows.flatMap((r, row) => b.spec.metrics.map((m, col) => ({ row, col, value: 60 + row, unfinished: row === b.spec.rows.length - 1 }))) }) }
    if (/\/story$/.test(p)) return reply({ variant_id: id(101), run_id: null, expect: [], probes: [], core: [], missing: [], hypothesis: '', analysis: '', decision: null })
    return reply({ '/v1/auth/session': { user_id: owner, csrf_token: 'fixture' }, '/v1/me': { username: 'fixture' }, '/v1/workspaces/bootstrap': workspaces, '/v1/notifications': { items: [] }, '/v1/daily/calendar': { events: [], marks: [] }, '/v1/duties': {}, '/v1/research/queue': { scope_id: hub, revision: 1, running: [1, 3, 5].map(n => ({ id: id(700 + n), variant_id: id(100 + n), scope_id: hub, run_id: runOf(n), state: 'running', resources: { gpus: 1, gpu_mem_gb: 8 }, epoch: 40, epochs: 100, gpu_indexes: [0], device_id: 'gpu-box', course: { way: 'flat', metric: main, best_step: 30, best_value: 44.6, after_best: 5 } })), queued: [], recent: [] },
      '/v1/scopes': { items: [{ id: hub, kind: 'project', parent_id: parent, owner_kind: 'user', owner_id: owner, status: 'active', title: '场景图' }], next_cursor: null } }[p] ?? [])
  })
  const shot = (name, what = page) => shots ? what.screenshot({ path: `${shots}/links-${name}.png` }) : null
  await page.goto(origin + '/')
  const panel = page.locator('[data-live-board]'), row = n => panel.locator(`tr[data-lab-row="${id(100 + n)}"]`), menu = page.locator('#sidemenu')

  // The overview comes first and holds every variant by itself, the best on top; side jobs stay out.
  await row(1).waitFor()
  assert.equal(await panel.locator('tr[data-lab-row]').first().getAttribute('data-lab-row'), id(101))
  // All of them at once: the table fills the panel to its end and is the only thing that scrolls.
  assert.equal(await panel.locator('tr[data-lab-row]').count(), 59)
  const fill = await panel.evaluate(e => { const body = e.closest('.gbody'), t = e.querySelector('.labsumtab'), b = body.getBoundingClientRect(); return { outer: body.scrollHeight - body.clientHeight, gap: b.bottom - t.getBoundingClientRect().bottom, inner: t.scrollHeight > t.clientHeight } })
  assert.ok(fill.outer <= 1 && fill.gap < 60 && fill.inner, JSON.stringify(fill))
  assert.equal(await panel.locator('.labsumtab').evaluate(t => { t.scrollTop = 600; const top = t.querySelector('thead').getBoundingClientRect().top - t.getBoundingClientRect().top; t.scrollTop = 0; return Math.round(top) }), 0, 'the head stays')
  assert.match(await panel.locator('[data-lab-only=all]').innerText(), /全部\s*59/)
  assert.equal(await panel.locator('img').count(), 0)
  assert.doesNotMatch(await panel.innerText(), /side-/)
  // One column for each metric that matters, the main one first.
  assert.deepEqual(await panel.locator('.labsumtab thead [data-lab-sort]').evaluateAll(all => all.map(b => b.dataset.labSort)), ['score', 'step', main, 'val/SGcls_w_mean_at_50', 'val/zero-shot_recall_at_50'])
  assert.equal(await row(1).locator('.sc4.up').count(), 2)
  await shot('overview')
  // The same in full screen, where the space below was left empty.
  await page.locator('.grp', { has: panel }).first().locator('[data-act=max], [aria-label*="全屏"], [title*="全屏"]').first().click()
  await page.locator('.fsov [data-lab-host=sum] .labsumtab').waitFor()
  const whole = await page.locator('.fsov').evaluate(e => { const t = e.querySelector('.labsumtab').getBoundingClientRect(), body = e.querySelector('.gbody'); return { gap: innerHeight - t.bottom, outer: body.scrollHeight - body.clientHeight } })
  assert.ok(whole.gap < 70 && whole.outer <= 1, JSON.stringify(whole))
  await shot('fullscreen')
  await page.keyboard.press('Escape')
  await page.locator('.fsov').waitFor({ state: 'detached' })
  await panel.locator('[data-lab-only=live]').click()
  assert.equal(await panel.locator('tr[data-lab-row]').count(), 1)
  await panel.locator('[data-lab-only=all]').click()
  await panel.locator('[data-lab-q]').fill('arm-17')
  assert.deepEqual(await panel.locator('tr[data-lab-row] th .link').allInnerTexts(), ['arm-17'])
  await panel.locator('[data-lab-q]').fill('')
  assert.equal(await panel.locator('tr[data-lab-row]').count(), 59)

  // Row to record: it opens there, and the row is the marked one.
  await row(1).locator('[data-research-variant]').click()
  const rp = page.locator('[data-run-page]')
  await rp.locator('.rpgain.up').waitFor()
  await page.locator(`tr.sel[data-lab-row="${id(101)}"]`).waitFor()
  // The record says how it stands against every baseline.
  const bases = rp.locator('.rpbase button')
  assert.equal(await bases.count(), 2)
  assert.match(await bases.first().innerText(), /B-01 作者权重[\s\S]*▲\s*\+[23]\.\d+[\s\S]*重点 3 项 3 好 0 差/)
  // Two scores: arm 7 is as good as the control in total, but its own step, from arm 1, lost a lot. That one is marked.
  assert.ok(Math.abs(Number(/([+-]?\d+) 分/.exec(await row(7).innerText())[1])) < 10, await row(7).innerText())
  await row(7).locator('[data-research-variant]').click()
  await rp.locator('.rpgain.down', { hasText: /综合变差\s*-\d+ 分\s*比起点 arm-1：/ }).waitFor()
  assert.ok(Math.abs(Number(/累计\s*([+-]?\d+) 分/.exec(await rp.locator('.rpsum').innerText())[1])) < 10)
  // Where it comes from, step by step; each step opens its own record.
  assert.match(await rp.locator('.rpway').innerText(), /control[\s\S]*对照[\s\S]*arm-1[\s\S]*\+\d+[\s\S]*arm-7[\s\S]*-\d+/)
  await panel.locator('[data-lab-sort=step]').click()
  assert.notEqual(await panel.locator('tr[data-lab-row]').last().getAttribute('data-lab-row'), id(101))
  await panel.locator('[data-lab-sort=score]').click()
  await row(1).locator('[data-research-variant]').click()
  await rp.locator('.rpgain.up').waitFor()
  // One choice of what to compare with, for the overview, the board, the records and the baselines.
  const before = await row(1).locator('td.num').first().innerText()
  await panel.locator('[data-lab-ref="' + id(31) + '"]').click()
  await panel.locator('.labfix.vsnow', { hasText: 'B-02' }).waitFor()
  assert.equal(writes.at(-1)[1].baseline_id, id(31))
  assert.notEqual(await row(1).locator('td.num').first().innerText(), before)
  assert.match(await bases.first().innerText(), /B-02/)
  assert.equal(await panel.locator('[data-board-base]').inputValue(), id(31))
  await panel.locator('[data-board-base]').selectOption('')
  await panel.locator('.labfix.vsnow', { hasText: 'control' }).waitFor()

  // Record to board: every card that lists variants gets it, the others stay as they are.
  await rp.getByRole('button', { name: '放进看板' }).click()
  await rp.getByRole('button', { name: '已在看板' }).waitFor()
  const put = writes.at(-1)[1].definition.widgets
  assert.deepEqual(put.map(w => w.select.rows.length), [2, 1])
  assert.deepEqual(put[0].select.rows[1], { variant: 'idea-1/arm-1', label: 'arm-1' })
  // The same from the overview, by a right click.
  await row(4).click({ button: 'right' })
  await menu.getByRole('menuitem', { name: '放进看板' }).click()
  await page.waitForFunction(() => document.querySelector('#toast,.toast')?.textContent.includes('arm-4') ?? true)
  await page.waitForTimeout(300)
  assert.equal(writes.at(-1)[1].definition.widgets[0].select.rows.length, 3)
  await panel.locator('[data-board-page=board]').click()
  await panel.locator('[data-bw]').first().waitFor()
  assert.match(await panel.locator('[data-bw]').first().innerText(), /arm-1[\s\S]*arm-4/)
  await panel.locator('[data-board-page=sum]').click()

  // Priority of single rows: arm 1 is judged with the metrics "wo" counting in full, then hardly at all.
  const score = async n => Number(/([+-]?\d+) 分/.exec(await row(n).innerText())[1]), was = [await score(1), await score(2)]
  assert.match(await rp.locator('.labminor summary').innerText(), /^次要指标 4 项/)
  await panel.locator('[data-lab-open=rank]').click()
  const rank = page.locator('.rankwin'), kind = rank.locator('.rankhas[data-kind=sgcls]')
  await kind.locator('summary').click()
  await kind.getByRole('group', { name: 'SGcls wo 的重要度' }).getByRole('button', { name: '次要' }).click()
  await kind.getByRole('group', { name: 'SGcls wo mean 的重要度' }).getByRole('button', { name: '次要' }).click()
  assert.match(await kind.locator('summary').innerText(), /12 项指标，其中 6 项次要/)
  // One @K alone.
  await kind.locator('[data-rank="one:val/SGcls_w_at_20"]').click()
  assert.match(await kind.locator('[data-rank="one:val/SGcls_w_at_20"]').innerText(), /次要/)
  assert.match(await kind.locator('[data-rank="one:val/SGcls_w_at_50"]').innerText(), /一般/)
  await shot('rank', rank)
  await rank.locator('[data-rank=save]').click()
  await rank.waitFor({ state: 'detached' })
  assert.deepEqual(writes.at(-1)[1].score.levels, { 'SGcls wo@K': 'minor', 'SGcls wo mean@K': 'minor', 'val/SGcls_w_at_20': 'minor' })
  // The same by a right click on any number, for the whole row at once.
  await rp.locator('.rpmap [data-lab-focus="val/Predcls_wo_at_50"]').first().click({ button: 'right' })
  await shot('menu')
  await menu.getByRole('menuitem', { name: 'Predcls wo 整行：次要' }).click()
  await page.waitForTimeout(300)
  assert.equal(writes.at(-1)[1].score.levels['Predcls wo@K'], 'minor')
  assert.equal(writes.at(-1)[1].score.levels['SGcls wo@K'], 'minor')
  assert.match(await rp.locator('.labminor summary').innerText(), /^次要指标 14 项/)
  assert.ok(await score(1) > was[0], 'losses in minor metrics weigh less')
  assert.ok(await score(2) < was[1], 'gains in minor metrics weigh less')
  await rp.locator('.labminor summary').click()
  assert.equal(await rp.locator('.labminor [data-lab-focus="val/SGcls_wo_at_50"]').isVisible(), true)
  await shot('record')

  // The baselines page: who passed each one, the important metrics first, the minor ones folded away.
  await page.locator('.gtab', { hasText: '基线' }).first().click()
  const base = page.locator('[data-live-baseline]')
  await base.locator('[data-lab-beat] .link').first().waitFor()
  assert.match(await base.locator(`[data-lab-beat="${id(30)}"]`).innerText(), /\d+ 个变体超过它，最好 arm-1/)
  assert.match(await base.locator(`[data-lab-beat="${id(31)}"]`).innerText(), /59 个变体都没有超过它|60 个变体都没有超过它/)
  assert.deepEqual([await base.locator('.btab tbody tr.base').count(), await base.locator('.btab tbody tr:not(.base)').count()], [2, 10], 'one page of our runs, not all sixty')
  assert.match(await base.locator('.bpages').innerText(), /第 1–10 个，共 (59|60) 个实验/)
  // One card for each baseline, its source folded away; our rows carry the numbers and the score of the overview.
  assert.equal(await base.locator('.bcard').count(), 2)
  assert.equal(await base.getByText('5 种子均值').isVisible(), false)
  const ours = base.locator('.btab tr.sel')
  assert.match(await ours.innerText(), /综合提升[\s\S]*44\.\d\d/)
  assert.doesNotMatch(await ours.innerText(), /—/)
  assert.deepEqual(await base.locator('.btab thead th.r').allInnerTexts(), ['mRecall@50 triplet', 'SGcls w mean@50', 'zero-shot recall@50'])
  await shot('baselines')
  // A right click anywhere on a row leads to that variant's record; a baseline from a paper has none.
  const other = base.locator('.btab tr[data-lab-row]:not(.sel):not(.base)').first(), its = await other.locator('th .link').innerText()
  await other.locator('td').nth(1).click({ button: 'right' })
  await shot('baseline-menu')
  await menu.getByRole('menuitem', { name: '打开实验记录' }).click()
  await page.waitForFunction(name => document.querySelector('.btab tr.sel th .link')?.textContent === name, its)
  await rp.filter({ hasText: its }).first().waitFor()
  assert.equal(await base.locator('.btab tr.base[data-lab-row]').count(), 0)
  await base.locator('.bexp>summary').click()
  assert.match(await base.locator('.bexp .labminor').innerText(), /次要指标/)
  await base.locator('[data-lab-beat] .link').first().click()
  await rp.waitFor()

  // Metrics of one's own choice: the columns here and in the overview, and a filter in the comparison.
  await base.locator('[data-lab-pick]').click()
  const pick = page.locator('.pickwin')
  assert.match(await pick.locator('[data-pick-n]').innerText(), /重点指标，3 项/)
  await pick.locator('[data-pick="row:mRecall@K pred"]').click()
  await pick.locator('[data-pick="one:val/zero-shot_recall_at_50"]').click()
  assert.match(await pick.locator('[data-pick-n]').innerText(), /自选 5 项/)
  await shot('pick')
  const heads = async where => (await where.locator('thead th.r').allInnerTexts()).map(t => t.replace(/\s+/g, ' ').trim())
  const five = ['mRecall@50 triplet', 'SGcls w mean@50', 'mRecall@20 pred', 'mRecall@50 pred', 'mRecall@100 pred']
  assert.deepEqual((await heads(base.locator('.btab'))).sort(), [...five].sort())
  await shot('picked')
  await pick.locator('[data-pick=close]').click()
  await page.locator('.gtab', { hasText: '看板' }).first().click()
  assert.deepEqual((await heads(panel.locator('.labsumtab'))).sort(), [...five].sort())
  await panel.locator('[data-board-page=pair]').click()
  await panel.locator('.labmap').first().waitFor()
  // What can be compared: no side jobs, and every experiment with its title and score, the best first.
  const picks = panel.locator('[data-lab-of=b]')
  assert.doesNotMatch(await picks.textContent(), /side-/)
  const said = await picks.locator('optgroup[label^="实验"] option').allTextContents()
  assert.match(said[0], /^arm-1（?.*第 1 个 .*累计 \+75 分$/)
  assert.equal(said.length, 59)
  await picks.selectOption('r:' + runOf(3))
  assert.match(await panel.locator('.labside').nth(1).locator('.labwho').innerText(), /第 3 个[\s\S]*综合变差/)
  await shot('pair')
  await panel.locator('[data-lab-own]').click()
  await page.waitForFunction(() => document.querySelectorAll('[data-live-board] .labmap [data-lab-focus]').length === 5)
  await panel.locator('[data-board-page=all]').click()
  await panel.locator('[data-lab-own]').click()
  await page.waitForFunction(() => document.querySelectorAll('[data-live-board] .labtile').length === 5)
  await shot('own')
  await panel.locator('[data-board-page=sum]').click()
  await page.reload()
  await row(1).waitFor()
  assert.equal((await heads(panel.locator('.labsumtab'))).length, 5, 'the choice is still there')
  await panel.locator('[data-lab-pick]').click()
  await pick.locator('[data-pick=reset]').click()
  assert.equal((await heads(panel.locator('.labsumtab'))).length, 3)
  // What is chosen can be kept as a group of its own, laid out like a table in a paper, and dropped again.
  await pick.locator('[data-pick-name]').fill('我的组')
  await pick.getByRole('button', { name: '存成一组' }).click()
  await pick.locator('[data-pick="drop:我的组"]').waitFor()
  assert.deepEqual(writes.at(-1)[1].score.tables[0].parts.map(p => p.name), ['triplet', 'SGcls', 'zero-shot'])
  assert.equal(writes.at(-1)[1].score.levels['SGcls wo@K'], 'minor')
  await panel.locator('.tabled .tpart').waitFor()
  await pick.locator('[data-pick="drop:我的组"]').click()
  await pick.locator('[data-pick="drop:我的组"]').waitFor({ state: 'detached' })
  assert.deepEqual(writes.at(-1)[1].score.tables, [])
  await pick.locator('[data-pick=close]').click()

  // The groups of a paper: three tables, every metric of each, also the ones of little weight.
  // What an experiment logs for itself is no metric anybody else knows: it stays out until it is asked for.
  custom = ['val/hyp_b1_zero-shot_at_50', 'val/hyp_mRecall_at_50_triplet']
  common = { score: { ...common.score, tables: PAPER }, version: common.version + 1 }
  await page.reload()
  await row(1).waitFor()
  const parts = async where => (await where.locator('.tpart th').allInnerTexts()).filter(t => t.trim())
  // The first group is open without a click, and one group fits the screen.
  await panel.locator('.tabled .tpart').waitFor()
  assert.deepEqual(await parts(panel), ['Object', 'Predicate', 'Triplet'])
  // The highest of a column stands out, baselines and control included; the second is underlined.
  const nth = async cls => panel.locator('.labsumtab tbody tr').evaluateAll((all, cls) => all.filter(r => r.querySelector('td.r .nv.' + cls)).map(r => r.querySelector('th').innerText.split('\n')[0]), cls)
  assert.ok((await nth('top1')).includes('arm-1'), JSON.stringify(await nth('top1')))
  assert.ok((await nth('top1')).includes('B-02 另一篇'))
  const heads18 = await panel.locator('.labsumtab thead th.r').count()
  assert.equal(new Set(await panel.locator('.labsumtab tbody tr').evaluateAll(all => all.flatMap(r => [...r.querySelectorAll('td.r')].flatMap((c, i) => c.querySelector('.top1') ? [i] : [])))).size, heads18, 'one highest in each column')
  const tab = (where, name) => where.locator('[data-lab-table]', { hasText: name }).click()
  for (const [name, said, n] of [['Object', ['Object', 'Predicate', 'Triplet'], 18], ['SGCls', ['SGCls', 'PredCls'], 24], ['Head', ['Head', 'Body', 'Tail', 'Unseen', 'Seen', 'All'], 15]]) {
    await tab(panel, name)
    await page.waitForFunction(n => document.querySelectorAll('.labsumtab thead th.r').length === n, n)
    assert.deepEqual(await parts(panel), said)
    assert.equal(await panel.locator('.labsumtab tbody tr').last().locator('td.r').count(), n)
    await shot('table-' + name)
    await page.setViewportSize({ width: 1900, height: 1000 })
    await panel.locator('xpath=ancestor::*[contains(@class,"grp")][1]').first().evaluate(e => { e.was = e.style.cssText; e.style.cssText += ';position:fixed;inset:0;z-index:50;background:var(--bg)' })
    await page.waitForTimeout(150)
    assert.equal(await panel.locator('.labsumtab').evaluate(e => e.scrollWidth <= e.clientWidth + 1), true, name + ' fits a full screen')
    await shot('full-' + name)
    await panel.locator('xpath=ancestor::*[contains(@class,"grp")][1]').first().evaluate(e => { e.style.cssText = e.was })
    await page.setViewportSize({ width: 1680, height: 1000 })
  }
  await panel.locator('[data-lab-pick]').click()
  assert.match(await pick.innerText(), /自定义指标 2 项/)
  assert.equal(await pick.locator('[data-pick*=hyp]').first().isVisible(), false)
  await pick.locator('[data-pick=close]').click()
  await panel.locator('[data-lab-open=rank]').click()
  await rank.locator('.rankorder li').first().waitFor()
  assert.doesNotMatch(await rank.textContent(), /hyp/)
  await rank.locator('[data-rank-close]').first().click()
  await panel.locator('[data-board-page=all]').click()
  await panel.locator('.labtile').first().waitFor()
  assert.doesNotMatch(await panel.locator('.labchips').innerText(), /side-/)
  assert.equal(await panel.locator('.labtile[data-lab-focus*=hyp]').count(), 0)
  await panel.locator('[data-lab-group]').selectOption({ label: 'SGCls · PredCls' })
  assert.equal(await panel.locator('.labtile').count(), 24)
  await panel.locator('[data-lab-group]').selectOption('')
  await panel.locator('[data-board-page=pair]').click()
  await panel.locator('[data-lab-group]').selectOption({ label: 'Head · Body · Tail · Unseen · Seen' })
  await page.waitForFunction(() => document.querySelectorAll('[data-live-board] .labmap [data-lab-focus]').length === 15)
  await shot('pair-group')
  await panel.locator('[data-board-page=all]').click()
  await panel.locator('[data-lab-extra]').click()
  assert.equal(await panel.locator('.labtile[data-lab-focus*=hyp]').count(), 2)
  await panel.locator('[data-board-page=sum]').click()
  await page.locator('.gtab', { hasText: '基线' }).first().click()
  assert.doesNotMatch(await base.textContent(), /hyp/)
  assert.deepEqual(await parts(base), ['Head', 'Body', 'Tail', 'Unseen', 'Seen', 'All'])
  await tab(base, 'SGCls')
  await page.waitForFunction(() => document.querySelectorAll('.btab thead th.r').length === 24)
  assert.doesNotMatch(await base.locator('.btab tbody tr').first().innerText(), /—/)
  await shot('table-base')
  // Here the yardstick is the chosen baseline, not the control: what equals the control loses to B-01.
  await base.locator('.bcard', { hasText: 'B-01' }).getByRole('button', { name: '设为参照基线' }).click()
  await base.locator('.btab thead', { hasText: '比 B-01' }).waitFor()
  const against = await base.locator('.btab tbody tr').evaluateAll(all => all.map(r => [r.innerText, Number(/([+-]?\d+) 分/.exec(r.innerText)?.[1])]).filter(r => /arm-/.test(r[0])).map(r => r[1]))
  assert.ok(against[0] > 10 && against.at(-1) < -10, JSON.stringify(against))
  assert.deepEqual(against, [...against].sort((a, b) => b - a))
  // A larger change has a deeper colour; what is within the usual noise has none.
  const tones = await base.locator('.btab td .chg4').evaluateAll(all => all.map(e => [Math.abs(Number(e.textContent.replace('−', '-'))), Number(/ g(\d)/.exec(e.className)?.[1] || 0), getComputedStyle(e).backgroundColor]))
  for (const [by, tone] of tones) assert.ok(!tone || tone === 1 + [.5, 1.5, 3, 5].filter(n => by >= n).length, by + ' has tone ' + tone)
  assert.ok(new Set(tones.filter(x => x[1]).map(x => x[2])).size >= 2, 'several depths')
  assert.equal(await base.locator('.scale4 i').count(), 11)
  // The numbers stand in the middle of their cells, and the differences can be switched off for every page.
  const off = await base.locator('.btab tbody td.num').evaluateAll(all => Math.max(...all.map(c => { const n = c.querySelector('.nv').getBoundingClientRect(), b = c.getBoundingClientRect(); return Math.abs(n.left + n.right - b.left - b.right) / 2 })))
  assert.ok(off <= 1.5, 'off centre by ' + off)
  await base.locator('[data-lab-gaps]').uncheck()
  await page.waitForFunction(() => !document.querySelector('[data-live-baseline] .chg4'))
  await base.locator('[data-lab-gaps]').check()
  await base.locator('.btab .chg4').first().waitFor()
  // Mean or best epoch: one choice for every page, and a row is always one epoch.
  const cellOf = async () => Number((await base.locator('.btab tbody tr', { hasText: 'arm-1' }).first().locator('td.num .nv').first().innerText())), avg = await cellOf()
  await base.locator('[data-lab-way=best]').click()
  await base.getByText('主指标最高的那一轮').waitFor()
  const top = steps.reduce((a, b) => value(main, 1, b) > value(main, 1, a) ? b : a), first = await base.locator('.btab tbody tr', { hasText: 'arm-1' }).first().locator('td.num').first().getAttribute('title')
  assert.equal(await cellOf(), +value(first.split(' ')[0], 1, top).toFixed(2))
  assert.notEqual(await cellOf(), avg)
  await page.waitForFunction(() => document.querySelector('[data-paper-round]')?.value === 'best')
  await page.waitForTimeout(200)
  assert.equal(writes.filter(w => w[0] === 'export').at(-1)[1].spec.rows.at(-1).pick, 'step:' + top)
  await base.locator('[data-lab-way=shared]').click()
  await page.waitForFunction(() => document.querySelector('[data-paper-round]')?.value === 'shared')
  await page.waitForTimeout(200)
  assert.match(writes.filter(w => w[0] === 'export').at(-1)[1].spec.rows.at(-1).pick, /^mean:\d+-100$/)
  // Variants of one idea carry the same coloured label everywhere, not a path before the name.
  const kin = await base.locator('.btab tbody tr:has(.fam4)').evaluateAll(all => all.map(r => [r.querySelector('.fam4').textContent, getComputedStyle(r.querySelector('.fam4')).backgroundColor, r.querySelector('.bname .link').textContent]))
  assert.ok(kin.length > 3 && kin.every(x => /^idea-\d$/.test(x[0]) && /^(arm-\d+|control)$/.test(x[2])), JSON.stringify(kin))
  const shades = new Map(kin.map(x => [x[0], x[1]]))
  assert.ok(kin.every(x => shades.get(x[0]) === x[1]) && new Set(shades.values()).size === shades.size, 'one colour for each family')
  // The export is the table of a paper: what is shown is what is copied.
  const sheet = base.locator('[data-paper-host]')
  await sheet.locator('.paper4 svg').waitFor()
  assert.equal(await base.locator('.bexp').count(), 0, 'the old export is gone')
  assert.doesNotMatch(await sheet.textContent(), /hyp|epoch|自定义/)
  await sheet.locator('[data-paper^="table:SGCls"]').click()
  await sheet.locator('.paper4 svg text', { hasText: 'PredCls' }).waitFor()
  assert.equal(await sheet.locator('[data-paper-digits]').inputValue(), '1')
  assert.ok((await sheet.locator('.paper4 svg text').allTextContents()).includes('62.0'))
  await sheet.locator('[data-paper^="table:Head"]').click()
  await sheet.locator('.paper4 svg text', { hasText: 'Unseen' }).waitFor()
  const texts = () => sheet.locator('.paper4 svg text').allTextContents(), lastSpec = () => writes.filter(w => w[0] === 'export').at(-1)[1].spec
  assert.deepEqual((await texts()).slice(0, 8), ['Method', 'Predicate', 'Triplet', 'Head', 'Body', 'Tail', 'Unseen', 'Seen'])
  assert.equal(lastSpec().metrics.length, 10)
  assert.deepEqual(lastSpec().metrics[0].group, ['Predicate', 'Head'])
  assert.deepEqual(lastSpec().rows.map(r => !!r.ours), [false, false, true])
  assert.ok((await texts()).some(t => /^arm-1†$/.test(t)))
  await shot('paper', sheet)
  await sheet.locator('[data-paper="col:val/all-zero-shot_recall_at_50"]').click()
  await sheet.locator('.paper4 svg text', { hasText: /^All$/ }).waitFor()
  assert.equal(lastSpec().metrics.length, 11)
  await sheet.locator('[data-paper-name]').last().fill('Ours')
  await sheet.locator('[data-paper-name]').last().press('Enter')
  await sheet.locator('.paper4 svg text', { hasText: 'Ours†' }).waitFor()
  await sheet.locator('[data-paper^="cut:"]').first().click()
  await page.waitForFunction(() => !document.querySelector('.paper4 svg')?.textContent.includes('作者权重'))
  assert.equal(lastSpec().rows.length, 2)
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await sheet.locator('[data-paper=tex]').click()
  await page.waitForFunction(async () => await navigator.clipboard.readText() === 'latex of 11')
  await sheet.locator('[data-paper=markdown]').click()
  await page.waitForFunction(async () => await navigator.clipboard.readText() === 'markdown of 11')
  const [file] = await Promise.all([page.waitForEvent('download'), sheet.locator('[data-paper=png]').click()])
  assert.match(file.suggestedFilename(), /^Head.*\.png$/)
  await page.setViewportSize({ width: 1900, height: 1000 })
  // The record is laid out in the same order.
  await page.locator('.gtab', { hasText: '看板' }).first().click()
  await tab(panel, '重点')
  await row(1).locator('[data-research-variant]').click()
  await rp.locator('.rpmap').first().waitFor()
  assert.deepEqual(await rp.locator('.rpmap:not(details *) section').evaluateAll(all => all.map(e => e.getAttribute('aria-label'))), ['Object', 'Predicate', 'Triplet', 'SGCls', 'PredCls', 'Head', 'Body', 'Tail', 'Unseen'])
  await page.setViewportSize({ width: 1680, height: 1000 })

  // The queue: the score of the record, and the best so far.
  await page.locator('.gtab', { hasText: '队列' }).first().click()
  const queue = page.locator('[data-live-queue]'), qrow = n => queue.locator('.qrow').filter({ has: page.locator(`[data-variant="${id(100 + n)}"]`) }).locator('.qscore')
  await qrow(1).locator('.labgain').waitFor()
  assert.equal((await qrow(1).locator('[class^=lab]').first().textContent()).trim(), (await page.locator(`.xv[data-research-variant="${id(101)}"] [data-lab-gain], .xlr[data-research-variant="${id(101)}"] [data-lab-gain]`).first().textContent()).trim())
  assert.match(await qrow(1).innerText(), /mRecall@50 triplet 最佳 \d+\.\d+ · 第 \d+/)
  assert.match(await qrow(3).innerText(), /综合变差/)
  assert.equal(await queue.locator('.qrow .fam4').first().evaluate(e => getComputedStyle(e).backgroundColor), shades.get(await queue.locator('.qrow .fam4').first().textContent()))
  await shot('queue')
  // In a narrow panel the name keeps its room and nothing is written downwards.
  const qgrp = queue.locator('xpath=ancestor::*[contains(@class,"grp")][1]').first()
  await qgrp.evaluate(e => { e.was = e.style.cssText; e.style.cssText += ';position:fixed;left:0;top:0;width:400px;height:640px;z-index:50;background:var(--bg)' })
  await page.waitForTimeout(150)
  const tight = await queue.locator('.qrow').first().evaluate(r => ({ name: r.querySelector('[data-variant]').getBoundingClientRect().width, over: r.scrollWidth - r.clientWidth, tall: [...r.querySelectorAll('span,b,small')].filter(e => !e.children.length && e.textContent.trim().length > 3 && e.getBoundingClientRect().height > e.getBoundingClientRect().width).map(e => e.textContent) }))
  assert.ok(tight.name > 150 && tight.over <= 1 && !tight.tall.length, JSON.stringify(tight))
  await shot('queue-narrow')
  await qgrp.evaluate(e => { e.style.cssText = e.was })

  // Narrow: no sideways scroll of the page itself.
  await page.locator('.gtab', { hasText: '看板' }).first().click()
  await page.setViewportSize({ width: 1000, height: 800 })
  await page.waitForTimeout(400)
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
  await shot('narrow')
  assert.deepEqual(errors, [])
  console.log('ok research-links')
} finally { await browser.close() }
