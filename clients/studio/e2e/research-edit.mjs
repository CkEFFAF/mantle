// Ideas and variants written in the workspace: create, edit, sources, derive, conflicts and project switches.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const dist = fileURLToPath(new URL('../dist/',import.meta.url)), origin='https://mantle.invalid'
const files = new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],['/studio/papers.css','papers.css'],['/studio/app.css','app.css']])
const id = n => n.toString(16).padStart(8,'0')+'-0000-4000-8000-000000000000'
const owner=id(1), root='user:'+owner, parent=root+'/domain:research', hub=parent+'/project:hub', other=parent+'/project:other'
const now='2026-12-20T08:00:00Z'
const project=(scope,title)=>({id:scope,parent_id:parent,owner_id:owner,owner_kind:'user',kind:'project',status:'active',title,settings:{},created_at:now,updated_at:now})
const workspaces=['research','daily','learning'].map(key=>{ const scope_id=root+'/domain:'+key; return {key,title:key,scope_id,hub_id:scope_id+'/project:hub',bot_ids:[],group_id:null,created:[]} })
const mark='<img src=x onerror=alert(1)>'
const ideas=[{id:id(2),scope_id:hub,slug:'audio',title:'声学对照'+mark,origin:'从论文里来的想法',tags:['声学'],status:'active',conclusion:'',version:3,created_by:{},created_at:now,updated_at:now,
  variants:[{id:id(3),idea_id:id(2),slug:'v1',title:'第一版',parent_id:null,change_summary:'',result_summary:'',config:{},code_refs:[],key_metric:null,status:'running',version:5,created_by:{},created_at:now}]}]
