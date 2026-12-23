// W-08. Exercise the built Studio with an intercepted browser session and API only.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'

const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const dist=process.env.MANTLE_STUDIO_DIST || fileURLToPath(new URL('../dist/',import.meta.url))
const origin='https://mantle.invalid', auditPath='/v1/memory/audit'
const id=n=>n.toString(16).padStart(8,'0')+'-0000-4000-8000-000000000123'
const user=id(1), bot=id(2), group=id(3), revoked=id(4), outsider=id(5)
const homeMemory=id(10), groupMemory=id(11), run=id(12), hiddenRun=id(13)
const at='2026-01-15T14:52:01.345000Z'
const memberSpace='group:'+group
const memoryText='共享记忆正文 <img>'
const row=(n,owner={kind:'user',id:user},changes={})=>({
  id:id(n),owner,at,actor:{kind:'bot',id:bot,user_id:user},op:'read',
  memory_ids:[homeMemory],scope_id:null,context:null,decision:'allow',reason:null,...changes,
})
const personal=row(130,undefined,{context:{kind:'run',id:run},content:'Unexpected memory body'})
const sharedOwner={kind:'group',id:group}
const shared=row(500,sharedOwner,{actor:{kind:'member_bot',id:bot,user_id:user},memory_ids:[groupMemory],
  scope_id:memberSpace+'/project:lab',context:{kind:'run',id:hiddenRun},decision:'ask',reason:'sensitive_requires_approval'})
const foreign=row(201,{kind:'user',id:outsider},{memory_ids:[id(15)]})
const personalRows=Array.from({length:41},(_,i)=>i===0?personal:row(100-i))
const sharedRows=Array.from({length:101},(_,i)=>i===0?shared:row(400-i,sharedOwner,{memory_ids:[groupMemory]}))
const cursorFor=entry=>entry.at.replace(/Z$/,'+00:00')+'|access:'+entry.id
const csvBody=entries=>'id,at,op,decision\r\n'+entries.map(r=>[r.id,r.at.replace(/Z$/,'+00:00'),r.op,r.decision].join(',')+'\r\n').join('')
const files=new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],
  ['/studio/app.css','app.css'],['/studio/memory-access.js','memory-access.js']])
