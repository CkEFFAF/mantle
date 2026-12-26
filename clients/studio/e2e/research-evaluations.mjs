// Unmodified Studio build, with in-process responses only. No devices or real accounts.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n=>n.toString(16).padStart(8,'0')+'-0000-4000-8000-000000000000'
const user=id(1), root='user:'+user, domain=root+'/domain:research', hub=domain+'/project:hub', empty=domain+'/project:empty'
const projects=[hub,empty].map((scope,i)=>({id:scope,kind:'project',parent_id:domain,status:'active',
  owner_id:user,owner_kind:'user',title:i?'空白项目':'调查项目'}))
const assets=new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],['/studio/app.css','app.css']])
const fixtures={
  '/v1/auth/session':{user_id:user,csrf_token:'fixture'}, '/v1/me':{username:'fixture'},
  '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>{
    const scope_id=root+'/domain:'+key
    return {key,title:key,scope_id,hub_id:scope_id+'/project:hub',bot_ids:[],group_id:null,created:[]}
  }),
  '/v1/daily/calendar':{events:[],marks:[]}, '/v1/notifications':{items:[]}, '/v1/duties':{}
}
const variant={id:id(3),idea_id:id(2),slug:'a',parent_id:null,status:'done',title:'初版',change_summary:'',result_summary:''}
const idea={id:id(2),scope_id:hub,slug:'vision',title:'分类模型',status:'active',tags:[],variants:[variant]}
const base='/v1/research', ideaPath=base+'/ideas/'+idea.id, variantPath=base+'/variants/'+variant.id
const run_id=id(4), cp={kind:'periodic',path:'checkpoint.bin',step:12}
const runs=[{experiment_id:run_id,variant_id:variant.id,end_reason:'finished',snapshot:{
  checkpoints:[cp,{kind:'best_val',step:13,path:'best.bin'},
    {kind:'last',step:14,path:'last.bin'},{kind:'last',step:15,path:'last.bin'},
    {...cp,kind:'resume_from'},{...cp,kind:'last',step:-1}]}},
  {experiment_id:id(5),variant_id:variant.id,end_reason:null,snapshot:{checkpoints:[cp]}}]
const evaluation={id:id(6),run_id,variant_id:variant.id,state:'requested',version:1,superseded_by:null,
  checkpoint:{rule:'step_n',step:12,path:cp.path},metrics:{}}
