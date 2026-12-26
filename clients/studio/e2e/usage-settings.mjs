// Offline Studio settings checks. No real providers, accounts, or browser permissions.
import { emptySection, settingsCache } from './settings-cache.mjs'
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {setImmediate as settle} from 'node:timers/promises';

const {JSDOM}=createRequire(new URL('../../web/package.json',import.meta.url))('jsdom');
const dom=new JSDOM('<main></main>',{runScripts:'outside-only',url:'https://mantle.invalid/studio/'});
const win=dom.window, root=win.document.querySelector('main');
const source=readFileSync(new URL('../dist/usage.js',import.meta.url),'utf8');
const tag=createHash('sha256').update(source).digest('hex').slice(0,10);
assert.ok(readFileSync(new URL('../dist/app.js',import.meta.url),'utf8').includes('/studio/usage.js?v='+tag));
const mount=win.eval('(()=>{'+source.replace('export function mount','function mount')+';return mount})()');
const uid='10000000-0000-4000-8000-000000000001';
const ws={id:uid.slice(0,-1)+'2',title:'科研 <i>private</i>'};
const bot={id:uid.slice(0,-1)+'3',name:'<img src=x>'};
const blank={key:null,requests:0,tokens:0,cost:{},unpriced:0};
const total={...blank,requests:5,tokens:155,cost:{usd:'0.000001',cny:'10.000000'},unpriced:1};
const stats={period:'14d',workspace_id:null,month:total,total,
  days:Array.from({length:14},(_,i)=>({...(i===13?total:blank),key:'2026-12-'+(10+i)})),
  workspaces:[{...total,key:ws.id},{...total,key:null}],bots:[{...total,key:bot.id}],
  models:[{...total,key:'<script>unsafe</script>'}]};
const month={...stats,period:'month',total:blank,month:blank,
  workspaces:[],bots:[],models:[],days:[{...blank,key:'2026-12-01'}]};
const limit={label:'<button>example</button>',unit:'usd',amount:'10.20',spent:'0.000001',period:'month',action:'ask'};
let actor=uid,hold,fail=false,limitFail=false,limits=0,scoped=false,badScope=false,report=stats;
const reads=[],saves=[];
const span=(value,least,most)=>({value,default:value,least,most});
const runs={version:0,limits:{steps:span(10000,10,100000),tool_failures:span(3,2,100),agent_minutes:span(60,5,1440),
  agent_requests:span(50,10,2000),handoffs:span(12,1,60),wakes:span(48,1,1000)}};
let refuse=0;
const API={async req(method,path,body) {
  assert.equal(method+' '+path,'PUT /v1/run-limits');
  saves.push(JSON.parse(JSON.stringify(body)));
  if (refuse) throw {status:refuse};
  runs.version++;
  for (const [k,l] of Object.entries(runs.limits)) l.value=body.values[k]??l.default;
  return structuredClone(runs);
},async get(path) {
  if (path==='/v1/run-limits') return structuredClone(runs);
  reads.push(path);
  if (path==='/v1/auth/session') return {user_id:actor,csrf_token:'in-memory'};
  if (path==='/v1/usage/limits') {
    limits++;
    if (limitFail) throw Error('untrusted');
    return [limit,{...limit,unit:'requests',period:'task',amount:'5',spent:null,action:'pause'}];
  }
  if (fail) throw Error('untrusted');
  if (hold) return new Promise(resolve=>{hold=resolve});
  if (scoped && path==='/v1/usage/overview?period=14d&workspace_id='+ws.id) {
    return {...stats,workspace_id:badScope?null:ws.id,workspaces:stats.workspaces.slice(0,1)};
  }
  if (path==='/v1/usage/overview?period=14d') return report;
  if (path==='/v1/usage/overview?period=month') return month;
  throw Error('unexpected');
}};
const q=s=>root.querySelector(s),all=s=>root.querySelectorAll(s),has=s=>root.textContent.includes(s);
const show=()=>mount(root,{cache:emptySection(dom.window),active:()=>true,uid,workspace:scoped?ws:null,API,spaces:[ws],bots:[bot],
  esc:s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'),
  mgH:(title,description,actions)=>title+description+actions});
