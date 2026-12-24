/* ---------- 真实数据层 · 第 1 期：外壳（账户、工作面 Bot、群聊与单聊、待处理、进行中） ----------
 * 插在原型 IIFE 末尾（build.py 把本文件放到 / *@LIVE@* / 处），直接替换原型的示例数据对象。
 * 工作面 = 个人作用域下的 domain 作用域：user:<uid>/domain:research|learning|daily。
 * 工作面名单来自 /v1/workspaces。项目授权另行判断，不在客户端从项目路径推断成员。
 * 群聊仅使用服务端为当前名单匹配的项目群。
 */
const LIVE = { on: false, spaces: null, chat: null, rooms: {}, older: {}, latest: {}, oldest: {}, acts: null, invites: 0, hub: {}, uid: null, me: null, csrf: null, bots: [], keyOf: {}, idOf: {}, scope: {}, group: {}, direct: {}, loaded: {}, failed: {}, polling: null };
S.pending = []; S.tasks = [];
const API = {
  async session() {
    if (LIVE.csrf) return LIVE.csrf;
    const boot = window.MANTLE_SESSION; window.MANTLE_SESSION = null;
    const first = boot && await boot;
    if (LIVE.csrf) return LIVE.csrf;
    if (first?.csrf_token && !LIVE.uid) { LIVE.csrf = first.csrf_token; LIVE.uid = first.user_id; return LIVE.csrf }
    const r = await fetch('/v1/auth/session', { credentials: 'same-origin', headers: { Accept: 'application/json' } });
    if (r.status === 401) { settingsCache.drop(); location.replace('/login'); throw new Error('auth') }
    const s = await r.json();
    if (LIVE.uid && s.user_id !== LIVE.uid) { settingsCache.drop(); location.reload(); throw new Error('auth') }
    LIVE.csrf = s.csrf_token; LIVE.uid = s.user_id; return LIVE.csrf;
  },
  async req(method, path, body) {
    const h = { Accept: 'application/json' };
    if (method !== 'GET') { h['X-CSRF-Token'] = await API.session(); h['Content-Type'] = 'application/json'; h['Idempotency-Key'] = crypto.randomUUID() }
    const r = await fetch(path, { method, credentials: 'same-origin', headers: h, body: body === undefined ? undefined : JSON.stringify(body) })
      .catch(() => { throw Object.assign(new Error('network'), { offline: true }) });
    if (r.status === 401) {
      let code = ''; try { code = (await r.clone().json()).error?.code || '' } catch (e) {}
      if (code === 'step_up_required') throw Object.assign(new Error(code), { status: 401, code });
      settingsCache.drop(); location.replace('/login'); throw new Error('auth');
    }
    if (r.headers.get('X-Mantle-CSRF-Refresh') === 'required') { LIVE.csrf = null }
    if (!r.ok) { let code = '', details; try { ({ code = '', details } = (await r.json()).error || {}) } catch (e) {} throw Object.assign(new Error(code || ('HTTP ' + r.status)), { status: r.status, code, details }) }
    if (method!=='GET' && path.startsWith('/v1/triggers')) automationRefresh();
    if (method !== 'GET') settingsCache.expire();
    if (r.status === 204) return null;
    if (r.headers.get('Content-Type') === 'application/zip') return r.blob();
    const data = await r.json();
    // Another tab may have signed in as someone else.
    if (path === '/v1/auth/session' && data?.user_id !== LIVE.uid) settingsCache.drop();
    return data;
  },
  get: p => API.req('GET', p), post: (p, b) => API.req('POST', p, b ?? {}), patch: (p, b) => API.req('PATCH', p, b),
};
const DOMAIN = { research: ['research', '科研'], learning: ['learning', '学习'], daily: ['daily', '个人日常'] };
const tone = ['accent', 'teal', 'amber', 'violet', 'rose', 'gray'];
const hhmm = iso => { const d = new Date(iso), n = new Date(); return d.toDateString() === n.toDateString() ? d.toTimeString().slice(0, 5) : (d.getMonth() + 1) + '/' + d.getDate() };
const textOf = m => (m.content || []).map(p => p.type === 'text' ? p.text : p.type === 'choice' ? (p.prompt || '') : p.text || '').filter(Boolean).join('\n') || '（这条消息包含附件或交互内容）';

// A device keeps one colour in this browser wherever it is named; the hues farthest apart go out first.
const HUES = [212, 28, 285, 160, 345, 45, 188, 315, 100, 250];
let hues;
LIVE.hue = id => {
  try { hues ??= JSON.parse(localStorage.mantleHues || '{}') } catch { hues = {} }
  if (id && !(id in hues)) {
    const used = Object.values(hues), times = h => used.filter(x => x === h).length;
    hues[id] = HUES.reduce((a, b) => times(b) < times(a) ? b : a);
    try { localStorage.mantleHues = JSON.stringify(hues) } catch {}
  }
  return hues[id] ?? 212;
};
LIVE.dev = (id, name, off) => `<span class="dvt${off ? ' off' : ''}" style="--h:${LIVE.hue(id)}"${off ? ' title="离线"' : ''}>${ic('monitor', 12)}${esc(name)}</span>`;
// The mark of a coding agent that answers from a device.
LIVE.agent = id => `<i class="agm ${esc((id || '').split('-')[0])}" title="本地 Agent"><svg viewBox="0 0 24 24" width="11" height="11" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" aria-hidden="true"><path d="${/^claude/.test(id) ? 'M12 3v18M4 7.5l16 9M20 7.5l-16 9' : 'm5 7 5 5-5 5M13 18h6'}"/></svg></i>`;

// A drawn face per bot, in the line style of the icons. Built-in roles hold their own thing; others get one of four heads that stays with them.
const EYES = (y, l = 9.2, r = 14.8) => `<path class="ey" d="M${l} ${y}v.6M${r} ${y}v.6"/>`;
const HEADS = ['<path d="M12 6.500V3.500"/><rect x="4" y="6.500" width="16" height="13" rx="4.500"/>' + EYES(12.4), '<path d="M4.500 20v-8.500a7.500 7.500 0 0 1 15 0V20l-2.500-1.800-2.500 1.800-2.500-1.800L9.500 20 7 18.200z"/>' + EYES(11),
  '<path d="M4.500 13V4.500L9 7.500h6l4.500-3V13a7.500 7.500 0 0 1-15 0z"/>' + EYES(12.4), '<path d="M12 3c4 4.500 7 7.500 7 11.200a7 7 0 0 1-14 0C5 10.500 8 7.500 12 3z"/>' + EYES(13.6)];
const FACES = {
  'research-partner': '<circle cx="12" cy="12" r="9"/><circle cx="8.600" cy="11.500" r="2.900"/><circle cx="15.400" cy="11.500" r="2.900"/>' + EYES(11.2, 8.6, 15.4),
  'paper-reader': '<path d="M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z"/><path d="M14 3v5h5M10 17.500h4"/>' + EYES(12.4),
  'lab-runner': '<path d="M9 3h6M10 3v5.500L4.600 18.500A1.700 1.700 0 0 0 6.100 21h11.800a1.700 1.700 0 0 0 1.500-2.500L14 8.500V3"/>' + EYES(15.4, 9.6, 14.4),
  'code-helper': '<rect x="3" y="4" width="18" height="13" rx="3"/><path d="M9 21h6"/>' + EYES(10),
  'study-coach': '<path d="M12 3 2.500 7.500 12 12l9.500-4.500z"/><path d="M5.500 9.500V14a6.500 6.500 0 0 0 13 0V9.500"/>' + EYES(14),
  'textbook-writer': '<path d="M12 7C10 5.500 7 5 3 5v13c4 0 7 .5 9 2 2-1.500 5-2 9-2V5c-4 0-7 .5-9 2z"/>' + EYES(11.6, 7.8, 16.2),
  'visual-maker': '<path d="M12 3a9 9 0 1 0 0 18c1.700 0 2-1.200 1.500-2.300-.6-1.400.3-2.700 1.900-2.700H18a3 3 0 0 0 3-3c0-5.600-4-10-9-10z"/>' + EYES(10),
  reviewer: '<circle cx="10.500" cy="10.500" r="7.500"/><path d="m16 16 5 5"/>' + EYES(10, 8, 13),
  scheduler: '<rect x="3.500" y="5" width="17" height="16" rx="2.500"/><path d="M8 3v4M16 3v4M3.500 9.500h17"/>' + EYES(14.4),
  'life-assistant': '<path d="m3 11 9-8 9 8M5.500 9v11.500h13V9"/>' + EYES(13.6),
  clerk: '<rect x="5" y="4.500" width="14" height="16.500" rx="2"/><path d="M9 4.500V3h6v1.500M10 17h4"/>' + EYES(11.6),
  'news-scout': '<path d="m8 3 4 4 4-4"/><rect x="3" y="7" width="18" height="13" rx="3"/>' + EYES(13),
  archivist: '<path d="M3 4h18v5H3zM4.500 9v11h15V9"/>' + EYES(14),
};
LIVE.face = (slug, h = 0) => `<svg class="fc" viewBox="0 0 24 24" aria-hidden="true">${FACES[slug] || HEADS[h % 4]}</svg>`;
function botKey(bot) {
  const key = 'b' + bot.id.replace(/-/g, ''), h = [...key].reduce((n, c) => (n * 31 + c.charCodeAt()) >>> 0, 7);   // A look that stays with the bot.
  BOT[key] = { n: bot.name, i: [...bot.name.trim()][0] || 'B', c: tone[h % 6] + ' s' + (h >> 4) % 5, f: LIVE.face(bot.slug, h >>> 8), st: BOT[key]?.st, m: bot.runtime?.kind === 'acp' ? LIVE.agent(bot.runtime.agent) : '' };
  LIVE.keyOf[bot.id] = key; LIVE.idOf[key] = bot.id; return key;
}
async function liveShell() {
  try { await API.session() } catch { return }
  const roster = workspaceRoster();
  const [me, tasks, spaces] = await Promise.all([
    API.get('/v1/me').catch(() => null), API.get('/v1/tasks?limit=100').catch(() => []),
    API.post('/v1/workspaces/bootstrap').catch(() => null),
  ]);
  LIVE.me = me;
  try {
    await installWorkspaces(spaces,tasks,roster);
  } catch {
    workspaceUnavailable();
  }
  LIVE.on = true;
  taskRows(tasks);
  livePanelStart();
  updateLearning();
  void liveResearchStart();
  render();
  void livePending();
  if (!S.mg.s && new URLSearchParams(location.search).get('settings') === 'account') {
    if (typeof loadSettings === 'function') await loadSettings();
    if (!S.mg.s) Object.assign(S.mg, {s:'account', ws:'all', bot:null});
  }
  if (['auto','memory','connectors','account','models'].includes(S.mg.s)) renderMgmt();
  loadMessages(S.ws, S.conv[S.ws]);
  void chatWatch();
  setTimeout(()=>{void sideTools().catch(()=>{}); void deskView().catch(()=>{});
    import('/studio/marks.js?v=__MARKS_TAG__').then(m=>m.mountMarks({LIVE,WS,BOT,API,P,ic,esc,av})).catch(()=>{});
    liveRefs()},1000);   // after the first screen has settled
}
// What runs now, and with it how each bot looks: at work, waiting for you, or resting.
function taskRows(tasks) {
  S.tasks = tasks.filter(t => ['running', 'queued', 'waiting', 'paused'].includes(t.status)).map(t => ({
    id: t.id, conv: t.conversation_id, you: t.status === 'waiting' && ['user', 'approval'].includes(t.waiting_on), ask: t.status === 'waiting' && t.waiting_on === 'user',
    by: LIVE.keyOf[t.bot_id] || 'g', ws: spaceOfScope(t.scope_id), title: t.title,
    st: ({ running: '运行中', queued: '排队', waiting: { user: '等你回答', approval: '等你批准' }[t.waiting_on] || '等待', paused: '已暂停' })[t.status], why: t.status === 'waiting' && t.waiting_reason?.trim().split('\n')[0] || '', run: t.status === 'running', at: t.created_at, report: t.report,
  }));
  const at = {};
  for (const t of tasks) {
    const key = LIVE.keyOf[t.bot_id];
    if (key && t.status === 'waiting' && ['user', 'approval'].includes(t.waiting_on)) at[key] = 'wait';
    else if (key && t.status === 'running') at[key] ??= 'run';
  }
  for (const key of Object.values(LIVE.keyOf)) if (BOT[key]) BOT[key].st = at[key] || '';
}
async function liveTasks() {
  const rows = await API.get('/v1/tasks?limit=100').catch(() => null), look = () => JSON.stringify([S.tasks, Object.values(LIVE.keyOf).map(k => BOT[k]?.st)]), was = look();
  if (!Array.isArray(rows)) return;
  taskRows(rows);
  if (was === look()) return;
  renderTop(); renderSide(); desk?.windows.redraw('tasks'); LIVE.chat?.extras();
  if (S.asst && S.atab !== 'tasks') for (const el of document.querySelectorAll('#asst .av[data-studio-bot]')) { const st = BOT[el.dataset.studioBot]?.st; el.classList.toggle('run', st === 'run'); el.classList.toggle('wait', st === 'wait') }
  else renderAsst();
}
function spaceOfScope(scope) {
  for (const ws of Object.keys(DOMAIN)) if (scope && LIVE.scope[ws] && (scope === LIVE.scope[ws] || scope.startsWith(LIVE.scope[ws] + '/'))) return ws;
  return S.ws;
}
async function livePending() { return liveNoticesLoad() }

