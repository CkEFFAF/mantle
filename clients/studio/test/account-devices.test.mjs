import assert from 'node:assert/strict';
import test from 'node:test';
import { setImmediate } from 'node:timers/promises';
import { installAccountDevices } from '../src/account-devices.js';

const id = n => `10000000-0000-4000-8000-${String(n).padStart(12, '0')}`;
const owner = id(1);
const safe = value => String(value).replace(/[&<>"]/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;',
})[char]);
const page = (items, next_cursor = null) => ({ items, next_cursor });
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
  const LIVE = { on: true, uid: owner };
  const SEC = { account: () => '<p>prototype cards</p>' };
  let mounted = null;
  const document = { querySelector: selector => selector === mounted && panel.isConnected ? panel : null };
  t.mock.method(globalThis, 'fetch', options.fetch || (() => assert.fail('Network was called')));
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
  const guest = shared(id(6), '共享机');
  const revoked = { ...own(id(7), '撤销机'), revoked_at: '2026-12-21T14:00:00Z' };
  const calls = [];
  const ui = panelFor(t, { get: getFrom({
    '/v1/devices?limit=100': page([direct, relay, revoked], id(7)),
    ['/v1/devices?limit=100&cursor=' + id(7)]: page([offline, guest, { id: '../admin', name: '未知机' }]),
    '/v1/devices/graph': { devices: [
      { id: direct.id, online: true, path: [direct.id] },
      { id: relay.id, online: true, path: [direct.id, relay.id] },
      { id: offline.id, online: false, path: [] },
      { id: guest.id, online: true, path: [guest.id] },
    ], links: [] },
    [`/v1/devices/${direct.id}/inventory`]: { data: {
      system: { family: 'windows', version: '11', architecture: 'AMD64' },
      processor_memory: { model: 'CPU <X>', ram_bytes: 16 * 2 ** 30 },
      accelerators: { gpus: [{ model: 'GeForce RTX Z', vram_gb: 8 }] },
      agents_models: { codex: true, ollama: false },
      network: { interfaces: [{ name: 'eth0', addresses: ['192.0.2.6'] }] },
    }, excluded: [] },
    [`/v1/devices/${relay.id}/inventory`]: { data: {
      system: { family: 'linux', version: '6.1', architecture: 'aarch64' },
      agents_models: { ollama: true },
    }, excluded: ['agents_models'] },
    [`/v1/devices/${offline.id}/inventory`]: http(503),
  }, calls) });
  const markup = ui.render();
  assert.match(markup, /账号与设备/);
  assert.match(markup, /class="v4cols"/);
  assert.match(markup, /<button [^>]*data-pair-open aria-expanded="false" aria-controls="account-pairing"[^>]*>.*配对新设备/);
  assert.match(markup, /id="account-pairing" data-pair-host hidden/);
  assert.doesNotMatch(markup, /href="\/devices/);
  assert.equal([...markup.matchAll(/href="\/settings\/security"/g)].length, 3);
  assert.doesNotMatch(markup, /原型：|上次修改/);
  await setImmediate();
  assert.equal(ui.count.textContent, '在线 3 / 4');
  assert.equal(ui.passkeys.textContent, '1 个通行密钥');
  assert.equal(ui.sessions.textContent, '2 个有效会话');
  const html = ui.cards.innerHTML;
  assert.equal([...html.matchAll(/class="v5dev /g)].length, 4);
  assert.match(html, /笔记本 &quot;&lt;书&gt;&quot;/);
  assert.match(html, new RegExp('aria-controls="info-' + direct.id + '" aria-expanded="false" aria-label="管理 笔记本 &quot;&lt;书&gt;&quot;"'));
  assert.doesNotMatch(html, /href="\/devices/);
  assert.match(html, /在线<small class="dvseen" title="最后心跳 [^"]+"> · 最后心跳 (刚刚|\d+ (分钟|小时|天)前)/);
  assert.match(html, /Windows 11 AMD64/);
  assert.match(html, /Linux 6\.1 aarch64/);
  assert.match(html, /GeForce RTX Z · 8 GB · 16 GiB 内存 · CPU &lt;X&gt;/);
  assert.match(html, /<dt>网络<\/dt><dd>直连<\/dd>/);
  assert.match(html, /<dt>网络<\/dt><dd>经中继<\/dd>/);
  assert.match(html, /<dt>网络<\/dt><dd>不可达<\/dd>/);
  assert.match(html, /共享机[\s\S]+<dt>网络<\/dt><dd>—<\/dd>[\s\S]+<span class="pill2">共享<\/span>/);
  assert.match(html, /class="pill2">Codex/);
  assert.equal([...html.matchAll(/class="btn sm2" disabled title="此处暂不支持/g)].length, 16);
  assert.doesNotMatch(html, /data-act="rvOpen"|撤销机|未知机|v5gpu|空闲|Ollama|192\.0\.2\.6/);
  assert.equal(calls.filter(path => path === '/v1/me').length, 2);
  assert.ok(!calls.some(path => path.includes(guest.id) || path.endsWith(revoked.id + '/inventory')));
});

test('refreshes permissions after enrichment and removes newly revoked shares and inventory', async t => {
  const downgrade = shared(id(3), '仅可查看', true);
  const removed = shared(id(4), '旧授权');
  const managed = shared(id(5), '仍可管理', true);
  let read = 0;
  const calls = [];
  const ui = panelFor(t, { get: getFrom({
    '/v1/devices?limit=100': () => page(++read === 1 ? [downgrade, removed, managed] :
      [shared(downgrade.id, downgrade.name), managed]),
    [`/v1/devices/${downgrade.id}/inventory`]: { data: { system: { family: '已撤权资料' } } },
    [`/v1/devices/${managed.id}/inventory`]: { data: { system: { family: 'linux' } } },
  }, calls) });
  ui.render();
  await setImmediate();
  assert.match(ui.cards.innerHTML, /仅可查看/);
  assert.match(ui.cards.innerHTML, /仍可管理[\s\S]+Linux[\s\S]+共享 · 可管理/);
  assert.doesNotMatch(ui.cards.innerHTML, /已撤权资料|旧授权|private server message/);
  assert.equal(ui.count.textContent, '在线 2 / 2');
  assert.equal(read, 2);
  assert.ok(!calls.includes('/v1/devices/graph'));
  assert.ok(!calls.some(path => path.includes(removed.id)));
});

test('distinguishes an unavailable page, a broken cursor and an empty account', async t => {
  let outcome = http(503);
  const get = getFrom({});
  const calls = [];
  const ui = panelFor(t, { get: async path => {
    if (!path.startsWith('/v1/devices?')) return get(path);
    calls.push(path);
    if (outcome instanceof Error) throw outcome;
    return outcome;
  } });
  ui.render();
  await setImmediate();
  assert.match(ui.cards.innerHTML, /设备加载失败/);
  assert.equal(ui.sessions.textContent, '2 个有效会话');
  outcome = page([], owner);
  ui.render();
  await setImmediate();
  assert.match(ui.cards.innerHTML, /设备加载失败/);
  assert.equal(calls.length, 3);
  outcome = page([]);
  ui.render();
  await setImmediate();
  assert.match(ui.cards.innerHTML, /暂无可用设备/);
  assert.equal(ui.count.textContent, '在线 0 / 0');
});

test('same-origin fallback uses only authenticated GET requests and verifies the session before painting', async t => {
  let identityCount = 0;
  const calls = [];
  const device = own(id(9), '私有数据');
  const get = getFrom({
    '/v1/devices?limit=100': page([device]),
    '/v1/devices/graph': http(404),
    [`/v1/devices/${device.id}/inventory`]: http(503),
  });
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
  const ui = panelFor(t, { get: path => {
    if (path.startsWith('/v1/devices?')) return pending;
    return get(path);
  } });
  ui.render();
  await setImmediate();
  ui.S.mg.ws = 'research';
  ui.S.mg.s = 'bots';
  ui.LIVE.uid = id(97);
  ui.panel.isConnected = false;
  releaseDevices(page([own(id(96), '过期设备')]));
  await setImmediate();
  assert.equal(ui.cards.innerHTML, undefined);
  assert.equal(ui.cards.textContent, undefined);
  assert.equal(ui.sessions.textContent, undefined);
  assert.equal(calls.filter(path => path === '/v1/me').length, 1);
});
