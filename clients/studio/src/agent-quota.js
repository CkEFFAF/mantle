// How much of its plan a coding agent has used: rings with a hover card. The build puts this text in every module that shows it.
const quotaLabel = w => ({300:['5h','5 小时'],1440:['日','每天'],10080:['周','一周'],43200:['月','每月']})[w.minutes] || [w.label.slice(0,8) || '额度',w.label || '额度'];
const quotaGone = w => w.resets_at && Date.parse(w.resets_at) <= Date.now();
const quotaLevel = v => v >= 95 ? ' hot' : v >= 80 ? ' warn' : '';
const quotaWhy = {old_client:'更新这台设备的 Mantle 客户端（0.3.1 起）后可以显示额度',unsupported:'这个 Agent 的接入程序不报告额度，换成新版后可以显示',
  slow:'Agent 没有及时回答，稍后再试',failed:'Agent 没有给出额度，可以点刷新再试',login:'这台设备上的 Agent 没有登录订阅账号：在那台设备的终端登录后再刷新（Codex 用 codex login，Claude Code 用 claude 后输入 /login）',
  exited:'Agent 的接入程序没有启动成功：在那台设备上检查安装，或更新后重启 Mantle 客户端',network:'那台设备连不上 Agent 的服务，检查网络或代理后再刷新',unreachable:'设备没有连上来'};
const quotaFind = (API, device, agent) => API.quotas?.items.find(q => q.device_id === device && q.agent === agent);
// Several weekly limits can exist, one for each model: the plan's own come first and are the ones on the ring.
const quotaMain = q => ['5h','周'].map(tag => q.windows.find(w => quotaLabel(w)[0] === tag)).filter(Boolean);
function quotaLeft(at) {
  const m = Math.round((Date.parse(at) - Date.now()) / 60000), [d, h] = [Math.floor(m / 1440), Math.floor(m % 1440 / 60)];
  return m > 0 ? [d && d + ' 天', h && h + ' 小时', !d && m % 60 && m % 60 + ' 分钟'].filter(Boolean).join(' ') + '后重置' : '';
}
function quotaRows(q, esc) {
  if (!q.windows.length) return `<p>${q.trouble ? quotaWhy[q.trouble] : q.pending ? '正在读取额度…' : '这个账号没有订阅额度'}</p>`;
  const plan = q.windows[0].pool;
  return q.windows.map(w => {
    const gone = quotaGone(w), v = gone ? 0 : w.used_percent, extra = w.pool !== plan ? '<small>' + esc(w.pool) + '</small>' : '';
    return `<div class="aqrow${quotaLevel(v)}"><span>${esc(quotaLabel(w)[1])}${extra}</span><b>${gone ? '已重置' : v + '%'}</b><i style="--v:${v}%"></i><em>${gone ? '等新数据' : w.resets_at ? quotaLeft(w.resets_at) : ''}</em></div>`;
  }).join('') + (q.trouble ? `<p>${quotaWhy[q.trouble]}</p>` : '');
}
function quotaRings(q, esc) {
  if (!q) return '';
  const main = q.windows.length ? quotaMain(q).concat(quotaMain(q).length ? [] : q.windows.slice(0, 1)) : [];
  const say = main.map(w => quotaLabel(w)[1] + ' 已用 ' + (quotaGone(w) ? '0' : w.used_percent) + '%').join('，') || (q.pending ? '正在读取额度' : '额度暂无');
  return `<button type="button" class="aqt" data-quota="${esc(q.device_id + '|' + q.agent)}" aria-label="${esc(say)}">${main.map(w => {
    const v = quotaGone(w) ? 0 : w.used_percent;
    return `<span class="${quotaLevel(v)}"><i style="--v:${v}%"></i>${quotaLabel(w)[0]} ${Math.round(v)}%</span>`;
  }).join('') || `<span class="none"><i style="--v:0%"></i>${q.pending ? '读取中' : '额度 —'}</span>`}</button>`;
}
// One request at a time for the whole page; slow agents answer after the first reply.
async function quotaRead(API, fresh, tries = 0) {
  const store = API.quotas ??= {items:[],at:0};
  if (store.busy) return store.busy;
  if (!fresh && !tries && Date.now() - store.at < 60000) return store;
  store.busy = API.get('/v1/devices/agent-quotas' + (fresh ? '?fresh=true' : '')).then(r => { if (Array.isArray(r?.items)) store.items = r.items }, () => {});
  await store.busy;
  store.busy = null; store.at = Date.now();
  document.dispatchEvent(new CustomEvent('mantle:quotas'));
  if (tries < 10 && store.items.some(q => q.pending)) setTimeout(() => void quotaRead(API, false, tries + 1), 3000);
  return store;
}
// The hover card sits above everything, so a scrolling card or window cannot cut it off.
function quotaTips(API, {esc, agentName}) {
  if (API.quotaTips) return;
  API.quotaTips = true;
  let tip = null, on = null;
  const hide = () => { tip?.remove(); tip = on = null };
  const show = at => {
    const [device, agent] = at.dataset.quota.split('|'), q = quotaFind(API, device, agent);
    hide();
    if (!q) return;
    on = at;
    tip = Object.assign(document.createElement('div'), {className:'aqtip',innerHTML:`<h6>${esc(agentName(q.agent) + ' · ' + q.device)}</h6>${quotaRows(q, esc)}${q.read_at ? `<p>${new Date(q.read_at).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'})} 读取</p>` : ''}`});
    tip.setAttribute('role','tooltip');
    document.body.append(tip);
    const r = at.getBoundingClientRect(), w = tip.offsetWidth, h = tip.offsetHeight;
    tip.style.left = Math.max(8, Math.min(innerWidth - w - 8, r.left)) + 'px';
    tip.style.top = (r.bottom + h + 14 < innerHeight ? r.bottom + 6 : r.top - h - 6) + 'px';
  };
  const near = e => e.target.closest?.('[data-quota]');
  document.addEventListener('pointerover', e => { const at = near(e); if (at !== on) at ? show(at) : hide() });
  document.addEventListener('focusin', e => { const at = near(e); if (at) show(at); else hide() });
  document.addEventListener('click', e => { const at = near(e); if (at) { e.preventDefault(); show(at) } });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') hide() });
  addEventListener('scroll', hide, true);
}
