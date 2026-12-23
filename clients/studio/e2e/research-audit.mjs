// Build clients/studio first. All network traffic is intercepted in an offline browser.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const dist = process.env.MANTLE_STUDIO_DIST || fileURLToPath(new URL('../dist/',import.meta.url))
const files = new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],['/studio/app.css','app.css']])
const origin = 'https://mantle.invalid'
const id = n=>'12345678-0000-4000-8000-'+String(n).padStart(12,'0')
const owner = id(1), root = 'user:'+owner, parent = root+'/domain:research'
const hub = parent+'/project:hub', other = parent+'/project:empty'
const workspaces = ['research','daily','learning'].map(key=>{
  const scope_id = root+'/domain:'+key
  return {key,title:key,scope_id,hub_id:scope_id+'/project:hub',group_id:null,bot_ids:[],created:[]}
})
const projects = [hub,other].map((scope,i)=>({id:scope,kind:'project',parent_id:parent,owner_kind:'user',
  owner_id:owner,status:'active',title:i?'空项目':'声学研究'}))

const path = '/v1/research/actions', at='2026-01-15T14:52:01.345000+00:00'
const cursor=at+'|'+id(11)
const record=(n,name,changes={})=>({
  id:id(n),scope_id:hub,target_owner_id:owner,target_id:id(n+20),
  actor:'bot',actor_id:id(91),action:'research.'+name,before_version:1,after_version:2,
  undoable:true,sensitive:false,created_at:at,undone_at:null, ...changes,
})
const editable = record(11,'idea.update',{sensitive:true,inverse:'PRIVATE'})
const first = [editable,record(12,'queue.dispatch'),record(13,'stop.deliver'),
  record(14,'test_eval.complete'),record(15,'undo'),record(16,'board.update',{undoable:false}),
  record(17,'finding.status',{undone_at:at}),record(18,'unknown.action')]