const change=async period=>{
  q('select').value=period;
  q('select').dispatchEvent(new win.Event('change'));
  await settle();
};

await show();
assert.equal(all('.mstats .mgst').length,4);
assert.equal(all('svg.ubar').length,2);
assert.equal(all('svg rect').length,28);
assert.ok(has('$0.000001 · ¥10') && has('1 次未计价') && has('总计只算一次'));
assert.ok(has('155') && has('$10.2') && has('询问') && has('暂停') && has('5 次'));
assert.ok(has('<script>unsafe</script>') && has('<img src=x>') && !q('script,img,[data-figures] button'));
assert.ok(!q('.rbar span i'));
assert.equal(all('tbody tr').length,2);

// How far one task may go: a slider and a number for each limit, saved together, nothing outside a range is sent.
const run=name=>q(`.runlim [name=${name}]`),slide=name=>q(`[data-run=${name}] [type=range]`),bar=()=>q('.rlact');
const submit=async()=>{q('.runlim').dispatchEvent(new win.Event('submit',{bubbles:true,cancelable:true}));await settle()};
const type=(name,value,done=true)=>{run(name).value=value;for (const kind of ['input',...(done?['change']:[])]) run(name).dispatchEvent(new win.Event(kind,{bubbles:true}))};
const said=()=>q('.rlsay').textContent;
assert.equal(all('.runlim [type=range]').length,6);
assert.equal(q('[data-run=steps] .rle').textContent,'10到100,000');
assert.equal(run('steps').value,'10,000');
assert.ok(bar().hidden && q('[data-run-reset]').hidden && q('[data-run=steps] [data-run-default]').disabled);
await submit();
assert.equal(saves.length,0);
type('steps','100001');
assert.ok(q('[data-run=steps]').classList.contains('bad') && q('[data-run-save]').disabled);
await submit();
assert.equal(saves.length,0);
assert.match(said(),/内置 Bot 步数要填 10–100,000 的整数/);
// No number: the saved one comes back. Commas and a keyboard step work.
type('steps','abc',false);assert.ok(q('[data-run-save]').disabled);
type('steps','abc');assert.equal(run('steps').value,'10,000');assert.ok(bar().hidden);
type('wakes','1，000');assert.equal(run('wakes').value,'1,000');
run('wakes').dispatchEvent(new win.KeyboardEvent('keydown',{key:'ArrowUp',bubbles:true,cancelable:true}));assert.equal(run('wakes').value,'1,000');
run('wakes').dispatchEvent(new win.KeyboardEvent('keydown',{key:'ArrowDown',bubbles:true,cancelable:true}));assert.equal(run('wakes').value,'999');
// The slider covers the whole range on round numbers.
slide('steps').value=slide('steps').max;slide('steps').dispatchEvent(new win.Event('input',{bubbles:true}));
assert.equal(run('steps').value,'100,000');
slide('steps').value=slide('steps').max-1;slide('steps').dispatchEvent(new win.Event('input',{bubbles:true}));
assert.equal(run('steps').value,'80,000');assert.equal(slide('steps').getAttribute('aria-valuetext'),'80,000 步');
assert.ok(!bar().hidden);assert.equal(q('[data-run-count]').textContent,'2 项改动还没保存');
q('[data-run-undo]').click();
assert.ok(bar().hidden);assert.equal(run('steps').value,'10,000');
type('steps','50000');
await submit();
// What stays at its default is not pinned.
assert.deepEqual(saves[0],{version:0,values:{steps:50000}});
assert.equal(run('steps').value,'50,000');assert.ok(bar().hidden);assert.match(said(),/已保存/);
refuse=409;type('steps','20');
await submit();await settle();
assert.equal(run('steps').value,'50,000');assert.match(said(),/别处刚改过/);
refuse=0;q('[data-run=steps] [data-run-default]').click();
assert.equal(run('steps').value,'10,000');
type('wakes','5');q('[data-run-reset]').click();
assert.equal(run('wakes').value,'48');
await submit();
assert.deepEqual(saves.at(-1),{version:1,values:{}});assert.equal(run('steps').value,'10,000');
hold=true;
await change('month');
const release=hold;
hold=null;
await change('14d');
release(month);
await settle();
assert.equal(all('svg.ubar').length,2);
assert.equal(q('select').value,'14d');
await change('month');
assert.ok(has('此范围内暂无用量') && !q('svg'));
assert.ok(reads.includes('/v1/usage/overview?period=month'));

