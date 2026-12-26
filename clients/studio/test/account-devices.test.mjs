import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { setImmediate } from 'node:timers/promises';
import { installAccountDevices, watchDevices } from '../src/account-devices.js';

const id = n => `10000000-0000-4000-8000-${String(n).padStart(12, '0')}`;
const owner = id(1);
const safe = value => String(value).replace(/[&<>"]/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;',
})[char]);
const OVERVIEW = '/v1/devices/overview';
const card = (device, seen, path, links = []) => ({
  device, links, flags: [], health: device.status, inventory_summary: seen || null,
  route: path ? { id: device.id, online: device.status === 'online', relay: false, path } : null,
});
const own = (deviceId, name, status = 'online') => ({ id: deviceId, name, status, revoked_at: null });
const shared = (deviceId, name, manage = false) => ({
  id: deviceId, name, status: 'online', shared_by: id(2),
  permissions: { 'device.view': true, 'device.manage': manage },
});
const http = status => Object.assign(new Error('private server message'), { status });

function panelFor(t, options = {}) {
  const passkeys = {}, sessions = {}, cards = {}, count = {};
  const devicePanel = {
    isConnected: true,
    querySelector: selector => ({
      '[data-account-device-count]': count, '[data-account-device-cards]': cards,
    })[selector],
  };
  const panel = {
    isConnected: true, nextElementSibling: devicePanel,
    querySelector: selector => ({
      '[data-account-passkeys]': passkeys, '[data-account-sessions]': sessions,
    })[selector],
  };
  const S = { mg: { s: 'account', ws: 'all' } };
  const LIVE = { on: true, uid: owner, hue: key => Number(key.slice(-2)) };
  const SEC = { account: () => '<p>prototype cards</p>' };
  let mounted = null;
  const document = { querySelector: selector => selector === mounted && panel.isConnected ? panel : null };
  t.mock.method(globalThis, 'fetch', options.fetch || (async (path, request) => {
    assert.equal(path, OVERVIEW);
    assert.equal(request.method, 'GET');
    assert.equal(request.cache, 'no-store');
    let found = options.overview;
    if (typeof found === 'function') found = await found(request);
    if (found instanceof Response) return found;
    if (found instanceof Error) return new Response('private server message', { status: found.status });
    return Response.json(found);
  }));
  Object.defineProperty(globalThis, 'document', { configurable: true, value: document });
  t.after(() => { delete globalThis.document; });
  installAccountDevices({
    S, SEC, LIVE,
    API: options.get && { get: options.get },
    esc: safe, ic: (name, size) => `<svg data-icon="${name}" width="${size}"></svg>`,
    mgH: (title, summary) => `<header><h2>${title}</h2><p>${summary}</p></header>`,
    sgroup: (title, rows) => `<section class="sgroup"><h3>${title}</h3><div class="sgbox">${rows}</div></section>`,
    srow: (label, help, control) => `<div class="srow"><b>${label}</b>${help}${control}</div>`,
  });
  return {
    S, LIVE, passkeys, sessions, count, cards, panel,
    render() {
      const markup = SEC.account();
      const marker = markup.match(/data-account-devices="\d+"/)?.[0];
      mounted = marker ? `#mgmt [${marker}]` : null;
      return markup;
    },
  };
}

function getFrom(paths, calls = []) {
  return async path => {
    calls.push(path);
    if (path === '/v1/me') return { user_id: owner };
    if (path === '/v1/me/mfa') return { setup_required: false, totp_enabled: false, passkeys: [{}] };
    if (path === '/v1/me/sessions') return [{ id: id(77), current: true }, { id: id(78), current: false }];
    assert.ok(Object.hasOwn(paths, path), 'Unexpected path ' + path);
    const value = paths[path];
    if (value instanceof Error) throw value;
    return typeof value === 'function' ? value() : value;
  };
}

test('prototype keeps the original account section and issues no requests', async t => {
  const ui = panelFor(t, { get: () => assert.fail('API was called') });
  ui.LIVE.on = false;
  assert.equal(ui.render(), '<p>prototype cards</p>');
  await setImmediate();
});

