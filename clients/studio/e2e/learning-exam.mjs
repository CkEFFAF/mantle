// Exercise the shipped shell and its real quiz controls with no network.
import { fulfillLearningAsset } from './learning-asset.mjs'
import { strict as assert } from 'node:assert'
import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE||'playwright-core')
const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME})
try {
  const page=await browser.newPage({offline:true,serviceWorkers:'block',viewport:{width:1550,height:950}})
  page.setDefaultTimeout(6500)
  const errors=[],writes=[],reads=[],history=[]
  page.on('pageerror',e=>{console.error(e.stack);errors.push(e.message)})
  page.on('dialog',d=>d.accept())
  const raw='<img src=x onerror="throw Error(1)">'
  const auth={user_id:'owner',csrf_token:'fixture'}
  const shelf=['a','b'].map(id=>({id,title:'教材'+id,status:'done',space_id:id,goal:'research'}))
  const option=q=>({type:'single',q,options:['甲','乙'],hint_count:1})
  const qs=[{id:'q',book_id:'a',chapter_idx:0,status:'approved',version:2,hint_count:1,type:'case',
    body:{q:'推理'+raw,scenario:'情境',subs:[option('第一问'),option('第二问')]}}]
  const draft={...qs[0],id:'draft',type:'single',status:'draft',body:option('草稿'+raw),answer:{index:1},explain:'仅供审核'}
  const data={
    '/v1/auth/session':auth,'/v1/me':{username:'fixture'},'/v1/daily/calendar':{events:[],marks:[]},
    '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>({key,bot_ids:[],scope_id:key,hub_id:key})),
    '/v1/duties':{},'/v1/learning/spaces':shelf,'/v1/learning/shelf':shelf,
    '/v1/learning/graph':{nodes:[],memberships:[],links:[],suggestions:[]},
  }
  const files={'/':'index.html','/studio/app.css':'app.css','/studio/app.js':'app.js'}
  let run,hold,conflict=false,plans=[]
  const plan={at_time:'20:00',minutes:10,weekday:6,book_id:null,target_date:null,next_due_at:'2030-06-23T12:00:00Z',due_at:null,due_count:0}
  await page.route('**/*',async route=>{
    const req=route.request(),{origin,pathname:path,searchParams:q}=new URL(req.url())
    if (origin!=='https://mantle.invalid') return route.abort()
    const learningAsset = fulfillLearningAsset(route)
    if (learningAsset) return learningAsset
    if (files[path]) return route.fulfill({body:readFileSync(new URL('../dist/'+files[path],import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('css')?'text/css':'application/javascript'})
    if (path==='/studio/boot.js') return route.fulfill({body:'',contentType:'application/javascript'})
    const part=path.replace('/v1/learning/','')
    const body=req.postDataJSON(),ok=json=>route.fulfill({json})
    if (req.method()==='GET'||path==='/v1/workspaces/bootstrap') {
      reads.push(path+'?'+q)
      if (/^books\/[ab]$/.test(part)) {
        const id=part.split('/')[1]
        if (hold && id==='a') await hold
        return ok({book:shelf.find(x=>x.id===id),chapters:[{id:'c'+id,title:'导论'+id,idx:0,status:'final',book_id:id}]})
      }
      if (part==='chapters/ca') return ok({
        chapter:{id:'ca',book_id:'a',status:'final',title:'导论a',idx:0,node_ids:[],version:1,outline:{}},
        sections:[{id:'sa',chapter_id:'ca',idx:0,title:'小节',blocks:[{t:'sum',text:'复习材料'}],
          authors:[],review:'ok',version:1,revision:1}]})
      if (part==='questions') return ok(q.get('book')==='a'?(q.get('status')==='draft'?[draft]:qs):[])
      if (part==='exam/sessions') return ok(history)
      if (part==='exam/plans') return ok(plans)
      if (part==='exam/sessions/'+run?.id) return ok(run)
      return ok(data[path]??[])
    }
    writes.push({part,body,csrf:req.headers()['x-csrf-token']})
    if (conflict) {conflict=false;return route.fulfill({status:409,json:{error:{message:'private-error'}}})}
    if (part==='questions/draft/status') return ok({...draft,status:'approved',version:3})
    if (/^exam\/plans\/(quiz|sprint)$/.test(part)) {
      const kind=part.split('/')[2],{version=0,...rest}=body
      const saved={...plan,...rest,id:'plan-'+kind,kind,version:version+1}
      plans=[...plans.filter(p=>p.kind!==kind),saved]
      return ok(saved)
    }
    if (part==='exam/plans/plan-quiz/start') {
      const q=(id,book)=>({...qs[0],...option('跨书题'+id),type:'single',body:option('跨书题'+id),id,book_id:book,hint_count:0})
      plans=plans.map(p=>({...p,due_at:null,due_count:0}))
      run={id:'cross',book_id:null,version:1,kind:'periodic',state:'running',question_count:2,config:{plan:'quiz',allow_hints:true},
        questions:[q('x1','a'),q('x2','b')],progress:['x1','x2'].map(question_id=>({question_id,sub_idx:0,hints_used:0,tries:0,score:0,final:false}))}
      return ok(run)
    }
    if (part==='exam/sessions') {
      run={id:'test'+history.length,book_id:'a',version:1,kind:body.kind,state:'running',question_count:1,
        config:{chapter_idx:body.chapter_idx,allow_hints:body.allow_hints!==false},questions:qs,progress:[0,1].map(sub_idx=>({
          question_id:'q',sub_idx,hints_used:0,tries:0,score:0,final:false}))}
      if (body.timed) {
        run.config.time_limit_seconds=1200
        run.remaining_seconds=1200
      }
      history.unshift(run)
      return ok(run)
    }
    if (part.endsWith('/hints')) return ok({hint:'方向'+raw,hints_used:++run.progress[body.sub_idx].hints_used})
    if (part.endsWith('/answers')) {
      const p=run.progress[body.sub_idx]
      p.tries++
      p.final=body.give_up||p.tries===2
      p.score=p.final&&!body.give_up ? .85 : 0
      return ok({...p,correct:p.score>0,part:p.score>0?1:0,feedback:p.final?'已判分':'再想想',
        reveal:p.final?{answer:{index:1},explain:'服务端解释'+body.sub_idx+raw}:null})
    }
    if (part.endsWith('/finish')) {
      Object.assign(run,{version:2,state:'finished',score:.425,
        report:{minutes:4,hints:1,weak:[],by_type:{case:[.425,1]},by_chapter:{0:[.425,1]},by_node:{}}})
      return ok(run)
    }
    if (part==='/v1/daily/events') return ok({id:'event'})
    return route.fulfill({status:404,json:{}})
  })
  const panel=page.locator('[data-live-exam]'),act=name=>panel.locator('[data-exam="'+name+'"]').first()
  const click=async name=>act(name).click(),select=panel.locator('[data-ex-field=book]')
  const tab=key=>panel.locator('[data-exam=tab][data-value="'+key+'"]').click()
  const choose=i=>panel.locator('[data-quiz=pick][data-i="'+i+'"]').click()
  const has=text=>panel.getByText(text,{exact:false}).first().waitFor()
  await page.goto('https://mantle.invalid/#learning/exam')
  await has('导论a')
  assert.equal(writes.length,0)
  assert.ok(!reads.some(p=>p.includes('status=draft')))
  await click('bank'); await panel.locator('details summary').click(); await has('仅供审核')
  assert.equal(await panel.locator('img').count(),0)
  await click('approve');await has('题目已采用')
  assert.deepEqual(writes.at(-1).body,{version:2,approved:true})
  await click('start');await has('第一问')
  assert.deepEqual(writes.at(-1).body,{book_id:'a',kind:'chapter',chapter_idx:0})
  assert.doesNotMatch(await panel.innerText(),/仅供审核|服务端解释/)
  await click('hint');await has('方向')
  await choose(0);await click('answer');await has('再想想')
  assert.deepEqual(writes.at(-1).body,{question_id:'q',sub_idx:0,expected_hints_used:1,expected_tries:0,give_up:false,response:{index:0}})
  assert.doesNotMatch(await panel.innerText(),/服务端解释/)
  await click('reload');await has('已作答一次')
  await choose(1);await click('answer');await has('服务端解释0')
  assert.equal(writes.at(-1).body.expected_tries,1)
  assert.doesNotMatch(await panel.innerText(),/服务端解释1/)
  await click('next');await has('第二问');await click('give');await has('服务端解释1')
  assert.equal(writes.at(-1).body.sub_idx,1)
  assert.equal(writes.at(-1).body.give_up,true)
  await click('finish');await panel.locator('.qresult').waitFor()
  assert.equal(writes.at(-1).body.version,1)
  assert.match(await panel.innerText(),/43%/)
  await click('retry');await has('第一问')
  assert.deepEqual(writes.at(-1).body,{kind:'retry',retry_of:'test0'})
  conflict=true
  await choose(0);await click('answer');await has('状态已变化')
  assert.doesNotMatch(await panel.innerText(),/private-error/)
  await click('reload');await has('第一问')
  await tab('comp');await click('type');await panel.locator('[data-ex-field=hints]').uncheck()
  await click('comprehensive');await has('第一问')
  assert.equal(writes.at(-1).body.preferred_types.length,1)
  assert.equal(await act('hint').count(),0)
  await tab('comp')
  await panel.locator('[data-ex-field=timed]').check()
  await click('comprehensive')
  await panel.locator('[data-exam-time]').waitFor()
  assert.equal(writes.at(-1).body.timed,true)
  assert.match(await panel.innerText(),/剩余 (20:00|19:59)/)
  const before=writes.length
  run.remaining_seconds=1
  await click('reload')
  await has('答题时间已到')
  assert.equal(await act('answer').count(),0)
  assert.equal(writes.length,before)
  await click('finish')
  await panel.locator('.qresult').waitFor()
  assert.ok(writes.at(-1).part.endsWith('/finish'))
  await tab('per')
  const card=panel.locator('.pcard').first()
  await card.getByText('还没有安排').waitFor()
  await card.locator('summary').click()
  await card.locator('[data-plan-field=weekday]').selectOption('daily')
  await card.locator('[data-plan-field=at]').fill('07:30')
  await card.locator('[data-exam=plan]').click();await has('已安排，下次')
  const {time_zone,...planned}=writes.at(-1).body
  assert.ok(time_zone)
  assert.deepEqual(planned,{enabled:true,at_time:'07:30',minutes:10})
  await panel.locator('.pcard').nth(2).locator('summary').click()
  await panel.locator('.pcard').nth(2).locator('[data-exam=plan]').click();await has('请选择考试日期')
  await panel.locator('[data-plan-field=date]').fill('2030-07-01')
  await panel.locator('.pcard').nth(2).locator('[data-exam=plan]').click();await has('已安排，下次')
  assert.equal(writes.at(-1).body.target_date,'2030-07-01')
  assert.equal(writes.at(-1).body.book_id,'a')
  plans=plans.map(p=>p.kind==='quiz'?{...p,due_at:'2030-06-16T12:00:00Z',due_count:2}:p)
  await click('reload');await tab('per');await has('有 2 题在等你')
  await click('planStart');await has('跨书题x1')
  assert.equal(writes.at(-1).part,'exam/plans/plan-quiz/start')
  await panel.locator('.qhead').getByText('教材a').waitFor()
  await click('back');await tab('per')
  assert.equal(await panel.getByText('有 2 题在等你').count(),0)
  await panel.locator('summary').filter({hasText:'只安排一次'}).click()
  await panel.locator('[data-ex-field=when]').fill('2030-06-19T20:00')
  await click('schedule');await has('已在个人日历')
  assert.equal(writes.at(-1).body.kind,'study')
  await click('periodic');await has('第一问')
  assert.equal(writes.at(-1).body.kind,'periodic')
  await tab('log');await has('43%')
  let release
  hold=new Promise(resolve=>{release=resolve})
  const loading=page.waitForRequest(r=>r.url().endsWith('/books/a'))
  await click('reload');await loading;await select.selectOption('b')
  await tab('ch');await has('导论b')
  release()
  assert.doesNotMatch(await panel.innerText(),/导论a|草稿<img|仅供审核|第一问|第二问|43%/)
  assert.ok(writes.every(w=>w.csrf==='fixture'))
  await select.selectOption('a');await has('导论a')
  await click('start');await has('第一问')
  await click('give');await has('服务端解释0')
  const readCount=writes.length
  await click('read')
  await page.locator('[data-reader-quiz]').click()
  const resume=page.locator('[data-start-chapter]')
  await resume.waitFor()
  assert.equal(await resume.innerText(),'继续考核')
  await resume.click()
  await has('第二问')
  assert.equal(writes.length,readCount)
  await click('give');await has('服务端解释1')
  await click('finish');await panel.locator('.qresult').waitFor()
  await tab('ch');await has('导论a')
  // A newly completed chapter now offers a fresh start instead of resuming the old run.
  await page.evaluate(()=>location.hash='learning/book')
  await page.locator('[data-reader-quiz]').click()
  await resume.waitFor()
  assert.equal(await resume.innerText(),'开始考核')
  await resume.click()
  await has('第一问')
  assert.deepEqual(writes.at(-1).body,{book_id:'a',kind:'chapter',chapter_idx:0})
  await tab('ch');await has('导论a')
  const count=writes.length
  auth.user_id='other'
  const reload=page.waitForEvent('load')
  await click('start');await reload
  assert.equal(writes.length,count)
  assert.deepEqual(errors,[])
  console.log('Studio exam approvals, case progress, grading, retry, calendar and account isolation passed')
} finally {await browser.close()}
