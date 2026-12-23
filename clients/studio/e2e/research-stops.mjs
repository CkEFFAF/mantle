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
const variant = {id:id(5),idea_id:id(4),parent_id:null,title:'降噪',slug:'v1',status:'running',code_refs:[]}
const idea = {id:id(4),scope_id:hub,title:'声学',slug:'audio',status:'active',tags:[],variants:[variant]}
const baseline = {id:id(6),scope_id:hub,source:'reproduced',method:'参考模型',run_id:id(7),checkpoint_rule:'last',
  code:'B-01',metrics:{score:0.92},eval_set:'val'}
const path = '/v1/research/stop-rules'
const first = {id:id(11),scope_id:hub,code:'R1',version:1,rule:{op:'nonfinite',metric:'loss <img src=x>'},
  applies_to:{}, enabled:false,doc_id:null,updated_at:null}
const rows = new Map([[hub,[first]],[other,[]]])
const errors = [], writes = [], lists = []
const removals = []
let hold = false, resume, conflict = false, wrongScope = false, deny = false, badReceipt = false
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
    if (p==='/v1/research/ideas') return reply(scope===hub?[idea]:[])
    if (p==='/v1/research/queue') return reply({scope_id:scope,revision:1,running:[],queued:[],recent:[]})
    if (p==='/v1/research/baselines') return reply(scope===hub?[baseline,
      {...baseline,id:id(8),method:'论文值',code:'B-02',source:'reported',run_id:null}]:[])
    if (method==='GET' && p===path+'/all') {
      lists.push(scope)
      if (!rows.has(scope)) errors.push('invalid project')
      if (hold) {
        hold = false
        await new Promise(resolve=>{resume = resolve})
      }
      return reply(wrongScope?[{...first,scope_id:other,code:'PRIVATE'}]:rows.get(scope))
    }
    if (method==='POST' && p===path || method==='PATCH' && p.startsWith(path+'/')) {
      const body=req.postDataJSON()
      writes.push(body)
      if (req.headers()['x-csrf-token']!=='fixture-only') errors.push('missing CSRF')
      if (deny) return reply({error:{code:'forbidden',message:'private-error'}},403)
      if (method==='POST' && rows.has(body.scope)) {
        const project=rows.get(body.scope)
        const next={id:id(project.length+21),scope_id:body.scope,code:'R'+(project.length+1),version:1,
          rule:body.rule,enabled:body.enabled,applies_to:body.applies_to,doc_id:null}
        project.push(next)
        return reply(next,201)
      }
      const found=rows.get(hub).find(row=>p===path+'/'+row.id)
      if (!found) return reply({error:{code:'not_found'}},404)
      if (badReceipt) return reply({...found,scope_id:other,code:'PRIVATE',enabled:true,version:found.version+1})
      if (conflict) {
        conflict=false
        found.version++
        found.rule={op:'nonfinite',metric:'服务端修改'}
      }
      if (found.version!==body.version) return reply({error:{code:'version_conflict'}},409)
      Object.assign(found,{...body,version:found.version+1})
      return reply(found)
    }
    if (method==='DELETE' && p.startsWith(path+'/')) {
      const version=Number(u.searchParams.get('version')), project=rows.get(hub)
      const at=project.findIndex(row=>p===path+'/'+row.id)
      removals.push(version)
      if (at<0) return reply({error:{code:'not_found'}},404)
      if (removals.length===1) project[at].version++
      if (project[at].version!==version) return reply({error:{code:'version_conflict'}},409)
      project.splice(at,1)
      return route.fulfill({status:204})
    }
    if (method!=='GET' || p.startsWith(path)) errors.push(method+' '+p)
    return reply([])
  })
  const panel=page.locator('[data-live-stops]')
  const action=k=>panel.locator('[data-stop-action="'+k+'"]')
  const form=panel.locator('[data-stop-form]')
  const field=k=>form.locator('[name="'+k+'"]')
  const save=async()=>{
    await form.locator('[type=submit]').click()
    await form.waitFor({state:'detached'})
  }
  const select=page.locator('#top select[data-research-project]')
  const open=async()=>{
    const stop=page.locator('[data-rules-view="stop"]')
    await stop.waitFor()
    if (!await panel.isVisible()) await stop.click()
    await panel.waitFor()
  }
  await page.goto(origin+'/',{waitUntil:'domcontentloaded'})
  await select.waitFor()
  await open()
  await panel.getByText('R1 · loss <img src=x>',{exact:true}).waitFor()
  assert.equal(await panel.locator('img').count(),0)
  assert.deepEqual(writes,[])
  const row=panel.locator('[data-stop-id="'+first.id+'"]')
  await row.getByRole('switch').click()
  await row.locator('[aria-checked="true"]').waitFor()
  assert.deepEqual(writes.at(-1),{version:1,enabled:true})
  await row.getByRole('switch').click()
  await row.locator('[aria-checked="false"]').waitFor()
  assert.deepEqual(writes.at(-1),{version:2,enabled:false})

  await action('add').click()
  await field('op').selectOption('below_value')
  await field('metric').fill('score')
  await field('target').selectOption('v:'+variant.id)
  await field('step').fill('0')
  await field('enabled').check()
  await form.locator('[type=submit]').click()
  assert.equal(writes.length,2)
  await field('value').fill('0.6')
  await save()
  assert.deepEqual(writes.at(-1),{scope:hub,rule:{op:'below_value',metric:'score',at_step:0,value:0.6},
    applies_to:{variants:['audio/v1']},enabled:true})
  await action('add').click()
  await field('op').selectOption('below_baseline')
  await field('metric').fill('score')
  await field('step').fill('2')
  await field('baseline').selectOption('B-01')
  assert.doesNotMatch(await field('baseline').innerText(),/B-02|论文值/)
  await save()
  assert.deepEqual(writes.at(-1),{scope:hub,rule:{op:'below_baseline',metric:'score',at_step:2,
    baseline:'B-01',same_step:true},applies_to:{},enabled:false})
  await action('add').click()
  await field('op').selectOption('no_improve')
  await field('metric').fill('accuracy')
  await field('target').selectOption('i:'+idea.id)
  await field('patience').fill('5')
  await field('derived').check()
  await field('parent').check()
  await save()
  assert.deepEqual(writes.at(-1),{scope:hub,rule:{op:'no_improve',metric:'accuracy',patience:5,
    and_below_parent_same_step:true},applies_to:{ideas:['audio'],derived_only:true},enabled:false})
  await row.getByText('编辑',{exact:true}).click()
  await field('metric').fill('train/loss')
  await save()
  assert.deepEqual(writes.at(-1),{version:3,rule:{op:'nonfinite',metric:'train/loss'},applies_to:{},enabled:false})
  conflict=true
  await row.getByText('编辑',{exact:true}).click()
  await field('metric').fill('草稿内容')
  await form.locator('[type=submit]').click()
  await panel.getByText('R1 · 服务端修改',{exact:true}).waitFor()
  assert.equal(await field('metric').inputValue(),'草稿内容')
  assert.equal(await form.locator('[type=submit]').isDisabled(),true)
  assert.equal(first.rule.metric,'服务端修改')
  assert.equal(writes.length,7)
  await action('cancel').click()
  deny=true
  await row.getByRole('switch').click()
  await panel.getByText(/没有保存权限/).waitFor()
  assert.equal(await row.getByRole('switch').getAttribute('aria-checked'),'false')
  assert.doesNotMatch(await panel.innerText(),/private-error/)
  deny=false
  badReceipt=true
  await row.getByRole('switch').click()
  await panel.getByText(/无法确认是否保存/).waitFor()
  assert.equal(await row.getByRole('switch').getAttribute('aria-checked'),'false')
  assert.doesNotMatch(await panel.innerText(),/PRIVATE/)
  assert.equal(await action('add').isDisabled(),true)
  badReceipt=false
  wrongScope=true
  await action('refresh').click()
  await panel.getByText('读取止损规则失败').waitFor()
  assert.doesNotMatch(await panel.innerText(),/PRIVATE|服务端修改/)
  assert.equal(await action('add').isDisabled(),true)
  wrongScope=false
  await action('refresh').click()
  await row.waitFor()

  // Deleting asks first and sends the version on screen: a rule changed elsewhere survives.
  const last=panel.locator('[data-stop-id]').last(), total=await panel.locator('[data-stop-id]').count()
  const doomed=await last.getAttribute('data-stop-id'), gone=panel.locator('[data-stop-id="'+doomed+'"]')
  const press=k=>gone.locator('[data-stop-action="'+k+'"]').click()
  await press('ask')
  await press('keep')
  assert.deepEqual(removals,[])
  await press('ask')
  await press('remove')
  await panel.getByText('规则已变化，未删除。请核对最新列表。').waitFor()
  assert.equal(await panel.locator('[data-stop-id]').count(),total)
  await press('ask')
  await press('remove')
  await gone.waitFor({state:'detached'})
  assert.equal(removals.length,2)
  assert.equal(removals[1],removals[0]+1)

  // A late response from the original project cannot change the empty one.
  hold=true
  const pending=page.waitForRequest(r=>new URL(r.url()).pathname===path+'/all')
  await action('refresh').click()
  await pending
  await select.selectOption(other)
  await open()
  await panel.getByText('本项目暂无止损规则').waitFor()
  const retired=page.waitForResponse(r=>new URL(r.url()).pathname===path+'/all' &&
    new URL(r.url()).searchParams.get('scope')===hub)
  resume()
  await (await retired).finished()
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
  assert.equal(await panel.locator('[data-stop-id]').count(),0)
  assert.doesNotMatch(await panel.innerText(),/服务端修改|audio/)
  await page.setViewportSize({width:970,height:840})
  await action('add').click()
  assert.equal(await field('target').locator('option').count(),1)
  await field('metric').fill('train/loss')
  const dimensions=await panel.evaluate(el=>[el.scrollWidth,el.clientWidth])
  assert.ok(dimensions[1]<450 && dimensions[0]<=dimensions[1]+1,JSON.stringify(dimensions))
  await save()
  assert.deepEqual(writes.at(-1),{scope:other,rule:{op:'nonfinite',metric:'train/loss'},applies_to:{},enabled:false})
  assert.ok(lists.includes(hub) && lists.includes(other))
  assert.deepEqual(errors,[])
  console.log('PASS stop rules: four policies, scope, baseline, edit, conflict, denial and late responses')
} finally {
  resume?.()
  await browser.close()
}
