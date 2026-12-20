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
    if (r.status === 401) {
      let code = ''; try { code = (await r.clone().json()).error?.code || '' } catch (e) {}
      if (code === 'step_up_required') throw Object.assign(new Error(code), { status: 401, code });
      location.replace('/login'); throw new Error('auth');
    }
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
    API.get('/v1/daily/goals?tz=' + encodeURIComponent(DAILY.tz)).catch(() => null), API.get('/v1/daily/captures?limit=200').catch(() => null),
  ]);
  if (!cal || !todos || !goals) return;   // 后端未就绪：保留示例
  DAILY.on = true; DAILY.range = [from, to];
  const colls = await API.get('/v1/daily/collections').catch(() => null);
  VAULT.list = colls || [];
  DAILY.real = DAILY.real || cal.events.length + todos.length + goals.length + cal.marks.length + (caps?.length || 0) + VAULT.list.length > 0;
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
  if (caps) mapCaptures(caps);
  await liveVault();
  render();
}
/* 收件箱（0054）：Bot 捕获的东西等你确认；放进去 = accept，不要 = dismiss */
const CAP_KIND = { todo: 'todo', event: 'event', goal_progress: 'goal', memory: 'memory', row: 'coll' };
const CAP_TO = { todo: 'todo', event: 'cal', goal_progress: 'goal', memory: 'memory', row: 'coll' };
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
  if (c?.kind === 'row') {
    const coll = VAULT.list.find(x => x.key === c.proposal.collection || x.id === c.proposal.collection);
    return [['coll', '集合：' + (coll ? coll.name : c.proposal.collection)]];
  }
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
  const where = { todo: '待办', event: '日历', goal_progress: '目标进展', memory: '记忆', row: '集合' }[c.kind];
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
    vModal('再确认一次密码', `<p class="small muted" style="margin:0">查看私密字段需要最近确认过密码；5 分钟内不用再输。</p><div class="exf"><label class="small" for="vsu" style="width:60px">密码</label><input id="vsu" class="field" name="pw" type="password" autocomplete="current-password" required></div>`, '确认', async form => {
      const r = await fetch('/v1/auth/step-up', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': await API.session() }, body: JSON.stringify({ password: form.elements.pw.value }) });
      if (r.status !== 204) throw new Error('密码不对');
      LIVE.csrf = r.headers.get('X-CSRF-Token') || null; resolve(true);
    }, 'vstep');
    document.querySelectorAll('#vstep [data-vclose]').forEach(b => b.addEventListener('click', () => resolve(false)));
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
 * 还没有自己的例程时保留原型示例作为教程；「从模板新建」和「一句话创建」直接建真的。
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
async function liveRoutines() {
  if (!ROUTINE.templates) {
    ROUTINE.templates = await API.get('/v1/daily/routine-templates').catch(() => null);
    if (ROUTINE.templates) {
      RTPL.length = 0;
      for (const t of ROUTINE.templates) RTPL.push([t.name, 'clock', `${t.when} · ${BOT[LIVE.keyOf[botBySlug(t.bot_slug)?.id]]?.n || '日程助手'} · ${t.instructions.slice(0, 40)}…`]);
    }
  }
  const all = await API.get('/v1/triggers?limit=200').catch(() => null);
  if (!all) return;
  ROUTINE.list = all.filter(t => t.kind === 'schedule' && dailyBotIds().includes(t.bot_id));
  ROUTINE.real = ROUTINE.list.length > 0;
  if (!ROUTINE.real) return;
  ROUT.length = 0;
  for (const t of ROUTINE.list) {
    const desc = (t.task_template.description || '').split(FOOTER_MARK)[0];
    const st = !t.enabled ? 'off' : t.last_result === 'failed' ? 'fail' : t.last_fired_at ? 'ok' : 'idle';
    ROUT.push({ id: t.id, n: t.name, tpl: '定时例程', bot: LIVE.keyOf[t.bot_id] || 'sc', trig: ['time', cronWords(t.spec.cron)], mode: 'auto', st,
      last: t.last_fired_at ? `${shortTime(t.last_fired_at)} · ${{ queued: '已交给 Bot', done: '完成', failed: '失败', skipped: '跳过', cancelled: '取消' }[t.last_result] || ''}` : '还没运行',
      out: 'none', _real: true, _desc: desc,
      steps: [['collect', '读取你的日程、待办、收件箱和共享给它的集合'], ['generate', desc.slice(0, 90) + (desc.length > 90 ? '…' : '')], ['send', '结果发到日常群聊；需要你决定的事放进收件箱']] });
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
  S.life.rt = keep;
  const t = ROUTINE.list.find(x => x.id === S.life.rt);
  if (!t) return html;
  const v = S.life.rtView;
  if (v === 'edit') return html.replace(/<div class="bform">[\s\S]*?<\/div>(?=<\/div><\/div><\/div>$)/, '') .replace(/<\/div><\/div><\/div>$/, routineEditHtml(t) + '</div></div></div>');
  if (v === 'hist') {
    if (!ROUTINE.fires.has(t.id)) API.get(`/v1/triggers/${t.id}/fires?limit=30`).then(f => { ROUTINE.fires.set(t.id, f); renderMain() }, () => {});
    return html.replace(/<ul class="mlog">[\s\S]*<\/ul>/, routineHistHtml(t.id));
  }
  return html.replace(/<div class="rtout">[\s\S]*<\/div><\/div><\/div><\/div>$/, `<div class="rtout"><div class="row"><b>${esc(ROUT.find(x => x.id === t.id).last)}</b></div><p class="small muted">下次：${t.next_fire_at ? shortTime(t.next_fire_at) : '已关闭'} · 结果在日常群聊里看；「运行记录」里有每次的情况。</p></div></div></div></div>`);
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
  stepped(() => API.patch('/v1/triggers/' + t.id, { version: t.version, enabled: c.checked }))
    .then(() => { toast(c.checked ? '已开启' : '已关闭，不会再按时运行'); liveDaily() }, x => { if (x.code !== 'cancelled') toast('没改成：' + (x.code || x.message)); liveDaily() });
}, true);
document.addEventListener('click', e => {
  const b = e.target.closest('[data-act]'); if (!b || !DAILY.on) return;
  const act = b.dataset.act;
  if (act === 'rtTpl' && ROUTINE.templates) {
    const t = ROUTINE.templates.find(x => x.name === b.dataset.n); if (!t) return;
    e.stopImmediatePropagation(); createRoutine(t); return;
  }
  if (act === 'rtNl') {
    const v = document.getElementById('rtNl')?.value.trim(); if (!v) { toast('先说一句：什么时候、让谁做什么'); return }
    e.stopImmediatePropagation();
    API.post('/v1/daily/routines/parse', { text: v }).then(d => {
      const bot = botBySlug(d.bot_slug) || botBySlug('scheduler');
      if (confirm(`建这个例程？\n\n${d.when} · ${bot ? bot.name : '日程助手'}\n${d.instructions}\n\n结果会发到日常群聊。`)) createRoutine(d);
    }, () => toast('没看懂时间：试试「每天早上 8 点…」「每周五下午 4 点半…」「每月 1 号…」'));
    return;
  }
  const t = ROUTINE.list.find(x => x.id === b.dataset.id);
  if (!t) return;
  if (act === 'rtRun') {
    e.stopImmediatePropagation();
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
const LEARN = { on: false, spaces: [], graphs: new Map(), sources: new Map() };
const LT_CODE = { 前置: 'pre', 因果: 'cause', 组成: 'part', 类比: 'ana', 对立: 'con', 举例: 'ex' };
const LT_NAME = { pre: '前置', cause: '因果', part: '组成', ana: '类比', con: '对立', ex: '举例', undecided: '待定' };
const LEARN_SAMPLE = Object.assign({}, COURSES);
function learnBots() { return LIVE.spaces?.learning || null }
async function liveLearning() {
  const spaces = await API.get('/v1/learning/spaces').catch(() => null);
  if (!spaces) return;
  LEARN.on = true; LEARN.spaces = spaces;
  if (!spaces.length) return;   // 还没有学习空间：保留示例教程
  const graphs = await Promise.all(spaces.map(s => API.get('/v1/learning/graph?space=' + s.id).catch(() => null)));
  const sources = await Promise.all(spaces.map(s => API.get('/v1/learning/sources?space=' + s.id).catch(() => [])));
  for (const key of Object.keys(COURSES)) delete COURSES[key];
  spaces.forEach((s, i) => {
    const g = graphs[i]; if (!g) return;
    LEARN.graphs.set(s.id, g); LEARN.sources.set(s.id, sources[i]);
    const role = new Map(g.memberships.map(m => [m.node_id, m]));
    const known = g.nodes.filter(n => n.known_state === 'confirmed' || n.known_state === 'inferred');
    const knownIds = new Set(known.map(n => n.id));
    const trunk = g.nodes.filter(n => !knownIds.has(n.id) && role.get(n.id)?.role === 'trunk');
    const trunkIds = new Set(trunk.map(n => n.id));
    const more = g.nodes.filter(n => !knownIds.has(n.id) && !trunkIds.has(n.id));
    const name = id => g.nodes.find(n => n.id === id)?.label || '';
    const latest = sources[i][0];
    COURSES[s.id] = {
      id: s.id, title: s.title, cover: s.title, desc: { interview: '面试准备', research: '科研入门', work: '工作上手', hobby: '兴趣' }[s.kind] || '',
      total: g.nodes.length, _real: true,
      known: known.map(n => [n.id, n.label]), trunk: trunk.map(n => [n.id, n.label, n.gist || '']), more: more.map(n => [n.id, n.label]),
      links0: [], chapters: [], notes: [], materials: sources[i].map(x => ['md', x.title]), feyn: [],
      hook: { src: latest ? latest.title : '', text: '', auto: g.unverified,
        sugg: g.suggestions.map(l => [l.src, l.dst, LT_NAME[l.type] || '待定', l.reason || (l.evidence[0]?.quote ? '原文：' + l.evidence[0].quote : '')]),
        ask: g.nodes.length >= 2 ? [g.nodes[0].id, (known[0] || g.nodes[1]).id, '对立', `「${g.nodes[0].label}」和「${(known[0] || g.nodes[1]).label}」最大的不同是什么？用你自己的话写一句。`] : null },
      revSugg: null,
    };
    const prev = S.lc; S.lc = s.id;
    const k = km();
    k.joined = g.memberships.filter(m => m.state === 'joined').map(m => m.node_id);
    k.links = g.links.map(l => ({ a: l.src, b: l.dst, t: LT_NAME[l.type] || '待定', x: l.note || l.reason || '', s: l.verified ? 'ok' : 'pending', mine: l.origin === 'user', _id: l.id, _v: l.version }));
    k.hookDec = {}; k.trunkSet = trunk.length > 0 && trunk.every(n => role.get(n.id)?.state === 'joined');
    k.unknown = g.nodes.filter(n => n.known_state === 'unsure').map(n => n.id);
    if (!k._seen) { k.mode = g.suggestions.length ? 'hook' : 'preview'; k._seen = true }
    kx().confirmed = g.nodes.filter(n => n.known_state === 'confirmed').map(n => n.id);
    S.lc = prev;
    void name;
  });
  if (!COURSES[S.lc]) S.lc = Object.keys(COURSES)[0];
}
function realCourse() { const c = COURSES[S.lc]; return c && c._real ? c : null }
const _kmModeHtmlLive = kmModeHtml;
kmModeHtml = function () {
  const c = realCourse(), k = km();
  if (c && ['feynman', 'review', 'interview'].includes(k.mode) && !c.feyn.length)
    return `<div class="kempty"><p>${{ feynman: '费曼练习', review: '复习', interview: '面试追问' }[k.mode]}要等这门课的学习内容（章节和题目）生成后才有。</p><p class="small muted">现在可以先在「挂接」里确认候选联系，或在「预习」里标出哪些已经懂。</p></div>`;
  if (c && k.mode === 'hook' && !c.hook.sugg.length)
    return `<div class="kempty"><p>没有等你确认的候选联系。</p><p class="small muted">导入资料后，学习教练会抽出知识点和联系：把握大的简单联系自动接入（网上画虚线，复习时顺带核对），其余放在这里等你确认。</p><button class="btn sm2" data-act="lImport">导入资料</button></div>`;
  return _kmModeHtmlLive();
};
async function learnThen(work, okText) {
  try { await work; if (okText) toast(okText); await liveLearning(); render() }
  catch (err) { toast(err.status === 409 ? '刚被改过，已刷新' : '没成功：' + (err.code || err.message)); await liveLearning(); render() }
}
document.addEventListener('click', e => {
  const b = e.target.closest('[data-act]'); if (!b) return;
  const act = b.dataset.act;
  // 导入资料：真实流程（选「粘贴」→ 用途 → 交给学习教练）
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
      const bots = learnBots(); const coach = bots?.bot_ids?.[0];
      const pur = imp.pur, name = (imp.name || '').trim().slice(0, 80) || '新的学习', to = imp.to, text = imp.text;
      imp = null; impModal();
      learnThen((async () => {
        let spaceId = pur === 'ref' && COURSES[to]?._real ? to : null;
        if (!spaceId) spaceId = (await API.post('/v1/learning/spaces', { title: name, kind: 'interview' })).id;
        S.lc = spaceId;
        const r = await API.post('/v1/learning/sources', { title: (text.split('\n')[0] || name).slice(0, 80), text: text.slice(0, 200000), space_id: spaceId,
          ...(coach && bots.group_id ? { extract_with: coach, chat: bots.group_id } : {}) });
        return r;
      })(), coach ? '已交给学习教练抽取：候选会进入「挂接」，过程在学习群聊里' : '资料已保存');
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
const _liveDailyLearning = liveDaily;
liveDaily = async function () { await _liveDailyLearning(); await liveLearning().catch(() => {}); };
(function kickLearning(tries) {
  if (LIVE.spaces) { liveLearning().then(render, () => {}); return }
  if (tries < 60) setTimeout(() => kickLearning(tries + 1), 500);
})(0);
