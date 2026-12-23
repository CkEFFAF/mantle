// Offline DOM regression. Uses the same jsdom dependency as clients/web.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { setImmediate, setTimeout } from 'node:timers/promises';
import { installAccountDevices } from '../dist/account-devices.js';
const { JSDOM } = createRequire(new URL('../../web/package.json', import.meta.url))('jsdom');
const dom = new JSDOM('<div id="mgmt"></div>', { url: 'https://mantle.invalid/studio/?settings=account', pretendToBeVisual: true });
const { document, location } = dom.window;
Object.assign(globalThis, { document, location, WebSocket: undefined });
const id = n => '10000000-0000-4000-8000-' + String(n).padStart(12, '0');
const owner = id(1), device = id(2);
const LIVE = { on: true, uid: owner, hue: () => 212 }, SEC = {}, S = {mg:{s:'account',ws:'all'}};
const writes = [];
let created = null;
let verified = false, refresh = 0, wrongOwner = false;
const origin = location.origin;
const command = 'mtl_enroll_' + 'a'.repeat(43);
globalThis.fetch = async (path, options) => {
  assert.equal(options.credentials, 'same-origin');
  assert.equal(options.redirect, 'error');
  assert.equal(options.cache, 'no-store');
  if (path === '/v1/auth/session') return Response.json({
    user_id: wrongOwner ? id(3) : owner, csrf_token: verified ? 'after' : 'before',
  });
  if (options.method === 'POST') {
    assert.equal(options.headers['X-CSRF-Token'], verified ? 'after' : 'before');
    writes.push([path, options.headers['Idempotency-Key']]);
    if (path === '/v1/auth/step-up') {
      assert.deepEqual(JSON.parse(options.body), { code: 'fixture' });
      verified = true;
      return new Response(null, {status:204});
    }
    if (path === '/v1/devices/'+device+'/links/'+id(4)+'/enrollment') {
      assert.equal(options.headers['Idempotency-Key'], undefined);
      assert.deepEqual(JSON.parse(options.body), {});
      return Response.json({token:command, expires_at:new Date(Date.now()+60000).toISOString(),server:origin,port:23456},{status:201});
    }
    if (path === '/v1/devices/'+device+'/links') {
      assert.deepEqual(JSON.parse(options.body), {alias:'inner-gpu'});
      created = {id:id(8),from_device:device,kind:'ssh',to_device:null,alias:'inner-gpu',status:'pending',last_probe_at:null};
      return Response.json(created, {status:201});
    }
    if (path === '/v1/devices/'+device+'/links/'+id(8)+'/enrollment')
      return Response.json({token:command, expires_at:new Date(Date.now()+60000).toISOString(),server:origin,port:23456},{status:201});
    if (path === '/v1/devices/'+device+'/links/'+id(8)+'/connect') return Response.json({...created,status:'online'});
    assert.equal(path, '/v1/devices/enrollment-tokens');
    assert.deepEqual(JSON.parse(options.body), { name:'测试设备', labels:['甲','乙'], projects:[], ttl_minutes:15 });
    if (!verified) return Response.json({error:{code:'step_up_required'}}, {status:401});
    return Response.json({
      token:command, expires_at:new Date(Date.now()+60000).toISOString(),
      commands:{linux:'mantle device enroll --server '+origin+' --token '+command,
        windows:"mantle device enroll --server '"+origin+"' --token "+command},
    }, {status:201});
  }
  const fixtures = {
    '/v1/me': {user_id:owner}, '/v1/me/mfa': {passkeys:[]}, '/v1/me/sessions': [{}],
    '/v1/devices/overview': {items:[{device:{id:device,name:'测试工作站',status:'online',client_version:'0.1'}, health:'online', flags:[],
      inventory_summary:{gpus:[{model:'GPU-A'},{model:'GPU-A'}],agents:[]}, route:{id:device,online:true,relay:true,path:[device]}, links:[
      {id:id(4),from_device:device,kind:'ssh',to_device:null,alias:'test-relay'},
      {id:id(5),from_device:device,kind:'ssh',to_device:id(7),alias:'bound'},
      {id:id(6),from_device:device,kind:'ssh',to_device:null,alias:'invalid"' },
      ...(created ? [created] : []),
    ]}]},
  };
  assert.ok(path in fixtures);
  return Response.json(fixtures[path]);
};
// The open wizard asks for the list again every four seconds.
const reread = () => setTimeout(4200);
const q = selector => document.querySelector(selector);
let groups = new Map([[device,[{index:0,util:80,state:'me'},{index:1,util:0,state:'free'}]]]);
installAccountDevices({ S, SEC, LIVE, ic:()=>'', esc:String, mgH:()=>'', sgroup:(_,rows)=>rows, srow:(_,help,control)=>help+control,
  renderMgmt:()=>{refresh++}, gpuDisplay:()=>({groups}) });
