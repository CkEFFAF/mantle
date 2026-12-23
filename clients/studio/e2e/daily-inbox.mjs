// Offline exercise of the built Studio shell, lazy loader and daily inbox.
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
win.structuredClone = structuredClone;
win.HTMLCanvasElement.prototype.getContext = () => new Proxy({measureText:()=>({width:12})}, {
  get:(obj,k)=>obj[k] || (()=>{}),
});
const id = n => '10000000-0000-4000-8000-' + String(n).padStart(12,'0');
const owner = id(1), member = id(2), outside = id(3);
const session = {user_id:owner,csrf_token:'fixture'};
const bots = [member,outside].map((key,i)=>({
  id:key, name:i ? '仅科研' : '日程 <img data-unsafe>', status:'active', version:1, slug:'bot-'+i,
  projects:[], runtime:{kind:'native'}, scope_id:'user:'+owner+'/agent:bot-'+i,
}));
const spaces = ['research','learning','daily'].map((key,i) => {
  const ids = i===0 ? [outside] : i===2 ? [member] : [];
  return {
    id:id(20+i), key, title:key, icon:key, idx:i, hidden:false, version:1,
    scope_id:'user:'+owner+'/domain:'+key, hub_id:'user:'+owner+'/domain:'+key+'/project:hub',
    group_id:null, bot_ids:ids, settings:{},
    bots:ids.map(bot_id=>({bot_id, primary:true, idx:0, pending:0, running:0})),
  };
});
const fixtures = {
  '/v1/me':{username:'fixture'}, '/v1/auth/session':session, '/v1/bots':bots,
  '/v1/workspaces/bootstrap':spaces, '/v1/workspaces':spaces, '/v1/notifications':{items:[]},
  '/v1/scopes':{items:[]}, '/v1/daily/calendar':{events:[],marks:[],todos:[]}, '/v1/duties':{},
};
const inbox = '/v1/daily/captures', routing = '/v1/daily/route-rules';
const captures = ['todo','row','event','goal_progress','memory'].map((kind,i)=>({
  id:id(40+i), kind, state:'pending', text:'条目'+i+' <img data-unsafe>', quote:'<p data-unsafe>',
  source:{kind:'file',label:'文档'}, created_at:'2026-12-22T12:00:00Z',
  proposal:{collection:'</option><img data-unsafe>'}, bot_id:i===2 ? outside : i===3 ? null : member,
  version:i+2, trust:i===4 ? 'untrusted' : 'internal',
}));
const rules = ['explicit_note','calendar_invite','learning_result'].map((builtin,i)=>({
  id:id(50+i), builtin, enabled:i!==1, match:{}, hits:i, version:3, action:'auto_accept',
}));
const writes = [], reads = [];
let conflict, failRead, failRules, delayed, failWrite, loads=0;
const error = status => Response.json({error:{code:'private-detail'}},{status});
win.fetch = async (url,opts={})=>{
  const path = url.split('?')[0];
  if (path==='/v1/daily/calendar' && failRead) return error(500);
  if (!path.startsWith(inbox) && !path.startsWith(routing)) return Response.json(fixtures[path] ?? []);
  if (opts.method==='GET') {
    reads.push(url);
    if (path===inbox) return delayed || (failRead ? error(500) : Response.json(captures));
    return failRules ? error(500) : Response.json(rules);
  }
  const body = opts.body && JSON.parse(opts.body);
  writes.push({url,method:opts.method,body,csrf:opts.headers['X-CSRF-Token']});
  if (failWrite) return error(failWrite);
  if (path.startsWith(inbox)) {
    const capture = captures.find(c=>url.startsWith(inbox+'/'+c.id+'/'));
    if (body.version!==capture.version) return error(409);
    captures.splice(captures.indexOf(capture),1);
    return Response.json(path.endsWith('/accept') ? {capture,suggest_rule:true} : capture);
  }
  if (path===routing) {
    const created = {...body,id:id(60+rules.length),enabled:true,hits:0,version:1,builtin:null};
    rules.push(created);
    return Response.json(created);
  }
  const rule = rules.find(r=>path===routing+'/'+r.id);
  if (conflict) { rule.version++; return error(409) }
  if (opts.method==='DELETE') {
    if (url!==path+'?version='+rule.version) return error(409);
    rules.splice(rules.indexOf(rule),1);
    return new Response(null,{status:204});
  }
  if (rule.version!==body.version) return error(409);
  Object.assign(rule,body);
  rule.version++;
  return Response.json(rule);
};
win.__localImport = async path=>{
  if (!/^\/studio\/daily-inbox\.js\?v=[0-9a-f]{10}$/.test(path)) throw Error('unhandled asset');
  loads++;
  return win.eval('(()=>{'+read('daily-inbox.js').replace('export function mount','function mount')+';return {mount}})()');
};
const all = s=>[...doc.querySelectorAll(s)];
const tap = async s=>{assert.ok(q(s),s);q(s).click(); await setImmediate()};
const entry = '[data-act=ws][data-ws=daily]';
const leave = '[data-act=ws][data-ws=research]';
const field = f => q('dialog [name='+f+']');
const list = r => '[data-rule-id="'+r.id+'"]';
const op = key => '[data-rule='+key+']';
const open = '[data-in-rules]';
const act = (r,key) => list(r)+' '+op(key);
const reload = async()=>{doc.dispatchEvent(new win.Event('visibilitychange'));await setImmediate()};
const submit = 'dialog button[type=submit]';
const select = (name,value)=>{
  field(name).value = value;
  field(name).dispatchEvent(new win.Event('change',{bubbles:true}));
};
try {
  win.eval(read('app.js').replaceAll('import(', '__localImport('));
  await setImmediate();
  assert.equal(loads,0);
  assert.deepEqual(reads,[]);
  await tap(entry);
  assert.equal(loads,1);
  assert.equal(reads[0],inbox+'?limit=200');
  assert.equal(all('.inbx li').length,5);
  assert.equal(q('[data-p=inbox][data-act=dOpen] em').textContent,'5');
  assert.equal(all('.inbx [data-unsafe]').length,0);
  assert.ok(!q('.inbx').textContent.includes('仅科研'));
  assert.ok(!q('.inbx').textContent.includes('日历邀请'));
  assert.match(q('.inbx').textContent,/外部来源/);
  assert.equal(all('.inbx .tchip').length,5);
  for (const k of ['todo','event','goal','memory','coll']) {
    await tap('[data-in-kind='+k+']');
    assert.equal(all('.inbx li').length,1);
    assert.equal(all('.inbx [aria-pressed=true]').length,1);
  }
  await tap('[data-in-kind=coll]');
  assert.equal(all('.inbx li').length,5);
  await tap(open);
  assert.equal(all('dialog li').length,3);
  assert.equal(all('dialog [data-rule=remove]').length,0);
  await tap(act(rules[1],'toggle'));
  assert.deepEqual(writes.at(-1).body,{version:3,enabled:true});
  assert.ok(q('.inbx').textContent.includes('日历邀请'));
  await tap(op('close'));
  await tap(open);
  assert.equal(q(act(rules[1],'toggle')).textContent,'停用');
  await tap(op('add'));
  assert.deepEqual([...field('bot_id').options].map(o=>o.value),['',member]);
  for(const kind of ['event','goal_progress','memory','row','todo']) {
    select('kind',kind);
    assert.equal(field('action').querySelector('[value=auto_accept]').disabled,!['row','todo'].includes(kind));
  }
  select('bot_id',member); select('source_kind','routine'); select('action','auto_accept');
  await tap(submit);
  const custom = rules.at(-1);
  assert.deepEqual(writes.at(-1).body,{match:{bot_id:member,kind:'todo',source_kind:'routine'},action:'auto_accept'});
  assert.ok(q(list(custom)));
  assert.equal(q('dialog [data-unsafe]'),null);
  await tap(act(custom,'edit'));
  assert.equal(field('bot_id').value,member);
  select('action','suggest');
  await tap(submit);
  assert.equal(custom.action,'suggest');
  conflict=true;
  const before = writes.length;
  await tap(act(custom,'toggle'));
  assert.equal(writes.length,before+1);
  assert.match(q('dialog').textContent,/已变更/);
  assert.equal(custom.enabled,true);
  conflict=false;
  await tap(act(custom,'remove'));
  await tap(op('back'));
  assert.equal(writes.length,before+1);
  await tap(act(custom,'remove'));
  await tap(op('delete'));
  assert.equal(writes.at(-1).url,routing+'/'+custom.id+'?version=3');
  assert.equal(q(list(custom)),null);
  await tap(op('close'));
  console.log('PASS D-02 · CC shell, five filters, current roster, safe rendering, builtin and custom rules, 409 and versioned delete');
  const n = writes.length;
  q('.inbx [data-act=inOk]').click();
  q('.inbx [data-act=inOk]').click();
  await setImmediate();
  assert.equal(writes.length,n+1);
  assert.equal(writes.at(-1).url,inbox+'/'+id(40)+'/accept');
  assert.equal(writes.at(-1).body.version,2);
  assert.ok(writes.at(-1).body.tz);
  assert.equal(field('action').value,'auto_accept');
  assert.equal(field('bot_id').value,member);
  assert.equal(rules.length,3);
  field('kind').dispatchEvent(new win.KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
  assert.equal(q('dialog'),null);
  assert.equal(all('.inbx li').length,4);
  failWrite=404;
  await tap('.inbx [data-act=inNo]');
  assert.equal(all('.inbx li').length,4);
  assert.ok(!doc.body.textContent.includes('private-detail'));
  failWrite=null;
  await tap('.inbx [data-act=inNo]');
  assert.deepEqual(writes.at(-1).body,{version:3});
  assert.equal(writes.at(-1).url,inbox+'/'+id(41)+'/dismiss');
  captures.length=0;
  await reload();
  assert.match(q('.inbx').textContent,/都处理完了/);
  assert.equal(q('.inbx [data-act=inOk]'),null);
  assert.ok(!q('.inbx').textContent.includes('奖学金'));
  failRead=true;
  await reload();
  assert.match(q('.inbx').textContent,/读取失败/);
  assert.ok(!q('.inbx').textContent.includes('都处理完了'));
  failRead=false; failRules=true;
  await tap('[data-in-retry]');
  await tap(open);
  assert.equal(all('dialog li').length,0);
  failRules=false;
  rules.push({id:id(72),match:{bot_id:outside,kind:'todo'},action:'suggest',enabled:false,version:2,hits:1});
  await tap(op('retry'));
  assert.equal(q(act(rules.at(-1),'toggle')),null);
  assert.ok(q(act(rules.at(-1),'remove')));
  await tap(op('close'));
  console.log('PASS D-02 · accept/dismiss, duplicate click guard, suggestion requires save, Esc, empty/error/retry');
  let release;
  delayed=new Promise(resolve=>{release=resolve});
  await reload();
  await tap(leave);
  await tap(entry);
  delayed=null;
  await reload();
  release(Response.json([{id:id(98),kind:'todo',state:'pending',text:'过期内容',version:1}]));
  await setImmediate();
  assert.ok(!doc.body.textContent.includes('过期内容'));
  captures.push({id:id(99),kind:'todo',state:'pending',text:'原账号待办',version:1});
  await reload();
  assert.ok(q('.inbx').textContent.includes('原账号待办'));
  await tap(open);
  const previous=writes.length;
  session.user_id=id(9);
  await tap(act(rules[0],'toggle'));
  assert.equal(writes.length,previous);
  assert.ok(writes.every(w=>w.csrf==='fixture'));
  assert.equal(q('dialog'),null);
  assert.match(q('.inbx').textContent,/账号已变更/);
  assert.ok(!doc.body.textContent.includes('原账号待办'));
  session.user_id=owner;
  await tap(leave); await tap(entry);
  session.user_id=id(9);
  captures[0].text='其他账号待办';
  await reload();
  assert.ok(!doc.body.textContent.includes('其他账号待办'));
  assert.match(q('.inbx').textContent,/账号已变更/);
  session.user_id=owner;
  await tap(leave); await tap(entry);
  await tap(open); await tap(op('add'));
  session.user_id=id(9);
  await reload();
  assert.equal(q('dialog'),null);
  assert.match(q('.inbx').textContent,/账号已变更/);
  assert.equal(writes.length,previous);
  console.log('PASS D-02 · late response after workspace switch, session change before write and after read, CSRF');
  session.user_id=owner;
  await tap(leave);
  const original = {title:'核对草稿',priority:2,due:'2026-12-23',goal_id:id(94)};
  const schedule = {title:'讨论',start:'2026-12-23T14:30:10+08:00',end:'2026-12-23T15:30:00+08:00',remind_minutes:[45]};
  fixtures['/v1/daily/collections']=[{id:id(78),readers:{mode:'none'},name:'资料',key:'data',fields:[
    {key:'title',label:'姓名',type:'text',required:true},
    {key:'amount',label:'数值',type:'number'},
    {key:'contact',label:'联系方式',private:true,type:'text'},
  ]}];
  captures.splice(0,captures.length,...[
    ['todo',original],['event',schedule],['row',{collection:'data',values:{title:'旧值',amount:1}}],
    ['goal_progress',{goal_id:id(94),milestone_id:id(95),delta:0.1}],['memory',{text:'内容',kind:'fact'}],
  ].map(([kind,proposal],i)=>({id:id(80+i),kind,proposal,version:5,state:'pending',text:'原话'})));
  await tap(entry);
  const edit = '.inbx [data-act=inEdit]';
  await tap(edit);
  assert.equal(field('title').value,original.title);
  field('title').value = '取消的修改';
  await tap('[data-capture-edit] [data-rule=close]');
  assert.equal(writes.length,previous);
  await tap(edit);
  assert.equal(field('title').value,original.title);
  select('title','  ');
  await tap(submit);
  assert.equal(writes.length,previous);
  select('title','核对账目'); select('priority','1');
  select('dueTime','13:30');
  win.document.dispatchEvent(new win.Event('visibilitychange'));
  await setImmediate();
  assert.equal(writes.length,previous);
  await tap(submit);
  assert.equal(writes.at(-1).body.version,5);
  assert.deepEqual(writes.at(-1).body.proposal,{...original,title:'核对账目',priority:1,due:'2026-12-23T13:30'});
  assert.equal(original.title,'核对草稿');
  await tap(edit);
  select('end','2026-12-25'); select('endTime','10:00');
  await tap(submit);
  assert.deepEqual(writes.at(-1).body.proposal,{...schedule,end:'2026-12-25T10:00'});
  await tap(edit);
  assert.equal(field('cap-contact'),null);
  select('cap-title','新值'); select('cap-amount','3.5');
  await tap(submit);
  assert.deepEqual(writes.at(-1).body.proposal,{collection:'data',values:{title:'新值',amount:3.5}});
  await tap(edit);
  select('delta','0.4'); select('note','核对');
  await tap(submit);
  assert.deepEqual(writes.at(-1).body.proposal,{goal_id:id(94),milestone_id:id(95),delta:0.4,note:'核对'});
  await tap(edit);
  select('text','编辑后的内容');
  session.user_id=id(9);
  await tap(submit);
  assert.equal(writes.length,previous+4);
  assert.equal(q('dialog'),null);
  assert.match(q('.inbx').textContent,/账号已变更/);
  console.log('PASS DS-4-3 · no write before confirmation, cancellation, validation, date and row edits, preserved targets, session switch');
} finally {
  win.close();
}
