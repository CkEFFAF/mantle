// W-09. Run the built Studio against an offline session and connector API.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';

const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core');
const origin='https://mantle.invalid';
const base='/v1/connectors';
const fakeSecret='browser-fixture-token';
const id=n=>n.toString(16).padStart(8,'0')+'-0000-4000-8000-000000000123';
const user=id(1), lab=id(10), study=id(11), existing=id(20), second=id(21), added=id(22);
const workspaces=['research','learning','daily'].map((key,idx)=>{
  const scope_id='user:'+user+'/domain:'+key;
  return {id:id(10+idx),key,scope_id,hub_id:scope_id+'/project:hub',icon:key,idx,
    title:['科研','学习','日常'][idx],bot_ids:[],group_id:null,version:1,hidden:false,settings:{},bots:[]};
});
const fixtures={
  '/v1/auth/session':{user_id:user,csrf_token:'fixture-only'},'/v1/me':{username:'fixture'},
  '/v1/bots':[],'/v1/workspaces/bootstrap':workspaces,'/v1/workspaces':workspaces,
  '/v1/daily/calendar':{events:[],marks:[]},'/v1/duties':{},'/v1/scopes':{items:[],next_cursor:null},
  '/v1/notifications':{items:[]},
};
const files=new Map([['/','index.html'],['/studio/boot.js','boot.js'],['/studio/app.js','app.js'],
  ['/studio/app.css','app.css'],['/studio/connectors.js','connectors.js']]);
const statusAt='2026-01-15T14:52:01Z';
const disabled={enabled:false,action_class:null,decision:null};
const tool={name:'catalog.lookup',description:'查询 <img src="fixture">',input_schema_hash:'a'.repeat(64)};
const changedTool={...tool,input_schema_hash:'b'.repeat(64)};
const suggest={enabled:false,action_class:'read',decision:null};
const row=(id,name,workspaces,auth_kind='none')=>({id,name,workspaces,auth_kind,transport:'http',url:'https://mcp.example.org/tools',
  tools:[tool],tool_policy:{[tool.name]:disabled},suggestions:{[tool.name]:suggest},status:'ok',checked_at:statusAt,
  version:1,created_at:statusAt,updated_at:statusAt});
