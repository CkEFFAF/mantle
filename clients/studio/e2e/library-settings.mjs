// Offline settings checks. No network, browser UI, credentials or device access.
import { emptySection } from './settings-cache.mjs'
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {setImmediate as tick} from 'node:timers/promises';
const {JSDOM}=createRequire(new URL('../../web/package.json',import.meta.url))('jsdom');
const dom=new JSDOM('<main></main>',{runScripts:'outside-only',url:'https://mantle.invalid/studio/'});
const win=dom.window,root=win.document.querySelector('main');
const moduleName='library-settings.js';
const read=file=>readFileSync(new URL('../dist/'+file,import.meta.url),'utf8');
const source=read(moduleName),tag=createHash('sha256').update(source).digest('hex').slice(0,10);
assert.ok(read('app.js').includes('/studio/'+moduleName+'?v='+tag));
const mount=win.eval('(()=>{'+source.replace('export function mount','function mount')+';return mount})()');
const id=n=>'10000000-0000-4000-8000-'+String(n).padStart(12,'0');
const uid=id(1), q=s=>root.querySelector(s), all=s=>root.querySelectorAll(s);
const has=s=>root.textContent.includes(s);
const click=async s=>{assert.ok(q(s),s);q(s).click();await tick()};
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const base={active:()=>true,uid,esc,ic:()=>'',mgH:(title,description,buttons)=>title+description+buttons};
const scope='user:'+uid,space={id:id(2),scope_id:scope+'/domain:research',title:'科研'};
space.hub_id=space.scope_id+'/project:hub';
const row={id:id(4),cached:true,devices:[],path:'docs / <img>.txt',scope_id:scope,version_id:id(6),size:21,uploaded:true,
  updated_at:'2026-12-14T06:10:00Z',conversation_count:2};
const next={...row,id:id(3),path:'next.txt',uploaded:false,conversation_count:0};
const rev={id:row.version_id,item_id:row.id,message:'<script>x</script>',size:row.size,created_at:row.updated_at};
const writes=[],requests=[],parts=[];
let actor=uid,wrong=false,late,fail,stale=false,swap=false,dest,scoped=false;
const error=status=>Object.assign(Error('untrusted details'),{status});
const API={
  session:async()=>'fixture',
  async get(path) {
    if (path==='/v1/auth/session') return {user_id:actor,csrf_token:'fixture'};
    if (path==='/v1/library/storage') return {supported:true,copies:2,cache_bytes:2048,cached_bytes:80,server_free_bytes:4096,
      files:2,bytes:80,waiting_files:0,waiting_bytes:0,lost_files:0,leaving_files:0,hosts:[]};
    if (path==='/v1/devices/pulse') return {items:[]};
    requests.push(path);
    if (path.startsWith('/v1/library/overview?')) {
      const query=new URL(path,win.location.href).searchParams;
      const source=query.get('source'),cursor=query.get('cursor');
      const data={workspace_id:scoped?space.id:null,source,files:2,size:42,stored:scoped?null:80,quota:scoped?null:120,
        attachments:1,items:[{...(cursor?next:row),scope_id:wrong?'user:'+id(33):scoped?space.hub_id:scope}],
        next_cursor:!cursor && source==='all'?row.id:null};
      if (late) return new Promise(resolve=>{late=()=>resolve(data)});
      return data;
    }
    if (path.includes('/versions?')) {
      const second=path.includes('cursor=');
      return {items:[{...rev,id:stale?id(7):second?id(5):rev.id}],next_cursor:second||stale?null:rev.id};
    }
    throw error(404);
  },
  async req(method,path,body) {
    writes.push([method,path,body]);
    if (path==='/v1/uploads') {
      dest=body.scope_id;
      return {id:id(8),scope_id:dest,part_size:3,size:body.size,item_id:null,completed_id:null};
    }
    if (path.endsWith('/complete')) return {id:id(9),scope_id:dest,current_version_id:id(10)};
    if (method==='DELETE') return null;
    throw error(400);
  },
};
win.fetch=async(path,options)=>{
  parts.push([path,options]);
  if (swap) actor=id(91);
  return {ok:!fail,status:fail,json:async()=>({number:Number(path.split('/').pop()),sha256:'a'.repeat(64)})};
};
const open=async(workspace=null)=>{
  scoped=!!workspace;
  await mount(root,{cache:emptySection(dom.window),...base,workspace,API});
};
// Version history is an entry of the row's menu.
async function history() {
  await click('[data-menu="'+row.id+'"]');
  const entry=[...win.document.querySelectorAll('#libmenu button')].find(b=>b.textContent.endsWith('历史版本'));
  assert.ok(entry);entry.click();await tick();
}
async function upload() {
  const picker=q('[type=file]');
  const file=new win.File(['abcdefg'],'sample.txt');
  Object.defineProperty(picker,'files',{configurable:true,value:[file]});
  picker.dispatchEvent(new win.Event('change',{bubbles:true}));
  await tick();
}
await open();
assert.ok(has('80 B / 120 B')&&has('<img>.txt')&&!q('img'));
assert.ok(!q('[data-source=dev]')&&!q('[data-source=bot]'));
await click('[data-files=next]');
assert.ok(has('next.txt')&&requests.at(-1).includes('cursor='+row.id));
await history();
assert.ok(has(rev.message)&&!q('script'));
assert.equal(q('a[download]').getAttribute('href'),'/v1/library/'+row.id+'/content?version='+row.version_id);
await click('[data-files=older]');
assert.equal(all('a[download]').length,2);
await history();
stale=true;
await history();
assert.ok(has('文件已更新')&&!q('a[download]'));
stale=false;
late=true;
await click('[data-source=chat]');
const finish=late;late=null;
await click('[data-source=up]');
finish();await tick();
assert.equal(q('[aria-pressed=true]').dataset.source,'up');
assert.ok(requests.at(-1).includes('source=up'));
await upload();
assert.equal(dest,scope);
assert.equal(writes.at(-1)[1],'/v1/uploads/'+id(8)+'/complete');
assert.ok(has('已上传 sample.txt'));
assert.deepEqual(parts.map(([,o])=>o.body.size),[3,3,1]);
assert.ok(parts.every(([,o])=>o.method==='PUT'&&o.redirect==='error'&&o.headers['X-CSRF-Token']==='fixture'));
await open(space);
assert.ok(requests.at(-1).includes('workspace_id='+space.id));
assert.ok(!has('120 B')&&has('42 B'));
await upload();
assert.equal(dest,space.hub_id);
await open({...space,hub_id:scope+'/project:wrong'});
assert.ok(q('[data-files=pick]').disabled);
await open();
fail=413;
await upload();
assert.equal(writes.at(-1)[0],'DELETE');
assert.ok(has('超过容量')&&!has('untrusted'));
fail=null;
wrong=true;await open();
assert.ok(q('[data-files=retry]')&&!has('<img>.txt'));
wrong=false;
await click('[data-files=retry]');
assert.ok(has('<img>.txt'));
swap=true;
const offset=parts.length,prior=writes.length;
await upload();
assert.equal(parts.length-offset,1);
assert.equal(writes.length-prior,1);
assert.ok(has('登录账号已变化')&&!has('<img>.txt'));
actor=uid;swap=false;
await open();
assert.ok(has('<img>.txt')&&!has('已上传'));
const start=writes.length;
actor=id(22);
await upload();
assert.equal(writes.length,start);
assert.ok(!q('table'));
win.close();
console.log('PASS library · filters, cursor, versions, chunked upload, failure, session and workspace fences');