test('renders genuine authorized cards, pagination, inventory, direct and relay routes', async t => {
  const direct = own(id(3), '笔记本 "<书>"');
  direct.last_seen_at = '2026-12-21T12:00:00Z';
  const relay = own(id(4), '实验室');
  const offline = own(id(5), '备用机', 'offline');
  offline.last_seen_at = new Date(Date.now() - 7200000).toISOString();
  const guest = shared(id(6), '共享机');
  const revoked = { ...own(id(7), '撤销机'), revoked_at: '2026-12-21T14:00:00Z' };
  const calls = [];
  const ui = panelFor(t, { get: getFrom({}, calls), overview: { items: [
    card(direct, { family: 'windows', os_version: '11', architecture: 'AMD64', cpu_model: 'CPU <X>',
      ram_bytes: 16 * 2 ** 30, gpus: [{ model: 'GeForce RTX Z', vram_gb: 8 }], agents: ['codex'] }, [direct.id]),
    { ...card(relay, { family: 'linux', os_version: '6.1', architecture: 'aarch64', gpus: [], agents: [] }, [direct.id, relay.id]),
      current_job: { kind: 'task', title: '表格 <1>', state: 'running' } },
    card(revoked), card(offline, null, []),
    // The summary must not show even if the server sent it by mistake.
    card(guest, { family: '不该看到的清单', gpus: [], agents: [] }),
    card({ id: '../admin', name: '未知机' }),
  ] } });
  const markup = ui.render();
  assert.match(markup, /账号与设备/);
  assert.match(markup, /class="v4cols"/);
  assert.match(markup, /<button [^>]*data-pair-open aria-expanded="false" aria-controls="account-pairing"[^>]*>.*配对新设备/);
  assert.match(markup, /id="account-pairing" data-pair-host hidden/);
  assert.doesNotMatch(markup, /href="\/devices/);
  assert.equal([...markup.matchAll(/data-manage-security="(password|factors|sessions|export|delete)"/g)].length, 5);
  assert.doesNotMatch(markup, /href="\/settings\/security"/);
  assert.doesNotMatch(markup, /原型：|上次修改/);
  await setImmediate();
  assert.equal(ui.count.textContent, '在线 3 / 4');
  assert.equal(ui.passkeys.textContent, '1 个通行密钥');
  assert.equal(ui.sessions.textContent, '2 个有效会话');
  const html = ui.cards.innerHTML;
  assert.equal([...html.matchAll(/class="v5dev /g)].length, 4);
  assert.match(html, /笔记本 &quot;&lt;书&gt;&quot;/);
  assert.match(html, new RegExp('data-manage-device="' + direct.id + '" aria-haspopup="dialog" aria-label="管理 笔记本 &quot;&lt;书&gt;&quot;"'));
  assert.doesNotMatch(html, /href="\/devices/);
  assert.match(html, /<i><\/i>在线<\/span>/);
  assert.equal((html.match(/class="dvseen"/g) || []).length, 1);
  assert.match(html, /离线<small class="dvseen" title="最后心跳 [^"]+"> · 最后心跳 2 小时前/);
  assert.match(html, /Windows 11 AMD64/);
  assert.match(html, /Linux 6\.1 aarch64/);
  assert.match(html, /GeForce RTX Z · 8 GB · 16 GiB 内存 · CPU &lt;X&gt;/);
  const details = key => html.split('class="v5dev ').find(part => part.includes('data-manage-device="' + key + '"'));
  assert.match(details(direct.id), /<b>RTX Z<\/b><span>8 GB 显存<\/span><\/p><small>16 GB 内存 · Windows 11<\/small>/);
  assert.match(details(relay.id), /<small>Linux · 经中继<\/small>/);
  assert.match(details(offline.id), /<small>还没有硬件信息 · 不可达<\/small>/);
  assert.match(details(guest.id), /共享机[\s\S]+<small>还没有硬件信息<\/small>[\s\S]+<span class="pill2">共享<\/span>/);
  assert.doesNotMatch(details(guest.id), /直连|经中继|不可达|data-account-gpu|data-files-open/);
  assert.match(html, /class="pill2">Codex/);
  assert.doesNotMatch(html, / disabled/);
  assert.match(html, /class="dvjob" title="表格 &lt;1&gt;">.*正在做 · 表格 &lt;1&gt;/);
  assert.doesNotMatch(html, /data-act="rvOpen"|撤销机|未知机|不该看到的清单|v5gpu|空闲|Ollama|192\.0\.2\.6/);
  assert.equal(calls.filter(path => path === '/v1/me').length, 2);
  assert.ok(!calls.some(path => path.startsWith('/v1/devices')));
});

test('direct and private routes remain distinct even when compact cards omit both labels', () => {
  const source = readFileSync(new URL('../src/account-devices.js', import.meta.url), 'utf8');
  const page = {};
  runInNewContext(source.replace(/^import .*;$/m, '').replaceAll('export function ', 'function '), page);
  const label = (row, path) => page.routeLabel(page.cardOf(card(row, null, path)));
  const direct = own(id(3), '笔记本');
  assert.equal(label(direct, [direct.id]), '直连');
  assert.equal(label(direct, [id(4), direct.id]), '经中继');
  assert.equal(label(direct, []), '不可达');
  assert.equal(label(direct, [id(4)]), '—');
  assert.equal(label(shared(id(6), '共享机'), [id(6)]), '—');
});

test('asks again with the last tag, keeps cards on 304 and drops what a later answer leaves out', async t => {
  const downgrade = shared(id(3), '会被降权', true), removed = shared(id(4), '旧授权');
  const tags = [];
  const ui = panelFor(t, { get: getFrom({}), overview: request => {
    tags.push(request.headers['If-None-Match']);
    if (tags.length === 2) return new Response(null, { status: 304 });
    return Response.json({ items: tags.length === 1
      ? [card(downgrade, { family: 'linux', gpus: [], agents: [] }), card(removed)]
      : [card(shared(downgrade.id, downgrade.name), { family: 'linux', gpus: [], agents: [] })] },
    { headers: { ETag: 'W/"' + tags.length + '"' } });
  } });
  ui.LIVE.uid = owner;
  for (const expected of [/会被降权[\s\S]+旧授权/, /会被降权[\s\S]+旧授权/]) {
    ui.render();
    await setImmediate(); await setImmediate();
    assert.match(ui.cards.innerHTML, expected);
    assert.match(ui.cards.innerHTML, /Linux[\s\S]+共享 · 可管理/);
    assert.equal(ui.count.textContent, '在线 2 / 2');
  }
  ui.render();
  await setImmediate(); await setImmediate();
  assert.doesNotMatch(ui.cards.innerHTML, /旧授权|Linux|可管理/);
  assert.deepEqual(tags.slice(1), ['W/"1"', 'W/"1"']);
});

test('shows a late heartbeat and a certificate about to end', async t => {
  const late = { ...own(id(3), '慢机', 'offline'), last_seen_at: new Date(Date.now() - 12e4).toISOString(),
    certificate_expires_at: new Date(Date.now() + 5 * 864e5 - 1e4).toISOString() };
  const ui = panelFor(t, { get: getFrom({}), overview: { items: [{ ...card(late), health: 'unstable', flags: ['cert_expiring'] }] } });
  ui.render();
  await setImmediate(); await setImmediate();
  assert.match(ui.cards.innerHTML, /连接不稳[\s\S]+证书 5 天后到期/);
});

test('distinguishes an unavailable list, a malformed answer and an empty account', async t => {
  let outcome = http(503);
  const ui = panelFor(t, { get: getFrom({}), overview: () => outcome });
  for (const bad of [outcome, { items: null }]) {
    outcome = bad;
    ui.render();
    await setImmediate(); await setImmediate();
    assert.match(ui.cards.innerHTML, /设备加载失败/);
    assert.doesNotMatch(ui.cards.innerHTML, /private server message/);
    assert.equal(ui.sessions.textContent, '2 个有效会话');
  }
  outcome = { items: [] };
  ui.render();
  await setImmediate(); await setImmediate();
  assert.match(ui.cards.innerHTML, /暂无可用设备/);
  assert.equal(ui.count.textContent, '在线 0 / 0');
});

test('same-origin fallback uses only authenticated GET requests and verifies the session before painting', async t => {
  let identityCount = 0;
  const calls = [];
  const device = own(id(9), '私有数据');
  const get = getFrom({ [OVERVIEW]: { items: [card(device)] } });
  const ui = panelFor(t, { fetch: async (path, request) => {
    calls.push(path);
    assert.match(path, /^\/v1\//);
    assert.deepEqual(request, {
      method: 'GET', mode: 'same-origin', credentials: 'same-origin', cache: 'no-store',
      redirect: 'error', headers: { Accept: 'application/json' },
    });
    if (path === '/v1/me') {
      return Response.json({ user_id: ++identityCount === 1 ? owner : id(50) });
    }
    try {
      return Response.json(await get(path));
    } catch (error) {
      return new Response(null, { status: error.status });
    }
  } });
  ui.render();
  await setImmediate();
  assert.equal(calls[0], '/v1/me');
  assert.equal(calls.at(-1), '/v1/me');
  assert.match(ui.cards.textContent, /请重新登录/);
  assert.equal(ui.cards.innerHTML, undefined);
  assert.equal(ui.count.textContent, '');
});

test('checks the initial identity before requesting account-specific data', async t => {
  const calls = [];
  const ui = panelFor(t, { get: async path => {
    calls.push(path);
    return { user_id: id(51) };
  } });
  ui.render();
  await setImmediate();
  assert.deepEqual(calls, ['/v1/me']);
  assert.match(ui.cards.textContent, /请重新登录/);
});

test('does not publish an earlier load after settings or account switches', async t => {
  let releaseDevices;
  const pending = new Promise(resolve => { releaseDevices = resolve; });
  const calls = [];
  const get = getFrom({}, calls);
  const ui = panelFor(t, { get, overview: () => pending });
  ui.render();
  await setImmediate();
  ui.S.mg.ws = 'research';
  ui.S.mg.s = 'bots';
  ui.LIVE.uid = id(97);
  ui.panel.isConnected = false;
  releaseDevices({ items: [card(own(id(96), '过期设备'))] });
  await setImmediate();
  assert.equal(ui.cards.innerHTML, undefined);
  assert.equal(ui.cards.textContent, undefined);
  assert.equal(ui.sessions.textContent, undefined);
  assert.equal(calls.filter(path => path === '/v1/me').length, 1);
});

test('device hints reread once per burst, reconnect, and end with the page', t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const sockets = [];
  class Socket {
    constructor(url) { this.url = String(url); this.sent = []; sockets.push(this); }
    send(text) { this.sent.push(JSON.parse(text)); }
    close() { this.closed = true; }
    say(frame) { this.onmessage({ data: JSON.stringify(frame) }); }
  }
  globalThis.WebSocket = Socket;
  globalThis.location = { href: 'https://mantle.invalid/studio/', protocol: 'https:' };
  t.after(() => { delete globalThis.WebSocket; delete globalThis.location; });
  let open = true, reads = 0;
  const states = [];
  const start = () => watchDevices({ active: () => open, changed: () => { reads++; }, linked: on => states.push(on) });
  start();
  const [first] = sockets;
  assert.equal(first.url, 'wss://mantle.invalid/v1/ws');
  first.onopen();
  assert.deepEqual(first.sent, [{ op: 'subscribe', channels: [{ name: 'devices' }] }]);
  first.say({ op: 'subscribed', ch: 'devices', seq: '1.1' });
  first.say({ ch: 'devices', type: 'device.online', data: { device_id: id(5) } });
  first.say({ ch: 'devices', type: 'device.inventory_changed', data: { device_id: id(5) } });
  first.say({ ch: 'transfers', type: 'transfer.progress' });
  t.mock.timers.tick(250);
  assert.equal(reads, 1);
  first.say({ op: 'resync', ch: 'devices' });
  assert.equal(first.sent.length, 2);

  first.onclose({ code: 1006 });
  t.mock.timers.tick(1000);
  assert.equal(sockets.length, 2);
  assert.deepEqual(states, [true, false]);
  // Signed out elsewhere: never try again.
  sockets[1].onclose({ code: 4401 });
  t.mock.timers.tick(120000);
  assert.equal(sockets.length, 2);

  start();
  open = false;
  sockets[2].say({ ch: 'devices', type: 'device.offline', data: { device_id: id(5) } });
  t.mock.timers.tick(1000);
  assert.ok(sockets[2].closed);
  assert.equal(reads, 1);
});
