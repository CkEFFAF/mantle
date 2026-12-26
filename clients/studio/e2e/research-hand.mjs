// Handing research objects to a Bot, reading what Bots suggest, keeping or refusing it, and deleting (0023 §4–§5).
import { acceptAsks } from './asks.mjs'
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const origin = 'https://mantle.invalid', dist = new URL('../dist/', import.meta.url), shots = process.env.SHOTS
const type = { html: 'text/html; charset=utf-8', css: 'text/css', js: 'application/javascript', woff2: 'font/woff2' }
const csp = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'"
const id = n => '12345678-0000-4000-8000-' + String(n).padStart(12, '0'), now = '2026-12-25T08:00:00Z'
const owner = id(1), root = 'user:' + owner, domain = root + '/domain:', hub = domain + 'research/project:hub'
const evil = '<img src=x onerror="window.hacked=1">'
const origin0 = `## 现象\n\n尾部类别的召回偏低 ${evil}\n\n## 做法\n\n- 显式建模接触\n- 门控融合\n\n` + '较长的一段说明，讲清楚为什么值得做。'.repeat(40)
const variant = { id: id(5), idea_id: id(4), parent_id: null, title: '保留尾部', slug: 'v3', status: 'done', code_refs: [], change_summary: '**损失**加权', result_summary: '', version: 4, metric_summary: {}, created_at: now }
const idea = { id: id(4), scope_id: hub, title: '显式接触几何', slug: 'contact', status: 'active', tags: [], origin: origin0, conclusion: '', created_at: now, version: 3, variants: [variant] }
const finding = { id: id(6), scope_id: hub, code: 'F-01', kind: 'problem', status: 'open', title: '尾部召回下降', body: '需要复核', evidence: [], version: 2 }
const bots = [['研究伙伴', 'research-partner', 21], ['实验员', 'lab-runner', 22]].map(([name, slug, n]) => ({ id: id(n), name, slug, status: 'active', projects: [hub], runtime: { kind: 'native' }, version: 1 }))
const space = (key, n, ids) => ({ id: id(n), key, title: key, icon: key, scope_id: domain + key, hub_id: domain + key + '/project:hub', idx: n, hidden: false, version: 1, settings: {}, group_id: ids.length ? id(n + 20) : null, bot_ids: ids,
  bots: ids.map((bot_id, i) => ({ bot_id, primary: true, idx: i, pending: 0, running: 0, automations: 0 })) })
