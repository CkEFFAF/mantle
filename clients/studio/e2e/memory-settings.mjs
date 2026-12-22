// Exercise the shipped lazy module offline, including tab switches and stale sessions.
import { emptySection } from './settings-cache.mjs'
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
let unavailable=false;
let grants=[],stepped=false,simulateAccountSwitch=false;
const policy={version:1,automatic_extraction:true,maintenance_hour:3,decay_observations:false,audit_retention_days:180};
const question={id:id(40),existing_memory_id:note.id,action:'supersede',existing_text:'旧内容 <img>',proposed_text:'新内容 <script>'};
const questions=[question,{...question,id:id(41),action:'expire',proposed_text:null}];
const line={id:id(42),memory_id:note.id,operation:'demote',after:{version:note.version},before:{content:'维护前 <img>'},
  actor:{private:'非公开字段'},created_at:'2025-01-01T03:00:00Z'};
const maintenance={actor:'writer',target_owner_id:uid,target_id:note.id,action:'memory.demote',
  after_version:3,created_at:line.created_at,undoable:true};
const writes=[],reads=[],unexpected=[];
const privateBot={id:id(25),scope:'user:'+uid+'/agent:one',name:'伙伴 <img>'};
let privatePage;
function unexpectedPath(path){unexpected.push(path);throw Error(path)}
const API={
  async get(path) {
    reads.push(path);
    if (path==='/v1/auth/session') return {user_id:account,csrf_token:'offline'};
    if (path.startsWith(base+'/access?bot_id=')) return structuredClone(privatePage);
    if (unavailable && (path===base+'/settings'||path.startsWith(base+'/questions'))) throw Object.assign(Error('unavailable'),{status:404});
    if (path===base+'/settings') return structuredClone(policy);
    if (path===base+'/questions?limit=50') return structuredClone(questions);
    if (path===base+'/'+note.id) return structuredClone({...note,lineage:[line]});
    if (path.startsWith('/v1/actions?actor=writer')) return {
      items:[maintenance,{...maintenance,target_owner_id:editor,action:'memory.archive'}],next_cursor:null};
    if (path.startsWith(base+'/access?')) return {items:note.status===(new URLSearchParams(path.split('?')[1]).get('status')||'active')?[structuredClone(note)]:[],grants:structuredClone(grants),next_cursor:null};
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
    if (path===base+'/'+note.id+'/sensitive-grants') {
      if (body.mode==='always' && !stepped) throw Object.assign(Error(),{code:'step_up_required'});
      grants=body.mode==='always'?[{...grants[0],run_id:null,state:'approved'}]:[];
      return null;
    }
    if (path===base+'/'+note.id && method==='PATCH') {
      return Object.assign(note,{content:body.content,version:note.version+1});
    }
    if (path===base+'/'+note.id+'/retract?version='+note.version) {
      return Object.assign(note,{content:'[deleted]',status:'deleted',version:note.version+1});
    }
    if (path===base+'/'+note.id+'/feedback') {
      return structuredClone(Object.assign(note,{status:body.signal==='archive'?'archived':'active',version:note.version+1}));
    }
    if (path===base+'/settings') return Object.assign(policy,body,{version:body.version+1});
    if (path.startsWith(base+'/questions/')) {questions.shift();return null}
    if (path===base+'/lineage/'+line.id+'/undo?target=change') {line.undone_by=id(44);return null}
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
async function open(ws='all', bot) {
  main.id='mgmt';
  main.innerHTML='<section></section><nav class="mgnav"><button data-s="memory"></button></nav>';
  const root=main.firstChild;
  mount(root,{cache:emptySection(dom.window),ws,uid,privateBot:bot,active:()=>root.isConnected,API,bots:[],esc,ic:()=>'',mgH:(a,b,c)=>a+b+c,
    stepUp:async()=>{stepped=true;if (simulateAccountSwitch) account=editor;return true},
    MKIND:{fact:'事实',knowledge:'知识'},TIER:{confirmed:['已确认','run']}});
  await settle();
}

const scoped={...note,scope_id:privateBot.scope};
const approval={memory_id:scoped.id,version:scoped.version,bot_id:id(15),run_id:id(16),state:'pending'};
privatePage={items:[scoped],grants:[approval],next_cursor:'page2'};
await open('all',privateBot);
assert.ok(!find('img,script,[data-space]'));
assert.ok(!reads.includes(base+'/spaces'));
assert.match(main.textContent,/伙伴 <img> · Bot 私有/);
required('[name=q]').value='原文';
required('.mfilt').dispatchEvent(new win.Event('submit',{bubbles:true,cancelable:true}));
await settle();
privatePage={items:[{...scoped,id:id(26)}],grants:[],next_cursor:null};
await click(op('more'));
assert.equal(main.querySelectorAll('[data-mem-id]').length,2);
assert.ok(find(op('once')));
const request=new URL(reads.filter(path=>path.startsWith(base+'/access?')).at(-1),win.location.href);
assert.deepEqual(Object.fromEntries(request.searchParams),{bot_id:privateBot.id,q:'原文',cursor:'page2'});
for (const [item,otherGrants] of [[note,[]],[{...scoped,owner_id:other},[]],
    [{...scoped,scope_id:privateBot.scope+'/project:other'},[]],[scoped,[{...approval,memory_id:id(26)}]]]) {
  privatePage={items:[item],grants:otherGrants,next_cursor:null};
  await click(op('refresh'));
  assert.match(main.textContent,/无法读取记忆/);
  assert.doesNotMatch(main.textContent,/联系人/);
  assert.ok(!find(op('once')));
}
await click(op('clear-bot'));
assert.ok(find(space(lab)));
assert.ok(!reads.filter(path=>path.startsWith(base+'/access?')).at(-1).includes('bot_id'));
assert.equal(writes.length,0);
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
assert.ok(!find(op('set')) && !find(op('maint')));
await open();
await click(op('set'));
required('[name=maintenance_hour]').value='';
required('[name=audit_retention_days]').value='365';
await click('[name=decay_observations]');
await click('[name=automatic_extraction]');
await click('[data-memory-policy] button');
assert.deepEqual(writes.at(-1),['PUT',base+'/settings',{automatic_extraction:false,maintenance_hour:null,
  decay_observations:true,audit_retention_days:365,version:1}]);
assert.match(main.textContent,/规则已保存/);
await open();
await click(op('set'));
assert.equal(required('[name=maintenance_hour]').value,'');
assert.equal(required('[name=automatic_extraction]').checked,false);
assert.equal(required('[name=decay_observations]').checked,true);
assert.equal(required('[name=audit_retention_days]').value,'365');
fail=true;
required('[name=maintenance_hour]').value='5';
await click('[data-memory-policy] button');
assert.match(main.textContent,/规则已变化/);
assert.equal(required('[name=maintenance_hour]').value,'');
fail=false;
await click(op('pending'));
assert.equal(main.querySelectorAll('[data-question]').length,2);
assert.equal(required('.mgnav em').textContent,'2');
assert.ok(!find('img,script'));
await click('[data-answer=keep_both]');
assert.deepEqual(writes.at(-1),['POST',base+'/questions/'+question.id,{answer:'keep_both'}]);
assert.equal(main.querySelectorAll('[data-question]').length,1);
assert.equal(required('.mgnav em').textContent,'1');
assert.ok(!find('[data-answer=keep_both]'));
await click('[data-answer=keep_old]');
assert.equal(main.querySelectorAll('[data-question]').length,0);
assert.equal(find('.mgnav em'),null);
await click(op('maint'));
assert.equal(main.querySelectorAll('[data-maintenance]').length,1);
await click('[data-maintenance]');
assert.match(main.textContent,/维护前/);
assert.doesNotMatch(main.textContent,/非公开字段/);
assert.ok(!find('img,script'));
const prior=writes.length;
await click('[data-undo-line]');
await click('[data-undo-cancel]');
assert.equal(writes.length,prior);
await click('[data-undo-line]');
await click('[data-undo-yes]');
assert.deepEqual(writes.at(-1),['POST',base+'/lineage/'+line.id+'/undo?target=change',{}]);
await click(op('browse'));
await click(op('lineage'));
assert.match(main.textContent,/已撤销/);
assert.ok(!find('[data-undo-line]'));
line.undone_by=null;
await click(op('maint'));
assert.ok(required('[data-undo-many]').disabled);
await click('[data-pick-all]');
await click('[data-undo-many]');
for (let n=0;n<6;n++) await settle();
assert.deepEqual(writes.at(-1),['POST',base+'/lineage/'+line.id+'/undo?target=change',{}]);
assert.match(main.textContent,/已撤销 1 项/);
line.undone_by=null;line.after.version=note.version+1;
await click('[data-pick-all]');
await click('[data-undo-many]');
for (let n=0;n<6;n++) await settle();
assert.match(main.textContent,/已撤销 0 项。另外 1 项/);
line.after.version=note.version;
await click(op('browse'));
const revision=note.version;
await click(op('archive'));
assert.deepEqual(writes.at(-1),['POST',base+'/'+note.id+'/feedback',{signal:'archive',version:revision}]);
assert.match(main.textContent,/没有符合的记忆/);
await click('[data-status=archived]');
assert.ok(!find('[name=mode]') && !find(op('forget')));
await click(op('restore'));
assert.equal(writes.at(-1)[2].signal,'restore');
await click('[data-status=""]');
assert.ok(find(op('archive')));
note.version=revision;
line.after.version=note.version-1;
await click(op('lineage'));
assert.ok(!find('[data-undo-line]'));
unavailable=true;
await click(op('set'));
assert.match(main.textContent,/未提供自动记忆设置/);
assert.ok(!find('[data-memory-policy]'));
await click(op('pending'));
assert.match(main.textContent,/冲突询问暂时不可用/);
assert.match(main.textContent,/暂无敏感读取/);
unavailable=false;
const grant={memory_id:note.id,version:note.version,bot_id:id(15),run_id:id(16),state:'pending'};
grants=[grant];note.sensitivity='sensitive';
await open();
await click(op('pending'));
await click(op('review'));
await click(op('always'));
assert.equal(stepped,true);
assert.equal(writes.at(-1)[2].mode,'always');
assert.match(main.textContent,/已长期允许/);
await click(op('review'));
await click(op('revoke'));
assert.equal(writes.at(-1)[2].mode,'revoke');
assert.match(main.textContent,/暂无敏感读取/);
grants=[grant];stepped=false;simulateAccountSwitch=true;
await open();
await click(op('pending'));
await click(op('review'));
const priorStep=writes.length;
await click(op('always'));
assert.equal(writes.length,priorStep+1);
assert.match(main.textContent,/登录账号已变化/);
assert.doesNotMatch(main.textContent,/联系人/);
grants=[];account=uid;note.sensitivity='normal';simulateAccountSwitch=false;
await open();
await click(op('share'));
const before=writes.length;
account=editor;
await click(op('confirm-share'));
assert.equal(writes.length,before);
assert.match(main.textContent,/登录账号已变化/);
assert.doesNotMatch(main.textContent,/实验室|联系人|REDACTED/);
account=uid;
await open();
const changes=writes.length;
required('[name=statement]').value='  ';
await click(op('save-statement'));
assert.match(main.textContent,/不能为空/);
required('[name=statement]').value='修订后的内容 <img>';
await click(op('share'));
assert.match(main.textContent,/先保存/);
assert.equal(writes.length,changes);
await click(op('save-statement'));
assert.deepEqual(writes.at(-1),['PATCH',base+'/'+note.id,{version:3,content:'修订后的内容 <img>'}]);
await open();
assert.equal(required('[name=statement]').value,'修订后的内容 <img>');
assert.ok(!find('img'));
await click(op('forget'));
await click(op('cancel-forget'));
assert.equal(writes.length,changes+1);
await click(op('forget'));
await click(op('confirm-forget'));
assert.deepEqual(writes.at(-1),['POST',base+'/'+note.id+'/retract?version=4',{}]);
assert.ok(!find('[name=statement]'));
assert.match(main.textContent,/已忘记/);
assert.deepEqual(unexpected,[]);
win.close();
console.log('Studio memory: sharing, permissions, rules, conflicts, maintenance, undo, reopening, audit and account isolation passed');
