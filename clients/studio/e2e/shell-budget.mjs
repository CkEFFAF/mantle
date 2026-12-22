// W-00. The packaged default workspace must settle without requesting learning code or data.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { gzipSync } from 'node:zlib'
import { fulfillLearningAsset } from './learning-asset.mjs'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
const origin = 'https://mantle.invalid'
const files = new Map([
  ['/studio/', ['index.html', 'text/html; charset=utf-8']],
  ['/studio/app.css', ['app.css', 'text/css']],
  ['/studio/boot.js', ['boot.js', 'application/javascript']],
  ['/studio/app.js', ['app.js', 'application/javascript']],
  // The default research layout shows the paper list, so its module counts toward the first screen.
  ['/studio/papers.js', ['papers.js', 'application/javascript']],
  ['/studio/papers.css', ['papers.css', 'text/css']],
])
// Group chat arrives with the first message, invitation or keystroke, never with an empty first screen.
const chatFiles = new Map([
  ['/studio/group-chat.js', ['group-chat.js', 'application/javascript']],
  ['/studio/group-chat.css', ['group-chat.css', 'text/css']],
])
const studioFile = name => readFileSync(new URL('../dist/' + name, import.meta.url))
const csp = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; " +
  "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'"
const user = '11111111-2222-3333-4444-000000000001'
const mock = {
  '/v1/auth/session': { user_id: user, csrf_token: 'fixture' },
  '/v1/me': { username: 'fixture' },
  '/v1/daily/calendar': { events: [], marks: [] },
  '/v1/scopes': { items: [], next_cursor: null },
  '/v1/duties': {},
  '/v1/workspaces/bootstrap': ['research', 'learning', 'daily'].map(key => ({
    key, bot_ids: [], scope_id: 'user:' + user + '/domain:' + key, hub_id: key,
  })),
}

try {
  const page = await browser.newPage({
    offline: true, serviceWorkers: 'block', viewport: { width: 1600, height: 1000 },
  })
  const requests = [], initialFiles = new Map(), errors = []
  let failLearning = true
  await page.route('**/*', async route => {
    const url = new URL(route.request().url())
    if (url.origin !== origin) return route.abort()
    const path = url.pathname
    requests.push(path)
    if (chatFiles.has(path)) return route.fulfill({ body: studioFile(chatFiles.get(path)[0]), contentType: chatFiles.get(path)[1] })
    if (files.has(path)) {
      const [name, contentType] = files.get(path)
      const body = studioFile(name)
      initialFiles.set(name, body)
      return route.fulfill({ body, contentType, headers: name === 'index.html' ? {
        'Content-Security-Policy': csp,
      } : {} })
    }
    if (path.startsWith('/studio/learning-surface-') && failLearning) {
      failLearning = false
      return route.abort('failed')
    }
    const chunk = fulfillLearningAsset(route)
    if (chunk) return chunk
    return route.fulfill({ json: mock[path] ?? [] })
  })
  page.on('pageerror', error => errors.push(error.message))

  await page.goto(origin + '/studio/')
  await page.locator('[data-live-archive]').waitFor()
  await page.waitForLoadState('networkidle')
  assert.deepEqual(requests.filter(path => path.startsWith('/studio/')).sort(), [...files.keys()].sort())
  const bytes = [...initialFiles.values()].reduce((total, file) => total + gzipSync(file, { level: 9 }).length, 0)
  assert.ok(bytes < 300000, 'packaged default Studio requests total ' + bytes + ' gzip bytes')
  assert.ok(!requests.some(path => path.includes('learning-surface-') || path.startsWith('/v1/learning/')))

  // Device status and commands follow once the first screen is up, within their own allowance.
  await page.locator('#side [data-side-devices] [data-side=fold]').waitFor()
  const extras = ['side-tools.js', 'side-tools.css']
  assert.ok(extras.every(name => requests.includes('/studio/' + name)))
  const tools = extras.reduce((total, name) => total + gzipSync(studioFile(name), { level: 9 }).length, 0)
  assert.ok(tools < 12000, 'sidebar tools ' + tools + ' gzip bytes')

  await page.waitForFunction(() => document.querySelector('.xm-face')?.title)
  const desk = ['desk.js', 'desk.css'].reduce((total, name) => total + gzipSync(studioFile(name), { level: 9 }).length, 0)
  assert.ok(desk < 20000, 'resources, own panels and new workspaces ' + desk + ' gzip bytes')

  // The top bar's windows and the right-click menus come with those two and have a small allowance each.
  for (const [name, most] of [['desk-windows.js', 5000], ['right-click.js', 5000]]) {
    const size = gzipSync(studioFile(name), { level: 9 }).length
    assert.ok(size < most, name + ' ' + size + ' gzip bytes')
  }

  const styled = page.waitForResponse(reply => reply.url().includes('/studio/group-chat.css'))
  await page.locator('#ask').focus()
  await styled
  assert.deepEqual(requests.filter(path => chatFiles.has(path)).sort(), [...chatFiles.keys()].sort())
  const chat = [...chatFiles.values()].reduce((total, [name]) => total + gzipSync(studioFile(name), { level: 9 }).length, 0)
  assert.ok(chat < 20000, 'group chat ' + chat + ' gzip bytes')

  const workspace = key => page.locator('.ws-list [data-ws="' + key + '"]')
  await workspace('learning').click()
  const retry = page.getByRole('button', { name: '重试', exact: true })
  await retry.waitFor()
  await retry.click()
  await page.locator('#top [data-act="lNew"]').waitFor()
  await page.waitForLoadState('networkidle')
  const chunks = requests.filter(path => path.startsWith('/studio/learning-surface-'))
  assert.equal(chunks.length, 2)
  assert.equal(chunks[0], chunks[1])
  assert.match(chunks[0], /^\/studio\/learning-surface-[a-f0-9]{10}\.js$/)
  assert.equal(requests.filter(path => path === '/v1/learning/spaces').length, 1)
  assert.doesNotMatch(await page.locator('#asst').innerText(), /Transformer 注意力机制/)

  await workspace('research').click()
  await page.locator('[data-live-archive]').waitFor()
  await workspace('learning').click()
  await page.locator('#top [data-act="lNew"]').waitFor()
  assert.equal(requests.filter(path => path === chunks[0]).length, 2)
  assert.deepEqual(errors, [])
  console.log('Studio default browser shell', bytes, 'gzip bytes; learning fetch, retry, reuse and CSP passed')
} finally {
  await browser.close()
}
