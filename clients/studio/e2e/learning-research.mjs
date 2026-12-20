// The packaged Studio UI, without HTTP reaching any server.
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
  const files={'/':'index.html','/studio/app.css':'app.css','/studio/app.js':'app.js'}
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
  console.log('Learning research imports, revisions, provenance, project and account isolation offline OK')
} finally {
  await browser.close()
}
