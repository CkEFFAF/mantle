// References between research objects: chips, summary, windows that follow links, the [[ picker, and the paper side.
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
const origin = 'https://mantle.invalid', dist = new URL('../dist/', import.meta.url), shots = process.env.SHOTS
const type = { html: 'text/html; charset=utf-8', css: 'text/css', js: 'application/javascript', woff2: 'font/woff2' }
const csp = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'"
const id = n => '12345678-0000-4000-8000-' + String(n).padStart(12, '0'), now = '2026-12-23T08:00:00Z'
const owner = id(1), root = 'user:' + owner, parent = root + '/domain:research', hub = parent + '/project:hub'
const evil = '<img src=x onerror="window.hacked=1">'
const variant = { id: id(5), idea_id: id(4), parent_id: null, title: '保留尾部', slug: 'v3', status: 'done', code_refs: [], change_summary: '损失加权，做法见 [[F-01]]', result_summary: '[[1, 2]] 和 [[F-99]] 照原样显示' }
const idea = { id: id(4), scope_id: hub, title: '尾部召回', slug: 'tail', status: 'active', tags: [], origin: `来自 [[paper:${id(8)}#s-1.p1]]`, conclusion: '', created_at: now, variants: [variant] }
const O = (kind, n, ref, title, status = '', summary = '') => ({ kind, id: id(n), ref, title, status, summary, updated_at: now })
const objects = {
  idea: O('idea', 4, 'tail', '尾部召回', 'active'), variant: O('variant', 5, 'tail/v3', '保留尾部', 'done'),
  finding: O('finding', 6, 'F-01', '尾部类别召回下降 ' + evil, 'open', '长尾类别的召回比基线低'), doc: O('doc', 7, 'D-01', '数据集说明', 'domain'),
  paper: O('paper', 8, 'paper:' + id(8), 'Gated Fusion', 'reading'),
}
const cite = `paper:${id(8)}#s-1.p1`, rel = (object, r = 'mentions', anchor = '') => ({ object, rel: r, anchor })
const cards = {
  [id(4)]: { object: objects.idea, body: '来自论文', facts: { tags: [] }, out: [rel(objects.paper, 'mentions', 's-1.p1')], into: [] },
  [id(5)]: { object: objects.variant, body: '', facts: { metric: { mR: 0.41237 } }, out: [rel(objects.finding)], into: [rel(objects.doc, 'source')] },
  [id(6)]: { object: objects.finding, body: `**门控**之后下降，见 [[${cite}]] ` + evil, facts: { kind: 'problem' }, out: [rel(objects.paper, 'mentions', 's-1.p1')], into: [rel(objects.doc), rel(objects.variant)] },
  [id(7)]: { object: objects.doc, body: '', facts: { entry_id: id(17) }, out: [rel(objects.finding)], into: [] },
  [id(8)]: { object: objects.paper, body: '', facts: { authors: ['Ada'], venue: 'CVPR', year: 2025 }, out: [], into: [rel(objects.finding, 'mentions', 's-1.p1')] },
}
const names = { 'F-01': [objects.finding], 'tail/v3': [objects.variant], [cite]: [objects.paper, { text: 'We gate the loss.', page: 3, kind: 'para', label: '' }], [objects.paper.ref]: [objects.paper] }
const paper = { id: id(8), title: 'Gated Fusion', authors: ['Ada'], venue: '', year: 2025, arxiv_id: '2601.00002', doi: null, entry_id: null, scope_id: hub, page_count: 3, parse_status: 'ready', parse_stage: 'save', parse_progress: 1, parse_error: null, parse_attempts: [], parser: 'latex', structure_version: 1, assist: {}, reading_status: 'reading', version: 1, created_at: now, updated_at: now }
const block = (seq, kind, anchor, text, more = {}) => ({ seq, kind, anchor, text, section_no: '', level: 0, latex: null, page: 3, number: null, caption: '', cells: null, media_id: null, confidence: 1, translation: null, ...more })
const blocks = [block(0, 'heading', 's-1', 'Method', { section_no: '1', level: 1 }), block(1, 'para', 's-1.p1', 'We gate the loss.'), block(2, 'para', 's-1.p2', 'Another paragraph with words.')]
const finding = { id: id(6), scope_id: hub, code: 'F-01', kind: 'problem', status: 'open', title: '尾部类别召回下降', body: '见 [[tail/v3]]', version: 1 }
const json = {
  '/v1/auth/session': { user_id: owner, csrf_token: 'fixture' }, '/v1/me': { username: 'fixture' }, '/v1/daily/calendar': { events: [], marks: [] }, '/v1/duties': {}, '/v1/bots': [],
  '/v1/workspaces/bootstrap': ['research', 'daily', 'learning'].map(key => ({ key, title: key, scope_id: root + '/domain:' + key, hub_id: root + '/domain:' + key + '/project:hub', group_id: null, bot_ids: [], created: [] })),
  '/v1/scopes': { items: [{ id: hub, kind: 'project', parent_id: parent, owner_kind: 'user', owner_id: owner, status: 'active', title: '长尾研究' }], next_cursor: null },
  '/v1/research/ideas': [idea], '/v1/research/findings': [finding], '/v1/notifications': { items: [] },
  '/v1/research/queue': { scope_id: hub, revision: 1, running: [], queued: [], recent: [] }, '/v1/documents': { items: [], next_cursor: null },
  '/v1/research/lookup': { scope: hub, operation: 'research.backlinks', items: [] },
  ['/v1/documents/' + id(17)]: { id: id(17), library_item_id: id(17), scope_id: hub, name: '数据集说明.md', format: 'markdown', snapshot_version_id: id(18), snapshot_seq: 1, seq: 1 },
  '/v1/papers': [{ ...paper, progress: 0, read_at: null, keys: 0, proposed: 0, comments: 0, figure: null }],
}
try {
  const page = await browser.newPage({ viewport: { width: 1600, height: 950 }, offline: true, serviceWorkers: 'block' })
  page.setDefaultTimeout(6000)
  const errors = [], sent = [], asked = []
  page.on('pageerror', e => errors.push(e.message))
  await page.addInitScript(() => {
    localStorage.setItem('mwb.lay13.research', JSON.stringify({ name: '自定义', root: { t: 'split', id: 's', dir: 'row', r: .5, a: { t: 'grp', id: 'a', tabs: ['exprec', 'kb'], act: 'exprec' }, b: { t: 'grp', id: 'b', tabs: ['queue', 'paper'], act: 'queue' } } }))
    localStorage.setItem('mwb.asst', 'false')
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: async text => { window.copied = text } } })
  })
  await page.route('**/*', async route => {
    const r = route.request(), url = new URL(r.url()), path = url.pathname, body = r.method() === 'GET' ? null : r.postDataJSON()
    if (url.origin !== origin) return route.abort()
    if (path.startsWith('/studio/')) {
      const name = path.slice(8) || 'index.html', file = new URL(name, dist)
      return existsSync(file) ? route.fulfill({ body: readFileSync(file), contentType: type[name.split('.').pop()], headers: name === 'index.html' ? { 'Content-Security-Policy': csp } : {} }) : route.fulfill({ status: 404, body: '' })
    }
    if (path === '/v1/research/refs/resolve') { asked.push(body.refs); return route.fulfill({ json: body.refs.map(ref => ({ ref, object: names[ref]?.[0] || null, excerpt: names[ref]?.[1] || null })) }) }
    if (path === '/v1/research/refs/search') { sent.push(['search', body.q]); return route.fulfill({ json: Object.values(objects).filter(o => (o.ref + o.title).toLowerCase().includes(body.q.toLowerCase())) }) }
    if (path.startsWith('/v1/research/refs/')) { const c = cards[path.split('/').pop()]; assert.equal(url.searchParams.get('scope'), hub); return route.fulfill(c ? { json: c } : { status: 404, json: {} }) }
    if (path === `/v1/library/${id(17)}/content`) { const text = '# 说明\n共 1,335 个场景，见 [[F-01]]'; return route.fulfill({ body: text, headers: { 'Content-Length': String(Buffer.byteLength(text)) } }) }
    if (path.startsWith('/v1/papers/' + id(8))) {
      const sub = path.slice(('/v1/papers/' + id(8)).length)
      if (sub === '') return route.fulfill({ json: { paper, headings: [blocks[0]], artifacts: [], blocks: 3, text_chars: 60, reading: { last_anchor: '', progress: 0, updated_at: null }, translated: 0, translatable: 2 } })
      if (sub === '/blocks') return route.fulfill({ json: { structure_version: 1, items: blocks, next: null } })
      return route.fulfill({ json: [] })
    }
    if (r.method() === 'POST' && path === '/v1/research/findings') { sent.push(['finding', body]); return route.fulfill({ status: 201, json: { ...finding, id: id(30), code: 'F-02' } }) }
    if (r.method() === 'PATCH') { sent.push(['patch', body]); return route.fulfill({ json: { ...finding, version: 2 } }) }
    return route.fulfill({ json: json[path] ?? [] })
  })
  await page.goto(origin + '/studio/')
  const record = page.locator('[data-live-archive]').first(), win = page.locator('.refw'), pop = page.locator('.refpop')
  // The record: references in plain texts are chips now, anything else stays as it was written.
  const paperChip = record.locator('.xorigin .lk-paper')
  await record.locator('.xmore > summary').click()
  await paperChip.waitFor()
  assert.match(await paperChip.innerText(), /Gated Fusion\s*第 3 页/)
  assert.match(await record.innerText(), /\[\[1, 2\]\] 和 \[\[F-99\]\] 照原样显示/)
  assert.equal(asked.flat().includes('1, 2'), false)
  await record.locator('.refrel').waitFor()
  assert.match(await record.locator('[data-refs-of]:not([data-rel])').innerText(), /引用了[\s\S]*F-01[\s\S]*被引用[\s\S]*D-01[\s\S]*来源/)
  if (shots) await page.screenshot({ path: shots + '/refs-record.png' })
  // Pointing shows the summary; a click opens a window that goes on to what it refers to, and back.
  const found = record.locator('.xdl .lk-find')
  await found.hover(); await pop.waitFor()
  assert.match(await pop.innerText(), /发现 F-01 · 待解决[\s\S]*长尾类别的召回比基线低/)
  await found.click(); await win.waitFor()
  await win.locator('.refmd .lk-paper').waitFor()
  assert.equal(await pop.count(), 0)
  assert.match(await win.innerText(), /发现 · F-01[\s\S]*引用了[\s\S]*被引用[\s\S]*tail\/v3/)
  if (shots) await page.screenshot({ path: shots + '/refs-window.png' })
  await win.locator('.refrel .lk-doc').click()
  await win.getByText('1,335 个场景').waitFor()
  assert.equal(await win.count(), 1)
  await win.getByLabel('返回上一条').click()
  await win.locator('.refmd .lk-paper').first().click()
  await win.locator('blockquote').getByText('We gate the loss.').waitFor()
  // Escape closes the window that has the focus and gives it back.
  await page.keyboard.press('Escape'); assert.equal(await win.count(), 0)
  assert.equal(await found.evaluate(x => x === document.activeElement), true)
  await paperChip.click(); await win.locator('blockquote').waitFor()
  await win.getByLabel('复制引用').click()
  assert.equal(await page.evaluate(() => window.copied), `[[${cite}]]`)
  const before = await win.boundingBox()
  await win.locator('.refwh').hover({ position: { x: 120, y: 18 } }); await page.mouse.down(); await page.mouse.move(before.x + 320, before.y + 120); await page.mouse.up()
  assert.notEqual((await win.boundingBox()).x, before.x)
  // Into the paper: the paragraph says who leans on it.
  await win.getByRole('button', { name: '打开原文' }).click()
  const para = page.locator('[data-papers="paper"] [data-b="s-1.p1"][id]')
  await para.locator('.refcite .lk-find').waitFor()
  assert.equal(await para.locator('.refcite').count(), 1)
  assert.equal(await win.count(), 0)
  // Selected words become a finding that is linked from the start, with another object picked by typing [[.
  await page.locator('[data-papers="paper"] [data-text="s-1.p2"]').click({ clickCount: 3 })
  await page.locator('#ppick [data-v="note"]').click()
  const form = page.locator('dialog.pdlg'), note = form.locator('textarea')
  await form.locator('[name=title]').fill('门控影响尾部')
  await note.pressSequentially('对照 [[tail')
  const pick = page.locator('#refpick')
  await pick.locator('[role=option]').first().waitFor()
  if (shots) await page.screenshot({ path: shots + '/refs-pick.png' })
  await page.keyboard.press('ArrowDown'); await page.keyboard.press('Enter')
  assert.equal(await note.inputValue(), '对照 [[tail/v3]]')
  assert.equal(await pick.count(), 0)
  await form.getByRole('button', { name: '保存' }).click(); await form.waitFor({ state: 'detached' })
  assert.deepEqual(sent.find(s => s[0] === 'finding')[1], { scope: hub, kind: 'phenomenon', title: '门控影响尾部', body: `对照 [[tail/v3]]\n\n> Another paragraph with words.\n\n出处：[[paper:${id(8)}#s-1.p2]]` })
  // The library shows both directions, and a window leads to the entry in its panel.
  await record.locator('.xdl .lk-find').click(); await win.getByRole('button', { name: '在面板中打开' }).click()
  await win.waitFor({ state: 'detached' })
  const library = page.locator('[data-live-library]')
  await library.locator('.xbody .lk-var').waitFor()
  assert.match(await library.locator('[data-refs-of="finding:' + id(6) + '"]').innerText(), /引用了[\s\S]*被引用/)
  if (shots) await page.screenshot({ path: shots + '/refs-library.png' })
  // On a phone the window takes the width of the screen.
  await library.locator('.xbody .lk-var').click(); await win.locator('.refrel').waitFor()
  await page.setViewportSize({ width: 390, height: 800 })
  const box = await win.boundingBox()
  if (shots) await page.screenshot({ path: shots + '/refs-phone.png' })
  assert.ok(box.x >= 0 && box.x + box.width <= 378.5 && box.y + box.height <= 800, JSON.stringify(box))
  assert.equal(await page.evaluate(() => window.hacked), undefined)
  assert.deepEqual(errors, [])
  console.log('Studio research references OK')
} finally { await browser.close() }
