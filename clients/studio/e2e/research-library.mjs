// Offline research library in the real docking shell. No credentials, server or clipboard.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const read = path => readFileSync(new URL(path, import.meta.url),'utf8')
const shell = read('../../../docs/design/prototypes/research-workspace.html')
  .replace(/<(style|script)>[\s\S]*?<\/\1>/g, '').replace(/<link[^>]*>/g, '')
const setup = `
  S.ws = 'research'; S.lay.research = G('queue','kb'); S.asst = false
  const id = n => n.toString(16).padStart(8,'0')+'-0000-4000-8000-000000000000'
  const LIVE = {on:false,uid:id(1)}
  const hub = 'user:'+LIVE.uid+'/domain:research/project:hub'
  const other = hub.replace(':hub',':other')
  const fixture = window.fixture = {scope:hub,paths:[],updates:[],links:[],opened:[],bodies:[]}
  const researchId = value => typeof value === 'string' && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(value)
  const liveResearchScope = () => fixture.scope
  const liveResearchVariant = key => key===id(10) ? {idea:'light',slug:'rgb'} : null
  const liveResearchOpenVariant = key => fixture.opened.push(key)
  const row = {scope_id:hub,version:1}
  const docs = [
    {...row,id:id(2),code:'D-01',entry_id:id(12),kind:'domain',bot_onboarding:true,summary:'初步分析'},
    {...row,id:id(3),code:'M-02',entry_id:id(13),kind:'manual',bot_onboarding:false,summary:'实验约定'},
    {...row,id:id(4),code:'D-09',entry_id:id(14),kind:'domain',summary:'private-summary'},
  ]
  const finding = {...row,id:id(5),code:'F-01',kind:'problem',status:'open',title:'采样',body:'待解决 [[C-03]]'}
  const claim = {...row,id:id(6),code:'C-03',status:'unverified',statement:'复现实验',note:'保留原文',anchor:'第六页'}
  const API = {
    async get(path) {
      fixture.paths.push(path)
      const url = new URL(path,'https://mantle.invalid')
      if (url.pathname.startsWith('/v1/research/')) {
        const scope = url.searchParams.get('scope')
        if (scope===other) return []
        if (scope!==hub) throw new Error('scope')
        if (url.pathname==='/v1/research/queue') return {scope_id:hub,revision:0,queued:[],running:[],recent:[]}
        if (url.pathname==='/v1/research/docs') return docs
        if (url.pathname==='/v1/research/findings') return [fixture.invalid?{...finding,scope_id:other}:finding]
        if (url.pathname==='/v1/research/claims') return [{...claim}]
      }
      const entries = [12,13,14].map(n=>({id:id(n),name:n===12?'光谱文献':n===13?'手册测试':'private-doc',
        scope_id:n===14?other:hub,format:n===12?'richtext':'markdown'}))
      if (url.pathname==='/v1/documents' && url.searchParams.get('scope_id')===hub) return {items:entries}
      for (const entry of entries) if (path==='/v1/documents/'+entry.id)
        return {...entry,library_item_id:entry.id,snapshot_version_id:id(11),snapshot_seq:2,seq:3}
      throw new Error('unexpected')
    },
    async post(path,body) {
      fixture.links.push({path,body})
      const items = body.kind==='doc' ? [
        {kind:'variant',id:id(10)}, {kind:'variant',id:id(99)}, {kind:'claim',id:claim.id},
        {kind:'finding',id:id(100),title:'private-other'}, {kind:'run',id:id(32),title:'private-run',scope_id:other},
      ] : []
      return {scope:fixture.invalidLinks?other:hub,operation:'research.backlinks',items}
    },
    async patch(path,body) {
      fixture.updates.push({path,body})
      if (fixture.updates.length===1) {
        Object.assign(claim,{status:'partial',version:2,note:'另一窗口的说明'})
        throw {status:409,message:'private-error'}
      }
      Object.assign(claim,body,{version:3})
      return {...claim}
    }
  }
  const fetch = async (url,options) => {
    fixture.bodies.push(url)
    if (!url.endsWith('?version='+id(11)) || options.redirect!=='error') throw new Error('version')
    if (fixture.empty && url.includes(id(13))) return options.headers?.Range ?
      new Response('',{status:416}) : new Response('',{status:200,headers:{'Content-Length':'0'}})
    if (fixture.delay) await new Promise(resolve=>{fixture.resolve=resolve})
    const text = url.includes(id(13)) ? '提交手册 [[F-01]] <img src=x>' :
      JSON.stringify({format:'mantle.richtext.v1',body:{type:'doc',content:[
        {type:'paragraph',content:[{type:'text',text:'原始正文 <script>invalid</script> [[F-01]]'}]}]}})
    return new Response(text,{status:206,headers:{'Content-Length':String(new TextEncoder().encode(text).length)}})
  }
  PANEL_EXTRA.kb = liveLibraryPanel
  PANEL_EXTRA.queue = liveQueuePanel
  const oldMain = renderMain
  renderMain = () => {oldMain();liveLibraryBind()}
  fixture.switchProject = () => {fixture.scope=other;liveLibraryReset();renderMain()}
  liveQueueBind()
  void liveQueueLoad(hub)
`
const js = read('../src/app.js').replace('/*@LIVE@*/',()=>
  read('../src/research-kept.js') + read('../src/research-queue.js')+'\n'+read('../src/research-library.js')+'\n'+setup)
