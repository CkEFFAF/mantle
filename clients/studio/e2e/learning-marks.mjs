// Build first. Chromium and the API are fully offline, including auth and all chapter transitions.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const context=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1650,height:945}})
  const page=await context.newPage()
  page.setDefaultTimeout(5500)
  const errors=[], writes=[]
  page.on('pageerror',err=>{ errors.push(err.message); console.error(err.stack) })
  const raw='</textarea><img src=x onerror="throw Error(1)">'
  const book={id:'book',space_id:'space',title:'教材',desc:'',status:'done',goal:'research'}
  const chapters=['a','b'].map((id,idx)=>({id,book_id:book.id,title:'章节'+id,idx,version:1,status:'final'}))
  const section=(id,text)=>({id:'s'+id,chapter_id:id,idx:0,title:'小节'+id,revision:2,version:3,review:'ok',read_at:null,
    blocks:[{t:'p',s:[{sid:'s_1',text,cite:{kind:'unsourced'}},{sid:'s_2',text:'另一句内容',cite:{kind:'unsourced'}}]}]})
  const phrase='🌍一次，再一次，读懂[[11111111-1111-1111-1111-111111111111|向量]]'+raw
  const sa=section('a',phrase), sb=section('b','第二章内容')
  const marks='/v1/learning/books/book/annotations', rev='/v1/learning/sections/sa/revisions'
  const base={book_id:'book',kind:'comment',color:'yellow',ink:[],replies:[],section_revision:1,
    orphaned:false,version:1,created_at:'2026-11-02T00:00:00Z'}
  const anchor={chapter_id:'a',section_id:'sa',block_idx:0,sid:'s_1',offset:0}
  const uid=n=>'00000000-0000-4000-8000-'+n.toString(16).padStart(12,'0'), coach=uid(9)
  const records=[
    {...base,id:'old',anchor:{...anchor,quote:'读懂向量',sid:'s_old'},body:'可定位'+raw},
    {...base,id:'ambiguous',anchor:{...anchor,quote:'一次'},body:'重复片段'},
    {...base,id:'missing',anchor:{...anchor,quote:'已移除'},body:'无法定位'},
    {...base,id:'other',anchor:{...anchor,chapter_id:'b',section_id:'sb',quote:'第二章内容'},body:'另一章的批注'},
    {...base,id:'vis',anchor:{...anchor,kind:'visual',visual_id:'v',step:2,elements:[]},body:'插图批注'},
  ]
  const data={
    '/v1/auth/session':{user_id:'owner',csrf_token:'fixture'},
    '/v1/me':{username:'fixture'},
    '/v1/daily/calendar':{events:[],marks:[]},
    '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>({key,bot_ids:[],scope_id:key,hub_id:key})),
    '/v1/duties':{},
    '/v1/learning/spaces':[{id:'space',title:'空间',kind:'research'}],
    '/v1/learning/graph':{nodes:[],links:[],memberships:[],suggestions:[]},
    '/v1/learning/shelf':[book],
    '/v1/learning/books/book':{book,chapters},
    '/v1/learning/chapters/a':{chapter:chapters[0],sections:[sa]},
    '/v1/learning/chapters/b':{chapter:chapters[1],sections:[sb]},
    [marks]:records,
    [rev]:[
      {revision:1,created_at:'2026-10-02T00:00:00Z',source:'作者'+raw,blocks:[{t:'p',s:[{text:'修改前'+raw}]}]},
      {revision:2,created_at:'2026-11-02T00:00:00Z',source:'修改',blocks:sa.blocks},
    ],
  }
  data['/v1/bots']=[{id:coach,slug:'study-coach',name:'学习教练',status:'active',runtime:{kind:'native'},projects:['learning/project:hub']}]
  data['/v1/workspaces/bootstrap'][2].bot_ids=[coach]
  data['/v1/conversations/'+uid(1)+'/messages']=[
    {id:uid(2),author_kind:'user',author_id:'owner',status:'complete',content:[{type:'text',text:'问'}]},
    {id:uid(3),author_kind:'bot',author_id:coach,status:'complete',content:[{type:'text',text:'Bot 的回答'}]}]
  const files={'/':'index.html','/studio/app.css':'app.css','/studio/app.js':'app.js'}
  let delay, deny, conflict=false, lost=false, next=0
  const hold=path=>{
    let release
    const wait=new Promise(resolve=>{release=resolve})
    delay={path,wait}
    return {release,sent:page.waitForRequest(req=>req.url().endsWith(path)),received:page.waitForResponse(res=>res.url().endsWith(path))}
  }
  await page.route('**/*',async route=>{
    const req=route.request(), {origin,pathname:path,search}=new URL(req.url())
    if (origin!=='https://mantle.invalid') return route.abort()
    const learningAsset = fulfillLearningAsset(route)
    if (learningAsset) return learningAsset
    if (files[path]) return route.fulfill({body:readFileSync(new URL('../dist/'+files[path],import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('css')?'text/css':'application/javascript'})
    if (path==='/studio/boot.js') return route.fulfill({body:'',contentType:'application/javascript'})
    if (delay?.path===path) { const {wait}=delay; delay=null; await wait }
    if (path===deny) return route.fulfill({status:404,json:{error:{code:'not_found'}}})
    if (req.method()==='GET' || path==='/v1/workspaces/bootstrap') return route.fulfill({json:data[path]??[]})
    const body=req.postDataJSON()
    writes.push([req.method(),path+search,body,req.headers()['x-csrf-token']])
    if (conflict) {
      conflict=false
      return route.fulfill({status:409,json:{error:{code:'state_conflict'}}})
    }
    if (path===marks && req.method()==='POST') {
      const {expected_revision,...rest}=body
      const row={...base,...rest,id:'new'+(++next),section_revision:expected_revision}
      records.push(row)
      if (lost) { lost=false; return route.fulfill({status:503,json:{}}) }
      return route.fulfill({status:201,json:row})
    }
    if (path.endsWith('/replies')) {
      const row=records.find(a=>a.id===path.split('/').at(-2))
      row.replies=[...row.replies,body.message_id?{who:'bot:coach',name:'学习教练',text:'Bot 的回答'+raw,at:'2026-11-03T00:00:00Z'}:
        {who:'me',text:body.text,at:'2026-11-03T00:00:00Z'}]
      row.version++
      return route.fulfill({json:row})
    }
    if (req.method()==='PATCH') {
      const row=records.find(a=>a.id===path.split('/').at(-1))
      Object.assign(row,{body:body.body,version:row.version+1})
      return route.fulfill({json:row})
    }
    if (path==='/v1/learning/ask') return route.fulfill({json:{bot_id:coach,conversation_id:uid(1),message_id:uid(2),source_title:'',source_quote:''}})
    if (req.method()==='DELETE') {
      const i=records.findIndex(a=>a.id===path.split('/').at(-1))
      if (i!==-1) { records.splice(i,1); return route.fulfill({status:204}) }
    }
    return route.fulfill({status:400,json:{}})
  })
  const act=k=>page.locator(`[data-mact="${k}"]`)
  const card=page.locator('.shelf [data-id="book"]')
  const rail=page.locator('[data-mrail]')
  const first=page.locator('[data-msentence="0:0:0"]')
  const pick=async(start,end,action)=>{
    await first.evaluate((span,[start,end])=>{
      const nodes=document.createTreeWalker(span,NodeFilter.SHOW_TEXT)
      const range=document.createRange()
      for (let node=nodes.nextNode(),off=0;node;off+=node.length,node=nodes.nextNode()) {
        if (start>=off && start<off+node.length) range.setStart(node,start-off)
        if (end>off && end<=off+node.length) {range.setEnd(node,end-off);break}
      }
      getSelection().removeAllRanges()
      getSelection().addRange(range)
      span.dispatchEvent(new MouseEvent('mouseup',{bubbles:true}))
    },[start,end])
    await page.locator(`[data-pick="${action}"]`).click()
  }
  page.on('dialog',dialog=>dialog.accept())
  await page.goto('https://mantle.invalid/#learning/shelf')
  await card.click()
  await rail.getByText('可定位'+raw).waitFor()
  assert.equal(await first.locator('mark.cmk').innerText(),'读懂向量')
  assert.equal(await rail.getByText('原文已改').count(),3)
  assert.equal(await rail.getByText('图解 · 第 3 步').count(),1)
  assert.doesNotMatch(await rail.innerText(),/另一章的批注/)
  const readerMode=page.locator('[data-live-book] [data-act="lReader"]')
  await readerMode.click()
  assert.equal(await rail.count(),0)
  assert.equal(await page.locator('[data-live-book] mark').count(),0)
  await readerMode.click()
  await rail.getByText('可定位'+raw).waitFor()
  await act('history').click()
  const history=page.locator('[data-mhistory]')
  await history.getByText('第 1 版',{exact:false}).click()
  assert.ok((await history.innerText()).includes('修改前'+raw))
  assert.equal(await page.locator('[data-live-book] img[src=x]').count(),0)
  await act('noHistory').click()
  // Offsets count code points, not UTF-16 units. Highlight only the second occurrence.
  await pick(6,8,'green')
  await first.locator('.hl-g').waitFor()
  assert.deepEqual(writes[0],['POST',marks,{anchor:{...anchor,quote:'一次',offset:5},
    body:'',kind:'highlight',color:'green',expected_revision:2},'fixture'])
  assert.equal(await first.locator('.hl-g').innerText(),'一次')
  await pick(5,8,'wavy')
  await first.locator('.hl-u').first().waitFor()
  assert.equal(await first.innerText(),phrase.replace(/\[\[.+?\]\]/,'向量'))
  await pick(9,13,'comment')
  await page.locator('[data-mform] textarea').fill('我的批注'+raw)
  const save=hold(marks)
  await act('save').click()
  await save.sent
  assert.equal(await act('save').isDisabled(),true)
  assert.equal(writes.length,2)
  save.release()
  await save.received
  const mine=rail.locator('[data-mcard]').filter({hasText:'我的批注'})
  await mine.waitFor()
  assert.equal(writes[2][2].anchor.quote,'读懂向量')
  assert.equal(writes[2][2].body,'我的批注'+raw)
  await mine.getByText('回复',{exact:true}).click()
  await page.locator('[data-mform] textarea').fill('补充'+raw)
  await act('save').click()
  await mine.getByText('补充'+raw).waitFor()
  assert.deepEqual(writes[3],['POST',marks+'/new3/replies',{text:'补充'+raw,version:1},'fixture'])
  await mine.getByText('编辑',{exact:true}).click()
  const editor=page.locator('[data-mform] textarea')
  assert.equal(await editor.inputValue(),'我的批注'+raw)
  await editor.fill('改过的批注'+raw)
  await act('save').click()
  const edited=rail.locator('[data-mcard]').filter({hasText:'改过的批注'})
  await edited.waitFor()
  assert.deepEqual(writes[4],['PATCH',marks+'/new3',{body:'改过的批注'+raw,version:2},'fixture'])
  // The answer is filed by message id. The server reads its text and author.
  await edited.getByText('请 Bot 回答').click()
  const pop=page.locator('[data-reader-pop]')
  assert.equal(await pop.locator('[aria-label="问题"]').inputValue(),'改过的批注'+raw)
  await pop.locator('[aria-label="提问"]').click()
  await pop.locator('[data-qact=reply]').click()
  await edited.getByText('Bot 的回答'+raw).waitFor()
  await edited.getByText('学习教练').waitFor()
  assert.deepEqual(writes[6],['POST',marks+'/new3/replies',{message_id:uid(3),version:3},'fixture'])
  await edited.getByText('删除').click()
  await edited.waitFor({state:'detached'})
  assert.equal(writes[7][1],'/v1/learning/annotations/new3?version=4')
  assert.equal(await page.locator('[data-live-book] img[src=x]').count(),0)

  // A lost acknowledgement forces read-back, never a blind retry.
  lost=true
  await pick(2,4,'yellow')
  await first.locator('.hl-y').waitFor()
  assert.equal(writes.length,9)
  // A changed section must invalidate a stale selection and reload authoritative content.
  conflict=true
  sa.version++
  sa.revision++
  sa.blocks[0].s[0].text='已重写文本'
  await pick(5,8,'comment')
  await page.locator('[data-mform] textarea').fill('过期的输入')
  await act('save').click()
  await first.filter({hasText:'已重写文本'}).waitFor()
  await rail.getByText('可定位'+raw).waitFor()
  assert.equal(await first.locator('mark').count(),0)
  assert.equal(writes.length,10)
  assert.doesNotMatch(await rail.innerText(),/过期的输入/)
  assert.equal(await rail.getByText('原文已改').count(),7)
  const late=hold(rev)
  await act('history').click()
  await late.sent
  await page.locator('.bnav button').click()
  await rail.getByText('另一章的批注').waitFor()
  late.release()
  await late.received
  assert.equal(await history.count(),0)
  assert.doesNotMatch(await rail.innerText(),/可定位/)
  // A late list must not replace a more recent chapter, even on A → B → A.
  const old=hold(marks)
  await act('reload').click()
  await old.sent
  await page.locator('.bnav button').click()
  await rail.getByText('可定位'+raw).waitFor()
  old.release()
  await old.received
  assert.doesNotMatch(await rail.innerText(),/另一章的批注/)
  deny=marks
  await act('reload').click()
  await page.getByText('请从学习收纳打开一本书。',{exact:false}).waitFor()
  assert.equal(await page.locator('[data-mrail]').count(),0)
  deny=null
  await page.reload()
  await card.click()
  await rail.getByText('可定位'+raw).waitFor()
  const user=hold(marks)
  await act('reload').click()
  await user.sent
  data['/v1/auth/session']={user_id:'other',csrf_token:'different'}
  data['/v1/learning/shelf']=[]
  data['/v1/learning/spaces']=[]
  user.release()
  await user.received
  await page.getByText('没有符合的内容',{exact:true}).waitFor()
  assert.ok(!(await page.locator('body').innerText()).includes(raw))
  assert.deepEqual(errors,[])
  console.log('OK: revision history, annotation anchors, overlap, replies, conflicts, account and chapter isolation')
} finally {
  await browser.close()
}
