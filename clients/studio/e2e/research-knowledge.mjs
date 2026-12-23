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
const files = new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],['/studio/library-view.js','library-view.js'],['/studio/library-view.css','library-view.css'],['/studio/app.css','app.css']])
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
const bot = (n,name,projects,status='active')=>({id:id(n),name,projects,status})
const members = [
  bot(2,'光谱 <img src=x>',[hub]),bot(3,'代数助教',[other]),bot(4,'分析员',[other,hub],'paused'),
  bot(5,'hidden-domain',[parent]),bot(6,'hidden-none',[]),bot(7,'hidden-deleted',[hub],'deleted'),
  bot(8,'hidden-prefix',[hub+'2']),bot(9,'hidden-other',['user:'+id(22)+'/domain:research/project:hub']),
]
const doc = (n,code,scope_id)=>({
  id:id(n),scope_id,code,entry_id:id(n+10),kind:code.startsWith('M')?'manual':'domain',
  version:1,revision:4,bot_onboarding:n===10,summary:'hidden-summary',priority:1,
})
const primary = doc(10,'D-01',hub), manual = doc(11,'M-04',hub), unavailable = doc(12,'D-02',hub)
const docs = scope=>scope===hub ? [primary,manual,unavailable] : [doc(13,'D-01',other)]
const entry = (n,name,scope_id)=>({id:id(n),name,scope_id,format:'markdown'})
const target = entry(21,'光谱手册 <img src=x>',hub)
const reads = (d,revision_read)=>({
  doc_id:d.id,code:d.code,kind:d.kind,revision:d.revision,onboarding:d.bot_onboarding,
  stale:revision_read!==d.revision,revision_read,read_at:revision_read?'2026-12-18T03:20:00Z':null,
})
const pathFor = n=>'/v1/research/bots/'+id(n)+'/knowledge'
let release, received
const delayed = new Promise(resolve=>{ release=resolve })
const held = new Promise(resolve=>{ received=resolve })
const browser = await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const context = await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1570,height:920}})
  const page = await context.newPage()
  page.setDefaultTimeout(6000)
  const errors=[], calls=[], writes=[], opened=[]
  let roster=members, mode='normal'
  page.on('pageerror',err=>errors.push(err.message))
  await page.addInitScript(()=>{
    localStorage.setItem('mwb.lay13.research',JSON.stringify({name:'自定义',root:{t:'grp',id:'test',
      tabs:['bots','kb'],act:'bots'}}))
  })
  await page.route('**/*',async route=>{
    const req=route.request(), url=new URL(req.url()), path=url.pathname
    if (url.origin!==origin) return route.abort()
    if (files.has(path)) return route.fulfill({
      body:readFileSync(new URL('../dist/'+files.get(path),import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('.css')?'text/css':'application/javascript',
    })
    const reply = (json,status=200)=>route.fulfill({json,status})
    const scope = url.searchParams.get('scope')
    if (path in fixtures) return reply(fixtures[path])
    if (path==='/v1/research/lookup' && req.method()==='POST') {
      const {operation,id:docId,scope:project} = req.postDataJSON()
      if (operation!=='research.backlinks' || docId!==manual.id || project!==hub) errors.push('lookup')
      return reply({operation,scope:project,items:[]})
    }
    if (req.method()!=='GET') writes.push(path)
    if (path==='/v1/bots') return reply(roster)
    if (path==='/v1/research/queue') return reply({scope_id:scope,queued:[],running:[],recent:[],revision:1})
    if (path==='/v1/research/docs') return reply(mode==='foreign'?[{...primary,scope_id:other}]:docs(scope))
    if (path==='/v1/documents') {
      const project = url.searchParams.get('scope_id')
      if (project===other) return reply({items:[entry(23,'代数教材',other)]})
      if (project!==hub) errors.push('names')
      if (url.searchParams.get('cursor')===id(20)) return reply({items:[target]})
      return reply({items:[entry(20,'光谱教材',hub),entry(22,'hidden-document',other)],next_cursor:id(20)})
    }
    if (path.startsWith('/v1/research/bots/')) {
      calls.push([path,scope])
      if (!(scope===hub?[pathFor(2),pathFor(4)]:scope===other?[pathFor(3),pathFor(4)]:[]).includes(path))
        errors.push('not a project member')
      if (mode==='hold' && path===pathFor(2)) {received(); await delayed}
      if (mode==='denied' && path===pathFor(4)) return reply({error:{message:'hidden-error'}},404)
      if (mode==='mismatch') return reply([reads(primary,5),reads(manual,4),reads(unavailable,4)])
      const revisions=path===pathFor(2) ? [4,2,null] : [4,4,4]
      return reply(docs(scope).map((d,i)=>reads(d,revisions[i])))
    }
    if (path==='/v1/documents/'+target.id) {
      opened.push(target.id)
      return reply({...target,library_item_id:target.id,snapshot_version_id:id(51),seq:1,snapshot_seq:1})
    }
    if (path==='/v1/library/'+target.id+'/content' && url.searchParams.get('version')===id(51)) {
      const body = Buffer.from('光谱手册正文 <img src=x>')
      return route.fulfill({status:206,body,headers:{'content-length':String(body.length)}})
    }
    if (path.startsWith('/v1/documents/') || path.startsWith('/v1/library/')) errors.push(path)
    return reply([])
  })
  await page.goto(origin+'/',{waitUntil:'domcontentloaded'})
  const select = page.locator('#top [data-research-project]')
  const panel = page.locator('[data-live-knowledge]')
  const card = name=>panel.locator('.kcard2').filter({hasText:name})
  const first = card('光谱 <img src=x>')
  const refresh = ()=>panel.locator('[data-knowledge-refresh]').click()
  await select.waitFor()
  await page.locator('[data-rules-view="know"]').click()
  await first.waitFor()
  assert.deepEqual(calls.map(([path])=>path).sort(),[pathFor(2),pathFor(4)])
  assert.equal(await panel.locator('.kcard2').count(),2)
  assert.equal(await panel.locator('img,[data-act=reread]').count(),0)
  assert.match(await first.innerText(),/已读 r4/)
  assert.match(await first.innerText(),/读过 r2 · 现为 r4/)
  assert.match(await first.innerText(),/未读 · 现为 r4/)
  assert.match(await first.innerText(),/需要重读 1 份/)
  assert.match(await first.innerText(),/文档不可用/)
  assert.match(await card('分析员').innerText(),/已暂停/)
  assert.match(await card('分析员').innerText(),/都是最新/)
  assert.doesNotMatch(await panel.innerText(),/hidden-|代数助教|上下文预算/)
  assert.equal(await first.locator('button[data-library-entry]').count(),2)
  assert.deepEqual(opened,[])
  await first.getByRole('button',{name:/光谱手册/}).click()
  const library = page.locator('[data-live-library]')
  await library.getByText('光谱手册正文 <img src=x>',{exact:true}).waitFor()
  assert.equal(await library.locator('img').count(),0)
  assert.deepEqual(opened,[target.id])
  assert.deepEqual(writes,[])

  // The user reading the document must not advance the Bot's recorded read.
  await page.locator('[data-act="actTab"][data-pid="bots"]').click()
  await first.getByText('读过 r2 · 现为 r4').waitFor()
  mode='denied'
  await refresh()
  await card('分析员').getByText('无法核对阅读状态，请刷新。').waitFor()
  assert.doesNotMatch(await panel.innerText(),/hidden-|都是最新/)
  assert.match(await first.innerText(),/需要重读/)
  mode='mismatch'
  await refresh()
  await first.getByText('无法核对阅读状态，请刷新。').waitFor()
  assert.equal(await panel.locator('[data-library-entry]').count(),0)
  mode='foreign'
  const before = calls.length
  await refresh()
  await panel.getByText('无法读取当前项目的知识，请刷新。').waitFor()
  assert.equal(calls.length,before)

  // An old read arriving after a project switch cannot replace the active cards.
  mode='hold'
  await refresh()
  await held
  await select.selectOption(other)
  await card('代数助教').waitFor()
  const response = page.waitForResponse(r=>new URL(r.url()).pathname===pathFor(2))
  release()
  await (await response).finished()
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
  assert.doesNotMatch(await panel.innerText(),/光谱|hidden-/)
  assert.match(await panel.innerText(),/代数教材/)
  assert.equal(await panel.locator('.kcard2').count(),2)
  roster = members.filter(bot=>!bot.projects.includes(other))
  const count = calls.length
  await refresh()
  await panel.getByText('当前项目尚未关联 Bot。').waitFor()
  assert.equal(calls.length,count)
  assert.deepEqual(writes,[])
  assert.deepEqual(errors,[])
  console.log('PASS Studio Bot knowledge: project membership, revisions, verified library entries and races')
} finally {
  release()
  await browser.close()
}
