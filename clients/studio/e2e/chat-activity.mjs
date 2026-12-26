// Wake markers, private talk between bots and the @ picker in the real Studio shell, offline.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fulfillLearningAsset } from './learning-asset.mjs'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id=n=>n.toString(16).padStart(8,'0')+'-0000-4000-8000-000000000123'
const owner=id(1), prefix='user:'+owner+'/domain:'
const bots=[['研究伙伴','partner'],['实验员','runner']].map(([name,slug],i)=>({name,slug,id:id(i+2),status:'active',
  projects:[prefix+'research/project:hub'],runtime:{kind:'native'}}))
const space=(key,num,ids)=>({id:id(num),key,title:key,icon:key,scope_id:prefix+key,hub_id:prefix+key+'/project:hub',idx:num,
  hidden:false,version:1,settings:{},group_id:ids.length?id(num+20):null,bot_ids:ids,
  bots:ids.map((bot_id,i)=>({bot_id,primary:true,idx:i,pending:0,running:0,automations:0}))})
const spaces=[space('research',10,bots.map(b=>b.id)),space('learning',11,[]),space('daily',12,[])]
const at=m=>`2026-12-22T09:${String(m).padStart(2,'0')}:00Z`
const say=(n,m,author,text,task=null,extra={})=>({id:id(n),author_kind:author?'bot':'user',author_id:author?.id??owner,
  content:[{type:'text',text}],status:'complete',task_id:task,created_at:at(m),...extra})
const messages=[
  say(100,1,null,'先看看 v3'),
  say(101,3,null,'【实验结果自动回报】机器写的提示',id(201)),
  say(102,4,bots[1],'v3 提升来自尾部谓词',id(201)),
  say(103,6,bots[1],'复现结果 26.4 <img src=x>',id(202)),
  say(106,6,bots[0],'再补一个 seed：26.1',id(205)),
  say(104,8,bots[0],'汇总：v3 可以进基线',id(203)),
  say(105,9,null,'',id(204),{author_kind:'system',author_id:null,content:[{type:'notice',kind:'wake',level:'info',text:'任务已唤醒'}]}),
]
const act=(n,m,kind,bot,title,detail,extra={})=>({task_id:id(n),kind,bot_id:bot.id,from_bot_id:null,message_id:null,title,detail,
  status:'done',waiting_on:null,created_at:at(m),updated_at:at(m),...extra})
const activity=[
  act(204,9,'schedule',bots[0],'每日晨报','汇总昨晚的运行',{status:'waiting',waiting_on:'approval'}),
  act(203,7,'handoff_reply',bots[0],'实验员 交回','结果'),
  act(205,6,'handoff',bots[0],'确认 seed','请确认 seed 4',{from_bot_id:bots[1].id}),
  act(202,5,'handoff',bots[1],'复现 v3','复现 v3，三个 seed\n\n附件原文（用 handoff.read 读取）：\n- 《方案》（9 字）· '+id(777),{from_bot_id:bots[0].id}),
  act(201,3,'event',bots[1],'分析实验结果 edge/v3','运行 12 已结束',{message_id:id(101)}),
]
const mem=(n,m,extra)=>({id:id(n),memory_id:id(n+50),operation:'add',source:'ep1',bot_id:null,by_bot_id:null,personal:false,kind:'fact',tier:'observed',importance:.5,status:'active',undone:false,created_at:at(m),...extra})
const memories=[mem(301,11,{bot_id:bots[1].id,kind:'procedure',tier:'confirmed'}),mem(302,11,{})]
const stored=new Map([[id(351),{id:id(351),content:'先跑小样本 <img src=x>',kind:'procedure',tier:'confirmed',status:'active',sensitivity:'normal',version:1,lineage:[{id:id(301)}]}],
  [id(352),{id:id(352),content:'v3 复现 26.4',kind:'fact',tier:'observed',status:'active',sensitivity:'normal',version:1,lineage:[{id:id(302),evidence:[{message_id:id(103),at:at(6),trust:'internal'}]}]}]])
