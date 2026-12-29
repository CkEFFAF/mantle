// Build with python clients/studio/build.py. Serve the unmodified bundle in an offline browser.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => n.toString(16).padStart(8,'0') + '-0000-4000-8000-000000000000'
const user = id(1), root = 'user:' + user, parent = root + '/domain:research'
const hub = parent + '/project:hub', other = parent + '/project:empty'
const now = '2026-12-14T08:00:00Z'
const project = (scope,title) => ({ id:scope, parent_id:parent, owner_id:user, owner_kind:'user',
  kind:'project', status:'active', title, settings:{}, created_at:now, updated_at:now })
const projects = [
  project(other,'空白课题'), project(hub,'光谱分析'),
  {...project(parent + '/project:old','已归档'),status:'archived'},
  {...project(parent + '/project:wrong','其他账户'),owner_id:id(99)},
]
const creator = {kind:'user',id:user}
const variant = (n,slug,title) => ({
  id:id(n), slug, title, idea_id:id(2), parent_id:n===3 ? null : id(3), status:'queued',
  change_summary:'本地对照', result_summary:'', config:{ hidden:'private-config' },
  key_metric:null, code_refs:[], created_by:creator, version:1, created_at:now,
})
const idea = {
  id:id(2), scope_id:hub, slug:'light', title:'光谱对照', origin:'<img src=x onerror=alert(1)>',
  tags:['对照'], created_by:creator, created_at:now, updated_at:now, version:1, status:'active',
  conclusion:'继续观察', variants:[variant(3,'first','第一版'),variant(4,'second','第二版')],
}
// Side jobs change all the time, so the server lists them first. The oldest one still runs.
const ops = {...idea, id:id(900), slug:'ops', title:'运维：自动入库', tags:['运维'], variants:Array.from({length:332},(_,n) => ({
  ...variant(1000+n, n ? 'job-'+String(n).padStart(12,'0') : 'auto-import', n ? '后台任务 '+n+'：看一眼训练日志有没有停下来' : '验证结果自动入库'),
  idea_id:id(900), parent_id:null, status:n ? 'done' : 'running' }))}
const listedOps = {...ops, archived:232, variants:ops.variants.filter((_,n) => !n || n > 232)}
const source = {repo_id:id(30),commit:'a'.repeat(40),path:'spectral/light.py',role:'impl',lines:[12,18]}
const changed = {...source,commit:'b'.repeat(40),lines:[13,21]}
const cardPath = '/v1/research/repos/'+source.repo_id+'/card'
const excerptId = 'spectral/light.py:Spectrum'
const excerptPath = cardPath+'/excerpts/spectral/light.py%3ASpectrum'
const excerpt = {path:source.path,name:'Spectrum',code:'class Spectrum:\n    return "<spectrum>"',start:12,end:13}
const codeCard = {repo_id:source.repo_id,commit:source.commit,summary:'光谱仓库说明',scanned_at:now,version:1,
  card:{models:[{name:'Spectrum',path:source.path,excerpt:excerptId}]},
  excerpts:[{id:excerptId,path:source.path,name:'Spectrum',start:12,end:13}]}
const bot = (n,name,scope,status='active') => ({id:id(n),name,projects:[scope],status,version:1,tools:[],executor:{kind:'native'}})
const researchBot = bot(32,'光谱 Bot',hub), foreignBot = bot(33,'其他项目 Bot',other), degradedBot = bot(34,'不可用 Bot',hub,'degraded')
const chat = (n,title,scope,bot_ids) => ({id:id(n),kind:'project',title,scope_id:scope,bot_ids,archived_at:null})
const projectChat = chat(35,'光谱项目会话',hub,[researchBot.id])
const discussPath = '/v1/research/ideas/'+idea.id+'/discuss'
idea.variants[0].code_refs = [source, {...source,path:'../private-file'}, {...source,repo_id:id(31),path:'private-other.py'}]
idea.variants[1].code_refs = [changed,{...source,path:'config/sample.yml',role:'config'}]
const run = {
  experiment_id:id(5), variant_id:id(3), queue_item_id:null, launched_by:creator,
  snapshot:{seed:37,host:'SSG3090',gpus:[1],gpu_name:'RTX 3090',git:{commit:source.commit,branch:'feature/light',dirty:true},checkpoints:[{path:'private-checkpoint'}]}, end_reason:'finished',
  end_note:'private-end', outcome:null, outcome_note:'', stop_rule_id:null, updated_at:now,
}
const markdown = '# 周报 12-14 至 12-21\n\n**光谱分析有进展 <img src=x>**\n'
const report = { id:id(6), scope_id:hub, period_start:now, period_end:'2026-12-21T08:00:00Z', state:'done', task_id:null, markdown,
  stats:{runs:1,experiments:1,left:0,findings:0,running:0,queued:2}, metrics:[], baselines:[], picks:{}, left:[], documents:[], table:null,
  parts:{summary:{headline:'光谱分析有进展 <img src=x>',points:[{text:'对照完成'}],next:[{text:'重复一次',why:''}]},experiments:{items:[]},findings:{items:[]}} }
