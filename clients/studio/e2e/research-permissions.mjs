// Packaged Studio only. Route every request locally, including document snapshots.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n=>'00000000-0000-4000-8000-'+n.toString(16).padStart(12,'0')
const user = id(1), root = 'user:'+user, parent = root+'/domain:research'
const hub = parent+'/project:hub', other = parent+'/project:other'
const scopes = [hub,other].map((scope,i)=>({
  id:scope,kind:'project',parent_id:parent,status:'active',owner_kind:'user',owner_id:user,title:['光谱研究','代数研究'][i],
}))
const files = new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],['/studio/app.css','app.css']])
const origin = 'https://mantle.invalid'
const fixtures = {
  '/v1/auth/session':{user_id:user,csrf_token:'fixture'},
  '/v1/me':{username:'fixture'},
  '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>{
    const scope_id = root+'/domain:'+key
    return {key,title:key,scope_id,hub_id:scope_id+'/project:hub',bot_ids:[],group_id:null,created:[]}
  }),
  '/v1/daily/calendar':{events:[],marks:[]},'/v1/duties':{},'/v1/notifications':{items:[]},
  '/v1/scopes':{items:scopes,next_cursor:null},
}
const tools=['research.ideas','research.queue.submit','device.info']
const member=(n,name,projects,kind='native')=>({id:id(n),name,projects,status:'active',tools,version:1,executor:{kind}})
let active=member(2,'主实验员 <img src=x>',[hub,other])
let local={...member(3,'代理',[hub]),executor:{kind:'local_agent',device_id:id(9),agent:'codex-local',cwd:'/work',fallback:'wait'}}
const hidden=member(4,'其他项目成员',[other])
const paused={...member(5,'暂停成员',[hub]),status:'paused'}
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const context = await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1410,height:890}})
  const page = await context.newPage()
  page.setDefaultTimeout(6000)
  const errors=[],patches=[],previews=[],spares=[],grants=[]
  let mode='step'
  page.on('pageerror',err=>errors.push(err.message))
  await page.addInitScript(()=>{
    localStorage.setItem('mwb.lay13.research',JSON.stringify({name:'自定义',root:{t:'grp',id:'test',tabs:['bots'],act:'bots'}}))
  })
  await page.route('**/*',async route=>{
    const req=route.request(), url=new URL(req.url()), path=url.pathname
    if (url.origin!==origin) return route.abort()
    if (files.has(path)) return route.fulfill({
      body:readFileSync(new URL('../dist/'+files.get(path),import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('.css')?'text/css':'application/javascript',
    })
    const reply = (json,status=200)=>route.fulfill({json,status})
    if (path in fixtures) return reply(fixtures[path])
    if (path==='/v1/bots') return reply([active,local,hidden,paused])
    if (path==='/v1/bots/'+active.id+'/permissions/preview' && req.method()==='GET') {
      previews.push(Object.fromEntries(url.searchParams))
      return reply({result:'ask',reason:'approval',rule:null,tainted:false})
    }
    if (path==='/v1/bots/'+active.id && req.method()==='PATCH') {
      const patch=req.postDataJSON()
      patches.push(patch)
      if (mode==='step') return reply({error:{code:'step_up_required'}},401)
      if (mode==='conflict') {
        active={...active,version:active.version+1}
        return reply({error:{code:'version_conflict'}},409)
      }
      active={...active,version:active.version+1,tools:['device.info',...patch.research_tools]}
      return reply(active)
    }
    if (path==='/v1/bots/'+local.id && req.method()==='PATCH') {
      const {version,executor,...rest}=req.postDataJSON()
      if (rest.research_tools) {
        grants.push({version,...rest})
        local={...local,version:version+1,tools:['device.info',...rest.research_tools]}
        return reply(local)
      }
      spares.push({version,executor})
      if (!spares[1]) return reply({error:{code:'step_up_required'}},401)
      local={...local,version:version+1,executor}
      return reply(local)
    }
    if (req.method()!=='GET') errors.push(path)
    return reply([])
  })
  await page.goto(origin+'/',{waitUntil:'networkidle'})
  await page.locator('[data-rules-view="perm"]').click()
  const panel=page.locator('[data-live-permissions]')
  const tool='research.queue.reorder'
  const field=panel.locator('[data-grant-tool="'+tool+'"]')
  const save=panel.locator('[data-grant-save]')
  await field.waitFor()
  assert.equal(await panel.locator('select[data-grant-tool^="research."]').count(),4)
  // What the owner reads before it is kept comes with the project.
  assert.equal(await panel.locator('[data-grant-given]').count(),11)
  assert.match(await panel.locator('[data-grant-given="research.idea.update"]').innerText(),/你采纳后生效/)
  // One Bot at a time; every member of the project can be picked and nobody else.
  const pick=panel.locator('[data-grant-pick]')
  assert.deepEqual(await pick.locator('option').allTextContents(),['主实验员 <img src=x>','代理','暂停成员（已暂停）'])
  assert.equal(await pick.inputValue(),active.id)
  assert.equal(await panel.locator('[data-grant-given="bot.remind"]').innerText(),'随项目自带')
  assert.equal(await panel.locator('img').count(),0)
  assert.equal(await panel.locator('[data-grant-fallback]').count(),0)
  await pick.selectOption(paused.id)
  assert.match(await panel.innerText(),/未启用/)
  assert.equal(await panel.locator('[data-grant-tool]').count(),0)
  await pick.selectOption(local.id)
  // A Bot run by an agent on a device takes the same permissions as a built-in one.
  assert.equal(await panel.locator('select[data-grant-tool]').count(),4)
  assert.doesNotMatch(await panel.innerText(),/只读/)
  const spare=panel.locator('[data-grant-fallback]')
  assert.equal(await spare.inputValue(),'wait')
  await spare.selectOption('native')
  await page.locator('#vstep').click({position:{x:2,y:2}})
  await panel.locator('[data-grant-fallback]:enabled').waitFor()
  assert.equal(await spare.inputValue(),'wait')
  await spare.selectOption('native')
  await panel.getByText(/会改用内置模型/).waitFor()
  assert.equal(await spare.inputValue(),'native')
  assert.deepEqual(spares[1],{version:1,executor:{kind:'local_agent',device_id:id(9),agent:'codex-local',cwd:'/work',fallback:'native'}})
  await field.selectOption('ask')
  await save.click()
  await panel.getByText(/已更新 代理/).waitFor()
  assert.equal(await field.inputValue(),'ask')
  assert.deepEqual(grants,[{version:2,research_tools:['research.ideas','research.queue.reorder','research.queue.submit']}])
  if (process.env.SHOTS) await page.screenshot({path:process.env.SHOTS+'/perm-local.png'})
  await page.reload({waitUntil:'networkidle'})  // The last Bot looked at is remembered.
  await page.locator('[data-rules-view="perm"]').click()
  await spare.waitFor()
  assert.equal(await pick.inputValue(),local.id)
  await pick.selectOption(active.id)
  await field.waitFor()
  if (process.env.SHOTS) await page.screenshot({path:process.env.SHOTS+'/perm-native.png'})
  if (process.env.SHOTS) { await page.setViewportSize({width:520,height:800}); await page.screenshot({path:process.env.SHOTS+'/perm-small.png'}); await page.setViewportSize({width:1410,height:890}) }
  assert.doesNotMatch(await panel.innerText(),/其他项目成员/)
  assert.equal(await field.inputValue(),'deny')
  await panel.locator('[data-grant-preview="'+tool+'"]').click()
  await panel.getByText(/需审批/).waitFor()
  assert.deepEqual(previews,[{action:'research.queue.reorder',scope:hub}])
  await field.selectOption('ask')
  assert.match(await panel.innerText(),/全部项目（2 个）/)
  await panel.locator('[data-grant-cancel]').click()
  assert.equal(patches.length,0)
  assert.equal(await field.inputValue(),'deny')
  await field.selectOption('ask')
  await save.click()
  await page.locator('#vstep').click({position:{x:2,y:2}})
  await save.waitFor({state:'hidden'})
  assert.equal(await field.inputValue(),'deny')
  const proposal={version:1,research_tools:['research.ideas','research.queue.reorder','research.queue.submit']}
  assert.deepEqual(patches,[proposal])
  mode='ok'
  await field.selectOption('ask')
  await save.click()
  await panel.getByText(/已更新/).waitFor()
  assert.equal(await field.inputValue(),'ask')
  assert.deepEqual(patches[1],proposal)
  mode='conflict'
  await field.selectOption('deny')
  await save.click()
  await panel.getByText(/版本已变化/).waitFor()
  assert.equal(await field.inputValue(),'ask')
  assert.deepEqual(patches[2],{version:2,research_tools:['research.ideas','research.queue.submit']})
  mode='ok'
  await field.selectOption('deny')
  await save.click()
  await panel.getByText(/已更新/).waitFor()
  assert.equal(await field.inputValue(),'deny')
  assert.equal(patches[3].version,3)
  await field.selectOption('ask')
  await page.locator('#top [data-research-project]').selectOption(other)
  await panel.locator('[data-grant-pick] option',{hasText:'其他项目成员'}).waitFor({state:'attached'})
  assert.equal(await save.count(),0)
  assert.equal(patches.length,4)
  assert.deepEqual(errors,[])
  console.log('PASS research permissions: membership, proposals, policy preview, step-up, version conflict and scope changes')
} finally { await browser.close() }