const workspaces=['research','learning','daily'].map((key,idx)=>{
  const scope_id='user:'+user+'/domain:'+key
  return {id:id(20+idx),scope_id,hub_id:scope_id+'/project:hub',icon:key,idx,key,
    title:['科研','学习','日常'][idx],bot_ids:[],group_id:null,version:1,hidden:false,settings:{},bots:[]}
})
const fixtures={
  '/v1/auth/session':{user_id:user,csrf_token:'fixture-only'},'/v1/me':{username:'fixture'},
  '/v1/bots':[{id:bot,name:'实验员 <img>',status:'active',runtime:{kind:'native'}}],
  '/v1/workspaces/bootstrap':workspaces,'/v1/workspaces':workspaces,
  '/v1/daily/calendar':{events:[],marks:[]},'/v1/duties':{},'/v1/scopes':{items:[],next_cursor:null},
  '/v1/notifications':{items:[]},'/v1/memory/access':{items:[],next_cursor:null,grants:[]},
  '/v1/groups':{items:[{id:group,name:'实验室 <img>',role:'member'},{id:revoked,name:'失去访问的空间',role:'member'}]},
}
const options={executablePath:process.env.CHROME,headless:true}
const browser=await chromium.launch(options)
const releases=[]
try {
  const page=await browser.newPage({viewport:{width:1500,height:920},offline:true,serviceWorkers:'block',timezoneId:'UTC'})
  page.setDefaultTimeout(5000)
  await page.addInitScript(()=>{window.WebSocket=class {send(){} close(){}}})
  const errors=[], requests=[], downloads=[], reads=[]
  let foreignList=false, foreignDetail=false, repeatCursor=false, revokedShared=false
  let holdList=null, holdCsv=null, holdDetail=null
  const hold=()=>{
    let start, release
    const started=new Promise(resolve=>{start=resolve})
    const resume=new Promise(resolve=>{release=resolve})
    releases.push(release)
    return {release,async wait(){start();await resume},async waitForStart(){
      await Promise.race([started,delay(5000,undefined,{ref:false}).then(()=>{throw Error('Expected a deferred audit request')})])
    }}
  }
  page.on('pageerror',error=>errors.push(error.message))
  page.on('download',download=>downloads.push(download.suggestedFilename()))
  const statusError={error:{code:'not_found',message:'Private server detail'}}
  await page.route('**/*',async route=>{
    const request=route.request(),url=new URL(request.url()),path=url.pathname
    const reply=(json,status=200)=>route.fulfill({json,status})
    if (url.origin!==origin) return route.abort()
    if (files.has(path)) return route.fulfill({body:readFileSync(join(dist,files.get(path))),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('.css')?'text/css':'application/javascript'})
    if (path in fixtures) return reply(fixtures[path])
    if (path==='/v1/automation/overview') {
      const key=url.searchParams.get('workspace')
      const summary={schedule:1,remind:0,event:0,next_fire_at:null,last_fired_at:null,last_result:null,failure_streak:0}
      return reply({workspace:workspaces.find(w=>w.key===key)?.id,key,summary,bots:[],items:[]})
    }
    if (path==='/v1/memory/'+homeMemory || path==='/v1/memory/'+groupMemory) {
      reads.push(path)
      const pending=holdDetail
      holdDetail=null
      if (pending) await pending.wait()
      const sharedId=path.endsWith(groupMemory)
      return reply({id:sharedId?groupMemory:homeMemory,owner_kind:sharedId?'group':'user',
        owner_id:foreignDetail?outsider:sharedId?group:user,content:sharedId?memoryText:'个人记忆正文'})
    }
    if (path==='/v1/runs/'+run) {reads.push(path);return reply({id:run,status:'done',summary:'Private run summary'})}
    if (path==='/v1/runs/'+hiddenRun) {reads.push(path);return reply(statusError,404)}
    if (path===auditPath) {
      const query=Object.fromEntries(url.searchParams),csv=query.format==='csv'
      requests.push(query)
      if (request.method()!=='GET' || query.view!=='access' || query.limit!==(csv?'100':'40') ||
          request.headers().accept!==(csv?'text/csv':'application/json')) errors.push('Unexpected audit request')
      const pending=csv?holdCsv:holdList
      if (csv) holdCsv=null
      else holdList=null
      if (pending) await pending.wait()
      if (query.space==='group:'+revoked || (query.space===memberSpace && revokedShared)) return reply(statusError,404)
      const source=query.space===memberSpace?sharedRows:personalRows
      const filtered=source.filter(r=>(!query.actor||r.actor.id===query.actor) &&
        (!query.op||r.op===query.op) && (!query.memory_id||r.memory_ids.includes(query.memory_id)))
      const limit=+query.limit, start=query.cursor?filtered.findIndex(r=>cursorFor(r)===query.cursor)+1:0
      if (query.cursor && !start) errors.push('Unexpected continuation cursor')
      const entries=filtered.slice(start,start+limit)
      const continuation=repeatCursor && query.cursor?query.cursor:
        filtered.length>start+limit?cursorFor(entries.at(-1)):null
      if (csv) return route.fulfill({body:csvBody(entries),contentType:'text/csv; charset=utf-8',
        headers:continuation?{'X-Mantle-Next-Cursor':continuation}:{}})
      return reply({items:foreignList?[foreign]:entries,next_cursor:continuation,retention_days:180})
    }
    if (request.method()!=='GET') errors.push(request.method()+' '+path)
    return reply([])
  })

  const settings=page.locator('#mgmt'), memory=settings.locator('[data-memory-access]')
  const audit=memory.locator('[data-memory-audit]'), browse=memory.getByRole('tab',{name:'浏览'})
  const tab=memory.getByRole('tab',{name:'审计'}), pendingTab=memory.getByRole('tab',{name:'待处理'})
  const rowAt=entry=>audit.locator('[data-ma-row="'+entry.id+'"]')
  const rows=audit.locator('[data-ma-row]')
  const detail=audit.locator('[data-ma-detail]')
  const input=name=>audit.locator('[name="'+name+'"]')
  const filter=()=>audit.getByRole('button',{name:'筛选',exact:true}).click()
  const action=name=>audit.locator('[data-ma-action="'+name+'"]')
  const refresh=()=>memory.locator('[data-mem-op=refresh]').click()
  const link=(entry,kind)=>rowAt(entry).locator('[data-ma-link="'+kind+'"]')
  const finish=async(pending,matches)=>{
    const response=page.waitForResponse(r=>matches(new URL(r.url())))
    pending.release()
    await (await response).finished()
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
  }

  await page.goto(origin+'/',{waitUntil:'networkidle'})
  await page.locator('#top [data-auto-part=top] button').click()
  await settings.locator('[data-act=mOpen][data-s=memory]').click()
  await memory.getByText('没有符合的记忆').waitFor()
  await pendingTab.click()
  await memory.getByText('暂无敏感读取申请或授权').waitFor()
  await tab.click()
  await rowAt(personal).waitFor()
  assert.deepEqual(requests,[{view:'access',limit:'40'}])
  assert.equal(await rows.count(),40)
  assert.equal(await audit.locator('img').count(),0)
  assert.match(await rowAt(personal).innerText(),/实验员 <img>/)
  assert.match(await audit.innerText(),/保留 180 天/)
  assert.doesNotMatch(await audit.innerText(),/Unexpected memory body/)
  assert.deepEqual(reads,[])

  await link(personal,'memory').click()
  await detail.getByText('个人记忆正文',{exact:true}).waitFor()
  await action('close').click()
  assert.equal(await detail.isVisible(),false)
  await link(personal,'run').click()
  await detail.getByText('已完成',{exact:true}).waitFor()
  assert.doesNotMatch(await detail.innerText(),/Private run summary/)
  await action('more').click()
  await rowAt(personalRows.at(-1)).waitFor()
  assert.equal(requests.at(-1).cursor,cursorFor(personalRows[39]))
  assert.equal(await rows.count(),41)
  assert.equal(await action('more').isVisible(),false)
  repeatCursor=true
  await refresh()
  await action('more').click()
  await audit.getByText('无法读取审计记录，请刷新重试。',{exact:false}).waitFor()
  assert.equal(await rows.count(),40)
  repeatCursor=false

  const unfilteredCount=requests.length
  await input('actor').fill('invalid')
  await filter()
  await audit.getByText('操作者和记忆 ID 必须是有效的 UUID。',{exact:false}).waitFor()
  await input('actor').fill(bot)
  await input('from').fill('2026-01-16T09:00')
  await input('to').fill('2026-01-15T09:00')
  await filter()
  await audit.getByText('开始时间须早于或等于结束时间。',{exact:false}).waitFor()
  assert.equal(requests.length,unfilteredCount)

  const pendingDetail=holdDetail=hold()
  await link(personal,'memory').click()
  await pendingDetail.waitForStart()
  const pendingList=holdList=hold()
  await refresh()
  await pendingList.waitForStart()
  await input('space').selectOption(memberSpace)
  await input('op').selectOption('read')
  await input('memory_id').fill(groupMemory)
  await input('from').fill('2026-01-14T09:00')
  await input('to').fill('2026-01-16T09:00')
  await filter()
  await rowAt(shared).waitFor()
  const expectedFilters={view:'access',limit:'40',actor:bot,op:'read',memory_id:groupMemory,
    from:'2026-01-14T09:00:00.000Z',to:'2026-01-16T09:00:00.000Z',space:memberSpace}
  assert.deepEqual(requests.at(-1),expectedFilters)
  await finish(pendingList,u=>u.pathname===auditPath && !u.searchParams.has('space'))
  await finish(pendingDetail,u=>u.pathname==='/v1/memory/'+homeMemory)
  assert.equal(await rowAt(personal).count(),0)
  assert.equal(await detail.isVisible(),false)
  assert.match(await rowAt(shared).innerText(),/敏感记忆需要批准/)
  await link(shared,'memory').click()
  await detail.getByText(memoryText,{exact:true}).waitFor()
  assert.equal(await detail.locator('img').count(),0)
  foreignDetail=true
  await link(shared,'memory').click()
  await detail.getByText('此记忆不可用。',{exact:true}).waitFor()
  await link(shared,'run').click()
  await detail.getByText('此运行不可用。',{exact:true}).waitFor()
  assert.doesNotMatch(await detail.innerText(),/Private server detail/)

  async function download(name,index,data) {
    const ready=page.waitForEvent('download')
    await action(name).click()
    const file=await ready
    assert.equal(file.suggestedFilename(),'mantle-memory-audit-'+index+'.csv')
    assert.equal(readFileSync(await file.path(),'utf8'),csvBody(data))
  }
  await download('export',1,sharedRows.slice(0,100))
  assert.deepEqual(requests.at(-1),{...expectedFilters,limit:'100',format:'csv'})
  await download('export-more',2,sharedRows.slice(100))
  assert.deepEqual(requests.at(-1),{...expectedFilters,limit:'100',format:'csv',cursor:cursorFor(sharedRows[99])})
  await action('export-more').waitFor({state:'hidden'})

  revokedShared=true
  await action('export').click()
  await audit.getByText('审计空间不可用。',{exact:true}).waitFor()
  assert.equal(await rows.count(),0)
  assert.equal(await detail.isVisible(),false)
  assert.equal(await action('export').isDisabled(),true)
  revokedShared=false
  await refresh()
  await rowAt(shared).waitFor()

  const previousExport=holdCsv=hold()
  await action('export').click()
  await previousExport.waitForStart()
  await input('space').selectOption('group:'+revoked)
  await filter()
  await audit.getByText('审计空间不可用。',{exact:false}).waitFor()
  await finish(previousExport,u=>u.pathname===auditPath && u.searchParams.get('format')==='csv')
  assert.deepEqual(downloads,['mantle-memory-audit-1.csv','mantle-memory-audit-2.csv'])
  assert.equal(await rows.count(),0)
  assert.equal(await action('export').isDisabled(),true)
  assert.doesNotMatch(await audit.innerText(),/Private server detail/)

  foreignList=true
  await input('space').selectOption(memberSpace)
  await filter()
  await audit.getByText('无法读取审计记录，请刷新重试。',{exact:false}).waitFor()
  assert.equal(await rows.count(),0)
  foreignList=false
  await refresh()
  await rowAt(shared).waitFor()
  const retired=holdList=hold()
  await refresh()
  await retired.waitForStart()
  await settings.locator('[data-w=learning]').click()
  await memory.getByText('没有符合的记忆').waitFor()
  await finish(retired,u=>u.pathname===auditPath && u.searchParams.get('space')===memberSpace)
  assert.equal(await audit.count(),0)
  assert.equal(await browse.getAttribute('aria-selected'),'true')
  assert.deepEqual(errors,[])
  console.log('PASS Studio memory audit: personal and group isolation, filters, paging, links, CSV and stale responses')
} finally {
  for (const release of releases) release()
  await browser.close()
}
