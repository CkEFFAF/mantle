// What makes the workspace the user's own: a pet that can be put anywhere, the three quota windows,
// panels and workspaces people make, and chats dragged into the pinned tiles. Real shell, offline.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import { mkdirSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000777'
const me = id(1), prefix = 'user:' + me + '/domain:', soon = h => new Date(Date.now() + h * 36e5).toISOString()
const bots = [['研究伙伴', 'research-partner'], ['论文解析员', 'paper-reader'], ['实验员', 'lab-runner']].map(([name, slug], i) => ({ name, slug, id: id(i + 10), status: 'active', role: 'research', version: 1,
  instructions: '职责', projects: [], runtime: { kind: 'native' }, model_profiles: {}, allowed_devices: [], home_device: null }))
const space = (key, title, n, ids, more = {}) => ({ id: id(n), key, title, icon: ['research', 'learning', 'daily'].includes(key) ? key : 'folder', scope_id: prefix + key, hub_id: prefix + key + '/project:hub', idx: n, hidden: false,
  version: 1, settings: {}, group_id: ids.length ? id(n + 100) : null, bot_ids: ids, bots: ids.map((bot_id, idx) => ({ bot_id, idx, primary: true, pending: 0, running: 0, automations: 0 })), ...more })
const spaces = [space('research', '科研', 20, bots.map(b => b.id)), space('learning', '学习', 21, []), space('daily', '个人日常', 22, [])]
const lab = spaces[0]
const chat = (n, more) => ({ id: id(n), scope_id: lab.hub_id, archived_at: null, last_message_at: null, version: 1, shared: false, people: 1, latest: null, ...more })
const chats = [chat(120, { kind: 'project', title: '科研群聊', bot_ids: lab.bot_ids, latest: '**第 34 轮** mR@50 到了 26.47' }), chat(131, { kind: 'direct', title: '', bot_ids: [bots[1].id], latest: '重点标好了' })]
const quota = (kind, percent_used, hours) => ({ kind, percent_used, status: 'ok', resets_at: soon(hours), resets_in_s: hours * 3600, observed_at: new Date().toISOString() })
const card = { account_id: id(50), kind: 'opencode_go', label: 'Go 订阅', windows: [quota('rolling_5h', '23', 3), quota('weekly', '41', 70), quota('monthly', '12', 400)], daily: {}, by_model: [] }
const fixtures = { '/v1/auth/session': { user_id: me, csrf_token: 'fixture' }, '/v1/me': { username: 'alice' }, '/v1/bots': bots, '/v1/notifications': { items: [] }, '/v1/usage/cards': [card],
  '/v1/daily/calendar': { events: [], marks: [] }, '/v1/duties': {}, '/v1/scopes': { items: [], next_cursor: null }, '/v1/conversations': chats,
  '/v1/providers': [{ id: id(50), adapter: 'opencode_go', label: 'Go 订阅', status: 'ok' }, { id: id(51), adapter: 'openai_compat', label: '通义', status: 'ok' }],
  '/v1/usage': { items: [{ key: id(51), input_tokens: 1200, output_tokens: 300, requests: 8, errors: 1, cost: { cny: '12.5' } }] },
  '/v1/devices/pulse': { items: [{ id: id(72), name: '笔记本', health: 'online', measured: false, load: null, load_error: 'no_folder', gpu_models: ['NVIDIA GeForce RTX 3060'], job: null }, { id: id(71), name: '3090 服务器', health: 'online', measured: true, load_at: '2026-12-22T03:05:00Z', load: { cpu_pct: 12, gpus: [0, 1].map(index => ({ index, name: 'RTX 3090', util_pct: index ? 2 : 97, mem_used_mb: index ? 100 : 20480, mem_total_mb: 24576 })) }, gpu_models: ['RTX 3090'], job: null }] } }
