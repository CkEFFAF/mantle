// The account page's side drawer in the real shell, offline: devices, sharing, sign-in methods and sessions.
import { fulfillLearningAsset } from './learning-asset.mjs'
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
let stepped = false, deleteAfter = null, lastAdmin = true
const fixtures = () => ({ '/v1/auth/session': { user_id: me, csrf_token: 'fixture' }, '/v1/me': { user_id: me, username: 'alice', delete_after: deleteAfter }, '/v1/notifications': { items: [] },
  '/v1/bots': [{ id: bot, name: '实验执行', status: 'active', role: 'research', version: 1, instructions: '', projects: [], runtime: { kind: 'native' }, model_profiles: {}, allowed_devices: [], home_device: null }],
  '/v1/daily/calendar': { events: [], marks: [] }, '/v1/duties': {}, '/v1/scopes': { items: [], next_cursor: null }, '/v1/conversations': [], '/v1/role-templates': [],
  '/v1/devices/overview': { items: cards }, '/v1/me/mfa': mfa, '/v1/me/sessions': sessions,
  ['/v1/devices/' + gpu + '/inventory']: { data: { system: { family: 'linux', hostname: 'lab-1' }, accelerators: { gpus: [{ model: 'RTX 3090', vram_gb: 24 }] },
    storage: { mounts: [{ mount: '/home', device: '/dev/sda1', free_bytes: 100 * 2 ** 30, size_bytes: 400 * 2 ** 30 }, { mount: '/snap/x', device: '/dev/loop1', free_bytes: 0, size_bytes: 2 ** 34 }] },
    network: { interfaces: [{ name: 'lo', addresses: ['127.0.0.1'] }, { name: 'eth0', addresses: ['192.0.2.9', 'fe80::1'] }] } }, excluded: [], hash: 'x', updated_at: at },
  ['/v1/devices/' + gpu + '/capabilities']: [{ capability: 'files.v2', version: 1, health: 'ok', updated_at: at, attributes: {}, policy: {} }],
  ['/v1/devices/' + gpu + '/agents']: { items: [{ id: id(60), adapter: 'claude', available: true, auth_status: 'needs_login', tier: 'acp', detected_at: at }], sessions: [] },
  ['/v1/devices/' + gpu + '/folder-grants']: folders, ['/v1/devices/' + gpu + '/grants']: grants,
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
  page.on('dialog', dialog => dialog.accept())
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
    if (verb === 'GET') return path === '/v1/devices/' + guest + '/capabilities' ? reply([]) : reply(fixtures()[path] ?? [])
    const body = request.postDataJSON()
    writes.push([verb, path + url.search, body])
    if (path === '/v1/auth/step-up') { stepped = body.password === 'right'; return route.fulfill({ status: stepped ? 204 : 401, headers: { 'X-CSRF-Token': 'after' } }) }
    if (/revoke$|\/invitations$|\/me\/(password|totp|passkeys)/.test(path) && !path.startsWith('/v1/grants/') && !stepped) return reply({ error: { code: 'step_up_required' } }, 401)
    if (path === '/v1/devices/' + gpu && verb === 'PATCH') { Object.assign(own, body); return reply(own) }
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
  await page.locator('#manage-' + gpu).click()
  await drawer.getByText('lab-1').waitFor()
  const facts = await drawer.locator('dl').innerText()
  assert.match(facts, /\/home 可用 100 \/ 400 GiB/); assert.match(facts, /192\.0\.2\.9/); assert.doesNotMatch(facts, /snap|127\.0/)
  await shot('device')
  await drawer.getByLabel('名称').fill('新名字')
  await drawer.getByLabel('标签').fill('甲，乙, 甲')
  await drawer.getByRole('button', { name: '保存' }).click()
  await page.locator('.v5dn b', { hasText: '新名字' }).waitFor()
  assert.deepEqual(wrote('/v1/devices/' + gpu)[0][2], { name: '新名字', labels: ['甲', '乙'] })

  await tab('能力')
  await drawer.getByText('浏览和读写文件').waitFor()
  await drawer.getByText('需要在设备上登录').waitFor()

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
