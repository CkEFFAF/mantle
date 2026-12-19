/* ---------- 真实数据层 · 第 1 期：外壳（账户、工作面 Bot、群聊与单聊、待处理、进行中） ----------
 * 插在原型 IIFE 末尾（build.py 把本文件放到 / *@LIVE@* / 处），直接替换原型的示例数据对象。
 * 工作面 = 个人作用域下的 domain 作用域：user:<uid>/domain:research|learning|daily。
 * 某 Bot 属于某工作面：bot.projects 含该 domain 作用域或其子项目；没有任何归属的 Bot 出现在所有工作面。
 * 工作面群聊 = kind=project、scope_id=domain 作用域的会话；首条消息时创建。
 */
const LIVE = { on: false, spaces: null, hub: {}, uid: null, me: null, csrf: null, bots: [], keyOf: {}, idOf: {}, scope: {}, group: {}, direct: {}, loaded: {}, polling: null };
const API = {
  async session() {
    if (LIVE.csrf) return LIVE.csrf;
    const r = await fetch('/v1/auth/session', { credentials: 'same-origin', headers: { Accept: 'application/json' } });
    if (r.status === 401) { location.replace('/login'); throw new Error('auth') }
    const s = await r.json(); LIVE.csrf = s.csrf_token; LIVE.uid = s.user_id; return LIVE.csrf;
  },
  async req(method, path, body) {
    const h = { Accept: 'application/json' };
    if (method !== 'GET') { h['X-CSRF-Token'] = await API.session(); h['Content-Type'] = 'application/json'; h['Idempotency-Key'] = crypto.randomUUID() }
    const r = await fetch(path, { method, credentials: 'same-origin', headers: h, body: body === undefined ? undefined : JSON.stringify(body) });
    if (r.status === 401) { location.replace('/login'); throw new Error('auth') }
    if (r.headers.get('X-Mantle-CSRF-Refresh') === 'required') { LIVE.csrf = null }
    if (!r.ok) { let code = ''; try { code = (await r.json()).error?.code || '' } catch (e) {} throw Object.assign(new Error(code || ('HTTP ' + r.status)), { status: r.status, code }) }
    return r.status === 204 ? null : r.json();
  },
  get: p => API.req('GET', p), post: (p, b) => API.req('POST', p, b ?? {}), patch: (p, b) => API.req('PATCH', p, b),
};
const DOMAIN = { research: ['research', '科研'], learning: ['learning', '学习'], daily: ['daily', '个人日常'] };
const tone = ['accent', 'teal', 'amber', 'gray'];
const hhmm = iso => { const d = new Date(iso), n = new Date(); return d.toDateString() === n.toDateString() ? d.toTimeString().slice(0, 5) : (d.getMonth() + 1) + '/' + d.getDate() };
const textOf = m => (m.content || []).map(p => p.type === 'text' ? p.text : p.type === 'choice' ? (p.prompt || '') : p.text || '').filter(Boolean).join('\n') || '（这条消息包含附件或交互内容）';

function botKey(bot, i) {
  const key = 'b' + bot.id.replace(/-/g, '').slice(-10);
  BOT[key] = { n: bot.name, i: [...bot.name.trim()][0] || 'B', c: tone[i % tone.length] };
  LIVE.keyOf[bot.id] = key; LIVE.idOf[key] = bot.id; return key;
}
function inSpace(bot, ws) {
  const scope = LIVE.scope[ws];
  const mine = (bot.projects || []).filter(p => p.startsWith('user:' + LIVE.uid + '/domain:'));
  if (!mine.length) return true;
  return !!scope && mine.some(p => p === scope || p.startsWith(scope + '/'));
}
async function ensureScope(ws) {
  if (LIVE.scope[ws]) return LIVE.scope[ws];
  const [slug, title] = DOMAIN[ws];
  try { const sc = await API.post('/v1/scopes', { parent: 'user:' + LIVE.uid, kind: 'domain', slug, title }); LIVE.scope[ws] = sc.id }
  catch (e) { await loadScopes(); if (!LIVE.scope[ws]) throw e }
  return LIVE.scope[ws];
}
async function loadScopes() {
  const page = await API.get('/v1/scopes?parent=' + encodeURIComponent('user:' + LIVE.uid) + '&limit=100').catch(() => ({ items: [] }));
  for (const sc of page.items || []) for (const ws of Object.keys(DOMAIN)) if (sc.id === 'user:' + LIVE.uid + '/domain:' + DOMAIN[ws][0]) LIVE.scope[ws] = sc.id;
}

