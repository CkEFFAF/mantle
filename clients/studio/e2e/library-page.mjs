// The library page in the packaged shell: where files are kept, choosing devices, previews, the menu and a rename.
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
const origin = 'https://mantle.invalid', dist = new URL('../dist/', import.meta.url), shots = process.env.SHOTS
const type = { html: 'text/html; charset=utf-8', css: 'text/css', js: 'application/javascript' }
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000000', GB = 1024 ** 3, scope = 'user:' + id(1)
const device = (n, name, health, used, total) => ({ id: id(n), name, health, measured: true, load: { disk_used_bytes: used * GB, disk_total_bytes: total * GB, gpus: [] }, gpu_models: [], job: null })
const devices = [device(50, '工位', 'online', 900, 2000), device(51, '3090GPU服务器2', 'online', 700, 4000), device(52, 'VPS服务器', 'online', 30, 60), { ...device(54, 'SSG3090 GPU', 'online', 100, 9000), gpu_models: ['RTX 3090'] }, device(53, 'EFFAF Windows Laptop', 'offline', 200, 900)]
const file = (n, path, size, extra = {}) => ({ id: id(n), path, scope_id: scope, version_id: id(n + 500), size, uploaded: true, updated_at: '2026-12-2' + n % 3 + 'T06:10:00Z', conversation_count: 0, cached: true, devices: [], ...extra })
let files = [file(98, '论文 / 3DSSG 场景图.pdf', 2.4e6, { conversation_count: 2 }), file(97, '笔记.md', 4200), file(96, '实验记录.csv', 18000), file(95, '旧数据集说明 with a rather long name that has to be cut somewhere.docx', 9e5)]
const storage = { supported: true, copies: 2, cache_bytes: 2 * GB, cached_bytes: 3.3e6, server_free_bytes: 27 * GB, files: 4, bytes: 3.3e6, waiting_files: 0, waiting_bytes: 0, lost_files: 0, leaving_files: 0, hosts: [] }
const spaces = ['research', 'learning', 'daily'].map(key => ({ key, bot_ids: [], scope_id: scope + '/domain:' + key, hub_id: key }))
const writes = [], asked = []
const reply = (method, path, body, url) => {
  asked.push(method + ' ' + path + url.search)
  if (method !== 'GET' && path.startsWith('/v1/library')) writes.push([method, path + url.search, body])
  if (path === '/v1/library/storage') {
    if (method === 'PUT') Object.assign(storage, { copies: body.copies, cache_bytes: body.cache_bytes, waiting_files: 1, waiting_bytes: 9e5, hosts: body.hosts.map((h, i) => ({ ...h, used_bytes: i ? 120 * GB : 2.4e6, files: 3 - i, online: true, error: i ? 'full' : null })) })
    return storage
  }
  if (path === '/v1/library/overview') {
    const find = url.searchParams.get('search') || '', items = files.filter(f => f.path.includes(find))
    return { workspace_id: null, source: url.searchParams.get('source'), files: files.length, size: 3.3e6, stored: 3.3e6, quota: 50 * GB, attachments: 1, items, next_cursor: null }
  }
  const one = files.find(f => path.startsWith('/v1/library/' + f.id))
  if (one && path.endsWith('/copies')) return [{ device_id: id(50), path: '/data/Mantle/2026-12/笔记.md', checked_at: one.updated_at }]
  if (one && path.endsWith('/versions')) return { items: [{ id: one.version_id, item_id: one.id, message: '', size: one.size, created_at: one.updated_at }], next_cursor: null }
  if (one && method === 'PATCH') one.path = body.name
  if (one && method === 'DELETE') { files = files.filter(f => f !== one); trashed = one; return null }
  if (trashed && path === `/v1/library/${trashed.id}/restore`) { files = [...files, trashed].sort((a, b) => a.id < b.id ? 1 : -1); return {} }
  if (one) return { id: one.id, version: 3, parent_id: null }
  if (path === '/v1/devices/pulse') return { items: devices }
  if (path.includes(id(50)) && path.endsWith('/invoke') && windows) return { ok: true, data: { home: 'C:\\Users\\LJY', allowed: ['C:\\', 'D:\\'] } }
  if (path.endsWith('/invoke')) return { ok: true, data: { home: '/home/me', allowed: ['/'] } }
  if (/^.v1.devices.[^/]+.files$/.test(path)) return { entries: [{ name: 'library', kind: 'dir' }], next_cursor: null }
  return path === '/v1/auth/session' ? { user_id: id(1), csrf_token: 'fixture' } :
    path === '/v1/me' ? { user_id: id(1), username: 'fixture' } : path === '/v1/workspaces/bootstrap' ? spaces :
    path === '/v1/daily/calendar' ? { events: [], marks: [] } : path === '/v1/scopes' ? { items: [], next_cursor: null } : path === '/v1/duties' ? {} : []
}
let trashed = null, windows = false
const WINDOWS = new Set(['C:\\', 'C:\\Users', 'C:\\Users\\LJY', 'D:\\'])
try {
  const page = await browser.newPage({ offline: true, serviceWorkers: 'block', viewport: { width: 1400, height: 900 }, timezoneId: 'Asia/Shanghai' })
  page.setDefaultTimeout(6500)
  const errors = [], shot = name => shots && page.screenshot({ path: `${shots}/${name}.png` })
  page.on('pageerror', e => errors.push(e.message))
  await page.route('**/*', async route => {
    const url = new URL(route.request().url()), path = url.pathname, method = route.request().method()
    if (url.origin !== origin) return route.abort()
    if (path.startsWith('/studio/')) {
      const at = new URL(path.slice(8) || 'index.html', dist)
      return existsSync(at) ? route.fulfill({ body: readFileSync(at), contentType: type[at.pathname.split('.').pop()] }) : route.fulfill({ status: 404, body: '' })
    }
    if (path.endsWith('/content')) return route.fulfill({ status: 206, body: '# 标题\n\n预览 **正文**', contentType: 'text/plain' })
    if (path.endsWith('/files/folder')) { const at = route.request().postDataJSON().path; WINDOWS.add(at); return route.fulfill({ status: 201, json: { path: at } }) }
    if (windows && /files$/.test(path) && !WINDOWS.has(url.searchParams.get('path'))) return route.fulfill({ status: 404, json: { error: { code: 'not_found' } } })
    const json = reply(method, path, route.request().postDataJSON(), url)
    return json === null ? route.fulfill({ status: 204, body: '' }) : route.fulfill({ json })
  })
  await page.goto(origin + '/studio/')
  await page.locator('[data-live-archive]').waitFor()
  await page.locator('[data-act="mOpen"][data-s="memory"]').first().click()
  await page.locator('#mgmt .mgnav [data-s="library"]').click()
  const box = page.locator('[data-library-settings]'), row = n => box.locator(`[data-row="${id(n)}"]`)
  await row(98).waitFor()
  await box.getByText('原件现在都放在云服务器').waitFor()
  await shot('library-server')

  // Two online devices with the most room are offered, each with a folder; saving takes one click.
  await box.locator('[data-st=open]').click()
  await page.waitForFunction(() => [...document.querySelectorAll('.stdir')].filter(b => b.textContent.includes('/home/me/Mantle')).length === 2)
  assert.deepEqual(await box.locator('.stform li.on .dvt').allInnerTexts(), ['工位', '3090GPU服务器2'])
  assert.equal(await box.locator('[data-st-copies="2"]').getAttribute('aria-pressed'), 'true')
  await box.locator('[data-st=folder]').first().click()
  await page.locator('.pfbox [data-pf-go$="/library"]').click()
  await page.locator('.pfbox .primary').click()
  await page.waitForFunction(() => document.querySelector('.stdir')?.textContent.includes('/library'))
  await box.locator('[data-st-on="1"]').click()
  await box.getByText('那台设备坏了').waitFor()
  await box.locator('[data-st-on="1"]').click()
  // Only one device is the main one.
  const duty = i => box.locator(`[data-st-main="${i}"][aria-pressed=true]`).innerText()
  assert.deepEqual([await duty(0), await duty(1)], ['主存', '备份'])
  await box.locator('[data-st-main="1"][data-v="1"]').click()
  assert.deepEqual([await duty(0), await duty(1)], ['备份', '主存'])
  await box.locator('[data-st-main="0"][data-v="1"]').click()
  await shot('library-choose')
  files = files.map((f, i) => ({ ...f, devices: i < 2 ? [id(50), id(51)] : i === 3 ? [id(53)] : [id(50)], cached: i < 3 }))
  await box.locator('.stform .primary').click()
  await box.locator('.stgrid').waitFor()
  assert.deepEqual(writes[0], ['PUT', '/v1/library/storage', { copies: 2, cache_bytes: 2 * GB, hosts: [
    { device_id: id(50), role: 'main', folder: '/home/me/library', max_bytes: 500 * GB }, { device_id: id(51), role: 'backup', folder: '/home/me/Mantle', max_bytes: 500 * GB }] }])
  assert.match(await box.locator('.stbox').innerText(), /主存[\s\S]*备份[\s\S]*已到上限[\s\S]*云端缓存[\s\S]*每个文件存 2 份 · 1 个文件/)

  // The folder in use cannot be opened, as on a new Windows device: the window still leads somewhere, and a
  // folder that does not exist yet can be typed and chosen.
  windows = true
  Object.assign(storage.hosts[0], { folder: 'C:\\Users\\LJY\\Mantle', error: 'outside' })
  await page.locator('#mgmt .mgnav [data-s="memory"]').click()
  await page.locator('#mgmt .mgnav [data-s="library"]').click()
  await box.getByText('没有允许 Mantle 用这个文件夹').waitFor()
  await box.locator('[data-st=open]').click()
  await box.locator('[data-st=folder]').first().click()
  const pick = page.locator('.pfbox'), use = pick.locator('.primary')
  await pick.getByText('可能还没有这个文件夹').waitFor()
  assert.equal(await use.innerText(), '新建并使用')
  // Or it is made here, by name, and opened.
  await pick.getByRole('button', { name: '新建文件夹' }).click()
  await pick.locator('[name=folder]').fill('资料'); await shot('library-makefolder')
  await page.keyboard.press('Enter')
  await pick.getByText('里面没有子文件夹').or(pick.locator('.pflist li').nth(1)).first().waitFor()
  await page.waitForFunction(() => document.querySelector('.pfbox [name=path]').value === 'C:\\Users\\LJY\\资料')
  assert.equal(await use.innerText(), '用这个文件夹')
  await pick.locator('[name=path]').fill('D:\\Mantle')
  await pick.locator('[data-pf=type]').click()
  await pick.getByText('「D:\\Mantle」').waitFor()
  await shot('library-newfolder')
  await use.click()
  await page.waitForFunction(() => document.querySelector('.stdir')?.textContent.includes('D:\\Mantle'))
  await box.locator('.stform .primary').click()
  await box.locator('.stgrid').waitFor()
  assert.equal(writes.at(-1)[2].hosts[0].folder, 'D:\\Mantle')
  windows = false

  // Search, then a preview in its own window that moves and does not leave the settings.
  await box.locator('.libq input').fill('笔记')
  await row(98).waitFor({ state: 'detached' })
  assert.match(await row(97).innerText(), /工位[\s\S]*3090GPU服务器2[\s\S]*缓存/)
  await box.locator('.libq input').fill('')
  await row(98).waitFor()
  assert.match(await row(95).innerText(), /设备离线，暂时打不开/)
  await shot('library-spread')
  await row(97).locator('[data-open]').click()
  const win = page.locator('.libwin')
  await win.locator('.fpdoc b').getByText('正文').waitFor()
  const at = await win.boundingBox()
  await page.mouse.move(at.x + 300, at.y + 12); await page.mouse.down(); await page.mouse.move(at.x + 180, at.y + 60, { steps: 4 }); await page.mouse.up()
  const moved = await win.boundingBox()
  assert.ok(Math.abs(moved.x - at.x + 120) < 3, 'the window follows its title bar')
  await shot('library-preview')
  await page.keyboard.press('Escape')
  await win.waitFor({ state: 'detached' })
  assert.ok(await box.isVisible(), 'Escape closes the preview, not the settings')

  // The same menu from the button and the right mouse button.
  await row(97).click({ button: 'right' })
  await shot('library-menu')
  await page.locator('#libmenu').getByText('重命名').click()
  await box.locator('[data-name] input').fill('课堂笔记.md')
  await page.keyboard.press('Enter')
  await box.getByText('已改名为 课堂笔记.md').waitFor()
  assert.deepEqual(writes.at(-1), ['PATCH', '/v1/library/' + id(97), { version: 3, name: '课堂笔记.md' }])
  await row(97).locator('[data-menu]').click()
  await page.locator('#libmenu').getByText('删除').click()
  await box.getByText('30 天内可以恢复').waitFor()
  assert.equal(await row(97).count(), 0)
  await box.getByText('撤销').click()
  await row(97).waitFor()
  assert.deepEqual(writes.at(-1), ['POST', `/v1/library/${id(97)}/restore`, { version: 4, parent_id: null }])
  await row(97).locator('[data-menu]').click()
  await page.locator('#libmenu').getByText('历史版本').click()
  await box.getByText('下载此版本').waitFor()

  // Nothing runs past the edge on a phone.
  await page.setViewportSize({ width: 390, height: 844 })
  assert.deepEqual(await page.evaluate(() => [...document.querySelectorAll('[data-library-settings] *')].filter(e => e.offsetParent && e.getBoundingClientRect().right > innerWidth + 1).map(e => e.className)), [])
  await shot('library-phone')
  await page.setViewportSize({ width: 1400, height: 900 })

  // The menu leads to the file on its device: the settings close and the file panel asks that device.
  await row(97).locator('[data-menu]').click()
  await page.locator('#libmenu').getByText('在设备上打开').click()
  await page.waitForFunction(() => !document.querySelector('[data-library-settings]'))
  for (let i = 0; i < 40 && !asked.some(a => a.startsWith(`GET /v1/devices/${id(50)}/files`)); i++) await page.waitForTimeout(50)
  assert.ok(asked.some(a => a.startsWith(`GET /v1/devices/${id(50)}/files`)), 'the panel opens the folder of the copy')
  assert.deepEqual(errors, [])
  console.log('Library page browser checks passed')
} finally {
  await browser.close()
}