const links=[{id:id(40),src_kind:'idea',src_id:id(2),dst_kind:'paper',dst_id:id(50),dst_key:null,rel:'source',origin:'manual',created_at:now}]
const papers=[{id:id(50),title:'Attention '+mark,scope_id:hub},{id:id(51),title:'ResNet',scope_id:null},{id:id(52),title:'别的项目的论文',scope_id:other}]
const findings=[{id:id(60),scope_id:hub,code:'F-01',title:'罕见关系被淹没'}]
const errors=[], writes=[]
let conflict=false, taken=false, failLink=false, n=70
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const page=await browser.newPage({viewport:{width:1300,height:900},offline:true,serviceWorkers:'block'})
  page.setDefaultTimeout(5000)
  page.on('pageerror',e=>errors.push(e.message))
  await page.addInitScript(()=>{
    localStorage.setItem('mwb.lay13.research',JSON.stringify({root:{t:'grp',id:'archive',tabs:['exprec'],act:'exprec'},name:'自定义'}))
    localStorage.setItem('mwb.asst','false')
  })
  await page.route('**/*',async route=>{
    const req=route.request(), u=new URL(req.url()), p=u.pathname, method=req.method(), scope=u.searchParams.get('scope')
    const reply=(json,status=200)=>route.fulfill({json,status})
    if (u.origin!==origin) return route.abort()
    if (files.has(p)) return route.fulfill({body:readFileSync(join(dist,files.get(p))),contentType:p==='/'?'text/html; charset=utf-8':p.endsWith('.js')?'text/javascript':'text/css'})
    if (p==='/v1/auth/session') return reply({user_id:owner,csrf_token:'fixture-only'})
    if (p==='/v1/me') return reply({username:'fixture'})
    if (p==='/v1/workspaces/bootstrap') return reply(workspaces)
    if (p==='/v1/scopes') return reply({items:[project(hub,'声学'),project(other,'空课题')],next_cursor:null})
    if (p==='/v1/notifications') return reply({items:[]})
    if (p==='/v1/daily/calendar') return reply({events:[],marks:[]})
    if (p==='/v1/duties') return reply({})
    if (p==='/v1/papers') return reply(papers)
    if (p==='/v1/research/findings') return reply(scope===hub?findings:[])
    if (p==='/v1/research/queue') return reply({scope_id:scope,revision:1,running:[],queued:[],recent:[]})
    if (method!=='GET') {
      const body=method==='DELETE'?null:req.postDataJSON()
      writes.push([method,p,body])
      if (req.headers()['x-csrf-token']!=='fixture-only') errors.push('csrf')
      const refused=conflict || taken
      conflict=taken=false
      if (refused) return reply({error:{code:'version_conflict',message:'private-error'}},409)
      if (p==='/v1/research/links') {
        if (failLink) { failLink=false; return reply({},500) }
        links.push({id:id(++n),src_kind:'idea',...body,dst_key:null,origin:'manual',created_at:now}); return reply(links.at(-1),201)
      }
      if (method==='DELETE') { links.splice(links.findIndex(l=>p.endsWith(l.id)),1); return route.fulfill({status:204}) }
      if (method==='POST' && p==='/v1/research/ideas') {
        ideas.push({...ideas[0],...body,scope_id:body.scope,id:id(++n),status:'idea',conclusion:'',version:1,variants:[]}); return reply(ideas.at(-1),201)
      }
      if (method==='POST') {
        const made={...ideas[0].variants[0],...body,id:id(++n),status:'idea',version:1}
        ideas.find(i=>i.id===body.idea_id).variants.push(made); return reply(made,201)
      }
      const row=[...ideas,...ideas.flatMap(i=>i.variants)].find(r=>p.endsWith(r.id))
      if (row.version!==body.version) { errors.push('version'); return reply({},409) }
      Object.assign(row,body,{version:row.version+1})
      return reply(row)
    }
    if (p==='/v1/research/ideas') return reply(ideas.filter(i=>i.scope_id===scope))
    const one=ideas.find(i=>p==='/v1/research/ideas/'+i.id)
    if (one) return reply({...one,outgoing:links.filter(l=>l.src_id===one.id),backlinks:{groups:{},totals:{}}})
    return reply([])
  })
  await page.goto(origin+'/#research/exprec',{waitUntil:'domcontentloaded'})
  const doc=page.locator('.xdoc'), dlg=page.locator('dialog.rdlg'), f=k=>dlg.locator('[name="'+k+'"]')
  const op=k=>page.locator('[data-research-edit="'+k+'"]').click(), save=()=>dlg.locator('[type=submit]').click()
  await doc.locator('.xmore > summary').click()
  await doc.locator('[data-idea-sources] [data-paper-open]',{hasText:'论文 · Attention '+mark}).waitFor()
  assert.equal(await doc.locator('img').count(),0)

  // Edit: only what changed is sent, with the version on screen; sources are a set.
  await op('idea')
  await f('source').locator('option',{hasText:'ResNet'}).waitFor({state:'attached'})
  assert.doesNotMatch(await f('source').innerText(),/别的项目/)
  await f('conclusion').fill('先补一组对照')
  await f('source').selectOption('finding:'+id(60))
  await dlg.getByLabel('移除 Attention '+mark).click()
  await save()
  await dlg.waitFor({state:'detached'})
  assert.deepEqual(writes.shift(),['PATCH','/v1/research/ideas/'+id(2),{version:3,conclusion:'先补一组对照'}])
  assert.deepEqual(writes.shift(),['POST','/v1/research/links',{src_kind:'idea',src_id:id(2),dst_kind:'finding',dst_id:id(60),rel:'source'}])
  assert.deepEqual(writes.shift(),['DELETE','/v1/research/links/'+id(40),null])
  await doc.locator('[data-idea-sources]').getByText('发现 · F-01 罕见关系被淹没').waitFor()
  await doc.getByText('先补一组对照').waitFor()

  // A conflict keeps the words and the form.
  await op('idea')
  conflict=true
  await f('title').fill('改过的标题')
  await save()
  await dlg.getByText('内容在别处改过了',{exact:false}).waitFor()
  assert.equal(await f('title').inputValue(),'改过的标题')
  assert.doesNotMatch(await dlg.innerText(),/private-error/)
  await dlg.getByLabel('关闭').click()
  writes.length=0

  // New idea: the short name follows the title until it is edited; a taken name is said plainly.
  await op('idea-new')
  await f('title').fill('Edge Aware 消息')
  assert.equal(await f('slug').inputValue(),'edge-aware')
  await f('tags').fill('图，消息, 图')
  await f('source').locator('option',{hasText:'ResNet'}).waitFor({state:'attached'})
  await f('source').selectOption('paper:'+id(51))
  taken=true
  await save()
  await dlg.getByText('这个短名已被占用，请换一个。').waitFor()
  await f('slug').fill('edge-2')
  failLink=true
  await save()
  await dlg.waitFor({state:'detached'})
  await page.getByText('想法已新建，但有来源没有保存',{exact:false}).waitFor()
  assert.deepEqual(writes[1],['POST','/v1/research/ideas',{scope:hub,slug:'edge-2',title:'Edge Aware 消息',origin:'',tags:['图','消息']}])
  await doc.getByRole('heading',{name:'Edge Aware 消息'}).waitFor()

  // The first variant, one derived from it, and a running one whose state is not offered as a choice.
  await op('variant-new')
  await f('title').fill('基础版')
  await f('slug').fill('v1.0')
  await save()
  await dlg.waitFor({state:'detached'})
  assert.equal(writes.at(-1)[2].parent_id,null)
  const first=ideas[1].variants[0].id
  await op('variant-new')
  assert.equal(await f('parent').inputValue(),first)
  // The start is found by typing, in any idea of the project; Enter takes the first one found.
  const pick=dlg.locator('[data-start-list] [role=option]')
  await dlg.locator('[data-start-q]').fill('没有这个')
  assert.equal(await pick.count(),0)
  await dlg.locator('[data-start-q]').fill(ideas[0].variants[0].slug)
  await dlg.locator('[data-start-q]').press('Enter')
  assert.equal(await f('parent').inputValue(),ideas[0].variants[0].id)
  await dlg.getByLabel('去掉起点').click()
  assert.equal(await f('parent').inputValue(),'')
  await dlg.locator('[data-start="'+first+'"]').click()
  await f('title').fill('换边特征')
  await f('slug').fill('v1.1')
  await f('change_summary').fill('只改边特征')
  await save()
  await dlg.waitFor({state:'detached'})
  assert.deepEqual(writes.at(-1),['POST','/v1/research/variants',{idea_id:ideas[1].id,slug:'v1.1',title:'换边特征',parent_id:first,change_summary:'只改边特征'}])
  await doc.locator('.xvd').getByText('只改边特征').waitFor()
  await op('variant')
  assert.doesNotMatch(await f('status').innerText(),/运行中|排队/)
  await f('status').selectOption('done')
  await f('result_summary').fill('mR 提高 0.4')
  await save()
  await dlg.waitFor({state:'detached'})
  assert.deepEqual(writes.at(-1),['PATCH','/v1/research/variants/'+ideas[1].variants[1].id,{version:1,result_summary:'mR 提高 0.4',status:'done'}])

  // A form opened in one project never writes to another.
  const count=writes.length
  await op('idea-new')
  await f('title').fill('late'); await f('slug').fill('late')
  await page.evaluate(()=>{ const s=document.querySelector('#top select[data-research-project]'); s.value=[...s.options].find(o=>o.text==='空课题').value; s.dispatchEvent(new Event('change',{bubbles:true})) })
  await page.getByText('项目中还没有实验记录').waitFor()
  await save()
  await dlg.getByText('项目已切换',{exact:false}).waitFor()
  assert.equal(writes.length,count)
  await dlg.getByLabel('关闭').click()
  await page.setViewportSize({width:390,height:844})
  await op('idea-new')
  const box=await dlg.boundingBox()
  assert.ok(box.x>=0 && box.x+box.width<=390)
  assert.deepEqual(errors,[])
  console.log('PASS research edit: ideas, variants, sources, conflicts, project isolation')
} finally { await browser.close() }
