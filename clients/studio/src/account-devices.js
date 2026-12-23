import { bindPairing } from './device-pairing.js';

const UUID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const UNAVAILABLE = '—';
const OS_NAMES = new Map([['darwin', 'macOS'], ['windows', 'Windows'], ['linux', 'Linux']]);
const dateTime = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' });

const relativeTime = (at, now = Date.now()) => {
  const sec = Math.max(0, Math.round((now - at) / 1000));
  if (sec < 45) return '刚刚';
  if (sec < 3600) return Math.round(sec / 60) + ' 分钟前';
  if (sec < 86400) return Math.round(sec / 3600) + ' 小时前';
  return Math.round(sec / 86400) + ' 天前';
};
// 在线的在前，自己的在共享的前面，再按名称
const deviceOrder = (a, b) => (a.row.status === 'online' ? 0 : 1) - (b.row.status === 'online' ? 0 : 1) ||
  (a.row.shared_by ? 1 : 0) - (b.row.shared_by ? 1 : 0) || a.row.name.localeCompare(b.row.name, 'zh-CN');
const ALIAS = /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$/;
const isId = value => typeof value === 'string' && UUID.test(value);
const nonempty = value => typeof value === 'string' && value.trim();
const hasSize = value => Number.isFinite(value) && value > 0;
const canReadInventory = row => !row.shared_by || row.permissions?.['device.manage'] === true;

