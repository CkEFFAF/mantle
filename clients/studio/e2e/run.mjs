// Live check runner: headless Chrome logs in with MANTLE_E2E_USER / MANTLE_E2E_PASS, then runs a
// step module (default export: async (page, ctx) => {}) against MANTLE_E2E_BASE.
// Usage: node clients/studio/e2e/run.mjs clients/studio/e2e/<steps>.mjs
import { chromium } from 'playwright-core'
import { pathToFileURL } from 'node:url'
import { resolve } from 'node:path'

const base = process.env.MANTLE_E2E_BASE || 'https://mantle.effaf.me'
const steps = (await import(pathToFileURL(resolve(process.argv[2])).href)).default
const browser = await chromium.launch({
  executablePath: process.env.CHROME || '/usr/bin/google-chrome', headless: true, args: ['--no-sandbox'],
})
const context = await browser.newContext({ viewport: { width: 1600, height: 1000 }, locale: 'zh-CN', timezoneId: 'Asia/Shanghai' })
const page = await context.newPage()
const pageErrors = []
const httpErrors = []
page.on('pageerror', e => pageErrors.push(e.message))
page.on('response', r => { if (r.status() >= 500) httpErrors.push(r.status() + ' ' + r.request().method() + ' ' + r.url()) })
page.on('dialog', d => d.accept())
let failed = false
try {
  await page.goto(base + '/login')
  await page.locator('input[name=login]').fill(process.env.MANTLE_E2E_USER)
  await page.locator('input[name=password]').fill(process.env.MANTLE_E2E_PASS)
  await page.locator('input[name=password]').press('Enter')
  await page.waitForURL(u => !String(u).includes('/login'), { timeout: 20000 })
  await steps(page, { base, password: process.env.MANTLE_E2E_PASS, out: process.env.MANTLE_E2E_OUT || '/tmp' })
} catch (e) { failed = true; console.log('FAIL', e.message.split('\n')[0]) }
console.log('PAGE ERRORS', JSON.stringify(pageErrors.slice(0, 5)))
console.log('5XX', JSON.stringify(httpErrors.slice(0, 5)))
await browser.close()
process.exit(failed || pageErrors.length || httpErrors.length ? 1 : 0)