const data=new Map([[existing,row(existing,'本地记录 <img>',[lab])],[second,row(second,'学习目录',[study])]]);
const changes=[];
const writes=[];
const routeErrors=[];
const pageErrors=[];
const browser=await chromium.launch({executablePath:process.env.CHROME,headless:true});
try {
  const page=await browser.newPage({viewport:{width:1500,height:920},offline:true,serviceWorkers:'block'});
  page.setDefaultTimeout(4500);
  await page.addInitScript(()=>{window.WebSocket=class {send(){} close(){}}});
  page.on('pageerror',()=>pageErrors.push('browser runtime error'));
  let assetReads=0, listReads=0, makeConflict=false, pauseDetail, releaseDetail;
  await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url()),pathname=url.pathname,method=req.method();
    const reply=(json,status=200)=>route.fulfill({json,status});
    if (url.origin!==origin) {
      routeErrors.push('unexpected external origin');
      return route.abort();
    }
    if (files.has(pathname)) {
      if (pathname==='/studio/connectors.js') assetReads++;
      return route.fulfill({body:readFileSync(new URL('../dist/'+files.get(pathname),import.meta.url)),
        contentType:pathname==='/'?'text/html; charset=utf-8':pathname.endsWith('.css')?'text/css':'application/javascript'});
    }
    if (pathname in fixtures) return reply(fixtures[pathname]);
    if (pathname==='/v1/automation/overview') {
      const key=url.searchParams.get('workspace'), workspace=workspaces.find(row=>row.key===key)?.id;
      const summary={schedule:1,remind:0,event:0,next_fire_at:null,last_fired_at:null,last_result:null,failure_streak:0};
      return reply({workspace,key,summary,bots:[],items:[]});
    }
    if (pathname!==base&&!pathname.startsWith(base+'/')) return reply([]);
    if (method==='GET'&&pathname===base) {
      listReads++;
      return reply({items:[...data.values()]});
    }
    const [connector,action]=pathname.slice(base.length+1).split('/');
    if (method==='GET') {
      if (!data.has(connector)) return reply({},404);
      if (action==='changes') return reply(changes.filter(change=>change.connector_id===connector));
      if (pauseDetail && connector===second) {
        pauseDetail();
        await new Promise(resolve=>{releaseDetail=resolve});
      }
      return reply(data.get(connector));
    }
    if (req.headers()['x-csrf-token']!=='fixture-only') routeErrors.push('missing connector CSRF');
    const body=req.postDataJSON();
    if (pathname===base&&method==='POST') {
      // Keep credentials outside the captured mutation history.
      if (body?.secret!==fakeSecret || body?.url!=='https://mcp.example.org/tools') routeErrors.push('invalid credential submission');
      const {name,auth_kind,workspaces}=body;
      writes.push({method,pathname,name,auth_kind,workspaces});
      const created=row(added,name,workspaces,auth_kind);
      data.set(added,created);
      return reply(created,201);
    }
    const current=data.get(connector);
    if (!current) return reply({},404);
    if (makeConflict) {
      makeConflict=false;
      current.version++;
      return reply({error:{code:'version_conflict',message:'internal detail'}},409);
    }
    if ((method==='DELETE'?Number(url.searchParams.get('version')):body?.version)!==current.version)
      routeErrors.push('stale connector request');
    if (method==='PATCH' && Object.hasOwn(body,'secret')) {
      if (body.auth_kind!=='bearer' || body.secret!==fakeSecret+'-replacement') routeErrors.push('invalid credential rotation');
      current.auth_kind='bearer';
      current.tool_policy={[tool.name]:disabled};
      current.status='disabled';
      current.checked_at=null;
      current.version++;
      writes.push({method,pathname,version:body.version,auth_kind:body.auth_kind});
      return reply(current);
    }
    writes.push({method,pathname,body,version:url.searchParams.get('version')});
    if (action==='test') return reply({status:'ok',checked_at:statusAt,tool_count:2});
    if (action==='refresh') {
      current.tools=[changedTool];
      current.tool_policy={[tool.name]:disabled};
      current.version++;
      changes.push({id:id(23),connector_id:connector,at:statusAt,added:[],removed:[],changed:[tool.name],acknowledged:false});
      return reply(current);
    }
    if (method==='PATCH') {
      if (body.workspaces) current.workspaces=body.workspaces;
      if (body.acknowledge_changes) {
        for (const change of changes) if (change.connector_id===connector) change.acknowledged=true;
      }
      for (const review of body.tool_reviews||[]) current.tool_policy[review.name]=review.policy;
      current.version++;
      return reply(current);
    }
    if (method==='DELETE') {
      data.delete(connector);
      return route.fulfill({status:204});
    }
    routeErrors.push('unexpected connector operation');
    return reply({},404);
  });

  await page.goto(origin+'/',{waitUntil:'networkidle'});
  assert.equal(assetReads,0);
  assert.equal(listReads,0);
  const settings=page.locator('#mgmt');
  const panel=settings.locator('[data-connectors]');
  const tab=key=>settings.locator('[data-w="'+key+'"]');
  await page.locator('#top [data-auto-part=top] button').click();
  await settings.locator('[data-act=mOpen][data-s=connectors]').click();
  await panel.getByRole('button',{name:'本地记录 <img>',exact:true}).waitFor();
  assert.equal(assetReads,1);
  assert.equal(await panel.getByRole('button',{name:'学习目录',exact:true}).count(),0);
  assert.equal(await panel.locator('img').count(),0);

  await panel.getByRole('button',{name:'本地记录 <img>',exact:true}).click();
  await panel.getByRole('button',{name:'测试连通性'}).click();
  await panel.getByText('连通性测试：正常 · 2 个工具。').waitFor();
  await panel.getByRole('button',{name:'刷新工具目录'}).click();
  await panel.getByText('参数变化：catalog.lookup').waitFor();
  assert.equal(await panel.getByRole('button',{name:'确认策略'}).isDisabled(),true);
  await panel.getByRole('button',{name:'确认目录变更'}).click();
  await panel.getByText('目录变更已确认。').waitFor();
  await panel.getByRole('checkbox',{name:'启用'}).check();
  await panel.getByRole('combobox',{name:'决定'}).selectOption('ask');
  await panel.getByRole('button',{name:'确认策略'}).click();
  await panel.getByText('工具策略已确认。').waitFor();
  assert.deepEqual(writes.at(-1).body,{version:3,acknowledge_changes:true,tool_reviews:[{
    name:tool.name,input_schema_hash:changedTool.input_schema_hash,policy:{enabled:true,action_class:'read',decision:'ask'},
  }]});
  assert.equal(await panel.locator('img').count(),0);

  const assignment=panel.locator('[data-connector-form="workspaces"]');
  await assignment.getByRole('checkbox',{name:'科研'}).uncheck();
  await assignment.getByRole('checkbox',{name:'学习'}).check();
  await assignment.getByRole('button',{name:'保存工作面'}).click();
  await panel.getByText('此范围暂无连接器').waitFor();
  assert.deepEqual(writes.at(-1).body.workspaces,[study]);
  await tab('learning').click();
  await panel.getByRole('button',{name:'本地记录 <img>',exact:true}).waitFor();

  let paused;
  const started=new Promise(resolve=>{paused=resolve});
  pauseDetail=paused;
  await panel.getByRole('button',{name:'学习目录',exact:true}).click();
  await started;
  await tab('all').click();
  await panel.getByRole('button',{name:'学习目录',exact:true}).waitFor();
  const oldDetail=page.waitForResponse(response=>new URL(response.url()).pathname===base+'/'+second);
  releaseDetail();
  await oldDetail;
  pauseDetail=null;
  assert.equal(await panel.getByRole('button',{name:'测试连通性'}).count(),0);

  await panel.getByRole('button',{name:'添加连接器'}).click();
  await panel.getByRole('textbox',{name:'名称'}).fill('新连接器');
  await panel.getByRole('textbox',{name:'HTTPS 地址'}).fill('https://mcp.example.org/tools?unexpected=1');
  await panel.getByRole('combobox',{name:'认证'}).selectOption('bearer');
  await panel.getByLabel('Bearer 令牌').fill(fakeSecret);
  const beforeCreate=writes.length;
  await panel.getByRole('button',{name:'添加并发现工具'}).click();
  await panel.getByText('请填写 HTTPS 地址，移除其中的账号、查询参数或片段。').waitFor();
  assert.equal(writes.length,beforeCreate);
  assert.equal(await panel.getByLabel('Bearer 令牌').inputValue(),'');
  await panel.getByRole('textbox',{name:'名称'}).fill('新连接器');
  await panel.getByRole('textbox',{name:'HTTPS 地址'}).fill('https://mcp.example.org/tools');
  await panel.getByRole('combobox',{name:'认证'}).selectOption('bearer');
  await panel.getByLabel('Bearer 令牌').fill(fakeSecret);
  await panel.getByRole('button',{name:'添加并发现工具'}).click();
  await panel.getByText('连接器已添加。').waitFor();
  assert.deepEqual(writes.at(-1),{method:'POST',pathname:base,name:'新连接器',auth_kind:'bearer',workspaces:[]});
  assert.ok(!await page.evaluate(secret=>document.documentElement.innerHTML.includes(secret) ||
    Object.values(localStorage).some(value=>value.includes(secret)) ||
    Object.values(sessionStorage).some(value=>value.includes(secret)),fakeSecret));

  makeConflict=true;
  await panel.getByRole('button',{name:'刷新工具目录'}).click();
  await panel.getByText('连接器已更新，请重新打开后再试。').waitFor();
  assert.equal(await panel.getByText('internal detail').count(),0);
  await panel.getByRole('button',{name:'新连接器',exact:true}).click();
  await panel.getByRole('button',{name:'删除',exact:true}).click();
  await panel.getByRole('button',{name:'确认删除'}).click();
  await panel.getByText('连接器已删除。').waitFor();
  assert.equal(writes.at(-1).version,'2');
  await panel.getByRole('button',{name:'学习目录',exact:true}).click();
  await panel.getByText('配置令牌',{exact:true}).click();
  await panel.getByLabel('新 Bearer 令牌').fill(fakeSecret+'-replacement');
  await panel.getByRole('button',{name:'保存新令牌'}).click();
  await panel.getByText('令牌已更新。请刷新工具目录，再确认策略。',{exact:true}).waitFor();
  assert.deepEqual(writes.at(-1),{method:'PATCH',pathname:base+'/'+second,version:1,auth_kind:'bearer'});
  assert.equal(await panel.getByRole('button',{name:'确认策略'}).isDisabled(),true);
  await panel.getByText('更换令牌',{exact:true}).click();
  assert.equal(await panel.getByLabel('新 Bearer 令牌').inputValue(),'');
  assert.ok(!await page.evaluate(secret=>document.documentElement.innerHTML.includes(secret) ||
    Object.values(localStorage).some(value=>value.includes(secret)) ||
    Object.values(sessionStorage).some(value=>value.includes(secret)),fakeSecret));
  assert.deepEqual(routeErrors,[]);
  assert.deepEqual(pageErrors,[]);
  assert.equal(assetReads,1);
  console.log('Studio connector panel verified offline');
} finally {
  await browser.close();
}
