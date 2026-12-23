// Offline settings checks. No network, browser UI, credentials or device access.
import { emptySection } from './settings-cache.mjs'
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {setImmediate as tick} from 'node:timers/promises';
const {JSDOM}=createRequire(new URL('../../web/package.json',import.meta.url))('jsdom');
const dom=new JSDOM('<main></main>',{runScripts:'outside-only',pretendToBeVisual:true,url:'https://mantle.invalid/studio/'});
const win=dom.window,root=win.document.querySelector('main');
const moduleName='admin-settings.js';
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

const loader=readFileSync(new URL('../src/admin-loader.js',import.meta.url),'utf8');
const LIVE={on:true,uid,me:{user_id:uid,is_admin:false}},S={mg:{ws:'all',s:'admin'}};
const {adminGroups,liveAdminSection}=win.eval('(LIVE,S)=>{'+loader+';return {adminGroups,liveAdminSection}}')(LIVE,S);
const groups=[['you',[['account']]],['instance',[['admin']]]];
assert.equal(adminGroups(groups).length,1);
assert.ok(!liveAdminSection().includes('data-admin-settings'));
LIVE.me={user_id:id(2),is_admin:true};
assert.equal(adminGroups(groups).length,1);
LIVE.me.user_id=uid;
assert.equal(adminGroups(groups).length,2);
S.mg.ws='research';
assert.ok(!liveAdminSection().includes('data-admin-settings'));

const actor=(n,status,is_admin=false)=>({id:id(n),username:'u'+n+'<img>',email:'private@invalid',is_admin,status});
const roles=[{...actor(1,"active",true),last_seen_at:"2025-06-01T00:00:00Z"},actor(2,'active',true),actor(3,'pending_approval'),
  actor(4,'pending_verification'),actor(5,'deleted'),actor(6,'active')];
const now='2025-01-01T00:00:00Z',future='2099-01-01T00:00:00Z';
const record=n=>({id:id(n),created_by:uid,created_at:now,expires_at:future,used_at:null,used_by:null,revoked_at:null});
const rows=[{...record(7),expires_at:now},{...record(8),used_at:now,used_by:id(3)},
  {...record(9),revoked_at:now},record(10)];
const code='x'.repeat(43);
const page=(items,next_cursor=null)=>({items,next_cursor});
let admin=true,sessionUser=uid,mail=false,deny=0,dispose,step=0,handler,verify,denyRead=false;
let more=true;
const reads=[],writes=[];
const API={
  async get(path) {
    reads.push(path);
    if (path==='/v1/auth/session') return {user_id:sessionUser,csrf_token:'fixture',mfa_pending:false};
    if (path==='/v1/me') return {user_id:uid,is_admin:admin};
    if (path==='/v1/auth/config') return {mail_enabled:mail,registration_mode:'invite'};
    if (denyRead) throw {status:403,message:code};
    if (path==='/admin/v1/users?limit=50') return page(roles,more?id(6):null);
    if (path==='/admin/v1/users?limit=50&cursor='+id(6)) return page([actor(12,'active')]);
    if (path==='/admin/v1/invites?limit=50') return page(rows,more?id(10):null);
    if (path==='/admin/v1/invites?limit=50&cursor='+id(10)) return page([record(13)]);
    throw Error();
  },
  async req(method,path,body) {writes.push({method,path,body});return handler(method,path,body)},
};
const open=async()=>{
  dispose?.();
  root.hidden=false;
  dispose=mount(root,{cache:emptySection(dom.window),...base,API,stepUp:()=>{step++;return verify()},denied:()=>deny++,
    sgroup:(_,body)=>body,srow:(name,detail,actions)=>name+detail+actions});
  await tick();
};
const go=key=>click('[data-admin="'+key+'"]');
const select=n=>click('[data-admin=manage][data-id="'+id(n)+'"]');
const prepare=async(key,n=3)=>{await select(n);await go(key);assert.ok(q('[data-confirm]'))};
const issue=async()=>{
  await go('invite');
  q('[name=expires]').value='2099-01-01T08:00';
  await click('[data-invite] [type=submit]');
};
const invisible=()=>{
  assert.ok(!root.innerHTML.includes(code) && !win.location.href.includes(code));
  assert.equal(win.localStorage.length+win.sessionStorage.length,0);
};
const visibility=async hidden=>{
  Object.defineProperty(win.document,'hidden',{configurable:true,value:hidden});
  win.document.dispatchEvent(new win.Event('visibilitychange'));
  await tick();
};

admin=false;await open();
assert.equal(deny,1);assert.ok(!reads.some(p=>p.startsWith('/admin/')));
admin=true;denyRead=true;await open();
assert.equal(deny,2);invisible();
denyRead=false;await open();
assert.equal(all('[data-admin=manage]').length,3);
assert.ok(has('从未登录') && has('2025'));
assert.ok(!q('img') && has('u3<img>') && !root.innerHTML.includes('private@invalid'));
assert.ok(has('已过期') && has('已作废') && has('已使用') && has('未使用'));
assert.equal(all('[data-admin=revoke]').length,1);
await go('users');await go('invites');
assert.ok(has('u12') && has(id(13).slice(-8)));
assert.ok(!q('[data-admin=users]') && !q('[data-admin=invites]'));
more=false;
await prepare('approve');await go('close');
assert.equal(writes.length,0);
await prepare('approve');
const requireStep=()=>{throw {status:401,code:'step_up_required'}};
handler=requireStep;verify=()=>false;
await go('confirm');
assert.ok(has('已取消验证') && has('待审批'));
assert.equal(step,1);assert.equal(writes.length,1);
await go('close');
for (const [action,next] of [['approve','active'],['suspend','suspended'],['reactivate','active']]) {
  await prepare(action);
  handler=requireStep;
  verify=()=>{handler=()=>{roles[2].status=next;return null};return true};
  const count=writes.length;
  q('[data-admin=confirm]').click();
  q('[data-admin=confirm]').click();
  await tick();
  assert.equal(writes.length,count+2);
  assert.ok(writes.slice(-2).every(r=>r.method==='POST' && r.body===undefined &&
    r.path==='/admin/v1/users/'+id(3)+'/'+action));
  assert.equal(roles[2].status,next);
  assert.equal(has('普通用户 · 停用'),next==='suspended');
}
await open();
assert.equal(step,4);
assert.ok(!has('待审批') && !has('普通用户 · 停用'));