// 会话消息：按需加载，发送后短时轮询直到 Bot 回复完成。
function convId(ws, cid) { return LIVE.rooms[cid]?.id || (cid === 'g' ? LIVE.group[ws] : LIVE.direct[LIVE.idOf[cid]]) }
async function loadMessages(ws, cid) {
  if (!LIVE.on || !WS[ws]?.convs.some(c => c.id === cid)) return;
  const id = convId(ws, cid), room = workspaceRoom(ws,cid);
  if (!id) { S.msgs[ws][cid] = S.msgs[ws][cid] || []; if (S.ws === ws) renderAsst(); return }
  let [rows, extra] = await Promise.all([API.get('/v1/conversations/' + id + '/messages?limit=40').catch(() => null),
    actsView().then(v => v?.load(id))]);
  if (rows?.length && LIVE.older[id]) {
    // Newer messages push the first of the latest page out of it: they join the older ones, or there would be a hole.
    const last = LIVE.latest[id] || [];
    if (last.length) LIVE.older[id] = [...LIVE.older[id].filter(o => o.id < last[0].id), ...last.filter(o => o.id < rows[0].id)];
  }
  if (rows) LIVE.latest[id] = rows;
  if (rows?.length && LIVE.older[id]) rows = [...LIVE.older[id].filter(o => o.id < rows[0].id), ...rows];
  if (!WS[ws]?.convs.some(c => c.id === cid) || workspaceRoom(ws,cid)!==room || id!==convId(ws,cid)) return;
  const key = ws + ':' + cid, was = JSON.stringify(S.msgs[ws][cid]) + !!LIVE.failed[key];
  LIVE.failed[key] = !rows && !S.msgs[ws][cid];
  if (rows?.length && !LIVE.chat) void chatView().catch(() => {});
  // The oldest loaded row, even when it is folded into a line: 「更早的消息」 continues from it.
  if (rows) LIVE.oldest[id] = rows.length >= 40 ? rows[0].id : null;
  const show = m => m.author_kind === 'user' && !m.author_name ? { me: 1, id: m.id, raw: m, text: textOf(m) }
    : { by: LIVE.keyOf[m.author_id] || (m.author_name ? 'g' : WS[ws].convs[0].members[0] || cid), id: m.id, raw: m, name: m.author_name, of: m.author_of, t: hhmm(m.created_at), text: textOf(m) + (m.status === 'streaming' ? ' …' : '') };
  if (rows) S.msgs[ws][cid] = LIVE.acts && extra ? LIVE.acts.chatItems(rows, extra, show) : rows.map(show);
  // An unchanged poll must not redraw: it would drop the reader's selection and scroll position.
  if (was === JSON.stringify(S.msgs[ws][cid]) + LIVE.failed[key]) return;
  if (S.ws === ws && S.conv[ws] === cid) renderAsst();
}
function poll(ws, cid, until) {
  clearTimeout(LIVE.polling);
  const tick = async () => { await loadMessages(ws, cid); if (Date.now() < until && S.ws===ws && S.conv[ws]===cid) LIVE.polling = setTimeout(tick, 2500) };
  LIVE.polling = setTimeout(tick, 1200);
}
const workspaceSending = new Set();
async function send(ws, cid, text, given, extra) {
  let id = convId(ws,cid);
  const room = workspaceRoom(ws,cid), row = LIVE.spaces?.[ws];
  const changed = () => Object.assign(new Error(),{code:'workspace_changed'});
  const extraRoom = LIVE.rooms[cid];
  if (!row || !WS[ws].convs.some(c=>c.id===cid)) throw changed();
  if (cid==='g' && !row.bot_ids.length) throw Object.assign(new Error(),{code:'no_bots'});
  if (row.id && !extraRoom) {
    // Another browser may have changed this roster. Never reroute a draft automatically.
    const spaces = await API.get('/v1/workspaces');
    const latest = spaces.find(w=>w.id===row.id);
    if (!latest || latest.group_id!==row.group_id ||
        room!==workspaceRoom(ws,cid) || latest.bot_ids.join()!==row.bot_ids.join()) {
      if (row===LIVE.spaces[ws]) await reloadWorkspaces();
      throw changed();
    }
  }
  if (!id) {
    if (cid==='g') throw changed();
    const bot = LIVE.idOf[cid];
    const conv = await API.post('/v1/conversations', { kind:'direct', scope_id:null, bot_ids:[bot], title:null });
    if (!conv.id || conv.kind!=='direct' || conv.bot_ids?.length!==1 || conv.bot_ids[0]!==bot) throw changed();
    id = LIVE.direct[bot] = conv.id;
  }
  if (room!==workspaceRoom(ws,cid) || id!==convId(ws,cid)) throw changed();
  const { content=[], done, ...more } = given ? { content:given, ...extra } : LIVE.chat?.outgoing(id) || {};
  await API.post('/v1/conversations/' + id + '/messages', { content: [...(text ? [{ type:'text', text }] : []), ...content], ...more });
  done?.();
  if (room===workspaceRoom(ws,cid)) poll(ws,cid,Date.now()+90000);
}

LIVE.say = async (text, content, extra) => { const ws=S.ws, cid=S.conv[ws]; await send(ws,cid,text,content,extra); void loadMessages(ws,cid) };
// 接管原型的发送与待处理操作（文档捕获阶段先于原型的监听器）。
document.addEventListener('submit', e => {
  if (!LIVE.on || e.target.id !== 'composer') return;
  e.preventDefault(); e.stopImmediatePropagation();
  const inp = document.getElementById('ask'); const v = inp.value.trim(); if (!v && !document.querySelector('#askExtras [data-chat=unfile]')) return;
  const ws = S.ws, cid = S.conv[ws], room = workspaceRoom(ws,cid);
  if (workspaceSending.has(room)) return;
  workspaceSending.add(room);
  const draft = inp.value;
  send(ws, cid, v).then(() => {
    if (draftRoom===room && inp.value===draft) inp.value='';
    if (roomDrafts.get(room)===draft) roomDrafts.delete(room);
    void loadMessages(ws,cid);
  }).catch(err => toast(err.code==='no_bots' ? '请先在工作面设置中添加 Bot' :
    err.code==='uploading' ? '附件还在上传，请稍候' : err.code==='workspace_changed' ? '工作面成员已调整，消息未发送，请重新确认收件人' : '消息未发送，请检查工作面后重试'))
    .finally(() => workspaceSending.delete(room));
}, true);
document.addEventListener('click', e => {
  if (!LIVE.on) return;
  const b = e.target.closest('[data-act]'); if (!b) return;
  if (b.dataset.act === 'conv') { setTimeout(() => loadMessages(S.ws, S.conv[S.ws]), 0); return }
  if (b.dataset.act === 'ws') { setTimeout(() => loadMessages(S.ws, S.conv[S.ws]), 0); return }
  if (b.dataset.act !== 'resolve') return;
  e.stopImmediatePropagation();
  const p = S.pending.find(x => x.id === b.dataset.id);
  if (p?.real) void liveNoticesResolve(p, +b.dataset.i);
}, true);

setInterval(() => {
  if (!LIVE.on || document.visibilityState !== 'visible') return;
  void livePending();
  void liveTasks();
  // 定时、事件和交接不由用户发起，没有发送后的轮询，靠这里出现在对话里。
  if (S.asst && S.atab === 'chat') void loadMessages(S.ws, S.conv[S.ws]);
}, 30000);
liveShell();

/* ---------- 真实数据层 · 第 2 期：个人日常（日历、待办、目标、日标记、一句话添加） ----------
 * 后端：/v1/daily/*（0053）。没有任何个人数据时保留原型示例作为体验教程；有了第一条真实数据就整体切换。
 */
const DAILY = { on: false, real: false, tz: Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Shanghai', todos: new Map(), events: new Map(), goals: new Map(), range: null };
const SAMPLE = { evts: EVTS.slice(), todos: TODOS.slice(), goals: GOALS.slice(), marks: Object.assign({}, MARKS) };
const ymd = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const hm = d => d.toTimeString().slice(0, 5);
const MARK_COLOR = { 截止: '--rose', 考试: '--violet', 重要: '--rose', 出差: '--accent', 休息: '--ok', 生日: '--amber' };
function dueLabel(t) {
  if (!t.due_at) return '无日期';
  const d = new Date(t.due_at), day = ymd(d), today = DTODAY;
  const time = t.due_kind === 'datetime' ? ' ' + hm(d) : '';
  if (day < today && t.state === 'open') return '今天（已逾期 ' + (d.getMonth() + 1) + '/' + d.getDate() + '）';
  if (day === today) return '今天' + time;
  const tomorrow = ymd(new Date(pd(today).getTime() + 864e5));
  if (day === tomorrow) return '明天' + time;
  return (d.getMonth() + 1) + '/' + d.getDate() + time;
}
function sourceLabel(src) {
  if (!src) return '手动';
  if (src.kind === 'quick_add') return '一句话添加';
  if (src.bot_id && LIVE.keyOf[src.bot_id]) return BOT[LIVE.keyOf[src.bot_id]].n;
  return { user: '手动', capture: '收件箱', routine: '例程', learning: '学习', research: '研究' }[src.kind] || '手动';
}
function monthRange() {
  const d = pd(S.life.day); const first = new Date(d.getFullYear(), d.getMonth(), 1); const last = new Date(d.getFullYear(), d.getMonth() + 1, 0);
  return [ymd(new Date(first.getTime() - 7 * 864e5)), ymd(new Date(last.getTime() + 7 * 864e5))];
}
async function liveDaily() {
  const [from, to] = monthRange();
  const q = 'from=' + from + '&to=' + to + '&tz=' + encodeURIComponent(DAILY.tz);
  const [cal, todos, goals] = await Promise.all([
    API.get('/v1/daily/calendar?' + q).catch(() => null), API.get('/v1/daily/todos?state=all&limit=300').catch(() => null),
    API.get('/v1/daily/goals?tz=' + encodeURIComponent(DAILY.tz)).catch(() => null),
  ]);
  if (!cal || !todos || !goals) { if (!DAILY.on) { DAILY.failed = true; render() } return }
  DAILY.on = true; DAILY.failed = false; DAILY.range = [from, to];
  const colls = await API.get('/v1/daily/collections').catch(() => null);
  VAULT.list = colls || [];
  DAILY.real = DAILY.real || cal.events.length + todos.length + goals.length + cal.marks.length + INBOX.length + VAULT.list.length > 0;
  if (!DAILY.real) { render(); return }
  DAILY.events = new Map(cal.events.map(e => [e.id, e])); DAILY.todos = new Map(todos.map(t => [t.id, t])); DAILY.goals = new Map(goals.map(g => [g.id, g]));
  EVTS.length = 0;
  for (const e of cal.events) {
    const s = new Date(e.starts_at);
    EVTS.push({ d: ymd(s), t: e.all_day ? '全天' : hm(s), e: e.ends_at ? hm(new Date(e.ends_at)) : undefined, title: e.title, k: e.kind,
      by: e.source?.bot_id && LIVE.keyOf[e.source.bot_id] ? LIVE.keyOf[e.source.bot_id] : 'me', _id: e.id });
  }
  for (const t of cal.todos) if (t.due_kind === 'datetime' && t.state === 'open') {
    const s = new Date(t.due_at); EVTS.push({ d: ymd(s), t: hm(s), title: t.title, k: 'todo', by: 'me', _todo: t.id });
  }
  TODOS.length = 0;
  for (const t of todos) TODOS.push({ id: t.id, t: t.title, due: dueLabel(t), pri: t.priority, goal: t.goal_id || undefined, src: sourceLabel(t.source), done: t.state === 'done', pending: false });
  GOALS.length = 0;
  for (const g of goals) GOALS.push({ id: g.id, title: g.title, why: g.why || '', due: g.due || '—', color: g.color,
    ms: g.milestones.length ? g.milestones.map(m => ({ t: m.title, due: m.due || '—', p: m.state === 'done' ? 1 : m.progress, st: m.state, links: [], _id: m.id, _ver: m.version })) : [{ t: '还没有里程碑', due: '—', p: g.progress, st: 'todo', links: [] }],
    kr: g.key_results.map(r => [r.label, `${+r.current}/${+r.target}${r.unit ? ' ' + r.unit : ''}`]) });
  if (GOALS.length && !GOALS.some(g => g.id === S.life.goal)) S.life.goal = GOALS[0].id;
  for (const k of Object.keys(MARKS)) delete MARKS[k];
  for (const m of cal.marks) MARKS[m.day] = [m.labels[0], MARK_COLOR[m.labels[0]] || '--accent'];
  await liveVault();
  render();
}
/* D-02. Keep the panel and sidebar count scoped to this visit to 个人日常. */
let inboxSpace, inboxController, inboxError, inboxVisit = 0;
function inboxState() {
  return inboxController?.state || {
    notice: inboxError || (LIVE.on && !inboxSpace ? '请在个人日常工作面打开收件箱' : '正在读取收件箱…'),
    retry: !!inboxError,
  };
}
async function startInbox(space) {
  const uid = LIVE.uid, visit = ++inboxVisit;
  const current = () => visit === inboxVisit && LIVE.uid === uid && S.ws === 'daily' && inboxSpace === space &&
    LIVE.spaces?.daily === space && !space.hidden;
  try {
    const { mount } = await import('/studio/daily-inbox.js?v=__DAILY_INBOX_TAG__');
    if (!current()) return;
    inboxController = mount({ API, uid, current, esc, ic, toast, DAILY, INBOX, VAULT, inputFor, readForm,
      bots: LIVE.bots.filter(b => space.bot_ids.includes(b.id)), keys: LIVE.keyOf,
      repaint() { renderSide(); renderMain() },
      changed() { DAILY.real = true; void liveDaily() },
    });
    await inboxController.refresh();
  } catch {
    if (current()) { inboxError = '收件箱未加载'; renderMain() }
  }
}
const beforeInboxSide = renderSide;
renderSide = function () {
  const row = LIVE.on && S.ws === 'daily' && LIVE.spaces?.daily;
  const space = row && !row.hidden && row.scope_id === 'user:' + LIVE.uid + '/domain:daily' ? row : null;
  if (inboxSpace !== space) {
    closeRoutinePreview();
    inboxController?.stop();
    INBOX.length = 0;
    inboxController = inboxError = null;
    inboxSpace = space;
    if (space) void startInbox(space);
  }
  beforeInboxSide();
};
document.addEventListener('click', e => {
  const b = e.target.closest('.inbx :is([data-in-rules],[data-in-kind],[data-in-retry],[data-act="inOk"],[data-act="inNo"],[data-act="inEdit"])');
  if (!b) return;
  e.stopImmediatePropagation();
  if (inboxController) void inboxController.click(b);
  else if (inboxSpace && inboxError && b.hasAttribute('data-in-retry')) {
    inboxError = null; renderMain(); void startInbox(inboxSpace);
  }
}, true);
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') void inboxController?.resume();
});
async function dailyThen(work, okText) {
  try { await work; if (okText) toast(okText); DAILY.real = true; await liveDaily() }
  catch (err) { toast(err.status === 409 ? '这条刚被改过，已刷新' : '没成功：' + (err.code || err.message)); liveDaily() }
}
document.addEventListener('submit', e => {
  const f = e.target.closest && e.target.closest('.qadd'); if (!f || !DAILY.on) return;
  e.preventDefault(); e.stopImmediatePropagation();
  const inp = f.querySelector('input'); const v = inp.value.trim(); if (!v) return; inp.value = '';
  const text = f.dataset.day && f.dataset.day !== 'todo' && f.dataset.day !== DTODAY && !/今天|明天|后天|周|星期|月|\d+[/-]\d+/.test(v)
    ? `${+f.dataset.day.slice(5, 7)}月${+f.dataset.day.slice(8)}日 ${v}` : v;
  dailyThen(API.post('/v1/daily/quick-add', { text, tz: DAILY.tz }).then(r => {
    if (r.todo) S.life.todoTab = r.todo.due_at && ymd(new Date(r.todo.due_at)) <= DTODAY ? 'today' : 'soon';
    const x = r.event || r.todo; const when = r.event ? new Date(r.event.starts_at) : r.todo.due_at ? new Date(r.todo.due_at) : null;
    toast((r.kind === 'event' ? '已加到日历' : '已加待办') + (when ? ' · ' + (when.getMonth() + 1) + '/' + when.getDate() + (r.event || r.todo.due_kind === 'datetime' ? ' ' + hm(when) : '') : '') + ' · ' + x.title);
  }));
}, true);
document.addEventListener('click', e => {
  if (!DAILY.on) return;
  const b = e.target.closest('[data-act]'); if (!b) return;
  const act = b.dataset.act;
  if (act === 'dShift' || act === 'dToday') { setTimeout(() => { const [from] = monthRange(); if (!DAILY.range || from !== DAILY.range[0]) liveDaily() }, 0); return }
  if (!DAILY.real) {
    if (act === 'gAdd') { e.stopImmediatePropagation(); newGoal() }
    return;
  }
  if (act === 'tDone' || act === 'tOk' || act === 'tDel') {
    const t = DAILY.todos.get(b.dataset.id); if (!t) return;
    e.stopImmediatePropagation();
    if (act === 'tDel') dailyThen(API.req('DELETE', '/v1/daily/todos/' + t.id), '已删除');
    else dailyThen(API.post('/v1/daily/todos/' + t.id + '/complete', { done: t.state !== 'done', version: t.version }));
  } else if (act === 'dMark') {
    e.stopImmediatePropagation();
    const d = b.dataset.d, label = b.dataset.n, has = MARKS[d] && MARKS[d][0] === label;
    dailyThen(API.req('PUT', '/v1/daily/day-marks/' + d, { labels: has ? [] : [label] }));
  } else if (act === 'gAdd') { e.stopImmediatePropagation(); newGoal() }
}, true);
function newGoal() {
  const title = (prompt('新目标：一句话写清楚（例如：2027 年秋招拿到研究岗 offer）') || '').trim(); if (!title) return;
  const why = (prompt('为什么想做到？（可空）') || '').trim().slice(0, 300);
  dailyThen(API.post('/v1/daily/goals', { title: title.slice(0, 120), why }), '已建目标；可以在目标页加里程碑');
}
// Until the person's own data has been read, signed-in pages say so instead of showing the samples.
const dailyUnread = () => LIVE.on && !DAILY.on;
for (const id of ['cal', 'todo', 'goals', 'vault']) {
  const panel = PANEL_EXTRA[id];
  PANEL_EXTRA[id] = () => {
    if (dailyUnread()) return DAILY.failed
      ? uiState('error', '个人日常没有读取成功', { hint: '你的数据没有变化，请稍后重试。', action: '<button class="btn sm2" data-daily-retry>重试</button>' })
      : uiState('loading', '正在读取…', { lines: 4 });
    if (id === 'goals' && !GOALS.length) return uiState('empty', '还没有目标', { icon: 'target', hint: '写下想做到的事，再拆成里程碑和待办。', action: `<button class="btn primary sm2" data-act="gAdd">${ic('plus', 14)}新目标</button>` });
    return panel();
  };
}
const sampleNav = dailyNav;
dailyNav = function () {
  if (!dailyUnread()) return sampleNav();
  const nav = document.createElement('template');
  nav.innerHTML = sampleNav();
  nav.content.querySelectorAll('.ltoday em,.navgoal').forEach(el => el.remove());
  return nav.innerHTML;
};
document.addEventListener('click', e => {
  if (!e.target.closest('[data-daily-retry]')) return;
  DAILY.failed = false; render(); void liveDaily();
});
const _renderTopDaily = renderTop;
renderTop = function () {
  _renderTopDaily();
  if (!DAILY.real) return;
  const chip = document.querySelector('#top .nextchip'); if (!chip) return;
  const now = new Date();
  const next = [...DAILY.events.values()].filter(e => !e.all_day && new Date(e.starts_at) >= now && ymd(new Date(e.starts_at)) === ymd(now)).sort((a, b) => a.starts_at.localeCompare(b.starts_at))[0];
  if (!next || WS.daily.hidden) { chip.hidden = true; return }
  chip.hidden = false;
  const mins = Math.round((new Date(next.starts_at) - now) / 6e4);
  chip.innerHTML = `${ic('clock', 15)}<b style="font-weight:500">${hm(new Date(next.starts_at))} ${esc(next.title)}</b><span class="muted">${mins >= 60 ? Math.floor(mins / 60) + ' 小时 ' + (mins % 60) + ' 分后' : mins + ' 分钟后'}</span>`;
};
liveDaily();
setInterval(() => {
  if (document.visibilityState !== 'visible') return;
  void inboxController?.refresh();
  if (DAILY.on) liveDaily();
}, 60000);

