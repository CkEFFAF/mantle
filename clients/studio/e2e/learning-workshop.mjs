// The workshop of a book: live progress, pause and continue, outlines, checks, diagrams and the record.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
const [SPACE, BOOK, OUT, SEC, CHECK, VISUAL] = [id(1), id(2), id(3), id(10), id(20), id(30)]
const ago = s => new Date(Date.now() - s * 1000).toISOString()
const duties = ['extract', 'outline', 'write', 'visual', 'voice', 'check']
const assigned = Object.fromEntries([...duties.map(n => ['learning.' + n, 'codex']), ['learning.questions', null]])
const step = (role, state, done, total, now = [], since = null) => ({ role, state, done, total, now, since })
const titles = ['索引为什么用 B+ 树', '一条 SQL 怎么执行', '事务隔离级别与 MVCC：快照读和当前读到底差在哪', '锁与死锁']
const part = heading => ({ kind: 'part', heading, labels: ['页', '回表'] })
const log = (n, duty, status, text, more = {}) => ({ id: id(100 + n), duty: 'learning.' + duty, bot_id: 'codex', status, text, created_at: ago(900 + n * 60), changed_at: ago(200 + n * 60), chapter_idx: 0, section_id: null, decision: null, ...more })
const fresh = () => ({
  book_id: BOOK, percent: 42, working: true, can_continue: false,
  steps: [step('collect', 'done', 6, 6), step('outline', 'approve', 3, 4), step('write', 'running', 4, 12, ['第 1 章「索引为什么用 B+ 树」第 3/4 节'], ago(83)),
    step('visual', 'approve', 1, 4), step('voice', 'idle', 0, 0), step('check', 'failed', 2, 12), step('questions', 'idle', 0, 4)],
  chapters: titles.map((title, idx) => ({ id: idx === 3 ? OUT : id(4 + idx), idx, title, status: idx === 3 ? 'outline' : 'draft', version: 3, parts: [part('起因'), part('过程'), part('例子'), part('易错')].slice(0, idx === 1 ? 3 : 4), missing: idx === 3 ? ['死锁日志样例'] : [],
    planned: idx === 1 ? 3 : 4, sections: idx === 3 ? [] : Array.from({ length: [2, 1, 1][idx] }, (_, n) => ({ id: id(10 + idx * 4 + n), idx: n, title: ['从磁盘页说起', '回表的代价'][n], rich: idx === 0 })) })),
  visuals: [{ id: VISUAL, title: '一次范围查询怎么走叶子链表', version: 1 }],
  checks: [{ task_id: CHECK, chapter_idx: 0, section_id: SEC, section_idx: 0, title: '从磁盘页说起', decision: null, issues: [
    { sid: 's_ab', kind: 'overclaims', quote: 'B+ 树在所有场景都比哈希快。', why: '资料里没有这个结论', suggestion: '改成「范围查询时更快」，并标出处' },
    { sid: 's_ac', kind: 'number_mismatch', quote: '三层能放 200 亿行。', why: '按 16 KB 页计算约 2000 万行', suggestion: '改为约 2000 万行' }] }],
  log: [log(0, 'write', 'running', '第 1 章「索引为什么用 B+ 树」第 3/4 节'), log(1, 'check', 'done', '核对完，2 处需要改', { section_id: SEC }), log(2, 'visual', 'done', '画好图解「一次范围查询怎么走叶子链表」'),
    log(3, 'write', 'done', '写好「回表的代价」：3 段、1 个流程、1 个对比', { section_id: id(11) }), log(4, 'check', 'failed', '第 2 章第 1 节「从磁盘页说起」', { chapter_idx: 1 }), log(5, 'write', 'done', '写好「<img src=x onerror=alert(1)>」：2 段', { section_id: SEC }),
    ...Array.from({ length: 10 }, (_, n) => log(6 + n, 'outline', 'done', '拟好大纲，分 4 节', { chapter_idx: n % 4 }))],
})
let shop = fresh(), reads = 0, fail = false
const writes = [], errors = []
const files = new Map([['/', 'index.html'], ['/studio/app.css', 'app.css'], ['/studio/app.js', 'app.js'], ['/studio/phone.css', 'phone.css']])
const mocks = {
  '/v1/auth/session': { user_id: 'owner', csrf_token: 'fixture' }, '/v1/me': { username: 'fixture' }, '/v1/daily/calendar': { events: [], marks: [] },
  '/v1/bots': [{ id: 'codex', name: 'Codex', status: 'active', runtime: { kind: 'native' }, model_profiles: { chat: [{ model: 'local' }] } }],
  '/v1/workspaces/bootstrap': ['research', 'daily', 'learning'].map(key => ({ key, bot_ids: key === 'learning' ? ['codex'] : [], scope_id: key, hub_id: key })),
  '/v1/duties': assigned,
  '/v1/learning/spaces': [{ id: SPACE, title: 'MySQL', kind: 'interview' }],
  '/v1/learning/graph': { nodes: [{ id: id(40), label: '页' }], memberships: [{ node_id: id(40), role: 'trunk', state: 'joined' }], links: [], suggestions: [] },
  '/v1/learning/sources': [], '/v1/learning/shelf': [{ id: BOOK, space_id: SPACE, title: 'MySQL 面试八股系统学习大纲', goal: 'interview', depth: 'system', desc: '', status: 'awaiting_approval', version: 1, created_at: ago(9000) }],
}
async function open(viewport) {
  const context = await browser.newContext({ offline: true, serviceWorkers: 'block', viewport })
  const page = await context.newPage()
  page.setDefaultTimeout(12000)
  page.on('pageerror', e => { errors.push(e.message); console.error(e.stack) })
  await page.route('**/*', async route => {
    const req = route.request(), { origin, pathname: path } = new URL(req.url()), method = req.method()
    if (origin !== 'https://mantle.invalid') return route.abort()
    const asset = fulfillLearningAsset(route); if (asset) return asset
    if (files.has(path)) return route.fulfill({ body: readFileSync(new URL('../dist/' + files.get(path), import.meta.url)), contentType: path === '/' ? 'text/html; charset=utf-8' : path.endsWith('css') ? 'text/css' : 'application/javascript' })
    if (path === '/studio/boot.js') return route.fulfill({ body: '', contentType: 'application/javascript' })
    if (method !== 'GET') writes.push({ path: path.replace('/v1/learning/books/' + BOOK, ''), body: req.postDataJSON() })
    if (path.endsWith('/workshop')) { reads++; return fail ? route.fulfill({ status: 500, json: {} }) : route.fulfill({ json: shop }) }
    if (path.endsWith('/workshop/pause')) { shop = { ...shop, working: false, can_continue: true, steps: shop.steps.map(s => s.role === 'write' ? step('write', 'idle', 4, 12) : s) }; return route.fulfill({ json: { tasks: 1 } }) }
    if (path.endsWith('/workshop/continue')) { shop = fresh(); return route.fulfill({ json: { tasks: 3 } }) }
    if (path.endsWith('/workshop/rewrite')) return route.fulfill({ json: { tasks: 2 } })
    if (path.includes('/workshop/checks/')) { shop.checks[0].decision = 'adopt'; return route.fulfill({ json: { task_id: id(99) } }) }
    if (path.endsWith('/outline/approve')) { shop.chapters[3].status = 'queued'; shop.steps[1] = step('outline', 'done', 4, 4) }
    if (path.startsWith('/v1/duties/assignments/')) { assigned[path.split('/').at(-1)] = req.postDataJSON().bot_id; return route.fulfill({ json: req.postDataJSON() }) }
    return route.fulfill({ json: mocks[path] ?? [] })
  })
  await page.goto('https://mantle.invalid/')
  const ready = page.waitForResponse(r => r.url().includes('/learning/sources'))
  await page.locator(viewport.width < 760 ? '[data-ph-tab="learn"]' : '[data-act="ws"][data-ws="learning"]').first().click()
  await ready
  return page
}
const shot = async (page, name) => { if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/${name}.png`, fullPage: true }) }
try {
  let page = await open({ width: 1500, height: 1300 })
  writes.length = 0
  await page.locator('[data-act="goForge"]').first().click()
  const forge = page.locator('.forge')
  await forge.locator('.wsnow').first().waitFor()
  // What runs now, for how long, and how far everything is.
  assert.match(await forge.locator('.fghead').innerText(), /42%[\s\S]*正在写第 1 章「索引为什么用 B\+ 树」第 3\/4 节[\s\S]*已用 1 分 2\d 秒/)
  assert.deepEqual(await forge.locator('.lane .pill2').allInnerTexts(), ['完成', '等你批准', '进行中', '等你批准', '按需', '没做成', '还没安排'])
  assert.match(await forge.locator('.wschs li').first().innerText(), /2\/4 节/)
  assert.equal(await forge.locator('.wschs li').first().locator('i.r').count(), 1)
  assert.doesNotMatch(await forge.innerText(), /[{}]|learning\.|undefined|null/)
  assert.equal(await forge.locator('img').count(), 0)
  await forge.locator('summary', { hasText: '死锁' }).count()
  await shot(page, 'workshop')
  // The page follows the work by itself, also right after a button was used, and keeps what is open.
  await forge.locator('.wslg', { hasText: '写好「回表的代价」' }).click()
  assert.equal(await forge.locator('details[open] .wslx').count(), 1)
  shop.percent = 47
  await page.waitForFunction(() => document.querySelector('.forge .wsbar b').textContent === '47%')
  assert.equal(await forge.locator('details[open] .wslx').count(), 1)
  await forge.locator('[data-act="wsPause"]').click()
  await forge.locator('[data-act="wsGo"]').waitFor()
  assert.match(await forge.locator('.fghead').innerText(), /等你批准后开始写/)
  await forge.locator('[data-act="wsGo"]').click()
  await forge.locator('[data-act="wsPause"]').waitFor()
  await forge.locator('[data-act="wsFix"]').click()
  await forge.locator('[data-act="wsFix"]').waitFor({ state: 'detached' })
  await forge.locator('[data-act="dutyApprove"]').click()
  await forge.locator('[data-act="dutyApprove"]').waitFor({ state: 'detached' })
  await forge.locator('[data-act="wsRich"]').click()
  await page.locator('#shop-rich').getByText('重写', { exact: true }).click()
  await page.locator('#shop-rich').waitFor({ state: 'detached' })
  await forge.locator('[data-act="fgAgent"][data-r="questions"]').selectOption('codex')
  await page.waitForFunction(() => [...document.querySelectorAll('.forge .lane .pill2')].at(-1).textContent === '还没开始')
  assert.deepEqual(writes.map(w => w.path), ['/workshop/pause', '/workshop/continue', '/workshop/checks/' + CHECK, `/v1/learning/chapters/${OUT}/outline/approve`, '/workshop/rewrite', '/v1/duties/assignments/learning.questions'])
  assert.deepEqual(writes[2].body, { accept: true })
  assert.deepEqual(writes[3].body, { version: 3, writer: 'codex' })
  assert.deepEqual(writes[4].body, { section_ids: [id(14), id(18)] })
  await forge.locator('[data-act="wsSeen"]').click()
  await page.locator('[data-live-visuals]').waitFor()
  await page.context().close()
  // On a phone and in the dark it stays inside the screen.
  shop = fresh()
  for (const [name, size, dark] of [['workshop-phone', { width: 390, height: 844 }, false], ['workshop-dark', { width: 1200, height: 1300 }, true]]) {
    page = await open(size)
    if (dark) await page.evaluate(() => { document.documentElement.dataset.theme = 'dark' })
    await page.locator('.shelf .tlc').first().click()
    await page.locator('.forge .wsnow').first().waitFor()
    const wide = await page.locator('.forge').evaluate(f => [...f.querySelectorAll('*')].filter(x => x.getBoundingClientRect().right > f.getBoundingClientRect().right + 1 && !x.closest('svg')).map(x => x.className || x.tagName))
    assert.deepEqual(wide, [])
    if (process.env.SHOTS) { await page.waitForTimeout(400); await page.screenshot({ path: `${process.env.SHOTS}/${name}.png` }) }
    await page.context().close()
  }
  fail = true; page = await open({ width: 1200, height: 900 })
  await page.locator('[data-act="goForge"]').first().click()
  await page.getByText('进度没有读到').waitFor()
  await page.waitForTimeout(500)
  fail = false
  await page.locator('[data-act="wsRetry"]').click()
  await page.locator('.forge .wsnow').first().waitFor()
  assert.ok(reads > 5)
  assert.deepEqual(errors, [])
  console.log('Studio learning workshop OK')
} finally { await browser.close() }
