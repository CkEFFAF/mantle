// W-06. Exercise a built Studio against an intercepted API. No live session or network.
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
const fixtures={'/v1/auth/session':{user_id:user,csrf_token:'fixture'},'/v1/me':{username:'fixture'},
  '/v1/bots':bots,'/v1/notifications':{items:[]},'/v1/workspaces/bootstrap':workspaces,'/v1/workspaces':workspaces,
  '/v1/daily/calendar':{events:[],marks:[]},'/v1/duties':{},'/v1/scopes':{items:[],next_cursor:null}}
const origin='https://mantle.invalid'
const files=new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/memory-access.js','memory-access.js'],['/studio/app.js','app.js'],['/studio/app.css','app.css']])
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const context=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1500,height:920}})
  const page=await context.newPage()
  page.setDefaultTimeout(4500)
  await page.addInitScript(()=>{window.WebSocket=class {send(){} close(){}}})

  const errors=[],writes=[]
  let pending=true, approved=false, stepped=false, slow=false,release
  let item={owner_kind:'user',owner_id:user,id:id(99),content:'测试内容 <img src=x>',version:4,status:'active',
    sensitivity:'sensitive',kind:'fact',tier:'confirmed',readers:{mode:'bots',bot_ids:[lab]}}
  const data=()=>({items:[item],next_cursor:null,grants:pending?[{memory_id:item.id,bot_id:lab,run_id:id(98),version:item.version,state:'pending'}]:approved?[{memory_id:item.id,bot_id:lab,run_id:null,version:item.version,state:'approved'}]:[]})
  page.on('pageerror',err=>{errors.push(err.message);console.error(err.stack)})
  await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url()),path=url.pathname
    if (url.origin!==origin) return route.abort()
    if (files.has(path)) return route.fulfill({
      body:readFileSync(new URL('../dist/'+files.get(path),import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('.css')?'text/css':'application/javascript',
    })
    if (path in fixtures) return route.fulfill({json:fixtures[path]})

    if (path==='/v1/automation/overview') {
      const scope=url.searchParams.get('workspace'),summary={schedule:1,remind:0,event:0,next_fire_at:null,last_fired_at:null,last_result:null,failure_streak:0}
      return route.fulfill({json:{workspace:workspaces.find(w=>w.key===scope)?.id,key:scope,summary,bots:[],items:[]}})
    }
    if(path==='/v1/memory/access'){
      const ws=url.searchParams.get('workspace')
      if(slow){slow=false;await new Promise(resolve=>{release=resolve})}
      return route.fulfill({json:ws==='learning'?{items:[],next_cursor:null,grants:[]}:data()})
    }
    if(req.method()!=='GET' && req.headers()['x-csrf-token']!==(stepped?'renewed':'fixture')) errors.push('CSRF '+path)
    if(path==='/v1/memory/'+item.id){
      if(req.method()==='PATCH'){
        const body=req.postDataJSON();writes.push(body)
        item={...item,...body,version:item.version+1}
      }
      return route.fulfill({json:item})
    }
    if(path==='/v1/memory/'+item.id+'/sensitive-grants'){
      const body=req.postDataJSON()
      if(!stepped)return route.fulfill({status:401,json:{error:{code:'step_up_required'}}})
      pending=false;approved=body.mode==='always';writes.push(body);return route.fulfill({status:204})
    }
    if(path==='/v1/auth/step-up'){
      stepped=true;return route.fulfill({status:204,headers:{'X-CSRF-Token':'renewed'}})
    }
    return route.fulfill({json:[]})
  })
  await page.goto(origin+'/',{waitUntil:'networkidle'})
  const settings=page.locator('#mgmt'),panel=settings.locator('[data-memory-access]')
  await page.locator('#top [data-auto-part=top] button').click()
  await settings.locator('[data-act=mOpen][data-s=memory]').click()
  await panel.locator('[data-mem-id]').waitFor()
  assert.equal(await panel.locator('img').count(),0)
  const click=k=>panel.locator('[data-mem-op='+k+']').click()
  await click('pending');await click('review')
  await panel.locator('.mdet').getByText(/测试内容/).waitFor()
  assert.match(await panel.locator('.mdet').textContent(),/测试内容/)
  await click('always')
  await page.locator('#vstep input').fill('fixture-only')
  await page.locator('#vstep button[type=submit]').click()
  await panel.getByText('已长期允许').waitFor()
  await click('review')
  await click('revoke')
  await panel.getByText('暂无敏感读取申请或授权').waitFor()
  assert.deepEqual(writes,[{mode:'always',version:4,bot_id:lab,run_id:id(98)},{mode:'revoke',version:4,bot_id:lab,run_id:null}])
  await click('browse')
  await panel.locator('[name=mode]').selectOption('none')
  await click('save')
  await panel.getByText('权限已更新。').waitFor()
  assert.deepEqual(writes[2],{version:4,readers:{mode:'none'},sensitivity:'sensitive'})
  slow=true
  await click('refresh')
  for(let i=0;!release&&i<40;i++)await page.waitForTimeout(20)
  assert.ok(release)
  await settings.locator('[data-w=learning]').click()
  await panel.getByText('没有符合的记忆').waitFor()
  release()
  await page.waitForTimeout(100)
  assert.doesNotMatch(await panel.textContent(),/测试内容/)
  assert.deepEqual(errors,[])
  console.log('PASS Studio sensitive memory: scope, review, step-up, revocation, CSRF refresh, readers and stale responses')
} finally {await browser.close()}
