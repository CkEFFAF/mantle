// A task that waits for an answer is not counted as running, and one click leads to its question. Offline (0015 §5.3).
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
const reason='这里没有实验员，怎么办？\n- 去群聊里试\n- 先不测了', ask={type:'choice',question_id:'question',prompt:'这里没有实验员，怎么办？',answered:null,options:[{id:'o1',label:'去群聊里试'},{id:'o2',label:'先不测了'}]}
const say=(n,author,content,task)=>({id:id(n),author_kind:author?'bot':'user',author_id:author?.id??owner,content,status:'complete',task_id:task,created_at:at})
const long=n=>say(n,null,[{type:'text',text:'旧消息 '+n+'\n\n'+'字'.repeat(300)}],null)
const chat=[...Array.from({length:8},(_,i)=>long(400+i)),say(420,bots[1],[ask],id(204))]
const report={percent:33,now:'改写正文',next:null,due:new Date(Date.now()+12*6e4-5e3).toISOString(),at:new Date().toISOString(),steps:[['核对数据','done'],['改写正文','doing'],['重新提交','todo']].map(([title,state])=>({title,state}))}
const returned='退回草稿「3DSSG 数据集先验（实测版）」，请按下面的意见修改，改好后重新提交整份草稿：'
const task=(n,bot,title,extra)=>({id:id(n),bot_id:bot.id,scope_id:prefix+'research',conversation_id:null,title,progress:{},created_at:new Date(Date.now()-754e3).toISOString(),...extra})
const fixtures={'/v1/auth/session':{user_id:owner,csrf_token:'fixture'},'/v1/me':{username:'fixture'},'/v1/bots':bots,
  '/v1/daily/calendar':{events:[],marks:[]},'/v1/duties':{},'/v1/scopes':{items:[],next_cursor:null},
  '/v1/workspaces':spaces,'/v1/workspaces/bootstrap':spaces,'/v1/notifications':{items:[],next_cursor:null,unread_count:0},'/v1/notifications/tasks':[],
  '/v1/conversations':[{id:id(50),kind:'direct',bot_ids:[bots[1].id],scope_id:null,title:null,archived_at:null,updated_at:at,created_at:at}],
  '/v1/tasks':[task(210,bots[0],'读论文',{status:'running',conversation_id:id(30)}),
    task(211,bots[0],returned,{status:'running',conversation_id:id(30),progress:{},report}),
    task(204,bots[1],'测试 <img src=x>',{status:'waiting',waiting_on:'user',waiting_reason:reason,conversation_id:id(50)}),
    task(205,bots[2],'已归档的事',{status:'waiting',waiting_on:'user',waiting_reason:'选哪个？',conversation_id:id(99)}),
    task(207,bots[2],'我停掉的',{status:'waiting',waiting_on:'user',waiting_reason:'已停止。停下前做完了：读文件。已经完成的改动不会撤销，发消息可以接着做。',conversation_id:id(50)}),
    task(206,bots[2],'等设备',{status:'waiting',waiting_on:'device',waiting_reason:null})]}
