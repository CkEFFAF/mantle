// Offline DOM tests. No remote providers, device connections or user accounts.
import { emptySection } from './settings-cache.mjs'
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { setImmediate } from 'node:timers/promises';
import { mountModels } from '../dist/model-settings.js';
import { accountEdit, cloudUrl, monthlyLimits, simpleRoute } from '../dist/model-accounts.js';

const { JSDOM } = createRequire(new URL('../../web/package.json', import.meta.url))('jsdom');
const dom = new JSDOM('<div class="mgbox"><main></main></div>', {url:'https://mantle.invalid/studio/'});
const win = dom.window, doc = win.document;
const q = selector => doc.querySelector(selector);
const btn = action => q('[data-model="'+action+'"]');
const input = name => q('.v6dr [name="'+name+'"]');
const text = () => q('[data-result]')?.textContent || q('[data-model-note]')?.textContent || '';
const id = n => '10000000-0000-4000-8000-' + String(n).padStart(12,'0');
const owner = id(1);
const live = {uid:owner, bots:[]};
const session = {user_id:owner,csrf_token:'first-fixture'};
const account = {id:id(2),label:'个人 <img>',kind:'user',adapter:'opencode_go',base_url:null,
  masked_hint:'abc…last',status:'ok',version:4,allowed:{bots:[id(6)]}};
const shared = {...account,id:id(3),label:'实例',kind:'instance',adapter:'deepseek'};
const accounts = [account,shared];
const model = {account_id:account.id,adapter:account.adapter,model:'sim/chat',info:{tools:true,json:true},enabled:true};
const other = {...model,model:'sim/vision',info:{vision:true,training:true},enabled:true};
const profiles = [{profile:'chat',version:8,bindings:[{account_id:account.id,model:model.model,conditions:{}}]}];
const limit = {id:id(4),target:{account:account.id},period:'month',unit:'usd',amount:'15',
  label:'测试限额',version:3,action:'warn',switch_profile:null,spent:'2'};
