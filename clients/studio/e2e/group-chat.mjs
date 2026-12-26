// Group chats in the real shell, offline: people, invitations, mentions, replies, choices and layout.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import { mkdirSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000321'
const me = id(1), bob = id(2), prefix = 'user:' + me + '/domain:'
const bots = ['研究伙伴', '写作助手', '实验执行'].map((name, i) => ({ name, id: id(i + 10), status: 'active', role: 'research', version: 1,
  instructions: '职责', projects: [], runtime: { kind: 'native' }, model_profiles: {}, allowed_devices: [], home_device: null }))
const space = (key, title, n, ids) => ({ id: id(n), key, title, icon: key, scope_id: prefix + key, hub_id: prefix + key + '/project:hub', idx: n, hidden: false,
  version: 1, settings: {}, group_id: ids.length ? id(n + 100) : null, bot_ids: ids, bots: ids.map((bot_id, idx) => ({ bot_id, idx, primary: true, pending: 0, running: idx ? 0 : 1, automations: 0 })) })
const spaces = [space('research', '科研', 20, [bots[0].id, bots[1].id]), space('learning', '学习', 21, []), space('daily', '个人日常', 22, [])]
const group = id(120), at = n => new Date(Date.UTC(2026, 11, 22, 1, n)).toISOString()
const chats = [{ id: group, kind: 'project', scope_id: spaces[0].hub_id, title: '科研群聊', bot_ids: spaces[0].bot_ids, archived_at: null, last_message_at: at(5), version: 1, shared: true, people: 2 }]
const bobBot = { id: id(50), name: '研究伙伴', color: '#4f46e5' }
const members = { [group]: { conversation_id: group, title: '科研群聊', version: 1, archived: false, host: true, invitations: [], people: [
  { user_id: me, name: 'alice', role: 'host', joined_at: at(0), me: true, bots_open: false, bots: bots.slice(0, 2).map(b => ({ id: b.id, name: b.name, color: '#0ea5a4' })) },
  { user_id: bob, name: 'bob', role: 'member', joined_at: at(1), me: false, bots_open: true, bots: [bobBot] }] } }
const say = (n, author_kind, author_id, content, extra = {}) => ({ id: id(200 + n), conversation_id: group, author_kind, author_id, role: 'user', content: typeof content === 'string' ? [{ type: 'text', text: content }] : content,
  status: 'complete', reply_to: null, created_at: at(n), author_name: null, author_of: null, ...extra })
const messages = { [group]: [
  say(1, 'user', me, '先看第三节'),
  say(2, 'user', bob, '好 <img src=x>，@alice 你跑一下\n第二行', { author_name: 'bob', author_of: 'bob', reply_to: id(201) }),
  say(3, 'bot', bobBot.id, '结论：**有效**\n\n### 请这样处理\n\n| 草稿 | 内容 | 处理 |\n|---|---|---|\n| `01a2a1c7…` | 修订稿，主文档或附表 | **确认** |\n| `01a2a1b1…` | 最早的主文档 | 拒绝 |\n\n- **主文档**：数据清单\n- **附表**：26 个谓词', { author_name: '研究伙伴', author_of: 'bob' }),
  say(4, 'bot', bots[0].id, [{ type: 'choice', question_id: 'q', prompt: 'Is this about one of my tasks, or something new?', options: [{ id: 'new', label: 'Start a new task' }] }]),
  say(5, 'bot', bots[1].id, [{ type: 'choice', question_id: 'a1', answered: 'deny', prompt: 'May 写作助手 run `git status; ls "a in b" <i>` in /home/me/x on 工位?\nUntrusted sources: device:' + id(77) + ', message:' + id(201) + ', task:' + id(78),
    options: [{ id: 'once', label: 'Allow once' }, { id: 'deny', label: 'Deny' }] }]),
  say(6, 'bot', bots[1].id, [{ type: 'notice', level: 'info', text: 'Denied. Do not try this again; find another way or ask the user.' }], { reply_to: id(205) }),
  say(7, 'bot', bots[1].id, [{ type: 'choice', question_id: 'a2', answered: 'once', prompt: 'May 写作助手 run the claude agent in /srv on VPS?', options: [{ id: 'once', label: 'Allow once' }, { id: 'always', label: 'Always allow in this folder' }, { id: 'deny', label: 'Deny' }] }]),
  say(8, 'bot', bots[1].id, [{ type: 'notice', level: 'info', text: 'Approval expired or cancelled. The action was not authorized.' }], { reply_to: id(205) }),
  say(9, 'bot', bots[1].id, [{ type: 'choice', question_id: 'a3', answered: null, prompt: `research.doc.draft · user:${me}/domain:research/project:hub · kind=domain · 5110 chars · 5ffe2573052b\nUntrusted sources: device:` + id(77),
    options: [{ id: 'once', label: 'Allow once' }, { id: 'deny', label: 'Deny' }] }]),
  say(10, 'bot', bots[1].id, [{ type: 'choice', question_id: 'a4', answered: null, prompt: 'May 写作助手 run `rm -r out` in /srv on VPS?', options: [{ id: 'once', label: 'Allow once' }, { id: 'deny', label: 'Deny' }] }]),
] }
const draft = (n, name) => ({ id: id(n), scope_id: spaces[0].hub_id, bot_id: bots[1].id, run_id: id(400), tool: 'research.doc.draft', created_at: at(20), status: 'pending', version: 1, decided_at: null,
  proposal: { kind: 'domain', name, summary: '类别、谓词与划分的统计 <img src=x>', text: '# ' + name + '\n\n设备上没有 /SSG。\n\n<img src=x onerror=alert(1)>\n\n' + '每类样本数见下表。\n\n'.repeat(40) } })
