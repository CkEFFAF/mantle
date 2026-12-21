// Exercise the shipped lazy module offline, including tab switches and stale sessions.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {setImmediate as settle} from 'node:timers/promises';

const {JSDOM}=createRequire(new URL('../../web/package.json',import.meta.url))('jsdom');
const dom=new JSDOM('<main></main>',{runScripts:'outside-only',url:'https://mantle.invalid/studio/'});
const win=dom.window, main=win.document.querySelector('main');
const source=readFileSync(new URL('../dist/memory-access.js',import.meta.url),'utf8');
const tag=createHash('sha256').update(source).digest('hex').slice(0,10);
assert.ok(readFileSync(new URL('../dist/app.js',import.meta.url),'utf8').includes('/studio/memory-access.js?v='+tag));
const mount=win.eval('(()=>{'+source.replace('export function mount','function mount')+';return mount})()');
const id=n=>'10000000-0000-4000-8000-'+String(n).padStart(12,'0');
const uid=id(1), editor=id(2), lab=id(3), other=id(4), base='/v1/memory';
const rules={submit:'admin_approval',reader_policy:'members_only',version:7,redact:true,
  admin_kinds:['decision','profile'],forbidden_sensitivity:['personal','sensitive']};
const group={group_id:lab,name:'实验室 <img>',role:'owner',rules,memory_count:1,pending_count:1};
const spaces=[group,{...group,name:'其他组',group_id:other,role:'editor',pending_count:0}];
const note={id:id(5),owner_kind:'user',owner_id:uid,status:'active',sensitivity:'normal',kind:'fact',
  tier:'confirmed',version:3,content:'原文 <script> 联系人',scope_id:'user:'+uid};
const published={...note,id:id(6),owner_kind:'group',owner_id:lab,scope_id:'group:'+lab,content:'共享 <img>'};
const pending={id:id(7),user_id:editor,group_id:lab,state:'pending',approval:'admin_approval',
  text:'提议 <img>',kind:'fact',source_memory_id:null};
const copy={...pending,id:id(8),user_id:uid,source_memory_id:note.id,text:'脱敏 [REDACTED] <img>'};
let proposals=[pending],account=uid,fail=false,delay=null,wrongGroup=false;
const writes=[],reads=[],unexpected=[];
function unexpectedPath(path){unexpected.push(path);throw Error(path)}
const API={
  async get(path) {
    reads.push(path);
    if (path==='/v1/auth/session') return {user_id:account,csrf_token:'offline'};
    if (path.startsWith(base+'/access?')) return {items:[note],grants:[],next_cursor:null};
    if (path===base+'/spaces') return structuredClone(spaces);
    if (path==='/v1/groups') return {items:[]};
    if (path.startsWith(base+'/audit?')) return {retention_days:180,items:[],next_cursor:null};
    const space=spaces.find(s=>path.includes(s.group_id));
    if (space && path.endsWith('/members')) return [{user_id:uid,username:'甲 <img>',role:space.role}];
    if (space && path.endsWith('/proposals?state=pending')) return structuredClone(proposals.filter(p=>p.group_id===space.group_id));
    if (space && path.startsWith(base+'?scope=')) {
      const memory=wrongGroup?{...published,owner_id:other,content:'别组秘密'}:published;
      return {items:space===group?[memory]:[],next_cursor:null};
    }
    return unexpectedPath(path);
  },
  async req(method,path,body) {
    writes.push([method,path,structuredClone(body)]);
    if (fail) throw Object.assign(Error('never display injected failure'),{status:409});
    if (path===base+'/'+note.id+'/share/preview') {
      if (delay) return new Promise(resolve=>{delay=resolve});
      return {group_id:body.group_id,text:copy.text,approval:rules.submit,source_version:3,rules_version:rules.version};
    }
    if (path===base+'/'+note.id+'/share') {
      proposals.push({...copy,group_id:body.group_id});
      return proposals.at(-1);
    }
    if (path===base+'/spaces/'+lab+'/rules') return Object.assign(rules,body,{version:body.version+1});
    if (path.startsWith(base+'/proposals/')) {
      const p=proposals.find(p=>path.includes(p.id));
      proposals=proposals.filter(x=>x!==p);
      return {...p,state:{approve:'approved',reject:'rejected',withdraw:'withdrawn'}[path.split('/').at(-1)]};
    }
    if (path==='/v1/groups') {
      spaces.push({...group,name:body.name,group_id:id(20)});
      return {id:id(20),role:'owner',created_by:uid};
    }
    return unexpectedPath(path);
  },
};
const find=sel=>main.querySelector(sel);
const required=sel=>{const node=find(sel);assert.ok(node,sel);return node};
const click=async sel=>{required(sel).click();await settle()};
const op=name=>`[data-mem-op="${name}"]`;
const space=key=>`[data-space="${key}"]`;
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;');
async function open(ws='all') {
  main.innerHTML='<section></section>';
  const root=main.firstChild;
  mount(root,{ws,uid,active:()=>root.isConnected,API,bots:[],esc,ic:()=>'',mgH:(a,b,c)=>a+b+c,
    MKIND:{fact:'事实',knowledge:'知识'},TIER:{confirmed:['已确认','run']}});
  await settle();
}

