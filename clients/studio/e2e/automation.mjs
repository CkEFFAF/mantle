// W-03. Exercise a built Studio against an intercepted API. No live session or network.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id=n=>n.toString(16).padStart(8,'0')+'-0000-4000-8000-000000000123'
const user=id(1), lab=id(2), tutor=id(3), extra=id(4)
const bots=['实验员 <img>','教练','未分配'].map((name,index)=>({id:id(index+2),name,status:'active',runtime:{kind:'native'}}))
const workspaces=['research','learning','daily'].map((key,idx)=>{
  const bot_ids=[[lab],[tutor],[]][idx]
  return {id:id(10+idx),scope_id:'user:'+user+'/domain:'+key,hub_id:'user:'+user+'/domain:'+key+'/project:hub',
    icon:key,idx,key,title:['科研','学习','日常'][idx],bot_ids,group_id:null,version:1,hidden:false,
    settings:idx===0?{'automation.paused':true}:{},bots:bot_ids.map(bot_id=>({bot_id,primary:true,idx:0,automations:9,pending:0,running:0}))}
})
const now=Date.now(), future=new Date(now+3600000).toISOString(), past=new Date(now-60000).toISOString()
const empty={schedule:0,remind:0,event:0,next_fire_at:null,last_fired_at:null,last_result:null,failure_streak:0}
const failed={last_fired_at:past,last_result:'failed',failure_streak:2}
const summary={...empty,schedule:1,event:2,remind:1,next_fire_at:future,...failed}
const item=(i,bot_id,source,kind,name,changes={})=>({id:id(40+i),bot_id,source,kind,name,
  enabled:true,last_result:null,last_fired_at:null,next_fire_at:null,failure_streak:0,...changes})
const overview={
  research:{workspace:id(10),key:'research',summary,bots:[{...summary,event:1,bot_id:lab}],items:[
    item(1,lab,'trigger','schedule','实验汇总 <img>',{next_fire_at:future}),
    item(2,lab,'trigger','webhook','失败的触发器',failed),
    item(3,lab,'reminder','remind','论文复核',{next_fire_at:new Date(now+48*3600000).toISOString()}),
    item(4,null,'research_rule','event','工作面科研规则',{last_fired_at:past,last_result:'needs_approval'}),
    item(5,lab,'trigger','absence','暂不运行',{enabled:false,next_fire_at:future}),
    item(8,lab,'reminder','remind','暂停的历史提醒',{enabled:false,last_result:'paused',last_fired_at:past}),
    item(9,lab,'reminder','remind','结束的历史提醒',{enabled:false,last_result:'done',last_fired_at:past}),
  ]},
  learning:{workspace:id(11),key:'learning',summary:{...empty,schedule:1},
    bots:[{...empty,bot_id:tutor,schedule:1}],items:[item(6,tutor,'trigger','schedule','仅学习工作面')]},
  daily:{workspace:id(12),key:'daily',summary:empty,bots:[],items:[]},
}
overview.all={workspace:null,key:null,summary:{...summary,schedule:2,event:3},
  bots:[...overview.research.bots,...overview.learning.bots,{...empty,bot_id:extra,event:1}],
  items:[...overview.research.items,...overview.learning.items,item(7,extra,'trigger','absence','未分配的触发器')]}
const fixtures={'/v1/auth/session':{user_id:user,csrf_token:'fixture'},'/v1/me':{username:'fixture'},
  '/v1/bots':bots,'/v1/notifications':{items:[]},'/v1/workspaces/bootstrap':workspaces,'/v1/workspaces':workspaces,
  '/v1/daily/calendar':{events:[],marks:[]},'/v1/duties':{},'/v1/scopes':{items:[],next_cursor:null}}
