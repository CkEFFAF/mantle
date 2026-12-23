// The top bar stays one row, without anything cut off, at every width a browser zoom can produce.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  const page = await (await browser.newContext({ offline: true, serviceWorkers: 'block', viewport: { width: 1920, height: 875 } })).newPage()
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  const mocks = {
    '/v1/auth/session': { user_id: 'owner', csrf_token: 'fixture' }, '/v1/bots': [], '/v1/me': { username: 'fixture' }, '/v1/daily/calendar': { events: [], marks: [] },
    '/v1/workspaces/bootstrap': ['research', 'daily', 'learning'].map(key => ({ key, bot_ids: [], scope_id: key, hub_id: key })),
  }
  const files = { '/': ['index.html', 'text/html; charset=utf-8'], '/studio/app.css': ['app.css', 'text/css'], '/studio/app.js': ['app.js', 'application/javascript'] }
  await page.route('**/*', route => {
    const { origin, pathname } = new URL(route.request().url())
    if (origin !== 'https://mantle.invalid') return route.abort()
    const asset = fulfillLearningAsset(route)
    if (asset) return asset
    if (files[pathname]) return route.fulfill({ body: readFileSync(new URL('../dist/' + files[pathname][0], import.meta.url)), contentType: files[pathname][1] })
    if (pathname === '/studio/boot.js') return route.fulfill({ body: '', contentType: 'application/javascript' })
    return route.fulfill({ json: mocks[pathname] ?? [] })
  })
  await page.goto('https://mantle.invalid/')
  // The pins of the owner's screen, which come from accounts and devices.
  const pins = `<button class="chip rpin" data-resource-pin="ag"><b class="small">Codex</b><span class="q3"><small>周</small>72%</span></button>
    <button class="chip rpin" data-resource-pin="oc"><b class="small">Go</b><span class="q3"><small>5h</small>0%</span><span class="q3"><small>周</small>6%</span><span class="q3"><small>月</small>11%</span></button>
    <button class="chip rpin" data-resource-pin="gpu"><span class="small">GPU 空闲 1/5</span></button>`
  for (const ws of ['learning', 'research', 'daily']) {
    await page.setViewportSize({ width: 1920, height: 875 })
    await page.locator(`[data-act="ws"][data-ws="${ws}"]:visible`).first().click()
    await page.waitForTimeout(200)
    for (const width of [2560, 1920, 1745, 1536, 1396, 1280, 1097, 960, 768]) {
      await page.setViewportSize({ width, height: 875 })
      await page.waitForTimeout(150)
      await page.evaluate(html => { document.querySelector('#top .toppins').innerHTML = html }, pins)
      await page.waitForTimeout(60)
      const bar = await page.evaluate(() => {
        const top = document.getElementById('top'), end = top.getBoundingClientRect().right
        const items = [...top.querySelectorAll('button,select,h1')].map(x => x.getBoundingClientRect()).filter(r => r.width)
        return { height: top.offsetHeight, over: items.filter(r => r.right > end + .5).length, spread: Math.max(...items.map(r => r.top + r.height / 2)) - Math.min(...items.map(r => r.top + r.height / 2)), fit: +top.dataset.fit }
      })
      if (process.env.SHOTS && [1920, 1396, 960].includes(width)) await page.screenshot({ path: `${process.env.SHOTS}/top-${ws}-${width}.png`, clip: { x: 0, y: 0, width, height: 110 } })
      assert.ok(bar.height <= 66 && bar.over === 0 && bar.spread < 8, `${ws} ${width}: ${JSON.stringify(bar)}`)
      if (width === 2560) assert.equal(bar.fit, 0)
    }
  }
  assert.deepEqual(errors, [])
  console.log('Studio top bar OK')
} finally { await browser.close() }
