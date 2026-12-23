// The channel page in the packaged shell: adding from the tiles, one time zone for everything, and saving as it changes.
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
const origin = 'https://mantle.invalid', dist = new URL('../dist/', import.meta.url), shots = process.env.SHOTS
const type = { html: 'text/html; charset=utf-8', css: 'text/css', js: 'application/javascript' }
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000000'
const channel = (n, kind, name, extra = {}) => ({ id: id(n), kind, name, enabled: true, minimum: 'normal', version: 1, kinds: null, verified_at: '2026-01-02T10:00:00Z', last_result: 'sent', ...extra })
const config = { smtp: true, relay: false, application_key: null, schedule: null,
  items: [channel(20, 'telegram', '手机 Telegram'), channel(21, 'email', '学校邮箱', { last_result: 'failed', minimum: 'high' })] }
const prefs = { version: 1, channels: { in_app: true, minimum: 'low' }, digest: { enabled: true }, quiet_hours: { enabled: true, start: '23:00', end: '07:00', time_zone: 'UTC' } }
const spaces = ['research', 'learning', 'daily'].map(key => ({ key, bot_ids: [], scope_id: 'user:' + id(1) + '/domain:' + key, hub_id: key }))
const writes = []
let gate = null
const reply = (method, path, body) => {
  if (method !== 'GET' && path.startsWith('/v1/notification')) writes.push([method, path, body])
  if (path === '/v1/notification-settings') return method === 'PUT' ? Object.assign(prefs, body, { version: prefs.version + 1 }) : prefs
  if (path === '/v1/notification-channels/schedule') return config.schedule = body
  const one = config.items.find(c => path === '/v1/notification-channels/' + c.id)
  if (one) return Object.assign(one, body, { version: one.version + 1 })
  return path === '/v1/notification-channels' ? config : path === '/v1/auth/session' ? { user_id: id(1), csrf_token: 'fixture' } :
    path === '/v1/me' ? { user_id: id(1), username: 'fixture' } : path === '/v1/workspaces/bootstrap' ? spaces :
    path === '/v1/daily/calendar' ? { events: [], marks: [] } : path === '/v1/scopes' ? { items: [], next_cursor: null } : path === '/v1/duties' ? {} : []
}
try {
  const page = await browser.newPage({ offline: true, serviceWorkers: 'block', viewport: { width: 1400, height: 900 }, timezoneId: 'Asia/Shanghai' })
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
    if (gate && path === '/v1/notification-settings') await gate
    return route.fulfill({ json: reply(route.request().method(), path, route.request().postDataJSON()) })
  })
  await page.goto(origin + '/studio/')
  await page.locator('[data-live-archive]').waitFor()
  await page.locator('[data-act="mOpen"][data-s="memory"]').first().click()
  await page.locator('#mgmt .mgnav [data-s="channels"]').click()
  const box = page.locator('#mgmt'), status = box.locator('[data-notification-channels] > [role=status]'), zone = box.locator('[data-tz]')
  await box.getByText('手机 Telegram').waitFor()
  await shot('channels')

  // Without a choice yet, the zone is the browser's. Searching finds a city by its Chinese or English name.
  assert.match(await zone.innerText(), /上海/)
  await zone.click()
  await shot('channels-zone')
  await box.locator('.tzbox input').fill('纽约')
  await box.locator('[data-zone="America/New_York"]').click()
  await status.getByText('已保存').waitFor()
  assert.equal(prefs.quiet_hours.time_zone, 'America/New_York')
  assert.equal(config.schedule.zone, 'America/New_York')
  assert.match(await zone.innerText(), /纽约/)
  await zone.click()
  await box.locator('.tzbox input').fill('tokyo')
  await page.keyboard.press('Enter')
  await page.waitForFunction(() => /东京/.test(document.querySelector('#mgmt [data-tz]')?.innerText))
  await zone.click()
  await page.keyboard.press('Escape')
  await box.locator('.tzbox').waitFor({ state: 'detached' })
  assert.ok(await box.isVisible(), 'Escape closes the list, not the settings')

  // Opened again while the last choice is still being saved, the list stays and Escape still belongs to it.
  let release
  gate = new Promise(done => { release = done })
  await zone.click()
  await box.locator('.tzbox input').fill('纽约')
  await box.locator('[data-zone="America/New_York"]').click()
  await zone.click()
  await box.locator('.tzbox input').fill('巴黎')
  await zone.evaluate(el => { el.dataset.before = '1' })
  gate = null
  release()
  await box.locator('[data-tz][data-before]').waitFor({ state: 'detached' })
  assert.equal(await box.locator('.tzbox input').inputValue(), '巴黎')
  await box.locator('[data-zone="Europe/Paris"]').waitFor()
  await page.keyboard.press('Escape')
  await box.locator('.tzbox').waitFor({ state: 'detached' })
  assert.ok(await box.isVisible(), 'Escape closes the list, not the settings')

  // Typing a time saves it once, when the person moves on.
  const before = writes.length
  await box.locator('[name=start]').fill('22:30')
  await box.locator('[name=start]').blur()
  await page.waitForFunction(() => document.querySelector('#mgmt [name=start]')?.defaultValue === '22:30')
  assert.deepEqual(writes.slice(before).map(w => w.slice(0, 2)), [['PUT', '/v1/notification-settings']])

  // One click opens the form of that kind, one click pauses a channel.
  await box.locator('[data-ch=new][data-kind=telegram]').click()
  await box.locator('[data-cform=add] [name=token]').waitFor()
  await shot('channels-add')
  await box.locator(`[data-channel="${id(20)}"] .switch`).click()
  await status.getByText('已暂停').waitFor()
  assert.equal(config.items[0].enabled, false)
  await box.locator(`[data-channel="${id(21)}"] [data-ch=edit]`).click()
  await box.locator('[data-cform=change]').waitFor()
  await shot('channels-edit')

  // Nothing runs past the edge on a phone.
  await page.setViewportSize({ width: 390, height: 844 })
  assert.deepEqual(await page.evaluate(() => { const r = document.querySelector('#mgmt .chcard').closest('section,div'); return [...document.querySelectorAll('#mgmt .chcard *,#mgmt .chadd *')].filter(e => e.offsetParent && e.getBoundingClientRect().right > innerWidth + 1).map(e => e.className) }), [])
  await shot('channels-phone')
  assert.deepEqual(errors, [])
  console.log('Channel page browser checks passed')
} finally {
  await browser.close()
}
