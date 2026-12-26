// Checked sources in a draft: numbers, the card, the way to each source, the list, and names instead of paths.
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
const evil = '<img src=x onerror="window.hacked=1">', path = '/home/ubuntu/work/tools/count_splits.py'
const object = (kind, n, ref, title) => ({ kind, id: id(n), ref, title, status: '', summary: '', updated_at: now })
const cite = (number, more) => ({ number, state: 'checked', quote: '', ref: '', object: null, device_id: null, device_name: '', path: '', line: null, bot_id: id(3), checked_at: now, ...more })
const sources = [
  cite(3, { path, line: 41, device_id: id(20), device_name: 'GPU-1', quote: "assert not train & val  # " + evil }),
  cite(4, { path, line: 58, device_id: id(20), device_name: 'GPU-1', quote: 'scenes = 1335' }),
  cite(8, { path: '/home/ubuntu/work/out/count.txt', line: 2, device_name: '旧机器', quote: 'val 385', kept: true }),
  cite(5, { ref: `paper:${id(8)}#s-4.p2`, object: object('paper', 8, 'paper:' + id(8), 'SpatialLM'), quote: 'We split by room.' }),
  cite(6, { ref: 'F-01', object: object('finding', 6, 'F-01', '尾部召回下降'), quote: '下降 3 点', state: 'changed' }),
  cite(7, { path: '/data/old.csv', line: 1, device_name: '旧机器', quote: 'a,b', state: 'gone' }),
]
const text = `# 3DSSG 划分\ntrain 与 val 的房间不重叠[^s3]。共 1,335 个场景[^s4][^s5]，尾部会更难[^推论:s3,s6]。\n\n- 旧统计[^s7]，保存过原件的[^s8]\n- 参考 \`${path}\` 和 \`/home/ubuntu/work/data/\`，运行 \`python a.py\`\n- 这一条说了很长的一段话，但是没有写明它是从哪里来的，所以要数出来\n\n未知记号[^s99]与脚注[^1]照原样。`
const draft = { id: id(30), scope_id: hub, bot_id: id(3), tool: 'research.doc.draft', status: 'pending', version: 1, created_at: now, decided_at: null, run_id: id(31) }
const file = Array.from({ length: 80 }, (_, i) => i === 40 ? '    ' + sources[0].quote : i === 57 ? 'scenes = 1335' : 'line_' + (i + 1)).join('\n')
const json = {
  '/v1/auth/session': { user_id: owner, csrf_token: 'fixture' }, '/v1/me': { username: 'fixture' }, '/v1/daily/calendar': { events: [], marks: [] }, '/v1/duties': {},
  '/v1/bots': [{ id: id(3), slug: 'writer', name: '资料员', status: 'active', color: '#4f46e5', home_device: id(20), runtime: { kind: 'native' }, tools: [], projects: [hub], sidebar: [], model_profiles: {}, permission_mode: { preset: 'custom', rules: [] }, version: 1 }],
  '/v1/workspaces/bootstrap': ['research', 'daily', 'learning'].map(key => ({ key, title: key, scope_id: root + '/domain:' + key, hub_id: root + '/domain:' + key + '/project:hub', group_id: null, bot_ids: [], created: [] })),
  '/v1/scopes': { items: [{ id: hub, kind: 'project', parent_id: parent, owner_kind: 'user', owner_id: owner, status: 'active', title: '场景图' }], next_cursor: null },
  '/v1/research/candidates': [draft], ['/v1/research/candidates/' + draft.id]: { ...draft, proposal: { kind: 'domain', name: '3DSSG 划分', summary: '划分规则', text } },
  '/v1/notifications': { items: [] }, '/v1/documents': { items: [], next_cursor: null }, '/v1/research/queue': { scope_id: hub, revision: 1, running: [], queued: [], recent: [] },
  '/v1/devices': { items: [{ id: id(20), name: 'GPU-1', health: 'online' }] }, '/v1/comments': { items: [], revision: null, next_cursor: null },
  ['/v1/research/refs/finding/' + id(6)]: { object: sources[3].object, body: '下降 5 点', facts: {}, out: [], into: [] },
}
try {
  const page = await browser.newPage({ viewport: { width: 1500, height: 940 }, offline: true, serviceWorkers: 'block' })
  page.setDefaultTimeout(6000)
  const errors = [], asked = []
  page.on('pageerror', e => errors.push(e.message))
  await page.addInitScript(() => {
    localStorage.setItem('mwb.lay13.research', JSON.stringify({ name: '自定义', root: { t: 'grp', id: 'a', tabs: ['kb', 'paper'], act: 'kb' } }))
    localStorage.setItem('mwb.asst', 'false')
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: async value => { window.copied = value } } })
  })
  await page.route('**/*', async route => {
    const r = route.request(), url = new URL(r.url()), at = url.pathname
    if (url.origin !== origin) return route.abort()
    if (at.startsWith('/studio/')) {
      const name = at.slice(8) || 'index.html', found = new URL(name, dist)
      return existsSync(found) ? route.fulfill({ body: readFileSync(found), contentType: type[name.split('.').pop()], headers: name === 'index.html' ? { 'Content-Security-Policy': csp } : {} }) : route.fulfill({ status: 404, body: '' })
    }
    if (at === '/v1/research/refs/citations') { const body = r.postDataJSON(); assert.equal(body.scope, hub); asked.push(body.numbers); return route.fulfill({ json: sources.filter(s => body.numbers.includes(s.number)) }) }
    if (at === '/v1/research/refs/citations/copy') { assert.deepEqual(r.postDataJSON(), { scope: hub, number: 8 }); return route.fulfill({ json: { name: 'count.txt', text: 'train 1061\nval 385\n', line: 2, quote: 'val 385', checked_at: now } }) }
    if (at === '/v1/research/refs/citations/keep') { const { numbers } = r.postDataJSON(); assert.deepEqual(numbers, [3, 4]); sources[0].kept = true; return route.fulfill({ json: { kept: [3], changed: [], failed: [4] } }) }
    if (at === '/v1/research/refs/resolve') return route.fulfill({ json: r.postDataJSON().refs.map(ref => ({ ref, object: null, excerpt: null })) })
    if (at.startsWith(`/v1/devices/${id(20)}/files/`)) {
      if (at.endsWith('/stat')) return route.fulfill({ json: { path, name: 'count_splits.py', kind: 'file', size: file.length, mtime: now, sha256: 'a'.repeat(64) } })
      if (at.endsWith('/content')) return route.fulfill({ body: file, headers: { 'X-File-Size': String(file.length) } })
    }
    return route.fulfill({ json: json[at] ?? [] })
  })
  await page.goto(origin + '/studio/')
  await page.locator('.kbdraft [data-kb=draft]').click()
  const doc = page.locator('.kbmd').first(), marks = doc.locator('.cn:not(.cites .cn)'), win = page.locator('.refw.citew'), pop = page.locator('.refpop.citew')
  await doc.locator('.cites').waitFor()
  // One number for each source, in the order of the text; other brackets stay as written.
  assert.deepEqual(await marks.allInnerTexts(), ['1', '1', '2', '推论', '4', '5'])
  assert.match(await doc.innerText(), /未知记号\[\^s99\]与脚注\[\^1\]照原样/)
  assert.deepEqual([...new Set(asked.flat())].sort((a, b) => a - b), [3, 4, 5, 6, 7, 8, 99])
  assert.match(await doc.locator('.citebar').innerText(), /5 个来源[\s\S]*2 个没对上[\s\S]*1 个文件只在设备上，存一份[\s\S]*2 段没有标出处/)
  assert.equal(await doc.locator('.cites li').count(), 5)
  assert.match(await doc.locator('.cites').innerText(), /count_splits\.py[\s\S]*GPU-1 · 引用了 2 处[\s\S]*SpatialLM[\s\S]*第 4 节第 2 段[\s\S]*F-01 尾部召回下降[\s\S]*原文已变[\s\S]*old\.csv[\s\S]*来源已删除/)
  // Paths are names; a command stays code.
  assert.deepEqual(await doc.locator('.cpath>span:last-child').allInnerTexts(), ['count_splits.py', 'data'])
  assert.equal(await doc.locator('.cpath').first().getAttribute('title'), path)
  assert.equal(await doc.locator('code').innerText(), 'python a.py')
  if (shots) await page.screenshot({ path: shots + '/cites-draft.png' })
  await marks.nth(3).hover(); await pop.waitFor()
  assert.match(await pop.innerText(), /推论，依据下面的来源[\s\S]*第 41 行[\s\S]*来源改过了，现在找不到这句/)
  if (shots) await page.screenshot({ path: shots + '/cites-hover.png' })
  // Its card, and from there the file with the quoted line marked.
  await marks.first().click(); await win.waitFor()
  assert.equal(await pop.count(), 0)
  assert.match(await win.innerText(), /count_splits\.py[\s\S]*GPU-1 · 第 41 行[\s\S]*引用时核对过，原文有这句/)
  if (shots) await page.screenshot({ path: shots + '/cites-card.png' })
  await win.getByRole('button', { name: '复制原句' }).click()
  assert.equal(await page.evaluate(() => window.copied), sources[0].quote)
  await page.keyboard.press('Escape'); assert.equal(await win.count(), 0)
  await marks.nth(1).click(); await win.getByRole('button', { name: '打开原文' }).click()
  await page.locator('.frbox .fpcode').waitFor()
  await page.waitForFunction(() => [...(CSS.highlights.get('fr-now') || [])].some(r => r.toString() === 'scenes = 1335'))
  if (shots) await page.screenshot({ path: shots + '/cites-file.png' })
  await page.locator('.frbox [data-fp=close]').click()
  // The device is gone; the file is not (0019 §7).
  await marks.nth(5).click(); await win.waitFor()
  assert.match(await win.innerText(), /已存原件 · 第 2 行[\s\S]*旧机器：\/home\/ubuntu\/work\/out\/count\.txt[\s\S]*设备不在也能看/)
  assert.equal(await win.getByRole('button', { name: '设备上现在的文件' }).count(), 0)
  await win.getByRole('button', { name: '打开原文' }).click()
  await page.locator('.libwin .fpcode').waitFor()
  await page.waitForFunction(() => [...(CSS.highlights.get('fr-now') || [])].some(r => r.toString() === 'val 385'))
  if (shots) await page.screenshot({ path: shots + '/cites-copy.png' })
  await page.locator('.libwin [data-fp=close]').click()
  assert.equal(await page.evaluate(() => CSS.highlights.has('fr-now')), false)
  // Older citations: their files are read once more and kept.
  await doc.locator('.citebar [data-cb=keep]').click()
  await page.getByText('已存下 1 处引用的原件；1 处没有读到，设备上线后再试').waitFor()
  // From the line at the top to what is wrong, and from the list back into the text.
  await doc.locator('.citebar .warn').click()
  assert.equal(await marks.nth(3).evaluate(x => x === document.activeElement), true)
  await doc.locator('.cites [data-cb=back]').nth(1).click()
  assert.equal(await marks.nth(2).evaluate(x => x === document.activeElement), true)
  // A changed entry opens in its own window with what it says now.
  await doc.locator('.cites li').nth(2).locator('button').last().click(); await win.getByRole('button', { name: '打开原文' }).click()
  await page.locator('.refw:not(.citew)').getByText('下降 5 点').waitFor()
  await page.keyboard.press('Escape')
  await doc.locator('.cites li').nth(3).locator('button').last().click(); await win.waitFor()
  assert.equal(await win.getByRole('button', { name: '打开原文' }).count(), 0)
  // A phone: the card takes the width, the page does not scroll sideways.
  await page.setViewportSize({ width: 390, height: 800 })
  const box = await win.boundingBox()
  assert.ok(box.x >= 0 && box.x + box.width <= 390.5 && box.y + box.height <= 800, JSON.stringify(box))
  if (shots) await page.screenshot({ path: shots + '/cites-phone.png' })
  assert.equal(await page.evaluate(() => window.hacked), undefined)
  assert.deepEqual(errors, [])
  console.log('Studio research citations OK')
} finally { await browser.close() }
