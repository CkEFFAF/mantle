// The packaged Studio app runs offline. Every API request is fulfilled locally.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const ctx=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1580,height:950}})
  const page=await ctx.newPage()
  page.setDefaultTimeout(6000)
  const errors=[],writes=[]
  page.on('pageerror',err=>{errors.push(err.message);console.error(err.stack)})
  const raw='</textarea><img src=x onerror="throw Error(1)">'
  const paragraph=text=>({t:'p',s:[{text,sid:'s_aa',cite:{kind:'unsourced'}}]})
  const book={id:'book',space_id:'space',status:'generating',title:'教材',goal:'research',desc:''}
  const chapters=['草稿章','定稿章'].map((title,idx)=>({
    id:'ch'+idx,idx,title,book_id:'book',version:3,status:idx?'final':'draft',
  }))
  const sections=chapters.map((c,i)=>({id:'sec'+i,chapter_id:c.id,idx:0,title:'小节',version:2,revision:2,
    review:'pending',read_at:null,blocks:[paragraph(i?'定稿内容':'最初的段落'),{t:'sum',text:'小结'}]}))
  const original=sections[0].blocks[0]
  original.s[0].cite={kind:'source',source_id:'excerpt',quote:'参考内容'+raw}
  const ai={id:'agent',section_id:'sec0',block_idx:0,section_revision:2,original,
    edited:'机器人的建议'+raw,reason:'原因'+raw,source:'bot',state:'pending',auto:true}
  const edits=[ai,{...ai,id:'stale',section_revision:1,edited:'过时的建议'}]
  const adds=[],other=[]
  const prefix='/v1/learning/'
  const data={
    '/v1/auth/session':{user_id:'owner',csrf_token:'fixture'},
    '/v1/me':{username:'fixture'},'/v1/daily/calendar':{events:[],marks:[]},
    '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>({key,bot_ids:[],scope_id:key,hub_id:key})),
    '/v1/duties':{}, '/v1/learning/spaces':[{id:'space',title:'真实学习空间'}],
    '/v1/learning/graph':{nodes:[],links:[],memberships:[],suggestions:[]},
    '/v1/learning/shelf':[book],'/v1/learning/books/book':{book,chapters},
  }
  const files={'/':'index.html','/studio/app.css':'app.css','/studio/app.js':'app.js'}
  let delay,fail,wrong=false,next=1
  const hold=path=>{
    let release
    const wait=new Promise(resolve=>{release=resolve})
    delay={path,wait}
    return {release,sent:page.waitForRequest(req=>req.url().endsWith(path)),received:page.waitForResponse(res=>res.url().endsWith(path))}
  }
  await page.route('**/*',async route=>{
    const req=route.request(),{origin,pathname:path}=new URL(req.url())
    if (origin!=='https://mantle.invalid') return route.abort()
    const learningAsset = fulfillLearningAsset(route)
    if (learningAsset) return learningAsset
    if (files[path]) return route.fulfill({body:readFileSync(new URL('../dist/'+files[path],import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('css')?'text/css':'application/javascript'})
    if (path==='/studio/boot.js') return route.fulfill({body:'',contentType:'application/javascript'})
    const method=req.method(),p=path.slice(prefix.length),[group,id,op,xid]=p.split('/')
    const idx=Number(id?.at(-1)), section=sections[idx], chapter=chapters[idx]
    const body=req.postDataJSON()
    if (method!=='GET' && path!=='/v1/workspaces/bootstrap') writes.push({p,body,method,csrf:req.headers()['x-csrf-token']})
    if (delay?.path===p) { const d=delay; delay=null; await d.wait }
    if (fail && method!=='GET') return route.fulfill({status:fail,json:{}})
    if (group==='chapters') {
      if (!op) return route.fulfill({json:{chapter,sections:[section]}})
      if (op==='changes') return route.fulfill({json:{sections:[{
        section_id:wrong?'unauthorized':section.id,section_revision:section.revision,
        edits:idx?[]:edits,additions:idx?other:adds,
      }]}})
    }
    if (method==='GET' || path==='/v1/workspaces/bootstrap') return route.fulfill({json:data[path]??[]})
    if (group==='sections' && op==='edits') {
      const row={id:'ed'+next++,section_id:id,section_revision:section.revision,state:'pending',source:'user',
        original:section.blocks[body.block_idx],reason:'',...body}
      edits.unshift(row)
      return route.fulfill({status:201,json:row})
    }
    if (group==='edits' && op==='decide') {
      const row=edits.find(x=>x.id===id)
      row.state={keep:'kept',dismiss:'dismissed',revert:'reverted'}[body.action]
      if (body.action!=='dismiss') {
        const sec=sections[0]
        sec.blocks[row.block_idx]=body.action==='keep'?paragraph(row.edited):row.original
        row.section_revision=++sec.revision; sec.version++
      }
      return route.fulfill({json:row})
    }
    if (group==='sections' && op==='additions') {
      const list=idx?other:adds
      if (!xid) {
        const row={id:'add'+next++,section_id:id,section_revision:section.revision,state:'draft',...body}
        list.unshift(row)
        return route.fulfill({status:201,json:row})
      }
      const row=list.find(x=>x.id===xid)
      row.state=body.state
      if (row.state==='body') {
        section.blocks.splice(row.after_block_idx+1,0,paragraph(row.text))
        row.section_revision=++section.revision; section.version++
      } else {
        row.note_id='note'
        data['/v1/learning/notes']=[{id:row.note_id,space_id:'space',title:'阅读补充 · 小节',
          body:row.text,version:1,origin:'reading',public:false}]
      }
      return route.fulfill({json:row})
    }
    if (group==='additions' && method==='DELETE') {
      adds.splice(adds.findIndex(x=>x.id===id),1)
      return route.fulfill({status:204})
    }
    return route.fulfill({status:404,json:{}})
  })
  const act=(name,scope=page.locator('[data-live-book]'))=>scope.locator(`[data-eact="${name}"]`)
  const row=id=>page.locator(`[data-eid="${id}"]`)
  const editor=page.locator('[data-edraft]')
  const block=i=>page.locator(`[data-eblock="0:${i}"]`)
  const tool=async(name,i=0)=>{
    await block(i).hover()
    await block(i).locator(`[data-eact="${name}"]`).click()
  }
  const text=()=>block(0).locator('[data-msentence]').first().innerText()
  const save=async value=>{ await editor.fill(value); await act('save').click() }
  const wait=()=>act('refresh').waitFor()
  const last=()=>writes.at(-1)
  await page.goto('https://mantle.invalid/#learning/shelf')
  await page.locator('.shelf [data-id="book"]').click()
  await page.locator('.forge [data-read]').click()
  await wait()
  await row('agent').waitFor()
  assert.match(await row('agent').innerText(),/主动建议/)
  await row('agent').getByText('对照原文摘录').click()
  assert.equal(await row('agent').locator('blockquote').innerText(),'参考内容'+raw)
  assert.equal(await row('agent').locator('img').count(),0)
  assert.ok((await row('agent').innerText()).includes(raw))
  assert.equal(await page.locator('.bsec img').count(),0)
  assert.equal(await row('stale').locator('[data-eact="keep"]').count(),0)
  assert.equal(await text(),'最初的段落')
  assert.deepEqual(writes,[])
  await act('again',row('agent')).click()
  assert.equal(await editor.inputValue(),ai.edited)
  await act('cancel').click()
  await act('dismiss',row('stale')).click()
  await row('stale').waitFor({state:'detached'})
  assert.deepEqual(last().body,{action:'dismiss',expected_revision:2})
  await act('keep',row('agent')).click()
  await page.locator('.editmark').first().waitFor()
  assert.equal(await text(),ai.edited)
  assert.deepEqual(last().body,{action:'keep',expected_revision:2})
  await page.locator('summary.editmark').click()
  await act('revert').click()
  await block(0).locator('[data-msentence]').filter({hasText:'最初的段落'}).first().waitFor()
  await wait()
  assert.deepEqual(last().body,{action:'revert',expected_revision:3})
  // The sample selection toolbar must never overlay the live one.
  await block(0).locator('[data-msentence]').first().evaluate(span=>{
    getSelection().selectAllChildren(span)
    span.dispatchEvent(new MouseEvent('mouseup',{bubbles:true}))
  })
  await page.locator('#live-selection [data-pick="edit"]').click()
  assert.equal(await page.locator('#bksel').count(),0)
  assert.equal(await editor.inputValue(),'最初的段落')
  await act('cancel').click()
  await tool('edit',1)
  await save('长'.repeat(121))
  assert.equal(writes.length,3)
  await act('cancel').click()
  await tool('edit')
  assert.equal(await editor.inputValue(),'最初的段落')
  fail=503
  const replacement='新的段落'+raw
  await save(replacement)
  await page.locator('[data-edraft]:enabled').waitFor()
  assert.equal(await editor.inputValue(),replacement)
  await Promise.all([page.waitForEvent('dialog').then(d => d.dismiss()), page.locator('.bnav button').click()])
  assert.equal(await editor.inputValue(),replacement)
  fail=0
  const pending=hold('sections/sec0/edits')
  await act('save').click()
  await pending.sent
  assert.equal(await act('save').isDisabled(),true)
  await act('save').dispatchEvent('click')
  pending.release()
  await pending.received
  await row('ed1').waitFor()
  assert.equal(writes.length,5)
  assert.deepEqual(last().body,{block_idx:0,edited:replacement,expected_revision:4})
  assert.equal(await text(),'最初的段落')
  assert.ok(await row('ed1').locator('del').count())
  assert.ok(await row('ed1').locator('ins').count())
  await act('keep',row('ed1')).click()
  await page.locator('summary.editmark').waitFor()
  assert.equal(await text(),replacement)
  await tool('add')
  await save('个人草稿')
  await row('add2').waitFor()
  assert.deepEqual(last().body,{after_block_idx:0,text:'个人草稿',expected_revision:5})
  assert.equal(await page.locator('[data-msentence]').count(),1)
  // Existing notes panel receives the real private note without a manual reload.
  await page.locator('.bktools [data-act="bookNotes"]').click()
  await page.locator('[data-note="new"]').waitFor()
  await page.evaluate(()=>location.hash='learning/book')
  const notes=page.waitForResponse(res=>res.url().includes('/v1/learning/notes?space=space'))
  await act('note',row('add2')).click()
  await notes
  await page.getByText('你的补充 · 已存为私有笔记').waitFor()
  assert.deepEqual(last().body,{state:'note',expected_revision:5})
  await tool('add')
  await save('可以删除')
  await Promise.all([page.waitForEvent('dialog').then(d => d.accept()), act('delete',row('add3')).click()])
  await row('add3').waitFor({state:'detached'})
  assert.equal(last().method,'DELETE')
  assert.equal(last().p,'additions/add3')
  await tool('add')
  await save('只在确认后写入正文')
  await act('body',row('add4')).click()
  await block(1).locator('[data-msentence]').waitFor()
  assert.deepEqual(last().body,{state:'body',expected_revision:5})
  assert.equal(await block(1).locator('[data-msentence]').innerText(),'只在确认后写入正文')
  await wait()
  await tool('edit')
  fail=409
  sections[0].revision++
  sections[0].blocks[0]=paragraph('另一页的修订')
  await save('未提交的草稿')
  await act('reload').waitFor()
  assert.equal(await editor.inputValue(),'未提交的草稿')
  assert.equal(await act('save').count(),0)
  await act('cancel').click()
  fail=0
  await act('reload').click()
  await wait()
  assert.equal(await text(),'另一页的修订')
  const late=hold('chapters/ch0/changes')
  await act('refresh').click()
  await late.sent
  await page.locator('.bnav button').click()
  await block(0).locator('[data-msentence]').filter({hasText:'定稿内容'}).waitFor()
  await wait()
  late.release()
  await late.received
  assert.equal(await act('edit').count(),0)
  assert.equal(await act('ai').count(),0)
  await tool('add')
  await save('只能存为笔记')
  await row('add5').waitFor()
  assert.equal(await act('body').count(),0)
  assert.equal(await act('note').count(),1)
  wrong=true
  await act('refresh').click()
  await act('reload').waitFor()
  assert.equal(await row('add5').count(),0)
  wrong=false
  await act('reload').click()
  await wait()
  const count=writes.length
  data['/v1/auth/session']={user_id:'another',csrf_token:'other'}
  data['/v1/learning/shelf']=[]
  const reload=page.waitForEvent('load')
  await act('note',row('add5')).click()
  await reload
  assert.equal(await row('add5').count(),0)
  await page.evaluate(()=>location.hash='learning/shelf')
  await page.getByText('没有符合的内容',{exact:true}).waitFor()
  assert.equal(writes.length,count)
  assert.ok(writes.every(w=>w.csrf==='fixture' && ['POST','DELETE'].includes(w.method)))
  assert.deepEqual(errors,[])
  console.log('Studio learning suggestions and additions offline OK')
} finally {
  await browser.close()
}