async function browserGet(path) {
  const response = await fetch(path, {
    method: 'GET',
    mode: 'same-origin',
    credentials: 'same-origin',
    cache: 'no-store',
    redirect: 'error',
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) throw Object.assign(new Error('Request failed'), { status: response.status });
  return response.json();
}

async function verifyIdentity(get, expected) {
  const profile = await get('/v1/me');
  if (!isId(profile?.user_id) || (expected && profile.user_id !== expected)) {
    throw Object.assign(new Error('Identity changed'), { status: 401 });
  }
  return profile.user_id;
}

async function optional(get, path) {
  try {
    return await get(path);
  } catch (error) {
    if (error?.status === 401) throw error;
    return null;
  }
}

const overviewHeld = { owner: null, etag: '', devices: null };

// One request for every card. Unchanged answers come back as 304 and keep the devices in hand.
async function loadDevices(owner) {
  if (overviewHeld.owner !== owner) Object.assign(overviewHeld, { owner, etag: '', devices: null });
  const headers = { Accept: 'application/json' };
  if (overviewHeld.etag) headers['If-None-Match'] = overviewHeld.etag;
  try {
    const response = await fetch('/v1/devices/overview', {
      method: 'GET', mode: 'same-origin', credentials: 'same-origin', cache: 'no-store', redirect: 'error', headers,
    });
    if (response.status === 304 && overviewHeld.devices) return overviewHeld.devices;
    if (!response.ok) throw Object.assign(new Error('Request failed'), { status: response.status });
    const body = await response.json();
    if (!Array.isArray(body?.items)) throw new Error('Invalid device overview');
    const devices = body.items.filter(item => isId(item?.device?.id) && nonempty(item.device.name) && !item.device.revoked_at).map(cardOf);
    if (overviewHeld.owner === owner) Object.assign(overviewHeld, { etag: response.headers.get('ETag') || '', devices });
    return devices;
  } catch (error) {
    if (error?.status === 401) throw error;
    return null;
  }
}

// Tells the page when a card may have changed. The cards themselves always come from the overview.
export function watchDevices({ active, changed, linked }) {
  if (typeof WebSocket !== 'function') return () => {};
  let socket = null, retry = null, soon = null, attempts = 0, stopped = false;
  const stop = () => {
    stopped = true;
    clearTimeout(retry);
    clearTimeout(soon);
    if (socket) { socket.onopen = socket.onmessage = socket.onclose = null; socket.close(); socket = null; }
  };
  // A device coming back sends several events at once: read once for all of them.
  const hint = () => { clearTimeout(soon); soon = setTimeout(() => { if (!stopped && active()) changed(); }, 250); };
  const again = () => {
    socket = null;
    linked(false);
    if (stopped) return;
    if (!active()) return stop();
    retry = setTimeout(open, Math.min(1000 * 2 ** attempts++, 30000));
  };
  function open() {
    if (stopped) return;
    if (!active()) return stop();
    const endpoint = new URL('/v1/ws', location.href);
    endpoint.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
    let current;
    try { current = socket = new WebSocket(endpoint); } catch { return again(); }
    const send = () => current.send(JSON.stringify({ op: 'subscribe', channels: [{ name: 'devices' }] }));
    current.onopen = send;
    current.onclose = ({ code }) => { if ([4401, 4403, 1008].includes(code)) { linked(false); stop(); } else again(); };
    current.onmessage = event => {
      if (!active()) return stop();
      let frame;
      try { frame = JSON.parse(event.data); } catch { return; }
      if (frame?.ch !== 'devices') return;
      if (frame.op === 'subscribed') { attempts = 0; linked(true); hint(); }
      else if (frame.op === 'resync') send();
      else if (frame.op) { linked(false); stop(); }
      else hint();
    };
  }
  open();
  return stop;
}

const seenJob = job => job && nonempty(job.title) && ['task', 'experiment', 'transfer'].includes(job.kind) ? job : null;
const JOBS = { task: '正在做', experiment: '正在跑实验', transfer: '正在传文件' };

function cardOf({ device: row, health, flags, route: node, links, inventory_summary: seen, current_job }) {
  const relay = !row.shared_by && row.status === 'online' && node?.online && node.relay && Array.isArray(links);
  const routes = !row.shared_by && Array.isArray(links) ? links.filter(link => link?.from_device === row.id && link.kind === 'ssh' &&
    isId(link.id) && ALIAS.test(link.alias)) : [];
  return {
    row, node, routes, health, job: seenJob(current_job), flags: Array.isArray(flags) ? flags : [],
    // Checked again here, although the server already leaves it out.
    inventory: seen && canReadInventory(row) ? { data: {
      system: { family: seen.family, version: seen.os_version, architecture: seen.architecture },
      processor_memory: { ram_bytes: seen.ram_bytes, model: seen.cpu_model },
      accelerators: { gpus: seen.gpus },
      agents_models: Object.fromEntries((seen.agents || []).map(name => [name, true])),
    } } : null,
    links: relay ? routes.filter(link => link.to_device === null) : [],
  };
}

// Which device lets this one in, for a device that has no way out of its own network.
function joinRoutes(items) {
  for (const device of items) {
    const from = items.find(other => other.routes?.some(link => link.to_device === device.row.id));
    device.via = from ? { from, link: from.routes.find(link => link.to_device === device.row.id) } : null;
  }
}

const BLOCKED = {
  refused: ({ from, link }) => '「' + from.row.name + '」拒绝了这条接入。请在它上面重新允许别名 ' + link.alias,
  unreachable: ({ from, link }) => '「' + from.row.name + '」的 SSH 连不上它。请检查它是否开机，以及在「' + from.row.name + '」上能否免密运行 ssh ' + link.alias + ' mantle --help',
};

function routeLabel(device) {
  const { row, node } = device;
  if (row.shared_by || !Array.isArray(node?.path)) return UNAVAILABLE;
  if (!node.path.length) return device.via ? '经「' + device.via.from.row.name + '」接入，未连通' : '不可达';
  if (node.online !== true || node.path.at(-1) !== row.id || !node.path.every(isId)) return UNAVAILABLE;
  return node.path.length === 1 ? '直连' : device.via ? '经「' + device.via.from.row.name + '」接入' : '经中继';
}

function inventoryFields(inventory) {
  const data = inventory?.data;
  const category = key => data?.[key];
  const system = category('system');
  const processor = category('processor_memory');
  const accelerators = category('accelerators')?.gpus;
  const agents = category('agents_models');
  const family = nonempty(system?.family);
  const os = [OS_NAMES.get(family) || family, nonempty(system?.version), nonempty(system?.architecture)]
    .filter(Boolean).join(' ');
  const ram = hasSize(processor?.ram_bytes)
    ? (processor.ram_bytes / 2 ** 30).toLocaleString('zh-CN', { maximumFractionDigits: 1 }) + ' GiB 内存'
    : '';
  const gpu = Array.isArray(accelerators) ? accelerators
    .filter(item => nonempty(item?.model))
    .map(item => item.model + (hasSize(item.vram_gb) ? ' · ' + item.vram_gb + ' GB' : '')) : [];
  const tags = [['claude', 'Claude Code'], ['codex', 'Codex'], ['ollama', 'Ollama']]
    .filter(([id]) => agents?.[id] === true).map(([, label]) => label);
  const grouped = new Map();
  for (const name of gpu) grouped.set(name, (grouped.get(name) || 0) + 1);
  const models = [...grouped].map(([name, count]) => count > 1 ? count + ' × ' + name : name);
  const hw = [...models, ram, nonempty(processor?.model)].filter(Boolean).join(' · ');
  // The card says what one would say aloud; model strings, kernels and processors are in its details.
  const cards = [...new Set(accelerators?.filter?.(item => nonempty(item?.model)).map(item => item.model) || [])]
    .map(model => ({ name: shortGpu(model), n: accelerators.filter(item => item.model === model).length,
      gb: Math.round(accelerators.find(item => item.model === model).vram_gb || 0), minor: /radeon\(tm\)|radeon graphics|\b(uhd|iris|hd) graphics/i.test(model) }));
  const main = cards.some(card => !card.minor) ? cards.filter(card => !card.minor) : cards;
  const gpus = main.map(card => ({ label: (card.n > 1 ? card.n + ' × ' : '') + card.name, memory: card.gb ? card.gb + ' GB 显存' + (card.n > 1 ? '/张' : '') : '' }));
  const plain = [hasSize(processor?.ram_bytes) ? Math.round(processor.ram_bytes / 2 ** 30) + ' GB 内存' : '',
    family === 'windows' ? ['Windows', /^\d+/.exec(system.version || '')?.[0]].filter(Boolean).join(' ') : OS_NAMES.get(family) || family].filter(Boolean).join(' · ');
  return { tags, gpus, plain, full: [os, hw].filter(Boolean).join(' · ') };
}
const shortGpu = model => model.replace(/\((r|tm)\)/gi, '').replace(/^(NVIDIA|AMD|Intel)\s+/i, '').replace(/^GeForce\s+/i, '').replace(/\s+(Laptop )?GPU$/i, (_, laptop) => laptop ? ' 笔记本' : '').trim();

function bindGpu(root, shell, active) {
  const panels = root.querySelectorAll?.('[data-account-gpu]') || [];
  for (const panel of panels) {
    const paint = () => {
      panel.replaceChildren();
      if (!active()) return;
      const samples = shell.gpuDisplay?.().groups.get(panel.dataset.accountGpu);
      if (!samples?.length) return;
      const bars = document.createElement('div');
      bars.className = 'v5gpu';
      bars.setAttribute('aria-label', 'GPU 占用');
      for (const sample of samples) {
        const bar = document.createElement('span'), fill = document.createElement('i');
        bar.title = 'GPU ' + sample.index + ' · ' + sample.util + '%';
        fill.style.height = Math.max(5, sample.util) + '%';
        if (sample.util > 60) fill.className = 'busy';
        bar.append(fill);
        bars.append(bar);
      }
      const count = document.createElement('small');
      count.className = 'muted';
      count.textContent = samples.filter(item => item.state !== 'free').length + '/' + samples.length + ' 张在用';
      bars.append(count);
      panel.append(bars);
    };
    panel.addEventListener('mantle-gpu', paint);
    paint();
  }
  if (panels.length) shell.liveGpuBind?.();
}

function renderCard(device, { ic, esc, LIVE }) {
  const { row, inventory } = device;
  const { tags, gpus, plain, full } = inventoryFields(inventory);
  const online = row.status === 'online', unstable = device.health === 'unstable';
  const seen = typeof row.last_seen_at === 'string' ? Date.parse(row.last_seen_at) : NaN;
  const name = esc(row.name);
  const route = routeLabel(device);
  const family = inventory?.data?.system?.family;
  const icon = gpus.length ? 'bolt' : family === 'linux' ? 'db' : 'monitor';
  if (row.shared_by) tags.unshift(row.permissions?.['device.manage'] === true ? '共享 · 可管理' : '共享');
  if (device.flags.includes('cert_expiring')) {
    const days = Math.ceil((Date.parse(row.certificate_expires_at) - Date.now()) / 86400000);
    if (Number.isFinite(days)) tags.unshift(days > 0 ? '证书 ' + days + ' 天后到期' : '证书已到期');
  }
  // A heartbeat matters once it has stopped.
  const seenText = Number.isFinite(seen) && !online
    ? `<small class="dvseen" title="最后心跳 ${esc(dateTime.format(seen))}"> · 最后心跳 ${esc(relativeTime(seen))}</small>` : '';
  // Offline behind another device: say which end is missing, and offer what can be done about it.
  const via = !online && device.via, up = via && via.from.row.status === 'online';
  const never = via && via.link.status === 'pending' && !via.link.last_probe_at;
  const entry = !via ? '' : `<div class="dvvia">${ic('link2',13)}<span>${esc(never ? '已登记，还没有允许连接' : up ? !via.from.node?.relay ? '「' + via.from.row.name + '」现在不能中转：它需要装有 OpenSSH' :
      BLOCKED[via.link.blocked]?.(via) || '与「' + via.from.row.name + '」的通道断开，正在自动重连' : '经「' + via.from.row.name + '」接入，它离线了，上线后自动重连')}</span>
    ${up ? never ? `<button type="button" class="btn sm2" data-pair-relay="${via.link.id}">完成接入</button>` : `<button type="button" class="btn sm2" id="reconnect-${row.id}" data-reconnect="${row.id}">立即重连</button>` : ''}</div>`;
  return `<div class="v5dev dvcard ${online || unstable ? '' : 'off'}"><div class="v5dh"><span class="v5di dvh${online ? '' : ' off'}" style="--h:${LIVE.hue(row.id)}">${ic(icon,16)}</span><div class="v5dn"><b title="${name}">${name}</b><span class="v4st ${online ? 'on' : unstable ? 'weak' : ''}"><i></i>${online ? '在线' : unstable ? '连接不稳' : '离线'}${seenText}</span></div><button class="iconbtn sm" type="button" id="manage-${row.id}" data-manage-device="${row.id}" aria-haspopup="dialog" aria-label="管理 ${name}">${ic('gear',14)}</button></div>
    <div class="dvspec" title="${esc(full)}">${gpus.map(gpu => `<p><b>${esc(gpu.label)}</b>${gpu.memory ? `<span>${esc(gpu.memory)}</span>` : ''}</p>`).join('')}<small>${esc([plain || '还没有硬件信息', ['直连', UNAVAILABLE].includes(route) ? '' : route].filter(Boolean).join(' · '))}</small></div>${entry}
    ${online && !row.shared_by ? '<div data-account-gpu="' + row.id + '"></div>' : ''}
    ${device.job ? `<div class="dvjob" title="${esc(device.job.title)}">${ic('play',12)}<span>${JOBS[device.job.kind]} · ${esc(device.job.title)}</span></div>` : ''}
    ${tags.length ? `<div class="v5tags">${tags.map(tag => `<span class="pill2">${esc(tag)}</span>`).join('')}</div>` : ''}
    ${online && !row.shared_by ? `<div class="dvacts" role="group" aria-label="打开 ${name}"><button type="button" class="btn sm2" data-files-open="${row.id}" title="浏览文件">${ic('folder',14)}文件</button>${LIVE.remoteButtons?.(row.id, row.name, family) || ''}</div>` : ''}
    ${device.links.map(link => `<button type="button" class="link small" data-pair-relay="${link.id}">继续接入内网设备 · ${esc(link.alias)}</button>`).join('')}</div>`;
}

const skeletonCards = n => Array.from({ length: n }, () =>
  '<div class="v5dev dvskel" aria-hidden="true"><div class="v5dh"><span class="v5di"></span><div class="v5dn"><i></i><i></i></div></div><i></i><i></i><i></i></div>').join('');

export function installAccountDevices(shell) {
  const { S, SEC, LIVE, API, mgH, sgroup, srow, ic, esc } = shell;
  const prototype = SEC.account;
  const get = API?.get ? path => API.get(path) : browserGet;
  let sequence = 0;
  // 本次会话内的内存缓存（不落盘）：再次打开设置时先画上次的结果，后台刷新后替换。换账号即作废。
  let cache = null;
  const manage = (kind, label) => `<button type="button" class="btn sm2" id="manage-${kind}" data-manage-security="${kind}" aria-haspopup="dialog">${label}</button>`;
  // The drawer loads on the first use.
  let drawer = null;
  const openDrawer = async (kind, ...args) => {
    drawer ??= import('/studio/account-manage.js?v=__MANAGE_TAG__').then(module => {
      if (!document.querySelector('link[data-account-manage]')) {
        const css = Object.assign(document.createElement('link'), { rel: 'stylesheet', href: '/studio/account-manage.css?v=__MANAGE_CSS__' });
        css.dataset.accountManage = '';
        document.head.append(css);
      }
      return module.mountManage({ ...shell, names: id => cache?.items.find(device => device.row.id === id)?.row.name, active: () => LIVE.on && S.mg.s === 'account', refresh: () => { paintClosing(); reread(); } });
    });
    try { (await drawer)[kind](...args); }
    catch { drawer = null; shell.toast('没有加载出来，请重试'); }
  };
  let reread = () => {};
  const closing = () => LIVE.me?.delete_after ? `将在 ${new Date(LIVE.me.delete_after).toLocaleDateString('zh-CN')} 删除` : '7 天内可以撤销，之后不可恢复';
  const paintClosing = () => {
    const row = document.querySelector('[data-account-closing]');
    if (row) row.textContent = closing();
    const button = document.querySelector('#manage-delete');
    if (button) button.textContent = LIVE.me?.delete_after ? '撤销' : '删除';
  };
  SEC.account = () => {
    const revision = ++sequence;
    if (!LIVE.on) return prototype?.() || mgH('账号与设备', '正在读取账号…');
    const accountId = () => LIVE.uid ?? LIVE.me?.user_id;
    const owner = accountId(), workspace = S.mg.ws;
    queueMicrotask(async () => {
      const panel = document.querySelector(`#mgmt [data-account-devices="${revision}"]`);
      const devicePanel = panel?.nextElementSibling;
      const active = () => panel?.isConnected && devicePanel?.isConnected && revision === sequence &&
        LIVE.on && accountId() === owner && S.mg.s === 'account' && S.mg.ws === workspace;
      if (!active()) return;
      const passkeys = panel.querySelector('[data-account-passkeys]');
      const sessions = panel.querySelector('[data-account-sessions]');
      const total = devicePanel.querySelector('[data-account-device-count]');
      const cards = devicePanel.querySelector('[data-account-device-cards]');
      try {
        const identity = await verifyIdentity(get, owner);
        if (!active()) return;
        const [mfa, signedIn, devices] = await Promise.all([
          optional(get, '/v1/me/mfa'),
          optional(get, '/v1/me/sessions'),
          loadDevices(identity),
        ]);
        if (!active()) return;
        await verifyIdentity(get, identity);
        if (!active()) return;
        let currentLinks = [];
        const detach = bindPairing(devicePanel, {
          owner: identity, live: LIVE, active, refresh: shell.renderMgmt,
          getRelay: id => currentLinks.find(link => link.id === id), reread: () => void update(), devices: () => painted || [],
        });
        passkeys.textContent = Array.isArray(mfa?.passkeys) ? `${mfa.passkeys.length} 个通行密钥` + (mfa.totp_enabled ? ' · 验证器已启用' : '') : '无法读取通行密钥';
        sessions.textContent = Array.isArray(signedIn) ? `${signedIn.length} 个有效会话` : '无法读取会话';
        devicePanel.querySelector?.('[data-account-refreshing]')?.remove();
        let painted;
        function paint(items) {
          painted = items;
          currentLinks = items?.flatMap(device => device.routes) || [];
          if (items) joinRoutes(items);
          if (items) items = [...items].sort(deviceOrder);
          cache = items ? { owner: identity, items, passkeys: passkeys.textContent, sessions: sessions.textContent } : null;
          total.textContent = items ? `在线 ${items.filter(device => device.row.status === 'online').length} / ${items.length}` : '';
          const focused = cards.contains?.(document.activeElement) ? document.activeElement : null;
          cards.innerHTML = items?.length ? items.map(device => renderCard(device, shell)).join('') :
            (items ? `<div class="dvempty" role="status"><b>暂无可用设备。</b><span class="small muted">在电脑或 GPU 服务器上装好 Mantle 设备客户端，再点右上角「配对新设备」，把生成的命令拿到那台设备上运行。</span></div>`
              : `<p class="small" role="alert">设备加载失败，请重新打开设置。</p>`);
          if (focused) {
            for (const button of cards.querySelectorAll('button')) {
              if (button.id && button.id === focused.id ||
                  button.dataset.pairRelay && button.dataset.pairRelay === focused.dataset.pairRelay) button.focus({preventScroll:true});
            }
          }
          bindGpu(cards, shell, active);
          detach?.changed?.();
        }
        cards.onclick = event => {
          const again = event.target.closest('button[data-reconnect]');
          const behind = again && active() && painted?.find(device => device.row.id === again.dataset.reconnect);
          if (behind?.via) return void openDrawer('reconnect', behind.via, again);
          const button = event.target.closest('button[data-manage-device]');
          const chosen = button && active() && painted?.find(device => device.row.id === button.dataset.manageDevice);
          if (chosen) void openDrawer('device', chosen, button);
        };
        panel.onclick = event => {
          const button = event.target.closest('button[data-manage-security]');
          if (button && active()) void openDrawer('security', button.dataset.manageSecurity, button);
        };
        reread = () => {
          void update();
          void Promise.all([optional(get, '/v1/me/mfa'), optional(get, '/v1/me/sessions')]).then(([mfaNow, sessionsNow]) => {
            if (!active()) return;
            if (Array.isArray(mfaNow?.passkeys)) passkeys.textContent = `${mfaNow.passkeys.length} 个通行密钥` + (mfaNow.totp_enabled ? ' · 验证器已启用' : '');
            if (Array.isArray(sessionsNow)) sessions.textContent = `${sessionsNow.length} 个有效会话`;
          }).catch(() => {});
        };
        paint(devices);
        // Changes arrive over the socket. The slow reread covers what it cannot tell: a device that
        // went silent, and shared devices going on or off line. Both are usually a 304.
        let timer, live = false, reading = false, missed = false;
        const schedule = () => { clearTimeout(timer); timer = setTimeout(update, live ? 120000 : 60000); };
        async function update() {
          if (!active()) return;
          if (reading) { missed = true; return; }
          if (document.visibilityState === 'visible') {
            reading = true;
            try {
              await verifyIdentity(get, identity);
              const rows = await loadDevices(identity);
              if (!active()) return;
              await verifyIdentity(get, identity);
              if (active() && (!rows || rows !== painted)) paint(rows);
            } catch {
              if (active()) {
                unwatch();
                document.removeEventListener?.('visibilitychange', shown);
                detach?.();
                devicePanel.querySelector('[data-pair-open]').disabled = true;
                paint(null);
                passkeys.textContent = sessions.textContent = '请刷新后重试';
              }
              return;
            } finally {
              reading = false;
            }
          } else missed = true;
          if (!active()) return;
          if (missed && document.visibilityState === 'visible') { missed = false; void update(); return; }
          schedule();
        }
        let unwatch = () => {};
        const shown = () => { if (missed && document.visibilityState === 'visible') { missed = false; void update(); } };
        SEC.detachPairing = () => {
          clearTimeout(timer);
          unwatch();
          document.removeEventListener?.('visibilitychange', shown);
          detach?.();
        };
        if (document.visibilityState) {
          document.addEventListener?.('visibilitychange', shown);
          unwatch = watchDevices({ active, changed: update, linked: on => { live = on; schedule(); } });
          schedule();
        }
      } catch (error) {
        if (!active()) return;
        passkeys.textContent = '无法读取通行密钥';
        sessions.textContent = '无法读取会话';
        total.textContent = '';
        cards.textContent = error?.status === 401 ? '请重新登录后查看设备。' : '设备加载失败，请重新打开设置。';
      }
    });
    const warm = cache?.owner === owner ? cache : null;
    const tile = (name, tone = '') => `<i class="chico ${tone}">${ic(name, 17)}</i>`;
    return mgH('账号与设备', '登录方式、已配对的设备和你的数据。') +
      `<div class="v4cols" data-account-devices="${revision}">` +
      sgroup('登录',
        srow(tile('key') + '密码', '', manage('password', '修改')) +
        srow(tile('shield') + '通行密钥与两步验证', `<span data-account-passkeys>${warm ? esc(warm.passkeys) : '正在读取…'}</span>`, manage('factors', '管理')) +
        srow(tile('monitor') + '已登录的会话', `<span data-account-sessions>${warm ? esc(warm.sessions) : '正在读取…'}</span>`, manage('sessions', '查看'))) +
      sgroup('数据',
        srow(tile('download') + '导出全部数据', '对话、记忆、资料库、集合', manage('export', '导出')) +
        srow(tile('x', 'bad') + '删除账号', `<span data-account-closing>${esc(closing())}</span>`, manage('delete', LIVE.me?.delete_after ? '撤销' : '删除'))) +
      `</div><section class="sgroup"><h3 style="display:flex;align-items:center;gap:8px">设备 <span class="small muted dvcount" style="font-weight:400" data-account-device-count>${warm ? `在线 ${warm.items.filter(d => d.row.status === 'online').length} / ${warm.items.length}` : ''}</span>${warm ? '<span class="small muted dvsync" data-account-refreshing>正在更新…</span>' : ''}<button type="button" class="link small" style="margin-left:auto" data-pair-open aria-expanded="false" aria-controls="account-pairing" disabled>${ic('plus',12)} 配对新设备</button></h3>
       <div id="account-pairing" data-pair-host hidden></div>
       <div class="v5devs" data-account-device-cards aria-live="polite">${warm ? warm.items.map(device => renderCard(device, shell)).join('')
         : `<p class="sr-only" role="status">正在读取设备…</p>${skeletonCards(3)}`}</div></section>`;
  };
}