const spaces = [space('research', 10, bots.map(b => b.id)), space('learning', 11, []), space('daily', 12, [])]
const ask = (n, tool, target) => ({ id: id(n), scope_id: hub, bot_id: bots[0].id, tool, target, summary: '', status: 'pending', version: 1, created_at: now })
const proposals = {
  [id(40)]: { id: id(4), version: 3, origin: '## 现象\n\n尾部类别的召回偏低，证据见 F-01。', status: 'active' },
  [id(41)]: { id: id(6), version: 1, body: '新的描述' },
}
let asks = [ask(40, 'research.idea.update', 'idea:' + id(4)), ask(41, 'research.finding.update', 'finding:' + id(6))], refuse = ''
const json = {
  '/v1/auth/session': { user_id: owner, csrf_token: 'fixture' }, '/v1/me': { username: 'fixture' }, '/v1/daily/calendar': { events: [], marks: [] }, '/v1/duties': {}, '/v1/bots': bots,
  '/v1/workspaces': spaces, '/v1/workspaces/bootstrap': spaces, '/v1/notifications': { items: [] },
  '/v1/scopes': { items: [{ id: hub, kind: 'project', parent_id: domain + 'research', owner_kind: 'user', owner_id: owner, status: 'active', title: '3DSSG' }], next_cursor: null },
  '/v1/research/ideas': [idea], ['/v1/research/ideas/' + id(4)]: idea, ['/v1/research/variants/' + id(5)]: variant,
  '/v1/research/findings': [finding], ['/v1/research/findings/' + id(6)]: finding,
  '/v1/research/queue': { scope_id: hub, revision: 1, running: [], queued: [], recent: [] }, '/v1/documents': { items: [], next_cursor: null },
  '/v1/research/lookup': { scope: hub, operation: 'research.backlinks', items: [] },
}
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  const page = await browser.newPage({ viewport: { width: 1600, height: 950 }, offline: true, serviceWorkers: 'block' })
  page.setDefaultTimeout(6000)
  const errors = [], sent = []
  page.on('pageerror', e => errors.push(e.message))
  await page.addInitScript(() => localStorage.setItem('mwb.lay13.research', JSON.stringify({ name: '自定义', root: { t: 'split', id: 's', dir: 'row', r: .5, a: { t: 'grp', id: 'a', tabs: ['exprec'], act: 'exprec' }, b: { t: 'grp', id: 'b', tabs: ['kb', 'exp'], act: 'kb' } } })))
  await page.route('**/*', async route => {
    const r = route.request(), url = new URL(r.url()), path = url.pathname, body = ['GET', 'DELETE'].includes(r.method()) ? null : r.postDataJSON()
    if (url.origin !== origin) return route.abort()
    if (path.startsWith('/studio/')) {
      const name = path.slice(8) || 'index.html', file = new URL(name, dist)
      return existsSync(file) ? route.fulfill({ body: readFileSync(file), contentType: type[name.split('.').pop()], headers: name === 'index.html' ? { 'Content-Security-Policy': csp } : {} }) : route.fulfill({ status: 404, body: '' })
    }
    if (r.method() === 'DELETE') { sent.push(['delete', path + url.search]); return refuse ? route.fulfill({ status: 409, json: { error: { code: 'state_conflict', details: { reason: refuse } } } }) : route.fulfill({ status: 204, body: '' }) }
    if (path === '/v1/research/candidates') { assert.equal(url.searchParams.get('scope'), hub); return route.fulfill({ json: asks }) }
    if (path.startsWith('/v1/research/candidates/')) {
      const [key, act] = path.split('/').slice(4), c = asks.find(x => x.id === key)
      if (!act) return route.fulfill(c ? { json: { ...c, proposal: proposals[key] } } : { status: 404, json: {} })
      sent.push([act, key, body]); asks = asks.filter(x => x.id !== key); return route.fulfill({ json: { ...c, status: 'accepted' } })
    }
    if (r.method() === 'POST' && /\/messages$/.test(path)) { sent.push(['message', path, body]); return route.fulfill({ status: 202, json: { id: id(90), message_id: id(90) } }) }
    return route.fulfill({ json: json[path] ?? [] })
  })
  const shot = name => shots ? page.screenshot({ path: `${shots}/hand-${name}.png` }) : null
  await page.goto(origin + '/studio/')
  const record = page.locator('[data-live-archive]').first(), win = page.locator('.handw,.askw')

  // The record reads as a document: headings and lists, folded while long, and nothing in it runs.
  const text = record.locator('.xorigin .xmd')
  await record.locator('.xmore > summary').click()
  await text.locator('li').first().waitFor()
  assert.doesNotMatch(await text.innerText(), /##/)
  assert.equal(await record.locator('img').count(), 0)
  assert.ok((await text.boundingBox()).height <= 262)
  await shot('record')
  await record.getByRole('button', { name: '展开全文' }).click()
  await record.getByRole('button', { name: '收起' }).waitFor()
  assert.ok((await text.boundingBox()).height > 262)
  await record.getByRole('button', { name: '收起' }).click()

  // A Bot is picked and told what to do; that is a real message with its name in the group chat.
  await record.locator('[data-hand="idea:' + id(4) + '"]').click(); await win.waitFor()
  assert.deepEqual(await win.locator('[data-hw-to]').allInnerTexts().then(all => all.map(x => x.trim())), ['@研究伙伴', '@实验员'])
  await win.getByRole('button', { name: '交给它' }).click()
  assert.match(await win.getByRole('alert').innerText(), /先写一句/)
  await win.locator('[data-hw-tip]').first().click()
  await win.getByRole('radio', { name: '@实验员' }).click()
  await shot('window')
  await win.getByRole('button', { name: '交给它' }).click()
  await win.getByRole('status').waitFor()
  const [, at, message] = sent.find(s => s[0] === 'message')
  assert.equal(at, `/v1/conversations/${id(30)}/messages`)
  assert.match(JSON.stringify(message), /@实验员 请处理 \[\[contact\]\]「显式接触几何」：\\n改短：只留一两句来由/)
  await win.getByRole('button', { name: '好', exact: true }).click(); await win.waitFor({ state: 'detached' })

  // What a Bot suggests waits next to the thing, with what changes; accepting it sends exactly that version.
  const wait = record.locator('.askrow')
  assert.match(await wait.innerText(), /研究伙伴 提议修改想法/)
  await wait.getByRole('button', { name: '看改动' }).click()
  await win.locator('.refmd h2,.refmd h3,.refmd h4').first().waitFor()
  await shot('suggestion')
  await win.getByRole('button', { name: '对照原文' }).click()
  assert.match(await win.locator('.askd ins').first().innerText(), /证据见 F-01/)
  await shot('compare')
  await win.getByRole('button', { name: '采纳' }).click(); await win.waitFor({ state: 'detached' })
  assert.deepEqual(sent.at(-1), ['apply', id(40), { scope: hub, version: 1 }])
  await wait.waitFor({ state: 'detached' })

  // The library: every group starts a new one, every entry can be handed over or deleted.
  const library = page.locator('[data-live-library]')
  const open = () => library.getByRole('button', { name: '浏览' }).click()
  await open(); await library.locator('[data-library-entry]').first().waitFor()
  for (const key of ['doc:new', 'manual:new', 'finding:new', 'claim:new']) assert.ok(await library.locator(`[data-hand="${key}"]`).count(), key)
  await shot('library')
  await library.locator('[data-library-entry="finding:' + id(6) + '"]').first().click()
  await library.locator('[data-hand="finding:' + id(6) + '"]').waitFor()
  // It was written against an older version, so it cannot be kept as it is.
  await library.locator('.askrow').getByRole('button', { name: '看改动' }).click()
  await win.getByText(/不能直接采纳/).waitFor()
  assert.ok(await win.getByRole('button', { name: '采纳' }).isDisabled())
  await shot('stale')
  await win.getByRole('button', { name: '关闭' }).click()
  await shot('entry')

  // Deleting asks first and says why when it cannot.
  page.on('dialog', d => void d.accept()); await acceptAsks(page)
  await library.locator('[data-del="finding:' + id(6) + '"]').click()
  await page.getByText('已删除').waitFor()
  assert.deepEqual(sent.at(-1), ['delete', `/v1/research/findings/${id(6)}?version=2`])
  refuse = 'test_eval'
  await record.locator('[data-del="variant:' + id(5) + '"]').first().click()
  await page.getByText('它有测试集评测').waitFor()
  assert.deepEqual(sent.at(-1), ['delete', `/v1/research/variants/${id(5)}?version=4`])

  // At the width of a phone the window still fits.
  await record.locator('[data-hand="variant:' + id(5) + '"]').first().click(); await win.waitFor()
  await page.setViewportSize({ width: 390, height: 800 })
  const box = await win.boundingBox()
  assert.ok(box.width <= 390, JSON.stringify(box))
  await shot('phone')
  assert.equal(await page.evaluate(() => window.hacked), undefined)
  assert.deepEqual(errors, [])
  console.log('research hand ok')
} finally { await browser.close() }
