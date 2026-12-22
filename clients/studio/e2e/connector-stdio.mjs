// Run the built connector module in memory with a stubbed account and device inventory.
import { emptySection } from './settings-cache.mjs'
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { setImmediate } from 'node:timers/promises';

const {JSDOM}=createRequire(new URL('../../web/package.json',import.meta.url))('jsdom');
const dom=new JSDOM('<div data-connectors></div>',{runScripts:'outside-only',url:'https://mantle.invalid/studio/'});
const win=dom.window, root=win.document.querySelector('[data-connectors]');
const source=readFileSync(new URL('../dist/connectors.js',import.meta.url),'utf8');
const tag=createHash('sha256').update(source).digest('hex').slice(0,10);
assert.ok(readFileSync(new URL('../dist/app.js',import.meta.url),'utf8').includes('/studio/connectors.js?v='+tag));
const mount=win.eval('(()=>{'+source.replace('export function mount','function mount')+';return mount})()');
const id=n=>'10000000-0000-4000-8000-'+String(n).padStart(12,'0');
const ws=id(1), device=id(2), cid=id(3), base='/v1/connectors';
const testDevice={id:device,name:'工位 <img>',status:'online',revoked_at:null};
const inputs=[], calls=[];
let row, failure, delay;
const API={
  async get(path) {
    calls.push(path);
    if (path===base) return {items:row?[row]:[]};
    if (path===base+'/'+cid) return row;
    if (path===base+'/'+cid+'/changes') return [];
    if (path==='/v1/devices?limit=100') {
      if (delay) return new Promise(resolve=>{delay=resolve;});
      if (failure==='read') throw Error('internal diagnostic');
      if (failure==='empty') return {items:[],next_cursor:null};
      return {items:[{...testDevice,id:id(4),shared_by:id(8)},{...testDevice,id:id(5),status:'offline'},
        {...testDevice,id:id(6),revoked_at:'yesterday'}],next_cursor:id(6)};
    }
    if (path==='/v1/devices?limit=100&cursor='+id(6)) return {items:[testDevice],next_cursor:null};
    if (path==='/v1/devices/'+device) return testDevice;
    throw Error('unexpected read');
  },
  async post(path,body) {
    inputs.push([path,JSON.parse(JSON.stringify(body))]);
    if (failure==='post') throw {status:502,message:'internal diagnostic'};
    if (path===base+'/'+cid+'/test') return {status:'ok',tool_count:0};
    assert.equal(path,base);
    row={...body,id:cid,status:'ok',tools:[],tool_policy:{},suggestions:{},version:1,url:null,auth_kind:'none'};
    return row;
  },
};
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const options={ws:'lab',active:()=>true,API,spaces:{lab:{id:ws,title:'科研'}},esc,ic:()=>'',
  mgH:(a,b,c)=>a+b+c,sgroup:(a,b)=>a+b,srow:(a,b,c)=>'<div>'+a+b+c+'</div>'};
const get=s=>root.querySelector(s);
const action=name=>get('[data-connector-action="'+name+'"]').click();
const field=name=>get('[name="'+name+'"]');
const change=(key,value)=>{
  const input=field(key);
  input.value=value;
  input.dispatchEvent(new win.Event('change',{bubbles:true}));
};
const submit=async()=>{get('[data-discover]').click();await setImmediate();};
try {
  mount(root,{cache:emptySection(dom.window),...options});
  await setImmediate();
  action('add');
  assert.deepEqual(calls,[base]);
  field('name').value='资料';
  change('auth','bearer');
  const secret=field('secret');
  secret.value='private-fixture';
  delay=true;
  change('transport','device_stdio');
  assert.equal(secret.value,'');
  assert.ok(!field('secret') && !field('url') && get('[data-discover]').disabled);
  change('transport','http');
  delay({items:[testDevice],next_cursor:null});
  delay=null;
  await setImmediate();
  assert.ok(!field('device') && field('secret').disabled && !field('secret').value);
  for (const f of ['read','empty']) {
    failure=f;
    change('transport','device_stdio');
    await setImmediate();
    assert.ok(get('[data-discover]').disabled);
    assert.ok(!root.textContent.includes('internal diagnostic'));
    change('transport','http');
  }
  failure=null;
  change('transport','device_stdio');
  await setImmediate();
  assert.equal(field('name').value,'资料');
  assert.deepEqual([...field('device').options].map(o=>o.value),['',device]);
  assert.equal(get('img'),null);
  field('device').value=device;
  field('reference').value='../bin';
  await submit();
  assert.equal(inputs.length,0);
  assert.ok(!field('reference').validity.valid);
  field('reference').value='papers.local';
  field('reference').dispatchEvent(new win.Event('input'));
  failure='post';
  await submit();
  assert.match(root.textContent,/请检查设备连接/);
  assert.ok(!root.textContent.includes('internal diagnostic'));
  assert.equal(field('transport').value,'device_stdio');
  assert.equal(field('device').value,device);
  assert.equal(field('name').value,'资料');
  assert.equal(field('reference').value,'papers.local');
  failure=null;
  await submit();
  const expected=[base,{name:'资料',workspaces:[ws],transport:'device_stdio',device_id:device,command_ref:'papers.local'}];
  assert.deepEqual(inputs,[expected,expected]);
  assert.ok(!get('img') && !field('secret'));
  assert.match(root.textContent,/连接器已添加/);
  assert.match(root.textContent,/工位 <img>/);
  action('close');
  const fresh=root.cloneNode(false);
  root.replaceWith(fresh);
  mount(fresh,{cache:emptySection(dom.window),...options});
  await setImmediate();
  fresh.querySelector('[data-connector-action="open"]').click();
  await setImmediate();
  assert.match(fresh.textContent,/工位 <img>/);
  assert.match(fresh.textContent,/papers\.local/);
  assert.ok(!fresh.querySelector('img,[name="secret"],[name="url"]'));
  fresh.querySelector('[data-connector-action="test"]').click();
  await setImmediate();
  assert.deepEqual(inputs.at(-1),[base+'/'+cid+'/test',{version:1}]);
  assert.match(fresh.textContent,/连通性测试：正常/);
  console.log('PASS Studio device stdio · filtered inventory, stale responses, credential clearing, save, reload and test');
} finally {
  win.close();
}