let committed = [id(7),id(8)], revision = 23
function queue(scope) {
  return {scope_id:scope, revision:scope === hub ? revision : 0, backfill:false, allowed_devices:[],
    recent:[], running:[], queued:scope !== hub ? [] : committed.map((key,rank) => ({
      id:key, scope_id:scope, variant_id:key === id(7) ? id(3) : id(4), submitted_by:creator, submitted_at:now,
      rank, state:'queued', command:'private-command', workdir:'private-dir', env:{key:'private-env'},
      resources:{gpus:1}, started_at:null, ended_at:null, device_id:null, run_id:null, version:1, note:'',
      wait_seconds:null, remaining_seconds:null,
    })) }
}
const fixtures = {
  '/v1/auth/session':{user_id:user,csrf_token:'fixture'},
  '/v1/me':{username:'fixture'},
  '/v1/workspaces/bootstrap':['research','daily','learning'].map(key => {
    const scope_id = root + '/domain:' + key
    return {key,title:key,scope_id,hub_id:scope_id+'/project:hub',bot_ids:[],group_id:null,created:[]}
  }),
  '/v1/daily/calendar':{events:[],marks:[]},
  '/v1/notifications':{items:[]},
  '/v1/duties':{},
}
function gate() {
  let release
  const promise = new Promise(resolve => {release = resolve})
  return {promise,release}
}
const session = gate(), delayed = gate(), repoReply = gate(), cardReply = gate(), excerptReply = gate(), discussReply = gate()
let holdRepos = false, holdCard = false, holdExcerpt = false, holdDiscuss = false, mismatchRecord = true
let holdArchive = false
const origin = 'https://mantle.invalid'
const files = new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],['/studio/app.css','app.css'],
  ['/studio/queue-parts.js','queue-parts.js'],['/studio/weekly-report.js','weekly-report.js'],['/studio/draft-view.js','draft-view.js'],['/studio/chat-markdown.js','chat-markdown.js'],['/studio/library-view.css','library-view.css'],
  ['/studio/board-view.js','board-view.js'],['/studio/board.css','board.css'],['/studio/desk-windows.js','desk-windows.js'],['/studio/research-record.js','research-record.js']])
