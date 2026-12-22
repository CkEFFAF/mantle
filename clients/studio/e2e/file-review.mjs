// Files a bot changed, in the real shell and offline: the list in its reply, the window with comments, changes,
// editing and "let the bot change this part" for each kind of file, and sending work to a device with @.
import assert from 'node:assert/strict'
import { existsSync, mkdirSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { deflateSync, crc32 } from 'node:zlib'
import { createHash } from 'node:crypto'
import { fulfillLearningAsset } from './learning-asset.mjs'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000888'
const me = id(1), lab = id(2), laptop = id(3), off = id(4), coder = id(10), writer = id(11), direct = id(20), group = id(21), prefix = 'user:' + me + '/domain:'
const bot = (key, name, more) => ({ name, id: key, slug: 'b' + key.slice(6, 8), status: 'active', role: 'research', version: 1, instructions: '', projects: [], runtime: { kind: 'native' }, model_profiles: {}, allowed_devices: [], home_device: null, ...more })
const bots = [bot(coder, '写码助手', { runtime: { kind: 'acp', device_id: laptop, agent: 'codex-local', cwd: '/home/me/work' } }), bot(writer, '写作助手', { allowed_devices: [lab] })]
const spaces = ['research', 'learning', 'daily'].map((key, n) => ({ id: id(90 + n), key, title: ['科研', '学习', '日常'][n], icon: key, scope_id: prefix + key, hub_id: prefix + key + '/project:hub', idx: n, hidden: false, version: 1, settings: {},
  group_id: n ? null : group, bot_ids: n ? [] : [coder, writer], bots: n ? [] : [coder, writer].map((bot_id, idx) => ({ bot_id, idx, primary: true, pending: 0, running: 0, automations: 0 })) }))
const devices = [[lab, '3090 服务器', 'online'], [laptop, '笔记本', 'online'], [off, '旧电脑', 'offline']].map(([key, name, status]) => ({ id: key, name, status, revoked_at: null, shared_by: null }))

const office = name => readFileSync(new URL('./fixtures-office/' + name, import.meta.url))
const chunk = (type, data) => { const body = Buffer.concat([Buffer.from(type), data]), out = Buffer.alloc(body.length + 8); out.writeUInt32BE(data.length); body.copy(out, 4); out.writeUInt32BE(crc32(body), body.length + 4); return out }
const head = Buffer.alloc(13); head.writeUInt32BE(400, 0); head.writeUInt32BE(200, 4); head.set([8, 0, 0, 0, 0], 8)
const png = Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', head), chunk('IDAT', deflateSync(Buffer.alloc(401 * 200, 200))), chunk('IEND', Buffer.alloc(0))])
const pdf = (() => {
  const text = 'BT /F1 24 Tf 40 700 Td (Scene graphs are useful) Tj ET', parts = ['<</Type/Catalog/Pages 2 0 R>>', '<</Type/Pages/Kids[3 0 R]/Count 1>>', '<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>',
    `<</Length ${text.length}>>stream\n${text}\nendstream`, '<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>']
  let out = '%PDF-1.4\n'; const spots = parts.map((p, i) => { const at = out.length; out += `${i + 1} 0 obj${p}endobj\n`; return at }), start = out.length
  return Buffer.from(out + `xref\n0 6\n0000000000 65535 f \n${spots.map(n => String(n).padStart(10, '0') + ' 00000 n \n').join('')}trailer<</Size 6/Root 1 0 R>>\nstartxref\n${start}\n%%EOF`)
})()
const W = '/home/me/work/'
const contents = { 'train.py': '# 训练😀\r\nlr = 0.1\r\nepochs = 5\r\nprint(lr)\r\n', '说明.md': '# 结果\n\n我们的 **方法** 有效。\n', '报告.docx': office('report.docx'), '表格.xlsx': office('table.xlsx'), '图.png': png, '论文.pdf': pdf }
const files = [{ path: W + 'train.py', op: 'edit', added: 2, removed: 1, diff: '@@ -1,3 +1,4 @@\n # 训练😀\n-lr = 1\n+lr = 0.1\n+epochs = 5\n print(lr)' }, { path: W + '说明.md', op: 'create', added: 3, removed: 0, diff: '@@ -1,0 +1,3 @@\n+# 结果' },
  ...['报告.docx', '表格.xlsx', '图.png', '论文.pdf'].map(n => ({ path: W + n, op: 'edit' })), { path: W + 'gone.txt', op: 'delete', added: 0, removed: 1, diff: '@@ -1,1 +1,0 @@\n-bye' }].map(i => ({ device_id: laptop, ...i }))
const at = n => new Date(Date.UTC(2026, 11, 22, 1, n)).toISOString()
const say = (n, kind, author, content) => ({ id: id(200 + n), conversation_id: direct, author_kind: kind, author_id: author, role: 'user', content, status: 'complete', reply_to: null, created_at: at(n), author_name: null, author_of: null })
const messages = { [direct]: [say(1, 'user', me, [{ type: 'text', text: '把学习率改小' }]),
  say(2, 'bot', coder, [{ type: 'text', text: '改了 `train.py:2` 和 [说明](/home/me/work/说明.md)，日志在 `/home/me/run/out.log`，跑 `python x` 。' }, { type: 'files', items: files }])], [group]: [] }
const chats = [{ id: direct, kind: 'direct', scope_id: 'user:' + me, title: null, bot_ids: [coder], archived_at: null, last_message_at: at(2), version: 1, shared: false, people: 1 },
  { id: group, kind: 'project', scope_id: spaces[0].hub_id, title: '科研群聊', bot_ids: [coder, writer], archived_at: null, last_message_at: at(1), version: 1, shared: false, people: 1 }]
let notes = [], next = 300
const sha = body => createHash('sha256').update(body).digest('hex')
const origin = 'https://mantle.invalid', dist = name => new URL('../dist/' + name, import.meta.url)
const csp = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'"
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
const shots = process.env.SHOTS
if (shots) mkdirSync(shots, { recursive: true })
try {
  const page = await (await browser.newContext({ serviceWorkers: 'block', viewport: { width: 1500, height: 900 } })).newPage()
  page.setDefaultTimeout(6000)
  const errors = [], writes = []
  page.on('pageerror', e => { errors.push(e.message); console.error(e.stack) })
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname, q = url.searchParams.get('path'), verb = request.method()
    if (url.origin !== origin) return route.abort()
    const asset = fulfillLearningAsset(route); if (asset) return asset
    const name = path === '/studio/' ? 'index.html' : decodeURIComponent(path).replace('/studio/', '')
    if (path.startsWith('/studio/') && existsSync(dist(name))) return route.fulfill({ body: readFileSync(dist(name)), headers: name === 'index.html' ? { 'content-security-policy': csp } : {}, contentType: name.endsWith('.html') ? 'text/html; charset=utf-8' : name.endsWith('.css') ? 'text/css' : 'application/javascript' })
    const reply = (json, status = 200) => route.fulfill({ json, status }), missing = () => reply({ error: { code: 'not_found' } }, 404)
    const known = { '/v1/auth/session': { user_id: me, csrf_token: 'x' }, '/v1/me': { user_id: me, username: 'alice' }, '/v1/scopes': { items: [], next_cursor: null }, '/v1/notifications': { items: [] }, '/v1/daily/calendar': { events: [], marks: [] }, '/v1/bots': bots,
      '/v1/devices': { items: devices, next_cursor: null }, '/v1/workspaces': spaces, '/v1/workspaces/bootstrap': spaces, '/v1/conversations': chats, '/v1/duties': {} }
    if (known[path] && (verb === 'GET' || path.endsWith('bootstrap'))) return reply(known[path])
    const chat = /^\/v1\/conversations\/([^/]+)\/(\w+)$/.exec(path)
    if (chat?.[2] === 'messages' && verb === 'POST') { const body = request.postDataJSON(), made = { ...say(next++ - 200, 'user', me, body.content), conversation_id: chat[1] }; writes.push({ path, body }); messages[chat[1]].push(made); return reply(made, 201) }
    if (chat?.[2] === 'messages') return reply(messages[chat[1]])
    if (chat?.[2] === 'members') return reply({ conversation_id: chat[1], title: '', version: 1, archived: false, host: true, invitations: [], people: [{ user_id: me, name: 'alice', role: 'host', joined_at: at(0), me: true, bots_open: false, bots: bots.map(b => ({ id: b.id, name: b.name, color: '#0ea5a4' })) }] })
    if (path === '/v1/comments' && verb === 'GET') return reply({ items: notes.filter(n => n.target.path === q), next_cursor: null, revision: 'r' })
    if (path === '/v1/comments') { const body = request.postDataJSON(), a = body.anchor; writes.push({ path, body }); const made = { id: id(next++), version: 1, status: 'open', target: body.target, anchor: a, thread_root: null, author_kind: 'user', author_id: me, kind: 'comment', body: body.body, replacement: null, trust: 'untrusted', created_at: at(9), updated_at: at(9), start: a.start ?? null, end: a.start === undefined ? null : a.start + [...a.quote].length, distance: 0, can_accept: false, reconcile: false, bot_status: null }; notes.push(made); return reply({ id: made.id, version: 1, status: 'open' }, 201) }
    if (path.startsWith('/v1/comments/')) { writes.push({ path, verb }); const n = notes.find(x => path.includes(x.id)); n.status = 'resolved'; return reply({ id: n.id, version: 2, status: 'resolved' }) }
    const m = /^\/v1\/devices\/([^/]+)\/(invoke|files.*)$/.exec(path)
    if (m?.[2] === 'invoke') return reply({ ok: true, data: { allowed: ['/'], home: '/home/me' }, logs: [] })
    if (m?.[2] === 'files') return reply({ path: q, entries: (q === '/home/me' ? ['work', 'data', '.cache'] : q === '/home/me/data' ? [] : ['me']).map(n => ({ name: n, kind: 'dir', size: 0, mtime: 1, target: null })), next_cursor: null, truncated: false })
    if (m) {
      const file = q.split('/').pop(), body = contents[file]; if (body === undefined) return missing()
      if (verb === 'PUT') { writes.push({ path, query: url.search, confirm: request.headers()['x-mantle-confirm'], body: request.postDataBuffer().toString() }); contents[file] = request.postDataBuffer().toString(); return reply({ path: q, content_hash: sha(contents[file]) }) }
      if (m[2] === 'files/stat') return reply({ name: file, path: q, kind: 'file', size: Buffer.byteLength(body), mtime: 1766000000, version: '1:1', content_hash: sha(body) })
      return route.fulfill({ body, headers: { 'X-File-Size': String(Buffer.byteLength(body)), 'X-File-Version': '1:1' }, contentType: file.endsWith('.png') ? 'image/png' : file.endsWith('.pdf') ? 'application/pdf' : 'application/octet-stream' })
    }
    return reply([])
  })
  await page.goto(origin + '/studio/', { waitUntil: 'networkidle' })
  const shot = name => shots && page.screenshot({ path: `${shots}/${name}.png` })
  const asst = page.locator('#asst'), ask = page.locator('#ask'), win = page.locator('.frw .frbox'), body = win.locator('.fpbody'), pop = page.locator('.frpop'), extras = page.locator('#askExtras')
  await asst.waitFor(); const side = page.locator('#side .conv'); await side.first().waitFor(); await side.filter({ hasText: '写码助手' }).first().click()

  // The reply lists what changed, with marks and counts; paths in the words open the file too.
  const card = asst.locator('.cvch')
  await card.waitFor()
  // Seven files take one quiet line until the reader opens it.
  assert.match(await card.innerText(), /^改了 7 个文件\s*\+5\s*−2$/)
  assert.ok((await card.boundingBox()).height < 40)
  await shot('review-chat')
  await card.locator('summary').click()
  assert.match(await card.innerText(), /改了 7 个文件[\s\S]*\+5[\s\S]*−2[\s\S]*train\.py[\s\S]*\+2[\s\S]*−1[\s\S]*说明\.md[\s\S]*新建[\s\S]*gone\.txt[\s\S]*删除/)
  assert.deepEqual(await asst.locator('.cvfl').evaluateAll(all => all.map(x => [x.innerText.trim().split('\n').pop(), x.dataset.path])), [['train.py:2', W + 'train.py'], ['说明', W + '说明.md'], ['/home/me/run/out.log', '/home/me/run/out.log']])
  assert.equal(await asst.locator('.cvo code').innerText(), 'python x')
  await shot('review-chat-open')

  // Changes first, then the file: select words, comment, and ask the bot for just that part.
  await card.getByText('train.py').click()
  await win.locator('.frdiff .a').nth(1).waitFor()
  assert.equal(await win.locator('.frdiff .a').first().innerText(), '2\nlr = 0.1')
  await body.locator('.fpcode code').waitFor()
  await shot('review-diff')
  const select = (text, where = '.fpbody') => page.evaluate(([text, where]) => {
    const walk = document.createTreeWalker(document.querySelector('.frbox ' + where), NodeFilter.SHOW_TEXT), nodes = []; let all = ''
    while (walk.nextNode()) if (!walk.currentNode.parentElement.closest('.fpln')) { nodes.push([all.length, walk.currentNode]); all += walk.currentNode.data }
    const i = all.indexOf(text), spot = n => { const [from, node] = nodes.findLast(x => x[0] <= n); return [node, n - from] }, r = document.createRange()
    if (i < 0) throw Error('not shown: ' + text + ' in ' + all.slice(0, 300))
    r.setStart(...spot(i)); const [node, o] = spot(i + text.length - 1); r.setEnd(node, o + 1)
    const s = getSelection(); s.removeAllRanges(); s.addRange(r)
    document.querySelector('.frbox ' + where).dispatchEvent(new PointerEvent('pointerup', { bubbles: true }))
  }, [text, where])
  await select('epochs = 5')
  await pop.getByText('第 3 行').waitFor()
  await shot('review-select')
  await pop.getByLabel('批注或修改要求').fill('太少了')
  await pop.getByRole('button', { name: '批注', exact: true }).click()
  await win.locator('.frnotes').getByText('太少了').waitFor()
  assert.deepEqual(writes.at(-1).body, { target: { device_id: laptop, path: W + 'train.py', content_hash: sha(contents['train.py']) }, anchor: { kind: 'text', quote: 'epochs = 5', start: [...'# 训练😀\r\nlr = 0.1\r\n'].length }, body: '太少了' })
  assert.match(await win.locator('.frgo').innerText(), /1\s*第 3 行/)
  assert.equal(await page.evaluate(() => [...CSS.highlights.get('fr-note')].map(String).join()), 'epochs = 5')
  await select('lr = 0.1')
  await pop.getByLabel('批注或修改要求').fill('改成 0.01')
  await pop.getByRole('button', { name: '让写码助手改' }).click()
  await page.getByText('已发给写码助手').waitFor()
  assert.deepEqual(writes.at(-1).body.content, [{ type: 'text', text: '改成 0.01' }, { type: 'file', device_id: laptop, name: '笔记本', path: W + 'train.py', at: '第 2 行', quote: 'lr = 0.1' }])
  // Changing it here: one part, then the whole file. Line endings stay as they were.
  await select('lr = 0.1')
  await pop.getByRole('button', { name: '自己改' }).click()
  await pop.getByLabel('新的内容').fill('lr = 0.02')
  await pop.getByRole('button', { name: '保存到文件' }).click()
  await body.getByText('lr = 0.02').waitFor()
  assert.equal(writes.at(-1).confirm, 'files.write')
  assert.equal(writes.at(-1).body, '# 训练😀\r\nlr = 0.02\r\nepochs = 5\r\nprint(lr)\r\n')
  await win.getByRole('button', { name: '编辑' }).click()
  await win.getByLabel('编辑 train.py').fill('a\nb\n')
  await shot('review-edit')
  await win.getByRole('button', { name: '保存', exact: true }).click()
  await body.locator('.fpcode').getByText('a\nb').waitFor()
  assert.equal(writes.at(-1).body, 'a\r\nb\r\n')
  await win.getByRole('tab', { name: /批注/ }).click()
  await win.getByRole('button', { name: '解决' }).click()
  await win.getByText('已解决 1 条').waitFor()

  // Rendered Markdown points at its source.
  const file = async name => { await win.getByRole('tab', { name: '改动' }).click(); await win.locator('.frfiles button', { hasText: name }).click(); await win.locator('.fpview header b', { hasText: name }).waitFor(); await win.getByRole('tab', { name: /批注/ }).click() }
  const note = async text => { await pop.getByLabel('批注或修改要求').fill(text); await pop.getByRole('button', { name: '批注', exact: true }).click(); await win.locator('.frnotes').getByText(text).waitFor(); return writes.at(-1).body.anchor }
  await file('说明.md'); await body.locator('.fpmd').waitFor(); await select('方法 有效')
  assert.deepEqual(await note('说清楚'), { kind: 'text', quote: '方法** 有效', start: 12 })

  // Word: words. Excel: a range of cells. Picture: a rectangle. PDF: words and a rectangle.
  await file('报告.docx'); await body.locator('.fpdoc p').first().waitFor()
  const word = (await body.locator('.fpdoc p').first().innerText()).trim().slice(0, 6)
  await select(word, '.fpdoc p')
  assert.deepEqual(await note('换个说法'), { kind: 'excerpt', quote: word, nth: 0 })
  await shot('review-word')
  const drag = async (from, to) => { await page.mouse.move(...from); await page.mouse.down(); await page.mouse.move((from[0] + to[0]) / 2, (from[1] + to[1]) / 2); await page.mouse.move(...to); await page.mouse.up() }
  await file('表格.xlsx'); const cells = body.locator('.fpgrid td'); await cells.first().waitFor()
  const mid = async spot => { const b = await spot.boundingBox(); return [b.x + b.width / 2, b.y + b.height / 2] }
  const rows = body.locator('[data-sheet="0"] .fpgrid tbody tr')
  await drag(await mid(rows.nth(0).locator('td').nth(0)), await mid(rows.nth(1).locator('td').nth(0)))
  await pop.getByText(/工作表「.+」的 A1:A2/).waitFor()
  await shot('review-cells')
  const sheet = await body.locator('[data-fp-sheet="0"]').innerText()
  assert.deepEqual(await note('核对'), { kind: 'cells', sheet, row: 1, column: 1, end_row: 2, end_column: 1 })
  assert.equal(await body.locator('.frhit').count(), 2)
  await file('图.png'); const img = body.locator('.frimg img'); await img.waitFor(); const p = await img.boundingBox()
  await drag([p.x + p.width * .25, p.y + p.height * .25], [p.x + p.width * .75, p.y + p.height * .5])
  await pop.getByText('图片选区').waitFor()
  await pop.getByLabel('批注或修改要求').fill('字放大'); await pop.getByRole('button', { name: '让写码助手改' }).click()
  await page.waitForFunction(() => document.querySelector('.frpop').hidden)
  assert.match(writes.at(-1).body.content[1].at, /^图片的一块区域（左 25% 上 25%，宽 50% 高 25%，像素 x 100 y 50，200×50）$/)
  await drag([p.x + 10, p.y + 10], [p.x + 90, p.y + 60]); const box = await note('裁掉')
  assert.equal(box.kind, 'image'); assert.ok(box.width > 0 && box.x + box.width <= 1)
  assert.equal(await body.locator('.frmark').innerText(), '1')
  await shot('review-image')
  await file('论文.pdf'); await body.locator('.textLayer span').first().waitFor()
  await select('graphs are', '.textLayer')
  const words = await note('加引用'); assert.equal(words.kind + words.page, 'pdf1'); assert.ok(words.y > .05 && words.y < .2 && words.height < .1, JSON.stringify(words))
  await shot('review-pdf')
  await win.getByRole('button', { name: '框选' }).click(); const sheet1 = await body.locator('.frpage').boundingBox()
  await drag([sheet1.x + 60, sheet1.y + 200], [sheet1.x + 260, sheet1.y + 300]); await pop.getByText('第 1 页的选区').waitFor(); await note('这里放图')
  await win.getByRole('button', { name: '把 2 条批注一起发给写码助手' }).click()
  await page.waitForTimeout(150)
  assert.deepEqual(writes.at(-1).body.content.slice(1).map(b => [b.type, /^第 1 页的一块区域（左 \d+% 上 \d+%，宽 \d+% 高 \d+%）$/.test(b.at), b.note]), [['file', true, '加引用'], ['file', true, '这里放图']])
  await file('gone.txt').catch(() => {}); await body.getByText('文件已经删除').waitFor()
  await page.keyboard.press('Escape'); await win.waitFor({ state: 'detached' })

  // A quoted part waits in the composer with its file.
  await asst.locator('.cvfl', { hasText: 'train.py:2' }).click(); await body.locator('.fpcode').waitFor(); await select('b'); await pop.getByRole('button', { name: '引用' }).click()
  await win.waitFor({ state: 'detached' }); await extras.getByText('train.py').waitFor()
  await ask.fill('这是什么'); await ask.press('Enter'); await asst.locator('.mine .cvfr q', { hasText: 'b' }).last().waitFor()
  assert.deepEqual(writes.at(-1).body.content.map(b => b.type), ['text', 'file'])

  // @ names a device in a chat with one bot. Its folder is chosen, stays for the next message and can be dropped.
  await ask.pressSequentially('@30'); const menu = page.locator('#askAt'); await menu.getByText('3090 服务器').waitFor()
  await ask.fill(''); await page.getByRole('button', { name: '提到其他助手' }).click(); await menu.getByText('旧电脑').waitFor(); await shot('review-at')
  await menu.getByText('3090 服务器').click()
  const pick = page.locator('.pfbox'); await pick.getByText('data', { exact: true }).waitFor()
  assert.equal(await pick.getByText('.cache').count(), 0)
  assert.equal(await pick.locator('[data-pf=usual]').count(), 0)
  await shot('review-folder')
  await pick.getByText('data', { exact: true }).click(); await pick.getByText('里面没有子文件夹').waitFor(); await pick.getByRole('button', { name: '用这个文件夹' }).click()
  await extras.getByText('3090 服务器 · /home/me/data').waitFor(); assert.equal(await ask.inputValue(), '')
  for (const text of ['在那边跑', '再来一次']) { await ask.fill(text); await ask.press('Enter'); await asst.locator('.mine', { hasText: text }).locator('.cvpl').waitFor() }
  assert.deepEqual(writes.at(-1).body.content, [{ type: 'text', text: '再来一次' }, { type: 'device', device_id: lab, name: '3090 服务器', path: '/home/me/data' }])
  await shot('review-place')
  await extras.getByRole('button', { name: '不再指定设备' }).click(); assert.equal(await extras.isVisible(), false)
  // In a group both bots and devices are offered.
  await page.locator('#side').getByText('科研群聊').first().click()
  await ask.fill(''); await ask.pressSequentially('@'); await menu.getByText('笔记本').waitFor()
  assert.deepEqual(await menu.locator('b').allInnerTexts(), ['写码助手', '写作助手', '所有人', '3090 服务器', '笔记本', '旧电脑'])
  assert.deepEqual(errors, [])
  console.log('file review ok')
} finally { await browser.close() }
