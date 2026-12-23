// Exercise the packaged learning overview and phone in an offline browser.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const page=await browser.newPage({offline:true,serviceWorkers:'block',viewport:{width:1540,height:960},hasTouch:true})
  page.setDefaultTimeout(6500)
  const errors=[],writes=[],examReads=[]
  page.on('pageerror',err=>{errors.push(err.message);console.error(err.stack)})
  const raw='</textarea><img src=x onerror="throw Error(1)">'
  const book={id:'book',space_id:'alpha',title:'正式教材'+raw,goal:'research',status:'done',version:3}
  const chapter={id:'chapter',book_id:'book',idx:0,version:2,title:'学会归纳',status:'final'}
  const section={id:'sec',chapter_id:'chapter',idx:0,title:'这一节',version:1,revision:1,review:'ok',
    blocks:[{t:'sum',text:'归纳已知事实'}]}
  const score={id:'run',book_id:'book',kind:'chapter',state:'finished',score:.87,finished_at:'2026-12-20T10:20:30Z'}
  const exam={...score,version:4,config:{chapter_idx:0},question_count:4,report:{weak:[],minutes:5,hints:0}}
  const stats={book_id:'book',title:book.title,chapters:3,final:2,sections:7,read:4,levels:[0,1,1,3,0],points:5,joined:4}
  const total={week:{links:4,reviews:9,feynman_pass:1,interview_pass:0},books:[stats],spaces:2,points:80,levels:[60,10,1,3,6],due_reviews:50,last_exam:score}
  const graph={nodes:['因果','联系'].map((label,i)=>({id:'n'+i,label,gist:'释义'+i,known_state:'none',version:1})),
    links:[],suggestions:[],memberships:[0,1].map(i=>({node_id:'n'+i,space_id:'alpha',role:'trunk',state:'joined'}))}
  const due=graph.nodes.map(n=>({node_id:n.id,label:n.label,gist:n.gist,angles:[],reps:0,add_next:'对立',
    due_at:null,retrievability:null}))
  const learning={
    spaces:[{id:'alpha',title:'学习空间'}],graph,shelf:[book],overview:total,
    'books/book':{book,chapters:[chapter]},'chapters/chapter':{chapter,sections:[section]},
    'chapters/chapter/changes':{sections:[{section_id:'sec',section_revision:1,edits:[],additions:[]}]},
    'exam/sessions':[exam],'exam/sessions/run':exam,'review/due':due,
    mastery:graph.nodes.map(n=>({node_id:n.id,level:1,angles:1,confirmed_links:1,checks:[]})),
  }
  const session={user_id:'owner',csrf_token:'fixture'}
  const data={
    '/v1/auth/session':session,'/v1/me':{username:'fixture'},'/v1/daily/calendar':{events:[],marks:[]},
    '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>({key,bot_ids:[],scope_id:key,hub_id:key})),
    '/v1/duties':{},
  }
  const files={'/':'index.html','/studio/app.css':'app.css','/studio/app.js':'app.js'}
  let fail=0,held
  function hold(path) {
    let release
    const wait=new Promise(resolve=>{release=resolve})
    held={path,wait}
    const match=r=>r.url().endsWith('/v1/learning/'+path)
    return {release,sent:page.waitForRequest(match),received:page.waitForResponse(match)}
  }
  const request={id:'interview',node_id:'n0',version:1,question:'讲清这个因果'+raw,rings:1,covered:[],
    finished:false,passed:null}
  request.turns=[{q:request.question}]
  await page.route('**/*',async route=>{
    const req=route.request(),{origin,pathname:path}=new URL(req.url())
    if (origin!=='https://mantle.invalid') return route.abort()
    const learningAsset = fulfillLearningAsset(route)
    if (learningAsset) return learningAsset
    if (files[path]) return route.fulfill({body:readFileSync(new URL('../dist/'+files[path],import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('css')?'text/css':'application/javascript'})
    if (path==='/studio/boot.js') return route.fulfill({body:'',contentType:'application/javascript'})
    const p=path.slice('/v1/learning/'.length), method=req.method(), body=req.postDataJSON()
    if (method!=='GET' && path!=='/v1/workspaces/bootstrap')
      writes.push({p,method,body,csrf:req.headers()['x-csrf-token']})
    const json=data[path]??learning[p]??[]
    if (held?.path===p) { const lock=held;held=null;await lock.wait }
    if (p==='overview' && fail) return route.fulfill({status:fail,json:{}})
    if (p.startsWith('exam/sessions/')) examReads.push(p)
    if (p==='review/n1' && method==='POST') {
      due.pop()
      return route.fulfill({json:{node_id:'n1',reps:1,lapses:0,due_at:'2026-12-22T11:00:00Z',stability:1}})
    }
    if (p==='interviews') return route.fulfill({status:201,json:request})
    if (p==='interviews/interview/answers') return route.fulfill({json:{...request,version:2,covered:[0],
      finished:true,passed:true,summary:'参考提纲',gaps:[],turns:[...request.turns,{a:body.text}]}})
    return route.fulfill({json})
  })
  const host=page.locator('[data-live-overview]')
  const card=host.locator('[data-overview-book="book"]')
  const refresh=host.locator('[data-overview-refresh]')
  const open=async()=>{
    await page.locator('[data-act="lOverview"]').first().click()
    await card.waitFor()
  }
  await page.goto('https://mantle.invalid/#learning/lover')
  await card.waitFor()
  assert.deepEqual(await host.locator(':scope > .kstats .num').allInnerTexts(),['2','80','10','50+'])
  const week=host.locator('[data-overview-week]')
  assert.deepEqual(await week.locator('.num').allInnerTexts(),['4','9','1','0'])
  assert.match(await week.innerText(),/周一 00:00 UTC/)
  assert.match(await week.innerText(),/已确认的联系/)
  assert.equal(await host.locator('.mbar').count(),2)
  assert.equal(await card.locator('.lv3').innerText(),'L3 3')
  assert.match(await card.innerText(),/2\/3 章已定稿 · 已读 4\/7 节 · 已接入 4\/5 个点/)
  assert.ok((await card.innerText()).includes(raw))
  assert.equal(await host.locator('img').count(),0)
  assert.doesNotMatch(await host.innerText(),/今日复习已排进|自动接入准确率|本周 12/)
  await host.locator('[data-overview-exam=""]').click()
  await page.locator('[data-live-exam] .qresult [aria-label="得分 87%"]').waitFor()
  assert.deepEqual(examReads,['exam/sessions/run'])
  await open()
  await card.locator('[data-overview-exam]').click()
  await page.locator('[data-live-exam] [data-exam="start"]').waitFor()
  assert.deepEqual(examReads,['exam/sessions/run'])
  await open()
  await card.locator('[data-act="bkOpen"]').click()
  await page.locator('[data-live-book] .bsec').waitFor()
  await open()
  // No invented levels or guessed session ID on an older response.
  const old={...stats}
  delete old.levels;delete old.joined;delete old.points
  learning.overview={...total,week:undefined,books:[old],last_exam:{...score,id:null,book_id:null}}
  await refresh.click()
  await card.waitFor()
  assert.equal(await card.locator('.mbar').count(),0)
  assert.equal(await week.count(),0)
  assert.equal(await host.locator('[data-overview-exam=""]').count(),0)
  assert.match(await host.innerText(),/87%/)
  learning.overview={...total,last_exam:{...score,state:'abandoned',score:null}}
  await refresh.click()
  await host.getByText(/已结束/).waitFor()
  assert.equal(await host.locator('[data-overview-exam=""]').count(),0)
  fail=503
  await refresh.click()
  await host.locator('[role="alert"]').waitFor()
  assert.equal(await card.count(),0)
  fail=0
  learning.overview={...total,levels:[0,0,0,0,0]}
  const invalid=page.waitForResponse(r=>r.url().endsWith('/overview'))
  await refresh.click()
  await invalid
  await host.locator('[role="alert"]').waitFor()
  assert.equal(await card.count(),0)
  learning.overview={...total,week:{...total.week,reviews:-1}}
  await refresh.click()
  await host.locator('[role="alert"]').waitFor()
  assert.equal(await week.count(),0)
  learning.overview={books:[],spaces:0,points:0,due_reviews:0,levels:[0,0,0,0,0],last_exam:null}
  await refresh.click()
  await host.getByText('暂无知识点').waitFor()
  assert.equal(await host.locator('[data-overview-exam]').count(),0)
  const late=hold('overview')
  await refresh.click()
  await late.sent
  await page.locator('[data-act="bkBack"]').first().click()
  await page.locator('.shelf').waitFor()
  learning.overview=total
  await open()
  late.release()
  await late.received
  await card.waitFor()
  assert.deepEqual(writes,[])

  const phone=page.locator('#lmob')
  await page.locator('[data-act="lMobile"]').first().click()
  await phone.locator('[data-live-due][data-due-node=n0]').waitFor()
  await page.setViewportSize({width:375,height:667})
  const fits=()=>phone.locator('.phscr').evaluate(el=>el.scrollWidth<=el.clientWidth)
  assert.ok(await fits())
  await phone.locator('.phscr').evaluate(el=>{
    for (const [type,x] of [['touchstart',230],['touchend',45]]) {
      const event=new Event(type,{bubbles:true})
      const pts=[{clientX:x,clientY:120}]
      Object.assign(event,{touches:pts,changedTouches:pts})
      el.dispatchEvent(event)
    }
  })
  await phone.locator('[data-live-due][data-due-node=n1]').waitFor()
  assert.deepEqual(writes,[])
  await phone.locator('[data-due="rate"][data-rating="3"]').click()
  await phone.getByText(/已复习 1 次/).waitFor()
  assert.deepEqual(writes[0],{p:'review/n1',method:'POST',body:{rating:3,expected_reps:0},csrf:'fixture'})
  await phone.locator('[data-t="listen"]').click()
  await phone.getByText(/暂无可播放/).waitFor()
  assert.equal(await phone.locator('[data-act="mobPlay"]').count(),0)
  await phone.locator('[data-t="interview"]').click()
  await phone.locator('[data-drill="start"]').click()
  await phone.locator('[data-drill-text]').fill('从已知事实讲起。')
  await phone.locator('[data-drill="answer"]').click()
  await phone.locator('.krs .okc').waitFor()
  assert.equal(await phone.locator('img').count(),0)
  assert.ok(await fits())
  assert.equal(await phone.evaluate(el=>el.scrollWidth<=innerWidth && el.scrollHeight<=innerHeight),true)
  assert.deepEqual(writes.slice(1),[
    {p:'interviews',method:'POST',body:{node_id:'n0'},csrf:'fixture'},
    {p:'interviews/interview/answers',method:'POST',body:{text:'从已知事实讲起。',expected_version:1},csrf:'fixture'},
  ])
  await phone.locator('[data-drill="note"]').click()
  await phone.waitFor({state:'detached'})
  await page.locator('[data-live-notes] [data-note-body]').waitFor()
  assert.equal(writes.length,3)
  await page.setViewportSize({width:1540,height:960})
  await page.locator('[data-note="cancel"]').click()
  await open()
  const switchOwner=hold('overview')
  await refresh.click()
  await switchOwner.sent
  session.user_id='other'
  learning.overview={books:[],spaces:0,points:0,due_reviews:0,levels:[0,0,0,0,0],last_exam:null}
  learning.shelf=[]
  const reload=page.waitForEvent('load')
  switchOwner.release()
  await reload
  await host.getByText('暂无知识点').waitFor()
  assert.doesNotMatch(await host.innerText(),/正式教材|87%/)
  assert.equal(writes.length,3)
  assert.deepEqual(errors,[])
  console.log('Learning overview, exam and reader links, mobile review and interviews offline OK')
} finally {
  await browser.close()
}
