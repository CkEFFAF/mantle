// Paper reader in the packaged shell: list, body, formulas, comments, key points and background work.
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
const origin = 'https://mantle.invalid', dist = new URL('../dist/', import.meta.url)
const type = { html: 'text/html; charset=utf-8', css: 'text/css', js: 'application/javascript', woff2: 'font/woff2' }
const csp = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; " +
  "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'"
const id = n => n.toString(16).padStart(8, '0') + '-0000-4000-8000-000000000000'
const user = id(1), bot = id(9), now = '2026-12-22T00:00:00Z'
const evil = '<img src=x onerror="window.hacked=1">'
const paper = (n, title, more = {}) => ({ id: id(n), title, authors: ['Ada Example'], venue: '', year: 2026,
  arxiv_id: '2601.0000' + n, doi: null, entry_id: null, scope_id: null, page_count: 3, parse_status: 'ready',
  parse_stage: 'save', parse_progress: 1, parse_error: null, parse_attempts: [{ route: 'pdf_layout', result: 'ok', skipped_pages: [3, 7] }], parser: 'latex', structure_version: 1,
  assist: {}, reading_status: 'unread', version: 1, created_at: now, updated_at: now, ...more })
const row = p => ({ ...p, progress: 0, read_at: null, keys: 0, proposed: 1, comments: 0, figure: p.structure_version ? id(71) : null })
const block = (seq, kind, anchor, text, more = {}) => ({ seq, kind, anchor, text, section_no: '', level: 0, latex: null,
  page: 1, number: null, caption: '', cells: null, media_id: null, confidence: 1, translation: null, ...more })
const papers = [paper(2, 'Small Paper ' + evil), paper(3, 'Waiting Paper', { parse_status: 'parsing',
  parse_stage: 'extract', parse_progress: .4, structure_version: 0 })]
const blocks = [
  block(0, 'heading', 's-1', 'Method', { section_no: '1', level: 1 }),
  block(1, 'para', 's-1.p1', 'We minimise $x^2$ as in Eq. (1) ' + evil, { translation: '我们最小化 $x^2$ 和 $p_{\\theta}$。' + evil }),
  block(2, 'equation', 'eq-1', '', { latex: 'E = mc^2', number: '1', media_id: id(70) }),
  block(3, 'para', 's-1.p2', 'A second paragraph nobody has translated.'),
]
const mark = (n, kind, more) => ({ id: id(n), paper_id: id(2), anchor: 's-1.p1', kind, start: 0, end: 11, quote: 'We minimise',
  category: null, summary: '', body: '', status: 'active', created_by: { kind: 'user', id: user }, orphaned: false,
  version: 1, created_at: now, updated_at: now, replies: [], ...more })
const marks = [mark(20, 'key', { category: 'method', summary: '最小化平方', status: 'proposed', created_by: { kind: 'bot', name: '论文解析员' } })]
const json = {
  '/v1/auth/session': { user_id: user, csrf_token: 'fixture' }, '/v1/me': { username: 'fixture' },
  '/v1/daily/calendar': { events: [], marks: [] }, '/v1/scopes': { items: [], next_cursor: null }, '/v1/duties': {},
  '/v1/bots': [{ id: bot, name: '论文解析员', slug: 'paper-reader', status: 'active', projects: ['user:' + user + '/domain:research'] }],
  '/v1/workspaces/bootstrap': ['research', 'learning', 'daily'].map(key => ({ key, bot_ids: key === 'research' ? [bot] : [],
    bots: key === 'research' ? [{ bot_id: bot, primary: true }] : [], scope_id: 'user:' + user + '/domain:' + key, hub_id: key })),
}