const browser = await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const context = await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1800,height:1100}})
  const page = await context.newPage()
  page.setDefaultTimeout(5000)
  const errors = [], writes = [], unexpected = []
  const graph = {id:id(21),scope_id:other,name:'收敛曲线',version:3,revision:2,baseline_id:null,
    definition:{widgets:[
      {type:'tile',metric:'score',run:{variant:'first'},delta_vs:'board_baseline'},
      {type:'line',metric:'score',runs:[{variant:'first'}]},
      {type:'bars',metric_prefix:'val/',keys:['score'],runs:[{variant:'first'}]},
      {type:'table',metrics:['score'],rows:[{variant:'first'}]},
    ]}}
  const reference = {id:id(22),scope_id:other,method:'初始对照',version:1,code:'B-01',source:'reported',
    eval_set:'val',checkpoint_rule:'final',step:9,metrics:{score:.71},split:'official',citation:'appendix'}
  const point = {row:0,col:0,metric:'score',step:9,value:.82,source:{kind:'run'},citation:'<img src=x>'}
  const graphPath = '/v1/research/boards/'+graph.id
  let rejectNext = false
  const documentId = id(23)
  const draftText = '# 研究结果\n<img src=x> \\input{private} {{table:T-1}}\n\n| 模型 | 值 |\n|---|---|\n| **甲** | 1.5 |\n\n升到 82.4'
  const draftDoc = {id:documentId, name:'光谱研究草稿',scope_id:hub,format:'markdown',
    library_item_id:documentId, snapshot_version_id:id(24),seq:1,snapshot_seq:1}
  let snap = {id:id(25),scope_id:hub,code:'T-1',version_no:1,kind:'table',
    cells:[{metric:'score',value:.82,citation:'r-03@9'}]}
  const next = {metric:'score',value:.94,citation:'r-03@12'}
  page.on('pageerror', error => {errors.push(error.message); console.error(error.stack)})
  await page.addInitScript(() => {
    localStorage.setItem('mantle.board.page', 'board')
    window.copied = []
    Object.defineProperty(navigator,'clipboard',{value:{writeText:async text => window.copied.push(text)}})
  })
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url()), path = url.pathname, method = request.method()
    if (url.origin !== origin) return route.abort()
    if (files.has(path)) return route.fulfill({
      body:readFileSync(new URL('../dist/'+files.get(path),import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('.css')?'text/css':'application/javascript',
    })
    const scope = url.searchParams.get('scope')
    const reply = json => route.fulfill({json})
    if (path === '/v1/auth/session') await session.promise
    if (method !== 'GET') writes.push({method,path,body:request.postDataJSON()})
    if (path in fixtures) return reply(fixtures[path])
    if (path === '/v1/bots' && method === 'GET') return reply([researchBot,foreignBot,degradedBot])
    if (path === '/v1/conversations' && method === 'GET' && url.searchParams.get('limit')==='200')
      return reply([projectChat,chat(36,'其他项目会话',other,[foreignBot.id]),
        chat(37,'混合会话',hub,[researchBot.id,foreignBot.id])])
    if (path === '/v1/scopes' && url.searchParams.get('parent') === parent && url.searchParams.get('limit') === '100')
      return reply({items:projects,next_cursor:null})
    if (path === '/v1/research/queue/order' && method === 'PUT') {
      committed = request.postDataJSON().item_ids
      revision++
      return reply(queue(hub))
    }
    if (method === 'GET' && path === '/v1/research/weekly/' + report.id) return reply(report)
    if (method === 'GET' && [hub,other].includes(scope)) {
      if (path === '/v1/research/repos' && holdRepos && scope === hub) await repoReply.promise
      if (path === '/v1/research/repos') return reply(scope===hub ? [
        {id:id(30),name:'光谱仓库',scope_id:hub,path:'private-path',remote_url:'private-remote'},
        {id:id(31),name:'private-repo',scope_id:other},
      ] : [])
      if (path === '/v1/research/ideas') {
        if (scope === hub && holdArchive) await delayed.promise
        return reply(scope === hub ? [url.searchParams.get('archived') ? ops : listedOps,idea] : [])
      }
      if (path === '/v1/research/queue') return reply(queue(scope))
      if (path === '/v1/research/weekly') return reply(scope === hub ? [report] : [])
    }
    if (method === 'GET' && path === cardPath) {
      if (holdCard) await cardReply.promise
      return reply(codeCard)
    }
    if (method === 'GET' && path === excerptPath) {
      if (holdExcerpt) await excerptReply.promise
      return reply(excerpt)
    }
    if (method === 'PUT' && path === cardPath+'/summary') {
      const body = request.postDataJSON()
      assert.deepEqual(body,{summary:'更新后的光谱仓库说明',version:1})
      codeCard.summary = body.summary
      codeCard.version++
      return reply(codeCard)
    }
    if (method === 'POST' && path === discussPath) {
      if (holdDiscuss) {
        await discussReply.promise
        return route.fulfill({status:401,json:{error:{code:'step_up_required'}}})
      }
      return route.fulfill({status:201,json:{message_id:id(38),task_id:id(39)}})
    }
    if (method==='GET' && path==='/v1/research/ideas/'+idea.id+'/record' && url.searchParams.get('variant_id')===id(4)) {
      const mismatch = mismatchRecord
      mismatchRecord = false
      return reply({
        idea:{id:idea.id},variant:mismatch?id(3):id(4),
        lineage:[{id:id(4),slug:'second',parent_id:id(3),notes:{hypothesis:'<img src=x> 改善召回'},
          analysis:{lines:['运行：完成 2 次']}}],
        config:{rows:[{key:'lr',value:0.02,parent:0.03,set_in:'second',changed:true}],config:{ignored:'private-raw'}},
        table:{spec:{rows:[{kind:'variant',id:id(4)}]},
          cells:[{row:0,metric:'score',value:.91,citation:'r-07@18'}],
          deltas:{[id(4)]:{score:{parent:{level:1,label:'更优',delta:0.1},
                              baselines:{'B-1':{level:-1,label:'略低',delta:-0.02}}}}}},
        figures:[{kind:'curve',metric:'score',spec:{rows:[{label:'second'}]},cells:[{points:[[1,.89],[2,.91]]}]}],
      })
    }
    if (method === 'GET' && path === '/v1/research/scoring') return reply({score:null,version:0})
    if (path === '/v1/research/runs/curves') return reply([])
    if (path === '/v1/research/runs') {
      const wanted = url.searchParams.getAll('variant_id')
      if (wanted.length && wanted.every(v => [...idea.variants,...ops.variants].some(o => o.id === v))) return reply(wanted.includes(id(3))?[run]:[])
    }
    if (path === '/v1/research/runs/'+id(5)+'/summary')
      return reply({run_id:id(5),status:'finished',end_reason:'finished',minutes:47,gpu_hours:0.78,errors:0,checkpoints:[]})
    if (path === '/v1/research/events') return reply([
      ['best',{metric:'val/mR_50',value:60.653312,step:3,previous:59}],
      ['check',{rule:'val/mR_50',result:'fail',actual:55.1}],
      ['alert',{text:'<img src=x> 显存快满了',level:'warn'}],
    ].map(([kind,payload],i) => ({id:id(70+i),kind:'exp.run.'+kind,payload,run_id:id(5),err_class:null,created_at:now})))
    if (method === 'GET' && path === '/v1/research/boards') return reply(scope === other ? [graph] : [])
    if (method === 'GET' && path === '/v1/research/baselines') return reply(scope === other ? [reference] : [])
    if (method === 'POST' && path === '/v1/research/exports/table') {
      const body = request.postDataJSON()
      if (body.scope === other && body.spec.rows.length === 1 && body.spec.rows[0].id === reference.id)
        return reply({text:'项目对比表 '+body.format,warnings:[]})
    }
    if (method === 'POST' && path === graphPath+'/refresh') {
      return reply({revision:graph.revision,widgets:graph.definition.widgets.map(({type}) => ({
        type,cells:[{...point,points:[[2,.41],[5,.60],[9,.82]]}],
        warnings:graph.baseline_id ? ['different_steps'] : ['missing_baseline'],delta:graph.baseline_id ? .11 : null
      }))})
    }
    if (method === 'PUT' && path === graphPath) {
      if (rejectNext) return route.fulfill({status:409,json:{error:{code:'conflict'}}})
      graph.version++; graph.revision++; graph.baseline_id = request.postDataJSON().baseline_id
      return reply(graph)
    }
    if (path === '/v1/documents') return reply({items:url.searchParams.get('scope_id')===hub?[draftDoc]:[],next_cursor:null})
    if (path === '/v1/documents/'+documentId) return reply(draftDoc)
    if (path === '/v1/library/'+documentId+'/content' && url.searchParams.get('version')===id(24)) {
      return route.fulfill({body:draftText,status:206,headers:{'Content-Length':String(Buffer.byteLength(draftText))}})
    }
    if (method === 'POST' && path === '/v1/research/drafts/check') {
      const body = request.postDataJSON()
      if (body.scope === hub && body.text === draftText && !('doc_id' in body))
        return reply({materials:[{kind:'table',code:snap.code,id:snap.id,status:snap.version_no===1?'stale':'current'}],
          warnings:snap.version_no===1?[{kind:'text',code:'8',reason:'unsourced_number'},{kind:'table',code:snap.code,reason:'stale_snapshot'}]:[]})
    }
    if (path === '/v1/research/snapshots' && scope===hub) return reply([snap])
    if (path === '/v1/research/snapshots/'+id(25)+'/status') return reply({stale:true,changes:[{old:snap.cells[0],new:next}]})
    if (method==='POST' && path==='/v1/research/snapshots/'+id(25)+'/versions') {
      snap={...snap,id:id(26),version_no:2,cells:[next]}
      return reply(snap)
    }
    if (method==='GET' && path==='/v1/research/ideas/'+ops.id) return reply({...listedOps,outgoing:[],backlinks:{groups:{},totals:{}}})
    if (method==='GET' && path==='/v1/research/ideas/'+idea.id) return reply({...idea,outgoing:[],backlinks:{groups:{},totals:{}}})
    if (method==='GET' && /^\/v1\/research\/variants\/[^/]+\/story$/.test(path)) return reply({run_id:null,expect:[],probes:[],core:[],missing:[],decision:null,late:false,hypothesis:'',analysis:''})
    if (path.startsWith('/v1/research/')) unexpected.push(method + ' ' + url.pathname + url.search)
    return reply([])
  })
  const archive = page.locator('[data-live-archive]')
  const queuePanel = page.locator('[data-live-queue]')
  const selector = page.locator('#top select[data-research-project]')
  const reportPanel = page.locator('[data-live-report]')
  const order = () => queuePanel.locator('[data-qv]').evaluateAll(nodes => nodes.map(el => el.dataset.qv))
  const tab = name => page.locator('[data-act=actTab][data-pid="'+name+'"]')
  const nextPaint = () => page.evaluate(() => new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
  await page.goto(origin+'/',{waitUntil:'domcontentloaded'})
  await archive.waitFor()
  await queuePanel.waitFor()
  // The first paint is deliberately observed before the account can resolve.
  assert.doesNotMatch(await page.locator('#top').innerText(),/3DSSG|光谱分析/)
  assert.match(await archive.innerText(),/正在读取实验记录/)
  assert.doesNotMatch(await archive.innerText() + await queuePanel.innerText(),/edge-pool|OCRL|光谱对照/)
  assert.deepEqual(await order(),[])
  session.release()
  await archive.getByText('光谱对照',{exact:true}).waitFor()
  assert.equal(await selector.inputValue(),hub)
  assert.deepEqual(await selector.locator('option').allTextContents(),['空白课题','光谱分析'])
  assert.equal(await archive.locator('img').count(),0)
  // Side jobs stand last and closed; opened, they show a few, newest first.
  const nav = page.locator('.xnav:has([data-list=exp])')
  const browse = async () => { if (await nav.locator('.xbrowse[aria-expanded=false]').isVisible()) await nav.locator('.xbrowse').click() }
  await browse()
  const jobs = nav.locator('.xvs.sidejobs .xv'), older = nav.locator('.xvs.sidejobs [data-research-older]')
  assert.deepEqual(await nav.locator('.xih b').allInnerTexts(),['光谱对照','运维：自动入库'])
  assert.equal(await jobs.count(),0)
  await nav.locator('[data-research-idea="'+ops.id+'"]').click()
  await browse()
  assert.equal(await jobs.count(),8)
  assert.match(await jobs.nth(0).innerText(),/auto-import\s*验证结果自动入库/)
  assert.match(await jobs.nth(1).innerText(),/^\s*后台任务 331/)
  assert.match(await jobs.nth(1).getAttribute('title'),/^job-0+331 后台任务 331/)
  assert.ok((await jobs.evaluateAll(all => all.map(el => el.offsetHeight))).every(h => h <= 32))
  const tops = await jobs.evaluateAll(all => all.map(el => el.offsetTop))
  assert.ok(tops.slice(1).every((top,i) => top - tops[i] <= 32))
  assert.equal(await archive.locator('.xlr').count(),8)
  if (process.env.SHOTS) await page.screenshot({path:process.env.SHOTS+'/research-ops.png'})
  assert.equal(await older.innerText(),'更早的 92 条')
  await older.click()
  assert.equal(await jobs.count(),38)
  // Past the listed ones stand the archived: they are read only when asked for.
  for (let n = 0; n < 3; n++) await older.click()
  assert.equal(await jobs.count(),100)
  assert.equal(await older.innerText(),'已归档 232 条')
  await older.click()
  await nav.getByText('更早的 174 条',{exact:true}).waitFor()
  assert.equal(await jobs.count(),158)
  await nav.locator('[data-research-idea="'+idea.id+'"]').click()
  await browse()
  await nav.locator('.xi:has([data-research-idea="'+ops.id+'"]) .xcaret').click()
  if (await nav.locator('.xbrowse[aria-expanded=true]').isVisible()) await nav.locator('.xbrowse').click()
  const detail = archive.locator('[data-research-run="'+id(5)+'"]')
  await archive.locator('.xmore > summary').click()
  await detail.locator('summary').click()
  await detail.getByText('47 分钟 · 0.78 GPU 小时 · 0 次错误',{exact:true}).waitFor()
  // What the script said while it ran, newest first; its words are text only.
  await detail.locator('.rev li').nth(2).waitFor()
  assert.deepEqual(await detail.locator('.rev li b').allInnerTexts(),['代码报警','阶段核验','刷新最佳'])
  assert.match(await detail.locator('.rev li').nth(2).innerText(),/val\/mR_50 · 60\.653 · 第 3 步/)
  assert.match(await detail.locator('.rev li').nth(1).innerText(),/未通过 · 55\.1/)
  assert.equal(await detail.locator('.rev img').count(),0)
  assert.doesNotMatch(await archive.innerHTML(), /private-/)
  await archive.locator('.xlr[data-research-variant="'+id(4)+'"]').click()
  await archive.getByText('还没有运行记录').waitFor()
  const view = archive.locator('[data-live-record]')
  await view.locator('summary').click()
  await view.getByText('无法核实当前变体记录，请收起后重新展开。').waitFor()
  assert.doesNotMatch(await view.innerText(),/r-07@18|改善召回/)
  await view.locator('summary').click()
  await view.locator('summary').click()
  await view.getByText('r-07@18',{exact:true}).waitFor()
  await view.getByText('父变体 · 更优 +0.1').waitFor()
  await view.getByText('B-1 · 略低 -0.02').waitFor()
  await view.getByText('运行：完成 2 次').waitFor()
  await view.getByText('0.03',{exact:true}).waitFor()
  await view.getByRole('img',{name:'训练步数与指标值'}).waitFor()
  assert.equal(await view.locator('img').count(),0)
  assert.doesNotMatch(await archive.innerHTML(),/private-/)
  await queuePanel.locator('[data-qv]').first().waitFor()
  assert.deepEqual(await order(),committed)
  assert.doesNotMatch(await queuePanel.innerHTML(),/private-/)
  await queuePanel.locator('[data-rq=open]').first().click()
  await detail.waitFor()
  await queuePanel.locator('[data-rq=down]').first().click()
  assert.deepEqual(await order(),[id(8),id(7)])
  assert.equal(writes.filter(w => w.path.startsWith('/v1/research/')).length,0)
  await queuePanel.locator('[data-rq=commit]').click()
  await queuePanel.locator('.qbar').waitFor({state:'hidden'})
  assert.deepEqual(await order(),committed)
  await tab('report').click()
  await reportPanel.getByRole('heading',{name:/光谱分析有进展/}).waitFor()
  assert.equal(await reportPanel.locator('img').count(),0)
  await reportPanel.locator('[data-report-copy]').click()
  assert.deepEqual(await page.evaluate(() => window.copied),[markdown])

  async function checkEmpty() {
    await archive.getByText('项目中还没有实验记录').waitFor()
    assert.equal(await selector.inputValue(),other)
    assert.equal(await archive.locator('[data-research-run],[data-research-variant]').count(),0)
    assert.doesNotMatch(await archive.innerText(),/edge-pool|光谱对照/)
  }
  await selector.selectOption(other)
  await checkEmpty()
  await reportPanel.getByText('还没有周报。').waitFor()
  assert.equal(await reportPanel.locator('[data-report-copy]').isDisabled(),true)
  await tab('queue').click()
  await queuePanel.getByText('暂无记录').waitFor()
  assert.deepEqual(await order(),[])
  // Return to the first project, leave its archive fetch pending, and switch again.
  holdArchive = true
  const requested = page.waitForRequest(r => new URL(r.url()).pathname === '/v1/research/ideas' &&
    new URL(r.url()).searchParams.get('scope') === hub)
  await selector.selectOption(hub)
  const late = await requested
  await selector.selectOption(other)
  await checkEmpty()
  delayed.release()
  const response = await late.response()
  if (response) await response.finished()
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))))
  await checkEmpty()
  assert.deepEqual(await order(),[])
  assert.deepEqual(writes.filter(w => w.path !== '/v1/workspaces/bootstrap'),[
    {method:'PUT',path:'/v1/research/queue/order',body:{scope:hub,revision:23,item_ids:[id(8),id(7)]}},
  ])
  assert.deepEqual(unexpected,[])
  assert.deepEqual(errors,[])
  const board = page.locator('[data-live-board]')
  await tab('exp').click()
  await board.locator('.chart svg polyline').waitFor()
  assert.equal(await board.locator('.chart .hbar').count(),1)
  assert.equal(await board.locator('.chart tbody').innerText(),'first\t0.82')
  assert.equal(await board.locator('img').count(),0)
  await board.locator('[data-board-base]').selectOption(reference.id)
  await board.getByText('+0.11',{exact:true}).waitFor()
  assert.match(await board.innerText(),/对比轮次不同/)
  const saved = writes.filter(w=>w.path===graphPath)
  assert.deepEqual(saved,[{method:'PUT',path:graphPath,body:{name:graph.name,version:3,definition:graph.definition,baseline_id:reference.id}}])
  rejectNext = true
  const conflict = page.waitForResponse(r=>r.status()===409 && new URL(r.url()).pathname===graphPath)
  await board.locator('[data-board-base]').selectOption('')
  await conflict
  await board.getByText('+0.11',{exact:true}).waitFor()
  assert.equal(await board.locator('[data-board-base]').inputValue(),reference.id)
  assert.equal(writes.filter(w=>w.path===graphPath).length,2)
  await board.getByRole('button',{name:'看板操作'}).click()
  await page.getByRole('menuitem',{name:'管理基线'}).click()
  await page.locator('[data-live-baseline]').getByText('初始对照',{exact:false}).first().waitFor()
  await page.locator('[data-live-baseline] .bexp>summary').click()
  await page.locator('[data-base-output]').getByText('项目对比表 latex').waitFor()
  await selector.selectOption(hub)
  await tab('exp').click()
  await board.getByText('这个项目还没有看板').waitFor()
  assert.doesNotMatch(await board.innerText(),/收敛曲线|初始对照/)
  assert.deepEqual(unexpected,[])
  assert.deepEqual(errors,[])
  const code = page.locator('[data-live-code]')
  await tab('code').click()
  await code.getByText('光谱仓库 / spectral/light.py').waitFor()
  await code.getByText('光谱仓库说明',{exact:true}).waitFor()
  await code.getByText('12–18',{exact:true}).waitFor()
  await code.getByText(/feature\/light（有未提交改动）/).waitFor()
  assert.equal(await code.locator('.xfiles button').count(),3)
  assert.doesNotMatch(await code.innerHTML(),/gnn.py|edge-pool|private-/)
  await code.locator('[data-research-variant]').click()
  await archive.locator('.xlr[data-research-variant="'+id(4)+'"]').click()
  assert.deepEqual(await archive.locator('.xmore [data-code-origin]').allInnerTexts().then(a=>a.map(t=>t.replace(/\s+/g,''))),[`spectral/light.py@${changed.commit.slice(0,7)}`,`config/sample.yml@${source.commit.slice(0,7)}`])
  if (process.env.SHOTS) { await archive.locator('.rrun[data-research-run] summary').first().click().catch(()=>{}); await page.screenshot({path:process.env.SHOTS+'/research-record.png'}) }
  await archive.locator('.xmore [data-code-origin]').first().click()
  await code.getByText('13–21',{exact:true}).waitFor()
  assert.doesNotMatch(await code.innerText(),/feature\/light/)
  await code.locator('[data-code-copy]').click()
  assert.equal(await page.evaluate(()=>window.copied.at(-1)),source.repo_id+'@'+changed.commit+':'+source.path)
  await code.getByText('父变体 · aaaaaaaa').click()
  await code.getByText('12–18',{exact:true}).waitFor()
  await selector.selectOption(other)
  await code.getByText('当前项目的实验变体还没有代码引用').waitFor()
  assert.doesNotMatch(await code.innerText(),/光谱仓库|light.py/)
  holdRepos = true
  const isHubRepos = r=>new URL(r.url()).pathname==='/v1/research/repos' && new URL(r.url()).searchParams.get('scope')===hub
  const requestedRepos = page.waitForRequest(isHubRepos)
  await selector.selectOption(hub)
  await requestedRepos
  await selector.selectOption(other)
  await code.getByText('当前项目的实验变体还没有代码引用').waitFor()
  const receivedRepos = page.waitForResponse(isHubRepos)
  holdRepos = false
  repoReply.release()
  await (await receivedRepos).finished()
  await page.evaluate(() => new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
  assert.doesNotMatch(await code.innerText(),/光谱仓库|light.py/)
  holdCard = true
  const requestedCard = page.waitForRequest(r=>new URL(r.url()).pathname===cardPath)
  await selector.selectOption(hub)
  const lateCard = await requestedCard
  await code.getByText('光谱仓库 / spectral/light.py').waitFor()
  await selector.selectOption(other)
  await code.getByText('当前项目的实验变体还没有代码引用').waitFor()
  holdCard = false
  cardReply.release()
  await (await lateCard.response()).finished()
  await nextPaint()
  assert.doesNotMatch(await code.innerText(),/光谱仓库|Spectrum|light.py/)

  await selector.selectOption(hub)
  await code.getByText('光谱仓库说明',{exact:true}).waitFor()
  const viewer = page.locator('#codeov')
  await code.locator('[data-code-excerpt]').click()
  await viewer.getByText('class Spectrum:',{exact:true}).waitFor()
  assert.equal(await viewer.locator('code').last().innerText(),'    return "<spectrum>"')
  await page.keyboard.press('Escape')
  await viewer.waitFor({state:'detached'})
  await code.locator('[data-code-summary]').click()
  await viewer.locator('[data-codeov-text]').fill('更新后的光谱仓库说明')
  await viewer.locator('[data-codeov-save]').click()
  await code.getByText('更新后的光谱仓库说明',{exact:true}).waitFor()
  holdExcerpt = true
  const requestedExcerpt = page.waitForRequest(r=>new URL(r.url()).pathname===excerptPath)
  await code.locator('[data-code-excerpt]').click()
  const lateExcerpt = await requestedExcerpt
  await selector.selectOption(other)
  await code.getByText('当前项目的实验变体还没有代码引用').waitFor()
  holdExcerpt = false
  excerptReply.release()
  await (await lateExcerpt.response()).finished()
  await nextPaint()
  assert.equal(await viewer.count(),0)
  assert.doesNotMatch(await code.innerText(),/光谱仓库|Spectrum|light.py/)
  await selector.selectOption(hub)
  await code.getByText('更新后的光谱仓库说明',{exact:true}).waitFor()
  await code.locator('[data-code-summary]').click()
  await viewer.waitFor()
  await selector.selectOption(other)
  await viewer.waitFor({state:'detached'})
  await selector.selectOption(hub)
  await tab('draft').click()
  const draft = page.locator('[data-live-draft]')
  await draft.locator('[data-draft-select]').selectOption(documentId)
  await draft.getByText('T-1 · 快照已过期').waitFor()
  assert.equal(await draft.locator('img').count(),0)
  // Remarks about the text are folded to one line, and the text itself is set, not shown as source.
  assert.equal(await draft.getByText('第 8 行').isVisible(),false)
  await draft.getByText('数字缺少来源 · 1 处').click()
  await draft.locator('.drl').getByText('升到 82.4').waitFor()
  assert.equal(await draft.locator('article td b').innerText(),'甲')
  assert.equal(await draft.locator('article .tag2').first().innerText(),'T-1')
  await draft.locator('[data-draft-diff]').click()
  await draft.getByText('score · 0.82 → 0.94 · r-03@12',{exact:true}).waitFor()
  await draft.locator('[data-draft-update]').click()
  await draft.getByText('对比表 · v2').waitFor()
  await draft.getByText('最新',{exact:true}).waitFor()
  const download = page.waitForEvent('download')
  await draft.locator('[data-draft-tex]').click()
  const artifact = await download
  const content = readFileSync(await artifact.path(),'utf8')
  assert.match(content,/0\.94 .*% r-03@12/)
  assert.ok(!content.includes('\\input{private}'))
  await selector.selectOption(other)
  await draft.getByText('该项目暂无已保存的文档').waitFor()
  assert.doesNotMatch(await draft.innerText(),/光谱研究草稿|r-03/)
  const discussion = page.locator('[data-record-editor=discuss]')
  async function openDiscussion() {
    await selector.selectOption(hub)
    await tab('exprec').click()
    await archive.locator('.xlr[data-research-variant="'+id(4)+'"]').click()
    await archive.locator('[data-live-record] summary').click()
    await archive.locator('[data-record-open=discuss]').click()
    await discussion.getByRole('button',{name:'核查',exact:true}).click()
    assert.deepEqual(await discussion.locator('[name=bot] option').allTextContents(),['光谱 Bot'])
    assert.deepEqual(await discussion.locator('[name=chat] option').allTextContents(),['光谱项目会话'])
  }
  await openDiscussion()
  holdDiscuss = true
  const requestedDiscuss = page.waitForRequest(r=>new URL(r.url()).pathname===discussPath)
  await discussion.locator('[data-send]').click()
  const lateDiscuss = await requestedDiscuss
  await selector.selectOption(other)
  await checkEmpty()
  holdDiscuss = false
  discussReply.release()
  await (await lateDiscuss.response()).finished()
  await nextPaint()
  assert.equal(await page.locator('#vstep').count(),0)
  await openDiscussion()
  await discussion.locator('[data-send]').click()
  await archive.getByText('已发到项目会话，Bot 会基于这份记录回复。').waitFor()
  assert.deepEqual(writes.filter(w=>w.path===discussPath).map(w=>w.body),Array(2).fill({
    bot_id:researchBot.id,conversation_id:projectChat.id,question:'检查这条结论是否可靠：缺哪些对照、种子或基线？',variant_id:id(4),
  }))
  assert.deepEqual(unexpected,[])
  assert.deepEqual(errors,[])
  console.log('PASS Studio projects, archive, queue, reports, boards, code references, draft, snapshots and LaTeX export')
} finally {
  session.release()
  delayed.release()
  repoReply.release()
  cardReply.release()
  excerptReply.release()
  discussReply.release()
  await browser.close()
}
