// Listening to a section, chapter and blackboard lesson, with a recorded browser voice.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  const page = await browser.newPage({ offline: true, serviceWorkers: 'block', viewport: { width: 1580, height: 950 } })
  page.setDefaultTimeout(5000)
  const errors = [], writes = [], raw = '<img src=x onerror="throw Error(1)">'
  page.on('pageerror', err => { errors.push(err.message); console.error(err.stack) })
  page.on('dialog', d => d.accept())
  // The voice ends each line when the test says so; the last lines are kept for the checks.
  await page.addInitScript(() => {
    window.said = []; window.hold = false
    class U { constructor(text) { this.text = text } }
    const voice = {
      current: null, getVoices: () => [{ name: 'Test 中文', lang: 'zh-CN' }, { name: 'English', lang: 'en-US' }],
      speak(u) { said.push({ text: u.text, rate: u.rate, voice: u.voice?.name || '' }); voice.current = u
        setTimeout(() => { u.onstart?.(); if (!hold) voice.end() }, 5) },
      end() { const u = voice.current; voice.current = null; u?.onend?.() }, cancel() { voice.current = null },
    }
    Object.defineProperty(window, 'speechSynthesis', { value: voice })
    window.SpeechSynthesisUtterance = U
  })
  const cite = { kind: 'unsourced' }
  const book = { id: 'book', space_id: 'space', status: 'done', title: '教材', goal: 'research', desc: '' }
  const chapter = { id: 'ch', idx: 0, title: '第一章', book_id: 'book', version: 3, status: 'final' }
  const section = (n, blocks) => ({ id: 'sec' + n, chapter_id: 'ch', idx: n - 1, title: '小节' + n, version: 2, revision: 2, review: 'ok', read_at: null, blocks })
  const sections = [
    section(1, [{ t: 'p', s: [{ text: '先看√n。', sid: 's_aa', cite }, { text: '再看[[00000000-0000-4000-8000-000000000001|二分]] → 完。' + raw, sid: 's_ab', cite }] }, { t: 'sum', text: '一句话' }]),
    section(2, [{ t: 'list', items: ['甲', '乙'] }]),
  ]
  const bot = { id: 'coach', slug: 'coach', name: '学习教练', status: 'active', runtime: { kind: 'native' }, projects: ['learning'] }
  const lesson = { id: 'lesson1', section_id: 'sec1', title: '压扁' + raw, version: 1, beats: [
    [0, .01, '第一拍' + raw, [['t', 40, 60, raw], ['g', 40, 100, 2, 2, 20], ['k', 40, 200, [1, 'two']]]],
    [1, .01, '第二拍', [['f', 0, 1, 1, 'hi'], ['a', 0, 0, 50, 50], ['b', 5, 5, 80, 30, '页']]],
  ] }
  let lessons = [], polls = 0
  const data = {
    '/v1/auth/session': { user_id: 'owner', csrf_token: 'fixture' }, '/v1/me': { username: 'fixture' }, '/v1/daily/calendar': { events: [], marks: [] },
    '/v1/workspaces/bootstrap': ['research', 'daily', 'learning'].map(key => ({ key, bot_ids: key === 'learning' ? ['coach'] : [], scope_id: key, hub_id: key })),
    '/v1/duties': {}, '/v1/bots': [bot], '/v1/learning/spaces': [{ id: 'space', title: '学习空间' }],
    '/v1/learning/graph': { nodes: [], links: [], memberships: [], suggestions: [] }, '/v1/learning/shelf': [book],
    '/v1/learning/books/book': { book, chapters: [chapter] }, '/v1/learning/chapters/ch': { chapter, sections },
    '/v1/learning/chapters/ch/changes': { sections: [] },
  }
  const files = { '/': 'index.html', '/studio/app.css': 'app.css', '/studio/app.js': 'app.js' }
  await page.route('**/*', async route => {
    const req = route.request(), { origin, pathname: path } = new URL(req.url())
    if (origin !== 'https://mantle.invalid') return route.abort()
    const asset = fulfillLearningAsset(route)
    if (asset) return asset
    if (files[path]) return route.fulfill({ body: readFileSync(new URL('../dist/' + files[path], import.meta.url)),
      contentType: path === '/' ? 'text/html; charset=utf-8' : path.endsWith('css') ? 'text/css' : 'application/javascript' })
    if (path === '/studio/boot.js') return route.fulfill({ body: '', contentType: 'application/javascript' })
    if (path === '/v1/learning/sections/sec1/lessons') return route.fulfill({ json: lessons })
    const task = { id: 'task1', duty: 'learning.voice', status: 'queued', bot_id: 'coach', subject: { section_id: 'sec1' } }
    if (path === '/v1/duties/tasks/task1') { polls++; lessons = [lesson]; return route.fulfill({ json: { ...task, status: 'done' } }) }
    if (req.method() === 'GET' || path === '/v1/workspaces/bootstrap') return route.fulfill({ json: data[path] ?? [] })
    writes.push({ method: req.method(), path, body: req.postDataJSON() })
    if (req.method() === 'DELETE') { lessons = []; return route.fulfill({ status: 204, body: '' }) }
    if (path === '/v1/duties/tasks') return route.fulfill({ status: 201, json: task })
    return route.fulfill({ json: { bot_id: 'coach' } })
  })
  await page.goto('https://mantle.invalid/')
  await page.locator('[data-act=ws][data-ws=learning]').first().click()
  await page.locator('[data-act=bkOpen], [data-book-id], .bkc').first().click()
  const reader = page.locator('[data-live-book]')
  const one = reader.locator('[data-listen=section][data-i="0"]'), said = () => page.evaluate(() => said.map(x => x.text))
  await one.waitFor()

  // One section: title, both sentences as readings, the summary; the sentence being read is marked.
  await page.evaluate(() => { hold = true })
  await one.click()
  await reader.getByRole('button', { name: '停止', exact: true }).waitFor()
  await page.waitForFunction(() => said.length === 1); await page.evaluate(() => speechSynthesis.end())
  await page.waitForFunction(() => said.length === 2)
  assert.equal(await reader.locator('.speaking').textContent(), '先看√n。')
  await page.evaluate(() => { hold = false; speechSynthesis.end() })
  await reader.locator('[data-listen=section][aria-pressed=true]').waitFor({ state: 'detached' })
  assert.deepEqual((await said()).slice(0, 2), ['小节1', '先看根号 n。'])
  assert.match((await said()).join(''), /再看二分 ，然后\s+完。/)
  assert.equal((await said()).at(-1), '一句话')
  assert.equal(await reader.locator('.speaking').count(), 0)

  // A whole chapter runs on into the next section, and stops on request.
  await page.evaluate(() => { said.length = 0; hold = true })
  await reader.locator('[data-listen=chapter]').click()
  for (let i = 0; i < 20 && !(await said()).some(x => x.startsWith('甲')); i++) {
    await page.evaluate(() => speechSynthesis.end()); await page.waitForTimeout(30)
  }
  assert.ok((await said()).includes('小节2'))
  await reader.getByRole('button', { name: '停止朗读' }).click()
  const count = (await said()).length
  await page.evaluate(() => speechSynthesis.end())
  await page.waitForTimeout(80)
  assert.equal((await said()).length, count)

  // Settings are kept on this device and used by the next reading.
  await page.locator('[data-act=lVoice]').first().click()
  const voice = page.locator('#lvoice')
  assert.equal(await voice.getByText('¥').count(), 0)
  await voice.locator('[name=name]').selectOption('Test 中文')
  await voice.locator('[name=rate]').fill('1.4')
  await voice.locator('[data-voice=try]').click()
  await page.waitForFunction(() => said.at(-1).voice === 'Test 中文' && said.at(-1).rate === 1.4)
  assert.deepEqual(await page.evaluate(() => JSON.parse(localStorage.getItem('mantle.voice'))), { rate: 1.4, name: 'Test 中文', steps: true })
  await page.keyboard.press('Escape')
  assert.equal(await voice.count(), 0)

  // No lesson yet: choosing a bot assigns the duty, asks once and shows the result.
  await page.evaluate(() => { hold = false })
  await reader.locator('[data-listen=board][data-i="0"]').click()
  const board = page.locator('#lboard')
  await board.getByText('这一节还没有板书').waitFor()
  await board.locator('[name=bot]').selectOption('coach')
  await board.locator('[name=ask]').fill('重点讲树高')
  await board.getByRole('button', { name: '生成板书' }).click()
  await board.locator('.blackboard svg').waitFor({ timeout: 8000 })
  assert.deepEqual(writes, [
    { method: 'PUT', path: '/v1/duties/assignments/learning.voice', body: { bot_id: 'coach' } },
    { method: 'POST', path: '/v1/duties/tasks', body: { duty: 'learning.voice', target_id: 'sec1', instruction: '重点讲树高' } },
  ])
  assert.equal(polls, 1)
  assert.equal(await board.locator('img').count(), 0)
  assert.equal(await board.locator('.blackboard rect').count(), 6)
  assert.match(await board.locator('.blackboard').textContent(), /<img src=x/)
  await board.locator('[data-board=play]').click()
  await board.getByText('2/2 拍').waitFor()
  await board.getByRole('button', { name: '播放' }).waitFor()
  assert.equal((await said()).at(-1), '第二拍')
  assert.equal(await board.locator('.blackboard rect').count(), 8)
  await board.locator('[data-board=back]').click()
  await board.getByText('1/2 拍').waitFor()
  await board.locator('[data-board=delete]').click()
  await board.getByText('这一节还没有板书').waitFor()
  assert.equal(writes.at(-1).path, '/v1/learning/lessons/lesson1')
  await page.keyboard.press('Escape')
  assert.equal(await board.count(), 0)
  assert.deepEqual(errors, [])
  console.log('Listening and board lesson browser checks passed')
} finally { await browser.close() }