const memoryCalls=[]
const fixtures={'/v1/auth/session':{user_id:owner,csrf_token:'fixture'},'/v1/me':{username:'fixture'},'/v1/bots':bots,
  '/v1/notifications':{items:[]},'/v1/daily/calendar':{events:[],marks:[]},'/v1/duties':{},'/v1/scopes':{items:[],next_cursor:null},
  '/v1/workspaces':spaces,'/v1/workspaces/bootstrap':spaces}
const origin='https://mantle.invalid'
const files=new Map([['/','index.html'],...['boot.js','app.js','app.css','chat-activity.js','desk-windows.js','chat-asks.js','group-chat.js','group-chat.css'].map(f=>['/studio/'+f,f])])
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const context=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1500,height:920}})
  const page=await context.newPage()
  page.setDefaultTimeout(4800)
  await page.addInitScript(()=>{window.WebSocket=class {send(){} close(){}}
    // The 30 s refresh of the open chat, on demand.
    const every=window.setInterval; window.refreshers=[]
    window.setInterval=(f,ms,...a)=>{if(ms===30000)window.refreshers.push(f);return every(f,ms,...a)}})
  const errors=[],sent=[]
  page.on('pageerror',err=>errors.push(err.message))
  await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url()),path=url.pathname
    if (url.origin!==origin) return route.abort()
    const asset=fulfillLearningAsset(route)
    if (asset) return asset
    if (files.has(path)) return route.fulfill({body:readFileSync(new URL('../dist/'+files.get(path),import.meta.url)),
      // The live server's policy: no inline script, and the module's stylesheet must still apply.
      headers:path==='/'?{'content-security-policy':"script-src 'self'"}:{},
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('.css')?'text/css':'application/javascript'})
    if (path in fixtures) return route.fulfill({json:fixtures[path]})
    if (path===`/v1/tasks/${id(202)}/documents`) return route.fulfill({json:[{id:id(777),name:'方案',text:'第一步 <b>跑三个 seed',trust:'internal',created_at:'2026-12-22T00:00:00Z'}]})
    if (path===`/v1/conversations/${id(30)}/activity`) return route.fulfill({json:activity})
    if (path===`/v1/conversations/${id(30)}/memories`) return route.fulfill({json:memories})
    if (path.startsWith('/v1/memory/')) {
      memoryCalls.push(req.method()+' '+path.slice(11))
      const item=stored.get(path.slice(11))
      if (req.method()==='PATCH') { const body=req.postDataJSON(); assert.equal(body.version,item.version)
        Object.assign(item,{content:body.content,version:2,lineage:[{id:id(399)},...item.lineage]}) }
      return item ? route.fulfill({json:item}) : route.fulfill({status:204})
    }
    if (path===`/v1/conversations/${id(30)}/messages`) {
      if (req.method()==='POST') { sent.push(req.postDataJSON().content[0].text); return route.fulfill({json:{},status:201}) }
      return route.fulfill({json:messages})
    }
    return route.fulfill({json:[]})
  })
  await page.goto(origin+'/',{waitUntil:'networkidle'})
  const chat=page.locator('#abody'), mark=n=>chat.locator(`[data-mark="${id(n)}"]`), detail=page.locator('#mdet')
  await mark(201).waitFor()

  // Two bots talking: two small faces, an arrow both ways, a name under each. Nothing else.
  const pair=chat.locator('.mark.pair')
  assert.equal(await pair.count(),1)
  assert.deepEqual(await pair.locator('small').allTextContents(),['研究伙伴','实验员'])
  assert.equal(await pair.locator('.av svg.fc').count(),2)
  assert.equal(await pair.getAttribute('aria-label'),'研究伙伴 与 实验员 私聊 · 确认 seed')
  const seat=await pair.locator('.av').evaluateAll(l=>l.map(e=>[e.offsetWidth,e.offsetHeight]))
  assert.ok(seat.flat().every(n=>n<=24),JSON.stringify(seat))
  assert.ok((await pair.boundingBox()).height<=60)
  assert.equal(await pair.evaluate(e=>getComputedStyle(e).borderTopWidth),'0px')
  assert.equal(await chat.locator('.mark.live').count(),0)
  // A wake-up is told under the name on the reply it brought: an icon, its kind and what it was.
  const why=chat.locator('.msg .wk')
  assert.deepEqual(await why.evaluateAll(l=>l.map(e=>[e.querySelector('i').className,e.querySelector('b').textContent,e.querySelector('span').textContent])),
    [['event','事件唤醒','分析实验结果 edge/v3']])
  assert.match(await chat.locator('.msg',{has:page.locator('.wk')}).innerText(),/^实验员[\s\S]*事件唤醒[\s\S]*尾部谓词/)
  // Without a reply it is a line of its own.
  assert.match(await mark(204).innerText(),/^\s*定时任务\s*每日晨报\s*等你处理\s*$/)
  assert.equal(await mark(204).locator('.wk i.schedule svg').count(),1)
  assert.equal(await mark(201).count(),1)
  assert.deepEqual(await chat.locator('.mark:not(.pair,:has(.wk)) span').allTextContents(),['实验员 更新了记忆','更新了项目记忆'])
  assert.equal(await chat.locator('.mark .mk svg').count(),2)
  for (const box of await chat.locator('.mark:not(.pair)').evaluateAll(l=>l.map(e=>[e.offsetHeight,getComputedStyle(e).borderTopWidth])))
    assert.ok(box[0]<=30&&box[1]==='0px',JSON.stringify(box))
  assert.deepEqual(await chat.locator('.mark em').allTextContents(),['等你处理'])
  assert.equal(await page.getByText('undefined').count(),0)
  assert.deepEqual(await chat.locator('.mine').allTextContents(),['先看看 v3'])
  // The notice about a wake that has its own line is not repeated.
  assert.equal(await chat.locator('.cnote').count(),0)
  assert.match(await chat.locator('.msg').first().innerText(),/实验员[\s\S]*尾部谓词/)
  assert.equal(await chat.getByText('复现结果 26.4').count(),0)
  assert.ok(await chat.getByText('汇总：v3 可以进基线').isVisible())
  if (process.env.SHOT) await page.screenshot({path:process.env.SHOT+'-closed.png'})

  // Clicking goes into the two bots' own conversation, in order, and back out again.
  const talk=mark(202)
  await talk.click()
  assert.equal(await detail.getAttribute('aria-label'),'研究伙伴 与 实验员')
  assert.deepEqual(await detail.locator('.msg b').allTextContents(),['研究伙伴','实验员','实验员','研究伙伴'])
  assert.deepEqual(await detail.locator('.msg p').allTextContents(),
    ['复现 v3，三个 seed','复现结果 26.4 <img src=x>','请确认 seed 4','再补一个 seed：26.1'])
  assert.equal(await detail.locator('img').count(),0)
  // The faces sit in the middle of their tiles.
  for (const off of await detail.locator('.duo .av').evaluateAll(l=>l.map(e=>{const a=e.getBoundingClientRect(),b=e.querySelector('svg').getBoundingClientRect();return Math.abs(a.top+a.height/2-b.top-b.height/2)}))) assert.ok(off<1.5,String(off))
  // The two sides face each other.
  assert.deepEqual(await detail.locator('.talk').evaluateAll(l=>l.map(e=>e.classList.contains('r'))),[false,true,true,false])
  // A window of its own beside the chat: movable, and the chat stays usable.
  const place=()=>detail.evaluate(e=>[e.offsetLeft,e.offsetTop,e.offsetLeft+e.offsetWidth]), was=await place()
  assert.ok(was[2]<=await page.locator('#asst').evaluate(e=>e.getBoundingClientRect().left),JSON.stringify(was))
  assert.equal(await page.locator('#composer').evaluate(e=>e.inert),false)
  const grip=await detail.locator('header b').boundingBox()
  await page.mouse.move(grip.x+20,grip.y+8); await page.mouse.down()
  await page.mouse.move(grip.x-80,grip.y+48,{steps:4}); await page.mouse.up()
  assert.deepEqual((await place()).slice(0,2),[was[0]-100,was[1]+40])
  if (process.env.SHOT) await page.screenshot({path:process.env.SHOT+'-peer.png'})
  // A long text is named here and read in full on demand.
  const paper=detail.locator('[data-doc]')
  assert.match(await paper.innerText(),/方案\s*9 字/)
  assert.doesNotMatch(await detail.innerText(),/handoff\.read|00000777|第一步/)
  await paper.click()
  await detail.locator('.md-doc pre',{hasText:'第一步 <b>跑'}).waitFor()
  assert.equal(await detail.locator('.md-doc b').count(),0)
  assert.equal(await paper.getAttribute('aria-expanded'),'true')
  if (process.env.SHOT) await page.screenshot({path:process.env.SHOT+'-doc.png'})
  await paper.click()
  assert.equal(await detail.locator('.md-doc pre').count(),0)
  // It follows the chat while open.
  messages.push(say(107,10,bots[0],'seed 4 也通过',id(205)))
  await page.evaluate(()=>window.refreshers.forEach(f=>f()))
  await detail.getByText('seed 4 也通过').waitFor()
  await page.keyboard.press('Escape')
  assert.equal(await detail.count(),0)
  assert.equal(await talk.evaluate(e=>e===document.activeElement),true)
  // Leaving the chat closes it.
  await talk.click()
  await page.locator('[data-act=ws][data-ws=daily]:visible').first().click()
  await detail.waitFor({state:'detached'})
  await page.locator('[data-act=ws][data-ws=research]:visible').first().click()

  // Why a bot woke up, and what it did about it.
  await mark(201).click()
  assert.match(await detail.innerText(),/实验员\s+事件唤醒[\s\S]*已完成[\s\S]*运行 12 已结束[\s\S]*尾部谓词/)
  if (process.env.SHOT) await page.screenshot({path:process.env.SHOT+'-wake.png'})
  await detail.locator('[data-mark-back]').click()
  assert.equal(await detail.count(),0)

  // Memory text is read only inside the detail, and can be fixed on the spot.
  assert.deepEqual(memoryCalls,[])
  await mark(301).click()
  const row=detail.locator('.mem')
  await row.getByText('先跑小样本 <img src=x>').waitFor()
  assert.equal(await detail.locator('img').count(),0)
  assert.match(await row.innerText(),/实验员 · 做法/)
  await row.getByText('修改').click()
  await row.locator('textarea').fill('先跑 100 条小样本')
  await row.getByText('保存').click()
  await row.getByText('忘掉').waitFor()
  assert.equal(await row.locator('p').innerText(),'先跑 100 条小样本')
  await page.keyboard.press('Escape')
  if (await detail.count()) await detail.locator('[data-mark-back]').click()
  await mark(302).click()
  await row.getByText('v3 复现 26.4').waitFor()
  assert.match(await row.innerText(),/出自 实验员：复现结果 26.4/)
  if (process.env.SHOT) await page.screenshot({path:process.env.SHOT+'-memory.png'})
  await row.getByText('撤销',{exact:true}).click()
  await row.getByText('已撤销').waitFor()
  assert.ok(memoryCalls.includes('POST lineage/'+id(302)+'/undo'))
  await detail.locator('[data-mark-back]').click()

  // Many at once: the few that matter come first, the rest is folded by kind and read only when opened.
  {
    const batch=[...Array(12)].map((_,i)=>mem(410+i,12,{memory_id:id(510+i),kind:i<2?'decision':'result',tier:i?'tentative':'confirmed',importance:i<2?.9:.5,status:i===11?'archived':'active'}))
    for (const [i,m] of batch.entries()) stored.set(m.memory_id,{id:m.memory_id,content:`Reported in message ${id(103)}: 第 ${i} 条`,kind:m.kind,tier:m.tier,status:m.status,sensitivity:'normal',version:1,lineage:[{id:m.id}]})
    memories.splice(0,2,...batch); memoryCalls.length=0
    await page.evaluate(()=>window.refreshers.forEach(f=>f()))
    await mark(410).or(mark(421)).first().click()
    await row.getByText('第 1 条',{exact:true}).waitFor()
    assert.match(await detail.locator('header').innerText(),/记了 11 条，重点 2 条/)
    assert.equal(memoryCalls.length,2)
    const fold=name=>detail.getByRole('button',{name})
    assert.match(await fold(/结果 9/).innerText(),/待核实，没用上会自动归档/)
    if (process.env.SHOT) await page.screenshot({path:process.env.SHOT+'-memories.png'})
    await fold(/结果 9/).click()
    await row.getByText('第 10 条',{exact:true}).waitFor()
    assert.equal(memoryCalls.length,11)
    assert.ok(await fold(/结果 9/).evaluate(e=>e===document.activeElement&&e.getAttribute('aria-expanded')==='true'))
    await detail.getByRole('button',{name:'多选'}).click()
    const boxes=detail.getByRole('checkbox',{name:'选中这条'})
    assert.equal(await boxes.count(),11)
    await boxes.nth(3).click(); await boxes.nth(4).click()
    await detail.getByText('已选 2 条').waitFor()
    if (process.env.SHOT) await page.screenshot({path:process.env.SHOT+'-memories-pick.png'})
    await detail.getByRole('button',{name:'撤销选中的'}).click()
    await detail.getByText('记了 9 条，重点 2 条').waitFor()
    assert.equal(await row.getByText('已撤销').count(),2)
    await fold(/已归档 1/).click()
    await row.getByText('恢复',{exact:true}).click()
    await detail.getByText('记了 10 条，重点 2 条').waitFor()
    assert.ok(memoryCalls.includes('POST '+id(521)+'/feedback'))
    await page.setViewportSize({width:390,height:800})
    assert.deepEqual(await detail.evaluate(e=>[e.offsetWidth,e.offsetHeight,e.querySelector('.abody').scrollWidth<=e.offsetWidth]),[390,800,true])
    if (process.env.SHOT) await page.screenshot({path:process.env.SHOT+'-memories-phone.png'})
    await page.setViewportSize({width:1500,height:920})
    page.once('dialog',d=>{ assert.match(d.message(),/这 10 条都不要/); void d.accept() })
    await detail.getByRole('button',{name:'这批都不要'}).click()
    await detail.getByText('记了 0 条').waitFor()
    assert.equal(memoryCalls.filter(c=>c.endsWith('/undo')).length,12)
    await detail.locator('[data-mark-back]').click()
  }

  // Picker: filter, keyboard choice, no accidental send.
  const ask=page.locator('#ask'), list=page.locator('#askAt [role=option]')
  await ask.pressSequentially('请@')
  assert.deepEqual(await list.locator('b').allTextContents(),['研究伙伴','实验员','所有人'])
  if (process.env.SHOT) await page.screenshot({path:process.env.SHOT+'-open.png'})
  await ask.press('ArrowDown')
  await ask.press('Enter')
  assert.equal(await ask.inputValue(),'请@实验员 ')
  assert.equal(await list.count(),0)
  assert.equal(sent.length,0)
  await ask.pressSequentially('复查')
  await ask.press('Enter')
  await page.waitForFunction(()=>!document.getElementById('ask').value)
  assert.deepEqual(sent,['请@实验员 复查'])
  await page.waitForLoadState('networkidle')
  await ask.pressSequentially('mR@5')
  assert.equal(await list.count(),0)
  await ask.fill('')
  await ask.pressSequentially('@run')
  await list.first().click()
  assert.equal(await ask.inputValue(),'@实验员 ')
  assert.deepEqual(errors,[])
  console.log('chat activity ok')
} finally { await browser.close() }
