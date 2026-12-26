// Several bots on one request (0022): the choice above the composer, the card, stopping, and the exchanges. Offline.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fulfillLearningAsset } from './learning-asset.mjs'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000123'
const owner = id(1), prefix = 'user:' + owner + '/domain:', shots = process.env.SHOTS
const bots = [['研究伙伴', 'partner'], ['实验员', 'runner'], ['写作助手', 'writer']].map(([name, slug], i) => ({ name, slug, id: id(i + 2), status: 'active', projects: [prefix + 'research/project:hub'], runtime: { kind: 'native' } }))
const [lead, runner, writer] = bots, group = id(30)
const space = (key, num, ids) => ({ id: id(num), key, title: key, icon: key, scope_id: prefix + key, hub_id: prefix + key + '/project:hub', idx: num, hidden: false, version: 1, settings: {}, group_id: ids.length ? id(num + 20) : null, bot_ids: ids,
  bots: ids.map((bot_id, i) => ({ bot_id, primary: true, idx: i, pending: 0, running: 0, automations: 0 })) })
const spaces = [space('research', 10, bots.map(b => b.id)), space('learning', 11, []), space('daily', 12, [])]
const at = m => new Date(Date.now() - (60 - m) * 6e4).toISOString()
const say = (n, m, author, text, task = null) => ({ id: id(n), author_kind: author ? 'bot' : 'user', author_id: author?.id ?? owner, content: [{ type: 'text', text }], status: 'complete', task_id: task, created_at: at(m) })
const messages = [say(100, 1, null, '@研究伙伴 @实验员 @写作助手 把资料核对一遍，写成综述', id(201)), say(101, 2, lead, '分工：实验员核对数据，写作助手列提纲。', id(201)),
  say(102, 10, runner, '数据核对完 <img src=x>', id(202))]
const part = (n, bot, title, extra = {}) => ({ task_id: id(n), bot_id: bot.id, from_bot_id: lead.id, title, status: 'done', waiting_on: null, held_up: false, run_id: null, started_at: at(3), ended_at: at(10), task_ids: [id(n)], report: null, ...extra })
const card = { task_id: id(201), lead: lead.id, members: bots.map(b => b.id), title: '把资料核对一遍，写成综述', message_id: id(100), follows: false, state: 'working', leading: [id(201)], lead_task_id: id(201), lead_status: 'done', lead_waiting_on: null, lead_report: null, created_at: at(1), updated_at: at(10),
  parts: [part(202, runner, '核对全部数据'), part(203, writer, '列出综述提纲 <b>', { status: 'running', run_id: id(303), ended_at: null, report: { percent: 40, now: '写第二节', next: null, steps: [], due: null, at: at(58) } })], usage: { tokens: 23456, requests: 9, cost: { usd: .12 } } }
let teams = [card]
const writes = [], fixtures = { '/v1/auth/session': { user_id: owner, csrf_token: 'fixture' }, '/v1/me': { username: 'fixture' }, '/v1/bots': bots, '/v1/notifications': { items: [] }, '/v1/daily/calendar': { events: [], marks: [] }, '/v1/duties': {},
  '/v1/scopes': { items: [], next_cursor: null }, '/v1/workspaces': spaces, '/v1/workspaces/bootstrap': spaces }
const act = (n, bot, title) => ({ task_id: id(n), kind: 'handoff', bot_id: bot.id, from_bot_id: lead.id, message_id: null, title, detail: title + '，按附件的格式', status: 'done', waiting_on: null, created_at: at(3), updated_at: at(3) })
const task = (n, bot, title, status) => ({ id: id(n), bot_id: bot.id, conversation_id: group, scope_id: spaces[0].hub_id, title, status, waiting_on: null, created_at: at(3), report: null, team: id(201) })
fixtures['/v1/tasks'] = [task(203, writer, '列出综述提纲', 'running'), { ...task(400, lead, '别的事', 'running'), team: null }, task(204, runner, '再核对', 'queued')]
const reading = { activity: () => [act(202, runner, '核对全部数据'), act(203, writer, '列出综述提纲 <b>')], teams: () => teams, messages: () => messages,
  work: () => teams[0].state === 'working' ? [{ task_id: id(203), bot_id: writer.id, title: '列出综述提纲', status: 'running', waiting_on: null, run_id: id(303), started_at: at(3), unread: [], report: null, team: id(201) }] : [] }
