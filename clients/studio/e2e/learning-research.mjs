// The packaged Studio UI, without HTTP reaching any server.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const page=await browser.newPage({offline:true,serviceWorkers:'block',viewport:{width:1540,height:960}})
  page.setDefaultTimeout(6500)
  const errors=[],writes=[],reads=[]
  page.on('pageerror',err=>{errors.push(err.message);console.error(err.stack)})
  const uuid=n=>'11111111-2222-3333-4444-'+String(n).padStart(12,'0')
  const raw='</textarea><img src=x onerror="throw Error(1)">'
  const owner=uuid(1), a=uuid(2), b=uuid(3)
  const parent='user:'+owner+'/domain:research', project=parent+'/project:lab', other=parent+'/project:beta'
  const session={user_id:owner,csrf_token:'fixture'}
  const projectRow=id=>({id,title:id===project?'研究项目'+raw:'新项目',kind:'project',
    parent_id:parent,owner_kind:'user',owner_id:owner,status:'active'})
  const doc={kind:'doc',key:uuid(10),title:'入门指南'+raw,revision:12,onboarding:true,snapshot_version_id:uuid(11)}
  const finding={kind:'finding',key:uuid(20),title:'研究发现',revision:2,onboarding:false,snapshot_version_id:null}
  const items={[project]:[doc],[other]:[finding]}
  const sources=[{id:uuid(30),title:'旧版粘贴资料'}], origins=[]
  const graph={nodes:[{id:'n',label:'主干',known_state:'none',version:1}],links:[],suggestions:[],
    memberships:[{node_id:'n',role:'trunk',state:'joined'}]}
  const book={id:'book',space_id:a,title:'正式教材',goal:'research',status:'done',version:3}
  const chapter={id:'chapter',book_id:'book',idx:0,version:2,title:'学会归纳',status:'final'}
  const learning={spaces:[{id:a,title:'学习甲',kind:'research'},{id:b,title:'学习乙',kind:'work'}],
    graph,shelf:[book],'books/book':{book,chapters:[chapter]},
    'chapters/chapter':{chapter,sections:[{id:'sec',chapter_id:'chapter',idx:0,title:'这一节',version:1,
      revision:1,review:'ok',blocks:[{t:'sum',text:'归纳已知事实'}]}]},
    'chapters/chapter/changes':{sections:[{section_id:'sec',section_revision:1,edits:[],additions:[]}]}}
  const data={
    '/v1/auth/session':session,'/v1/me':{username:'fixture'},'/v1/daily/calendar':{events:[],marks:[]},
    '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>({key,bot_ids:[],
      scope_id:'user:'+owner+'/domain:'+key,hub_id:key==='research'?project:key})),
    '/v1/scopes':{items:[projectRow(project),projectRow(other),{...projectRow(parent+'/project:foreign'),owner_id:uuid(91)},
      {...projectRow(parent+'/project:archived'),status:'archived'}],next_cursor:null},
    '/v1/duties':{},
  }
  const files={'/':'index.html','/studio/app.css':'app.css','/studio/app.js':'app.js','/studio/library-view.js':'library-view.js','/studio/library-view.css':'library-view.css'}
  const prefix='/v1/learning/research/'
  let delayed,conflict=false,originFailure=false
  function hold(path) {
    let release
    const wait=new Promise(resolve=>{release=resolve})
    delayed={path,wait}
    const match=r=>new URL(r.url()).pathname===prefix+path
    return {release,sent:page.waitForRequest(match),received:page.waitForResponse(match)}
  }
  await page.route('**/*',async route=>{
    const req=route.request(),{origin,pathname:path,searchParams}=new URL(req.url())
    if (origin!=='https://mantle.invalid') return route.abort()
    const learningAsset = fulfillLearningAsset(route)
    if (learningAsset) return learningAsset
    if (files[path]) return route.fulfill({body:readFileSync(new URL('../dist/'+files[path],import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('css')?'text/css':'application/javascript'})
    if (path==='/studio/boot.js') return route.fulfill({body:'',contentType:'application/javascript'})
    const method=req.method(),body=req.postDataJSON()
    if (method!=='GET' && path!=='/v1/workspaces/bootstrap') writes.push({path,method,body,csrf:req.headers()['x-csrf-token']})
    if (path==='/v1/learning/sources' && method==='GET')
      return route.fulfill({json:searchParams.get('space')===a?sources:[]})
    if (!path.startsWith(prefix)) return route.fulfill({json:data[path]??learning[path.slice('/v1/learning/'.length)]??[]})
    const action=path.slice(prefix.length)
    if (method==='GET') reads.push(req.url())
    if (delayed?.path===action) { const gate=delayed;delayed=null;await gate.wait }
    if (action==='materials') return route.fulfill({json:items[searchParams.get('project_id')]??[]})
    if (action==='origins') return route.fulfill(originFailure?{status:503,json:{}}:
      {json:searchParams.get('space_id')===a?origins:[]})
    if (action==='sources') {
      if (conflict) return route.fulfill({status:409,json:{error:{code:'conflict'}}})
      const row=items[body.project_id][0]
      const source={id:uuid(40+origins.length),space_id:a,title:row.title,kind:'research',
        status:'ready',added_nodes:0,added_links:0,text:null}
      sources.unshift(source)
      origins.push({source_id:source.id,project_id:body.project_id,kind:row.kind,key:row.key,
        revision:row.revision,current_revision:row.revision,updated:false})
      return route.fulfill({status:201,json:source})
    }
    return route.abort()
  })
  const act=a=>page.locator('[data-act="'+a+'"]:visible').first()
  const root=page.locator('#limp'), selector=root.locator('[data-project]')
  const card=root.locator('[name=material]'), review=root.locator('[data-import-review]')
  const confirm=root.locator('[data-import-confirm]')
  const space=page.locator('.km2h [data-act=lcSelect]')
  const open=async()=>{
    await act('lImport').click()
    await root.locator('[data-s=research]').click()
    await selector.waitFor()
  }
  const wizard=async()=>{
    await act('lNew').click()
    await act('nwNext').click()
    return page.locator('#lnew .nwsrc')
  }
  const write=(project_id,row)=>({path:prefix+'sources',method:'POST',csrf:'fixture',
    body:{project_id,kind:row.kind,key:row.key,revision:row.revision,snapshot_version_id:row.snapshot_version_id,space_id:a}})
  await page.goto('https://mantle.invalid/#learning/kmap')
  await space.waitFor()
  const list=await wizard()
  assert.match(await list.innerText(),/旧版粘贴资料/)
  await act('nwClose').click()
  assert.deepEqual(reads,[])
  await act('lImport').click()
  const paste=root.locator('#impTa'),draft='尚未提交的个人资料不应该随研究材料上传。'+raw
  assert.equal(await paste.inputValue(),'')
  await paste.fill(draft)
  await act('impNext').click()
  await act('impBack').click()
  assert.equal(await paste.inputValue(),draft)
  assert.doesNotMatch(await root.innerText(),/Redis 八股|抽出的知识点/)
  // A file is read here and shown for review; it is not uploaded on its own.
  await root.locator('[data-s=file]').click()
  const chooser=root.locator('input[type=file]')
  await chooser.setInputFiles({name:'坏.md',mimeType:'text/markdown',buffer:Buffer.from([0xff,0xfe,0x00])})
  await root.getByText('读不出文字').waitFor()
  await chooser.setInputFiles({name:'x.docx',mimeType:'application/zip',buffer:Buffer.from('PK')})
  await root.getByText('只能读取 Markdown 或纯文本文件').waitFor()
  await chooser.setInputFiles({name:'笔记.md',mimeType:'text/markdown',buffer:Buffer.from('# 文件正文'+raw)})
  await paste.waitFor()
  assert.equal(await paste.inputValue(),'# 文件正文'+raw)
  await paste.fill(draft)
  await root.locator('[data-s=research]').click()
  await root.locator('[data-s=paste]').click()
  assert.equal(await paste.inputValue(),draft)
  await root.locator('[data-s=research]').click()
  assert.equal(await selector.locator('option').count(),3)
  assert.ok((await selector.innerText()).includes(raw))
  assert.doesNotMatch(await root.innerText(),/D-02|3DSSG|Edge-Aware|罕见关系/)
  const late=hold('materials')
  await selector.selectOption(project)
  await late.sent
  await selector.selectOption(other)
  await root.getByText(/研究发现/).waitFor()
  late.release()
  await late.received
  await card.check()
  await review.click()
  assert.match(await root.innerText(),/研究发现/)
  assert.doesNotMatch(await root.innerText(),/入门指南/)
  await root.locator('[data-import-back]').click()
  assert.deepEqual(writes,[])
  items[project]=[{...doc,snapshot_version_id:null}]
  await selector.selectOption(project)
  await root.locator('[role=alert]').waitFor()
  assert.equal(await card.count(),0)
  items[project]=[doc]
  await root.locator('[data-import-reload]').click()
  await card.check()
  assert.match(await root.innerText(),/Bot 入门文档 · 修订 12/)
  await review.click()
  assert.match(await root.innerText(),/学习甲/)
  assert.equal(await root.locator('img').count(),0)
  assert.deepEqual(writes,[])
  conflict=true
  await confirm.click()
  await root.getByText(/已变更或内容已导入/).waitFor()
  assert.ok(await review.isDisabled())
  assert.equal(await confirm.count(),0)
  assert.deepEqual(writes,[write(project,doc)])
  conflict=false
  const fresh={...doc,revision:13,snapshot_version_id:uuid(12)}
  items[project]=[fresh]
  await root.locator('[data-import-reload]').click()
  await card.check()
  await review.click()
  assert.match(await root.innerText(),/修订 13/)
  const saved=hold('sources')
  await confirm.evaluate(el=>{el.click();el.click()})
  await saved.sent
  assert.ok(await confirm.isDisabled())
  saved.release()
  await saved.received
  await root.waitFor({state:'detached'})
  assert.deepEqual(writes,[write(project,doc),write(project,fresh)])
  assert.ok(reads.includes('https://mantle.invalid'+prefix+'materials?project_id='+encodeURIComponent(project)))
  await open()
  await selector.selectOption(other)
  await card.check()
  await review.click()
  await confirm.click()
  await root.waitFor({state:'detached'})
  assert.deepEqual(writes[2],write(other,finding))
  // A document may have a newer snapshot without a different revision.
  origins[0].updated=true
  origins[1].current_revision=null
  await wizard()
  await list.getByText(/材料已更新/).waitFor()
  assert.match(await list.innerText(),/来源不可用/)
  assert.match(await list.innerText(),/仍使用原版本/)
  assert.ok((await list.innerText()).includes(raw))
  assert.equal(await list.locator('img').count(),0)
  assert.ok(reads.includes('https://mantle.invalid'+prefix+'origins?space_id='+a))
  await act('nwClose').click()
  originFailure=true
  await wizard()
  await list.getByText(/暂时无法核对来源/).first().waitFor()
  assert.doesNotMatch(await list.innerText(),/材料已更新/)
  await act('nwClose').click()
  originFailure=false
  await page.locator('[data-act=bkOpen][data-id=book]').first().click()
  const reader=page.locator('[data-live-book] .rsrc')
  await reader.getByText(/材料已更新/).waitFor()
  assert.match(await reader.innerText(),/来源不可用/)
  assert.equal(await reader.locator('img').count(),0)
  await page.goto('https://mantle.invalid/?fresh#learning/kmap')
  await space.waitFor()
  await open()
  const away=hold('materials')
  await selector.selectOption(project)
  await away.sent
  await space.evaluate((el,id)=>{el.value=id;el.dispatchEvent(new Event('change',{bubbles:true}))},b)
  await root.waitFor({state:'detached'})
  away.release()
  await away.received
  await open()
  assert.equal(await card.count(),0)
  const swapped=hold('materials')
  await selector.selectOption(project)
  await swapped.sent
  session.user_id=uuid(90)
  items[project]=[]
  learning.shelf=[]
  sources.length=0
  const reload=page.waitForEvent('load')
  swapped.release()
  await reload
  await space.waitFor()
  assert.equal(await root.count(),0)
  assert.doesNotMatch(await page.locator('body').innerText(),/入门指南|研究发现/)
  assert.equal(writes.length,3)
  assert.deepEqual(errors,[])
  // Backlinks are requested only by the user, scoped to the visible research
  // row, and opened through the real reader in the chapter's learning space.
  session.user_id=owner
  const owned={...book,id:uuid(60),space_id:b,title:'我的学习记录'}
  const first={...chapter,id:uuid(61),book_id:owned.id,title:'其他章节'}
  const second={...first,id:uuid(62),idx:1,title:'引用材料的章节'+raw}
  const original={id:uuid(63),space_id:b,kind:'research',status:'ready',title:'原研究资料',text:null}
  const paragraph={t:'p',s:[{text:'测试引用',cite:{kind:'research',source_id:original.id,quote:'资料摘录'}}]}
  const citeSection={id:uuid(64),chapter_id:second.id,idx:0,title:'学习中的引用',version:1,revision:1,review:'ok',blocks:[paragraph]}
  const ref={book_id:owned.id,book_title:owned.title,chapter_id:second.id,chapter_title:second.title,
    chapter_idx:second.idx,source_id:original.id,revision:13}
  learning.shelf=[owned]
  learning['books/'+owned.id]={book:owned,chapters:[first,second]}
  learning['chapters/'+second.id]={chapter:second,sections:[citeSection]}
  learning['chapters/'+second.id+'/changes']={sections:[{section_id: citeSection.id,section_revision:1,edits:[],additions:[]}]}
  const entry=uuid(65)
  const docs=[{scope_id:project,id:doc.key,kind:'domain',entry_id:entry,code:'D-01',version:1}]
  const findings=[{scope_id:project,id:finding.key,kind:'result',status:'verified',title:'条目 2',body:'已验证',code:'F-02',version:2}]
  const claim={scope_id:project,id:uuid(66),code:'C-03',statement:'不支持的来源',status:'partial',note:'',version:1}
  const backlinkReads=[],opened=[],snapshotReads=[]
  let denied=false,chapters=[ref],pending,wrongSource=true
  await page.route('**/v1/**',async route=>{
    const req=route.request(),{pathname:path,searchParams:params}=new URL(req.url())
    if (path==='/v1/learning/sources') return route.fulfill({json:params.get('space')===b?[original]:[]})
    if (path==='/v1/learning/sources/'+original.id) {
      snapshotReads.push(req.method())
      return route.fulfill({json:wrongSource?{...original,space_id:a,text:'其他空间的资料正文'}:
        {...original,text:'学习侧保存的资料正文'+raw}})
    }
    if (path===prefix+'origins') return route.fulfill({json:[{source_id:original.id,kind:'doc',project_id:project,
      key:doc.key,revision:13,current_revision:15,updated:true}]})
    if (path===prefix+'chapters') {
      backlinkReads.push({method:req.method(),...Object.fromEntries(params)})
      if (denied) return route.fulfill({status:404,json:{error:{code:'private-message'}}})
      const json=chapters
      if (pending) { const wait=pending; pending=null; await wait }
      return route.fulfill({json})
    }
    if (path.startsWith('/v1/learning/chapters/')) opened.push(path)
    if (path==='/v1/research/lookup') {
      const body=req.postDataJSON()
      if (body.operation==='research.backlinks') return route.fulfill({json:{scope:body.scope,operation:body.operation,items:[]}})
    }
    if (path.startsWith('/v1/research/') && params.get('scope')===project) {
      const rows={docs,findings,claims:[claim]}[path.slice('/v1/research/'.length)]
      if (rows) return route.fulfill({json:rows})
    }
    if (path==='/v1/documents/'+entry) return route.fulfill({json:{id:entry,scope_id:project,
      library_item_id:entry,format:'markdown',name:'已保存的文档',snapshot_version_id:fresh.snapshot_version_id}})
    if (path==='/v1/library/'+entry+'/content') return route.fulfill({status:206,body:'doc',headers:{'Content-Length':'3'}})
    return route.fallback()
  })
  const panel=page.locator('[data-live-library]'), query=panel.locator('[data-library-study]')
  const goToRow=async kind=>{
    const row=panel.locator('.kbi[data-library-entry^="'+kind+':"]')
    if (!await row.isVisible()) await panel.locator('[data-act=xBrowse]').click()
    await row.click()
  }
  const link=panel.locator('[data-library-chapter]')
  const delayChapters=()=>{
    let release
    pending=new Promise(resolve=>{release=resolve})
    const match=r=>new URL(r.url()).pathname===prefix+'chapters'
    return {release,sent:page.waitForRequest(match),received:page.waitForResponse(match)}
  }
  const library=async tag=>{
    await page.goto('https://mantle.invalid/?'+tag+'#research/kb')
    await query.waitFor()
  }
  await library('links')
  assert.deepEqual(backlinkReads,[])
  await goToRow('claim')
  assert.equal(await query.count(),0)
  await goToRow('doc')
  const previous=delayChapters()
  await query.evaluate(el=>{el.click();el.click()})
  await previous.sent
  await goToRow('finding')
  chapters=[]
  await query.click()
  await panel.getByText(/暂无引用此材料/).waitFor()
  previous.release()
  await previous.received
  assert.deepEqual(backlinkReads,[
    {method:'GET',project_id:project,kind:'doc',key:doc.key},
    {method:'GET',project_id:project,kind:'finding',key:finding.key},
  ])
  assert.equal(await link.count(),0)
  denied=true
  await query.click()
  await panel.getByText(/无法读取学习章节/).waitFor()
  assert.doesNotMatch(await panel.innerText(),/private-message|我的学习记录/)
  denied=false
  chapters=Array(51).fill(ref)
  await goToRow('doc')
  await query.click()
  await panel.getByText(/无法读取学习章节/).waitFor()
  assert.equal(await link.count(),0)
  chapters=[{...ref,book_id:uuid(100),book_title:'无权展示的书'},ref]
  await query.click()
  await link.waitFor()
  assert.equal(await link.count(),1)
  assert.match(await link.innerText(),/我的学习记录 · 第 2 章/)
  assert.doesNotMatch(await panel.innerText(),/无权展示的书/)
  assert.equal(await panel.locator('img').count(),0)
  await link.click()
  await page.locator('[data-live-book] .bsec').waitFor()
  assert.equal(opened[0],'/v1/learning/chapters/'+second.id)
  await reader.getByText(/材料已更新/).waitFor()
  await act('readerCite').click()
  assert.deepEqual(snapshotReads,[])
  const snapshot=page.locator('#citepop [data-reader-research]')
  await snapshot.click()
  await page.locator('#citepop [data-research-text]').filter({hasText:/暂时无法读取/}).waitFor()
  assert.doesNotMatch(await page.locator('#citepop').innerText(),/其他空间的资料正文/)
  wrongSource=false
  await snapshot.click()
  await page.locator('#citepop [data-research-text]').filter({hasText:/学习侧保存的资料正文/}).waitFor()
  assert.equal(await page.locator('#citepop img').count(),0)
  assert.deepEqual(snapshotReads,['GET','GET'])
  assert.equal(writes.length,3)

  const fetched=opened.length
  chapters=[{...ref,chapter_idx:first.idx}]
  await library('moved')
  await query.click()
  await link.click()
  await page.getByText('学习内容不可用，请重新打开').waitFor()
  assert.equal(opened.length,fetched)
  chapters=[ref]
  await library('switch-owner')
  const priorOwner=delayChapters()
  await query.click()
  await priorOwner.sent
  session.user_id=uuid(90)
  learning.shelf=[]
  const nextOwner=page.waitForEvent('load')
  priorOwner.release()
  await nextOwner
  await page.locator('[data-live-library]').waitFor()
  assert.doesNotMatch(await page.locator('body').innerText(),/我的学习记录|引用材料的章节/)
  assert.equal(writes.length,3)
  assert.deepEqual(errors,[])
  console.log('Learning research imports, revisions, private chapter links, citation snapshots and account isolation offline OK')
} finally {
  await browser.close()
}
