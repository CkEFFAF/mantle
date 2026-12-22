// Run after clients/studio/build.py. Real bundle, no network, no device operations.
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {createRequire} from 'node:module'

const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n=>n.toString(16).padStart(8,'0')+'-0000-4000-8000-000000000000'
const user = id(1), root = 'user:'+user, domain = root+'/domain:research'
const hub = domain+'/project:hub', empty = domain+'/project:empty'
const projects = [hub,empty].map((scope,i)=>({id:scope,kind:'project',parent_id:domain,status:'active',
  owner_id:user,owner_kind:'user',title:i?'空白项目':'调查项目'}))
const assets = new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],['/studio/app.css','app.css']])
const fixtures = {
  '/v1/auth/session':{user_id:user,csrf_token:'fixture'},
  '/v1/me':{username:'fixture'},
  '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>{
    const scope_id = root+'/domain:'+key
    return {key,title:key,scope_id,hub_id:scope_id+'/project:hub',bot_ids:[],group_id:null,created:[]}
  }),
  '/v1/daily/calendar':{events:[],marks:[]},'/v1/notifications':{items:[]},'/v1/duties':{},
}
const templates = {
  stalled:{name:'卡住后申请停止',trigger:{kind:'exp.run.stalled'},actions:[{do:'stop_run',approve:true}],default:false},
  disk:{name:'磁盘满暂停派发',trigger:{kind:'exp.run.error',where:{err_class:'disk_full'}},
    actions:[{do:'hold_queue',reason:'private-parameter'},{do:'notify',text:'private-text'}],default:true},
}
const primary = {id:id(2),scope_id:hub,name:'卡住时检查 <img src=x>',trigger:{kind:'exp.run.stalled'},
  actions:[{do:'stop_run',approve:false,reason:'private-path'}],enabled:false,version:6,
  template:'stalled',cooldown_s:15,max_per_day:9}
const firing = {id:id(3),event_id:id(4),run_id:id(5),rule_id:id(2),outcome:'needs_approval',
  actions:[{do:'stop_run',ok:true,needs_approval:true,text:'private-result'}],created_at:'2026-12-10T07:09:00Z'}