const origin='https://mantle.invalid'
const files=new Map([['/','index.html'],...['boot.js','app.js','app.css','notices.js','desk.js','desk.css','chat-activity.js','marks.js','desk-windows.js','chat-asks.js','chat-markdown.js','group-chat.js','group-chat.css'].map(f=>['/studio/'+f,f])])
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true}), errors=[], posts=[]
async function open(viewport) {
  const page=await (await browser.newContext({offline:true,serviceWorkers:'block',viewport})).newPage()
  page.setDefaultTimeout(6000)
  await page.addInitScript(()=>{window.WebSocket=class {send(){} close(){}}})
  page.on('pageerror',err=>errors.push(err.message))
  await page.route('**/*',route=>{
    const req=route.request(),{origin:from,pathname:path}=new URL(req.url())
    if (from!==origin) return route.abort()
    const asset=fulfillLearningAsset(route)
    if (asset) return asset
    if (files.has(path)) return route.fulfill({body:readFileSync(new URL('../dist/'+files.get(path),import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('.css')?'text/css':'application/javascript'})
    if (req.method()==='POST') posts.push([path,req.postDataJSON()])
    if (path==='/v1/conversations/'+id(50)+'/messages') return route.fulfill({json:chat})
    return route.fulfill({json:fixtures[path]??[]})
  })
  await page.goto(origin+'/',{waitUntil:'networkidle'})
  return page
}
async function answer(page,sent=['/v1/messages/'+id(420)+'/choose',{option_id:'o2'}]) {
  // The question is on the screen and its answers are ready to tap.
  await page.waitForFunction(m=>{const r=document.querySelector(`#abody [data-m="${m}"]`)?.getBoundingClientRect();const box=document.querySelector('#abody').getBoundingClientRect();return r&&r.top>=box.top&&r.bottom<=box.bottom+1},id(420))
  const option=page.locator('#askTray').getByRole('button',{name:'先不测了'})
  await option.waitFor(); await option.click()
  if (process.env.SHOT) await page.screenshot({path:process.env.SHOT+'-answer.png'})
  await page.waitForTimeout(200)
  assert.deepEqual(posts.pop(),sent)
}
try {
  const page=await open({width:1500,height:920})
  // Two wait for the owner; those at work and the one waiting for a device count as running.
  const chip=page.locator('#top [data-win="tasks"]')
  assert.deepEqual((await chip.allInnerTexts()).map(t=>t.replace(/\s+/g,' ').trim()),['等你回答 2','进行中 3'])
  await chip.first().click()
  const win=page.locator('.dwin,[role=dialog]').filter({hasText:'等你处理'}).first()
  await win.waitFor()
  // It opens under the button that was clicked, also as the very first window.
  const [from,to]=await Promise.all([chip.first().boundingBox(),win.boundingBox()])
  assert.ok(Math.abs(to.x-from.x)<60&&to.y>from.y,JSON.stringify([from,to]))
  if (process.env.SHOT) { await page.waitForTimeout(500); await win.screenshot({path:process.env.SHOT+'-window.png'}) }
  assert.match(await win.innerText(),/等你处理\s*2[\s\S]*实验员 · 科研\s*等你回答\s*[\d:/]+\s*测试 <img src=x>\s*这里没有实验员，怎么办？\s*去回答[\s\S]*进行中\s*3[\s\S]*运行中\s*12 分[\s\S]*读论文/)
  // Every task with a chat leads there; the one without stays plain. The state is beside the name, never squeezed by the title.
  assert.equal(await win.locator('[data-task-go]').count(),4)
  assert.equal(await win.locator('.item').count(),5)
  const back=win.locator(`[data-task-go="${id(211)}"]`)
  assert.equal(await back.locator('b').innerText(),'退回草稿「3DSSG 数据集先验（实测版）」')
  assert.equal(await back.locator('b').getAttribute('title'),returned)
  assert.match(await back.innerText(),/运行中[\s\S]*第 2\/3 步 · 改写正文\s*约 12 分钟后完成/)
  for (const card of await win.locator('.item').all()) {
    const [box,name,state]=await Promise.all([card.boundingBox(),card.locator('b').boundingBox(),card.locator('.npill').boundingBox()])
    assert.ok(state.y+state.height<=name.y+1&&state.x+state.width<=box.x+box.width&&name.width>box.width*.7,JSON.stringify([box,name,state]))
  }
  // An archived chat says so instead of doing nothing.
  await win.locator(`[data-task-go="${id(205)}"]`).click()
  await page.getByText('这个对话不在列表里，可能已归档').waitFor()
  await win.locator(`[data-task-go="${id(204)}"]`).click()
  if (process.env.SHOT) { await page.waitForTimeout(600); await page.screenshot({path:process.env.SHOT+'-jump.png'}) }
  await answer(page)
  assert.equal(await win.count(),0)   // it would cover the chat

  const phone=await open({width:390,height:844})
  await phone.locator('[data-ph-tab="watch"]').click()
  if (process.env.SHOT) await phone.screenshot({path:process.env.SHOT+'-phone.png'})
  await phone.locator(`#phpage [data-task-go="${id(204)}"]`).click()
  await answer(phone)

  // A question from before the buttons is a notice with the options as lines: they become buttons, and the answer is a reply.
  chat[8].content=[{type:'notice',level:'info',text:reason}]
  const old=await open({width:1500,height:920})
  await old.locator('#top [data-win="tasks"]').first().click()
  await old.locator(`.fwin [data-task-go="${id(204)}"]`).click()
  await old.locator('#askTray').getByRole('button',{name:'去群聊里试'}).waitFor()
  assert.equal(await old.locator('#askTray .cvqp').innerText(),'这里没有实验员，怎么办？')
  if (process.env.SHOT) { await old.waitForTimeout(400); await old.screenshot({path:process.env.SHOT+'-old.png'}) }
  await answer(old,['/v1/conversations/'+id(50)+'/messages',{content:[{type:'text',text:'先不测了'}],reply_to:id(420)}])
  await old.waitForFunction(()=>document.querySelector('#askTray').hidden)

  // Without options there is still a place to answer; a list in ordinary words is not taken for options.
  chat[8].content=[{type:'text',text:'用哪份数据？\n- v3 的\n- v4 的'}]
  const words=await open({width:1500,height:920})
  await words.locator('#top [data-win="tasks"]').first().click()
  await words.locator(`.fwin [data-task-go="${id(204)}"]`).click()
  const tray=words.locator('#askTray')
  await tray.getByText('用哪份数据？').waitFor()
  assert.deepEqual(await tray.locator('.cvop button').allInnerTexts(),['自己写…','跳过'])
  await tray.getByRole('button',{name:'自己写…'}).click()
  await words.locator('#askExtras',{hasText:'回复 实验员'}).waitFor()
  assert.deepEqual(errors,[])
  console.log('waiting task ok')
} finally { await browser.close() }
