// Paper reader in the packaged shell: list, body, formulas, comments, key points and background work.
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
const origin = 'https://mantle.invalid', dist = new URL('../dist/', import.meta.url)
const type = { html: 'text/html; charset=utf-8', css: 'text/css', js: 'application/javascript', woff2: 'font/woff2' }
const csp = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; " +
  "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'"
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000000'
const user = id(1), bot = id(9), now = '2026-12-22T00:00:00Z'
const evil = '<img src=x onerror="window.hacked=1">'
const paper = (n, title, more = {}) => ({ id: id(n), title, authors: ['Ada Example'], venue: '', year: 2026,
  arxiv_id: '2601.0000' + n, doi: null, entry_id: null, scope_id: null, page_count: 3, parse_status: 'ready',
  parse_stage: 'save', parse_progress: 1, parse_error: null, parse_attempts: [], parser: 'latex', structure_version: 1,
  assist: {}, reading_status: 'unread', version: 1, created_at: now, updated_at: now, ...more })
const row = p => ({ ...p, progress: 0, read_at: null, keys: 0, proposed: 1, comments: 0 })
const block = (seq, kind, anchor, text, more = {}) => ({ seq, kind, anchor, text, section_no: '', level: 0, latex: null,
  page: 1, number: null, caption: '', cells: null, media_id: null, confidence: 1, translation: null, ...more })
const papers = [paper(2, 'Small Paper ' + evil), paper(3, 'Waiting Paper', { parse_status: 'parsing',
  parse_stage: 'extract', parse_progress: .4, structure_version: 0 })]
const blocks = [
  block(0, 'heading', 's-1', 'Method', { section_no: '1', level: 1 }),
  block(1, 'para', 's-1.p1', 'We minimise $x^2$ as in Eq. (1) ' + evil, { translation: '我们最小化 $x^2$。' + evil }),
  block(2, 'equation', 'eq-1', '', { latex: 'E = mc^2', number: '1' }),
  block(3, 'para', 's-1.p2', 'A second paragraph nobody has translated.'),
]
const mark = (n, kind, more) => ({ id: id(n), paper_id: id(2), anchor: 's-1.p1', kind, start: 0, end: 11, quote: 'We minimise',
  category: null, summary: '', body: '', status: 'active', created_by: { kind: 'user', id: user }, orphaned: false,
  version: 1, created_at: now, updated_at: now, replies: [], ...more })
const marks = [mark(20, 'key', { category: 'method', summary: '最小化平方', status: 'proposed', created_by: { kind: 'bot', name: '论文解析员' } })]
const json = {
  '/v1/auth/session': { user_id: user, csrf_token: 'fixture' }, '/v1/me': { username: 'fixture' },
  '/v1/daily/calendar': { events: [], marks: [] }, '/v1/scopes': { items: [], next_cursor: null }, '/v1/duties': {},
  '/v1/bots': [{ id: bot, name: '论文解析员', slug: 'paper-reader', status: 'active', projects: ['user:' + user + '/domain:research'] }],
  '/v1/workspaces/bootstrap': ['research', 'learning', 'daily'].map(key => ({ key, bot_ids: key === 'research' ? [bot] : [],
    bots: key === 'research' ? [{ bot_id: bot, primary: true }] : [], scope_id: 'user:' + user + '/domain:' + key, hub_id: key })),
}

