// L-10. The packaged review UI uses the server's FSRS queue, never local points.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME})
try {
  const page=await browser.newPage({offline:true,serviceWorkers:'block',viewport:{width:1360,height:950}})
  page.setDefaultTimeout(6000)
  const errors=[], writes=[], outside=[]
  page.on('pageerror',err=>{errors.push(err.message);console.error(err.stack)})
  const raw='<img src=x onerror="throw Error(1)">'
  const session={user_id:'owner',csrf_token:'fixture'}
  const spaces=['alpha','beta','empty'].map(id=>({id,title:id,kind:'research'}))
  const data={
    '/v1/auth/session':session,'/v1/me':{username:'fixture'},'/v1/daily/calendar':{events:[],marks:[]},
    '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>({key,bot_ids:[],scope_id:key,hub_id:key})),
    '/v1/duties':{},'/v1/learning/spaces':spaces,'/v1/learning/settings':{ask_batch:3},
  }
  function graph(space,labels) {
    const nodes=labels.map((label,i)=>({id:space+i,label,gist:'定义'+i,known_state:'none',version:1}))
    return {nodes,memberships:nodes.map(n=>({space_id:space,node_id:n.id,role:'trunk',state:'joined'})),
      links:[],suggestions:[],pending:0,unverified:0}
  }
  const graphs={alpha:graph('alpha',['索引','扫描','顺序']),beta:graph('beta',['缓存']),empty:graph('empty',['归档'])}
  const pending={id:'l1',version:5,type:'ex',src:'alpha0',dst:'alpha2',note:'例证'+raw,
    origin:'ai',status:'accepted',verified:false,evidence:[]}
  const suggestion={...pending,id:'s1',type:'con',src:'alpha1',dst:'alpha0',status:'suggested',note:'',reason:'材料建议'+raw,
    evidence:[{source_id:'source',quote:'原文资料'+raw}]}
  graphs.alpha.links=[pending,
    {...pending,id:'l2',src:'alpha2',dst:'alpha0',type:'pre'},
    {...pending,id:'l3',src:'alpha1',dst:'alpha0',type:'part'},
    {...pending,id:'l4',src:'alpha0',dst:'alpha1'}]
  graphs.alpha.suggestions=[suggestion]
  const card=(node,reps)=>({node_id:node.id,label:node.label,gist:node.gist,reps,
    angles:reps?['举例']:[],add_next:'对立',retrievability:reps?0.615:null,
    due_at:reps?'2026-12-18T11:00:00Z':null})
  const due={alpha:[card(graphs.alpha.nodes[0],3),card(graphs.alpha.nodes[1],0)],
    beta:[card(graphs.beta.nodes[0],0)],empty:[]}
  const base='/v1/learning/'
  const files={'/':'index.html','/studio/app.css':'app.css','/studio/app.js':'app.js'}
  let fail=0, held
  function hold(path) {
    let release
    const wait=new Promise(resolve=>{release=resolve})
    held={path,wait}
    const match=r=>r.url().endsWith(base+path)
    return {release,request:page.waitForRequest(match),response:page.waitForResponse(match)}
  }
  await page.route('**/*',async route=>{
    const learningAsset = fulfillLearningAsset(route)
    if (learningAsset) return learningAsset
    const req=route.request(), {origin,pathname,searchParams}=new URL(req.url())
    if (origin!=='https://mantle.invalid') {outside.push(origin); return route.abort()}
    if (files[pathname]) return route.fulfill({body:readFileSync(new URL('../dist/'+files[pathname],import.meta.url)),
      contentType:pathname==='/'?'text/html; charset=utf-8':pathname.endsWith('css')?'text/css':'application/javascript'})
    if (pathname==='/studio/boot.js') return route.fulfill({body:'',contentType:'application/javascript'})
    const path=pathname.slice(base.length),space=searchParams.get('space')
    if (path==='graph') return route.fulfill({json:graphs[space]})
    if (path==='review/due') return route.fulfill({json:due[space]})
    if (path==='mastery') return route.fulfill({json:graphs[space].nodes.map(n=>({
      node_id:n.id,level:1,angles:1,confirmed_links:1,checks:[{label:'学习记录'+raw,level:1,ok:true}]}))})
    if (req.method()!=='GET' && pathname!=='/v1/workspaces/bootstrap') {
      const body=req.postDataJSON()
      assert.equal(req.headers()['x-csrf-token'],'fixture')
      assert.equal(req.method(),'POST')
      writes.push([path,body])
      if (held?.path===path) {
        const pause=held; held=null
        await pause.wait
      }
      if (fail) {
        const status=fail; fail=0
        return route.fulfill({status,json:{error:{code:'state_conflict',message:'private-error'}}})
      }
      if (path==='links/l1/verify') {
        if (body.correct) pending.verified=true
        else graphs.alpha.links=[]
        return route.fulfill({status:204})
      }
      if (path==='links/decide') {
        graphs.alpha.suggestions=[]
        graphs.alpha.links.push({...suggestion,verified:true,status:'accepted'})
        due.alpha[0].angles.push('对立');due.alpha[0].add_next='类比'
        return route.fulfill({json:[{id:'s1',result:'ok'}]})
      }
      if (path==='links') {
        const link={...body,id:'user-link',version:1,status:'accepted',verified:true,origin:'user'}
        graphs.alpha.links.push(link)
        return route.fulfill({status:201,json:link})
      }
      if (path.startsWith('review/')) {
        const id=path.slice(7)
        const q=id.startsWith('alpha')?due.alpha:due.beta
        const row=q.find(d=>d.node_id===id)
        assert.ok(row)
        q.splice(q.indexOf(row),1)
        return route.fulfill({json:{node_id:id,reps:row.reps+1,lapses:1,stability:4.21,due_at:'2026-12-24T12:00:00Z'}})
      }
    }
    return route.fulfill({json:data[pathname]??[]})
  })
  const panel=page.locator('[data-live-due]')
  const button=(act)=>panel.locator('[data-due="'+act+'"]')
  const grade=i=>panel.locator('[data-rating="'+i+'"]')
  const note=panel.locator('[data-due-note]')
  const select=page.locator('select[data-act=lcSelect]').first()
  const open=async space=>{
    await select.selectOption(space)
    const tab=page.locator('.kmodes [data-m=review]')
    if (await tab.getAttribute('aria-selected')!=='true') await tab.click()
    await page.locator('[data-live-due="'+space+'"]').waitFor()
  }
  // Exercise a node as soon as it is attached, before requestAnimationFrame updates the layout.
  await page.addInitScript(()=>{
    const first=new MutationObserver(()=>{
      const node=document.querySelector('#kg2 .gn[data-id="alpha2"]')
      if (!node) return
      first.disconnect()
      node.dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true}))
      window.firstGraphMenu=!!document.querySelector('.g2ctx [data-do="review"]')
      document.querySelector('.g2ctx')?.remove()
    })
    first.observe(document,{childList:true,subtree:true})
  })
  await page.goto('https://mantle.invalid/#learning/kmap')
  await page.locator('.kmodes [data-m=review]').click()
  await grade(3).waitFor()
  assert.equal(await page.evaluate(()=>window.firstGraphMenu),true)
  assert.equal(await button('pick').count(),2)
  assert.match(await panel.innerText(),/到期[\s\S]*新卡/)
  assert.match(await panel.innerText(),/记得率 62%/)
  assert.match(await panel.innerText(),/L1 接入/)
  assert.ok((await panel.textContent()).includes(raw))
  assert.equal(await panel.locator('img').count(),0)
  assert.ok((await panel.innerText()).includes('原文资料'+raw))
  // A point not due for review may receive a new angle but cannot be graded.
  await page.locator('#kg2 .gn[data-id="alpha2"]').dispatchEvent('contextmenu')
  await page.locator('.g2ctx [data-do="review"]').click()
  await panel.getByText(/不在当前复习队列/).waitFor()
  assert.equal(await panel.locator('h2').innerText(),'顺序')
  assert.equal(await button('rate').count(),0)
  assert.equal(await button('connect').count(),1)
  await note.fill('临时记录')
  await button('pick').nth(1).click()
  assert.equal(await panel.locator('h2').innerText(),'扫描')
  assert.equal(await note.inputValue(),'')
  await button('pick').first().click()
  assert.equal(writes.length,0)
  fail=409
  assert.equal(await button('withdraw').count(),3) // ask_batch from settings, four eligible
  await button('withdraw').first().click()
  await panel.locator('[role=alert]').waitFor()
  assert.equal(writes.length,1)
  assert.ok(!(await panel.innerText()).includes('private-error'))
  await button('verify').first().click()
  await panel.getByText('已核实联系',{exact:true}).waitFor()
  assert.equal(await panel.locator('[data-due-link="l1"]').count(),0)
  // Typing exactly the same reason is not the same as accepting a proposal.
  fail=409
  await panel.locator('[data-due-to]').selectOption('alpha1')
  await note.fill(suggestion.reason)
  await button('connect').click()
  await panel.locator('[role=alert]').waitFor()
  assert.equal(await note.inputValue(),suggestion.reason)
  await button('suggest').click()
  assert.equal(await note.inputValue(),suggestion.reason)
  assert.equal(writes.length,3)
  await button('connect').click()
  await button('suggest').waitFor({state:'detached'})
  await panel.locator('[data-due-to]').selectOption('alpha2')
  await note.fill('复习时新建的联系')
  await button('angle').filter({hasText:'因果'}).click()
  assert.equal(await note.inputValue(),'复习时新建的联系')
  await button('connect').click()
  await panel.getByText('已添加联系',{exact:true}).waitFor()
  await page.waitForFunction(()=>document.querySelector('[data-due-note]')?.value==='')
  assert.deepEqual(writes,[
    ['links/l1/verify',{correct:false,version:5}],
    ['links/l1/verify',{correct:true,version:5}],
    ['links',{src:'alpha0',dst:'alpha1',note:suggestion.reason,type:'con'}],
    ['links/decide',{items:[{id:'s1',action:'accept',type:'con'}]}],
    ['links',{src:'alpha0',dst:'alpha2',note:'复习时新建的联系',type:'cause'}],
  ])
  fail=503
  await grade(2).click()
  await panel.locator('[role=alert]').waitFor()
  assert.equal(writes.length,6)
  assert.equal(await button('rate').count(),4)
  const rate=hold('review/alpha0')
  await grade(3).click()
  await rate.request
  assert.ok(await grade(4).isDisabled())
  await grade(3).dispatchEvent('click')
  rate.release()
  await rate.response
  await button('next').waitFor()
  assert.match(await panel.innerText(),/已复习 4 次.*4.21 天/)
  assert.deepEqual(writes.slice(5),[['review/alpha0',{rating:2,expected_reps:3}],['review/alpha0',{rating:3,expected_reps:3}]])
  await button('next').click()
  await panel.getByText('扫描',{exact:true}).first().waitFor()
  const late=hold('review/alpha1')
  await grade(1).click()
  await late.request
  await open('beta')
  late.release()
  await late.response
  assert.equal(await panel.locator('h2').innerText(),'缓存')
  await open('empty')
  await panel.getByText(/暂无待复习/).waitFor()
  assert.equal(await button('rate').count(),0)
  await open('alpha')
  await panel.getByText(/暂无待复习/).waitFor()
  assert.equal(await button('rate').count(),0)
  assert.deepEqual(writes[7],['review/alpha1',{rating:1,expected_reps:0}])
  await open('beta')
  fail=409
  await grade(4).click()
  await panel.getByText(/内容已变化/).waitFor()
  assert.deepEqual(writes[8],['review/beta0',{rating:4,expected_reps:0}])
  assert.equal(await button('rate').count(),4)
  session.user_id='another-account'
  const reloaded=page.waitForEvent('framenavigated',frame=>frame===page.mainFrame())
  await grade(4).click()
  await reloaded
  assert.equal(writes.length,9)
  assert.deepEqual(errors,[])
  assert.deepEqual(outside,[])
  console.log('Learning review queue, explicit ratings, link decisions, late responses and owner checks passed')
} finally {await browser.close()}
