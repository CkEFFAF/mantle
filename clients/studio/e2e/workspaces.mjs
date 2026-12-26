// Exercise the real Studio shell with a changing server roster, completely offline.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id=n=>n.toString(16).padStart(8,'0')+'-0000-4000-8000-000000000123'
const owner=id(1), prefix='user:'+owner+'/domain:'
const bots=['研究员','学习教练 <img>','口译员'].map((name,i)=>({name,id:id(i+2),status:'active',
  projects:[prefix+'research/project:hub'],runtime:{kind:'native'}}))
const make=(key,title,num,idx,ids=[])=>({
  id:id(num),key,title,icon:key.startsWith('c-')?'folder':key,scope_id:prefix+key,hub_id:prefix+key+'/project:hub',
  idx,hidden:false,version:1,settings:{},group_id:ids.length?id(num+20):null,
  bot_ids:ids,bots:ids.map((bot_id,i)=>({bot_id,primary:true,idx:i,pending:2,running:1,automations:3})),
})
const lab=make('research','科研组',10,20,[bots[0].id])
const learn=make('learning','阅读 <img>',11,30,[bots[1].id])
const daily=make('daily','日常',12,40)
const rows=[lab,learn,daily]
const fixtures={
  '/v1/auth/session':{user_id:owner,csrf_token:'fixture'},
  '/v1/me':{username:'fixture'},'/v1/bots':bots,'/v1/notifications':{items:[]},
  '/v1/daily/calendar':{events:[],marks:[]},'/v1/duties':{},'/v1/scopes':{items:[],next_cursor:null},
}
const origin='https://mantle.invalid'
const files=new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],['/studio/app.css','app.css']])
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const context=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1500,height:920}})
  const page=await context.newPage()
  page.setDefaultTimeout(4800)
  await page.addInitScript(()=>{window.WebSocket=class {send(){} close(){}}})
  const errors=[],writes=[],sent=[]
  let fail=false,delayed=false,offline=false
  const releases=[]
  page.on('pageerror',err=>{errors.push(err.message); console.error(err.stack)})
  await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url()),path=url.pathname,verb=req.method()
    if (url.origin!==origin) return route.abort()
    const learningAsset = fulfillLearningAsset(route)
    if (learningAsset) return learningAsset
    if (files.has(path)) return route.fulfill({
      body:readFileSync(new URL('../dist/'+files.get(path),import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('.css')?'text/css':'application/javascript',
    })
    const reply=(json,status=200)=>route.fulfill({json,status})
    if (path in fixtures && (verb==='GET' || path!=='/v1/bots')) return reply(fixtures[path])
    if (verb!=='GET' && req.headers()['x-csrf-token']!=='fixture') errors.push('missing CSRF')
    if (path==='/v1/workspaces/bootstrap' || path==='/v1/workspaces' && verb==='GET') {
      if (offline) return reply({},503)
      return reply(rows)
    }
    if (path.startsWith('/v1/conversations/') && path.endsWith('/messages')) {
      if (verb==='POST') { sent.push({path,body:req.postDataJSON()}); return reply({}) }
      if (path.includes(id(30))) {
        if (delayed) await new Promise(resolve=>releases.push(resolve))
        return reply([{author_kind:'user',content:[{type:'text',text:'仅限原群'}]}])
      }
      return reply([])
    }
    if (path==='/v1/settings/effective') {
      const row=rows.find(w=>w.id===url.searchParams.get('workspace'))
      if (!row) return reply({},404)
      const defaults={'routing.profile':'chat','memory.read_scopes':[], 'memory.write_scope':null,
        'notify.channels':[], 'notify.quiet_hours':null, 'budget.daily_cents':null, 'automation.paused':false}
      const settings=Object.fromEntries(Object.keys(defaults).map(k=>[k,{
        available:true,source:Object.hasOwn(row.settings,k)?'workspace':'instance',
        value:row.settings[k]??defaults[k],
      }]))
      return reply({workspace:row.id,version:row.version,settings})
    }
    if (path==='/v1/notification-channels') return reply({items:[
      {name:'团队 <img>',id:id(85),verified_at:'verified',enabled:true},
      {name:'未验证通道',id:id(86),verified_at:null,enabled:true},
    ]})
    if (path==='/v1/routing') return reply([{profile:'academic'}])
    if (path==='/v1/role-templates') return reply([
      {id:'writing',name:'写作 <img>',instructions:'按提纲写稿'},{id:'reviewer',name:'审校',instructions:'逐条核对'.repeat(40)}])
    if (verb==='GET') return reply([])
    const body=req.postDataJSON()
    writes.push({path,verb,body})
    if (path==='/v1/workspaces' && verb==='POST') {
      const created=make(body.key,body.title,16,99)
      rows.push(created)
      return reply(created,201)
    }
    if (path==='/v1/bots') {
      const made={...bots[0],id:id(70+bots.length),name:body.name,projects:body.projects}
      bots.push(made)
      return reply(made,201)
    }
    const row=rows.find(r=>path==='/v1/workspaces/'+r.id || path==='/v1/workspaces/'+r.id+'/bots')
    if (!row) { errors.push(path); return reply({},404) }
    if (fail) return reply({error:{code:'invalid_setting'}},422)
    if (verb==='DELETE') {
      if (+url.searchParams.get('if_version')!==row.version) errors.push('missing delete precondition')
      rows.splice(rows.indexOf(row),1)
      return route.fulfill({status:204})
    }
    if (body.if_version!==row.version) return reply({error:{code:'version_conflict'}},409)
    if (verb==='PATCH') {
      const {if_version,...patch}=body
      if (patch.settings) {
        for (const [key,value] of Object.entries(patch.settings)) {
          if (value===null) delete row.settings[key]
          else row.settings[key]=value
        }
      } else Object.assign(row,patch)
    } else if (verb==='PUT') {
      row.bots=body.bots.map((m,i)=>({...m,idx:i,pending:0,running:0,automations:0}))
      row.bot_ids=row.bots.map(m=>m.bot_id)
      row.group_id=row.bots.length?id(60):null
    } else errors.push(verb)
    row.version++
    return reply(row)
  })

  const side=page.locator('.ws-list'), nav=k=>side.locator('[data-ws="'+k+'"]')
  const menu=page.locator('#mgmt'), modal=page.locator('#workspace-members')
  const ask=page.locator('#ask')
  const tab=k=>menu.locator('[data-w="'+k+'"]')
  const config=menu.locator('[data-workspace-config]')
  const save=config.getByRole('button',{name:'保存设置'})
  const open=()=>page.locator('#side .side-foot [data-act=cmdk]').click()
  const close=()=>menu.locator('[data-act=mClose]').click()
  const click=name=>modal.getByRole('button',{name,exact:true}).click()
  const members=page.locator('.conv-list')
  const assertMembers=async names=>assert.deepEqual(await members.locator('button:not([data-id=g]) .meta b').allTextContents(),names)
  await page.goto(origin+'/',{waitUntil:'networkidle'})
  await nav('research').getByText('科研组').waitFor()
  await assertMembers(['研究员'])
  await page.getByText('仅限原群').waitFor()
  assert.equal(await side.locator('img').count(),0)
  assert.equal(await members.getByTitle('3 个自动任务').count(),1)
  await ask.fill('研究群草稿')
  await nav('learning').click()
  await assertMembers(['学习教练 <img>'])
  assert.equal(await members.locator('img').count(),0)
  assert.equal(await ask.inputValue(),'')
  await ask.fill('阅读群草稿')
  delayed=true
  await nav('research').click()
  assert.equal(await ask.inputValue(),'研究群草稿')
  await open()
  await config.getByLabel('名称').fill('科研 <img>')
  await config.getByLabel('排序').fill('32')
  await config.getByRole('button',{name:'星标'}).click()
  await save.click()
  await nav('research').getByText('科研 <img>').waitFor()
  assert.deepEqual(writes[0],{verb:'PATCH',path:'/v1/workspaces/'+lab.id,
    body:{if_version:1,title:'科研 <img>',idx:32,icon:'star',hidden:false}})
  assert.equal(await page.locator('#mgmt img,.ws-list img').count(),0)
  assert.deepEqual(await side.locator('b').allTextContents(),['阅读 <img>','科研 <img>','日常','新建'])
  await menu.getByRole('button',{name:'调整成员'}).click()
  if (process.env.SHOTS) await modal.screenshot({path:process.env.SHOTS+'/members-test.png'})
  await click('加入 口译员')
  assert.equal(await modal.getByRole('button',{name:'加入 口译员',exact:true}).count(),0)
  await click('上移 口译员')
  // Focus follows the moved row, so the keyboard can go on.
  assert.equal(await page.evaluate(()=>document.activeElement.getAttribute('aria-label')),'下移 口译员')
  await click('主工作面 口译员')
  assert.equal(await modal.getByRole('button',{name:'主工作面 口译员',exact:true}).getAttribute('aria-pressed'),'true')
  await click('保存成员')
  await modal.waitFor({state:'detached'})
  assert.deepEqual(writes[1],{verb:'PUT',path:'/v1/workspaces/'+lab.id+'/bots',body:{if_version:2,
    bots:[{bot_id:bots[2].id,primary:true},{bot_id:bots[0].id,primary:true}]}})
  await close()
  await assertMembers(['口译员','研究员'])
  assert.equal(await ask.inputValue(),'')
  delayed=false
  assert.ok(releases.length)
  for (const release of releases) release()
  await page.waitForLoadState('networkidle')
  assert.doesNotMatch(await page.locator('#abody').innerText(),/仅限原群/)
  await nav('learning').click()
  assert.equal(await ask.inputValue(),'阅读群草稿')
  await nav('research').click()
  await ask.fill('新群确认')
  await ask.press('Enter')
  await page.waitForFunction(()=>!document.getElementById('ask').value)
  assert.deepEqual(sent,[{path:'/v1/conversations/'+lab.group_id+'/messages',body:{content:[{type:'text',text:'新群确认'}]}}])

  // Another browser switched the roster. Do not redirect the existing draft or leak messages.
  lab.version++
  lab.bots.pop()
  lab.bot_ids.pop()
  lab.group_id=id(61)
  await ask.fill('不能发给新成员')
  await ask.press('Enter')
  await page.getByText(/消息未发送，请重新确认收件人/).waitFor()
  assert.equal(sent.length,1)
  assert.equal(await ask.inputValue(),'')
  await assertMembers(['口译员'])

  // Hide, restore, reject validation, detect a concurrent update, refresh after conflict.
  await open()
  await config.getByLabel('显示在左栏').uncheck()
  await save.click()
  await nav('research').waitFor({state:'detached'})
  assert.equal(await nav('learning').getAttribute('aria-current'),'true')
  assert.equal(await ask.inputValue(),'阅读群草稿')
  await tab('research').click()
  await config.getByLabel('显示在左栏').check()
  await save.click()
  await nav('research').waitFor()
  fail=true
  await config.getByLabel('名称').fill('无效变更')
  await save.click()
  await page.getByText(/请检查工作面名称/).waitFor()
  assert.equal(lab.title,'科研 <img>')
  fail=false
  lab.title='其他设备的名称'
  lab.version++
  await save.click()
  await nav('research').getByText(lab.title).waitFor()
  assert.equal(await config.getByLabel('名称').inputValue(),lab.title)
  assert.equal(await menu.locator('[data-workspace-delete]').count(),0)

  // Real settings are versioned per domain. Save only changed keys and preserve zero limits.
  const defaults=menu.locator('[data-workspace-defaults]')
  const select=(name,value)=>defaults.getByLabel(name,{exact:true}).selectOption(value)
  const submit=defaults.getByRole('button',{name:'保存默认值'})
  const savedVersion=lab.version
  await select('默认模型档案','academic')
  await select('默认召回范围','here')
  await select('默认记忆写入',lab.hub_id)
  await select('外发通知','pick')
  await defaults.getByLabel('团队 <img>').check()
  assert.doesNotMatch(await defaults.innerText(),/未验证通道/)
  assert.equal(await defaults.locator('img').count(),0)
  await select('免打扰','set')
  await defaults.getByLabel('时区').fill('Asia/Shanghai')
  await select('自动触发','pause')
  await defaults.getByLabel('每日预算（美分）').fill('0')
  await submit.click()
  await defaults.getByText(/本工作面覆盖/).first().waitFor()
  assert.deepEqual(writes.at(-1).body,{if_version:savedVersion,settings:{
    'routing.profile':'academic','memory.read_scopes':[lab.scope_id],'memory.write_scope':lab.hub_id,
    'notify.channels':[id(85)],'notify.quiet_hours':{start:'22:00',end:'08:00',tz:'Asia/Shanghai'},
    'automation.paused':true,'budget.daily_cents':0,
  }})
  assert.ok(await submit.isDisabled())
  await tab('daily').click()
  assert.equal(await defaults.getByLabel('默认模型档案').inputValue(),'')
  assert.equal(await defaults.getByLabel('每日预算（美分）').inputValue(),'')
  await tab('research').click()
  assert.equal(await defaults.getByLabel('默认模型档案').inputValue(),'academic')
  await select('默认模型档案','')
  await select('外发通知','none')
  await submit.click()
  await defaults.getByText(/实例默认/).first().waitFor()
  assert.deepEqual(writes.at(-1).body,{if_version:savedVersion+1,settings:{'routing.profile':null,'notify.channels':[]}})
  assert.equal(lab.settings['budget.daily_cents'],0)
  assert.deepEqual(daily.settings,{})
  // Custom workspaces start empty. The browser remembers only the owned workspace ID.
  await menu.getByRole('button',{name:'新工作面'}).click()
  const create=page.locator('#workspace-new')
  await create.getByLabel('名称').fill('测试项目')
  await create.getByText('高级').click()
  await create.getByLabel('标识').fill('lab-x')
  await create.getByRole('button',{name:'创建工作面'}).click()
  await create.waitFor({state:'detached'})
  await nav('c-lab-x').click()
  await assertMembers([])
  await page.getByText('这里放什么？').waitFor()
  await page.reload({waitUntil:'networkidle'})
  assert.equal(await nav('c-lab-x').getAttribute('aria-current'),'true')
  await page.locator('#side [data-workspace-members]').click()
  await click('加入 研究员')
  await click('移除 研究员')
  await click('取消')
  assert.equal(writes.at(-1).verb,'POST')
  await open()
  await Promise.all([page.waitForEvent('dialog').then(d => d.accept()), menu.locator('[data-workspace-delete]').click()])
  await nav('c-lab-x').waitFor({state:'detached'})
  assert.equal(writes.at(-1).verb,'DELETE')
  assert.equal(await nav('learning').getAttribute('aria-current'),'true')
  await close()
  // Create a bot in a workspace. A failed join keeps the bot and does not create a second one.
  await open()
  await tab('research').click()
  await menu.locator('.mgnav [data-s="bots"]').click()
  await menu.locator('[data-bot-new]').click()
  const making=page.locator('#bot-new')
  await making.getByRole('button',{name:'自己填写'}).click()
  assert.equal(await making.locator('img').count(),0)
  assert.equal(await making.locator('[name=space]').inputValue(),'research')
  await making.locator('[name=name]').fill(' 审稿人 <img> ')
  await making.locator('[name=template]').selectOption('reviewer')
  assert.ok((await making.locator('[data-template-note]').innerText()).endsWith('…'))
  await making.locator('[name=instructions]').fill('只看证据')
  const before=writes.length, total=bots.length, was=lab.bots.length
  fail=true
  await making.getByRole('button',{name:'创建'}).click()
  await making.getByText(/没能加入工作面/).waitFor()
  fail=false
  await making.getByRole('button',{name:'创建'}).click()
  await making.waitFor({state:'detached'})
  assert.equal(bots.length,total+1)
  const [made,...joins]=writes.slice(before)
  assert.match(made.body.slug,/^bot-[0-9a-f]{8}$/)
  assert.deepEqual({...made.body,slug:''},{template:'reviewer',name:'审稿人 <img>',slug:'',instructions:'只看证据',style:'',projects:[lab.hub_id]})
  assert.equal(joins.length,2)
  assert.deepEqual(joins.at(-1).body.bots.at(-1),{bot_id:bots.at(-1).id,primary:true})
  assert.equal(lab.bots.length,was+1)
  await menu.locator('.botc').getByText('审稿人 <img>').waitFor()
  await close()
  // A failed bootstrap and list cannot promote unrelated project bots into a workspace.
  offline=true
  await page.reload({waitUntil:'networkidle'})
  await assertMembers([])
  await ask.fill('无网络时不发送')
  await ask.press('Enter')
  await page.getByText(/消息未发送，请重新确认收件人/).waitFor()
  assert.equal(sent.length,1)
  assert.deepEqual(errors,[])
  console.log('PASS Studio workspaces: owned settings, conflicts, hide/order, custom layouts, bot roster and stale recipient isolation')
} finally { await browser.close() }
