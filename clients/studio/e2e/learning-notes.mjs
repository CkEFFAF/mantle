// Run after the Studio build. The browser is offline and every API response is local.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser = await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const ctx = await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1510,height:970}})
  const page = await ctx.newPage()
  page.setDefaultTimeout(6500)
  const errors = [], writes = [], spaces = []
  page.on('pageerror',err=>{ errors.push(err.message); console.error(err.stack) })
  const raw = '</textarea><img src=x onerror="throw Error(1)">'
  const note = {id:'old',space_id:'a',title:'笔记'+raw,body:raw,origin:'review',public:false,version:2}
  const other = {...note,id:'other',space_id:'b',title:'另一个空间',origin:'feynman',body:'不同的正文'}
  const notes = {a:[note],b:[other]}
  const book = {id:'book',space_id:'a',title:'教材',desc:'',status:'done',goal:'research'}
  const chapter = {id:'ch',book_id:book.id,title:'章节',idx:0,version:1,status:'final'}
  const data = {
    '/v1/auth/session': {user_id:'owner',csrf_token:'fixture'},
    '/v1/me': {username:'fixture'},
    '/v1/daily/calendar': {events:[],marks:[]},
    '/v1/workspaces/bootstrap': ['research','daily','learning'].map(key=>({key,bot_ids:[],scope_id:key,hub_id:key})),
    '/v1/duties': {},
    '/v1/learning/spaces': [{id:'a',title:'甲</option><img src=x onerror="throw Error(2)">'},{id:'b',title:'乙'}],
    '/v1/learning/graph': {nodes:[],links:[],memberships:[],suggestions:[]},
    '/v1/learning/shelf': [book],
    '/v1/learning/books/book': {book,chapters:[chapter]},
    '/v1/learning/chapters/ch': {chapter,sections:[{
      id:'sec',chapter_id:'ch',idx:0,title:'小节',revision:1,version:1,review:'ok',read_at:null,
      blocks:[{t:'p',s:[{text:'原文'+raw,cite:{kind:'unsourced'}}]}],
    }]},
  }
  const files = {'/':'index.html','/studio/app.css':'app.css','/studio/app.js':'app.js'}
  const path = '/v1/learning/notes'
  let fail, hold
  const delay = method=>{
    let release
    const wait = new Promise(resolve=>{release=resolve})
    hold = {method,wait}
    const match = req=>req.method()===method && req.url().includes(path)
    return {release,requested:page.waitForRequest(match),response:page.waitForResponse(r=>match(r.request()))}
  }
  await page.route('**/*',async route=>{
    const req = route.request(), method = req.method()
    const {origin,pathname:p,searchParams:query} = new URL(req.url())
    if (origin!=='https://mantle.invalid') return route.abort()
    const learningAsset = fulfillLearningAsset(route)
    if (learningAsset) return learningAsset
    if (files[p]) return route.fulfill({body:readFileSync(new URL('../dist/'+files[p],import.meta.url)),
      contentType:p==='/'?'text/html; charset=utf-8':p.endsWith('css')?'text/css':'application/javascript'})
    if (p==='/studio/boot.js') return route.fulfill({body:'',contentType:'application/javascript'})
    if (!p.startsWith(path)) {
      if (method!=='GET' && p!=='/v1/workspaces/bootstrap') errors.push(p)
      return route.fulfill({json:data[p]??[]})
    }
    const body = req.postDataJSON(), space = query.get('space')
    if (method==='GET') spaces.push(space)
    else writes.push({method,p,body,version:query.get('version'),csrf:req.headers()['x-csrf-token']})
    const result = method==='GET' ? structuredClone(notes[space]) : null
    if (hold?.method===method) { const gate = hold; hold = null; await gate.wait }
    if (fail && method!=='GET') return route.fulfill({status:fail,json:{}})
    if (method==='GET') return route.fulfill({json:result})
    if (method==='POST') {
      const created = {...body,id:'created'+writes.length,public:false,version:1}
      notes[body.space_id].unshift(created)
      return route.fulfill({status:201,json:created})
    }
    const current = notes.a.find(n=>n.id===p.split('/').at(-1))
    if (!current) return route.fulfill({status:404,json:{}})
    if (method==='PATCH') {
      Object.assign(current,{title:body.title,body:body.body,version:current.version+1})
      return route.fulfill({json:current})
    }
    if (method==='DELETE') {
      notes.a.splice(notes.a.indexOf(current),1)
      return route.fulfill({status:204})
    }
    return route.fulfill({status:405,json:{}})
  })
  const panel = page.locator('[data-live-notes]')
  const action = name=>panel.locator(`[data-note="${name}"]`)
  const space = panel.locator('[data-note-space]')
  const title = panel.locator('[data-note-title]'), body = panel.locator('[data-note-body]')
  const item = id=>panel.locator(`[data-note="view"][data-id="${id}"]`)
  const alert = panel.getByRole('alert')
  await page.goto('https://mantle.invalid/#learning/lnote')
  await item('old').waitFor()
  assert.match(await item('old').innerText(),/复习/)
  assert.equal(await panel.locator('img').count(),0)
  const stale = delay('GET')
  await space.selectOption('b')
  await stale.requested
  await space.selectOption('a')
  await item('old').waitFor()
  stale.release()
  await stale.response
  assert.equal(await item('other').count(),0)
  assert.equal(await space.inputValue(),'a')
  await space.selectOption('b')
  await item('other').waitFor()
  assert.doesNotMatch(await panel.innerText(),/笔记<\/textarea>/)
  notes.b = [note]
  await action('reload').click()
  await alert.waitFor()
  assert.equal(await action('view').count(),0)
  assert.equal(await action('new').count(),0)
  await space.selectOption('a')
  await item('old').click()
  assert.equal(await panel.locator('.chb').innerText(),raw)
  await action('edit').click()
  assert.equal(await body.inputValue(),raw)
  await body.fill('未提交'+raw)
  await Promise.all([page.waitForEvent('dialog').then(d => d.dismiss()), space.selectOption('b')])
  assert.equal(await space.inputValue(),'a')
  fail = 409
  note.version++; note.body = '其他标签已修改'
  await action('save').click()
  await alert.waitFor()
  assert.equal(await body.inputValue(),'未提交'+raw)
  assert.equal(await action('save').isDisabled(),true)
  assert.deepEqual(writes[0].body,{version:2,title:note.title,body:'未提交'+raw})
  await action('cancel').click()
  assert.equal(await panel.locator('.chb').innerText(),note.body)
  await action('edit').click()
  await title.fill('改后标题')
  await body.fill('改后正文')
  fail = 503
  await action('save').click()
  await alert.waitFor()
  assert.equal(await body.inputValue(),'改后正文')
  fail = 0
  await action('save').click()
  await action('delete').waitFor()
  assert.deepEqual(writes.at(-1).body,{version:3,title:'改后标题',body:'改后正文'})
  assert.equal(writes.at(-1).method,'PATCH')
  await Promise.all([page.waitForEvent('dialog').then(d => d.dismiss()), action('delete').click()])
  assert.equal(writes.length,3)
  fail = 409
  note.version++; note.body = '其他人更新的正文'
  await Promise.all([page.waitForEvent('dialog').then(d => d.accept()), action('delete').click()])
  await alert.waitFor()
  assert.equal(writes.at(-1).version,'4')
  assert.equal(await panel.locator('.chb').innerText(),note.body)
  fail = 0
  await Promise.all([page.waitForEvent('dialog').then(d => d.accept()), action('delete').click()])
  await action('new').waitFor()
  assert.equal(writes.at(-1).version,'5')
  assert.equal(writes.at(-1).method,'DELETE')
  assert.equal(await item('old').count(),0)
  await action('new').click()
  await title.fill('   ')
  await action('save').click()
  assert.equal(writes.length,5)
  await title.fill('自己的笔记')
  await body.fill(raw)
  const pending = delay('POST')
  await action('save').click()
  await pending.requested
  assert.equal(await action('save').isDisabled(),true)
  await action('save').dispatchEvent('click')
  pending.release()
  await pending.response
  await action('edit').waitFor()
  assert.equal(writes.length,6)
  assert.deepEqual(writes.at(-1).body,{space_id:'a',origin:'manual',title:'自己的笔记',body:raw})
  assert.match(await panel.innerText(),/私有/)
  assert.equal(await panel.locator('img').count(),0)
  // A note from another space cannot leak through a copied tab link.
  notes.b = [other]
  await space.selectOption('b')
  await item('other').click()
  await page.evaluate(()=>location.hash='research/lnote')
  await page.getByText('请在学习工作面打开笔记。',{exact:false}).waitFor()
  assert.doesNotMatch(await page.locator('#main').innerText(),/不同的正文/)
  await page.evaluate(()=>location.hash='learning/shelf')
  await page.locator('.shelf [data-id="book"]').click()
  await page.locator('.bsec').waitFor()
  await page.locator('.bktools [data-act="bookNotes"]').click()
  await item('created6').click()
  assert.equal(await space.inputValue(),'a')
  assert.equal(await panel.locator('.chb').innerText(),raw)
  await page.evaluate(()=>location.hash='learning/lnote')
  await action('edit').click()
  fail = 404
  await body.fill('已失去访问权限')
  await action('save').click()
  await alert.waitFor()
  assert.equal(await action('save').count(),0)
  assert.equal(await body.count(),0)
  assert.ok(!(await panel.innerText()).includes(raw))
  fail = 0
  await action('reload').click()
  await item('created6').click()
  const count = writes.length
  await action('edit').click()
  await body.fill('账号切换前的草稿')
  data['/v1/auth/session'] = {user_id:'another',csrf_token:'other'}
  notes.a = []
  await action('save').click()
  await action('new').waitFor()
  assert.equal(writes.length,count)
  assert.doesNotMatch(await panel.innerText(),/账号切换前的草稿/)
  assert.ok(writes.every(w=>w.csrf==='fixture'))
  assert.ok(spaces.every(s=>['a','b'].includes(s)))
  assert.deepEqual(errors,[])
  console.log('Studio learning notes offline OK')
} finally {
  await browser.close()
}
