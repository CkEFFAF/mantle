// Run the built Studio offline. Reminders stay bound to a real project and native Bot.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id=n=>'00000000-0000-4000-8000-'+n.toString(16).padStart(12,'0')
const owner=id(1), prefix='user:'+owner+'/domain:', parent=prefix+'research'
const hub=parent+'/project:hub', other=parent+'/project:other'
const scopes=[hub,other].map((scope,i)=>({id:scope,kind:'project',parent_id:parent,status:'active',
  owner_kind:'user',owner_id:owner,title:['光谱研究','代数研究'][i]}))
const bot=(n,name,projects,kind='native')=>({id:id(n),name,projects,status:'active',tools:['bot.remind'],version:1,executor:{kind}})
const active=bot(2,'项目实验员 <img src=x>',[hub,other])
const local=bot(3,'本地执行者',[hub],'local_agent'), hidden=bot(4,'其他成员',[other])
const fixtures={
  '/v1/auth/session':{user_id:owner,csrf_token:'fixture'},
  '/v1/me':{username:'fixture'},
  '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>
    ({key,scope_id:prefix+key,hub_id:prefix+key+'/project:hub',bot_ids:[],group_id:null})),
  '/v1/daily/calendar':{events:[],marks:[]},'/v1/duties':{},'/v1/notifications':{items:[]},
  '/v1/scopes':{items:scopes,next_cursor:null},'/v1/bots':[active,local,hidden],
}
const candidate={id:id(10),scope_id:hub,bot_id:active.id,run_id:id(11),created_at:'2026-12-21T00:00:00Z',
  due_at:'2026-12-21T01:00:00Z',note:'复查曲线 <img src=x>',context_refs:[id(12)],
  status:'pending',version:1,task_id:null,task_status:null,advice:null}
const done={...candidate,id:id(13),version:3,task_id:id(14),status:'dispatched',task_status:'done',advice:'复查建议 <script>unsafe()</script>'}
const items=[candidate,done,{...candidate,id:id(15),due_at:'2026-12-21T00:01:00Z'},
  {...candidate,id:id(16),status:'budget_exceeded',version:3}]
