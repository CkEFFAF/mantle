// The review council on learning content (0018 §7): a section, a visual and a draft question, each in its own window.
import { fulfillLearningAsset } from './learning-asset.mjs'
import { acceptAsks } from './asks.mjs'
import assert from 'node:assert/strict'
import { existsSync, mkdirSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000655'
const me = id(1), scope = `user:${me}/domain:learning/project:hub`, at = n => new Date(Date.now() - n * 1000).toISOString()
const bots = [['讲解员', 'native'], ['Claude', 'acp'], ['停用的', 'native']].map(([name, kind], i) => ({ name, id: id(i + 10), slug: 'bot' + i, status: i === 2 ? 'paused' : 'active', role: 'learning', version: 1, instructions: '职责',
  projects: [], runtime: kind === 'acp' ? { kind, agent: 'claude', device_id: id(60) } : { kind }, model_profiles: {}, allowed_devices: [], home_device: null }))
const space = { id: 'alpha', title: '排序', kind: 'research' }, book = { id: 'book', title: '排序入门', space_id: 'alpha', status: 'done', goal: 'research', desc: '教材' }
const chapter = { id: 'ch', book_id: 'book', idx: 0, title: '冒泡', version: 1, status: 'draft', node_ids: [] }
const section = { id: id(70), chapter_id: 'ch', title: '一趟比较', idx: 0, revision: 2, version: 5, authors: [], read_at: null, review: 'pending', feedback: '', blocks: [{ t: 'p', s: [{ sid: 's_a', text: '相邻的两个比较。', cite: { kind: 'unsourced' } }] }] }
const visual = { id: id(71), space_id: 'alpha', key: 'one', title: '一趟冒泡', kind: 'flow', version: 3, status: 'candidate', executor: '图解师', origin: 'agent', reject_reason: '', node_ids: [],
  spec: { renderer: '1', components: [{ id: 'x', type: 'box', text: 'box' }], steps: [{ say: '先看左边' }] }, explanation: { what: '讲一趟', legend: [['q', 'q']], steps: ['比较'], myths: ['a', 'b'], remember: '大的往后走', quiz: { q: 'q', a: 'a' } } }
const question = { id: id(72), book_id: 'book', chapter_idx: 0, node_id: null, type: 'single', status: 'draft', version: 1, body: { q: '比较哪两个？', options: ['相邻的', '两头的'] }, answer: { index: 0 }, explain: '只看邻居', hints: ['看旁边'] }
const filler = '说明一段。\n\n'.repeat(40)
const contents = {
  learning_section: { id: section.id, title: section.title, version: 2, text: `# 一趟比较\n\n相邻的两个比较。\n\n> 第 1 句：没有出处\n\n${filler}**小结**\n大的往后走 <img src=x onerror=alert(1)>` },
  learning_visual: { id: visual.id, title: visual.title, version: 3, text: '# 一趟冒泡\n\n## 要记住的\n\n大的往后走\n\n## 画面数据\n\n```json\n{"id": "x", "type": "box", "text": "box"}\n```', figure: { id: visual.id, title: visual.title, spec: visual.spec, explanation: visual.explanation } },
  learning_question: { id: question.id, title: question.body.q, version: 1, text: '# 单选题\n\n**单选** 比较哪两个？\n\n- A. 相邻的\n- B. 两头的\n\n## 标准答案\n\nA. 相邻的' },
}
let serial = 800, councils = {}, notices = [], writer = bots[0].id, gone = false, redo = null
const convene = body => councils[body.kind] = { id: id(serial++), kind: body.kind, scope, subject_id: body.subject_id, subject_version: body.version, current: true, title: contents[body.kind].title, note: body.note, status: 'planning', plan_failed: false, version: 1, created_at: at(0), updated_at: at(1), seats: [], adopted: 0, writer }
const opinion = (index, kind, quote, suggestion) => { const start = contents[kind].text.indexOf(quote); assert.ok(start >= 0); return { index, quote, start, end: start + quote.length, problem: '说得不准', suggestion, importance: 3, place: index } }
const fixtures = { '/v1/auth/session': { user_id: me, csrf_token: 'fixture' }, '/v1/me': { username: 'alice' }, '/v1/bots': bots, '/v1/scopes': { items: [], next_cursor: null }, '/v1/daily/calendar': { events: [], marks: [] }, '/v1/duties': { 'learning.questions': bots[0].id },
  '/v1/workspaces/bootstrap': ['research', 'daily', 'learning'].map((key, idx) => ({ id: id(20 + idx), key, title: key, icon: key, scope_id: `user:${me}/domain:${key}`, hub_id: `user:${me}/domain:${key}/project:hub`, idx, hidden: false, version: 1, settings: {}, group_id: null, bot_ids: [], bots: [] })), '/v1/learning/shelf': [book], '/v1/learning/books/book': { book, chapters: [chapter] },
  '/v1/learning/chapters/ch': { chapter, sections: [section] }, '/v1/learning/chapters/ch/changes': { sections: [{ section_id: section.id, section_revision: 2, edits: [], additions: [] }] },
  '/v1/learning/spaces': [space], '/v1/learning/graph': { nodes: [], memberships: [], links: [], suggestions: [] } }
const origin = 'https://mantle.invalid', dist = new URL('../dist/', import.meta.url), shots = process.env.SHOTS
if (shots) mkdirSync(shots, { recursive: true })
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  const page = await (await browser.newContext({ serviceWorkers: 'block', viewport: { width: 1500, height: 900 } })).newPage()
  page.setDefaultTimeout(8000)
  const errors = [], writes = []
  page.on('pageerror', error => { errors.push(error.message); console.error(error.stack) })
  page.on('dialog', dialog => dialog.accept()); await acceptAsks(page)
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname, verb = request.method()
    if (url.origin !== origin) return route.abort()
    const asset = fulfillLearningAsset(route)
    if (asset) return asset
    const file = path === '/' ? 'index.html' : path.startsWith('/studio/') ? path.slice(8) : ''
    if (file && existsSync(new URL(file, dist))) return route.fulfill({ body: readFileSync(new URL(file, dist)), contentType: file.endsWith('.html') ? 'text/html; charset=utf-8' : file.endsWith('.css') ? 'text/css' : 'application/javascript' })
    const reply = (json, status = 200) => route.fulfill({ json, status }), body = request.postDataJSON(), q = url.searchParams
    if (path === '/v1/workspaces/bootstrap') return reply(fixtures[path])
    if (path === '/v1/notifications') return reply({ items: notices })
    if (path === '/v1/notifications/read') { notices = []; return reply({}) }
    if (path === '/v1/learning/visuals') return reply(visual.status === 'rejected' ? [] : [visual])
    if (path === '/v1/learning/questions') return reply(q.get('status') === 'draft' && question.status === 'draft' ? [question] : [])
    if (path === '/v1/reviews/content') {
      const { id: key, ...content } = contents[q.get('kind')]
      assert.deepEqual([q.get('scope'), q.get('subject_id')], [scope, key])
      return gone ? reply({ error: { code: 'state_conflict' } }, 409) : reply({ author: bots[0].id, figure: null, place: q.get('kind') === 'learning_section' ? { book_id: 'book', space_id: 'alpha', chapter: 0 } : null, ...content })
    }
    if (verb !== 'GET') writes.push({ verb, path, body })
    const [, , kind, key, part] = path.split('/')
    if (kind === 'reviews') {
      if (!key) return verb === 'GET' ? reply({ council: councils[q.get('kind')] || null, redo, lenses: [] }) : reply(Object.assign(convene(body), body.changes_only ? { status: 'ready', changes_only: true, seats: [{ id: id(860), lens: '说法准不准', looks_at: '结论', why: '', bot_id: bots[1].id, status: null, started_at: null, ended_at: null, opinions: [] }] } : {}), 201)
      const council = Object.values(councils).find(c => c.id === key)
      if (part === 'stop') Object.assign(council, { status: 'stopped', version: council.version + 1 })
      if (part === 'start') Object.assign(council, { status: 'reviewing', version: council.version + 1, seats: body.seats.map((s, i) => ({ ...s, id: id(900 + i), status: 'running', started_at: at(65), ended_at: null, opinions: [] })) })
      if (part === 'resend') return reply({ ...council, redo: 'making' })
      if (part === 'adopt') Object.assign(council, { status: 'adopted', adopted: body.picks.length + body.own.length })
      return reply(council)
    }
    return verb === 'GET' ? reply(fixtures[path] ?? []) : reply({}, 202)
  })
  await page.addInitScript(() => {
    if (window !== window.top) return
    window.WebSocket = class { constructor() { this.readyState = 0 } send() {} close() {} }
    localStorage.setItem('mwb.lay13.learning', JSON.stringify({ name: '自定义', root: { t: 'split', id: 'split', dir: 'row', r: 0.5, a: { t: 'grp', id: 'reader', tabs: ['shelf', 'book'], act: 'shelf' }, b: { t: 'grp', id: 'vis', tabs: ['visuals', 'exam'], act: 'visuals' } } }))
    localStorage.setItem('mwb.asst', 'false')
  })
  const shot = async name => shots && page.screenshot({ path: `${shots}/learning-council-${name}.png` })
  const win = name => page.getByRole('dialog', { name: '审议' + name, exact: true }), hall = page.getByRole('complementary', { name: '审议院' })
  // From the first look to opinions: any active Bot may be asked.
  async function review(kind, quote, suggestion) {
    await hall.getByText('正在读这份内容，想该从哪些角度看').waitFor()
    assert.deepEqual(writes.at(-1).body, { kind, scope, subject_id: contents[kind].id, version: contents[kind].version, note: '' })
    assert.deepEqual((await hall.locator('.rvwho button span:last-child').allInnerTexts()).map(x => x.split(' ')[0]), ['讲解员', 'Claude'])
    const council = councils[kind]
    Object.assign(council, { status: 'ready', version: 2, seats: [{ id: id(850), lens: '说法准不准', looks_at: '结论', why: '', bot_id: bots[1].id, status: null, started_at: null, ended_at: null, opinions: [] }] })
    await hall.getByRole('button', { name: '开始审议', exact: true }).click()
    await hall.getByRole('button', { name: '停止' }).waitFor()
    Object.assign(council.seats[0], { status: 'done', ended_at: at(0), opinions: [opinion(0, kind, quote, suggestion)] })
    Object.assign(council, { status: 'done', version: council.version + 1 })
    await hall.locator('.rvo').waitFor()
    await hall.locator('.rvo blockquote').click()
    const seen = await page.waitForFunction(() => { const [r] = CSS.highlights.get('rv-on') || [], v = document.querySelector('.kbwin .kbwb').getBoundingClientRect(), t = r?.getBoundingClientRect(); return t && t.top >= v.top && t.bottom <= v.bottom && r.toString() })
    return seen.jsonValue()
  }
  await page.goto(origin + '/#learning/visuals')

  // A section: the button stands in its heading while the chapter is a draft.
  await page.locator('.shelf [data-id="book"]').click()
  await page.locator('.bsh').getByRole('button', { name: '审议院' }).click()
  assert.equal(await review('learning_section', '大的往后走', '写成“大的换到后面”'), '大的往后走')
  assert.equal(await win('讲义').locator('.kbmd img').count(), 0)
  await hall.locator('.rvo input').check()
  assert.match(await hall.locator('.rvf').innerText(), /勾选的会发给讲解员，改好后通知你，在原文里逐段看，留不留由你定。/)
  await shot('section')
  // The text changed while the window was closed: old opinions stay readable, the new version can be asked about.
  await win('讲义').getByRole('button', { name: '关闭' }).click()
  assert.equal(await hall.count(), 0)
  contents.learning_section.version = 3; councils.learning_section.current = false
  await page.locator('.bsh').getByRole('button', { name: '审议院' }).click()
  await hall.getByText('这些意见针对上一版，不能直接采纳。').waitFor()
  assert.equal(await hall.locator('.rvo input').isDisabled(), true)
  await hall.getByRole('button', { name: '审现在这一版' }).click()
  await review('learning_section', '相邻的两个比较。', '说明从哪一头开始')
  // Nobody to change it: said before anything is sent.
  councils.learning_section.writer = null; councils.learning_section.status = 'reviewing'
  await hall.getByRole('button', { name: '加一条自己的' }).click()
  await hall.getByLabel('我的意见', { exact: true }).fill('举个例子')
  councils.learning_section.writer = bots[1].id; councils.learning_section.status = 'done'
  await hall.locator('.rvo input').check()
  await page.setViewportSize({ width: 390, height: 800 })
  assert.deepEqual(await win('讲义').evaluate(el => [el.offsetWidth, ...['.kbwb', '.rvb', '.rvf'].map(x => { const n = el.querySelector(x); return n.scrollWidth <= n.clientWidth && n.clientHeight > 40 })]), [390, true, true, true])
  await shot('phone')
  await page.setViewportSize({ width: 1500, height: 900 })
  await hall.getByRole('button', { name: '采纳 2 条，退回修改' }).click()
  await win('讲义').waitFor({ state: 'hidden' })
  assert.deepEqual(writes.at(-1).body.picks, [{ seat_id: id(900), index: 0 }])
  assert.deepEqual(writes.at(-1).body.own, ['举个例子'])

  // Viewpoints proposed for older words are dropped without asking.
  Object.assign(convene({ kind: 'learning_section', subject_id: section.id, version: 3, note: '看例子' }), { current: false, status: 'ready' })
  contents.learning_section.version = 4
  await page.locator('.bsh').getByRole('button', { name: '审议院' }).click()
  await hall.getByText('正在读这份内容，想该从哪些角度看').waitFor()
  assert.deepEqual(writes.slice(-2).map(w => w.path.split('/').at(-1)), ['stop', 'reviews'])
  assert.deepEqual([writes.at(-1).body.version, writes.at(-1).body.note], [4, '看例子'])
  await page.keyboard.press('Escape')

  // A visual plays above its words. Once sent back it leaves the gallery.
  await page.locator('[data-vis-id] [data-vis="preview"]').click()
  await page.locator('[data-vis="council"]').click()
  await win('图解').locator('.kbfig').waitFor()
  await win('图解').frameLocator('.kbfig').getByText('先看左边').first().waitFor()
  assert.equal(await review('learning_visual', '"text": "box"', '写成数字'), '"text": "box"')
  await shot('visual')
  await hall.locator('.rvo input').check()
  visual.status = 'rejected'
  await hall.getByRole('button', { name: '采纳 1 条，退回修改' }).click()
  await page.getByText('已采纳 1 条，退回给讲解员修改').first().waitFor()
  await page.locator('[data-vis-id]').waitFor({ state: 'hidden' })

  // A draft question, with its answer, from the exam centre.
  await page.goto(origin + '/#learning/exam')
  await page.locator('[data-exam="bank"]').click()
  await page.locator('[data-exam-draft] summary').click()
  await page.locator('[data-exam-council]').click()
  await review('learning_question', 'B. 两头的', '换一个更像的错项')
  await shot('question')
  await hall.locator('.rvo input').check()
  await hall.getByRole('button', { name: '采纳 1 条，退回修改' }).click()
  await page.locator('[data-exam-draft]').waitFor({ state: 'hidden' })

  // The notice leads back here too, also from another workspace. What is decided says so.
  convene({ kind: 'learning_question', subject_id: question.id, version: 1, note: '' })
  const ask = async () => {
    notices = [{ id: id(serial++), kind: 'review.done', title: 'Review finished', body: '', priority: 'normal', source: { review_id: councils.learning_question.id }, read_at: null, delivered: { in_app: true }, created_at: at(1), updated_at: at(1) }]
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
    if (!await page.locator('#xmWin').isVisible()) { await page.locator('.xm-face').click(); await page.locator('#xm [data-w="note"]').click() }
    await page.locator('#xmWin').getByRole('button', { name: '看意见' }).click()
  }
  await page.goto(origin + '/#research/papers')
  await ask()
  await win('题目').locator('.kbmd').getByText('标准答案').waitFor()
  await page.keyboard.press('Escape')
  gone = true
  await ask()
  await win('题目').getByText('这份题目已经处理过或不在了，不用再审。').waitFor()
  gone = false
  await page.keyboard.press('Escape')

  // It came back changed: the notice leads to what became of each opinion, before anyone reads it again.
  const notify = async (kind, button) => {
    notices = [{ id: id(serial++), kind, title: 'x', body: '', priority: 'normal', source: { review_id: councils.learning_section.id }, read_at: null, delivered: { in_app: true }, created_at: at(1), updated_at: at(1) }]
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
    if (!await page.locator('#xmWin').isVisible()) {
      if (!await page.locator('#xm [data-w="note"]').isVisible()) await page.locator('.xm-face').click()
      await page.locator('#xm [data-w="note"]').click()
    }
    await page.locator('#xmWin').getByRole('button', { name: button }).click()
  }
  Object.assign(convene({ kind: 'learning_section', subject_id: section.id, version: 4, note: '' }), { status: 'adopted', adopted: 3, current: false, redo: 'done', redone: section.id })
  const row = (state, asked, before, after, lens = '说法准不准') => ({ bot_id: lens ? bots[1].id : null, lens, asked, state, before, after })
  redo = { council_id: councils.learning_section.id, suggested: true, changes: 2, more: 0, others: [{ before: '原来的一句。', after: '' }],
    adopted: [row('changed', '写成“大的换到后面”', '大的往后走', '大的换到后面 <img src=x onerror=alert(1)>'), row('same', '说明从哪一头开始', '相邻的两个比较。', ''), row('own', '举个例子', '', '', '')] }
  await notify('review.redone', '看改动')
  await hall.getByText('上次采纳的 3 条，改了没有').waitFor()
  assert.deepEqual(await hall.locator('.rvl').allInnerTexts(), ['原句改了', '这里没动', '没有对应的原句'])
  assert.match(await hall.locator('.rvtell').innerText(), /先按全部留下来比/)
  await hall.getByText('没有点名却改了的 1 处').waitFor()
  assert.equal(await hall.locator('img').count(), 0)
  assert.equal(await hall.getByRole('button', { name: '只审改动' }).count(), 0)
  assert.equal(writes.filter(w => w.path === '/v1/reviews' && w.body.version === 4 && !w.body.note).length, 0)
  await hall.locator('[data-key="a1"]').click()
  assert.equal(await page.evaluate(() => [...CSS.highlights.get('rv-on')].map(String).join()), '相邻的两个比较。')
  await shot('versus')
  // Undecided suggestions are decided in the text itself, from any workspace.
  await hall.getByRole('button', { name: '去原文决定' }).click()
  await page.locator('.bsh').getByRole('button', { name: '审议院' }).waitFor()
  assert.equal(await win('讲义').count(), 0)

  // Kept: only the changes are read, by the Bot that asked for them.
  redo.suggested = false
  await page.locator('.bsh').getByRole('button', { name: '审议院' }).click()
  await hall.getByText('有 1 条指的地方完全没动。').waitFor()
  await page.setViewportSize({ width: 390, height: 800 })
  assert.deepEqual(await win('讲义').evaluate(el => ['.kbwb', '.rvb', '.rvf'].map(x => { const n = el.querySelector(x); return n.scrollWidth <= n.clientWidth && n.clientHeight > 40 })), [true, true, true])
  await shot('versus-phone')
  await page.setViewportSize({ width: 1500, height: 900 })
  await hall.getByRole('button', { name: '只审改动', exact: true }).click()
  await hall.getByRole('heading', { name: '只审改动' }).waitFor()
  assert.deepEqual(writes.at(-1).body, { kind: 'learning_section', scope, subject_id: section.id, version: 4, note: '', changes_only: true })
  assert.equal(await hall.getByLabel('视角', { exact: true }).inputValue(), '说法准不准')
  await shot('changes')
  await hall.getByRole('button', { name: '看上次的意见改了没有' }).click()
  await hall.getByRole('button', { name: '看这次的意见' }).click()
  await hall.getByRole('button', { name: '开始审议', exact: true }).click()
  await hall.getByRole('button', { name: '停止' }).waitFor()
  Object.assign(councils.learning_section.seats[0], { status: 'done', ended_at: at(0) })
  Object.assign(councils.learning_section, { status: 'done', version: 9 })
  await hall.getByText('审完了：要求都做到了，改动也没有带来新问题。').waitFor()
  await page.keyboard.press('Escape')

  // The Bot could not do it: one click asks again in the same words.
  await notify('review.redo_failed', '再退一次')
  await page.getByText('又退回去了，改好会通知你').first().waitFor()
  assert.equal(writes.at(-1).path, `/v1/reviews/${councils.learning_section.id}/resend`)
  assert.deepEqual(errors, [])
  console.log('learning council: ok')
} finally { await browser.close() }
