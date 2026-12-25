// A section told step by step: its steps, tables, code, and each diagram in the place the text asked for it.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`, shots = process.env.SHOTS, dist = new URL('../dist/', import.meta.url)
const guide = readFileSync(new URL('../../../packages/mantle-visuals/skill/BOT.md', import.meta.url), 'utf8')
const [lost, wal] = [...guide.matchAll(/```json\n([\s\S]*?)\n```/g)].map(m => JSON.parse(m[1]))
const SPACE = id(1), raw = '<img src=x onerror=alert(1)>', say = (sid, text, kind = 'reason') => ({ sid, text, cite: { kind } })
const book = { id: id(2), title: 'MySQL', space_id: SPACE, status: 'done', goal: 'interview', depth: 'system', desc: '', version: 1, created_at: '2026-12-24T08:00:00Z' }
const chapter = { id: id(3), book_id: book.id, idx: 0, title: '提交以后断电', version: 1, status: 'draft', node_ids: [], read_minutes: 5 }
const section = { id: id(4), chapter_id: chapter.id, title: '断电了，刚提交的钱还在吗', idx: 0, revision: 1, version: 1, authors: [], read_at: null, review: 'pending', feedback: '', blocks: [
  { t: 'p', s: [say('s_a1', '你把余额从 100 改成 80，提交成功，一秒后断电。这是一个示例。'), say('s_a2', '重启以后，查到的是 80 还是 100？'), say('s_a3', '默认 1 秒刷一次。', 'unsourced')] },
  { t: 'step', text: '提交时，80 到底写到了哪里' },
  { t: 'table', title: '断电前一刻 ' + raw, head: ['位置', '余额'], rows: [['内存里的页', '80'], ['磁盘上的数据文件', '100']] },
  { t: 'p', s: [say('s_b1', '如果只有这两处，断电以后 80 就没了，所以提交前必须在磁盘上留下点什么。')] },
  { t: 'step', text: '只把「改了什么」先记到磁盘' },
  { t: 'fig', visual_id: 'fig-wal', caption: '先写日志，再写数据页', idea: '余额 100 改成 80' },
  { t: 'code', title: '提交时每次都刷日志', lang: 'sql', text: "SET GLOBAL innodb_flush_log_at_trx_commit = 1;\n-- " + raw },
  { t: 'step', text: '那两个人同时改呢' },
  { t: 'fig', visual_id: 'fig-lost', caption: '少扣了一次', idea: '两个事务同时扣库存' },
  { t: 'sum', text: '提交时落盘的是日志，重启后照着它再做一遍，所以余额是 80。' }] }