async function liveShell() {
  try { await API.session() } catch (e) { return }
  const [me, bots, convs, tasks] = await Promise.all([
    API.get('/v1/me').catch(() => null), API.get('/v1/bots').catch(() => []),
    API.get('/v1/conversations?limit=80').catch(() => []), API.get('/v1/tasks?limit=100').catch(() => []),
  ]);
  // Every account gets its three workspaces, dedicated bots and group chats (server: POST /v1/workspaces/bootstrap).
  const spaces = await API.post('/v1/workspaces/bootstrap').catch(() => null);
  if (spaces) {
    LIVE.spaces = Object.fromEntries(spaces.map(w => [w.key, w]));
    for (const w of spaces) { LIVE.scope[w.key] = w.scope_id; LIVE.hub[w.key] = w.hub_id }
    const fresh = await API.get('/v1/bots').catch(() => bots); bots.length = 0; bots.push(...fresh);
    const chats = await API.get('/v1/conversations?limit=80').catch(() => convs); convs.length = 0; convs.push(...chats);
  } else await loadScopes();
  LIVE.on = true; LIVE.me = me; LIVE.bots = bots.filter(b => b.status !== 'deleted');
  LIVE.bots.forEach(botKey);
  const running = new Map(tasks.filter(t => ['running', 'queued', 'waiting', 'paused'].includes(t.status)).map(t => [t.bot_id, t]));
  for (const ws of Object.keys(WS)) {
    const members = LIVE.spaces ? LIVE.spaces[ws].bot_ids.map(id => LIVE.bots.find(b => b.id === id)).filter(Boolean)
      : LIVE.bots.filter(b => inSpace(b, ws));
    const group = LIVE.spaces ? convs.find(c => c.id === LIVE.spaces[ws].group_id)
      : convs.find(c => c.kind === 'project' && c.scope_id === LIVE.hub[ws] && !c.archived_at);
    LIVE.group[ws] = group?.id || null;
    const list = [{ id: 'g', name: (group?.title) || (DOMAIN[ws][1] + '群聊'), st: members.map(b => b.name).join('、') || '还没有 Bot，点「+ 创建 Bot」', members: members.map(b => LIVE.keyOf[b.id]) }];
    for (const b of members) {
      const t = running.get(b.id);
      list.push({ id: LIVE.keyOf[b.id], name: b.name, st: t ? t.title : (b.status === 'paused' ? '已暂停' : '空闲'), run: t?.status === 'running' });
      const dm = convs.find(c => c.kind === 'direct' && c.bot_ids.length === 1 && c.bot_ids[0] === b.id && !c.archived_at);
      if (dm) LIVE.direct[b.id] = dm.id;
    }
    WS[ws].convs = list;
    S.msgs[ws] = {}; S.conv[ws] = list.some(c => c.id === S.conv[ws]) ? S.conv[ws] : 'g';
  }
  S.tasks = tasks.filter(t => ['running', 'queued', 'waiting', 'paused'].includes(t.status)).map(t => ({
    by: LIVE.keyOf[t.bot_id] || 'g', ws: spaceOfScope(t.scope_id), title: t.title,
    st: ({ running: '运行中', queued: '排队', waiting: '等待 · ' + (t.waiting_reason || '等你'), paused: '已暂停' })[t.status], p: Math.round(t.progress?.percent || 0), wait: t.status === 'waiting',
  }));
  await livePending();
  render();
  loadMessages(S.ws, S.conv[S.ws]);
}
function spaceOfScope(scope) {
  for (const ws of Object.keys(DOMAIN)) if (scope && LIVE.scope[ws] && (scope === LIVE.scope[ws] || scope.startsWith(LIVE.scope[ws] + '/'))) return ws;
  return S.ws;
}
async function livePending() {
  const [appr, notes] = await Promise.all([
    API.get('/v1/approvals?status=pending&limit=50').catch(() => []),
    API.get('/v1/notifications?view=unread&limit=20').catch(() => ({ items: [] })),
  ]);
  S.pending = [
    ...appr.map(a => ({ id: 'a:' + a.id, real: a.id, type: 'approval', kind: 'appr', k: '审批', by: LIVE.keyOf[a.bot_id] || 'g', ws: S.ws,
      title: a.summary || a.op, body: [a.op_class, a.path].filter(Boolean).join(' · '), acts: [['允许一次', 'primary', '已允许'], ['拒绝', '', '已拒绝']] })),
    ...(notes.items || []).map(n => ({ id: 'n:' + n.id, real: n.id, type: 'notice', kind: 'info', k: '通知', by: LIVE.keyOf[n.source?.bot_id] || 'g', ws: S.ws,
      title: n.title, body: n.body || '', acts: [['知道了', '', '已标为已读']] })),
  ];
}

