// Build clients/studio first. All network traffic is intercepted in an offline browser.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const dist = process.env.MANTLE_STUDIO_DIST || fileURLToPath(new URL('../dist/',import.meta.url))
const files = new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],['/studio/app.css','app.css'],['/studio/desk.js','desk.js'],['/studio/desk-windows.js','desk-windows.js'],['/studio/desk.css','desk.css']])
const origin = 'https://mantle.invalid'
const id = n=>'12345678-0000-4000-8000-'+String(n).padStart(12,'0')
const owner = id(1), root = 'user:'+owner, parent = root+'/domain:research'
const hub = parent+'/project:hub', other = parent+'/project:empty'
const workspaces = ['research','daily','learning'].map(key=>{
  const scope_id = root+'/domain:'+key
  return {key,title:key,scope_id,hub_id:scope_id+'/project:hub',group_id:null,bot_ids:[],created:[]}
})
const projects = [hub,other].map((scope,i)=>({id:scope,kind:'project',parent_id:parent,owner_kind:'user',
  owner_id:owner,status:'active',title:i?'空项目':'声学研究'}))

const layout={name:'自定义',root:{t:'grp',id:'tools',tabs:['exprec','gpu'],act:'exprec'}}
const start=Date.parse('2026-01-17T15:00:00Z'), gpuPath='/v1/research/gpus'
const errors=[],requests=[]
let offset=0, scenario='', hold=false, resume
const device=(n,name,extra={})=>({id:id(n),name,status:'online',revoked_at:null,...extra})
const devices=[device(11,'工作站'),device(12,'训练节点'),device(13,'禁用卡'),device(14,'离线卡',{status:'offline'}),
  device(15,'撤销卡',{revoked_at:'2026-01-17T14:30:00Z'}),device(16,'共享卡',{shared_by:id(5)})]
