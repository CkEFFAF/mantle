// The packaged reader must not persist a question or dispatch a rewrite implicitly.
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const page=await browser.newPage({offline:true,serviceWorkers:'block',viewport:{width:1580,height:950}})
  page.setDefaultTimeout(5000)
  const errors=[],writes=[],edits=[]
  page.on('pageerror',err=>{errors.push(err.message);console.error(err.stack)})
  const raw='<img src=x onerror="throw Error(1)">'
  const original={t:'p',s:[{text:'先求差，再归一化。',sid:'s_aa',cite:{kind:'unsourced'}}]}
  const book={id:'book',space_id:'space',status:'generating',title:'教材',goal:'research',desc:''}
  const chapter={id:'ch',idx:0,title:'草稿章',book_id:'book',version:3,status:'draft'}
  const section={id:'sec',chapter_id:chapter.id,idx:0,title:'小节',version:2,revision:2,review:'pending',
    read_at:null,blocks:[original,{t:'sum',text:'小结'}]}
  const bots=['study-coach','writer','reviewer','research-partner'].map(slug=>({
    id:slug,slug,name:slug,status:'active',runtime:{kind:'native'},
    projects:[slug==='research-partner'?'research':'learning/project:hub'],
  }))
  const session={user_id:'owner',csrf_token:'fixture'}
  const data={
    '/v1/auth/session':session,'/v1/me':{username:'fixture'},'/v1/daily/calendar':{events:[],marks:[]},
    '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>({
      key,bot_ids:key==='learning'?bots.map(b=>b.id):[],scope_id:key,hub_id:key})),
    '/v1/duties':{'learning.rewrite':'writer'},'/v1/bots':bots,
    '/v1/learning/spaces':[{id:'space',title:'学习空间'}],
    '/v1/learning/graph':{nodes:[],links:[],memberships:[],suggestions:[]},
    '/v1/learning/shelf':[book],'/v1/learning/books/book':{book,chapters:[chapter]},
    '/v1/learning/chapters/ch':{chapter,sections:[section]},
    '/v1/learning/chapters/ch/changes':{sections:[{section_id:'sec',section_revision:2,edits,additions:[]}]},
  }
  const files={'/':'index.html','/studio/app.css':'app.css','/studio/app.js':'app.js'}
  const ask='/v1/learning/ask',rewrite='/v1/duties/tasks'
  let pending,fail=false
  await page.route('**/*',async route=>{
    const req=route.request(),{origin,pathname:path}=new URL(req.url())
    if (origin!=='https://mantle.invalid') return route.abort()
    if (files[path]) return route.fulfill({body:readFileSync(new URL('../dist/'+files[path],import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('css')?'text/css':'application/javascript'})
    if (path==='/studio/boot.js') return route.fulfill({body:'',contentType:'application/javascript'})
    if (req.method()==='GET'||path==='/v1/workspaces/bootstrap') return route.fulfill({json:data[path]??[]})
    const body=req.postDataJSON()
    writes.push({path,body,csrf:req.headers()['x-csrf-token']})
    if (path===ask) {
      if (pending) await pending
      if (fail) return route.fulfill({status:409,json:{}})
      return route.fulfill({json:{answer:body.question+raw,bot_id:body.bot_id,source_title:'摘录',source_quote:'先求差'}})
    }
    if (path===rewrite) {
      edits.push({id:'new',section_id:'sec',section_revision:2,block_idx:0,original,edited:'归一化总是提高 10.5% 的准确率',source:'bot',
        state:'pending',reason:'换一种说法',auto:false})
      return route.fulfill({status:201,json:{id:'task',duty:'learning.rewrite',bot_id:'writer',
        status:'done',subject:{section_id:'sec'}}})
    }
    return route.fulfill({status:404,json:{}})
  })
  const pop=page.locator('[data-reader-pop]'),block=page.locator('[data-eblock="0:0"]')
  const tool=async name=>{await block.hover();await block.locator('[data-eact="'+name+'"]').click()}
  const act=name=>pop.locator('[data-qact="'+name+'"]').click()
  const input=pop.locator('[aria-label="问题"]')
  const send=async text=>{await input.fill(text);await input.press('Enter')}
  await page.goto('https://mantle.invalid/#learning/shelf')
  await page.locator('.shelf [data-id="book"]').click()
  await page.locator('.forge [data-read]').click()
  await page.locator('[data-eact=refresh]').waitFor()
  await tool('ask')
  assert.deepEqual(await pop.locator('option').allTextContents(),['study-coach','reviewer'])
  assert.equal(writes.length,0)
  await send('为什么')
  await pop.locator('.ansa').waitFor()
  assert.equal(await pop.locator('.ansa p').innerText(),'为什么'+raw)
  assert.match(await pop.innerText(),/摘录「先求差」/)
  assert.equal(await pop.locator('img').count(),0)
  assert.deepEqual(writes[0],{path:ask,csrf:'fixture',body:{book_id:'book',bot_id:'study-coach',
    expected_revision:2,anchor:{chapter_id:'ch',section_id:'sec',block_idx:0,sid:'s_aa',offset:0,quote:original.s[0].text},
    question:'为什么',history:[]}})
  await send('还有呢')
  await pop.locator('.ansa').nth(1).waitFor()
  assert.deepEqual(writes[1].body.history,[{question:'为什么',answer:'为什么'+raw}])
  await pop.locator('select').selectOption('reviewer')
  assert.equal(await pop.locator('.ansa').count(),0)
  await send('依据')
  await pop.locator('.ansa').waitFor()
  assert.equal(writes[2].body.bot_id,'reviewer')
  assert.deepEqual(writes[2].body.history,[])
  await act('mark')
  assert.equal(await page.locator('[data-mform] textarea').inputValue(),'依据'+raw)
  await page.locator('[data-mact=cancel]').click()
  assert.equal(writes.length,3)
  await tool('ask')
  let release
  pending=new Promise(resolve=>{release=resolve})
  const req=page.waitForRequest(r=>r.url().endsWith(ask)), res=page.waitForResponse(r=>r.url().endsWith(ask))
  await send('旧问题');await req
  await act('close')
  await tool('ask')
  release();await res
  assert.equal(await pop.locator('.ansa').count(),0)
  fail=true
  await send('保留输入')
  await pop.locator('[role=alert]').waitFor()
  assert.equal(await input.inputValue(),'保留输入')
  fail=false
  await input.press('Enter')
  await pop.locator('.ansa').waitFor()
  assert.deepEqual(writes.at(-1).body.history,[])
  await act('chat')
  assert.match(await page.locator('#ask').inputValue(),/保留输入/)
  assert.equal(writes.length,6)
  assert.ok(writes.every(w=>w.path===ask))
  await tool('ai')
  assert.equal(await pop.locator('[name=bot]').inputValue(),'writer')
  await pop.locator('[name=method]').selectOption('5')
  await pop.locator('[name=custom]').fill('从定义开始')
  await pop.locator('button[type=submit]').click()
  await page.locator('[data-eid=new]').waitFor()
  assert.match(await page.locator('[data-eid=new]').innerText(),/请核对新增数字 10\.5%，新增绝对表述「总是」/)
  assert.deepEqual(writes.at(-1),{path:rewrite,csrf:'fixture',body:{duty:'learning.rewrite',target_id:'sec',
    bot_id:'writer',expected_revision:2,block_idx:0,instruction:'从定义开始'}})
  assert.equal(await block.locator('[data-msentence]').first().innerText(),original.s[0].text)
  await tool('ask')
  session.user_id='other'
  const reloaded=page.waitForEvent('load')
  await send('已经切换账号')
  await reloaded
  assert.equal(await pop.count(),0)
  assert.equal(await page.locator('[data-live-book]').count(),0)
  assert.equal(writes.length,7)
  assert.deepEqual(errors,[])
  console.log('Learning reader inline questions, isolated follow-up, drafts and targeted rewrite passed')
} finally { await browser.close() }
