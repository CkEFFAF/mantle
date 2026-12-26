// Devices keep one colour wherever they are named, and bots answered by an agent on a device are marked.
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
const origin = 'https://mantle.invalid', dist = new URL('../dist/', import.meta.url), shots = process.env.SHOTS
const type = { html: 'text/html; charset=utf-8', css: 'text/css', js: 'application/javascript' }
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000000', me = id(1)
const machines = ['VPS服务器', '云服务器', 'SSG3090 GPU', '3090GPU服务器2', '工位', 'EFFAF Windows Laptop'].map((name, i) => ({ id: id(70 + i), name, status: i < 4 ? 'online' : 'offline' }))
const bot = (n, name, extra) => ({ id: id(n), name, slug: 'b' + n, status: 'active', role: null, version: 1, instructions: '职责说明', projects: [], runtime: { kind: 'native' }, model_profiles: {}, allowed_devices: [], home_device: null, scope_id: 'user:' + me + '/agent:b' + n, tools: ['read'], skills: [], permission_mode: { preset: 'ask_for_risky' }, ...extra })
const agent = (n, name) => ({ runtime: { kind: 'acp', device_id: id(n), agent: name, cwd: '/home/me', fallback: 'wait' } })
const bots = [bot(10, 'Codex', agent(70, 'codex-local')), bot(11, 'Claude', agent(74, 'claude')), bot(12, '研究员'),
  bot(13, '实验员', { allowed_devices: [id(72), id(73), id(70)] }), bot(14, '部署', { home_device: id(71) })]
const space = (n, key, title, ids) => ({ id: id(n), key, title, icon: key, scope_id: 'user:' + me + '/domain:' + key, hub_id: 'user:' + me + '/domain:' + key + '/project:hub', idx: 0, hidden: false, version: 1, settings: {}, group_id: ids.length ? id(n + 100) : null,
  bot_ids: ids, bots: ids.map((bot_id, idx) => ({ bot_id, idx, primary: true, pending: 0, running: 0, automations: 0 })) })
const spaces = [space(20, 'research', '科研', bots.map(b => b.id)), space(21, 'learning', '学习', []), space(22, 'daily', '个人日常', [])]
const chats = [{ id: id(120), kind: 'project', scope_id: spaces[0].hub_id, title: '科研群聊', bot_ids: spaces[0].bot_ids, archived_at: null, last_message_at: null, version: 1, shared: false, people: 1 }]
const efforts = ['low', 'medium', 'high', 'max'].map(level => ({ id: level, name: level }))
const models = { models: [{ id: 'gpt-6-codex', name: 'GPT-6 Codex', about: '最擅长写代码', efforts }, { id: 'gpt-6-mini', name: 'GPT-6 mini', about: '更快更省', efforts }], current: 'gpt-6-codex', effort: 'medium', pending: false, trouble: null }
const report = b => ({ bot_id: b.id, version: 1, status: 'active', workspaces: [{ id: id(20), title: '科研', primary: true }], executor: { kind: 'local_agent', agent: b.runtime.agent, device_id: b.runtime.device_id, fallback: 'wait' },
  devices: [], tools: [{ name: 'read', source: 'explicit', action_class: 'read' }], switches: [], skills: [], connectors: [], permissions: { read: 'allow' }, memory: { private_count: 0, recent: [], scopes: [] }, recent_tasks: [], pending: 0, running: 0, automation_count: 0, duties: [] })
const editing = path => bots.find(b => path === '/v1/bots/' + b.id) || (path === `/v1/bots/${id(10)}/capabilities` ? report(bots[0]) : null) || (path === `/v1/devices/${id(70)}/agents/codex-local/models` ? models : path === '/v1/connectors' ? { items: [] } : path === '/v1/devices/overview' ? { items: machines.map((device, i) => ({ device, inventory_summary: { admin: ['none', 'sudo', 'root', null, 'unsupported', 'unsupported'][i] } })) } :
  path === `/v1/devices/${id(70)}/agents` ? { items: [{ adapter: 'codex-local', tier: 'acp', available: true, auth_status: 'ok' }], sessions: [] } : null)
const reply = path => path === '/v1/auth/session' ? { user_id: me, csrf_token: 'fixture' } : path === '/v1/me' ? { user_id: me, username: 'fixture' } :
  path === '/v1/workspaces/bootstrap' || path === '/v1/workspaces' ? spaces : path === '/v1/bots' ? bots : path === '/v1/conversations' ? chats : path === '/v1/devices' ? { items: machines } :
  path === '/v1/devices/pulse' ? { items: machines.map(d => ({ id: d.id, name: d.name, health: d.status, measured: false, load: null, gpu_models: [], job: null })) } :
  path === '/v1/daily/calendar' ? { events: [], marks: [] } : path === '/v1/scopes' ? { items: [], next_cursor: null } : path === '/v1/duties' ? {} : []
