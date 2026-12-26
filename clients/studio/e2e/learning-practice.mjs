// Run the packaged Studio shell with all HTTP fulfilled in the offline page.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const ctx=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1520,height:950}})
  const page=await ctx.newPage()
  page.setDefaultTimeout(6500)
  const errors=[],calls=[],unknown=[]
  page.on('pageerror',err=>{errors.push(err.message);console.error(err.stack)})
  const raw='</textarea><img src=x onerror="throw Error(123)">'
  const privateText='本次练习的私有回答'+raw
  const outline='原因 → 过程 → 结论'+raw
  const files={'/':'index.html','/studio/app.css':'app.css','/studio/app.js':'app.js'}
  const data={
    '/v1/auth/session':{user_id:'owner',csrf_token:'fixture'},
    '/v1/me':{username:'fixture'},'/v1/daily/calendar':{events:[],marks:[]},
    '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>({key,bot_ids:[],scope_id:key,hub_id:key})),
    '/v1/duties':{},'/v1/learning/spaces':[{id:'a',title:'练习甲',kind:'research'},{id:'b',title:'练习乙',kind:'work'}],
  }
  const nodes={
    a:[{id:'source',label:'触发',gist:'触发条件'},{id:'target',label:'环节',gist:'目标环节'}],
    b:[{id:'elsewhere',label:'另一空间的知识点',gist:'不同的内容'}],
  }
  const question={
    id:'task',node_id:'target',question:'为什么要这一步？'+raw,version:4,attempts:3,
    chain:[{text:'触发条件'+raw,node_id:'source',keys:['触发']},{text:'目标环节',node_id:'target',keys:['环节']}],
    note:'关键词辅助检查，请自己核对。',
  }
  const prefix='/v1/learning/'
  let delay,fail,invalid=false,round=0,interview
  const hold=path=>{
    let release
    const wait=new Promise(resolve=>{release=resolve})
    delay={path,wait}
    const match=req=>new URL(req.url()).pathname===prefix+path
    return {release,sent:page.waitForRequest(match),received:page.waitForResponse(match)}
  }
  await page.route('**/*',async route=>{
    const req=route.request(),{origin,pathname:path,searchParams}=new URL(req.url())
    if (origin!=='https://mantle.invalid') return route.abort()
    const learningAsset = fulfillLearningAsset(route)
    if (learningAsset) return learningAsset
    if (files[path]) return route.fulfill({body:readFileSync(new URL('../dist/'+files[path],import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('css')?'text/css':'application/javascript'})
    if (path==='/studio/boot.js') return route.fulfill({body:'',contentType:'application/javascript'})
    const method=req.method(),p=path.slice(prefix.length),space=searchParams.get('space')
    const list=nodes[space] || []
    if (p==='graph') return route.fulfill({json:{
      nodes:list,links:[],suggestions:[],memberships:list.map(n=>({node_id:n.id,space_id:space,role:'trunk',state:'joined'})),
    }})
    if (p==='mastery') return route.fulfill({json:list.map(n=>({node_id:n.id,level:0,confirmed_links:0,angles:0,checks:[]}))})
    if (path!==prefix+p || !/^(feynman|interviews)(\/|$)/.test(p) && !p.endsWith('/enqueue')) {
      if (method!=='GET' && path!=='/v1/workspaces/bootstrap') unknown.push(path)
      return route.fulfill({json:data[path]??[]})
    }
    const body=req.postDataJSON()
    calls.push({p,body,method,node:searchParams.get('node'),csrf:req.headers()['x-csrf-token']})
    if (delay?.path===p) { const d=delay; delay=null; await d.wait }
    if (fail) return route.fulfill({status:fail,json:{}})
    if (p==='feynman') return route.fulfill({json:invalid?
      {...question,node_id:'source',question:'错误的题目'}:question})
    if (p==='feynman/task/attempts') {
      question.version++; question.attempts++
      const complete=question.attempts>4
      return route.fulfill({json:{feynman:question,covered:complete?[0,1]:[0],complete}})
    }
    if (p.endsWith('/enqueue')) {
      return route.fulfill({json:{node_id:invalid?'wrong':p.split('/')[1],reps:0,due_at:'2026-12-21T10:15:00Z'}})
    }
    if (p==='interviews') {
      const q='面试题 '+(++round)+raw
      interview={id:'int'+round,node_id:body.node_id,question:q,turns:[{q}],version:1,
        rings:2,passed:null,finished:false,covered:[]}
      return route.fulfill({status:201,json:interview})
    }
    if (p===`interviews/${interview?.id}/answers`) {
      const i=interview
      i.version++
      if (body.hint) i.turns.push({hint:'提示内容'+raw})
      else {
        i.turns.push({a:body.text})
        const n=i.turns.filter(t=>t.follow_up).length
        i.finished=n===4 || (n===1 && round===1) || round===3
        i.passed=i.finished?round!==2:null
        if (i.finished && round!==3) {
          i.summary=outline
          i.gaps=i.passed?[]:['source','elsewhere']
        }
        i.covered=i.passed?[0,1]:[0]
        if (!i.finished) i.turns.push({follow_up:'继续解释第 '+(n+1)+' 处'+raw})
      }
      return route.fulfill({json:i})
    }
    unknown.push(p)
    return route.fulfill({status:404,json:{}})
  })
  const host=page.locator('[data-live-drill]'), picker=host.locator('[data-drill-node]')
  const editor=host.locator('[data-drill-text]'), alert=host.locator('[role=alert]')
  const btn=name=>host.locator(`[data-drill="${name}"]`)
  const tab=async mode=>{
    await page.locator(`.kmodes [data-m="${mode}"]`).click()
    await page.locator(`[data-live-drill="${mode}"]`).waitFor()
  }
  const write=async value=>{
    await editor.fill(value)
    await btn('answer').click()
  }
  const last=()=>calls.at(-1)
  const double=async (action,path)=>{
    const before=calls.length
    const lock=hold(path)
    await btn(action).click()
    await lock.sent
    assert.equal(await btn(action).isDisabled(),true)
    await btn(action).dispatchEvent('click')
    lock.release()
    await lock.received
    assert.equal(calls.length,before+1)
  }
  await page.goto('https://mantle.invalid/#learning/kmap')
  await tab('feynman')
  await picker.selectOption('target')
  assert.deepEqual(calls,[]) // GET /feynman itself creates a row.
  invalid=true
  await btn('start').click()
  await alert.waitFor()
  assert.doesNotMatch(await host.innerText(),/错误的题目/)
  assert.equal(await editor.count(),0)
  invalid=false
  await double('start','feynman')
  await editor.waitFor()
  assert.equal(last().node,'target')
  assert.equal(last().method,'GET')
  assert.equal(await editor.inputValue(),'')
  assert.ok((await host.innerText()).includes(question.question))
  await write('   ')
  await write('长'.repeat(4001))
  assert.equal(calls.length,2)
  const explanation='触发条件。'+privateText
  await editor.fill(explanation)
  await Promise.all([page.waitForEvent('dialog').then(d => d.dismiss()), picker.selectOption('source')])
  assert.equal(await picker.inputValue(),'target')
  assert.equal(await editor.inputValue(),explanation)
  await double('answer','feynman/task/attempts')
  await host.locator('.kchain li.miss').waitFor()
  await page.locator('.gn.broken[data-id="target"]').waitFor()
  assert.deepEqual(last().body,{text:explanation,expected_version:4})
  assert.equal(await host.locator('.krs b').innerText(),'1/2')
  assert.match(await host.locator('.kchain li.ok .kq2').innerText(),/你写的：「触发条件」/)
  assert.equal(await host.locator('img').count(),0)
  await btn('answer').click()
  assert.equal(calls.length,3)
  assert.equal(calls.some(c=>c.p.endsWith('/enqueue')),false)
  assert.equal(await btn('enqueue').getAttribute('data-gap'),'target')
  invalid=true
  await btn('enqueue').click()
  await alert.waitFor()
  assert.doesNotMatch(await host.innerText(),/已加入复习/)
  invalid=false
  await double('enqueue','review/target/enqueue')
  await host.getByText('已加入复习').waitFor()
  assert.deepEqual(last().body,{})
  assert.equal(await btn('enqueue').count(),0)
  await write(explanation+'。环节')
  await host.locator('.krs .okc').waitFor()
  assert.equal(await host.locator('.kchain li.ok').count(),2)
  assert.equal(await page.locator('.gn.broken').count(),0)
  assert.equal(last().body.expected_version,5)
  fail=409
  await write('我的修订')
  await alert.waitFor()
  assert.equal(await editor.inputValue(),'我的修订')
  assert.equal(await btn('answer').count(),0)
  fail=0
  await btn('start').click()
  await btn('answer').waitFor()
  assert.equal(await editor.inputValue(),'我的修订')
  const before=calls.length
  await tab('interview')
  await picker.selectOption('target')
  assert.equal(calls.length,before)
  await double('start','interviews')
  await editor.waitFor()
  assert.deepEqual(last().body,{node_id:'target'})
  assert.equal(await editor.inputValue(),'')
  await editor.fill(privateText)
  await double('hint','interviews/int1/answers')
  await host.getByText(/提示内容/).waitFor()
  assert.deepEqual(last().body,{hint:true,expected_version:1})
  assert.equal(await editor.inputValue(),privateText)
  await btn('hint').click()
  await btn('hint').waitFor({state:'detached'})
  assert.deepEqual(last().body,{hint:true,expected_version:2})
  fail=422
  await btn('answer').click()
  await alert.waitFor()
  assert.equal(await editor.inputValue(),privateText)
  fail=0
  await double('answer','interviews/int1/answers')
  await host.getByText(/继续解释第 1 处/).waitFor()
  assert.deepEqual(last().body,{text:privateText,expected_version:3})
  assert.equal(await host.locator('.krs b').innerText(),'1/2')
  assert.equal(await btn('note').count(),0)
  assert.equal(await btn('enqueue').count(),0)
  assert.equal(await editor.inputValue(),'')
  assert.equal(await host.locator('img').count(),0)
  await write('补上遗漏的部分')
  await host.locator('.krs .okc').waitFor()
  assert.equal(await editor.count(),0)
  assert.equal(await host.locator('.krs b').innerText(),'2/2')
  assert.deepEqual(last().body,{text:'补上遗漏的部分',expected_version:4})
  assert.equal(await page.evaluate(str=>[localStorage,sessionStorage].some(s=>JSON.stringify(s).includes(str)),'本次练习的私有回答'),false)
  assert.ok((await host.locator('.k30').innerText()).includes(outline))
  assert.equal(await host.locator('.k30 img').count(),0)
  assert.equal(await btn('enqueue').count(),0)
  await btn('note').click()
  const note=page.locator('[data-live-notes]')
  await note.locator('[data-note-body]').waitFor()
  assert.equal(await note.locator('[data-note-space]').inputValue(),'a')
  assert.equal(await note.locator('[data-note-body]').inputValue(),interview.question+'\n\n30 秒答法 · 参考提纲\n'+outline)
  assert.match(await note.innerText(),/面试/)
  assert.match(await note.innerText(),/私有/)
  assert.deepEqual(unknown,[])
  await note.locator('[data-note="cancel"]').click()
  await page.locator('.gtab[data-pid="kmap"]').click()
  await btn('start').click()
  for (let i=0;i<5;i++) {
    await write('答第 '+(i+1)+' 问')
    if (i<4) await host.getByText('继续解释第 '+(i+1)+' 处',{exact:false}).waitFor()
  }
  await host.locator('.krs .badc').waitFor()
  assert.equal(await editor.count(),0)
  assert.equal(await host.locator('.krs b').innerText(),'1/2')
  // Only gaps belonging to this learning space are actionable.
  assert.equal(await btn('enqueue').count(),1)
  assert.equal(await btn('enqueue').getAttribute('data-gap'),'source')
  await btn('enqueue').click()
  await host.getByText('已加入复习').waitFor()
  assert.equal(last().p,'review/source/enqueue')
  assert.deepEqual(last().body,{})
  // Older finished replies have neither a speaking outline nor a gap list.
  await btn('start').click()
  await write('旧版面试')
  await host.locator('.krs .okc').waitFor()
  assert.equal(await host.locator('.k30').count(),0)
  assert.equal(await btn('note').count(),0)
  assert.equal(await btn('enqueue').count(),0)
  const late=hold('interviews')
  await btn('start').click()
  await late.sent
  await page.locator('.km2h [data-act="lcSelect"]').selectOption('b')
  await tab('feynman')
  assert.equal(await picker.inputValue(),'elsewhere')
  assert.doesNotMatch(await host.innerText(),/面试题|提示内容|本次练习/)
  // Re-enter the same cached workspace before its old request resolves.
  await page.locator('.km2h [data-act="lcSelect"]').selectOption('a')
  await tab('interview')
  late.release()
  await late.received
  await alert.waitFor()
  assert.doesNotMatch(await host.innerText(),/面试题 4/)
  await page.locator('.km2h [data-act="lcSelect"]').selectOption('b')
  await tab('feynman')
  assert.equal(await editor.count(),0)
  fail=404
  await btn('start').click()
  await alert.waitFor()
  assert.equal(await editor.count(),0)
  fail=0
  const count=calls.length
  data['/v1/auth/session']={user_id:'other',csrf_token:'other'}
  data['/v1/learning/spaces']=[]
  const reload=page.waitForEvent('load')
  await btn('start').click()
  await reload
  assert.equal(calls.length,count)
  assert.equal(await editor.count(),0)
  assert.ok(calls.every(c=>c.p==='feynman'?c.method==='GET':c.method==='POST' && c.csrf==='fixture'))
  assert.deepEqual(errors,[])
  assert.deepEqual(unknown,[])
  console.log('Studio learning Feynman and interview practice offline OK')
} finally {
  await browser.close()
}
