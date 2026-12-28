// The account page's side drawer in the real shell, offline: devices, sharing, sign-in methods and sessions.
import { fulfillLearningAsset } from './learning-asset.mjs'
import { acceptAsks } from './asks.mjs'
import assert from 'node:assert/strict'
import { existsSync, mkdirSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000654'
const me = id(1), gpu = id(2), guest = id(3), bot = id(4), at = '2026-12-22T01:00:00Z'
const own = { id: gpu, name: '工作站 <b>', labels: ['实验室'], projects: [], status: 'online', last_seen_at: at, revoked_at: null, enrolled_at: at,
  certificate_expires_at: '2027-03-01T00:00:00Z', client_version: '0.1.0', protocol_version: 4 }
const card = (device, extra = {}) => ({ device, health: 'online', flags: [], links: [], route: null, inventory_summary: null, current_job: null, ...extra })
let cards = [card(own, { current_job: { id: id(9), kind: 'experiment', title: 'edge-pool/v2', state: 'running', started_at: at, ended_at: null, error_code: null } }),
  card({ ...own, id: id(5), name: '笔记本', labels: [] }, { inventory_summary: { family: 'windows', os_version: '11', architecture: 'AMD64', cpu_model: 'Intel64 Family 6 Model 151 Stepping 5, GenuineIntel', ram_bytes: 63.7 * 2 ** 30,
    gpus: [{ model: 'NVIDIA GeForce RTX 3090', vram_gb: 24 }, { model: 'NVIDIA GeForce RTX 3090', vram_gb: 24 }, { model: 'AMD Radeon(TM) Graphics', vram_gb: 0.5 }] } }), card({ ...own, id: id(6), name: '关机的电脑', status: 'offline', labels: [] }),
  card({ id: guest, name: '同事的电脑', status: 'online', shared_by: id(8), permissions: { 'device.view': true } })]
let folders = [{ id: id(20), device_id: gpu, root: '/home/me/lab', op_class: 'files.write', bot_id: bot, uses_left: null, created_at: at }]
let grants = [{ id: id(30), device_id: gpu, invitation_id: id(31), owner_id: me, grantee_id: id(8), grantee_name: 'carol', permissions: { 'device.view': true }, status: 'pending_confirmation', ends_at: null }]
let mfa = { totp_enabled: false, setup_required: false, passkeys: [{ id: id(40), label: '我的 <笔记本>', created_at: at, last_used_at: null }] }
let sessions = [{ id: id(50), current: true, user_agent: 'Mozilla/5.0 (Windows NT 10.0) Chrome/140.0 Safari/537', last_seen_at: at, client_ip_prefix: '192.0.2.0/24' },
  { id: id(51), current: false, user_agent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 19) Version/19 Safari/604', last_seen_at: at, client_ip_prefix: null }]
const prefix = 'user:' + me + '/domain:'
const space = (key, title, n, ids) => ({ id: id(n), key, title, icon: key, scope_id: prefix + key, hub_id: prefix + key + '/project:hub', idx: n, hidden: false,
  version: 1, settings: {}, group_id: ids.length ? id(n + 100) : null, bot_ids: ids, bots: ids.map((bot_id, idx) => ({ bot_id, idx, primary: true, pending: 0, running: idx ? 0 : 1, automations: 0 })) })
const spaces = [space('research', '科研', 90, [bot]), space('learning', '学习', 91, []), space('daily', '个人日常', 92, [])]
let transfers = []
let notes = [{ id: id(90), kind: 'software', title: 'conda <i>', text: '/data/miniconda3\n用 conda activate torch', confirmed: false, author_bot_id: bot, author: 'Codex', version: 1, checked_at: '2026-09-01T00:00:00Z' }]
const entry = (name, kind, size = 0) => ({ name, kind, size, mtime: 1766000000 })
const disk = { '/home/me/lab': [entry('notes.txt', 'file', 5), entry('runs', 'dir')], '/home/me/lab/runs': [entry('model.pt', 'file', 3 * 2 ** 30)] }
const kit = { on: false, own: false, device: 'ready', problem: null, expires_at: null, last_used_at: null }
const client = { version: '0.3.3', latest: '0.3.4', state: 'available', auto: true, failed: { version: '0.3.4', reason: 'not_connected', needs: null } }
let changing = 0, rights = 'none'
const runner = { id: bot, name: '实验执行', status: 'active', role: 'research', version: 1, instructions: '', projects: [], runtime: { kind: 'native' }, model_profiles: {}, allowed_devices: [], home_device: null,
  permission_mode: { preset: 'full_trust', rules: [{ class: 'web.read', decision: 'ask' }] } }
let stepped = false, deleteAfter = null, lastAdmin = true
const fixtures = () => ({ '/v1/auth/session': { user_id: me, csrf_token: 'fixture' }, '/v1/me': { user_id: me, username: 'alice', delete_after: deleteAfter }, '/v1/notifications': { items: [] },
  '/v1/bots': [runner], ['/v1/bots/' + bot]: runner,
  '/v1/daily/calendar': { events: [], marks: [] }, '/v1/duties': {}, '/v1/scopes': { items: [], next_cursor: null }, '/v1/conversations': [], '/v1/role-templates': [],
  '/v1/devices/overview': { items: cards }, '/v1/me/mfa': mfa, '/v1/me/sessions': sessions,
  ['/v1/devices/' + gpu + '/inventory']: { data: { system: { family: 'linux', hostname: 'lab-1', version: '6.8.0-53-generic', architecture: 'x86_64' }, processor_memory: { model: 'AMD Ryzen 9 5950X', cores: 16, threads: 32, ram_bytes: 64 * 2 ** 30 }, accelerators: { gpus: [{ model: 'RTX 3090', vram_gb: 24 }] },
    storage: { mounts: [{ mount: '/home', device: '/dev/sda1', free_bytes: 100 * 2 ** 30, size_bytes: 400 * 2 ** 30 }, { mount: '/home/shared', device: '/dev/sda1', free_bytes: 100 * 2 ** 30, size_bytes: 400 * 2 ** 30 }, { mount: '/snap/x', device: '/dev/loop1', free_bytes: 0, size_bytes: 2 ** 34 }] },
    network: { interfaces: [{ name: 'lo', addresses: ['127.0.0.1'] }, { name: 'eth0', addresses: ['192.0.2.9', 'fe80::1'] }, { name: 'docker0', addresses: ['172.17.0.1'] }] } }, excluded: [], hash: 'x', updated_at: at },
  ['/v1/devices/' + gpu + '/capabilities']: [{ capability: 'files.read', version: 1, health: 'ok', updated_at: at, attributes: {}, policy: {} }],
  ['/v1/devices/' + gpu + '/agents']: { items: [{ id: id(60), adapter: 'claude', available: true, auth_status: 'needs_login', tier: 'acp', detected_at: at }], sessions: [] },
  ['/v1/devices/' + gpu + '/notes']: notes, ['/v1/devices/' + gpu + '/folder-grants']: folders, ['/v1/devices/' + gpu + '/grants']: grants,
  ['/v1/devices/' + gpu + '/activity']: { items: [{ id: id(70), kind: 'task', title: '每周台账', state: 'failed', started_at: at, ended_at: '2026-12-22T01:05:00Z', error_code: 'timed_out' }], connections: [{ at, online: true }] } })
const origin = 'https://mantle.invalid', dist = name => new URL('../dist/' + name, import.meta.url)
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
const shots = process.env.SHOTS
if (shots) mkdirSync(shots, { recursive: true })
try {
  const page = await (await browser.newContext({ serviceWorkers: 'block', viewport: { width: 1500, height: 900 } })).newPage()
  page.setDefaultTimeout(5000)
  const errors = [], writes = []
  page.on('pageerror', error => errors.push(error.message))
  page.on('dialog', dialog => dialog.accept()); await acceptAsks(page)
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname, verb = request.method()
    if (url.origin !== origin) return route.abort()
    const asset = fulfillLearningAsset(route)
    if (asset) return asset
    const name = path === '/studio/' ? 'index.html' : path.replace('/studio/', '')
    if (path.startsWith('/studio/') && existsSync(dist(name))) return route.fulfill({ body: readFileSync(dist(name)),
      contentType: name.endsWith('.html') ? 'text/html; charset=utf-8' : name.endsWith('.css') ? 'text/css' : 'application/javascript' })
    const reply = (json, status = 200) => route.fulfill({ json, status })
    if (path === '/v1/workspaces/bootstrap' || path === '/v1/workspaces') return reply(spaces)
    if (path === '/v1/me/export/size') return stepped ? reply({ files: 3, bytes: 5 * 2 ** 20 }) : reply({ error: { code: 'step_up_required' } }, 401)
    if (path === '/v1/me/export') return route.fulfill({ body: 'PK', headers: { 'Content-Type': 'application/zip', 'Content-Disposition': 'attachment; filename="mantle-export.zip"' } })
    if (path === '/v1/devices/' + gpu + '/files') return reply({ path: url.searchParams.get('path'), entries: disk[url.searchParams.get('path')], next_cursor: null, truncated: false })
    if (path === '/v1/devices/' + gpu + '/files/content') return route.fulfill({ body: 'hello', headers: { 'X-File-Version': '1:2:5:3:4', 'X-File-Size': '5' } })
    if (path === '/v1/devices/' + gpu + '/client' && verb === 'GET') {
      if (changing && !--changing) Object.assign(client, { version: '0.3.4', state: 'current' })
      return reply(client)
    }
    if (path === '/v1/devices/' + gpu + '/sdk' && verb === 'GET') return reply(kit)
    if (path === '/v1/transfers/queue/recent') return reply({ items: transfers })
    if (verb === 'GET') return path === '/v1/devices/' + guest + '/capabilities' ? reply([]) : reply(fixtures()[path] ?? [])
    const body = request.postDataJSON()
    writes.push([verb, path + url.search, body])
    if (path === '/v1/auth/step-up') { stepped = body.password === 'right'; return route.fulfill({ status: stepped ? 204 : 401, headers: { 'X-CSRF-Token': 'after' } }) }
    if (/revoke$|\/invitations$|\/me\/(password|totp|passkeys)/.test(path) && !path.startsWith('/v1/grants/') && !stepped) return reply({ error: { code: 'step_up_required' } }, 401)
    if (path === '/v1/devices/' + gpu + '/sdk') return reply(Object.assign(kit, verb === 'POST'
      ? { on: true, access: body?.access || 'experiments', problem: 'unreachable', expires_at: '2027-12-23T00:00:00Z' } : { on: false, access: null, problem: null, expires_at: null }))
    if (path === '/v1/devices/' + gpu + '/client') { Object.assign(client, body); return reply(client) }
    if (path === '/v1/devices/' + gpu + '/client/update') { changing = 2; Object.assign(client, { state: 'waiting', failed: null }); return reply(client) }
    if (path === '/v1/devices/' + gpu && verb === 'PATCH') { Object.assign(own, body); return reply(own) }
    if (path === '/v1/devices/' + gpu + '/notes') {
      if (/password/.test(body.text)) return reply({ error: { code: 'validation_failed' } }, 422)
      notes = [...notes, { ...body, id: id(91), confirmed: true, author: null, author_bot_id: null, version: 1, checked_at: new Date().toISOString() }]; return reply(notes.at(-1), 201)
    }
    if (path.startsWith('/v1/devices/' + gpu + '/notes/')) {
      if (verb === 'DELETE') { notes = notes.filter(n => !path.endsWith(n.id)); return route.fulfill({ status: 204 }) }
      notes = notes.map(n => path.endsWith(n.id) ? { ...n, ...body, confirmed: true, version: n.version + 1, checked_at: new Date().toISOString() } : n); return reply(notes[0])
    }
    if (path.endsWith('/invoke')) return reply({ ok: true, data: { admin: rights, allowed: path.includes(gpu) ? ['/home/me/lab'] : ['D:\\data'] }, logs: [] })
    if (path === '/v1/bots/' + bot) { Object.assign(runner, body, { version: runner.version + 1 }); return reply(runner) }
    if (path === '/v1/transfers') { transfers = [{ id: id(80), source_device: body.from_device, source_path: body.from_path, dest_device: body.to_device, dest_path: body.to_path, status: 'running', route: 'direct_lan',
      size: 3 * 2 ** 30, bytes_done: 2 ** 30, error_code: null, stale: false, created_at: at, updated_at: at }]; return reply(transfers[0], 202) }
    if (path === '/v1/transfers/' + id(80) + '/pause') { Object.assign(transfers[0], { status: 'paused' }); return reply(transfers[0]) }
    if (path.endsWith('/folder-grants')) { if (!body.root.startsWith('/')) return reply({ error: { code: 'validation_failed' } }, 422); folders = [...folders, { ...folders[0], ...body, id: id(21) }]; return reply(folders[1], 201) }
    if (path.includes('/folder-grants/')) { folders = folders.slice(1); return route.fulfill({ status: 204 }) }
    if (path.endsWith('/confirm') && path.startsWith('/v1/invitations')) { grants[0].status = 'active'; return route.fulfill({ status: 204 }) }
    if (path.endsWith('/invitations')) return reply({ id: id(32), code: 'ABCDEFGHIJ', link: origin + '/devices/share#ABCDEFGHIJ', expires_at: at }, 201)
    if (path.startsWith('/v1/grants/')) { grants = []; return route.fulfill({ status: 204 }) }
    if (path === '/v1/devices/' + gpu + '/revoke') { cards = cards.slice(1); return route.fulfill({ status: 204 }) }
    if (path === '/v1/me/password') return body.current === 'old password' ? route.fulfill({ status: 204 }) : reply({ error: { code: 'unauthenticated' } }, 401)
    if (path === '/v1/me/totp') { if (verb === 'DELETE') { mfa.totp_enabled = false; return route.fulfill({ status: 204 }) } return reply({ secret: 'JBSWY3DP', otpauth_uri: 'otpauth://totp/x' }) }
    if (path === '/v1/me/totp/confirm') { if (body.code !== '123456') return reply({ error: { code: 'validation_failed' } }, 422); mfa.totp_enabled = true; return reply({ csrf_token: 'next', recovery_codes: ['aaaa-1', 'bbbb-2'] }) }
    if (path.startsWith('/v1/me/passkeys/')) { mfa.passkeys = []; return route.fulfill({ status: 204 }) }
    if (path.startsWith('/v1/me/sessions')) { sessions = sessions.slice(0, 1); return route.fulfill({ status: 204 }) }
    if (path === '/v1/me/delete') {
      if (body.username !== 'alice') return reply({ error: { code: 'validation_failed' } }, 422)
      if (lastAdmin) return reply({ error: { code: 'state_conflict', details: { reason: 'last_admin' } } }, 409)
      return reply({ delete_after: deleteAfter = '2026-12-29T04:00:00Z' }, 202)
    }
    if (path === '/v1/me/delete/cancel') { deleteAfter = null; return route.fulfill({ status: 204 }) }
    return reply({ error: { code: 'not_found' } }, 404)
  })
  await page.goto(origin + '/studio/?settings=account')
  const drawer = page.locator('.amdr'), tab = name => drawer.getByRole('tab', { name }).click()
  const shot = async name => { if (shots) await page.screenshot({ path: shots + '/account-' + name + '.png' }) }
  const wrote = path => writes.filter(w => w[1] === path)

  await page.getByText('正在跑实验 · edge-pool/v2').waitFor()
  assert.equal(await page.locator('#mgmt .v5devs button:disabled').count(), 0)
  // A card says what the machine is; model strings and the built-in display adapter stay out of it.
  const laptop = page.locator('.dvcard', { hasText: '笔记本' })
  assert.match((await laptop.locator('.dvspec').innerText()).replace(/\s+/g, ' '), /^2 × RTX 3090 24 GB 显存\/张 64 GB 内存 · Windows 11$/)
  await shot('cards')
  await page.locator('#manage-' + gpu).click()
  await drawer.getByText('lab-1').waitFor()
  // One disk mounted twice is one bar, container bridges are folded, and every fact has a drawing.
  const facts = (await drawer.locator('.ambody').innerText()).replace(/\s+/g, ' ')
  assert.match(facts, /\/home等 2 处 可用 100 GB \/ 400 GB 75%/); assert.match(facts, /192\.0\.2\.9/); assert.match(facts, /1 个容器网络/); assert.doesNotMatch(facts, /snap|127\.0/)
  assert.equal(await drawer.locator('.amdisk').count(), 1)
  assert.equal(await drawer.locator('.amtile:not(:has(svg))').count(), 0)
  // Every account row leads with an icon.
  assert.equal(await page.locator('#mgmt .v4cols .srow').count(), 5)
  assert.equal(await page.locator('#mgmt .v4cols .srow .chico svg').count(), 5)
  // The client: a failed update says why, the switch and the button act, and the change over is followed.
  const own3 = drawer.locator('[data-client]')
  await own3.getByText('0.3.4 装好后连不上服务器，已退回 0.3.3').waitFor()
  await shot('device')
  await own3.getByLabel('自动更新').click()
  await page.getByText('已关闭自动更新').waitFor()
  assert.deepEqual(wrote('/v1/devices/' + gpu + '/client').map(w => w[2]), [{ auto: false }])
  assert.equal(await own3.getByLabel('自动更新').isChecked(), false)
  await own3.getByRole('button', { name: '再试一次' }).click()
  await own3.getByText('等手上的任务结束就换').waitFor()
  assert.equal(await own3.getByRole('button').count(), 0)
  await own3.getByText('已是最新').waitFor({ timeout: 9000 })
  // The experiment SDK: one press on, what the device ran into, one press off.
  const kitBox = drawer.locator('[data-kit]')
  await kitBox.getByRole('button', { name: '启用实验 SDK' }).click()
  await kitBox.getByText('直接连不上服务器').waitFor()
  assert.match(await kitBox.innerText(), /已启用\s+有效期到 2027/)
  await kitBox.scrollIntoViewIfNeeded(); await shot('device-sdk')
  // Everything a token can do is a switch of its own, off until the owner turns it on.
  assert.equal(await kitBox.getByLabel('全部权限').isChecked(), false)
  await kitBox.getByLabel('全部权限').click()
  await page.getByText('已打开全部权限').waitFor()
  assert.equal(await kitBox.getByLabel('全部权限').isChecked(), true)
  await kitBox.getByRole('button', { name: '停用' }).click()
  await kitBox.getByText('未启用').waitFor()
  assert.deepEqual(wrote('/v1/devices/' + gpu + '/sdk').map(w => [w[0], w[2]?.access]), [['POST', 'experiments'], ['POST', 'full'], ['DELETE', undefined]])
  await drawer.getByLabel('名称').fill('新名字')
  await drawer.getByLabel('标签').fill('甲，乙, 甲')
  await drawer.getByRole('button', { name: '保存' }).click()
  await page.locator('.v5dn b', { hasText: '新名字' }).waitFor()
  assert.deepEqual(wrote('/v1/devices/' + gpu)[0][2], { name: '新名字', labels: ['甲', '乙'] })

  await tab('文件')
  await drawer.getByText('还没有传输记录。').waitFor()
  assert.match(await drawer.locator('[data-listing] li').first().innerText(), /runs/, 'folders come first')
  await drawer.getByRole('button', { name: '选择 notes.txt' }).click()
  const [note] = await Promise.all([page.waitForEvent('download'), drawer.getByRole('button', { name: '下载到浏览器' }).click()])
  assert.equal(note.suggestedFilename(), "notes.txt")
  await drawer.getByRole('button', { name: '打开 runs' }).click()
  await drawer.getByRole('button', { name: '选择 model.pt' }).click()
  assert.equal(await drawer.getByRole('button', { name: '下载到浏览器' }).count(), 0)
  assert.deepEqual(await drawer.getByLabel('发送到').locator('option').allInnerTexts(), ['笔记本'], 'only devices that are online')
  await page.waitForFunction(() => document.querySelector('[data-send] [name=folder]').value)
  await shot('files')
  await drawer.getByRole('button', { name: '发送', exact: true }).click()
  await drawer.getByText('局域网直传').waitFor()
  assert.deepEqual(wrote('/v1/transfers')[0][2], { from_device: gpu, from_path: '/home/me/lab/runs/model.pt', to_device: id(5), to_path: 'D:\\data\\model.pt', on_conflict: 'rename' })
  assert.match(await drawer.locator('.amxfer').innerText(), /1\.0 GB \/ 3\.0 GB/)
  Object.assign(transfers[0], { route: 'direct_overlay', bytes_done: 2 ** 31 })
  await drawer.getByText('ZeroTier 直传').waitFor()
  await shot('transfer')
  await drawer.getByRole('button', { name: '暂停' }).click()
  await drawer.getByText('已暂停').waitFor()
  await drawer.getByRole('button', { name: '继续' }).waitFor()
  Object.assign(transfers[0], { status: 'failed', error_code: 'direct_required' })
  await tab('文件')
  await drawer.getByText('超过 1 GB 的文件只能直传').waitFor()
  await drawer.getByRole('button', { name: 'lab' , exact: false }).first().click()
  await drawer.getByText('notes.txt').waitFor()

  await tab('能力')
  await drawer.getByText('浏览和读取文件').waitFor()
  await drawer.getByText('需要在设备上登录').waitFor()

  await tab('档案')
  const conda = drawer.locator('.amnote', { hasText: 'conda <i>' })
  await conda.getByText('/data/miniconda3').waitFor()
  await conda.getByText('Codex', { exact: false }).waitFor()
  await shot('notes')
  await conda.getByRole('button', { name: '确认' }).click()
  await conda.getByRole('button', { name: '确认' }).waitFor({ state: 'detached' })
  assert.equal(notes[0].confirmed, true)
  assert.equal(notes[0].text, '/data/miniconda3\n用 conda activate torch', 'confirming keeps the text')
  await conda.getByRole('button', { name: '修改' }).click()
  assert.equal(await drawer.getByLabel('标题').inputValue(), 'conda <i>')
  await drawer.getByLabel('内容').fill('/opt/conda')
  await drawer.getByRole('button', { name: '保存并确认' }).click()
  await conda.getByText('/opt/conda').waitFor()
  await drawer.getByLabel('标题').fill('登录')
  await drawer.getByLabel('内容').fill('password: x')
  await drawer.getByRole('button', { name: '添加' }).click()
  await page.getByText('没有保存：不能包含密码').first().waitFor()
  assert.equal(await drawer.getByLabel('内容').inputValue(), 'password: x', 'a refused note keeps its text')
  await drawer.getByLabel('内容').fill('见 1Password')
  await drawer.getByRole('button', { name: '添加' }).click()
  await drawer.locator('.amnote', { hasText: '见 1Password' }).waitFor()
  await conda.getByRole('button', { name: '删除' }).click()
  await conda.waitFor({ state: 'detached' })
  assert.equal(notes.length, 1)

  // Administrator rights: how to open the device for them, then one bot at a time, keeping its other rules.
  await tab('管理员')
  await drawer.getByText('这台设备还没有开通').waitFor()
  assert.match(await drawer.locator('[data-once]').innerText(), /NOPASSWD/)
  await shot('admin-setup')
  rights = 'sudo'
  await drawer.getByRole('button', { name: '重新检查' }).click()
  await drawer.getByText('可以使用管理员权限').waitFor()
  await drawer.getByLabel('实验执行 的管理员权限').selectOption('以后都允许')
  await page.getByText('已允许', { exact: true }).waitFor()
  assert.deepEqual(wrote('/v1/bots/' + bot)[0][2], { version: 1, permission_mode: { preset: 'full_trust', rules: [{ class: 'web.read', decision: 'ask' }, { class: 'device.admin', device: gpu, decision: 'allow' }] } })
  await page.waitForFunction(() => document.querySelector('[data-admin-bot]')?.value === 'allow')
  await shot('admin')
  await drawer.getByLabel('实验执行 的管理员权限').selectOption('不允许')
  await page.getByText('不再允许').waitFor()
  assert.deepEqual(wrote('/v1/bots/' + bot)[1][2].permission_mode.rules, [{ class: 'web.read', decision: 'ask' }, { class: 'device.admin', device: gpu, decision: 'deny' }])
  await page.waitForFunction(() => document.querySelector('[data-admin-bot]')?.value === 'deny')
  await drawer.getByLabel('实验执行 的管理员权限').selectOption('需要时问我')
  await page.getByText('用到时会先问你').waitFor()
  assert.deepEqual(wrote('/v1/bots/' + bot)[2][2].permission_mode.rules, [{ class: 'web.read', decision: 'ask' }])

  await tab('目录')
  await drawer.getByText('读写文件 · 实验执行').waitFor()
  await drawer.getByLabel('目录的完整路径').fill('relative')
  await drawer.getByRole('button', { name: '添加' }).click()
  await drawer.getByText('请填写目录的完整路径。').waitFor()
  assert.equal(await drawer.getByLabel('目录的完整路径').inputValue(), 'relative', 'a refused form keeps its text')
  await drawer.getByLabel('目录的完整路径').fill('/data')
  await drawer.getByRole('button', { name: '添加' }).click()
  await drawer.locator('li', { hasText: '/data' }).waitFor()
  await drawer.locator('li', { hasText: '/home/me/lab' }).getByRole('button').click()
  await drawer.locator('li', { hasText: '/home/me/lab' }).waitFor({ state: 'detached' })
  const before = writes.length
  await drawer.getByRole('button', { name: '允许所有 Bot 读写整个文件系统' }).click()
  await page.getByText('已允许：').waitFor()
  assert.deepEqual(writes.slice(before).filter(w => w[1].endsWith('/folder-grants')).map(w => [w[2].op_class, w[2].bot_id]), [['files.read', null], ['files.write', null]])

  await tab('共享')
  await drawer.locator('li', { hasText: 'carol' }).getByRole('button', { name: '同意' }).click()
  await drawer.getByText('有效', { exact: true }).waitFor()
  await drawer.getByRole('button', { name: '生成邀请码' }).click()
  // The password question sits above the drawer. Cancelling it leaves everything as it was.
  await page.locator('#vstep').getByRole('button', { name: '取消' }).click()
  assert.equal(await drawer.locator('.amerr').innerText(), '')
  await drawer.getByRole('button', { name: '生成邀请码' }).click()
  await page.locator('#vstep input').fill('right')
  await page.locator('#vstep').getByRole('button', { name: '确认' }).click()
  await drawer.getByText('devices/share#ABCDEFGHIJ').waitFor()
  await shot('share')
  await drawer.getByRole('button', { name: '收回' }).click()
  await drawer.getByText('这台设备只有你能用。').waitFor()
  assert.equal(await drawer.getByText('ABCDEFGHIJ').count(), 0, 'the invitation is shown once')

  await tab('活动')
  await drawer.getByText('Bot 任务').waitFor()
  assert.match(await drawer.locator('li').first().innerText(), /每周台账[\s\S]*用时 5 分钟 · timed_out[\s\S]*失败/)
  await shot('activity')
  await tab('概览')
  await drawer.getByRole('button', { name: '解除配对' }).click()
  await drawer.waitFor({ state: 'detached' })
  await page.locator('#manage-' + gpu).waitFor({ state: 'detached' })

  // A shared device shows what the guest may see, and nothing to change.
  await page.locator('#manage-' + guest).click()
  await drawer.getByText('客户端').or(drawer.getByText('设备 ID')).first().waitFor()
  assert.equal(await drawer.getByRole('tab').count(), 2)
  assert.equal(await drawer.locator('form, .danger').count(), 0)
  await page.keyboard.press('Escape')
  await drawer.waitFor({ state: 'detached' })
  assert.equal(await page.locator('#mgmt').count(), 1, 'Escape closes only the drawer')

  await page.locator('#manage-password').click()
  const fill = async (current, next, again = next) => { await drawer.getByLabel('当前密码').fill(current); await drawer.getByLabel('新密码（至少').fill(next); await drawer.getByLabel('再输一次').fill(again); await drawer.getByRole('button', { name: '修改密码' }).click() }
  await fill('bad', 'long enough 1', 'long enough 2')
  await drawer.getByText('两次输入的新密码不一样。').waitFor()
  await fill('bad', 'long enough 1')
  await drawer.getByText('当前密码不对。').waitFor()
  assert.match(page.url(), /\/studio\//, 'a wrong password does not sign out')
  await fill('old password', 'long enough 1')
  await drawer.waitFor({ state: 'detached' })

  await page.locator('#manage-factors').click()
  await drawer.getByText('我的 <笔记本>').waitFor()
  await drawer.getByRole('button', { name: '启用' }).click()
  await drawer.getByText('JBSWY3DP').waitFor()
  await drawer.getByLabel('App 显示的').fill('000000')
  await drawer.getByRole('button', { name: '确认' }).click()
  await drawer.getByText('数字不对').waitFor()
  await drawer.getByLabel('App 显示的').fill('123456')
  await drawer.getByRole('button', { name: '确认' }).click()
  await drawer.getByText('bbbb-2').waitFor()
  await shot('factors')
  await drawer.getByRole('button', { name: '删除' }).click()
  await drawer.getByText('还没有通行密钥').waitFor()
  assert.equal(await drawer.getByText('bbbb-2').count(), 0)
  await page.getByText('0 个通行密钥 · 验证器已启用').waitFor()
  await drawer.getByRole('button', { name: '关闭' }).click()

  await page.locator('#manage-sessions').click()
  await drawer.getByText('Safari · iOS').waitFor()
  await shot('sessions')
  await drawer.getByRole('button', { name: '退出其他所有会话' }).click()
  await drawer.getByText('Safari · iOS').waitFor({ state: 'detached' })
  assert.equal(wrote('/v1/me/sessions?keep_current=true').length, 1)

  await drawer.getByRole('button', { name: '关闭' }).click()

  await page.locator('#manage-export').click()
  const saved = page.waitForEvent('download')
  await drawer.getByRole('button', { name: '导出并下载' }).click()
  assert.equal((await saved).url(), origin + '/v1/me/export')
  await page.getByText('3 个文件，约 5 MB').waitFor()
  await drawer.getByRole('button', { name: '关闭' }).click()
  await page.locator('#manage-delete').click()
  const erase = async name => { await drawer.getByLabel('输入用户名 alice 确认').fill(name); await drawer.getByRole('button', { name: '删除账号' }).click() }
  await erase('bob')
  await drawer.getByText('用户名不对。').waitFor()
  await erase('alice')
  await drawer.getByText('你是唯一的管理员').waitFor()
  await shot('delete')
  lastAdmin = false
  await erase('alice')
  await drawer.getByText('账号将在').waitFor()
  await page.getByText(/^将在 .* 删除$/).waitFor()
  await drawer.getByRole('button', { name: '撤销删除' }).click()
  await drawer.getByLabel('输入用户名 alice 确认').waitFor()
  await page.getByText('7 天内可以撤销').first().waitFor()

  await page.setViewportSize({ width: 390, height: 780 })
  assert.ok(await drawer.evaluate(el => el.getBoundingClientRect().right <= innerWidth + 1 && el.scrollWidth <= el.clientWidth))
  await shot('phone')
  assert.deepEqual(errors, [])
  console.log('PASS Studio account drawer: devices, folders, sharing, activity, password, sign-in methods and sessions')
} finally { await browser.close() }