await open();
assert.ok(!find('img,script'));
await click(op('share'));
assert.equal(required('.mprev').textContent,copy.text);
assert.doesNotMatch(required('.sharebox').textContent,/联系人/);
assert.equal(writes.length,1);
await click(op('cancel-share'));
assert.equal(writes.length,1);
delay=true;
await click(op('share'));
assert.equal(typeof delay,'function');
assert.ok(!find(op('confirm-share')));
const delayed=delay; delay=null;
const target=required('[name=shareTarget]');
target.value=other;
target.dispatchEvent(new win.Event('change',{bubbles:true}));
await settle();
delayed({group_id:lab,text:'旧预览',approval:rules.submit,source_version:3,rules_version:7});
await settle();
assert.doesNotMatch(main.textContent,/旧预览/);
await click(op('confirm-share'));
assert.deepEqual(writes.at(-1),['POST',base+'/'+note.id+'/share',{group_id:other,source_version:3,rules_version:7,redact:true}]);
assert.ok(!find('[data-space-rules]') && !find(op('approve')));
assert.ok(find(op('withdraw')));
await click(op('withdraw'));
assert.equal(writes.at(-1)[1],base+'/proposals/'+copy.id+'/withdraw');

await click(space(lab));
assert.ok(!find('img,script'));
assert.match(main.textContent,/共享 <img>/);
assert.ok(!find(op('withdraw')));
await click(op('approve'));
assert.equal(writes.at(-1)[1],base+'/proposals/'+pending.id+'/approve');
assert.ok(!find('[data-proposal]'));
required('[name=submit]').value='self_confirm';
required('[name=reader_policy]').value='members_bots';
const expectedRules={...rules,submit:'self_confirm',reader_policy:'members_bots'};
await click('[data-space-rules] button');
assert.deepEqual(writes.at(-1),['PUT',base+'/spaces/'+lab+'/rules',expectedRules]);
assert.equal(rules.version,8);
await open();
await click(space(lab));
assert.equal(required('[name=submit]').value,'self_confirm');
assert.equal(required('[name=reader_policy]').value,'members_bots');
fail=true;
required('[name=submit]').value='direct';
await click('[data-space-rules] button');
assert.match(main.textContent,/已变化/);
assert.doesNotMatch(main.textContent,/injected/);
assert.equal(required('[name=submit]').value,'self_confirm');
fail=false;
await click(op('space-audit'));
assert.equal(required('[name=space]').value,'group:'+lab);
assert.ok(reads.some(path=>path.startsWith(base+'/audit?') && new URL(path,win.location.href).searchParams.get('space')==='group:'+lab));
await click(space('me'));
await click(op('new-space'));
required('[name=spaceName]').value='新空间';
await click('[data-space-create] [type=submit]');
assert.deepEqual(writes.at(-1),['POST','/v1/groups',{name:'新空间'}]);
assert.equal(required(space(id(20))).getAttribute('aria-pressed'),'true');

proposals=[{...pending,approval:'self_confirm',bot_id:id(10)}];
await click(space(lab));
assert.ok(!find(op('approve')) && !find(op('reject')) && !find(op('withdraw')));
proposals=[{...copy,approval:'self_confirm',bot_id:id(10)}];
await click(op('refresh'));
assert.equal(required(op('approve')).textContent,'确认发布');
await click(op('reject'));
assert.equal(writes.at(-1)[1],base+'/proposals/'+copy.id+'/reject');
proposals=[{...pending,source_memory_id:note.id,text:'其他成员的私有来源'}];
await click(space(lab));
assert.doesNotMatch(main.textContent,/其他成员的私有来源/);
assert.match(main.textContent,/共享空间不可用/);
proposals=[];
wrongGroup=true;
await click(space(lab));
assert.doesNotMatch(main.textContent,/别组秘密/);
assert.match(main.textContent,/共享空间不可用/);
wrongGroup=false;
group.role='viewer';
await click(space(lab));
assert.ok(!find('[data-space-rules]'));
await click(space('me'));
note.sensitivity='sensitive';
await open();
assert.ok(!find(op('share')));
note.sensitivity='normal';note.kind='knowledge';
await open();
assert.ok(!find(op('share')));
note.kind='fact';
await open('research');
assert.ok(!find('[data-space]') && !find(op('share')));
await open();
delay=true;
await click(op('share'));
const abandoned=delay;delay=null;
await open('learning');
abandoned({group_id:other,text:'失效预览',approval:rules.submit,source_version:3,rules_version:rules.version});
await settle();
assert.doesNotMatch(main.textContent,/失效预览/);
await open();
await click(op('share'));
const before=writes.length;
account=editor;
await click(op('confirm-share'));
assert.equal(writes.length,before);
assert.match(main.textContent,/登录账号已变化/);
assert.doesNotMatch(main.textContent,/实验室|联系人|REDACTED/);
assert.deepEqual(unexpected,[]);
win.close();
console.log('Studio memory spaces: preview, sharing, permissions, rules, reopening, audit and account isolation passed');