const origin='https://mantle.invalid', auto='/v1/research/auto/'
let release
const delayed = new Promise(resolve=>release=resolve)
const browser = await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const context=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1470,height:920}})
  const page=await context.newPage()
  page.setDefaultTimeout(6000)
  const errors=[],requests=[],writes=[]
  const rules=[primary]
  let conflict=true, hold=false, foreignFiring=false, wrongScope=false
  page.on('pageerror',e=>errors.push(e.message))
  await page.addInitScript(()=>{
    localStorage.setItem('mwb.lay13.research',JSON.stringify({name:'自定义',root:{t:'grp',id:'test',
      tabs:['bots','exprec'],act:'bots'}}))
  })
  await page.route('**/*',async route=>{
    const request=route.request(), url=new URL(request.url()), method=request.method()
    if(url.origin!==origin) return route.abort()
    const path=url.pathname, scope=url.searchParams.get('scope')
    const reply=(json,status=200)=>route.fulfill({json,status})
    if(assets.has(path)) return route.fulfill({
      body:readFileSync(new URL('../dist/'+assets.get(path),import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('css')?'text/css':'application/javascript',
    })
    if(path in fixtures) return reply(fixtures[path])
    if(path==='/v1/scopes' && url.searchParams.get('parent')===domain)
      return reply({items:projects,next_cursor:null})
    if(path==='/v1/research/queue') return reply({scope_id:scope,revision:1,backfill:false,allowed_devices:[],queued:[],running:[],recent:[]})
    if(!path.startsWith(auto)) return reply([])
    const endpoint=path.slice(auto.length)
    requests.push(endpoint)
    if(method!=='GET') {
      writes.push({method,endpoint,scope,body:request.postDataJSON()})
      if(request.headers()['x-csrf-token']!=='fixture') errors.push('CSRF')
    }
    if(endpoint==='rules' && method==='GET' && [hub,empty].includes(scope)) {
      if(scope===empty) return reply([])
      return reply(wrongScope?[{...primary,scope_id:empty,name:'private-project'}]:rules)
    }
    if(endpoint==='templates' && method==='GET') return reply(templates)
    if(endpoint==='rules/'+id(2) && method==='PATCH' && scope===hub) {
      if(conflict) {
        conflict=false
        primary.version++
        return reply({error:{code:'version_conflict',message:'private-error'}},409)
      }
      primary.version++
      primary.enabled=request.postDataJSON().enabled
      return reply(primary)
    }
    if(endpoint==='rules/'+id(7) && method==='DELETE') {
      if(url.searchParams.get('version')!=='1') return reply({},409)
      rules.splice(rules.findIndex(row=>row.id===id(7)),1)
      return route.fulfill({status:204})
    }
    if(endpoint==='rules/defaults' && method==='POST' && scope===hub) {
      rules.push({...templates.disk,template:'disk',id:id(7),scope_id:hub,enabled:true,
        version:1,cooldown_s:0,max_per_day:50})
      return reply(rules)
    }
    if(endpoint==='rules/'+id(2)+'/dry-run' && method==='POST' && scope===hub && url.searchParams.get('limit')==='200') {
      if(hold) await delayed
      return reply([{event_id:id(4),kind:'exp.run.stalled',actions:[{do:'stop_run',would:true}]}])
    }
    if(endpoint==='firings' && method==='GET' && url.searchParams.get('rule_id')===id(2) &&
       url.searchParams.get('limit')==='10')
      return reply(foreignFiring?[{...firing,rule_id:id(8)}]:[firing])
    errors.push(method+' '+endpoint)
    return reply({},404)
  })
  await page.goto(origin+'/',{waitUntil:'domcontentloaded'})
  const select=page.locator('#top select[data-research-project]')
  const tab=page.locator('[data-rules-view="auto"]')
  const area=page.locator('[data-live-auto]')
  const rule=area.locator('[data-ra-rule="'+id(2)+'"]')
  const action=(host,label)=>host.getByRole('button',{name:label,exact:true})
  await select.waitFor()
  await tab.click()
  await rule.getByText('卡住时检查 <img src=x>').waitFor()
  assert.equal(await rule.locator('img').count(),0)
  assert.match(await rule.innerText(),/直接停止运行（无需审批）/)
  assert.deepEqual(writes,[])
  assert.equal(requests.includes('firings'),false)

  // Replaying a disabled rule does not enable it or launch its actions.
  await action(rule,'试运行').click()
  await rule.getByText('试运行 · 命中 1 个事件').waitFor()
  assert.deepEqual(writes,[{method:'POST',scope:hub,endpoint:'rules/'+id(2)+'/dry-run',body:{}}])
  await action(rule,'最近触发').click()
  await rule.getByText('需批准',{exact:true}).waitFor()
  assert.doesNotMatch(await area.innerHTML(),/private-/)
  foreignFiring=true
  await action(rule,'最近触发').click()
  await area.getByText('无法读取结果，请刷新后重试。').waitFor()
  assert.doesNotMatch(await area.innerText(),/需批准/)

  await action(rule,'启用').click()
  await action(rule,'取消').click()
  assert.equal(writes.length,1)
  await action(rule,'启用').click()
  await action(rule,'确认启用').click()
  await area.getByText('规则已变化，请核对最新状态后再操作。').waitFor()
  assert.doesNotMatch(await area.innerHTML(),/private-/)
  assert.deepEqual(writes.at(-1),{method:'PATCH',scope:hub,endpoint:'rules/'+id(2),body:{enabled:true,version:6}})
  assert.equal(writes.length,2)
  await action(rule,'启用').click()
  await action(rule,'确认启用').click()
  await area.getByText('规则已启用。').waitFor()
  assert.deepEqual(writes.at(-1).body,{enabled:true,version:7})
  await action(rule,'停用').click()
  await action(rule,'确认停用').click()
  await area.getByText('规则已停用。').waitFor()
  assert.deepEqual(writes.at(-1).body,{enabled:false,version:8})

  const templatesPane=area.locator('[data-ra-templates]')
  await action(area,'内置模板').click()
  await templatesPane.getByText('将新增 1 条，其中 1 条立即启用。').waitFor()
  assert.doesNotMatch(await templatesPane.innerHTML(),/private-|卡住后申请停止/)
  await action(templatesPane,'取消').click()
  assert.equal(writes.length,4)
  await action(area,'内置模板').click()
  await action(templatesPane,'确认安装').click()
  await area.getByText('磁盘满暂停派发').waitFor()
  assert.deepEqual(writes.at(-1),{method:'POST',scope:hub,endpoint:'rules/defaults',body:{}})
  assert.doesNotMatch(await area.innerHTML(),/private-/)
  await action(area,'内置模板').click()
  await templatesPane.getByText('所有模板均已安装。').waitFor()
  assert.equal(await action(templatesPane,'确认安装').count(),0)
  await action(templatesPane,'收起').click()
  const extra=area.locator('[data-ra-rule="'+id(7)+'"]'), before=writes.length
  await action(extra,'删除').click()
  await action(extra,'取消').click()
  assert.equal(writes.length,before)
  await action(extra,'删除').click()
  await action(extra,'确认删除').click()
  await area.getByText('规则已删除。').waitFor()
  assert.equal(await extra.count(),0)
  assert.deepEqual([writes.length,writes.at(-1).method],[before+1,'DELETE'])

  wrongScope=true
  await action(area,'刷新').click()
  await area.getByText('无法读取当前项目的自动处理规则，请刷新。').waitFor()
  assert.equal(await area.locator('[data-ra-rule]').count(),0)
  assert.doesNotMatch(await area.innerHTML(),/private-/)
  wrongScope=false
  await action(area,'刷新').click()
  await rule.waitFor()
  await page.setViewportSize({width:910,height:920})
  assert.equal(await area.evaluate(el=>el.scrollWidth<=el.clientWidth+1),true)
  await page.setViewportSize({width:1470,height:920})

  // A late preview cannot repopulate the next project's panel.
  hold=true
  const replayRequest = page.waitForRequest(r=>new URL(r.url()).pathname.endsWith('/dry-run'))
  await action(rule,'试运行').click()
  await replayRequest
  await select.selectOption(empty)
  if(!await area.count()) await tab.click()
  await area.getByText('当前项目暂无自动处理规则，可从内置模板开始。').waitFor()
  const replayResponse = page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/dry-run'))
  release()
  await (await replayResponse).finished()
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
  assert.doesNotMatch(await area.innerText(),/卡住|磁盘满|命中|private-/)
  assert.deepEqual(errors,[])
  assert.equal(writes.length,7)
  console.log('PASS Studio automation: previews, history, confirmations, CAS, defaults, project isolation')
} finally {
  release()
  await browser.close()
}
