// The file panel in the real shell, offline: browsing a whole device, type marks, preview and source, download.
import assert from 'node:assert/strict'
import { existsSync, mkdirSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fulfillLearningAsset } from './learning-asset.mjs'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000777'
const me = id(1), lab = id(2), win = id(3), old = id(4), at = '2026-12-22T01:00:00Z', prefix = 'user:' + me + '/domain:'
const device = (key, name, status = 'online') => ({ device: { id: key, name, status, revoked_at: null, shared_by: null } })
const spaces = ['research', 'learning', 'daily'].map((key, n) => ({ id: id(90 + n), key, title: key, icon: key, scope_id: prefix + key, hub_id: prefix + key + '/project:hub',
  idx: n, hidden: false, version: 1, settings: {}, group_id: null, bot_ids: [], bots: [] }))
const office = name => readFileSync(new URL('./fixtures-office/' + name, import.meta.url))
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGMwmHDhPwAFFAKQCT4/ugAAAABJRU5ErkJggg==', 'base64')
const contents = {
  '说明.md': '# 标题 <img src=x>\n\n**重点** 与 `代码`\n\n| 甲 | 乙 |\n| --- | --- |\n| 1 | 2 |\n\n- [x] 完成\n', 'train.py': '# 训练 <b>\nimport torch\ndef run(x):\n    return "值", 42\n',
  'metrics.csv': 'name,score\n"a, b",26.4\nv3,"1 ""x"""\n', 'conf.json': '{"lr":0.01,"tags":["<i>"]}', 'page.html': '<h1>网页</h1><script>parent.hacked=1</script>',
  'plot.ipynb': JSON.stringify({ metadata: {}, cells: [{ cell_type: 'markdown', source: ['## 笔记'] }, { cell_type: 'code', execution_count: 3, source: 'print(1)', outputs: [{ output_type: 'stream', text: ['1\n'] },
    { output_type: 'display_data', data: { 'image/png': png.toString('base64') } }] }] }),
  'gbk.txt': Buffer.from([0xd6, 0xd0, 0xce, 0xc4]), 'core': Buffer.from([1, 0, 2, 3]), '.env': 'x', 'a.png': png, '报告.docx': office('report.docx'), '表格.xlsx': office('table.xlsx'), '汇报.pptx': office('slides.pptx'),
  'broken.docx': 'not a zip', 'model.pt': 'x', 'old.doc': 'x' }
const row = (name, kind, extra = {}) => ({ name, kind, size: kind === 'file' ? Buffer.byteLength(contents[name] ?? 'x') : 4096, mtime: 1766000000, target: null, ...extra })
const disk = { '/': [row('etc', 'dir'), row('home', 'dir')], '/home': [row('me', 'dir')],
  '/home/me': [...Object.keys(contents).map(name => row(name, 'file')), row('runs 10', 'dir'), row('runs 9', 'dir'), row('data', 'dir', { target: '/mnt/data' })], '/mnt/data': [row('empty', 'dir')], '/mnt/data/empty': [],
  'C:\\': [row('Users', 'dir')], 'C:\\Users': [row('notes.txt', 'file')] }
