// Offline only. No real registrations, notifications, prompts or credentials.
import { emptySection } from './settings-cache.mjs'
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {setImmediate as settle, setTimeout as wait} from 'node:timers/promises';

const {JSDOM}=createRequire(new URL('../../web/package.json',import.meta.url))('jsdom');
const dom=new JSDOM('<main></main>',{runScripts:'outside-only',url:'https://mantle.invalid/studio/'});
const win=dom.window, main=win.document.querySelector('main');
const source=readFileSync(new URL('../dist/channels.js',import.meta.url),'utf8');
const tag=createHash('sha256').update(source).digest('hex').slice(0,10);
assert.ok(readFileSync(new URL('../dist/app.js',import.meta.url),'utf8').includes('/studio/channels.js?v='+tag));
const mount=win.eval('(()=>{'+source.replace('export function mount','function mount')+';return mount})()');
const id=n=>'10000000-0000-4000-8000-'+String(n).padStart(12,'0');
const uid=id(1),cid=id(2),endpoint='/v1/notification-channels',settings='/v1/notification-settings';
const prefs={version:4,channels:{in_app:true,minimum:'low'},digest:{enabled:false},
  quiet_hours:{enabled:true,start:'23:00',end:'07:00',time_zone:'Asia/Shanghai'}};
const config={items:[],schedule:null,smtp:false,relay:false,application_key:null};
const ws={id:id(5),title:'科研',version:2,settings:{'budget.daily_cents':23}};
let result='sent';
let account=uid, fail=null, renew=false, swap=false, hold, activeWorkspace=null;
const writes=[],unknown=[];
const error=status=>Object.assign(Error('untrusted failure details'),{status});
const API={
  async get(path) {
    if (path==='/v1/auth/session') return {user_id:account,csrf_token:'in-memory'};
    if (path===endpoint) {
      if (hold) return new Promise(resolve=>{hold=resolve});
      return structuredClone(config);
    }
    if (path===settings) return structuredClone(prefs);
    if (path==='/v1/settings/effective?workspace='+ws.id) return {workspace:ws.id,version:ws.version};
    unknown.push(path);throw error(404);
  },
  async req(method,path,data) {
    const body=structuredClone(data), c=config.items[0];
    writes.push([method,path,body]);
    if (renew) throw Object.assign(error(401),{code:'step_up_required'});
    if (fail) throw error(fail);
    if (path===endpoint) {
      config.items=[{id:cid,name:body.name,kind:body.kind,enabled:false,minimum:body.minimum,version:1,verified_at:null}];
      return config.items[0];
    }
    if (path===endpoint+'/'+cid+'/test') {c.last_result=result;return {...c,last_result:null}}
    if (path===endpoint+'/'+cid+'/resend') {c.version++;return c}
    if (path===endpoint+'/'+cid+'/verify') return Object.assign(c,{version:c.version+1,verified_at:'2026-01-02T10:00:00Z',enabled:true});
    if (path===endpoint+'/'+cid) return Object.assign(c,body,{version:c.version+1});
    if (method==='DELETE' && path===endpoint+'/'+cid+'?version='+c.version) {config.items=[];return null}
    if (path===settings) return Object.assign(prefs,body,{version:prefs.version+1});
    if (path===endpoint+'/schedule') return config.schedule=body;
    if (path==='/v1/workspaces/'+ws.id) {
      ws.version++;
      for (const [key,value] of Object.entries(body.settings)) {
        if (value===null) delete ws.settings[key];
        else ws.settings[key]=value;
      }
      return ws;
    }
    unknown.push(path);throw error(404);
  },
};
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;');
function open(workspace=null) {
  activeWorkspace=workspace;
  main.id='mgmt';
  main.innerHTML='<section></section><nav class="mgnav"><button data-s="channels"></button></nav>';
  const root=main.firstChild;
  mount(root,{cache:emptySection(dom.window),active:()=>root.isConnected,uid,workspace,API,esc,ic:()=>'',mgH:(t,d,actions)=>t+actions,
    stepUp:async()=>{renew=false;if(swap) account=id(9);return true},
    reloadWorkspaces:async()=>open(activeWorkspace)});
}
const find=sel=>main.querySelector(sel);
const q=sel=>{const x=find(sel);assert.ok(x,sel);return x};
const click=async sel=>{q(sel).click();await settle()};
const action=name=>click('[data-ch="'+name+'"]');
const submit=name=>click('[data-cform="'+name+'"] [type=submit]');
function set(name,value,scope='') {
  const x=q(scope+' [name="'+name+'"]');
  x.value=value;
  x.dispatchEvent(new win.Event('change',{bubbles:true}));
}