const browser = await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const page = await browser.newPage({offline:true,serviceWorkers:'block',viewport:{width:1600,height:980}})
  const errors = []
  page.setDefaultTimeout(4500)
  page.on('pageerror',e=>{ errors.push(e.message); console.error(e.stack) })
  await page.route('**/*',route=>route.abort())
  await page.setContent(shell)
  await page.addStyleTag({content:read('../src/app.css')})
  await page.addScriptTag({content:js})
  const panel = page.locator('[data-live-library]')
  const entry = code => panel.locator('.kbi').filter({hasText:code})
  const check = status => panel.locator('[data-library-check="'+status+'"]')
  const refresh = () => panel.locator('[data-library-refresh]').click()
  await page.locator('[data-act=actTab][data-pid=kb]').click()
  await panel.getByText(/原始正文/).waitFor()
  assert.equal(await panel.locator('script,img').count(),0)
  assert.match(await panel.innerText(), /有更新尚未生成快照/)
  assert.doesNotMatch(await panel.innerHTML(), /private-|edge-pool|3DSSG/)
  assert.equal(await panel.locator('[data-library-variant]').count(),1)
  await panel.locator('[data-library-variant]').click()
  assert.equal(await page.evaluate(()=>fixture.opened.length),1)
  assert.deepEqual(await page.evaluate(()=>fixture.links[0]),{
    path:'/v1/research/lookup',body:{operation:'research.backlinks',kind:'doc',
      scope:'user:00000001-0000-4000-8000-000000000000/domain:research/project:hub',
      id:'00000002-0000-4000-8000-000000000000'},
  })
  const search = panel.locator('[data-search=kb]')
  await search.fill('采样')
  assert.equal(await panel.locator('.kbi').count(),1)
  await search.fill('edge-pool')
  assert.equal(await panel.locator('.kbi').count(),0)
  await search.fill('')
  await panel.locator('.xbody + section .lk-find').click()
  assert.match(await panel.locator('.xbody').innerText(), /待解决/)
  await entry('C-03').click()
  await check('consistent').click()
  await panel.getByRole('alert').waitFor()
  assert.match(await panel.innerText(), /核验已被修改/)
  assert.doesNotMatch(await panel.innerHTML(), /private-/)
  assert.equal(await check('partial').getAttribute('aria-pressed'),'true')
  await check('consistent').click()
  assert.equal(await check('consistent').getAttribute('aria-pressed'),'true')
  const path = '/v1/research/claims/00000006-0000-4000-8000-000000000000'
  assert.deepEqual(await page.evaluate(()=>fixture.updates),[
    {path,body:{status:'consistent',version:1,note:'保留原文'}},
    {path,body:{status:'consistent',version:2,note:'另一窗口的说明'}},
  ])
  await entry('D-09').click()
  await panel.getByText(/无法读取已保存/).waitFor()
  assert.doesNotMatch(await panel.innerHTML(), /private-/)
  assert.equal(await page.evaluate(()=>fixture.bodies.some(p=>p.includes('0000000e-'))),false)
  await page.locator('[data-act=actTab][data-pid=queue]').click()
  await page.locator('[data-rq=manual]').click()
  await panel.getByText(/提交手册/).waitFor()
  assert.equal(await panel.locator('img').count(),0)
  await page.evaluate(()=>{fixture.empty=true})
  await refresh()
  await panel.getByText('空白文档').waitFor()
  await page.evaluate(()=>{fixture.invalidLinks=true})
  await refresh()
  await panel.getByText(/反向链接读取失败/).waitFor()
  await page.evaluate(()=>{fixture.invalid=true})
  await refresh()
  await panel.getByText(/研究库读取失败/).waitFor()
  assert.equal(await panel.locator('.kbi').count(),0)
  await page.evaluate(()=>{fixture.invalid=false;fixture.invalidLinks=false;fixture.empty=false;fixture.delay=true})
  await refresh()
  await page.waitForFunction(()=>typeof fixture.resolve==='function')
  await page.evaluate(()=>{fixture.switchProject();fixture.resolve()})
  await panel.getByText('当前项目尚无研究资料。').waitFor()
  assert.doesNotMatch(await panel.innerHTML(), /原始正文|光谱文献|采样|提交手册/)
  assert.deepEqual(errors,[])
  console.log('PASS research library: snapshots, links, manual, search, conflicts, project isolation')
} finally {
  await browser.close()
}
