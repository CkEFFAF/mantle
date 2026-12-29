// Every metric as a picture, two runs compared at an epoch each, the page of a run, baselines that
// fit, and a training stopped to be analysed (0024), in the real Studio shell, offline.
import assert from 'node:assert/strict'
import { readFileSync, existsSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const origin = 'https://mantle.invalid', dist = new URL('../dist/', import.meta.url), shots = process.env.SHOTS
const id = n => '12345678-0000-4000-8000-' + String(n).padStart(12, '0')
const owner = id(1), root = 'user:' + owner, parent = root + '/domain:research', hub = parent + '/project:hub', bot = id(2)
const workspaces = ['research', 'daily', 'learning'].map(key => ({ key, title: key, scope_id: root + '/domain:' + key, hub_id: root + '/domain:' + key + '/project:hub', group_id: null, bot_ids: key === 'research' ? [bot] : [], created: [] }))
const variant = (n, slug, title, up, more) => ({ id: id(n), idea_id: id(4), parent_id: up, slug, title, status: 'running', code_refs: [], change_summary: '只改几何特征', result_summary: '', ...more })
const variants = [variant(10, 'rep-lr1e4', '对照组', null), variant(11, 'orient-cg', '朝向 + 接触几何', id(10)), variant(12, 'orient-only', '只加朝向 <img src=x>', id(10))]
const idea = { id: id(4), scope_id: hub, title: '显式几何边特征', slug: 'geom', status: 'active', tags: [], variants, origin: '几何线索能否补上谓词错误' }
const cmd = (gpu, exp, more) => `cd /work && REG_WHY="说明 && 文字" CUDA_VISIBLE_DEVICES=${gpu} python -u tools/train.py --exp ${exp} --epochs=100 --amp --set train.lr=0.0001 data.k=5${more} > logs/${exp}.log 2>&1`
const run = (n, v, command, more = {}) => ({ experiment_id: id(n), variant_id: id(v), queue_item_id: null, launched_by: { kind: 'bot' }, end_reason: null, end_note: '', outcome: null, outcome_note: '', stop_rule_id: null, updated_at: '2026-12-26T08:00:00Z',
  snapshot: { command, host: 'GPU 服务器', gpus: [n % 2], gpu_name: 'RTX 3090', config: { epochs: 100 }, git: { commit: 'a'.repeat(40), branch: 'main', dirty: true, changed: ['x.py'] }, checkpoints: [{ path: '/work/ckpt/best.pt', step: 42, kind: 'best_val' }], note: '看朝向是否独立于接触几何。' }, ...more })
const runs = { [id(10)]: [run(20, 10, cmd(1, 'rep', ''))], [id(11)]: [run(21, 11, cmd(0, 'cg', ' debug.contact_geom=1 debug.orient_geom=1'))], [id(12)]: [run(22, 12, cmd(1, 'only', ' debug.orient_geom=1'), { end_reason: 'finished' })] }
const kinds = ['triplet', 'predicate', 'object', 'ng_triplet', 'ng_predicate', 'head', 'body', 'tail'], more = ['val/Cls_w_at_20', 'val/Cls_wo_at_20', 'val/Cls_w_mean_at_20', 'val/non-zero-shot_recall_at_50', 'val/zero-shot_recall_at_50', 'val/mRecallA_at_10_triplet']
const keys = [...['mRecall', 'Recall'].flatMap(m => kinds.flatMap(k => [20, 50, 100].map(n => `val/${m}_at_${n}_${k}`))), 'val/acc_obj', ...more, 'train/loss']
const steps = n => Array.from({ length: n }, (_, i) => 4 + i * 4)
const value = (key, r, s) => {
  const seed = [...key].reduce((a, c) => a * 31 + c.charCodeAt(0) | 0, 7) >>> 0, base = 30 + seed % 40, wave = Math.sin(s * 1.7 + seed) * .5
  if (key === 'train/loss') return 3 * Math.exp(-s / 25) + r * .05
  return +(base * (1 - Math.exp(-s / 12)) + r * ((seed % 5) - 1.5) * .6 - Math.max(0, s - 42) * (r ? .01 : .07) + wave).toFixed(4)
}
const counts = { [id(20)]: 22, [id(21)]: 16, [id(22)]: 6 }
const baselines = [{ id: id(30), scope_id: hub, source: 'reported', method: 'CCL-3DSGG', run_id: null, checkpoint_rule: 'final', code: 'B-01', citation: 'Table 2', step: null, split: '', eval_set: 'val', metrics: { 'mRecall@50 triplet': 45.5, 'mRecall@100 triplet': 51.25, 'mRecall@20 triplet': 40.1 } }]
let spec = { spec: {}, version: null }
const job = { id: id(40), device_id: id(41), device: 'GPU 服务器', bot_id: bot, task_id: id(42), conversation_id: null, label: 'orient-cg 训练', command: 'python train.py', cwd: '/work', admin: false, status: 'running', exit_code: null, stopped_by: null,
  started_at: new Date(Date.now() - 36e5 * 5).toISOString(), due_at: null, ended_at: null, waking: false, report: null, epoch: 88, epochs: 100, variant_id: id(10), run_id: id(20), gpus: [1], gpu_name: 'RTX 3090', points: 0, analysing: false, trend: 'down', trend_metric: 'val/mRecall_at_50_triplet', best_step: 42, best_value: 66.93, after_best: 17 }
let grouped = false, printed = null
const writes = [], asked = []
const wobble = { level: 2, label: '较高' }
const story = { variant_id: id(11), run_id: id(21), step: 40, version: 1, hypothesis: '接触能分开站立和靠近', gaps: [], analysis: '【设计】在关系分支加接触和朝向，让模型看到几何而不是只靠类别。\n【优点】\n- 站立和靠近分得更开。来源（已验证）：接触特征进入门控。依据：打乱接触后掉 3.1。\n【缺点】\n- 左右没有变好。来源（推测）：朝向和已有特征重复 <img src=x>。\n【梯度与模块】\n- 关系编码器 80% 的梯度来自几何重建。\n【还不知道】换种子是否成立。\n【下一步】把几何重建权重降到 0.05。', decision: { do: 'retest', why: '只有一个种子' }, late: false, verdict: '部分符合预期', missing: ['analysis'],
  expect: [{ key: 'val/mRecall_at_50_triplet', metric: 'val/mRecall_at_50_triplet', dir: 'up', role: 'main', why: '主要看它 <img src=x>', against: 'parent', value: 67.1, moved: { delta: 1.2, ...wobble }, state: 'met' },
    { key: 'val/tail', metric: 'val/3d_tail_mean_Acc_at_1', min: 40, role: 'target', project: true, against: 'parent', value: 38.9, moved: null, state: 'missed' },
    { key: 'probe/contact/shuffle/mR_50', metric: 'probe/contact/shuffle/mR_50', dir: 'up', role: 'locate', against: 'B-02', value: 0.2, moved: { delta: 0.1, level: 0, label: '持平' }, state: 'unclear' }],
  probes: [{ name: 'contact', kind: 'ablate', step: 40, columns: ['how', 'metric', 'normal', 'disturbed', 'drop', 'spread'], rows: [['shuffle', 'mR_50', 67.1, 66.9, 0.2, 0.1]], before: [], meta: { note: '' } },
    { name: 'contact', kind: 'groups', step: 40, columns: ['group', 'mean', 'n'], rows: [['touching <img src=x>', 0.8, 90]], before: [['touching <img src=x>', 0.5, 90]], meta: {} }],
  core: [{ name: 'EdgeGate.forward', what: '用接触特征做门控', file: 'model.py', line: 12, compared: true, lines: [[' ', 'def forward(self, x):'], ['-', '    return x'], ['+', '    return x * self.gate(x) # <img src=x>']] }] }
const types = { js: 'application/javascript', css: 'text/css', html: 'text/html; charset=utf-8' }
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  const context = await browser.newContext({ offline: true, serviceWorkers: 'block', viewport: { width: 1500, height: 960 }, acceptDownloads: true })
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin })
  const page = await context.newPage(), errors = []
  page.setDefaultTimeout(8000)
  page.on('pageerror', e => errors.push(e.message))
  await page.addInitScript(() => {
    localStorage.setItem('mantle.board.page', 'board')
    localStorage.setItem('mwb.lay13.research', JSON.stringify({ root: { t: 'split', id: 'split', dir: 'row', r: .4, a: { t: 'grp', id: 'left', tabs: ['queue', 'base', 'bots'], act: 'queue' }, b: { t: 'grp', id: 'right', tabs: ['exp', 'exprec'], act: 'exp' } }, name: '自定义' }))
    localStorage.setItem('mwb.asst', 'false')
  })
  await page.route('**/*', async route => {
    const req = route.request(), u = new URL(req.url()), p = u.pathname, name = p === '/' ? 'index.html' : p.replace('/studio/', '')
    const reply = (json, status = 200) => route.fulfill({ json, status })
    if (u.origin !== origin) return route.abort()
    if (/\.(js|css|html)$/.test(name) && existsSync(new URL(name, dist))) return route.fulfill({ body: readFileSync(new URL(name, dist)), contentType: types[name.split('.').at(-1)], headers: p === '/' ? { 'content-security-policy': "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'" } : {} })
    if (p === '/v1/auth/session') return reply({ user_id: owner, csrf_token: 'fixture' })
    if (p === '/v1/me') return reply({ username: 'fixture' })
    if (p === '/v1/bots') return reply([{ id: bot, name: '实验员', slug: 'runner', status: 'active', projects: [hub], runtime: { kind: 'native' } }])
    if (p === '/v1/workspaces/bootstrap') return reply(workspaces)
    if (p === '/v1/scopes') return reply({ items: [{ id: hub, kind: 'project', parent_id: parent, owner_kind: 'user', owner_id: owner, status: 'active', title: '场景图' }], next_cursor: null })
    if (p === '/v1/notifications') return reply({ items: [] })
    if (p === '/v1/daily/calendar') return reply({ events: [], marks: [] })
    if (p === '/v1/duties') return reply({})
    if (p === '/v1/research/ideas') return reply([idea])
    if (p === '/v1/research/runs/curves') {
      const ids = u.searchParams.getAll('run_id'); asked.push(ids.length); assert.ok(ids.length <= 50)
      return reply(ids.filter(r => counts[r]).map(r => ({ run_id: r, series: keys.map(key => ({ key, steps: steps(counts[r]), values: steps(counts[r]).map(s => value(key, [20, 21, 22].findIndex(n => id(n) === r), s)) })) })))
    }
    if (p === '/v1/research/runs') return reply(u.searchParams.getAll('variant_id').flatMap(v => runs[v] || []))
    if (p === '/v1/research/queue') return reply({ scope_id: hub, revision: 1, running: [], queued: [], recent: [] })
    if (p === '/v1/research/baselines') return reply(baselines)
    if (p === '/v1/research/scoring' && grouped) return reply({ version: 1, score: { order: ['triplet'], tables: [{ name: 'Triplet', parts: [{ name: 'Triplet', rows: [{ key: 'mRecall@K triplet', label: 'mA' }] }] }] } })
    if (p === '/v1/research/exports/table') {
      const { rows, metrics } = req.postDataJSON().spec; printed = rows
      return reply({ text: 'table', warnings: [], cells: rows.flatMap((_, row) => metrics.map((_, col) => ({ row, col, value: 40 + row + col }))) })
    }
    if (p === '/v1/research/record-template') {
      if (req.method() === 'PUT') { const b = req.postDataJSON(); writes.push(['spec', b]); spec = { spec: b.spec, version: 1 } }
      return reply(spec)
    }
    if (p === '/v1/research/stop-rules' && req.method() === 'POST') { const b = req.postDataJSON(); writes.push(['rule', b]); return reply({ id: id(50), scope_id: hub, code: 'R1', rule: b.rule, applies_to: b.applies_to, enabled: b.enabled, version: 1, doc_id: null, updated_at: null }, 201) }
    if (/^\/v1\/research\/variants\/[^/]+\/story$/.test(p)) return reply(p.includes(id(11)) ? story : { ...story, run_id: null, decision: null, expect: [], probes: [], core: [], hypothesis: '', missing: ['expect', 'core', 'probe', 'analysis', 'decision'] })
    if (p === '/v1/background') return reply([job])
    if (p === '/v1/background/' + job.id + '/stop') { writes.push(['stop', u.search]); Object.assign(job, { stopped_by: 'user', analysing: true }); return reply(job) }
    const m = /^\/v1\/experiments\/([^/]+)(\/\w+)?$/.exec(p), r = m && [20, 21, 22].findIndex(n => id(n) === m[1])
    if (m && !m[2]) return reply({ id: m[1], project: 'hub', name: 'x', status: 'running', config: { seed: 7 }, summary: {}, created_at: job.started_at, updated_at: job.started_at, finished_at: null })
    if (m?.[2] === '/metrics') return reply(keys.map(key => ({ key, points: counts[m[1]], last_step: 4 * counts[m[1]], last_value: value(key, r, 4 * counts[m[1]]) })))
    return reply([])
  })
  const shot = (name, what = page) => shots ? what.screenshot({ path: `${shots}/lab-${name}.png` }) : null
  await page.goto(origin + '/', { waitUntil: 'networkidle' })

  // A project without a board still shows all its metrics as pictures.
  const board = page.locator('[data-live-board]')
  await board.getByRole('button', { name: '看全部指标' }).click()
  const win = page.locator('.labwin')
  await win.locator('.labchip[aria-pressed=true]').nth(2).waitFor()
  await page.waitForFunction(n => document.querySelectorAll('.labwin .labtile polyline').length >= n, keys.length)
  assert.equal(await win.locator('.labtile svg').count(), keys.length)
  assert.equal(await win.locator('.labchip[aria-pressed=true]').count(), 3)
  assert.doesNotMatch(await win.innerText(), /_at_/)
  await win.locator('.labchip', { hasText: 'B-01' }).click()
  assert.equal(await win.locator('.labtile .ref').count(), 3)  // The paper wrote its three names another way.
  // One metric in full, with what every run reached; a click on a tile changes it.
  const big = win.locator('.labbig')
  await win.locator('.labtile[data-lab-focus="val/acc_obj"]').click()
  assert.match(await big.innerText(), /acc obj[\s\S]*最好[\s\S]*最新[\s\S]*orient-cg[\s\S]*第 \d+ 轮/)
  assert.equal(await win.locator('.labtile[aria-pressed=true]').getAttribute('data-lab-focus'), 'val/acc_obj')
  // No line leaves the frame: what is left out of the late part is not drawn.
  const outside = () => big.locator('svg').evaluate(svg => { const [, , , h] = svg.getAttribute('viewBox').split(' ').map(Number); return [...svg.querySelectorAll('polyline')].flatMap(p => p.getAttribute('points').split(' ').map(q => +q.split(',')[1])).filter(y => y < 9 || y > h - 25).length })
  assert.equal(await outside(), 0)
  await shot('all')
  // On a full screen everything is in view at once.
  await page.setViewportSize({ width: 1915, height: 950 })
  await win.evaluate(e => { e.dataset.was = e.style.cssText; Object.assign(e.style, { left: '8px', top: '8px', width: '1899px', height: '934px', maxWidth: 'none', maxHeight: 'none' }) })
  await win.locator('.labwall.two').waitFor()
  await page.waitForTimeout(200)
  await shot('all-full')
  const spans = await win.locator('.labbody').evaluate(e => [e.scrollHeight, e.clientHeight, e.querySelector('.labtop').offsetHeight])
  assert.ok(spans[0] <= spans[1] + 2 && spans[2] < 90, 'one screen: ' + spans)
  await win.evaluate(e => { e.style.cssText = e.dataset.was })
  await page.setViewportSize({ width: 1500, height: 960 })
  await big.locator('svg').hover()
  assert.match(await page.locator('.bdtip').innerText(), /步数 \d+[\s\S]*rep-lr1e4/)
  await win.locator('[data-lab-q]').fill('acc')
  assert.equal(await win.locator('.labtile').count(), 1)
  assert.equal(await win.locator('[data-lab-q]').evaluate(e => e === document.activeElement), true)
  await win.locator('[data-lab-q]').fill('')
  await win.getByRole('button', { name: '逐张大图' }).click()
  assert.equal(await win.locator('.labgrid figure svg').count(), keys.length)
  assert.match(await win.locator('.labgrid figure').first().innerText(), /最好 .*第 \d+ 轮/)
  await win.getByRole('button', { name: '一屏看完' }).click()
  const [picture] = await Promise.all([page.waitForEvent('download'), win.getByRole('button', { name: '导出图片' }).click()])
  assert.equal(picture.suggestedFilename(), '全部指标.png')
  const file = readFileSync(await picture.path())
  assert.ok(file.subarray(1, 4).toString() === 'PNG' && file.length > 50000)
  if (shots) await picture.saveAs(`${shots}/lab-export-all.png`)

  // Two runs, each at an epoch of its own.
  await win.getByRole('button', { name: '两两对比' }).click()
  await win.locator('[data-lab-of=a]').selectOption('r:' + id(21))
  await win.locator('[data-lab-of=b]').selectOption('r:' + id(20))
  await win.locator('[data-lab-at=a]').selectOption('40')
  await win.locator('[data-lab-at=b]').selectOption('60')
  const key = 'val/mRecall_at_50_triplet', four = v => String(Number(v.toPrecision(4))), tests = keys.length - 1
  const x = value(key, 1, 40), y = value(key, 0, 60), signed = v => (v > 0 ? '+' : '') + v.toFixed(2)
  // The picture first: how many went which way, by how much, coloured in steps.
  const steps9 = await win.locator('.labladder button').evaluateAll(all => all.map(b => [b.dataset.labLv, +b.querySelector('b').textContent, b.className]))
  // Metrics of less weight are folded away and say so, instead of tipping the balance.
  const less = win.locator('.labmapbox .labminor')
  assert.match(await less.locator('summary').innerText(), /^次要指标 1 项/)
  assert.equal(steps9.reduce((n, [, m]) => n + m, 0), tests - 1)
  assert.match(await win.locator('.labsay').innerText(), /次要的 1 项没有算进来/)
  assert.deepEqual(steps9.map(([lv]) => +lv), steps9.map(([lv]) => +lv).sort((p, q) => p - q))
  assert.match(await win.locator('.labsay').innerText(), /\d+ 项变好、\d+ 项变差、\d+ 项持平/)
  const cell = win.locator(`.labmap [data-lab-focus="${key}"]`)
  // Its own ruler: what this metric usually moves between two evaluations, over the runs on screen.
  const moves = [20, 21, 22].flatMap((n, r) => { const at = steps(counts[id(n)]), late = at.filter(s => s >= at[0] + .4 * (at.at(-1) - at[0])).map(s => value(key, r, s)); return late.slice(1).map((v, i) => Math.abs(v - late[i])) }).sort((p, q) => p - q), mid = moves.length >> 1
  const unit = 1.4826 * (moves.length % 2 ? moves[mid] : (moves[mid - 1] + moves[mid]) / 2), times = Math.abs(x - y) / unit
  const rel = x - y, level = [1, 2, 3, 5].filter(t => times >= t).length
  assert.match(await cell.getAttribute('title'), new RegExp(`是 ${times.toFixed(1)} 倍`))
  assert.match(await cell.innerText(), new RegExp(signed(x - y).replace(/[+.]/g, '\\$&')))
  assert.ok((await cell.getAttribute('class')).includes(level ? (rel > 0 ? 'lvp' : 'lvm') + level : 'lv0'))
  assert.equal(await win.locator('.labmap [data-lab-focus]').count(), tests)
  assert.ok(await win.locator('.labmove').count() >= 5)
  // What belongs together stands together, and nothing is left out.
  const blocksIn = where => win.locator(where).evaluateAll(all => Object.fromEntries(all.map(b => [b.querySelector('h5').firstChild.textContent, [...b.querySelectorAll(':scope > div')].map(d => d.querySelector('span').firstChild.textContent + ':' + d.querySelectorAll('.lvb').length)])))
  const blocks = await blocksIn('.labmapbox > .labmap > section')
  assert.deepEqual(blocks.triplet, ['mRecall triplet:4', 'mRecall ng triplet:3', 'Recall ng triplet:3', 'Recall triplet:3'])
  assert.deepEqual(blocks.Cls, ['Cls w:1', 'Cls w mean:1', 'Cls wo:1'])
  // Alone in its kind once its look-alike is folded away, so it stands with the other single ones.
  assert.ok(blocks['其他'].includes('zero-shot recall:1'), JSON.stringify(blocks))
  assert.deepEqual(await blocksIn('.labminor .labmap > section'), { 'zero-shot': ['non-zero-shot recall:1'] })
  assert.match(await win.locator('.labcount').innerText(), new RegExp(`全部 ${tests} 项指标`))
  assert.match(await win.locator('.labapart').innerText(), /不是同一轮（第 40 轮，第 60 轮）/)
  await shot('pair')
  // One step of the ladder at a time.
  const [lv, many] = steps9[0]
  await win.locator(`.labladder [data-lab-lv="${lv}"]`).click()
  assert.equal(await win.locator('.labmapbox > .labmap [data-lab-focus]').count(), many)
  await win.getByRole('button', { name: '看全部', exact: true }).click()
  // A click on a metric shows its curves with both epochs marked.
  await win.locator('.labmap [data-lab-focus="val/acc_obj"]').click()
  assert.equal(await win.locator('.labfocus').getAttribute('data-fig'), 'acc obj')
  assert.equal(await win.locator('.labfocus circle').count(), 2)
  // The table is for looking things up.
  await win.getByRole('button', { name: '明细表' }).click()
  const row = win.locator(`tr[data-lab-focus="${key}"]`)
  assert.deepEqual((await row.locator('td.num').allInnerTexts()).slice(0, 2), [four(x), four(y)])
  assert.equal(await win.locator('tr[data-lab-focus]').count(), keys.length)
  await shot('table')
  await win.getByRole('button', { name: '改看同一轮' }).click()
  assert.equal(await win.locator('[data-lab-at=a]').inputValue(), '64')
  assert.equal(await win.locator('[data-lab-at=b]').inputValue(), '64')
  await win.getByRole('button', { name: '按倍数排' }).click()
  await win.getByRole('button', { name: '交换 A 和 B' }).click()
  assert.equal(await win.locator('[data-lab-of=b]').inputValue(), 'r:' + id(21))
  await win.locator('[data-lab-of=a]').selectOption('b:' + id(30))
  assert.match(await win.locator(`tr[data-lab-focus="mRecall@50 triplet"],tr[data-lab-focus="${key}"]`).innerText(), /45\.5/)
  await win.locator('[data-lab-of=a]').selectOption('r:' + id(20))
  await win.getByRole('button', { name: '复制', exact: true }).click()
  assert.match(await page.evaluate(() => navigator.clipboard.readText()), /指标\tA rep-lr1e4\tB orient-cg/)
  const [table] = await Promise.all([page.waitForEvent('download'), win.getByRole('button', { name: '导出图片' }).click()])
  if (shots) await table.saveAs(`${shots}/lab-export-pair.png`)
  await win.getByRole('button', { name: '曲线', exact: true }).click()
  assert.equal(await win.locator('.labgrid figure').count(), keys.length)
  await shot('lines')
  await win.press('Escape')
  await win.waitFor({ state: 'detached' })

  // The queue says what the curve does, and a training can be stopped to be analysed.
  const queue = page.locator('[data-live-queue]')
  assert.match(await queue.innerText(), /验证指标在变差 · 第 42 轮最佳，之后 17 次没有超过/)
  await shot('queue', queue)
  await queue.getByRole('button', { name: '停止并分析' }).click()
  const asking = page.locator('#uiask')
  assert.match(await asking.innerText(), /停止「orient-cg 训练」并分析？[\s\S]*第 42 轮最佳，之后 17 次验证没有超过[\s\S]*实验员 对比上一版/)
  await page.waitForTimeout(shots ? 300 : 0)
  await shot('ask')
  await page.keyboard.press('Escape')
  await asking.waitFor({ state: 'detached' })
  assert.equal(writes.length, 0)
  await queue.getByRole('button', { name: '停止并分析' }).click()
  await asking.getByRole('button', { name: '停止并分析' }).click()
  await queue.getByRole('button', { name: '立即停止' }).waitFor()
  assert.deepEqual(writes.shift(), ['stop', '?analyse=true'])
  assert.equal(await queue.getByRole('button', { name: '停止并分析' }).count(), 0)

  // The page of a run is filled in from what Mantle knows.
  await queue.getByRole('button', { name: '记录' }).click()
  await page.locator('[data-research-variant="' + id(11) + '"]').first().click()
  const rp = page.locator('[data-run-page]')
  await rp.locator('.rpmap:not(details *)').waitFor()
  const text = await rp.innerText()
  for (const said of [/运行中 第 64\/100 轮/, /最佳 \d+\.\d+ 第 \d+ 轮/, /用时 5 小时/, /全部指标比 rep-lr1e4\s*\d+ 升\s*\d+ 降\s*\d+ 持平\s*第 28–64 轮 10 次平均/]) assert.match(text, said)
  await shot('record')
  // Every metric is in one picture with how much it moved, and a click shows its curve.
  const cells = rp.locator('.rpmap [data-lab-focus]')
  await page.waitForTimeout(shots ? 2500 : 0)
  assert.equal(await cells.count(), keys.length - 1)
  assert.deepEqual(await cells.evaluateAll(all => all.filter(e => !/@?\d*[+-]?\d/.test(e.textContent) || e.scrollWidth > e.clientWidth + 1).map(e => e.textContent + e.scrollWidth)), [])
  await rp.locator('[data-lab-focus="val/Recall_at_50_object"]').click()
  assert.equal(await rp.locator('.rpmap:not(details *)').evaluate(e => e.offsetHeight < 700), true)
  assert.match(await rp.locator('[data-rp-curve]').innerText(), /Recall@50 object\s*[▲▼]?\s*[+-]?\d[\s\S]* → /)
  await page.waitForFunction(() => { const svg = document.querySelector('[data-rp-curve] + *').getBoundingClientRect(); return svg.top >= 0 && svg.bottom <= innerHeight })
  await shot('record-focus')
  assert.equal(await rp.locator('.labmap, .labtable, .labvs').count(), 0)
  await page.setViewportSize({ width: 1500, height: 2000 })
  await shot('record-whole')
  await page.setViewportSize({ width: 1500, height: 960 })
  // Each run has a slider of its own: any epoch of one against any epoch of the other.
  const ep = rp.locator('[data-lab-slide=a]'), key50 = 'val/mRecall_at_50_triplet', shownGap = () => rp.locator(`.rpmap [data-lab-focus="${key50}"]`).getAttribute('title')
  const four2 = v => String(Number(v.toPrecision(4))), says = (m, u) => `：${four2(value(key50, 0, u))} → ${four2(value(key50, 1, m))}，`
  const lanes = async () => (await rp.locator('.labslide b').allInnerTexts()).map(x => Number(/\d+/.exec(x)[0]))
  await ep.evaluate(e => { window.kept = e })
  await ep.scrollIntoViewIfNeeded()
  const drag = async (slider, ...parts) => {
    const grip = await slider.boundingBox()
    await page.mouse.move(grip.x + grip.width * parts[0], grip.y + grip.height / 2)
    await page.mouse.down()
    for (const part of parts) await page.mouse.move(grip.x + grip.width * part, grip.y + grip.height / 2)
    await page.waitForTimeout(80)
    await page.mouse.up()
  }
  await drag(ep, .5, .45, .4, .3)
  // Dragging goes on: the slider is the same element although everything around it changed.
  assert.equal(await ep.evaluate(e => e === window.kept && e.isConnected), true)
  const [m0, u0] = await lanes()
  // Out of the average the other run stands at its own best.
  assert.equal(await rp.locator('[data-lab-go=b]', { hasText: '最佳' }).getAttribute('aria-pressed'), 'true')
  assert.notEqual(u0, m0)
  await drag(rp.locator('[data-lab-slide=b]'), .5, .8, .9)
  const [m1, u1] = await lanes()
  assert.equal(m1, m0)
  assert.ok(u1 > 64, 'the other run may stand where this one has not been yet: ' + u1)
  assert.ok((await shownGap()).includes(says(m1, u1)))
  assert.match(await rp.locator('.rplanes').innerText(), /两边不是同一轮/)
  await ep.press('ArrowRight')
  await page.waitForFunction(n => document.querySelector('[data-run-page] .labslide b').textContent.includes(`第 ${n} 轮`), m1 + 4)
  assert.deepEqual(await lanes(), [m1 + 4, u1])
  await shot('slider')
  // Best is by the main metric, as the line above says it.
  const said = Number(/最佳 [\d.]+ 第 (\d+) 轮/.exec(await rp.locator('.rpfacts').innerText())[1])
  await rp.locator('[data-lab-go=a]', { hasText: '最佳' }).click()
  assert.deepEqual(await lanes(), [said, u1])
  await rp.getByRole('button', { name: '各自最佳' }).click()
  const [mb, ub] = await lanes()
  assert.ok(mb === said && ub !== said && (await shownGap()).includes(says(mb, ub)))
  // Tied together the other one follows.
  await rp.getByLabel('两边一起滑').check()
  assert.deepEqual(await lanes(), [said, said])
  await ep.press('ArrowLeft')
  await page.waitForFunction(n => [...document.querySelectorAll('[data-run-page] .labslide b')].every(b => b.textContent.includes(`第 ${n} 轮`)), said - 4)
  await rp.getByLabel('两边一起滑').uncheck()
  await rp.getByRole('button', { name: '同轮平均' }).click()
  assert.match(await rp.innerText(), /第 28–64 轮 10 次平均/)
  // What was expected before it ran stands next to what came of it (0025).
  const xp = rp.locator('.rpstory')
  assert.match(await xp.innerText(), /预期与实际\s*符合 1\s*不符 1\s*看不出 1\s*补实验再定/)
  const lines = (await xp.locator('li').allInnerTexts()).map(t => t.replace(/\s+/g, ' '))
  assert.match(lines[0], /符合 mRecall@50 triplet 主指标 变好 67\.1 \+1\.2/)
  assert.match(lines[1], /不符 3d tail mean Acc@1 项目要求 ≥ 40 38\.9/)
  assert.match(lines[2], /看不出 contact：互相打乱后 mR@50 掉多少 定位 变好 0\.2 \+0\.1 ?比 B-02/)
  assert.match(await xp.innerText(), /还缺：分析/)
  assert.equal(await xp.evaluate(e => e.offsetHeight < 240 && e.scrollWidth <= e.clientWidth + 1), true)
  // Why it came out like that: each point with its source and how sure that is (0025 §5.1).
  const why = rp.locator('.why')
  assert.deepEqual(await why.locator('h4').allInnerTexts(), ['设计', '优点', '缺点', '梯度与模块', '还不知道', '下一步'])
  assert.match((await why.locator('.whyside.good li').innerText()).replace(/\s+/g, ' '), /站立和靠近分得更开。 来源 接触特征进入门控。 已验证 依据 打乱接触后掉 3\.1。/)
  assert.equal(await why.locator('.whyside.bad [data-sure="推测"]').count(), 1)
  assert.equal(await why.evaluate(e => e.scrollWidth <= e.clientWidth + 1), true)
  await shot('why', why)
  await rp.getByRole('button', { name: '专项检测' }).click()
  assert.match(await rp.locator('.rpprobe').first().innerText(), /contact · 拿掉新输入[\s\S]*提升来自别处[\s\S]*互相打乱/)
  assert.match(await rp.locator('.rpprobe').nth(1).innerText(), /0\.8 上一版 0\.5/)
  await shot('probes')
  await rp.getByRole('button', { name: '核心代码' }).click()
  assert.match(await rp.locator('.rpcore').innerText(), /EdgeGate\.forward\s+model\.py:12，和上一版对照[\s\S]*用接触特征做门控/)
  assert.deepEqual([await rp.locator('.rpcore ins').count(), await rp.locator('.rpcore del').count()], [1, 1])
  await shot('core')
  await rp.getByRole('button', { name: '假设与决定', exact: true }).click()
  assert.match(await rp.locator('.rpsaid').last().innerText(), /补实验再定：只有一个种子/)
  await rp.getByRole('button', { name: '假设与决定', exact: true }).click()
  assert.equal(await rp.locator('img').count(), 0)
  // Each variant in the list says where it stands.
  assert.match(await page.locator(`.xlr[data-research-variant="${id(11)}"] .xlrm`).innerText(), /\d+\.\d+\s*▲?\s*[+-]?\d/)
  assert.equal(await page.locator('.xlr').evaluateAll(all => all.every(e => e.scrollWidth <= e.clientWidth + 1 && e.offsetHeight < 48)), true)
  await rp.getByRole('button', { name: '参数与代码' }).click()
  await rp.locator('.rpparam').waitFor()
  assert.match(await rp.innerText(), /看朝向是否独立于接触几何[\s\S]*GPU 服务器[\s\S]*和 rep-lr1e4 有 4 处不同[\s\S]*debug\.contact_geom[\s\S]*有未提交改动/)
  await rp.locator('[data-rp-fold=ckpt] summary').click()
  await rp.getByText('/work/ckpt/best.pt').waitFor()
  const diff = await rp.locator('.rpparam tr.rpdiff th').allInnerTexts()
  assert.deepEqual(diff.sort(), ['CUDA_VISIBLE_DEVICES', 'debug.contact_geom', 'debug.orient_geom', 'exp'])
  assert.doesNotMatch(await rp.innerText(), /REG_WHY|logs\//)
  await shot('setup')
  await rp.getByRole('button', { name: '参数与代码' }).click()
  assert.equal(await rp.locator('.rpparam').count(), 0)
  assert.equal(await rp.evaluate(e => e.scrollWidth <= e.clientWidth + 1), true)
  // Full width: the picture on the left, the curve beside it, nothing left empty on the right.
  await page.setViewportSize({ width: 2200, height: 1100 })
  await rp.locator('.rpduo.two').waitFor()
  await shot('record-full')
  assert.equal(await rp.evaluate(e => { const [map, curve] = [...e.querySelector('.rpduo').children].map(x => x.getBoundingClientRect()), all = e.closest('[data-live-archive]').parentElement.getBoundingClientRect(); return curve.left > map.right && all.right - curve.right < 60 }), true)
  await page.setViewportSize({ width: 1500, height: 960 })
  await rp.locator('.rpduo:not(.two)').waitFor()
  // Everything else is in its own window, at the epochs both runs were evaluated at.
  await rp.getByRole('button', { name: '更细的对比' }).click()
  await win.locator('.labmap').first().waitFor()
  assert.deepEqual([await win.locator('[data-lab-of=a]').inputValue(), await win.locator('[data-lab-of=b]').inputValue()], ['r:' + id(21), 'r:' + id(20)])
  assert.match(await win.locator('[data-lab-at=a] option:checked').innerText(), /同轮平均（第 28–64 轮 10 次平均）/)
  assert.match(await win.innerText(), /项变好[\s\S]*变好最多/)
  await win.getByRole('button', { name: '曲线', exact: true }).click()
  assert.equal(await win.locator('.labgrid figure').count(), keys.length)
  await win.getByRole('button', { name: '涨跌图' }).click()
  // Each side has a slider; tied together they stay at one epoch, apart each goes its own way.
  const slideTo = (name, n) => win.locator(`[data-lab-slide=${name}]`).evaluate((e, at) => { e.value = e.dataset.steps.split(',').indexOf(String(at)); e.dispatchEvent(new Event('input', { bubbles: true })) }, n)
  const at = name => win.locator(`[data-lab-at=${name}]`).inputValue()
  await win.getByLabel('两边一起滑').check()
  await slideTo('a', 20)
  await page.waitForFunction(() => document.querySelector('.labwin [data-lab-at=a]').value === '20')
  assert.equal(await at('b'), '20')
  await win.getByLabel('两边一起滑').uncheck()
  await slideTo('b', 60)
  await page.waitForFunction(() => document.querySelector('.labwin [data-lab-at=b]').value === '60')
  assert.equal(await at('a'), '20')
  assert.match(await win.locator('.labapart').innerText(), /不是同一轮（第 20 轮，第 60 轮）/)
  await win.locator('[data-lab-go=b]', { hasText: '最佳' }).click()
  assert.equal(await win.locator('[data-lab-go=b]', { hasText: '最佳' }).getAttribute('aria-pressed'), 'true')
  await shot('pair-slider')
  await win.getByLabel('两边一起滑').check()
  assert.equal(await at('b'), '20')
  await win.locator('[data-lab-at=a]').selectOption('shared')
  // Several evaluations together wobble less than one.
  await win.locator('[data-lab-at=a]').selectOption('mean')
  assert.match(await win.locator('[data-lab-at=a] option:checked').innerText(), /第 48–64 轮 5 次平均/)
  assert.equal(await win.locator('[data-lab-at=b]').inputValue(), 'best')
  await win.locator('[data-lab-at=a]').selectOption('best')
  // Compared with a baseline, at the same epoch, or with its own best.
  await win.locator('[data-lab-at=b]').selectOption('same')
  assert.equal(await win.locator('.labapart').count(), 0)
  await win.locator('[data-lab-of=b]').selectOption('b:' + id(30))
  assert.equal(await win.locator('.labmap .lvb:not(.none)').count(), 3)
  await win.locator('[data-lab-of=b]').selectOption('r:' + id(21))
  assert.equal(await win.locator('[data-lab-at=a]').inputValue(), 'last')
  await win.getByRole('button', { name: '关闭' }).click()
  assert.equal(await rp.locator('img').count(), 0)
  // The first version has nothing to be compared with: its own curve, and all of its metrics.
  await page.locator('[data-research-variant="' + id(10) + '"]').first().click()
  await rp.locator('svg[data-plot]').waitFor()
  assert.equal(await rp.locator('.rpmap:not(details *)').count(), 0)
  assert.match(await rp.innerText(), /验证指标在变差：第 42 轮最佳/)
  await shot('record-root')
  await rp.getByRole('button', { name: '看全部指标' }).click()
  await win.locator('.labtile').first().waitFor()
  assert.equal(await win.locator('.labchip[aria-pressed=true]').count(), 1)
  // The main metric is chosen where the metrics are, and kept with the project.
  await win.locator('[data-lab-main]').selectOption('val/Recall_at_50_object')
  await page.getByText('已设为主指标').waitFor()
  const [, saved] = writes.shift()
  assert.deepEqual([saved.create_only, saved.spec.primary, saved.spec.metrics], [true, 'val/Recall_at_50_object', [{ key: 'val/Recall_at_50_object', goal: 'max' }]])
  assert.match(await win.locator('.labbig').innerText(), /object[\s\S]*主指标/)
  await win.getByRole('button', { name: '关闭' }).click()

  // Baselines: one group of metrics at a time, and one column for one metric.
  await page.locator('[data-act=tab][data-p=base], [role=tab]:has-text("基线")').first().click()
  const base = page.locator('[data-live-baseline]')
  await base.locator('tbody tr').nth(1).waitFor()
  await base.locator('[name=family]').selectOption('mRecall@K triplet')
  assert.deepEqual((await base.locator('thead th').allInnerTexts()).filter(t => t.includes('@')), ['@20', '@50', '@100'])
  assert.match(await base.locator('tbody tr').first().innerText(), /B-01 CCL-3DSGG[\s\S]*论文报告/)
  assert.match(await base.locator('.bcard dl').first().innerText(), /45\.50/)
  await base.locator('.bcard .bfrom>summary').first().click()
  assert.match(await base.locator('.bcard').first().innerText(), /B-01[\s\S]*CCL-3DSGG[\s\S]*论文报告[\s\S]*Table 2/)
  await shot('baseline')
  assert.deepEqual(await base.locator('.tbl').evaluate(e => [...e.querySelectorAll('*')].filter(x => x.getBoundingClientRect().right > e.getBoundingClientRect().right + 1).slice(0, 4).map(x => x.outerHTML.slice(0, 200))), [])
  assert.equal(await base.locator('.tbl').evaluate(e => e.scrollWidth <= e.clientWidth + 1), true)
  await shot('baseline')
  await base.locator('tbody tr').first().getByRole('button', { name: '对比' }).click()
  assert.equal(await win.locator('[data-lab-of=a]').inputValue(), 'b:' + id(30))
  await win.getByRole('button', { name: '关闭' }).click()

  // Stopping what overfits is on without a rule, and can be changed or switched off.
  await page.locator('[role=tab]:has-text("实验队列")').first().click()
  await page.locator('[data-open-rules]').first().click()
  await page.locator('[data-rules-view=stop]').click()
  const stops = page.locator('[data-live-stops]')
  await stops.getByText('过拟合自动停 · 默认开').waitFor()
  await stops.getByRole('button', { name: '修改或关闭' }).click()
  assert.equal(await stops.locator('[name=metric]').inputValue(), 'primary')
  await stops.locator('[name=patience]').fill('8')
  await stops.locator('[name=then]').selectOption('tell')
  await shot('rule')
  await stops.getByRole('button', { name: '保存规则' }).click()
  await stops.getByText('之后 8 次验证更差且还在下降时提醒 Bot').waitFor()
  assert.deepEqual(writes.shift(), ['rule', { scope: hub, rule: { op: 'overfit', metric: 'primary', patience: 8, drop: 0, then: 'tell' }, applies_to: {}, enabled: true }])
  assert.equal(await stops.getByText('默认开').count(), 0)

  // Phone: nothing sticks out.
  await page.locator('[role=tab]:has-text("基线")').first().click()
  await page.locator('[data-lab-open=pair]').first().waitFor()
  await page.setViewportSize({ width: 390, height: 800 })
  await page.evaluate(() => document.querySelector('[data-lab-open=pair]').click())
  await win.locator('.labmap').first().waitFor()
  assert.equal(await win.evaluate(e => e.scrollWidth <= innerWidth), true)
  await shot('phone')
  await win.getByRole('button', { name: '全部指标' }).click()
  await win.locator('.labtile').first().waitFor()
  assert.equal(await win.locator('.lab').evaluate(e => e.scrollWidth <= e.clientWidth + 1 && e.querySelector('.labtiles').getBoundingClientRect().width <= innerWidth), true)
  await shot('phone-all')
  await win.getByRole('button', { name: '关闭' }).click()
  await page.setViewportSize({ width: 1500, height: 960 })
  await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; document.querySelector('[data-lab-open=all]').click() })
  await win.locator('figure svg').first().waitFor()
  await shot('dark')
  // With groups of metrics, the rows of the paper table are ticked in the table above it, which can be searched.
  grouped = true
  await page.evaluate(() => { document.documentElement.dataset.theme = 'light' })
  await page.reload({ waitUntil: 'networkidle' })
  await page.locator('[role=tab]:has-text("基线")').first().click()
  const names = () => printed.map(x => x.label), ticks = base.locator('[data-base-row]'), paper = base.locator('.bpaper')
  const until = async (n) => { for (let i = 0; i < 50 && printed?.length !== n; i++) await page.waitForTimeout(50); assert.equal(printed?.length, n, String(names())) }
  await paper.locator('svg[role=img]').waitFor()
  await until(2)
  assert.equal(await paper.locator('[data-paper-add]').count(), 0)
  assert.equal(await ticks.count(), 4)
  assert.equal(await base.locator('[data-base-row]:checked').count(), 2)
  const find = base.locator('[name=q]')
  await find.pressSequentially('orient-only')
  assert.equal(await find.evaluate(e => e === document.activeElement && e.value), 'orient-only')
  assert.equal(await ticks.count(), 2)
  const one = ticks.last(), had = await one.isChecked()
  await one.setChecked(!had)
  await until(had ? 1 : 3)
  assert.equal(names().includes('orient-only'), !had)
  await shot('paper', paper)
  if (had) { await one.check(); await until(2) }
  await paper.locator('[data-paper="cut:r:' + id(22) + '"]').click()
  await until(had ? 1 : 2)
  assert.equal(await one.isChecked(), false)
  await find.fill('nothing like it')
  await base.getByText('没有符合的实验').waitFor()
  assert.equal(await ticks.count(), 1)
  await find.fill('')
  assert.equal(await ticks.count(), 4)
  assert.deepEqual(errors, [])
  assert.equal(writes.length, 0)
} finally { await browser.close() }
