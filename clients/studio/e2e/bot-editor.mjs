// Offline exercise of the built Studio shell, lazy loader and avatar card.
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
const owner = id(1);
const bots = Array.from({length:5}, (_, i) => ({
  id:id(10+i), name:'研究员', status:'active', instructions:'说明 '+i, version:3,
  projects:[], runtime:{kind:'native'}, tools:['read'], skills:[], permission_mode:{preset:'ask_for_risky'},
}));
const spaces = ['research','learning','daily'].map((key,i) => ({
  id:id(20+i), key, title:key, icon:key, idx:i, hidden:false, version:1,
  scope_id:'user:'+owner+'/domain:'+key, hub_id:'user:'+owner+'/domain:'+key+'/project:hub',
  group_id:null, bot_ids:i ? [] : bots.map(b=>b.id), settings:{},
  bots:i ? [] : bots.map((b,idx)=>({bot_id:b.id, primary:true, idx, pending:1, running:2})),
}));
const session = {user_id:owner, csrf_token:'fixture'};
const fixtures = {
  '/v1/me':{username:'fixture'}, '/v1/auth/session':session, '/v1/bots':bots,
  '/v1/workspaces/bootstrap':spaces, '/v1/workspaces':spaces, '/v1/notifications':{items:[]},
  '/v1/scopes':{items:[]}, '/v1/daily/calendar':{events:[],marks:[]}, '/v1/duties':{},
};
const writes = [], reads = [];
let failure, holdRead, holdSession, failRefresh = false, editor;
win.fetch = async (url, opts={}) => {
  const path = url.split('?')[0];
  if (path === '/v1/auth/session' && holdSession) return holdSession;
  if (path === '/v1/workspaces' && failRefresh) return Response.json({}, {status:503});
  if (!path.startsWith('/v1/bots/')) return Response.json(fixtures[path] ?? []);
  const [, , , botID, action] = path.split('/');
  const bot = bots.find(b=>b.id===botID);
  if (opts.method === 'GET') {
    reads.push(botID);
    return holdRead || Response.json(bot);
  }
  const body = JSON.parse(opts.body);
  writes.push({path, method:opts.method, body, headers:opts.headers});
  if (failure) return Response.json({error:{code:'must not display'}}, {status:failure});
  if (action) bot.status = action === 'pause' ? 'paused' : 'active';
  else Object.assign(bot, body);
  bot.version++;
  return Response.json(bot);
};
win.__localImport = async path => {
  if (!/^\/studio\/bot-editor\.js\?v=[0-9a-f]{10}$/.test(path)) throw Error('unhandled asset');
  return editor ??= win.eval('(()=>{' + read('bot-editor.js').replace('export function ', 'function ') +
    ';return {openBotEditor}})()');
};
const key = bot => 'b'+bot.id.replaceAll('-','');
const anchor = bot => q('.conv [data-studio-bot="'+key(bot)+'"]');
const name = () => q('#botpop [name=name]');
const description = () => q('#botpop [name=instructions]');
const save = () => q('#botpop [data-save]');
function type(field, value) {
  field.value = value;
  field.dispatchEvent(new win.Event('input', {bubbles:true}));
}
const selected = bots[0], other = bots[4];
async function open(bot=selected) {
  anchor(bot).click();
  await setImmediate();
  assert.equal(name().value, bot.name);
  assert.equal(description().value, bot.instructions);
  assert.ok(save().disabled);
}
try {
  win.eval(read('app.js').replaceAll('import(', '__localImport('));
  await setImmediate();
  assert.equal(editor, undefined);
  assert.equal(anchor(selected).className, anchor(other).className);
  assert.equal(anchor(selected).textContent, anchor(other).textContent);
  q('[data-act=cmdk]').click();
  q('#mgmt .mgnav [data-s=bots]').click();
  q('#mgmt .botc button[data-studio-bot]').click();
  await setImmediate();
  assert.equal(name().value, selected.name);
  assert.equal(description().value, selected.instructions);
  assert.deepEqual(reads, [selected.id]);
  type(name(), '   ');
  save().click();
  type(description(), '文'.repeat(20001));
  type(name(), '测试');
  save().click();
  assert.equal(writes.length, 0);
  const newName = '新伙伴 <img alt="test">', text = '引用出处\n</textarea><img data-test>';
  type(name(), ' ' + newName + ' ');
  type(description(), text);
  for (const tab of ['cap','mem','run','ov']) q('#botpop [data-tab='+tab+']').click();
  assert.equal(description().value, text);
  assert.ok(q('#botpop [data-status]').disabled);
  session.csrf_token = 'fresh-fixture';
  save().click();
  save().click();
  await setImmediate();
  assert.equal(writes.length, 1);
  assert.equal(writes[0].method, 'PATCH');
  assert.equal(writes[0].path, '/v1/bots/'+selected.id);
  assert.deepEqual(writes[0].body, {name:newName, instructions:text, version:3});
  assert.equal(writes[0].headers['X-CSRF-Token'], session.csrf_token);
  assert.ok(writes[0].headers['Idempotency-Key']);
  assert.equal(q('#botpop'), null);
  assert.equal(q('#mgmt .botc b').textContent, newName);
  q('#mgmt .botc .av').click();
  await setImmediate();
  assert.equal(description().value, text);
  win.dispatchEvent(new win.KeyboardEvent('keydown', {key:'Escape'}));
  assert.equal(q('#botpop'), null);
  assert.equal(q('#mgmt').dataset.s, 'bots');
  q('#mgmt [data-act=mClose]').click();
  assert.equal(anchor(selected).textContent, '新');
  assert.equal(anchor(other).textContent, '研');
  await open();
  assert.equal(q('img[data-test], img[alt=test]'), null);
  assert.ok(q('#botpop .v5row2 input[disabled]'));
  type(description(), '');
  save().click();
  await setImmediate();
  assert.deepEqual(writes.at(-1).body, {instructions:'', version:4});
  await open();
  assert.equal(description().value, '');
  for (const code of [403,404,409,422]) {
    failure = code;
    await open();
    type(name(), '未保存');
    save().click();
    await setImmediate();
    assert.equal(name().value, '未保存');
    assert.ok(q('#botpop [data-message]').textContent);
    assert.ok(!q('#botpop').textContent.includes('must not display'));
    assert.equal(save().disabled, code !== 422);
    assert.deepEqual(writes.at(-1).body, {name:'未保存', version:5});
  }
  failure = undefined;
  await open();
  const count = writes.length;
  session.user_id = id(2);
  type(name(), '拒绝');
  save().click();
  await setImmediate();
  assert.equal(writes.length, count);
  assert.equal(q('#botpop'), null);
  assert.match(q('#toast').textContent, /登录身份/);
  session.user_id = owner;
  session.mfa_pending = true;
  const before = reads.length;
  anchor(selected).click();
  await setImmediate();
  assert.equal(name(), null);
  assert.equal(reads.length, before);
  session.mfa_pending = false;
  holdRead = Response.json(other);
  anchor(selected).click();
  await setImmediate();
  assert.equal(name(), null);
  assert.equal(save(), null);
  holdRead = null;
  await open();
  let resume;
  holdSession = new Promise(resolve => { resume = resolve });
  type(name(), '关闭时取消');
  save().click();
  win.dispatchEvent(new win.KeyboardEvent('keydown', {key:'Escape'}));
  resume(Response.json(session));
  holdSession = null;
  await setImmediate();
  assert.equal(q('#botpop'), null);
  assert.equal(writes.length, count);
  holdRead = new Promise(resolve => { resume = resolve });
  anchor(selected).click();
  await setImmediate();
  holdRead = null;
  await open(other);
  resume(Response.json(selected));
  await setImmediate();
  assert.equal(description().value, other.instructions);
  for (const action of ['pause','resume']) {
    q('#botpop [data-status]').click();
    await setImmediate();
    assert.equal(writes.at(-1).path, '/v1/bots/'+other.id+'/'+action);
    assert.equal(writes.at(-1).method, 'POST');
    await open(other);
  }
  failRefresh = true;
  type(name(), '重载');
  save().click();
  await setImmediate();
  assert.match(q('#toast').textContent, /已保存.*刷新失败/);
  assert.equal(writes.length, count+3);
  await open(other);
  q('#botpop [data-chat]').click();
  assert.equal(q('#botpop'), null);
  assert.equal(q('.conv[aria-current=true]').dataset.id, key(other));
  assert.equal(writes.length, count+3);
  console.log('PASS Studio Bot editor · typed identity, save, reload, conflict, permissions and async races');
} finally {
  win.dispatchEvent(new win.Event('pagehide'));
  win.close();
}
