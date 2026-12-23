// Every settings page and the Bot card in a real browser, from a phone to a wide screen: nothing may
// leave the window, scroll sideways, stack into one letter per line or cover its neighbour.
import assert from 'node:assert/strict'
import { existsSync, mkdirSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { extname } from 'node:path'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => '10000000-0000-4000-8000-' + String(n).padStart(12, '0')
const me = id(1), prefix = 'user:' + me + '/domain:', now = new Date(), at = h => new Date(+now + h * 36e5).toISOString()
const bots = [['研究伙伴', 'research-partner'], ['论文解析员', 'paper-reader'], ['实验员', 'lab-runner'], ['一个名字特别长的写作与审稿助手', 'reviewer']].map(([name, slug], i) => ({ id: id(10 + i), name, slug, status: i === 3 ? 'paused' : 'active', role: 'research', version: 3,
  instructions: '找方向、读文献、给依据。先说结论，再列出处。', scope_id: 'user:' + me + '/agent:' + slug, projects: [], tools: ['read'], skills: [], permission_mode: { preset: 'ask_for_risky' }, model_profiles: {}, allowed_devices: [], home_device: null,
  runtime: i === 2 ? { kind: 'acp', agent: 'claude', device_id: id(71), cwd: '/home/me/projects/edge-aware' } : { kind: 'native' } }))
const spaces = [['research', '科研', bots], ['learning', '学习', []], ['daily', '个人日常', bots.slice(0, 1)]].map(([key, title, list], idx) => ({ id: id(20 + idx), key, title, icon: key, idx, hidden: false, version: 1, settings: {}, scope_id: prefix + key, hub_id: prefix + key + '/project:hub',
  group_id: id(30 + idx), bot_ids: list.map(b => b.id), bots: list.map((b, n) => ({ bot_id: b.id, idx: n, primary: true, pending: n, running: n, automations: 2 })) }))
const account = { id: id(40), label: 'OpenCode Go 主账号', kind: 'user', adapter: 'opencode_go', base_url: null, masked_hint: 'oc_…hg0f', status: 'ok', version: 4, note: '' }
const accounts = [account, { ...account, id: id(41), label: 'DeepSeek', adapter: 'deepseek' }, { ...account, id: id(42), label: '实验室共用的兼容接口（内网）', adapter: 'openai_compat', base_url: 'https://llm.example.edu/v1', status: 'unreachable' }]
const models = [[40, 'opencode_go', 'deepseek-v4-pro'], [40, 'opencode_go', 'kimi-k3-thinking-preview'], [41, 'deepseek', 'deepseek-chat'], [42, 'openai_compat', 'qwen3-235b-a22b-instruct-fp8']].map(([a, adapter, model], i) => ({ account_id: id(a), adapter, model, info: { tools: true, vision: i === 1 }, enabled: i !== 2 }))
const limit = { id: id(45), target: { account: id(40) }, period: 'month', unit: 'usd', amount: '15', label: '每月上限', version: 3, action: 'warn', switch_profile: null, spent: '2' }
const blank = { key: null, requests: 0, tokens: 0, cost: {}, unpriced: 0 }, spent = (key, n) => ({ ...blank, key, requests: 40 * n, tokens: 91000 * n, cost: { usd: (.42 * n).toFixed(6), cny: (3.1 * n).toFixed(6) }, unpriced: n ? 1 : 0 })
const usage = { period: '14d', workspace_id: null, month: spent(null, 9), total: spent(null, 7), days: Array.from({ length: 14 }, (_, i) => spent(at((i - 13) * 24).slice(0, 10), i % 5)), workspaces: spaces.map((w, i) => spent(w.id, 3 - i)), bots: bots.map((b, i) => spent(b.id, 4 - i)), models: models.map((m, i) => spent(m.model, 4 - i)) }
const rules = { submit: 'admin_approval', reader_policy: 'members_only', version: 7, redact: true, admin_kinds: ['decision', 'profile'], forbidden_sensitivity: ['personal', 'sensitive'] }
const note = (n, content, more) => ({ id: id(n), owner_kind: 'user', owner_id: me, status: 'active', sensitivity: 'normal', kind: 'fact', tier: 'confirmed', version: 3, content, scope_id: 'user:' + me, created_at: at(-90), updated_at: at(-4), ...more })
const notes = [note(50, '实验默认先跑 1 个种子，指标超过基线 1 个点再补到 3 个种子。'), note(51, '周报按「结论、图、下一步」的顺序写，结论不超过三句。', { kind: 'preference' }), note(52, '联系人与账号', { sensitivity: 'sensitive' })]
const actor = (n, username, status, is_admin = false) => ({ id: id(n), username, email: username + '@example.org', is_admin, status, last_seen_at: at(-n) })
const invite = (n, more) => ({ id: id(n), created_by: me, created_at: at(-9), expires_at: at(90), used_at: null, used_by: null, revoked_at: null, ...more })
const device = (n, name, health) => ({ id: id(n), name, status: health, health, online: health === 'online', platform: 'linux', version: 1, last_seen_at: at(-1), client_version: '0.3.5', tags: [], shared: false })
const report = b => ({ bot_id: b.id, version: b.version, status: b.status, workspaces: spaces.filter(w => w.bot_ids.includes(b.id)).map(w => ({ id: w.id, title: w.title, primary: true })), executor: b.runtime.kind === 'acp' ? { kind: 'local_agent', agent: 'claude', device_id: id(71), fallback: 'native' } : { kind: 'native', profile: 'chat' },
  devices: [], tools: ['read', 'workspace.docs', 'task.create'].map(name => ({ name, source: 'explicit', action_class: 'read' })), switches: ['ask_user', 'memory.recall', 'device.run', 'records.put'].map((name, i) => ({ name, action_class: 'read', enabled: i < 2 })), skills: [{ name: 'paper-review', source: 'builtin', pinned: true }], connectors: [],
  permissions: { read: 'allow', 'device.share': 'deny', 'memory.write': 'ask', 'agent.elevate': 'ask', 'job.move': 'deny', 'trigger.create': 'ask', 'share.outside_project': 'deny' }, memory: { private_count: 7, recent: [{ at: at(-2), hits: 2, decision: 'allow' }], scopes: [] }, recent_tasks: [{ created_at: at(-3), status: 'done' }], pending: 1, running: 2, automation_count: 3, duties: ['learning.write'] })
const G = 1073741824
const stored = (n, path, size) => ({ id: id(n), scope_id: prefix + 'research', path, size, version: 1, version_id: id(n + 100), updated_at: at(-n), created_at: at(-n), mime: '', uploaded: true, conversation_count: 0, cached: true, devices: [] })
const connector = { id: id(60), name: '实验室文献库', version: 4, workspaces: [spaces[0].id], status: 'ok', transport: 'http', url: 'https://mcp.example.org/tools', last_checked_at: at(-5), tools: ['papers.search', 'papers.export_bibliography', 'notes.delete'].map(name => ({ name, description: '按条件查询或整理文献条目', input_schema_hash: 'a'.repeat(64) })),
  tool_policy: { 'papers.search': { action_class: 'read', enabled: true, decision: null }, 'papers.export_bibliography': { action_class: 'record.write', enabled: true, decision: 'ask' }, 'notes.delete': { action_class: 'delete', enabled: false } },
  auth_kind: 'none', suggestions: {}, checked_at: at(-5), created_at: at(-99), updated_at: at(-5) }
const fixtures = { '/v1/auth/session': { user_id: me, csrf_token: 'fixture', mfa_pending: false }, '/v1/me': { user_id: me, id: me, username: 'alice', is_admin: true, time_zone: 'Asia/Shanghai' }, '/v1/bots': bots, '/v1/workspaces': spaces, '/v1/workspaces/bootstrap': spaces, '/v1/notifications': { items: [] },
  '/v1/scopes': { items: [], next_cursor: null }, '/v1/papers/formula-key': { configured: true }, '/v1/daily/calendar': { events: [], marks: [] }, '/v1/duties': {}, '/v1/providers': accounts, '/v1/models': models, '/v1/usage/limits': [limit], '/v1/usage/overview': usage, '/v1/usage': { items: [] }, '/v1/usage/cards': [{ kind: 'opencode_go', label: account.label, account_id: account.id, windows: [['rolling_5h', '23', 3], ['weekly', '84', 50], ['monthly', '12', 300]].map(([kind, percent_used, h]) => ({ kind, percent_used, status: 'ok', resets_at: at(h), observed_at: at(0) })) }],
  '/v1/routing/background/status': [{ profile: 'embed', source: 'none', problem: null, waiting: 1275 }, { profile: 'distill', source: 'none', problem: null, waiting: null }, { profile: 'summarize', source: 'chosen', problem: 'limit', waiting: null }],
  '/v1/routing': [{ profile: 'chat', version: 8, bindings: [{ account_id: account.id, model: models[0].model, conditions: {} }] }], '/v1/devices': { items: [device(71, '3090 服务器', 'online'), device(72, '笔记本', 'offline')] }, '/v1/devices/pulse': { items: [] }, '/v1/devices/overview': { items: [device(71, '3090 服务器', 'online'), device(72, '笔记本', 'offline')].map(d => ({ device: d })) },
  '/v1/memory/settings': { version: 1, automatic_extraction: true, maintenance_hour: 3, decay_observations: false, audit_retention_days: 180 }, '/v1/memory/questions': [{ id: id(55), existing_memory_id: id(50), action: 'supersede', existing_text: notes[0].content, proposed_text: '实验默认直接跑 3 个种子。' }], '/v1/memory/access': { items: notes, grants: [], next_cursor: null }, '/v1/memory/spaces': [{ group_id: id(56), name: '实验室共享', role: 'owner', rules, memory_count: 1, pending_count: 1 }], '/v1/memory/audit': { retention_days: 180, items: [], next_cursor: null }, '/v1/actions': { items: [], next_cursor: null }, '/v1/groups': { items: [] },
  '/v1/auth/config': { mail_enabled: false, registration_mode: 'invite' }, '/admin/v1/users': { items: [{ ...actor(1, 'alice', 'active', true) }, actor(2, 'bob', 'active'), actor(3, 'a.very.long.username.from.the.lab', 'pending_approval'), actor(4, 'dave', 'deleted')], next_cursor: null }, '/admin/v1/invites': { items: [invite(61), invite(62, { used_at: at(-2), used_by: id(2) }), invite(63, { revoked_at: at(-1) })], next_cursor: null },
  '/v1/connectors': { items: [connector] }, '/v1/notification-channels': { smtp: true, relay: false, application_key: null, schedule: null, items: [['telegram', '手机 Telegram', 'sent'], ['email', '学校邮箱', 'failed']].map(([kind, name, last_result], i) => ({ id: id(90 + i), kind, name, enabled: true, minimum: 'normal', version: 1, kinds: null, verified_at: at(-99), last_result })) },
  '/v1/notification-settings': { version: 1, channels: { in_app: true, minimum: 'low' }, digest: { enabled: true }, quiet_hours: { enabled: true, start: '23:00', end: '07:00', time_zone: 'UTC' } }, '/v1/conversations': spaces.map(w => ({ id: w.group_id, kind: 'project', title: w.title + '群聊', scope_id: w.hub_id, bot_ids: w.bot_ids, archived_at: null, last_message_at: null, version: 1, shared: false, people: 1, latest: null })),
  '/v1/library/storage': { supported: true, copies: 2, cache_bytes: 2 * G, cached_bytes: 3.3e6, server_free_bytes: 27 * G, files: 3, bytes: 3.3e6, waiting_files: 0, waiting_bytes: 0, lost_files: 0, leaving_files: 0, hosts: [] },  '/v1/daily/routine-templates': [] }
const dist = new URL('../dist/', import.meta.url), origin = 'https://mantle.invalid', TYPE = { '.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'application/javascript', '.mjs': 'application/javascript' }
const pages = ['account', 'channels', 'models', 'connectors', 'bots', 'auto', 'memory', 'library', 'usage', 'admin'], sizes = [[1920, 1080], [1440, 820], [1100, 700], [820, 900], [390, 844]]

// What a person would call broken, measured.
const broken = () => {
  const out = [], W = innerWidth, name = e => (e.tagName + '.' + (typeof e.className === 'string' ? e.className : '') + ' ' + (e.textContent || '').trim().slice(0, 24)).replace(/\s+/g, ' ')
  if (document.documentElement.scrollWidth > W + 1) out.push('page scrolls sideways ' + document.documentElement.scrollWidth)
  const root = document.querySelector('[data-bot-editor],.v6bot,.botcard') || document.getElementById('mgmt')
  for (const e of document.querySelectorAll('#mgmt *, body>[role=dialog], body>[role=dialog] *')) {
    const r = e.getBoundingClientRect()
    if (r.width < 1 || r.height < 1 || e.closest('svg') || !e.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) continue
    const c = getComputedStyle(e), own = [...e.childNodes].find(t => t.nodeType === 3 && t.data.trim())
    if (e.matches('.mgin,.mgmain,.xm-win-b') && e.scrollWidth > e.clientWidth + 1) out.push('scrolls sideways ' + name(e))
    let clip = e.parentElement; while (clip && getComputedStyle(clip).overflowX === 'visible') clip = clip.parentElement
    const q = clip?.getBoundingClientRect(), slides = clip && /auto|scroll/.test(getComputedStyle(clip).overflowX)
    if (own && c.position !== 'absolute' && q && !slides && r.right > q.right + 2) out.push('cut off ' + name(e))
    if (own && own.data.trim().length > 2 && c.position !== 'absolute') {
      const range = document.createRange(); range.selectNodeContents(own)
      if (range.getClientRects().length > 2 && range.getBoundingClientRect().width < parseFloat(c.fontSize) * 2.3) out.push('one letter per line ' + name(e))
    }
  }
  return [...new Set(out)]
}

const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true }), shots = process.env.SHOTS, only = process.env.ONLY?.split(',')
if (shots) mkdirSync(shots, { recursive: true })
const problems = [], errors = [], missing = new Set()
try {
  const page = await (await browser.newContext({ serviceWorkers: 'block', viewport: { width: 1440, height: 820 }, colorScheme: process.env.DARK ? 'dark' : 'light' })).newPage()
  page.setDefaultTimeout(6000)
  page.on('pageerror', error => errors.push(error.message))
  await page.route('**/*', route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname
    if (url.origin !== origin) return route.abort()
    const file = path === '/studio/' ? 'index.html' : path.startsWith('/studio/') ? path.slice(8) : null
    if (file) return existsSync(new URL(file, dist)) ? route.fulfill({ body: readFileSync(new URL(file, dist)), contentType: TYPE[extname(file)] || 'application/octet-stream' }) : route.fulfill({ status: 404 })
    if (request.method() !== 'GET' && path !== '/v1/workspaces/bootstrap') return route.fulfill({ json: {} })
    const bot = path.match(/^\/v1\/bots\/([^/]+)(\/capabilities)?$/), row = bot && bots.find(b => b.id === bot[1])
    if (row) return route.fulfill({ json: bot[2] ? report(row) : row })
    if (path === '/v1/library/overview') return route.fulfill({ json: { workspace_id: null, source: url.searchParams.get('source'), files: 3, size: 3.3e6, stored: 3.3e6, quota: 50 * G, attachments: 1, items: [stored(98, '论文 / 3DSSG 场景图.pdf', 2.4e6), stored(97, '笔记.md', 4200), stored(96, '旧数据集说明 with a rather long name that has to be cut somewhere.docx', 9e5)], next_cursor: null } })
    if (path === '/v1/automation/overview') {
      const kinds = Object.fromEntries(['schedule', 'remind', 'event'].map(k => [k, 2])), sum = { ...kinds, failure_streak: 0, next_fire_at: at(3), last_fired_at: at(-20), last_result: 'done' }
      return route.fulfill({ json: { workspace: null, key: null, summary: sum, bots: bots.map(b => ({ bot_id: b.id, ...sum })), items: [['每天早上整理昨晚的实验', 'schedule'], ['训练结束后分析结果并和基线对比', 'event']].map(([name, kind], i) => ({ id: id(80 + i), name, kind, enabled: !i, source: 'trigger', bot_id: bots[i].id, failure_streak: i, next_fire_at: at(3), last_fired_at: at(-20), last_result: i ? 'failed' : 'done' })) } })
    }
    if (path === '/v1/connectors/' + connector.id) return route.fulfill({ json: connector })
    if (path === '/v1/connectors/' + connector.id + '/changes') return route.fulfill({ json: [] })
    if (path === '/v1/settings/effective') {
      const keys = ['routing.profile', 'memory.read_scopes', 'memory.write_scope', 'notify.channels', 'notify.quiet_hours', 'automation.paused', 'budget.daily_cents'], quiet = { start: '23:00', end: '07:00', tz: 'Asia/Shanghai' }
      return route.fulfill({ json: { workspace: url.searchParams.get('workspace'), version: 1, settings: Object.fromEntries(keys.map(k => [k, { value: k === 'notify.quiet_hours' ? quiet : null, source: 'instance', available: true }])) } })
    }
    if (path === '/v1/usage/overview') return route.fulfill({ json: { ...usage, workspace_id: url.searchParams.get('workspace_id'), period: url.searchParams.get('period') || '14d' } })
    if (!(path in fixtures)) missing.add(path)
    return route.fulfill({ json: fixtures[path] ?? [] })
  })
  const look = async name => {
    for (const [width, height] of sizes) {
      await page.setViewportSize({ width, height }); await page.waitForTimeout(120)
      for (const what of await page.evaluate(broken)) problems.push(`${name} at ${width}: ${what}`)
      if (shots) await page.screenshot({ path: `${shots}/${name}-${width}.png` })
    }
    await page.setViewportSize({ width: 1440, height: 820 })
  }
  await page.goto(origin + '/studio/')
  await page.locator('#side .mewho').click()
  for (const key of pages) {
    if (only && !only.includes(key)) continue
    await page.locator(`.mgnav [data-s="${key}"]`).click()
    await page.waitForTimeout(450)
    await look(key)
  }
  if (!only || only.includes('bot')) {
    await page.locator('.mgnav [data-s="bots"]').click()
    await page.locator('#mgmt .botr').nth(2).getByRole('button', { name: '设置' }).click()
    await page.waitForTimeout(500)
    await look('bot')
    for (const tab of ['cap', 'mem', 'run']) { await page.locator(`#botpop [data-tab=${tab}]`).click(); await page.waitForTimeout(150); await look('bot-' + tab) }
    await page.locator('#botpop').getByRole('button', { name: '关闭' }).first().click()
  }
  if (!only || only.includes('connector')) {
    await page.locator('.mgnav [data-s="connectors"]').click()
    await page.locator('[data-connector-action="open"]').click(); await page.waitForTimeout(200)
    await look('connector')
    await page.locator('[data-connector-action="add"]').click(); await page.waitForTimeout(200)
    await look('connector-add')
  }
  if (!only || only.includes('scope')) {
    for (const [scope, keys] of [['research', ['wsov', 'bots', 'connectors', 'auto', 'memory', 'library', 'channels', 'usage']], ['learning', ['wsov', 'bots']], ['daily', ['wsov']]]) {
      await page.locator(`.scopetabs [data-w="${scope}"]`).click()
      for (const key of keys) { await page.locator(`.mgnav [data-s="${key}"]`).click(); await page.waitForTimeout(350); await look(scope + '-' + key) }
    }
  }
  if (process.env.VERBOSE) console.log('no fixture for', [...missing].join(' '))
  assert.deepEqual(errors, [])
  assert.deepEqual(problems, [])
  console.log(`PASS settings layout: ${pages.length} pages, each workspace's own pages, a connector and the Bot card at ${sizes.map(s => s[0]).join(', ')}`)
} finally { await browser.close() }
