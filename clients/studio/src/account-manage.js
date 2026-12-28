// The side drawer of the account page: one device, or one way of signing in.
const stamp = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' });
const time = value => Number.isFinite(Date.parse(value)) ? stamp.format(Date.parse(value)) : '—';
const STATES = { running: '进行中', waiting: '等待中', paused: '已暂停', done: '完成', failed: '失败', cancelled: '已取消' };
const KINDS = { task: 'Bot 任务', experiment: '实验', transfer: '文件传输' };
const OPS = { 'files.read': '读取文件', 'files.write': '读写文件', shell: '运行命令', agent: '运行 Agent（Claude Code、Codex 等）' };
const ABILITIES = { 'files.read': '浏览和读取文件', 'files.v2': '浏览和读写文件', 'shell.exec': '运行命令', 'compute.job': '后台作业', 'scheduler.slurm': 'Slurm 集群', 'desktop.view': '有桌面环境',
  'relay.v1': '为内网设备中继', 'model.complete': '本地模型', 'gpu.worker': 'GPU 实验', 'paper.parse': '解析论文' };
const HEALTH = { ok: '可用', degraded: '部分可用', unavailable: '不可用' };
const PRESETS = { view: '只看状态', use: '可以运行任务', full: '完全使用' };
const GRANTS = { pending_confirmation: '等你确认', active: '有效', rejected: '已拒绝', revoking: '正在收回', revoked: '已收回', expired: '已到期' };
const PERMISSIONS = { 'device.view': '查看', 'files.read': '读文件', 'files.write': '写文件', exec: '运行命令', relay: '中继', 'device.manage': '管理' };
const NOTES = { software: '软件位置', environment: '环境用法', storage: '数据与磁盘', network: '网络', issue: '已知问题', other: '其他' };
const ADMIN = [['', '需要时问我'], ['allow', '以后都允许'], ['deny', '不允许']];
const SUDO = 'echo "$(id -un) ALL=(ALL:ALL) NOPASSWD: ALL" | sudo tee /etc/sudoers.d/mantle && sudo chmod 440 /etc/sudoers.d/mantle';
const TABS = [['info', '概览'], ['files', '文件'], ['able', '能力'], ['notes', '档案'], ['folders', '目录'], ['admin', '管理员'], ['share', '共享'], ['work', '活动']];

