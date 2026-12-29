// Exercise the frozen register and comparison panel without connecting to any service.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')
const shell = read('../../../docs/design/prototypes/research-workspace.html')
  .replace(/<(style|script)>[\s\S]*?<\/\1>/g, '').replace(/<link[^>]*>/g, '')
const bridge = `
  const LIVE = {on:false};
  S.ws='research'; S.lay.research=G('base'); S.asst=false;
  const f=window.fixture={scope:'user:me/domain:research/project:one',writes:[],copies:[],requests:[]};
  const baselineUid=n=>'12345678-1234-1234-1234-'+String(n).padStart(12,'0');
  const researchId=id=>typeof id==='string' && /^[0-9a-f-]{36}$/.test(id);
  const liveResearchScope=()=>f.scope;
  const liveResearchVariant=id=>id===baselineUid(3)?{idea:'demo',slug:'a'}:f.many && +id.slice(-12)>=1000?{idea:'demo',slug:'v'+(+id.slice(-12)-1000)}:null;
  const liveResearchOpenVariant=id=>{ f.opened=id };
  const liveResearchRuns=()=>f.many?Array.from({length:f.many},(_,i)=>({run_id:baselineUid(2000+i),variant_id:baselineUid(1000+i),metrics:{acc:i/10},step:1})):f.scope.endsWith(':one')?[{run_id:baselineUid(2),variant_id:baselineUid(3),metrics:f.archive?{}:{acc:0.7},step:f.archive?null:0}]:[];
  const liveBoardBaselineId=()=>f.board;
  const liveBoardPaint=()=>{};
  async function liveBoardSetBaseline(id){ f.board=id; return true }
  Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>f.copies.push(text)}});
  const base={id:baselineUid(1),scope_id:f.scope,method:'Study <img src=x>',source:'reported',metrics:{acc:0.55},
    code:'B-01',checkpoint_rule:'final',split:'split-A',eval_set:'val',citation:'Table 1'};
  const API={
    async get(path) {
      f.requests.push(path);
      if (path==='/v1/experiments/'+baselineUid(2)+'/metrics') return [
        {key:'score',last_step:15,last_value:0.875}, {key:'older',last_step:11,last_value:0.11}
      ];
      if (path==='/v1/research/test-evals?variant_id='+baselineUid(3)) return [
        {id:baselineUid(7),variant_id:baselineUid(3),run_id:baselineUid(2),state:'requested',superseded_by:null},
        {id:baselineUid(8),variant_id:baselineUid(3),run_id:baselineUid(2),state:'done',superseded_by:baselineUid(9),executed_at:'old',decided_at:'old'},
        {id:baselineUid(9),variant_id:baselineUid(3),run_id:baselineUid(2),state:'done',superseded_by:null,executed_at:'ok',decided_at:'ok',checkpoint:{rule:'step_n',step:12}}
      ];
      if (path!=='/v1/research/baselines?scope='+encodeURIComponent(f.scope)) throw new Error('unexpected');
      if (f.delay) return new Promise(resolve=>{f.late=()=>resolve([base]);f.delay=false});
      return f.scope.endsWith(':one') || f.invalid ? [base] : [];
    },
    async post(path,body) {
      f.writes.push({path,body});
      if (path==='/v1/research/exports/table') {
        if (f.hold) return new Promise(resolve=>{ f.release=()=>resolve({text:'OLD',warnings:[]});f.hold=false });
        if (f.fail) throw new Error('private-error');
        return {text:body.format+'<img src=x>',warnings:['missing_value','unfinished_run']};
      }
      if (path==='/v1/research/snapshots') return {id:baselineUid(4),scope_id:f.scope};
      if (path==='/v1/research/baselines') return {
        ...base,...body,id:baselineUid(f.writes.length+10),code:'B-new',metrics:body.metrics || {acc:0.9}
      };
      throw new Error('unexpected');
    }
  };
  f.marks=()=>{ baselineLinks.podium=(k,all)=>v=>v===Math.max(...all.filter(Number.isFinite))?'top1':'' };
  f.visit=name=>{ f.scope=name?'user:me/domain:research/project:'+name:''; liveBaselineReset();renderMain() };
  f.refresh=()=>liveBaselineLoad(f.scope,true);
  f.register=()=>liveRegisterRun(baselineUid(2),0);
  PANEL_EXTRA.base=liveBaselinePanel;
  const baselinePrior=renderMain;
  renderMain=function(){baselinePrior();liveBaselineBind()};
`
const js = read('../src/app.js').replace('/*@LIVE@*/', () => read('../src/research-kept.js') + read('../src/research-baseline.js') + bridge)
const browser=await chromium.launch({ executablePath:process.env.CHROME, headless:true })
try {
  const page=await browser.newPage({offline:true,serviceWorkers:'block',viewport:{width:1380,height:880}})
  await page.route('**/*',route=>route.abort())
  const errors=[]
  page.on('pageerror',error=>errors.push(error.message))
  page.setDefaultTimeout(3000)
  await page.setContent(shell)
  await page.addStyleTag({content:read('../src/app.css')})
  await page.addScriptTag({content:js})
  const panel=page.locator('[data-live-baseline]')
  const action=name=>panel.locator('[data-base-action="'+name+'"]')
  const write=endpoint=>page.evaluate(path=>fixture.writes.filter(w=>w.path.endsWith(path)).at(-1)?.body,endpoint)
  const output=panel.locator('[data-base-output]')
  const form=panel.locator('[data-base-form]')
  const submit=()=>form.locator('[type=submit]').click()
  // The export is folded away until it is wanted, and stays open once it is.
  await panel.locator('.bexp>summary').click()
  await output.filter({hasText:'latex<img src=x>'}).waitFor()
  assert.equal(await panel.locator('img').count(),0)
  assert.doesNotMatch(await panel.innerHTML(),/edge-pool|3DSSG|OCRL/)
  assert.match(await panel.innerText(),/未完成的运行/)
  const initial=await write('exports/table')
  assert.equal(initial.spec.rows[0].kind,'baseline')
  assert.equal(initial.spec.rows[1].pick,'step:0')
  assert.deepEqual(initial.spec.metrics,[{key:'acc',label:'acc'}])
  assert.equal(await page.evaluate(()=>fixture.requests.length),1)
  await action('variant').click()
  assert.match(await page.evaluate(()=>fixture.opened),/03$/)
  await action('board').click()
  assert.match(await page.evaluate(()=>fixture.board),/01$/)
  await page.evaluate(()=>{fixture.hold=true})
  await action('format').filter({hasText:'Markdown'}).click()
  assert.equal(await action('copy').isDisabled(),true)
  await action('format').filter({hasText:'CSV'}).click()
  await page.evaluate(()=>fixture.release())
  assert.equal(await output.textContent(),'csv<img src=x>')
  await panel.locator('[data-base-row]').last().uncheck()
  await panel.locator('[data-base-option=bold_best]').uncheck()
  await action('copy').click()
  assert.deepEqual(await page.evaluate(()=>fixture.copies),['csv<img src=x>'])
  const csv=await write('exports/table')
  assert.equal(csv.spec.rows.length,1)
  assert.equal(csv.options.bold_best,false)
  await action('snapshot').click()
  assert.deepEqual(await write('snapshots'),{scope:csv.scope,spec:csv.spec,kind:'table'})
  await panel.locator('[data-base-key]').uncheck()
  assert.ok(await action('copy').isDisabled())
  await page.evaluate(()=>{ fixture.fail=true })
  await panel.locator('[data-base-key]').check()
  await action('retry').waitFor()
  assert.doesNotMatch(await panel.innerText(),/private-error/)
  await page.evaluate(()=>{ fixture.fail=false })
  await action('retry').click()
  await page.evaluate(()=>fixture.register())
  await submit()
  const run=await write('baselines')
  assert.equal(run.source,'reproduced')
  assert.equal(run.checkpoint_rule,'step')
  assert.equal(run.step,0)
  assert.equal('metrics' in run,false)
  await page.evaluate(()=>fixture.register())
  await form.locator('[name=set]').selectOption('test')
  await submit()
  const test=await write('baselines')
  assert.match(test.test_eval_id,/09$/)
  assert.equal(test.step,12)
  assert.equal('metrics' in test,false)
  await panel.locator('.breg>summary').click()
  await form.locator('[value=reported]').check()
  await form.locator('[name=method]').fill('Paper')
  await form.locator('[name=citation]').fill('Table 4')
  await form.locator('[data-key]').fill('recall')
  await form.locator('[data-value]').fill('0')
  await submit()
  const paper=await write('baselines')
  assert.deepEqual(paper.metrics,{recall:0})
  assert.equal('run_id' in paper,false)
  await page.evaluate(()=>{fixture.archive=true;fixture.visit('one')})
  await panel.locator('.bexp>summary').click()
  await panel.getByText('第 15 轮 · 验证集').waitFor()
  assert.match(await panel.innerText(),/0\.88/)
  assert.doesNotMatch(await panel.innerText(),/older|0\.11/)
  assert.equal(await panel.locator('tbody tr').last().locator('td.r.num').first().textContent(),'—')
  const latest=await write('exports/table')
  assert.equal(latest.spec.rows.at(-1).pick,'step:15')
  assert.ok(latest.spec.metrics.some(m=>m.key==='score'))
  assert.equal(await page.evaluate(()=>fixture.requests.filter(r=>r.endsWith('/metrics')).length),1)
  await page.setViewportSize({width:470,height:770})
  assert.equal(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth),true)
  await page.evaluate(()=>{fixture.delay=true;void fixture.refresh();fixture.visit('two')})
  await panel.getByText('本项目还没有基线。').waitFor()
  await page.evaluate(()=>fixture.late())
  assert.doesNotMatch(await panel.innerText(),/Study|B-01|Paper/)
  assert.equal(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth),true)
  await page.evaluate(()=>{fixture.invalid=true;return fixture.refresh()})
  assert.match(await panel.innerText(),/读取失败/)
  assert.doesNotMatch(await panel.innerText(),/Study|B-01/)
  const before=await page.evaluate(()=>fixture.requests.length)
  await page.evaluate(()=>fixture.visit(''))
  assert.match(await panel.innerText(),/请先选择科研项目/)
  assert.equal(await page.evaluate(()=>fixture.requests.length),before)
  // Many experiments: every one can be reached, the baseline stays, the best of all pages is the one marked.
  await page.evaluate(()=>{fixture.invalid=false;fixture.many=37;fixture.marks();fixture.visit('one')})
  const own=()=>panel.locator('.btab tbody tr:not(.base) .bname .link').allTextContents()
  const pager=panel.locator('.bpages'), seen=[]
  await pager.waitFor()
  assert.match(await pager.innerText(),/第 1–10 个，共 37 个实验/)
  assert.ok(await pager.getByText('上一页').isDisabled())
  assert.equal(await panel.locator('.btab .top1').count(),0)
  for (let i=0;i<4;i++) {
    if (i) await pager.getByText('下一页').click()
    assert.equal(await panel.locator('.btab tbody tr.base').count(),1)
    seen.push(...await own())
  }
  assert.equal(await panel.locator('.btab .top1').textContent(),'3.60')
  assert.equal(new Set(seen).size,37)
  assert.equal(seen.length,37)
  assert.ok(await pager.getByText('下一页').isDisabled())
  assert.equal(await pager.locator('[name=page]').inputValue(),'3')
  await pager.locator('[name=size]').selectOption('20')
  assert.equal((await own()).length,20)
  await pager.locator('[name=page]').selectOption('1')
  assert.equal((await own()).length,17)
  assert.equal(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth),true)
  if (process.env.SHOT) { await page.setViewportSize({width:1300,height:900}); await pager.scrollIntoViewIfNeeded(); await page.screenshot({path:process.env.SHOT}) }
  assert.deepEqual(errors,[])
  console.log('Research baselines, exports and snapshots passed offline.')
} finally { await browser.close() }
