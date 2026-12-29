// Run against the packaged Studio, with offline HTTP and an in-memory WebSocket.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const origin = 'https://mantle.invalid'
const id = n=>n.toString(16).padStart(8,'0')+'-0000-4000-8000-000000000000'
const user=id(1), root='user:'+user, parent=root+'/domain:research'
const hub=parent+'/project:hub', other=parent+'/project:other', channel='research:'+hub
const scopes=[hub,other].map((scope,i)=>({id:scope,kind:'project',parent_id:parent,status:'active',
  owner_id:user,owner_kind:'user',title:i?'代数研究':'光谱分析'}))
const assets=new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],['/studio/app.css','app.css']])
assets.set('/studio/queue-parts.js', 'queue-parts.js')
for (const name of ['weekly-report.js', 'draft-view.js', 'chat-markdown.js', 'library-view.css']) assets.set('/studio/' + name, name)
const fixtures={
  '/v1/auth/session':{user_id:user,csrf_token:'fixture'},
  '/v1/me':{username:'fixture'},
  '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>{
    const scope_id=root+'/domain:'+key
    return {key,title:key,scope_id,hub_id:scope_id+'/project:hub',bot_ids:[],group_id:null,created:[]}
  }),
  '/v1/scopes':{items:scopes,next_cursor:null},
  '/v1/daily/calendar':{events:[],marks:[]},'/v1/notifications':{items:[]},'/v1/duties':{},
}
const variant=(n)=>({id:id(n),idea_id:id(2),title:'版本'+n,slug:'v'+n,parent_id:null,status:'queued'})
const doc={id:id(21),scope_id:hub,name:'光谱稿',library_item_id:id(21),snapshot_version_id:id(22),
  format:'markdown',snapshot_seq:1,seq:1}