export const volume = bytes => bytes >= 2 ** 30 ? (bytes / 2 ** 30).toFixed(1) + ' GB' : bytes >= 2 ** 20 ? Math.round(bytes / 2 ** 20) + ' MB' : Math.max(1, Math.round(bytes / 1024)) + ' KB';
export const duration = (from, to) => {
  const sec = Math.round((Date.parse(to) - Date.parse(from)) / 1000);
  if (!(sec >= 0)) return '';
  if (sec < 60) return sec + ' 秒';
  if (sec < 3600) return Math.round(sec / 60) + ' 分钟';
  return (sec / 3600).toFixed(1).replace('.0', '') + ' 小时';
};
// Drawings only this drawer uses, in the same line style as the shared icons.
const LINES = {
  cpu: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M10 10h4v4h-4zM9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
  ram: '<path d="M3 7h18v9H3zM7 10v3M12 10v3M17 10v3M6 16v3M10 16v3M14 16v3M18 16v3"/>',
  gpu: '<rect x="2" y="6" width="20" height="11" rx="2"/><circle cx="8" cy="11.5" r="2.5"/><circle cx="16" cy="11.5" r="2.5"/><path d="M5 17v3M9 17v3"/>',
  disk: '<path d="M5 5h14l3 9v5H2v-5zM2 14h20M17 16.5h.01"/>',
  term: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="m7 9 3 3-3 3M13 15h4"/>',
};
const line = (name, size = 17) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${LINES[name]}</svg>`;
const ABILITY_ICON = [['files', 'folder'], ['shell', 'term'], ['compute', 'clock'], ['scheduler', 'layers'], ['desktop', 'monitor'], ['relay', 'link2'], ['model', 'brain'], ['gpu', 'gpu'], ['paper', 'doc2'], ['agent', 'chat'], ['client', 'refresh']];
const OS = { linux: 'Linux', windows: 'Windows', darwin: 'macOS' };
const gib = bytes => { const v = bytes / 2 ** 30; return v >= 1024 ? (v / 1024).toFixed(1) + ' TB' : Math.round(v) + ' GB' };
const span = ms => { const m = Math.max(Math.round(ms / 60000), 0); return m < 1 ? '' : m < 60 ? m + ' 分钟' : m < 1440 ? Math.round(m / 60) + ' 小时' : Math.round(m / 1440) + ' 天' };
// One disk is often mounted in several places; it is one bar, named after its shortest path.
function disksOf(mounts) {
  const found = new Map();
  for (const m of mounts || []) {
    if (!(m?.size_bytes > 2 ** 33) || /^\/dev\/loop/.test(m.device)) continue;
    const key = m.device + '|' + m.size_bytes, had = found.get(key);
    if (had) had.at.push(m.mount); else found.set(key, { ...m, at: [m.mount] });
  }
  return [...found.values()].map(d => ({ ...d, at: d.at.sort((a, b) => a.length - b.length) }));
}
const said = (error, table = {}) => error?.say || table[error?.status] || ({
  403: '没有权限，请刷新后重试。', 404: '已不存在，请刷新。', 409: '状态已经变化，请刷新后重试。',
  422: '填写的内容不符合要求。', 429: '操作太频繁，请稍后再试。', 503: '服务暂不可用，请稍后再试。',
})[error?.status] || (error?.offline ? '网络断开，请稍后再试。' : '没有成功，请重试。');
const b64 = buffer => btoa(Array.from(new Uint8Array(buffer), v => String.fromCharCode(v)).join(''))
  .replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '');

export function mountManage({ API, LIVE, stepUp, toast, esc, ic, active, refresh, bots, names = () => '' }) {
  let drawer = null;
  const input = (label, name, extra = '') => `<label class="amf">${label}<input class="field" name="${name}" ${extra}></label>`;
  const select = (label, name, options) => `<label class="amf">${label}<select class="field" name="${name}">${options.map(([v, t]) => `<option value="${esc(v)}">${esc(t)}</option>`).join('')}</select></label>`;
  const mark = key => { const icon = ABILITY_ICON.find(([start]) => key.startsWith(start))?.[1] || 'check2'; return `<i class="amico">${LINES[icon] ? line(icon, 16) : ic(icon, 16)}</i>` };
  const none = text => `<p class="small muted" style="margin:0">${text}</p>`;
  const list = (rows, empty) => rows.length ? `<ul>${rows.join('')}</ul>` : none(empty);

  function close() {
    if (!drawer) return;
    const { el, anchor } = drawer;
    drawer = null;
    el.remove();
    const back = anchor?.isConnected ? anchor : anchor?.id && document.getElementById(anchor.id);
    back?.focus?.({ preventScroll: true });
  }
  // Some requests need a fresh password. Ask once, then repeat the same request.
  async function confirmed(run) {
    try { return await run() }
    catch (error) {
      if (error?.code !== 'step_up_required') throw error;
      if (!await stepUp()) throw Object.assign(new Error('cancelled'), { cancelled: true });
      return run();
    }
  }
  function open(title, anchor, tabs, show) {
    drawer?.el.remove();
    const el = document.createElement('aside');
    el.className = 'amdr';
    el.setAttribute('role', 'dialog');
    el.setAttribute('aria-label', title);
    el.innerHTML = `<header><b>${esc(title)}</b><button type="button" class="iconbtn sm" data-am-close aria-label="关闭" style="margin-left:auto">${ic('x', 16)}</button></header>
      ${tabs ? `<div class="amtabs" role="tablist">${tabs.map(([key, name]) => `<button type="button" role="tab" data-am-tab="${key}">${name}</button>`).join('')}</div>` : ''}
      <p class="amerr" role="alert" style="padding:10px 14px 0"></p><div class="ambody"></div>`;
    document.querySelector('#mgmt .mgbox')?.append(el);
    const mine = drawer = { el, anchor, turn: 0 };
    const alive = () => drawer === mine && el.isConnected && active();
    const ui = {
      el, body: el.querySelector('.ambody'), alive, tab: tabs?.[0][0],
      say(text) { el.querySelector('.amerr').textContent = text },
      async load(key = ui.tab) {
        const turn = ++mine.turn;
        ui.tab = key;
        for (const b of el.querySelectorAll('[data-am-tab]')) b.setAttribute('aria-selected', String(b.dataset.amTab === key));
        ui.say('');
        ui.body.innerHTML = none('正在读取…');
        try {
          const html = await show(ui, key);
          if (alive() && turn === mine.turn) ui.body.innerHTML = html;
        } catch (error) {
          if (alive() && turn === mine.turn) { ui.body.innerHTML = ''; ui.say(said(error, { 403: '只有设备主人能查看。' })) }
        }
      },
      // One change at a time; the drawer says what went wrong and keeps what was typed.
      async act(run, table) {
        if (el.getAttribute('aria-busy') === 'true') return;
        el.setAttribute('aria-busy', 'true');
        ui.say('');
        try { return await confirmed(run) }
        catch (error) { if (alive() && !error?.cancelled) ui.say(said(error, table)) }
        finally { el.removeAttribute('aria-busy') }
      },
    };
    el.addEventListener('keydown', e => {
      if (e.key !== 'Escape') return;
      e.stopPropagation();
      close();
    });
    el.addEventListener('click', e => {
      if (e.target.closest('[data-am-close]')) return close();
      const tab = e.target.closest('[data-am-tab]');
      if (tab) void ui.load(tab.dataset.amTab);
    });
    el.querySelector('[data-am-close]').focus({ preventScroll: true });
    return ui;
  }
  const secretBox = (title, text, help) => `<div class="amcode"><h4>${title}</h4><code data-once>${esc(text)}</code><span class="small muted">${help}</span>
    <div><button type="button" class="btn sm2" data-copy>复制</button></div></div>`;
  async function copy(ui) {
    try { await navigator.clipboard.writeText(ui.el.querySelector('[data-once]').textContent); toast('已复制') }
    catch { ui.say('浏览器不允许复制，请手动选中。') }
  }

  // Asks the relay to open the channel again, and says why when it will not.
  async function reconnect({ link, from }, anchor) {
    if (anchor) anchor.disabled = true;
    try {
      const seen = await confirmed(() => API.post('/v1/devices/' + from.row.id + '/links/' + link.id + '/connect'));
      toast(seen.status === 'online' ? '已连接' : seen.status === 'pending' ? '通道已打开，设备几秒后上线' : `没有连上。请在「${from.row.name}」上检查能否免密运行 ssh ${link.alias}`);
      refresh();
    } catch (error) {
      if (!error?.cancelled) toast(error?.status === 403 && error.code !== 'step_up_required' ? `「${from.row.name}」上没有允许这条接入，请在那里运行 mantle device relay allow` : said(error));
    } finally { if (anchor?.isConnected) anchor.disabled = false }
  }

  function device(card, anchor) {
    const row = card.row, path = '/v1/devices/' + row.id, mine = !row.shared_by;
    const manages = mine || row.permissions?.['device.manage'] === true;
    let once = '', files = null, notes = [], writing = null;
    const entry = (link, title, up) => `<li><div>${esc(title)}<small>SSH 别名 ${esc(link.alias)} · ${link.status === 'online' ? '已连接' + (link.rtt_ms ? ' · ' + Math.round(link.rtt_ms) + ' ms' : '') : !link.to_device ? '还没有登记设备' : up ? '通道断开，会自动重连' : '中转设备离线'}</small></div>
      ${up && link.to_device && link.status !== 'online' ? `<button type="button" class="btn sm2" data-relink="${link.id}">立即重连</button>` : ''}<button type="button" class="btn sm2" data-unlink="${link.id}">移除</button></li>`;
    const ways = mine ? [...(card.via ? [card.via] : []), ...(card.routes || []).map(link => ({ link, from: card }))] : [];
    const entries = () => !ways.length ? '' : '<h4>内网接入</h4>' + list(ways.map(({ link, from }) =>
      entry(link, from === card ? '为 ' + (names(link.to_device) || '待登记的设备') + ' 中转' : '经 ' + from.row.name + ' 接入', from.row.status === 'online')), '');
    // The device itself answers for its client, so the rest of the page does not wait for it.
    let client = null, asking = 0;
    const FAILED = { crashed: '在这台设备上没能启动', not_connected: '装好后连不上服务器' };
    const clientRows = c => {
      const failed = c.failed && (c.failed.reason === 'needs' ? `${c.latest} 需要先在设备上装 ${c.failed.needs || '新的依赖'}，请手动更新一次` : `${c.failed.version || c.latest} ${FAILED[c.failed.reason]}，已退回 ${c.version}`);
      const text = { current: '已是最新', available: `可更新到 ${c.latest}`, waiting: `${c.latest || '新版'} 已装好，等手上的任务结束就换`, manual: `最新是 ${c.latest}。这一版还不会自己更新，请在设备上手动装一次`, offline: '设备不在线，连上后会自动检查' }[c.state];
      return `<li><div>${esc(c.version)}<small>${esc(text)}</small>${failed ? `<small class="bad">${esc(failed)}</small>` : ''}</div>${c.state === 'available' ? `<button type="button" class="btn sm2" data-client-now>${failed ? '再试一次' : '立即更新'}</button>` : ''}</li>` +
        (c.auto === null ? '' : `<li><div>自动更新<small>有新版就装，不打断正在跑的任务；装不好会退回原来的版本</small></div><label class="switch"><input type="checkbox" data-client-auto aria-label="自动更新" ${c.auto ? 'checked' : ''}><span></span></label></li>`);
    };
    const drawClient = html => { const box = ui.el.querySelector('[data-client]'); if (box) box.innerHTML = html };
    async function readClient(rounds = 0) {
      const turn = ++asking;
      if (!client) drawClient(`<li><div>${esc(row.client_version || '')}<small>正在问设备…</small></div></li>`);
      const seen = await API.get(path + '/client').catch(() => null);
      if (turn !== asking || !ui.alive() || ui.tab !== 'info') return;
      if (seen) client = seen;
      drawClient(client ? clientRows(client) : `<li><div>${esc(row.client_version || '')}<small>设备没有回答，稍后再看</small></div><button type="button" class="btn sm2" data-client-read>重试</button></li>`);
      // While it changes over the device is away for a few seconds.
      if (client && (client.state === 'waiting' || (rounds && client.state === 'offline'))) setTimeout(() => { if (turn === asking && ui.alive() && ui.tab === 'info') void readClient(Math.max(rounds - 1, 0)) }, 4000);
    }
    // The experiment SDK: one press gives this device access, another takes it back.
    let kit = null, kitTurn = 0;
    const NO_KIT = { 409: '设备不在线，或客户端还不支持，更新后再试。', 503: '设备没有接收，稍后再试。' };
    const kitRows = k => {
      const trouble = { refused: '访问已失效，请重新启用', unreachable: '这台设备直接连不上服务器，SDK 暂时用不了', missing: '客户端里的 SDK 没能启动，请更新客户端' }[k.problem];
      const reach = { offline: '设备不在线', old: '需要先更新客户端', silent: '设备没有回答' }[k.device];
      const text = k.on ? ['有效期到 ' + new Date(k.expires_at).toLocaleDateString('zh-CN'), k.last_used_at && '最近使用 ' + time(k.last_used_at), reach].filter(Boolean).join(' · ')
        : k.own ? '令牌是在设备上自己配置的' : reach ? reach + '，之后可以启用' : '启用后，这台设备上的 Agent 可以登记实验、提交 GPU 队列、读写实验记录';
      const again = k.device === 'ready' && k.problem === 'refused' && !k.own;
      return `<li><div>${k.on || k.own ? '已启用' : '未启用'}<small>${esc(text)}</small>${trouble ? `<small class="bad">${esc(trouble)}</small>` : ''}</div>
        ${k.device === 'silent' ? '<button type="button" class="btn sm2" data-kit-read>重试</button>' : ''}${again || (!k.on && !k.own && k.device === 'ready') ? `<button type="button" class="btn primary sm2" data-kit-on>${again ? '重新启用' : '启用实验 SDK'}</button>` : ''}${k.on ? '<button type="button" class="btn sm2" data-kit-off>停用</button>' : ''}</li>` +
        (k.on ? `<li><div>全部权限<small>${k.access === 'full' ? '这台设备上的 Agent 能用令牌支持的全部功能：资料库文档、任务、记忆、设备文件等。能登录这台设备同一账号的人也能用' : '现在只能读写实验。打开后还能读写资料库文档、任务、记忆和设备文件'}。账号安全和审批仍要你在浏览器里做</small></div><label class="switch"><input type="checkbox" data-kit-full aria-label="全部权限" ${k.access === 'full' ? 'checked' : ''} ${k.device === 'ready' ? '' : 'disabled'}><span></span></label></li>` : '');
    };
    const drawKit = html => { const box = ui.el.querySelector('[data-kit]'); if (box) box.innerHTML = html };
    async function readKit() {
      const turn = ++kitTurn;
      drawKit(kit ? kitRows(kit) : '<li><div>正在问设备…</div></li>');
      const seen = await API.get(path + '/sdk').catch(() => null);
      if (turn !== kitTurn || !ui.alive() || ui.tab !== 'info') return;
      kit = seen || kit;
      drawKit(kit ? kitRows(kit) : '<li><div>没有读到<small>稍后再看</small></div><button type="button" class="btn sm2" data-kit-read>重试</button></li>');
    }
    const views = {
      async files() {
        files ??= import('/studio/device-files.js?v=__FILES_TAG__').then(m => m.fileTab({ API, esc, volume, time, toast, row, ui }))
          .catch(error => { files = null; throw error });
        return (await files).view();
      },
      async info() {
        const seen = manages ? await API.get(path + '/inventory').catch(() => null) : null, d = seen?.data || {};
        const disks = disksOf(d.storage?.mounts), cpu = d.processor_memory || {}, gpus = d.accelerators?.gpus || [], sys = d.system || {};
        const nets = (d.network?.interfaces || []).flatMap(n => (n?.addresses || []).filter(a => /^\d+\./.test(a) && !/^(127|169\.254)\./.test(a))
          .map(address => ({ address, name: n.name || '', inner: /^(docker|br-|veth|virbr|cni|flannel|vEthernet)/.test(n.name) })));
        const outer = nets.filter(n => !n.inner), inner = nets.filter(n => n.inner);
        const chip = n => `<button type="button" class="amip" data-copy-text="${esc(n.address)}" title="${esc(n.name ? n.name + ' · ' : '')}点一下复制">${ic('globe', 13)}${esc(n.address)}</button>`;
        const tile = (icon, name, value, note = '') => value ? `<div class="amtile"><i>${icon}</i><div><small>${name}</small><b>${esc(value)}</b>${note ? `<span>${esc(note)}</span>` : ''}</div></div>` : '';
        const till = Date.parse(row.certificate_expires_at) - Date.now(), seenAgo = Date.now() - Date.parse(row.last_seen_at), online = row.status === 'online';
        const kinds = new Map();
        for (const g of gpus) { const key = g.model + '|' + (g.vram_gb || ''); kinds.set(key, { ...g, n: (kinds.get(key)?.n || 0) + 1 }) }
        const facts = `<div class="amtiles">
            ${tile(ic('monitor', 17), '系统', [OS[sys.family] || sys.family, sys.version].filter(Boolean).join(' '), [sys.hostname, sys.architecture].filter(Boolean).join(' · '))}
            ${tile(line('cpu'), '处理器', cpu.model, [cpu.cores && cpu.cores + ' 核', cpu.threads && cpu.threads + ' 线程'].filter(Boolean).join(' · '))}
            ${tile(line('ram'), '内存', cpu.ram_bytes && gib(cpu.ram_bytes))}
            ${[...kinds.values()].map(g => tile(line('gpu'), '显卡', (g.n > 1 ? g.n + ' × ' : '') + g.model, g.vram_gb ? g.vram_gb + ' GB 显存' + (g.n > 1 ? '/张' : '') : '')).join('')}
          </div>` +
          (disks.length ? `<section class="amsec"><h4>${line('disk', 15)}磁盘</h4>${disks.map(m => {
            const used = Math.round((1 - m.free_bytes / m.size_bytes) * 100);
            return `<div class="amdisk ${used >= 95 ? 'hot' : used >= 85 ? 'warn' : ''}"><b title="${esc(m.at.join('\n'))}">${esc(m.at[0])}${m.at.length > 1 ? `<small>等 ${m.at.length} 处</small>` : ''}</b><span>可用 ${gib(m.free_bytes)} / ${gib(m.size_bytes)}</span>
              <i role="img" aria-label="已用 ${used}%" style="--v:${used}%"></i><em>${used}%</em></div>`;
          }).join('')}</section>` : '') +
          (nets.length ? `<section class="amsec"><h4>${ic('globe', 15)}网络地址</h4><div class="amips">${outer.map(chip).join('')}${inner.length ? `<details><summary>${inner.length} 个容器网络</summary><div class="amips">${inner.map(chip).join('')}</div></details>` : ''}</div></section>` : '') +
          `<section class="amsec"><h4>${ic('clock', 15)}连接</h4><div class="amline">
            ${row.last_seen_at ? `<div title="${time(row.last_seen_at)}"><i class="amdot ${online ? 'on' : ''}"></i><small>最后心跳</small><b>${span(seenAgo) ? span(seenAgo) + '前' : '刚刚'}</b></div>` : ''}
            ${till > 0 ? `<div title="${time(row.certificate_expires_at)} 到期，在线时自动续期"><i class="amring ${till < 7 * 864e5 ? 'warn' : ''}" style="--v:${Math.min(Math.round(till / 864e5 / 90 * 100), 100)}%"></i><small>证书 · 自动续期</small><b>还剩 ${span(till) || '不到 1 分钟'}</b></div>`
              : row.certificate_expires_at ? `<div title="${time(row.certificate_expires_at)}"><i class="amring warn" style="--v:0%"></i><small>证书</small><b>已过期</b></div>` : ''}
            ${row.enrolled_at ? `<div title="${time(row.enrolled_at)}">${ic('cal', 16)}<small>登记</small><b>${new Date(row.enrolled_at).toLocaleDateString('zh-CN')}</b></div>` : ''}
            ${!mine && row.client_version ? `<div>${ic('refresh', 16)}<small>客户端</small><b>${esc(row.client_version)}</b></div>` : ''}</div>
            <button type="button" class="amid" data-copy-text="${esc(row.id)}" title="复制设备 ID">${ic('key', 14)}<span>设备 ID</span><code>${esc(row.id)}</code>${ic('copy', 14)}</button></section>`;
        if (mine) setTimeout(() => { void readClient(); void readKit() });
        return (manages ? `<form data-rename class="amname">${input('名称', 'name', `required maxlength="100" value="${esc(row.name)}"`)}
            ${input('标签（用逗号分开）', 'labels', `maxlength="600" value="${esc((row.labels || []).join('，'))}" placeholder="例如：实验室，常开"`)}
            <button class="btn primary sm2">保存</button></form>` : '') + facts +
          (mine ? '<h4>客户端</h4><ul data-client></ul><h4>实验 SDK</h4><ul data-kit></ul>' : '') + entries() +
          (mine ? `<div class="amdanger"><div><h4>解除配对</h4><span class="small muted">设备会断开并失去访问权限，之后需要重新配对。</span></div><button type="button" class="btn sm2 danger" data-unpair>解除配对</button></div>` : '');
      },
      async able() {
        const ads = await API.get(path + '/capabilities');
        const agents = mine ? await API.get(path + '/agents').catch(() => null) : null;
        return '<h4>设备开放的能力</h4>' + list(ads.map(a => `<li>${mark(a.capability)}<div>${esc(ABILITIES[a.capability] || a.capability)}<small>${esc(a.capability)} · 更新于 ${time(a.updated_at)}</small></div>
            <span class="amst ${a.health === 'ok' ? 'running' : 'failed'}">${HEALTH[a.health] || '未知'}</span></li>`), '设备没有声明能力。客户端更新后会自动出现。') +
          (agents ? '<h4>这台设备上的 Agent</h4>' + list(agents.items.map(a => `<li><i class="amico">${line('term', 16)}</i><div>${esc(({ claude: 'Claude Code', codex: 'Codex' })[a.adapter] || a.adapter)}<small>${esc(a.version || '版本未知')}</small></div>
            <span class="amst ${a.available && a.auth_status !== 'needs_login' ? 'running' : 'failed'}">${!a.available ? '不可用' : a.auth_status === 'needs_login' ? '需要在设备上登录' : '可用'}</span></li>`), '这台设备上没有检测到 Claude Code、Codex 等 Agent。') : '') +
          none('能力由设备上的客户端决定，在设备端修改。');
      },
      async notes() {
        notes = await API.get(path + '/notes');
        const now = Date.now(), one = n => {
          const old = now - Date.parse(n.checked_at) > 30 * 864e5;
          return `<article class="amnote" data-note="${n.id}"><header><b>${esc(n.title)}</b><span class="amst">${NOTES[n.kind] || '其他'}</span></header>
            <p>${esc(n.text)}</p><footer><small class="muted">${n.confirmed ? n.author ? esc(n.author) + ' 记录，你已确认' : '你写的' : esc(n.author || 'Bot') + ' 记录'} · ${time(n.checked_at)}${old ? ' · <span class="old">可能过期</span>' : ''}</small>
            ${n.confirmed && !old ? '' : `<button type="button" class="btn sm2" data-note-ok title="所有 Bot 开始工作时都会直接看到">${n.confirmed ? '仍然有效' : '确认'}</button>`}<button type="button" class="btn sm2" data-note-edit>修改</button><button type="button" class="btn sm2" data-note-drop aria-label="删除 ${esc(n.title)}">删除</button></footer></article>`;
        };
        const w = writing || {};
        return none('Bot 查到的安装路径、环境用法和已知问题记在这里，其他 Bot 使用这台设备前会先读。你确认过的内容，Bot 开始工作时直接看到，也不能改。') +
          (notes.length ? notes.map(one).join('') : none('还没有记录。可以让一个 Bot 检查这台设备并写进档案，也可以自己写。')) +
          `<form data-write-note><h4>${w.id ? '修改' : '添加'}</h4><div class="amrow">${input('标题', 'title', `required maxlength="120" value="${esc(w.title || '')}" placeholder="例如：conda 环境"`)}${select('类型', 'kind', Object.entries(NOTES))}</div>
            <label class="amf">内容<textarea class="field" name="text" rows="5" required maxlength="4000" placeholder="不要写密码、令牌或密钥">${esc(w.text || '')}</textarea></label>
            <div class="amrow"><button class="btn primary sm2">${w.id ? '保存并确认' : '添加'}</button>${w.id ? '<button type="button" class="btn sm2" data-note-cancel>取消</button>' : ''}</div></form>`;
      },
      async folders() {
        const grants = await API.get(path + '/folder-grants');
        const who = bots();
        return none('Bot 在这些目录里工作时不用每次问你。') +
          list(grants.map(g => `<li><i class="amico">${ic('folder', 16)}</i><div>${esc(g.root)}<small>${OPS[g.op_class] || esc(g.op_class)} · ${esc(g.bot_id ? who.find(b => b.id === g.bot_id)?.name || '已停用的 Bot' : '所有 Bot')}${g.uses_left ? ` · 还能用 ${g.uses_left} 次` : ''}</small></div>
            <button type="button" class="btn sm2" data-drop-folder="${g.id}">移除</button></li>`), '还没有允许的目录，Bot 每次访问都会先问你。') +
          (['files.read', 'files.write'].every(op => grants.some(g => !g.bot_id && !g.uses_left && g.op_class === op && /^(\/|[a-z]:\/?)$/i.test(g.root))) ? '' :
            `<div class="amrow"><button type="button" class="btn sm2" data-whole-disk>允许所有 Bot 读写整个文件系统</button></div>`) +
          `<form data-add-folder><h4>添加目录</h4>${input('目录的完整路径', 'root', 'required maxlength="1024" placeholder="/home/me/project 或 D:\\work"')}
            <div class="amrow">${select('允许做什么', 'op', Object.entries(OPS))}${select('哪个 Bot', 'bot', [['', '所有 Bot'], ...who.map(b => [b.id, b.name])])}</div>
            <div><button class="btn primary sm2">添加</button></div></form>`;
      },
      // Which bots may be administrator here. It is kept in each bot's own permissions.
      async admin() {
        const [rows, info, seen] = await Promise.all([API.get('/v1/bots'), API.post(path + '/invoke', { op: 'system.info', args: {}, timeout_s: 20 }).catch(() => null),
          API.get(path + '/inventory').catch(() => null)]);
        const held = info?.data?.admin || seen?.data?.system?.admin;
        const say = { root: ['客户端以 root 身份运行', '所有 Bot 在这台设备上的命令都已经是管理员权限，这里关不掉。想由你来控制，请改用普通账号运行客户端。'],
          sudo: ['可以使用管理员权限', '选「需要时问我」的 Bot 用到时会弹出请求，你点了才执行。命令里自己写 sudo 不会生效。'],
          none: ['这台设备还没有开通', '在设备上用运行客户端的账号执行一次下面的命令，再回来点「重新检查」。它让这个账号不输密码就能用 sudo。'],
          unsupported: ['这种系统暂不支持', '目前只支持 Linux 设备。'] }[held] || ['还不知道能不能用', row.status === 'online' ? '请先在「概览」里更新客户端。' : '设备不在线，连上后再看。'];
        const right = b => (b.permission_mode?.rules || []).find(r => r.class === 'device.admin' && r.device === row.id && r.scope == null)?.decision.replace('ask', '') || '';
        const usable = rows.filter(b => right(b) || !(b.allowed_devices || []).length || b.allowed_devices.includes(row.id) || b.home_device === row.id)
          .sort((a, b) => !!right(b) - !!right(a) || a.name.localeCompare(b.name, 'zh-CN'));
        return `<h4>${say[0]}</h4>${none(say[1])}` +
          (held === 'none' ? `<div class="amcode"><code data-once>${esc(SUDO)}</code><div class="amrow"><button type="button" class="btn sm2" data-copy>复制命令</button><button type="button" class="btn sm2" data-admin-again>重新检查</button></div></div>` : '') +
          (held === 'root' || held === 'unsupported' ? '' : '<h4>哪些 Bot 可以用</h4>' + list(usable.map(b => `<li><i class="amico">${ic('user', 16)}</i><div>${esc(b.name)}</div>
            <select class="field" style="width:auto" data-admin-bot="${esc(b.id)}" aria-label="${esc(b.name)} 的管理员权限">${ADMIN.map(([v, t]) => `<option value="${v}" ${v === right(b) ? 'selected' : ''}>${t}</option>`).join('')}</select></li>`), '没有能使用这台设备的 Bot。') +
            none('允许后，这个 Bot 能以 root 身份运行任何命令，包括删除系统文件和重启服务。它读到的网页或文件里的恶意内容也可能误导它，所以只给需要的 Bot。「操作放权」不包含这一项。'));
      },
      async share() {
        const grants = await API.get(path + '/grants');
        const box = once; once = '';
        return box + list(grants.map(g => `<li><i class="amico">${ic('user', 16)}</i><div>${esc(g.grantee_name || '用户 ' + g.grantee_id.slice(0, 8))}<small>${esc(Object.keys(g.permissions).map(k => PERMISSIONS[k] || k).join('、'))}${g.ends_at ? ' · 到 ' + time(g.ends_at) : ''}</small></div>
            <span class="amst ${g.status === 'active' ? 'running' : ''}">${GRANTS[g.status] || ''}</span>
            ${g.status === 'pending_confirmation' ? `<button type="button" class="btn primary sm2" data-confirm-grant="${g.invitation_id}" data-who="${g.grantee_id}">同意</button><button type="button" class="btn sm2" data-reject-grant="${g.invitation_id}" data-who="${g.grantee_id}">拒绝</button>` : ''}
            ${g.status === 'active' ? `<button type="button" class="btn sm2" data-drop-grant="${g.id}">收回</button>` : ''}</li>`), '这台设备只有你能用。') +
          `<form data-invite><h4>邀请别人使用</h4><div class="amrow">${select('权限', 'preset', Object.entries(PRESETS))}${select('使用期限', 'days', [['', '不限'], ['1', '1 天'], ['7', '7 天'], ['30', '30 天']])}</div>
            <div><button class="btn primary sm2">生成邀请码</button></div></form>`;
      },
      async work() {
        const { items, connections } = await API.get(path + '/activity');
        return '<h4>最近的任务</h4>' + list(items.map(w => `<li><i class="amico">${ic(({ task: 'chat', experiment: 'flask', transfer: 'upload' })[w.kind] || 'clock', 16)}</i><div>${esc(w.title)}<small>${KINDS[w.kind]} · ${time(w.started_at)}${w.ended_at ? ' · 用时 ' + duration(w.started_at, w.ended_at) : ''}${w.error_code ? ' · ' + esc(w.error_code) : ''}</small></div>
            <span class="amst ${w.state}">${STATES[w.state]}</span></li>`), '还没有在这台设备上运行过任务。') +
          '<h4>连接记录</h4>' + list(connections.map(c => `<li><i class="amdot ${c.online ? 'on' : ''}"></i><div>${time(c.at)}</div><span class="amst ${c.online ? 'running' : ''}">${c.online ? '上线' : '离线'}</span></li>`), '还没有连接记录。');
      },
    };
    const ui = open(row.name, anchor, mine ? TABS : TABS.filter(([key]) => key === 'info' || key === 'able'), (_, key) => views[key]());
    ui.body.addEventListener('change', async e => {
      if (ui.tab === 'files') return void await (await files).change(e);
      if (e.target.matches('[data-admin-bot]')) {
        const bot = '/v1/bots/' + e.target.dataset.adminBot, decision = e.target.value;
        const done = await ui.act(async () => {
          const now = await API.get(bot), mode = now.permission_mode || { preset: 'ask_for_risky' };
          const rules = (mode.rules || []).filter(r => r.class !== 'device.admin' || r.device !== row.id || r.scope != null);
          if (decision) rules.push({ class: 'device.admin', device: row.id, decision });
          return API.patch(bot, { version: now.version, permission_mode: { ...mode, rules } });
        }, { 409: '这个 Bot 刚被改过，请再选一次。' });
        if (done) toast(decision === 'allow' ? '已允许' : decision ? '不再允许' : '用到时会先问你');
        if (ui.alive() && ui.tab === 'admin') void ui.load();
        return;
      }
      if (e.target.matches('[data-kit-full]')) {
        const full = e.target.checked;
        kitTurn++;
        e.target.disabled = true;
        const done = await ui.act(() => API.post(path + '/sdk', { access: full ? 'full' : 'experiments' }), NO_KIT);
        if (!ui.alive()) return;
        if (done) { kit = done; toast(full ? '已打开全部权限' : '已改回只用于实验') }
        return kit && drawKit(kitRows(kit));
      }
      if (!e.target.matches('[data-client-auto]')) return;
      const auto = e.target.checked;
      const done = await ui.act(() => API.patch(path + '/client', { auto }), { 409: '设备不在线，连上后再试。', 503: '设备没有回答，稍后再试。' });
      if (!ui.alive()) return;
      if (done) { client = done; toast(auto ? '已打开自动更新' : '已关闭自动更新') }
      drawClient(clientRows(client));
    });
    ui.body.addEventListener('submit', async e => {
      e.preventDefault();
      if (ui.tab === 'files') return void (await files).submit(e.target);
      const form = e.target, data = new FormData(form), text = name => String(data.get(name) || '').trim();
      if (form.matches('[data-rename]')) {
        const labels = [...new Set(text('labels').split(/[,，]/).map(v => v.trim()).filter(Boolean))];
        const done = await ui.act(async () => { Object.assign(row, await API.patch(path, { name: text('name'), labels })); return true });
        if (!done || !ui.alive()) return;
        ui.el.querySelector('header b').textContent = row.name;
        toast('已保存');
        refresh();
      } else if (form.matches('[data-write-note]')) {
        const note = { title: text('title'), kind: text('kind'), text: text('text') };
        const done = await ui.act(() => writing ? API.req('PUT', path + '/notes/' + writing.id, { ...note, version: writing.version }) : API.post(path + '/notes', note),
          { 409: writing ? '这条记录刚被改过，或标题重复。请重新打开后再改。' : '已有同名记录，或记录已满 100 条。', 422: '没有保存：不能包含密码、令牌或密钥，标题和内容也不能为空。' });
        if (done && ui.alive()) { writing = null; toast('已保存'); void ui.load() }
      } else if (form.matches('[data-add-folder]')) {
        const done = await ui.act(() => API.post(path + '/folder-grants', { root: text('root'), op_class: text('op'), bot_id: text('bot') || null }),
          { 422: '请填写目录的完整路径。' });
        if (done && ui.alive()) { toast('已添加'); void ui.load() }
      } else if (form.matches('[data-invite]')) {
        const days = Number(text('days'));
        const done = await ui.act(() => API.post(path + '/invitations', { permissions: text('preset'),
          access_ends_at: days ? new Date(Date.now() + days * 864e5).toISOString() : null }));
        if (!done || !ui.alive()) return;
        once = secretBox('邀请已生成', done.link || done.code, '只显示这一次，24 小时内有效。对方使用后，还要你在这里点「同意」。');
        void ui.load();
      }
    });
    ui.body.addEventListener('click', async e => {
      const b = e.target.closest('button');
      if (!b) return;
      if (ui.tab === 'files') { if (b.type === 'button') await (await files).click(b); return }
      const d = b.dataset, reload = done => { if (done !== undefined && ui.alive()) void ui.load() };
      if ('copy' in d) return copy(ui);
      if ('adminAgain' in d) return void ui.load();
      if (d.copyText) return void await navigator.clipboard.writeText(d.copyText).then(() => toast('已复制'), () => toast('复制失败，请手动选中'));
      const way = ways.find(w => w.link.id === (d.relink || d.unlink));
      if (way && d.relink) { b.disabled = true; await reconnect(way); if (b.isConnected) b.disabled = false; return }
      if (way) {
        if (!await uiAsk('移除这条内网接入？经它连接的设备会断开，再用时需要重新接入。', '移除', true)) return;
        if (await ui.act(async () => { await API.req('DELETE', '/v1/devices/' + way.from.row.id + '/links/' + way.link.id); return true },
          { 503: '中转设备没有确认断开，请稍后再试。' }) && ui.alive()) { ways.splice(ways.indexOf(way), 1); toast('已移除'); refresh(); void ui.load() }
        return;
      }
      const note = notes.find(n => n.id === b.closest('[data-note]')?.dataset.note);
      if ('noteCancel' in d || note && 'noteEdit' in d) {
        writing = note || null;
        await ui.load();
        const form = ui.el.querySelector('[data-write-note]');
        if (writing && form) { form.elements.kind.value = writing.kind; form.scrollIntoView({ block: 'nearest' }); form.elements.title.focus() }
        return;
      }
      if (note && 'noteOk' in d) {
        const { title, kind, text, version } = note;
        return reload(await ui.act(() => API.req('PUT', path + '/notes/' + note.id, { title, kind, text, version }), { 409: '这条记录刚被改过，请重新打开后再看。', 422: '这条内容像是带有密码或令牌，请先修改。' }));
      }
      if (note && 'noteDrop' in d) {
        if (!await uiAsk('删除「' + note.title + '」？', '删除', true)) return;
        if (writing?.id === note.id) writing = null;
        return reload(await ui.act(async () => { await API.req('DELETE', path + '/notes/' + note.id); return true }));
      }
      if ('clientRead' in d) return void readClient();
      if ('kitRead' in d) return void readKit();
      if ('kitOn' in d || 'kitOff' in d) {
        const on = 'kitOn' in d;
        kitTurn++;
        b.disabled = true; b.textContent = on ? '正在启用…' : '正在停用…';
        const done = await ui.act(() => on ? API.post(path + '/sdk', { access: kit?.access || 'experiments' }) : API.req('DELETE', path + '/sdk'), NO_KIT);
        if (!ui.alive()) return;
        if (done) { kit = done; toast(on ? '实验 SDK 已启用' : '实验 SDK 已停用') }
        return kit ? drawKit(kitRows(kit)) : void readKit();
      }
      if ('clientNow' in d) {
        asking++;
        b.disabled = true; b.textContent = '正在传…';
        const done = await ui.act(() => API.post(path + '/client/update'), { 409: '设备不在线，连上后再试。', 503: '设备没有回答，稍后再试。' });
        if (!ui.alive()) return;
        if (done) client = done;
        drawClient(clientRows(client));
        if (done) { if (done.state === 'available' && !done.failed) toast('设备没有接收这次更新'); void readClient(30) }
        return;
      }
      if ('wholeDisk' in d) {
        b.disabled = true;
        const done = await ui.act(async () => {
          const [reply, grants] = await Promise.all([API.post(path + '/invoke', { op: 'system.info', args: {}, timeout_s: 20 }), API.get(path + '/folder-grants')]);
          const roots = reply.data?.allowed || [], plain = p => p.replaceAll('\\', '/').replace(/(.)\/$/, '$1').toLowerCase();
          for (const root of roots) for (const op_class of ['files.read', 'files.write'])
            if (!grants.some(g => !g.bot_id && !g.uses_left && g.op_class === op_class && plain(g.root) === plain(root))) await API.post(path + '/folder-grants', { root, op_class, bot_id: null });
          return roots;
        }, { 409: '设备不在线，连上后再试。' });
        if (b.isConnected) b.disabled = false;
        if (done && ui.alive()) { toast(done.length ? '已允许：' + done.join('、') : '设备没有开放目录，在设备上运行 mantle device allow --all'); void ui.load() }
        return;
      }
      if (d.dropFolder) return reload(await ui.act(() => API.req('DELETE', path + '/folder-grants/' + d.dropFolder)));
      if (d.dropGrant) return reload(await ui.act(() => API.post('/v1/grants/' + d.dropGrant + '/revoke')));
      const invitation = d.confirmGrant || d.rejectGrant;
      if (invitation) return reload(await ui.act(() => API.post('/v1/invitations/' + invitation + '/confirm', { approve: !!d.confirmGrant, grantee_id: d.who })));
      if ('unpair' in d) {
        if (!await uiAsk(`解除「${row.name}」的配对？正在这台设备上运行的任务会中断。`, '解除配对', true)) return;
        if (await ui.act(async () => { await API.post(path + '/revoke'); return true }) && ui.alive()) { close(); toast('已解除配对'); refresh() }
      }
    });
    void ui.load();
  }

  // A wrong current password is also a 401, which the shared client would treat as signed out.
  async function changePassword(current, next) {
    const reply = await fetch('/v1/me/password', { method: 'POST', credentials: 'same-origin', cache: 'no-store', redirect: 'error',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-CSRF-Token': await API.session() }, body: JSON.stringify({ current, new: next }) });
    if (reply.ok) return true;
    const code = await reply.json().then(b => b.error?.code, () => '');
    throw Object.assign(new Error(code), { status: reply.status, code, say: code === 'unauthenticated' ? '当前密码不对。' : '' });
  }
  async function enroll(label) {
    const options = await API.post('/v1/me/passkeys/options');
    let made;
    try { made = await navigator.credentials.create({ publicKey: PublicKeyCredential.parseCreationOptionsFromJSON(options.public_key) }) }
    catch { throw Object.assign(new Error('passkey'), { say: '没有创建通行密钥：操作被取消，或这台设备不支持。' }) }
    return API.post('/v1/me/passkeys', { challenge_id: options.challenge_id, ...(label ? { label } : {}), credential: { id: made.id, rawId: b64(made.rawId), type: 'public-key',
      response: { clientDataJSON: b64(made.response.clientDataJSON), attestationObject: b64(made.response.attestationObject) } } });
  }
  const passkeys = () => typeof PublicKeyCredential === 'function' && typeof PublicKeyCredential.parseCreationOptionsFromJSON === 'function';
  const codesBox = codes => secretBox('恢复码', codes.join('\n'), '每个只能用一次，请存到安全的地方。关掉后不再显示。');

  function security(kind, anchor) {
    let once = '', seed = null;
    const views = {
      async password() {
        return `<form data-password>${input('当前密码', 'current', 'type="password" autocomplete="current-password" required')}
          ${input('新密码（至少 10 个字符）', 'next', 'type="password" autocomplete="new-password" minlength="10" required')}
          ${input('再输一次新密码', 'again', 'type="password" autocomplete="new-password" minlength="10" required')}
          <div><button class="btn primary sm2">修改密码</button></div></form>${none('修改后，其他设备上的登录会退出。')}`;
      },
      async factors() {
        const mfa = await API.get('/v1/me/mfa'), box = once;
        once = '';
        return box + '<h4>通行密钥</h4>' + list(mfa.passkeys.map(k => `<li><div>${esc(k.label || '通行密钥')}<small>添加于 ${time(k.created_at)}${k.last_used_at ? ' · 上次使用 ' + time(k.last_used_at) : ''}</small></div>
            <button type="button" class="btn sm2" data-drop-key="${k.id}">删除</button></li>`), '还没有通行密钥。用指纹、面容或安全密钥登录，不用输密码。') +
          (passkeys() ? `<form data-add-key><div class="amrow">${input('名称', 'label', 'maxlength="100" placeholder="例如：我的笔记本"')}<button class="btn primary sm2">添加通行密钥</button></div></form>` : none('当前浏览器不支持添加通行密钥。')) +
          '<h4>验证器 App</h4>' + (seed ? `<div class="amcode"><span class="small muted">在验证器 App 里手动输入这个密钥，或在手机上 <a class="link" href="${esc(seed.otpauth_uri)}">直接打开</a>。</span><code data-once>${esc(seed.secret)}</code><div><button type="button" class="btn sm2" data-copy>复制</button></div>
            <form data-totp><div class="amrow">${input('App 显示的 6 位数字', 'code', 'inputmode="numeric" pattern="[0-9]{6}" autocomplete="one-time-code" required')}<button class="btn primary sm2">确认</button></div></form></div>`
            : mfa.totp_enabled ? `<ul><li><div>已启用<small>登录时要输入 6 位数字</small></div><button type="button" class="btn sm2" data-drop-totp>停用</button></li></ul>`
              : `<div class="amrow">${none('登录时多输一次 6 位数字。')}<button type="button" class="btn sm2" data-add-totp>启用</button></div>`) +
          (mfa.totp_enabled || mfa.passkeys.length ? `<h4>恢复码</h4><div class="amrow">${none('手机丢了也能登录。重新生成后旧的作废。')}<button type="button" class="btn sm2" data-codes>重新生成</button></div>` : '');
      },
      async sessions() {
        const rows = await API.get('/v1/me/sessions');
        return list(rows.map(s => `<li><div>${esc(browser(s.user_agent))}<small>${s.client_ip_prefix ? esc(s.client_ip_prefix) + ' · ' : ''}最近使用 ${time(s.last_seen_at)}</small></div>
            ${s.current ? '<span class="amst running">当前</span>' : `<button type="button" class="btn sm2" data-drop-session="${s.id}">退出</button>`}</li>`), '没有有效会话。') +
          (rows.length > 1 ? '<div><button type="button" class="btn sm2 danger" data-drop-others>退出其他所有会话</button></div>' : '');
      },
      async export() {
        return none('打包成一个 zip：对话、记忆、资料库文件、Bot、科研、学习、日常数据和设置。不含密码、API 密钥和设备证书。') +
          '<div><button type="button" class="btn primary sm2" data-export>导出并下载</button></div>';
      },
      async delete() {
        LIVE.me = await API.get('/v1/me');
        return LIVE.me.delete_after
          ? `<p style="margin:0"><b>账号将在 ${time(LIVE.me.delete_after)} 删除。</b></p>${none('在那之前账号照常使用，随时可以撤销。')}<div><button type="button" class="btn primary sm2" data-keep>撤销删除</button></div>`
          : none('你的对话、记忆、文件、Bot、科研、学习和日常数据都会删除，设备会断开。提交后有 7 天可以撤销，之后无法恢复。') +
            '<div><button type="button" class="btn sm2" data-export>先导出一份数据</button></div>' +
            `<form data-delete>${input(`输入用户名 ${esc(LIVE.me.username)} 确认`, 'username', 'autocomplete="off" required')}<div><button class="btn sm2 danger">删除账号</button></div></form>`;
      },
    };
    const ui = open({ password: '修改密码', factors: '通行密钥与两步验证', sessions: '已登录的会话', export: '导出全部数据', delete: '删除账号' }[kind], anchor, null, () => views[kind]());
    const signedOn = reply => { if (reply?.csrf_token) LIVE.csrf = reply.csrf_token; if (reply?.recovery_codes?.length) once = codesBox(reply.recovery_codes); refresh(); void ui.load() };
    ui.body.addEventListener('submit', async e => {
      e.preventDefault();
      const form = e.target, get = name => String(new FormData(form).get(name) || '');
      if (form.matches('[data-password]')) {
        if (get('next') !== get('again')) return ui.say('两次输入的新密码不一样。');
        const done = await ui.act(() => changePassword(get('current'), get('next')), { 422: '新密码太常见，或和用户名、邮箱太像，请换一个。' });
        if (done && ui.alive()) { LIVE.csrf = null; close(); toast('密码已修改'); refresh() }
      } else if (form.matches('[data-add-key]')) {
        const reply = await ui.act(() => enroll(get('label').trim()));
        if (reply && ui.alive()) signedOn(reply);
      } else if (form.matches('[data-totp]')) {
        const reply = await ui.act(() => API.post('/v1/me/totp/confirm', { code: get('code') }), { 401: '数字不对，请等下一组再试。', 422: '数字不对，请等下一组再试。' });
        if (reply && ui.alive()) { seed = null; signedOn(reply) }
      } else if (form.matches('[data-delete]')) {
        const reply = await ui.act(async () => {
          try { return await API.post('/v1/me/delete', { username: get('username') }) }
          catch (error) {
            if (error.status === 409) error.say = error.details?.reason === 'group_owner' ? '你是某个群组唯一的群主，请先把群主交给别人。' : '你是唯一的管理员，请先让另一个人成为管理员。';
            throw error;
          }
        }, { 422: '用户名不对。' });
        if (reply && ui.alive()) { LIVE.me = { ...LIVE.me, delete_after: reply.delete_after }; refresh(); void ui.load() }
      }
    });
    ui.body.addEventListener('click', async e => {
      const b = e.target.closest('button');
      if (!b || b.form) return;
      const d = b.dataset, remove = async (path, ask, table) => {
        if (ask && !await uiAsk(ask, '确定', true)) return;
        if (await ui.act(async () => { await API.req('DELETE', path); return true }, table) && ui.alive()) { LIVE.csrf = null; refresh(); void ui.load() }
      };
      if ('copy' in d) return copy(ui);
      if (d.dropKey) return remove('/v1/me/passkeys/' + d.dropKey, '删除这个通行密钥？');
      if ('dropTotp' in d) return remove('/v1/me/totp', '停用验证器？之后登录只需要密码。');
      if (d.dropSession) return remove('/v1/me/sessions/' + d.dropSession);
      if ('dropOthers' in d) return remove('/v1/me/sessions?keep_current=true', '退出其他所有会话？');
      if ('export' in d) {
        // The check asks for the password when needed; the download itself is a plain link the browser saves to disk.
        const size = await ui.act(() => API.get('/v1/me/export/size'));
        if (!size || !ui.alive()) return;
        const link = Object.assign(document.createElement('a'), { href: '/v1/me/export', download: '' });
        document.body.append(link); link.click(); link.remove();
        return toast(size.files ? `开始下载：${size.files} 个文件，约 ${volume(size.bytes)}，另加全部记录` : '开始下载');
      }
      if ('keep' in d && await ui.act(async () => { await API.post('/v1/me/delete/cancel'); return true }) && ui.alive()) {
        LIVE.me = { ...LIVE.me, delete_after: null }; toast('已撤销，账号会保留'); refresh(); return void ui.load();
      }
      if ('addTotp' in d) { const made = await ui.act(() => API.post('/v1/me/totp')); if (made && ui.alive()) { seed = made; void ui.load() } }
      if ('codes' in d) { const made = await ui.act(() => API.post('/v1/me/recovery-codes')); if (made && ui.alive()) { once = codesBox(made.recovery_codes); void ui.load() } }
    });
    void ui.load();
  }
  return { device, security, close, reconnect };
}

export function browser(agent) {
  const text = String(agent || '');
  const name = /Edg\//.test(text) ? 'Edge' : /OPR\//.test(text) ? 'Opera' : /Firefox\//.test(text) ? 'Firefox' : /Chrome\//.test(text) ? 'Chrome' : /Safari\//.test(text) ? 'Safari' : '';
  const os = /iPhone|iPad/.test(text) ? 'iOS' : /Android/.test(text) ? 'Android' : /Windows/.test(text) ? 'Windows' : /Mac OS X/.test(text) ? 'macOS' : /Linux/.test(text) ? 'Linux' : '';
  return [name, os].filter(Boolean).join(' · ') || text.slice(0, 60) || '未知浏览器';
}
