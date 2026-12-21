// The learning coach checks Feynman explanations and asks interview follow-ups (0009 LS-5-8/9):
// the keyword pass answers at once, then the coach's judgment replaces it when its task lands.
import { fulfillLearningAsset } from './learning-asset.mjs'
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true})
try {
  const ctx=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1520,height:950}})
  const page=await ctx.newPage()
  page.setDefaultTimeout(9000)
  const errors=[]
  page.on('pageerror',err=>{errors.push(err.message);console.error(err.stack)})
  const raw='<img src=x onerror="throw Error(7)">'
  const uid=n=>'00000000-0000-4000-8000-'+n.toString(16).padStart(12,'0')
  const files={'/':'index.html','/studio/app.css':'app.css','/studio/app.js':'app.js'}
  const data={
    '/v1/auth/session':{user_id:'owner',csrf_token:'fixture'},
    '/v1/me':{username:'fixture'},'/v1/daily/calendar':{events:[],marks:[]},
    '/v1/workspaces/bootstrap':['research','daily','learning'].map(key=>({key,bot_ids:[],scope_id:key,hub_id:key})),
    '/v1/duties':{},'/v1/learning/spaces':[{id:'a',title:'练习甲',kind:'research'}],
  }
  const list=[{id:'source',label:'触发',gist:'触发条件'},{id:'target',label:'环节',gist:'目标环节'}]
  const feynman={id:uid(1),node_id:'target',question:'为什么要这一步？',version:1,attempts:0,
    chain:[{text:'触发条件',node_id:'source',keys:['触发']},{text:'目标环节',node_id:'target',keys:['环节']}],
    note:'关键词初判：讲到了概念不等于讲对了；学习教练会逐环检查。',last_check:null}
  let interview, coachReady=false
  const prefix='/v1/learning/'
  await page.route('**/*',async route=>{
    const req=route.request(),{origin,pathname:path,searchParams}=new URL(req.url())
    if (origin!=='https://mantle.invalid') return route.abort()
    const learningAsset = fulfillLearningAsset(route)
    if (learningAsset) return learningAsset
    if (files[path]) return route.fulfill({body:readFileSync(new URL('../dist/'+files[path],import.meta.url)),
      contentType:path==='/'?'text/html; charset=utf-8':path.endsWith('css')?'text/css':'application/javascript'})
    if (path==='/studio/boot.js') return route.fulfill({body:'',contentType:'application/javascript'})
    const method=req.method(),p=path.slice(prefix.length),space=searchParams.get('space')
    if (p==='graph') return route.fulfill({json:{nodes:space==='a'?list:[],links:[],suggestions:[],
      memberships:(space==='a'?list:[]).map(n=>({node_id:n.id,space_id:space,role:'trunk',state:'joined'}))}})
    if (p==='mastery') return route.fulfill({json:list.map(n=>({node_id:n.id,level:0,confirmed_links:0,angles:0,checks:[]}))})
    if (p==='feynman') {
      if (coachReady && feynman.attempts) feynman.last_check={covered:[0],rings:[
        {idx:0,covered:true,quote:'触发了'},{idx:1,covered:false,why:'没讲目标环节为什么必要'+raw}]}
      return route.fulfill({json:feynman})
    }
    if (p===`feynman/${feynman.id}/attempts`) {
      feynman.version++; feynman.attempts++; feynman.last_check=null; coachReady=false
      return route.fulfill({json:{feynman,covered:[],complete:false,review_task_id:uid(90)}})
    }
    if (p==='interviews' && method==='POST') {
      interview={id:uid(2),node_id:'target',question:'面试题',turns:[{q:'面试题'}],version:1,rings:2,
        passed:null,finished:false,covered:[],summary:'',gaps:[]}
      return route.fulfill({status:201,json:interview})
    }
    if (p===`interviews/${interview?.id}/answers`) {
      const body=req.postDataJSON()
      interview={...interview,version:interview.version+1,turns:[...interview.turns,{a:body.text}],covered:[0],
        coach_task_id:uid(91)}
      return route.fulfill({json:interview})
    }
    if (p===`interviews/${interview?.id}` && method==='GET') {
      if (!coachReady) return route.fulfill({json:interview})
      const {coach_task_id,...rest}=interview
      return route.fulfill({json:{...rest,version:interview.version+1,
        turns:[...interview.turns,{follow_up:'那目标环节为什么必须先触发？'+raw}],coach_task_id:null}})
    }
    return route.fulfill({json:data[path]??[]})
  })
  const host=page.locator('[data-live-drill]'), editor=host.locator('[data-drill-text]')
  const btn=name=>host.locator(`[data-drill="${name}"]`)
  const tab=async mode=>{
    await page.locator(`.kmodes [data-m="${mode}"]`).click()
    await page.locator(`[data-live-drill="${mode}"]`).waitFor()
  }
  await page.goto('https://mantle.invalid/#learning/kmap')
  await tab('feynman')
  await host.locator('[data-drill-node]').selectOption('target')
  await btn('start').click()
  await editor.waitFor()
  await editor.fill('触发了，然后就好了')
  await btn('answer').click()
  await host.getByText(/学习教练正在逐环检查/).waitFor()
  coachReady=true
  await host.getByText('学习教练已逐环检查。').waitFor()
  assert.match(await host.locator('.kchain li.ok .kq2').innerText(),/你写的：「触发了」/)
  assert.match(await host.locator('.kchain li.miss em').innerText(),/没讲目标环节为什么必要/)
  assert.equal(await host.locator('img').count(),0)

  coachReady=false
  await tab('interview')
  await host.locator('[data-drill-node]').selectOption('target')
  await btn('start').click()
  await editor.waitFor()
  await editor.fill('先触发')
  await btn('answer').click()
  await host.getByText('学习教练在想下一个追问…').waitFor()
  coachReady=true
  await host.getByText(/那目标环节为什么必须先触发/).waitFor()
  assert.equal(await host.getByText('学习教练在想下一个追问…').count(),0)
  assert.equal(await host.locator('img').count(),0)
  assert.deepEqual(errors,[])
  console.log('Studio learning coach: Feynman check and interview follow-up arrive after the keyword pass')
} finally {
  await browser.close()
}
