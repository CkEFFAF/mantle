// V-07, offline. Exercise the real gallery and owner review over intercepted requests.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser = await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const context = await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1360,height:870}})
  const page = await context.newPage()
  page.setDefaultTimeout(12000)
  const errors = [], writes = []
  page.on('pageerror',err=>{errors.push(err.message); console.error(err.stack)})
  const raw = '<img src=x onerror="throw Error(1)">'
  const sessions = {user_id:'owner',csrf_token:'csrf'}
  const book = {id:'book',title:'书籍',space_id:'alpha',status:'done',goal:'research',desc:'教材'}
  const chapter = {id:'ch',book_id:'book',idx:0,title:'章节',version:1,status:'draft',node_ids:[]}
  const section = {id:'sec',chapter_id:'ch',title:'小节',idx:0,revision:1,version:1,authors:[],read_at:null,
    review:'pending',feedback:'',blocks:[{t:'fig',visual_id:'one',caption:'第一张图'}]}
  const data = {
    '/v1/auth/session':sessions,
    '/v1/me':{username:'owner'},
    '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>({key,bot_ids:[],scope_id:key,hub_id:key})),
    '/v1/daily/calendar':{events:[],marks:[]},
    '/v1/duties':{},
    '/v1/learning/shelf':[book],'/v1/learning/books/book':{book,chapters:[chapter]},
    '/v1/learning/chapters/ch':{chapter,sections:[section]},
    '/v1/learning/spaces':['alpha','beta','empty'].map(id=>({id,title:id,kind:'research'})),
    '/v1/learning/graph':{nodes:[],memberships:[],links:[],suggestions:[]},
  }
  function entry(id,space='alpha',status='candidate') {
    return {id,space_id:space,key:id,title:id+raw,kind:'flow',version:3,status,executor:raw,
      origin:'agent',reject_reason:'',node_ids:[],
      spec:{story:{idea:'一件事'+raw,example:'一个框',beats:[{who:'框',does:'出现',change:'多了一个框'}]},renderer:'1',components:[{id:'x',type:'box',text:'box'}],steps:[{say:'step'}]},
      explanation:{what:'about'+raw,legend:[['q','q']],steps:['step'],myths:['a','b'],remember:'one',quiz:{q:'q',a:'a'}}}
  }
  const lists = {
    alpha:[entry('one'),entry('two'),entry('three'),entry('old','alpha','rejected'),
      {...entry('lab','alpha','approved'),kind:'lab'}],
    beta:[entry('other','beta')], empty:[],
  }
  const files = {'/':'index.html','/studio/app.css':'app.css','/studio/app.js':'app.js',
    '/studio/visual-player.html':'visual-player.html','/studio/visual-player.js':'visual-player.js'}
  const path = '/v1/learning/visuals'
  let blocked, forged = false, conflict = true
  const hold = suffix=>{
    let release
    const wait = new Promise(resolve=>{release=resolve})
    const match = r=>r.url().endsWith(suffix)
    blocked = {suffix,wait}
    return {release,requested:page.waitForRequest(match),received:page.waitForResponse(match)}
  }
  await page.route('**/*',async route=>{
    const req = route.request(), {origin,pathname,searchParams} = new URL(req.url())
    if (origin!=='https://mantle.invalid') return route.abort()
    const learningAsset = fulfillLearningAsset(route)
    if (learningAsset) return learningAsset
    const file = files[pathname]
    if (file) {
      if (blocked && req.url().endsWith(blocked.suffix)) {
        const next = blocked; blocked = null
        await next.wait
      }
      return route.fulfill({body:readFileSync(new URL('../dist/'+file,import.meta.url)),
        headers:pathname==='/'?{'Content-Security-Policy':"script-src 'self'; frame-src 'self'; object-src 'none'"}:{},
        contentType:file.endsWith('html')?'text/html; charset=utf-8':file.endsWith('css')?'text/css':'application/javascript'})
    }
    if (pathname==='/studio/boot.js') return route.fulfill({body:'',contentType:'application/javascript'})
    if (pathname===path) {
      const space = searchParams.get('space')
      assert.ok(Object.hasOwn(lists,space))
      const rows = structuredClone(forged ? lists.beta : lists[space])
      if (blocked && req.url().endsWith(blocked.suffix)) {
        const next = blocked; blocked = null
        rows[0].title = 'obsolete response'
        await next.wait
      }
      return route.fulfill({json:rows})
    }
    if (pathname.startsWith(path+'/') && pathname.endsWith('/decide')) {
      const id = pathname.split('/').at(-2)
      const row = lists.alpha.find(v=>v.id===id)
      const body = req.postDataJSON()
      writes.push([req.method(),id,body,req.headers()['x-csrf-token']])
      if (blocked && req.url().endsWith(blocked.suffix)) {
        const next = blocked; blocked = null
        await next.wait
      }
      if (id==='three' && conflict) {
        row.version++
        row.title = '版本已更新'
        conflict = false
        return route.fulfill({status:409,json:{error:{code:'state_conflict'}}})
      }
      if (body.version!==row.version) return route.fulfill({status:409,json:{}})
      row.version++
      row.status = body.action==='approve'?'approved':'rejected'
      return route.fulfill({json:row})
    }
    return route.fulfill({json:data[pathname]??[]})
  })
  const gallery = page.locator('[data-live-visuals]')
  const tile = id=>gallery.locator('[data-vis-id="'+id+'"]')
  const action = (name,root=gallery)=>root.locator('[data-vis="'+name+'"]')
  const select = gallery.locator('[data-vis-space]')
  const player = 'iframe[data-mode="sheet"]'
  const sheet = gallery.frameLocator(player)
  async function readySheet() {
    await sheet.getByText('分镜预览',{exact:true}).waitFor()
    const height = await sheet.locator('main').evaluate(el=>Math.ceil(el.getBoundingClientRect().height))
    const expected = Math.max(80,Math.min(1800,height+2))+'px'
    await page.waitForFunction(([selector,size])=>
      document.querySelector('[data-live-visuals] '+selector)?.style.height===size,[player,expected])
    return expected
  }
  const preview = async id=>{
    await action('preview',tile(id)).click()
    await sheet.getByText('分镜预览',{exact:true}).waitFor()
  }
  await page.addInitScript(()=>{
    if (window!==window.top) return
    localStorage.setItem('mwb.lay13.learning',JSON.stringify({name:'自定义',root:{t:'split',id:'split',dir:'row',r:0.5,
      a:{t:'grp',id:'reader',tabs:['shelf','book'],act:'shelf'},
      b:{t:'grp',id:'vis',tabs:['visuals'],act:'visuals'}}}))
    localStorage.setItem('mwb.asst','false')
  })
  await page.goto('https://mantle.invalid/#research/visuals')
  await page.locator('[data-vis-learning]').click()
  await page.goto('https://mantle.invalid/#learning/visuals')
  await page.locator('.shelf [data-id="book"]').click()
  const reader = page.locator('[data-live-book]')
  await reader.locator('[data-pending-figure]').waitFor()
  await reader.getByText('有误',{exact:true}).click()
  const feedback = reader.locator('[data-feedback]')
  await feedback.fill('未提交的反馈')
  await tile('one').waitFor()
  assert.equal(await gallery.locator('.cand').count(),3)
  assert.equal(await tile('old').count(),0)
  assert.ok((await tile('one').innerText()).includes(raw))
  assert.equal(await gallery.locator('img').count(),0)
  await action('filter').filter({hasText:'交互实验'}).click()
  assert.equal(await gallery.locator('.vcard').count(),1)
  await action('filter').filter({hasText:'全部'}).click()
  await action('theme').filter({hasText:'黑板'}).click()
  await page.locator('[data-live-visuals].dark-board').waitFor()
  assert.equal(await action('approve').count(),0)
  await preview('one')
  // The storyboard stands under the pictures as plain text, whatever a bot wrote in it.
  assert.deepEqual(await sheet.locator('.beat').allInnerTexts(),['讲什么 · 一件事'+raw,'例子 · 一个框','第 1 步 · 框 出现 → 多了一个框'])
  await action('back').waitFor()
  await gallery.locator('iframe').first().waitFor({state:'attached'})
  const approve = hold('/one/decide')
  await action('approve',tile('one')).click()
  await approve.requested
  assert.ok(await action('approve',tile('one')).isDisabled())
  const original = await feedback.elementHandle()
  approve.release()
  await approve.received
  await tile('one').getByText('播放',{exact:true}).waitFor()
  assert.equal(await action('approve',tile('one')).count(),0)
  await reader.locator('iframe[data-live-visual="one"]').waitFor()
  assert.equal(await original.evaluate(el=>el.isConnected),true)
  assert.equal(await feedback.inputValue(),'未提交的反馈')
  await preview('two')
  await action('reason',tile('two')).click()
  const reason = tile('two').locator('[data-vis-reason]')
  await reason.fill('请修改 '+raw)
  const previousHeight = await readySheet()
  const themeReply = hold(await gallery.locator(player).getAttribute('src'))
  await action('theme').filter({hasText:'白板'}).click()
  await themeReply.requested
  const waitingHeight = await gallery.locator(player).evaluate(frame=>frame.style.height)
  themeReply.release()
  await themeReply.received
  assert.equal(waitingHeight,previousHeight)
  assert.equal(await reason.inputValue(),'请修改 '+raw)
  await action('reject',tile('two')).click()
  await tile('two').waitFor({state:'detached'})
  await preview('three')
  await action('approve',tile('three')).click()
  await tile('three').getByText('版本已更新').waitFor()
  assert.deepEqual(writes,[
    ['POST','one',{action:'approve',version:3},'csrf'],
    ['POST','two',{action:'reject',version:3,reason:'请修改 '+raw},'csrf'],
    ['POST','three',{action:'approve',version:3},'csrf'],
  ])
  await preview('three')
  await action('approve',tile('three')).click()
  await action('approve',tile('three')).waitFor({state:'detached'})
  assert.equal(writes.at(-1)[2].version,4)

  // A late A response may not replace the active B, or win after returning to A.
  const late = hold(path+'?space=alpha')
  await action('reload').click()
  await late.requested
  await select.selectOption('beta')
  await tile('other').waitFor()
  assert.equal(await tile('one').count(),0)
  await select.selectOption('alpha')
  await tile('one').waitFor()
  late.release()
  await late.received
  await select.selectOption('empty')
  await gallery.getByText('暂无图解').waitFor()
  await select.selectOption('alpha')
  assert.equal((await gallery.innerText()).includes('obsolete response'),false)
  forged = true
  await action('reload').click()
  await gallery.getByText('重试',{exact:true}).waitFor()
  assert.equal(await gallery.locator('.vcard').count(),0)
  forged = false
  await gallery.getByText('重试',{exact:true}).click()
  await tile('one').waitFor()
  await select.selectOption('beta')
  await tile('other').waitFor()
  await preview('other')
  sessions.user_id = 'new-owner'
  lists.beta = []
  const reload = page.waitForEvent('framenavigated',frame=>frame===page.mainFrame())
  await action('approve',tile('other')).click()
  await reload
  await tile('one').waitFor()
  await select.selectOption('beta')
  await gallery.getByText('暂无图解').waitFor()
  assert.equal(writes.length,4)
  assert.deepEqual(errors,[])
  console.log('Learning visual library, decisions, conflict and owner isolation passed')
} finally { await browser.close() }
