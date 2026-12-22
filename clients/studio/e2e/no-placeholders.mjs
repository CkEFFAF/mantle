// Signed in, no research or learning control may answer with a prototype message.
// Opens every panel in an offline browser and presses each kind of control once.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const dist = process.env.MANTLE_STUDIO_DIST || fileURLToPath(new URL('../dist/', import.meta.url))
const origin = 'https://mantle.invalid'
const id = n => '12345678-0000-4000-8000-' + String(n).padStart(12, '0')
const owner = id(1), root = 'user:' + owner, hub = root + '/domain:research/project:hub'
const bot = {id: id(20), name: '学习教练', status: 'active', projects: [hub], runtime: {kind: 'native'}}
const workspaces = ['research', 'daily', 'learning'].map((key, idx) => {
  const scope_id = root + '/domain:' + key
  return {id: id(10 + idx), key, title: key, icon: key, idx, hidden: false, version: 1, settings: {}, scope_id,
    hub_id: scope_id + '/project:hub', group_id: null, bot_ids: [bot.id], created: [],
    bots: [{bot_id: bot.id, primary: !idx, pending: 0, running: 0, automations: 0}]}
})
const variant = {id: id(5), idea_id: id(4), parent_id: null, title: '降噪', slug: 'v1', status: 'running', code_refs: []}
const idea = {id: id(4), scope_id: hub, title: '声学', slug: 'audio', status: 'active', tags: [], variants: [variant]}
const book = {id: 'book', space_id: 'alpha', title: '教材', goal: 'research', status: 'done', version: 3}
const chapter = {id: 'chapter', book_id: 'book', idx: 0, version: 2, title: '归纳', status: 'final'}
const section = {id: 'sec', chapter_id: 'chapter', idx: 0, title: '一节', version: 1, revision: 1, review: 'ok',
  blocks: [{t: 'sum', text: '归纳已知事实'}]}
const full = process.argv[2] !== '--empty'
const answers = {
  '/v1/auth/session': {user_id: owner, csrf_token: 'fixture'}, '/v1/me': {username: 'fixture'},
  '/v1/workspaces/bootstrap': workspaces, '/v1/notifications': {items: []}, '/v1/bots': [bot], '/v1/duties': {},
  '/v1/scopes': {items: [{id: hub, kind: 'project', parent_id: root + '/domain:research', owner_kind: 'user',
    owner_id: owner, status: 'active', title: '声学研究'}], next_cursor: null},
  '/v1/daily/calendar': {events: [], marks: []}, '/v1/documents': {items: [], next_cursor: null},
  '/v1/research/ideas': full ? [idea] : [],
  '/v1/research/queue': {scope_id: hub, revision: 1, running: [], queued: [], recent: []},
  '/v1/learning/spaces': full ? [{id: 'alpha', title: '学习空间'}] : [],
  '/v1/learning/shelf': full ? [book] : [],
  '/v1/learning/graph': {nodes: [], links: [], suggestions: [], memberships: []},
  '/v1/learning/books/book': {book, chapters: [chapter]},
  '/v1/learning/chapters/chapter': {chapter, sections: [section]},
  '/v1/learning/chapters/chapter/changes': {sections: []},
}
const panels = {
  research: ['paper', 'notes', 'exprec', 'queue', 'kb', 'code', 'exp', 'base', 'draft', 'report', 'gpu', 'bots'],
  learning: ['shelf', 'book', 'exam', 'forge', 'kmap', 'lover', 'course', 'visuals', 'topics', 'lnote', 'review', 'cards'],
}
const types = {html: 'text/html; charset=utf-8', js: 'text/javascript', css: 'text/css'}
const found = new Set(), pressed = {}, errors = new Set()
const browser = await chromium.launch({executablePath: process.env.CHROME, headless: true})

