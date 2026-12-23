// Names written by bots or taken from imported material stay text in the older learning and planning views. Offline.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { existsSync, readFileSync } from 'node:fs'
import { fulfillLearningAsset } from './learning-asset.mjs'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const x = name => `<i data-x="${name}">${name}</i>`, now = new Date().toISOString()
const node = (id, state) => ({ id, label: x('label'), gist: x('gist'), known_state: state, aliases: [] })
const link = { src: 'n1', dst: 'n2', type: 'depends', note: x('note'), reason: x('reason'), origin: 'bot', verified: true, version: 1, evidence: [] }
const fixtures = {
  '/v1/auth/session': { user_id: 'owner', csrf_token: 'fixture' }, '/v1/me': { username: 'fixture' }, '/v1/duties': {},
  '/v1/workspaces/bootstrap': ['research', 'daily', 'learning'].map(key => ({ key, bot_ids: [], scope_id: key, hub_id: key })),
  '/v1/daily/calendar': { events: [{ id: 'e', title: x('event'), kind: 'meet', starts_at: now, ends_at: now, source: {} }], marks: [], todos: [] },
  '/v1/daily/goals': [{ id: 'g', title: x('goal'), why: x('why'), color: '#333333', progress: 0, version: 1,
    milestones: [{ id: 'm', title: x('milestone'), state: 'run', progress: 0, version: 1 }], key_results: [{ label: x('result'), current: 1, target: 2, unit: x('unit') }] }],
  '/v1/learning/spaces': [{ id: 's', title: x('space'), kind: 'interview', trunk_order: [], version: 1 }],
  '/v1/learning/graph': { nodes: [node('n1', 'confirmed'), node('n2', 'new'), node('n3', 'new')], links: [{ ...link, id: 'l' }],
    memberships: [{ node_id: 'n1', role: 'trunk', state: 'joined' }, { node_id: 'n2', role: 'trunk', state: 'joined' }],
    suggestions: [{ ...link, id: 'q', src: 'n2', dst: 'n3' }], unverified: 1 },
  '/v1/learning/sources': [{ id: 'r', title: x('source'), kind: 'text' }],
}
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  const page = await (await browser.newContext({ offline: true, serviceWorkers: 'block', viewport: { width: 1600, height: 950 } })).newPage()
  page.setDefaultTimeout(5000)
  await page.route('**/*', route => {
    const { origin, pathname: path } = new URL(route.request().url())
    if (origin !== 'https://mantle.invalid') return route.abort()
    const asset = fulfillLearningAsset(route)
    if (asset) return asset
    const file = new URL('../dist/' + (path === '/' ? 'index.html' : path.replace('/studio/', '')), import.meta.url)
    if (path === '/studio/boot.js') return route.fulfill({ body: '', contentType: 'application/javascript' })
    if ((path === '/' || path.startsWith('/studio/')) && existsSync(file)) return route.fulfill({ body: readFileSync(file),
      contentType: path === '/' ? 'text/html; charset=utf-8' : path.endsWith('.css') ? 'text/css' : 'application/javascript' })
    return route.fulfill({ json: fixtures[path] ?? [] })
  })
  await page.goto('https://mantle.invalid/')
  const seen = new Set()
  const look = async where => {
    await page.waitForTimeout(200)
    for (const name of await page.locator('[data-x]').evaluateAll(all => all.map(el => el.dataset.x))) seen.add(where + ': ' + name)
  }
  for (const [ws, panel, text] of [['daily', 'goals', 'result'], ['learning', 'kmap', 'label']]) {
    await page.locator(`[data-act="ws"][data-ws="${ws}"]:visible`).first().click()
    await page.evaluate(to => { location.hash = to }, `${ws}/${panel}`)
    await page.getByText(text).filter({ visible: true }).first().waitFor()
    await look(panel)
  }
  for (const mode of ['preview', 'hook', 'feynman', 'review']) {
    await page.locator(`[data-act="kmMode"][data-m="${mode}"]:visible`).first().click()
    await look('kmap ' + mode)
  }
  assert.deepEqual([...seen], [], 'a name became markup')
  console.log('raw names ok')
} finally { await browser.close() }
