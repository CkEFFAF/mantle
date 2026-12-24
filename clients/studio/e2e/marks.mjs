// The icon of each kind of work, and bots chosen by face and name, in the real Studio shell, offline (0015 §5.4).
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fulfillLearningAsset } from './learning-asset.mjs'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id=n=>n.toString(16).padStart(8,'0')+'-0000-4000-8000-000000000456'
const owner=id(1), root='user:'+owner, at='2026-12-22T09:00:00Z'
const bots=[['研究伙伴','research-partner'],['实验员','lab-runner'],['学习教练','study-coach'],['自建助手','mine']].map(([name,slug],i)=>({id:id(i+2),name,slug,status:'active',role:'',version:1,
  instructions:'',projects:[],runtime:{kind:'native'},model_profiles:{},allowed_devices:[],home_device:null}))
bots.push({...bots[3],id:id(9),name:'停用的',slug:'off',status:'paused'})
const titles=[['复现 v3，三个 seed',1,'flask'],['分析实验结果',1,'chart'],['论文草稿：方法一节',0,'draft'],['读 Edge-Aware',0,'book'],['第 3 章出题',2,'exam'],['画一张注意力图解',2,'image'],
  ['翻译摘要',0,'lang'],['改写第 2 节',2,'wand'],['本周周报',0,'report'],['随便聊聊',3,null],['随便聊聊',1,'flask']]
const tasks=titles.map(([title,b],i)=>({id:id(200+i),bot_id:bots[b].id,scope_id:root+'/domain:research',title,status:'running',created_at:at}))
const members=bots.slice(0,4).map(b=>b.id)
const spaces=[['research','科研'],['learning','学习'],['daily','日常']].map(([key,title],i)=>({id:id(20+i),key,title,icon:key,scope_id:root+'/domain:'+key,hub_id:root+'/domain:'+key+'/project:hub',idx:i,
  hidden:false,version:1,settings:{},group_id:id(30+i),bot_ids:members,bots:members.map((bot_id,n)=>({bot_id,primary:true,idx:n,pending:0,running:0,automations:0}))}))