const origin = 'https://mantle.invalid'
const files = new Map([['/', 'index.html'], ['/studio/boot.js', 'boot.js'], ['/studio/app.js', 'app.js'], ['/studio/app.css', 'app.css'], ['/studio/papers.js', 'papers.js'], ['/studio/papers.css', 'papers.css']])
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
const shots = process.env.SHOTS
if (shots) mkdirSync(shots, { recursive: true })
try {
  const context = await browser.newContext({ serviceWorkers: 'block', viewport: { width: 1600, height: 900 } })
  const page = await context.newPage()
  page.setDefaultTimeout(6000)
  const errors = [], writes = []
  let conflict = true, talk = []
  page.on('pageerror', error => errors.push(error.message))
  page.on('dialog', dialog => dialog.accept())
  const shot = name => shots && page.screenshot({ path: shots + '/' + name + '.png' })
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname, verb = request.method()
    if (url.origin !== origin) return route.abort()
    const asset = fulfillLearningAsset(route)
    if (asset) return asset
    if (files.has(path)) return route.fulfill({ body: readFileSync(new URL('../dist/' + files.get(path), import.meta.url)), contentType: path === '/' ? 'text/html; charset=utf-8' : path.endsWith('.css') ? 'text/css' : 'application/javascript' })
    const reply = (json, status = 200) => route.fulfill({ json, status })
    if (path === '/v1/workspaces/bootstrap' || path === '/v1/workspaces' && verb === 'GET') return reply(spaces)
    if (path === '/v1/conversations/' + id(131) + '/messages') {
      const say = (n, author_kind, text) => ({ id: id(900 + n), author_kind, author_id: author_kind === 'user' ? me : bots[1].id, status: 'complete', created_at: new Date().toISOString(), content: [{ type: 'text', text }] })
      if (verb === 'GET') return reply(talk.length ? talk : [say(1, 'bot', '早先的话')])
      const text = request.postDataJSON().content[0].text
      writes.push({ verb, path, body: request.postDataJSON() })
      talk = [say(1, 'bot', '早先的话'), say(2, 'user', text), say(3, 'bot', '用了 **151 类** 物体')]
      return reply(talk[1], 201)
    }
    if (verb === 'GET') return reply(fixtures[path] ?? [])
    const body = request.postDataJSON()
    writes.push({ verb, path, body })
    if (path === '/v1/workspaces') { const made = space(body.key, body.title, 23, [], { icon: body.icon, settings: body.settings || {} }); spaces.push(made); return reply(made, 201) }
    const row = spaces.find(w => path.startsWith('/v1/workspaces/' + w.id))
    if (row && verb === 'PATCH') {
      if (conflict) { conflict = false; row.version++; return reply({ error: { code: 'conflict' } }, 409) }
      if (body.if_version !== row.version) return reply({ error: { code: 'conflict' } }, 409)
      row.version++; row.settings = { ...row.settings, ...body.settings }
      return reply(row)
    }
    if (row && verb === 'PUT') { row.version++; row.bot_ids = body.bots.map(b => b.bot_id); row.bots = body.bots.map((b, idx) => ({ ...b, idx, pending: 0, running: 0, automations: 0 })); return reply(row) }
    return reply({})
  })
  const side = page.locator('#side'), face = page.locator('#xm .xm-face')
  await page.goto(origin + '/')

  // The three quota windows are on the top bar without opening anything.
  const pin = page.locator('#top [data-resource-pin="oc"]')
  await pin.getByText('41%').waitFor()
  assert.match((await pin.innerText()).replace(/\s+/g, ' '), /Go 5h ?23% 周 ?41% 月 ?12%/)

  // It opens its own window under the button, with only that; it can be dragged and stays there.
  const small = key => page.locator(`[data-fwin=${key}]`)
  await pin.click()
  await small('oc').getByText('Go 订阅').waitFor()
  assert.equal(await page.locator('#xmWin').isVisible(), false)
  assert.doesNotMatch(await small('oc').innerText(), /通义|3090/)
  const under = await pin.boundingBox(), first = await small('oc').boundingBox()
  assert.ok(first.y >= under.y + under.height && first.y < under.y + 60 && first.x < under.x + under.width && first.x + first.width > under.x, 'beside its button')
  await shot('window-quota')
  await page.mouse.move(first.x + 120, first.y + 20); await page.mouse.down(); await page.mouse.move(420, 400, { steps: 5 }); await page.mouse.up()
  const put = await small('oc').boundingBox()
  assert.ok(Math.abs(put.x - 300) < 3 && Math.abs(put.y - 380) < 3, 'window at ' + put.x + ',' + put.y)
  await pin.click()
  assert.equal(await small('oc').count(), 0)
  await page.locator('#top [data-resource-pin=gpu]').click()
  await small('gpu').getByText('3090 服务器').waitFor()
  assert.doesNotMatch(await small('gpu').innerText(), /Go 订阅|通义/)
  await pin.click()
  assert.deepEqual(Object.values(await small('oc').boundingBox()).slice(0, 2).map(Math.round), [Math.round(put.x), Math.round(put.y)])
  await shot('windows')
  await page.keyboard.press('Escape')
  assert.equal(await small('oc').count(), 0)
  await small('gpu').locator('[data-fwin-close]').click()

  // Asking from the small window reaches the bot and shows its answer without opening the chat.
  await page.locator('#top [data-win=ask]').click()
  await small('ask').locator('#xmTo').selectOption({ label: '论文解析员' })
  await shot('window-ask')
  await small('ask').locator('#xmQ').fill('用了哪个数据集？'); await page.keyboard.press('Enter')
  await small('ask').locator('b', { hasText: '151 类' }).waitFor()
  assert.deepEqual(writes.at(-1).body.content, [{ type: 'text', text: '用了哪个数据集？' }])
  assert.doesNotMatch(await small('ask').innerText(), /早先的话/)
  assert.equal(await small('ask').locator('#xmQ').inputValue(), '')
  await shot('window-answer')
  await small('ask').locator('[data-fwin-close]').click()

  // Right click: what the button offers, the bar itself, a chat and a device.
  const menu = page.locator('#sidemenu'), names = () => menu.getByRole('menuitem').allInnerTexts().then(all => all.map(x => x.trim()))
  await pin.click({ button: 'right' })
  assert.deepEqual(await names(), ['打开', '管理模型账户', '从顶栏取下'])
  await menu.getByText('从顶栏取下').click()
  assert.equal(await pin.count(), 0)
  await page.locator('#top .brand').click({ button: 'right' })
  await shot('menu-bar')
  await menu.getByText('OpenCode Go 额度').click()
  await pin.waitFor()
  await side.locator('.siderow').filter({ hasText: '实验员' }).click({ button: 'right' })
  assert.deepEqual(await names(), ['置顶', '设置', '暂停', '移出工作面'])
  await page.keyboard.press('Escape')
  await side.locator('.sdl>li').first().click({ button: 'right' })
  assert.deepEqual(await names(), ['浏览文件', '打开终端', '打开浏览器', '让当前对话在这里工作', '管理设备', '复制设备名'])
  await page.keyboard.press('Escape')
  assert.equal(await menu.count(), 0)

  // An empty chat introduces the team instead of a line of text; a click addresses one of them.
  await page.locator('.ablank .abteam button').filter({ hasText: '论文解析员' }).click()
  assert.equal(await page.locator('#ask').inputValue(), '@论文解析员 ')
  await page.locator('#ask').fill('')
  await side.locator('.conv').getByText('第 34 轮 mR@50 到了 26.47').waitFor()
  await shot('home')

  // Drag a bot to the pinned area, put another before it, then drag one back out.
  const row = name => side.locator('.siderow').filter({ hasText: name }).first()
  await row('论文解析员').dragTo(side.locator('[data-pindrop]'))
  await side.locator('.ptile').getByText('论文解析员').waitFor()
  await row('研究伙伴').dragTo(side.locator('.ptile').first(), { targetPosition: { x: 6, y: 30 } })
  await page.waitForFunction(() => document.querySelectorAll('#side .ptile').length === 2)
  assert.deepEqual(await side.locator('.ptile b').allTextContents(), ['研究伙伴', '论文解析员'])
  assert.deepEqual(lab.settings['ui.pins'], ['bot:' + bots[0].id, 'bot:' + bots[1].id])
  await shot('pins')
  await side.locator('.ptile').first().dragTo(side.locator('.siderow').filter({ hasText: '实验员' }))
  await page.waitForFunction(() => document.querySelectorAll('#side .ptile').length === 1)

  // The pet goes where it is dragged, stays there after a reload, and still opens on a click.
  const at = async () => { const b = await face.boundingBox(); return [Math.round(b.x + b.width / 2), Math.round(b.y + b.height / 2)] }
  const from = await at()
  await page.mouse.move(...from); await page.mouse.down(); await page.mouse.move(700, 500, { steps: 6 }); await page.mouse.up()
  const moved = await at()
  assert.ok(Math.abs(moved[0] - 700) < 4 && Math.abs(moved[1] - 500) < 4, 'pet at ' + moved)
  assert.equal(await page.locator('.xm-bub').count(), 0)
  await face.click()
  assert.equal(await page.locator('.xm-bub').count(), 6)
  await page.locator('#xm [data-w="res"]').click()
  const win = page.locator('#xmWin')
  await win.getByText('3090 服务器').waitFor()
  assert.equal(await win.locator('[data-resource-card=oc] .rwin').count(), 3)
  assert.doesNotMatch(await win.innerText(), /DeepSeek|暂无账户数据/)   // An account nobody connected takes no space.
  await win.getByText('¥12.50').waitFor()   // An account without a quota shows what it cost this month.
  assert.match((await win.locator('.rsc').filter({ hasText: '3090 服务器' }).innerText()).replace(/\s+/g, ' '), /空闲 1\/2 GPU 0 97% ?显存 20 \/ 24 GB GPU 1 2%/)
  await win.getByText('mantle device allow').waitFor()   // A device without a reading says what to do about it.
  await win.getByText(/\d\d:05 更新/).waitFor()
  const area = await win.boundingBox()
  assert.ok(area.x >= 0 && area.y >= 0 && area.x + area.width <= 1600 && area.y + area.height <= 900)
  await shot('resources')
  // The panel holds what its owner wants: providers and devices can be hidden and put in order.
  await win.locator('[data-res-edit]').click()
  await win.getByRole('checkbox', { name: /Go 订阅/ }).uncheck()
  await win.getByRole('checkbox', { name: /笔记本/ }).uncheck()
  await win.locator('.rpick').filter({ hasText: '通义' }).locator('[data-res-up]').click()
  assert.match(await win.locator('.rpick b').first().innerText(), /通义/)
  await shot('resources-edit')
  await win.locator('[data-res-edit]').click()
  await win.getByText('¥12.50').waitFor()
  assert.equal(await win.locator('[data-resource-card=oc]').count(), 0)
  assert.equal(await win.getByText('笔记本').count(), 0)
  await win.locator('[data-res-edit]').click()
  await win.getByRole('checkbox', { name: /Go 订阅/ }).check()
  await win.locator('[data-res-edit]').click()
  await win.locator('[data-resource-card=oc]').waitFor()
  await page.keyboard.press('Escape')
  await face.focus(); await page.keyboard.press('ArrowLeft')
  assert.ok((await at())[0] < moved[0])

  // A panel of one's own: made from the menu, saved while typing, renamed, removed.
  await page.locator('#top [data-act="addPanelTop"]').click()
  await page.getByRole('menuitem', { name: '新建自己的面板…' }).click()
  const dialog = page.locator('#panel-new')
  await dialog.locator('[value=list]').check()
  await dialog.locator('[name=title]').fill('组会 <img src=x>')
  await dialog.locator('[type=submit]').click()
  const own = page.locator('[data-upanel]')
  await own.locator('[name=text]').fill('准备图 3'); await page.keyboard.press('Enter')
  await own.locator('li').waitFor()
  await own.locator('[name=text]').fill('核对基线'); await page.keyboard.press('Enter')
  await own.locator('[data-utick="0"]').check()
  await own.getByText('已保存').waitFor()
  assert.equal(lab.settings['ui.panels'][0].body, '- [x] 准备图 3\n- [ ] 核对基线')
  assert.equal(lab.settings['ui.pins'].length, 1)
  assert.equal(await page.locator('.main img[src=x]').count(), 0)
  await shot('panel')
  await page.reload()
  await own.locator('.done').waitFor()
  await own.locator('[data-desk="panel-drop"]').click()
  await own.waitFor({ state: 'detached' })
  assert.deepEqual(lab.settings['ui.panels'], [])

  // A new workspace starts with a desk and people, not an empty screen.
  await side.locator('[data-workspace-add]').click()
  const create = page.locator('#workspace-new')
  await create.getByLabel('名称').fill('秋招准备')
  await create.locator('[name=icon][value=briefcase]').check()
  await create.locator('[name=desk][value=notes]').check()
  await create.locator('.dbots label').filter({ hasText: '研究伙伴' }).click()
  await shot('new-space')
  await create.getByRole('button', { name: '创建工作面' }).click()
  await page.locator('[data-upanel] textarea').waitFor()
  assert.equal(await page.locator('[data-upanel]').count(), 2)
  const made = writes.find(w => w.path === '/v1/workspaces').body
  assert.match(made.key, /^c-[a-z0-9]{8}$/)
  assert.equal(made.icon, 'briefcase')
  assert.deepEqual(writes.at(-1).body.bots, [{ bot_id: bots[0].id, primary: false }])
  await page.locator('[data-upanel] textarea').fill('先投三家')
  await page.locator('[data-upanel]').getByText('已保存').waitFor()
  await shot('space')
  // The GPU panel reads the devices by itself, without the resource window ever being open.
  const alone = await context.newPage()
  alone.setDefaultTimeout(6000)
  alone.on('pageerror', error => errors.push(error.message))
  const asked = []
  let slow = 1
  await alone.route('**/*', async route => {
    const url = new URL(route.request().url()), path = url.pathname
    if (url.origin !== origin) return route.abort()
    const asset = fulfillLearningAsset(route)
    if (asset) return asset
    if (files.has(path)) return route.fulfill({ body: readFileSync(new URL('../dist/' + files.get(path), import.meta.url)), contentType: path === '/' ? 'text/html; charset=utf-8' : path.endsWith('.css') ? 'text/css' : 'application/javascript' })
    if (path === '/v1/devices/pulse') {
      asked.push(url.search)
      const items = fixtures[path].items.map(d => slow > 0 && d.load ? { ...d, load: null, load_at: null, pending: true } : d)
      slow--
      return route.fulfill({ json: { items } })
    }
    return route.fulfill({ json: path === '/v1/workspaces/bootstrap' || path === '/v1/workspaces' ? spaces : fixtures[path] ?? [] })
  })
  await alone.goto(origin + '/')
  await alone.locator('#side .siderow').first().waitFor()
  await alone.keyboard.press('Control+k')
  await alone.locator('#palette').getByRole('option').first().waitFor()
  await alone.keyboard.type('GPU')
  await alone.locator('#palette').getByRole('option', { name: /GPU/ }).first().click()
  const gpus = alone.locator('[data-live-gpu]')
  await gpus.getByText('GPU 空闲 1/2').waitFor()   // The late answer arrives without a click.
  await gpus.getByText(/空闲 1\/2 · \d\d:05 更新/).waitFor()
  await gpus.getByText('mantle device allow').waitFor()
  assert.equal(await alone.locator('#xmWin').isVisible(), false)
  const renewed = alone.waitForRequest(r => r.url().endsWith('/v1/devices/pulse?fresh=true'))
  await gpus.locator('[data-gpu-refresh]').click()
  await renewed
  await gpus.locator('[data-gpu-refresh]:enabled').waitFor()
  if (shots) await alone.screenshot({ path: shots + '/gpu-panel.png' })
  await alone.close()
  assert.deepEqual(errors, [])
  console.log('PASS Studio desk: quotas, blank chat, dragged pins, movable pet, own panels and new workspaces')
} finally { await browser.close() }