// 会话消息：按需加载，发送后短时轮询直到 Bot 回复完成。
function convId(ws, cid) { return cid === 'g' ? LIVE.group[ws] : LIVE.direct[LIVE.idOf[cid]] }
async function loadMessages(ws, cid) {
  if (!LIVE.on) return;
  const id = convId(ws, cid);
  if (!id) { S.msgs[ws][cid] = S.msgs[ws][cid] || []; if (S.ws === ws) renderAsst(); return }
  const rows = await API.get('/v1/conversations/' + id + '/messages?limit=40').catch(() => null);
  if (!rows) return;
  S.msgs[ws][cid] = rows.map(m => m.author_kind === 'user' ? { me: 1, text: textOf(m) }
    : { by: LIVE.keyOf[m.author_id] || (WS[ws].convs[0].members[0] || cid), t: hhmm(m.created_at), text: textOf(m) + (m.status === 'streaming' ? ' …' : '') });
  LIVE.loaded[ws + ':' + cid] = rows.some(m => m.status === 'streaming' || m.status === 'pending');
  if (S.ws === ws && S.conv[ws] === cid) renderAsst();
}
function poll(ws, cid, until) {
  clearTimeout(LIVE.polling);
  const tick = async () => { await loadMessages(ws, cid); if (Date.now() < until) LIVE.polling = setTimeout(tick, 2500) };
  LIVE.polling = setTimeout(tick, 1200);
}
async function send(ws, cid, text) {
  let id = convId(ws, cid);
  if (!id) {
    if (cid === 'g') {
      const scope = await ensureScope(ws);
      const members = WS[ws].convs[0].members.map(k => LIVE.idOf[k]).filter(Boolean);
      if (!members.length) throw Object.assign(new Error('no_bots'), { code: 'no_bots' });
      const conv = await API.post('/v1/conversations', { kind: 'project', scope_id: scope, bot_ids: members, title: DOMAIN[ws][1] + '群聊' });
      id = LIVE.group[ws] = conv.id;
    } else {
      const conv = await API.post('/v1/conversations', { kind: 'direct', scope_id: null, bot_ids: [LIVE.idOf[cid]], title: null });
      id = LIVE.direct[LIVE.idOf[cid]] = conv.id;
    }
  }
  await API.post('/v1/conversations/' + id + '/messages', { content: [{ type: 'text', text }] });
  poll(ws, cid, Date.now() + 90000);
}