const visual = (n, key, x) => ({ id: id(n), space_id: SPACE, key, title: x.spec.title, kind: 'flow', version: 1, status: 'candidate', executor: 'Claude', origin: 'agent', reject_reason: '', node_ids: [], ...x })
let visuals = [visual(10, 'fig-wal', wal)], stale = true
const writes = [], errors = []
const data = {
  '/v1/auth/session': { user_id: 'owner', csrf_token: 'fixture' }, '/v1/me': { username: 'fixture' }, '/v1/daily/calendar': { events: [], marks: [] },
  '/v1/bots': [{ id: 'codex', name: 'Codex', status: 'active', runtime: { kind: 'native' }, model_profiles: { chat: [{ model: 'local' }] } }],
  '/v1/workspaces/bootstrap': ['research', 'daily', 'learning'].map(key => ({ key, bot_ids: key === 'learning' ? ['codex'] : [], scope_id: key, hub_id: key })),
  '/v1/duties': { 'learning.visual': 'codex' }, '/v1/learning/spaces': [{ id: SPACE, title: 'MySQL', kind: 'interview' }], '/v1/learning/shelf': [book],
  '/v1/learning/graph': { nodes: [], memberships: [], links: [], suggestions: [] },
  ['/v1/learning/books/' + book.id]: { book, chapters: [chapter] }, ['/v1/learning/chapters/' + chapter.id]: { chapter, sections: [section] },
}
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  const page = await (await browser.newContext({ offline: true, serviceWorkers: 'block', viewport: { width: 1440, height: 1000 } })).newPage()
  page.setDefaultTimeout(8000)
  page.on('pageerror', e => { errors.push(e.message); console.error(e.stack) })
  await page.route('**/*', route => {
    const req = route.request(), { origin, pathname: path } = new URL(req.url())
    if (origin !== 'https://mantle.invalid') return route.abort()
    const asset = fulfillLearningAsset(route); if (asset) return asset
    if (path === '/studio/boot.js') return route.fulfill({ body: '', contentType: 'application/javascript' })
    const file = path === '/' ? 'index.html' : path.startsWith('/studio/') ? path.slice(8) : ''
    if (file && existsSync(new URL(file, dist))) return route.fulfill({ body: readFileSync(new URL(file, dist)), contentType: file.endsWith('html') ? 'text/html; charset=utf-8' : file.endsWith('css') ? 'text/css' : 'application/javascript' })
    if (path === '/v1/learning/visuals') return route.fulfill({ json: visuals })
    const [, key, act] = path.match(/^\/v1\/learning\/visuals\/([^/]+)\/(decide|return)$/) || []
    if (key) {
      const v = visuals.find(x => x.id === key), body = req.postDataJSON(); writes.push([act, v.key, body])
      if (stale) { stale = false; v.version++; return route.fulfill({ status: 409, json: {} }) }
      assert.equal(body.version, v.version); v.version++
      v.status = act === 'decide' ? 'approved' : 'rejected'
      return route.fulfill({ json: act === 'decide' ? v : { task_id: id(99) } })
    }
    return route.fulfill({ json: data[path] ?? [] })
  })
  await page.goto('https://mantle.invalid/#learning/shelf')
  await page.locator('.shelf .tlc', { hasText: 'MySQL' }).click()
  const text = page.locator('[data-live-book] .bkbody')
  await text.locator('.bstep').first().waitFor()
  assert.deepEqual((await text.locator('.bstep').allInnerTexts()).map(x => x.replace(/\s+/g, '')), ['1提交时，80到底写到了哪里', '2只把「改了什么」先记到磁盘', '3那两个人同时改呢'])
  assert.deepEqual(await text.locator('.btable tbody td').allInnerTexts(), ['内存里的页', '80', '磁盘上的数据文件', '100'])
  assert.match(await text.locator('.bcode pre').innerText(), /trx_commit = 1;\n-- <img/)
  assert.equal(await text.locator('img').count(), 0)
  // Only the claim without a source is marked, not the question or the example.
  assert.equal(await text.locator('.nocite-tag').count(), 1)
  // The drawn one stands in its place as a draft; the other says it is on its way.
  const draft = text.locator(`[data-figure-draft="${id(10)}"]`), wait = text.locator('.bfigwait')
  await draft.waitFor()
  assert.match(await wait.innerText(), /少扣了一次[\s\S]*还没画好/)
  const player = draft.frameLocator('iframe')
  // The player loads once it is near the screen, and the page may still be drawing itself anew.
  for (let i = 0; i < 20 && !await player.locator('svg.mv').first().isVisible(); i++) {
    await draft.evaluate(x => x.scrollIntoView({ block: 'center' })); await page.waitForTimeout(400)
  }
  await player.locator('svg.mv').first().waitFor()
  assert.equal(await text.locator('[data-eblock="0:5"] [data-figure-draft]').count(), 1)
  await draft.evaluate(x => x.scrollIntoView({ block: 'center' })); await page.waitForTimeout(700)
  if (shots) await page.screenshot({ path: shots + '/figure-draft.png' })
  await player.getByRole('button', { name: '放大' }).click()
  await player.getByRole('button', { name: '退出放大' }).waitFor()
  await page.waitForTimeout(400); if (shots) await page.screenshot({ path: shots + '/figure-zoom.png' })
  const wide = await player.locator('#stage').evaluate(x => x.getBoundingClientRect().width); assert.ok(wide > 900, 'enlarged to ' + wide)
  await player.getByRole('button', { name: '退出放大' }).click()
  await player.getByRole('button', { name: '放大', exact: true }).waitFor()
  // Code is light on dark, not on the pale chip that inline code has.
  assert.equal(await text.locator('.bcode code').evaluate(x => getComputedStyle(x).backgroundColor), 'rgba(0, 0, 0, 0)')
  await draft.getByRole('button', { name: '采用' }).click()
  await page.getByText('这张图刚刚有变化').waitFor()
  await text.locator(`[data-figure-draft] [data-figact="keep"]:not([disabled])`).click()
  await draft.waitFor({ state: 'detached' })
  assert.deepEqual(writes.at(-1), ['decide', 'fig-wal', { action: 'approve', version: 2 }])
  await text.locator('[data-eblock="0:5"] iframe').waitFor()
  // The second arrives while reading, and goes back with a note.
  visuals = [...visuals, visual(11, 'fig-lost', lost)]
  await page.reload(); await page.locator('.shelf .tlc', { hasText: 'MySQL' }).or(text).first().waitFor()
  if (await page.locator('.shelf .tlc').count()) await page.locator('.shelf .tlc', { hasText: 'MySQL' }).click()
  const second = text.locator(`[data-figure-draft="${id(11)}"]`)
  await second.waitFor(); await page.waitForTimeout(500)
  await second.evaluate(x => x.scrollIntoView({ block: 'center' })); await page.waitForTimeout(700)
  if (shots) await page.screenshot({ path: shots + '/figure-second.png' })
  await second.getByRole('button', { name: '退回重画' }).click()
  const ask = page.locator('#fig-back')
  await ask.getByRole('textbox').fill('把两次读到的 10 圈出来')
  await ask.getByRole('button', { name: '退回', exact: true }).click()
  await ask.waitFor({ state: 'detached' })
  assert.deepEqual(writes.at(-1), ['return', 'fig-lost', { note: '把两次读到的 10 圈出来', version: 1 }])
  await wait.getByText('已退回，新的一版').waitFor()
  await page.setViewportSize({ width: 390, height: 844 })
  // A phone opens the chat first; a fresh page lands on the shelf.
  await page.goto('about:blank'); await page.goto('https://mantle.invalid/#learning/shelf')
  await page.locator('.shelf .tlc', { hasText: 'MySQL' }).click()
  await text.locator('.btable').evaluate(x => x.scrollIntoView({ block: 'center' })); await page.waitForTimeout(300)
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  await text.locator('.bstep').nth(1).evaluate(x => x.scrollIntoView()); await page.waitForTimeout(700)
  // Each step brings the part it talks about into view.
  const small = text.locator('iframe').first().contentFrame()
  const inView = async (k, id) => {
    await small.locator('#dots button').nth(k).click(); await page.waitForTimeout(900)
    assert.ok(await small.locator(`[data-id="${id}"]`).first().evaluate(x => {
      const a = x.getBoundingClientRect(), b = document.querySelector('.bfsvg').getBoundingClientRect(), mid = a.left + a.width / 2
      return mid > b.left && mid < b.right
    }), id + ' in view')
  }
  await inView(2, 'line'); await inView(0, 'page'); await inView(3, 'pic.crash'); await inView(4, 'file')
  if (shots) await page.screenshot({ path: shots + '/figure-phone.png' })
  assert.deepEqual(errors, [])
  console.log('learning figures ok')
} finally { await browser.close() }