const origin = 'https://mantle.invalid'
const files = new Map([['/', 'index.html'], ...['boot.js', 'app.js', 'app.css', 'chat-activity.js', 'desk-windows.js', 'chat-asks.js', 'notices.js', 'group-chat.js', 'group-chat.css'].map(f => ['/studio/' + f, f])])
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  const context = await browser.newContext({ serviceWorkers: 'block', viewport: { width: 1500, height: 920 } }), page = await context.newPage(), errors = []
  page.setDefaultTimeout(6000)
  await page.addInitScript(() => { window.WebSocket = class { send() {} close() {} } })
  page.on('pageerror', error => errors.push(error.stack))
  await page.route('**/*', route => {
    const req = route.request(), url = new URL(req.url()), path = url.pathname
    if (url.origin !== origin) return route.abort()
    const asset = fulfillLearningAsset(route)
    if (asset) return asset
    if (files.has(path)) return route.fulfill({ body: readFileSync(new URL('../dist/' + files.get(path), import.meta.url)), contentType: path === '/' ? 'text/html; charset=utf-8' : path.endsWith('.css') ? 'text/css' : 'application/javascript' })
    const read = path.startsWith(`/v1/conversations/${group}/`) && path.split('/')[4]
    if (req.method() === 'POST') {
      writes.push([path, req.postDataJSON()])
      if (path.endsWith('/team/stop')) teams = [{ ...card, state: 'stopped', parts: card.parts.map(p => ({ ...p, status: p.status === 'done' ? 'done' : 'cancelled', ended_at: at(20) })) }]
      if (read === 'messages') { const made = { ...say(150 + writes.length, 59, null, req.postDataJSON().content[0].text) }; messages.push(made); return route.fulfill({ json: made, status: 201 }) }
      return path in fixtures ? route.fulfill({ json: fixtures[path] }) : route.fulfill({ status: 204 })
    }
    return route.fulfill({ json: read && reading[read] ? url.searchParams.get('before') ? [] : reading[read]() : fixtures[path] ?? [] })
  })
  const chat = page.locator('#asst'), team = chat.locator('.team'), strip = page.locator('#askWork'), ask = page.locator('#ask'), choice = page.locator('#askTeam')
  await page.goto(origin + '/', { waitUntil: 'networkidle' })

  // One card for the whole: who leads, each part, how far it is, what it cost. No lines between pairs, no loose results.
  await team.waitFor()
  assert.equal(await chat.locator('.mark.pair').count(), 0)
  assert.equal(await team.locator('header b').innerText(), '3 个 Bot 分工合作')
  assert.equal(await team.locator('header small').innerText(), '已交回 1/2')
  const rows = await team.locator('li').allInnerTexts()
  assert.equal(rows.length, 3)
  assert.match(rows[0], /研究伙伴[\s\S]*牵头[\s\S]*等大家交回/)
  assert.match(rows[1], /实验员[\s\S]*已交回 · 7 分 0 秒[\s\S]*核对全部数据/)
  assert.match(rows[2], /写作助手[\s\S]*57 分[\s\S]*列出综述提纲 <b>[\s\S]*写第二节/)
  assert.match(await team.locator('footer').innerText(), /共用 2\.3 万 tokens，约 \$0\.12/)
  assert.equal(await chat.locator('.abody', { hasText: '数据核对完' }).count(), 0)
  assert.equal(await chat.locator('.abody img').count(), 0)
  // One line above the composer, not one per bot; it says who hears what you say now.
  assert.match(await strip.innerText(), /研究伙伴 等 3 个 Bot 正在合作[\s\S]*直接说话，由 研究伙伴 转达/)
  assert.equal(await strip.locator('[data-team-stop]').count(), 1)
  if (shots) await page.screenshot({ path: shots + '/team.png' })

  // A part opens to what was asked and answered, word for word.
  await team.locator('li').nth(1).locator('button').first().click()
  const window_ = page.locator('#mdet')
  assert.match(await window_.innerText(), /研究伙伴 与 实验员[\s\S]*按附件的格式[\s\S]*数据核对完 <img src=x>/)
  await page.keyboard.press('Escape')

  // Naming two bots offers the choice; the words set it, one click changes it, and it goes with the message.
  await ask.fill('@研究伙伴 看一下')
  assert.equal(await choice.isVisible(), false)
  await ask.fill('@研究伙伴 @writer 写一版提纲')
  const pressed = () => choice.locator('[aria-pressed=true]').innerText()
  assert.equal(await pressed(), '分工合作')
  assert.match(await choice.innerText(), /研究伙伴 牵头分工/)
  for (const text of ['@研究伙伴 @写作助手 你们各自说说看法', '@所有人 汇报进度']) { await ask.fill(text); assert.equal(await pressed(), '各自回答', text) }
  await choice.getByRole('button', { name: '分工合作' }).click()
  if (shots) await page.screenshot({ path: shots + '/team-choice.png' })
  await ask.press('Enter')
  await page.waitForFunction(() => !document.querySelector('#ask').value)
  const sent = writes.find(([path]) => path.endsWith('/messages'))[1]
  assert.deepEqual([sent.together, sent.content[0].text], [true, '@所有人 汇报进度'])
  await choice.waitFor({ state: 'hidden' })
  await ask.fill('只是补充一句'); await ask.press('Enter')
  await page.waitForFunction(() => !document.querySelector('#ask').value)
  assert.equal('together' in writes.findLast(([path]) => path.endsWith('/messages'))[1], false)

  // One part alone, then everyone.
  await team.getByRole('button', { name: '只停下 写作助手 这部分' }).click()
  await page.waitForFunction(() => !document.querySelector('.team [data-one]:disabled'))
  assert.ok(writes.some(([path]) => path === `/v1/tasks/${id(203)}/cancel`))
  await team.getByRole('button', { name: '全部停止' }).click()
  await team.locator('header small', { hasText: '已停止' }).waitFor()
  assert.ok(writes.some(([path]) => path === `/v1/tasks/${id(201)}/team/stop`))
  // Over: folded to one line, and a click unfolds it.
  assert.equal(await team.locator('ul').isVisible(), false)
  await team.locator('[data-team-fold]').click()
  assert.match(await team.locator('li').nth(2).innerText(), /已停止/)
  assert.equal(await strip.locator('[data-team-stop]').count(), 0)

  // The list of running work keeps the parts together and says so.
  await chat.locator('[role=tab]', { hasText: '进行中' }).click()
  const items = chat.locator('.item')
  await items.first().waitFor()
  assert.deepEqual((await items.allInnerTexts()).map(t => /和 (.+) 分工合作/.exec(t)?.[1] ?? null), ['实验员', '写作助手', null])

  // On a phone the card fits.
  teams = [{ ...card, state: 'merging', lead_status: 'running', parts: [...card.parts.map(p => ({ ...p, status: 'done', ended_at: at(20) })), part(205, runner, '一个很长很长的标题'.repeat(12), { from_bot_id: writer.id, status: 'waiting', waiting_on: 'device', held_up: true, ended_at: null })] }]
  await page.setViewportSize({ width: 390, height: 800 })
  await page.reload({ waitUntil: 'networkidle' })
  await page.locator('#phnav [data-ph-tab=chat]').click()
  await page.locator('#side .conv', { hasText: 'research群聊' }).click()
  await team.waitFor()
  assert.ok(await team.evaluate(el => el.scrollWidth <= el.clientWidth + 1 && el.getBoundingClientRect().right <= innerWidth))
  assert.ok(await team.evaluate(el => el.scrollHeight <= el.clientHeight + 1), 'every part is in sight')
  assert.match(await team.innerText(), /正在核对、合并[\s\S]*设备离线，已告诉研究伙伴/)
  if (shots) await page.screenshot({ path: shots + '/team-phone.png' })
  assert.deepEqual(errors, [])
  console.log('chat team ok')
} finally { await browser.close() }
