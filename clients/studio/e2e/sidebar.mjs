// The sidebar and its tools in the real shell, offline: folding, pins, row menus, device status,
// the member list on a cold start, "/" commands, the command palette and describing a new bot.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import { mkdirSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000654'
const me = id(1), prefix = 'user:' + me + '/domain:'
const bots = ['研究伙伴', '写作助手', '实验执行', '论文解析员'].map((name, i) => ({ name, id: id(i + 10), status: 'active', role: 'research', version: 1,
  instructions: '职责', projects: [], runtime: { kind: 'native' }, model_profiles: {}, allowed_devices: [], home_device: null }))
// One bot is answered by an agent on a device, whose plan has limits.
bots[2].runtime = { kind: 'acp', device_id: id(70), agent: 'claude', cwd: '/home/me', fallback: 'wait' }
const hence = hours => new Date(Date.now() + hours * 36e5 + 3e4).toISOString()
const quotas = [{ device_id: id(70), device: 'VPS服务器', agent: 'claude', read_at: new Date().toISOString(), trouble: null, pending: false, windows: [
  { pool: 'Plan usage', label: '5-hour limit', minutes: 300, used_percent: 94.4, resets_at: hence(2) }, { pool: 'Plan usage', label: 'Weekly limit', minutes: 10080, used_percent: 25.3, resets_at: hence(75) },
  { pool: 'Opus <b>weekly', label: 'Weekly limit', minutes: 10080, used_percent: 100, resets_at: hence(-1) }] },
  { device_id: id(71), device: '工位', agent: 'codex-local', windows: [], read_at: null, trouble: 'old_client', pending: false }]
const space = (key, title, n, ids) => ({ id: id(n), key, title, icon: key, scope_id: prefix + key, hub_id: prefix + key + '/project:hub', idx: n, hidden: false,
  version: 1, settings: {}, group_id: ids.length ? id(n + 100) : null, bot_ids: ids, bots: ids.map((bot_id, idx) => ({ bot_id, idx, primary: true, pending: 0, running: idx ? 0 : 1, automations: 0 })) })
const spaces = [space('research', '科研', 20, bots.map(b => b.id)), space('learning', '学习', 21, []), space('daily', '个人日常', 22, [])]
const lab = spaces[0], room = id(130)
const chats = [{ id: lab.group_id, kind: 'project', scope_id: lab.hub_id, title: '科研群聊', bot_ids: lab.bot_ids, archived_at: null, last_message_at: null, version: 1, shared: false, people: 1 },
  { id: room, kind: 'group', scope_id: lab.hub_id, title: '投稿小组', bot_ids: [bots[1].id], archived_at: null, last_message_at: null, version: 1, shared: true, people: 2 }]
const person = (n, name, mine, list) => ({ user_id: n, name, role: mine ? 'host' : 'member', joined_at: '2026-12-22T00:00:00Z', me: mine, bots_open: false, bots: list.map(b => ({ id: b.id, name: b.name, color: '#0ea5a4' })) })
const members = { [lab.group_id]: { conversation_id: lab.group_id, title: '科研群聊', version: 1, archived: false, host: true, invitations: [], people: [person(me, 'alice', true, bots)] },
  [room]: { conversation_id: room, title: '投稿小组', version: 1, archived: false, host: true, invitations: [], people: [person(me, 'alice', true, [bots[1]]), person(id(2), 'bob', false, [])] } }
const gpu = (index, util_pct, used) => ({ index, name: 'RTX 3090', util_pct, mem_used_mb: used, mem_total_mb: 24576, temp_c: 71 })
let devices = [
  { id: id(70), name: '旧客户端 <img src=x>', health: 'online', measured: false, load: null, gpu_models: ['RTX 4060'], job: null },
  { id: id(71), name: '3090GPU服务器', health: 'online', measured: true, load: { cpu_pct: 12.4, mem_used_bytes: 32e9, mem_total_bytes: 128e9, disk_used_bytes: 1.9e12, disk_total_bytes: 2e12, gpus: [gpu(0, 97, 20480), gpu(1, 3, 100)] }, gpu_models: ['RTX 3090', 'RTX 3090'], job: 'edge-pool-v2' },
  { id: id(72), name: '家里的笔记本', health: 'offline', measured: false, load: null, gpu_models: [], job: null }]