const fixtures={'/v1/auth/session':{user_id:owner,csrf_token:'fixture'},'/v1/me':{username:'fixture'},'/v1/bots':bots,'/v1/tasks':tasks,
  '/v1/daily/calendar':{events:[],marks:[]},'/v1/scopes':{items:[],next_cursor:null},'/v1/learning/shelf':[],
  '/v1/learning/spaces':[{id:'space',title:'真实空间',kind:'research'}],'/v1/learning/graph':{nodes:[],memberships:[],links:[],suggestions:[]},
  '/v1/duties':Object.fromEntries(['extract','outline','write','visual','check','voice'].map(n=>['learning.'+n,null])),
'/v1/workspaces':spaces,'/v1/workspaces/bootstrap':spaces}
const origin='https://mantle.invalid', writes=[], errors=[]
const files=new Map([['/','index.html'],...['boot.js','app.js','app.css','marks.js','notices.js','desk.js','desk.css','desk-windows.js'].map(f=>['/studio/'+f,f])])
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const page=await (await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1500,height:920},hasTouch:true,colorScheme:process.env.DARK?'dark':'light'})).newPage()
  page.setDefaultTimeout(6000)
  await page.addInitScript(()=>{window.WebSocket=class {send(){} close(){}}})
  page.on('pageerror',e=>errors.push(e.message))
  await page.route('**/*',route=>{
    const req=route.request(),url=new URL(req.url()),path=url.pathname
    if (url.origin!==origin) return route.abort()
    const asset=fulfillLearningAsset(route)
    if (asset) return asset
    if (files.has(path)) return route.fulfill({body:readFileSync(new URL('../dist/'+files.get(path),import.meta.url)),headers:path==='/'?{'content-security-policy':"script-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'"}:{},
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('.css')?'text/css':'application/javascript'})
    if (req.method()!=='GET' && !(path in fixtures)) { writes.push([req.method(),path,req.postDataJSON()]); return route.fulfill({json:req.postDataJSON()||{}}) }
    return route.fulfill({json:fixtures[path]??[]})
  })
  const shot=name=>process.env.SHOT&&page.screenshot({path:process.env.SHOT+'-'+name+'.png'})
  await page.goto(origin+'/',{waitUntil:'networkidle'})

  // Each kind of work has its own icon; without a clue in the title, the bot's trade decides, or there is none.
  await page.locator('#top [data-win=tasks]').click()
  const list=page.locator('.fwin b[data-work]')
  await list.first().waitFor()
  await page.locator('.fwin .wki').first().waitFor()
  assert.deepEqual(await list.evaluateAll(l=>l.map(e=>[e.textContent,e.querySelector('.wki')?.dataset.kind||null])),titles.map(([t,,k])=>[t,k]))
  assert.equal(await list.first().locator('.wki').getAttribute('title'),'实验')
  // Drawing again leaves one icon each.
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  assert.equal(await list.first().locator('.wki').count(),1)
  await shot('tasks')

  // The bot list says what each is on, with the same icon.
  assert.equal(await page.locator('#side .conv [data-work]').count(),4)
  assert.ok(await page.locator('#side .conv [data-work] .wki').count()>=3)

  // Asking a bot: the face beside its name, closed and open.
  await page.locator('#fwins [data-fwin-close]').click()
  await page.locator('[data-win=ask]').first().click()
  const pick=page.locator('#xmTo'), menu=page.locator('#botpick'), row=n=>menu.locator('[role=option]').nth(n)
  await pick.waitFor()
  assert.match(await pick.evaluate(e=>getComputedStyle(e).backgroundImage),/^url\("data:image\/svg/)
  await pick.click()
  await menu.waitFor()
  assert.deepEqual(await menu.locator('b').allTextContents(),bots.slice(0,4).map(b=>b.name))
  assert.equal(await menu.locator('.av svg.fc').count(),4)
  assert.equal(await menu.locator('[aria-selected=true]').count(),1)
  await shot('picker')
  assert.equal(await page.locator('.qasug button').count(),3)
  assert.equal(await page.locator('.qasug svg').count(),0)
  const before=await pick.evaluate(e=>getComputedStyle(e).backgroundImage)
  await row(1).click()
  assert.equal(await menu.count(),0)
  assert.equal(await pick.evaluate(e=>e.selectedOptions[0].text),'实验员')
  assert.notEqual(await pick.evaluate(e=>getComputedStyle(e).backgroundImage),before)
  // Keys: open, move, type, leave without a change.
  await pick.focus(); await page.keyboard.press('Enter'); await menu.waitFor()
  await page.keyboard.press('ArrowDown'); await page.keyboard.press('Enter')
  assert.equal(await pick.evaluate(e=>e.selectedOptions[0].text),'学习教练')
  await pick.focus(); await page.keyboard.press('Enter'); await page.keyboard.press('Home'); await page.keyboard.press('Escape')
  assert.equal(await menu.count(),0)
  assert.equal(await pick.evaluate(e=>e.selectedOptions[0].text),'学习教练')
  assert.equal(await page.locator('.fwin #xmTo').count(),1)
  // A finger opens the same list, and a click elsewhere closes it.
  await pick.tap(); await menu.waitFor()
  await page.mouse.click(700,500)
  await menu.waitFor({state:'detached'})
  // A list of other things keeps the browser's own menu.
  await page.locator('#laySel').click()
  assert.equal(await menu.count(),0)
  assert.equal(await page.locator('#laySel').evaluate(e=>e.classList.contains('fsel')),false)
  await page.keyboard.press('Escape')

  // The learning workshop: an icon per duty, "nobody" as a choice, a bot that cannot be chosen stays so.
  await page.locator('[data-act="ws"][data-ws="learning"]').first().click()
  await page.locator('[data-act="lNew"]:visible').first().click()
  await page.locator('#nwT').fill('测试')
  const duty=page.locator('select[data-act=nwAg]')
  for (let i=0;i<4&&!await duty.count();i++) await page.locator('[data-act="nwNext"]:visible').click()
  assert.deepEqual(await page.locator('th b[data-work]').evaluateAll(l=>l.map(e=>e.querySelector('.wki')?.dataset.kind)),['layers','outline','draft','image','speaker','review'])
  await duty.first().click()
  await menu.waitFor()
  assert.deepEqual(await menu.locator('h6').allTextContents(),['学习成员'])
  assert.equal(await row(0).innerText(),'未分配')
  assert.deepEqual((await row(3).innerText()).split('\n').map(t=>t.trim()).filter(Boolean),['学习教练','内置模型 · 默认'])
  await shot('duty')
  await row(3).click()
  assert.equal(await duty.first().inputValue(),bots[2].id)
  // Buttons that start work carry the icon, the plain ones do not, and new ones get it as they appear.
  const icons=await page.evaluate(async()=>{const box=document.createElement('div');document.body.append(box)
    box.innerHTML=['提交到队列','重写这一节','做成复习卡','开始考核','生成周报','取消','保存','关闭'].map(t=>`<button class="btn">${t}</button>`).join('')
    await Promise.resolve(); const seen=[...box.children].map(b=>!!b.querySelector('svg')), text=box.innerText; box.remove(); return [seen,/提交到队列/.test(text)]})
  assert.deepEqual(icons,[[true,true,true,true,true,false,false,false],true])
  assert.deepEqual(errors,[])
  console.log('marks ok')
} finally { await browser.close() }
