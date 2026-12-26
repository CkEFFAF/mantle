// Unmodified Studio build, with in-process responses only. No devices or real accounts.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const id = n=>n.toString(16).padStart(8,'0')+'-0000-4000-8000-000000000000'
const user=id(1), root='user:'+user, domain=root+'/domain:research', hub=domain+'/project:hub', empty=domain+'/project:empty'
const projects=[hub,empty].map((scope,i)=>({id:scope,kind:'project',parent_id:domain,status:'active',
  owner_id:user,owner_kind:'user',title:i?'空白项目':'调查项目'}))
const assets=new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],['/studio/app.css','app.css'],['/studio/research-record.js','research-record.js']])
const fixtures={
  '/v1/auth/session':{user_id:user,csrf_token:'fixture'}, '/v1/me':{username:'fixture'},
  '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>{
    const scope_id=root+'/domain:'+key
    return {key,title:key,scope_id,hub_id:scope_id+'/project:hub',bot_ids:[],group_id:null,created:[]}
  }),
  '/v1/daily/calendar':{events:[],marks:[]}, '/v1/notifications':{items:[]}, '/v1/duties':{}
}
const variant={id:id(3),idea_id:id(2),slug:'a',parent_id:null,status:'done',title:'初版',change_summary:'',result_summary:''}
const idea={id:id(2),scope_id:hub,slug:'vision',title:'分类模型',status:'active',tags:[],variants:[variant]}
const base='/v1/research', ideaPath=base+'/ideas/'+idea.id, variantPath=base+'/variants/'+variant.id
const metric={key:'acc',goal:'max',grades:{steps:[.01,.02,.05,.08]}}
const templates={
  [variantPath]:{subject_id:variant.id,scope_id:hub,spec:{metrics:[metric],params:['lr'],figures:[{kind:'bars'}]},
    version:4,notes:{analysis:'原分析',hypothesis:'待验证',decided_from:[{kind:'finding',id:id(9)}]}},
  [ideaPath]:{subject_id:idea.id,scope_id:hub,spec:{},version:null,notes:{}},
  [base]:{version:1,spec:{primary:'acc',metrics:[metric]}}
}
const current=templates[variantPath], attachments=[]
const file=(n,name)=>({id:id(n),name,kind:'file',current_version_id:id(n+100),scope_id:hub,parent_id:null,deleted_at:null})
const good={...file(21,'曲线 <img src=x>.png'),parent_id:id(24)}
const bad=file(22,'伪装.png'), changed=file(23,'已修改.webp')
const folder={...file(24,'资料'),kind:'folder',current_version_id:null}
const files=[bad,changed,folder,{...file(25,'private-project.png'),scope_id:empty},
  {...file(26,'private-deleted.png'),deleted_at:'today'}, {...file(27,'private-missing.png'),current_version_id:null}]