let rows=[],mode='normal'
const origin='https://mantle.invalid'
const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME})
try {
  const context=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1390,height:900}})
  const page=await context.newPage()
  const errors=[], writes=[]
  page.setDefaultTimeout(5500)
  page.on('pageerror',error=>errors.push(error.message))
  await page.addInitScript(()=>{
    localStorage.setItem('mwb.lay13.research',JSON.stringify({name:'自定义',root:{t:'grp',id:'test',tabs:['exprec'],act:'exprec'}}))
  })
  await page.route('**/*',async route=>{
    const request=route.request(), method=request.method(), url=new URL(request.url()), path=url.pathname
    const scope=url.searchParams.get('scope')
    const reply=(json,status=200)=>route.fulfill({json,status})
    if (url.origin!==origin) { errors.push('external'); return route.abort() }
    if (assets.has(path)) return route.fulfill({body:readFileSync(new URL('../dist/'+assets.get(path),import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('css')?'text/css':'application/javascript'})
    if (path in fixtures) return reply(fixtures[path])
    if (path==='/v1/scopes' && url.searchParams.get('parent')===domain) return reply({items:projects,next_cursor:null})
    if (path===base+'/ideas') return reply(scope===hub?[idea]:[])
    if (path===base+'/queue') return reply({scope_id:scope,revision:1,backfill:false,allowed_devices:[],queued:[],running:[],recent:[]})
    if (path===base+'/runs') return reply(runs)
    if (path===base+'/test-evals' && method==='GET') {
      if(url.searchParams.get('variant_id')!==variant.id) errors.push('unscoped')
      return reply(rows)
    }
    if (method==='POST') {
      const body=request.postDataJSON()
      writes.push({path,body})
      if (path===variantPath+'/test-evals') {
        rows=[evaluation]
        return reply(evaluation,201)
      }
      if (path===base+'/test-evals/'+evaluation.id+'/decision') {
        if (mode==='step') return reply({error:{code:'step_up_required'}},401)
        if (mode==='conflict') {
          rows=[{...evaluation,version:2}]
          return reply({error:{code:'version_conflict'}},409)
        }
        rows=[{...evaluation,state:body.approve?'approved':'rejected',version:body.version+1}]
        return reply(rows[0])
      }
      errors.push(path)
    }
    return reply([])
  })
  await page.goto(origin+'/',{waitUntil:'networkidle'})
  await page.locator('.xmore > summary').click()
  const review=page.locator('[data-test-review]')
  const op=name=>review.locator('[data-eval-op="'+name+'"]')
  const point=review.locator('[data-eval-point]')
  await review.locator('summary').click()
  await point.waitFor()
  assert.equal(await point.locator('option').count(),5)
  assert.equal(await point.getByText(/指定步/).count(),1)
  assert.equal(await op('request').isEnabled(),false)
  assert.doesNotMatch(await review.innerText(),/checkpoint.bin/)
  await point.selectOption('0')
  await op('request').click()
  await op('cancel').click()
  assert.equal(writes.length,0)
  await point.selectOption('0')
  await op('request').click()
  await op('confirm').click()
  await op('approve').waitFor()
  assert.deepEqual(writes,[{path:variantPath+'/test-evals',body:{run_id,checkpoint:evaluation.checkpoint}}])
  await op('approve').click()
  await op('cancel').click()
  assert.equal(writes.length,1)
  mode='step'
  await op('approve').click()
  await op('confirm').click()
  await page.locator('#vstep [data-vclose]').first().click()
  await op('approve').waitFor()
  assert.equal(writes.length,2)
  assert.deepEqual(writes.at(-1).body,{approve:true,version:1})
  mode='conflict'
  await op('reject').click()
  await op('confirm').click()
  await review.getByText(/状态已变化/).waitFor()
  assert.deepEqual(writes.at(-1).body,{approve:false,version:1})
  mode='normal'
  await op('approve').click()
  await op('confirm').click()
  await review.getByText(/等待 SDK 回填/).waitFor()
  assert.deepEqual(writes.at(-1).body,{approve:true,version:2})
  rows=[{...evaluation,state:'done',metrics:{accuracy:0.87,'<img src=x>':0}}]
  await op('reload').click()
  await review.getByText(/accuracy 0.87/).waitFor()
  assert.equal(await review.locator('img').count(),0)
  assert.equal(await op('request').count(),0)
  rows=[{...evaluation,variant_id:id(99)}]
  await op('reload').click()
  await review.getByText(/无法核对/).waitFor()
  assert.equal(await op('approve').count(),0)
  rows=[{...evaluation,checkpoint:{rule:'best_val',path:'best.bin'}}]
  await op('reload').click()
  await review.getByText(/验证集最佳 · 第 13 步/).waitFor()
  assert.equal(await op('approve').isEnabled(),true)
  for (const checkpoint of [{rule:'last',path:'last.bin'},{rule:'step_n',path:cp.path}]) {
    rows=[{...evaluation,checkpoint}]
    const ready=page.waitForResponse(r=>new URL(r.url()).pathname===base+'/test-evals')
    await op('reload').click()
    await (await ready).finished()
    await review.getByText(/无法核实检查点/).waitFor()
    assert.equal(await op('approve').isEnabled(),false)
  }
  rows=[{...evaluation,checkpoint:{...evaluation.checkpoint,path:'unknown'}}]
  await op('reload').click()
  await review.getByText(/无法核实检查点/).waitFor()
  assert.equal(await op('approve').isEnabled(),false)
  await op('reject').click()
  await op('confirm').click()
  await point.waitFor()
  assert.deepEqual(writes.at(-1).body,{approve:false,version:1})
  await point.selectOption('0')
  await op('request').click()
  await page.locator('[data-research-project]').selectOption(empty)
  await review.waitFor({state:'detached'})
  assert.equal(writes.length,5)
  assert.deepEqual(errors,[])
  console.log('PASS test evaluations: registered checkpoints, review, step-up, conflict, SDK metrics, and project switch')
} finally { await browser.close() }
