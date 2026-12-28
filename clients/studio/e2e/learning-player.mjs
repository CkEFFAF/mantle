// Exercise the generated sandbox, shared renderer and parent bridge offline.
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const file = name => readFileSync(new URL('../dist/'+name,import.meta.url))
const spec = JSON.parse(readFileSync(new URL('../../../packages/mantle-visuals/examples/bptree-studio.json',import.meta.url)))
const explanation = {what:'如何查找',steps:spec.steps.map(s=>s.say),legend:[['q','值']],myths:['单层','双层'],
  remember:'访问三页',quiz:{q:'查找几次？',a:'3'}}
const book = {id:'b',title:'索引',status:'done',goal:'research',space_id:'db',desc:'教材'}
const chapter = {id:'c',book_id:'b',idx:0,title:'索引结构',version:1,status:'final',node_ids:[]}
const section = {id:'s',chapter_id:'c',title:'等值查询',idx:0,revision:2,version:2,authors:[],read_at:null,
  review:'ok',feedback:'',blocks:['tree','candidate','missing'].map(visual_id=>({t:'fig',visual_id,caption:visual_id}))}
const visual = {id:'v',space_id:'db',key:'tree',title:spec.title,kind:'lab',spec,explanation,origin:'user',status:'approved',version:1}
const draft = {...visual,id:'v2',key:'candidate',title:'待批的图解',status:'candidate',executor:'绘图助手'}
const data = {
  '/v1/auth/session':{user_id:'u',csrf_token:'fixture'},'/v1/me':{username:'读者'},
  '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>({key,bot_ids:[],scope_id:key,hub_id:key})),
  '/v1/daily/calendar':{events:[],marks:[]},'/v1/duties':{},
  '/v1/learning/spaces':[{id:'db',title:'数据库',kind:'research'}],
  '/v1/learning/graph':{nodes:[],memberships:[],links:[],suggestions:[]},
  '/v1/learning/shelf':[book],'/v1/learning/books/b':{book,chapters:[chapter]},
  '/v1/learning/chapters/c':{chapter,sections:[section]},'/v1/learning/visuals':[visual,draft],
}
const browser = await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const page = await browser.newPage({viewport:{width:1440,height:920},offline:true,serviceWorkers:'block'})
  page.setDefaultTimeout(7000)
  await page.addInitScript(()=>{
    const schedule = window.setInterval
    window.setInterval = function(callback, delay, ...args) {
      if (delay===60000 && String(callback).includes('liveDaily(')) window.refreshDaily=callback
      return schedule.call(this,callback,delay,...args)
    }
  })
  const errors=[], writes=[], outside=[], resources=[], annotations=[]
  let release, templates, resumeTemplates
  const gate = new Promise(resolve=>{release=resolve})
  page.on('pageerror',e=>{errors.push(e.message); console.error(e.stack)})
  page.on('console',m=>{if (m.type()==='error') console.error(m.text())})
  await page.route('**/*',async route=>{
    const req = route.request(), {origin,pathname:path,searchParams} = new URL(req.url())
    if (origin!=='https://mantle.invalid') { outside.push(origin); return route.abort() }
    if (req.method()!=='GET') writes.push(path)
    if (path==='/v1/daily/routine-templates') await templates
    if (path==='/v1/learning/visuals') {
      assert.equal(searchParams.get('space'),'db')
      await gate
    }
    if (path==='/v1/learning/books/b/annotations' && req.method()==='POST') {
      const {expected_revision,...body} = req.postDataJSON()
      annotations.push({expected_revision,...body})
      return route.fulfill({status:201,json:{...body,book_id:'b',id:'pin',orphaned:false,version:1,replies:[],section_revision:expected_revision}})
    }
    if (path==='/' || path.startsWith('/studio/')) {
      const name = path==='/'?'index.html':path.slice(8)
      resources.push(name)
      return route.fulfill({body:name==='boot.js'?'':file(name),contentType:name.endsWith('.html')?'text/html; charset=utf-8':
        name.endsWith('.js')?'application/javascript':'text/css',headers:path==='/'?
        {'Content-Security-Policy':"script-src 'self'; frame-src 'self'; object-src 'none'"}:{}})
    }
    return route.fulfill({json:data[path]??[]})
  })
  await page.goto('https://mantle.invalid/#learning/shelf')
  const item = page.locator('.shelf [data-id="b"]')
  await item.waitFor()
  assert.equal(resources.includes('visual-player.js'),false)
  await item.click()
  await page.locator('[data-live-book] .bsec').waitFor()
  assert.equal(await page.locator('[data-pending-figure]').count(),3)
  release()
  const el = page.locator('[data-live-book] iframe[data-live-visual]')
  await el.waitFor()
  assert.equal(await el.count(),1)
  assert.equal(await el.getAttribute('sandbox'),'allow-scripts')
  assert.equal(await el.getAttribute('data-live-visual'),'v')
  assert.equal(await page.getByText(/暂无可用图解/).count(),2)
  const f = el.contentFrame()
  await f.locator('#stage svg').waitFor()
  assert.equal(await f.locator('#stage').evaluate(()=>{try {return !!parent.document} catch {return false}}),false)
  assert.equal(await f.locator('#dots button').count(),4)
  await f.locator('#dots button').nth(2).click()
  assert.equal(await f.locator('#capt').textContent(),' '+spec.steps[2].say)
  await f.locator('#askhere').click()
  assert.match(await page.locator('[data-reader-pop] .ansq').innerText(),/第 3 步/)
  await page.locator('[data-qact=close]').click()
  await f.locator('#tryit').click()
  await f.locator('#controls input').fill('23')
  assert.match(await f.locator('#stage').textContent(),/23/)
  await f.locator('#askfig').click()
  await f.locator('#ask textarea').fill('查询为什么这么快？')
  await f.locator('#send').click()
  await page.getByText(/请先在生成工坊分配学习教练/).waitFor()
  await f.locator('#pinm').click()
  await f.locator('#stage').click()
  await f.locator('#note textarea').fill('核对范围扫描')
  await f.locator('#save').click()
  const editor = page.locator('[data-mform] textarea')
  await editor.waitFor()
  assert.equal(await editor.inputValue(),'核对范围扫描')
  assert.deepEqual(writes,['/v1/workspaces/bootstrap'])
  await page.locator('[data-mact="save"]').click()
  await page.locator('[data-mcard]').getByText('核对范围扫描',{exact:true}).waitFor()
  assert.equal(annotations.length,1)
  assert.equal(annotations[0].expected_revision,2)
  const {anchor} = annotations[0]
  assert.equal(anchor.kind,'visual')
  assert.equal(anchor.visual_id,'tree')
  assert.equal(anchor.block_idx,0)
  assert.equal(anchor.section_id,'s')
  assert.ok(Number.isInteger(anchor.step) && Array.isArray(anchor.elements))
  assert.ok(anchor.x>0 && anchor.x<100 && anchor.y>0 && anchor.y<100)
  const pin = f.getByRole('button',{name:'批注 1',exact:true})
  await pin.waitFor()
  await f.locator('#dots button').nth((anchor.step+1)%4).click()
  await pin.waitFor({state:'detached'})
  await page.locator('[data-mcard] [data-mact="jump"]').click()
  await pin.waitFor()
  assert.equal(await f.locator('#capn').innerText(),(anchor.step+1)+'/4')
  assert.equal(await f.locator('#controls input').inputValue(),'23')
  data['/v1/duties']['learning.extract']='coach'
  data['/v1/workspaces/bootstrap'][2].bot_ids=['coach']
  data['/v1/bots']=[{id:'coach',name:'学习教练',status:'active',runtime:{kind:'native'}}]
  await page.goto('about:blank')
  templates = new Promise(resolve=>{resumeTemplates=resolve})
  await page.goto('https://mantle.invalid/#learning/shelf')
  await item.click()
  await f.locator('#stage svg').waitFor()
  const ask = page.locator('#ask')
  await ask.evaluate(input=>{input.value='群聊原稿'})
  await f.locator('#askfig').click()
  await f.locator('#ask textarea').fill('为什么这样查找？')
  // Daily routines can finish loading while the reader is writing in the sandbox.
  const frame = await el.elementHandle()
  const response = page.waitForResponse(r=>r.url().endsWith('/v1/daily/routine-templates'))
  resumeTemplates()
  await (await response).finished()
  await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))))
  assert.equal(await frame.evaluate(node=>node.isConnected),true)
  // Exercise the minute timer without waiting a minute or sending anything outside the fixture.
  const tick = page.waitForResponse(r=>r.url().endsWith('/v1/daily/collections'))
  await page.evaluate(()=>window.refreshDaily())
  await (await tick).finished()
  await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))))
  assert.equal(await frame.evaluate(node=>node.isConnected),true)
  assert.equal(await f.locator('#ask textarea').inputValue(),'为什么这样查找？')
  await f.locator('#send').click()
  await page.waitForFunction(()=>document.getElementById('ask').value.includes('为什么这样查找？'))
  const question = await ask.inputValue()
  assert.ok(question.startsWith('《'+spec.title+'》第 '))
  await page.locator('[data-act="conv"][data-id="g"]').first().click()
  assert.equal(await ask.inputValue(),'群聊原稿')
  await page.locator('[data-act="conv"][data-id="bcoach"]').first().click()
  assert.equal(await ask.inputValue(),question)
  assert.deepEqual(writes,['/v1/workspaces/bootstrap','/v1/learning/books/b/annotations','/v1/workspaces/bootstrap'])
  assert.deepEqual(outside,[])
  assert.deepEqual(errors,[])
  console.log('Studio visual sandbox, real book, playback, prompts and annotation drafts passed offline')
} finally { await browser.close() }