const more = record(19,'doc.update')
const errors=[], lists=[], writes=[]
let hold=false, resume, scenario='', confirmed=false, invalid=null, stepUps=0
const browser = await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const page = await browser.newPage({viewport:{width:1400,height:900},offline:true,serviceWorkers:'block'})
  page.setDefaultTimeout(5000)
  page.on('pageerror',err=>errors.push(err.message))
  await page.addInitScript(()=>{
    localStorage.setItem('mwb.lay13.research',JSON.stringify({
      root:{t:'split',id:'split',dir:'row',r:0.45,
        a:{t:'grp',id:'rules',tabs:['bots'],act:'bots'},
        b:{t:'grp',id:'archive',tabs:['exprec'],act:'exprec'}},name:'自定义',
    }))
    localStorage.setItem('mwb.asst','false')
  })
  await page.route('**/*',async route=>{
    const req=route.request(), u=new URL(req.url()), p=u.pathname, method=req.method()
    const reply = (json,status=200)=>route.fulfill({json,status})
    if (u.origin!==origin) return route.abort()
    if (files.has(p)) return route.fulfill({body:readFileSync(join(dist,files.get(p))),
      contentType:p==='/'?'text/html; charset=utf-8':p.endsWith('.js')?'text/javascript':'text/css'})
    const scope = u.searchParams.get('scope')
    if (p==='/v1/auth/session') return reply({user_id:owner,csrf_token:'fixture-only'})
    if (p==='/v1/me') return reply({username:'fixture'})
    if (p==='/v1/workspaces/bootstrap') return reply(workspaces)
    if (p==='/v1/scopes') return reply({items:projects,next_cursor:null})
    if (p==='/v1/notifications') return reply({items:[]})
    if (p==='/v1/daily/calendar') return reply({events:[],marks:[]})
    if (p==='/v1/duties') return reply({})
    if (p==='/v1/research/queue') return reply({scope_id:scope,revision:1,running:[],queued:[],recent:[]})
    if (p===path && method==='GET') {
      const actor=u.searchParams.get('actor'), next=u.searchParams.get('cursor')
      lists.push({scope,actor,next})
      if (u.searchParams.get('limit')!=='40' || ![hub,other].includes(scope)) errors.push('invalid list')
      if (hold) {
        hold=false
        await new Promise(resolve=>{resume=resolve})
      }
      if (scope===other) return reply({items:[],next_cursor:null})
      if (invalid) return reply({items:[{...editable,...invalid}],next_cursor:null})
      if (actor!=='bot') return reply({items:[record(20,'auto_rule.write',{actor:actor||'rule',undoable:false})],next_cursor:null})
      if (next!==null) return reply({items:[more],next_cursor:scenario==='loop'?cursor:null})
      return reply({items:first,next_cursor:cursor})
    }
    if (method==='POST' && p==='/v1/auth/step-up') {
      stepUps++
      confirmed=true
      return route.fulfill({status:204,headers:{'X-CSRF-Token':'fixture-refreshed'}})
    }
    if (method==='POST' && p.startsWith('/v1/actions/')) {
      writes.push(p)
      if (!req.headers()['idempotency-key'] || req.postData() ||
          req.headers()['x-csrf-token']!==(confirmed?'fixture-refreshed':'fixture-only')) errors.push('invalid write')
      if (scenario==='conflict') return reply({error:{code:'version_conflict',message:'PRIVATE'}},409)
      if (scenario==='missing') return reply({error:{code:'not_found',message:'PRIVATE'}},404)
      if (scenario==='bad-receipt') return reply({message:'PRIVATE'})
      if (!confirmed) return reply({error:{code:'step_up_required'}},401)
      editable.undone_at=at
      editable.undoable=false
      return route.fulfill({status:204})
    }
    if (method!=='GET') errors.push(method+' '+p)
    return reply([])
  })
  const panel=page.locator('[data-live-audit]'), filter=panel.locator('[data-audit-filter]')
  const row=n=>panel.locator('[data-audit-row="'+id(n)+'"]')
  const action=(k,scope=panel)=>scope.locator('[data-audit-action="'+k+'"]')
  const select=page.locator('#top select[data-research-project]')
  const open=async()=>{
    const audit=page.locator('[data-rules-view="audit"]')
    await audit.waitFor()
    if (!await panel.isVisible()) await audit.click()
    await panel.waitFor()
  }
  const confirm=async n=>{
    await action('undo',row(n)).click()
    await action('confirm',row(n)).click()
  }
  await page.goto(origin+'/',{waitUntil:'domcontentloaded'})
  await select.waitFor()
  await open()
  await row(11).waitFor()
  assert.deepEqual(lists,[{scope:hub,actor:'bot',next:null}])
  assert.equal(await action('undo').count(),1)
  assert.doesNotMatch(await panel.innerText(),/PRIVATE/)
  await action('undo',row(11)).click()
  assert.match(await row(11).innerText(),new RegExp(editable.target_id))
  await action('cancel').click()
  assert.deepEqual(writes,[])

  await filter.selectOption('sdk')
  await row(20).waitFor()
  assert.equal(lists.at(-1).actor,'sdk')
  assert.equal(await row(11).count(),0)
  await filter.selectOption('')
  await row(20).getByText('规则',{exact:false}).waitFor()
  assert.equal(lists.at(-1).actor,null)
  await filter.selectOption('bot')
  await action('more').click()
  await row(19).waitFor()
  assert.equal(lists.at(-1).next,cursor)
  assert.equal(await row(11).count(),1)
  assert.equal(await action('more').count(),0)

  // Abort duplicate pages and untrusted summaries, excluding all actions until a fresh read.
  scenario='loop'
  await action('refresh').click()
  await action('more').click()
  await panel.getByRole('alert').waitFor()
  assert.equal(await action('undo').count(),0)
  assert.equal(await row(19).count(),0)
  scenario=''
  for (invalid of [{scope_id:other},{target_owner_id:id(9)},{actor:'user'},{action:'file.write'}]) {
    await action('refresh').click()
    await panel.getByRole('alert').waitFor()
    assert.equal(await panel.locator('[data-audit-row]').count(),0)
  }
  invalid=null
  for (const [mode,notice] of [['conflict','目标版本或状态已变化'],['missing','记录不可用'],['bad-receipt','未能确认撤销结果']]) {
    scenario=mode
    await action('refresh').click()
    await action('more').click()
    await confirm(19)
    await panel.getByText(notice,{exact:false}).waitFor()
    await action('more').click()
    await row(19).waitFor()
    assert.equal(await action('undo',row(19)).count(),0)
    assert.doesNotMatch(await panel.innerText(),/PRIVATE/)
  }
  assert.deepEqual(writes,Array(3).fill('/v1/actions/'+id(19)+'/undo'))
  scenario=''
  await confirm(11)
  const modal=page.locator('#vstep')
  await modal.locator('[data-vclose]').last().click()
  await action('undo',row(11)).waitFor()
  assert.equal(writes.length,4)
  await confirm(11)
  await modal.click({position:{x:4,y:4}})
  await action('undo',row(11)).waitFor()
  assert.equal(writes.length,5)
  assert.equal(stepUps,0)
  await page.setViewportSize({width:970,height:840})
  await action('undo',row(11)).click()
  const dimensions=await panel.evaluate(el=>[el.scrollWidth,el.clientWidth])
  assert.ok(dimensions[1]<450 && dimensions[0]<=dimensions[1]+1,JSON.stringify(dimensions))
  await action('confirm').click()
  await modal.locator('input').evaluate(el=>{el.value=crypto.randomUUID()})
  await modal.locator('[type=submit]').click()
  await row(11).getByText('已撤销',{exact:true}).waitFor()
  assert.equal(stepUps,1)
  assert.deepEqual(writes.slice(3),Array(4).fill('/v1/actions/'+id(11)+'/undo'))
  assert.equal(await action('undo',row(11)).count(),0)

  // Switching projects drops a pending confirmation and late reads from the previous project.
  await action('more').click()
  await action('undo',row(19)).click()
  await select.selectOption(other)
  await open()
  await panel.getByText('当前来源暂无审计记录。').waitFor()
  assert.equal(await action('confirm').count(),0)
  await select.selectOption(hub)
  await open()
  await row(11).waitFor()
  hold=true
  const pending=page.waitForRequest(r=>new URL(r.url()).pathname===path)
  await action('refresh').click()
  await pending
  await select.selectOption(other)
  await open()
  await panel.getByText('当前来源暂无审计记录。').waitFor()
  const retired=page.waitForResponse(r=>new URL(r.url()).pathname===path &&
    new URL(r.url()).searchParams.get('scope')===hub)
  resume()
  await (await retired).finished()
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
  assert.equal(await panel.locator('[data-audit-row]').count(),0)
  assert.equal(writes.length,7)
  assert.deepEqual(errors,[])
  console.log('PASS research audit: paging, scope, confirmation, step-up, conflict, denial and late responses')
} finally {
  resume?.()
  await browser.close()
}