open();await settle();
const kind=name=>click('[data-ch=new][data-kind='+name+']');
const toggle=async(sel,on)=>{const x=q(sel);x.checked=on;x.dispatchEvent(new win.Event('change',{bubbles:true}));await wait(20)};
const later=async(name,value)=>{set(name,value);await wait(q('[name="'+name+'"]').type==='time'?1600:40)};
await kind('email');
assert.match(main.textContent,/未配置邮件/);
assert.ok(!find('[name=address]'));
await kind('qq');
assert.match(main.textContent,/允许的目标主机/);
await kind('web_push');
assert.match(main.textContent,/不支持推送/);
await kind('telegram');
assert.equal(q('[name=channelName]').value,'Telegram 私聊');
set('channelName','研究提醒 <img>');
set('address','100001');
set('token','offline-only');
set('minimum','high');
renew=true;
await submit('add');
assert.equal(writes.length,2);
assert.deepEqual(writes.at(-1),['POST',endpoint,{kind:'telegram',name:'研究提醒 <img>',minimum:'high',
  destination:{address:'100001',token:'offline-only'}}]);
assert.ok(!find('img,[name=token]'));
assert.doesNotMatch(main.innerHTML,/offline-only/);
assert.match(main.textContent,/待验证/);
fail=422;
set('code','00000000');
await submit('verify');
assert.equal(q('[name=code]').value,'');
assert.doesNotMatch(main.textContent,/untrusted/);
assert.match(main.textContent,/验证码无效/);
fail=429;
await action('resend');
assert.match(main.textContent,/频率限制/);
fail=null;
await action('resend');
set('code','11111111');
await submit('verify');
assert.match(main.textContent,/已验证并启用/);
await action('edit');
set('minimum','urgent');
await submit('change');
assert.deepEqual(writes.at(-1),['PATCH',endpoint+'/'+cid,{enabled:true,version:3,minimum:'urgent',kinds:null}]);
await action('edit');
for (const box of main.querySelectorAll('[name=event]')) box.checked=false;
const before=writes.length;
await submit('change');
assert.equal(writes.length,before);
assert.match(main.textContent,/至少选择一类/);
await click('[name=event][value="task.failed"]');
await submit('change');
assert.deepEqual([...writes.at(-1)[2].kinds],['task.failed']);
assert.match(main.textContent,/1 类事件/);
await action('edit');
assert.equal(main.querySelectorAll('[name=event]:checked').length,1);
await action('test');
assert.deepEqual(writes.at(-1),['POST',endpoint+'/'+cid+'/test',{}]);
assert.match(main.textContent,/正在发送测试/);
await wait(260);
assert.match(main.textContent,/测试消息已送出/);
result='failed';
await action('test');
await wait(260);
assert.match(main.textContent,/没有送达/);
delete config.items[0].last_result;
// The switch of a row works at once and keeps the rest of the channel.
await toggle('[name=enabled]',false);
assert.deepEqual(writes.at(-1),['PATCH',endpoint+'/'+cid,{enabled:false,version:5,minimum:'urgent',kinds:['task.failed']}]);
assert.match(main.textContent,/已暂停/);
assert.ok(!find('[data-ch=test]'));
await action('edit');
assert.equal(q('[name=minimum]').value,'urgent');
await toggle('[name=enabled]',true);
assert.match(main.textContent,/已连接/);
// Every change is kept without a button; quiet hours and the summary share one time zone.
const since=writes.length;
await later('start','22:30');
await toggle('[name=digest]',true);
assert.deepEqual(writes.slice(since),[
  ['PUT',settings,{version:4,digest:{enabled:false},channels:{in_app:true,minimum:'low'},
    quiet_hours:{enabled:true,start:'22:30',end:'07:00',time_zone:'Asia/Shanghai'}}],
  ['PUT',endpoint+'/schedule',{zone:'Asia/Shanghai',hour:8,away_hours:6}],
  ['PUT',settings,{version:5,digest:{enabled:true},channels:{in_app:true,minimum:'low'},
    quiet_hours:{enabled:true,start:'22:30',end:'07:00',time_zone:'Asia/Shanghai'}}]]);