const queue=scope=>({
  scope_id:scope,revision:1,running:scope===hub?[{
    id:id(2),scope_id:scope,state:'running',variant_id:id(3),device_id:id(11),resources:{assigned:[0]},
    command:'PRIVATE',workdir:'/tmp/PRIVATE',env:{KEY:'PRIVATE'},
  }]:[],queued:[],recent:[],
  allowed_devices:scenario==='default'?[]:(scope===hub?[id(11),id(12),id(14),id(15),id(16)]:[id(12)]),
})
function samples(scope) {
  const stamp=age=>new Date(start+offset-age).toISOString()
  const card=(d,index,extra={})=>({
    device_id:id(d),index,name:'RTX 4090',uuid:'PRIVATE',util_pct:0,mem_used_mb:16,
    mem_total_mb:24576,idle:true,sampled_at:stamp(0),
    processes:[{os_user:'PRIVATE',run_id:id(98),command:'PRIVATE'}],...extra,
  })
  if (scope===other) return [card(11,1),card(12,0,{name:'V100'})]
  return [card(11,0),card(11,2),card(12,0,{name:'NVIDIA A100',util_pct:83,mem_used_mb:10240,idle:false}),
    card(12,1,{name:'<img src=x>/tmp/PRIVATE'}),card(13,0),card(14,0),card(15,0),card(16,0),card(17,0),
    card(11,3,{sampled_at:stamp(120001)}),card(11,4,{sampled_at:null}),card(11,5,{sampled_at:stamp(-50000)}),
    card(11,6,{util_pct:105}),card(11,7,{idle:null}),card(11,8,{mem_total_mb:0}),
    card(11,9,{mem_used_mb:50000}),card(11,10),card(11,10)]
}
const browser = await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const page = await browser.newPage({viewport:{width:1400,height:900},offline:true,serviceWorkers:'block'})
  page.setDefaultTimeout(5000)
  page.on('pageerror',err=>errors.push(err.message))
  await page.clock.install({time:new Date(start)})
  const advance=async ms=>{offset+=ms;await page.clock.fastForward(ms)}
  await page.addInitScript(initial=>{
    localStorage.setItem('mwb.lay13.research',JSON.stringify(initial))
    localStorage.setItem('mwb.asst','false')
    localStorage.setItem('mwb.pins',JSON.stringify({gpu:false,ds:false,oc:false}))
  },layout)
  await page.route('**/*',async route=>{
    const req=route.request(), u=new URL(req.url()), p=u.pathname, method=req.method()
    const reply = (json,status=200)=>route.fulfill({json,status})
    if (u.origin!==origin) return route.abort()
    if (files.has(p)) return route.fulfill({body:readFileSync(join(dist,files.get(p))),
      contentType:p==='/'?'text/html; charset=utf-8':p.endsWith('.js')?'text/javascript':'text/css'})
    const scope = u.searchParams.get('scope')
    if (p==='/v1/auth/session') return reply({user_id:owner,csrf_token:'fixture-only'})
    if (p==='/v1/me') return reply({username:'fixture'})
    if (p==='/v1/workspaces/bootstrap') return reply(workspaces)
    if (p==='/v1/scopes') return reply({items:projects,next_cursor:null})
    if (p==='/v1/notifications') return reply({items:[]})
    if (p==='/v1/daily/calendar') return reply({events:[],marks:[]})
    if (p==='/v1/duties') return reply({})
    if (p==='/v1/research/queue') return reply(queue(scenario==='mismatch'?other:scope))
    if (p==='/v1/devices') {
      if (scenario==='denied') return reply({error:{code:'not_found',message:'PRIVATE'}},404)
      if (!u.searchParams.get('cursor')) return reply({items:devices.slice(0,1),next_cursor:id(11)})
      return reply({items:devices.slice(1),next_cursor:null})
    }
    if (p===gpuPath) {
      requests.push(scope)
      if (!scope || ![hub,other].includes(scope)) errors.push('invalid gpu project')
      const rows=samples(scope)
      if (hold) {
        hold=false
        await new Promise(resolve=>{resume=resolve})
      }
      return reply(rows)
    }
    if (method!=='GET') errors.push(method+' '+p)
    return reply([])
  })

  const panel=page.locator('[data-live-gpu]'), rows=panel.locator('.gpurow')
  const card=page.locator('#xmWin [data-resource-gpu]')
  const pin=page.locator('#top [data-resource-pin="gpu"]')
  const pinButton=page.locator('#xmWin [data-act="pin"][data-k="gpu"]')
  const close=page.locator('#xmWin [aria-label="关闭小窗"]')
  const own=page.locator('[data-fwin=gpu]')
  const select=page.locator('#top select[data-research-project]')
  const tab=key=>page.locator('.gtab [data-act="actTab"][data-pid="'+key+'"]')
  const refresh=()=>panel.locator('[data-gpu-refresh]').click()
  const frame=()=>page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
  const gpuRequest=r=>new URL(r.url()).pathname===gpuPath
  const denied=/PRIVATE|禁用卡|离线卡|撤销卡|共享卡|\/tmp|lab-a100|edge-pool-v2|idea-07|暂停|<img/
  await page.goto(origin+'/',{waitUntil:'domcontentloaded'})
  await select.waitFor()
  await advance(31000)
  assert.deepEqual(requests,[])
  await tab('gpu').click()
  await panel.getByText('GPU 空闲 2/4',{exact:true}).waitFor()
  assert.equal(await rows.count(),4)
  assert.equal(await rows.getByText('GPU 0',{exact:true}).count(),2)
  assert.equal(await rows.filter({hasText:'项目占用'}).count(),1)
  assert.match(await rows.nth(2).innerText(),/83% · 10\.0 \/ 24\.0 GiB/)
  assert.doesNotMatch(await panel.innerHTML(),denied)
  await page.locator('#xm [data-act="xm"]').click()
  await page.locator('#xm [data-w="res"]').click()
  await card.getByText('工作站',{exact:true}).waitFor()
  assert.equal(await card.locator('.gpus').count(),2)
  assert.equal(await card.locator('.g-free').count(),2)
  assert.equal(await card.locator('.g-me').count(),1)
  assert.equal(await card.locator('.g-other').count(),1)
  assert.doesNotMatch(await card.innerHTML(),denied)
  await pinButton.click()
  await pin.getByText('GPU 空闲 2/4').waitFor()
  assert.deepEqual(requests,[hub])
  await close.click()

  // The pin alone keeps one poller, removing the last surface stops it.
  await tab('exprec').click()
  const tick=page.waitForResponse(gpuRequest)
  await advance(31000)
  await (await tick).finished()
  // The pin opens its own window: only the cards, and it can be taken off the bar there.
  await pin.click()
  await own.getByText('工作站',{exact:true}).waitFor()
  assert.equal(await page.locator('#xmWin').isVisible(),false)
  await own.locator('[data-act="pin"][data-k="gpu"]').click()
  await own.locator('[data-fwin-close]').click()
  await advance(25000)
  await frame()
  assert.deepEqual(requests,[hub,hub])
  await tab('gpu').click()
  await panel.getByText('GPU 空闲 2/4',{exact:true}).waitFor()
  scenario='default'
  await refresh()
  await panel.getByText('GPU 空闲 3/5',{exact:true}).waitFor()
  scenario='mismatch'
  await refresh()
  await panel.getByText('GPU 状态不可用',{exact:true}).waitFor()
  assert.equal(await rows.count(),0)
  scenario=''
  await refresh()
  await panel.getByText('GPU 空闲 2/4',{exact:true}).waitFor()
  scenario='denied'
  await refresh()
  await panel.getByText('GPU 状态不可用',{exact:true}).waitFor()
  assert.equal(await rows.count(),0)
  scenario=''
  await refresh()
  await panel.getByText('GPU 空闲 2/4',{exact:true}).waitFor()

  // A stalled request cannot keep expired metrics on screen. Its response
  // must not overwrite the new project's cards, popup or pin.
  await page.locator('#xm [data-w="res"]').click()
  await pinButton.click()
  await pin.getByText('GPU 空闲 2/4').waitFor()
  hold=true
  const pending=page.waitForRequest(gpuRequest)
  await refresh()
  await pending
  await advance(121000)
  await pin.getByText('GPU 不可用').waitFor()
  assert.equal(await rows.count(),0)
  assert.equal(await card.locator('.gpus').count(),0)
  await select.selectOption(other)
  await panel.getByText('GPU 空闲 1/1',{exact:true}).waitFor()
  await pin.getByText('GPU 空闲 1/1').waitFor()
  const retired=page.waitForResponse(r=>gpuRequest(r) && new URL(r.url()).searchParams.get('scope')===hub)
  resume()
  await (await retired).finished()
  await frame()
  assert.equal(await rows.count(),1)
  assert.match(await rows.innerText(),/V100/)
  assert.equal(await card.locator('.gpus').count(),1)
  assert.doesNotMatch(await card.innerText(),/工作站/)
  assert.equal(await pin.innerText(),'GPU 空闲 1/1')
  assert.equal(requests.at(-1),other)

  await close.click()
  await tab('exprec').click()
  await pin.click()
  const resync=page.waitForResponse(gpuRequest)
  await own.locator('[data-resource-refresh]').click()
  await (await resync).finished()
  await own.locator('[data-gpu-open]').click()
  await panel.getByText('GPU 空闲 1/1',{exact:true}).waitFor()
  assert.equal(await page.locator('.gtab[data-pid="gpu"]').count(),1)
  assert.equal(await own.count(),0)
  assert.equal(await select.inputValue(),other)
  // Once the devices measured their cards, the small window shows load and memory of each card,
  // also while the project's own feed is running: it must not turn into bare squares.
  await page.route('**/v1/devices/pulse*',r=>r.fulfill({json:{items:[{id:id(90),name:'SSG3090',health:'online',pending:false,load_at:new Date().toISOString(),load_error:null,gpu_models:[],
    load:{gpus:[{index:0,name:'NVIDIA GeForce RTX 3090',util_pct:0,mem_used_mb:300,mem_total_mb:24576},{index:1,name:'NVIDIA GeForce RTX 3090',util_pct:87,mem_used_mb:12288,mem_total_mb:24576}]}}]}}))
  await tab('exprec').click()
  await pin.click()
  await own.locator('[data-resource-refresh]').click()
  await own.locator('.rwin').nth(1).waitFor()
  assert.match(await own.innerText(),/SSG3090[\s\S]*空闲 1\/2[\s\S]*GPU 1[\s\S]*87%[\s\S]*显存 12 \/ 24 GB/)
  assert.equal(await own.locator('.gpus').count(),0)
  assert.equal(await pin.innerText(),'GPU 空闲 1/2')
  if (process.env.SHOTS) await page.screenshot({path:process.env.SHOTS+'/gpu.png'})
  assert.deepEqual(errors,[])
  console.log('PASS GPU surfaces: device and queue filters, card states, privacy, expiry, demand polling and project isolation')
} finally {
  resume?.()
  await browser.close()
}
