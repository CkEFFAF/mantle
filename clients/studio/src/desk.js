/* 小墨 and its windows, the resource panel (m27 §4.5), new workspaces and the panels people make
 * themselves (m35 §4.1.2). Loaded after the first screen. */
import { movable, deskWindows, askWindow } from '/studio/desk-windows.js?v=__WINDOWS_TAG__';

export function mountDesk(host) {
  const { LIVE, S, WS, BOT, PN, PGROUP, PRESETS, MASCOT, API, G, SP, ic, esc, av, uiState, uiAuto, vModal, toast, load, save, render, renderTop, renderMain, renderMgmt,
    openPanel, apprCount, infoCount, pendCount, researchId, loadMessages, reloadWorkspaces, workspaceSave, workspaceIcons, syncPanels, gpu, send, asks, chatView } = host;

  // Accounts ----------------------------------------------------------------------------------
  let live = null, pulse = [], pulseAt = 0;
  const priceNames = new Map([['peak', '高峰'], ['off_peak', '低谷'], ['standard', '标准']]);
  const goWindows = [['rolling_5h', '5 小时窗口', '5h'], ['weekly', '本周', '周'], ['monthly', '本月', '月']];
  const current = () => live?.owner === LIVE.uid ? live : null;
  function zone() {
    const tz = LIVE.me?.time_zone || Intl.DateTimeFormat().resolvedOptions().timeZone;
    try { return new Intl.DateTimeFormat('zh-CN', { timeZone: tz }).resolvedOptions().timeZone } catch { return 'UTC' }
  }
  const time = (value, opts = { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) =>
    Number.isFinite(Date.parse(value)) ? new Intl.DateTimeFormat('zh-CN', { ...opts, timeZone: zone() }).format(new Date(value)) : '—';
  const hourNow = () => Number(new Intl.DateTimeFormat('en-GB', { hour: '2-digit', hourCycle: 'h23', timeZone: zone() }).format(new Date()));
  function left(value) {
    const m = Math.round((Date.parse(value) - Date.now()) / 60000), [day, hour, minute] = [Math.floor(m / 1440), Math.floor(m % 1440 / 60), m % 60];
    if (!(m > 0)) return '';
    return [day && day + ' 天', hour && hour + ' 小时', !day && minute && minute + ' 分钟'].filter(Boolean).join(' ');
  }
  function usageWindows(windows) {
    if (!Array.isArray(windows)) return [];
    return goWindows.map(([key, label, tag]) => {
      const items = windows.filter(w => w?.kind === key), w = items.length === 1 ? items[0] : null;
      if (!w || !Number.isFinite(Date.parse(w.observed_at)) || typeof w.percent_used !== 'string' || Number(w.percent_used) > 100 || !/^\d{1,5}(\.\d+)?$/.test(w.percent_used)) return { label, tag };
      return { label, tag, reset: w.resets_at, observed: w.observed_at, percent: Number(w.percent_used), warn: ['near', 'limited'].includes(w.status) };
    });
  }
  function readCards(rows) {
    if (!Array.isArray(rows)) throw new Error();
    const ds = [], oc = [], seen = new Set();
    for (const row of rows) {
      if (!['opencode_go', 'deepseek'].includes(row?.kind)) continue;
      if (!researchId(row.account_id) || seen.has(row.account_id) || typeof row.label !== 'string') throw new Error();
      seen.add(row.account_id);
      if (row.kind === 'opencode_go') { oc.push({ id: row.account_id, label: row.label, windows: usageWindows(row.windows) }); continue }
      const hours = Array.isArray(row.hours) && row.hours.length === 24 && row.hours.every(h => priceNames.has(h)) ? row.hours : [];
      const balances = (row.balances || []).filter(b => typeof b?.currency === 'string' && /^[a-z]{3}$/i.test(b.currency) && typeof b.total === 'string' && /^-?\d{1,18}(\.\d+)?$/.test(b.total))
        .map(b => ({ currency: b.currency.toUpperCase(), total: b.total, at: time(b.observed_at) }));
      ds.push({ id: row.account_id, label: row.label, hours, balances, period: row.period, next: row.next_switch_at, days: /^\d+(\.\d+)?$/.test(row.days_left) ? Math.round(+row.days_left) : null });
    }
    return { ds, oc };
  }
  const expired = value => value != null && !(Date.parse(value) > Date.now());
  const period = card => card && !expired(card.next) && priceNames.get(card.period) || '未更新';
  function strip(card, mini) {
    if (!card?.hours.length || expired(card.next)) return '';
    const now = hourNow();
    return `<span class="${mini ? 'strip-mini' : 'strip'}">${card.hours.map((band, h) => `<i class="${now === h ? 'now' : ''}" style="background:var(${band === 'peak' ? '--peak' : band === 'off_peak' ? '--off' : '--faint'})" title="${h}:00 · ${priceNames.get(band)}"></i>`).join('')}</span>`;
  }
  const money = b => `${b.currency === 'CNY' ? '¥' : b.currency === 'USD' ? '$' : ''}${b.total} ${b.currency}`;
  function priceCard(card) {
    const known = period(card) !== '未更新' && card.next, other = card.period === 'peak' ? '低谷' : '高峰';
    return `<section class="rsc" data-resource-card="ds"><h5>${esc(card.label)} <span class="pill ${card.period === 'peak' ? 'warn' : 'off'}">${period(card)}</span>${pinb('ds')}</h5>
      ${known ? `<div class="rbig"><b class="num">${esc(left(card.next))}</b><span class="muted">后切换为${other}（${esc(time(card.next, { hour: '2-digit', minute: '2-digit' }))}）</span></div>` : ''}
      ${strip(card)}${card.hours.length ? '<div class="row small muted"><span>0:00</span><span>橙色 = 高峰</span><span>24:00</span></div>' : ''}
      ${card.balances.map(b => `<div class="row" title="更新于 ${esc(b.at)}"><span class="muted">余额</span><span class="num">${money(b)}${card.days != null ? ` · 约 ${card.days} 天` : ''}</span></div>`).join('') || '<span class="small muted">暂无余额数据</span>'}</section>`;
  }
  function goCard(card) {
    const near = card.windows.some(w => w.warn && !expired(w.reset));
    return `<section class="rsc" data-resource-card="oc"><h5>${esc(card.label)}${near ? ' <span class="pill warn">接近上限</span>' : ''}${pinb('oc')}</h5>${card.windows.map(w => {
      const gone = w.percent == null || expired(w.reset);
      return `<div class="rwin${w.warn && !gone ? ' warn' : ''}"${w.observed ? ` title="更新于 ${esc(time(w.observed))}"` : ''}><div class="row"><span>${w.label}</span><span class="num${gone ? ' small muted' : ''}">${
        w.percent == null ? '暂无数据' : gone ? '已重置，等新数据' : `<b>${w.percent}%</b>${w.reset ? `<em>${esc(left(w.reset))}后重置</em>` : ''}`}</span></div><div class="bar ${w.warn && !gone ? 'warn' : ''}"><i style="width:${gone ? 0 : Math.min(100, w.percent)}%"></i></div></div>`;
    }).join('') || '<span class="small muted">暂无窗口数据</span>'}</section>`;
  }
  // Accounts without a quota of their own: what they cost and carried since the month began.
  function plainCard(a) {
    const u = a.usage, cost = Object.entries(u?.cost || {}).filter(([, v]) => +v > 0).map(([k, v]) => `${k === 'cny' ? '¥' : k === 'usd' ? '$' : ''}${(+v).toFixed(2)}${['cny', 'usd'].includes(k) ? '' : ' ' + k.toUpperCase()}`).join(' + ');
    return `<section class="rsc" data-resource-card="acc"><h5>${esc(a.label)}${a.status === 'ok' || a.status === 'unchecked' ? '' : ' <span class="pill warn">需要检查</span>'}</h5>
      <div class="rbig"><b class="num">${cost || (u ? big((u.input_tokens || 0) + (u.output_tokens || 0)) : '0')}</b><span class="muted">${cost ? '本月估算费用' : 'token · 本月'}</span></div>${u ? `<div class="row small muted"><span>${u.requests} 次请求${u.errors ? ` · ${u.errors} 次失败` : ''}</span></div>` : ''}</section>`;
  }
  const big = n => n >= 1e6 ? (n / 1e6).toFixed(1) + 'M' : n >= 1e3 ? (n / 1e3).toFixed(1) + 'k' : String(n);
  // What the panel shows and in which order is the user's own choice, kept in this browser.
  let choice = load('res.view', null), editing = false;
  if (!choice || typeof choice.off !== 'object' || !Array.isArray(choice.order)) choice = { off: {}, order: [] };
  // Coding agents on the devices and what is left of their plans (agent-quota-view.js).
  let quotas = null;
  void import('/studio/agent-quota-view.js?v=__QUOTA_TAG__').then(m => { quotas = m.mountQuotas({ LIVE, S, API, esc, pinb, paint }); usage() }, () => {});
  const gpuDevices = () => gpu.ready() ? [] : pulse.filter(d => d.load?.gpus?.length || d.gpu_models?.length);
  function entries() {
    const s = current() || { ds: [], oc: [], more: [] };
    const all = [...(quotas?.entries() || []), ...s.oc.map(c => ['acc:' + c.id, c.label, 'OpenCode Go · 订阅额度', () => goCard(c)]), ...s.ds.map(c => ['acc:' + c.id, c.label, 'DeepSeek · 余额与时段', () => priceCard(c)]),
      ...(s.more || []).map(a => ['acc:' + a.id, a.label, (ADAPTER[a.adapter] || a.adapter) + ' · 本月用量', () => plainCard(a)]),
      ...(gpu.ready() ? [['gpu', '项目 GPU', '当前科研项目', () => `<section class="rsc">${gpu.mini()}</section>`]] : gpuDevices().map(d => ['dev:' + d.id, d.name, gpuNames(d), () => gpuCard(d)]))]
      .map(([key, name, kind, draw]) => ({ key, name, kind, draw, gpu: !/^(acc|agent):/.test(key) }));
    const at = e => { const i = choice.order.indexOf(e.key); return i < 0 ? 1e3 : i };
    return all.map((e, i) => [e, i]).sort((a, b) => at(a[0]) - at(b[0]) || a[1] - b[1]).map(x => x[0]);
  }
  const ADAPTER = { anthropic: 'Anthropic', openai: 'OpenAI', openai_compat: '兼容接口' };
  function cards(kind) {
    const s = current(), mine = entries().filter(e => e.gpu === (kind === 'gpu')), shown = mine.filter(e => !choice.off[e.key]);
    if (kind === 'gpu') return shown.map(e => e.draw()).join('') || (mine.length ? '' : pulseAt && !pulseBusy ? `<p class="small muted rnone">${gpu.ready() ? '' : '没有带 GPU 的设备在线。'}</p>` : uiAuto('正在读取…', { compact: true }));
    if (s?.failed) return uiAuto('读取失败', { compact: true, icon: 'chart' });
    if (!s || s.loading && !s.read) return uiAuto('正在读取…', { compact: true });
    return shown.map(e => e.draw()).join('') || (mine.length ? '' : '<div class="row"><span class="small muted">暂无账户数据</span><button class="btn sm2" data-act="mOpen" data-s="models">接入账户</button></div>');
  }
  const chooser = () => `<p class="small muted">勾选要显示的内容，用箭头调整顺序。</p>${[[false, '额度与模型'], [true, 'GPU 设备']].map(([g, name]) => {
    const all = entries().filter(e => e.gpu === g);
    return `<section class="xm-sec"><h4>${name}</h4>${all.map((e, i) => `<div class="rpick"><label><input type="checkbox" data-res-show="${e.key}" ${choice.off[e.key] ? '' : 'checked'}><span><b>${esc(e.name)}</b><small>${esc(e.kind)}</small></span></label>
      <button class="iconbtn sm" data-res-up="${e.key}" ${i ? '' : 'disabled'} aria-label="上移 ${esc(e.name)}">${ic('up', 14)}</button></div>`).join('') || `<p class="small muted rnone">${g ? '没有发现带 GPU 的设备。' : '还没有接入模型账户。'}</p>`}${g ? '' : '<button class="link" data-act="mOpen" data-s="models" style="align-self:flex-start">接入或管理账户</button>'}</section>`;
  }).join('')}`;

  // GPU: the project's own feed knows who uses a card; without one, what the devices measured last.
  const busy = g => (g.util_pct ?? 0) >= 10 || (g.mem_used_mb ?? 0) > 1500;
  const cells = () => pulse.filter(d => !choice.off['dev:' + d.id]).flatMap(d => d.load?.gpus || []);
  const gpuSummary = () => { const all = gpu.ready() ? [] : cells(); return all.length ? `GPU 空闲 ${all.filter(g => !busy(g)).length}/${all.length}` : gpu.summary() };
  const gpuNames = d => { const names = d.load?.gpus?.map(g => g.name).filter(Boolean) || [], list = names.length ? names : d.gpu_models || []; return [...new Set(list)].map(n => { const k = list.filter(x => x === n).length; return n.replace(/^NVIDIA (GeForce )?/, '') + (k > 1 ? ' ×' + k : '') }).join('、') };
  const gib = mb => (mb / 1024).toFixed(mb < 10240 ? 1 : 0);
  const clockOf = at => new Date(at).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });
  const taken = d => (d.load_at ? clockOf(d.load_at) + ' 更新' : '') + (d.load_error ? '，之后没有读到新的' : '');
  const WHY = { no_folder: '这台设备还没有允许任何文件夹，旧版客户端因此不能读取显卡。在设备上运行 <code>mantle device allow /</code>，或把客户端更新到 0.3.0，然后点刷新。',
    refused: '设备拒绝了这次读取，请检查它允许的文件夹。', no_tool: '设备上没有找到 nvidia-smi。', slow: '设备没有及时回答，稍后会再试。',
    failed: 'nvidia-smi 没有给出读数，请在设备上运行一次看看。', unreachable: '连接中断，稍后会再试。' };
  const gpuWhy = d => d.health === 'offline' ? '设备离线' : d.pending ? '正在读取…' : WHY[d.load_error] || '还没有读数';
  function gpuCard(d) {
    const all = d.load?.gpus || [], title = `<h5>${LIVE.dev(d.id, d.name)}${all.length ? `<span class="pill ${all.every(busy) ? 'warn' : 'off'}">空闲 ${all.filter(g => !busy(g)).length}/${all.length}</span>` : ''}</h5>`;
    const line = g => `GPU ${g.index} · ${busy(g) ? '占用' : '空闲'} · ${Math.round(g.util_pct ?? 0)}%${g.mem_total_mb ? ` · ${gib(g.mem_used_mb || 0)} / ${gib(g.mem_total_mb)} GB` : ''}`;
    if (!all.length) return `<section class="rsc">${title}<span class="small muted">${esc(gpuNames(d))}</span><span class="small muted">${gpuWhy(d)}</span></section>`;
    const when = `<span class="small muted">${taken(d)}</span>`;
    if (all.length < 4) return `<section class="rsc">${title}${all.map(g => `<div class="rwin" title="${line(g)}"><div class="row"><span>${all.length > 1 ? 'GPU ' + g.index : esc(gpuNames(d))}</span><span class="num"><b>${Math.round(g.util_pct ?? 0)}%</b>${g.mem_total_mb ? `<em>显存 ${gib(g.mem_used_mb || 0)} / ${gib(g.mem_total_mb)} GB</em>` : ''}</span></div><div class="bar"><i style="width:${g.mem_total_mb ? Math.min(100, (g.mem_used_mb || 0) / g.mem_total_mb * 100) : g.util_pct ?? 0}%"></i></div></div>`).join('')}${when}</section>`;
    return `<section class="rsc">${title}<div class="gpus" style="--n:${Math.min(8, all.length)}">${all.map(g => `<span class="g-${busy(g) ? 'other' : 'free'}" title="${line(g)}" aria-label="${line(g)}"><b>${+g.index}</b><i style="--v:${Math.min(100, Math.max(g.util_pct ?? 0, g.mem_total_mb ? (g.mem_used_mb || 0) / g.mem_total_mb * 100 : 0))}%"></i></span>`).join('')}</div><span class="small muted">${esc(gpuNames(d))}</span>${when}</section>`;
  }
  const gpuNotes = () => pulse.filter(d => d.gpu_models?.length && !d.load?.gpus?.length).map(d => `<section><b style="overflow-wrap:anywhere">${esc(d.name)}</b> <span class="small muted">${esc(gpuNames(d))}</span><p class="small muted" style="margin:4px 0 0">${gpuWhy(d)}</p></section>`).join('');
  let pulseBusy = false, pulseSoon = null, pulseTries = 0;
  async function readPulse(force) {
    if (!(S.pins.gpu || document.querySelector('[data-resource-gpu],[data-live-gpu]')) || pulseBusy || !force && Date.now() - pulseAt < 15000) return;
    clearTimeout(pulseSoon); pulseBusy = true;
    if (force === true) { pulseTries = 0; if (pulseAt) { paint(); gpu.repaint() } }
    const reply = await API.get('/v1/devices/pulse' + (force === true ? '?fresh=true' : '')).catch(() => null);
    pulseBusy = false; pulseAt = Date.now();
    if (Array.isArray(reply?.items)) pulse = reply.items;
    // A slow device answers after the page has its reply; look again shortly.
    if (pulse.some(d => d.pending) && pulseTries++ < 8) pulseSoon = setTimeout(() => readPulse('again'), 3000); else { pulseTries = 0; pulseSoon = null }
    paint(); gpu.repaint();
  }

  // A pin without anything to say stays away from the bar; one that had readings stays and says when they stop.
  let gpuSeen = false;
  const filled = k => k === 'ag' ? quotas?.entries().length : k === 'gpu' ? gpuSeen ||= !!(gpu.ready() || cells().length) : current()?.[k]?.length;
  function pin(key) {
    const s = current();
    let label, content;
    if (key === 'ds') {
      const card = s?.ds.find(c => !expired(c.next)), now = period(card);
      label = 'DeepSeek · ' + (card?.label || '') + ' · ' + now;
      content = strip(card, true) + `<span class="small">${now}</span>`;
    } else if (key === 'oc') {
      // With several subscriptions the most used fresh 5-hour window speaks.
      const best = s?.oc.filter(c => c.windows[0]?.percent != null && !expired(c.windows[0].reset)).sort((a, b) => b.windows[0].percent - a.windows[0].percent)[0] || s?.oc[0];
      const show = best?.windows.map(w => ({ ...w, text: w.percent == null || expired(w.reset) ? '—' : w.percent + '%' })) || [];
      label = 'OpenCode Go · ' + (best?.label || '') + ' · ' + (show.map(w => w.label + ' ' + w.text).join('，') || '还没有额度数据');
      content = '<b class="small">Go</b>' + (show.length ? show.map(w => `<span class="q3${w.warn && w.text !== '—' ? ' warn' : ''}" style="--v:${w.text === '—' ? 0 : w.percent}%"><small>${w.tag}</small>${w.text}</span>`).join('') : '<span class="small muted">—</span>');
    } else if (key === 'ag') {
      [label, content] = quotas?.pin() || ['Agent 额度', '<b class="small">Agent</b><span class="small muted">—</span>'];
    } else { label = gpuSummary(); content = `<span class="small">${esc(label)}</span>` }
    return `<button class="chip rpin" data-win="${key}" aria-haspopup="dialog" aria-expanded="${windows.has(key)}" data-resource-pin="${key}" ${key === 'gpu' ? 'data-resource-gpu' : ''} title="${esc(label)}" aria-label="${esc(label)}">${content}</button>`;
  }
  const tidy = () => editing ? chooser() : `<section class="xm-sec"><h4>额度与模型</h4><div data-resource-list="acc">${cards('acc')}</div></section>
    <section class="xm-sec"><h4>GPU ${pinb('gpu')}</h4><div data-resource-gpu data-resource-devices>${cards('gpu')}</div><button class="link" data-gpu-open style="align-self:flex-start">GPU 详情</button></section>`;
  const body = () => `<div class="xm-win-b scroll" data-resource-body>${tidy()}</div>`;
  function paint(usage = false) {
    const bar = document.querySelector('#top .toppins'), had = bar?.contains(document.activeElement) && document.activeElement.dataset.resourcePin;
    if (bar) { bar.innerHTML = resources.pins(); if (had) bar.querySelector(`[data-resource-pin="${had}"]`)?.focus({ preventScroll: true }) }
    windows.all();
    const devices = document.querySelector('#xmWin [data-resource-devices]');
    if (devices) devices.innerHTML = cards('gpu');
    if (!usage) return;
    for (const list of document.querySelectorAll('#xmWin [data-resource-list],#phpage [data-resource-list]')) list.innerHTML = cards('acc');
    for (const button of document.querySelectorAll('[data-resource-refresh]')) button.disabled = !!current()?.loading;
  }
  // The other model accounts have no quota card; the server's own count says what they used.
  async function others(known) {
    try {
      const rest = (await API.get('/v1/providers')).filter(a => researchId(a?.id) && typeof a.label === 'string' && !known.some(k => k.id === a.id) && !['opencode_go', 'deepseek'].includes(a.adapter));
      if (!rest.length) return [];
      const now = new Date(), from = new Date(now.getFullYear(), now.getMonth(), 1);
      const used = await API.get('/v1/usage?' + new URLSearchParams({ group_by: 'provider', from: from.toISOString(), to: new Date(+now + 1000).toISOString() })).catch(() => null);
      return rest.map(a => ({ id: a.id, label: a.label, adapter: a.adapter, status: a.status, usage: used?.items?.find(u => u.key === a.id) }));
    } catch { return [] }
  }
  function usage(force = false) {
    if (!LIVE.on || document.visibilityState !== 'visible' || !(Object.values(S.pins).some(Boolean) || document.querySelector('[data-resource-body],#phpage [data-resource-list],[data-live-gpu],.fwin'))) return;
    void readPulse(force); quotas?.read(force);
    let s = current();
    if (!s) s = live = { owner: LIVE.uid, ds: [], oc: [], more: [], due: 0 };
    if (s.loading || !force && Date.now() < s.due) return;
    s.loading = true; clearTimeout(s.timer);
    if (force) paint(true);
    void API.get('/v1/usage/cards?' + new URLSearchParams({ tz: zone(), ...(force ? { fresh: 'true' } : {}) })).then(async rows => {
      const read = readCards(rows);
      if (s === current()) Object.assign(s, read, { failed: false }, { more: await others([...read.ds, ...read.oc]) });
    }).catch(() => { s.ds = []; s.oc = []; s.more = []; s.failed = true }).finally(() => {
      if (s !== current()) return;
      s.loading = false; s.read = true;
      paint(true);
      const now = Date.now(), ends = [...s.ds.map(c => c.next), ...s.oc.flatMap(c => c.windows.map(w => w.reset))].map(x => Date.parse(x)).filter(t => t > now);
      s.due = Math.min(now + 60000, ...ends);
      s.timer = setTimeout(() => { paint(true); usage() }, Math.max(100, s.due - now));
    });
  }
  const resources = { accounts: () => cards('acc'), badge: cid => quotas?.badge(cid) || '', cards: () => pulse.filter(d => d.load?.gpus?.length), pins: () => ['ag', 'ds', 'oc', 'gpu'].filter(k => S.pins[k] && filled(k)).map(pin).join(''), paint, usage, read: readPulse, notes: gpuNotes, busy: () => pulseBusy || pulseSoon && pulse.some(d => d.pending) };
  document.addEventListener('visibilitychange', () => usage('back'));
  const redo = () => { const b = document.querySelector('#xmWin [data-resource-body]'); if (b) b.innerHTML = tidy(); paint(true) };
  document.addEventListener('click', e => {
    if (e.target.closest('[data-resource-refresh]')) usage(true);
    if (e.target.closest('[data-res-edit]')) { editing = !editing; pet(); if (!editing) usage() }
    const up = e.target.closest('[data-res-up]')?.dataset.resUp;
    if (!up) return;
    const all = entries(), i = all.findIndex(x => x.key === up), above = all.findLastIndex((x, n) => n < i && x.gpu === all[i].gpu);
    if (above >= 0) { all.splice(above, 0, ...all.splice(i, 1)); choice.order = all.map(x => x.key); save('res.view', choice); redo(); document.querySelector(`#xmWin [data-res-up="${up}"]`)?.focus() }
  });
  document.addEventListener('change', e => {
    const key = e.target.dataset?.resShow;
    if (!key) return;
    if (e.target.checked) delete choice.off[key]; else choice.off[key] = 1;
    save('res.view', choice); paint(true); gpu.repaint();
  });

  // Windows of the top bar (desk-windows.js): each shows only what its button stands for.
  const tools = k => () => `<button type="button" class="iconbtn" data-resource-refresh aria-label="刷新" title="刷新">${ic('refresh', 15)}</button>${pinb(k)}`;
  const accounts = kind => {
    const s = current(), all = s?.[kind] || [], shown = all.filter(c => !choice.off['acc:' + c.id]), seen = (shown.length ? shown : all);
    if (s?.failed) return uiState('error', '额度没有读到，点刷新再试', { icon: 'chart' });
    return (seen.map(kind === 'oc' ? goCard : priceCard).join('') || (s?.read ? uiState('empty', '还没有接入账户', { icon: 'chart' }) : uiAuto('正在读取…', { compact: true }))) +
      '<button type="button" class="link small" data-act="mOpen" data-s="models" style="align-self:flex-start">管理账户</button>';
  };
  const pendItem = p => `<div class="item"><div class="top2">${av(p.by, 1)}<span class="kind ${p.kind}">${p.k}</span><span class="small muted">${esc(BOT[p.by]?.n || '群聊')} · ${esc(WS[p.ws]?.name || '工作面')}</span></div>
    <b>${esc(p.title)}</b><span style="line-height:1.6">${esc(p.body)}</span>${p.meta ? `<span class="small muted">${esc(p.meta)}</span>` : ''}${acts(p)}</div>`;
  const taskItem = k => `<div class="item" style="gap:6px"><div class="top2">${av(k.by, 1)}<b style="flex:1">${esc(k.title)}</b><span class="tag ${k.ws === 'research' ? 'r' : k.ws === 'learning' ? 'l' : 'd'}">${esc(WS[k.ws]?.name || '工作面')}</span></div>
    <span class="small" style="color:var(${k.wait ? '--warn' : '--muted'})">${esc(k.st)}</span>${k.p ? `<div class="bar"><i style="width:${k.p}%"></i></div>` : ''}</div>`;
  const quick = askWindow({ S, WS, BOT, LIVE, API, ic, esc, av, load, save, uiState, loadMessages, chatView, say: send, asks });
  const windows = deskWindows({ ic, esc, load, save }, {
    ag: { title: () => 'Agent 额度', tools: tools('ag'), body: () => quotas?.detail() || uiAuto('正在读取…', { compact: true }) },
    oc: { title: () => 'OpenCode Go 额度', tools: tools('oc'), body: () => accounts('oc') },
    ds: { title: () => 'DeepSeek', tools: tools('ds'), body: () => accounts('ds') },
    gpu: { title: () => 'GPU', tools: tools('gpu'),
      body: () => `<div data-resource-gpu>${cards('gpu')}</div>${gpu.ready() ? '' : '<button type="button" class="link small" data-gpu-open style="align-self:flex-start">在面板里看详情</button>'}`, ready() { gpu.bind(); void readPulse() } },
    pending: { title: () => '待处理', body: () => S.pending.map(pendItem).join('') || uiState('empty', '没有要处理的事', { icon: 'check2', art: 'list', hint: 'Bot 要花钱、改数据或停实验之前，会先在这里问你。' }) },
    tasks: { title: () => '进行中', body: () => S.tasks.map(taskItem).join('') || uiState('empty', '没有进行中的任务', { icon: 'clock', art: 'time' }) },
    ask: quick.view,
  });
  quick.bind(windows);
  function openWindow(b) {
    const key = b.dataset.win;
    if (key === 'ask' && !windows.has(key)) quick.start();
    if (b.closest?.('#xm')) S.xmWin = null;   // One window beside the pet at a time.
    windows.toggle(key, b);
    if (['ag', 'oc', 'ds', 'gpu'].includes(key) && windows.has(key)) usage();
    if (key === 'ask') pet();
  }

  // 小墨 --------------------------------------------------------------------------------------
  const BUBS = [['ask', '问一句', 'chat'], ['res', '资源', 'gauge'], ['focus', '专注', 'focus'], ['appr', '审批', 'check'], ['note', '通知', 'bell'], ['more', '更多', 'plus']];
  const box = document.getElementById('xm'), win = document.getElementById('xmWin');
  let spot = load('pet.spot', null), dragged = false;   // The pet's centre as shares of the window.
  if (!(spot?.x >= 0 && spot.x <= 1 && spot.y >= 0 && spot.y <= 1)) spot = null;
  const roomy = () => innerWidth > 760;
  // The pet's own window opens beside it and can be dragged away; another one starts beside it again.
  let shown = null, away = null;
  const putWin = movable(win, '.xm-win-h', at => { away = at });
  function place() {
    const free = spot && roomy();
    box.classList.toggle('free', !!free);
    if (S.xmWin !== shown) { shown = S.xmWin; away = null }
    if (away && roomy() && !win.hidden) putWin(...away);
    if (!free) { box.style.left = box.style.top = ''; if (!away) win.style.cssText = ''; return }
    const x = Math.max(44, Math.min(innerWidth - 44, spot.x * innerWidth)), y = Math.max(110, Math.min(innerHeight - 60, spot.y * innerHeight));
    box.style.left = x - 38 + 'px'; box.style.top = y - 55 + 'px';
    if (win.hidden || away) return;
    const w = win.offsetWidth, h = win.offsetHeight, gap = 224;
    const at = x > innerWidth / 2 ? x - gap - w : x + gap;
    win.style.cssText = `right:auto;bottom:auto;left:${Math.max(8, Math.min(innerWidth - w - 8, at))}px;top:${Math.max(60, Math.min(innerHeight - h - 12, y - h / 2))}px`;
  }
  // The bubbles open towards the middle of the window, wherever the pet sits.
  function fan() {
    const r = box.getBoundingClientRect(), x = r.left + 38, y = r.top + 58, R = 172;
    let mid = 135;
    if (spot && roomy()) mid = Math.atan2(y - innerHeight / 2, innerWidth / 2 - x) * 180 / Math.PI;
    return BUBS.map((_, i) => { const a = (mid + (i - 2.5) * -22) * Math.PI / 180; return [38 + R * Math.cos(a), 58 - R * Math.sin(a)] });
  }
  box.addEventListener('pointerdown', e => {
    const face = e.target.closest('.xm-face');
    if (!face || e.button || !roomy()) return;
    const r = box.getBoundingClientRect(), from = { x: e.clientX, y: e.clientY }, off = { x: e.clientX - r.left - 38, y: e.clientY - r.top - 55 };
    let moving = false;
    const move = ev => {
      if (!moving && Math.hypot(ev.clientX - from.x, ev.clientY - from.y) < 6) return;
      if (!moving) { moving = true; S.xm = false; S.xmWin = null; pet(); box.classList.add('moving') }
      spot = { x: (ev.clientX - off.x) / innerWidth, y: (ev.clientY - off.y) / innerHeight }; place();
    };
    const up = () => {
      removeEventListener('pointermove', move); removeEventListener('pointerup', up); removeEventListener('pointercancel', up);
      if (!moving) return;
      box.classList.remove('moving'); dragged = true; setTimeout(() => { dragged = false });
      spot = { x: Math.max(0, Math.min(1, spot.x)), y: Math.max(0, Math.min(1, spot.y)) }; save('pet.spot', spot);
    };
    addEventListener('pointermove', move); addEventListener('pointerup', up); addEventListener('pointercancel', up);
  });
  box.addEventListener('dragstart', e => e.preventDefault());
  box.addEventListener('click', e => { if (dragged) { e.stopPropagation(); e.preventDefault() } }, true);
  box.addEventListener('keydown', e => {
    const step = { ArrowLeft: [-24, 0], ArrowRight: [24, 0], ArrowUp: [0, -24], ArrowDown: [0, 24] }[e.key];
    if (!step || !e.target.matches('.xm-face') || !roomy()) return;
    e.preventDefault();
    const r = box.getBoundingClientRect();
    spot = { x: Math.max(0, Math.min(1, (r.left + 38 + step[0]) / innerWidth)), y: Math.max(0, Math.min(1, (r.top + 55 + step[1]) / innerHeight)) };
    save('pet.spot', spot); pet(); box.querySelector('.xm-face').focus();
  });
  addEventListener('resize', () => { if (spot) pet() });

  const head = t => `<div class="xm-win-h" tabindex="0" title="按住拖动"><h3>${t}</h3><button class="iconbtn" data-act="xmWin" data-w="" aria-label="关闭小窗">${ic('x', 16)}</button></div>`;
  const pinb = k => `<button class="pinb" data-act="pin" data-k="${k}" aria-pressed="${!!S.pins[k]}" aria-label="${S.pins[k] ? '从顶栏取下' : '钉到顶栏'}" title="${S.pins[k] ? '从顶栏取下' : '钉到顶栏'}">${ic('pin', 15)}</button>`;
  const acts = p => `<div class="acts">${p.acts.map(([l, cls], i) => `<button class="btn ${cls}" data-act="resolve" data-id="${p.id}" data-i="${i}">${l}</button>`).join('')}</div>`;
  const WINDOWS = {
    res: () => head('资源').replace('<button class="iconbtn"', `${editing ? '' : `<button class="iconbtn" data-resource-refresh aria-label="刷新" title="刷新">${ic('refresh', 15)}</button>`}<button class="btn sm2 ${editing ? 'primary' : ''}" data-res-edit>${editing ? '完成' : '自定义'}</button><button class="iconbtn"`) + body(),
    appr() {
      const items = S.pending.filter(p => p.kind !== 'info');
      return head('审批与审阅') + `<div class="xm-win-b scroll">${items.map(pendItem).join('') || uiState('empty', '没有要你批的事', { icon: 'check2', art: 'list', hint: 'Bot 要花钱、改数据或停实验之前，会先在这里问你。' })}</div>`;
    },
    note() {
      const infos = S.pending.filter(p => p.kind === 'info');
      return head('通知') + `<div class="xm-win-b scroll">${infos.map(p => `<div class="item"><div class="top2">${av(p.by, 1)}<b style="flex:1">${esc(p.title)}</b></div><span class="small muted">${esc(p.body)}</span>${acts(p)}</div>`).join('')}
        ${S.tasks.length ? '<div class="small muted" style="font-weight:500">进行中</div>' : infos.length ? '' : uiState('empty', '没有新通知', { icon: 'bell', art: 'time' })}
        ${S.tasks.map(taskItem).join('')}</div>`;
    },
    more: () => head('快捷入口') + `<div class="xm-win-b"><div class="quick">${[['chat', '新对话', 'openChat'], ['pen', '记一笔', ''], ['book', '读论文', 'goPaper'], ['chart', '实验看板', 'goExp'], ['cap', '今日复习', 'goLearn'], ['cal', '今天日程', 'goDaily'], ['clock', '进行中', 'openTasks'], ['grid', '全部工具', 'cmdk']]
      .map(([i, l, a]) => `<button ${a ? `data-act="${a}"` : 'data-desk="note"'}>${ic(i, 18)}<span>${l}</span></button>`).join('')}</div>${spot ? '<button class="btn sm2" data-desk="home">让小墨回到右下角</button>' : '<p class="small muted" style="margin:0">按住小墨可以拖到别的地方。</p>'}</div>`,
  };
  function pet() {
    if (S.xmWin) windows.aside();
    place();
    const at = S.xm ? fan() : [];
    box.innerHTML = at.map(([x, y], i) => {
      const [k, l, icon] = BUBS[i], n = k === 'appr' ? apprCount() : k === 'note' ? infoCount() : 0;
      return `<button class="xm-bub" style="left:${x.toFixed(1)}px;top:${y.toFixed(1)}px;animation-delay:${i * 25}ms" ${k === 'ask' ? 'data-win="ask"' : `data-act="${k === 'focus' ? 'xmFocus' : 'xmWin'}"`} data-w="${k}" aria-pressed="${k === 'focus' ? S.focus : k === 'ask' ? windows.has(k) : S.xmWin === k}">${ic(icon, 18)}<span>${l}</span>${n ? `<span class="badge">${n}</span>` : ''}</button>`;
    }).join('') + `<button class="xm-face" data-act="xm" aria-expanded="${S.xm}" aria-label="小墨助手：${S.xm ? '收起' : '打开'}快捷入口" title="点开快捷入口 · 按住拖动"><img src="${MASCOT}" alt="" width="76" height="110">${!S.xm && pendCount() ? `<span class="badge">${pendCount()}</span>` : ''}</button>`;
    win.hidden = !WINDOWS[S.xmWin];
    if (win.hidden) { win.innerHTML = ''; return }
    win.innerHTML = WINDOWS[S.xmWin]();
    win.setAttribute('aria-label', { res: '资源', appr: '审批与审阅', note: '通知', more: '快捷入口' }[S.xmWin]);
    place();
    if (S.xmWin === 'res') { usage(); gpu.bind(); void readPulse() }
  }
  // Panels people make: a note, a list or links, kept with the workspace --------------------------
  const KINDS = { note: ['pen', '笔记', '写想法、会议记录、阅读摘要'], list: ['check2', '清单', '勾选着做完的事'], links: ['link2', '链接', '常用网页和文档的入口'] };
  const rows = ws => LIVE.spaces?.[ws]?.settings?.['ui.panels'] || [];
  const find = id => { for (const ws of Object.keys(LIVE.spaces || {})) { const p = rows(ws).find(x => x.id === id); if (p) return [ws, p] } return [] };
  const clone = list => list.map(p => ({ ...p }));
  let chain = Promise.resolve();
  // One write at a time; a workspace changed elsewhere is read again and the change applied to that.
  const store = (ws, change) => chain = chain.catch(() => {}).then(async () => {
    const put = () => { const row = LIVE.spaces[ws]; return API.patch('/v1/workspaces/' + row.id, { if_version: row.version, settings: { 'ui.panels': change(clone(rows(ws))) } }) };
    const saved = await put().catch(async error => { if (error.status !== 409) throw error; await reloadWorkspaces(); return put() });
    Object.assign(LIVE.spaces[ws], { version: saved.version, settings: saved.settings });
    syncPanels(ws);
  });
  const drafts = new Map(), timers = new Map();
  function edit(id, text) {
    drafts.set(id, text); clearTimeout(timers.get(id)); say(id, '正在输入…');
    timers.set(id, setTimeout(() => void flush(id), 900));
  }
  const say = (id, text) => document.querySelectorAll(`[data-upanel="${id}"] [data-saved]`).forEach(el => { el.textContent = text });
  async function flush(id) {
    clearTimeout(timers.get(id));
    const [ws] = find(id), text = drafts.get(id);
    if (!ws || text === undefined) return;
    say(id, '正在保存…');
    try { await store(ws, list => list.map(p => p.id === id ? { ...p, body: text } : p)); if (drafts.get(id) === text) { drafts.delete(id); say(id, '已保存') } }
    catch { say(id, '没有保存，稍后重试'); timers.set(id, setTimeout(() => void flush(id), 8000)) }
  }
  addEventListener('beforeunload', e => { if (drafts.size) e.preventDefault() });
  const lines = text => text.split('\n').filter(l => l.trim());
  const task = line => { const m = /^- \[( |x)\] (.*)$/.exec(line); return { done: m?.[1] === 'x', text: m ? m[2] : line } };
  const link = line => { const [title, url = ''] = line.split(' | '); return { title, url: /^https?:\/\//.test(url) ? url : '' } };
  const text = p => drafts.get(p.id) ?? p.body;
  function panelHtml(id) {
    const [, p] = find(id);
    if (!p) return uiState('empty', '这个面板已经删除', { icon: 'grid' });
    const head = `<header><b>${esc(p.title)}</b><span class="small muted" data-saved></span><button class="iconbtn sm" data-desk="panel-name" aria-label="改名" title="改名">${ic('pen', 14)}</button><button class="iconbtn sm" data-desk="panel-drop" aria-label="删除面板" title="删除面板">${ic('x', 14)}</button></header>`;
    const body = text(p);
    if (p.kind === 'note') return head + `<textarea data-ubody maxlength="8000" aria-label="${esc(p.title)}" placeholder="直接写。支持 Markdown，停下来就会保存。">${esc(body)}</textarea>`;
    const items = lines(body);
    if (p.kind === 'list') {
      const done = items.filter(l => task(l).done).length;
      return head + `${items.length ? `<div class="ubar"><i style="width:${done / items.length * 100}%"></i></div>` : ''}<ul>${items.map((l, i) => { const t = task(l); return `<li><label class="${t.done ? 'done' : ''}"><input type="checkbox" data-utick="${i}" ${t.done ? 'checked' : ''}><span>${esc(t.text)}</span></label><button class="iconbtn sm" data-desk="line-drop" data-i="${i}" aria-label="删除 ${esc(t.text)}">${ic('x', 12)}</button></li>` }).join('')}</ul>
        <form data-uadd>${ic('plus', 15)}<input class="field" name="text" maxlength="300" autocomplete="off" aria-label="加一项" placeholder="加一项，回车确认"></form>${items.length ? '' : '<div class="ughost" aria-hidden="true"><i></i><i></i><i></i></div>'}`;
    }
    return head + `<div class="ulinks">${items.map((l, i) => { const t = link(l), at = t.url && new URL(t.url).hostname.replace(/^www\./, ''); return `<div><a href="${esc(t.url)}" target="_blank" rel="noopener noreferrer"><span>${esc([...t.title][0] || '·')}</span><b>${esc(t.title)}</b><small>${esc(at)}</small></a><button class="iconbtn sm" data-desk="line-drop" data-i="${i}" aria-label="删除 ${esc(t.title)}">${ic('x', 12)}</button></div>` }).join('')}</div>
      <form data-uadd class="two"><input class="field" name="text" maxlength="80" autocomplete="off" aria-label="名称" placeholder="名称"><input class="field" name="url" type="url" required maxlength="1000" autocomplete="off" aria-label="网址" placeholder="https://"><button class="btn sm2">添加</button></form>${items.length ? '' : '<div class="ughost cards" aria-hidden="true"><i></i><i></i><i></i></div>'}`;
  }
  function panels() {
    for (const el of document.querySelectorAll('[data-upanel]')) if (!el.contains(document.activeElement) || !el.childElementCount) el.innerHTML = panelHtml(el.dataset.upanel);
  }
  const repaint = id => document.querySelectorAll(`[data-upanel="${id}"]`).forEach(el => { el.innerHTML = panelHtml(id) });
  document.addEventListener('input', e => { const id = e.target.matches?.('[data-ubody]') && e.target.closest('[data-upanel]')?.dataset.upanel; if (id) edit(id, e.target.value) });
  document.addEventListener('focusout', e => { const id = e.target.matches?.('[data-ubody]') && e.target.closest('[data-upanel]')?.dataset.upanel; if (id && drafts.has(id)) void flush(id) });
  const change = (id, run) => { const [, p] = find(id); if (!p) return; const list = lines(text(p)); run(list); drafts.set(id, list.join('\n').slice(0, 8000)); repaint(id); void flush(id) };
  document.addEventListener('change', e => {
    if (!('utick' in (e.target.dataset || {}))) return;
    change(e.target.closest('[data-upanel]').dataset.upanel, list => { const i = +e.target.dataset.utick, t = task(list[i]); list[i] = `- [${t.done ? ' ' : 'x'}] ${t.text}` });
  });
  document.addEventListener('submit', e => {
    const form = e.target.closest?.('[data-uadd]'); if (!form) return;
    e.preventDefault();
    const id = form.closest('[data-upanel]').dataset.upanel, clean = v => v.trim().replace(/\s*[|\n]\s*/g, ' '), name = clean(form.elements.text.value), url = form.elements.url?.value.trim();
    if (url === undefined ? !name : !/^https?:\/\//.test(url)) return;
    change(id, list => list.push(url === undefined ? `- [ ] ${name}` : `${name || new URL(url).hostname} | ${new URL(url).href}`));
    document.querySelector(`[data-upanel="${id}"] [name=text]`)?.focus();
  });
  const fresh = () => Array.from(crypto.getRandomValues(new Uint8Array(8)), n => 'abcdefghijkmnpqrstuvwxyz23456789'[n % 32]).join('');
  const pick = (name, list, chosen) => `<div class="dpick" role="radiogroup" aria-label="${name}">${list.map(([v, icon, title, note]) => `<label><input type="radio" name="${name}" value="${v}" ${v === chosen ? 'checked' : ''}>${ic(icon, 17)}<b>${title}</b>${note ? `<small>${note}</small>` : ''}</label>`).join('')}</div>`;
  function newPanel(group) {
    const ws = S.ws;
    if (!LIVE.spaces?.[ws]?.id) return toast('工作面还没有准备好，请刷新');
    if (rows(ws).length >= 12) return toast('每个工作面最多自建 12 个面板');
    if (group) S.focusG = group;
    S.addMenu = null; renderMain();
    vModal('新建面板', pick('kind', Object.entries(KINDS).map(([k, v]) => [k, ...v]), 'note') + '<label class="dfield">名称<input class="field" name="title" maxlength="20" placeholder="例如：组会记录"></label>', '新建', async form => {
      const kind = form.elements.kind.value, id = fresh(), title = form.elements.title.value.trim() || KINDS[kind][1];
      try { await store(ws, list => [...list, { id, kind, title, body: '' }]) } catch { throw Error('没有建成，请重试') }
      openPanel('u-' + id); render(); panels();
      document.querySelector(`[data-upanel="${id}"] :is(textarea,[name=text])`)?.focus();
    }, 'panel-new').querySelector('[name=title]').focus();
  }

  // New workspaces: a name, an icon, what is on the desk and who works there -----------------------
  const DESKS = {
    blank: ['grid', '空白', '自己摆面板', () => G()], paper: ['book', '文献调研', '论文、笔记、研究库', () => SP('row', .6, G('paper'), G('notes', 'kb'))],
    lab: ['flask', '课题推进', '实验、队列、代码、看板', () => SP('row', .55, G('exprec', 'code'), SP('col', .5, G('queue'), G('exp', 'base')))],
    study: ['cap', '课程备考', '学习内容、考核、知识网', () => SP('row', .6, G('shelf', 'book'), G('exam', 'kmap'))],
    life: ['cal', '个人事务', '日历、待办、目标', () => SP('row', .58, G('cal', 'goals'), G('todo', 'inbox'))],
    notes: ['pen', '资料整理', '笔记、清单、链接各一个', null],
  };
  function newSpace() {
    const bots = LIVE.bots.filter(b => b.status === 'active');
    const dialog = vModal('新工作面', `<label class="dfield">名称<input class="field" name="title" required maxlength="20" placeholder="例如：秋招准备"></label>
      <div class="dfield">图标<div class="dicons">${Object.entries(workspaceIcons).filter(([k]) => !['research', 'learning', 'daily'].includes(k)).map(([k, [icon, name]], i) => `<label title="${name}"><input type="radio" name="icon" value="${k}" aria-label="${name}" ${i ? '' : 'checked'}>${ic(icon, 17)}</label>`).join('')}</div></div>
      <div class="dfield">先摆上什么${pick('desk', Object.entries(DESKS).map(([k, v]) => [k, v[0], v[1], v[2]]), 'blank')}</div>
      ${bots.length ? `<div class="dfield">请谁来<div class="dbots">${bots.map(b => `<label><input type="checkbox" name="bots" value="${b.id}">${av(LIVE.keyOf[b.id], 1).replace(/ data-studio-bot="[^"]*"/, '')}<span>${esc(b.name)}</span></label>`).join('')}</div></div>` : ''}
      <details class="small muted"><summary>高级</summary><label class="dfield">标识<input class="field" name="slug" pattern="[a-z0-9\\-]{0,23}[a-z0-9]" maxlength="24" placeholder="留空自动生成，只能用小写字母、数字和中划线"></label></details>`, '创建工作面', async form => {
      const data = new FormData(form), chosen = data.get('desk'), key = 'c-' + (data.get('slug') || fresh());
      const own = chosen === 'notes' ? Object.entries(KINDS).map(([kind, v]) => ({ id: fresh(), kind, title: v[1], body: '' })) : [];
      const made = await workspaceSave('POST', '', { title: data.get('title').trim(), key, icon: data.get('icon'), settings: own.length ? { 'ui.panels': own } : {} });
      const ids = data.getAll('bots'), row = LIVE.spaces[made.key];
      if (ids.length) await workspaceSave('PUT', '/' + row.id + '/bots', { if_version: row.version, bots: ids.map(bot_id => ({ bot_id, primary: false })) }).catch(() => toast('工作面建好了，但 Bot 没有加进去，请在左栏「调整」里再加'));
      S.lay[made.key] = own.length ? SP('row', .5, G('u-' + own[0].id), G('u-' + own[1].id, 'u-' + own[2].id)) : DESKS[chosen][3]();
      S.layName[made.key] = chosen === 'blank' ? '空白' : '自定义';
      Object.assign(S, { ws: made.key, fs: null, maxG: null, addMenu: null, focusG: null, atab: 'chat' });
      save('workspace.' + LIVE.uid, made.id); host.saveLay(chosen !== 'blank');
      S.mg.s = null; renderMgmt(); render(); panels();
      void loadMessages(made.key, 'g');
    }, 'workspace-new');
    dialog.querySelector('.lmbox').style.maxWidth = '640px';
  }

  function act(b) {
    const what = b.dataset.desk, id = b.closest('[data-upanel]')?.dataset.upanel;
    if (what === 'ask-open') {
      const [ws, cid] = quick.where();
      windows.close('ask'); Object.assign(S, { ws, asst: true, atab: 'chat', fs: null }); S.conv[ws] = cid; render();
      return void loadMessages(ws, cid);
    }
    if (what === 'home') { spot = null; save('pet.spot', null); return pet() }
    if (what === 'panel-new') return newPanel(b.dataset.g);
    if (what === 'note') {
      const [ws, note] = [S.ws, rows(S.ws).find(p => p.kind === 'note')];
      S.xm = false; S.xmWin = null; pet();
      if (!note) return newPanel();
      S.ws = ws; openPanel('u-' + note.id); render(); panels();
      return document.querySelector(`[data-upanel="${note.id}"] textarea`)?.focus();
    }
    const [ws, p] = find(id);
    if (!p) return;
    if (what === 'line-drop') return change(id, list => list.splice(+b.dataset.i, 1));
    if (what === 'panel-name') return void vModal('改名', `<label class="dfield">名称<input class="field" name="title" required maxlength="20" value="${esc(p.title)}"></label>`, '保存', async form => {
      try { await store(ws, list => list.map(x => x.id === id ? { ...x, title: form.elements.title.value.trim() || x.title } : x)) } catch { throw Error('没有保存，请重试') }
      render(); repaint(id);
    }, 'panel-name');
    if (what === 'panel-drop' && confirm(`删除「${p.title}」和里面的内容？`)) {
      clearTimeout(timers.get(id)); drafts.delete(id);
      return store(ws, list => list.filter(x => x.id !== id)).then(() => { render(); panels(); toast('已删除') }, () => toast('没有删除，请重试'));
    }
  }
  return { pet, resources, panels, newPanel, newSpace, act, open: openWindow, windows, windowAt: (what, key) => windows[what](key) };
}