// 接管原型的发送与待处理操作（文档捕获阶段先于原型的监听器）。
document.addEventListener('submit', e => {
  if (!LIVE.on || e.target.id !== 'composer') return;
  e.preventDefault(); e.stopImmediatePropagation();
  const inp = document.getElementById('ask'); const v = inp.value.trim(); if (!v) return;
  const ws = S.ws, cid = S.conv[ws];
  (S.msgs[ws][cid] = S.msgs[ws][cid] || []).push({ me: 1, text: v }); inp.value = ''; renderAsst();
  send(ws, cid, v).catch(err => toast(err.code === 'no_bots' ? '这个工作面还没有 Bot，先创建一个' : '没发出去：' + (err.code || err.message)));
}, true);
document.addEventListener('click', e => {
  if (!LIVE.on) return;
  const b = e.target.closest('[data-act]'); if (!b) return;
  if (b.dataset.act === 'conv') { setTimeout(() => loadMessages(S.ws, S.conv[S.ws]), 0); return }
  if (b.dataset.act === 'ws') { setTimeout(() => loadMessages(S.ws, S.conv[S.ws]), 0); return }
  if (b.dataset.act !== 'resolve') return;
  const p = S.pending.find(x => x.id === b.dataset.id); if (!p || !p.real) return;
  e.stopImmediatePropagation();
  const i = +b.dataset.i;
  const work = p.type === 'notice' ? API.post('/v1/notifications/read', { ids: [p.real] })
    : i === 0 ? API.post('/v1/approvals/' + p.real + '/approve', { remember: false }) : API.post('/v1/approvals/' + p.real + '/deny');
  work.then(() => { S.pending.splice(S.pending.indexOf(p), 1); render(); toast(p.acts[i][2]) })
    .catch(err => toast(err.code === 'step_up_required' ? '需要先确认身份：请在「设置 · 安全」里完成二次验证后再批准' : '没处理成功：' + (err.code || err.message)));
}, true);

// 顶栏账户首字母。
const _renderTopLive = renderTop;
renderTop = function () {
  _renderTopLive();
  if (LIVE.me) { const b = document.querySelector('#top .me'); if (b) { b.textContent = [...LIVE.me.username][0].toUpperCase(); b.setAttribute('aria-label', '账户 ' + LIVE.me.username) } }
};
setInterval(() => { if (LIVE.on && document.visibilityState === 'visible') livePending().then(() => { if (S.atab === 'pending') renderAsst() }) }, 30000);
liveShell();

/* ---------- 真实数据层 · 第 2 期：个人日常（日历、待办、目标、日标记、一句话添加） ----------
 * 后端：/v1/daily/*（0053）。没有任何个人数据时保留原型示例作为体验教程；有了第一条真实数据就整体切换。
 */