try {
  const page = await browser.newPage({ offline: true, serviceWorkers: 'block', viewport: { width: 1600, height: 1000 } })
  page.setDefaultTimeout(6500)
  const errors = [], sent = []
  let down = false, keyed = false, firstPage = true, cut = ''
  page.on('pageerror', e => errors.push(e.message))
  // A browser add-on that puts its own button over any selection.
  await page.addInitScript(() => document.addEventListener('mouseup', () => {
    window.addon = (window.addon || 0) + 1
    document.documentElement.append(document.createElement('addon-bar'))
  }))
  const thread = id(80), talk = []
  const say = (author_kind, text) => { talk.push({ id: id(81 + talk.length), author_kind, status: 'complete', content: [{ type: 'text', text }] }); return talk.at(-1) }
  await page.route('**/*', async route => {
    const r = route.request(), url = new URL(r.url()), path = url.pathname
    if (url.origin !== origin) return route.abort()
    if (path.startsWith('/studio/')) {
      const name = path.slice(8) || 'index.html', file = new URL(name, dist)
      if (!existsSync(file)) return route.fulfill({ status: 404, body: '' })
      return route.fulfill({ body: readFileSync(file), contentType: type[name.split('.').pop()],
        headers: name === 'index.html' ? { 'Content-Security-Policy': csp } : {} })
    }
    if (path.startsWith('/v1/conversations/' + thread)) {
      if (r.method() === 'GET') return route.fulfill({ json: talk })
      sent.push([r.method(), path, r.postDataJSON()])
      if (path.endsWith('/keep')) return route.fulfill({ json: {} })
      const m = say('user', r.postDataJSON().content[0].text)
      say('bot', '再看 s-1.p2。')
      return route.fulfill({ status: 201, json: m })
    }
    if (!path.startsWith('/v1/papers')) return route.fulfill({ json: json[path] ?? [] })
    if (down) return route.fulfill({ status: 503, json: { error: { code: 'unavailable' } } })
    const rest = path.slice('/v1/papers'.length), body = r.postDataJSON?.()
    if (r.method() !== 'GET') sent.push([r.method(), rest, body])
    if (rest === '') return route.fulfill({ json: papers.map(row) })
    if (rest === '/formula-key') { if (r.method() === 'PUT') { if (body.key === 'bad') return route.fulfill({ status: 422, json: {} }); keyed = !!body.key } return route.fulfill({ json: { configured: keyed } }) }
    if (rest === '/notes') return route.fulfill({ json: [2, 3].map(n => mark(n + 40, 'comment',
      { paper_id: id(n), paper_title: '同名论文', body: '来自论文' + n })) })
    if (!rest.startsWith('/' + id(2))) return route.fulfill({ status: 404, json: { error: { code: 'not_found' } } })
    const sub = rest.slice(37)
    if (sub === '') return route.fulfill({ json: { paper: papers[0], headings: [blocks[0]], artifacts: [blocks[2]], blocks: 4,
      text_chars: 60, reading: { last_anchor: '', progress: 0, updated_at: null }, translated: 1, translatable: 2 } })
    if (sub === '/blocks' && firstPage) { firstPage = false; return route.fulfill({ status: 503, json: {} }) }
    if (sub === '/blocks' && cut) {
      if (url.searchParams.get('start') === '0') return route.fulfill({ json: { structure_version: 1, items: blocks.slice(0, 2), next: 2 } })
      if (cut === 'down') return route.fulfill({ status: 503, json: {} })
      return route.fulfill({ json: { structure_version: 1, items: blocks.slice(2), next: null } })
    }
    if (sub === '/blocks') return route.fulfill({ json: { structure_version: 1, items: blocks, next: null } })
    if (sub === '/marks' && r.method() === 'GET') return route.fulfill({ json: marks })
    if (sub === '/marks') { marks.push(mark(21, 'comment', body)); return route.fulfill({ status: 201, json: marks.at(-1) }) }
    if (sub === '/marks/' + id(20)) { Object.assign(marks[0], body, { version: 2 }); return route.fulfill({ json: marks[0] }) }
    if (sub === '/marks/' + id(21)) {
      if (body.version === 1) {
        Object.assign(marks[1], { version: 2, body: '其他窗口的内容' })
        return route.fulfill({ status: 409, json: {} })
      }
      Object.assign(marks[1], body, { version: 3 })
      return route.fulfill({ json: marks[1] })
    }
    if (sub.startsWith('/media/')) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="40"/>' })
    if (sub === '/ask') {
      const m = say('user', `关于《Small Paper》 ${body.anchor}「${body.quote}」：${body.question}`)
      say('bot', '**要点**：\n- 最小化 $x^2$ ' + evil + '\n- 依据 s-1.p1\n\n$$E = mc^2$$')
      return route.fulfill({ json: { conversation_id: thread, message_id: m.id } })
    }
    if (sub === '/delegate') {
      papers[0] = { ...papers[0], assist: { translate: { status: 'running', done: 1, total: 2, bot: '论文解析员', at: new Date().toISOString() } } }
      return route.fulfill({ status: 202, json: papers[0] })
    }
    return route.fulfill({ status: 204, body: '' })
  })
  await page.goto(origin + '/studio/')

  const root = page.locator('[data-papers="paper"]')
  await root.getByText('2 篇').waitFor()
  await root.getByText('提取文字与图表 40%').waitFor()
  // Each paper shows its pipeline figure beside the title; one still being read has none yet.
  assert.deepEqual(await root.locator('.prow .prfig').evaluateAll(all => all.map(x => x.querySelector('img')?.getAttribute('src') || null)), ['/v1/papers/' + id(2) + '/media/' + id(71), null])
  if (process.env.SHOTS) await page.screenshot({ path: process.env.SHOTS + '/papers-list.png' })
  // Right click on a paper: its reading status changes from the list, then the list is read again.
  const menu = page.locator('#sidemenu')
  // The menus arrive after the first screen.
  for (let i = 0; i < 20 && !await menu.isVisible(); i++) { await root.locator('.prow').first().click({ button: 'right' }); await page.waitForTimeout(150) }
  await menu.getByRole('menuitem', { name: '标为已读' }).click()
  await page.getByText('没有成功').waitFor({ timeout: 300 }).then(() => assert.fail('status not saved'), () => {})
  const marked = sent.splice(sent.findIndex(x => x[0] === 'PATCH'), 1)[0]
  assert.deepEqual([marked[1], marked[2].reading_status], ['/' + id(2), 'read'])
  // The key for formula recognition is written, never shown.
  await root.locator('[data-pa="formulaKey"]').click()
  const dlg = page.locator('dialog.pdlg')
  await dlg.locator('[name=key]').fill('bad')
  await dlg.locator('.primary').click()
  await dlg.getByText('重新复制').waitFor()
  await dlg.locator('[name=key]').fill('synthetic-formula-key')
  await dlg.locator('.primary').click()
  await dlg.waitFor({ state: 'detached' })
  await root.locator('[data-pa="formulaKey"]').click()
  await dlg.getByText('已保存，填写新的会替换').waitFor()
  assert.equal(await dlg.locator('[name=key]').inputValue(), '')
  await dlg.locator('[data-drop]').click()
  await dlg.waitFor({ state: 'detached' })
  assert.deepEqual(sent.filter(x => x[1] === '/formula-key').map(x => x[2].key), ['bad', 'synthetic-formula-key', null])
  await root.locator('[data-paper-search]').fill('small')
  assert.equal(await root.locator('.prow').count(), 1)
  await root.locator('.prow').click()

  // The first part came and the rest did not: it says so at the end, and the rest can be asked for again.
  cut = 'down'
  await root.locator('[data-pa=reload]').click()
  await root.getByText('后面的内容没有加载出来').waitFor()
  assert.equal(await root.locator('.bpara, [id^="p-"]').count() > 0, true)
  cut = 'up'
  await root.locator('[data-pa=rest]').click()

  // Pages that could not be read are named, not silently missing.
  await root.getByText('第 3、7 页损坏，没有读出来').waitFor()
  // The body: text stays text, formulas render under the strict CSP, translations sit below.
  await root.locator('.katex').first().waitFor()
  assert.equal(await root.locator('img[src="x"]').count(), 0)
  await root.getByText('我们最小化').waitFor()
  await root.locator('#p-eq-1 .katex-display').waitFor()

  // A proposed key point is only kept once the reader confirms it.
  await root.getByRole('tab', { name: /重点/ }).click()
  await root.locator('[data-pa="accept"]').first().click()
  await page.waitForFunction(() => !document.querySelector('[data-papers="paper"] mark.prop'))
  assert.deepEqual(sent.find(x => x[0] === 'PATCH')?.[2]?.status, 'accepted')

  // A comment on a whole block.
  await root.locator('#p-eq-1').hover()
  await root.locator('#p-eq-1 [data-pa="comment"]').click()
  await root.locator('[data-pform="new"] textarea').fill('核对量纲 ' + evil)
  const comment = anchor => root.locator('[data-pa=comment][data-b="' + anchor + '"]').first().evaluate(b => b.click())
  await comment('s-1.p2')
  assert.equal(await root.locator('[data-pform=new] textarea').inputValue(), '')
  await comment('eq-1')
  assert.equal(await root.locator('[data-pform=new] textarea').inputValue(), '核对量纲 ' + evil)
  await root.locator('[data-pform="new"] .primary').click()
  await root.locator('.cmc').getByText('核对量纲').waitFor()
  assert.equal(sent.find(x => x[1].endsWith('/marks'))[2].anchor, 'eq-1')

  await root.locator('.cmc [data-pa=edit]').evaluate(b => b.click())
  const edit = root.locator('[data-pform=edit]')
  await edit.locator('textarea').fill('本地修订')
  await edit.locator('.primary').click()
  await edit.locator('.cmt').getByText('其他窗口的内容').waitFor()
  assert.equal(await edit.locator('textarea').inputValue(), '本地修订')
  await edit.locator('.primary').click()
  await root.locator('.cmt').getByText('本地修订').waitFor()
  assert.deepEqual(sent.filter(x => x[1].endsWith('/marks/' + id(21))).map(x => x[2].version), [1, 2])

  // The highlight says what kind of point it is, and so do the outline and the summary on top.
  assert.equal(await root.locator('.en mark[data-label]').first().getAttribute('data-label'), '方法')
  await root.locator('.pbrief').getByText('最小化平方').waitFor()
  await root.getByRole('tab', { name: /图表/ }).click()
  await root.locator('.fc-equation .mini .katex').waitFor()

  // The part being read is translated on its own; asking for everything says so and cannot be started twice.
  await page.waitForFunction(() => document.querySelector('.pwork'))
  const auto = sent.find(x => x[1].endsWith('/delegate') && x[2].task === 'translate')[2]
  assert.deepEqual([auto.anchor, auto.whole], ['s-1.p2', undefined])
  assert.equal(await root.locator('[data-pa="delegate"][data-task="translate"]').count(), 0)
  await root.locator('.pwork').getByText('1 / 2').waitFor()
  papers[0] = { ...papers[0], assist: { translate: { status: 'done', done: 1, total: 2, bot: '论文解析员', at: new Date().toISOString() } } }
  await root.locator('[data-pa="delegate"][data-task="translate"]').click()
  await root.locator('.pwork').waitFor()
  const asked = sent.filter(x => x[1].endsWith('/delegate') && x[2].task === 'translate')
  assert.equal(asked.length, 2)
  assert.equal(asked[1][2].whole, true)
  // The formula is text to select; its picture and its LaTeX are both at hand.
  await root.locator('#p-eq-1').hover()
  await root.locator('#p-eq-1 [data-pa="picture"]').click()
  await root.locator('#p-eq-1 .eqimg img').waitFor()
  await root.locator('#p-eq-1 [data-pa="picture"]').click()
  await root.locator('#p-eq-1 .katex-display').waitFor()

  // Selecting text: only the reader's own bar shows, whatever an add-on tries.
  const shot = name => process.env.SHOTS && page.screenshot({ path: process.env.SHOTS + '/' + name + '.png' })
  await page.locator('[data-act=fsOn][data-pid=paper]').last().click()
  const chat = page.locator('.pchat')
  await chat.waitFor()
  assert.equal(await chat.evaluate(x => x.classList.contains('float')), false)
  await chat.getByText('问问这篇论文').waitFor()
  await shot('paper-chat-empty')
  const select = async where => {
    const at = await root.locator(where).evaluate(x => { const r = document.createRange(); r.selectNodeContents(x); const all = [...r.getClientRects()].filter(b => b.width > 8); return [all[0].left + 1, all[0].top + all[0].height / 2, all.at(-1).right - 1, all.at(-1).top + all.at(-1).height / 2] })
    await page.mouse.move(at[0], at[1]); await page.mouse.down(); await page.mouse.move(at[2], at[3], { steps: 6 }); await page.mouse.up()
  }
  const heard = await page.evaluate(() => window.addon || 0)
  await select('[data-text="s-1.p2"]')
  const bar = page.locator('#ppick')
  await bar.waitFor()
  assert.equal(await page.evaluate(() => window.addon || 0), heard)
  await page.evaluate(() => { document.documentElement.append(document.createElement('addon-late')); document.body.append(document.createElement('addon-body')) })
  await page.waitForFunction(() => ['addon-late', 'addon-body'].every(x => getComputedStyle(document.querySelector(x)).display === 'none'))
  await shot('paper-select')
  await bar.locator('[data-v="ask"]').click()
  assert.equal(await page.locator('#askans').count(), 0)
  await chat.locator('.pcrefs').getByText('A second paragraph').waitFor()
  await page.waitForFunction(() => !document.querySelector('[data-outsider]'))

  // A formula in the translation reaches the question as LaTeX, not as the pieces it is drawn from.
  await select('#p-s-1\\.p1 .zh .pm:last-of-type')
  await bar.locator('[data-v="ask"]').click()
  assert.equal(await chat.locator('.pcrefs .pcq').count(), 2)
  await chat.locator('textarea').fill('为什么')
  await chat.locator('textarea').press('Enter')
  await chat.locator('.pca li .katex').waitFor()
  const asked1 = sent.find(x => x[1].endsWith('/ask'))[2]
  assert.equal(asked1.anchor, 's-1.p2'); assert.equal(asked1.quote, 'A second paragraph nobody has translated.')
  assert.match(asked1.question, /^为什么\n> s-1\.p1「\$p_\{\\theta\}\$」$/)
  assert.equal(await chat.locator('.pca img').count(), 0)
  await chat.locator('.pca .katex-display').waitFor()
  await shot('paper-chat')

  // Later questions stay in the same thread; the answer points back into the text.
  await chat.locator('textarea').fill('还有呢')
  await chat.locator('.send').click()
  await chat.locator('.pca').nth(1).locator('.pref').click()
  assert.deepEqual(sent.find(x => x[1] === '/v1/conversations/' + thread + '/messages')[2], { content: [{ type: 'text', text: '还有呢' }] })
  await chat.locator('[data-v="keep"]').click()
  await chat.getByText('已存为会话').waitFor()

  // The same chat as a window: dragged by its head, sized from its corner, and back beside the text.
  await chat.locator('[data-v="mode"]').click()
  const from = await chat.boundingBox(), hold = [from.x + from.width * .55, from.y + 20]
  await page.mouse.move(...hold); await page.mouse.down(); await page.mouse.move(hold[0] - 200, hold[1] - 120, { steps: 5 }); await page.mouse.up()
  const moved = await chat.boundingBox()
  assert.ok(Math.abs(moved.x - from.x + 200) < 3 && Math.abs(moved.y - from.y + 120) < 3, JSON.stringify([from, moved]))
  await shot('paper-float')
  await chat.locator('textarea').fill('半句话')
  await root.locator('[data-pa="zh"]').click()
  assert.equal(await chat.locator('textarea').inputValue(), '半句话')
  await root.locator('[data-pa="zh"]').click()
  await chat.locator('[data-v="mode"]').click()
  assert.equal(await chat.evaluate(x => x.parentElement.className), 'rbody')
  await chat.locator('[data-v="close"]').click()
  assert.equal(await chat.count(), 0)
  await root.locator('[data-pa="chat"]').click()
  assert.equal(await chat.locator('.pca').count(), 2)
  await page.locator('[data-act=fsOff][data-pid=paper]').click()
  assert.equal(await chat.count(), 0)

  // Leaving and returning keeps the reader; an outage keeps the last text on screen.
  down = true
  await page.locator('.ws-list [data-ws="daily"]').click()
  await page.locator('.ws-list [data-ws="research"]').click()
  await root.getByText('我们最小化').waitFor()
  down = false
  // After a reload the thread is still there.
  blocks.push(...Array.from({ length: 32 }, (_, i) => block(i + 4, 'para', 'long-' + i, 'More text.')))
  await page.reload()
  await root.locator('.prow').first().click()
  await root.locator('.katex').first().waitFor()
  await root.locator('[data-pa="chat"]').click()
  await chat.locator('.pca').nth(1).waitFor()
  assert.deepEqual(await chat.locator('.pcme p').allTextContents(), ['为什么', '还有呢'])
  assert.equal(await chat.locator('.pcme .pcq').count(), 2)
  // Returning immediately still sends the last anchor without waiting for the idle timer.
  await root.locator('#p-long-12').waitFor()
  const reading = page.waitForRequest(r => r.url().endsWith('/reading-state') && r.postDataJSON().last_anchor?.startsWith('long-'))
  await root.evaluate(el => {
    const scroller = el.closest('.gbody')
    scroller.scrollTop += el.querySelector('#p-long-12').getBoundingClientRect().top - scroller.getBoundingClientRect().top - 60
    scroller.dispatchEvent(new Event('scroll'))
    el.querySelector('[data-pa=list]').click()
  })
  assert.ok((await reading).postDataJSON().progress > 0)
  await page.locator('[data-act=actTab][data-pid=notes]').click()
  const download = page.waitForEvent('download')
  await page.locator('[data-pa=export]').click()
  const text = readFileSync(await (await download).path(), 'utf8')
  assert.deepEqual(text.match(/^# .+$/gm), [2, 3].map(n => '# 同名论文 （' + id(n) + '）'))
  for (const n of [2, 3]) assert.ok(text.includes(id(n) + '）\n\n> We minimise\n\n来自论文' + n))
  assert.equal(await page.evaluate(() => window.hacked), undefined)
  assert.deepEqual(errors, [])
  console.log('Paper reader browser checks passed')
} finally {
  await browser.close()
}
