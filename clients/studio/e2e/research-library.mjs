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
  const fixture = window.fixture = {scope:hub,paths:[],writes:[],updates:[],links:[],opened:[],bodies:[]}
  const researchId = value => typeof value === 'string' && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(value)
  const liveResearchScope = () => fixture.scope
  const liveResearchVariant = key => key===id(10) ? {idea:'light',slug:'rgb'} : null
  const liveResearchOpenVariant = key => fixture.opened.push(key)
  const row = {scope_id:hub,version:1}
  const docs = fixture.docs = [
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
        if (scope===other && url.pathname==='/v1/research/candidates') return fixture.drafts ?? []
        if (scope===other && url.pathname.endsWith('/target')) return fixture.same ?? null
        if (scope===other && url.pathname.startsWith('/v1/research/candidates/')) return {...fixture.drafts[0],proposal:{kind:'domain',
          name:'3DSSG 划分',summary:'训练与验证场景数',text:'# 说明\\n训练 **1061** 个 <img src=x>\\n\\n|年份|简称|开源|引用|贡献与地位|\\n|-|-|-|-|-|\\n|2020|SGPN|部分：数据在作者主页，代码用另一篇论文的复现，权重没有公开，需要自己训练|395|'+'开启三维语义关系预测，提出数据集、任务和首个基线，'.repeat(4)+'|'}}
        if (scope===other) return fixture.made ? url.pathname.endsWith('/docs') ? [fixture.made] : [] : []
        if (scope!==hub) throw new Error('scope')
        if (url.pathname==='/v1/research/candidates') return []
        if (url.pathname==='/v1/research/queue') return {scope_id:hub,revision:0,queued:[],running:[],recent:[]}
        if (url.pathname==='/v1/research/docs') return docs
        if (url.pathname==='/v1/research/findings') return [fixture.invalid?{...finding,scope_id:other}:finding]
        if (url.pathname==='/v1/research/claims') return [{...claim}]
      }
      if (path==='/v1/library/'+id(39)) return {id:id(39),version:4,name:'提交约定.md'}
      const entries = [12,13,14].map(n=>({id:id(n),name:n===12?'光谱文献':n===13?'手册测试':'private-doc',
        scope_id:n===14?other:hub,format:n===12?'richtext':'markdown'}))
      if (url.pathname==='/v1/documents' && url.searchParams.get('scope_id')===hub) return {items:entries}
      for (const entry of entries) if (path==='/v1/documents/'+entry.id)
        return {...entry,library_item_id:entry.id,snapshot_version_id:id(11),snapshot_seq:2,seq:3}
      throw new Error('unexpected')
    },
    async req(method,path,body) {
      fixture.writes.push({method,path,body})
      return {id:id(40),seq:1}
    },
    async post(path,body) {
      if (path!=='/v1/research/lookup') {
        fixture.writes.push({method:'POST',path,body})
        if (path==='/v1/documents') return {id:id(40),name:body.name+'.md',seq:0,library_item_id:id(39)}
        if (path==='/v1/research/docs') {
          if (fixture.writes.length===2) throw {status:500}
          fixture.made = {id:id(41),scope_id:body.scope,version:1,code:'D-01',entry_id:body.entry_id,kind:body.kind,summary:body.summary}
          return fixture.made
        }
        if (path==='/v1/research/findings') return {id:id(42)}
        if (path.endsWith('/apply')) {
          if (!fixture.applied++) throw {status:422,details:{reason:'资料里已有同名文档，请让 Bot 换个名字'}}
          fixture.drafts = []
          return {applied:{doc_id:id(41),code:'D-01'}}
        }
        if (path.endsWith('/decide')) { fixture.drafts = []; return {} }
        throw new Error('post')
      }
      fixture.links.push({path,body})
      const items = body.kind==='doc' ? [
        {kind:'variant',id:id(10)}, {kind:'variant',id:id(99)}, {kind:'claim',id:claim.id},
        {kind:'finding',id:id(100),title:'private-other'}, {kind:'run',id:id(32),title:'private-run',scope_id:other},
      ] : []
      return {scope:fixture.invalidLinks?other:hub,operation:'research.backlinks',items}
    },
    async patch(path,body) {
      if (path==='/v1/library/'+id(39)) { fixture.writes.push({method:'PATCH',path,body}); return {...body,version:5} }
      if (path.includes('/findings/')) { Object.assign(finding,body,{version:finding.version+1}); return {...finding} }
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
// The view is a module of its own; here it is installed from its source, without the network.
const view = read('../src/library-view.js').replace('/*@MARKDOWN@*/',() => read('../src/markdown.js')).replace('/*@DIFF@*/',() => read('../src/line-diff.js')).replace('export function','function') + `
  const learningResearchPath = '', researchProjects = new Map(), researchRevision = () => true, activateLearning = null
  let learningRuntime = null
  libraryLoad = () => { libraryView ??= mountLibrary({API,LIVE,S,libraryChip,libraryTitle,esc,ic,hlq,uiState,toast,researchId,researchRevision,liveResearchScope,
    liveResearchVariant,researchProjects,activateLearning,library:()=>researchLibrary,learning:()=>learningRuntime,chaptersPath:'',variants:()=>({ideas:new Map([[9,{slug:'light'}]]),variants:new Map([[1,{id:'v-1',idea_id:9,slug:'rgb',title:'仅颜色'}]])}),
    libraryKinds,libraryStates,libraryChecks,libraryTypes,libraryCurrent,libraryKey,libraryDoc,libraryRead,libraryFetch,libraryPaint}) }
`
const js = read('../src/app.js').replace('/*@LIVE@*/',()=>
  read('../src/research-kept.js') + read('../src/research-queue.js')
    .replace("import('/studio/queue-parts.js?v=__QUEUE_TAG__')", () => '(async () => { ' + read('../src/queue-parts.js').replace('export function', 'function') + ' return { mountQueue } })()')
  +'\n'+read('../src/research-library.js')+'\n'+view+setup)
const browser = await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const page = await browser.newPage({offline:true,serviceWorkers:'block',viewport:{width:1600,height:980}})
  const errors = []
  page.setDefaultTimeout(4500)
  page.on('pageerror',e=>{ errors.push(e.message); console.error(e.stack) })
  await page.route('**/*',route=>route.abort())
  await page.setContent(shell)
  await page.addStyleTag({content:read('../src/app.css') + read('../src/library-view.css')})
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
  assert.equal(await panel.locator('.xbody [data-library-entry]').count(),1)
  assert.match(await panel.locator('.xbody').innerText(), /待解决/)
  await panel.locator('[data-library-state=verified]').click()
  assert.equal(await panel.locator('[data-library-state=verified]').getAttribute('aria-pressed'),'true')
  assert.match(await entry('F-01').innerText(),/已验证/)
  await panel.locator('[data-kb=edit]').click()
  const dialog = page.locator('dialog.kbd')
  await dialog.locator('textarea').fill('# 采样\n\n- 甲\n- **乙** <img src=x>\n\n| 列 | 值 |\n|---|---|\n| a | `b|` |\n\n[站点](https://example.org) [坏](javascript:alert(1)) 见 [[C-03]] 与 [[F-77]]')
  await dialog.locator('[data-preview]').click()
  assert.equal(await dialog.locator('.pv li').count(),2)
  await dialog.getByRole('button',{name:'保存'}).click()
  await dialog.waitFor({state:'detached'})
  const text = panel.locator('.xbody')
  await text.locator('li').first().waitFor()
  assert.equal(await text.locator('h3').count(),0) // It repeated the title.
  assert.equal(await text.locator('table td').count(),2)
  assert.equal(await text.locator('img').count(),0)
  assert.deepEqual(await text.locator('a').evaluateAll(a=>a.map(x=>x.getAttribute('href'))),['https://example.org'])
  assert.equal(await text.locator('.lk').count(),1)
  assert.match(await text.innerText(),/\[\[F-77\]\]/)
  await panel.locator('[data-kb=only][data-id=claim]').click()
  assert.equal(await panel.locator('.kbi').count(),1)
  await panel.locator('[data-kb=only][data-id=all]').click()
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
  assert.equal(await panel.locator('.xnav').isVisible(),false)
  await panel.locator('[data-kb=new][data-id=manual]').click()
  await dialog.locator('[data-make=claim]').click()
  await page.locator('dialog.kbd:not([open])').waitFor({state:'detached'})
  await dialog.locator('[name=statement]').waitFor()
  await dialog.locator('[data-make=manual]').click()
  await page.locator('dialog.kbd:not([open])').waitFor({state:'detached'})
  await dialog.locator('[name=name]').fill('提交约定')
  await dialog.locator('textarea').fill('先查显存')
  await dialog.getByRole('button',{name:'保存'}).click()
  await dialog.getByText('没有确认保存，请重试。').waitFor()
  await dialog.locator('[name=name]').fill('更新约定')
  await dialog.locator('textarea').fill('先查显存。')
  await dialog.getByRole('button',{name:'保存'}).click()
  await dialog.waitFor({state:'detached'})
  assert.deepEqual(await page.evaluate(()=>fixture.writes.map(w=>[w.method,w.path.split('/').at(-1),w.body.text ?? w.body.name ?? w.body.kind])),
    [['POST','documents','先查显存'],['POST','docs','manual'],['PATCH','00000027-0000-4000-8000-000000000000','更新约定.md'],['PUT','text','先查显存。'],['POST','docs','manual']])
  assert.deepEqual(await page.evaluate(()=>fixture.writes[2].body), {version:4,name:'更新约定.md'})
  await panel.locator('.kbi').waitFor()

  // A Bot's draft waits in the library; it is read as a page and kept or dropped here.
  const drafted = () => page.evaluate(()=>{ fixture.applied=0; fixture.writes=[]; fixture.drafts=[{id:'0000004b-0000-4000-8000-000000000000',scope_id:fixture.scope,
    bot_id:'b',tool:'research.doc.draft',status:'pending',version:1,created_at:'2026-12-22T03:00:00Z'}] })
  await drafted(); await refresh()
  await panel.getByText('待你确认').waitFor()
  await panel.locator('[data-kb=draft]').click()
  await panel.getByRole('heading',{name:'3DSSG 划分'}).waitFor()
  assert.equal(await panel.locator('.kbmd b').innerText(),'1061')
  assert.equal(await panel.locator('.kbmd img').count(),0)
  // A wide table scrolls inside its frame; a year is never broken into digits, and prose has room.
  const [prose,frame] = await panel.locator('.kbmd .kbtw').evaluate(box => [box.querySelector('td:last-child').offsetWidth,box.offsetWidth <= box.parentElement.offsetWidth])
  assert.equal(await panel.locator('.kbmd .kbtw td').first().evaluate(td => { const r = document.createRange(); r.selectNodeContents(td); return new Set([...r.getClientRects()].map(x => Math.round(x.top))).size }),1)
  assert.ok(prose >= 200 && frame,'column widths ' + prose)
  if (process.env.SHOTS) await page.screenshot({path:process.env.SHOTS + '/draft.png'})
  await panel.getByRole('button',{name:'存进研究库'}).click()
  await panel.getByText('资料里已有同名文档').waitFor()   // A draft that cannot be kept stays, with the reason.
  await panel.getByRole('button',{name:'存进研究库'}).click()
  await panel.getByText('待你确认').waitFor({state:'detached'})
  await panel.locator('.kbi.on').waitFor()
  assert.deepEqual(await page.evaluate(()=>fixture.writes.at(-1).body),{scope:await page.evaluate(()=>fixture.scope),version:1})
  await drafted(); await refresh()
  await panel.locator('[data-kb=draft]').click()
  await Promise.all([page.waitForEvent('dialog').then(d => d.accept()), panel.getByRole('button',{name:'不要'}).click()])
  await panel.getByText('待你确认').waitFor({state:'detached'})
  assert.deepEqual(await page.evaluate(()=>[fixture.writes.at(-1).path.split('/').at(-1),fixture.writes.at(-1).body.status]),['decide','rejected'])

  // The library has a document of that name: see what changes, then a new version of it or one beside it (0019 §9).
  const saveAs = async (name,button) => {
    await drafted(); await page.evaluate(()=>{ fixture.applied=1; fixture.same={doc_id:'00000029-0000-4000-8000-000000000000',code:'D-01',name:'3DSSG 划分',seq:4,
      text:'# 说明\n旧的一行\n训练 **1061** 个 <img src=x>\n\n'+Array.from({length:30},(_,i)=>'第 '+i+' 行').join('\n')} }); await refresh()
    await panel.locator('[data-kb=draft]').click()
    await panel.getByText('研究库里已有 D-01').waitFor()
    assert.equal(await panel.getByRole('button',{name:'存进研究库'}).count(),0)
    if (name==='update') {
      await panel.getByRole('button',{name:'看改动'}).click()
      assert.match(await panel.locator('.kbdiff del').allInnerTexts().then(x=>x.join('|')),/^旧的一行\|/)
      assert.equal(await panel.locator('.kbdiff p',{hasText:'训练 **1061** 个 <img src=x>'}).count(),1)
      if (process.env.SHOTS) await page.screenshot({path:process.env.SHOTS + '/draft-changes.png'})
      await panel.getByRole('button',{name:/合并两份/}).click()
      assert.match(await panel.locator('.kbback textarea').inputValue(),/D-01「3DSSG 划分」合并成一份/)
      await panel.locator('.kbback').getByRole('button',{name:'取消'}).click()
    }
    await panel.getByRole('button',{name:button}).click()
    await panel.getByText('待你确认').waitFor({state:'detached'})
    return page.evaluate(()=>{ const {scope,...sent}=fixture.writes.at(-1).body; return sent })
  }
  assert.deepEqual(await saveAs('update','更新 D-01'),{version:1,save:'update',seq:4})
  assert.deepEqual(await saveAs('copy','另存一份'),{version:1,save:'copy'})

  // A new finding can name the experiment it rests on.
  await panel.locator('[data-kb=new]').first().click()
  await dialog.locator('[data-make=finding]').click()
  await dialog.locator('[name=title]').fill('颜色更稳')
  await dialog.locator('[name=proof]').selectOption({label:'light / rgb · 仅颜色'})
  if (process.env.SHOTS) await page.screenshot({path:process.env.SHOTS + '/finding.png'})
  await dialog.getByRole('button',{name:'保存'}).click()
  await dialog.waitFor({state:'detached'})
  assert.deepEqual(await page.evaluate(()=>fixture.writes.at(-1).body.evidence),[{kind:'variant',id:'v-1'}])
  assert.deepEqual(errors,[])
  console.log('PASS research library: snapshots, Markdown, forms, links, manual, search, conflicts, project isolation')
} finally {
  await browser.close()
}
