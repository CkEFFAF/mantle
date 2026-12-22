// The settings cache in the packaged shell: instant reopen, honest failure, nothing left after a change of account.
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
const origin = 'https://mantle.invalid', dist = new URL('../dist/', import.meta.url)
const type = { html: 'text/html; charset=utf-8', css: 'text/css', js: 'application/javascript' }
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000000'
let user = id(1), name = 'desk-one', down = false, hold = null
const spaces = () => ['research', 'learning', 'daily'].map(key => ({ key, bot_ids: [], scope_id: 'user:' + id(1) + '/domain:' + key, hub_id: key }))
const reply = path => path === '/v1/auth/session' ? { user_id: user, csrf_token: 'fixture' } : path === '/v1/me' ? { user_id: user, username: 'fixture' } :
  path === '/v1/workspaces/bootstrap' ? spaces() : path === '/v1/daily/calendar' ? { events: [], marks: [] } :
  path === '/v1/scopes' ? { items: [], next_cursor: null } : path === '/v1/duties' ? {} :
  path === '/v1/connectors' ? { items: [{ id: id(5), name, transport: 'http', url: 'https://tools.example/mcp', status: 'ok', version: 1,
    auth_kind: 'none', workspaces: [], tools: [], tool_policy: {}, suggestions: {}, enabled_tool_count: 0, tool_count: 0 }] } : []
try {
  const page = await browser.newPage({ offline: true, serviceWorkers: 'block', viewport: { width: 1400, height: 900 } })
  page.setDefaultTimeout(6500)
  const errors = [], calls = []
  page.on('pageerror', e => errors.push(e.message))
  await page.clock.install()
  await page.route('**/*', async route => {
    const url = new URL(route.request().url()), path = url.pathname
    if (url.origin !== origin) return route.abort()
    if (path.startsWith('/studio/')) {
      const file = new URL(path.slice(8) || 'index.html', dist)
      return existsSync(file) ? route.fulfill({ body: readFileSync(file), contentType: type[file.pathname.split('.').pop()] }) : route.fulfill({ status: 404, body: '' })
    }
    calls.push(path)
    if (path === '/v1/connectors') {
      if (hold) await hold
      if (down) return route.fulfill({ status: 503, json: { error: { code: 'unavailable' } } })
    }
    return route.fulfill({ json: reply(path) })
  })
  await page.goto(origin + '/studio/')
  await page.locator('[data-live-archive]').waitFor()
  const panel = page.locator('#mgmt [data-connectors]'), note = page.locator('#mgmt [data-cache-note]')
  const open = s => page.locator('#mgmt .mgnav [data-s="' + s + '"]').click()
  await page.locator('[data-act="mOpen"][data-s="memory"]').first().click()
  await open('connectors')
  await panel.getByText('desk-one').waitFor()
  await note.getByText('更新于 刚刚').waitFor()

  // Reopened while the server is slow: the last list is there at once, then the new one replaces it.
  let release; hold = new Promise(ok => { release = ok }); name = 'desk-two'
  await page.clock.fastForward(61000)
  await open('usage'); await open('connectors')
  await panel.getByText('desk-one').waitFor()
  await note.getByText('正在更新').waitFor()
  release(); hold = null
  await panel.getByText('desk-two').waitFor()

  // Within a minute nothing is read again.
  const before = calls.filter(p => p === '/v1/connectors').length
  await open('usage'); await open('connectors')
  await panel.getByText('desk-two').waitFor()
  assert.equal(calls.filter(p => p === '/v1/connectors').length, before)

  // An outage keeps the old list and says so.
  down = true
  await page.clock.fastForward(61000)
  await open('usage'); await open('connectors')
  await note.getByText('更新失败').waitFor()
  await panel.getByText('desk-two').waitFor()
  down = false

  // Another account signed in elsewhere: nothing of the first one is shown again.
  user = id(2); name = 'other-desk'
  await page.evaluate(() => fetch('/v1/auth/session'))
  await open('channels')
  await page.waitForFunction(() => /账号已变化|无法读取/.test(document.querySelector('#mgmt').innerText))
  await open('connectors')
  await page.waitForFunction(() => document.querySelector('#mgmt [data-connectors]')?.innerText)
  assert.doesNotMatch(await page.locator('#mgmt').innerText(), /desk-two|desk-one/)
  // Account data is never written to disk.
  assert.doesNotMatch(await page.evaluate(() => JSON.stringify(localStorage)), /desk-/)
  assert.deepEqual(errors, [])
  console.log('Settings cache browser checks passed')
} finally {
  await browser.close()
}
