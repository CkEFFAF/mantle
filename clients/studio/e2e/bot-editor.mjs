// Offline exercise of the built Studio shell, lazy loader and avatar card.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { setImmediate } from 'node:timers/promises';

const { JSDOM } = createRequire(new URL('../../web/package.json', import.meta.url))('jsdom');
const read = name => readFileSync(new URL('../dist/' + name, import.meta.url), 'utf8');
const dom = new JSDOM(read('index.html'), {
  url:'https://mantle.invalid/studio/', runScripts:'outside-only', pretendToBeVisual:true,
});
const win = dom.window, doc = win.document, q = s => doc.querySelector(s);
win.matchMedia = () => ({matches:false, addEventListener(){}});
win.ResizeObserver = class { observe(){} disconnect(){} };
win.WebSocket = class { send(){} close(){} };
win.HTMLElement.prototype.scrollIntoView = () => {};
win.CSS = {escape:s=>s};
win.CSSStyleSheet = class { replaceSync(){} };
doc.adoptedStyleSheets = [];
win.structuredClone = structuredClone;
win.HTMLCanvasElement.prototype.getContext = () => new Proxy({measureText:()=>({width:12})}, {
  get:(obj,k)=>obj[k] || (()=>{}),
});
const id = n => '10000000-0000-4000-8000-' + String(n).padStart(12,'0');
const owner = id(1);
const bots = Array.from({length:5}, (_, i) => ({
  id:id(10+i), name:'研究员', status:'active', instructions:'说明 '+i, version:3,
  slug:'reader-'+i, scope_id:'user:'+owner+'/agent:reader-'+i,
  projects:[], runtime:{kind:'native'}, tools:['read'], skills:[], permission_mode:{preset:'ask_for_risky'},
}));
const spaces = ['research','learning','daily'].map((key,i) => ({
  id:id(20+i), key, title:key, icon:key, idx:i, hidden:false, version:1,
  scope_id:'user:'+owner+'/domain:'+key, hub_id:'user:'+owner+'/domain:'+key+'/project:hub',
  group_id:null, bot_ids:i ? [] : bots.map(b=>b.id), settings:{},
  bots:i ? [] : bots.map((b,idx)=>({bot_id:b.id, primary:true, idx, pending:1, running:2})),
}));
const session = {user_id:owner, csrf_token:'fixture'};
const fixtures = {
  '/v1/me':{username:'fixture'}, '/v1/auth/session':session, '/v1/bots':bots,
  '/v1/workspaces/bootstrap':spaces, '/v1/workspaces':spaces, '/v1/notifications':{items:[]},
  '/v1/scopes':{items:[]}, '/v1/daily/calendar':{events:[],marks:[]}, '/v1/duties':{},
  '/v1/notification-channels':{items:[{id:id(90),kind:'telegram',verified_at:'2026-01-01T00:00:00Z'},{id:id(91),kind:'email',verified_at:null}]},
};
const writes = [], reads = [];
const connector = {
  id:id(50), name:'助手 <img data-external>', version:4, workspaces:[spaces[0].id],
  status:'ok', transport:'http',
  tools:['notes.read','notes.edit','notes.deny','notes.disabled','notes.new'].map(name=>({
    name, description:'remote-message-hidden', input_schema_hash:'a'.repeat(64),
  })),
  tool_policy:{
    'notes.read':{action_class:'read', enabled:true, decision:null},
    'notes.edit':{action_class:'record.write', enabled:true, decision:'ask'},
    'notes.deny':{action_class:'delete', enabled:true, decision:'deny'},
    'notes.disabled':{action_class:'read', enabled:false},
  },
};
const isolated = {...connector, id:id(51), name:'跨工作面', workspaces:[spaces[1].id]};
const connectors = [connector, isolated];
const grants = new Map(), grantWrites = [];
const memoryRequests = [], devices = [];
let stepped = false;
let holdPreview;
function report(bot) {
  const agent=bot.runtime.kind==='acp', host=bot.runtime.device_id || id(80);
  const at='2026-12-22T00:00:00Z';
  return {
    bot_id:bot.id, version:bot.version, status:bot.status,
    workspaces:spaces.filter(w=>w.bot_ids.includes(bot.id)).map(w=>({id:w.id,title:w.title,primary:true})),
    executor:agent?{kind:'local_agent',agent:bot.runtime.agent,device_id:host,fallback:'native'}:
      {kind:'native',profile:'chat'},
    devices:agent?[{id:host,name:'工作站',preferred:true,allowed:true,online:true}]:[],
    tools:[{name:'read',source:'explicit',action_class:'read'},
      {name:'workspace.docs',source:'workspace',action_class:'record.write'},
      // Classes of the built-in tools, and one a later server may add: the card still opens.
      {name:'task.create',source:'default',action_class:'task.write'},{name:'later.tool',source:'default',action_class:'later.class'}],
    switches:['ask_user','memory.recall','device.run','records.put','later.tool'].map(name=>({name,action_class:'read',enabled:!bot.tools.includes('-'+name) && name!=='records.put' || bot.tools.includes(name)})),
    skills:[{name:'<img data-skill>',source:'builtin',pinned:true}],
    connectors:[...grants.values()].filter(g=>g.bot_id===bot.id).flatMap(g=>g.tools.map(tool=>({
      workspace_id:spaces[0].id,connector_id:g.connector_id,name:'外部笔记',tool,action_class:'read',decision:'ask',
    }))),
    permissions:{read:'allow','device.share':'deny','memory.write':'ask','agent.elevate':'ask','job.move':'deny',
      'trigger.create':'ask','share.outside_project':'deny'},
    memory:{private_count:7,recent:[{at,hits:2,decision:'allow'}],
      scopes:[{workspace_id:spaces[0].id,roots:['user:'+owner,bot.scope_id,spaces[0].scope_id+'/project:lab']}]},
    recent_tasks:[{created_at:at,status:'done'}],pending:1,running:2,automation_count:3,duties:['learning.write'],
  };
}
let catalogs = 0, grantFailure, staleRead, wrongBot;
let failure, holdRead, holdSession, failRefresh = false, editor;
win.fetch = async (url, opts={}) => {
  const path = url.split('?')[0];
  if (path === '/v1/auth/session' && holdSession) return holdSession;
  if (path === '/v1/workspaces' && failRefresh) return Response.json({}, {status:503});
  if (path === '/v1/memory/access') {
    memoryRequests.push(new URLSearchParams(url.split('?')[1]));
    return Response.json({items:[],grants:[],next_cursor:null});
  }
  if (path === '/v1/connectors') {
    catalogs++;
    return Response.json({items:connectors});
  }
  if (path === '/v1/devices/overview') return Response.json({items:devices.map(device=>({device}))});
  if (path === '/v1/devices/'+id(90)+'/agents') return Response.json({items:[{adapter:'claude',tier:'acp',available:true,auth_status:'unknown'},
    {adapter:'codex',tier:'acp',available:false,auth_status:'unknown'},{adapter:'gemini',tier:'acp',available:true,auth_status:'needs_login'}]});
  if (path === '/v1/devices/'+id(90)+'/agents/claude/models') return Response.json(modelReply);
  if (path === '/v1/devices/'+id(90)+'/invoke') return Response.json({ok:true,data:{home:'/home/me',allowed:['/']}});
  if (path === '/v1/auth/step-up') {stepped=JSON.parse(opts.body).password==='right'; return new Response(null,{status:stepped?204:401,headers:{'X-CSRF-Token':'after'}})}
  if (!path.startsWith('/v1/bots/')) return Response.json(fixtures[path] ?? []);
  const [, , , botID, action, cid] = path.split('/');
  const bot = bots.find(b=>b.id===botID);
  if (action === 'capabilities') return holdPreview || Response.json(report(bot));
  if (action === 'connectors') {
    if (opts.method === 'GET') {
      const list = [...grants.values()].filter(g=>g.bot_id===botID);
      if (wrongBot) return Response.json(list.map(g=>({...g,bot_id:other.id})));
      return Response.json(staleRead ? [] : list);
    }
    const body = opts.body && JSON.parse(opts.body);
    grantWrites.push({url, method:opts.method, body, headers:opts.headers});
    if (grantFailure) return Response.json({error:{code:'internal-detail-private'}}, {status:grantFailure});
    if (opts.method === 'DELETE') {
      grants.delete(cid);
      return new Response(null, {status:204});
    }
    const grant = {bot_id:botID,connector_id:cid,grant_id:id(60+grantWrites.length),tools:body.tools};
    grants.set(cid,grant);
    return Response.json(grant);
  }
  if (opts.method === 'GET') {
    reads.push(botID);
    return holdRead || Response.json(bot);
  }
  const body = JSON.parse(opts.body);
  writes.push({path, method:opts.method, body, headers:opts.headers});
  if ((body.placement || body.permission_mode || Object.values(body.tool_switches||{}).includes(true)) && !stepped) return Response.json({error:{code:'step_up_required'}},{status:401});
  if (failure) return Response.json({error:{code:'must not display'}}, {status:failure});
  if (action) bot.status = action === 'pause' ? 'paused' : 'active';
  else {
    const {executor,placement,tool_switches,...rest}=body;
    if (placement) Object.assign(rest,placement);
    if (tool_switches) rest.tools=Object.entries(tool_switches).reduce((all,[n,on])=>[...all.filter(t=>t!==n&&t!=='-'+n),on?n:'-'+n],bot.tools);
    Object.assign(bot, rest);
    if (executor) {
      bot.runtime=executor.kind==='native'?{kind:'native'}:{...executor,kind:'acp'};
    }
  }
  bot.version++;
  return Response.json(bot);
};
let modelReply={models:[{id:'opus',name:'Opus',about:'最强',efforts:[{id:'low',name:'Low'},{id:'high',name:'High'}]},{id:'haiku',name:'Haiku',about:'最快',efforts:[]}],current:'opus'};
win.__localImport = async path => {
  if (path.startsWith('/studio/memory-access.js?v='))
    return win.eval('(()=>{'+read('memory-access.js').replace('export function mount','function mount')+';return {mount}})()');
  for (const [name,entry] of [['bots-page.js','mountBots'],['group-chat.js','mountChat']])
    if (path.startsWith('/studio/'+name+'?v='))
      return win.eval('(()=>{'+read(name).replace('export function ','function ')+';return {'+entry+'}})()');
  if (!/^\/studio\/bot-editor\.js\?v=[0-9a-f]{10}$/.test(path)) throw Error('unhandled asset');
  return editor ??= win.eval('(()=>{' + read('bot-editor.js').replace('export function ', 'function ') +
    ';return {openBotEditor}})()');
};
const key = bot => 'b'+bot.id.replaceAll('-','');
const anchor = bot => q('.conv [data-studio-bot="'+key(bot)+'"]');
const name = () => q('#botpop [name=name]');
const description = () => q('#botpop [name=instructions]');
const save = () => q('#botpop [data-save]');
function type(field, value) {
  field.value = value;
  field.dispatchEvent(new win.Event('input', {bubbles:true}));
}
const selected = bots[0], other = bots[4];
async function open(bot=selected) {
  anchor(bot).click();
  await setImmediate();
  assert.equal(name().value, bot.name);
  assert.equal(description().value, bot.instructions);
  assert.ok(save().disabled);
}
try {
  win.eval(read('app.js').replaceAll('import(', '__localImport('));
  await setImmediate();
  assert.equal(editor, undefined);
  // Colour and shape follow the id; everything a person reads is the same.
  const plain = bot => anchor(bot).className.replace(/(accent|teal|amber|violet|rose|gray) s\d/, '');
  assert.equal(plain(selected), plain(other));
  assert.equal(anchor(selected).textContent, anchor(other).textContent);
  q('[data-act=cmdk]').click();
  q('#mgmt .mgnav [data-s=bots]').click();
  await setImmediate();
  q('#mgmt .botc button[data-studio-bot]').click();
  await setImmediate();
  assert.equal(name().value, selected.name);
  assert.equal(description().value, selected.instructions);
  assert.deepEqual(reads, [selected.id]);
  type(name(), '   ');
  save().click();
  type(description(), '文'.repeat(20001));
  type(name(), '测试');
  save().click();
  assert.equal(writes.length, 0);
  const newName = '新伙伴 <img alt="test">', text = '引用出处\n</textarea><img data-test>';
  type(name(), ' ' + newName + ' ');
  type(description(), text);
  for (const tab of ['cap','mem','run','ov']) q('#botpop [data-tab='+tab+']').click();
  assert.equal(description().value, text);
  assert.ok(q('#botpop [data-status]').disabled);
  session.csrf_token = 'fresh-fixture';
  save().click();
  save().click();
  await setImmediate();
  assert.equal(writes.length, 1);
  assert.equal(writes[0].method, 'PATCH');
  assert.equal(writes[0].path, '/v1/bots/'+selected.id);
  assert.deepEqual(writes[0].body, {name:newName, instructions:text, version:3});
  assert.equal(writes[0].headers['X-CSRF-Token'], session.csrf_token);
  assert.ok(writes[0].headers['Idempotency-Key']);
  assert.equal(q('#botpop'), null);
  assert.equal(q('#mgmt .botc b').textContent, newName);
  q('#mgmt .botc .av').click();
  await setImmediate();
  assert.equal(description().value, text);
  win.dispatchEvent(new win.KeyboardEvent('keydown', {key:'Escape'}));
  assert.equal(q('#botpop'), null);
  assert.equal(q('#mgmt').dataset.s, 'bots');
  q('#mgmt [data-act=mClose]').click();
  // The new name is in the list; the face stays with the bot.
  assert.match(anchor(selected).closest('.conv').textContent, new RegExp(newName));
  assert.doesNotMatch(anchor(other).closest('.conv').textContent, new RegExp(newName));
  for (const bot of [selected, other]) assert.ok(anchor(bot).querySelector('svg.fc .ey'));
  await open();
  assert.equal(q('img[data-test], img[alt=test]'), null);
  assert.ok(q('#botpop [data-execution][disabled]'));
  assert.equal(q('#botpop [name=contact]').value,'all');
  assert.ok(q('#botpop [data-contact-kinds]').hidden);
  type(description(), '');
  save().click();
  await setImmediate();
  assert.deepEqual(writes.at(-1).body, {instructions:'', version:4});
  await open();
  type(q('#botpop [name=style]'),' 先说结论 ');
  const contact=q('#botpop [name=contact]'), box=q('#botpop [data-channels]');
  const picked=()=>box.dispatchEvent(new win.Event('change',{bubbles:true}));
  contact.value='pick';picked();
  assert.match(box.textContent,/只留在收件箱/);
  assert.equal(box.querySelectorAll('input').length,1);
  box.querySelector('input').checked=true;picked();
  save().click();
  await setImmediate();
  const rules=writes.at(-1).body.notify;
  assert.equal(writes.at(-1).body.style,'先说结论');
  assert.deepEqual(rules['task.done'].normal,['in_app','digest','telegram']);
  assert.equal(q('#botpop'),null);
  await open();
  assert.equal(q('#botpop [name=style]').value,'先说结论');
  assert.equal(q('#botpop [name=contact]').value,'pick');
  assert.ok(q('#botpop [data-contact-kinds] input').checked);
  q('#botpop [name=contact]').value='all';
  q('#botpop [data-channels]').dispatchEvent(new win.Event('change',{bubbles:true}));
  save().click();
  await setImmediate();
  assert.deepEqual(writes.at(-1).body,{version:6,notify:{}});
  selected.notify={'task.done':{normal:['digest']}};
  await open();
  assert.equal(q('#botpop [name=contact]').value,'custom');
  assert.ok(save().disabled);
  delete selected.notify;
  selected.version=5;
  writes.length-=2;
  await open();
  assert.equal(description().value, '');
  for (const code of [403,404,409,422]) {
    failure = code;
    await open();
    type(name(), '未保存');
    save().click();
    await setImmediate();
    assert.equal(name().value, '未保存');
    assert.ok(q('#botpop [data-message]').textContent);
    assert.ok(!q('#botpop').textContent.includes('must not display'));
    assert.equal(save().disabled, code !== 422);
    assert.deepEqual(writes.at(-1).body, {name:'未保存', version:5});
  }
  failure = undefined;
  await open();
  const count = writes.length;
  session.user_id = id(2);
  type(name(), '拒绝');
  save().click();
  await setImmediate();
  assert.equal(writes.length, count);
  assert.equal(q('#botpop'), null);
  assert.match(q('#toast').textContent, /登录身份/);
  session.user_id = owner;
  session.mfa_pending = true;
  const before = reads.length;
  anchor(selected).click();
  await setImmediate();
  assert.equal(name(), null);
  assert.equal(reads.length, before);
  session.mfa_pending = false;
  holdRead = Response.json(other);
  anchor(selected).click();
  await setImmediate();
  assert.equal(name(), null);
  assert.equal(save(), null);
  holdRead = null;
  await open();
  let resume;
  holdSession = new Promise(resolve => { resume = resolve });
  type(name(), '关闭时取消');
  save().click();
  win.dispatchEvent(new win.KeyboardEvent('keydown', {key:'Escape'}));
  resume(Response.json(session));
  holdSession = null;
  await setImmediate();
  assert.equal(q('#botpop'), null);
  assert.equal(writes.length, count);
  holdRead = new Promise(resolve => { resume = resolve });
  anchor(selected).click();
  await setImmediate();
  holdRead = null;
  await open(other);
  resume(Response.json(selected));
  await setImmediate();
  assert.equal(description().value, other.instructions);
  for (const action of ['pause','resume']) {
    q('#botpop [data-status]').click();
    await setImmediate();
    assert.equal(writes.at(-1).path, '/v1/bots/'+other.id+'/'+action);
    assert.equal(writes.at(-1).method, 'POST');
    await open(other);
  }
  failRefresh = true;
  type(name(), '重载');
  save().click();
  await setImmediate();
  assert.match(q('#toast').textContent, /已保存.*刷新失败/);
  assert.equal(writes.length, count+3);
  await open(other);
  q('#botpop [data-chat]').click();
  assert.equal(q('#botpop'), null);
  assert.equal(q('.conv[aria-current=true]').dataset.id, key(other));
  assert.equal(writes.length, count+3);
  console.log('PASS Studio Bot editor · typed identity, save, reload, conflict, permissions and async races');

  failRefresh = false;
  const preview=section=>q('#botpop [data-preview='+section+']').textContent;
  await open();
  assert.match(preview('memberships'),/research · 主工作面/);
  // Every built-in tool is a switch, also one this page has no name for.
  assert.match(q('#botpop [data-tools]').textContent,/向你提问.*查记忆.*写记录.*运行命令.*later\.tool/);
  assert.equal(q('#botpop [data-tools] [value="records.put"]').checked,false);
  assert.equal(q('#botpop [data-activity-badge]').textContent,'3');
  assert.match(preview('mounted'),/<img data-skill> · 内置 · 置顶/);
  assert.equal(q('#botpop img[data-skill]'),null);
  assert.equal(q('#botpop [name=mode]').value,'ask_for_risky');
  assert.match(q('#botpop [data-class="files.write"]').options[0].textContent,/先问我/);
  assert.match(q('#botpop [data-class=read]').options[0].textContent,/允许/);
  assert.match(preview('run'),/教材编写.*自提醒3.*待处理 1 · 运行中 2.*已完成/);
  assert.match(preview('recall'),/7 条.*Bot 私有.*项目 · lab.*允许 · 2 条/);
  assert.ok(!preview('recall').includes(owner));
  const result={failure_streak:0,last_fired_at:null,last_result:null,next_fire_at:null};
  const summary={...result,schedule:1,remind:1,event:1};
  const scheduled={...result,name:'检查 <img data-rule>',kind:'schedule',source:'trigger',bot_id:selected.id,enabled:true};
  fixtures['/v1/automation/overview']={
    workspace:null,key:null,summary,bots:[{...summary,bot_id:selected.id}],items:[
      {...scheduled,id:id(37),bot_id:other.id,name:'其他 Bot 的规则'},
      {...scheduled,id:id(38),enabled:false,name:'停用规则'},
      {...scheduled,id:id(39),kind:'event',name:'通知'},
      {...scheduled,id:id(40),next_fire_at:'2026-12-24T09:00:00Z'},
      {...scheduled,id:id(41),next_fire_at:'2026-12-23T09:00:00Z',kind:'remind',source:'reminder',name:'提醒',failure_streak:2},
    ],
  };
  q('#botpop [data-tab=run]').click();
  await setImmediate();
  assert.match(preview('run'),/自动化 · 3.*提醒.*连续失败 2 次.*检查 <img data-rule>.*通知.*等待事件/);
  assert.doesNotMatch(preview('run'),/其他 Bot|停用规则/);
  assert.equal(q('#botpop img[data-rule]'),null);
  assert.equal(doc.querySelectorAll('#botpop [data-activity-badge] i').length,3);
  delete fixtures['/v1/automation/overview'];
  type(name(),'草稿');
  q('#botpop [data-tab=mem]').click();
  assert.ok(q('#botpop [data-private-memory]').disabled);
  type(name(),selected.name);
  q('#botpop [data-private-memory]').click();
  await setImmediate();
  assert.equal(q('#botpop'),null);
  assert.equal(memoryRequests.at(-1)?.get('bot_id'),selected.id);
  assert.equal(q('#mgmt [data-mem-op=audit]'),null);
  q('#mgmt [data-mem-op=clear-bot]').click();
  await setImmediate();
  assert.equal(memoryRequests.at(-1).has('bot_id'),false);
  assert.ok(q('#mgmt [data-mem-op=audit]'));
  holdPreview=new Promise(resolve=>{resume=resolve});
  await open();
  type(description(),'保留编辑中的草稿');
  resume(Response.json(report(selected)));
  await setImmediate();
  assert.equal(description().value,'保留编辑中的草稿');
  assert.ok(q('[data-private-memory]').disabled);
  holdPreview=new Promise(resolve=>{resume=resolve});
  await open();
  session.user_id=id(2);
  resume(Response.json(report(selected)));
  await setImmediate();
  assert.equal(q('#botpop'),null);
  session.user_id=owner;
  holdPreview=Response.json(report(other));
  await open();
  assert.match(preview('memberships'),/重新打开/);
  assert.ok(name().readOnly && !q('[data-private-memory]'));
  holdPreview=null;
  console.log('PASS Studio Bot capabilities · scope, policy, private memory, drafts and identity races');
  const grantBox = () => q('#botpop [data-grants]');
  const checkboxes = () => [...grantBox().querySelectorAll('input[type=checkbox]')];
  const base = '/v1/bots/'+selected.id+'/connectors/'+connector.id;
  async function capabilities(bot=selected) {
    const previous = catalogs;
    await open(bot);
    assert.equal(catalogs, previous);
    q('#botpop [data-tab=cap]').click();
    await setImmediate();
    assert.equal(catalogs, previous+1);
  }
  assert.equal(grantWrites.length,0);
  holdPreview=Response.json({error:{code:'private-diagnostic'}},{status:503});
  await capabilities();
  assert.ok(!q('#botpop').textContent.includes('private-diagnostic'));
  assert.ok(!name().readOnly);
  assert.equal(checkboxes().length,0);
  grants.set(connector.id,{bot_id:selected.id,connector_id:connector.id,grant_id:id(72),tools:['notes.read']});
  holdPreview=Response.json({},{status:503});
  await capabilities();
  assert.equal(checkboxes().length,1);
  assert.ok(checkboxes()[0].checked && !checkboxes()[0].disabled);
  assert.match(checkboxes()[0].getAttribute('aria-label'),/保留原授权/);
  checkboxes()[0].click();
  assert.ok(!save().disabled);
  grants.clear();
  holdPreview=null;
  await capabilities();
  assert.equal(q('img[data-external]'),null);
  assert.ok(!grantBox().textContent.includes('remote-message-hidden'));
  assert.ok(!grantBox().textContent.includes(isolated.name));
  assert.deepEqual(checkboxes().map(b=>b.parentNode.textContent), ['notes.read','notes.edit']);
  checkboxes()[0].click();
  assert.ok(q('#botpop [data-status]').disabled);
  save().click();
  save().click();
  await setImmediate();
  assert.equal(grantWrites.length,1);
  assert.equal(grantWrites[0].url,base);
  assert.equal(grantWrites[0].method,'PUT');
  assert.deepEqual(grantWrites[0].body,{tools:['notes.read'],connector_version:4});
  assert.equal(grantWrites[0].headers['X-CSRF-Token'],session.csrf_token);
  assert.ok(grantWrites[0].headers['Idempotency-Key']);
  assert.equal(q('#botpop'),null);
  await capabilities(other);
  assert.deepEqual(checkboxes().map(b=>b.checked), [false,false]);
  await capabilities();
  assert.deepEqual(checkboxes().map(b=>b.checked), [true,false]);
  assert.match(preview('routes'),/外部笔记 · notes.readresearch · 读取资料 · 需询问/);
  checkboxes()[1].click();
  q('#botpop [data-tab=ov]').click();
  q('#botpop [data-tab=cap]').click();
  assert.ok(checkboxes()[1].checked);
  save().click();
  await setImmediate();
  assert.deepEqual(grantWrites[1].body,{tools:['notes.read','notes.edit'],connector_version:4,if_grant_id:id(61)});
  assert.equal(writes.length,count+3);
  await capabilities();
  for (const box of checkboxes()) box.click();
  save().click();
  await setImmediate();
  assert.equal(grantWrites[2].method,'DELETE');
  assert.equal(grantWrites[2].url,base+'?if_grant_id='+id(62));
  assert.equal(grantWrites[2].body,undefined);
  assert.equal(grants.size,0);

  // Existing broad grants must never be silently recreated, even on profile saves.
  grants.set(connector.id,{bot_id:selected.id,connector_id:connector.id,grant_id:id(70),tools:[]});
  await capabilities();
  assert.match(grantBox().textContent,/含后续启用/);
  assert.ok(checkboxes()[0].checked && checkboxes()[1].disabled);
  type(name(),'只改名称');
  save().click();
  await setImmediate();
  assert.equal(grantWrites.length,3);
  assert.deepEqual(writes.at(-1).body,{version:5,name:'只改名称'});
  await capabilities();
  checkboxes()[0].click();
  checkboxes()[1].click();
  save().click();
  await setImmediate();
  assert.deepEqual(grantWrites[3].body,{tools:['notes.read'],connector_version:4,if_grant_id:id(70)});
  wrongBot = true;
  await capabilities();
  assert.match(grantBox().textContent,/无法读取/);
  assert.equal(checkboxes().length,0);
  wrongBot = false;
  connector.workspaces = [];
  await capabilities();
  assert.equal(checkboxes().length,1);
  assert.ok(checkboxes()[0].checked);
  checkboxes()[0].click();
  save().click();
  await setImmediate();
  assert.equal(grantWrites[4].url,base+'?if_grant_id='+id(64));
  assert.equal(grants.size,0);
  connector.workspaces = [spaces[0].id];
  for (const code of [403,404,409,422]) {
    grantFailure = code;
    await capabilities();
    checkboxes()[0].click();
    save().click();
    await setImmediate();
    assert.match(q('#botpop [data-message]').textContent,/重新打开/);
    assert.ok(!q('#botpop').textContent.includes('internal-detail-private'));
    assert.ok(save().disabled && checkboxes()[0].disabled);
  }
  grantFailure = null;
  await capabilities();
  checkboxes()[0].click();
  const total = grantWrites.length;
  session.user_id = id(2);
  save().click();
  await setImmediate();
  assert.equal(grantWrites.length,total);
  assert.equal(q('#botpop'),null);
  session.user_id = owner;
  await capabilities();
  checkboxes()[0].click();
  type(name(),'不应写入');
  staleRead = true;
  save().click();
  await setImmediate();
  assert.match(q('#botpop [data-message]').textContent,/未能确认/);
  assert.ok(save().disabled);
  assert.equal(writes.length,count+4);
  staleRead = false;

  await capabilities();
  checkboxes()[1].click();
  selected.version++;
  save().click();
  await setImmediate();
  assert.equal(grantWrites.length,total+1);
  assert.match(q('#botpop [data-message]').textContent,/已变更/);

  // Revoke the old grant first. A later failure must not recreate it or send the profile.
  isolated.workspaces = [spaces[0].id];
  await capabilities();
  assert.ok(checkboxes()[0].checked);
  checkboxes()[0].click();
  checkboxes()[2].click();
  type(name(),'部分操作失败');
  selected.version++;
  save().click();
  await setImmediate();
  assert.equal(grantWrites.length,total+2);
  assert.equal(grantWrites.at(-1).method,'DELETE');
  assert.equal(grants.size,0);
  assert.equal(writes.length,count+4);
  assert.match(q('#botpop [data-message]').textContent,/已核对 1 项授权.*已变更/);
  assert.ok(save().disabled);
  assert.equal(name().value,'部分操作失败');
  devices.push({id:id(90),name:'VPS服务器',status:'online'},{id:id(91),name:'离线',status:'offline'});
  other.runtime = {kind:'acp',agent:'test'};
  await capabilities(other);
  assert.match(grantBox().textContent,/还没有允许/);
  assert.equal(checkboxes().length,0);
  other.runtime.device_id = id(90);
  other.home_device = other.runtime.device_id;
  other.allowed_devices = [id(91)];
  await capabilities(other);
  assert.equal(checkboxes().length,0);
  other.allowed_devices = [];
  await capabilities(other);
  assert.equal(q('#botpop [data-execution]').selectedOptions[0].textContent,'test · VPS服务器');
  assert.ok(checkboxes().length > 0);
  checkboxes()[0].click();
  other.allowed_devices = [id(91)];
  const beforeMismatch = grantWrites.length;
  save().click();
  await setImmediate();
  assert.equal(grantWrites.length, beforeMismatch);
  assert.ok(save().disabled);
  other.allowed_devices = [id(90)];
  await capabilities(other);
  checkboxes()[0].click();
  save().click();
  await setImmediate();
  assert.equal(grantWrites.at(-1).url, '/v1/bots/'+other.id+'/connectors/'+connector.id);
  assert.deepEqual(grantWrites.at(-1).body, {connector_version:4, tools:['notes.read']});
  await capabilities(other);
  assert.ok(checkboxes()[0].checked);
  other.allowed_devices = [id(91)];
  await capabilities(other);
  assert.equal(checkboxes().length,1);
  checkboxes()[0].click();
  save().click();
  await setImmediate();
  assert.equal(grantWrites.at(-1).method,'DELETE');
  assert.equal(grants.size,0);
  assert.ok(grantWrites.every(g=>g.method === 'DELETE' || g.body.tools.length > 0));
  const local = {...connector,id:id(52),name:'工作站资料',transport:'device_stdio',device_id:id(92)};
  connectors.push(local);
  other.allowed_devices=[id(90)];
  await capabilities(other);
  assert.ok(!grantBox().textContent.includes(local.name));
  other.allowed_devices.push(id(92));
  await capabilities(other);
  assert.ok(grantBox().textContent.includes(local.name+' · 设备 stdio'));
  const localChoice=()=>grantBox().querySelector('input[aria-label="工作站资料 · notes.read"]');
  localChoice().click();
  const beforeLocal=grantWrites.length;
  other.allowed_devices=[id(90)];
  save().click();
  await setImmediate();
  assert.equal(grantWrites.length,beforeLocal);
  assert.ok(save().disabled);
  other.allowed_devices=[id(90),id(92)];
  await capabilities(other);
  localChoice().click();
  save().click();
  await setImmediate();
  assert.equal(grantWrites.at(-1).url,'/v1/bots/'+other.id+'/connectors/'+local.id);
  assert.deepEqual(grantWrites.at(-1).body,{connector_version:4,tools:['notes.read']});
  await capabilities(other);
  assert.ok(localChoice().checked);
  other.allowed_devices=[id(90)];
  await capabilities(other);
  assert.ok(!localChoice());
  grantBox().querySelector('input[aria-label^="工作站资料 · 保留原授权"]').click();
  save().click();
  await setImmediate();
  assert.equal(grantWrites.at(-1).method,'DELETE');
  assert.equal(grants.size,0);
  // Answering with Claude Code on a device: found by itself, asks for the password once, and can be undone.
  const thinker=bots[3];
  const runs=()=>q('#botpop [data-execution]'), cwd=()=>q('#botpop [name=cwd]');
  await open(thinker);
  await setImmediate();
  assert.deepEqual([...runs().options].map(o=>[o.textContent,o.disabled]).slice(1),[['Claude Code · VPS服务器',false],['Gemini CLI · VPS服务器（要先在设备上登录）',true]]);
  assert.ok(cwd().closest('[data-agent]').hidden);
  runs().value=id(90)+'|claude';
  runs().dispatchEvent(new win.Event('change',{bubbles:true}));
  await setImmediate();
  assert.equal(cwd().value,'/home/me');
  type(cwd(),'relative');
  const runWrites=writes.length;
  save().click();
  assert.match(q('#botpop [data-message]').textContent,/完整目录/);
  assert.equal(writes.length,runWrites);
  type(cwd(),'/srv/notes');
  save().click();
  await setImmediate();
  q('#vstep [name=pw]').value='right';
  q('#vstep form').requestSubmit();
  await setImmediate();
  await setImmediate();
  assert.deepEqual(writes.at(-1).body.executor,{kind:'local_agent',device_id:id(90),agent:'claude',cwd:'/srv/notes',fallback:'native'});
  assert.ok(!q('#botpop'));
  await open(thinker);
  await setImmediate();
  assert.equal(cwd().value,'/srv/notes');
  assert.ok(save().disabled);
  // The agent's own models, then the levels of the chosen one; the choice is sent with the agent and read back.
  const modelOf=()=>q('#botpop [name=agentModel]'),levelOf=()=>q('#botpop [name=agentEffort]'),texts=el=>[...el.options].map(o=>o.textContent);
  const choose=(el,value)=>{el.value=value;el.dispatchEvent(new win.Event('change',{bubbles:true}))};
  assert.ok(!modelOf().closest('[data-models]').hidden);
  assert.deepEqual(texts(modelOf()),['Agent 自己的设置（Opus）','Opus — 最强','Haiku — 最快']);
  choose(modelOf(),'haiku');
  assert.deepEqual(texts(levelOf()),['这个模型没有这一项']);
  assert.ok(levelOf().disabled);
  choose(modelOf(),'opus');
  choose(levelOf(),'high');
  assert.equal(levelOf().selectedOptions[0].textContent,'高');
  save().click();
  await setImmediate();
  assert.deepEqual(writes.at(-1).body.executor,{kind:'local_agent',device_id:id(90),agent:'claude',cwd:'/srv/notes',fallback:'native',model:'opus',effort:'high'});
  modelReply={models:[],trouble:'old_client'};
  await open(thinker);
  await setImmediate();
  assert.deepEqual([modelOf().value,levelOf().value],['opus','high']);
  assert.match(q('#botpop [data-model-note]').textContent,/客户端版本太旧/);
  assert.ok(save().disabled);
  runs().value='native';
  runs().dispatchEvent(new win.Event('change',{bubbles:true}));
  save().click();
  await setImmediate();
  assert.equal(writes.at(-1).body.executor.kind,'native');
  // Limited to one device: choosing an agent elsewhere adds that device, in the same change.
  Object.assign(thinker,{home_device:null,allowed_devices:[id(91)]});
  await open(thinker);
  await setImmediate();
  const pick=(el,value)=>{el.value=value;el.dispatchEvent(new win.Event('change',{bubbles:true}))};
  const hostBox=n=>q('#botpop [data-hosts] [value="'+id(n)+'"]');
  assert.equal(q('#botpop [name=devices]').value,'pick');
  assert.ok(hostBox(91).checked && !hostBox(90).checked);
  pick(runs(),id(90)+'|claude');
  await setImmediate();
  assert.ok(hostBox(90).checked && hostBox(90).disabled);
  save().click();
  await setImmediate();
  assert.deepEqual(writes.at(-1).body.placement.allowed_devices.sort(),[id(90),id(91)]);
  assert.equal(writes.at(-1).body.executor.agent,'claude');
  assert.equal(thinker.runtime.device_id,id(90));
  // Devices, mode, single actions and tools are one save; an untouched card has nothing to save.
  Object.assign(thinker,{runtime:{kind:'native'},home_device:null,allowed_devices:[],permission_mode:{preset:'custom',rules:[
    {class:'files.write',decision:'allow'},{class:'read',scope:'user:x/domain:y',decision:'deny'}]}});
  await open(thinker);
  await setImmediate();
  assert.equal(q('#botpop [data-class="files.write"]').value,'allow');
  assert.match(q('#botpop [data-policy]').textContent,/另有 1 条/);
  pick(q('#botpop [name=devices]'),'pick');
  save().click();
  assert.match(q('#botpop [data-message]').textContent,/至少选一台/);
  hostBox(90).checked=true;
  q('#botpop [data-hosts]').dispatchEvent(new win.Event('change',{bubbles:true}));
  pick(q('#botpop [name=home]'),id(90));
  pick(q('#botpop [data-class="device.exec"]'),'deny');
  q('#botpop [data-tools] [value="device.run"]').click();
  q('#botpop [data-tools] [value="records.put"]').click();
  const single=writes.length;
  save().click();
  await setImmediate();
  assert.equal(writes.length,single+1);
  const {placement:put,permission_mode:mode,tool_switches:switched}=writes.at(-1).body;
  assert.deepEqual(put,{home_device:id(90),allowed_devices:[id(90)]});
  assert.deepEqual(mode.rules,[{class:'read',scope:'user:x/domain:y',decision:'deny'},{class:'files.write',decision:'allow'},{class:'device.exec',decision:'deny'}]);
  assert.deepEqual(switched,{'device.run':false,'records.put':true});
  assert.ok(!q('#botpop'));
  await open(thinker);
  await setImmediate();
  pick(q('#botpop [name=mode]'),'autopilot_within_limits');
  save().click();
  await setImmediate();
  const {limits}=writes.at(-1).body.permission_mode;
  assert.deepEqual([limits.usd_per_day,limits.gpu_hours_per_day,limits.allowed_devices],[5,8,[id(90)]]);
  assert.match(limits.quiet_hours.join(),/^\d\d:\d\d,\d\d:\d\d$/);
  await open(thinker);
  await setImmediate();
  assert.ok(save().disabled);
  console.log('PASS Studio stdio grants · target placement, stale save, reload and revoke');
  console.log('PASS Studio Bot connectors · scoped grants, replace, revoke, stale read, owner and policy checks');
} finally {
  win.dispatchEvent(new win.Event('pagehide'));
  win.close();
}
