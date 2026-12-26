// Build first. Only Playwright routes provide responses, with no service workers or network.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser = await chromium.launch({executablePath:process.env.CHROME, headless:true})
try {
  const context = await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1640,height:950}})
  const page = await context.newPage()
  page.setDefaultTimeout(6000)
  const errors = [], writes = [], reads = []
  page.on('pageerror',e=>{ errors.push(e.message); console.error(e.stack) })
  const book = {id:'book',title:'草稿审核',status:'generating',space_id:'space',goal:'research',desc:'教材'}
  const chapters = ['章一','章二'].map((title,idx)=>({
    id:'ch'+idx,book_id:'book',title,idx,status:'draft',version:3,outline:{parts:[]},node_ids:[],
  }))
  const section = (id,chapter_id,idx=0)=>({
    id,chapter_id,idx,title:'节'+idx,authors:[],blocks:[{t:'sum',text:'正文'+idx}],
    version:1,review:'pending',feedback:'',rewrites:0,read_at:null,revision:1,
  })
  const sections = [section('first','ch0'),section('second','ch0',1)]
  const another = section('another','ch1')
  const data = {
    '/v1/auth/session': {user_id:'owner',csrf_token:'fixture'},
    '/v1/me': {username:'fixture'},
    '/v1/workspaces/bootstrap': ['research','daily','learning'].map(key=>({key,bot_ids:[],scope_id:key,hub_id:key})),
    '/v1/daily/calendar': {events:[],marks:[]},
    '/v1/duties': {},
    '/v1/learning/shelf': [book],
    '/v1/learning/books/book': {book,chapters},
    '/v1/learning/chapters/ch0': {chapter:chapters[0],sections},
    '/v1/learning/chapters/ch1': {chapter:chapters[1],sections:[another]},
  }
  const files = {'/':'index.html','/studio/app.css':'app.css','/studio/app.js':'app.js'}
  let hold, fail = 0
  await page.route('**/*',async route=>{
    const req = route.request(), {origin,pathname:path} = new URL(req.url())
    if (origin !== 'https://mantle.invalid') return route.abort()
    const learningAsset = fulfillLearningAsset(route)
    if (learningAsset) return learningAsset
    if (files[path]) return route.fulfill({body:readFileSync(new URL('../dist/'+files[path],import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('css')?'text/css':'application/javascript'})
    if (path === '/studio/boot.js') return route.fulfill({body:'',contentType:'application/javascript'})
    if (req.method()==='GET' || path==='/v1/workspaces/bootstrap') {
      reads.push(path)
      return route.fulfill({json:data[path]??[]})
    }
    const [, , , ,id,op] = path.split('/')
    const body = req.postDataJSON()
    writes.push({path,body,method:req.method(),csrf:req.headers()['x-csrf-token']})
    if (hold) await hold
    if (fail) return route.fulfill({status:fail,json:{}})
    if (op==='finalize') {
      const chapter = chapters.find(c=>c.id===id)
      chapter.version++; chapter.status = 'final'
      if (chapters.every(c=>c.status==='final')) book.status = 'done'
      return route.fulfill({json:chapter})
    }
    const s = [...sections,another].find(s=>s.id===id)
    if (op==='review') {
      s.review = body.state; s.feedback = body.feedback || (body.state==='wrong'?'未写原因':'')
    } else if (op==='read') {
      s.read_at = '2026-01-01T00:00:00Z'
      if (id==='another') s.review = 'wrong'
    } else return route.fulfill({status:404,json:{}})
    s.version++
    return route.fulfill({json:s})
  })
  const btn = (act,extra='')=>page.locator(`[data-live-book] [data-act="${act}"]${extra}`)
  const accept = i=>btn('dRev',`[data-v="ok"][data-i="${i}"]`)
  const wrong = i=>btn('dRev',`[data-v="wrong"][data-i="${i}"]`)
  const feedback = page.locator('[data-feedback]')
  const confirm = btn('dFinal','[data-f]')
  const submit = btn('dFinal',':not([data-f])')
  const metadata = text=>page.locator('.bkmeta').filter({hasText:text}).waitFor()
  const lastBody = ()=>writes.at(-1).body
  const delay = op=>{
    let release
    hold = new Promise(resolve=>{release=resolve})
    const request = page.waitForRequest(req=>req.url().endsWith('/'+op))
    return {request,release:()=>{hold=null;release()}}
  }

  await page.goto('https://mantle.invalid/#learning/shelf')
  await page.locator('.shelf [data-id="book"]').click()
  await page.locator('.forge [data-read]').click()
  await submit.click()
  await confirm.waitFor()
  await btn('dFinalNo').click()
  await submit.click()
  await wrong(0).click()
  assert.equal(await confirm.count(),0)
  assert.equal(await submit.isDisabled(),true)
  assert.deepEqual(writes,[])
  const note = '原文 <img src=x onerror="throw Error(1)">有误'
  await feedback.fill(note)
  await Promise.all([page.waitForEvent('dialog').then(d => d.dismiss()), page.locator('.bnav button').click()])
  assert.equal(await feedback.inputValue(),note)
  await btn('bkFs','[data-d="1"]').click()
  assert.equal(await feedback.inputValue(),note)
  fail = 503
  await btn('dFeedback').click()
  await btn('dFeedback',':enabled').waitFor()
  assert.equal(await feedback.inputValue(),note)
  assert.deepEqual(lastBody(),{version:1,state:'wrong',feedback:note})
  fail = 409
  sections[0].version++
  await btn('dFeedback').click()
  await btn('dFeedback',':enabled').waitFor()
  assert.equal(await feedback.inputValue(),note)
  fail = 0
  const pending = delay('review')
  await btn('dFeedback').click()
  await pending.request
  assert.equal(await btn('dFeedback').isDisabled(),true)
  await btn('dFeedback').dispatchEvent('click')
  pending.release()
  await page.locator('.bsec.wrong').waitFor()
  assert.equal(writes.length,3)
  assert.deepEqual(lastBody(),{version:2,state:'wrong',feedback:note})
  assert.ok((await page.locator('.bsec.wrong').innerText()).includes(note))
  assert.equal(await page.locator('.bsec img').count(),0)
  await submit.click()
  await btn('secRead','[data-i="0"]').click()
  await btn('secRead',':checked').waitFor()
  assert.equal(await confirm.count(),0)
  await accept(0).click()
  await page.locator('.bsec.ok').waitFor()
  assert.deepEqual(lastBody(),{version:4,state:'ok',feedback:''})
  await wrong(1).click()
  await btn('dFeedback').click()
  await page.getByText('你的反馈：未写原因',{exact:true}).waitFor()
  assert.deepEqual(lastBody(),{version:1,state:'wrong',feedback:''})
  await submit.click()
  fail = 409
  sections.push(section('new','ch0',2))
  chapters[0].version++
  await confirm.click()
  await wrong(2).waitFor()
  assert.deepEqual(lastBody(),{version:3,confirm:true,section_versions:{first:5,second:2}})
  assert.equal(await confirm.count(),0)
  fail = 0
  await submit.click()
  assert.equal(writes.length,7)
  const final = delay('finalize')
  await confirm.click()
  await final.request
  assert.equal(await submit.isDisabled(),true)
  assert.equal(await accept(2).isDisabled(),true)
  await submit.dispatchEvent('click')
  final.release()
  await metadata('定稿')
  assert.deepEqual(lastBody(),{version:4,confirm:true,section_versions:{first:5,second:2,new:1}})
  assert.equal(await btn('dRev').count(),0)
  assert.equal(await btn('dFinal').count(),0)
  await page.locator('.bnav button').click()
  await submit.click()
  const before = reads.filter(p=>p.endsWith('/ch1')).length
  await btn('secRead').click()
  await page.locator('.bsec.wrong').waitFor()
  assert.equal(await confirm.count(),0)
  assert.equal(reads.filter(p=>p.endsWith('/ch1')).length,before+1)
  await accept(0).click()
  await page.getByText('全部采纳',{exact:true}).waitFor()
  assert.deepEqual(lastBody(),{version:2,state:'ok',feedback:''})
  await submit.click()
  await metadata('定稿')
  assert.deepEqual(lastBody(),{version:3,confirm:false,section_versions:{another:3}})
  // Another tab signed in to a different account before the feedback was submitted.
  book.status = 'generating'; chapters[0].status = 'draft'
  await page.reload()
  await page.locator('.shelf [data-id="book"]').click()
  await page.locator('.forge [data-read]').click()
  await wrong(0).click()
  await feedback.fill(note)
  data['/v1/auth/session'] = {user_id:'other',csrf_token:'new-token'}
  data['/v1/learning/shelf'] = []
  await btn('dFeedback').click()
  await page.getByText('没有符合的内容',{exact:true}).waitFor()
  assert.equal(await feedback.count(),0)
  assert.equal(writes.length,11)
  assert.ok(writes.every(w=>w.method==='POST' && w.csrf==='fixture' &&
    /^\/v1\/learning\/(sections\/[a-z]+\/(review|read)|chapters\/ch[01]\/finalize)$/.test(w.path)))
  assert.deepEqual(errors,[])
  console.log('Studio learning review offline OK')
} finally {
  await browser.close()
}
