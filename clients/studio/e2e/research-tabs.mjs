// Build clients/studio first. All network traffic is intercepted in an offline browser.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const dist = process.env.MANTLE_STUDIO_DIST || fileURLToPath(new URL('../dist/',import.meta.url))
const files = new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],['/studio/app.css','app.css']])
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
const variant = {id:id(5),idea_id:id(4),parent_id:null,title:'降噪',slug:'v1',status:'running',code_refs:[]}
const idea = {id:id(4),scope_id:hub,title:'声学',slug:'audio',status:'active',tags:[],variants:[variant]}
const errors=[]
const markers={exprec:'archive',kb:'library',code:'code',queue:'queue',exp:'board',
  base:'baseline',draft:'draft',report:'report',bots:'rules'}
const layout={name:'自定义',root:{t:'split',id:'split',dir:'row',r:0.40,
  a:{t:'grp',id:'records',tabs:['exprec','kb','code','draft','bots'],act:'exprec'},
  b:{t:'grp',id:'queue',tabs:['queue','exp','base','report'],act:'queue'}}}
const browser = await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const page = await browser.newPage({viewport:{width:1400,height:900},hasTouch:true,offline:true,serviceWorkers:'block'})
  page.setDefaultTimeout(5000)
  page.on('pageerror',err=>errors.push(err.message))
  await page.addInitScript(initial=>{
    if (!localStorage.getItem('mwb.lay13.research'))
      localStorage.setItem('mwb.lay13.research',JSON.stringify(initial))
    localStorage.setItem('mwb.asst','false')
    Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>{window.copied=text}}})
  },layout)
  await page.route('**/*',async route=>{
    const req=route.request(), u=new URL(req.url()), p=u.pathname, method=req.method()
    const reply = (json,status=200)=>route.fulfill({json,status})
    if (u.origin!==origin) return route.abort()
    const learningAsset = fulfillLearningAsset(route, dist)
    if (learningAsset) return learningAsset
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
    if (p==='/v1/research/ideas') return reply(scope===hub?[idea]:[])
    if (p==='/v1/research/queue') return reply({scope_id:scope,revision:1,running:[],queued:[],recent:[]})
    if (p==='/v1/documents') return reply({items:[],next_cursor:null})
    if (method!=='GET') errors.push(method+' '+p)
    return reply([])
  })
  const tab=id=>page.locator('.gtab[data-pid="'+id+'"]')
  const group=id=>page.locator('.grp').filter({has:tab(id)})
  const marker=id=>'[data-live-'+markers[id]+']'
  const menu=page.locator('#tabmenu')
  const item=op=>menu.locator('[data-op="'+op+'"]')
  const fs=page.locator('.fsov')
  const full=id=>group(id).locator('[data-act="fsOn"]')
  const active=id=>tab(id).and(page.locator('[aria-selected="true"]'))
  const select=page.locator('#top select[data-research-project]')
  const activate=async id=>{
    await tab(id).locator('[data-act="actTab"]').click()
    await active(id).waitFor()
    await group(id).locator(marker(id)).waitFor()
  }
  const context=async(id,op)=>{
    await tab(id).locator('[data-act="actTab"]').click({button:'right'})
    await menu.waitFor()
    if (op) await item(op).click()
  }
  const escape=async()=>{
    await page.keyboard.press('Escape')
    await fs.waitFor({state:'detached'})
  }
  await page.goto(origin+'/?view=live&ignore=private',{waitUntil:'domcontentloaded'})
  await select.waitFor()
  await page.locator('[data-live-archive] h2').filter({hasText:'声学'}).waitFor()

  // Finish startup renders before sending the first touch gesture.
  await page.waitForLoadState('networkidle')

  // Panel groups sit close together; only the drag bar is between them.
  const [first,second]=[await group('exprec').boundingBox(),await group('queue').boundingBox()]
  assert.equal(Math.round(second.x-first.x-first.width),6)

  // Touch scrolling in a small split must not move the group tools out of reach.
  const strip=group('exprec').locator('.gtabstrip')
  const box=await strip.boundingBox()
  assert.ok(box.width<400)
  const cdp=await page.context().newCDPSession(page)
  const touch=(type,offset)=>cdp.send('Input.dispatchTouchEvent',{
    type,touchPoints:type==='touchEnd'?[]:[{x:box.x+box.width-offset,y:box.y+box.height/2}],
  })
  await touch('touchStart',15)
  for (const d of [40,70,100,130,160]) await touch('touchMove',d)
  await touch('touchEnd')
  await page.waitForFunction(()=>document.querySelector('.gtabstrip').scrollLeft>0)
  await cdp.detach()
  await full('exprec').tap()
  await fs.locator('[data-live-archive]').waitFor()
  await fs.locator('[data-act="fsOff"]').tap()
  await fs.waitFor({state:'detached'})

  const checkVisible=async id=>{
    const result=await group(id).evaluate(el=>{
      const tab=el.querySelector('.gtab[aria-selected="true"]').getBoundingClientRect()
      const tools=el.querySelector('.gtools').getBoundingClientRect()
      const view=el.querySelector('.gtabs').getBoundingClientRect()
      const body=el.querySelector('.gbody')
      return {tab:tab.left>=view.left-1 && tab.right<=tools.left+1,
        tools:tools.right<=view.right+1,body:body.scrollWidth<=body.clientWidth+1}
    })
    assert.deepEqual(result,{tab:true,tools:true,body:true},id+' tab, tools and content must fit the split')
  }
  for (const id of Object.keys(markers)) {
    await activate(id)
    const pane=group(id).locator('.gbody')
    const browse=id==='exprec'||id==='kb'
    if (browse) {
      await pane.locator('.xbrowse').waitFor()
      assert.equal(await pane.locator('.xlist').isVisible(),false)
      await pane.locator('.xbrowse').click()
      await pane.locator('.xsearch').waitFor()
      if (id==='exprec') await pane.locator('[data-research-idea="'+idea.id+'"]').waitFor()
      await pane.locator('.xbrowse').click()
    }
    await checkVisible(id)
    await full(id).click()
    await fs.locator(marker(id)).waitFor()
    assert.equal(await page.locator(marker(id)).count(),1,id+' must not duplicate the live panel')
    await fs.locator('[data-act="fsOff"] kbd').filter({hasText:'Esc'}).waitFor()
    if (browse) {
      assert.equal(await fs.locator('.xbrowse').isVisible(),false)
      await fs.locator('.xsearch').waitFor()
    }
    if (id==='exprec') assert.match(await fs.innerText(),/声学/)
    await escape()
    await active(id).waitFor()
    await group(id).locator(marker(id)).waitFor()
    await checkVisible(id)
  }

  // A previously visible last tab stays visible as the user shrinks the split.
  await activate('bots')
  await page.setViewportSize({width:1200,height:900})
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))
  await checkVisible('bots')
  await page.setViewportSize({width:1400,height:900})

  // Both keyboard and pointer menus act on the requested tab, not the current one.
  await activate('exprec')
  await tab('exprec').locator('[data-act="actTab"]').press('Shift+F10')
  await menu.waitFor()
  assert.deepEqual(await menu.getByRole('menuitem').evaluateAll(buttons=>buttons.map(b=>b.dataset.op)),
    ['fs','splitR','splitD','max','pin','link','close','others','right'])
  await page.keyboard.press('Escape')
  await menu.waitFor({state:'detached'})
  await context('kb','fs')
  await fs.locator('[data-live-library]').waitFor()
  await escape()
  await active('exprec').waitFor()
  await context('exprec','max')
  assert.equal(await page.locator('.grp').count(),1)
  await group('exprec').locator('.xsearch').waitFor()
  await context('exprec','max')
  assert.equal(await page.locator('.grp').count(),2)
  await group('exprec').locator('.xbrowse').waitFor()

  // Splits move the tab and closing a one-tab group restores the two original panes.
  for (const [id,op,direction] of [['report','splitR','row'],['exp','splitD','col']]) {
    await context(id,op)
    await active(id).waitFor()
    assert.equal(await page.locator('.grp').count(),3)
    assert.equal(await tab(id).count(),1)
    assert.equal(await group(id).evaluate(el=>el.closest('.sp').classList.contains('row')?'row':'col'),direction)
    await context(id)
    assert.ok(await item('splitR').isDisabled())
    assert.ok(await item('splitD').isDisabled())
    await item('close').click()
    assert.equal(await tab(id).count(),0)
    assert.equal(await page.locator('.grp').count(),2)
  }
  await activate('queue')
  await tab('draft').dragTo(tab('queue'))
  await active('draft').waitFor()
  assert.equal(await group('queue').locator('[data-pid="draft"].gtab').count(),1)
  assert.equal(await page.locator('.grp').count(),2)
  await context('code','pin')
  await tab('code').locator('.pinmark').waitFor()
  await context('code')
  assert.ok(await item('close').isDisabled())
  await page.keyboard.press('Escape')
  await context('kb','right')
  assert.equal(await tab('bots').count(),0)
  assert.equal(await tab('code').count(),1)
  await context('exprec','others')
  assert.equal(await group('exprec').locator('.gtab').count(),2)
  assert.equal(await tab('kb').count(),0)
  await context('code','pin')
  await tab('code').hover()
  await tab('code').locator('[data-act="closeTab"]').waitFor()
  await context('code','close')
  assert.equal(await group('exprec').locator('.gtab').count(),1)

  // A copied link carries the tab only. Opening it from another document or
  // a hash change reuses a tab, never a project, query parameter or script.
  await context('queue','link')
  const link=await page.evaluate(()=>window.copied)
  assert.equal(link,origin+'/#research/queue')
  await page.goto(link,{waitUntil:'domcontentloaded'})
  await select.waitFor()
  await active('queue').waitFor()
  await group('queue').locator('[data-live-queue]').waitFor()
  assert.equal(await tab('queue').count(),1)
  const follow=hash=>page.evaluate(next=>new Promise(resolve=>{
    window.addEventListener('hashchange',()=>requestAnimationFrame(()=>resolve()),{once:true})
    location.hash=next
  }),hash)
  await follow('#research/kb')
  await active('kb').waitFor()
  await group('kb').locator('[data-live-library]').waitFor()
  for (const invalid of ['#admin/queue','#research/constructor','#research/notapanel','#research/queue?project=other',
    '#research/kb/other','#research/%2Fqueue','#research/__proto__']) {
    await follow(invalid)
    assert.ok(await active('kb').isVisible())
  }
  await follow('#cal')
  await active('cal').waitFor()
  await context('cal','link')
  assert.equal(await page.evaluate(()=>window.copied),origin+'/#daily/cal')
  await follow('#learning/shelf')
  await active('shelf').waitFor()
  await context('shelf','link')
  assert.equal(await page.evaluate(()=>window.copied),origin+'/#learning/shelf')
  await follow('#research/exprec')
  await active('exprec').waitFor()
  await page.locator('[data-live-archive] h2').filter({hasText:'声学'}).waitFor()
  assert.equal(await tab('exprec').count(),1)
  assert.deepEqual(errors,[])
  console.log('PASS research tabs: nine live panels, responsive layout, touch, menus, split, drag, fullscreen and links')
} finally {
  await browser.close()
}
