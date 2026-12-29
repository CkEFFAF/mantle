// Variants that are better on the whole stand out in the experiment records (0024 §3.2).
import assert from 'node:assert/strict'
import { readFileSync, existsSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const origin = 'https://mantle.invalid', dist = new URL('../dist/', import.meta.url), shots = process.env.SHOTS
const id = n => '12345678-0000-4000-8000-' + String(n).padStart(12, '0')
const owner = id(1), root = 'user:' + owner, parent = root + '/domain:research', hub = parent + '/project:hub', bot = id(2)
const workspaces = ['research', 'daily', 'learning'].map(key => ({ key, title: key, scope_id: root + '/domain:' + key, hub_id: root + '/domain:' + key + '/project:hub', group_id: null, bot_ids: key === 'research' ? [bot] : [], created: [] }))
const variant = (n, slug, title, up, more) => ({ id: id(n), idea_id: id(4), parent_id: up, slug, title, status: 'running', code_refs: [], change_summary: '只改几何特征', result_summary: '', ...more })
const variants = [variant(10, 'rep-lr1e4', '对照组', null), variant(11, 'orient-cg', '好坏各半', id(10)), variant(12, 'orient-only', '只加朝向 <img src=x>', id(10)), variant(14, 'worse', '更差', id(10)), variant(15, 'short', '只验证了两次', id(10)), variant(17, 'orient-only-s7', '同配置换种子', id(12))]
const other = [variant(13, 'prior-v2', '没有登记上一版', null, { idea_id: id(5) }), variant(16, 'on-orient', '在别的想法的变体上改', id(12), { idea_id: id(5) }), variant(18, 'on-orient-s7', '同上，种子 7', id(12), { idea_id: id(5) })]
const idea = { id: id(4), scope_id: hub, title: '显式几何边特征', slug: 'geom', status: 'active', tags: [], variants, origin: '几何线索能否补上谓词错误' }
const second = { ...idea, id: id(5), slug: 'prior-adj', title: '先验校正改进版', variants: other }
// More background jobs than are read at once, listed before the control: the marks must not need a click on it.
const jobs = { ...idea, id: id(6), slug: 'jobs', title: '后台任务', origin: '', variants: Array.from({ length: 130 }, (_, i) => variant(1000 + i, 'job-' + i, '任务', null, { idea_id: id(6) })) }
const cmd = (gpu, exp, more) => `cd /work && REG_WHY="说明 && 文字" CUDA_VISIBLE_DEVICES=${gpu} python -u tools/train.py --exp ${exp} --epochs=100 --amp --set train.lr=0.0001 data.k=5${more} > logs/${exp}.log 2>&1`
const run = (n, v, command, more = {}) => ({ experiment_id: id(n), variant_id: id(v), queue_item_id: null, launched_by: { kind: 'bot' }, end_reason: null, end_note: '', outcome: null, outcome_note: '', stop_rule_id: null, updated_at: '2026-12-26T08:00:00Z',
  snapshot: { command, host: 'GPU 服务器', gpus: [n % 2], gpu_name: 'RTX 3090', config: { epochs: 100 }, git: { commit: 'a'.repeat(40), branch: 'main', dirty: true, changed: ['x.py'] }, checkpoints: [{ path: '/work/ckpt/best.pt', step: 42, kind: 'best_val' }], note: '看朝向是否独立于接触几何。' }, ...more })
const runs = Object.fromEntries([10, 11, 12, 13, 14, 15, 16, 17, 18].map(v => [id(v), [run(v + 10, v, cmd(0, 'x', ''), { end_reason: 'finished' })]]))
// The newest run of the best one has no metrics yet: the one before it counts.
runs[id(13)].unshift(run(33, 13, cmd(0, 'x', '')))
const kinds = ['triplet', 'predicate', 'object', 'ng_triplet', 'ng_predicate', 'head', 'body', 'tail'], more = ['val/Cls_w_at_20', 'val/Cls_wo_at_20', 'val/Cls_w_mean_at_20', 'val/non-zero-shot_recall_at_50', 'val/zero-shot_recall_at_50', 'val/mRecallA_at_10_triplet']
const keys = [...['mRecall', 'Recall'].flatMap(m => kinds.flatMap(k => [20, 50, 100].map(n => `val/${m}_at_${n}_${k}`))), 'val/acc_obj', ...more, 'train/loss']
const steps = n => Array.from({ length: n }, (_, i) => 4 + i * 4)
const gain = { 20: () => 0, 21: i => i % 2 ? 2 : -2, 22: () => 2, 23: i => i % 4 ? 3 : -1, 24: () => -2, 25: () => 5, 26: () => 2, 27: () => 3, 28: () => 2 }
const value = (key, n, s) => {
  if (key === 'train/loss') return 1
  const i = keys.indexOf(key), main = key === 'val/mRecall_at_50_triplet'
  return +(40 + i * .3 + Math.sin(s * 1.7 + i) * .3 + (main && n === 21 ? 2 : main && n === 23 ? 3 : gain[n](i))).toFixed(4)
}
const counts = { [id(20)]: 22, [id(21)]: 16, [id(22)]: 16, [id(23)]: 8, [id(24)]: 16, [id(25)]: 2, [id(26)]: 16, [id(27)]: 16, [id(28)]: 16, [id(33)]: 0 }
const baselines = [{ id: id(30), scope_id: hub, source: 'reported', method: 'CCL-3DSGG', run_id: null, checkpoint_rule: 'final', code: 'B-01', citation: 'Table 2', step: null, split: '', eval_set: 'val', metrics: { 'mRecall@50 triplet': 45.5, 'mRecall@100 triplet': 51.25, 'mRecall@20 triplet': 40.1 } }]
let common = { score: null, version: null }
let spec = { spec: { primary: 'val/mRecall_at_50_triplet' }, version: 1 }
const job = { id: id(40), device_id: id(41), device: 'GPU 服务器', bot_id: bot, task_id: id(42), conversation_id: null, label: 'orient-cg 训练', command: 'python train.py', cwd: '/work', admin: false, status: 'running', exit_code: null, stopped_by: null,
  started_at: new Date(Date.now() - 36e5 * 5).toISOString(), due_at: null, ended_at: null, waking: false, report: null, epoch: 88, epochs: 100, variant_id: id(10), run_id: id(20), gpus: [1], gpu_name: 'RTX 3090', points: 0, analysing: false, trend: 'down', trend_metric: 'val/mRecall_at_50_triplet', best_step: 42, best_value: 66.93, after_best: 17 }
const writes = [], asked = [], listed = []
const wobble = { level: 2, label: '较高' }
const story = { variant_id: id(11), run_id: id(21), step: 40, version: 1, hypothesis: '接触能分开站立和靠近', analysis: '', decision: { do: 'retest', why: '只有一个种子' }, late: false, verdict: '部分符合预期', missing: ['analysis'],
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
    localStorage.setItem('mwb.lay13.research', JSON.stringify({ root: { t: 'split', id: 'split', dir: 'row', r: .4, a: { t: 'grp', id: 'left', tabs: ['queue', 'base', 'bots'], act: 'queue' }, b: { t: 'grp', id: 'right', tabs: ['exprec', 'exp'], act: 'exprec' } }, name: '自定义' }))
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
    if (p === '/v1/research/ideas') return reply([jobs, idea, second])
    if (p === '/v1/research/runs/curves') {
      const ids = u.searchParams.getAll('run_id'); asked.push(ids.length); assert.ok(ids.length <= 50)
      return reply(ids.filter(r => counts[r]).map(r => ({ run_id: r, series: keys.map(key => ({ key, steps: steps(counts[r]), values: steps(counts[r]).map(s => value(key, Number(r.slice(-12)), s)) })) })))
    }
    if (p === '/v1/research/runs') listed.push(u.searchParams.getAll('variant_id').length)
    if (p === '/v1/research/runs') return reply(u.searchParams.getAll('variant_id').flatMap(v => runs[v] || []))
    if (p === '/v1/research/queue') return reply({ scope_id: hub, revision: 1, running: [], queued: [], recent: [] })
    if (p === '/v1/research/baselines') return reply(baselines)
    if (p === '/v1/research/exports/table') return reply({ text: 'table', warnings: [] })
    if (p === '/v1/research/results') {
      const row = (n, step, v) => ({ run_id: id(n), key: u.searchParams.get('key'), kind: 'table', at: { step }, payload: { columns: ['part', 'value', 'n'], rows: [['big', 50, 300], ['rare <b>', v, 1]], meta: { total: 12 } } })
      assert.equal(u.searchParams.get('key'), 'parts/val/mRecall_at_50_tail')
      return reply([row(22, 4, 0), row(22, 8, 100), row(22, 12, 0), row(24, 4, 0), row(24, 8, 0)].filter(x => u.searchParams.getAll('run_id').includes(x.run_id)))
    }
    if (p === '/v1/research/metric-names') return reply([...keys, 'epoch', 'probe/x/y', 'val/bleu_at_4_caption', 'val/bleu_at_1_caption'])
    if (p === '/v1/research/scoring') {
      if (req.method() === 'PUT') { const b = req.postDataJSON(); assert.equal(b.version ?? null, common.version); writes.push(['scoring', b]); common = { score: b.score, version: (common.version || 0) + 1 } }
      return reply(common)
    }
    if (p === '/v1/research/record-template') {
      if (req.method() === 'PUT') { const b = req.postDataJSON(); writes.push(['spec', b]); spec = { spec: b.spec, version: 1 } }
      return reply(spec)
    }
    if (p === '/v1/research/stop-rules' && req.method() === 'POST') { const b = req.postDataJSON(); writes.push(['rule', b]); return reply({ id: id(50), scope_id: hub, code: 'R1', rule: b.rule, applies_to: b.applies_to, enabled: b.enabled, version: 1, doc_id: null, updated_at: null }, 201) }
    if (/^\/v1\/research\/variants\/[^/]+\/story$/.test(p)) return reply(p.includes(id(11)) ? story : { ...story, run_id: null, decision: null, expect: [], probes: [], core: [], hypothesis: '', missing: ['expect', 'core', 'probe', 'analysis', 'decision'] })
    if (p === '/v1/background') return reply([job])
    if (p === '/v1/background/' + job.id + '/stop') { writes.push(['stop', u.search]); Object.assign(job, { stopped_by: 'user', analysing: true }); return reply(job) }
    const m = /^\/v1\/experiments\/([^/]+)(\/\w+)?$/.exec(p), r = m && Number(m[1].slice(-12))
    if (m && !m[2]) return reply({ id: m[1], project: 'hub', name: 'x', status: 'running', config: { seed: 7 }, summary: {}, created_at: job.started_at, updated_at: job.started_at, finished_at: null })
    return reply([])
  })
  const shot = (name, what = page) => shots ? what.screenshot({ path: `${shots}/lab-${name}.png` }) : null
  await page.goto(origin + '/', { waitUntil: 'networkidle' })

  // Better on the whole than the control: marked in the list, also without a parent of its own.
  const row = n => page.locator(`.xv[data-research-variant="${id(n)}"]`)
  await page.locator(`[data-research-idea="${id(4)}"]`).click()
  if (!await row(12).count()) await page.locator('.xi', { hasText: 'geom' }).locator('.xcaret').click()
  await row(12).locator('.labgain').waitFor()
  await page.locator('.xi', { hasText: 'prior-adj' }).locator('.labgain').waitFor()
  assert.equal(await page.locator('.xi', { hasText: 'geom' }).locator('.labgain').innerText(), '2 个综合提升')
  await page.locator('.xi', { hasText: 'prior-adj' }).locator('.xcaret').click()
  assert.match(await row(13).innerText(), /综合提升\s*▲\+3\.00/)
  assert.match(await row(13).locator('.labgain').getAttribute('title'), /^比 rep-lr1e4：mRecall@50 triplet .*项变好、\d+ 项变差。.*还不能算成立$/)
  await shot('gains')
  // 137 variants and their curves come in a handful of requests, not one or more for each.
  assert.ok(asked.length <= 3 && listed.length <= 5, JSON.stringify([asked, listed]))
  assert.equal(Math.max(...listed), 50)
  // As many worse as better, plainly worse, too few shared evaluations, the control: no mark.
  await page.waitForTimeout(500)
  for (const n of [10, 11, 14, 15]) assert.equal(await row(n).locator('.labgain').count(), 0, 'no mark on ' + n)
  // The bad ones are marked as clearly as the good ones; the rest says what it is.
  assert.match(await row(14).locator('.labbad').innerText(), /综合变差\s*▼-\d/)
  assert.equal(await page.locator('.xi', { hasText: 'geom' }).locator('.labbad').innerText(), '1 个综合变差')
  assert.match(await row(11).locator('.labquiet').innerText(), /综合持平/)
  assert.match(await row(15).locator('.labearly.up').innerText(), /初步看好/)
  assert.equal(await row(10).locator('.labquiet').innerText(), '对照')
  assert.notEqual(await row(12).evaluate(e => getComputedStyle(e).backgroundColor), await row(14).evaluate(e => getComputedStyle(e).backgroundColor))
  assert.equal(await page.locator('.xlist').evaluate(e => e.scrollWidth <= e.clientWidth + 1), true)
  // The table beside it has the numbers already: tinted, without a label over the curve.
  const lined = page.locator(`.xlr[data-research-variant="${id(12)}"]`)
  assert.equal(await lined.locator('.labgain').isVisible(), false)
  assert.equal(await lined.locator('.xlrn').evaluate(e => e.scrollWidth <= e.clientWidth + 1), true)
  // Whatever the width, no name, curve or number of a row lies over another.
  const line = page.locator('.xline')
  await line.evaluate(e => { for (const b of e.querySelectorAll('.xlrn>b')) { b.was = b.textContent; b.textContent += '-lr1e4-s2020' } })
  for (const w of [900, 520, 461, 460, 340, 240]) {
    await line.evaluate((e, w) => { e.style.width = w + 'px' }, w)
    const over = await line.evaluate(e => [...e.querySelectorAll('.xlr')].flatMap(row => {
      const parts = [...row.querySelectorAll('.xlrn>b,.xlrn>span:not([data-lab-gain]),.xlrm>*')].map(x => x.getBoundingClientRect()).filter(b => b.width), edge = row.getBoundingClientRect()
      return parts.some((a, i) => a.right > edge.right + 1 || parts.slice(i + 1).some(b => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1)) ? [row.innerText] : []
    }))
    assert.deepEqual(over, [], 'at ' + w)
    if (w === 340) await shot('rows-340', line)
    if (w === 520) await shot('rows-520', line)
  }
  await line.evaluate(e => { e.style.width = ''; for (const b of e.querySelectorAll('.xlrn>b')) b.textContent = b.was })
  // The mark is there at once when the list is drawn again by a search.
  await page.locator('[data-search=exp]').fill('orient')
  assert.equal(await row(12).locator('.labgain').count(), 1)
  await page.locator('[data-search=exp]').fill('')
  // The page says what it was compared with, and opens the comparison.
  await row(13).click()
  const rp = page.locator('.rpgain')
  // Every run has the box. The newest one has no metrics yet and says so; the one before it is judged by itself.
  await rp.waitFor()
  assert.match(await rp.innerText(), /没有打分[\s\S]*第一次验证后开始比/)
  await page.locator(`[data-rp-run="${id(23)}"]`).click()
  await page.locator('.rpgain.up').waitFor()
  assert.match(await rp.innerText(), /综合提升\s*没写起点，先比对照 rep-lr1e4/)
  for (const [n, kind, text] of [[14, 'down', /综合变差[\s\S]*还不能算成立/], [11, 'flat', /综合持平/], [15, 'early', /初步看好[\s\S]*同轮验证不到 3 次/], [10, 'flat', /对照[\s\S]*自己不打分/]]) {
    await row(n).click()
    await page.locator('.rpgain.' + kind).filter({ hasText: text }).waitFor()
    assert.equal(await rp.count(), 1)
    await shot('box-' + n)
  }
  // Made on a variant of another idea: what that one had gained is not this one's.
  await row(16).click()
  await page.locator('.rpgain.flat').waitFor()
  assert.match(await rp.innerText(), /综合持平\s*比起点 orient-only：[\s\S]*累计\s*\+2\.\d+\s*比对照 rep-lr1e4，含前面各步/)
  assert.match(await row(16).innerText(), /综合持平[\s\S]*比 orient-only · 累计 \+2/)
  assert.deepEqual(await page.locator('.rpway li span').allInnerTexts(), ['rep-lr1e4', 'orient-only', 'on-orient'])
  await page.locator('.xstart [data-research-variant]', { hasText: 'orient-only' }).waitFor()
  await shot('start')
  // The same change with seed 7 is compared with the repeat of the start that has seed 7.
  await row(18).click()
  await page.locator('.rpgain', { hasText: '比 orient-only-s7（起点 orient-only 的同种子重复）' }).waitFor()
  // A repeat is judged as what it repeats: from the start of that one, not against it.
  await row(17).click()
  await page.locator('.rpgain.up', { hasText: '比起点 rep-lr1e4' }).waitFor()
  assert.match(await row(17).innerText(), /重复/)
  await row(12).click()
  await rp.filter({ hasText: '比起点 rep-lr1e4' }).waitFor()
  assert.match(await rp.innerText(), /综合提升\s*比起点 rep-lr1e4：mRecall@50 triplet[\s\S]*项变好、\d+ 项变差[\s\S]*还不能算成立/)
  await shot('gains-page')
  await rp.getByRole('button', { name: '逐项对比' }).click()
  const win = page.locator('.labwin')
  await win.locator('.labsay').waitFor()
  assert.equal(await win.locator('[data-lab-of=b]').inputValue(), 'r:' + id(20))
  await win.press('Escape')
  // The owner's order: a gate on one metric, kinds by weight, means counting more.
  await page.locator('.xlist [data-lab-open=rank]').click()
  const rank = page.locator('.rankwin'), order = () => rank.locator('.rankorder li b').allInnerTexts()
  await rank.locator('.rankorder li').first().waitFor()
  const kinds0 = await order()
  assert.ok(['triplet', 'predicate', 'object', 'zero-shot', 'Cls'].every(k => kinds0.includes(k)), kinds0.join())
  while ((await order())[0] !== 'zero-shot') await rank.getByRole('button', { name: 'zero-shot 上移' }).click()
  const [first, second2] = await order()
  await rank.locator('.rankorder li').nth(1).dragTo(rank.locator('.rankorder li').nth(0))
  assert.deepEqual((await order()).slice(0, 2), [second2, first])
  await rank.getByRole('button', { name: 'zero-shot 上移' }).click()
  await rank.getByRole('button', { name: 'Cls 不计分' }).click()
  assert.equal((await order()).includes('Cls'), false)
  // What a kind is made of, by full name; look-alikes that do not count are said apart.
  const has = rank.locator('.rankhas[data-kind=zero-shot]')
  assert.match(await has.locator('summary').innerText(), /1 项指标/)
  await has.locator('summary').click()
  assert.match(await has.innerText(), /val\/zero-shot_recall_at_50[\s\S]*不计分[\s\S]*val\/non-zero-shot_recall_at_50/)
  const mine = rank.locator('.rankscore li', { has: page.locator('code', { hasText: /^orient-only$/ }) })
  assert.match(await mine.innerText(), /\+\d+ 分[\s\S]*标绿/)
  // The gate: too high, then passed only with what a class of one sample is worth.
  await rank.locator('[data-rank-gate]').selectOption('val/mRecall_at_50_tail')
  const tail = Number(/tail (\d+(?:\.\d+)?)/.exec((await (async () => { await rank.locator('[data-rank-min]').fill('99'); await rank.locator('[data-rank-min]').press('Tab'); return mine.innerText() })()))[1])
  assert.match(await mine.innerText(), /不算分[\s\S]*未过 99；过线后 \+\d+/)
  await rank.locator('[data-rank-min]').fill(String(tail + 5)); await rank.locator('[data-rank-min]').press('Tab')
  assert.match(await mine.innerText(), /不算分/)
  // A class of one sample that was right once counts as right; what it is worth comes from the run.
  await rank.locator('[data-rank-few]').fill('1'); await rank.locator('[data-rank-few]').press('Tab')
  await page.waitForFunction(() => /补 8\.333 后过 [\d.]+（rare <b> 1 个样本）/.test(document.querySelector('.rankscore')?.innerText))
  assert.match(await mine.innerText(), /\+\d+ 分[\s\S]*补 8\.333 后过/)
  assert.match(await rank.locator('.rankscore li', { hasText: 'worse' }).innerText(), /不算分[\s\S]*rare <b> 1 个样本，没有对过，不补分/)
  assert.match(await rank.locator('.rankscore li', { hasText: 'orient-cg' }).innerText(), /没有分项记录，不补分/)
  assert.equal(await rank.evaluate(e => { const b = e.getBoundingClientRect(); return b.top >= 0 && b.bottom <= innerHeight }), true)
  // Every rule is one line: its name, and controls of one height that end at the same edge.
  await rank.locator('[data-rank="mean:3"]').click(); await rank.locator('[data-rank="mean:2"]').click()
  assert.equal(await rank.locator('[data-rank="mean:2"]').getAttribute('aria-pressed'), 'true')
  const rules = await rank.locator('.rankrules>div').evaluateAll(all => all.map(d => [d.offsetHeight, Math.round(d.lastElementChild.getBoundingClientRect().right), d.lastElementChild.offsetHeight]))
  assert.ok(rules.length === 3 && rules.every(([h, right, tall]) => h < 62 && right === rules[0][1] && tall === 34), JSON.stringify(rules))
  await shot('rank')
  await page.setViewportSize({ width: 390, height: 844 })
  assert.equal(await rank.locator('.rankbody').evaluate(e => e.scrollWidth <= e.clientWidth + 1), true)
  await rank.locator('.rankrules').scrollIntoViewIfNeeded()
  assert.equal(await rank.evaluate(e => e.offsetWidth), 390)
  await shot('rank-phone')
  await page.setViewportSize({ width: 1500, height: 960 })
  await rank.getByRole('button', { name: '保存', exact: true }).click()
  await rank.waitFor({ state: 'detached' })
  // The order is for every project, the gate for this one.
  assert.deepEqual(writes.slice(-2).map(w => w[0]), ['scoring', 'spec'])
  const sent = writes.at(-1)[1].spec, ranks = writes.at(-2)[1].score
  assert.equal(sent.primary, 'val/mRecall_at_50_triplet')
  assert.deepEqual([ranks.order[0], ranks.mean, sent.score.gate.key, sent.score.gate.few, Object.keys(sent.score)], ['zero-shot', 2, 'val/mRecall_at_50_tail', 1, ['gate']])
  assert.match(await row(12).locator('.labgain').innerText(), /综合提升\s*\+\d+ 分/)
  assert.equal(await row(14).locator('.labgain').count(), 0)
  assert.match(await row(14).locator('.labbad').innerText(), /综合变差\s*-\d+ 分/)
  assert.match(await rp.innerText(), /综合提升\s*\+\d+ 分[\s\S]*补 8\.333 后过[\s\S]*zero-shot \+\d+/)
  assert.equal(await page.locator('.xlist').evaluate(e => e.scrollWidth <= e.clientWidth + 1), true)
  await shot('ranked')
  // A ranking of its own for this project, then back to the common one.
  await page.locator('.xlist [data-lab-open=rank]').click()
  await rank.getByRole('button', { name: '只用于本项目' }).click()
  await rank.getByRole('button', { name: 'zero-shot 下移' }).click()
  const own = await order()
  await rank.getByRole('button', { name: '保存', exact: true }).click(); await rank.waitFor({ state: 'detached' })
  assert.equal(writes.at(-1)[0], 'spec'); assert.deepEqual(writes.at(-1)[1].spec.score.order, own); assert.deepEqual(common.score, ranks)
  await page.locator('.xlist [data-lab-open=rank]').click()
  assert.equal(await rank.locator('[data-rank="for:mine"]').getAttribute('aria-pressed'), 'true')
  await rank.getByRole('button', { name: '所有项目' }).click()
  assert.deepEqual(await order(), ranks.order)
  await rank.getByRole('button', { name: '保存', exact: true }).click(); await rank.waitFor({ state: 'detached' })
  assert.deepEqual(Object.keys(writes.at(-1)[1].spec.score), ['gate'])
  // The same list in Settings, without what belongs to one project.
  await page.evaluate(() => { const b = Object.assign(document.createElement('button'), { id: 'go' }); b.dataset.act = 'mOpen'; b.dataset.s = 'account'; document.body.append(b); b.click(); b.remove() })
  await page.locator('#mgmt .mgnav [data-s=rank]').click()
  const set = page.locator('#mgmt .rankpage')
  await set.locator('.rankorder li').first().waitFor()
  // Every name is there without a click, also of kinds that this project does not have.
  assert.equal(await set.locator('code', { hasText: 'val/mRecall_at_100_triplet' }).isVisible(), true)
  assert.equal(await set.locator('.rankoff code', { hasText: 'val/bleu_at_4_caption' }).isVisible(), true)
  assert.equal(await set.getByText(/probe\/|train\/loss/).count(), 0)
  // Percentages of one's own: together 100, or nothing is saved; the biggest comes first.
  const share = set.locator('[data-rank-share]'), shares = () => share.evaluateAll(all => all.map(e => +e.value)), saver = set.getByRole('button', { name: '保存', exact: true })
  assert.equal((await shares()).reduce((a, b) => a + b), 100)
  const was0 = await shares(), last = (await set.locator('.rankorder li b').allInnerTexts()).at(-1)
  await share.first().fill('10'); await page.keyboard.press('Tab'); await share.last().fill('60')
  assert.match(await set.locator('[data-rank-sum]').innerText(), /合计 \d+%，(还差|多了) \d+%/)
  assert.equal(await saver.isDisabled(), true)
  // The total and the button stay in view next to whatever is being typed.
  for (const el of [set.locator('[data-rank-sum]'), saver]) assert.equal(await el.evaluate(e => { const b = e.getBoundingClientRect(), m = e.closest('.mgmain').getBoundingClientRect(); return b.top >= m.top - 1 && b.bottom <= m.bottom + 1 }), true)
  await shot('rank-shares-off')
  await set.getByRole('button', { name: '按比例凑满 100%' }).click()
  assert.equal((await shares()).reduce((a, b) => a + b), 100)
  await saver.click(); await page.waitForFunction(() => !document.querySelector('.rankpage [data-rank=save]')?.disabled)
  assert.equal(common.score.order[0], last)
  assert.equal(common.score.weights.reduce((a, b) => a + b), 100)
  assert.deepEqual(common.score.weights, [...common.score.weights].sort((a, b) => b - a))
  await set.getByRole('button', { name: '按名次自动分' }).click()
  assert.deepEqual(await shares(), was0)
  while ((await set.locator('.rankorder li b').first().innerText()) !== ranks.order[0]) await set.getByRole('button', { name: ranks.order[0] + ' 上移' }).click()
  while ((await set.locator('.rankorder li b').nth(1).innerText()) !== ranks.order[1]) await set.getByRole('button', { name: ranks.order[1] + ' 上移' }).click()
  assert.equal(await set.locator('[data-rank-gate],[data-rank-preview],[data-rank-close]').count(), 0)
  await set.getByRole('button', { name: ranks.order[1] + ' 上移' }).click()
  await shot('rank-settings'); await shot('rank-page', set)
  await set.getByRole('button', { name: '保存', exact: true }).click()
  await page.waitForFunction(() => !document.querySelector('.rankpage [data-rank=save]')?.disabled)
  assert.equal(writes.at(-1)[0], 'scoring'); assert.equal(common.score.order[0], ranks.order[1])
  await page.setViewportSize({ width: 390, height: 844 })
  assert.equal(await page.locator('#mgmt .mgmain').evaluate(e => e.scrollWidth <= e.clientWidth + 1), true)
  await shot('rank-settings-phone')
  await page.setViewportSize({ width: 1500, height: 960 })
  await page.locator('#mgmt [data-act=mClose]').click()
  await page.emulateMedia({ colorScheme: 'dark' })
  await shot('gains-dark')
  assert.equal(await page.locator('img[src=x]').count(), 0)
  assert.deepEqual(errors, [])
  console.log('research gains ok')
} finally { await browser.close() }
