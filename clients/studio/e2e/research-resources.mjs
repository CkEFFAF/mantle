// Packaged Studio. No upstream quota refresh, provider credentials or network.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id=n=>n.toString(16).padStart(8,'0')+'-0000-4000-8000-000000000000'
const user=id(1), root='user:'+user, parent=root+'/domain:research', hub=parent+'/project:hub'
const origin='https://mantle.invalid', cardsPath='/v1/usage/cards'
const assets=new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],['/studio/app.css','app.css'],['/studio/desk.js','desk.js'],['/studio/desk-windows.js','desk-windows.js'],['/studio/desk.css','desk.css']])
// Somebody to ask from the small window.
const helper = '00000099-0000-4000-8000-000000000001'
const fixtures={
  '/v1/bots':[{id:helper,name:'研究伙伴',status:'active',role:'research',version:1,instructions:'',projects:[],runtime:{kind:'native'},model_profiles:{},allowed_devices:[],home_device:null}],
  '/v1/auth/session':{user_id:user,csrf_token:'fixture'},
  '/v1/me':{username:'fixture',time_zone:'Asia/Shanghai'},
  '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>{
    const scope_id=root+'/domain:'+key
    return {key,title:key,scope_id,hub_id:scope_id+'/project:hub',bot_ids:key==='research'?[helper]:[],bots:[],group_id:null,created:[]}
  }),
  '/v1/scopes':{items:[{id:hub,kind:'project',status:'active',parent_id:parent,owner_id:user,owner_kind:'user',title:'光谱研究'}],next_cursor:null},
  '/v1/daily/calendar':{events:[],marks:[]},'/v1/duties':{},'/v1/notifications':{items:[]},
  '/v1/devices':{items:[],next_cursor:null},'/v1/research/gpus':[],
}
const observed_at='2026-12-17T01:15:00Z', peakAt='2026-12-17T01:20:00Z', offAt='2026-12-17T04:15:00Z'
const budget={spent:'1.20',budget:'10',percent:'12.0',source:'mantle'}
const hours=Array.from({length:24},(_,h)=>h>=9 && h<12 || h>=14 && h<18?'peak':'off_peak')
const ds=(n,label,currency,total,peak)=>({
  account_id:id(n),label,kind:'deepseek',period:peak?'peak':'off_peak',hours,
  next_switch_at:peak?'2026-12-17T04:00:00Z':'2026-12-17T06:00:00Z',next_switch_in_s:peak?9600:6300,
  balances:total?[{currency,total,granted:null,topped_up:null,observed_at}]:[],days_left:currency==='cny'?'17.2':null,
  spend:{day:budget,week:{...budget,spent:'6.45',percent:'64.5'},month:{...budget,spent:'8.40',percent:'84.0'}},
})
const quota=(kind,percent_used,resets_at,resets_in_s)=>({
  kind,percent_used,status:Number(percent_used)>=90?'near':'ok',resets_at,resets_in_s,observed_at,
})
const go=(n,label,windows)=>({
  account_id:id(n),kind:'opencode_go',label,windows,daily:budget,by_model:[],extra_usage:false,time_of_day_pricing:'none',
})
const primary='光谱账户 <img src=x>', secondary='外币账户'
const active='工作站订阅', spare='笔记本订阅'
function cards(peak) {
  return [
    ds(2,primary,'cny',peak?'132.75':'118.25',peak),ds(3,secondary,'usd','58.25',peak),
    go(4,active,[quota('weekly','91','2026-12-21T00:00:00Z',peak?340800:330300),
      quota('rolling_5h',peak?'23':'37','2026-12-17T06:00:00Z',peak?16800:6300),
      quota('monthly','47','2027-01-01T00:00:00Z',peak?1291200:1280700)]),
    go(5,spare,[quota('rolling_5h','74','2026-12-17T05:00:00Z',peak?13200:2700)]),
  ]
}
const emptyWindows=[
  ds(3,secondary,'usd',null,false),
  go(5,spare,[quota('rolling_5h','89','2026-12-17T02:00:00Z',0),quota('monthly',null,null,null)]),
]
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
let release
const delay=new Promise(resolve=>{release=resolve})
try {
  const context=await browser.newContext({offline:true,serviceWorkers:'block',timezoneId:'UTC',viewport:{width:1710,height:1050}})
  const page=await context.newPage()
  page.setDefaultTimeout(6000)
  await page.clock.setFixedTime(new Date(peakAt))
  await page.addInitScript(()=>localStorage.setItem('mwb.pins',JSON.stringify({ds:true,oc:true,gpu:false})))
  const errors=[], reads=[], unexpected=[]
  let response=cards(true), hold=false
  page.on('pageerror',error=>errors.push(error.message))
  await page.route('**/*',async route=>{
    const req=route.request(), url=new URL(req.url()), path=url.pathname
    if (url.origin!==origin) return route.abort()
    if (assets.has(path)) return route.fulfill({
      body:readFileSync(new URL('../dist/'+assets.get(path),import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('.css')?'text/css':'application/javascript',
    })
    const reply=json=>route.fulfill({json})
    if (path in fixtures) return reply(fixtures[path])
    if (path===cardsPath && req.method()==='GET') {
      reads.push(url.searchParams.get('tz'))
      if (hold) await delay
      if (response===null) return route.fulfill({status:503,json:{error:{code:'unavailable',message:'private-error'}}})
      return reply(response)
    }
    if (path.startsWith('/v1/usage') || req.method()!=='GET') unexpected.push([req.method(),path])
    if (path==='/v1/research/queue') return reply({scope_id:hub,revision:1,running:[],recent:[],queued:[]})
    return reply([])
  })
  const win=page.locator('#xmWin')
  const top=page.locator('#top')
  const pin=kind=>top.locator('[data-resource-pin="'+kind+'"]')
  const card=(kind,label)=>win.locator('[data-resource-card="'+kind+'"]').filter({hasText:label})
  const dsOne=card('ds',primary), dsTwo=card('ds',secondary)
  const ocOne=card('oc',active), ocTwo=card('oc',spare)
  const refresh=win.locator('[data-resource-refresh]')
  const isCard=r=>new URL(r.url()).pathname===cardsPath
  const frame=()=>page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
  const reload=async rows=>{
    response=rows
    const next=page.waitForResponse(isCard)
    await refresh.click()
    await (await next).finished()
    await frame()
  }
  const noSamples=async ()=>{
    const ui=await top.innerText()+' '+await win.innerText()
    assert.doesNotMatch(ui,/示例数据|半价|2 倍价格|¥186\.40|约 35 天|86%|窗口到 90%|lab-a100|edge-pool-v2|01:30 后/)
    assert.doesNotMatch(await top.innerHTML(),/5 小时窗口 86%/)
  }
  await page.goto(origin+'/',{waitUntil:'domcontentloaded'})
  await page.locator('#xm .xm-face').click()
  await page.locator('#xm [data-w="res"]').click()
  await dsOne.waitFor()
  assert.equal(await win.locator('[data-resource-card=ds]').count(),2)
  assert.equal(await win.locator('[data-resource-card=oc]').count(),2)
  assert.equal(await dsOne.locator('img').count(),0)
  assert.match(await dsOne.innerText(),/高峰/)
  assert.match(await dsOne.innerText(),/CNY/i)
  assert.match(await dsOne.innerText(),/132\.75/)
  assert.doesNotMatch(await dsOne.innerText(),/58\.25|USD/i)
  assert.match(await dsTwo.innerText(),/58\.25/)
  assert.match(await dsTwo.innerText(),/USD/i)
  assert.doesNotMatch(await dsTwo.innerText(),/132\.75/)
  assert.equal(await dsOne.locator('.strip > i').count(),24)
  assert.equal(await dsOne.locator('.strip > i').nth(9).evaluate(node=>node.classList.contains('now')),true)
  const colors=await dsOne.locator('.strip > i').evaluateAll(nodes=>nodes.map(node=>getComputedStyle(node).backgroundColor))
  assert.notEqual(colors[8],colors[9])
  assert.equal(colors[8],colors[12])
  assert.equal(colors[9],colors[14])
  for (const percent of ['23%','91%','47%']) assert.ok((await ocOne.innerText()).includes(percent))
  assert.doesNotMatch(await ocOne.innerText(),/74%/)
  assert.match(await ocTwo.innerText(),/74%/)
  assert.doesNotMatch(await ocTwo.innerText(),/23%|91%|47%/)
  assert.match(await pin('ds').first().innerText(),/峰/)
  assert.match(await pin('oc').innerText(),/74%/)
  assert.match(await pin('oc').getAttribute('aria-label'),/笔记本订阅/)
  assert.match(await dsOne.innerText(),/12:00/)
  await noSamples()

  // Unpinning a resource must not mutate provider data or destroy its window.
  const toggle=win.locator('[data-act="pin"][data-k="ds"]').first()
  await toggle.click()
  assert.equal(await pin('ds').count(),0)
  await dsOne.waitFor()
  await toggle.click()
  await pin('ds').first().waitFor()
  await win.locator('.xm-win-h [data-act=xmWin]').click()
  // The pin opens a window of its own with these accounts and nothing else.
  await pin('oc').first().click()
  const own=page.locator('[data-fwin=oc]')
  assert.equal(await own.locator('[data-resource-card=oc]').count(),2)
  assert.equal(await own.locator('[data-resource-card=ds]').count(),0)
  assert.equal(await win.isVisible(),false)
  await own.locator('[data-fwin-close]').click()
  await page.locator('#xm [data-w="res"]').click()
  await ocOne.waitFor()

  await page.clock.setFixedTime(new Date(offAt))
  await reload(cards(false))
  assert.match(await dsOne.innerText(),/低谷/)
  assert.match(await dsOne.innerText(),/118\.25/)
  assert.match(await pin('ds').first().innerText(),/谷/)
  assert.match(await ocOne.innerText(),/37%/)
  assert.doesNotMatch(await ocOne.innerText(),/23%/)
  await noSamples()

  assert.match(await dsOne.innerText(),/14:00/)
  // The busiest *fresh* rolling window wins; a higher weekly value or expired
  // rolling window cannot displace the active account.
  await reload([cards(false)[2],emptyWindows[1]])
  assert.match(await pin('oc').innerText(),/37%/)
  assert.match(await pin('oc').getAttribute('aria-label'),/工作站订阅/)
  await reload(emptyWindows)
  assert.equal(await dsOne.count(),0)
  assert.equal(await ocOne.count(),0)
  assert.match(await ocTwo.innerText(),/过期|待刷新|已重置|未更新|暂无|无数据|—/)
  assert.doesNotMatch(await ocTwo.innerText(),/89%|37%|74%|\b0%/)
  assert.doesNotMatch(await top.innerText(),/89%|37%|74%|\b0%/)
  assert.doesNotMatch(await dsTwo.innerText(),/58\.25|118\.25/)
  await noSamples()
  await reload([go(5,spare,[quota('rolling_5h','134',null,null)])])
  assert.doesNotMatch(await top.innerText()+' '+await win.innerText(),/134%/)
  await reload(null)
  assert.match(await win.innerText(),/读取失败/)
  assert.doesNotMatch(await win.innerText(),/private-error|笔记本订阅|外币账户/)
  await reload([])
  assert.match(await win.innerText(),/暂无账户数据/)
  assert.doesNotMatch(await win.innerText(),/光谱账户|外币账户|工作站订阅|笔记本订阅|58\.25|118\.25|\b0%/)
  await noSamples()

  // Completing a delayed resource request must not re-open the resource window
  // while the user is typing in the adjacent assistant view.
  response=cards(false)
  hold=true
  const pending=page.waitForRequest(isCard), received=page.waitForResponse(isCard)
  await refresh.click()
  await pending
  await page.locator('#xm [data-w="ask"]').click()
  const input=page.locator('[data-fwin=ask] #xmQ')
  await input.fill('不要覆盖这条尚未发送的提问')
  release()
  await (await received).finished()
  await frame()
  assert.equal(await input.inputValue(),'不要覆盖这条尚未发送的提问')
  assert.equal(await win.isVisible(),false)
  assert.match(await pin('ds').first().innerText(),/低谷/)
  await noSamples()
  assert.ok(reads.length>=7)
  assert.deepEqual([...new Set(reads)],['Asia/Shanghai'])
  assert.deepEqual(unexpected,[])
  assert.deepEqual(errors,[])
  console.log('PASS Studio resources: scoped accounts, time bands, quota freshness, pins and assistant drafts')
} finally {
  release()
  await browser.close()
}
