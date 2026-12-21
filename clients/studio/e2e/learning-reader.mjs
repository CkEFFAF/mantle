// Build first. Every resource, including the authenticated API, is served by Playwright.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser = await chromium.launch({executablePath:process.env.CHROME, headless:true})
try {
  const context = await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1680,height:940}})
  const page = await context.newPage()
  page.setDefaultTimeout(5000)
  const errors = [], writes = []
  page.on('pageerror',e=>{ errors.push(e.message); console.error(e.stack) })
  const raw = '<img src=x onerror="throw Error(1)">'
  const data = {
    '/v1/auth/session': {user_id:'owner', csrf_token:'fixture'},
    '/v1/me': {username:'fixture'},
    '/v1/workspaces/bootstrap': ['research','daily','learning'].map(key=>({key,bot_ids:[],scope_id:key,hub_id:key})),
    '/v1/daily/calendar': {events:[],marks:[]},
    '/v1/duties': {},
    '/v1/learning/spaces': [{id:'space',title:'学习空间',kind:'research'}],
    '/v1/learning/graph': {nodes:[],memberships:[],links:[],suggestions:[]},
    '/v1/learning/sources': [{id:'source',title:'真实出处'}],
    '/v1/learning/shelf': [],
  }
  const book = (id,status,titles) => {
    const b = {id,title:id+raw,status,space_id:'space',goal:'research',desc:'教材',created_at:'2026-01-01T00:00:00Z'}
    data['/v1/learning/shelf'].push(b)
    const chapters = titles.map(([status,title],idx)=>({
      id:id+idx,book_id:id,status,title,idx,node_ids:[],read_minutes:3,version:1,outline:{},
    }))
    data['/v1/learning/books/'+id] = {book:b,chapters}
    for (const chapter of chapters) {
      const section = {id:'s'+chapter.id,chapter_id:chapter.id,title:'小节'+raw,idx:0,
        read_at:null,revision:1,version:1,feedback:'',rewrites:0,authors:[{role:'write',executor:'作者'+raw}],review:'pending',
        blocks:[
          {t:'p',s:[{text:'术语[[11111111-1111-1111-1111-111111111111|向量]]'+raw,
            cite:{kind:'source',source_id:'source',quote:'原文'+raw}},{text:'推论',cite:{kind:'unsourced'}}]},
          {t:'list',items:[raw,'下一条']},{t:'flow',title:raw,steps:[[raw,raw],['下一步','解释']]},
          {t:'cmp',start:raw,title:raw,a:{h:raw,steps:[raw],end:raw},b:{h:raw,steps:[raw],end:raw}},
          {t:'note',text:raw},{t:'ans30',text:raw},{t:'sum',text:raw},
        ]}
      data['/v1/learning/chapters/'+chapter.id] = {chapter, sections:[section]}
      data['/v1/learning/sections/'+section.id+'/read'] = section
    }
  }
  book('a','done',[['final','第一章'+raw],['final','第二章']])
  book('b','generating',[['outline','还在排队'],['draft','先读草稿']])
  book('c','archived',[['final','归档内容']])
  const files = {'/':'index.html','/studio/app.css':'app.css','/studio/app.js':'app.js'}
  let delay, rejectRead = false, deny = null
  await page.route('**/*',async route=>{
    const req = route.request(), {origin,pathname:path} = new URL(req.url())
    if (origin !== 'https://mantle.invalid') return route.abort()
    const learningAsset = fulfillLearningAsset(route)
    if (learningAsset) return learningAsset
    if (files[path]) return route.fulfill({body:readFileSync(new URL('../dist/'+files[path],import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('css')?'text/css':'application/javascript'})
    if (path === '/studio/boot.js') return route.fulfill({body:'',contentType:'application/javascript'})
    if (delay?.path === path) await delay.wait
    if (path === deny) return route.fulfill({status:404,json:{error:{code:'not_found'}}})
    if (path.endsWith('/read')) {
      writes.push([req.method(),path,req.headers()['x-csrf-token']])
      if (rejectRead) return route.fulfill({status:503,json:{}})
      data[path].read_at = '2026-01-02T00:00:00Z'
      data[path].version++
    }
    return route.fulfill({json:data[path]??[]})
  })
  const hold = path=>{
    let release
    const wait = new Promise(resolve=>{release=resolve})
    delay = {path,wait}
    return {release,requested:page.waitForRequest(r=>r.url().endsWith(path)),received:page.waitForResponse(r=>r.url().endsWith(path))}
  }
  const act = a=>page.locator(`[data-act="${a}"]:visible`).first()
  const card = id=>page.locator(`.shelf [data-id="${id}"]`)
  const check = page.locator('.bsec input')
  const title = async text=>{
    await page.locator('.bkhead h1').filter({hasText:text}).waitFor()
    // The book response contains the heading before the chapter request brings back its sections.
    await check.waitFor()
  }
  await page.goto('https://mantle.invalid/#learning/shelf')
  await card('a').waitFor()
  assert.equal(await page.locator('.shelf .tlc').count(),2)
  assert.equal(await page.locator('[data-act="qzTab"]').count(),0)
  await card('a').click()
  await title('第一章')
  const article = await page.locator('.bkcard').innerText()
  assert.match(article,/术语向量/)
  assert.match(article,/无出处/)
  assert.ok(article.includes(raw))
  await act('readerCite').click()
  assert.ok((await page.locator('#citepop').innerText()).includes('原文'+raw))
  assert.equal(await page.locator('.bk img,#citepop img').count(),0)
  assert.deepEqual(writes,[])
  rejectRead = true
  await check.click()
  await page.locator('.bsec input:enabled').waitFor()
  assert.equal(await check.isChecked(),false)
  rejectRead = false
  const saved = hold('/v1/learning/sections/sa0/read')
  await check.click()
  await saved.requested
  assert.equal(await check.isChecked(),false)
  assert.equal(await check.isDisabled(),true)
  saved.release()
  await saved.received
  await page.locator('.bsec input:checked').waitFor()
  assert.match(await page.locator('.bkmeta').innerText(),/已读 1 \/ 1 节/)
  assert.equal(await check.isDisabled(),true)
  await page.locator('.bnav button').click()
  await title('第二章')
  assert.equal(await check.isChecked(),false)
  await page.locator('.bktoc [data-act="bkCh"]').first().click()
  await title('第一章')
  await page.locator('.bsec input:checked').waitFor()
  const late = hold('/v1/learning/chapters/a1')
  await page.locator('.bnav button').click()
  await late.requested
  await page.locator('.bkbar [data-act="bkBack"]').click()
  await card('b').click()
  await page.locator('.forge [data-read]').click()
  await title('先读草稿')
  late.release()
  await late.received
  await page.setViewportSize({width:720,height:810})
  await page.locator('.bkchsel').selectOption('0')
  await page.getByText('本章暂无正文',{exact:false}).waitFor()
  assert.equal(await check.count(),0)
  assert.equal(await page.locator('.bkhead h1').innerText(),'还在排队')
  deny = '/v1/learning/chapters/b1'
  await page.locator('.bkchsel').selectOption('1')
  await page.getByText('请从学习收纳打开一本书。',{exact:false}).waitFor()
  assert.equal(await page.locator('.bkcard').count(),0)
  deny = null
  await page.evaluate(()=>location.hash='learning/exam')
  await page.getByText('此面板尚未接入学习数据。',{exact:false}).waitFor()
  assert.doesNotMatch(await page.locator('#main').innerText(),/MySQL|Transformer|答案/)
  await page.evaluate(()=>location.hash='learning/shelf')
  await page.setViewportSize({width:1680,height:940})
  await card('a').waitFor()
  const oldSession = hold('/v1/learning/chapters/a0')
  await card('a').click()
  await oldSession.requested
  data['/v1/auth/session'] = {user_id:'other',csrf_token:'other-token'}
  data['/v1/learning/shelf'] = []
  data['/v1/learning/spaces'] = []
  oldSession.release()
  await oldSession.received
  await page.getByText('没有符合的内容',{exact:true}).waitFor()
  assert.ok(!(await page.locator('body').innerText()).includes(raw))
  assert.deepEqual(writes,Array(2).fill(['POST','/v1/learning/sections/sa0/read','fixture']))
  assert.deepEqual(errors,[])
  console.log('Studio learning reader offline OK')
} finally {
  await browser.close()
}
