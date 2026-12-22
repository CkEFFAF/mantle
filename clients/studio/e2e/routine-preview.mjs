// Offline exercise of the built Studio shell, lazy loader and daily routine preview.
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
  '/v1/scopes':{items:[]}, '/v1/daily/calendar':{events:[],marks:[]}, '/v1/duties':{},
};
const group=id(70);
spaces[2].group_id=group;
const routine={
  id:id(60), kind:'schedule', bot_id:member, version:3, enabled:true, name:'每周回顾',
  spec:{cron:'0 9 * * 5',timezone:'Asia/Shanghai'},
  task_template:{conversation_id:group,description:'本周任务回顾'},
};
const path='/v1/daily/routines/'+routine.id+'/dry-run';
const requests=[], fires=[], loads=[];
let failure, wrongGroup, hold;
fixtures['/v1/triggers']=[routine,{...routine,id:id(61),bot_id:outside,name:'别的工作面'}];
win.fetch=async(url,opts={})=>{
  const key=url.split('?')[0];
  if (url===path) {
    const body=JSON.parse(opts.body);
    requests.push([opts.method,body,opts.headers['X-CSRF-Token']]);
    if (failure) return Response.json({error:{code:'hidden-failure-details'}},{status:failure});
    const steps=(body.mode==='auto' ? ['schedule','collect','generate','send'] :
      ['schedule','collect','generate','confirm','send']).map((action,i)=>({
        action,expected_input:'输入 <img data-unsafe>',expected_output:'预计输出',stop_before:i===3,
      }));
    if (hold) await hold;
    return Response.json({id:routine.id,bot_id:member,conversation_id:wrongGroup?id(91):group,
      ...body,enabled:true,automation_allowed:true,...routine.spec,steps});
  }
  if (url.startsWith('/v1/triggers/') && opts.method!=='GET') {
    fires.push(url);
    return Response.json({});
  }
  return Response.json(fixtures[key]??[]);
};
win.__localImport=async path=>{
  const name=path.match(/^\/studio\/(daily-inbox|routine-preview)\.js\?v=[0-9a-f]{10}$/)?.[1];
  if(!name) throw Error('unhandled asset');
  loads.push(name);
  return win.eval('(()=>{'+read(name+'.js').replace('export function mount','function mount')+';return {mount}})()');
};
async function tap(selector) {
  assert.ok(q(selector),selector);
  q(selector).click();
  await setImmediate();
}
const mode=k=>'[data-preview-mode='+k+']';
const open='[data-act=rtDry]';
const text=()=>q('[data-rt-preview]').textContent;
try {
  win.eval(read('app.js').replaceAll('import(', '__localImport('));
  await setImmediate();
  await tap('[data-act=ws][data-ws=daily]');
  for(let i=0;!q(open)&&i<40;i++) await new Promise(r=>setTimeout(r,50));
  assert.ok(!loads.includes('routine-preview'));
  assert.ok(!q('.rtops').textContent.includes('别的工作面'));
  assert.ok(q('[data-act=rtRun]'));
  await tap(open);
  assert.deepEqual(requests,[['POST',{mode:'auto',version:3},'fixture']]);
  assert.match(text(),/每周回顾/);
  assert.equal(q('[data-rt-preview] [data-unsafe]'),null);
  assert.equal(q(mode('watch')).disabled,true);
  assert.equal(doc.querySelectorAll('dialog .rtflow li').length,4);
  assert.match(q('dialog .rtflow li:last-child').textContent,/停下/);
  await tap(mode('step'));
  assert.equal(q(mode('step')).getAttribute('aria-pressed'),'true');
  assert.match(q('dialog .rtflow li:nth-child(4)').textContent,/等你确认/);
  assert.equal(doc.querySelectorAll('dialog .rtflow li').length,5);
  let release;
  hold=new Promise(resolve=>{release=resolve});
  await tap(mode('confirm'));
  hold=null;
  await tap(mode('auto'));
  release();
  await setImmediate();
  assert.equal(doc.querySelectorAll('dialog .rtflow li').length,4);
  assert.equal(q(mode('auto')).getAttribute('aria-pressed'),'true');
  assert.deepEqual(fires,[]);
  failure=409;
  await tap(mode('confirm'));
  assert.match(text(),/已修改/);
  assert.ok(!text().includes('hidden-failure-details'));
  assert.equal(q('dialog .rtflow'),null);
  failure=0; wrongGroup=true;
  await tap(mode('confirm'));
  assert.equal(q('dialog .rtflow'),null);
  wrongGroup=false;
  q(mode('auto')).dispatchEvent(new win.KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
  assert.equal(q('[data-rt-preview]'),null);
  await tap('[data-act=rtView][data-v=edit]');
  assert.ok(q('form[data-rtform]'));
  await tap(open);
  assert.ok(q('dialog .rtflow'));
  const before=requests.length;
  session.user_id=id(90);
  await tap(mode('step'));
  assert.equal(requests.length,before);
  assert.equal(q('dialog'),null);
  assert.deepEqual(fires,[]);
  session.user_id=owner;
  await tap('[data-act=rtView][data-v=run]');
  await tap('[data-act=rtRun]');
  assert.deepEqual(fires,['/v1/triggers/'+routine.id+'/fire']);
  console.log('PASS D-07 · saved routine preview, supervision stops, no dispatch, stale results, conflict, account change, separate manual run');
} finally {
  win.close();
}