const origin='https://mantle.invalid'
const files=new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],['/studio/app.css','app.css']])
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const context=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1500,height:920}})
  const page=await context.newPage()
  page.setDefaultTimeout(4500)
  await page.addInitScript(()=>{window.WebSocket=class {send(){} close(){}}})
  let release,delay=false,mode='ok'
  const errors=[],reads=[],writes=[],pages=[]
  const daily=workspaces[2], group=id(83)
  const trigger=(num,target,name)=>({id:id(num),bot_id:tutor,name,kind:'schedule',enabled:true,version:3,
    task_template:{conversation_id:target,description:'日常 <img>'},spec:{cron:'0 8 * * *'},next_fire_at:future})
  const current=trigger(301,group,'今日例程 <img>'), previous=trigger(302,id(84),'原群例程')
  const unrelated=Array.from({length:200},(_,i)=>trigger(100+i,id(85),'别处的定时任务'))
  const dailyRows=[current,previous]
  function dailyProjection() {
    const enabled=dailyRows.filter(t=>t.enabled).length
    const state={...empty,schedule:enabled,next_fire_at:enabled?future:null}
    return {...overview.daily,summary:state,bots:[{...state,bot_id:tutor}],
      items:dailyRows.map(t=>({...item(0,tutor,'routine','schedule',t.name),id:t.id,enabled:t.enabled,next_fire_at:t.enabled?future:null}))}
  }
  page.on('pageerror',err=>{errors.push(err.message);console.error(err.stack)})
  await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url()),path=url.pathname
    if (url.origin!==origin) return route.abort()
    const learningAsset = fulfillLearningAsset(route)
    if (learningAsset) return learningAsset
    if (files.has(path)) return route.fulfill({
      body:readFileSync(new URL('../dist/'+files.get(path),import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('.css')?'text/css':'application/javascript',
    })
    if (path in fixtures) return route.fulfill({json:fixtures[path]})
    if (path==='/v1/triggers/'+previous.id && req.method()==='PATCH') {
      if (req.headers()['x-csrf-token']!=='fixture') errors.push('csrf')
      writes.push(req.postDataJSON())
      previous.enabled=false; previous.version++
      return route.fulfill({json:previous})
    }
    if (req.method()!=='GET') errors.push(path)
    if (path==='/v1/triggers') {
      pages.push(url.searchParams.get('after'))
      assert.equal(url.searchParams.get('limit'),'200')
      return route.fulfill({json:url.searchParams.has('after')?dailyRows:unrelated})
    }
    if (path!=='/v1/automation/overview') return route.fulfill({json:[]})
    const scope=url.searchParams.get('workspace')??'all'
    reads.push(scope)
    if (scope==='learning' && delay) {
      delay=false
      await new Promise(resolve=>{release=resolve})
    }
    if (mode==='failed') return route.fulfill({status:503,json:{}})
    if (scope==='daily' && daily.group_id) return route.fulfill({json:dailyProjection()})
    return route.fulfill({json:mode==='wrong'?overview.research:overview[scope]})
  })
  await page.goto(origin+'/',{waitUntil:'networkidle'})
  const top=page.locator('#top [data-auto-part=top]')
  const side=page.locator('#side .conv')
  const settings=page.locator('#mgmt')
  const panel=settings.locator('[data-auto-part=overview]')
  const tab=scope=>settings.locator('[data-w="'+scope+'"]')
  const refresh=settings.locator('[data-automation-refresh]')
  await top.getByRole('button',{name:/定时 1 · 提醒 1 · 事件唤醒 2/}).waitFor()
  assert.equal(await page.locator('#top .nextchip').isVisible(),false)
  assert.deepEqual(await side.first().locator('i').allTextContents(),['1','1','2'])
  assert.deepEqual(await side.nth(1).locator('i').allTextContents(),['1','1','1'])
  assert.match(await side.nth(1).locator('.abadge').getAttribute('title'),/下次 .*最近 .*失败 · 单项最多连续失败 2 次/)
  await page.locator('#side [data-act=side]:visible').click()
  assert.deepEqual(await page.locator('#side .rail-conv .adot').allTextContents(),['4','3'])
  await page.locator('#side [data-act=side]:visible').click()
  await top.getByRole('button').click()
  await panel.getByText('工作面科研规则').waitFor()
  assert.equal(await tab('research').getAttribute('aria-selected'),'true')
  assert.match(await panel.locator('tr').filter({hasText:'暂停的历史提醒'}).innerText(),/已暂停.*已派发/)
  assert.match(await panel.locator('tr').filter({hasText:'结束的历史提醒'}).innerText(),/已完成.*已结束/)
  assert.deepEqual(await panel.locator('.mstats b').allTextContents().then(a=>a.slice(0,3)),['1','1','2'])
  assert.match(await panel.innerText(),/已暂停自动触发/)
  assert.equal(await panel.locator('.t24').count(),1)
  assert.match(await panel.locator('.t24').innerText(),/实验汇总 <img>/)
  assert.match(await panel.locator('table').innerText(),/失败 · 连续失败 2 次/)
  assert.match(await panel.innerText(),/待审批/)
  assert.equal(await panel.locator('input,button,img,script').count(),0)
  await settings.locator('[data-act=mOpen][data-s=bots]').click()
  await settings.locator('.botc .abadge').first().waitFor()
  assert.deepEqual(await settings.locator('.botc .abadge i').allTextContents(),['1','1','1'])
  await settings.locator('[data-act=mOpen][data-s=auto]').click()
  delay=true
  await tab('learning').click()
  await panel.getByRole('status').waitFor()
  await tab('daily').click()
  await panel.getByText('此范围暂无自动化记录。').waitFor()
  assert.ok(release)
  const late=page.waitForResponse(r=>r.url().endsWith('workspace=learning'))
  release()
  await (await late).finished()
  await page.waitForLoadState('networkidle')
  assert.doesNotMatch(await panel.innerText(),/工作面科研规则|仅学习工作面|每日简报/)
  await tab('all').click()
  await panel.getByText('未分配的触发器').waitFor()
  assert.match(await settings.innerText(),/全局去重/)
  await tab('learning').click()
  await panel.getByText('仅学习工作面').waitFor()
  mode='wrong'
  await refresh.click()
  await panel.getByRole('alert').waitFor()
  assert.doesNotMatch(await panel.innerText(),/工作面科研规则|仅学习工作面/)
  mode='failed'
  await refresh.click()
  await panel.getByRole('alert').waitFor()
  assert.equal(await panel.locator('.autot,.t24').count(),0)
  mode='ok'
  await refresh.click()
  await panel.getByText('仅学习工作面').waitFor()
  await settings.locator('[data-act=mClose]').click()
  await page.locator('.ws-list [data-ws=learning]').click()
  assert.deepEqual(await top.locator('i').allTextContents(),['1'])
  assert.deepEqual(await side.nth(1).locator('.abadge i').allTextContents(),['1'])
  await top.getByRole('button').click()
  assert.equal(await tab('learning').getAttribute('aria-selected'),'true')
  await panel.getByText('仅学习工作面').waitFor()
  assert.ok(reads.includes('all') && reads.includes('daily') && reads.includes('learning'))
  // Same bot, three destinations. Only the two authenticated daily routines appear.
  Object.assign(daily,{group_id:group,bot_ids:[tutor],bots:[{bot_id:tutor,idx:0,primary:false,automations:2,pending:0,running:0}]})
  await page.reload({waitUntil:'networkidle'})
  await page.locator('.ws-list [data-ws=daily]').click()
  const sidebar=page.locator('#side [data-act=rtOpen]')
  await sidebar.nth(1).waitFor()
  assert.ok(pages.includes(unrelated.at(-1).id))
  assert.deepEqual(await sidebar.evaluateAll(list=>list.map(el=>el.dataset.id)),[current.id,previous.id])
  await sidebar.nth(1).click()
  const prior=page.locator('.ops.rtops')
  const toggle=prior.locator('input.rtOn')
  await prior.getByText(/收件人为原日常群聊/).waitFor()
  assert.equal(await prior.locator('[data-act=rtRun]').isDisabled(),true)
  await toggle.uncheck()
  await page.waitForFunction(()=>document.querySelector('.ops.rtops .rtOn')?.disabled)
  assert.deepEqual(writes,[{version:3,enabled:false}])
  await sidebar.first().click()
  assert.equal(await prior.locator('[data-act=rtRun]').isEnabled(),true)
  await prior.locator('[data-v=edit]').click()
  await prior.locator('[data-rtform]').waitFor()
  assert.equal(await prior.locator('img,[data-act=toast]').count(),0)
  mode='failed'
  await page.reload({waitUntil:'networkidle'})
  await sidebar.first().waitFor()
  assert.deepEqual(await sidebar.evaluateAll(list=>list.map(el=>el.dataset.id)),[current.id])
  // Empty live results must not re-enable sample actions.
  mode='ok'; dailyRows.length=0
  await page.reload({waitUntil:'networkidle'})
  await page.locator('#side [data-p=routines]').first().click()
  await prior.getByText('当前日常群聊暂无例程。').waitFor()
  assert.equal(await prior.locator('[data-act=rtRun],.rtOn').count(),0)
  assert.deepEqual(errors,[])
  console.log('PASS Studio automation overview: scoped badges, 24h timeline, late responses, failures and global scope')
} finally {await browser.close()}