const plan = { name: '审稿人', summary: '投稿前替你找问题', template: 'reviewer', instructions: '逐段检查论证。', style: '直接', workspace: 'research', starters: ['看看这篇摘要', '检查实验部分'], questions: ['要投哪个会议？'] }
const templates = [{ id: 'research', name: '研究员', instructions: '' }, { id: 'reviewer', name: '审阅', instructions: '只看证据' }]
const fixtures = { '/v1/auth/session': { user_id: me, csrf_token: 'fixture' }, '/v1/me': { username: 'alice' }, '/v1/bots': bots, '/v1/notifications': { items: [] },
  '/v1/daily/calendar': { events: [], marks: [] }, '/v1/duties': {}, '/v1/scopes': { items: [], next_cursor: null }, '/v1/conversations': chats, '/v1/role-templates': templates }
const origin = 'https://mantle.invalid'
const files = new Map([['/', 'index.html'], ['/studio/boot.js', 'boot.js'], ['/studio/app.js', 'app.js'], ['/studio/app.css', 'app.css'], ['/studio/papers.js', 'papers.js'], ['/studio/papers.css', 'papers.css'], ['/studio/bot-editor.js', 'bot-editor.js']])
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
const shots = process.env.SHOTS
if (shots) mkdirSync(shots, { recursive: true })
try {
  const context = await browser.newContext({ serviceWorkers: 'block', viewport: { width: 1600, height: 900 } })
  const page = await context.newPage()
  page.setDefaultTimeout(5000)
  const errors = [], writes = []
  let membersFail = true, conflict = true, draftFails = true, release = null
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
    if (path === '/v1/devices/agent-quotas') return reply({ items: quotas })
    if (path === '/v1/devices/overview') return reply({ items: [{ device: { id: id(70), name: 'VPS服务器', status: 'online' } }, { device: { id: id(71), name: '工位', status: 'offline' } }] })
    if (path === '/v1/devices/' + id(70) + '/agents') return reply({ items: [{ adapter: 'claude', tier: 'acp', available: true, auth_status: 'unknown' }] })
    if (path === '/v1/devices/' + id(70) + '/invoke') return reply({ ok: true, data: { home: '/home/me', allowed: ['/'] } })
    if (path === '/v1/devices/pulse') return devices ? reply({ items: devices }) : reply({}, 500)
    const [, , kind, key, part] = path.split('/')
    if (kind === 'conversations' && key && verb === 'GET') return part === 'members' ? membersFail ? reply({}, 500) : reply(members[key]) : reply(part === 'messages' ? [] : chats.find(c => c.id === key))
    if (verb === 'GET') return reply(fixtures[path] ?? [])
    const body = request.postDataJSON()
    writes.push({ verb, path, body })
    if (path === '/v1/bots/draft') {
      await new Promise(done => { release = done })
      return draftFails ? reply({ error: { code: 'provider_unavailable', details: { reason: 'unavailable' } } }, 503) : reply(body.feedback ? { ...body.current, style: '温和' } : plan)
    }
    if (path === '/v1/bots') { const bot = { ...bots[0], id: id(40), name: body.name }; bots.push(bot); return reply(bot, 201) }
    if (kind === 'bots') { const bot = bots.find(b => b.id === key); bot.status = part === 'pause' ? 'paused' : 'active'; return reply(bot) }
    if (kind === 'workspaces') {
      const row = spaces.find(s => s.id === key)
      if (conflict) { conflict = false; row.version++; return reply({ error: { code: 'version_conflict' } }, 409) }
      assert.equal(body.if_version, row.version)
      row.version++
      if (body.settings) Object.assign(row.settings, body.settings)
      if (body.bots) { row.bots = body.bots.map((b, idx) => ({ ...b, idx, pending: 0, running: 0, automations: 0 })); row.bot_ids = row.bots.map(b => b.bot_id); chats[0].bot_ids = row.bot_ids }
      return reply(row)
    }
    if (kind === 'conversations' && !key) {
      const made = { ...chats[1], id: id(140), title: body.title, bot_ids: body.bot_ids, people: 1 }
      chats.push(made); members[made.id] = { ...members[room], conversation_id: made.id, title: made.title }
      return reply(made, 201)
    }
    if (kind === 'conversations' && verb === 'PATCH') { const chat = chats.find(c => c.id === key); if (body.archived) chat.archived_at = '2026-12-22T00:00:00Z'; if (body.title) chat.title = members[key].title = body.title; chat.version++; return reply(chat) }
    return reply({}, 202)
  })
  const shot = name => shots ? page.screenshot({ path: `${shots}/${name}.png` }) : null
  const side = page.locator('#side'), asst = page.locator('#asst'), ask = page.locator('#ask'), menu = page.locator('#sidemenu')
  const list = side.locator('.conv-list'), names = () => list.locator('.conv .meta b').allInnerTexts()
  const fold = name => list.locator('[data-side=fold]', { hasText: name })
  const more = async (name, item) => { await list.locator('.siderow', { hasText: name }).hover(); await side.getByRole('button', { name: name + ' 的更多操作' }).click(); await menu.getByRole('menuitem', { name: item, exact: true }).click() }

  const load = async go => { await go; await side.locator('[data-side-devices] [data-side=fold]').waitFor() }
  await load(page.goto(origin + '/', { waitUntil: 'networkidle' }))
  // Chats and bots are separate, one line each, and never list everyone's names.
  assert.deepEqual(await names(), ['科研群聊', '投稿小组', ...bots.map(b => b.name)])
  assert.equal(await list.getByText('空闲').count(), 0)
  assert.equal(await asst.locator('.asst-head .who span').innerText(), '4 个 Bot')
  assert.ok((await list.locator('.conv').first().boundingBox()).height <= 38)

  // Devices: how busy each one is, without opening settings.
  const devs = side.locator('[data-side-devices]')
  await devs.getByText('2/3 在线').waitFor()
  assert.deepEqual(await devs.locator('.sdn').allInnerTexts(), ['3090GPU服务器', '旧客户端 <img src=x>', '家里的笔记本'])
  assert.equal(await devs.locator('img').count(), 0)
  assert.match(await devs.locator('.sdr').first().innerText(), /GPU 97%\s*CPU 12%/)
  await devs.locator('.sdr').first().click()
  assert.match(await devs.locator('.sdd').innerText(), /edge-pool-v2[\s\S]*GPU 0\s*97% · 20\/24 GB · 71°C[\s\S]*GPU 1\s*3%[\s\S]*32 GB \/ 128 GB[\s\S]*1\.9 TB \/ 2\.0 TB/)
  await shot('side')

  // The top bar: files start with the device, and the pins say what is left.
  const top = page.locator('#top')
  await top.getByRole('button', { name: '文件' }).click()
  const pick = page.locator('#sidemenu')
  assert.deepEqual(await pick.locator('button').allInnerTexts().then(all => all.map(x => x.replace(/\s+/g, ' '))), ['3090GPU服务器', '旧客户端 <img src=x>', '家里的笔记本 离线'])
  assert.ok(await pick.locator('button').nth(2).isDisabled())
  await shot('top-files')
  await page.keyboard.press('Escape')
  const agent = top.locator('[data-resource-pin=ag]')
  assert.match((await agent.innerText()).replace(/\s+/g, ' '), /Claude 5h ?94% 周 ?25%/)
  await top.locator('[data-resource-pin=gpu]').waitFor()
  assert.equal(await top.locator('[data-resource-pin=oc]').count(), 0)
  // The rings next to the bot's name, and all the windows on hover.
  await list.locator('.conv', { hasText: '实验执行' }).click()
  const rings = asst.locator('.asst-head [data-quota]')
  assert.match((await rings.innerText()).replace(/\s+/g, ' '), /5h 94% ?周 25%/)
  await rings.hover()
  const tip = page.locator('.aqtip')
  assert.match(await tip.innerText(), /Claude Code · VPS服务器[\s\S]*5 小时\s*94\.4%\s*2 小时后重置[\s\S]*一周\s*25\.3%\s*3 天 3 小时后重置[\s\S]*Opus <b>weekly\s*已重置/)
  await shot('quota-tip')
  await page.mouse.move(700, 500)
  await tip.waitFor({ state: 'detached' })
  await agent.click()
  const cards = page.locator('[data-fwin=ag] [data-resource-card=agent]')
  assert.equal(await cards.count(), 2)
  assert.match(await cards.nth(0).innerText(), /Claude Code\s*VPS服务器\s*接近上限/)
  assert.match(await cards.nth(1).innerText(), /Codex\s*工位[\s\S]*更新这台设备的 Mantle 客户端/)
  await shot('quota-panel')
  await agent.click()
  await list.locator('.conv', { hasText: '科研群聊' }).click()
  await devs.locator('.sdr').first().click()
  await devs.locator('.sdr').nth(1).click()
  await devs.getByText('更新这台设备的客户端后').waitFor()
  await devs.locator('.sdr').nth(1).click()

  // The member list opens before any message was ever sent, and says so when it cannot be read.
  await asst.getByRole('tab', { name: '成员' }).click()
  await asst.getByText('成员没有加载出来').waitFor()
  membersFail = false
  await asst.getByRole('button', { name: '重试' }).click()
  await asst.locator('.cvp').getByText('alice').waitFor()
  await shot('people')

  // Folding and pinning survive a reload; a changed workspace is read again before pinning.
  await fold('Bot').click()
  assert.deepEqual(await names(), ['科研群聊', '投稿小组'])
  await load(page.reload({ waitUntil: 'networkidle' }))
  assert.deepEqual(await names(), ['科研群聊', '投稿小组'])
  await fold('Bot').click()
  await more('实验执行', '置顶')
  await fold('置顶').waitFor()
  assert.deepEqual(writes.at(-1).body, { if_version: 2, settings: { 'ui.pins': ['bot:' + bots[2].id] } })
  await more('投稿小组', '置顶')
  await fold('置顶').getByText('2').waitFor()
  assert.deepEqual((await names()).slice(0, 3), ['实验执行', '投稿小组', '科研群聊'])
  await load(page.reload({ waitUntil: 'networkidle' }))
  assert.deepEqual((await names()).slice(0, 2), ['实验执行', '投稿小组'])
  await more('实验执行', '取消置顶')
  await fold('置顶').getByText('1').waitFor()

  // Row menus act on the row, not on the open chat.
  await more('投稿小组', '改群名')
  await page.locator('#chat-rename [name=title]').fill('投稿组')
  await page.locator('#chat-rename').getByRole('button', { name: '保存' }).click()
  await list.getByText('投稿组').waitFor()
  await more('写作助手', '暂停')
  await list.locator('.siderow', { hasText: '写作助手' }).getByText('已暂停').waitFor()
  await more('论文解析员', '移出工作面')
  await list.getByText('论文解析员').waitFor({ state: 'detached' })
  assert.deepEqual(writes.at(-1).body.bots.map(b => b.bot_id), bots.slice(0, 3).map(b => b.id))
  await more('研究伙伴', '设置')
  await page.locator('#botpop').waitFor()
  await page.keyboard.press('Escape')

  // A new chat, name optional, and the dialog stays while the sidebar refreshes itself.
  await side.getByRole('button', { name: '新建群聊' }).click()
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
  await page.waitForTimeout(200)
  await page.locator('#chat-new').getByLabel('写作助手').uncheck()
  await page.locator('#chat-new').getByRole('button', { name: '建群' }).click()
  await asst.locator('.asst-head').getByText('研究伙伴、实验执行').waitFor()
  await more('研究伙伴、实验执行', '退出或关闭群聊')
  await list.locator('.siderow', { hasText: '研究伙伴、实验执行' }).waitFor({ state: 'detached' })

  // "/" commands: filter, run, pass an argument; other text still sends.
  await list.getByText('科研群聊').click()
  await ask.focus(); await ask.pressSequentially('/')
  const slash = page.locator('#askSlash')
  await slash.getByRole('option').nth(5).waitFor()
  await shot('slash')
  await ask.pressSequentially('成员'); await ask.press('Enter')
  await asst.locator('.cvp').first().waitFor()
  await asst.getByRole('tab', { name: '对话' }).click()
  const sent = () => writes.filter(w => w.path.endsWith('/messages'))
  assert.equal(sent().length, 0)
  await ask.pressSequentially('/invite dave'); await ask.press('Enter')
  await page.getByText('已邀请 dave').waitFor()
  assert.deepEqual(writes.at(-1).body, { username: 'dave' })
  await asst.getByRole('tab', { name: '对话' }).click()
  await ask.pressSequentially('/总结'); await ask.press('Enter')
  await page.waitForFunction(() => !document.getElementById('ask').value)
  await page.waitForTimeout(150)
  assert.match(sent().at(-1).body.content[0].text, /^总结一下/)

  // The palette finds chats, panels and settings and is driven by the keyboard alone.
  await page.keyboard.press('Control+k')
  const pal = page.locator('#palette')
  await pal.getByRole('option').first().waitFor()
  await shot('palette')
  await page.keyboard.type('实验执行'); await page.keyboard.press('Enter')
  await asst.locator('.asst-head').getByText('实验执行').waitFor()
  await page.locator('#top .search').click()
  await page.keyboard.type('用量'); await page.keyboard.press('Enter')
  await page.locator('#mgmt .mgnav [data-s=usage][aria-current=true]').waitFor()
  await page.locator('#mgmt [data-act=mClose]').click()
  await page.keyboard.press('Control+k'); await page.keyboard.press('Escape')
  assert.equal(await pal.count(), 0)

  // Describe a bot; keep the words when no model answers; change the draft; create it.
  await side.getByRole('button', { name: '新建 Bot' }).click()
  const making = page.locator('#bot-new')
  await making.locator('[name=wish]').fill('投稿前帮我审论文')
  await shot('describe')
  await making.getByRole('button', { name: '帮我搭好' }).click()
  await making.getByText('正在设计这个 Bot').waitFor()
  release()
  await making.getByText(/没有可用的模型/).waitFor()
  assert.equal(await making.locator('[name=wish]').inputValue(), '投稿前帮我审论文')
  draftFails = false
  await making.getByRole('button', { name: '帮我搭好' }).click()
  await page.waitForTimeout(100); release()
  await making.locator('[name=instructions]').waitFor()
  assert.equal(await making.locator('[name=template]').inputValue(), 'reviewer')
  await making.getByText('要投哪个会议？').waitFor()
  // Where it runs is chosen before it exists.
  await making.locator('[data-execution]').selectOption({ label: 'Claude Code · VPS服务器' })
  await making.locator('[name=cwd]').waitFor()
  await page.waitForFunction(() => document.querySelector('#bot-new [name=cwd]').value === '/home/me')
  assert.match((await making.locator('[data-quota-box] [data-quota]').innerText()).replace(/\s+/g, ' '), /5h 94% ?周 25%/)
  await shot('draft')
  await making.locator('[name=name]').fill('审稿搭档')
  await making.locator('[name=feedback]').fill('语气温和些'); await making.locator('[name=feedback]').press('Enter')
  await page.waitForTimeout(100); release()
  await making.locator('[name=style]').waitFor()
  assert.equal(writes.at(-1).body.current.name, '审稿搭档'); assert.equal(writes.at(-1).body.feedback, '语气温和些')
  assert.equal(await making.locator('[name=style]').inputValue(), '温和')
  await making.getByRole('button', { name: '创建' }).click()
  await asst.locator('.asst-head').getByText('审稿搭档').waitFor()
  const made = writes.find(w => w.path === '/v1/bots').body
  assert.deepEqual(made.executor, { kind: 'local_agent', device_id: id(70), agent: 'claude', cwd: '/home/me', fallback: 'native' })
  assert.deepEqual(made.placement, { home_device: id(70), allowed_devices: [] })
  const { executor: _where, placement: _reach, ...card } = made
  assert.deepEqual({ ...card, slug: '' }, { template: 'reviewer', name: '审稿搭档', slug: '', instructions: '逐段检查论证。', style: '温和', projects: [lab.hub_id] })
  assert.deepEqual(await page.locator('#sugs button').allInnerTexts(), plan.starters)

  // Many bots and a small window: the list scrolls, the device section and the links stay.
  for (const [width, height] of [[1600, 620], [1024, 560]]) {
    await page.setViewportSize({ width, height }); await page.waitForTimeout(80)
    const box = await page.evaluate(() => ({ page: document.scrollingElement.scrollHeight - innerHeight, foot: document.querySelector('.mlinks2').getBoundingClientRect().bottom, mid: document.querySelector('.side-mid').clientHeight, wide: document.querySelector('.side-mid').scrollWidth - document.querySelector('.side-mid').clientWidth }))
    assert.ok(box.page <= 0 && box.foot <= height && box.mid > 100 && box.wide <= 0, JSON.stringify(box))
  }
  assert.deepEqual(errors, [])
  console.log('PASS Studio sidebar: folding, pins, row menus, devices, members, commands, palette and described bots')
} finally { await browser.close() }