try {
  const page = await browser.newPage({ offline: true, serviceWorkers: 'block', viewport: { width: 1400, height: 900 } })
  page.setDefaultTimeout(6500)
  const errors = [], shot = name => shots && page.screenshot({ path: `${shots}/${name}.png` })
  page.on('pageerror', e => errors.push(e.message))
  await page.route('**/*', async route => {
    const url = new URL(route.request().url()), path = url.pathname
    if (url.origin !== origin) return route.abort()
    if (path.startsWith('/studio/')) {
      const file = new URL(path.slice(8) || 'index.html', dist)
      return existsSync(file) ? route.fulfill({ body: readFileSync(file), contentType: type[file.pathname.split('.').pop()] }) : route.fulfill({ status: 404, body: '' })
    }
    return route.fulfill({ json: editing(path) || reply(path) })
  })
  await page.goto(origin + '/studio/')
  const side = page.locator('#side'), hue = at => at.evaluate(e => e.style.getPropertyValue('--h'))
  await side.locator('[data-side-devices] .sdr').first().waitFor()
  // Only the bots an agent answers for carry its mark.
  assert.deepEqual(await side.locator('.conv:has(.agm) .meta b').allInnerTexts(), ['Codex', 'Claude'])
  const inSide = {}
  for (const row of await side.locator('[data-side-devices] .sdr').all()) inSide[await row.locator('.sdn').innerText()] = await hue(row.locator('.sdi'))
  assert.equal(new Set(Object.values(inSide)).size, machines.length, 'every device has its own colour')
  await shot('bots-side')

  await page.locator('[data-act="mOpen"][data-s="memory"]').first().click()
  await page.locator('#mgmt .mgnav [data-s="bots"]').click()
  const row = name => page.locator('#mgmt .botr', { has: page.locator('.botn b', { hasText: new RegExp('^' + name + '$') }) })
  await row('Codex').locator('.dvt').waitFor()
  await shot('bots')
  assert.match(await row('Codex').locator('.botx').innerText(), /Codex\s*本地 Agent/)
  assert.match(await row('Claude').locator('.botx').innerText(), /Claude Code\s*本地 Agent/)
  assert.equal(await row('研究员').locator('.botx,.agm,.dvt').count(), 0)
  assert.match(await row('研究员').innerText(), /我的全部设备/)
  assert.deepEqual(await row('实验员').locator('.dvt').allInnerTexts(), ['SSG3090 GPU', '3090GPU服务器2'])
  assert.match(await row('实验员').innerText(), /\+1/)
  assert.ok(await row('Claude').locator('.dvt.off').isVisible(), 'an offline device is faded')
  for (const [name, device] of [['Codex', 'VPS服务器'], ['Claude', '工位'], ['部署', '云服务器']]) assert.equal(await hue(row(name).locator('.dvt')), inSide[device])
  // The editor lists what the agent offers on that device.
  await row('Codex').locator('[data-studio-bot]').first().click()
  const pop = page.locator('#botpop')
  await pop.locator('[name=agentModel] option', { hasText: 'GPT-6 mini' }).waitFor({ state: 'attached' })
  await pop.locator('[name=agentModel]').selectOption('gpt-6-mini')
  await pop.locator('[name=agentEffort]').selectOption('high')
  await pop.locator('[name=agentModel]').scrollIntoViewIfNeeded()
  await shot('bot-models')
  // Administrator rights, one device at a time.
  await pop.getByRole('tab', { name: '能力与权限' }).click()
  const admin = pop.locator('[data-admin]')
  assert.deepEqual(await admin.locator('select').evaluateAll(all => all.map(s => [s.closest('label').querySelector('span').firstChild.data, s.disabled])),
    [['3090GPU服务器2', false], ['云服务器', false], ['SSG3090 GPU', true], ['VPS服务器', false]])
  await admin.locator('label', { hasText: '云服务器' }).locator('select').selectOption('allow')
  await admin.scrollIntoViewIfNeeded()
  await shot('bot-admin')
  // The same colours after a reload.
  await page.reload()
  await side.locator('[data-side-devices] .sdr').first().waitFor()
  for (const at of await side.locator('[data-side-devices] .sdr').all()) assert.equal(await hue(at.locator('.sdi')), inSide[await at.locator('.sdn').innerText()])
  await page.emulateMedia({ colorScheme: 'dark' })
  await page.locator('[data-act="mOpen"][data-s="memory"]').first().click()
  await page.locator('#mgmt .mgnav [data-s="bots"]').click()
  await row('Codex').locator('.dvt').waitFor()
  await shot('bots-dark')
  assert.deepEqual(errors, [])
  console.log('Device colours and agent marks passed')
} finally {
  await browser.close()
}