const snapshot={id:id(25),scope_id:hub,code:'T-1',version_no:1,kind:'table',
  cells:[{metric:'score',value:.82,citation:'r-03@9'}]}
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const context=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1730,height:1040}})
  const page=await context.newPage()
  const errors=[], requests=[], writes=[]
  let title='实验方案', revision=1, report='本周报告'
  page.setDefaultTimeout(5000)
  page.on('pageerror',e=>errors.push(e.message))
  await page.clock.install()
  await page.addInitScript(()=>{
    Object.defineProperty(navigator,'onLine',{get:()=>true})
    window.sockets=[]
    window.WebSocket=class {
      constructor(url) {
        this.url=String(url)
        this.sent=[]
        this.closed=false
        window.sockets.push(this)
        queueMicrotask(()=>{this.late=this.onmessage;this.onopen?.()})
      }
      send(text) { this.sent.push(JSON.parse(text)) }
      close() { this.closed=true }
    }
  })
  await page.route('**/*',async route=>{
    const req=route.request(), url=new URL(req.url()), path=url.pathname
    if (url.origin!==origin) return route.abort()
    if (assets.has(path)) return route.fulfill({
      body:readFileSync(new URL('../dist/'+assets.get(path),import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('.css')?'text/css':'application/javascript',
    })
    const reply=json=>route.fulfill({json})
    const scope=url.searchParams.get('scope')
    requests.push({path,scope})
    if (path in fixtures) return reply(fixtures[path])
    if (req.method()!=='GET') writes.push(path)
    if (path==='/v1/research/ideas') return reply(scope===hub ? [{id:id(2),scope_id:hub,
      title,slug:'light',tags:[],status:'active',variants:[variant(3),variant(4)]}] : [])
    if (path==='/v1/research/queue') return reply({scope_id:scope,revision,running:[],recent:[],
      queued:scope===hub?[3,4].map((n,rank)=>({id:id(n+2),scope_id:scope,rank,variant_id:id(n),
        state:'queued',resources:{gpus:1}})):[]})
    const issue={id:id(20),scope_id:hub,period_start:'2026-12-14T08:00:00Z',period_end:'2026-12-21T08:00:00Z',state:'done'}
    if (path==='/v1/research/weekly') return reply(scope===hub?[issue]:[])
    if (path==='/v1/research/weekly/'+issue.id) return reply({...issue,markdown:report,stats:{},metrics:[],baselines:[],picks:{},left:[],table:null,
      parts:{summary:{headline:report,points:[],next:[]},experiments:{items:[]},findings:{items:[]}}})
    if (path==='/v1/documents') return reply({items:scope===other?[]:[doc],next_cursor:null})
    if (path==='/v1/documents/'+doc.id) return reply(doc)
    if (path==='/v1/library/'+doc.id+'/content')
      return route.fulfill({body:'{{T-1}}',status:206,headers:{'content-length':'7'}})
    if (path==='/v1/research/drafts/check') return reply({materials:[
      {kind:'table',id:snapshot.id,code:snapshot.code,status:'current'}],warnings:[]})
    if (path==='/v1/research/snapshots') return reply([snapshot])
    if (path==='/v1/research/snapshots/'+snapshot.id+'/status') return reply({stale:true,
      changes:[{old:snapshot.cells[0],new:{metric:'score',value:.91,citation:'r-03@10'}}]})
    return reply([])
  })
  const tick=(ms=360)=>page.clock.fastForward(ms)
  const sockets=()=>page.evaluate(()=>window.sockets.map(({url,sent,closed})=>({url,sent,closed})))
  const send=(...frames)=>page.evaluate(values=>{
    for (const f of values) window.sockets.at(-1).onmessage?.({data:JSON.stringify(f)})
  },frames)
  const subscribed=(seq,ch=channel)=>({op:'subscribed',ch,seq})
  const event=(seq,type='research.queue.changed')=>({ch:channel,seq,type,data:{id:type==='research.queue.changed'?12:id(7)}})
  const subscribe=(name,cursor)=>({op:'subscribe',channels:[cursor?{name,cursor}:{name}]})
  const count=path=>requests.filter(r=>r.path==='/v1/research/'+path && r.scope===hub).length
  const tab=pid=>page.locator('[data-act=actTab][data-pid="'+pid+'"]').click()
  const archive=page.locator('[data-live-archive]')
  const queue=page.locator('[data-live-queue]')
  const order=()=>queue.locator('[data-qv]').evaluateAll(nodes=>nodes.map(el=>el.dataset.qv))
  const select=page.locator('#top [data-research-project]')
  await page.goto(origin+'/',{waitUntil:'domcontentloaded'})
  await archive.getByText(title,{exact:true}).waitFor()
  await queue.locator('[data-qv]').first().waitFor()
  assert.deepEqual(await sockets(),[{url:'wss://mantle.invalid/v1/ws',sent:[subscribe(channel)],closed:false}])
  await send(event('1.2'),subscribed('0.0'),{...event('7.1'),ch:channel+'-other'},
    {...event('7.1'),data:{id:1,body:'private'}},event('7.1','other.changed'),event('bad'))
  await tick()
  assert.equal(count('queue'),1)
  const nextQueue=page.waitForResponse(r=>new URL(r.url()).pathname==='/v1/research/queue')
  await send(event('1.1'),event('1.2'),event('1.2'))
  await tick()
  await nextQueue
  assert.equal(count('queue'),2)
  await send(event('1.2'),event('1.1'))
  await tick()
  assert.equal(count('queue'),2)

  // A notification must not replace an editor, an unrelated search input or a reorder draft.
  await queue.locator('[data-rq=down]').first().click()
  const search=page.locator('[data-search=exp]')
  if (!await search.isVisible()) await page.locator('[data-act=xBrowse][data-kind=exp]').click()
  await search.fill('light')
  await archive.evaluate(node=>{
    const editor=document.createElement('textarea')
    editor.dataset.recordEditor=''
    editor.value='未提交的研究计划'
    node.append(editor)
  })
  title='更新后的方案'
  revision++
  await send(event('1.3','research.idea.changed'),event('1.4'))
  await tick()
  assert.equal(count('ideas'),1)
  assert.equal(count('queue'),2)
  assert.equal(await archive.locator('[data-record-editor]').inputValue(),'未提交的研究计划')
  await archive.locator('[data-record-editor]').evaluate(node=>node.remove())
  await tick(900)
  await archive.getByText(title,{exact:true}).waitFor()
  assert.equal(await search.inputValue(),'light')
  assert.deepEqual(await order(),[id(6),id(5)])
  assert.equal(count('queue'),2)
  await queue.locator('[data-rq=reset]').click()
  const deferred=page.waitForResponse(r=>new URL(r.url()).pathname==='/v1/research/queue')
  await tick(900)
  await deferred
  assert.deepEqual(await order(),[id(5),id(6)])

  await tab('report')
  const reports=page.locator('[data-live-report]')
  await reports.getByText(report,{exact:true}).waitFor()
  report='最新周报'
  await page.evaluate(()=>document.body.appendChild(document.createElement('dialog')).showModal())
  await send(event('1.5','research.report.ready'))
  await tick()
  assert.equal(count('weekly'),1)
  await page.evaluate(()=>document.querySelector('dialog[open]').remove())
  await tick(900)
  await reports.getByText(report,{exact:true}).waitFor()
  assert.equal(count('weekly'),2)

  await tab('draft')
  const draft=page.locator('[data-live-draft]')
  await draft.locator('[data-draft-select]').selectOption(doc.id)
  await draft.getByText('最新',{exact:true}).waitFor()
  await send({...event('1.6','research.snapshot.stale'),data:{id:snapshot.id}})
  await tick()
  await draft.getByText('T-1 · 快照已过期').waitFor()
  // Only an explicit user selection checks the text. No push-triggered write.
  assert.deepEqual(writes,['/v1/research/drafts/check'])

  await page.evaluate(()=>window.sockets[0].onclose({code:1006}))
  await tick(1200)
  assert.deepEqual((await sockets())[1].sent,[subscribe(channel,'1.6')])
  await send(subscribed('9007199254740994.1'))
  await tick()
  await draft.getByText('T-1 · 快照已过期').waitFor()
  const before=count('weekly')
  report='断线后的报告'
  await send(event('9007199254740993.2','research.report.ready'))
  await tick()
  await tab('report')
  await reports.getByText(report,{exact:true}).waitFor()
  assert.ok(count('weekly')>before)
  await send({op:'resync',ch:channel})
  assert.deepEqual((await sockets())[1].sent.at(-1),subscribe(channel))
  await send(subscribed('9007199254740994.2'),event('9007199254740994.3'))
  const queueBefore=count('queue')
  await select.selectOption(other)
  await page.waitForFunction(()=>window.sockets.length===3)
  assert.equal((await sockets())[1].closed,true)
  assert.deepEqual((await sockets())[2].sent,[subscribe('research:'+other)])
  await page.evaluate(f=>window.sockets[1].late({data:JSON.stringify(f)}),event('9007199254740994.4'))
  await tick()
  assert.equal(count('queue'),queueBefore)
  await send(subscribed('0.0','research:'+other),{op:'revoked',ch:'research:'+other})
  assert.equal((await sockets())[2].closed,true)
  await tick(3000)
  assert.equal((await sockets()).length,3)
  await select.selectOption(hub)
  await page.waitForFunction(()=>window.sockets.length===4)
  assert.deepEqual((await sockets())[3].sent,[subscribe(channel)])
  await page.locator('[data-act=ws][data-ws=daily]:visible').first().click()
  assert.equal((await sockets())[3].closed,true)
  await tick(2000)
  assert.equal((await sockets()).length,4)
  assert.deepEqual(errors,[])
  assert.deepEqual(writes,['/v1/research/drafts/check'])
  console.log('PASS Studio research subscription: scoped WS, replay, local refresh, draft guards and teardown')
} finally { await browser.close() }
