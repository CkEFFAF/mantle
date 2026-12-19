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
