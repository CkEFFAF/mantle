// L-12. Exercise the real reader, confirmation and step-up controls. No public
// page, credentials or external service is used by this offline test.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const page=await browser.newPage({offline:true,serviceWorkers:'block',viewport:{width:1540,height:900}})
  page.setDefaultTimeout(6000)
  const queries=[], exported=[], writes=[], errors=[], external=[], slugs=[]
  page.on('pageerror',e=>{errors.push(e.message);console.error(e.stack)})
  const attack='<img src="https://bad.invalid" onerror="throw Error(1)">'
  const api='/v1/learning/books/', root=api+'a/site', path='/v1/public/learning/'
  const data={
    '/v1/auth/session':{user_id:'owner',csrf_token:'fixture'},
    '/v1/me':{username:'fixture'},'/v1/daily/calendar':{events:[],marks:[]},
    '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>({key,bot_ids:[],scope_id:key,hub_id:key})),
    '/v1/duties':{},'/v1/learning/spaces':[{id:'space',title:'学习',kind:'research'}],
    '/v1/learning/graph':{nodes:[],memberships:[],links:[],suggestions:[]},
    '/v1/learning/shelf':[],
  }
  for (const id of ['a','b']) {
    const book={id,title:'教材 '+id,status:'done',space_id:'space',goal:'research',desc:'私有简介',created_at:'2026-01-01T00:00:00Z'}
    const chapter={id:'ch'+id,book_id:id,status:'final',title:'章节 '+id,idx:0,node_ids:[],read_minutes:3,version:1,outline:{}}
    data['/v1/learning/shelf'].push(book)
    data[api+id]={book,chapters:[chapter]}
    data['/v1/learning/chapters/'+chapter.id]={chapter,sections:[{
      id:'s'+id,chapter_id:chapter.id,title:'小节',idx:0,read_at:null,revision:1,version:1,
      feedback:'',rewrites:0,authors:[],review:'ok',
      blocks:[{t:'p',s:[{text:'未公开的内容',cite:{kind:'unsourced'}}]}],
    }]}
  }
  const files={'/':'index.html','/studio/app.js':'app.js','/studio/app.css':'app.css'}
  const published=slug=>({live:true,slug,path:path+slug,chapters:2,published_at:'2026-01-02T00:00:00Z'})
  const header='定稿页面'+attack, first='1'.repeat(64), second='a'.repeat(64)
  const preview={
    preview_digest:first,
    manifest:{title:header,desc:'公开版简介',chapters:[
      {title:'上册',sections:[{title:'节一',blocks:[
        {t:'p',s:[{text:'公开内容'+attack},{text:'第二句',note:'示意数值'}]},
        {t:'list',items:['列表甲','列表乙']},{t:'sum',text:'小结内容'},
        {t:'flow',title:'流程',steps:[['打开','第一步'],['检查','第二步'+attack]]},
        {t:'cmp',title:'比较',start:'起点',a:{h:'方案甲',steps:['计算'],end:'甲终点'},
          b:{h:'方案乙',steps:['比较'],end:'乙终点'+attack}},
      ]}]},
      {title:'下册',sections:[{title:'末节',blocks:[{t:'note',text:'易错内容'},{t:'ans30',text:'全部读完'}]}]},
    ]},
  }
  let status={live:false}, conflict=false, step=false, bad=false, noFinal=false, pending, stepCount=0
  function hold(method,url) {
    let release
    const wait=new Promise(resolve=>{release=resolve})
    pending={method,url,wait}
    const match=req=>req.method()===method && new URL(req.url()).pathname===url
    return {release,request:page.waitForRequest(match),reply:page.waitForResponse(r=>match(r.request()))}
  }
  await page.route('**/*',async route=>{
    const learningAsset = fulfillLearningAsset(route)
    if (learningAsset) return learningAsset
    const req=route.request(), {origin,pathname,searchParams}=new URL(req.url()), method=req.method()
    if (origin!=='https://mantle.invalid') {external.push(origin);return route.abort()}
    if (files[pathname]) return route.fulfill({body:readFileSync(new URL('../dist/'+files[pathname],import.meta.url)),
      contentType:pathname==='/'?'text/html; charset=utf-8':pathname.endsWith('css')?'text/css':'application/javascript'})
    if (pathname==='/studio/boot.js') return route.fulfill({body:'',contentType:'application/javascript'})
    const fail=(code,status)=>route.fulfill({status,json:{error:{code,message:'private-failure'}}})
    if (pending?.method===method && pending.url===pathname) {
      const pause=pending;pending=null
      await pause.wait
    }
    if (method==='GET') {
      if (pathname===root) return route.fulfill({json:status})
      if (pathname===root+'/preview' && noFinal) return fail('validation_failed',422)
      if (pathname===root+'/preview') queries.push(searchParams.toString())
      if (pathname===root+'/preview' && searchParams.get('notes')==='true') return route.fulfill({json:{preview_digest:'c'.repeat(64),manifest:{...preview.manifest,
        notes:[{title:'公开笔记'+attack,body:'正文'}],map:{nodes:[{label:'索引',sense:'目录'},{label:'树',sense:''}],links:[{src:1,dst:0,type:'part'}]}}}})
      if (pathname===root+'/preview' && searchParams.get('figures')==='true') return route.fulfill({json:{preview_digest:'d'.repeat(64),manifest:{...preview.manifest,chapters:[
        {title:'上册',sections:[{title:'节一',blocks:[{t:'fig',n:1,title:'拆成两页'+attack,steps:['先满了','移过去'+attack].map((say,i)=>({say,
          svg:'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360"><script>throw Error(2)</script><rect x="40" y="40" width="'+(200+i*200)+'" height="200" fill="#3B57C4"/><text x="60" y="300" font-size="28">"第\'步</text></svg>'}))}]}]}]}}})
      if (pathname===root+'/preview') return route.fulfill({json:bad?
        {...preview,manifest:{...preview.manifest,unexpected:'do-not-leak'}}:preview})
      if (pathname===api+'b/site') return route.fulfill({json:{live:false}})
      if (pathname===api+'b/site/preview') return fail('validation_failed',422)
    }
    if (pathname==='/v1/auth/step-up') {
      assert.equal(method,'POST')
      assert.equal(req.headers()['x-csrf-token'],'fixture')
      step=false;stepCount++
      return route.fulfill({status:204,headers:{'X-CSRF-Token':'fixture'}})
    }
    if (pathname===root+'/export') {
      assert.equal(req.headers()['x-csrf-token'],'fixture')
      exported.push(req.postDataJSON())
      return route.fulfill({body:Buffer.from('PK'),contentType:'application/zip'})
    }
    if (method!=='GET' && pathname.startsWith(api)) {
      assert.equal(pathname,root)
      assert.equal(req.headers()['x-csrf-token'],'fixture')
      writes.push([method,method==='POST'?req.postDataJSON():req.postData()])
      if (method==='DELETE') {
        slugs.push(searchParams.get('slug'))
        if (searchParams.get('slug')!==status.slug) return fail('state_conflict',409)
      }
      if (step) return fail('step_up_required',401)
      if (conflict) return fail('state_conflict',409)
      if (method==='POST') {
        status=published('1234567890abcdef')
        return route.fulfill({json:status})
      }
      assert.equal(method,'DELETE')
      status={live:false}
      return route.fulfill({status:204})
    }
    return route.fulfill({json:data[pathname]??[]})
  })
  const modal=page.locator('[data-live-site]')
  const act=name=>modal.locator('[data-site="'+name+'"]')
  const review=modal.locator('[data-site-review]')
  const open=()=>page.locator('[data-reader-site]').click()
  const book=async id=>{
    await page.locator('.shelf [data-id="'+id+'"]').click()
    await page.locator('.bkhead h1').filter({hasText:'章节 '+id}).waitFor()
    await page.locator('.bsec input').waitFor()
  }
  const back=()=>page.locator('.bkbar [data-act=bkBack]').click()
  const ask=async()=>{
    await review.check()
    await act('publish').click()
    await act('commit').waitFor()
  }
  const verify=async()=>{
    // Only the offline step-up route sees this single-use synthetic value.
    await page.locator('#vsu').evaluate(el=>el.value=crypto.randomUUID())
    await page.locator('#vstep [type=submit]').click()
    await page.locator('#vstep').waitFor({state:'detached'})
  }
  await page.goto('https://mantle.invalid/#learning/shelf')
  await book('a')
  const late=hold('GET',root+'/preview')
  await open()
  await late.request
  await page.keyboard.press('Escape')
  await back()
  await book('b')
  await open()
  await modal.getByText(/还没有可公开的定稿章节/).waitFor()
  late.release()
  await late.reply
  assert.equal(await act('publish').count(),0)
  assert.ok(!(await modal.textContent()).includes(header))
  await act('close').click()
  await back()
  await book('a')
  await open()
  await review.waitFor()
  const previewText=await modal.locator('.pubin').innerText()
  for (const part of [header,'公开版简介','公开内容'+attack,'示意数值','列表乙','小结内容','第二步'+attack,'乙终点'+attack,'末节','全部读完']) assert.ok(previewText.includes(part),part)
  assert.equal(await modal.locator('img,script').count(),0)
  assert.doesNotMatch(previewText,/未公开的内容|私有简介/)
  assert.match(await modal.innerText(),/未自动核验版权/)
  assert.equal(await act('publish').isDisabled(),true)
  assert.equal(await act('export').isDisabled(),true)
  // Extras are private until chosen, and each choice needs a new preview and review.
  await modal.locator('[data-site-map]').selectOption('all')
  await page.waitForFunction(()=>document.querySelector('[data-site-map]')?.value==='all')
  await modal.locator('[data-site-notes]').check()
  await modal.getByText('公开笔记 1 条').waitFor()
  assert.match(await modal.locator('.pubin').innerText(),/组成 → 索引/)
  assert.equal(await modal.locator('img,script').count(),0)
  assert.ok(!(await review.isChecked()))
  await review.check()
  // Approved figures are one more choice; every step is there to check, as pictures that cannot run anything.
  await modal.locator('[data-site-notes]').uncheck()
  await review.waitFor()
  await modal.locator('[data-site-figures]').check()
  await modal.getByText('图解 1 张').waitFor()
  assert.equal(await modal.locator('.sitefig img').count(),2)
  await page.waitForFunction(()=>[...document.querySelectorAll('.sitefig img')].every(x=>x.complete && x.naturalWidth>0))
  assert.match(await modal.locator('.sitefig').innerText(),/移过去<img/)
  if (process.env.SHOTS) await page.screenshot({path:process.env.SHOTS+'/site-figures.png'})
  await modal.locator('[data-site-figures]').uncheck()
  await review.waitFor()
  await modal.locator('[data-site-notes]').check()
  await modal.getByText('公开笔记 1 条').waitFor()
  await review.check()
  const saved=page.waitForEvent('download')
  await act('export').click()
  assert.equal((await saved).suggestedFilename(),'mantle-site.zip')
  await modal.getByText(/已导出静态站/).waitFor()
  assert.deepEqual(exported,[{preview_digest:'c'.repeat(64),notes:true,map:'all'}])
  await modal.locator('[data-site-notes]').uncheck()
  await review.waitFor()
  await modal.locator('[data-site-map]').selectOption('none')
  await review.waitFor()
  assert.deepEqual([...new Set(queries)],['','notes=false&map=all','notes=true&map=all','notes=false&map=all&figures=true'])
  await ask()
  await act('cancel').click()
  assert.deepEqual(writes,[])
  await act('publish').click()
  conflict=true
  await act('commit').click()
  await modal.getByText(/已变化/).waitFor()
  assert.equal(await act('commit').count(),0)
  assert.equal(await act('publish').count(),0)
  assert.doesNotMatch(await modal.innerText(),/private-failure|全部读完/)
  conflict=false
  preview.preview_digest=second
  preview.manifest.title='更新版'
  await act('refresh').click()
  await modal.getByText('更新版',{exact:true}).waitFor()
  assert.ok(!(await review.isChecked()))
  step=true
  await ask()
  await act('commit').click()
  await page.locator('#vstep [data-vclose]').first().waitFor()
  await page.keyboard.press('Escape')
  await review.waitFor()
  assert.ok(!(await review.isChecked()))
  assert.equal(await act('withdraw').count(),0)
  await ask()
  await act('commit').click()
  await page.locator('#vsu').waitFor()
  const busy=hold('POST',root)
  await verify()
  await busy.request
  assert.ok(await act('commit').isDisabled())
  await act('commit').dispatchEvent('click')
  busy.release()
  await busy.reply
  await modal.getByText('公开站已发布。').waitFor()
  const post=digest=>['POST',{preview_digest:digest,keep_unsourced:false}]
  assert.deepEqual(writes,[post(first),post(second),post(second),post(second)])
  assert.equal(await modal.locator('a').getAttribute('href'),status.path)
  assert.equal(await modal.locator('a').getAttribute('rel'),'noopener noreferrer')
  assert.equal(await act('publish').count(),0)
  await act('withdraw').click()
  status=published('abcdef0123456789')
  await act('commit').click()
  await modal.getByText(/已变化/).waitFor()
  assert.equal(writes.length,4)
  await act('refresh').click()
  await act('withdraw').click()
  step=true
  await act('commit').click()
  await verify()
  await modal.getByText('已撤回发布。').waitFor()
  assert.equal(await modal.locator('a').count(),0)
  assert.equal(await act('withdraw').count(),0)
  assert.deepEqual(writes.slice(4),[['DELETE',null],['DELETE',null]])
  assert.deepEqual(slugs,['abcdef0123456789','abcdef0123456789'])
  assert.equal(stepCount,2)
  // Removing the book's final chapters must not strand its previously published site.
  noFinal=true
  status=published('1234567890abcdef')
  await act('refresh').click()
  await modal.getByText(/还没有可公开的定稿章节/).waitFor()
  assert.equal(await act('publish').count(),0)
  await act('withdraw').click()
  const race=hold('DELETE',root)
  await act('commit').click()
  await race.request
  status=published('0123456789abcdef'.repeat(2))
  race.release()
  await race.reply
  await modal.getByText(/已变化/).waitFor()
  await act('refresh').click()
  await act('withdraw').click()
  await act('commit').click()
  await modal.getByText('已撤回发布。').waitFor()
  assert.deepEqual(slugs.slice(2),['1234567890abcdef','0123456789abcdef'.repeat(2)])
  noFinal=false
  bad=true
  await act('refresh').click()
  await modal.getByText(/无法完整读取/).waitFor()
  assert.equal(await act('publish').count(),0)
  assert.doesNotMatch(await modal.innerText(),/do-not-leak/)
  bad=false
  status={...published('abcdef0123456789'),path:'//bad.invalid/'}
  await act('refresh').click()
  await modal.getByText(/无法完整读取/).waitFor()
  assert.equal(await modal.locator('a').count(),0)
  assert.equal(await act('publish').count(),0)
  status={live:false}
  await act('refresh').click()
  await ask()
  data['/v1/auth/session'].user_id='other-account'
  const next=page.waitForEvent('framenavigated',frame=>frame===page.mainFrame())
  await act('commit').click()
  await next
  assert.equal(writes.length,8)
  assert.deepEqual(errors,[])
  assert.deepEqual(external,[])
  console.log('Learning public site preview, copyright review, publication, step-up, withdrawal and isolation passed')
} finally {await browser.close()}