const DAILY = { on: false, real: false, caps: null, tz: Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Shanghai', todos: new Map(), events: new Map(), goals: new Map(), range: null };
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
  const [cal, todos, goals, caps] = await Promise.all([
    API.get('/v1/daily/calendar?' + q).catch(() => null), API.get('/v1/daily/todos?state=all&limit=300').catch(() => null),
    API.get('/v1/daily/goals').catch(() => null), API.get('/v1/daily/captures?limit=200').catch(() => null),
  ]);
  if (!cal || !todos || !goals) return;   // 后端未就绪：保留示例
  DAILY.on = true; DAILY.range = [from, to];
  DAILY.real = DAILY.real || cal.events.length + todos.length + goals.length + cal.marks.length + (caps?.length || 0) > 0;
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
    ms: g.milestones.length ? g.milestones.map(m => ({ t: m.title, due: m.due || '—', p: m.state === 'done' ? 1 : m.progress, st: m.state, links: [] })) : [{ t: '还没有里程碑', due: '—', p: g.progress, st: 'todo', links: [] }],
    kr: g.key_results.map(r => [r.label, `${+r.current}/${+r.target}${r.unit ? ' ' + r.unit : ''}`]) });
  if (GOALS.length && !GOALS.some(g => g.id === S.life.goal)) S.life.goal = GOALS[0].id;
  for (const k of Object.keys(MARKS)) delete MARKS[k];
  for (const m of cal.marks) MARKS[m.day] = [m.labels[0], MARK_COLOR[m.labels[0]] || '--accent'];
  if (caps) mapCaptures(caps);
  render();
}
/* 收件箱（0054）：Bot 捕获的东西等你确认；放进去 = accept，不要 = dismiss */
const CAP_KIND = { todo: 'todo', event: 'event', goal_progress: 'goal', memory: 'memory' };
const CAP_TO = { todo: 'todo', event: 'cal', goal_progress: 'goal', memory: 'memory' };
function capWho(botId) {
  if (botId && LIVE.keyOf[botId]) return LIVE.keyOf[botId];
  const archivist = LIVE.bots.find(b => b.slug === 'archivist');
  return archivist && LIVE.keyOf[archivist.id] ? LIVE.keyOf[archivist.id] : 'sc';
}
function mapCaptures(caps) {
  DAILY.caps = new Map(caps.map(c => [c.id, c]));
  INBOX.length = 0;
  for (const c of caps) {
    const at = c.created_at ? new Date(c.created_at) : null;
    const when = at ? (at.getMonth() + 1) + '/' + at.getDate() + ' ' + hm(at) : '';
    INBOX.push({ id: c.id, kind: CAP_KIND[c.kind], to: CAP_TO[c.kind], text: c.text, quote: c.quote || '',
      src: [c.source?.label || '对话', when].filter(Boolean).join(' · ') + (c.trust === 'untrusted' ? ' · 外部来源' : ''),
      by: capWho(c.bot_id), _cap: true });
  }
}
const _inOptsProto = inOpts;
inOpts = function (it) {
  if (!it._cap) return _inOptsProto(it);
  const c = DAILY.caps.get(it.id);
  if (c?.kind === 'goal_progress') {
    const g = DAILY.goals.get(c.proposal.goal_id);
    return [['goal', '目标：' + (g ? g.title.slice(0, 12) : '进展')]];
  }
  return [[CAP_TO[c?.kind] || 'todo', { todo: '待办', event: '日程', memory: '记忆' }[c?.kind] || '待办']];
};
document.addEventListener('click', e => {
  const b = e.target.closest('[data-act="inOk"],[data-act="inNo"]'); if (!b || !DAILY.caps) return;
  const c = DAILY.caps.get(b.dataset.id); if (!c) return;
  e.stopImmediatePropagation();
  if (b.dataset.act === 'inNo') {
    dailyThen(API.post('/v1/daily/captures/' + c.id + '/dismiss', { version: c.version }), '已丢弃');
    return;
  }
  const where = { todo: '待办', event: '日历', goal_progress: '目标进展', memory: '记忆' }[c.kind];
  dailyThen(API.post('/v1/daily/captures/' + c.id + '/accept', { version: c.version, tz: DAILY.tz }).then(r => {
    toast('已放进' + where);
    if (r.suggest_rule && c.bot_id) {
      const name = BOT[capWho(c.bot_id)]?.n || 'Bot';
      setTimeout(() => {
        if (confirm(`${name} 记的${where}你已经连续收下 3 次。以后自动收下？（随时可以在捕获规则里关掉）`))
          API.post('/v1/daily/route-rules', { match: { kind: c.kind, bot_id: c.bot_id }, action: 'auto_accept' })
            .then(() => toast('好的，以后自动收下'), () => toast('没成功，下次再问'));
      }, 300);
    }
  }));
}, true);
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
const _renderTopDaily = renderTop;
renderTop = function () {
  _renderTopDaily();
  if (!DAILY.real) return;
  const chip = document.querySelector('#top .nextchip'); if (!chip) return;
  const now = new Date();
  const next = [...DAILY.events.values()].filter(e => !e.all_day && new Date(e.starts_at) >= now && ymd(new Date(e.starts_at)) === ymd(now)).sort((a, b) => a.starts_at.localeCompare(b.starts_at))[0];
  if (!next) { chip.hidden = true; return }
  chip.hidden = false;
  const mins = Math.round((new Date(next.starts_at) - now) / 6e4);
  chip.innerHTML = `${ic('clock', 15)}<b style="font-weight:500">${hm(new Date(next.starts_at))} ${esc(next.title)}</b><span class="muted">${mins >= 60 ? Math.floor(mins / 60) + ' 小时 ' + (mins % 60) + ' 分后' : mins + ' 分钟后'}</span>`;
};
liveDaily();
setInterval(() => { if (DAILY.on && document.visibilityState === 'visible') liveDaily() }, 60000);
