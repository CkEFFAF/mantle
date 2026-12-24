// Ids and code names in what bots say are shown as the bot, device, chat or tool they stand for. Offline (0015 §5.4).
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
const unknown='0badc0de-0000-4000-8000-000000000999', device=id(70)
const text=['`bots.handoff` 只在本聊天内生效。','我查到实验员是存在的（id `'+bots[1].id+'`），设备编号：'+device+'，群聊 '+id(31)+'，slug `research-partner`。',
  '不认识的 `'+unknown+'` 保持原样，工作面 '+prefix+'daily/project:hub 也认得。','','```','curl /v1/bots/'+bots[1].id,'```','命令 `mantle run '+bots[1].id+'` 不动，词 mine 不动。'].join('\n\n').replace('```\n\ncurl','```\ncurl').replace('\n\n```\n\n命令','\n```\n\n命令')
const say=(n,author,content,task)=>({id:id(n),author_kind:author?'bot':'user',author_id:author?.id??owner,content,status:'complete',task_id:task,created_at:at})
const chat=[say(101,bots[0],[{type:'text',text}],id(201))]
const fixtures={'/v1/auth/session':{user_id:owner,csrf_token:'fixture'},'/v1/me':{username:'fixture'},'/v1/bots':bots,
  '/v1/daily/calendar':{events:[],marks:[]},'/v1/duties':{},'/v1/scopes':{items:[],next_cursor:null},
  '/v1/workspaces':spaces,'/v1/workspaces/bootstrap':spaces,'/v1/notifications':{items:[],next_cursor:null,unread_count:0},'/v1/notifications/tasks':[],
  '/v1/devices':{items:[{id:device,name:'GPU <b>服务器</b>',status:'online'}]}}
const origin='https://mantle.invalid'
const files=new Map([['/','index.html'],...['boot.js','app.js','app.css','notices.js','desk.js','desk.css','chat-activity.js','desk-windows.js','marks.js','chat-asks.js','chat-markdown.js','group-chat.js','group-chat.css'].map(f=>['/studio/'+f,f])])
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true}), errors=[], asked=[]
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
    asked.push(path)
    if (path==='/v1/conversations/'+id(30)+'/messages') return route.fulfill({json:chat})
    return route.fulfill({json:fixtures[path]??[]})
  })
  await page.goto(origin+'/',{waitUntil:'networkidle'})
  return page
}
try {
  const page=await open({width:1500,height:920}), msg=page.locator(`#abody [data-m="${id(101)}"]`)
  await msg.locator('.dvt').waitFor()
  const chips=await msg.locator('.idn,.dvt').evaluateAll(all=>all.map(e=>[e.innerText.trim(),e.title,!!e.querySelector('svg')]))
  if (process.env.SHOT) await page.screenshot({path:process.env.SHOT+'-names.png'})
  assert.deepEqual(chips,[['交接给其他 Bot','bots.handoff',true],['实验员',bots[1].id,true],['GPU <b>服务器</b>',device,true],['学习群聊',id(31),true],
    ['研究伙伴','research-partner',true],['日常',prefix+'daily/project:hub',true]])
  const said=await msg.innerText()
  assert.match(said,/存在的（\s*实验员\s*），设备\s*GPU/)             // "id" before a name says nothing
  assert.ok(said.includes(unknown) && said.includes('mantle run '+bots[1].id) && said.includes('curl /v1/bots/'+bots[1].id) && said.includes('词 mine'))
  assert.equal(await msg.locator('b',{hasText:/^服务器$/}).count(),0)
  // @name has the face of the bot in titles too; an address or a longer word does not.
  const at=await page.evaluate(async()=>{
    const p=Object.assign(document.createElement('p'),{textContent:'@实验员 跑一下，a@实验员，@实验员x'}); p.dataset.work=p.textContent
    document.body.append(p); await new Promise(done=>setTimeout(done,50))
    const got=[p.querySelectorAll('.atn>.av svg').length,p.textContent]; p.remove(); return got
  })
  assert.deepEqual(at,[1,'@实验员 跑一下，a@实验员，@实验员x'])
  // Drawing the chat again gives the same chips, once each.
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  await page.waitForTimeout(300)
  assert.equal(await msg.locator('.idn,.dvt').count(),6)
  // A bot opens its card like its face does.
  await msg.locator('.idn[data-studio-bot]').first().click()
  await page.waitForTimeout(300)
  assert.ok(asked.some(p=>p.startsWith('/studio/bot-editor.js')))
  assert.deepEqual(errors,[])
  console.log('names ok')
} finally { await browser.close() }