q('#mgmt').innerHTML = SEC.account();
await setImmediate();
assert.match(q('.v5dev').textContent, /2 × GPU-A/);
assert.equal(q('.v5gpu small').textContent,'1/2 张在用');
assert.equal(q('.v5gpu span').title,'GPU 0 · 80%');
groups = new Map();
q('[data-account-gpu]').dispatchEvent(new dom.window.Event('mantle-gpu'));
assert.equal(q('.v5gpu'), null);
assert.equal(q('.v5dh [data-manage-device]').dataset.manageDevice, device);
assert.equal(q('a[href^="/devices"]'), null);
const open = () => {
  q('[data-pair-open]').click();
  q('[name=deviceName]').value = '测试设备';
  q('[name=labels]').value = '甲，乙';
  return q('[type=submit]');
};
const submit = open();
submit.click(); submit.click();
await setImmediate();
assert.equal(writes.length,1);
assert.equal(q('[data-verify]').hidden, false);
assert.equal(q('dialog'), null);
q('[data-factor]').click();
q('[name=credential]').value = 'fixture';
submit.click();
assert.equal(q('[name=credential]').value, '');
await setImmediate();
assert.equal(writes.length,3);
assert.ok(writes[0][1] && writes[0][1] === writes[2][1]);
assert.equal(LIVE.csrf, 'after');
assert.equal(q('code').textContent,'mantle device enroll --server '+origin+' --token '+command);
q('select').value = 'windows';
q('select').dispatchEvent(new dom.window.Event('change'));
assert.equal(q('code').textContent,"mantle device enroll --server '"+origin+"' --token "+command);
q('[data-done]').click();
assert.equal(refresh,1);
assert.ok(!document.body.textContent.includes(command));
assert.ok(!JSON.stringify({S,LIVE}).includes(command));
open().click();
await setImmediate();
assert.equal(writes.length,4);
assert.notEqual(writes[3][1],writes[0][1]);
assert.ok(q('code'));
SEC.detachPairing();
assert.equal(q('[data-pair-host] code'), null);
assert.equal(document.querySelectorAll('[data-pair-relay]').length,1);
// An inner device goes through a chosen relay: link, local permit, enrollment, local allow, connect.
q('[data-pair-open]').click();
const relayWay = q('[name=way][value=relay]');
relayWay.checked = true;
relayWay.dispatchEvent(new dom.window.Event('change'));
assert.equal(q('[name=from]').options.length, 1);
q('[name=alias]').value = 'bad alias';
q('[type=submit]').click();
await setImmediate();
assert.equal(writes.length, 4);
q('[name=alias]').value = 'inner-gpu';
q('[type=submit]').click();
await setImmediate(); await setImmediate();
assert.equal(writes.at(-1)[0], '/v1/devices/' + device + '/links');
assert.match(q('.pairsteps code').textContent, /relay prepare inner-gpu --link /);
q('[type=submit]').click();
await setImmediate(); await setImmediate();
assert.ok(q('[data-via]'));
created.to_device = id(9);
await reread();
assert.equal(q('.pairsteps .on code').textContent, 'mantle device relay allow inner-gpu --target ' + id(9) + ' --port 16443');
assert.ok(!document.body.textContent.includes(command));
q('[type=submit]').click();
await setImmediate(); await setImmediate();
assert.equal(writes.at(-1)[0], '/v1/devices/' + device + '/links/' + id(8) + '/connect');
assert.match(q('footer [role=status]').textContent, /已连接/);
SEC.detachPairing();
writes.length = 4;
q('[data-pair-relay]').click();
assert.ok(q('.pairway').hidden);
assert.match(q('code').textContent,/relay prepare test-relay/);
q('[type=submit]').click();
await setImmediate();
assert.equal(writes.length,5);
assert.ok(q('[data-via]').textContent.endsWith('--via '+device+' --via-port 23456'));
assert.ok(!document.body.textContent.includes(command));
q('[data-reveal]').click();
assert.equal(q('[data-one-time]').textContent, command);
q('[data-reveal]').click();
assert.ok(!document.body.textContent.includes(command));
q('[data-done]').click();
wrongOwner = true;
open().click();
await setImmediate();
assert.equal(writes.length,5);
assert.match(q('[data-pair-form] [role=status]').textContent,/登录状态/);
q('[name=deviceName]').dispatchEvent(new dom.window.KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
assert.equal(q('[data-pair-form]'), null);
assert.equal(location.pathname,'/studio/');
SEC.detachPairing();
dom.window.close();
console.log('PASS Studio cards, GPU expiry, details, direct and relay pairing, step-up, replay safety, account switch and cleanup');
