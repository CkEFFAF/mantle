// Build first with python clients/studio/build.py. Chromium runs offline, no login or server.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser = await chromium.launch({ executablePath: process.env.CHROME, headless: true })
try {
  const context = await browser.newContext({ offline: true, serviceWorkers: 'block', viewport: { width: 1600, height: 950 } })
  const page = await context.newPage()
  page.setDefaultTimeout(3500)
  const errors = [], writes = []
  page.on('pageerror', e => { errors.push(e.message); console.error(e.stack) })
  const bots = [
    { id: 'native', name: '教练', status: 'active', runtime: { kind: 'native' }, model_profiles: { chat: [{ model: 'local' }] } },
    { id: 'device', name: '本地搭档', status: 'active', runtime: { kind: 'acp', agent: 'opencode' } },
    { id: 'foreign', name: '其他工作面', status: 'active', runtime: { kind: 'native' } },
    { id: 'asks', name: '要先问', status: 'active', runtime: { kind: 'acp', agent: 'claude', device_id: 'd1', cwd: '/work/asks' }, version: 4, permission_mode: { preset: 'ask_for_risky', rules: [{ class: 'shell', decision: 'deny' }] } },
    { id: 'free', name: '已放行', status: 'active', runtime: { kind: 'acp', agent: 'codex', device_id: 'd1' },
      permission_mode: { preset: 'ask_for_risky', rules: [{ class: 'agent.elevate', decision: 'allow' }] } },
  ]
  const assigned = Object.fromEntries(['extract','outline','write','visual','check','voice'].map(n => ['learning.' + n, null]))
  const task = { id: 'real', bot_id: 'device', duty: 'learning.write', subject: { chapter_id: 'ch' },
    status: 'done', draft: { text: '<script>untrusted</script>' }, feedback: null }
  const chapter = { id: 'ch', title: '第一章', idx: 0, status: 'outline', version: 3,
    outline: { parts: [{ heading: '基础', labels: ['原理'] }] } }
  const books = []
  let referenceId = 'native'
  const staticFiles = new Map([['/', 'index.html'], ['/studio/app.css','app.css'], ['/studio/app.js','app.js']])
  const mocks = {
    '/v1/auth/session': { user_id: 'owner', csrf_token: 'fixture' },
    '/v1/bots': bots, '/v1/me': { username: 'fixture' }, '/v1/daily/calendar': {events:[], marks:[]},
    '/v1/workspaces/bootstrap': ['research','daily','learning'].map(key => ({
      key, bot_ids: key === 'learning' ? ['native','device'] : [], scope_id: key, hub_id: key,
    })),
    '/v1/duties': assigned,
    '/v1/duties/tasks/real': task,
    '/v1/learning/spaces': [{ id: 'space', title: '真实空间', kind: 'research' }],
    '/v1/learning/graph': { nodes: [{ id: 'id', label:'原理' }], memberships:[{ node_id:'id',role:'trunk',state:'joined' }], links:[], suggestions:[] },
    '/v1/learning/sources': [{id:'source', title:'真实资料'}],
    '/v1/learning/shelf': books,
  }
  const workshop = () => ({ book_id: 'book', percent: 0, working: false, can_continue: false, visuals: [], checks: [],
    steps: ['collect','outline','write','visual','voice','check','questions'].map(role => ({ role, now: [], since: null,
      state: role === 'outline' && chapter.status === 'outline' ? 'approve' : 'idle', done: 0, total: 1 })),
    chapters: [{ ...chapter, parts: chapter.outline.parts, missing: [], planned: 1, sections: [] }],
    log: [{ id: 'real', bot_id: 'device', duty: 'learning.write', status: 'done', text: '写好「<script>untrusted</script>」',
      created_at: '2026-01-01T10:15:00Z', changed_at: null, chapter_idx: 0, section_id: null, decision: task.feedback?.decision || null }] })
  await page.route('**/*', async route => {
    const req = route.request(), { origin,pathname: path } = new URL(req.url())
    if (origin !== 'https://mantle.invalid') return route.abort()
    const learningAsset = fulfillLearningAsset(route)
    if (learningAsset) return learningAsset
    if (staticFiles.has(path)) return route.fulfill({ body: readFileSync(new URL('../dist/' + staticFiles.get(path), import.meta.url)),
      contentType: path === '/' ? 'text/html; charset=utf-8' : path.endsWith('css') ? 'text/css' : 'application/javascript' })
    if (path === '/studio/boot.js') return route.fulfill({ body: '', contentType: 'application/javascript' })
    const method = req.method(), body = req.postDataJSON()
    if (method !== 'GET') writes.push({ path, method, body })
    if (path === '/v1/bots/asks') return route.fulfill({ json: method === 'PATCH' ? { ...bots[3], ...body, version: 5 } : bots[3] })
    if (path.startsWith('/v1/duties/assignments/')) {
      assigned[path.split('/').at(-1)] = body.bot_id
      return route.fulfill({ json: body })
    }
    if (path === '/v1/learning/books') books.push({ ...body, id:'book', desc:'', status:'awaiting_approval' })
    if (['/v1/learning/books','/v1/learning/books/book'].includes(path)) return route.fulfill({ json: { book: books[0], chapters:[chapter] } })
    if (path === '/v1/duties/tasks/real/reference') return route.fulfill({ json: { bot_id: referenceId, text: '私聊引用' } })
    if (path === '/v1/duties/tasks/real/feedback') task.feedback = body
    if (path === '/v1/learning/chapters/ch/outline/approve') chapter.status = 'writing'
    if (path === '/v1/learning/books/book/workshop') return route.fulfill({ json: workshop() })
    return route.fulfill({ json: mocks[path] ?? [] })
  })
  await page.goto('https://mantle.invalid/')
  const act = a => page.locator('[data-act="' + a + '"]:visible').first()
  const ready = page.waitForResponse(r => r.url().includes('/learning/sources'))
  await page.locator('[data-act="ws"][data-ws="learning"]').first().click()
  await ready
  await act('lNew').click()
  assert.equal(await page.locator('#nwT').inputValue(),'真实空间')
  await page.locator('#nwT').fill('测试标题')
  await act('nwGoal').click()
  assert.equal(await page.locator('#nwT').inputValue(),'测试标题')
  await act('nwNext').click()
  assert.match(await page.locator('#lnew').innerText(),/真实资料/)
  await act('nwNext').click()
  const choose = r => page.locator('[data-act="nwAg"][data-r="' + r + '"]')
  assert.match(await choose('outline').textContent(), /OpenCode/)
  assert.match(await choose('outline').textContent(), /内置模型 · local/)
  // Bots outside the workspace can take a duty too; one that must ask before each start settles that when chosen.
  assert.deepEqual(await choose('outline').locator('optgroup').evaluateAll(gs => gs.map(g => [g.label, [...g.children].map(o => [o.value, o.disabled])])), [
    ['学习成员', [['native',false],['device',false]]], ['本地 Agent', [['asks',false],['free',false]]], ['其他工作面的 Bot', [['foreign',false]]]])
  assert.match(await page.locator('#lnew').innerText(), /请你允许它自动启动/)
  writes.length = 0
  // Declined: nothing changes. Allowed: its folder and the start are granted together, then it is chosen.
  await choose('visual').selectOption('asks')
  await page.locator('#duty-allow').getByText('取消').click()
  assert.equal(await choose('visual').inputValue(), '')
  assert.deepEqual(writes, [])
  await choose('visual').selectOption('asks')
  if (process.env.SHOTS) await page.screenshot({ path: process.env.SHOTS + '/duty-allow.png' })
  await page.locator('#duty-allow').getByText('允许并选它').click()
  await page.locator('#duty-allow').waitFor({ state: 'detached' })
  assert.equal(await choose('visual').inputValue(), 'asks')
  assert.deepEqual(writes, [
    { path: '/v1/devices/d1/folder-grants', method: 'POST', body: { root: '/work/asks', op_class: 'agent', bot_id: 'asks' } },
    { path: '/v1/bots/asks', method: 'PATCH', body: { version: 4, permission_mode: { preset: 'ask_for_risky', rules: [
      { class: 'shell', decision: 'deny' }, { class: 'agent.elevate', device: 'd1', decision: 'allow' }] } } }])
  assert.equal(await choose('check').locator('option[data-ask]').count(), 0)
  if (process.env.SHOTS) await page.screenshot({ path: process.env.SHOTS + '/wizard.png' })
  await choose('outline').selectOption('device')
  await choose('write').selectOption('native')
  await choose('check').selectOption('foreign')
  await act('nwNext').click()
  await act('nwGo').click()
  await act('dutyApprove').waitFor()
  assert.equal(assigned['learning.outline'],'device')
  assert.equal(assigned['learning.write'],'native')
  assert.equal(assigned['learning.check'],'foreign')
  assert.equal(writes.some(w => w.path.endsWith('/bots')),false)
  assert.deepEqual(writes.find(w => w.path === '/v1/duties/tasks').body, {duty:'learning.outline',target_id:'ch'})
  assert.equal(await page.locator('.fglog li').count(),1)
  assert.equal(await page.locator('.fglog script').count(),0)
  await act('dutyApprove').click()
  await act('dutyApprove').waitFor({state:'hidden'})
  assert.deepEqual(writes.find(w => w.path.endsWith('/outline/approve')).body,{version:3,writer:'native'})
  await page.locator('.fglog summary').click()
  await page.locator('[data-act="dutyFeedback"][data-decision="reject"]').click()
  await act('dutyFeedback').waitFor({state:'hidden'})
  assert.deepEqual(task.feedback,{decision:'reject',note:''})
  const ask = page.locator('#ask')
  await ask.fill('群聊草稿')
  await act('dutyReference').click()
  await page.getByText('无法引用到此 Bot 的私聊').waitFor()
  assert.equal(await ask.inputValue(),'群聊草稿')
  referenceId = 'device'
  await act('dutyReference').click()
  await page.waitForFunction(() => document.getElementById('ask').value === '私聊引用')
  await page.locator('[data-act="conv"][data-id="g"]').first().click()
  assert.equal(await ask.inputValue(),'群聊草稿')
  await page.locator('[data-act="conv"][data-id="bdevice"]').first().click()
  assert.equal(await ask.inputValue(),'私聊引用')
  assert.equal(writes.some(w => w.path.includes('/conversations')),false)
  await act('bkBack').click()
  await page.locator('.shelf .tlc').waitFor()
  assert.match(await page.locator('.shelf .tlc').innerText(), /本地搭档 · OpenCode/)
  await page.locator('.shelf .tlc').click()
  const agent = page.locator('[data-act="fgAgent"][data-r="write"]')
  await agent.waitFor()
  await page.locator('.fglog summary').waitFor()
  const refused = page.waitForEvent('dialog').then(dialog => dialog.dismiss())
  await agent.selectOption('device')
  await refused // Or the next handler would meet this same question.
  await page.waitForFunction(() => document.querySelector('[data-act="fgAgent"][data-r="write"]').value === 'native')
  assert.equal(assigned['learning.write'],'native')
  page.once('dialog', dialog => dialog.accept())
  const updated = page.waitForResponse(r => r.url().includes('/assignments/learning.write'))
  await agent.selectOption('device')
  await updated
  assert.equal(assigned['learning.write'],'device')
  assert.deepEqual(errors,[])
  console.log('Studio duties offline OK')
} finally {
  await browser.close()
}