contents['notes.txt'] = 'win'
const winHome = 'C:\\Users\\me'
let winAway = false
const origin = 'https://mantle.invalid', dist = name => new URL('../dist/' + name, import.meta.url)
const csp = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; media-src 'self' blob: data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
const shots = process.env.SHOTS
if (shots) mkdirSync(shots, { recursive: true })
try {
  const page = await (await browser.newContext({ serviceWorkers: 'block', viewport: { width: 1500, height: 900 }, acceptDownloads: true })).newPage()
  page.setDefaultTimeout(5000)
  const errors = [], searches = [], made = []
  page.on('pageerror', e => errors.push(e.message))
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname, q = url.searchParams.get('path')
    if (url.origin !== origin) return route.abort()
    const asset = fulfillLearningAsset(route); if (asset) return asset
    const name = path === '/studio/' ? 'index.html' : decodeURIComponent(path).replace('/studio/', '')
    if (path.startsWith('/studio/') && existsSync(dist(name))) return route.fulfill({ body: readFileSync(dist(name)), headers: name === 'index.html' ? { 'content-security-policy': csp } : {},
      contentType: name.endsWith('.html') ? 'text/html; charset=utf-8' : name.endsWith('.css') ? 'text/css' : 'application/javascript' })
    const reply = (json, status = 200) => route.fulfill({ json, status })
    if (path === '/v1/auth/session') return reply({ user_id: me, csrf_token: 'x' })
    if (path === '/v1/me') return reply({ user_id: me, username: 'alice' })
    if (path.startsWith('/v1/workspaces')) return reply(spaces)
    if (path === '/v1/scopes') return reply({ items: [], next_cursor: null })
    if (path === '/v1/notifications') return reply({ items: [] })
    if (path === '/v1/daily/calendar') return reply({ events: [], marks: [] })
    if (path === '/v1/devices/overview') return reply({ items: [device(old, '旧设备'), device(win, 'Windows 电脑', winAway ? 'offline' : 'online'), device(lab, '3090 服务器'), device(id(5), '关机', 'offline')] })
    const m = /^\/v1\/devices\/([^/]+)\/(invoke|files.*)$/.exec(path)
    if (winAway && m?.[1] === win) return reply({ error: { code: 'device_unavailable' } }, 503)
    if (m?.[2] === 'invoke') return reply({ ok: true, data: { allowed: m[1] === lab ? ['/'] : m[1] === win ? ['C:\\'] : [], ...(m[1] === lab ? { home: '/home/me' } : m[1] === win ? { home: winHome } : {}) }, logs: [] })
    if (m?.[2] === 'files' && q === winHome) return reply({ error: { code: 'not_found', details: { reason: 'denied' } } }, 404)
    if (m?.[2] === 'files') return disk[q] ? reply({ path: q, entries: disk[q], next_cursor: null, truncated: false }) : reply({ error: { code: 'not_found' } }, 404)
    if (m?.[2] === 'files/search') { searches.push(request.postDataJSON()); return reply({ matches: [{ ...row('train.py', 'file'), path: '/home/me/train.py' }], truncated: true }) }
    if (m?.[2] === 'files/folder') {
      const { path: at, confirm } = request.postDataJSON(), cut = at.lastIndexOf('/'), up = at.slice(0, cut), name = at.slice(cut + 1)
      if (m[1] === win) return reply({ error: { code: 'state_conflict', details: { reason: 'files.mkdir.v1' } } }, 409)
      if (disk[up].some(e => e.name === name)) return reply({ error: { code: 'already_exists' } }, 409)
      made.push([at, confirm]); disk[up].push(row(name, 'dir')); disk[at] = []
      return reply({ path: at }, 201)
    }
    if (m) {
      const file = q.split(/[\\/]/).pop(), body = contents[file]
      if (body === undefined) return reply({ error: { code: 'not_found' } }, 404)
      return route.fulfill({ body, headers: { 'X-File-Size': String(Buffer.byteLength(body)), 'X-File-Version': '1:1', ...(m[2] === 'files/download' && !url.searchParams.get('inline') ? { 'Content-Disposition': `attachment; filename*=UTF-8''${encodeURIComponent(file)}` } : {}) },
        contentType: file.endsWith('.png') ? 'image/png' : 'application/octet-stream' })
    }
    return reply([])
  })
  await page.goto(origin + '/studio/', { waitUntil: 'networkidle' })
  const fp = page.locator('.fp'), names = () => fp.locator('.fprow .fpn b').allInnerTexts(), body = fp.locator('.fpbody')
  const shot = name => shots && page.screenshot({ path: `${shots}/${name}.png` })
  // Files are in the common group of the panel menu, whatever the workspace.
  await page.locator('[data-act=addMenu]').first().click()
  assert.match(await page.locator('.addmenu').innerText(), /常用\s*文件/)
  await page.locator('.addmenu [data-pid=files]').click()
  // The reader chooses the device first; one that is offline cannot be opened.
  await fp.getByRole('heading', { name: '选择设备' }).waitFor()
  await shot('files-devices')
  assert.equal(await fp.locator('[data-fp-device]').count(), 0)
  assert.deepEqual(await fp.locator('.fpdevs b').allInnerTexts(), ['3090 服务器', '旧设备', 'Windows 电脑', '关机'].sort((a, b) => (a === '关机') - (b === '关机') || a.localeCompare(b, 'zh-CN')))
  assert.ok(await fp.locator('.fpdevs button', { hasText: '关机' }).isDisabled())
  await fp.locator('.fpdevs button', { hasText: '3090 服务器' }).click()
  await fp.getByText('train.py').waitFor()
  const start = await names()
  assert.deepEqual(start.slice(0, 3), ['data', 'runs 9', 'runs 10'])
  assert.ok(!start.includes('.env'))
  const mark = name => fp.locator('.fprow', { hasText: name }).locator('.fmark')
  for (const [name, kind] of [['说明.md', 'text'], ['报告.docx', 'doc'], ['表格.xlsx', 'sheet'], ['汇报.pptx', 'slides'], ['train.py', 'code'], ['a.png', 'image'], ['model.pt', 'model']]) assert.match(await mark(name).getAttribute('class'), new RegExp('fk-' + kind))
  await shot('list')
  await fp.getByRole('button', { name: '显示隐藏文件' }).click()
  assert.ok((await names()).includes('.env'))
  await fp.getByRole('button', { name: /^大小/ }).click()
  assert.equal((await names())[3], '报告.docx')
  await fp.getByRole('button', { name: /^名称/ }).click()

  const open = async name => { await fp.locator('.fprow>button', { hasText: name }).click(); await fp.locator('.fpview header b', { hasText: name }).waitFor() }
  const mode = async name => fp.locator('.fpview').getByRole('button', { name, exact: true }).click()
  await open('说明.md')
  await body.locator('h3', { hasText: '标题 <img src=x>' }).waitFor()
  assert.equal(await body.locator('td').count(), 2)
  await shot('markdown')
  // In a narrow panel the file covers the list; with room both are there.
  assert.ok(!await fp.locator('.fplist').isVisible())
  await page.locator('.grp', { has: fp }).locator('[data-act=maxG]').click()
  await fp.locator('.fplist').waitFor()
  await mode('源代码')
  await body.getByText('**重点**').waitFor()
  assert.equal(await body.locator('img').count(), 0)
  await open('train.py')
  await body.locator('.fpcode b', { hasText: 'import' }).waitFor()
  assert.equal(await body.locator('.fpcode code').innerText(), contents['train.py'].trimEnd())
  assert.equal(await fp.locator('[data-fp-mode]').count(), 0)
  await shot('code')
  await open('metrics.csv')
  await body.getByRole('cell', { name: 'a, b' }).waitFor(); assert.equal(await body.locator('td').nth(3).innerText(), '1 "x"')
  await open('conf.json')
  await body.locator('.fptree', { hasText: 'lr' }).waitFor(); assert.equal(await body.locator('i').count(), 0)
  await open('page.html')
  await body.frameLocator('iframe').getByText('网页').waitFor()
  assert.equal(await page.evaluate(() => window.hacked), undefined)
  await open('plot.ipynb')
  await body.locator('.fpout', { hasText: '1' }).waitFor(); assert.equal(await body.locator('img').evaluate(async i => { await i.decode(); return i.naturalWidth }), 1)
  await open('gbk.txt'); await body.getByText('中文').waitFor()
  await open('core'); await body.getByText('这是二进制文件，不能预览').waitFor()
  await open('a.png'); assert.equal(await body.locator('img').evaluate(async i => { await i.decode(); return i.naturalWidth }), 1)

  await open('报告.docx')
  await body.locator('h1', { hasText: '实验报告' }).waitFor()
  assert.equal(await body.locator('b', { hasText: '边特征' }).count(), 1)
  assert.ok(await body.getByText('<b>转义</b>').isVisible())
  assert.deepEqual([await body.locator('ul li').allInnerTexts(), await body.locator('ol li').allInnerTexts()], [['第一点', '第二点'], ['步骤一', '步骤二']])
  assert.equal(await body.getByRole('cell', { name: '26.4' }).count(), 1)
  assert.equal(await body.locator('img').evaluate(async i => { await i.decode(); return i.naturalWidth }), 1)
  await shot('word')
  await mode('源代码')
  await body.locator('code', { hasText: 'w:document' }).waitFor()
  await body.locator('[data-fp-part]').selectOption('word/styles.xml')
  await body.locator('code', { hasText: 'w:styles' }).waitFor()
  await shot('word-source')
  await open('表格.xlsx')
  await body.getByRole('cell', { name: '2026-12-22' }).waitFor()
  const cells = await body.locator('[data-sheet="0"] tbody tr').nth(1).locator('td').allInnerTexts()
  assert.deepEqual(cells, ['v3', '26.4', '2026-12-22', '25.6%'])
  assert.equal(await body.locator('[data-sheet="0"] td[colspan="2"]').innerText(), '合并')
  await shot('excel')
  await body.getByRole('tab', { name: '第二张' }).click()
  assert.equal(await body.locator('[data-sheet="1"] td').innerText(), '<i>x</i>')
  await open('汇报.pptx'); await body.locator('.fpslide h3', { hasText: '组会汇报' }).waitFor(); await body.getByText('要点二').waitFor()
  await shot('slides')
  await open('broken.docx'); await body.getByText('无法解析').waitFor()
  await open('old.doc'); await body.getByText('旧版 Office 格式不能在这里预览').waitFor()

  const saved = page.waitForEvent('download')
  await fp.locator('.fpview').getByRole('link', { name: '下载' }).click()
  assert.equal((await saved).suggestedFilename(), 'old.doc')
  await page.keyboard.press('Escape')
  await page.waitForFunction(() => !document.querySelector('.fp.open') || document.activeElement === document.body)
  if (await fp.locator('.fpback').isVisible()) await fp.locator('.fpback').click()

  // Right click on a file and on a folder.
  const menu = page.locator('#sidemenu'), offers = () => menu.getByRole('menuitem').allInnerTexts().then(all => all.map(x => x.trim()))
  await fp.locator('.fprow', { hasText: 'train.py' }).click({ button: 'right' })
  assert.deepEqual(await offers(), ['打开', '预览与批注', '下载', '让当前对话在这个文件夹工作', '复制路径', '复制名称'])
  const [taken] = await Promise.all([page.waitForEvent('download'), menu.getByText('下载').click()])
  assert.equal(taken.suggestedFilename(), 'train.py')
  await fp.locator('.fprow', { hasText: 'data' }).first().click({ button: 'right' })
  assert.deepEqual(await offers(), ['打开', '让当前对话在这个文件夹工作', '复制路径', '复制名称'])
  await page.keyboard.press('Escape')

  // A link opens the place it leads to; going up, typing a path and searching below.
  await fp.locator('.fprow>button', { hasText: 'data' }).first().click()
  await fp.locator('.fpcrumb [aria-current]', { hasText: 'data' }).waitFor()
  await fp.getByRole('button', { name: '整个磁盘' }).click()
  await fp.locator('.fprow', { hasText: 'etc' }).waitFor()
  assert.ok(await fp.getByRole('button', { name: '上一级' }).isDisabled())
  await fp.getByRole('button', { name: '输入路径' }).click()
  await fp.getByRole('textbox', { name: '输入路径' }).fill('/nowhere')
  await page.keyboard.press('Enter')
  await fp.getByRole('alert').waitFor()
  await fp.getByRole('button', { name: '主目录' }).click()
  await fp.locator('.fprow', { hasText: 'train.py' }).waitFor()
  await fp.getByRole('searchbox').pressSequentially('trai')
  assert.deepEqual(await names(), ['train.py'])
  await page.keyboard.press('Enter')
  await fp.getByText('只搜了一部分').waitFor()
  assert.deepEqual(searches, [{ root: '/home/me', query: '*trai*', mode: 'name', limit: 200 }])
  // Other panels redraw the page; the folder and the open file stay.
  await open('train.py')
  await page.evaluate(() => document.querySelector('[data-act=addMenu]').click())
  assert.ok(await fp.locator('.fpview header b', { hasText: 'train.py' }).isVisible())
  await page.keyboard.press('Escape')

  // A new folder: a taken name says so and keeps what was typed, a free one appears in the list.
  await fp.locator('.fpview [data-fp=close]').first().click()
  await fp.getByRole('searchbox').fill('')
  await fp.getByRole('button', { name: '新建文件夹' }).click()
  const naming = fp.getByRole('textbox', { name: '新文件夹的名称' })
  await naming.fill('runs 9'); await page.keyboard.press('Enter')
  await fp.getByText('已经有同名的文件或文件夹').waitFor()
  assert.equal(await naming.inputValue(), 'runs 9')
  await shot('files-new-folder')
  await naming.fill('a/b'); await page.keyboard.press('Enter')
  await fp.getByText('名称里有不能用的字符').waitFor()
  await naming.fill('新资料'); await page.keyboard.press('Enter')
  await fp.locator('.fprow', { hasText: '新资料' }).waitFor()
  assert.deepEqual(made, [['/home/me/新资料', true]])
  assert.equal(await naming.count(), 0)
  await fp.locator('.fprow>button', { hasText: '新资料' }).click()
  await fp.getByText('这个文件夹是空的').waitFor()
  await fp.locator('.fplist').click({ button: 'right', position: { x: 60, y: 200 } })
  assert.deepEqual(await offers(), ['新建文件夹', '刷新'])
  await menu.getByText('新建文件夹').click(); await naming.waitFor()
  await page.keyboard.press('Escape'); assert.equal(await naming.count(), 0)
  await fp.getByRole('button', { name: '主目录' }).click(); await fp.locator('.fprow', { hasText: 'train.py' }).waitFor()

  await fp.locator('[data-fp-device]').selectOption(win)
  // A home that cannot be read says why, and the drive opens in its place.
  assert.match(await fp.locator('.fperr', { hasText: '已改为' }).innerText(), /C:\\Users\\me」运行设备客户端的系统账户没有读取权限 已改为打开这里/)
  await fp.locator('.fprow>button', { hasText: 'Users' }).click()
  await fp.locator('.fprow>button', { hasText: 'notes.txt' }).click()
  await body.getByText('win', { exact: true }).waitFor()
  await fp.getByRole('button', { name: '新建文件夹' }).click()
  await naming.fill('x'); await page.keyboard.press('Enter')
  await fp.getByText('客户端版本过旧，更新后才能新建文件夹').waitFor()
  await fp.locator('[data-fp-device]').selectOption(old)
  await fp.getByText('mantle device allow --all').waitFor()
  // A device that is away opens by itself once it is back, and asking again tries again.
  winAway = true
  await page.evaluate(d => document.body.insertAdjacentHTML('beforeend', `<button id="probe" data-files-open="${d}">x</button>`), win)
  const ask = () => page.locator('#probe').evaluate(b => b.click())
  await ask()
  await fp.getByText('设备离线，上线后会自动打开。').waitFor()
  winAway = false
  await fp.locator('.fprow', { hasText: 'notes.txt' }).waitFor({ timeout: 9000 })
  // From a device card in settings: the settings close and that device is shown.
  await page.goto(origin + '/studio/?settings=account')
  await page.locator('#mgmt [data-files-open]').first().waitFor()
  await page.locator('#mgmt').locator(`[data-files-open="${lab}"]`).click()
  await fp.locator('.fprow', { hasText: 'train.py' }).waitFor()
  assert.ok(!await page.locator('#mgmt .v5devs').isVisible())
  assert.deepEqual(errors, [])
  console.log('files panel ok')
} finally { await browser.close() }
