// Commands left running on a device (chat strip, own window, stop, queue panel) and the phone-like
// permission request, in the real Studio shell, offline.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fulfillLearningAsset } from './learning-asset.mjs'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id=n=>n.toString(16).padStart(8,'0')+'-0000-4000-8000-000000000123'
const owner=id(1), prefix='user:'+owner+'/domain:', project=prefix+'research/project:hub'
const bots=[['研究伙伴','partner'],['实验员','runner']].map(([name,slug],i)=>({name,slug,id:id(i+2),status:'active',projects:[project],runtime:{kind:'native'}}))
const space=(key,num,ids)=>({id:id(num),key,title:key,icon:key,scope_id:prefix+key,hub_id:prefix+key+'/project:hub',idx:num,
  hidden:false,version:1,settings:{},group_id:ids.length?id(num+20):null,bot_ids:ids,
  bots:ids.map((bot_id,i)=>({bot_id,primary:true,idx:i,pending:0,running:0,automations:0}))})
const spaces=[space('research',10,bots.map(b=>b.id)),space('learning',11,[]),space('daily',12,[])]
const ago=m=>new Date(Date.now()-m*60000).toISOString()
const messages=[{id:id(100),author_kind:'user',author_id:owner,content:[{type:'text',text:'跑一下推理'}],status:'complete',task_id:null,created_at:ago(30)},
  {id:id(101),author_kind:'bot',author_id:bots[1].id,content:[{type:'text',text:'已放到后台，结束后我接着看。'}],status:'complete',task_id:id(201),created_at:ago(28)}]
const job=(n,extra={})=>({id:id(n),device_id:id(60),device:'SSG3090',bot_id:bots[1].id,task_id:id(201),conversation_id:id(30),
  label:'v3 推理 <img src=x>',command:'python infer.py --ckpt v3.pt',cwd:'/work',admin:false,status:'running',exit_code:null,stopped_by:null,
  started_at:ago(25),due_at:ago(-20),ended_at:null,waking:false,report:null,...extra})
const jobs=[job(401)], over=job(402,{label:'下载权重',status:'failed',exit_code:2,ended_at:ago(60),started_at:ago(80),due_at:null})
const ADMIN='run as administrator `apt-get clean` in /root on 云服务器'
let approvals=[], decideStatus=0, live=true
const writes=[]
const queue={revision:1,scope_id:project,running:[],queued:[],recent:[]}
const fixtures={'/v1/auth/session':{user_id:owner,csrf_token:'fixture'},'/v1/me':{username:'fixture'},'/v1/bots':bots,
  '/v1/notifications':{items:[]},'/v1/daily/calendar':{events:[],marks:[]},'/v1/duties':{},'/v1/scopes':{items:[{id:project,kind:'project',parent_id:prefix+'research',status:'active',owner_kind:'user',owner_id:owner,title:'3DSSG'}],next_cursor:null},
  '/v1/workspaces':spaces,'/v1/workspaces/bootstrap':spaces,'/v1/research/queue':queue}
