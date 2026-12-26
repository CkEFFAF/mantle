// A learning plan led by a local agent: only a topic, waiting, reading it, dropping parts, sending back and using it (0020).
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import { existsSync, mkdirSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000655'
const me = id(1), prefix = 'user:' + me + '/domain:', host = id(60)
const bots = [['学习教练', 'native'], ['Claude', 'acp'], ['Codex', 'acp']].map(([name, kind], i) => ({ name, id: id(i + 10), slug: 'bot' + i, status: 'active', role: 'learning', version: 1, instructions: '', projects: [],
  runtime: kind === 'acp' ? { kind, agent: name.toLowerCase(), device_id: host, cwd: '/w' } : { kind }, model_profiles: {}, permission_mode: { preset: i === 2 ? 'ask_for_risky' : 'full_trust' }, allowed_devices: [], home_device: null }))
const spaces = ['research', 'learning', 'daily'].map((key, i) => ({ id: id(20 + i), key, title: ['科研', '学习', '个人日常'][i], icon: key, scope_id: prefix + key, hub_id: prefix + key + '/project:hub', idx: i, hidden: false,
  version: 1, settings: {}, group_id: null, bot_ids: [], bots: [] }))
const plan = { space_id: id(200), title: 'WAL <img src=x onerror=alert(1)> 为什么快', summary: '从顺序写讲起。', nodes: [{ label: 'WAL' }, { label: '检查点' }], links: [],
  sources: [{ key: 'w1', title: 'Write-Ahead Logging', url: 'https://sqlite.org/wal.html', paper_id: null, source_id: null, anchors: [], excerpt: 'Changes are appended to a <b>separate</b> WAL file.', why: '官方文档' },
    { key: 'w2', title: '可疑来源', url: 'javascript:alert(1)', paper_id: null, source_id: null, anchors: [], excerpt: 'x', why: '' },
    { key: 'p1', title: 'ARIES', url: '', paper_id: id(300), source_id: null, anchors: ['s-1'], excerpt: 'Repeating history.', why: '' }],
  chapters: [{ title: '先写日志', trunk: 'WAL', parts: [{ kind: 'part', heading: '组成', labels: ['检查点'] }], missing: [], sources: ['w1', 'p1'] },
    { title: '恢复', trunk: '检查点', parts: [{ kind: 'pre', heading: '先学', labels: ['WAL'] }], missing: ['崩溃测试'], sources: [] }] }
let made = [], tasks = new Map(), serial = 400, refuse = null, assigned = {}, notices = []
const origin = 'https://mantle.invalid', dist = new URL('../dist/', import.meta.url), shots = process.env.SHOTS
if (shots) mkdirSync(shots, { recursive: true })
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  const context = await browser.newContext({ serviceWorkers: 'block', viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  page.setDefaultTimeout(8000)
  await page.addInitScript(() => { window.WebSocket = class { constructor() { this.readyState = 0 } send() {} close() {} } })
  const errors = [], writes = []
  page.on('pageerror', error => { errors.push(error.message); console.error(error.stack) })
  page.on('dialog', dialog => dialog.accept())
  const fixtures = { '/v1/auth/session': { user_id: me, csrf_token: 'fixture' }, '/v1/me': { username: 'alice' }, '/v1/bots': bots, '/v1/daily/calendar': { events: [], marks: [] },
    '/v1/scopes': { items: [], next_cursor: null }, '/v1/devices': [{ id: host, name: '笔记本', status: 'online' }] }
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname, verb = request.method()
    if (url.origin !== origin) return route.abort()
    const asset = fulfillLearningAsset(route)
    if (asset) return asset
    const file = path === '/' ? 'index.html' : path.startsWith('/studio/') ? path.slice(8) : ''
    if (file && existsSync(new URL(file, dist))) return route.fulfill({ body: readFileSync(new URL(file, dist)), contentType: file.endsWith('.html') ? 'text/html; charset=utf-8' : file.endsWith('.css') ? 'text/css' : 'application/javascript' })
    const reply = (json, status = 200) => route.fulfill({ json, status }), body = request.postDataJSON()
    if (verb !== 'GET') writes.push({ verb, path, body })
    if (path === '/v1/workspaces/bootstrap' || path === '/v1/workspaces') return reply(spaces)
    if (path === '/v1/notifications') return reply({ items: notices })
    if (path === '/v1/notifications/read') { notices = []; return reply({}) }
    if (path === '/v1/duties') return reply(assigned)
    if (path.startsWith('/v1/duties/assignments/')) { assigned[path.split('/').at(-1)] = body.bot_id; return reply(body) }
    if (path === '/v1/learning/spaces') return reply(made)
    if (path === '/v1/learning/graph') return reply({ nodes: [], memberships: [], links: [], suggestions: [], pending: 0, unverified: 0 })
    if (path === '/v1/learning/plans' && verb === 'POST') {
      if (refuse) { const r = refuse; refuse = null; return reply({ error: { code: 'state_conflict', message: 'x', details: { reason: r } } }, 409) }
      const { previous_id, ...rest } = body, task = { id: id(serial++), status: 'queued', web: bots.find(b => b.id === body.bot_id).runtime.kind === 'acp', plan: null, decision: null, created_at: new Date(Date.now() - 200000).toISOString(), ...rest }
      if (!task.space_id) {
        task.space_id = id(200 + made.length)
        made.push({ id: task.space_id, title: body.topic, kind: body.goal, trunk_order: [], version: 1 })
      }
      if (previous_id) tasks.get(previous_id).decision = 'modify'
      tasks.set(task.id, task); return reply(task, 201)
    }
    if (path === '/v1/learning/plans/open') return reply([...tasks.values()].reverse().filter(t => ['queued', 'running', 'waiting', 'failed'].includes(t.status) || t.status === 'done' && !t.decision).map(({ plan, ...t }) => t))
    if (path.startsWith('/v1/learning/plans/') && verb === 'DELETE') { const t = tasks.get(path.split('/').at(-1)); if (t.status === 'done') t.decision ??= 'reject'; else t.status = 'cancelled'; return route.fulfill({ status: 204 }) }
    if (path === '/v1/learning/plans') return reply([...tasks.values()].at(-1) ?? null)
    const [, , , , key, part] = path.split('/')
    if (path.startsWith('/v1/learning/plans/') && !part) return tasks.has(key) ? reply(tasks.get(key)) : reply({}, 404)
    if (part === 'apply') { tasks.get(key).decision = 'adopt'; return reply({ book: { id: key }, chapters: [] }) }
    return verb === 'GET' ? reply(fixtures[path] ?? []) : reply({}, 202)
  })
  const shot = async name => shots && page.screenshot({ path: `${shots}/plan-${name}.png` })
  await page.goto(origin + '/', { waitUntil: 'networkidle' })
  await page.locator('[data-act="ws"][data-ws="learning"]').first().click()
  await page.locator('[data-act="lNew"]:visible').first().click()
  await page.locator('#nwT').fill('WAL 为什么快')
  await page.getByRole('button', { name: '让 Agent 找资料、拟大纲' }).click()
  // Its own window; no material and no space are needed first, and a local agent is offered first.
  const win = page.getByRole('dialog', { name: '学习方案' })
  await win.waitFor()
  assert.equal(await page.locator('#lnew').count(), 0)
  assert.equal(await win.getByLabel('想学什么').inputValue(), 'WAL 为什么快')
  const who = win.getByRole('group', { name: '交给谁' }).getByRole('button')
  assert.deepEqual((await who.allInnerTexts()).map(x => x.split('\n')[0]), ['Claude', 'Codex', '学习教练'])
  assert.equal(await who.first().getAttribute('aria-pressed'), 'true')
  assert.match(await win.innerText(), /会上网找[\s\S]*只用已有资料[\s\S]*读不到你电脑上的文件/)
  await win.getByLabel('要求或参考链接').fill('侧重源码')
  await shot('ask')
  // An old client is named, and trying again does not make a second space.
  refuse = 'client_outdated'
  const go = win.getByRole('button', { name: '开始找资料、拟大纲' })
  await go.click()
  await win.getByText('客户端太旧，更新后才能让 Agent 上网').waitFor()
  refuse = 'plan_in_progress'
  await go.click()
  await win.getByText(/请选用原 Bot/).waitFor()
  assert.equal(made.length, 0)
  await go.click()
  await win.getByText(/已交给 Claude，排队中/).waitFor()
  assert.equal(writes.filter(w => w.path === '/v1/learning/spaces').length, 0)
  assert.equal(made.length, 1)
  assert.deepEqual(writes.at(-1).body, { space_id: null, bot_id: bots[1].id, topic: 'WAL 为什么快', goal: 'hobby', depth: 'system', instruction: '侧重源码' })
  const first = [...tasks.values()][0]
  first.status = 'running'
  await win.getByText('正在搜索、阅读和拟大纲').waitFor()
  assert.match(await win.innerText(), /已用 3 分/)
  await shot('wait')
  // Sent to the background it goes on, stays in sight on the shelf and in the side bar, and opens again.
  assert.ok((await win.boundingBox()).height < 300)
  await win.getByRole('button', { name: '转到后台' }).click()
  await win.waitFor({ state: 'detached' })
  assert.match(await page.locator('#toast').innerText(), /在后台继续/)
  assert.equal(writes.filter(w => w.verb === 'DELETE').length, 0)
  const card = page.locator('.shplans li')
  assert.match(await card.innerText(), /WAL 为什么快[\s\S]*Claude · 在搜索、阅读、拟大纲 · 已用 3 分/)
  assert.equal(await page.locator('.nbplan').count(), 1)
  await shot('background')
  await card.getByRole('button', { name: '查看' }).click()
  await win.getByText('正在搜索、阅读和拟大纲').waitFor()
  await win.getByRole('button', { name: '关闭' }).click()
  await win.waitFor({ state: 'detached' })
  await card.getByRole('button', { name: '查看' }).click()
  await win.waitFor()
  Object.assign(first, { status: 'done', plan })
  await win.getByRole('heading', { name: '来源' }).waitFor()
  // Text from the web stays text; only an http address becomes a link, and it is not called checked.
  assert.equal(await win.locator('.lpb img, .lpb b b').count(), 0)
  assert.deepEqual(await win.locator('.lpb a').evaluateAll(all => all.map(a => [a.href, a.rel, a.target])), [['https://sqlite.org/wal.html', 'noopener noreferrer', '_blank']])
  const text = await win.innerText()
  assert.match(text, /sqlite\.org · 由 Claude 摘录，未核对/)
  assert.match(text, /你的论文，原文/)
  assert.match(text, /还缺依据：崩溃测试/)
  await shot('plan')
  // Dropping a source shows at once in the chapters that rest on it.
  assert.match(text, /依据：Write-Ahead Logging；ARIES/)
  await win.getByLabel('使用来源：ARIES').uncheck()
  assert.match(await win.innerText(), /依据：Write-Ahead Logging\n/)
  await win.getByLabel('要它改什么').fill('第二章太浅')
  await win.getByRole('button', { name: '退回，让它重做' }).click()
  await win.getByText(/排队中/).waitFor()
  assert.equal(writes.at(-1).body.previous_id, first.id)
  assert.equal(writes.at(-1).body.space_id, first.space_id)
  assert.equal(made.length, 1)
  assert.equal(writes.at(-1).body.instruction, '第二章太浅')
  // Closed meanwhile: the notice opens the same plan again.
  await page.keyboard.press('Escape')
  await win.waitFor({ state: 'detached' })
  const second = [...tasks.values()][1]
  Object.assign(second, { status: 'done', plan })
  notices = [{ id: id(500), kind: 'learning.plan.ready', priority: 'normal', title: 'A learning plan is ready', body: '', source: { task_id: second.id }, read_at: null, delivered: {}, created_at: new Date().toISOString(), updated_at: new Date().toISOString() }]
  await page.reload({ waitUntil: 'networkidle' })
  await page.locator('[data-act="pend"]:visible, [data-dk="inbox"]:visible, [aria-label*="待处理"]:visible, [aria-label*="通知"]:visible').first().click()
  await page.getByRole('button', { name: '看方案' }).first().click()
  await win.getByRole('heading', { name: '来源' }).waitFor()
  await win.getByLabel('保留章节：恢复').uncheck()
  await win.getByLabel('使用来源：可疑来源').uncheck()
  // An agent that would have to ask first cannot be given work nobody is there to approve.
  assert.match(await win.getByLabel('谁来写').locator('option:disabled').innerText(), /Codex · 先在生成工坊/)
  // The agent that led the plan writes it unless told otherwise.
  assert.equal(await win.getByLabel('谁来写').inputValue(), bots[1].id)
  // It stays usable on a phone.
  await page.setViewportSize({ width: 390, height: 844 })
  const box = await win.boundingBox()
  assert.deepEqual([box.x, box.y, box.width], [0, 0, 390])
  assert.ok(await win.locator('.lpb').evaluate(el => el.scrollWidth <= el.clientWidth))
  await shot('phone')
  await page.setViewportSize({ width: 1440, height: 900 })
  await win.getByRole('button', { name: '采用 1 章' }).click()
  await win.waitFor({ state: 'detached' })
  assert.equal(assigned['learning.write'], bots[1].id)
  assert.deepEqual(writes.find(w => w.path.endsWith('/apply')), { verb: 'POST', path: `/v1/learning/plans/${second.id}/apply`, body: { drop_sources: ['w2'], drop_chapters: [1], writer: bots[1].id } })
  await page.locator('[data-act="bkBack"]:visible').first().click()
  await page.locator('.shelf').waitFor()
  // Stopped for good: the task ends on the server and the card goes away.
  await page.locator('[data-act="lNew"]:visible').first().click()
  await page.locator('#nwT').fill('LSM 树')
  await page.getByRole('button', { name: '让 Agent 找资料、拟大纲' }).click()
  await win.getByRole('button', { name: '开始找资料、拟大纲' }).click()
  await win.getByRole('button', { name: '停止' }).click()
  await win.getByText('已停止').waitFor()
  const third = [...tasks.values()].at(-1)
  assert.equal(third.status, 'cancelled')
  assert.equal(await card.count(), 0)
  await win.getByRole('button', { name: '重试' }).click()
  await win.getByText(/排队中/).waitFor()
  await win.getByRole('button', { name: '关闭' }).click()
  await card.click({ button: 'right' })
  await page.getByRole('menuitem', { name: '停止' }).click()
  await card.waitFor({ state: 'detached' })
  assert.deepEqual(errors, [])
  console.log('learning plan ok')
} finally { await browser.close() }