win.document.head.innerHTML='<style>.v7sum{display:flex}</style>';
limitFail=true;
await show();
assert.ok(q('.v7sum') && has('暂时无法读取限额') && !has('untrusted') && q('svg'));
limitFail=false;
const prior=limits;
scoped=true;
await show();
assert.ok(q('svg') && !q('table') && !q('.rbar span i') && !has('总计只算一次'));
assert.equal(limits,prior);
badScope=true;
await show();
assert.ok(q('[role=alert]') && !has('155'));
badScope=false;
fail=true;
await show();
assert.ok(q('[role=alert]') && !has('untrusted'));
fail=false;
q('[role=alert] button').click();
await settle();
assert.ok(q('svg') && !q('table'));
assert.equal(limits,prior);

scoped=false;
const unknown={...blank,requests:2,unpriced:2};
report={...stats,total:unknown,month:unknown,days:stats.days.map(r=>({...unknown,key:r.key})),
  models:[{...unknown,key:'local'}],bots:[unknown],workspaces:[unknown]};
await show();
assert.ok(has('2 次未计价') && !q('svg') && q('.rbar em').textContent==='2 次');
report={...stats,total:{...total,cost:{usd:'<img src=x>'}}};
await show();
assert.ok(q('[role=alert]') && !q('img'));
report=stats;
actor='other';
await show();
assert.ok(has('账号状态已变化') && !q('table,select,svg') && !has('155'));
actor=uid;
await show();
assert.ok(q('table') && q('svg'));
hold=true;
await change('month');
const finish=hold;
hold=null;
actor='other';
finish(month);
await settle();
assert.ok(has('账号状态已变化') && !q('table,select,svg'));

// CC's capture handler can clear the filter after render, before the loader microtask.
actor=uid;
root.id='mgmt';
const loader=['settings-wait.js','usage-loader.js'].map(f=>readFileSync(new URL('../src/'+f,import.meta.url),'utf8')).join('\n');
const state={mg:{s:'usage',ws:'all'}};
const live={on:true,uid,bots:[bot],spaces:{research:ws}};
const section=win.eval('(SEC,S,LIVE,API,esc,mgH,loadModule,settingsCache)=>{'+
  loader.replace('await import(', 'await loadModule(')+';return SEC.usage}').call(null,
  {usage:()=>'demo'},state,live,API,s=>String(s),(t,d,ctl)=>ctl,async()=>({mount}),settingsCache(dom.window));
root.innerHTML=section();
state.mg.filter=null;
await settle();
assert.ok(q('[data-usage] .v7sum'));
assert.ok(q('table'));
scoped=true;
state.mg.ws='research';
root.innerHTML=section();
await settle();
assert.ok(q('svg') && !q('table'));
state.mg.ws='missing';
const previous=reads.length;
root.innerHTML=section();
await settle();
assert.ok(has('用量暂不可用'));
assert.equal(reads.length,previous);
live.on=false;
assert.equal(section(),'demo');
win.close();
console.log('PASS usage settings · currencies, unpriced calls, scoped limits, stale reads, retry and identity');
