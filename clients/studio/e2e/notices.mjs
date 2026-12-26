// What a notice says, where it leads and how it is cleared, in the real Studio shell, offline (0015 §5.3).
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { fulfillLearningAsset } from './learning-asset.mjs'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id=n=>n.toString(16).padStart(8,'0')+'-0000-4000-8000-000000000123'
const owner=id(1), prefix='user:'+owner+'/domain:', at='2026-12-22T09:00:00Z'
const bots=[['研究伙伴','research-partner'],['实验员','lab-runner'],['自建助手','mine']].map(([name,slug],i)=>({name,slug,id:id(i+2),status:'active',
  projects:[prefix+'research/project:hub'],runtime:{kind:'native'}}))
const space=(key,num,name)=>({id:id(num),key,title:name,icon:key,scope_id:prefix+key,hub_id:prefix+key+'/project:hub',idx:num,
  hidden:false,version:1,settings:{},group_id:id(num+20),bot_ids:bots.map(b=>b.id),
  bots:bots.map((b,i)=>({bot_id:b.id,primary:true,idx:i,pending:0,running:0,automations:0}))})
const spaces=[space('research',10,'科研'),space('learning',11,'学习'),space('daily',12,'日常')]
const say=(n,author,text,task)=>({id:id(n),author_kind:author?'bot':'user',author_id:author?.id??owner,content:[{type:'text',text}],status:'complete',task_id:task,created_at:at})
const chats={[id(30)]:[say(100,null,'先看看 v3',null),say(101,bots[0],'眼前的结果',id(201))],
  [id(32)]:[...Array.from({length:14},(_,i)=>say(400+i,null,'第 '+i+' 句\n\n'+'字'.repeat(300),null)),say(102,bots[1],'## 结果\n\nv3 复现出 **26.4**，比基线高 2.4。\n\n下一步补 seed。',id(202)),say(104,bots[2],'要用哪份数据？',id(204)),
    ...Array.from({length:8},(_,i)=>say(420+i,null,'后来第 '+i+' 句\n\n'+'字'.repeat(300),null))]}
const notice=(n,kind,title,bot,task,extra={})=>({id:id(n),kind,title,body:null,source:{task_id:id(task),bot_id:bot.id},created_at:at,updated_at:at,read_at:null,delivered:{in_app:true},...extra})
let rows=[notice(301,'task.done','Task completed',bots[0],201),notice(302,'task.done','Task completed',bots[1],202),
  notice(303,'task.done','Task completed',bots[2],203),notice(304,'task.waiting','Task needs attention',bots[2],204),
  notice(305,'task.failed','Task failed',bots[0],205),
  {...notice(306,'trigger.disabled','Trigger disabled after five failures',bots[0],206),source:{}}]
const about=(n,title,chat,message,text,extra={})=>({notice_id:id(n),title,scope_id:prefix+'daily',conversation_id:chat,conversation_title:null,waiting_reason:null,message_id:message,text,...extra})
const tasks=[about(301,'眼前的事',id(30),id(101),'眼前的结果',{scope_id:prefix+'research'}),
  about(302,'复现 v3 <img src=x>',id(32),id(102),'## 结果\n\nv3 复现出 **26.4**，比基线高 2.4。\n\n下一步补 seed。'),
  about(304,'整理数据',id(32),id(104),'要用哪份数据？'),
  about(305,'抓取论文',null,null,null,{conversation_title:'已归档的对话'})]
const approvals=[{id:id(500),bot_id:bots[0].id,task_id:id(210),op:'shell.exec',op_class:'shell',path:'/work',created_at:at,summary:'May 研究伙伴 run `python train.py --seed 1` in /work on gpu?'}]
let failKit=true, denyRead=false, failChat=false, failPending=false, failSend=false, rosterGate
const posts=[]
const reads=[], errors=[]
const fixtures={'/v1/auth/session':{user_id:owner,csrf_token:'fixture'},'/v1/me':{username:'fixture'},'/v1/bots':bots,
  '/v1/daily/calendar':{events:[],marks:[]},'/v1/duties':{},'/v1/scopes':{items:[],next_cursor:null},
  '/v1/workspaces':spaces,'/v1/workspaces/bootstrap':spaces,
  '/v1/tasks':[{id:id(210),bot_id:bots[0].id,scope_id:prefix+'research',title:'读论文',status:'running'},
    {id:id(204),bot_id:bots[2].id,scope_id:prefix+'daily',title:'整理数据',status:'waiting',waiting_on:'user'}]}