const fixtures = {
  '/v1/auth/session':session, '/v1/providers':accounts, '/v1/models':[model,other],
  '/v1/usage/limits':[limit,{...limit,id:id(15),target:undefined}], '/v1/routing':profiles,
  '/v1/routing/background/status':[{profile:'distill',source:'device',problem:null},{profile:'summarize',source:'none',problem:null}],
  '/v1/usage/cards':[{kind:'opencode_go',account_id:account.id,windows:[{kind:'rolling_5h',percent_used:'33'}]}],
  '/v1/devices':{items:[{id:id(7),name:'工位',status:'online'}, {id:id(8),name:'共享',shared_by:owner},
    {id:id(9),name:'旧设备',revoked_at:'2026-01-01'}]},
  ['/v1/devices/'+id(7)+'/inventory']:{data:{agents_models:{ollama:true}},excluded:[]},
};
const calls = [], writes = [], tests = {arxiv:'unreachable',formulas:'invalid'};
let verify = false, reject = 0, pauseSession, mismatched = false;
win.HTMLElement.prototype.scrollIntoView = () => {};
Object.assign(globalThis,{window:win, document:doc, confirm:()=>true, uiAsk:async()=>true});
globalThis.fetch = async (path,opts) => {
  if (opts.mode!=='same-origin' || opts.cache!=='no-store' || opts.credentials!=='same-origin' ||
      opts.redirect!=='error' || !/^\/(admin\/)?v1\//.test(path)) mismatched = true;
  calls.push(path);
  if (!opts.method) {
    if (pauseSession && path==='/v1/auth/session') return pauseSession;
    return Response.json(fixtures[path.split('?')[0]] ?? []);
  }
  const body = opts.body && JSON.parse(opts.body);
  const csrf = opts.headers['X-CSRF-Token'];
  if (csrf !== session.csrf_token) mismatched = true;
  writes.push({path,body,method:opts.method,csrf,key:opts.headers['Idempotency-Key']});
  if (reject) return Response.json({error:{code:'do-not-echo'}},{status:reject});
  if (path==='/v1/auth/step-up') {
    verify = false;
    session.csrf_token='after-fixture';
    return new Response(null,{status:204});
  }
  if (verify) return Response.json({error:{code:'step_up_required'}},{status:401});
  if (path==='/v1/papers/formula-key') return Response.json({configured:body.key!==null});
  if (path.startsWith('/v1/papers/services/')) return Response.json({status:tests[path.split('/')[4]]});
  if (path.startsWith('/admin/v1/models/')) {
    fixtures['/v1/models'].push({...model,model:'listed',info:body});
    return new Response(null,{status:204});
  }
  if (path==='/v1/providers') {
    const saved={...account,id:id(5),adapter:body.adapter,label:body.label,base_url:body.base_url??null,version:1};
    accounts.push(saved);
    return Response.json(saved,{status:201});
  }
  if (path.endsWith('/test')) return Response.json({status:'ok',models:['sim/chat','listed','<img>']});
  if (path==='/v1/models/'+account.id+'/sim%2Fchat') {
    model.enabled=body.enabled;
    return new Response(null,{status:204});
  }
  if (path.startsWith('/v1/routing/')) {
    const profile=path.split('/').at(-1), at=profiles.findIndex(p=>p.profile===profile);
    if (opts.method==='DELETE') {
      profiles.splice(at,1);
      return new Response(null,{status:204});
    }
    if (at<0) profiles.push({profile});
    return Response.json(Object.assign(profiles.at(at),body,{version:(body.version||0)+1}));
  }
  if (path==='/v1/usage/limits/'+limit.id) {
    Object.assign(limit,body,{version:body.version+1});
    return Response.json(limit);
  }
  if (opts.method==='DELETE') {
    accounts.splice(accounts.findIndex(a=>path.endsWith(a.id)),1);
    return new Response(null,{status:204});
  }
  if (body.label) account.label=body.label;
  if (body.note!==undefined) account.note=body.note;
  if (body.base_url) account.base_url=body.base_url;
  account.version++;
  return Response.json(account);
};
const ctx = {root:q('main'),active:()=>true,owner,live,
  esc:value=>String(value).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;'),
  stepUp:async()=>{verify=false;return true},
  av:()=>'',ic:()=>'',mgH:(title,sub,action)=>action};
const click = async action => { btn(action).click(); await setImmediate() };
const unrelated=[null,{...limit,target:undefined},{...limit,target:{bot:id(6)}},
  {...limit,target:{account:account.id,bot:id(6)}}];
assert.deepEqual(monthlyLimits(unrelated,undefined),[]);
assert.deepEqual(monthlyLimits([limit,...unrelated],account.id),[limit]);
const open = (n=0) => q('[data-card="'+n+'"]').click();
function type(name,value) {
  const el=input(name);
  el.value=value;
  el.dispatchEvent(new win.Event('input',{bubbles:true}));
}
function change(el) { el.dispatchEvent(new win.Event('change',{bubbles:true})) }
for (const unsafe of ['http://127.0.0.1','https://key@host.invalid','https://host.invalid/?api=x','https://host.invalid/#x',
  'https://localhost:11434','https://127.0.0.1:11434','https://[::1]'])
  assert.equal(cloudUrl(unsafe),'');
assert.ok(!simpleRoute({version:1,bindings:[{conditions:{avoid_peak:true}}]}));
assert.ok(simpleRoute({version:1,bindings:[{},{}]}));
assert.ok(!simpleRoute({version:1,bindings:[{},{},{}]}));
assert.ok(accountEdit(shared,'X','','').error);
let detach = mountModels({...ctx,cache:emptySection(dom.window)});
try {
  await setImmediate();
  assert.match(ctx.root.textContent,/5 小时\s*33%/);
  assert.equal(q('img'),null);
  open(1);
  assert.equal(input('apiKey'),null);
  assert.equal(btn('save'),null);
  await click('cancel');
  open();
  assert.equal(input('apiKey').value,'');
  type('label','新名称');
  verify = true;
  await click('save');
  assert.equal(input('proof').disabled,false);
  await click('factor');
  reject=401;
  type('proof','bad-fixture');
  await click('save');
  assert.match(text(),/验证未通过/);
  assert.equal(input('proof').value,'');
  reject=0;
  type('proof','fixture-code');
  await click('save');
  assert.equal(q('.v6dr'),null);
  assert.deepEqual(writes.at(-1).body,{version:4,label:'新名称'});
  assert.equal(writes.at(-1).csrf,'after-fixture');
  assert.equal(writes.at(-2).path,'/v1/auth/step-up');
  assert.equal(q('[data-card="0"] b').textContent,'新名称');
  open();
  assert.equal(input('label').value,'新名称');
  type('endpoint','https://example.invalid/v1');
  const count=writes.length;
  await click('save');
  assert.equal(writes.length,count);
  assert.match(text(),/重新输入/);
  type('apiKey','dummy-fixture-credential');
  await click('save');
  assert.equal(writes.at(-2).body.base_url,'https://example.invalid/v1');
  assert.equal(writes.at(-1).path,'/v1/providers/'+account.id+'/test');
  assert.ok(!doc.body.innerHTML.includes('dummy-fixture-credential'));
  open();
  assert.equal(input('endpoint').value,'https://example.invalid/v1');
  assert.equal(input('apiKey').value,'');
  assert.match(q('.v6ms').textContent,/待管理员登记/);
  assert.equal(q('[data-register]'),null);
  await click('cancel');
  live.me={is_admin:true};
  open();
  q('[data-register="0"]').click();
  q('[data-register-form] [name=window]').value='99';
  await click('register');
  assert.match(text(),/1024/);
  q('[data-register-form] [name=window]').value='64000';
  verify=true;
  await click('register');
  assert.equal(writes.at(-1).path,'/admin/v1/models/opencode_go/listed');
  assert.equal(writes.filter(w=>w.path.startsWith('/admin/')).length,2);
  assert.deepEqual(writes.at(-1).body,{tools:true,json:true,vision:false,reasoning:false,context_window:64000});
  assert.match(text(),/已登记 listed/);
  assert.equal(q('[data-entry]'),null);
  type('note','实验室共用');
  await click('save');
  assert.deepEqual(Object.keys(writes.at(-1).body).sort(),['note','version']);
  open();
  assert.equal(input('note').value,'实验室共用');
  assert.equal(q('.v6ms img'),null);
  type('amount','25.00');
  await click('save');
  assert.equal(writes.at(-1).body.action,'warn');
  assert.equal(writes.at(-1).body.unit,'usd');
  assert.equal(writes.at(-1).body.version,3);
  open();
  assert.equal(input('amount').value,'25.00');
  for (const status of [403,404,409,422,503]) {
    reject=status;
    type('label','草稿');
    const previous=writes.length;
    await click('save');
    assert.equal(writes.length,previous+1);
    assert.equal(input('label').value,'草稿');
    assert.ok(text() && !text().includes('do-not-echo'));
    assert.equal(btn('save').disabled,[403,404,409].includes(status));
    await click('cancel');
    open();
  }
  reject=0;
  await click('cancel');
  const use=(key,slot=0)=>q('[data-use="'+key+'"][data-slot="'+slot+'"]');
  const pick=async(key,slot,value)=>{const el=use(key,slot);el.value=value;change(el);await setImmediate()};
  const bind=(...names)=>names.map(name=>({account_id:account.id,model:name}));
  await pick('chat',0,'1');
  assert.deepEqual(writes.at(-1).body,{version:8,bindings:bind(other.model)});
  await pick('chat',1,'1');
  assert.deepEqual(writes.at(-1).body.bindings,bind(other.model));
  assert.match(text(),/只保留了主模型/);
  await pick('chat',1,'0');
  assert.deepEqual(writes.at(-1).body.bindings,bind(other.model,model.model));
  assert.equal(use('chat',1).value,'0');
  assert.equal(use('distill',1),null);
  // Background work names its provider, offers every model, and says when it waits.
  const row = key => use(key).closest('.v6u').textContent;
  assert.deepEqual([...use('distill').querySelectorAll('optgroup')].map(g=>g.label),[account.label]);
  assert.deepEqual([...use('distill').options].map(o=>o.textContent),['只用设备上的本地模型',model.model,'sim/vision（内容会被用于训练）','listed']);
  assert.equal(use('chat').querySelectorAll('optgroup option').length,3);
  assert.match(row('distill'),/由设备上的本地模型完成/);
  assert.match(row('summarize'),/已暂停：没有可用模型/);
  assert.match(row('classify'),/自动选择/);
  fixtures['/v1/routing/background/status']=[{profile:'distill',source:'chosen',problem:null},{profile:'summarize',source:'chosen',problem:'limit'}];
  await pick('distill',0,'0');
  assert.match(row('distill'),/发给所选供应商/);
  assert.match(row('summarize'),/已暂停：到达用量上限/);
  assert.equal(writes.at(-1).path,'/v1/routing/distill');
  assert.deepEqual(writes.at(-1).body,{bindings:bind(model.model)});
  await pick('distill',0,'');
  assert.equal(writes.at(-1).method,'DELETE');
  assert.match(text(),/只用设备上的本地模型/);
  assert.equal(profiles.length,1);
  assert.ok(!ctx.root.querySelector('[data-use]:disabled'));
  open();
  q('[data-enable="0"]').click();
  await setImmediate();
  assert.equal(writes.at(-1).path,'/v1/models/'+account.id+'/sim%2Fchat');
  assert.equal(q('[data-enable="0"]').checked,false);
  reject=403;
  q('[data-enable="0"]').click();
  await setImmediate();
  assert.equal(q('[data-enable="0"]').checked,false);
  reject=0;
  await click('cancel');
  await click('add');
  type('label','兼容服务');
  type('endpoint','https://example.invalid/v1');
  type('apiKey','dummy-fixture-credential');
  btn('save').click();
  btn('save').click();
  await setImmediate();
  const created=writes.filter(w=>w.path==='/v1/providers');
  assert.equal(created.length,1);
  assert.ok(created[0].key);
  assert.equal(accounts.length,3);
  open(2);
  await click('revoke');
  assert.equal(writes.at(-1).method,'DELETE');
  assert.equal(accounts.length,2);
  // Other services: hidden without papers, then a key is saved, tried and dropped.
  assert.equal(btn('formulas'),null);
  fixtures['/v1/papers/formula-key']={configured:false};
  await click('refresh');
  const formula=()=>btn('formulas').closest('.v6u').textContent;
  assert.match(formula(),/未接入/);
  assert.equal(btn('try-formulas'),null);
  await click('try-arxiv');
  assert.equal(writes.at(-1).path,'/v1/papers/services/arxiv/test');
  assert.match(btn('try-arxiv').closest('.v6u').textContent,/服务器连不上 arXiv/);
  await click('formulas');
  await click('save');
  assert.match(text(),/请先粘贴令牌/);
  type('apiKey','dummy-formula-token-1');
  await click('save');
  assert.deepEqual(writes.at(-2).body,{key:'dummy-formula-token-1'});
  assert.equal(writes.at(-1).path,'/v1/papers/services/formulas/test');
  assert.match(formula(),/令牌无效或额度用完/);
  assert.equal(doc.body.innerHTML.includes('dummy-formula-token-1'),false);
  tests.formulas='ok';
  await click('try-formulas');
  assert.match(formula(),/测试通过/);
  await click('formulas');
  await click('drop');
  assert.deepEqual(writes.at(-1).body,{key:null});
  assert.match(formula(),/未接入/);
  // Semantic search: an account ID and a token, never an address.
  const hidden='0a'.repeat(16), searching=()=>btn('search').closest('.v6u').textContent;
  assert.equal(btn('search'),null);
  fixtures['/v1/routing/background/status']=[{profile:'embed',source:'none',problem:null,waiting:12}];
  await click('refresh');
  assert.match(searching(),/未开启，现在只按关键词/);
  await click('search');
  assert.match(q('.v6dr').textContent,/会发给 Cloudflare/);
  assert.equal(btn('list'),null);
  type('endpoint','https://example.invalid');
  type('apiKey','dummy-fixture-token');
  await click('save');
  assert.match(text(),/Account ID 是 32 位/);
  type('endpoint',hidden.toUpperCase());
  fixtures['/v1/routing/background/status']=[{profile:'embed',source:'chosen',problem:null,waiting:7}];
  await click('save');
  const connected=writes.filter(w=>w.path==='/v1/providers').at(-1).body;
  assert.equal(connected.adapter,'cloudflare');
  assert.equal(connected.base_url,'https://api.cloudflare.com/client/v4/accounts/'+hidden+'/ai/v1');
  assert.match(text(),/过去的对话会在后台建立索引/);
  assert.match(searching(),/还有 7 段对话/);
  fixtures['/v1/routing/background/status']=[{profile:'embed',source:'chosen',problem:null,waiting:0,waiting_memories:3789}];
  await click('refresh');
  assert.match(searching(),/3789 条记忆/);
  assert.doesNotMatch(searching(),/索引已完成/);
  fixtures['/v1/routing/background/status'][0].waiting_memories=0;
  await click('refresh');
  assert.match(searching(),/索引已完成/);
  await click('try-search');
  assert.match(writes.at(-1).path,/^\/v1\/providers\/.+\/test$/);
  await click('search');
  assert.equal(input('endpoint').value,hidden);
  assert.equal(input('apiKey').value,'');
  type('endpoint','0b'.repeat(16));
  await click('save');
  assert.match(text(),/重新输入 API 令牌/);
  await click('cancel');
  accounts.at(-1).status='invalid';
  await click('refresh');
  assert.match(searching(),/已暂停：令牌无效/);
  accounts.pop();
  fixtures['/v1/routing/background/status']=[];
  profiles[0].bindings[0].conditions={projects:['restricted']};
  await click('refresh');
  assert.ok(q('[data-use=chat]').disabled);
  assert.ok(!q('[data-use=vision]').disabled);
  const snapshot=writes.length;
  await click('local');
  assert.equal(doc.querySelectorAll('[data-card]').length,1);
  assert.ok(!calls.some(p=>p.includes(id(8)) || p.includes(id(9))));
  open();
  assert.match(q('.v6dr').textContent,/设备端配置/);
  assert.equal(input('apiKey'),null);
  assert.equal(btn('save'),null);
  win.dispatchEvent(new win.KeyboardEvent('keydown',{key:'Escape'}));
  await click('cloud');
  open();
  type('label','不能发送');
  session.user_id=id(66);
  await click('save');
  assert.equal(writes.length,snapshot);
  assert.equal(q('.v6dr'),null);
  assert.match(ctx.root.textContent,/登录状态/);
  session.user_id=owner;
  detach();
  detach=mountModels({...ctx,cache:emptySection(dom.window)});
  await setImmediate();
  verify=true;
  open();
  type('label','身份确认后再提交');
  await click('save');
  assert.equal(input('proof').disabled,false);
  type('proof','not-sent');
  session.user_id=id(66);
  await click('save');
  assert.equal(writes.length,snapshot+1);
  assert.equal(q('.v6dr'),null);
  session.user_id=owner;
  verify=false;
  detach();
  detach=mountModels({...ctx,cache:emptySection(dom.window)});
  await setImmediate();
  open();
  type('apiKey','dummy-fixture-credential');
  const password=input('apiKey');
  let resume;
  pauseSession=new Promise(resolve=>{resume=resolve});
  btn('save').click();
  detach();
  resume(Response.json(session));
  await setImmediate();
  assert.equal(password.value,'');
  assert.equal(writes.length,snapshot+1);
  assert.equal(win.localStorage.length,0);
  assert.equal(win.sessionStorage.length,0);
  assert.equal(mismatched,false);
  console.log('PASS Studio models · provider CRUD, step-up, key rotation, authorization, reload, local inventory, limits, routing, model switches');
} finally { detach(); win.close() }