try {
  const page = await browser.newPage({ offline: true, serviceWorkers: 'block', viewport: { width: 1600, height: 1000 } })
  page.setDefaultTimeout(6500)
  const errors = [], sent = []
  let down = false
  page.on('pageerror', e => errors.push(e.message))
  await page.route('**/*', async route => {
    const r = route.request(), url = new URL(r.url()), path = url.pathname
    if (url.origin !== origin) return route.abort()
    if (path.startsWith('/studio/')) {
      const name = path.slice(8) || 'index.html', file = new URL(name, dist)
      if (!existsSync(file)) return route.fulfill({ status: 404, body: '' })
      return route.fulfill({ body: readFileSync(file), contentType: type[name.split('.').pop()],
        headers: name === 'index.html' ? { 'Content-Security-Policy': csp } : {} })
    }
    if (!path.startsWith('/v1/papers')) return route.fulfill({ json: json[path] ?? [] })
    if (down) return route.fulfill({ status: 503, json: { error: { code: 'unavailable' } } })
    const rest = path.slice('/v1/papers'.length), body = r.postDataJSON?.()
    if (r.method() !== 'GET') sent.push([r.method(), rest, body])
    if (rest === '') return route.fulfill({ json: papers.map(row) })
    if (rest === '/notes') return route.fulfill({ json: [] })
    if (!rest.startsWith('/' + id(2))) return route.fulfill({ status: 404, json: { error: { code: 'not_found' } } })
    const sub = rest.slice(37)
    if (sub === '') return route.fulfill({ json: { paper: papers[0], headings: [blocks[0]], artifacts: [blocks[2]], blocks: 4,
      text_chars: 60, reading: { last_anchor: '', progress: 0, updated_at: null }, translated: 1, translatable: 2 } })
    if (sub === '/blocks') return route.fulfill({ json: { structure_version: 1, items: blocks, next: null } })
    if (sub === '/marks' && r.method() === 'GET') return route.fulfill({ json: marks })
    if (sub === '/marks') { marks.push(mark(21, 'comment', body)); return route.fulfill({ status: 201, json: marks.at(-1) }) }
    if (sub === '/marks/' + id(20)) { Object.assign(marks[0], body, { version: 2 }); return route.fulfill({ json: marks[0] }) }
    if (sub === '/delegate') {
      papers[0] = { ...papers[0], assist: { translate: { status: 'running', done: 1, total: 2, bot: '论文解析员', at: new Date().toISOString() } } }
      return route.fulfill({ status: 202, json: papers[0] })
    }
    return route.fulfill({ status: 204, body: '' })
  })
  await page.goto(origin + '/studio/')

  const root = page.locator('[data-papers="paper"]')
  await root.getByText('2 篇').waitFor()
  await root.getByText('提取文字与图表 40%').waitFor()
  await root.locator('[data-paper-search]').fill('small')
  assert.equal(await root.locator('.prow').count(), 1)
  await root.locator('.prow').click()

  // The body: text stays text, formulas render under the strict CSP, translations sit below.
  await root.locator('.katex').first().waitFor()
  assert.equal(await root.locator('img[src="x"]').count(), 0)
  await root.getByText('我们最小化').waitFor()
  await root.locator('#p-eq-1 .katex-display').waitFor()

  // A proposed key point is only kept once the reader confirms it.
  await root.getByRole('tab', { name: /重点/ }).click()
  await root.locator('[data-pa="accept"]').first().click()
  await page.waitForFunction(() => !document.querySelector('[data-papers="paper"] mark.prop'))
  assert.deepEqual(sent.find(x => x[0] === 'PATCH')?.[2]?.status, 'accepted')

  // A comment on a whole block.
  await root.locator('#p-eq-1').hover()
  await root.locator('#p-eq-1 [data-pa="comment"]').click()
  await root.locator('[data-pform="new"] textarea').fill('核对量纲 ' + evil)
  await root.locator('[data-pform="new"] .primary').click()
  await root.locator('.cmc').getByText('核对量纲').waitFor()
  assert.equal(sent.find(x => x[1].endsWith('/marks'))[2].anchor, 'eq-1')

  // The highlight says what kind of point it is, and so do the outline and the summary on top.
  assert.equal(await root.locator('.en mark[data-label]').first().getAttribute('data-label'), '方法')
  await root.locator('.pbrief').getByText('最小化平方').waitFor()
  await root.getByRole('tab', { name: /图表/ }).click()
  await root.locator('.fc-equation .mini .katex').waitFor()

  // The part being read is translated on its own; asking for everything says so and cannot be started twice.
  await page.waitForFunction(() => document.querySelector('.pwork'))
  const auto = sent.find(x => x[1].endsWith('/delegate') && x[2].task === 'translate')[2]
  assert.deepEqual([auto.anchor, auto.whole], ['s-1.p2', undefined])
  assert.equal(await root.locator('[data-pa="delegate"][data-task="translate"]').count(), 0)
  await root.locator('.pwork').getByText('1 / 2').waitFor()
  papers[0] = { ...papers[0], assist: { translate: { status: 'done', done: 1, total: 2, bot: '论文解析员', at: new Date().toISOString() } } }
  await root.locator('[data-pa="delegate"][data-task="translate"]').click()
  await root.locator('.pwork').waitFor()
  const asked = sent.filter(x => x[1].endsWith('/delegate') && x[2].task === 'translate')
  assert.equal(asked.length, 2)
  assert.equal(asked[1][2].whole, true)

  // Leaving and returning keeps the reader; an outage keeps the last text on screen.
  down = true
  await page.locator('.ws-list [data-ws="daily"]').click()
  await page.locator('.ws-list [data-ws="research"]').click()
  await root.getByText('我们最小化').waitFor()
  assert.equal(await page.evaluate(() => window.hacked), undefined)
  assert.deepEqual(errors, [])
  console.log('Paper reader browser checks passed')
} finally {
  await browser.close()
}
