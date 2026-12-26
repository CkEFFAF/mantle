// R-14. Use the packaged Studio unchanged. All HTTP including the first request is intercepted.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n => n.toString(16).padStart(8,'0') + '-0000-4000-8000-000000000000'
const user = id(1), root = 'user:'+user, parent = root+'/domain:research'
const hub = parent+'/project:hub', other = parent+'/project:second'
const at = '2026-12-18T06:40:00Z'
const projects = [hub,other].map((scope,i)=>({
  id:scope, parent_id:parent, owner_id:user, owner_kind:'user',kind:'project',
  status:'active',title:['光谱研究','代数研究'][i],settings:{},created_at:at,updated_at:at,
}))
const files = new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],['/studio/app.css','app.css'],['/studio/desk.js','desk.js'],['/studio/notices.js','notices.js'],['/studio/desk-windows.js','desk-windows.js'],['/studio/desk.css','desk.css']])
const origin = 'https://mantle.invalid'
// Somebody to ask from the small window.
const helper = '00000099-0000-4000-8000-000000000001'
const fixtures = {
  '/v1/bots':[{id:helper,name:'研究伙伴',status:'active',role:'research',version:1,instructions:'',projects:[],runtime:{kind:'native'},model_profiles:{},allowed_devices:[],home_device:null}],
  '/v1/auth/session':{user_id:user,csrf_token:'fixture'},
  '/v1/me':{username:'fixture'},
  '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>{
    const scope_id = root+'/domain:'+key
    return {key,title:key,scope_id,hub_id:scope_id+'/project:hub',bot_ids:key==='research'?[helper]:[],bots:[],group_id:null,created:[]}
  }),
  '/v1/daily/calendar':{events:[],marks:[]},
  '/v1/duties':{},
  '/v1/scopes':{items:projects,next_cursor:null},
}
const notice = (n,firing)=>({id:id(n),created_at:at,updated_at:at,read_at:null,delivered:{in_app:true},
  source:{research_firing_id:id(firing)},kind:'research.notice',title:'unverified-title',body:'private-body'})
const ordinary = {id:id(20),source:{},title:'日程提醒',body:'参加组会',kind:'workflow.notice'}
const initial = [
  ordinary,notice(21,31),notice(22,32),notice(21,31),notice(25,31),
  {...notice(24,34),read_at:at}, {...notice(26,36),delivered:{in_app:false}},
  {...notice(27,37),source:{}},notice(28,38),
]
const action = (n,scope_id,text)=>({firing_id:id(n),scope_id,text,at,rule_id:id(50),run_id:null})
const extra = [
  action(38,'wrong-project','hidden-wrong-project'),action(34,hub,'hidden-read-item'),
  action(36,hub,'hidden-external-only'),action(37,hub,'hidden-unknown'),
  action(39,hub,'hidden-no-inbox'),
]
const detailPath = '/v1/research/auto/notifications'
const actions = scope=>scope===hub
  ? [action(31,hub,'完成：<img src=x>'),action(31,hub,'完成：<img src=x>'),action(31,hub,'可以登记为基线候选'),...extra]
  : [action(32,other,'代数训练已停止'),action(31,hub,'hidden-other-project'),...extra]