const origin='https://mantle.invalid'
const files=new Map([['/','index.html'],...['boot.js','app.js','app.css','notices.js','desk.js','desk.css','chat-activity.js','marks.js','desk-windows.js','chat-asks.js','chat-files.js','chat-own.js','chat-markdown.js','group-chat.js','group-chat.css'].map(f=>['/studio/'+f,f])])
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const context=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1500,height:920},colorScheme:process.env.DARK?'dark':'light'})
  const page=await context.newPage()
  page.setDefaultTimeout(6000)
  await page.addInitScript(()=>{window.WebSocket=class {send(){} close(){}}})
  page.on('pageerror',err=>errors.push(err.message))
  await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url()),path=url.pathname
    if (url.origin!==origin) return route.abort()
    if (path==='/studio/notices.js' && failKit) return route.fulfill({status:503,body:''})
    const asset=fulfillLearningAsset(route)
    if (asset) return asset
    if (files.has(path)) return route.fulfill({body:readFileSync(new URL('../dist/'+files.get(path),import.meta.url)),
      headers:path==='/'?{'content-security-policy':"script-src 'self'"}:{},
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('.css')?'text/css':'application/javascript'})
    if (failPending && ['/v1/approvals','/v1/notifications'].includes(path)) return route.fulfill({status:503,json:{error:{code:'retry'}}})
    if (path==='/v1/workspaces' && rosterGate) await rosterGate
    if (path==='/v1/tasks') {
      const latest=Array.from({length:201},(_,i)=>({id:id(3000-i),status:'done'}))
      const queued=Array.from({length:201},(_,i)=>({id:id(2000-i),status:'queued',created_at:at,bot_id:bots[1].id,title:'排队中'}))
      const all=[...latest,...queued,...fixtures[path]].filter(t=>url.searchParams.get('active_only')!=='true' || t.status!=='done')
      const cursor=url.searchParams.get('cursor')
      const start=cursor ? all.findIndex(t=>t.created_at+'_'+t.id===cursor)+1 : 0
      if (cursor) assert.ok(start>0)
      return route.fulfill({json:all.slice(start,start+Number(url.searchParams.get('limit')||50))})
    }
    if (path==='/v1/approvals') return route.fulfill({json:approvals})
    if (path in fixtures) return route.fulfill({json:fixtures[path]})
    if (path==='/v1/notifications') return route.fulfill({json:{items:rows,next_cursor:null,unread_count:rows.length}})
    if (path==='/v1/notifications/tasks') return route.fulfill({json:tasks})
    if (path==='/v1/notifications/read') {
      if (denyRead) return route.fulfill({status:503,json:{error:{code:'retry'}}})
      const {ids}=req.postDataJSON(); reads.push(ids); rows=rows.filter(n=>!ids.includes(n.id))
      return route.fulfill({status:204})
    }
    const chat=/^\/v1\/conversations\/([^/]+)\/messages$/.exec(path)
    if (chat) {
      if (req.method()==='POST') {
        posts.push([chat[1],req.postDataJSON()])
        return failSend ? route.fulfill({status:503,json:{error:{code:'retry'}}}) : route.fulfill({json:{id:id(700)}})
      }
      if (failChat) return route.fulfill({status:503,json:{error:{code:'retry'}}})
      const before=url.searchParams.get('before'), limit=Number(url.searchParams.get('limit')||50)
      return route.fulfill({json:(chats[chat[1]]||[]).filter(m=>!before||m.id<before).slice(-limit)})
    }
    return route.fulfill({json:[]})
  })
  const pulse=()=>page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  await page.goto(origin+'/',{waitUntil:'networkidle'})
  // The part that words them did not load: nothing is lost or marked read, and the next look tries again.
  assert.deepEqual(reads,[])
  // A panel in full screen covers the chat: what finished there stays unread.
  await page.waitForFunction(()=>document.querySelector('#asst .msg'))
  await page.locator('[data-act="fsOn"]').first().click()
  await page.locator('.fsph').first().waitFor({state:'attached'})
  failKit=false
  for (let i=0;i<6;i++) { await pulse(); await page.waitForTimeout(150) }
  assert.deepEqual(reads,[])
  await page.keyboard.press('Escape')
  await page.locator('.fsph').first().waitFor({state:'detached'})
  // Finished in the chat on the screen: read already.
  for (let i=0;i<20&&!reads.length;i++) { await pulse(); await page.waitForTimeout(150) }
  assert.deepEqual(reads,[[id(301)]])

  // Bots have drawn faces, and the list shows who is at work and who waits for you.
  const side=bot=>page.locator('#side [data-studio-bot="b'+bot.id.replaceAll('-','')+'"]').first()
  for (const bot of bots) assert.equal(await side(bot).locator('svg.fc .ey').count(),1)
  assert.deepEqual(await Promise.all(bots.map(b=>side(b).evaluate(e=>['run','wait'].filter(c=>e.classList.contains(c)).join()))),['run','','wait'])

  await page.locator('#asst [data-act="atab"][data-t="pending"],#asst [data-act="openPending"]').first().click()
  const list=page.locator('#asst .abody'), row=n=>list.locator(`.item[data-id="n:${id(n)}"]`)
  await row(302).waitFor()
  if (process.env.SHOT) await page.screenshot({path:process.env.SHOT+'-list.png'})
  // The headline is the result; below it the task, the chat and the time.
  assert.equal(await row(302).locator('b').innerText(),'v3 复现出 26.4，比基线高 2.4')
  assert.match(await row(302).locator('small').innerText(),/^复现 v3 <img src=x> · .+$/)
  assert.match(await row(302).locator('time').innerText(),/^[\d:/]+$/)
  // Without details it still says it in the reader's language.
  assert.match(await row(303).innerText(),/有一个任务完成了/)
  assert.equal(await list.locator('img').count(),0)
  assert.doesNotMatch(await list.innerText(),/Task|Trigger|undefined|\*\*|##/)
  // What needs an answer comes first, with a button that leads there.
  const card=text=>list.locator('.needs .item',{hasText:text})
  // A request for permission: the action is the headline, the command stands apart, and nothing is in the server's English.
  assert.ok(await list.locator('.nlist').evaluateAll(all=>all.every(e=>e.scrollWidth<=e.clientWidth)))
  const wants=card('执行命令')
  await wants.waitFor()
  assert.equal(await wants.locator('b').innerText(),'想在「gpu」的 /work 执行命令')
  assert.equal(await wants.locator('code').innerText(),'python train.py --seed 1')
  assert.match(await wants.innerText(),/研究伙伴\s*等你批准[\s\S]*任务：读论文\s*允许一次\s*拒绝/)
  assert.match(await card('整理数据').innerText(),/等你处理[\s\S]*要用哪份数据？[\s\S]*去处理[\s\S]*知道了/)
  const failed=await card('抓取论文').innerText()
  assert.match(failed,/没有完成[\s\S]*已归档的对话/); assert.doesNotMatch(failed,/看对话/)
  // A row is a jump: the chat opens at the message and the notice is read.
  await row(302).click()
  const target=page.locator(`#abody [data-m="${id(102)}"]`)
  await target.waitFor()
  await page.waitForFunction(m=>{const r=document.querySelector(`#abody [data-m="${m}"]`)?.getBoundingClientRect();return r&&r.top>0&&r.bottom<innerHeight},id(102))
  assert.deepEqual(reads.at(-1),[id(302)])
  assert.match(await page.evaluate(()=>document.querySelector('#asst').innerText),/v3 复现出/)
  if (process.env.SHOT) await page.screenshot({path:process.env.SHOT+'-jump.png'})
  // Clearing the finished ones leaves what needs an answer; a failure keeps the list.
  await page.locator('#asst [data-act="atab"][data-t="pending"],#asst [data-act="openPending"]').first().click()
  denyRead=true
  await list.locator('[data-act=readAll]').click()
  await page.getByText('没处理成功，请稍后重试').waitFor()
  assert.equal(await row(303).count(),1)
  denyRead=false
  await list.locator('[data-act=readAll]').click()
  await row(303).waitFor({state:'detached'})
  assert.deepEqual(reads.at(-1),[id(303)])
  assert.equal(await list.locator('.needs .item').count(),3)
  const top=page.locator('#top [data-win=pending] b'), badge=page.locator('#asst [data-t=pending] .badge')
  assert.equal(await top.innerText(),await badge.innerText())
  assert.equal(await top.innerText(),'4')

  // A failed conversation cannot acknowledge the result. Only a successful retry can.
  rows=[notice(301,'task.done','Task completed',bots[0],201)]
  reads.length=0
  failChat=true
  const reload=()=>page.goto(origin+'/',{waitUntil:'networkidle'})
  const tab=name=>page.locator('#asst [data-t='+name+']').click()
  await reload()
  await page.getByText('对话没有加载出来').waitFor()
  assert.deepEqual(reads,[])
  failChat=false
  await page.locator('#abody [data-act=conv]').click()
  await page.locator('#abody [data-m="'+id(101)+'"]').waitFor()
  await page.waitForFunction(()=>document.querySelector('#top [data-win=pending] b')?.textContent==='1')
  // Approvals remain even after the result is read.
  assert.deepEqual(reads,[[id(301)]])

  failPending=true
  await reload()
  await tab('pending')
  assert.doesNotMatch(await list.innerText(),/没有需要你处理的事/)
  failPending=false
  await list.locator('[data-act=retryPending]').click()
  await wants.waitFor()

  // A collaborator retracts an earlier message while the reader is in another group.
  const custom=id(35)
  fixtures['/v1/conversations']=[{id:custom,kind:'group',scope_id:spaces[0].hub_id,title:'读书群',bot_ids:spaces[0].bot_ids,people:1}]
  chats[id(30)]=Array.from({length:50},(_,i)=>({...say(100+i,null,'History '+i,null),author_name:'合作者',author_id:id(1500)}))
  await reload()
  await page.locator('#abody [data-chat=older]').click()
  const earlier=page.locator('#abody [data-m="'+id(103)+'"]')
  await earlier.waitFor()
  Object.assign(chats[id(30)][3],{status:'redacted',content:[]})
  const select=key=>page.locator('#side [data-act=conv][data-id="'+key+'"]').first().click()
  const other=()=>select('r'+custom.replaceAll('-',''))
  await other()
  await select('g')
  await page.locator('#abody .cvgone').waitFor()
  assert.equal(await earlier.count(),0)

  // Capture the original files before awaiting the roster. A failed send keeps them for retry.
  const input=page.locator('#ask'), send=()=>page.locator('#composer .send').click()
  const file=name=>page.locator('#askExtras').getByText(name+'.txt',{exact:true})
  async function attach(name) {
    const chooser=page.waitForEvent('filechooser')
    await page.locator('#composer [data-icon=clip]').click()
    await (await chooser).setFiles({name:name+'.txt',mimeType:'text/plain',buffer:Buffer.from(name)})
    await file(name).waitFor()
    await input.fill(name)
  }
  const switchTo=key=>page.locator('#side .ws[data-ws='+key+']').click()
  await switchTo('daily')
  await attach('daily')
  await switchTo('research')
  await attach('research')
  let release
  rosterGate=new Promise(resolve=>release=resolve)
  const checking=page.waitForRequest(req=>new URL(req.url()).pathname==='/v1/workspaces')
  await send()
  await checking
  await switchTo('daily')
  await file('daily').waitFor()
  const sent=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/messages'))
  release()
  await sent
  const payload=name=>({content:[{type:'text',text:name},{type:'code',language:name+'.txt',text:name}]})
  assert.deepEqual(posts,[[id(30),payload('research')]])
  assert.equal(await input.inputValue(),'daily')
  await file('daily').waitFor()
  await switchTo('research')
  await file('research').waitFor({state:'detached'})
  await other()
  await attach('private')
  failSend=true
  await send()
  await page.getByText('消息未发送，请检查工作面后重试').waitFor()
  await file('private').waitFor()
  failSend=false
  await send()
  await file('private').waitFor({state:'detached'})
  assert.deepEqual(posts.slice(1),Array(2).fill([custom,payload('private')]))
  assert.deepEqual(errors,[])
  console.log('notices ok')
} finally { await browser.close() }