const origin='https://mantle.invalid', path='/v1/research/reminders'
const files=new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],['/studio/app.css','app.css']])
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const context=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1410,height:890}})
  const page=await context.newPage()
  page.setDefaultTimeout(4200)
  await page.clock.setFixedTime(new Date('2026-12-21T00:30:00Z'))
  await page.addInitScript(()=>{
    Object.defineProperty(navigator,'onLine',{get:()=>true})
    window.WebSocket=class {
      constructor() { window.socket=this;queueMicrotask(()=>this.onopen?.()) }
      send() {}
      close() {}
    }
  })
  const writes=[],reads=[],errors=[]
  let mode='ok',release
  page.on('pageerror',err=>errors.push(err.message))
  await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url()),p=url.pathname
    if (url.origin!==origin) return route.abort()
    if (files.has(p)) return route.fulfill({
      body:readFileSync(new URL('../dist/'+files.get(p),import.meta.url)),
      contentType:p==='/'?'text/html; charset=utf-8':p.endsWith('.css')?'text/css':'application/javascript',
    })
    const reply=(json,status=200)=>route.fulfill({json,status})
    if (p in fixtures) return reply(fixtures[p])
    if (req.method()==='GET' && p===path) {
      reads.push(Object.fromEntries(url.searchParams))
      if (mode==='foreign') return reply([{...candidate,scope_id:other,note:'跨项目记录'}])
      if (mode==='wrong') return reply([{...candidate,bot_id:hidden.id,note:'其他 Bot 记录'}])
      if (mode==='late') await new Promise(resolve=>{release=resolve})
      return reply(url.searchParams.get('scope')===hub?items:[])
    }
    if (req.method()==='POST' && p===path+'/'+candidate.id+'/decision') {
      const data=req.postDataJSON()
      writes.push(data)
      if (req.headers()['x-csrf-token']!=='fixture') errors.push('missing CSRF')
      if (mode==='stale') return reply({error:{code:'version_conflict'}},409)
      candidate.version++
      candidate.status=data.decision==='confirm'?'scheduled':'cancelled'
      const {note,context_refs,task_status,advice,...receipt}=candidate
      return reply(receipt)
    }
    if (req.method()!=='GET') errors.push(p)
    return reply([])
  })
  await page.goto(origin+'/',{waitUntil:'networkidle'})
  const settings=page.locator('#mgmt'),list=settings.locator('[data-project-bots]')
  const automation=settings.getByRole('tab',{name:'自动化',exact:true})
  const refresh=settings.locator('[data-reminder-refresh]')
  const row=n=>list.locator('[data-reminder-id="'+id(n)+'"]')
  await page.locator('[data-act=cmdk]:visible').first().click()
  await list.getByText(/项目实验员/).first().waitFor()
  assert.doesNotMatch(await list.innerText(),/其他成员/)
  await list.locator('[data-b="'+active.id+'"]').click()
  await automation.click()
  await row(10).waitFor()
  assert.deepEqual(reads,[{scope:hub,bot_id:active.id}])
  assert.match(await row(10).innerText(),/待确认/)
  assert.ok((await row(10).innerText()).includes(id(12)))
  assert.match(await row(13).innerText(),/建议（待核验）/)
  assert.match(await row(15).innerText(),/已过期/)
  assert.equal(await row(15).locator('[data-reminder-choice=confirm]').count(),0)
  assert.match(await row(16).innerText(),/唤醒预算不足/)
  assert.equal(await list.locator('img,script').count(),0)
  // Events contain only an ID. One fresh scoped GET supplies the actual state.
  done.advice='根据复核结果检查实验输入'
  const ch='research:'+hub
  const send=(...frames)=>page.evaluate(all=>all.forEach(f=>window.socket.onmessage({data:JSON.stringify(f)})),frames)
  const update={ch,type:'research.reminder.changed',seq:'1.1',data:{id:done.id}}
  await send({ch,op:'subscribed',seq:'0.0'},{...update,ch:'research:'+other},update,update)
  await row(13).getByText(/根据复核结果/).waitFor()
  assert.equal(reads.length,2)
  const confirm=row(10).getByRole('button',{name:'确认',exact:true})
  const cancel=row(10).getByRole('button',{name:'取消',exact:true})
  let message=''
  page.once('dialog',d=>{message=d.message();return d.dismiss()})
  await confirm.click()
  assert.match(message,/唤醒一次|唤醒此 Bot 一次/)
  assert.match(message,/5,000 token/)
  assert.equal(writes.length,0)
  page.once('dialog',d=>d.accept())
  await confirm.click()
  await row(10).getByText('已安排').waitFor()
  assert.deepEqual(writes,[{scope:hub,decision:'confirm',version:1}])
  mode='stale'
  await cancel.click()
  await list.getByText(/提醒已变化/).waitFor()
  assert.deepEqual(writes[1],{scope:hub,decision:'cancel',version:2})
  mode='ok'
  await cancel.click()
  await row(10).getByText('已取消').waitFor()
  assert.deepEqual(writes[2],{scope:hub,decision:'cancel',version:2})
  assert.equal(await cancel.count(),0)
  for (mode of ['foreign','wrong']) {
    await refresh.click()
    await list.getByRole('alert').waitFor()
    assert.doesNotMatch(await list.innerText(),/跨项目记录|其他 Bot 记录/)
    assert.equal(await list.locator('[data-reminder-choice]').count(),0)
  }
  mode='late'
  const request=page.waitForRequest(r=>new URL(r.url()).pathname===path)
  await refresh.click()
  await request
  await settings.locator('[data-act=botBack]').click()
  await list.locator('[data-b="'+local.id+'"]').click()
  await automation.click()
  await list.getByText(/仅内置模型/).waitFor()
  const reply=page.waitForResponse(r=>new URL(r.url()).pathname===path)
  release()
  await reply
  await settings.locator('[data-act=mClose]').click()
  mode='ok'
  await page.locator('[data-research-project]').selectOption(other)
  await page.locator('[data-act=cmdk]:visible').first().click()
  await settings.locator('[data-act=mOpen][data-s=bots]').click()
  await list.getByText('其他成员').waitFor()
  assert.doesNotMatch(await list.innerText(),/本地执行者/)
  await list.locator('[data-b="'+active.id+'"]').click()
  await automation.click()
  await list.getByText('暂无记录').waitFor()
  assert.doesNotMatch(await list.innerText(),/复查曲线/)
  assert.deepEqual(reads.at(-1),{scope:other,bot_id:active.id})
  assert.ok(reads.every(r=>r.bot_id===active.id))
  assert.equal(writes.length,3)
  assert.deepEqual(errors,[])
  console.log('Studio research Bot self-reminder checks passed')
} finally { await browser.close() }