/* ---------- 真实数据层 · 第 4 期：集合（0055）----------
 * 你自己的表：模板建表、加行 / 改行、确认 Bot 记下的行、编辑字段、谁能读。
 * 私密字段只显示「私密」；点开要再输一次密码（服务器记审计），值不进列表、不给 Bot。
 */
const VAULT = { list: [], rows: new Map(), templates: null };
const TPL_KEY = {};
function money(v) { return v && typeof v === 'object' ? (v.currency === 'CNY' ? '¥' : v.currency + ' ') + v.amount : String(v ?? '') }
function cellOf(f, row) {
  if (f.private) return row.private.includes(f.key) ? '私密' : '';
  const v = row.values[f.key];
  if (v === undefined || v === null) return '';
  if (f.type === 'money') return money(v);
  if (f.type === 'multiselect') return v.join('、');
  if (f.type === 'bool') return v ? '✓' : '';
  if (f.type === 'datetime') { const d = new Date(v); return isNaN(d) ? v : ymd(d) + ' ' + hm(d) }
  return String(v);
}
function rowSource(r) {
  if (r.source.kind === 'capture') return (r.source.label || '收件箱') + (r.confirmed ? '，已确认' : '');
  return { user: '手动', routine: '例程', import: '导入' }[r.source.kind] || '手动';
}
function readerLabel(c) {
  if (c.readers.mode === 'all_bots') return '所有接入的 Bot';
  if (c.readers.mode === 'bots') return c.readers.bot_ids.map(id => LIVE.bots.find(b => b.id === id)?.name).filter(Boolean).join('、') || '指定 Bot';
  return '只有我';
}
async function liveVault() {
  if (!VAULT.templates) {
    VAULT.templates = await API.get('/v1/daily/collection-templates').catch(() => null);
    for (const t of VAULT.templates || []) TPL_KEY[t.name] = t.key;
  }
  if (!VAULT.list.length) return;   // 还没有自己的集合：保留示例作为教程
  const rows = await Promise.all(VAULT.list.map(c => API.get(`/v1/daily/collections/${c.id}/rows?limit=200`).catch(() => [])));
  COLLS.length = 0;
  VAULT.list.forEach((c, i) => {
    VAULT.rows.set(c.id, rows[i]);
    // 表格放 4 列（原型版式）：必填、私密优先，其余按字段顺序；长文本只在改行时显示
    const cand = c.fields.filter(f => f.type !== 'longtext');
    const pick = new Set([...cand.filter(f => f.required), ...cand.filter(f => f.private), ...cand].slice(0, 4).map(f => f.key));
    const shown = cand.filter(f => pick.has(f.key));
    COLLS.push({ id: c.id, n: c.name, ic: c.icon, desc: c.description || '', read: readerLabel(c), fields: shown.map(f => f.label), _shown: shown, _real: true, _ids: rows[i].map(r => r.id),
      rows: rows[i].map(r => { const cells = shown.map(f => cellOf(f, r)); while (cells.length < 4) cells.push(''); cells[4] = r.confirmed ? 0 : 1; cells[5] = rowSource(r); return cells }),
      tpl: c.docs || [] });
  });
  if (!COLLS.some(c => c.id === S.life.coll)) S.life.coll = COLLS[0].id;
  // 「新集合」芯片：全部内置模板里还没建的 + 自定义
  if (VAULT.templates) {
    const have = new Set(VAULT.list.map(c => c.template_key));
    CTPL.length = 0;
    for (const t of VAULT.templates) if (!have.has(t.key)) CTPL.push([t.name, t.icon]);
    CTPL.push(['自定义字段', 'table']);
  }
}
const _vReadProto = vReadOpts;
vReadOpts = function (c) {
  if (!c._real) return _vReadProto(c);
  const real = VAULT.list.find(x => x.id === c.id);
  const opt = (v, n, on) => `<option value="${v}" ${on ? 'selected' : ''}>${esc(n)}</option>`;
  const daily = LIVE.spaces?.daily?.bot_ids || [];
  const bots = LIVE.bots.filter(b => daily.includes(b.id));
  return opt('none', '只有我', real.readers.mode === 'none') + opt('all_bots', '所有接入的 Bot', real.readers.mode === 'all_bots')
    + bots.map(b => opt('bot:' + b.id, '只给 ' + b.name, real.readers.mode === 'bots' && real.readers.bot_ids.length === 1 && real.readers.bot_ids[0] === b.id)).join('');
};
document.addEventListener('change', e => {
  const sel = e.target.closest && e.target.closest('.vRead'); if (!sel) return;
  const c = VAULT.list.find(x => x.id === sel.dataset.c); if (!c) return;
  const v = sel.value;
  const readers = v.startsWith('bot:') ? { mode: 'bots', bot_ids: [v.slice(4)] } : { mode: v };
  dailyThen(API.patch('/v1/daily/collections/' + c.id, { version: c.version, readers }), v === 'none' ? '只有你能看到这个集合' : '已更新谁能读');
}, true);
function vModal(title, body, submitText, onSubmit, id = 'vmodal') {
  document.getElementById(id)?.remove();
  const d = document.createElement('div'); d.id = id; d.className = 'lmodal';
  if (id !== 'vmodal') d.style.zIndex = '95';   // 叠在原窗口上面，不替换它
  d.innerHTML = `<form class="lmbox" style="max-width:560px"><div class="lmh"><h3>${esc(title)}</h3><button type="button" class="iconbtn sm" data-vclose aria-label="关闭">${ic('x', 16)}</button></div>${body}
    <p class="small" data-verr style="color:var(--rose);margin:0" hidden></p><div style="display:flex;gap:8px;justify-content:flex-end"><button type="button" class="btn sm2" data-vclose>取消</button><button class="btn primary sm2" type="submit">${esc(submitText)}</button></div></form>`;
  document.body.appendChild(d);
  const close = () => d.remove();
  d.addEventListener('click', e => { if (e.target === d || e.target.closest('[data-vclose]')) close() });
  d.querySelector('form').addEventListener('submit', async e => {
    e.preventDefault();
    const err = d.querySelector('[data-verr]'); err.hidden = true;
    try { await onSubmit(d.querySelector('form')); close() } catch (x) { err.hidden = false; err.textContent = x.message }
  });
  d.querySelector('input,select,textarea')?.focus();
  return d;
}
function inputFor(f, value) {
  const id = 'vf-' + f.key, req = f.required ? ' required' : '';
  const lab = `<label class="small" for="${id}" style="width:96px;flex:none">${esc(f.label)}${f.private ? ` <span class="muted">${ic('key', 11)}</span>` : ''}${f.required ? ' *' : ''}</label>`;
  let ctl;
  if (f.private) ctl = `<input id="${id}" class="field" name="${f.key}" type="password" autocomplete="off" placeholder="${value === '私密' ? '已填写 · 留空不改' : '私密：只存加密后的值'}">`;
  else if (f.type === 'longtext') ctl = `<textarea id="${id}" class="field kta" name="${f.key}" rows="2"${req}>${esc(value ?? '')}</textarea>`;
  else if (f.type === 'select') ctl = `<select id="${id}" class="field" name="${f.key}"><option value=""></option>${f.options.choices.map(c => `<option ${c === value ? 'selected' : ''}>${esc(c)}</option>`).join('')}</select>`;
  else if (f.type === 'multiselect') ctl = `<select id="${id}" class="field" name="${f.key}" multiple>${f.options.choices.map(c => `<option ${(value || []).includes(c) ? 'selected' : ''}>${esc(c)}</option>`).join('')}</select>`;
  else if (f.type === 'bool') ctl = `<input id="${id}" type="checkbox" name="${f.key}" ${value ? 'checked' : ''}>`;
  else if (f.type === 'money') ctl = `<input id="${id}" class="field" name="${f.key}" inputmode="decimal" value="${esc(value?.amount ?? '')}" placeholder="${esc(f.options.currency || 'CNY')}"${req}>`;
  else {
    const type = { date: 'date', datetime: 'datetime-local', number: 'number', url: 'url' }[f.type] || 'text';
    const v = f.type === 'datetime' && value ? String(value).slice(0, 16) : (value ?? '');
    ctl = `<input id="${id}" class="field" name="${f.key}" type="${type}" ${f.type === 'number' ? 'step="any"' : ''} value="${esc(v)}"${req}>`;
  }
  return `<div class="exf">${lab}${ctl}</div>`;
}
function readForm(form, c, editing) {
  const out = {};
  for (const f of c.fields) {
    const el = form.elements[f.key]; if (!el) continue;
    if (f.private) { if (el.value) out[f.key] = el.value; continue }
    if (f.type === 'bool') { out[f.key] = el.checked; continue }
    if (f.type === 'multiselect') { out[f.key] = [...el.selectedOptions].map(o => o.value); continue }
    const v = el.value.trim();
    if (!v) { if (editing) out[f.key] = null; continue }
    out[f.key] = f.type === 'number' ? Number(v) : f.type === 'money' ? { amount: v, currency: f.options.currency || 'CNY' } : v;
  }
  return out;
}
function rowModal(c, row) {
  const values = row ? Object.fromEntries(c.fields.map(f => [f.key, f.private ? (row.private.includes(f.key) ? '私密' : '') : row.values[f.key]])) : {};
  vModal(row ? '改一行 · ' + c.name : '加一行 · ' + c.name,
    `<div class="exset">${c.fields.map(f => inputFor(f, values[f.key])).join('')}</div>${row ? `<button type="button" class="link small" data-vdel style="align-self:flex-start;color:var(--rose)">删除这一行</button>` : ''}`,
    row ? '保存' : '加入',
    async form => {
      const vals = readForm(form, c, !!row);
      try {
        if (row) await API.patch('/v1/daily/rows/' + row.id, { version: row.version, values: vals });
        else await API.post(`/v1/daily/collections/${c.id}/rows`, { values: vals });
      } catch (x) { throw new Error(x.status === 409 ? '这一行刚被改过，关掉重开再改' : x.status === 422 ? '有一项格式不对：' + (x.message || '') : '没成功：' + (x.code || x.message)) }
      toast(row ? '已保存' : '已加入「' + c.name + '」'); await liveDaily();
    });
  document.querySelector('#vmodal [data-vdel]')?.addEventListener('click', () => {
    if (!confirm('删除这一行？')) return;
    document.getElementById('vmodal')?.remove();
    dailyThen(API.req('DELETE', '/v1/daily/rows/' + row.id), '已删除');
  });
}
async function stepUp() {
  return new Promise(resolve => {
    document.getElementById('vstep')?.querySelector('[data-vclose]')?.click();
    const dialog = vModal('再确认一次密码', `<p class="small muted" style="margin:0">这项操作需要最近确认过密码，5 分钟内不用再输。</p><div class="exf"><label class="small" for="vsu" style="width:60px">密码</label><input id="vsu" class="field" name="pw" type="password" autocomplete="current-password" required></div>`, '确认', async form => {
      const r = await fetch('/v1/auth/step-up', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': await API.session() }, body: JSON.stringify({ password: form.elements.pw.value }) });
      if (!dialog.isConnected) return;
      if (r.status !== 204) throw new Error('密码不对');
      LIVE.csrf = r.headers.get('X-CSRF-Token') || null; resolve(true);
    }, 'vstep');
    dialog.addEventListener('click', e => {
      if (e.target === dialog || e.target.closest('[data-vclose]')) resolve(false);
    });
  });
}
async function reveal(c, row) {
  let got;
  try { got = await API.post('/v1/daily/rows/' + row.id + '/reveal') }
  catch (x) {
    if (x.code !== 'step_up_required') { toast('没打开：' + (x.code || x.message)); return }
    if (!(await stepUp())) return;
    try { got = await API.post('/v1/daily/rows/' + row.id + '/reveal') } catch (y) { toast('没打开：' + (y.code || y.message)); return }
  }
  const items = c.fields.filter(f => f.private).map(f => `<div class="exf"><span class="small" style="width:96px">${esc(f.label)}</span><code style="user-select:all">${esc(got.values[f.key] ?? '（空）')}</code></div>`).join('');
  const d = vModal('私密字段 · ' + c.name, `<div class="exset">${items}</div><p class="small muted" style="margin:0">这次查看已记入审计。关掉后不会留在页面上。</p>`, '好', async () => {});
  setTimeout(() => d.remove(), 60000);
}
const FIELD_TYPES = [['text', '文本'], ['longtext', '长文本'], ['date', '日期'], ['datetime', '日期时间'], ['number', '数字'], ['money', '金额'], ['select', '单选'], ['multiselect', '多选'], ['url', '链接'], ['bool', '是否']];
function fieldRow(f, i) {
  return `<div class="exf" data-fi="${i}"><input class="field" name="label" value="${esc(f.label)}" placeholder="名称" style="width:120px" required maxlength="40">
    <select class="field" name="type" style="width:auto">${FIELD_TYPES.map(([k, n]) => `<option value="${k}" ${k === f.type ? 'selected' : ''}>${n}</option>`).join('')}</select>
    <input class="field" name="choices" value="${esc((f.options?.choices || []).join('，'))}" placeholder="选项，用逗号分开" style="width:160px">
    <label class="small"><input type="checkbox" name="private" ${f.private ? 'checked' : ''}> 私密</label>
    <label class="small"><input type="checkbox" name="expiry" ${f.expiry ? 'checked' : ''}> 到期</label>
    <input type="hidden" name="key" value="${esc(f.key)}"><button type="button" class="iconbtn sm" data-fdel aria-label="删掉这个字段">${ic('x', 12)}</button></div>`;
}
function fieldsModal(c) {
  const d = vModal('编辑字段 · ' + c.name, `<p class="small muted" style="margin:0">删掉的字段，各行里的值也会一起删掉。改成私密后，已有的值会加密保存，不再给 Bot。</p><div class="exset" data-flist>${c.fields.map(fieldRow).join('')}</div><button type="button" class="link small" data-fadd style="align-self:flex-start">${ic('plus', 12)}加字段</button>`, '保存字段', async form => {
    const fields = [...form.querySelectorAll('[data-fi]')].map((el, i) => {
      const get = n => el.querySelector(`[name="${n}"]`);
      const type = get('type').value, label = get('label').value.trim();
      const choices = get('choices').value.split(/[,，、]/).map(x => x.trim()).filter(Boolean);
      const old = c.fields.find(f => f.key === get('key').value);
      return { key: get('key').value || ('f' + Date.now().toString(36) + i), label, type, private: get('private').checked,
        expiry: get('expiry').checked && (type === 'date' || type === 'datetime'), required: old?.required || false,
        options: type === 'select' || type === 'multiselect' ? { choices } : type === 'money' ? { currency: old?.options?.currency || 'CNY' } : {} };
    });
    try { await API.req('PUT', `/v1/daily/collections/${c.id}/fields`, { version: c.version, fields }) }
    catch (x) { throw new Error(x.status === 409 ? '集合刚被改过，关掉重开' : '字段有误：选项至少一个、名称不能重复') }
    toast('字段已保存'); await liveDaily();
  });
  d.addEventListener('click', e => {
    if (e.target.closest('[data-fdel]')) e.target.closest('[data-fi]').remove();
    if (e.target.closest('[data-fadd]')) d.querySelector('[data-flist]').insertAdjacentHTML('beforeend', fieldRow({ key: '', label: '', type: 'text' }, d.querySelectorAll('[data-fi]').length));
  });
}
function customModal() {
  vModal('新集合 · 自定义', `<div class="exset"><div class="exf"><label class="small" for="vcn" style="width:60px">名称</label><input id="vcn" class="field" name="name" required maxlength="40" placeholder="例如：健身计划"></div>
    <div class="exf"><label class="small" for="vcf" style="width:60px">字段</label><input id="vcf" class="field" name="fields" required placeholder="用逗号分开：日期，项目，组数，备注"></div></div>
    <p class="small muted" style="margin:0">先都建成文本，建好后可以在「编辑字段」里改类型、设私密。</p>`, '建立', async form => {
    const labels = form.elements.fields.value.split(/[,，、]/).map(x => x.trim()).filter(Boolean).slice(0, 40);
    if (!labels.length) throw new Error('至少一个字段');
    const made = await API.post('/v1/daily/collections', { name: form.elements.name.value.trim(), fields: labels.map((l, i) => ({ key: 'f' + (i + 1), label: l.slice(0, 40), required: i === 0 })) })
      .catch(x => { throw new Error('没建成：' + (x.code || x.message)) });
    S.life.coll = made.id; S.life.vNew = false; DAILY.real = true; toast('已创建集合「' + made.name + '」'); await liveDaily();
  });
}
document.addEventListener('click', e => {
  const b = e.target.closest('[data-act]'); if (!b || !DAILY.on) return;
  const act = b.dataset.act;
  if (act === 'vTpl') {
    e.stopImmediatePropagation();
    const name = b.dataset.n;
    if (name === '自定义字段') { customModal(); return }
    const key = TPL_KEY[name] || { '日记 / 情绪': 'journal', '健康记录': 'health', '记账': 'ledger', '投递与面试': 'applications', '课程与成绩': 'courses', '旅行': 'travel' }[name];
    if (!key) { customModal(); return }
    dailyThen(API.post('/v1/daily/collections/from-template', { template_key: key }).then(made => { S.life.coll = made.id; S.life.vNew = false }), '已创建集合「' + name + '」；Bot 记下的相关内容会先进收件箱');
    return;
  }
  if (!['vOk', 'vNo', 'vAdd', 'vEdit', 'vReveal', 'vFields'].includes(act)) return;
  const c = VAULT.list.find(x => x.id === b.dataset.c); if (!c) return;   // 示例集合：交给原型
  e.stopImmediatePropagation();
  const row = b.dataset.i !== undefined ? VAULT.rows.get(c.id)?.[+b.dataset.i] : null;
  if (act === 'vAdd') rowModal(c);
  else if (act === 'vFields') fieldsModal(c);
  else if (act === 'vEdit' && row) rowModal(c, row);
  else if (act === 'vReveal' && row) reveal(c, row);
  else if (act === 'vOk' && row) dailyThen(API.post('/v1/daily/rows/' + row.id + '/confirm', { version: row.version }), '已确认');
  else if (act === 'vNo' && row) dailyThen(API.req('DELETE', '/v1/daily/rows/' + row.id), '已丢弃');
}, true);

/* 用数据生成文档（D-04）：交给档案员，作为日常群聊里的一个任务；只发已确认行的非私密字段 */
const _pfGenProto = pfGenModal;
pfGenModal = function () {
  if (VAULT.list.length) {
    const ids = new Set(VAULT.list.map(c => c.id));
    const picked = (S.life.gColls || []).filter(id => ids.has(id));
    S.life.gColls = picked.length ? picked : [S.life.coll && ids.has(S.life.coll) ? S.life.coll : VAULT.list[0].id];
    const tpls = pfTpls(S.life.gColls);
    if (!tpls.includes(S.life.pfT)) S.life.pfT = tpls[0];
  }
  const out = _pfGenProto();
  if (VAULT.list.length) {
    const go = document.querySelector('#pfgen [data-act="pfgSave"]'); if (go) go.textContent = '交给档案员写';
    const exp = document.querySelector('#pfgen .impbtns [data-act="toast"]'); if (exp) exp.hidden = true;
    const note = document.querySelector('#pfgen .pfprev p.small'); if (note) note.textContent = '每句的上标对应一条数据；没有依据的内容不会写进去。写好的文档会出现在日常群聊里。';
  }
  return out;
};
const _pfTplsProto = pfTpls;
pfTpls = function (picked) {
  if (!VAULT.list.length) return _pfTplsProto(picked);
  const own = VAULT.list.filter(c => (picked || []).includes(c.id)).flatMap(c => c.docs || []);
  return [...new Set([...own, '简历', '奖学金申请 · 个人事迹', '个人陈述', '获奖清单'])];
};
document.addEventListener('click', e => {
  const b = e.target.closest('[data-act="pfgSave"]'); if (!b || !VAULT.list.length) return;
  e.stopImmediatePropagation();
  const picked = S.life.gColls || [];
  const used = COLLS.filter(c => picked.includes(c.id)).flatMap(c => c.rows.map((r, i) => [r, c._ids?.[i]]).filter(([r]) => !r[4]));
  const boxes = [...document.querySelectorAll('#pfgen .pfuse input[type=checkbox]')];
  const rowIds = used.map(([, id], i) => boxes[i]?.checked === false ? null : id).filter(Boolean);
  if (!rowIds.length) { toast('至少勾一条数据'); return }
  const daily = LIVE.spaces?.daily;
  const bot = LIVE.bots.find(x => x.slug === 'archivist' && daily?.bot_ids.includes(x.id)) || LIVE.bots.find(x => daily?.bot_ids.includes(x.id));
  if (!daily?.group_id || !bot) { toast('日常群聊还没准备好，稍后再试'); return }
  const extra = (prompt('还有什么要求？（可空，例如：突出科研经历、控制在一页）') ?? null);
  if (extra === null) return;
  API.post('/v1/daily/doc-jobs', { template: S.life.pfT || '简历', instructions: extra.slice(0, 1000), collection_ids: picked, row_ids: rowIds, bot_id: bot.id, conversation_id: daily.group_id })
    .then(r => {
      document.getElementById('pfgen')?.remove();
      toast(`已交给${bot.name}：用 ${r.used_rows} 条数据写「${S.life.pfT || '简历'}」，写好会出现在日常群聊`);
      if (typeof refreshChat === 'function') refreshChat();
    }, x => toast(x.status === 422 ? '选中的数据里没有已确认的条目' : '没交出去：' + (x.code || x.message)));
}, true);
/* ---------- 真实数据层 · 第 5 期：例程（D-07 / D-08）----------
 * 例程 = M5 定时触发器：时间 + 专职 Bot + 要求，结果发到日常群聊。改动、运行都要近期确认过密码（和触发器一致）。
 * 有正式工作面后，以总览识别日常例程。原群聊的例程保留查看、停用、删除，避免误发。
 */
const ROUTINE = { list: [], templates: null, fires: new Map(), real: false };
const FOOTER_MARK = '\n\n（这是一个定时例程。';
const DOW = ['日', '一', '二', '三', '四', '五', '六'];
STK.fail = ['上次失败', 'bad2'];
function cronWords(cron) {
  const [m, h, dom, , dow] = (cron || '').split(' ');
  const t = `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
  if (dom !== '*' && dom) return `每月 ${dom} 号 ${t}`;
  if (dow === '1-5') return `工作日 ${t}`;
  if (dow === '0,6') return `周末 ${t}`;
  if (/^[0-6]$/.test(dow || '')) return `每周${DOW[+dow]} ${t}`;
  return `每天 ${t}`;
}
function dailyBotIds() { return LIVE.spaces?.daily?.bot_ids || [] }
function botBySlug(slug) { return LIVE.bots.find(b => b.slug === slug && dailyBotIds().includes(b.id)) }
function shortTime(iso) { const d = new Date(iso); return (ymd(d) === DTODAY ? '今天 ' : (d.getMonth() + 1) + '/' + d.getDate() + ' ') + hm(d) }
let routineRead=0, routinePreview, previewVisit=0;
function closeRoutinePreview() {
  ++previewVisit;
  routinePreview?.close();
  routinePreview = null;
}
async function previewRoutine(id) {
  closeRoutinePreview();
  const visit = previewVisit, uid = LIVE.uid, space = LIVE.spaces?.daily;
  const t = ROUTINE.list.find(row=>row.id===id);
  const current = () => visit===previewVisit && S.ws==='daily' && LIVE.uid===uid &&
    space && !space.hidden && space===LIVE.spaces?.daily && space.scope_id==='user:'+uid+'/domain:daily' &&
    space.group_id && t && space.bot_ids.includes(t.bot_id) && t.task_template.conversation_id===space.group_id &&
    ROUTINE.list.some(row=>row.id===id && row.version===t.version && row.bot_id===t.bot_id);
  if (!current()) return;
  try {
    const {mount} = await import('/studio/routine-preview.js?v=__ROUTINE_PREVIEW_TAG__');
    if (current()) routinePreview = mount({API,uid,t,current,esc,ic,toast,STEPK});
  } catch { if (current()) toast('无法加载试运行，请稍后重试') }
}
function resetRoutines() {
  closeRoutinePreview();
  ++routineRead;
  ROUTINE.real=false; ROUTINE.list=[]; ROUTINE.fires.clear();
  ROUTINE.templates=null; RTPL.length=0; ROUT.length=0;
}
async function currentRoutines(space,current) {
  if (!space.bot_ids.length) return [];
  const state=automationLoad('daily');
  await state?.ready;
  if (!current()) return [];
  const allowed=state?.data && new Map(state.data.items.filter(i=>i.source==='routine').map(i=>[i.id,i.bot_id]));
  if (allowed?.size===0 || !allowed && !space.group_id) return [];
  const rows=[];
  let after='';
  do {
    const page=await API.get('/v1/triggers?limit=200'+(after?'&after='+after:''));
    if (!current()) return [];
    if (!Array.isArray(page) || page.length>200) throw Error();
    for (const t of page) {
      if (!researchId(t?.id) || t.id<=after) throw Error();
      after=t.id;
      if (t.kind==='schedule' && space.bot_ids.includes(t.bot_id) && automationBotKey(t.bot_id) &&
          researchId(t.task_template?.conversation_id) &&
          (allowed?allowed.get(t.id)===t.bot_id:t.task_template.conversation_id===space.group_id)) rows.push(t);
    }
    if (page.length<200 || rows.length===allowed?.size) break;
  } while (current());
  return rows;
}
async function liveRoutines() {
  const space=LIVE.spaces?.daily, owner=LIVE.uid, read=++routineRead;
  const current=()=>read===routineRead && owner===LIVE.uid && space===LIVE.spaces?.daily;
  if (!space) return;
  if (!ROUTINE.templates) {
    const templates=await API.get('/v1/daily/routine-templates').catch(() => null);
    if (!current()) return;
    ROUTINE.templates=templates;
    if (ROUTINE.templates) {
      RTPL.length = 0;
      for (const t of ROUTINE.templates) RTPL.push([t.name, 'clock', `${t.when} · ${BOT[LIVE.keyOf[botBySlug(t.bot_slug)?.id]]?.n || '日程助手'} · ${t.instructions.slice(0, 40)}…`]);
    }
  }
  const rows=await currentRoutines(space,current).catch(()=>null);
  if (!current()) return;
  ROUTINE.error=rows===null;
  ROUTINE.list=rows || [];
  ROUTINE.real=ROUTINE.list.length>0;
  if (space.id || ROUTINE.real) ROUT.length=0;
  if (!ROUTINE.real) return;
  for (const t of ROUTINE.list) {
    const desc = (t.task_template.description || '').split(FOOTER_MARK)[0];
    const st = !t.enabled ? 'off' : t.last_result === 'failed' ? 'fail' : t.last_fired_at ? 'ok' : 'idle';
    const prior=t.task_template.conversation_id!==space.group_id;
    ROUT.push({ id: t.id, n: t.name, tpl: prior?'原日常群聊':'定时例程', _prior:prior, bot: LIVE.keyOf[t.bot_id], trig: ['time', cronWords(t.spec.cron)], mode: 'auto', st,
      last: t.last_fired_at ? `${shortTime(t.last_fired_at)} · ${{ queued: '已交给 Bot', done: '完成', failed: '失败', skipped: '跳过', cancelled: '取消' }[t.last_result] || ''}` : '还没运行',
      out: 'none', _real: true, _desc: desc,
      steps: [['collect', '读取你的日程、待办、收件箱和共享给它的集合'], ['generate', desc.slice(0, 90) + (desc.length > 90 ? '…' : '')], ['send', prior?'收件人为原日常群聊，未切换到当前群聊。':'结果发到日常群聊；需要你决定的事放进收件箱']] });
  }
  if (!ROUT.some(r => r.id === S.life.rt)) S.life.rt = ROUT[0].id;
}
const _liveDailyRoutines = liveDaily;
liveDaily = async function () { await _liveDailyRoutines(); if (DAILY.on) { await liveRoutines(); render() } };
async function stepped(work) {
  try { return await work() } catch (x) {
    if (x.code !== 'step_up_required') throw x;
    if (!(await stepUp())) throw Object.assign(new Error('cancelled'), { code: 'cancelled' });
    return await work();
  }
}
async function createRoutine(d) {
  const bot = botBySlug(d.bot_slug) || botBySlug('scheduler');
  const group = LIVE.spaces?.daily?.group_id;
  if (!bot || !group) { toast('日常群聊还没准备好，稍后再试'); return }
  try {
    const made = await stepped(() => API.post('/v1/triggers', { bot_id: bot.id, name: d.name.slice(0, 120), kind: 'schedule',
      spec: { cron: d.cron, timezone: DAILY.tz, catch_up: 'last' }, task_template: { title: d.name.slice(0, 200), description: d.description, conversation_id: group } }));
    S.life.rt = made.id; S.life.rtView = 'run';
    toast(`已建例程「${d.name}」：${d.when} 由${bot.name}执行，结果发到日常群聊`);
    await liveDaily();
  } catch (x) { if (x.code !== 'cancelled') toast('没建成：' + (x.code || x.message)) }
}
function routineEditHtml(t) {
  const r = ROUT.find(x => x.id === t.id);
  if (r._prior) return `<div class="bform"><p class="small muted">原日常群聊的例程仅能查看、停用或删除。若要发往当前群聊，请新建例程。</p>
    <button class="btn sm2" data-act="rtDel" data-id="${t.id}">删除例程</button></div>`;
  const opts = dailyBotIds().map(id => LIVE.bots.find(b => b.id === id)).filter(Boolean).map(b => `<option value="${b.id}" ${b.id === t.bot_id ? 'selected' : ''}>${esc(b.name)}</option>`).join('');
  return `<form class="bform" data-rtform="${t.id}">
    <label class="exf"><span style="width:80px">名称</span><input class="field" name="name" value="${esc(t.name)}" maxlength="60" required style="max-width:320px"></label>
    <label class="exf"><span style="width:80px">时间</span><input class="field" name="when" value="${esc(r.trig[1])}" placeholder="每天 8 点 / 每周五下午 4 点半 / 每月 1 号 9 点" style="max-width:320px"></label>
    <label class="exf"><span style="width:80px">执行者</span><select class="field" name="bot" style="width:auto">${opts}</select></label>
    <label class="exf" style="align-items:flex-start"><span style="width:80px">要求</span><textarea class="field kta" name="desc" rows="4" maxlength="6000" style="max-width:520px">${esc(r._desc)}</textarea></label>
    <p class="small muted">例程以「无人值守」运行：Bot 只读你的日程、待办、收件箱和共享给它的集合，写好的结果发到日常群聊；要你决定的事放进收件箱，不会替你提交、发送或付款。</p>
    <div style="display:flex;gap:8px"><button class="btn primary sm2" type="submit">保存</button><button class="btn sm2" type="button" data-act="rtDel" data-id="${t.id}" style="color:var(--rose)">删除例程</button></div></form>`;
}
function routineHistHtml(id) {
  const fires = ROUTINE.fires.get(id);
  if (!fires) return '<p class="small muted">读取中…</p>';
  if (!fires.length) return '<p class="small muted">还没运行过。点「现在运行」试一次。</p>';
  const label = { queued: ['已交给 Bot', 'run'], done: ['完成', 'run'], failed: ['失败', 'bad2'], skipped: ['跳过', ''], cancelled: ['取消', ''] };
  return `<ul class="mlog">${fires.map(f => `<li><span class="small muted num">${shortTime(f.fired_at)}</span><span class="pill2 ${label[f.outcome]?.[1] || ''}">${label[f.outcome]?.[0] || f.outcome}</span><span class="small">${f.dedupe_key.startsWith('manual:') ? '手动运行' : '按时运行'}</span></li>`).join('')}</ul>`;
}
const _routinesPanel = PANEL_EXTRA.routines;
PANEL_EXTRA.routines = function () {
  // 刚建好的例程可能还没进列表：这一帧先显示第一个，但不改掉选中项
  const keep = S.life.rt;
  if (!ROUT.some(r => r.id === keep) && ROUT.length) S.life.rt = ROUT[0].id;
  const html = _routinesPanel();
  const t = ROUTINE.list.find(x => x.id === S.life.rt);
  S.life.rt = keep;
  if (!t) return html;
  const v = S.life.rtView;
  if (v === 'edit') return html.replace(/<div class="bform">[\s\S]*?<\/div>(?=<\/div><\/div><\/div>$)/, '') .replace(/<\/div><\/div><\/div>$/, routineEditHtml(t) + '</div></div></div>');
  if (v === 'hist') {
    if (!ROUTINE.fires.has(t.id)) API.get(`/v1/triggers/${t.id}/fires?limit=30`).then(f => { ROUTINE.fires.set(t.id, f); renderMain() }, () => {});
    return html.replace(/<ul class="mlog">[\s\S]*<\/ul>/, routineHistHtml(t.id));
  }
  return html.replace(/<div class="rtout">[\s\S]*<\/div><\/div><\/div><\/div>$/, `<div class="rtout"><div class="row"><b>${esc(ROUT.find(x => x.id === t.id).last)}</b></div><p class="small muted">下次：${t.enabled ? (t.next_fire_at ? shortTime(t.next_fire_at) : '待安排') : '已关闭'} · 结果在${t.task_template.conversation_id!==LIVE.group.daily?'原':''}日常群聊里看；「运行记录」里有每次的情况。</p></div></div></div></div>`);
};
document.addEventListener('submit', e => {
  const f = e.target.closest && e.target.closest('[data-rtform]'); if (!f) return;
  e.preventDefault(); e.stopImmediatePropagation();
  const t = ROUTINE.list.find(x => x.id === f.dataset.rtform); if (!t) return;
  (async () => {
    const changes = { version: t.version };
    const name = f.elements.name.value.trim(); if (name && name !== t.name) changes.name = name;
    const desc = f.elements.desc.value.trim();
    const footer = (t.task_template.description || '').includes(FOOTER_MARK) ? FOOTER_MARK + (t.task_template.description.split(FOOTER_MARK)[1] || '') : '';
    changes.task_template = { ...t.task_template, title: (name || t.name).slice(0, 200), description: (desc + footer).slice(0, 8000) };
    const when = f.elements.when.value.trim();
    if (when && when !== cronWords(t.spec.cron)) {
      const d = await API.post('/v1/daily/routines/parse', { text: when + ' 例程' }).catch(() => null);
      if (!d) { toast('时间没看懂：试试「每天 8 点」「每周五下午 4 点半」'); return }
      changes.spec = { ...t.spec, cron: d.cron, timezone: DAILY.tz };
    }
    if (f.elements.bot.value !== t.bot_id) { toast('换执行者：先删掉再用新的 Bot 建一个'); }
    try { await stepped(() => API.patch('/v1/triggers/' + t.id, changes)); toast('已保存'); S.life.rtView = 'run'; await liveDaily() }
    catch (x) { if (x.code !== 'cancelled') toast(x.status === 409 ? '例程刚被改过，已刷新' : '没保存：' + (x.code || x.message)); liveDaily() }
  })();
}, true);
document.addEventListener('change', e => {
  const c = e.target.closest && e.target.closest('.rtOn'); if (!c) return;
  const t = ROUTINE.list.find(x => x.id === c.dataset.id); if (!t) return;
  if (c.checked && t.task_template.conversation_id!==LIVE.group.daily) { c.checked=false; return }
  stepped(() => API.patch('/v1/triggers/' + t.id, { version: t.version, enabled: c.checked }))
    .then(() => { toast(c.checked ? '已开启' : '已关闭，不会再按时运行'); liveDaily() }, x => { if (x.code !== 'cancelled') toast('没改成：' + (x.code || x.message)); liveDaily() });
}, true);
document.addEventListener('click', e => {
  const b = e.target.closest('[data-act]'); if (!b) return;
  const act = b.dataset.act;
  if (LIVE.spaces?.daily?.id && (!DAILY.on || act==='rtTpl' && !ROUTINE.templates) &&
      ['rtNl','rtTpl','rtRun','rtDel'].includes(act)) {
    e.stopImmediatePropagation(); toast('例程暂不可用，请稍后重试'); return;
  }
  if (!DAILY.on) return;
  if (act === 'rtTpl' && ROUTINE.templates) {
    e.stopImmediatePropagation();
    const t = ROUTINE.templates.find(x => x.name === b.dataset.n);
    if (t) createRoutine(t);
    return;
  }
  if (act === 'rtNl') {
    e.stopImmediatePropagation();
    const v = document.getElementById('rtNl')?.value.trim(); if (!v) { toast('先说一句：什么时候、让谁做什么'); return }
    API.post('/v1/daily/routines/parse', { text: v }).then(d => {
      const bot = botBySlug(d.bot_slug) || botBySlug('scheduler');
      if (confirm(`建这个例程？\n\n${d.when} · ${bot ? bot.name : '日程助手'}\n${d.instructions}\n\n结果会发到日常群聊。`)) createRoutine(d);
    }, () => toast('没看懂时间：试试「每天早上 8 点…」「每周五下午 4 点半…」「每月 1 号…」'));
    return;
  }
  const t = ROUTINE.list.find(x => x.id === b.dataset.id);
  if (!t) {
    if (LIVE.spaces?.daily?.id && act==='rtRun') e.stopImmediatePropagation();
    return;
  }
  if (act === 'rtDry') {
    e.stopImmediatePropagation();
    void previewRoutine(t.id);
  } else if (act === 'rtRun') {
    e.stopImmediatePropagation();
    if (t.task_template.conversation_id!==LIVE.group.daily) return;
    stepped(() => API.post(`/v1/triggers/${t.id}/fire`)).then(() => { toast('已开始运行，结果会发到日常群聊'); ROUTINE.fires.delete(t.id); liveDaily() }, x => { if (x.code !== 'cancelled') toast('没运行：' + (x.code || x.message)) });
  } else if (act === 'rtDel') {
    e.stopImmediatePropagation();
    if (!confirm(`删除例程「${t.name}」？`)) return;
    stepped(() => API.req('DELETE', `/v1/triggers/${t.id}?version=${t.version}`)).then(() => { toast('已删除'); S.life.rt = null; liveDaily() }, x => { if (x.code !== 'cancelled') toast('没删掉：' + (x.code || x.message)) });
  }
}, true);
(function kickRoutines(tries) {
  if (DAILY.on && LIVE.spaces) { liveRoutines().then(render, () => {}); return }
  if (tries < 60) setTimeout(() => kickRoutines(tries + 1), 500);
})(0);
/* 日历同步（D-06）：订阅链接让手机日历自己提醒；导入 .ics 文件 */
async function syncModal() {
  const st = await API.get('/v1/daily/calendar-feed').catch(() => ({ active: false }));
  const d = vModal('日历同步', `<div class="exset">
    <b class="small">订阅到手机日历</b>
    <p class="small muted" style="margin:0">生成一个只读订阅链接，加到 iPhone / 安卓 / Outlook / Google 日历后，日程和有截止时间的待办会自动同步，提醒由手机日历按时弹出。链接只显示一次；泄露了就「换一个」，旧链接立刻失效。集合里的内容不会出现在订阅里。</p>
    <p class="small" data-feedst>${st.active ? `已开启 · ${st.last_used_at ? '上次被日历读取 ' + shortTime(st.last_used_at) : '还没有日历来读取'}` : '还没有订阅链接'}</p>
    <div style="display:flex;gap:8px;flex-wrap:wrap"><button type="button" class="btn sm2" data-feedmk>${st.active ? '换一个链接' : '生成订阅链接'}</button>${st.active ? '<button type="button" class="btn sm2" data-feedrm style="color:var(--rose)">关闭订阅</button>' : ''}</div>
    <div data-feedurl hidden><input class="field" readonly style="width:100%;font-size:12px"><p class="small muted" style="margin:4px 0 0">复制后在手机日历里选「添加订阅日历」。webcal 链接可直接点开：<a data-webcal href="#">用日历打开</a></p></div>
    <hr style="border:0;border-top:1px solid var(--line);margin:6px 0">
    <b class="small">导入 .ics 文件</b>
    <p class="small muted" style="margin:0">从其他日历导出的 .ics；同一事件重复导入会跳过。重复日程只导入第一次。</p>
    <input type="file" accept=".ics,text/calendar" data-icsfile></div>`, '完成', async () => {});
  const show = url => { const box = d.querySelector('[data-feedurl]'); box.hidden = false; box.querySelector('input').value = url; box.querySelector('[data-webcal]').href = url.replace(/^https?:/, 'webcal:'); box.querySelector('input').select() };
  d.querySelector('[data-feedmk]').addEventListener('click', async () => {
    try { const r = await stepped(() => API.post('/v1/daily/calendar-feed')); show(r.url); d.querySelector('[data-feedst]').textContent = '已开启 · 新链接（旧链接已失效）'; navigator.clipboard?.writeText(r.url).then(() => toast('链接已复制'), () => {}) }
    catch (x) { if (x.code !== 'cancelled') toast('没生成：' + (x.code || x.message)) }
  });
  d.querySelector('[data-feedrm]')?.addEventListener('click', async () => {
    if (!confirm('关闭订阅？已经加到手机里的日历会停止更新。')) return;
    try { await stepped(() => API.req('DELETE', '/v1/daily/calendar-feed')); toast('已关闭订阅'); d.remove() } catch (x) { if (x.code !== 'cancelled') toast('没关掉：' + (x.code || x.message)) }
  });
  d.querySelector('[data-icsfile]').addEventListener('change', async e => {
    const file = e.target.files?.[0]; if (!file) return;
    if (file.size > 2_000_000) { toast('文件超过 2 MB'); return }
    try {
      const r = await API.post('/v1/daily/calendar/import', { ics: await file.text(), tz: DAILY.tz });
      toast(`导入 ${r.imported} 个日程` + (r.skipped ? `，跳过 ${r.skipped} 个重复` : '') + (r.recurring ? `；${r.recurring} 个重复日程只导入了第一次` : ''));
      DAILY.real = true; await liveDaily();
    } catch (x) { toast(x.status === 422 ? '这不是能读的 .ics 文件' : '没导入：' + (x.code || x.message)) }
  });
}
document.addEventListener('click', e => {
  const b = e.target.closest('[data-act="dSync"]'); if (!b || !DAILY.on) return;
  e.stopImmediatePropagation(); syncModal();
}, true);

/* 目标（DS-2）：风险是算出来的；拆待办 / 排时间 / 起草检查交给日程助手，建议回到收件箱 */
DAILY.checkins = [];
const _liveDailyGoals = liveDaily;
liveDaily = async function () {
  await _liveDailyGoals();
  if (DAILY.on && DAILY.real) { DAILY.checkins = await API.get('/v1/daily/checkins?limit=4').catch(() => []) || []; render() }
};
function mondayOf(day) { const d = pd(day); const back = (d.getDay() + 6) % 7; return ymd(new Date(d.getTime() - back * 864e5)) }
const _goalAdviceProto = goalAdvice;
goalAdvice = function (g) {
  const real = DAILY.goals.get(g.id); if (!real) return _goalAdviceProto(g);
  const pct = Math.round(real.progress * 100);
  if (real.days_left == null) return `「${esc(real.title)}」进度 ${pct}%。给它定个截止日期，日程助手就能算出是否落后。`;
  if (!real.milestones.length) return `「${esc(real.title)}」还剩 ${real.days_left} 天。先加几个里程碑，进度才算得出来。`;
  const late = real.late_days;
  const pace = late == null ? '还没有进度，算不出速度' : late > 0 ? `按现在的速度会晚 ${late} 天` : late < 0 ? `按现在的速度会提前 ${-late} 天` : '正好赶上';
  return `日程助手：「${esc(real.title)}」还剩 ${real.days_left} 天、进度 ${pct}%（按时间应到 ${Math.round((real.expected_progress || 0) * 100)}%），${pace}。点「排进日历」让它按你的空档排几个时间块。`;
};
const _weekTextProto = weekText;
weekText = function () {
  if (!DAILY.real) return _weekTextProto();
  const now = DAILY.checkins.find(c => c.week === mondayOf(DTODAY));
  return now ? now.text : '';
};
function askScheduler(goalId, kind, extra) {
  const daily = LIVE.spaces?.daily;
  const bot = botBySlug('scheduler');
  if (!daily?.group_id || !bot) { toast('日常群聊还没准备好'); return }
  API.post(`/v1/daily/goals/${goalId}/ask`, { kind, bot_id: bot.id, conversation_id: daily.group_id, tz: DAILY.tz, ...extra })
    .then(() => toast({ split: '已交给日程助手拆分，拆好的待办会进收件箱等你确认', plan: '已交给日程助手排时间，时间块会进收件箱等你确认', weekly: '日程助手在日常群聊里起草本周检查' }[kind]),
      x => toast('没交出去：' + (x.code || x.message)));
}
document.addEventListener('click', e => {
  const b = e.target.closest('[data-act]'); if (!b || !DAILY.on || !DAILY.real) return;
  const act = b.dataset.act;
  if (!['gSplit', 'gMs', 'gPlan', 'gWeek', 'gMsEdit'].includes(act)) return;
  const g = GOALS.find(x => x.id === S.life.goal) || GOALS[0]; const real = g && DAILY.goals.get(g.id);
  if (!real) return;
  e.stopImmediatePropagation();
  const stone = b.dataset.i !== undefined ? g.ms[+b.dataset.i] : null;
  if (act === 'gSplit' && stone?._id) askScheduler(real.id, 'split', { milestone_id: stone._id });
  else if (act === 'gPlan') askScheduler(real.id, 'plan');
  else if (act === 'gMs') {
    const title = (prompt('里程碑：一句话（例如：完成消融实验）') || '').trim(); if (!title) return;
    const due = (prompt('截止日期（YYYY-MM-DD，可空）') || '').trim();
    dailyThen(API.post(`/v1/daily/goals/${real.id}/milestones`, { title: title.slice(0, 120), ...(/^\d{4}-\d{2}-\d{2}$/.test(due) ? { due } : {}) }), '已加里程碑');
  } else if (act === 'gMsEdit' && stone?._id) {
    const v = prompt(`「${stone.t}」进度（0–100）`, String(Math.round(stone.p * 100))); if (v === null) return;
    const n = Math.max(0, Math.min(100, Number(v))); if (Number.isNaN(n)) return;
    dailyThen(API.patch('/v1/daily/milestones/' + stone._id, { version: stone._ver, progress: n / 100, ...(n >= 100 ? { state: 'done' } : n > 0 ? { state: 'run' } : {}) }), '已更新进度');
  } else if (act === 'gWeek') {
    const text = document.getElementById('wkIn')?.value.trim();
    if (!text) { askScheduler(real.id, 'weekly'); return }
    dailyThen(API.req('PUT', '/v1/daily/checkins/' + mondayOf(DTODAY), { text: text.slice(0, 1000) }), '已记录本周检查');
  }
}, true);
/* ---------- 真实数据层 · 学习面（L-01 / L-02）----------
 * 学习空间 → 课程；知识点按已懂 / 主干 / 其余分组；已接受的联系画在网上，AI 候选进「挂接」。
 * 资料由学习教练抽取（群聊任务），候选按你的接入设置自动接入或等你确认。没有学习空间时保留原型示例。
 */
const LEARN = { on: false, refresh: 0, spaces: [], graphs: new Map(), sources: new Map() };
/*@START_LEARNING@*/
const LT_CODE = { 前置: 'pre', 因果: 'cause', 组成: 'part', 类比: 'ana', 对立: 'con', 举例: 'ex' };
const LT_NAME = { pre: '前置', cause: '因果', part: '组成', ana: '类比', con: '对立', ex: '举例', undecided: '待定' };
const LEARN_SAMPLE = Object.assign({}, COURSES);

// 专职分工只绑定已配置的 Bot。普通会话、设备进程和模拟团队均不是职能任务。
const DUTY_ROLES = { collect: 'learning.extract', outline: 'learning.outline', write: 'learning.write',
  visual: 'learning.visual', voice: 'learning.voice', check: 'learning.check' };
const DUTY_GOALS = { interview: '面试', research: '科研入门', work: '工作上手', hobby: '兴趣' };
const DUTY_STATE = { queued: '排队', running: '进行中', waiting: '等待', paused: '已暂停',
  failed: '失败', cancelled: '已取消', done: '已完成', awaiting_approval: '等你批准', generating: '生成中' };
const DUTY = { assigned: null, books: [], tasks: [], detail: null, busy: false, refresh: 0, failed: false };
LIVE.bookTitle = () => DUTY.books.find(b => b.id === S.bk.id)?.title;
// Any bot of the owner can hold a duty; only a member of the workspace has a chat in it.
const dutyBot = id => LIVE.bots.find(b => b.id === id);
const dutyMember = id => learnBots()?.bot_ids.includes(id) ? dutyBot(id) : undefined;
const dutyLabel = id => {
  const b = dutyBot(id);
  if (!b) return id ? 'Bot 已不可用' : '未分配';
  const primary = b.model_profiles?.chat?.[0]?.model;
  const route = b.runtime?.kind === 'acp' ? agentAt(b.runtime) : '内置模型 · ' + (primary || '默认');
  return b.name + ' · ' + route + (b.status === 'active' ? '' : '（不可用）');
};
/* Nobody is there to approve a start in the background: a duty on a device needs it allowed beforehand,
 * or the task fails at once (gateway/duty_acp.py). The folder grant is checked by the server only. */
function dutyReady(b) {
  const mode = b.permission_mode, at = b.runtime?.device_id;
  if (b.runtime?.kind !== 'acp' || !mode) return true;
  const rules = (mode.rules || []).filter(r => r.class === 'agent.elevate' && !r.scope && (!r.device || r.device === at));
  const rule = rules.find(r => r.device) || rules[0];
  return rule ? rule.decision === 'allow' : ['autopilot_within_limits', 'full_trust'].includes(mode.preset);
}
/* The choices for a duty: members first, then the owner's local agents and the bots of other workspaces. */
function dutyChoices(id, label = dutyLabel) {
  const local = b => b.runtime?.kind === 'acp', member = b => !!dutyMember(b.id);
  const some = LIVE.bots.filter(b => b.status === 'active' || b.id === id);
  return [['学习成员', some.filter(member)], ['本地 Agent', some.filter(b => !member(b) && local(b))],
    ['其他工作面的 Bot', some.filter(b => !member(b) && !local(b))]].map(([title, bots]) => bots.length ? `<optgroup label="${title}">${
    bots.map(b => `<option value="${esc(b.id)}" ${b.id === id ? 'selected' : ''} ${b.status !== 'active' ? 'disabled' : dutyReady(b) ? '' : 'data-ask'}>${esc(label(b.id))}${dutyReady(b) ? '' : ' · 选它时允许自动启动'}</option>`).join('')}</optgroup>` : '').join('');
}
// Choosing an agent that would have to ask first settles that on the spot: the start and its folder, then the choice.
addEventListener('change', e => {
  const select = e.target, id = select.selectedOptions?.[0]?.hasAttribute('data-ask') && select.value, bot = id && dutyBot(id);
  if (!bot) return;
  e.stopImmediatePropagation();
  select.value = [...select.options].find(o => o.defaultSelected)?.value || '';
  const { device_id: device, cwd: root } = bot.runtime, path = `/v1/devices/${device}/folder-grants`;
  vModal(`让 ${bot.name} 自动启动？`, `<p class="small" style="margin:0;overflow-wrap:anywhere">分工在后台进行，没法临时问你。允许后，${esc(bot.name)} 可以在${LIVE.hosts?.[device] ? `「${esc(LIVE.hosts[device])}」` : '它的设备'}的 <code>${esc(root || '')}</code> 里自己启动，聊天里启动时也不再问你。</p>
    <p class="small muted" style="margin:0">写文件、运行命令等其他操作照旧按它的权限来。随时可以在它的「能力与权限」里改回。</p>`, '允许并选它', async () => {
    try {
      await stepped(async () => {
        if (!(await API.get(path)).some(g => g.op_class === 'agent' && g.root === root && !g.uses_left && (!g.bot_id || g.bot_id === id))) await API.post(path, { root, op_class: 'agent', bot_id: id });
        const now = await API.get('/v1/bots/' + id), mode = now.permission_mode;
        const rules = (mode.rules || []).filter(r => r.class !== 'agent.elevate' || r.scope || r.device && r.device !== device);
        Object.assign(bot, await API.req('PATCH', '/v1/bots/' + id, { version: now.version, permission_mode: { ...mode, rules: [...rules, { class: 'agent.elevate', device, decision: 'allow' }] } }));
      });
    } catch (x) { throw Error(x.code === 'cancelled' ? '没有确认身份，设置没有改变' : `没有改成，请到 ${bot.name} 的「能力与权限」里检查`) }
    for (const o of document.querySelectorAll('option[data-ask]')) if (o.value === id) { o.removeAttribute('data-ask'); o.text = o.text.replace(/ · 选它时.*/, '') }
    if (!select.isConnected) return;
    select.value = id; select.dispatchEvent(new Event('change', { bubbles: true }));
  }, 'duty-allow');
}, true);
const dutyOptions = id => `<option value="">未分配</option>${
  id && !dutyBot(id) ? `<option selected disabled value="${esc(id)}">Bot 已不可用</option>` : ''}${dutyChoices(id)}`;
const dutyTeam = () => Object.fromEntries(ROLES.map(([role]) => [role, DUTY.assigned?.[DUTY_ROLES[role]] || '']));
const dutyFace = id => BOT[LIVE.keyOf[id]]?.f || '';
const dutyChips = team => [...new Set(Object.values(team).filter(Boolean))].map(id =>
  `<span class="agc kb-bot sm">${dutyFace(id)}${esc(dutyLabel(id))}</span>`).join('');
const dutyBook = b => ({ ...b, date: b.created_at?.slice(5,10) || '', kind: DUTY_GOALS[b.goal],
  cv: [b.title.slice(0,8), '学习笔记'], cvs: DUTY_GOALS[b.goal], color: '#d9a441', ink: '#2d2204', motif: 'disk' });
async function dutyHistory(assigned) {
  const records = await API.get('/v1/tasks?limit=100');
  // The tasks index lacks kind. Titles can only nominate candidates; the typed endpoint verifies each one.
  const candidates = records.filter(t => !t.conversation_id && Object.hasOwn(assigned, t.title) && t.title.startsWith('learning.')).slice(0, 24);
  const tasks = await Promise.all(candidates.map(async row => {
    try {
      const task = await API.get('/v1/duties/tasks/' + row.id);
      if (task.id === row.id && task.duty === row.title && task.bot_id === row.bot_id)
        return { ...task, created_at: row.created_at };
    } catch (err) { if (err.status !== 404) throw err }
    return null;
  }));
  return tasks.filter(Boolean);
}
async function liveDuties() {
  const version = ++DUTY.refresh, owner = LIVE.uid;
  try {
    const [assigned, books] = await Promise.all([API.get('/v1/duties'), API.get('/v1/learning/shelf')]);
    // Load potentially sensitive drafts only when the collaboration log is open.
    const showLog = !!document.querySelector('.forge');
    const tasks = showLog ? await dutyHistory(assigned) : [];
    await learningOwner(owner);
    if (version !== DUTY.refresh || owner !== LIVE.uid) return;
    Object.assign(DUTY, { assigned, books: books.filter(b => b.status !== 'archived' && readerId(b.id)).map(dutyBook), tasks, failed: false });
    if (reader && !DUTY.books.some(b => b.id === reader.book.id && b.space_id === reader.book.space_id)) closeReader();
    if (!DUTY.books.some(b => b.id === S.bk.job)) S.bk.job = DUTY.books[0]?.id || null;
    if (showLog) await dutyDetail(S.bk.job);
  } catch (_) {
    if (version !== DUTY.refresh || owner !== LIVE.uid) return;
    Object.assign(DUTY, { failed: true, books: [], tasks: [], detail: null });
    closeReader();
  }
}
async function dutyDetail(id) {
  if (DUTY.detail?.book.id !== id) DUTY.detail = null;
  if (!id) return;
  const {refresh} = DUTY, owner = LIVE.uid;
  const detail = await API.get('/v1/learning/books/' + encodeURIComponent(id));
  await learningOwner(owner);
  if (refresh === DUTY.refresh && owner === LIVE.uid && S.bk.job === id && detail.book.id === id &&
      DUTY.books.some(b => b.id === id && b.space_id === detail.book.space_id)) DUTY.detail = detail;
}
async function assignDuties(team, original) {
  if (!DUTY.assigned || DUTY.failed) throw Error();
  const changed = Object.keys(team).filter(r => team[r] !== original[r]);
  if (!changed.length && !team.outline) return true;
  if (!changed.every(r => Object.hasOwn(DUTY_ROLES,r) && (!team[r] || dutyBot(team[r])?.status === 'active'))) throw Error();
  if (changed.some(r => original[r]) && !confirm('替换或移除专职 Bot 会影响所有学习空间，并取消原 Bot 的待执行职能任务。确定更改？')) return false;
  const current = await API.get('/v1/duties');
  if (Object.keys(team).some(r => (current[DUTY_ROLES[r]] || '') !== original[r])) throw Error();
  for (const r of changed) {
    const name = DUTY_ROLES[r], id = team[r] || null;
    await API.req('PUT', '/v1/duties/assignments/' + name, { bot_id: id });
    DUTY.assigned[name] = id;
    original[r] = team[r];
  }
  return true;
}
function dutyWizardStep() {
  if (nw.step === 2) return `${learningMaterials(nw.spaceId,nw.src)}
    <p class="small muted">按当前学习空间的主干生成章节。批准大纲后，写作 Bot 可读取此空间最近六份资料的摘录。</p>`;
  if (nw.step === 3) return `<table class="ptab rtab"><thead><tr><th>分工</th><th>交给谁</th><th>要你批准</th></tr></thead>
    <tbody>${ROLES.map(([r,n,d]) => `<tr><th scope="row"><b data-work="${DUTY_ROLES[r]}">${n}</b><small class="muted">${d}</small></th>
    <td><select class="field" data-act="nwAg" data-r="${r}">${dutyOptions(nw.team[r])}</select></td>
    <td>${r === 'outline' ? '必须' : '—'}</td></tr>`).join('')}</tbody></table>
    <p class="small muted">分工对所有学习空间生效。运行方式由所选 Bot 的配置决定，在设备上运行的 Bot 会等设备上线。选其他工作面的 Bot 不会把它加进学习群聊。</p>${LIVE.bots.every(dutyReady) ? '' :
      '<p class="small muted">分工在后台进行，没法临时问你。选本地 Agent 时会请你允许它自动启动。</p>'}`;
  return `<div class="nwsum">${coverSvg(dutyBook({ title: nw.topic, goal: nw.goalKey }),110)}<div><h3>${esc(nw.topic)}</h3>
    <p class="small muted">${nw.goal} · ${{quick:'速览',sys:'系统学',deep:'深入'}[nw.depth]} · 资料 ${nw.src.length} 份</p>
    <div class="agrow">${ROLES.map(([r,n]) => `<span class="small muted">${n}</span><span class="agc kb-bot sm">${dutyFace(nw.team[r])}${esc(dutyLabel(nw.team[r]))}</span>`).join('')}</div>
    <p class="small muted">${nw.canCreate ? '先创建章节大纲。若已指定大纲 Bot，将为每章提交草稿任务，写作须逐章批准。' : '先保存分工。导入资料并设置知识网主干后可生成章节。'}</p></div></div>`;
}
// A local agent finds the sources and proposes the outline (0020). Its window loads when it is wanted.
const dutyLead = () => `<div class="kbox ok2" style="margin:0"><b>不用先准备资料</b><p class="small" style="margin:4px 0 8px">让本地 Agent 上网、查你的论文，自己找资料并拟大纲，你看过再采用。</p>
  <button class="btn primary sm2" data-act="nwLead">${ic('search',14)}让 Agent 找资料、拟大纲</button></div>`;
const planWindow = () => import('/studio/learning-plan.js?v=__PLAN_TAG__').then(m => m.mountPlan({ LIVE, API, esc, ic, toast }));
// Several Bots read a section, a visual or a question; what the owner ticks goes back (0018 §7).
const councilWindow = (kind, id, after) => import('/studio/learning-council.js?v=__LEARN_COUNCIL_TAG__')
  .then(m => m.mountLearningCouncil({ LIVE, API, av, esc, ic, uiState, toast }).open({ kind, id, after }), () => toast('审议院没有打开，请重试'));
const councilButton = attrs => `<button class="btn sm2" ${attrs} title="请几个 Bot 从不同视角提意见">${ic('users',14)}审议院</button>`;
LIVE.readSection = async (place, section) => {
  await openLiveBook({ id: place.book_id, space_id: place.space_id }, place.chapter);
  for (let n = 0; n < 40; n++) {
    const at = document.querySelector(`[data-reader-council="${reader?.sections?.findIndex(s => s.id === section)}"]`);
    if (at) return at.scrollIntoView({ block: 'center' });
    await new Promise(next => setTimeout(next, 100));
  }
};
LIVE.planUsed = async (book, space) => {
  await liveLearning();
  S.ws = 'learning'; S.bk.job = book; if (COURSES[space]) S.lc = space;
  openPanel('forge'); render(); dutyAction();
};
function openDutyWizard() {
  if (!DUTY.assigned || DUTY.failed) return toast('无法加载专职分工，请稍后重试');
  const space = LEARN.spaces.find(s => s.id === S.lc);
  const graph = LEARN.graphs.get(S.lc);
  const canCreate = !!space && !!graph?.memberships.some(m => m.role === 'trunk' || space.trunk_order?.includes(m.node_id));
  nw = { real: true, step: 1, spaceId: space?.id, canCreate, topic: space?.title || '',
    goal: DUTY_GOALS[space?.kind] || '兴趣', depth: 'sys', team: dutyTeam(), original: dutyTeam(),
    src: LEARN.sources.get(space?.id) || [] };
  nwModal();
}
async function startDutyBook(form) {
  if (!await assignDuties(form.team, form.original)) return;
  if (!form.canCreate) { nw = null; nwModal(); toast('已保存分工，导入资料并设置主干后再生成'); return }
  const detail = await API.post('/v1/learning/books', { space_id: form.spaceId, title: form.topic,
    goal: form.goalKey, depth: form.depth === 'sys' ? 'system' : form.depth });
  nw = null; nwModal();
  S.bk.job = detail.book.id; S.ws = 'learning'; DUTY.detail = detail; openPanel('forge');
  if (form.team.outline) {
    for (const chapter of detail.chapters)
      await API.post('/v1/duties/tasks', { duty: 'learning.outline', target_id: chapter.id });
  }
  toast('已创建章节，大纲需要你逐章批准');
}

function dutyShelfItem(b) {
  return `<li class="tli"><span class="tld">${esc(b.date)}</span><button class="tlc" data-act="bkOpen" data-id="${b.id}">
    ${coverSvg(b,128)}<span class="tlt"><span class="tlk"><b class="kind">${b.kind}</b><span class="sbadge">${DUTY_STATE[b.status] || '—'}</span></span>
    <span class="tlh">${esc(b.title)}</span>${b.desc?`<span class="tlx">${esc(b.desc)}</span>`:''}
    <span class="tlf"><span class="small muted">当前分工</span><span class="agrow">${dutyChips(dutyTeam()) || '未分配'}</span></span></span></button></li>`;
}
function dutyLog(t) {
  const ref = t.status === 'done' && dutyMember(t.bot_id);
  const role = ROLES.find(([r]) => DUTY_ROLES[r] === t.duty)?.[1] ||
    ({ 'learning.rewrite':'改写', 'learning.questions':'出题' })[t.duty];
  const label = dutyFace(t.bot_id) + esc(dutyLabel(t.bot_id));
  const actions = t.status === 'done' && !t.feedback ? `<div class="fgact">${[['adopt','采纳'],['modify','提修改意见'],['reject','驳回']].map(([decision,name]) =>
    `<button class="btn sm2" data-act="dutyFeedback" data-id="${t.id}" data-decision="${decision}">${name}</button>`).join('')}</div>` : '';
  return `<li><span class="small muted">${esc(t.created_at.slice(5,16).replace('T',' '))}</span>
    ${ref ? `<button class="agc kb-bot sm" data-act="dutyReference" data-id="${t.id}" title="转到对话，仅填入私聊草稿">${label} ${ic('chat',11)}</button>` : `<span class="agc kb-bot sm">${label}</span>`}
    <div class="small" data-work="${esc(t.duty)}">${esc(role || t.duty)} · ${DUTY_STATE[t.status] || '—'}
    ${t.draft ? `<details><summary>查看草稿</summary><p style="overflow-wrap:anywhere">${esc(JSON.stringify(t.draft))}</p></details>` : ''}
    ${t.feedback ? esc(({adopt:'已采纳',modify:'已提修改意见',reject:'已驳回'})[t.feedback.decision] || '已反馈') : actions}</div></li>`;
}
function dutyOutline(c) {
  const pending = DUTY.tasks.some(t => t.subject.chapter_id === c.id && t.duty === 'learning.outline' &&
    ['running','waiting','paused','queued'].includes(t.status));
  const parts = (c.outline.parts || []).map(p => esc(p.heading) + ' · ' + esc(p.labels.join('、'))).join('<br>');
  const writer = DUTY.assigned['learning.write'];
  return `<div class="fgact"><div><b>${c.idx + 1}. ${esc(c.title)}</b><p class="small">${parts}</p>
    ${c.outline.missing?.length ? `<p class="small muted">缺少：${esc(c.outline.missing.join('、'))}</p>` : ''}
    <button class="btn primary sm2" data-act="dutyApprove" data-id="${c.id}" data-version="${c.version}" ${pending ? 'disabled' : ''}>${pending ? '等待 Bot 提交大纲' : writer ? '批准大纲，开始写' : '批准大纲'}</button></div></div>`;
}
function dutyForge() {
  if (!DUTY.assigned || DUTY.failed) return DUTY.failed ? uiState('error','加载分工失败，请重新打开') : uiState('loading','正在加载分工',{lines:5});
  const b = DUTY.books.find(book => book.id === S.bk.job);
  const chapters = DUTY.detail?.book.id === b?.id ? DUTY.detail?.chapters || [] : [];
  const team = dutyTeam();
  return `<div class="forge"><div class="fgtabs">${DUTY.books.map(book =>
    `<button aria-pressed="${book.id === b?.id}" data-act="fgJob" data-id="${book.id}">${esc(book.title)} <span class="small muted">${DUTY_STATE[book.status] || '—'}</span></button>`).join('')}</div>
    ${b ? `<div class="fghead">${coverSvg(b,70)}<div><b class="fgt">${esc(b.title)}</b><p class="small muted">${DUTY_STATE[b.status] || '—'}</p></div>
      ${chapters.some(readableChapter) ? `<button class="btn primary sm2" data-act="bkOpen" data-id="${esc(b.id)}" data-read>阅读已生成章节</button>` : ''}</div>` : ''}
    <ol class="lanes">${ROLES.map(([r,n,d], lane) => {
      const task = DUTY.tasks.find(t => t.duty === DUTY_ROLES[r] && ((b && t.subject.space_id === b.space_id) ||
        chapters.some(c => c.id === t.subject.chapter_id)));
      const state = task?.status === 'running' ? 'run' : task?.status === 'done' ? 'done' : 'queue';
      return `<li class="lane ${state}"><span class="lnum">${state === 'done' ? ic('check',14) : state === 'run' ? '<span class="dotpulse"></span>' : lane + 1}</span>
        <div class="lmain"><div class="row"><span class="lduty"><b data-work="${DUTY_ROLES[r]}">${n}</b><small class="muted">${d}</small></span>${task ? `<span class="pill2">${DUTY_STATE[task.status] || '—'}</span>` : ''}
        <label class="agsel"><span class="sr-only">${n}由谁做</span><select data-act="fgAgent" data-r="${r}">${dutyOptions(team[r])}</select></label></div>
        ${r === 'outline' ? chapters.filter(c => c.status === 'outline').map(dutyOutline).join('') : ''}</div></li>`;
    }).join('')}</ol>
    <div class="rcard"><b>${ic('history',14)} 协作记录 · 全部学习空间</b><ul class="fglog">${DUTY.tasks.map(dutyLog).join('') || '<li>暂无协作记录</li>'}</ul>
    <p class="small muted">点击 Bot 可引用到私聊草稿。反馈只记录到该 Bot 的记忆，批准大纲需单独操作。</p></div></div>`;
}
/*@END_LEARNING@*/
// The prototype shares one composer. Keep unsent text isolated across rooms and workspaces.
const roomDrafts = new Map();
let draftRoom = null;
function syncDraftRoom() {
  const input = document.getElementById('ask');
  const key = workspaceRoom(S.ws,S.conv[S.ws]);
  if (!input || key === draftRoom) return;
  if (draftRoom !== null) {
    if (input.value) roomDrafts.set(draftRoom, input.value);
    else roomDrafts.delete(draftRoom);
    input.value = roomDrafts.get(key) || '';
  }
  draftRoom = key;
}
/*@START_LEARNING@*/
async function dutyReference(task) {
  const ref = await API.get('/v1/duties/tasks/' + task.id + '/reference');
  const cid = LIVE.keyOf[task.bot_id];
  if (!dutyMember(task.bot_id) || task.status !== 'done' || ref.bot_id !== task.bot_id || !cid || cid === 'g' ||
      LIVE.idOf[cid] !== task.bot_id || !WS.learning.convs.some(c => c.id === cid)) throw Error();
  syncDraftRoom();
  S.ws = 'learning'; S.conv.learning = cid; S.asst = true; S.atab = 'chat'; S.fs = null;
  render();
  const input = document.getElementById('ask');
  input.value = (input.value ? input.value + '\n' : '') + ref.text;
  input.focus();
  await loadMessages('learning',cid);
}
async function dutyFeedback(task, decision) {
  if (!task || task.status !== 'done' || task.feedback) return;
  const note = decision === 'modify' ? prompt('修改意见会记入这个 Bot 的记忆（最多 500 字）') : '';
  if (note === null) return;
  if (decision === 'modify' && (!note.trim() || note.length > 500)) return toast('请填写 1 至 500 字的修改意见');
  await API.post('/v1/duties/tasks/' + task.id + '/feedback', { decision, note });
  toast('反馈已记录，未发布草稿');
}
async function dutyAction(work) {
  if (DUTY.busy) return;
  DUTY.busy = true;
  try { await work?.() }
  catch (_) { toast('操作未全部完成，请核对最新分工和协作记录') }
  finally { await liveDuties(); DUTY.busy = false; render() }
}
document.addEventListener('change', e => {
  if (!LIVE.on || e.target.dataset.act !== 'fgAgent') return;
  e.stopImmediatePropagation();
  const r = e.target.dataset.r;
  dutyAction(() => assignDuties({ [r]: e.target.value }, dutyTeam()));
}, true);
document.addEventListener('click', e => {
  if (!LIVE.on) return;
  const b = e.target.closest('[data-act]');
  if (!b) return;
  const { act, id, version, decision } = b.dataset;
  if (act === 'bkBack') { void liveDuties().then(render); return }
  if (nw?.real && DUTY.busy && act.startsWith('nw')) { e.stopImmediatePropagation(); return }
  if (act === 'lNew') { e.stopImmediatePropagation(); openDutyWizard(); return }
  if (nw?.real && (act === 'nwGoal' || act === 'nwDepth')) nw.topic = document.getElementById('nwT').value;
  if (nw?.real && act === 'nwLead') {
    e.stopImmediatePropagation();
    const form = { topic: document.getElementById('nwT').value.trim(), goal: Object.keys(DUTY_GOALS).find(key => DUTY_GOALS[key] === nw.goal),
      depth: nw.depth === 'sys' ? 'system' : nw.depth, space_id: nw.spaceId || '' };
    planWindow().then(w => { nw = null; nwModal(); void w.open(form) }, () => toast('没有打开，请重试'));
    return;
  }
  if (nw?.real && act === 'nwNext') {
    e.stopImmediatePropagation();
    if (nw.step === 1) {
      nw.topic = document.getElementById('nwT').value.trim();
      if (nw.canCreate && (!nw.topic || nw.topic.length > 80)) return toast('请输入 1 至 80 字的标题');
      nw.goalKey = Object.keys(DUTY_GOALS).find(key => DUTY_GOALS[key] === nw.goal);
    }
    nw.step++; nwModal(); return;
  }
  if (nw?.real && act === 'nwGo') { e.stopImmediatePropagation(); dutyAction(() => startDutyBook(nw)); return }
  if (['bkOpen','goForge','fgJob'].includes(act)) {
    e.stopImmediatePropagation();
    const book = DUTY.books.find(b => b.id === id) || DUTY.books.find(b => b.status === id);
    if (book) { S.bk.job = book.id; if (COURSES[book.space_id]?._real) S.lc = book.space_id }
    if (act === 'bkOpen' && book && (book.status === 'done' || b.hasAttribute('data-read'))) {
      void openLiveBook(book); return;
    }
    S.ws = 'learning'; openPanel('forge'); render();
    dutyAction(); return;
  }
  if (!['dutyReference','dutyFeedback','dutyApprove'].includes(act)) return;
  e.stopImmediatePropagation();
  const task = DUTY.tasks.find(t => t.id === id);
  if (act === 'dutyReference') {
    if (task) dutyReference(task).catch(() => toast('无法引用到此 Bot 的私聊'));
    return;
  }
  if (act === 'dutyFeedback') { dutyAction(() => dutyFeedback(task, decision)); return }
  dutyAction(async () => {
    const writer = DUTY.assigned['learning.write'];
    if (writer && dutyBot(writer)?.status !== 'active') return toast('请选择可用的写作 Bot');
    await API.post('/v1/learning/chapters/' + id + '/outline/approve', { version: Number(version), writer });
    toast(writer ? '已批准大纲，写作任务已提交' : '已批准大纲');
  });
}, true);
setInterval(async () => {
  if (!LIVE.on || DUTY.busy || document.visibilityState !== 'visible' || !document.querySelector('.forge') ||
      document.activeElement?.closest('.forge') || !DUTY.tasks.some(t => ['queued','running','waiting'].includes(t.status))) return;
  await liveDuties();
  if (!DUTY.busy && document.querySelector('.forge') && !document.activeElement?.closest('.forge')) renderMain();
}, 12000);
// End learning duties.

function learnBots() { return LIVE.spaces?.learning || null }
async function liveLearning() {
  const refresh = ++LEARN.refresh, owner = LIVE.uid;
  const [spaces] = await Promise.all([API.get('/v1/learning/spaces').catch(() => []), liveDuties()]);
  if (refresh !== LEARN.refresh || owner !== LIVE.uid) return;
  const graphs = await Promise.all(spaces.map(s => API.get('/v1/learning/graph?space=' + s.id).catch(() => null)));
  const sources = await Promise.all(spaces.map(s => API.get('/v1/learning/sources?space=' + s.id).catch(() => [])));
  if (refresh !== LEARN.refresh || owner !== LIVE.uid) return;
  LEARN.on = true; LEARN.spaces = spaces;
  LEARN.graphs.clear(); LEARN.sources.clear();
  for (const key of Object.keys(COURSES)) delete COURSES[key];
  spaces.forEach((s, i) => {
    const g = graphs[i]; if (!g) return;
    installLearningGraph(s,g,sources[i]);
  });
  // Learning panels still expect a course object when the account has no spaces.
  if (!Object.keys(COURSES).length) COURSES.empty = { id:'empty', title:'学习', total:0,
    known:[], trunk:[], more:[], links0:[], chapters:[], notes:[], materials:[], feyn:[] };
  if (!COURSES[S.lc]) S.lc = Object.keys(COURSES)[0];
}
// Titles and labels come from imported material and bots, and the older learning views put them into markup as they are.
const harmless = v => typeof v === 'string' ? v.replace(/[<>"]/g, c => ({ '<': '＜', '>': '＞', '"': '＂' })[c])
  : Array.isArray(v) ? v.map(harmless) : v && typeof v === 'object' ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, harmless(x)])) : v;
function installLearningGraph(s,g,materials) {
  LEARN.graphs.set(s.id, g); LEARN.sources.set(s.id, materials);
  const role = new Map(g.memberships.map(m => [m.node_id, m]));
  const known = g.nodes.filter(n => n.known_state === 'confirmed' || n.known_state === 'inferred');
  const knownIds = new Set(known.map(n => n.id));
  const trunk = g.nodes.filter(n => !knownIds.has(n.id) && role.get(n.id)?.role === 'trunk');
  const trunkIds = new Set(trunk.map(n => n.id));
  const more = g.nodes.filter(n => !knownIds.has(n.id) && !trunkIds.has(n.id));
  const latest = materials[0];
  COURSES[s.id] = harmless({
    id: s.id, title: s.title, cover: s.title, desc: { interview: '面试准备', research: '科研入门', work: '工作上手', hobby: '兴趣' }[s.kind] || '',
    total: g.nodes.length, _real: true,
    known: known.map(n => [n.id, n.label]), trunk: trunk.map(n => [n.id, n.label, n.gist || '']), more: more.map(n => [n.id, n.label]),
    links0: [], chapters: [], notes: [], materials: materials.map(x => ['md', x.title]), feyn: [],
    hook: { src: latest?.kind === 'research' ? '已有资料' : latest?.title || '', text: '', auto: g.unverified,
      sugg: g.suggestions.map(l => [l.src, l.dst, LT_NAME[l.type] || '待定', l.reason || (l.evidence[0]?.quote ? '原文：' + l.evidence[0].quote : '')]),
      ask: g.nodes.length >= 2 ? [g.nodes[0].id, (known[0] || g.nodes[1]).id, '对立', `「${g.nodes[0].label}」和「${(known[0] || g.nodes[1]).label}」最大的不同是什么？用你自己的话写一句。`] : null },
    revSugg: null,
  });
  const prev = S.lc; S.lc = s.id;
  const k = km();
  k.joined = g.memberships.filter(m => m.state === 'joined').map(m => m.node_id);
  k.links = g.links.map(l => ({ a: l.src, b: l.dst, t: LT_NAME[l.type] || '待定', x: harmless(l.note || l.reason || ''), s: l.verified ? 'ok' : 'pending', mine: l.origin === 'user', _id: l.id, _v: l.version }));
  k.hookDec = {}; k.trunkSet = trunk.length > 0 && trunk.every(n => role.get(n.id)?.state === 'joined');
  k.unknown = g.nodes.filter(n => n.known_state === 'unsure').map(n => n.id);
  if (!k._seen) { k.mode = g.suggestions.length ? 'hook' : 'preview'; k._seen = true }
  kx().confirmed = g.nodes.filter(n => n.known_state === 'confirmed').map(n => n.id);
  S.lc = prev;
}
function realCourse() { const c = COURSES[S.lc]; return c && c._real ? c : null }
const _kmModeHtmlLive = kmModeHtml;
kmModeHtml = function () {
  const c = realCourse(), k = km();
  if (c && practiceModes.includes(k.mode)) return practicePanel(k.mode);
  if (c && k.mode === 'hook' && !c.hook.sugg.length)
    return `<div class="kempty"><p>没有等你确认的候选联系。</p><p class="small muted">分配资料整理 Bot 后，导入资料时会抽出知识点和联系：把握大的简单联系自动接入（网上画虚线，复习时顺带核对），其余放在这里等你确认。</p><button class="btn sm2" data-act="lImport">导入资料</button></div>`;
  return _kmModeHtmlLive();
};
async function learnThen(work, okText) {
  try { await work; if (okText) toast(okText); await liveLearning(); render() }
  catch (err) { toast(err.status === 409 ? '刚被改过，已刷新' : '没成功：' + (err.code || err.message)); await liveLearning(); render() }
}
document.addEventListener('click', e => {
  const b = e.target.closest('[data-act]'); if (!b) return;
  const act = b.dataset.act;
  // 导入资料：仅向已分配的专职 Bot 提交无会话抽取任务。
  if (imp && LEARN.on && ['impNext', 'impCommit'].includes(act)) {
    if (act === 'impNext' && imp.step === 1) {
      e.stopImmediatePropagation();
      if (imp.src !== 'paste') { toast('现在先支持粘贴文本；链接、文件、研究库稍后接入'); return }
      const text = document.getElementById('impTa')?.value.trim() || '';
      if (text.length < 20) { toast('粘贴的内容太短'); return }
      imp.text = text; imp.step = 3; imp.real = true; impModal(); return;
    }
    if (act === 'impCommit' && imp.real) {
      e.stopImmediatePropagation();
      const assigned = DUTY.assigned?.['learning.extract'];
      const coach = !DUTY.failed && dutyBot(assigned)?.status === 'active' ? assigned : null;
      const pur = imp.pur, name = (imp.name || '').trim().slice(0, 80) || '新的学习', to = imp.to, text = imp.text;
      imp = null; impModal();
      learnThen((async () => {
        let spaceId = pur === 'ref' && COURSES[to]?._real ? to : null;
        if (!spaceId) spaceId = (await API.post('/v1/learning/spaces', { title: name, kind: 'interview' })).id;
        S.lc = spaceId;
        const r = await API.post('/v1/learning/sources', { title: (text.split('\n')[0] || name).slice(0, 80), text: text.slice(0, 200000), space_id: spaceId,
          ...(coach ? { extract_with: coach } : {}) });
        return r;
      })(), coach ? '已提交专职抽取任务，候选会进入「挂接」' : '资料已保存');
      return;
    }
  }
  const c = realCourse(); if (!c) return;
  const k = km(), g = LEARN.graphs.get(c.id);
  if (act === 'kmSug') {
    e.stopImmediatePropagation();
    const i = +b.dataset.i, sug = g?.suggestions[i]; if (!sug) return;
    const d = k.hookDec[i] || {}; const picked = d.t ? LT_CODE[d.t] : (sug.type === 'undecided' ? null : sug.type);
    if (b.dataset.v === 'ok') {
      if (!picked) { toast('先选这条联系是什么关系'); return }
      learnThen(API.post('/v1/learning/links/decide', { items: [{ id: sug.id, action: 'accept', type: picked }] }), '已接入知识网');
    } else learnThen(API.post('/v1/learning/links/decide', { items: [{ id: sug.id, action: 'ignore' }] }), '已标为无关');
  } else if (act === 'kmKnown') {
    e.stopImmediatePropagation();
    const n = g?.nodes.find(x => x.id === b.dataset.id); if (!n) return;
    const next = n.known_state === 'unsure' ? 'confirmed' : 'unsure';
    learnThen(API.patch('/v1/learning/nodes/' + n.id, { version: n.version, known_state: next }), next === 'unsure' ? '改成「不太懂」：变成要学的点' : '改成「已懂」');
  } else if (act === 'kmTrunk') {
    e.stopImmediatePropagation();
    learnThen(Promise.all(c.trunk.map(([id]) => API.req('PUT', `/v1/learning/spaces/${c.id}/nodes/${id}`, { role: 'trunk', state: 'joined' }))), `已在知识网上立了 ${c.trunk.length} 个主干点`);
  } else if (act === 'kmRvAdd') {
    e.stopImmediatePropagation();
    const id = b.dataset.id, to = document.getElementById('kmTo')?.value, x = document.getElementById('kmRvT')?.value.trim();
    if (!x) { toast('用一句话说明这条联系'); return }
    const type = LT_CODE[b.dataset.t]; if (!type || !to) return;
    learnThen(API.post('/v1/learning/links', { src: id, dst: to, type, note: x.slice(0, 200) }), `「${nodeName(id)}」多了一个「${b.dataset.t}」角度`);
  }
}, true);
/*@END_LEARNING@*/