async function open(ws, panel) {
  const page = await browser.newPage({viewport: {width: 1500, height: 950}, offline: true, serviceWorkers: 'block'})
  page.setDefaultTimeout(4000)
  page.on('pageerror', e => errors.add(`${ws}/${panel}: ${e.message}`))
  page.on('dialog', d => d.dismiss())
  await page.addInitScript(([ws, panel]) => {
    localStorage.setItem('mwb.lay13.research', JSON.stringify({name: '自定义', root: {t: 'grp', id: 'only', tabs: [panel], act: panel}}))
    window.said = []
    new MutationObserver(() => {
      const text = document.getElementById('toast')?.innerText
      if (text?.includes('原型')) window.said.push(text)
    }).observe(document, {childList: true, subtree: true, characterData: true})
  }, [ws, panel])
  await page.route('**/*', async route => {
    const url = new URL(route.request().url()), path = url.pathname
    if (url.origin !== origin) return route.abort()
    const asset = fulfillLearningAsset(route, dist)
    if (asset) return asset
    if (path.startsWith('/v1/')) return route.fulfill({json: answers[path] ?? []})
    const name = path === '/' ? 'index.html' : path.replace(/^\/studio\//, '')
    if (!existsSync(join(dist, name))) return route.fulfill({status: 404, body: ''})
    return route.fulfill({body: readFileSync(join(dist, name)), contentType: types[name.split('.').pop()] || 'application/octet-stream'})
  })
  await page.goto(origin + '/')
  await page.locator('#side').waitFor()
  await page.locator(`.gtab[data-pid="${panel}"]`).waitFor()
  await page.waitForTimeout(250)
  return page
}

async function sweep(ws, panel) {
  const seen = new Set()
  let page = await open(ws, panel)
  try {
    // A control may reveal others or lead away, so look again until nothing new appears.
    for (let round = 0; round < 90; round++) {
      if (!await page.locator(`.gtab[data-pid="${panel}"]`).count()) {
        await page.close()
        page = await open(ws, panel)
      }
      const done = await page.evaluate(seen => {
        const key = b => {
          const {act, msg, op, ...rest} = b.dataset
          return act ? act + '|' + (msg || op || '') : 'data|' + Object.keys(rest).join() + '|' + (Object.keys(rest).length ? '' : b.className)
        }
        const b = [...document.querySelectorAll('button, [data-act]')].find(b => b.offsetParent && !b.disabled && b.id !== 'undo' &&
          !b.closest('#toast') && !seen.includes(key(b)) && !['ws', 'theme', 'mOpen', 'closeTab', 'logout', 'side'].includes(b.dataset.act))
        if (!b) return null
        window.said.length = 0
        const label = (b.innerText || b.getAttribute('aria-label') || '').trim().slice(0, 24)
        b.click()
        return {key: key(b), label}
      }, [...seen])
      if (!done) break
      seen.add(done.key)
      await page.waitForTimeout(30)
      for (const text of await page.evaluate(() => window.said.splice(0))) found.add(`${ws}/${panel} [${done.key}] ${done.label}: ${text}`)
    }
    pressed[ws + '/' + panel] = [...seen]
  } finally { await page.close() }
}

// The settings pages and the learning sidebar carry their messages as attributes.
async function attributes() {
  const page = await open('research', 'paper')
  const scan = where => page.evaluate(() => [...document.querySelectorAll('[data-msg*="原型"]')].filter(b => b.offsetParent && !b.disabled)
    .map(b => b.dataset.msg)).then(list => list.forEach(m => found.add(where + ': ' + m)))
  // The detector itself must notice a prototype message.
  await page.evaluate(() => {
    document.getElementById('top').insertAdjacentHTML('beforeend', '<button data-act="toast" data-msg="原型：对照" id="control">x</button>')
    document.getElementById('control').click()
  })
  await page.waitForTimeout(50)
  // The message is seen again whenever the page changes while it shows, for example still loading.
  assert.deepEqual([...new Set(await page.evaluate(() => window.said.splice(0)))], ['原型：对照'], 'detector works')
  await page.evaluate(() => document.getElementById('control')?.remove())
  await page.locator('#side [data-act="ws"][data-ws="learning"]').first().evaluate(b => b.click())
  await page.waitForTimeout(400)
  await scan('learning')
  await page.locator('#side .mlinks2 [data-s="account"]').click()
  for (const ws of ['all', 'research', 'learning', 'daily']) {
    await page.locator(`#mgmt [data-act="mWs"][data-w="${ws}"]`).click()
    for (const s of await page.$$eval('#mgmt .mgnav [data-s]', list => list.map(b => b.dataset.s))) {
      await page.locator(`#mgmt .mgnav [data-s="${s}"]`).click()
      await page.waitForTimeout(120)
      await scan(`settings/${ws}/${s}`)
    }
  }
  await page.close()
}

try {
  const jobs = Object.entries(panels).flatMap(([ws, list]) => list.map(p => [ws, p]))
  await Promise.all([attributes(), ...Array.from({length: 4}, async () => {
    for (let job; (job = jobs.shift());) await sweep(...job)
  })])
  if (process.env.VERBOSE) console.log(JSON.stringify(pressed), [...found], [...errors])
  assert.deepEqual([...found].sort(), [], 'controls that still answer with a prototype message')
} finally { await browser.close() }