const drafts = [], work = {}, reads = []
const library = { [id(801)]: { name: '方案 <v2>.md', type: 'text/plain', body: Buffer.from('# 方案\n\n**正文**') },
  [id(802)]: { name: '截图.png', type: 'image/png', body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==', 'base64') } }
let away = 0, lost = false, ending = 'cancelled'
let invites = [{ id: id(90), title: '周末读书', host_name: 'carol', invitee_name: 'alice', created_at: at(0), expires_at: '2027-01-01T00:00:00Z', max_uses: 1, uses: 0, code: null }]
const fixtures = { '/v1/auth/session': { user_id: me, csrf_token: 'fixture' }, '/v1/me': { username: 'alice' }, '/v1/bots': bots, '/v1/notifications': { items: [] },
  '/v1/daily/calendar': { events: [], marks: [] }, '/v1/duties': {}, '/v1/scopes': { items: [], next_cursor: null }, '/v1/conversations': chats,
  '/v1/role-templates': [{ id: 'research', name: '研究员', instructions: '' }] }
const origin = 'https://mantle.invalid'
const files = new Map([['/', 'index.html'], ['/studio/boot.js', 'boot.js'], ['/studio/app.js', 'app.js'], ['/studio/app.css', 'app.css'], ['/studio/library-view.js', 'library-view.js'], ['/studio/library-view.css', 'library-view.css'], ['/studio/chat-activity.js', 'chat-activity.js'], ['/studio/desk-windows.js', 'desk-windows.js'], ['/studio/chat-files.js', 'chat-files.js'], ['/studio/files-panel.js', 'files-panel.js'], ['/studio/files-panel.css', 'files-panel.css'], ['/studio/papers.js', 'papers.js'], ['/studio/papers.css', 'papers.css']])
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
const shots = process.env.SHOTS
if (shots) mkdirSync(shots, { recursive: true })
try {
  const context = await browser.newContext({ serviceWorkers: 'block', viewport: { width: 1600, height: 900 } })
  const page = await context.newPage()
  page.setDefaultTimeout(5000)
  await page.addInitScript(() => {
    window.sockets = []
    window.WebSocket = class { constructor() { this.readyState = 0; this.sent = []; sockets.push(this); setTimeout(() => { this.readyState = 1; this.onopen?.() }) } send(x) { this.sent.push(JSON.parse(x)) } close() {} }
  })
  const errors = [], writes = []
  let next = 20, earlier = [], asks601 = false
  page.on('pageerror', error => { errors.push(error.message); console.error(error.stack) })
  page.on('dialog', dialog => dialog.accept())
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname, verb = request.method()
    if (url.origin !== origin) return route.abort()
    const asset = fulfillLearningAsset(route)
    if (asset) return asset
    if (files.has(path)) return route.fulfill({ body: readFileSync(new URL('../dist/' + files.get(path), import.meta.url)), contentType: path === '/' ? 'text/html; charset=utf-8' : path.endsWith('.css') ? 'text/css' : 'application/javascript' })
    const reply = (json, status = 200) => route.fulfill({ json, status })
    if (path === '/v1/workspaces/bootstrap' || path === '/v1/workspaces') return reply(spaces)
    const [, , kind, key, part, sub] = path.split('/')
    if (part === 'work' && lost) return route.fulfill({ status: 503 })
    if (path === '/v1/tasks') return reply(asks601 ? [{ id: id(601), bot_id: bots[1].id, scope_id: null, conversation_id: group, title: '分析', status: 'waiting', waiting_on: 'user', waiting_reason: '是否允许', progress: {}, created_at: new Date().toISOString() }] : [])
    if (path === `/v1/tasks/${id(601)}/cancel`) { asks601 = false; writes.push({ verb, path }); return reply({ id: id(601), status: 'cancelled' }) }
    if (path === '/v1/tasks/' + id(610)) return reply({ id: id(610), status: ending })
    if (kind === 'conversations' && key && verb === 'GET') return reply(part === 'members' ? members[key] : part === 'messages' ? (url.searchParams.get('before') ? earlier : messages[key] || []) : part === 'work' ? work[key] || [] : part ? [] : chats.find(c => c.id === key))
    if (path === '/v1/conversation-invitations') return reply(invites)
    if (path === '/v1/research/candidates') return reply(drafts.filter(d => d.scope_id === url.searchParams.get('scope') && d.status === 'pending').map(({ proposal, ...d }) => d))
    if (path.endsWith(id(401)) && verb === 'GET' && away && away--) return route.fulfill({ status: 502 })
    if (path.startsWith('/v1/research/candidates/') && verb === 'GET') return reply(drafts.find(d => path.endsWith(d.id)))
    if (kind === 'library' && verb === 'GET') {
      const f = library[key]
      if (!f) return reply({ error: { code: 'not_found' } }, 404)
      if (part === 'versions') return reply({ items: [{ id: id(900), size: f.body.length, created_at: at(1) }], next_cursor: null })
      if (part === 'content') { reads.push(path + url.search); return route.fulfill({ body: f.body, contentType: f.type }) }
      return reply({ id: key, name: f.name, current_version_id: id(900), updated_at: at(1) })
    }
    if (verb === 'GET') return reply(fixtures[path] ?? [])
    const body = request.postDataJSON()
    writes.push({ verb, path, body })
    if (path.startsWith('/v1/research/candidates/')) {
      const draft = drafts.find(d => path.includes(d.id))
      if (path.endsWith('/apply') && draft.id === id(402)) return reply({ error: { code: 'validation_failed', details: { reason: '资料里已有同名文档，请让 Bot 换个名字' } } }, 422)
      draft.status = path.endsWith('/apply') ? 'accepted' : 'rejected'
      return reply(path.endsWith('/apply') ? { candidate: draft, applied: { doc_id: id(500), code: 'D-07' } } : draft)
    }
    if (kind === 'messages' && verb === 'PATCH') { const m = messages[group].find(m => m.id === key); Object.assign(m, { content: body.content, edited_at: at(30) }); return reply(m) }
    if (kind === 'runs') { work[group] = []; return route.fulfill({ status: 202 }) }
    if (kind === 'messages' && part === 'choose') { const block = messages[group].find(m => m.id === key).content[0]; block.answered = body.option_id }
    if (kind === 'conversations' && part === 'messages') { const made = say(next++, 'user', me, body.content, { reply_to: body.reply_to ?? null }); (messages[key] ||= []).push(made); return reply(made, 201) }
    if (kind === 'conversations' && part === 'invitations') {
      if (body.username === 'nobody') return reply({ error: { code: 'not_found' } }, 404)
      const made = { ...invites[0], id: id(91 + writes.length), title: '科研群聊', host_name: 'alice', invitee_name: body.username ?? null, max_uses: body.max_uses ?? 1, code: body.username ? null : 'SECRET-code' }
      members[key].invitations.unshift({ ...made, code: null })
      return reply(made, 201)
    }
    if (kind === 'conversations' && part === 'members' && verb === 'DELETE') { members[key].people = members[key].people.filter(p => p.user_id !== sub); return route.fulfill({ status: 204 }) }
    if (kind === 'conversations' && part === 'members') { members[key].people[0].bots_open = body.bots_open; return reply(members[key]) }
    if (kind === 'conversations' && !key || path.endsWith('/accept')) {
      const made = { id: id(130 + writes.length), kind: 'group', scope_id: body.scope_id || 'user:' + me, title: body.title || '周末读书', bot_ids: body.bot_ids, archived_at: null, last_message_at: null, version: 1, shared: false, people: 1 }
      chats.push(made)
      members[made.id] = { conversation_id: made.id, title: made.title, version: 1, archived: false, host: !path.endsWith('/accept'), invitations: [], people: [{ ...members[group].people[0], bots: [] }] }
      if (path.endsWith('/accept')) { invites = []; return reply(members[made.id]) }
      return reply(made, 201)
    }
    if (kind === 'conversations') { const chat = chats.find(c => c.id === key); if (body.title) { chat.title = members[key].title = body.title } if (body.bot_ids) { chat.bot_ids = body.bot_ids; members[key].people[0].bots = body.bot_ids.map(x => ({ id: x, name: bots.find(b => b.id === x).name, color: '#0ea5a4' })) } chat.version++; return reply(chat) }
    if (kind === 'workspaces' && part === 'bots') {
      const row = spaces.find(s => s.id === key), chat = chats.find(c => c.id === row.group_id)
      row.bots = body.bots.map((b, idx) => ({ ...b, idx, pending: 0, running: 0, automations: 0 })); row.bot_ids = chat.bot_ids = body.bots.map(b => b.bot_id); row.version++; chat.version++
      members[chat.id].people[0].bots = row.bot_ids.map(x => ({ id: x, name: bots.find(b => b.id === x).name, color: '#0ea5a4' }))
      return reply(row)
    }
    if (kind === 'bots' && part === 'full-trust') { const bot = bots.find(b => b.id === key); bot.permission_mode = { preset: body.on ? 'full_trust' : 'ask_for_risky', rules: [] }; return reply(bot) }
    if (kind === 'bots') { const bot = bots.find(b => b.id === key); bot.status = part === 'pause' ? 'paused' : 'active'; return reply(bot) }
    return reply({}, 202)
  })
  const shot = name => shots ? page.screenshot({ path: `${shots}/${name}.png` }) : null
  const asst = page.locator('#asst'), side = page.locator('#side'), ask = page.locator('#ask')

  await page.goto(origin + '/', { waitUntil: 'networkidle' })
  // Everyone's messages are told apart, and nothing in them runs as markup.
  await asst.locator('.cvo', { hasText: '你跑一下' }).waitFor()
  assert.equal(await asst.locator('.mine').count(), 1)
  assert.match(await asst.locator('.cvo').nth(0).innerText(), /bob[\s\S]*先看第三节[\s\S]*<img src=x>/)
  assert.equal(await asst.locator('.abody img').count(), 0)
  // Bots write Markdown: a table is a table, and a long one scrolls inside the message.
  const sheet = asst.locator('.cvo table')
  assert.deepEqual(await sheet.locator('th').allInnerTexts(), ['草稿', '内容', '处理'])
  assert.deepEqual(await sheet.locator('tbody tr').nth(0).locator('td').allInnerTexts(), ['01a2a1c7…', '修订稿，主文档或附表', '确认'])
  assert.deepEqual(await asst.locator('.cvo li').allInnerTexts(), ['主文档：数据清单', '附表：26 个谓词'])
  assert.ok(await asst.evaluate(el => el.querySelector('.abody').scrollWidth <= el.querySelector('.abody').clientWidth))
  if (shots) { await sheet.scrollIntoViewIfNeeded(); await asst.screenshot({ path: shots + '/chat-markdown.png' }) }
  assert.match(await asst.locator('.cvo').nth(1).innerText(), /研究伙伴[\s\S]*bob 的 Bot[\s\S]*有效/)
  assert.equal(await asst.locator('.cvat').innerText(), '@alice')
  assert.equal(await page.locator('#askExtras').isVisible(), false)
  assert.equal(await asst.locator('[data-people-count]').innerText(), '5')
  await shot('chat')
  // What the server asks in English is read in Chinese; the whole command stays visible, as text.
  // All of one bot's requests are one small line: who wants what, and what I decided. The details are in a window.
  const line = asst.locator('.abody .mark'), detail = page.locator('#mdet'), one = detail.locator('.md-ask')
  assert.deepEqual(await line.locator('span').allInnerTexts(), ['写作助手 想往研究库提交一份文档草稿（科研工作面，类型 domain，约 5110 字符） 等 4 个请求'])
  assert.deepEqual(await line.locator('em').allInnerTexts(), ['2 个等你批准'])
  assert.ok(await line.evaluate(el => el.offsetHeight) <= 26)
  assert.equal(await asst.locator('.abody .cvq').count(), 1)
  await line.click()
  assert.equal(await detail.getAttribute('aria-label'), '写作助手 的请求')
  assert.deepEqual(await one.locator('.md-st').allInnerTexts(), ['已过期', '已允许', '等你批准', '等你批准'])
  assert.equal(await one.nth(0).locator('p').innerText(), '写作助手 想在「工位」的 /home/me/x 执行命令：')
  assert.equal(await one.nth(0).locator('pre').innerText(), 'git status; ls "a in b" <i>')
  assert.equal(await one.nth(0).locator('small').innerText(), '起因里有未经核实的内容，来自一台设备、2 条对话或任务内容')
  assert.match(await one.nth(1).innerText(), /写作助手 想在「VPS」启动 Claude Code，工作文件夹 \/srv/)
  assert.equal(await one.nth(3).locator('[data-option]').count(), 2)
  if (shots) await page.screenshot({ path: shots + '/ask-window.png' })
  // On a phone the details fill the screen.
  await page.setViewportSize({ width: 390, height: 800 })
  assert.deepEqual(await detail.evaluate(el => [el.offsetWidth, el.offsetHeight, el.querySelector('.abody').scrollWidth <= el.offsetWidth]), [390, 800, true])
  if (shots) await page.screenshot({ path: shots + '/ask-phone.png' })
  await page.setViewportSize({ width: 1600, height: 900 })
  await page.keyboard.press('Escape')
  assert.equal(await detail.count(), 0)
  assert.equal(await asst.getByText('已拒绝，这一步没有执行。').count(), 0)
  assert.doesNotMatch(await asst.innerText(), /Untrusted|Allow once|Denied|expired/)
  // What waits for me is decided over the composer, one at a time.
  const tray = page.locator('#askTray')
  assert.match(await tray.innerText(), /等你批准[\s\S]*1 \/ 2[\s\S]*写作助手 想往研究库提交一份文档草稿（科研工作面，类型 domain，约 5110 字符）/)
  if (shots) await asst.screenshot({ path: shots + '/approvals.png' })
  await tray.getByRole('button', { name: '下一项' }).click()
  assert.match(await tray.innerText(), /2 \/ 2[\s\S]*rm -r out/)
  assert.deepEqual(await tray.locator('[data-option]').allInnerTexts(), ['只允许这次', '拒绝'])
  await tray.getByRole('button', { name: '详情' }).click()
  assert.equal(await one.count(), 4)
  await detail.getByRole('button', { name: '关闭' }).click()
  await tray.getByRole('button', { name: '上一项' }).click()
  assert.match(await tray.innerText(), /1 \/ 2/)
  await tray.getByRole('button', { name: '只允许这次' }).click()
  await tray.getByText('rm -r out').waitFor()
  assert.deepEqual(writes.at(-1), { verb: 'POST', path: `/v1/messages/${id(209)}/choose`, body: { option_id: 'once' } })
  assert.doesNotMatch(await tray.innerText(), /\/ 2/)
  // Full trust: said plainly first, then the bot stops asking and what it asked for goes ahead.
  await tray.getByRole('button', { name: '操作放权…' }).click()
  const trust = page.locator('#chat-trust')
  await trust.getByText('不会再有人把关').waitFor()
  await trust.getByText('不包括内容审核').waitFor()
  if (shots) await page.screenshot({ path: shots + '/full-trust.png' })
  await trust.getByRole('button', { name: '取消' }).click()
  assert.ok(!writes.some(w => w.path.endsWith('/full-trust')))
  await tray.getByRole('button', { name: '操作放权…' }).click()
  await trust.getByRole('button', { name: '操作放权', exact: true }).click()
  await trust.waitFor({ state: 'detached' })
  await tray.waitFor({ state: 'hidden' })
  assert.deepEqual(writes.slice(-2), [{ verb: 'PUT', path: `/v1/bots/${bots[1].id}/full-trust`, body: { on: true } },
    { verb: 'POST', path: `/v1/messages/${id(210)}/choose`, body: { option_id: 'once' } }])
  assert.deepEqual(await line.locator('em').allInnerTexts(), ['已允许 3，已过期 1'])
  // A finished draft waits here by name. It is read in a window of its own and can go back with a note.
  drafts.push(draft(401, '3DSSG 数据集先验'), draft(402, '谓词表'))
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
  await tray.getByText('谓词表').or(tray.getByText('3DSSG 数据集先验')).first().waitFor()
  assert.match(await tray.innerText(), /等你审阅[\s\S]*1 \/ 2[\s\S]*写作助手 写好了一份领域文档草稿/)
  if (await tray.getByText('谓词表').count()) await tray.getByRole('button', { name: '下一项' }).click()
  if (shots) await asst.screenshot({ path: shots + '/draft-tray.png' })
  // The server restarts just then: the window waits for it and then shows the text by itself.
  away = 1
  await tray.getByRole('button', { name: '看全文' }).click()
  const reader = page.getByRole('dialog', { name: '文档草稿' })
  await reader.getByText('暂时连不上，正在重新连接…').waitFor()
  assert.equal(await reader.getByText('草稿没有读到').count(), 0)
  await reader.getByText('设备上没有 /SSG。').waitFor()
  assert.equal(await reader.locator('img').count(), 0)
  await reader.getByRole('button', { name: '退回修改' }).click()
  const words = reader.getByLabel('哪里要改？')
  await reader.getByRole('button', { name: '退回给 写作助手' }).click()
  assert.ok(!writes.some(w => w.path.endsWith('/return')))
  await words.fill('路径别写进去')
  if (shots) await page.screenshot({ path: shots + '/draft-window.png' })
  await reader.getByRole('button', { name: '退回给 写作助手' }).click()
  await reader.waitFor({ state: 'hidden' })
  assert.deepEqual(writes.findLast(w => w.path.includes('/candidates/')), { verb: 'POST', path: `/v1/research/candidates/${id(401)}/return`, body: { scope: spaces[0].hub_id, version: 1, note: '路径别写进去' } })
  await tray.getByText('谓词表').waitFor()
  assert.doesNotMatch(await tray.innerText(), /\/ 2|3DSSG/)
  // Keeping it takes one click; if that fails the window opens and says why.
  await tray.getByRole('button', { name: '存进研究库' }).click()
  await reader.getByText('资料里已有同名文档，请让 Bot 换个名字').waitFor()
  await page.setViewportSize({ width: 390, height: 800 })
  assert.deepEqual(await reader.evaluate(el => [el.offsetWidth, el.offsetHeight, el.querySelector('.kbwb').scrollWidth <= el.offsetWidth]), [390, 800, true])
  if (shots) await page.screenshot({ path: shots + '/draft-phone.png' })
  await page.setViewportSize({ width: 1600, height: 900 })
  await reader.getByRole('button', { name: '不要' }).click()
  await tray.waitFor({ state: 'hidden' })
  // Work under way: who does what, whether it read my words, something separate, and stop.
  {
    const strip = page.locator('#askWork'), box = page.locator('#ask')
    const running = (unread = []) => [{ task_id: id(610), bot_id: bots[1].id, title: '写周报 <img src=x>', status: 'running', waiting_on: null, run_id: id(611), started_at: new Date(Date.now() - 252e3).toISOString(), unread }]
    const look = () => page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
    assert.equal(await strip.count(), 0)
    work[group] = running(); await look()
    await strip.waitFor()
    assert.match(await strip.innerText(), /写作助手 正在做 写周报 <img src=x>/)
    // It turns and counts, in the strip and at the end of what is being written.
    messages[group].push({ ...say(39, 'bot', bots[1].id, [{ type: 'text', text: '先看数据' }], { task_id: id(610) }), status: 'streaming' }); await look()
    const busy = asst.locator('.cvbusy')
    await busy.waitFor()
    for (const at of [strip, busy]) {
      assert.ok(await at.locator('.spin').isVisible())
      const first = await at.locator('time').innerText()
      assert.match(first, /^4 分 \d+ 秒$/)
      await page.waitForFunction(([css, was]) => document.querySelector(css + ' time').textContent !== was, [at === strip ? '#askWork' : '.cvbusy', first])
    }
    // How far it is: before a report it says there is none; then the step, what is being done, when it will be done, and every step on demand.
    await strip.getByText('还没有汇报进度').waitFor({ state: 'detached' })
    const report = (left, states, now = null) => ({ percent: 33, now, next: null, due: new Date(Date.now() + left * 6e4 - 5e3).toISOString(), at: new Date().toISOString(), steps: ['读数据', '改正文 <img src=x>', '核对引用'].map((title, i) => ({ title, state: states[i] })) })
    work[group] = [{ ...running()[0], report: report(12, ['done', 'doing', 'todo'], '改正文 <img src=x>') }]; await look()
    await strip.getByText('第 2/3 步 · 改正文 <img src=x>').waitFor()
    assert.equal(await strip.locator('[data-due]').innerText(), '约 12 分钟后完成')
    assert.deepEqual(await strip.locator('.farb i').evaluateAll(all => all.map(i => i.className)), ['s-done', 's-doing', 's-todo'])
    assert.ok(await strip.locator('.farb i').evaluateAll(all => all.every(i => i.offsetHeight === 5)))
    assert.equal(await strip.locator('[role=progressbar]').getAttribute('aria-valuenow'), '33')
    await strip.getByRole('button', { name: '看全部步骤' }).press('Enter')
    await strip.locator('.fars li').nth(2).waitFor()
    assert.deepEqual(await strip.locator('.fars li').allInnerTexts(), ['读数据', '改正文 <img src=x>', '核对引用'])
    assert.equal(await strip.locator('img').count(), 0)
    assert.equal(await page.evaluate(() => document.activeElement.dataset.workSteps), id(610))
    if (shots) await page.locator('#asst').screenshot({ path: shots + '/progress.png' })
    // Late is said, and so is a long silence. An estimate from before the last pause is not shown.
    work[group] = [{ ...running()[0], report: report(-7, ['done', 'done', 'doing']) }]; await look()
    await strip.getByText('比预计晚了 7 分钟').waitFor()
    await strip.getByRole('button', { name: '收起步骤' }).click(); assert.equal(await strip.locator('.fars').count(), 0)
    const old = new Date(Date.now() - 23 * 6e4 - 5e3).toISOString()
    work[group] = [{ ...running()[0], started_at: old, report: { ...report(9, ['done', 'doing', 'todo']), at: old } }]; await look()
    await strip.getByText('23 分钟没有新的进度').waitFor()
    work[group] = [{ ...running()[0], report: { ...report(9, ['done', 'doing', 'todo']), at: old } }]; await look()
    await strip.locator('[data-due]').waitFor({ state: 'detached' })
    work[group] = [{ ...running()[0], started_at: old }]; await look()
    await strip.getByText('还没有汇报进度').waitFor()
    work[group] = running(); await look(); await strip.getByText('还没有汇报进度').waitFor({ state: 'detached' })
    if (shots) await page.locator('#asst').screenshot({ path: shots + '/busy.png' })
    // Without an answer from the server it does not pretend to know.
    lost = true; await strip.getByText('暂时连不上，状态可能不是最新的').waitFor()
    lost = false; await strip.getByText('暂时连不上').waitFor({ state: 'detached' })
    messages[group].pop(); await look(); await busy.waitFor({ state: 'detached' })
    await box.fill('只写三点'); await box.press('Enter')
    await page.getByText('只写三点', { exact: true }).waitFor()
    const mine = messages[group].at(-1)
    work[group] = running([mine.id]); await look()
    const state = page.locator(`[data-m="${mine.id}"] .cvsent`)
    await state.waitFor(); assert.equal(await state.innerText(), '等这一步做完')
    assert.equal(writes.at(-1).body.new_topic, undefined)
    if (shots) await page.locator('#asst').screenshot({ path: shots + '/working.png' })
    // The strip looks again by itself; the message then says it was read.
    work[group] = running(); await page.waitForFunction(x => document.querySelector(`[data-m="${x}"] .cvsent`)?.textContent === '已送达', mine.id)
    await strip.getByText('另开一件事').click()
    assert.equal(await strip.locator('[data-work-apart]').getAttribute('aria-pressed'), 'true')
    assert.equal(await page.evaluate(() => document.activeElement.id), 'ask')
    await box.fill('订酒店'); await box.press('Enter')
    await page.getByText('订酒店', { exact: true }).waitFor()
    assert.equal(writes.at(-1).body.new_topic, true)
    assert.equal(await strip.locator('[data-work-apart]').getAttribute('aria-pressed'), 'false')
    await strip.getByText('停止').click()
    // How it ended stays until it is closed, or something else is said.
    await strip.getByText(/^写作助手 已停止，用时 4 分 \d+ 秒/).waitFor()
    assert.equal(await strip.locator('.spin').count(), 0)
    assert.equal(writes.at(-1).path, `/v1/runs/${id(611)}/interrupt`)
    if (shots) await page.locator('#asst').screenshot({ path: shots + '/ended.png' })
    await strip.getByLabel('知道了').click()
    await strip.waitFor({ state: 'hidden' })
    work[group] = running(); await look(); await strip.locator('.spin').waitFor()
    ending = 'done'; work[group] = []; await strip.getByText(/^写作助手 做完了，用时/).waitFor()
    await strip.getByLabel('知道了').click(); await strip.waitFor({ state: 'hidden' })
    messages[group].splice(-2); await look()
  }
  // A bot's own question: whole in the chat, its answers over the composer, one tap or my own words.
  const asked = (n, prompt, options) => say(n, 'bot', bots[1].id, [{ type: 'choice', question_id: 'question', prompt, options: options.map((label, i) => ({ id: 'o' + (i + 1), label })) }], { task_id: id(601), created_at: new Date(Date.now() + 6e4 * (n - 39)).toISOString() })
  const again = () => page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
  asks601 = true
  messages[group].push(asked(40, '是否允许我在 **SSG3090** 上运行分析脚本？只用 CPU。', ['允许在 SSG3090 上按这个范围执行，只写 /home/x/3dssg_prior，不改别的 <img src=x>', '不在那里执行，我来开放目录']))
  await again()
  await tray.getByText('写作助手 问你').waitFor()
  assert.equal(await asst.locator('.cvqa b').innerText(), 'SSG3090')
  assert.equal(await asst.locator('.abody .cvqa [data-option]').count(), 0)
  assert.equal(await tray.locator('.btn[data-option]').count(), 2)
  assert.equal(await tray.locator('img').count(), 0)
  assert.ok(await tray.locator('[data-option]').first().evaluate(el => el.scrollWidth <= el.clientWidth && el.scrollHeight <= el.clientHeight + 1))
  if (shots) await asst.screenshot({ path: shots + '/question.png' })
  await tray.getByRole('button', { name: '自己写…' }).click()
  assert.match(await page.locator('#askExtras').innerText(), /回复 写作助手：是否允许/)
  await page.getByRole('button', { name: '取消回复' }).click()
  await tray.getByRole('button', { name: '不在那里执行' }).click()
  await tray.waitFor({ state: 'hidden' })
  assert.deepEqual(writes.at(-1), { verb: 'POST', path: `/v1/messages/${id(240)}/choose`, body: { option_id: 'o2' } })
  assert.equal(await asst.locator('.cvqa .cvok').innerText(), '不在那里执行，我来开放目录')
  // Answered in words: nothing is left to tap.
  messages[group].push(asked(41, '哪一天？', ['周一']))
  await again()
  await tray.getByText('哪一天？').waitFor()
  messages[group].push(say(42, 'user', me, '周五', { task_id: id(601), created_at: new Date(Date.now() + 15e4).toISOString() }))
  await again()
  await tray.waitFor({ state: 'hidden' })
  assert.equal(await asst.getByRole('button', { name: '等你回答' }).count(), 0)
  // Not worth an answer: one tap puts it away.
  messages[group].push(asked(43, '用哪种颜色？', ['蓝', '绿']))
  await again()
  await tray.getByRole('button', { name: '跳过' }).click()
  await page.waitForFunction(() => document.getElementById('askTray').hidden)
  // The task that asked ends; nothing is said to the bot, so nobody is woken.
  assert.deepEqual([writes.at(-1).verb, writes.at(-1).path], ['POST', `/v1/tasks/${id(601)}/cancel`])
  await again()
  assert.equal(await tray.isHidden(), true)
  messages[group].splice(-1)
  await again()
  await asst.getByRole('button', { name: '开始新任务' }).click()
  await page.waitForTimeout(100)
  assert.deepEqual(writes.at(-1), { verb: 'POST', path: `/v1/messages/${id(204)}/choose`, body: { option_id: 'new' } })

  // @ lists my bots, other people's open bots under their owner's name, and people.
  await page.getByRole('button', { name: '提到其他助手' }).click()
  const popup = page.locator('#askAt')
  await popup.getByRole('option').nth(3).waitFor()
  assert.deepEqual(await popup.locator('b').allInnerTexts(), ['研究伙伴', '写作助手', 'bob/研究伙伴', 'bob'])
  await shot('mention')
  await ask.pressSequentially('bob/')
  await ask.press('Enter')
  assert.equal(await ask.inputValue(), '@bob/研究伙伴 ')
  await ask.pressSequentially('总结')
  await asst.locator('.cvo').nth(0).hover()
  await asst.locator('.cvo').nth(0).getByRole('button', { name: '回复' }).click()
  await page.locator('#askExtras').getByText(/回复 bob/).waitFor()
  await ask.press('Enter')
  await asst.locator('.mine', { hasText: '总结' }).waitFor()
  assert.deepEqual(writes.at(-1).body, { content: [{ type: 'text', text: '@bob/研究伙伴 总结' }], reply_to: id(202) })
  assert.equal(await page.locator('#askExtras').isVisible(), false)
  const chooser = page.waitForEvent('filechooser')
  await page.getByRole('button', { name: '添加附件' }).click()
  await (await chooser).setFiles({ name: '数据.csv', mimeType: 'text/csv', buffer: Buffer.from('a,b\n1,2') })
  await page.locator('#askExtras').getByText('数据.csv').waitFor()
  await ask.press('Enter')
  // A file is a card. It opens in a window here, with nothing fetched or downloaded; downloading is a button of its own.
  const sentCard = asst.locator('.mine .cvfc', { hasText: '数据.csv' })
  await sentCard.locator('.cvfn small', { hasText: 'CSV · 7 B' }).waitFor()
  await sentCard.locator('button').click()
  const win = page.locator('.libwin')
  await win.locator('.fpgrid td', { hasText: '2' }).waitFor()
  await page.keyboard.press('Escape')
  await win.waitFor({ state: 'detached' })
  assert.deepEqual(writes.at(-1).body, { content: [{ type: 'code', language: '数据.csv', text: 'a,b\n1,2' }] })
  // Changing one of my messages: the words wait through a redraw; saving changes it in place, sending again is a new message.
  const first = asst.locator(`[data-m="${id(201)}"]`)
  await first.hover()
  await first.getByRole('button', { name: '修改' }).click()
  const area = first.getByRole('textbox', { name: '修改消息' })
  assert.equal(await area.inputValue(), '先看第三节')
  assert.equal(await first.getByRole('button', { name: '保存' }).isDisabled(), true)
  await area.pressSequentially('和第四节')
  messages[group].push(say(14, 'user', bob, '又来一条', { author_name: 'bob', author_of: 'bob' }))
  const arrive = () => page.evaluate(ch => sockets.at(-1).onmessage({ data: JSON.stringify({ ch, type: 'message.created' }) }), 'conversation:' + group)
  await arrive()
  await asst.getByText('又来一条').waitFor()
  assert.equal(await area.inputValue(), '先看第三节和第四节')
  assert.ok(await area.evaluate(a => a === document.activeElement && a.selectionStart === a.value.length), 'typing goes on after a redraw')
  await shot('change')
  await area.press('Escape')
  await area.waitFor({ state: 'detached' })
  assert.equal(await first.locator('.mine').innerText(), '先看第三节')
  await first.getByRole('button', { name: '修改' }).click()
  await area.fill('先看第四节')
  await first.getByRole('button', { name: '保存' }).click()
  await first.getByText('已修改').waitFor()
  assert.deepEqual(writes.at(-1), { verb: 'PATCH', path: '/v1/messages/' + id(201), body: { content: [{ type: 'text', text: '先看第四节' }] } })
  await first.getByRole('button', { name: '修改' }).click()
  await area.fill('先看第五节')
  await area.press('Control+Enter')
  await asst.locator('.mine', { hasText: '先看第五节' }).waitFor()
  assert.deepEqual(writes.at(-1), { verb: 'POST', path: `/v1/conversations/${group}/messages`, body: { content: [{ type: 'text', text: '先看第五节' }] } })
  assert.equal(await first.locator('.mine').innerText(), '先看第四节')
  // Files of the library: name, type and size on the card, pictures drawn, and a plain word when it cannot be opened.
  const downloads = []
  page.on('download', d => downloads.push(d.suggestedFilename()))
  messages[group].push(say(15, 'user', me, [{ type: 'text', text: '@研究伙伴 核验资料' }, ...[id(801), id(802), id(803)].map(library_item_id => ({ type: 'attachment', library_item_id }))]))
  await page.evaluate(ch => sockets.at(-1).onmessage({ data: JSON.stringify({ ch, type: 'message.created' }) }), 'conversation:' + group)
  const sent = asst.locator(`[data-m="${id(215)}"]`), note = sent.locator('.cvfc', { hasText: '方案 <v2>.md' }), picture = sent.locator('.cvfc.pic')
  await note.locator('small', { hasText: 'MD · ' }).waitFor()
  await sent.locator('.cvfc.off', { hasText: '文件打不开' }).waitFor()
  assert.ok(await picture.locator('img').evaluate(async i => { i.scrollIntoView(); await i.decode(); return i.naturalWidth > 0 }))
  assert.equal(await sent.locator('.cvat .av svg').count(), 1, 'a mention carries the face of the bot')
  await shot('attachments')
  await note.locator('button').click()
  await win.locator('.fpdoc b').getByText('正文').waitFor()
  await shot('attachment-open')
  await page.keyboard.press('Escape')
  await picture.locator('button').click()
  await win.locator('.fpmedia img').waitFor()
  await page.keyboard.press('Escape')
  await win.waitFor({ state: 'detached' })
  assert.deepEqual(downloads, [])
  const saved = page.waitForEvent('download')
  await note.getByRole('link', { name: '下载' }).click()
  assert.equal((await saved).suggestedFilename().slice(0, 2), '方案')
  // Files dropped on the chat, or pasted, go in the same way. A folder does not, and a miss never leaves the page.
  const drag = (css, on, names, folder = false) => page.evaluate(([css, on, names, folder]) => {
    const d = new DataTransfer(); for (const n of names) d.items.add(new File(['内容 ' + n], n))
    const e = new DragEvent(on, { dataTransfer: d, bubbles: true, cancelable: true })
    if (folder) for (const i of d.items) i.constructor.prototype.webkitGetAsEntry = () => ({ isDirectory: true })
    return document.querySelector(css).dispatchEvent(e)
  }, [css, on, names, folder])
  const extra = page.locator('#askExtras')
  assert.equal(await drag('#abody', 'dragover', ['a.md']), false)
  await page.locator('#asst.dropping').waitFor()
  if (shots) await page.locator('#asst').screenshot({ path: shots + '/dropping.png' })
  assert.equal(await drag('#abody', 'drop', ['a.md', 'b.txt']), false)
  await extra.getByText('a.md').waitFor(); await extra.getByText('b.txt').waitFor()
  assert.equal(await page.locator('#asst.dropping').count(), 0)
  assert.equal(await page.evaluate(() => document.activeElement.id), 'ask')
  assert.equal(await drag('#main', 'drop', ['c.md']), false)
  await drag('#abody', 'drop', Array.from({ length: 12 }, (_, i) => 'n' + i + '.md'))
  await page.getByText('一次最多附 10 个文件，只附了前 10 个').waitFor()
  assert.equal(await extra.locator('.cvx').count(), 12)
  while (await extra.locator('[data-chat=unfile]').count()) await extra.locator('[data-chat=unfile]').first().click()
  const paste = (name, text) => page.evaluate(([name, text]) => {
    const d = new DataTransfer(); d.items.add(new File(['x'], name)); if (text) d.setData('text/plain', text)
    return document.getElementById('ask').dispatchEvent(new ClipboardEvent('paste', { clipboardData: d, bubbles: true, cancelable: true }))
  }, [name, text])
  assert.equal(await paste('表格.md', '从表格复制的字'), true)
  assert.equal(await paste('截图.md'), false)
  await extra.getByText('截图.md').waitFor()
  assert.equal(await extra.locator('.cvx').count(), 1)
  await extra.locator('[data-chat=unfile]').click()
  await drag('#abody', 'drop', ['夹'], true)
  await page.getByText('文件夹不能直接附上').waitFor()
  assert.equal(await extra.isVisible(), false)

  // A message from someone else appears on its own.
  assert.deepEqual(await page.evaluate(() => sockets.at(-1).sent.at(-1)), { op: 'subscribe', channels: [{ name: 'conversation:' + group }] })
  messages[group].push(say(next++, 'user', bob, '刚到的消息', { author_name: 'bob', author_of: 'bob' }))
  await page.evaluate(ch => sockets.at(-1).onmessage({ data: JSON.stringify({ ch, type: 'message.created' }) }), 'conversation:' + group)
  await asst.getByText('刚到的消息').waitFor()

  // Members: who is here, inviting by name and link, my switch, removing.
  await asst.getByRole('tab', { name: /成员/ }).click()
  const people = asst.locator('[data-people]')
  await people.getByText('bob', { exact: true }).waitFor()
  assert.equal(await asst.getByRole('tab', { name: /成员/ }).locator('.cnt').innerText(), '5')
  await shot('people')
  await people.getByLabel('对方的用户名').fill('nobody')
  await people.getByRole('button', { name: '邀请', exact: true }).click()
  await page.getByText('没有找到用户「nobody」').waitFor()
  await people.getByLabel('对方的用户名').fill('dave')
  await people.getByRole('button', { name: '邀请', exact: true }).click()
  await people.getByText('dave').waitFor()
  await people.getByRole('button', { name: '生成邀请链接' }).click()
  assert.equal(await people.getByLabel('邀请链接').inputValue(), origin + '/studio/#join=SECRET-code')
  await people.getByLabel('允许别人 @ 我的 Bot').check({ force: true })
  await page.waitForTimeout(100)
  assert.deepEqual(writes.at(-1).body, { bots_open: true })
  await people.getByLabel('加我的 Bot').selectOption(bots[2].id)
  await people.locator('.cvb', { hasText: '实验执行' }).waitFor()
  // The workspace's own group and its roster are one list.
  assert.equal(writes.at(-1).path, `/v1/workspaces/${spaces[0].id}/bots`)
  assert.deepEqual(writes.at(-1).body.bots.map(b => [b.bot_id, b.primary]), [[bots[0].id, true], [bots[1].id, true], [bots[2].id, false]])
  await people.getByRole('button', { name: '改群名' }).click()
  await page.locator('#chat-rename [name=title]').fill('场景图小组')
  await page.locator('#chat-rename').getByRole('button', { name: '保存' }).click()
  await people.getByText('场景图小组').waitFor()
  await side.getByText('场景图小组').waitFor()
  await people.getByRole('button', { name: '移除' }).click()
  await people.getByText('bob', { exact: true }).waitFor({ state: 'detached' })

  // A received invitation, bringing a bot along; then a chat of my own.
  await side.getByText('群聊邀请').click()
  const accept = page.locator('#chat-invite')
  assert.match(await accept.innerText(), /carol 邀请你加入「周末读书」/)
  await accept.getByLabel('写作助手').check()
  await shot('invite')
  await accept.getByRole('button', { name: '加入' }).click()
  await accept.waitFor({ state: 'detached' })
  assert.deepEqual(writes.at(-1), { verb: 'POST', path: `/v1/conversation-invitations/${id(90)}/accept`, body: { bot_ids: [bots[1].id], bots_open: true } })
  await side.locator('.conv[aria-current=true]', { hasText: '周末读书' }).waitFor()
  assert.equal(await side.getByText('群聊邀请').count(), 0)
  await side.getByRole('button', { name: '新建群聊' }).click()
  const fresh = page.locator('#chat-new')
  await fresh.locator('[name=title]').fill('论文讨论')
  await fresh.locator('[name=people]').fill('dave，nobody')
  await shot('new')
  await fresh.getByRole('button', { name: '建群' }).click()
  await page.getByText('群已建好，没找到用户：nobody').waitFor()
  await asst.locator('.asst-head').getByText('论文讨论').waitFor()
  assert.deepEqual(writes.find(w => w.path === '/v1/conversations').body, { kind: 'group', title: '论文讨论', bot_ids: spaces[0].bot_ids, scope_id: spaces[0].hub_id })

  // For the next visit: forty messages on the screen and one before them.
  const early = (n, text) => ({ ...say(1, 'user', bob, text, { author_name: 'bob', author_of: 'bob' }), id: id(n) })
  messages[group] = Array.from({ length: 40 }, (_, n) => early(110 + n, '第 ' + n + ' 句'))
  earlier = [early(101, '旧消息里的秘密')]

  // A link opens the join dialog and leaves the address bar clean.
  await page.goto(origin + '/#join=ABC%2D1'); await page.reload({ waitUntil: 'networkidle' })
  await page.locator('#chat-join [name=code]').waitFor()
  assert.equal(await page.locator('#chat-join [name=code]').inputValue(), 'ABC-1')
  assert.equal(new URL(page.url()).hash, '')
  await page.locator('#chat-join').getByRole('button', { name: '取消' }).click()

  // Someone takes back an earlier message while it is on the screen: that page is not read again, so the words go now.
  await side.getByText('场景图小组').click()
  await page.getByRole('button', { name: '更早的消息' }).click()
  await page.getByText('旧消息里的秘密').waitFor()
  await page.waitForFunction(ch => sockets.at(-1).sent.at(-1)?.channels?.[0].name === ch, 'conversation:' + group)
  await page.evaluate(([ch, gone]) => sockets.at(-1).onmessage({ data: JSON.stringify({ ch: 'conversation:' + ch, type: 'message.updated',
    data: { payload: { conversation_id: ch, message_id: gone, status: 'redacted' } } }) }), [group, id(101)])
  await page.getByText('旧消息里的秘密').waitFor({ state: 'detached' })
  await page.getByText('撤回了一条消息').waitFor()

  // Settings › Bot: filter, pause, search.
  await page.locator('#side .side-foot [data-act=cmdk]').click()
  const menu = page.locator('#mgmt')
  await menu.locator('[data-w=all]').click()
  await menu.locator('.mgnav [data-s=bots]').click()
  await menu.locator('.botr').first().waitFor()
  assert.equal(await menu.locator('.botr').count(), 3)
  await menu.getByText('研究员').first().waitFor()
  await shot('bots')
  await menu.getByRole('button', { name: '暂停 写作助手' }).click()
  await menu.getByRole('button', { name: '恢复 写作助手' }).waitFor()
  assert.equal(writes.at(-1).path, `/v1/bots/${bots[1].id}/pause`)
  await menu.getByRole('button', { name: /^已暂停/ }).click()
  assert.equal(await menu.locator('.botr').count(), 1)
  await menu.getByLabel('搜索设置').fill('通行密钥')
  await menu.locator('.mgfind').getByText('账号与设备').click()
  await menu.locator('.mgnav [data-s=account][aria-current=true]').waitFor()
  assert.equal(await menu.locator('.mgscope small').evaluate(e => e.scrollWidth <= e.clientWidth + 1), true)
  await menu.locator('[data-act=mClose]').click()

  // The page never grows past the window; the sidebar scrolls inside and keeps its footer.
  for (const [width, height] of [[1920, 1080], [1920, 760], [1440, 700], [1280, 600], [1024, 640]]) {
    await page.setViewportSize({ width, height })
    for (const key of ['research', 'learning', 'daily']) {
      await page.locator(`[data-act=ws][data-ws=${key}]:visible`).first().click()
      await page.waitForTimeout(60)
      const box = await page.evaluate(() => ({ page: document.scrollingElement.scrollHeight - innerHeight, wide: document.scrollingElement.scrollWidth - innerWidth, composer: document.getElementById('composer').getBoundingClientRect().bottom, foot: document.querySelector('.side-foot')?.getBoundingClientRect().bottom ?? 0 }))
      assert.ok(box.page <= 0 && box.wide <= 0, `${key} at ${width}x${height}: ${JSON.stringify(box)}`)
      assert.ok(box.composer <= height && box.foot <= height, `${key} at ${width}x${height}: ${JSON.stringify(box)}`)
    }
  }
  await page.setViewportSize({ width: 1920, height: 760 }); await shot('daily-short')
  assert.deepEqual(errors, [])
  console.log('PASS Studio group chat: people, invitations, mentions, replies, files, live updates, settings and page size')
} finally { await browser.close() }