await later('hour','9');
await later('away_hours','3');
assert.deepEqual(writes.at(-1),['PUT',endpoint+'/schedule',{zone:'Asia/Shanghai',hour:9,away_hours:3}]);
await click('[data-tz]');
await click('[data-zone="Asia/Tokyo"]');
await wait(20);
assert.equal(prefs.quiet_hours.time_zone,'Asia/Tokyo');
assert.equal(config.schedule.zone,'Asia/Tokyo');
await click('[data-tz]');
await click('[data-zone="Asia/Shanghai"]');
await wait(20);
open();await settle();
assert.equal(q('[name=hour]').value,'9');
assert.equal(q('[name=away_hours]').value,'3');
assert.equal(q('[name=start]').value,'22:30');
assert.equal(find('.mgnav em'),null);
config.items[0].last_result='failed';
await action('refresh');
assert.equal(q('.mgnav em.bad').textContent,'1');
config.items[0].last_result='sent';
await action('refresh');
assert.equal(find('.mgnav em'),null);
fail=409;
await later('start','20:30');
assert.match(main.textContent,/设置已变化/);
assert.equal(q('[name=start]').value,'22:30');
fail=null;
open(ws);await settle();
assert.ok(!find('[data-ch=new],[data-cform=personal],[data-ch=edit]'));
assert.equal(q('[name=mode]').value,'inherit');
set('mode','pick');
const count=writes.length;
await submit('workspace');
assert.match(main.textContent,/至少选择/);
assert.equal(writes.length,count);
await click('[name=target]');
set('custom','set');
set('end','06:30');
await submit('workspace');
assert.deepEqual(writes.at(-1),['PATCH','/v1/workspaces/'+ws.id,{if_version:2,
  settings:{'notify.channels':[cid],'notify.quiet_hours':{start:'22:30',end:'06:30',tz:'Asia/Shanghai'}}}]);
assert.equal(q('[name=target]').checked,true);
assert.equal(q('[name=end]').value,'06:30');
config.items[0].enabled=false;
open(ws);await settle();
assert.equal(q('[name=mode]').value,'keep');
set('custom','inherit');
await submit('workspace');
assert.deepEqual(writes.at(-1)[2],{if_version:3,settings:{'notify.quiet_hours':null}});
set('mode','none');
await submit('workspace');
assert.deepEqual(ws.settings['notify.channels'],[]);
set('mode','inherit');
await submit('workspace');
assert.deepEqual(ws.settings,{'budget.daily_cents':23});

hold=true;
open();await settle();
const late=hold;hold=null;
open(ws);await settle();
late({...config,items:[{...config.items[0],name:'stale data'}]});await settle();
assert.doesNotMatch(main.textContent,/stale data/);
open();await settle();
await action('edit');
await action('remove');
assert.equal(config.items.length,1);
await submit('remove');
assert.equal(config.items.length,0);
await kind('telegram');
set('channelName','新通道');
set('token','in-memory');
set('address','1000001');
renew=swap=true;
const previous=writes.length;
await submit('add');
assert.equal(writes.length,previous+1);
assert.match(main.textContent,/账号已变化/);
assert.doesNotMatch(main.innerHTML,/新通道|in-memory/);
assert.deepEqual(unknown,[]);
win.close();
console.log('Studio notification channels: setup, verification, privacy, reload, workspace scope, removal and account changes passed');
