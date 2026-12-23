// The review council beside a draft: viewpoints, waiting, opinions in the text, ticking and sending back (0018).
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import { existsSync, mkdirSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000654'
const me = id(1), prefix = 'user:' + me + '/domain:', hub = prefix + 'research/project:hub'
const bots = [['写作助手', 'native'], ['数据校对', 'native'], ['Claude', 'acp'], ['日程助手', 'native']].map(([name, kind], i) => ({ name, id: id(i + 10), slug: 'bot' + i, status: 'active', role: 'research', version: 1,
  instructions: '职责', projects: i < 3 ? [hub] : [], runtime: kind === 'acp' ? { kind, agent: 'claude', device_id: id(60) } : { kind }, model_profiles: i ? {} : { chat: [{ model: 'glm-5' }] }, allowed_devices: [], home_device: null }))
const space = (key, title, n, ids) => ({ id: id(n), key, title, icon: key, scope_id: prefix + key, hub_id: prefix + key + '/project:hub', idx: n, hidden: false,
  version: 1, settings: {}, group_id: ids.length ? id(n + 100) : null, bot_ids: ids, bots: ids.map((bot_id, idx) => ({ bot_id, idx, primary: true, pending: 0, running: 0, automations: 0 })) })
const spaces = [space('research', '科研', 20, [bots[0].id]), space('learning', '学习', 21, []), space('daily', '个人日常', 22, [])]
const group = id(120), at = n => new Date(Date.now() - n * 1000).toISOString()
const chats = [{ id: group, kind: 'project', scope_id: hub, title: '科研群聊', bot_ids: [bots[0].id], archived_at: null, last_message_at: at(500), version: 1, shared: false, people: 1 }]
const text = '# 3DSSG 先验\n\n共 **1,335** 个场景，划分沿用官方的。\n\n' + '背景说明一段。\n\n'.repeat(30) + '- 长尾谓词按频次重采样，见 [附表](https://example.invalid/t)。\n\n<img src=x onerror=alert(1)>\n'
const draft = { id: id(401), scope_id: hub, bot_id: bots[0].id, run_id: id(400), tool: 'research.doc.draft', created_at: at(900), status: 'pending', version: 1, decided_at: null, proposal: { kind: 'domain', name: '3DSSG 数据集先验', summary: '类别、谓词与划分', text } }

const asked = { id: id(201), conversation_id: group, author_kind: 'bot', author_id: bots[0].id, role: 'user', status: 'complete', reply_to: null, created_at: at(600), author_name: null, author_of: null,
  content: [{ type: 'choice', question_id: 'a1', answered: 'once', prompt: `research.doc.draft · ${hub} · kind=domain · 5110 chars · 5ffe2573052b`, options: [{ id: 'once', label: 'Allow once' }] }] }

/* A small council on the server. */
let council = null, lenses = [{ id: id(700), lens: '术语对不对', looks_at: '名称是否和论文一致' }], notices = [], refuse = 0, serial = 800
const say = (quote, importance, problem, suggestion, place) => ({ quote, start: text.indexOf(quote), end: text.indexOf(quote) + quote.length, importance, problem, suggestion, place })
const seat = (n, lens, looks_at, why, bot) => ({ id: id(n), lens, looks_at, why, bot_id: bots[bot].id, status: null, started_at: null, ended_at: null, opinions: [] })
const convene = note => council = { id: id(serial++), kind: 'research_draft', scope: hub, subject_id: draft.id, subject_version: 1, current: true, title: draft.proposal.name, note, status: 'planning', plan_failed: false, version: 1, created_at: at(0), updated_at: at(3), seats: [], adopted: 0 }
const planned = seats => Object.assign(council, { status: 'ready', version: council.version + 1, plan_failed: !seats.length, seats })

const fixtures = { '/v1/auth/session': { user_id: me, csrf_token: 'fixture' }, '/v1/me': { username: 'alice' }, '/v1/bots': bots, '/v1/daily/calendar': { events: [], marks: [] }, '/v1/duties': {},
  '/v1/scopes': { items: [], next_cursor: null }, '/v1/conversations': chats, '/v1/role-templates': [] }
const origin = 'https://mantle.invalid', dist = new URL('../dist/', import.meta.url), shots = process.env.SHOTS
if (shots) mkdirSync(shots, { recursive: true })
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  const context = await browser.newContext({ serviceWorkers: 'block', viewport: { width: 1600, height: 900 } })
  const page = await context.newPage()
  page.setDefaultTimeout(6000)
  await page.addInitScript(() => { window.WebSocket = class { constructor() { this.readyState = 0 } send() {} close() {} } })
  const errors = [], writes = []
  page.on('pageerror', error => { errors.push(error.message); console.error(error.stack) })
  page.on('dialog', dialog => dialog.accept())
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname, verb = request.method()
    if (url.origin !== origin) return route.abort()
    const asset = fulfillLearningAsset(route)
    if (asset) return asset
    const file = path === '/' ? 'index.html' : path.startsWith('/studio/') ? path.slice(8) : ''
    if (file && existsSync(new URL(file, dist))) return route.fulfill({ body: readFileSync(new URL(file, dist)), contentType: file.endsWith('.html') ? 'text/html; charset=utf-8' : file.endsWith('.css') ? 'text/css' : 'application/javascript' })
    const reply = (json, status = 200) => route.fulfill({ json, status }), body = request.postDataJSON()
    if (path === '/v1/workspaces/bootstrap' || path === '/v1/workspaces') return reply(spaces)
    if (path === '/v1/notifications') return reply({ items: notices })
    if (path === '/v1/notifications/read') { notices = notices.filter(n => !body.ids.includes(n.id)); return reply({}) }
    if (path === '/v1/research/candidates') { const { proposal, ...row } = draft; return reply(draft.status === 'pending' ? [row] : []) }
    if (path === '/v1/research/candidates/' + draft.id) return reply(draft)
    if (verb !== 'GET') writes.push({ verb, path, body })
    const [, , kind, key, part] = path.split('/')
    if (kind === 'reviews') {
      if (!key && verb === 'GET') return reply({ council, lenses })
      if (!key) return reply(convene(body.note), 201)
      if (key === 'lenses' && verb === 'POST') { lenses = [{ id: id(701), ...body }, ...lenses]; return route.fulfill({ status: 204 }) }
      if (key === 'lenses') { lenses = lenses.filter(l => l.id !== part); return route.fulfill({ status: 204 }) }
      if (verb === 'GET') return reply(council)
      if (refuse && refuse--) return reply({ error: { code: 'state_conflict' } }, 409)
      if (part === 'replan') Object.assign(council, { status: 'planning', version: council.version + 1, note: body.note, updated_at: at(0) })
      if (part === 'start') Object.assign(council, { status: 'reviewing', version: council.version + 1, note: body.note, seats: body.seats.map((s, i) => ({ ...seat(900 + i, s.lens, s.looks_at, s.why, bots.findIndex(b => b.id === s.bot_id)), status: i ? 'running' : 'queued', started_at: at(75) })) })
      if (part === 'seats') Object.assign(council.seats.find(s => path.includes(s.id)), { status: 'queued' })
      if (part === 'stop') Object.assign(council, { status: 'stopped', version: council.version + 1 })
      if (part === 'adopt') { Object.assign(council, { status: 'adopted', current: false, adopted: body.picks.length + body.own.length }); draft.status = 'rejected' }
      return reply(council)
    }
    if (kind === 'conversations' && key) return reply(part === 'messages' && !url.searchParams.get('before') ? [asked] : part ? [] : chats[0])
    return verb === 'GET' ? reply(fixtures[path] ?? []) : reply({}, 202)
  })
  const shot = async name => shots && page.screenshot({ path: `${shots}/council-${name}.png` })
  await page.goto(origin + '/', { waitUntil: 'networkidle' })
  const reader = page.getByRole('dialog', { name: '文档草稿' }), hall = reader.getByRole('complementary', { name: '审议院' })
  await page.locator('#askTray').getByRole('button', { name: '看全文' }).click()
  const tab = reader.getByRole('button', { name: '审议院' })
  await tab.click()
  // A model reads the draft first. Its viewpoints can be changed before anyone starts.
  await hall.getByText('正在读这份内容，想该从哪些角度看').waitFor()
  assert.deepEqual(writes.at(-1), { verb: 'POST', path: '/v1/reviews', body: { kind: 'research_draft', scope: hub, subject_id: draft.id, version: 1, note: '' } })
  // Meanwhile the Bots can be picked, and a viewpoint of one's own written.
  const who = hall.getByRole('group', { name: '请哪些 Bot 来看' }), lens = hall.getByLabel('视角', { exact: true })
  assert.deepEqual((await who.getByRole('button').allInnerTexts()).map(x => x.replace(/\s+/g, ' ').trim().replace(/^\S (?=写作|数据|Claude)/, '')), ['写作助手 glm-5（起草者）', '数据校对 内置模型', 'Claude Claude Code'])
  assert.equal(await who.locator('[aria-pressed=true]').count(), 0)
  assert.equal(await hall.getByRole('button', { name: '开始审议' }).isDisabled(), true)
  await who.getByRole('button', { name: /^.*Claude Code/ }).click()
  await hall.getByRole('button', { name: '加一个视角' }).click()
  await lens.fill('图表对不对')
  await hall.getByLabel('具体看什么').fill('图和正文是否一致')
  assert.equal(await hall.getByRole('button', { name: '不等了，开始审议' }).isEnabled(), true)
  assert.match(await hall.innerText(), /共 1 次：Claude 1 次/)
  await shot('planning')
  // The proposals join it, all for the picked Bot; what is being typed stays.
  await hall.getByLabel('具体看什么').focus()
  planned([seat(850, '数字能不能复算', '1,335 从哪来', '', 1), seat(851, '图表对不对', '别的说法', '', 0)])
  await hall.getByText(/共 2 次：Claude 2 次/).waitFor()
  assert.deepEqual(await lens.evaluateAll(all => all.map(x => x.value)), ['图表对不对', '数字能不能复算'])
  assert.equal(await hall.getByLabel('具体看什么').first().evaluate(el => el === document.activeElement && el.value), '图和正文是否一致')
  await who.getByRole('button', { name: /数据校对/ }).click()
  await hall.getByText(/共 2 次：Claude 1 次、数据校对 1 次/).waitFor()
  // Proposing again keeps what I wrote.
  await hall.getByRole('button', { name: '重新提视角' }).click()
  await hall.getByText('正在读这份内容，想该从哪些角度看').waitFor()
  assert.deepEqual(await lens.evaluateAll(all => all.map(x => x.value)), ['图表对不对'])
  await hall.getByRole('button', { name: '去掉这个视角' }).click()
  for (const name of [/Claude Code/, /数据校对/]) await who.getByRole('button', { name }).click()
  planned([seat(850, '数字能不能复算', '1,335 从哪来', '后面的实验都引用它 <img src=x>', 1), seat(851, '划分有没有泄漏', '官方划分的训练和测试是否共享场景', '', 2), seat(852, '会不会误导实验', '重采样的说法', '', 1)])
  await lens.first().waitFor()
  assert.equal(await lens.count(), 3)
  assert.match(await hall.innerText(), /按这份内容现提的[\s\S]*共 3 次：数据校对 2 次、Claude 1 次/)
  // Only bots of this project, and what each runs on; the author is named as such.
  assert.deepEqual(await hall.getByLabel('由谁来看').first().locator('option').allInnerTexts(), ['写作助手 · glm-5（起草者）', '数据校对 · 内置模型', 'Claude · Claude Code'])
  await shot('choose')
  await hall.getByRole('button', { name: '去掉这个视角' }).nth(2).click()
  await hall.getByRole('button', { name: '术语对不对', exact: true }).click()
  await lens.first().fill('数字复算')
  await hall.getByRole('button', { name: '存下', exact: true }).first().click()
  await page.getByText('已存下，以后可以直接选').waitFor()
  assert.deepEqual(writes.at(-1).body, { lens: '数字复算', looks_at: '1,335 从哪来' })
  await hall.getByLabel('由谁来看').nth(2).selectOption(bots[2].id)
  await hall.getByLabel('这次重点看什么').fill('盯住数字')
  await hall.getByRole('button', { name: '加一个视角' }).click()
  await hall.getByRole('button', { name: '开始审议' }).click()
  await hall.getByRole('button', { name: '停止' }).waitFor()
  assert.deepEqual(writes.at(-1).body.seats.map(s => [s.lens, bots.findIndex(b => b.id === s.bot_id)]), [['数字复算', 1], ['划分有没有泄漏', 2], ['术语对不对', 2], ['', 1]])
  assert.equal(writes.at(-1).body.note, '盯住数字')
  council.seats.pop()
  // Who reads, for how long; the first opinions show while the others still read.
  Object.assign(council.seats[1], { status: 'done', ended_at: at(5), opinions: [say('划分沿用官方的', 2, '没写版本 <img src=x>', '写明用的是 v1 划分', 1), say('共 **1,335** 个场景，划分沿用官方的。', 3, '数字对不上官方的 1,482', '说明过滤了哪些场景', 0)].map((o, index) => ({ ...o, index })) })
  council.seats[2].status = 'failed'
  const cards = hall.locator('.rvo')
  await cards.first().waitFor()
  assert.match(await hall.locator('.rvs').innerText(), /数字复算\s*排队中[\s\S]*划分有没有泄漏\s*2 条意见 · 1 分 10 秒[\s\S]*术语对不对\s*没审成\s*重试/)
  council.seats[0].status = 'running'
  await hall.getByText(/正在看 1 分 \d\d 秒/).waitFor()
  await hall.getByRole('button', { name: '重试' }).click()
  assert.equal(writes.at(-1).path, `/v1/reviews/${council.id}/seats/${id(902)}/retry`)
  // Nothing is ticked by itself.
  assert.equal(await cards.locator('input:checked').count(), 0)
  assert.equal(await hall.getByRole('button', { name: '采纳，退回修改' }).isDisabled(), true)
  await cards.first().getByRole('checkbox').check()
  await shot('reviewing')
  // The rest arrive: the tick stays, and what two viewpoints say about one place stands together.
  Object.assign(council.seats[0], { status: 'done', ended_at: at(1), opinions: [{ ...say('1,335', 3, '没有统计脚本', '附上脚本和日期', 0), index: 0 }, { ...say('长尾谓词按频次重采样，见 [附表](https://example.invalid/t)。', 1, '附表没有给出倍率', '补一列倍率', 2), index: 1 }] })
  Object.assign(council.seats[2], { status: 'done', ended_at: at(1), opinions: [] })
  Object.assign(council, { status: 'done', version: 9 })
  await hall.getByText('4 条意见').waitFor()
  assert.equal(await cards.locator('input:checked').count(), 1)
  const together = hall.locator('.rvg.many')
  assert.match(await together.innerText(), /2 个视角都提到这一处[\s\S]*必须改[\s\S]*必须改/)
  assert.equal(await together.locator('.rvo').count(), 2)
  assert.match(await hall.locator('.rvs').innerText(), /术语对不对\s*没有要改的/)
  assert.equal(await hall.locator('img').count(), 0)
  // A click shows the sentence in the text, also where the page shows a link instead of its source.
  const shown = () => page.evaluate(() => [...CSS.highlights.get('rv-on')].map(r => [r.toString(), r.getBoundingClientRect().top]))
  await cards.filter({ hasText: '补一列倍率' }).locator('blockquote').click()
  await page.waitForFunction(() => { const [r] = CSS.highlights.get('rv-on'), v = document.querySelector('.kbwin .kbwb').getBoundingClientRect(), t = r?.getBoundingClientRect(); return t && t.top > v.top && t.bottom < v.bottom })
  assert.match((await shown())[0][0], /长尾谓词按频次重采样/)
  assert.equal(await page.evaluate(() => CSS.highlights.get('rv-all').size), 4)
  await cards.filter({ hasText: '说明过滤了哪些场景' }).locator('blockquote').click()
  assert.equal((await shown())[0][0], '共 1,335 个场景，划分沿用官方的。')
  // All urgent ones at once, one in my own words, and one of my own.
  await hall.getByRole('button', { name: '勾选「必须改」的 2 条' }).click()
  assert.equal(await cards.locator('input:checked').count(), 2)
  await cards.filter({ hasText: '补一列倍率' }).getByRole('button', { name: '改写' }).click()
  await hall.getByLabel('改写这条意见').fill('倍率写进正文')
  await hall.getByRole('button', { name: '加一条自己的' }).click()
  await hall.getByLabel('我的意见', { exact: true }).pressSequentially('补一张表')
  assert.equal(await hall.getByLabel('我的意见', { exact: true }).evaluate(el => el === document.activeElement), true)
  await shot('opinions')
  // On a phone the text stays above and the opinions below; nothing is cut off.
  await page.setViewportSize({ width: 390, height: 800 })
  assert.deepEqual(await reader.evaluate(el => [el.offsetWidth, el.offsetHeight, ...['.kbwb', '.rvb', '.rvf'].map(x => { const n = el.querySelector(x); return n.scrollWidth <= n.clientWidth && n.clientHeight > 40 })]), [390, 800, true, true, true])
  await shot('phone')
  await page.setViewportSize({ width: 1024, height: 700 })
  assert.ok(await reader.evaluate(el => el.querySelector('.rvb').scrollWidth <= el.querySelector('.rvb').clientWidth))
  await page.setViewportSize({ width: 1600, height: 900 })
  // Closed and opened again: the ticks are still there. A change elsewhere is shown, not overwritten.
  await tab.click()
  assert.equal(await hall.count(), 0)
  await tab.click()
  const send = hall.getByRole('button', { name: '采纳 4 条，退回修改' })
  await send.waitFor()
  refuse = 1
  await send.click()
  await hall.getByText('审议的状态变了，已经刷新，请再看一下。').waitFor()
  await send.click()
  await reader.waitFor({ state: 'hidden' })
  assert.deepEqual(writes.at(-1), { verb: 'POST', path: `/v1/reviews/${council.id}/adopt`, body: { version: 9, own: ['补一张表'],
    picks: [{ seat_id: id(901), index: 1 }, { seat_id: id(900), index: 0 }, { seat_id: id(900), index: 1, text: '倍率写进正文' }] } })
  await page.getByText('已采纳 4 条，退回给写作助手修改').waitFor()
  assert.equal(await page.evaluate(() => CSS.highlights.has('rv-all')), false)

  // The notice leads back to it. No answer from the model: the owner writes the viewpoints.
  draft.status = 'pending'; convene(''); planned([])
  notices = [{ id: id(300), kind: 'review.done', title: 'Review finished', body: '', priority: 'normal', source: { review_id: council.id }, read_at: null, delivered: { in_app: true }, created_at: at(1), updated_at: at(1) }]
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
  await page.locator('.xm-face').click()
  await page.locator('#xm [data-w="note"]').click()
  const card = page.locator('#xmWin')
  if (shots) await card.screenshot({ path: shots + '/council-notice.png' })
  await card.getByRole('button', { name: '看意见' }).click()
  await hall.getByText('这次没能自动提出视角（模型没有回答）').waitFor()
  assert.deepEqual(notices, [])
  assert.equal(await lens.count(), 1)
  await hall.getByRole('button', { name: '开始审议' }).click()
  assert.deepEqual(errors, [])
  console.log('review council: ok')
} finally { await browser.close() }