for (const [action,n,next] of [['demote',2,false],['promote',2,true]]) {
  handler=()=>{roles[1].is_admin=next;return null};
  await prepare(action,n);
  await go('confirm');
  assert.equal(writes.at(-1).path,'/admin/v1/users/'+id(n)+'/'+action);
}
await go('create');
assert.ok(has('由对方自己设置密码') && !q('input[type=password]'));
const add=async(name,mail)=>{
  q('[name=username]').value=name;q('[name=email]').value=mail;
  await click('[data-create] [type=submit]');
};
handler=()=>{throw {status:409}};
await add('taken','a@example.test');
assert.ok(has('已被使用') && q('[data-create]'));
let secretPassword;
handler=(method,path,body)=>{
  if (path!=='/admin/v1/users') return {link:'/password-reset#token='+code,expires_at:future,secret_shown:false};
  secretPassword=body.password;
  roles.push({...actor(20,'active'),username:body.username});
  return roles.at(-1);
};
await add('newcomer','b@example.test');
assert.match(secretPassword,/^[0-9a-f]{64}$/);
assert.ok(has('newcomer') && !root.innerHTML.includes(secretPassword));
assert.equal(writes.at(-1).path,'/admin/v1/users/'+id(20)+'/reset-link');
assert.ok(q('[data-once]').value.endsWith('#token='+code));
await go('hide');
roles.pop();
await go('invite');
q('[name=expires]').value='2001-01-01T12:30';
await click('[data-invite] [type=submit]');
assert.ok(has('请选择未来') && !writes.some(r=>r.path==='/admin/v1/invites'));
handler=()=>({...record(11),code,secret_shown:false});
await issue();
assert.equal(writes.at(-1).method,'POST');
assert.equal(writes.at(-1).path,'/admin/v1/invites');
assert.equal(JSON.stringify(writes.at(-1).body),JSON.stringify({expires_at:new Date('2099-01-01T08:00').toISOString()}));
const field=q('[data-once]');
assert.ok(field?.readOnly && field.value===code);invisible();
await visibility(true);
assert.ok(root.hidden && !q('[data-once]') && field.value==='');
await visibility(false);
assert.ok(!root.hidden && !q('[data-once]'));
handler=()=>{rows[3].revoked_at=now;return null};
await click('[data-admin=revoke][data-id="'+id(10)+'"]');
assert.notEqual(writes.at(-1).method,'DELETE');
await go('confirm');
assert.equal(writes.at(-1).method,'DELETE');
assert.equal(writes.at(-1).path,'/admin/v1/invites/'+id(10));
assert.ok(!q('[data-admin=revoke]'));
handler=()=>({secret_shown:true,code});
await issue();
assert.ok(!q('[data-once]') && has('无法再次显示'));invisible();

handler=()=>({link:'/password-reset#token='+code,expires_at:future,secret_shown:false});
await prepare('reset-link');await go('confirm');
assert.ok(writes.at(-1).path.endsWith('/reset-link'));
assert.ok(q('[data-once]')?.value===win.location.origin+'/password-reset#token='+code);invisible();
await go('hide');assert.equal(q('[data-once]'),null);
handler=()=>({link:'https://elsewhere.invalid/password-reset#token='+code,expires_at:future,secret_shown:false});
await prepare('reset-link');await go('confirm');
assert.ok(q('[role=alert]') && !q('[data-once]'));invisible();
mail=true;
await go('refresh');await prepare('password-reset');
handler=()=>null;
await go('confirm');
assert.ok(has('已提交邮件重置请求') && writes.at(-1).path.endsWith('/password-reset'));
mail=null;await open();await select(3);
assert.ok(!q('[data-admin=reset-link]') && !q('[data-admin=password-reset]'));
await go('close');await prepare('suspend');
handler=()=>{throw {status:409,message:code}};
await go('confirm');assert.ok(has('状态已变化'));invisible();
await go('refresh');await prepare('suspend');
const before=writes.length;
admin=false;await go('confirm');
assert.equal(writes.length,before);assert.equal(deny,3);assert.ok(!has('u3'));
admin=true;await open();await prepare('suspend');
handler=requireStep;
verify=()=>{sessionUser=id(2);return true};
await go('confirm');
assert.equal(writes.length,before+1);assert.equal(deny,4);assert.ok(!has('u3'));
sessionUser=uid;await open();
handler=()=>{sessionUser=id(2);return {...record(11),code}};
await issue();assert.equal(deny,5);assert.ok(!q('[data-once]') && !has('u3'));invisible();
sessionUser=uid;await open();await visibility(true);admin=false;await visibility(false);
assert.equal(deny,6);assert.ok(!has('u3'));
admin=true;await open();
let resolve;
handler=()=>new Promise(done=>{resolve=done});
await issue();dispose();resolve({...record(11),code});await tick();
assert.equal(root.childElementCount,0);invisible();
win.close();
console.log('PASS Studio admin · roles, paging, approvals, suspension, recovery, one-time invites, reauth, isolation');