const origin='https://mantle.invalid'
const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME})
try {
  const context=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1390,height:900}})
  const page=await context.newPage()
  const errors=[], writes=[]
  let first=true, foreign=false, hold=false, release
  const wait=new Promise(resolve=>release=resolve)
  page.setDefaultTimeout(5500)
  page.on('pageerror',error=>errors.push(error.message))
  await page.addInitScript(()=>{
    localStorage.setItem('mwb.lay13.research',JSON.stringify({name:'自定义',root:{t:'grp',id:'test',tabs:['exprec'],act:'exprec'}}))
  })
  await page.route('**/*',async route=>{
    const request=route.request(), method=request.method(), url=new URL(request.url()), path=url.pathname
    const scope=url.searchParams.get('scope')
    const reply=(json,status=200)=>route.fulfill({json,status})
    if (url.origin!==origin) { errors.push('external'); return route.abort() }
    if (assets.has(path)) return route.fulfill({body:readFileSync(new URL('../dist/'+assets.get(path),import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('css')?'text/css':'application/javascript'})
    if (path in fixtures) return reply(fixtures[path])
    if (path==='/v1/scopes' && url.searchParams.get('parent')===domain) return reply({items:projects,next_cursor:null})
    if (path===base+'/ideas') return reply(scope===hub?[idea]:[])
    if (path===base+'/queue') return reply({scope_id:scope,revision:1,backfill:false,allowed_devices:[],queued:[],running:[],recent:[]})
    if (path===ideaPath+'/record' && url.searchParams.get('variant_id')===variant.id)
      return reply({idea:{id:idea.id},variant:variant.id,lineage:[{...variant,notes:current.notes}],
        spec:{metrics:[metric,{key:'inherited'}]},attachments,config:{config:{hidden:'private-config'}}})
    if (path==='/v1/library' && url.searchParams.get('scope_id')===hub)
      return reply({items:url.searchParams.get('parent_id')===folder.id?[good]:files,next_cursor:null})
    for (const item of [good,bad,changed]) {
      if (path==='/v1/library/'+item.id) return reply(item===changed?{...item,current_version_id:id(1234)}:item)
      if (path==='/v1/library/'+item.id+'/versions') return reply({items:[{
        item_id:item.id,id:item===changed?id(1234):item.current_version_id,media_type:item===bad?'image/svg+xml':'image/png'}]})
    }
    if (method!=='GET' && path.startsWith(base)) {
      writes.push({path,method,body:request.postDataJSON()})
      if (request.headers()['x-csrf-token']!=='fixture') errors.push('csrf')
    }
    if (method==='PUT' && path===variantPath+'/notes') {
      const {version,...changes}=request.postDataJSON()
      if (first) {
        first=false
        current.version++
        Object.assign(current.notes,{analysis:'他人更新',rationale:'新依据'})
        return reply({error:{code:'version_conflict',message:'private-error'}},409)
      }
      if (version!==current.version) return reply({},409)
      current.version++
      Object.assign(current.notes,changes)
      return reply({version:current.version,notes:current.notes})
    }
    for (const [prefix,record] of Object.entries(templates)) {
      if (path!==prefix+'/record-template' || scope!==hub) continue
      if (method==='GET') {
        if (hold) await wait
        return reply(foreign||hold?{...record,scope_id:empty,notes:{analysis:'private-scope'}}:record)
      }
      if (method==='PUT') {
        const body=request.postDataJSON()
        if (record.version===null?!body.create_only:body.version!==record.version) return reply({},409)
        record.version++
        record.spec=body.spec
        return reply({version:record.version,spec:record.spec})
      }
    }
    if (method==='POST' && [ideaPath+'/attachments',variantPath+'/attachments'].includes(path) && request.postDataJSON().asset_id===good.id) {
      attachments.push({id:good.id,from:path.startsWith(ideaPath)?'idea':'variant',kind:'asset',rel:'embeds'})
      return reply({id:id(31)},201)
    }
    if (method==='GET' && path===ideaPath) return reply({id:ideaPath.split('/').pop(),scope_id:hub,outgoing:[]})
    if (path.startsWith('/v1/library') || path.startsWith('/v1/devices') || path.includes('/uploads') ||
       path.startsWith(ideaPath) || path.startsWith(variantPath)) errors.push(method+' '+path)
    return reply([])
  })
  await page.goto(origin+'/')
  await page.waitForLoadState('networkidle')
  const view=page.locator('[data-live-record]'), summary=view.locator(':scope > summary')
  const editor=view.locator('[data-record-editor]'), form=editor.locator('form')
  const field=name=>form.locator('[name="'+name+'"]')
  const action=name=>view.locator('[data-record-open="'+name+'"]')
  const save=()=>form.locator('[type=submit]').click()
  await page.locator('.xmore > summary').click()
  await summary.click()
  await action('notes').click()
  await field('analysis').fill('自己的草稿 <img src=x>')
  await save()
  await editor.locator('[data-record-conflict]').waitFor()
  assert.equal(writes.length,1)
  assert.deepEqual(writes[0],{method:'PUT',path:variantPath+'/notes',body:{version:4,analysis:'自己的草稿 <img src=x>'}})
  assert.equal(await field('analysis').inputValue(),'自己的草稿 <img src=x>')
  assert.equal(await editor.locator('[data-record-conflict] textarea[name=analysis]').inputValue(),'他人更新')
  assert.equal(await form.locator('[type=submit]').isDisabled(),true)
  await page.locator('[data-live-archive] [data-research-refresh]').click()
  await editor.locator('[data-record-conflict]').waitFor()
  assert.equal(await field('analysis').inputValue(),'自己的草稿 <img src=x>')
  await summary.click()
  await summary.click()
  await editor.locator('[data-record-review]').click()
  assert.equal(await field('analysis').inputValue(),'自己的草稿 <img src=x>')
  assert.equal(await field('rationale').inputValue(),'新依据')
  await save()
  await view.getByText('备注已保存。',{exact:true}).waitFor()
  assert.deepEqual(writes[1].body,{version:5,analysis:'自己的草稿 <img src=x>'})
  assert.equal(await view.locator('img').count(),0)
  await page.setViewportSize({width:1040,height:760})
  await action('variant').click()
  await field('primary').fill('acc')
  await form.locator('[data-add-metric]').click()
  await field('key').last().fill('loss')
  await field('goal').last().selectOption('min')
  await field('tier').last().selectOption('guard')
  await field('min').last().fill('0.5')
  assert.ok(await form.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
  await save()
  await view.getByText('模板已保存。',{exact:true}).waitFor()
  assert.deepEqual(writes[2].body,{version:6,spec:{metrics:[metric,{key:'loss',goal:'min',tier:'guard',min:.5}],params:['lr'],figures:[{kind:'bars'}],primary:'acc'}})
  await action('variant').click()
  await field('level').selectOption('idea')
  await view.locator('[data-record-editor="idea"] form').waitFor()
  await field('params').fill('lr\nbatch')
  await save()
  await view.getByText('模板已保存。',{exact:true}).waitFor()
  assert.deepEqual(writes[3],{method:'PUT',path:ideaPath+'/record-template',body:{create_only:true,spec:{params:['lr','batch']}}})
  await action('variant').click()
  await field('level').selectOption('project')
  await view.locator('[data-record-editor="project"] form').waitFor()
  await field('eval_set').selectOption('test')
  await save()
  await view.getByText('模板已保存。',{exact:true}).waitFor()
  assert.deepEqual(writes[4],{method:'PUT',path:base+'/record-template',body:{version:1,spec:{primary:'acc',metrics:[metric],eval_set:'test'}}})
  await action('image').click()
  const asset=editor.locator('select[name=asset]'), attach=editor.locator('[data-record-attach]')
  await asset.selectOption(bad.id)
  assert.doesNotMatch(await editor.innerHTML(),/private-/)
  await attach.click()
  await editor.getByText(/并非支持的图片/).waitFor()
  await asset.selectOption(changed.id)
  await attach.click()
  await editor.getByText(/并非支持的图片/).waitFor()
  assert.equal(writes.length,5)
  await asset.selectOption(folder.id)
  await asset.selectOption(good.id)
  await editor.locator('select[name=subject]').selectOption('idea')
  await attach.click()
  await view.getByText('图片已关联。',{exact:true}).waitFor()
  assert.deepEqual(writes[5],{method:'POST',path:ideaPath+'/attachments',body:{asset_id:good.id}})
  await view.locator('[data-record-file]').click()
  const link=view.getByRole('link',{name:/下载/})
  await link.waitFor()
  assert.equal(await link.getAttribute('href'),'/v1/library/'+good.id+'/content?version='+good.current_version_id)
  assert.equal(await view.locator('img').count(),0)
  await page.setViewportSize({width:1390,height:900})
  foreign=true
  await action('notes').click()
  await editor.getByText(/无法核实记录版本/).waitFor()
  assert.equal(await form.count(),0)
  assert.doesNotMatch(await view.innerHTML(),/private-/)
  await editor.getByText('关闭',{exact:true}).click()
  foreign=false
  hold=true
  await action('notes').click()
  await editor.getByText('正在读取当前版本…').waitFor()
  await page.locator('[data-research-project]').selectOption(empty)
  await page.getByText('项目中还没有实验记录').waitFor()
  release()
  await page.waitForLoadState('networkidle')
  assert.equal(await view.count(),0)
  assert.doesNotMatch(await page.locator('[data-live-archive]').innerHTML(),/private-|草稿|分类模型/)
  assert.equal(writes.length,6)
  assert.deepEqual(errors,[])
  console.log('research record edits, explicit conflict review, scoped template writes and image metadata passed')
} finally { await browser.close() }