function gate() {
  let release
  const promise = new Promise(resolve=>{release=resolve})
  return {promise,release}
}
const old = gate(), ack = gate(), delayedPoll = gate(), firstRequest = gate()
const browser = await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const context = await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1800,height:1060}})
  const page = await context.newPage()
  page.setDefaultTimeout(5000)
  const errors = [], calls = [], reads = [], unexpected = []
  let rows = initial, deny = false, holdPoll = false, polls = 0
  page.on('pageerror',err=>errors.push(err.message))
  await page.route('**/*',async route=>{
    const req = route.request(), url = new URL(req.url()), path = url.pathname
    if (url.origin!==origin) return route.abort()
    if (files.has(path)) return route.fulfill({
      body:readFileSync(new URL('../dist/'+files.get(path),import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('.css')?'text/css':'application/javascript',
    })
    const reply = json=>route.fulfill({json})
    const scope = url.searchParams.get('scope')
    if (path in fixtures) return reply(fixtures[path])
    if (path==='/v1/approvals') return reply([{id:id(60),summary:'设备请求',op:'run'}])
    if (path==='/v1/notifications') {
      const items = rows
      if (url.searchParams.get('view')!=='unread') unexpected.push(path)
      polls++
      if (holdPoll) await delayedPoll.promise
      return reply({items,next_cursor:null,unread_count:items.length})
    }
    if (path===detailPath) {
      calls.push(scope)
      firstRequest.release()
      if (req.method()!=='GET' || ![hub,other].includes(scope) || url.searchParams.get('days')!=='30') unexpected.push(path)
      if (calls.length===1) await old.promise
      if (deny) return route.fulfill({status:403,json:{error:{code:'forbidden'}}})
      return reply(actions(scope))
    }
    if (path==='/v1/notifications/read') {
      if (req.method()!=='POST' || !req.headers()['x-csrf-token']) unexpected.push(path)
      const body = req.postDataJSON()
      reads.push(body)
      if (reads.length===1) return route.fulfill({status:503,json:{error:{code:'retry'}}})
      await ack.promise
      rows = rows.filter(n=>!body.ids.includes(n.id) && n.source.research_firing_id!==id(31))
      return route.fulfill({status:204,body:''})
    }
    if (path==='/v1/research/queue') return reply({scope_id:scope,queued:[],running:[],recent:[],revision:1})
    if (req.method()!=='GET') unexpected.push(path)
    return reply([])
  })
  const selector = page.locator('#top [data-research-project]')
  const window = page.locator('#xmWin')
  const bell = page.locator('#xm [data-w="note"]')
  const counts = bell.locator('.badge')
  const entries = window.locator('.item')
  const entry = n=>window.locator('[data-id="n:'+id(n)+'"]')
  const frame = () => page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
  const pulse = () => page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  const matching = path=>request=>new URL(request.url()).pathname===path
  const recheck = async ()=>{
    const next = page.waitForResponse(matching(detailPath))
    await pulse()
    await (await next).finished()
    await frame()
  }
  const requested = page.waitForRequest(matching(detailPath))
  await page.goto(origin+'/',{waitUntil:'domcontentloaded'})
  await requested
  await firstRequest.promise
  assert.deepEqual(calls,[hub])
  assert.equal(polls,1)
  await page.locator('.xm-face').click()
  await bell.click()
  await window.getByText('日程提醒',{exact:true}).waitFor()
  assert.equal(await counts.innerText(),'1')
  assert.doesNotMatch(await window.innerText(),/hidden-|private-|unverified-/)
  await selector.selectOption(other)
  await window.getByText('代数训练已停止',{exact:true}).waitFor()
  assert.deepEqual(calls,[hub,other])
  const response = page.waitForResponse(matching(detailPath))
  old.release()
  await (await response).finished()
  await frame()
  assert.equal(await counts.innerText(),'2')
  assert.equal(await entries.count(),2)
  assert.doesNotMatch(await window.innerText(),/hidden-|private-|unverified-|基线候选/)
  await selector.selectOption(hub)
  await window.getByText('完成：<img src=x> · 可以登记为基线候选',{exact:true}).waitFor()
  assert.equal(await window.locator('img').count(),0)
  assert.equal(await entries.count(),2)
  assert.doesNotMatch(await window.innerText(),/hidden-|private-|unverified-|代数训练/)
  const pending = page.locator('#asst [data-act="atab"][data-t="pending"],#asst [data-act="openPending"]').first()
  await pending.click()
  await page.locator('#asst').getByText('设备请求',{exact:true}).waitFor()
  assert.equal(await page.locator('#asst [data-id="n:'+id(21)+'"]').count(),1)
  // Refreshing counts keeps drafts in the assistant's unrelated quick question intact.
  await page.locator('#xm [data-w="ask"]').click()
  await page.locator('#xmQ').fill('我的待发问题')
  deny = true
  await recheck()
  assert.equal(await counts.innerText(),'1')
  assert.equal(await page.locator('#xmQ').inputValue(),'我的待发问题')
  assert.doesNotMatch(await page.locator('#asst').innerText(),/基线候选|代数训练/)
  deny = false
  await recheck()
  await bell.click()
  assert.equal(await counts.innerText(),'2')
  // No optimistic removal and no duplicate POST while the receipt is pending.
  const failed = page.waitForResponse(matching('/v1/notifications/read'))
  await entry(21).click()
  assert.equal((await failed).status(),503)
  await page.waitForFunction(id=>document.querySelector('#xmWin [data-id="n:'+id+'"]')?.disabled===false,id(21))
  await entry(21).waitFor()
  assert.equal(await counts.innerText(),'2')
  holdPoll = true
  const stale = page.waitForRequest(matching('/v1/notifications'))
  await pulse()
  await stale
  const sent = page.waitForRequest(matching('/v1/notifications/read'))
  await entry(21).click()
  await sent
  assert.equal(await entry(21).isDisabled(),true)
  await entry(21).dispatchEvent('click')
  await selector.selectOption(other)
  await window.getByText('代数训练已停止',{exact:true}).waitFor()
  const received = page.waitForResponse(matching('/v1/notifications/read'))
  ack.release()
  // A 204 has no body. Chromium may never signal response.finished() for this intercepted request.
  assert.equal((await received).status(),204)
  await frame()
  const outdated = page.waitForResponse(matching('/v1/notifications'))
  delayedPoll.release()
  await (await outdated).finished()
  await frame()
  assert.deepEqual(reads,[{ids:[id(21)]},{ids:[id(21)]}])
  assert.equal(await counts.innerText(),'2')
  assert.match(await window.innerText(),/代数训练已停止/)
  await selector.selectOption(hub)
  await frame()
  assert.equal(await counts.innerText(),'1')
  assert.doesNotMatch(await window.innerText(),/基线候选|代数训练/)
  await selector.selectOption(other)
  await window.getByText('代数训练已停止',{exact:true}).waitFor()
  await page.locator('[data-act="ws"][data-ws="daily"]:visible').first().click()
  await window.getByText('日程提醒',{exact:true}).waitFor()
  assert.doesNotMatch(await window.innerText(),/基线候选|代数训练/)
  assert.equal(await counts.innerText(),'1')
  const callsBefore = calls.length
  rows=[...rows,{...ordinary,id:id(99),kind:'connector.tools_changed',title:'unverified-title',
    body:'private-url',source:{connector_change_id:id(95)}}]
  const daily = page.waitForResponse(matching('/v1/notifications'))
  await pulse()
  await (await daily).finished()
  await frame()
  await window.getByText('连接器工具已变化',{exact:true}).waitFor()
  assert.doesNotMatch(await window.innerText(),/private-url|unverified-title/)
  assert.equal(await counts.innerText(),'2')
  assert.equal(calls.length,callsBefore)
  assert.deepEqual(unexpected,[])
  assert.deepEqual(errors,[])
  console.log('PASS Studio research notices: scoped firings, deduplication, ACK and refresh races')
} finally {
  old.release()
  ack.release()
  delayedPoll.release()
  await browser.close()
}