const origin='https://mantle.invalid', shots=process.env.SHOTS
const files=new Map([['/','index.html'],...['boot.js','app.js','app.css','chat-activity.js','desk-windows.js','chat-asks.js','group-chat.js','group-chat.css','queue-parts.js'].map(f=>['/studio/'+f,f])])
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const context=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1500,height:920}})
  const page=await context.newPage()
  page.setDefaultTimeout(6000)
  await page.addInitScript(()=>{window.WebSocket=class {send(){} close(){}}
    const every=window.setInterval; window.refreshers=[]
    window.setInterval=(f,ms,...a)=>{if(ms===30000)window.refreshers.push(f);return every(f,ms,...a)}})
  const errors=[]
  page.on('pageerror',err=>errors.push(err.message))
  await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url()),path=url.pathname
    if (url.origin!==origin) return route.abort()
    const asset=fulfillLearningAsset(route)
    if (asset) return asset
    if (files.has(path)) return route.fulfill({body:readFileSync(new URL('../dist/'+files.get(path),import.meta.url)),
      headers:path==='/'?{'content-security-policy':"script-src 'self'"}:{},
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('.css')?'text/css':'application/javascript'})
    if (path==='/v1/background') {
      assert.equal(url.searchParams.size,1)
      return route.fulfill({json:url.searchParams.has('scope')?[...jobs,over]:jobs})
    }
    if (path===`/v1/background/${id(401)}/log`) return route.fulfill({json:{text:'step 1\nstep 2 <b>x</b>\n',live,status:jobs[0].status}})
    if (path===`/v1/background/${id(403)}/log`) return route.fulfill({json:{text:'Epoch 82/100\n',live:true,status:'running'}})
    if (path===`/v1/background/${id(401)}/stop`) { writes.push('stop')
      Object.assign(jobs[0],{status:'stopped',stopped_by:'user',ended_at:new Date().toISOString(),waking:true}); return route.fulfill({json:jobs[0]}) }
    if (path==='/v1/approvals') return route.fulfill({json:approvals})
    if (/^\/v1\/approvals\/.*\/decide$/.test(path)) { writes.push([path.split('/')[3],req.postDataJSON().decision])
      if (decideStatus) return route.fulfill({status:decideStatus,json:{error:{code:'state_conflict',details:{reason:'offline'}}}})
      approvals=approvals.filter(a=>!path.includes(a.id)); return route.fulfill({json:{}}) }
    if (path in fixtures) return route.fulfill({json:fixtures[path]})
    if (path===`/v1/conversations/${id(30)}/messages`) return route.fulfill({json:messages})
    return route.fulfill({json:[]})
  })
  const shot=name=>shots?page.screenshot({path:`${shots}/jobs-${name}.png`}):null
  const refresh=()=>page.evaluate(()=>window.refreshers.forEach(f=>f()))
  await page.goto(origin+'/',{waitUntil:'networkidle'})

  // In the chat: what runs, where and since when. The bot itself is free.
  const row=page.locator('#askJobs [data-job]'), win=page.locator('#mjob')
  await row.waitFor()
  assert.match(await row.innerText(),/v3 推理 <img src=x>[\s\S]*SSG3090 后台[\s\S]*日志[\s\S]*停止/)
  // Apart from what the bot is doing now, so talking to it does not look like talking into the training.
  assert.equal(await page.locator('#askWork:visible').count(),0)
  await shot('chat')

  // Trainings say which epoch they are at. Several take one line until opened.
  jobs.push(job(403,{label:'降低学习率',gpus:[1],gpu_name:'RTX 3090',epoch:82,epochs:100,variant_id:id(700)}),job(404,{label:'预训练复现',epoch:7,epochs:null}))
  const fold=page.locator('#askJobs [data-jobs-fold]')
  await fold.waitFor({timeout:12000})
  assert.match(await fold.innerText(),/后台 3 个[\s\S]*降低学习率 82\/100（GPU 1） · 预训练复现 7/)
  assert.equal(await row.count(),0)
  await shot('folded')
  await fold.click()
  assert.equal(await row.count(),3)
  assert.match(await row.nth(1).innerText(),/SSG3090 · GPU 1[\s\S]*第 82\/100 轮/)
  await row.nth(1).getByRole('button',{name:'日志'}).click()
  await win.getByText('实验员 · SSG3090 · GPU 1 · RTX 3090').waitFor()
  await page.keyboard.press('Escape'); await win.waitFor({state:'detached'})
  assert.equal(await fold.getAttribute('aria-expanded'),'true')
  // Where it runs is never cut off, however narrow the chat is.
  assert.equal(await row.nth(1).locator('small').evaluate(e=>e.scrollWidth<=e.clientWidth),true)
  await shot('open')
  await refresh()
  await page.locator('[data-live-queue]').getByText('第 82/100 轮').waitFor()
  assert.equal(await page.locator('[data-live-queue] [data-research-variant]').count(),1)
  assert.equal(await page.locator('[data-live-queue] [data-hand^="job:"]').count(),2)
  assert.match(await page.locator('[data-live-queue]').innerText(),/SSG3090 · GPU 1 · 实验员/)
  await shot('lanes')
  jobs.splice(1)
  await fold.waitFor({state:'detached',timeout:12000})
  await refresh(); await page.locator('[data-live-queue] [data-research-variant]').waitFor({state:'detached'})

  // Its own window, with the log as text; it can be moved and closes with Escape.
  await row.getByRole('button',{name:'日志'}).click()
  await win.locator('.jlog',{hasText:'step 2 <b>x</b>'}).waitFor()
  assert.match(await win.innerText(),/v3 推理[\s\S]*实验员 · SSG3090[\s\S]*运行中[\s\S]*python infer\.py/)
  assert.equal(await win.locator('img,.jlog b').count(),0)
  const at=()=>win.evaluate(e=>[e.offsetLeft,e.offsetTop]), was=await at(), grip=await win.locator('header b').boundingBox()
  await page.mouse.move(grip.x+20,grip.y+6); await page.mouse.down(); await page.mouse.move(grip.x-60,grip.y-34,{steps:4}); await page.mouse.up()
  assert.notDeepEqual(await at(),was)
  await shot('window')
  await page.keyboard.press('Escape')
  await win.waitFor({state:'detached'})

  // The queue panel lists it under 运行中 and what ended under 最近完成, though no training was queued.
  const panel=page.locator('[data-live-queue]')
  await panel.locator('[data-job]').first().waitFor()
  const text=await panel.innerText()
  assert.match(text,/运行中\s*1[\s\S]*v3 推理[\s\S]*SSG3090 · 实验员/); assert.match(text,/下载权重\s+失败，退出码 2[\s\S]*用时/)
  assert.doesNotMatch(text,/没有在跑的实验/)
  assert.equal(await panel.locator('img').count(),0)
  await shot('queue')

  // Stopping asks first; the row then says who stopped it.
  page.once('dialog',d=>{assert.match(d.message(),/停止「v3 推理/); void d.accept()})
  await panel.locator('[data-job-stop]').click()
  await panel.getByText(/已停止（你停的）/).waitFor()
  assert.deepEqual(writes,['stop'])
  await page.locator('#askJobs [data-job]',{hasText:'正在叫醒 实验员'}).waitFor()

  // Finished commands stay visible while the owner decides. No automatic continuation yet.
  jobs.push(job(405,{label:'验证',status:'failed',exit_code:1,ended_at:ago(1),waking:false,analysing:true}))
  await fold.waitFor({timeout:12000})
  assert.match(await fold.innerText(), /后台 2 个 · 1 个等你答复/)
  if (await fold.getAttribute('aria-expanded')!=='true') await fold.click()
  assert.match(await row.nth(1).innerText(), /失败，退出码 1，等你答复后继续/)
  assert.doesNotMatch(await row.nth(1).innerText(), /正在叫醒|正要分析/)
  assert.deepEqual(writes,['stop'])

  // Missing rights come up by themselves, like on a phone.
  const pop=page.locator('#mperm')
  approvals=[{id:id(501),bot_id:bots[1].id,op:'shell.exec',path:'/',created_at:ago(0),task_id:id(201),summary:ADMIN}]
  await refresh(); await pop.waitFor()
  assert.match(await pop.innerText(),/允许「实验员」在「云服务器」使用管理员权限？[\s\S]*root[\s\S]*apt-get clean[\s\S]*只允许这次[\s\S]*以后都允许[\s\S]*不允许[\s\S]*稍后再说/)
  assert.doesNotMatch(await pop.innerText(),/May|administrator/)
  await shot('admin')
  decideStatus=409
  await pop.getByRole('button',{name:'只允许这次'}).click()
  await page.getByText('设备不在线，连上后再允许').waitFor()
  assert.ok(await pop.isVisible())
  decideStatus=0
  await pop.getByRole('button',{name:'以后都允许'}).click()
  await pop.waitFor({state:'detached'})
  assert.deepEqual(writes.at(-1),[id(501),'always'])

  approvals=[{id:id(502),bot_id:bots[1].id,op:'client.sdk',path:'/',created_at:ago(0),task_id:id(201),summary:'use the experiment SDK on SSG3090'}]
  await refresh(); await pop.waitFor()
  assert.match(await pop.innerText(),/允许「实验员」在「SSG3090」使用实验 SDK？/)
  assert.equal(await pop.getByRole('button',{name:'以后都允许'}).count(),0)
  await shot('sdk')
  await page.setViewportSize({width:390,height:800})
  const box=await pop.boundingBox()
  assert.ok(box.x>=0&&box.x+box.width<=390,JSON.stringify(box))
  await shot('sdk-phone')
  // Later means later: it stays in the inbox and does not come back up.
  await pop.getByRole('button',{name:'稍后再说'}).click()
  await page.waitForTimeout(2500)
  assert.equal(await pop.count(),0)
  assert.equal(writes.length,3)
  assert.deepEqual(errors,[])
  console.log('background jobs and permission requests ok')
} finally { await browser.close() }
