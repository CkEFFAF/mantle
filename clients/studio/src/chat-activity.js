/* ---------- 群聊：点名选择、唤醒标识与 Bot 间交接（0015） ----------
 * 谁和谁私聊、谁被什么唤醒、谁更新了记忆：对话里只留一行灰色小字，点进去才是详情。
 * 紧挨着的同类动态合成一行。记忆正文在进入详情时才读，可以当场改或撤销（0016）。
 * 按需加载，控制首屏体积；加载失败时对话照常显示，只是没有标识。
 * 数据来自 /v1/conversations/{id}/activity 与 /memories，由任务来源和记忆谱系推导，旧对话同样适用。
 */
const CSS = `
.composer{position:relative}
#atlist{position:absolute;left:0;right:0;bottom:calc(100% + 6px);max-height:220px;overflow:auto;padding:4px;background:var(--surface);border:1px solid var(--line);border-radius:12px;box-shadow:0 12px 36px var(--shadow);z-index:20}
#atlist [role=option]{display:flex;align-items:baseline;gap:8px;padding:7px 10px;border-radius:8px;cursor:pointer;font-size:13px}
#atlist [aria-selected=true]{background:var(--gray-soft)}
#atlist span{color:var(--muted);font-size:12px}
.marks{display:flex;flex-direction:column;align-items:center;margin:-6px 0}
.mark{display:flex;align-items:center;gap:4px;max-width:100%;padding:3px 8px;border-radius:8px;color:var(--muted);font-size:12px;line-height:1.5}
.mark:hover,.mark:focus-visible{background:var(--gray-soft);color:var(--fg)}
.mark span{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap} .mark em{flex:none;font-style:normal;color:var(--warn)}
.mark svg{flex:none;opacity:.6;transform:rotate(180deg)}
.asst{position:relative}
#mdet{position:absolute;inset:0;z-index:5;display:flex;flex-direction:column;padding-top:inherit;background:var(--panel)}
#mdet .abody{padding-top:14px}
#mdet .md-seg{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--muted)} #mdet .md-seg::before,#mdet .md-seg::after{content:'';flex:1;border-top:1px solid var(--line2)}
#mdet .warn{color:var(--warn)}
#mdet .msg p,#mdet .md-why{white-space:pre-wrap;overflow-wrap:anywhere} #mdet .md-why{margin:0;line-height:1.6}
#mdet footer{padding:10px 14px calc(12px + env(safe-area-inset-bottom,0px));border-top:1px solid var(--line2);font-size:12px;color:var(--muted)}
.mem{display:flex;flex-direction:column;gap:4px} .mem+.mem{padding-top:14px;border-top:1px solid var(--line2)}
.mem p{margin:0;white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.6} .mem.gone p{text-decoration:line-through;color:var(--muted)}
.mem .mf{font-size:12px;color:var(--muted);overflow-wrap:anywhere}
.mem .mm{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--muted)} .mem .mm span:first-child{flex:1;min-width:0}
.mem .mm button{color:var(--accent);padding:2px 4px}
.mem textarea{width:100%;min-height:64px;padding:8px;border:1px solid var(--line);border-radius:8px;background:var(--surface);color:inherit;font:inherit;resize:vertical}
.cnote{margin:0;text-align:center;font-size:12px;color:var(--muted)}
`;
export function mount({ LIVE, S, API, BOT, av, esc, ic, hhmm, textOf, msgHtml }) {
const sheet = new CSSStyleSheet();
sheet.replaceSync(CSS);
document.adoptedStyleSheets.push(sheet);
const WAKE = { schedule: '定时', event: '事件', reminder: '自提醒', automation: '自动化' };
const STATE = { queued: '排队', running: '进行中', paused: '已暂停', done: '已完成', failed: '没有完成', cancelled: '已取消' };
const nameOf = id => BOT[LIVE.keyOf[id]]?.n || '已移除的 Bot';
const cssId = id => window.CSS.escape(id);
// 两份动态一起取；取不到时对话照常显示，只是没有标识。
async function load(id) {
  const get = part => API.get(`/v1/conversations/${id}/${part}`).catch(() => []);
  const [acts, mems] = await Promise.all([get('activity'), get('memories')]);
  return { acts, mems };
}
const pairOf = a => [a.from_bot_id, a.bot_id].sort().join('|');
// 一条标识 { id, key, tasks: [{ a, log }] } 或 { id, key, mems }；key 相同且紧挨着的合并。
function chatItems(rows, { acts, mems }, fallback) {
  const tasks = new Map(), found = [];
  const since = rows.length >= 40 ? Date.parse(rows[0].created_at) : 0;
  const add = (at, item) => { if (Date.parse(at) >= since) found.push({ at: Date.parse(at), item }) };
  for (const a of acts) {
    // 交回结果后，发起方自己的话照常显示，不再多一行。
    if (a.kind !== 'handoff' && !WAKE[a.kind]) continue;
    const entry = { a, log: [] };
    tasks.set(a.task_id, entry);
    add(a.created_at, { mark: { id: a.task_id, key: a.kind === 'handoff' ? 'chat:' + pairOf(a) : a.kind + ':' + a.bot_id, tasks: [entry] } });
  }
  for (const m of mems) add(m.created_at, { mark: { id: m.id, key: 'mem:' + (m.by_bot_id || m.bot_id || m.personal), mems: [m] } });
  for (const m of rows) {
    const entry = tasks.get(m.task_id), text = textOf(m);
    SAID.set(m.id, [m.author_kind === 'user' ? '你' : nameOf(m.author_id), text]);
    if (entry && m.id === entry.a.message_id) continue;
    if (m.author_kind === 'system' && m.content?.[0]?.type === 'notice') {
      if (!entry) add(m.created_at, { note: text });
      continue;
    }
    const item = m.author_kind === 'user' ? { me: 1, text }
      : { by: LIVE.keyOf[m.author_id] || fallback, t: hhmm(m.created_at), text: text + (m.status === 'streaming' ? ' …' : '') };
    entry?.log.push(item);
    if (entry?.a.kind !== 'handoff') add(m.created_at, item);
  }
  const items = [];
  for (const { item } of found.sort((x, y) => x.at - y.at)) {
    if (!item.mark) { items.push(item); continue }
    if (!items.at(-1)?.wake) items.push({ wake: 1, marks: [] });
    const marks = items.at(-1).marks, same = marks.find(k => k.key === item.mark.key);
    if (same?.tasks) same.tasks.push(...item.mark.tasks);
    else if (same) same.mems.push(...item.mark.mems);
    else marks.push(item.mark);
  }
  return items;
}
const needsYou = a => a.status === 'waiting' && ['user', 'approval'].includes(a.waiting_on);
const stateOf = a => needsYou(a) ? '等你处理' : a.status === 'waiting' ? '等待中' : STATE[a.status] || a.status;
function markText({ tasks, mems }) {
  if (mems) {
    const m = mems[0], bot = m.by_bot_id || m.bot_id;
    return bot ? `${nameOf(bot)} 更新了记忆` : m.personal ? '更新了关于你的记忆' : '更新了项目记忆';
  }
  const a = tasks[0].a, n = tasks.length;
  if (a.kind === 'handoff') return `${nameOf(a.from_bot_id)} 与 ${nameOf(a.bot_id)} 私聊`;
  const what = n > 1 || a.kind === 'reminder' ? '' : `「${a.title}」`;
  return `${nameOf(a.bot_id)} 被${WAKE[a.kind]}${what}唤醒${n > 1 ? ` ${n} 次` : ''}`;
}
// 平时不写状态，只有要你处理或没做完时才提示。
function wakeHtml({ marks }) {
  return `<div class="marks">${marks.map(k => {
    const all = (k.tasks || []).map(t => t.a), alert = all.find(needsYou) || (all.at(-1)?.status === 'failed' && all.at(-1));
    return `<button type="button" class="mark" data-mark="${esc(k.id)}"><span>${esc(markText(k))}</span>${alert ? `<em>${esc(stateOf(alert))}</em>` : ''}${ic('chevL', 11)}</button>`;
  }).join('')}</div>`;
}

const SAID = new Map();  // 已加载的消息 id → [谁, 原文]，给记忆注明出处
const MEM = new Map();   // 谱系 id → { item, edit, busy, gone, err }
const MEM_KIND = { profile: '个人情况', preference: '偏好', decision: '决定', fact: '事实', procedure: '做法', todo: '待办', result: '结果' };
const MEM_OP = { update: '更新', supersede: '改为', expire: '不再适用' };
function memFrom(m, item) {
  const cited = item?.lineage?.find(l => l.id === m.id)?.evidence?.[0];
  if (!cited) return m.by_bot_id ? `${nameOf(m.by_bot_id)} 在工作中记下` : '';
  const [who, text] = SAID.get(cited.message_id) || [];
  return who ? `出自 ${who}：${text.length > 120 ? text.slice(0, 120) + '…' : text}` : `出自 ${hhmm(cited.at)} 的对话`;
}
const memWhere = m => m.bot_id ? nameOf(m.bot_id) : m.personal ? '关于你' : '项目';
function memRow(m) {
  const s = MEM.get(m.id) || {}, item = s.item, gone = m.undone || s.gone;
  const seen = !item ? (s.err || '读取中…') : item.sensitivity === 'sensitive' ? '敏感内容，请到设置的「记忆」里查看' : item.content;
  // 之后又改过的记忆不能只退回这一步，改为整条忘掉。
  const changed = item?.lineage?.length && item.lineage[0].id !== m.id;
  const kept = item?.status === 'active' && item.sensitivity !== 'sensitive';
  const act = (op, text) => `<button type="button" data-mem="${esc(m.id)}" data-op="${op}"${s.busy ? ' disabled' : ''}>${text}</button>`;
  const what = [memWhere(m), MEM_KIND[item?.kind], MEM_OP[m.operation], item?.tier === 'tentative' && '待核实'].filter(Boolean).join(' · ');
  return `<div class="mem${gone ? ' gone' : ''}">${s.edit ? `<textarea aria-label="修改记忆" data-mem-text="${esc(m.id)}" maxlength="4000">${esc(s.draft ?? item.content)}</textarea>` : `<p>${esc(seen)}</p>`}
    ${memFrom(m, item) ? `<div class="mf">${esc(memFrom(m, item))}</div>` : ''}<div class="mm"><span>${esc(gone ? (s.gone === 'forget' ? '已忘掉' : '已撤销') : s.err && item ? s.err : what)}</span>${gone || !item ? '' : s.edit ? act('save', '保存') + act('cancel', '取消') : (kept ? act('edit', '修改') : '') + (changed ? act('forget', '忘掉') : act('undo', '撤销'))}</div></div>`;
}
const memRead = async m => MEM.set(m.id, { item: await API.get('/v1/memory/' + m.memory_id) });
async function memLoad(mems) {
  const todo = mems.filter(m => !m.undone && !MEM.has(m.id));
  await Promise.all(todo.map(m => { MEM.set(m.id, {}); return memRead(m).catch(e => MEM.set(m.id, { err: e.status === 404 ? '这条记忆已删除' : '没有读到，返回后再进来重试' })) }));
  if (todo.length) draw();
}
async function memAct(button) {
  const m = view?.mark.mems?.find(x => x.id === button.dataset.mem), s = m && MEM.get(m.id), op = button.dataset.op;
  if (!s || s.busy) return;
  s.err = '';
  if (op === 'edit' || op === 'cancel') { s.edit = op === 'edit'; delete s.draft; draw(); if (s.edit) document.querySelector(`[data-mem-text="${cssId(m.id)}"]`)?.focus(); return }
  const text = s.draft?.trim();
  if (op === 'save' && (!text || text === s.item.content)) { s.edit = false; return draw() }
  s.busy = true; draw();
  try {
    if (op === 'save') { await API.patch('/v1/memory/' + m.memory_id, { content: text, version: s.item.version }); await memRead(m) }
    else { await API.post(op === 'forget' ? `/v1/memory/${m.memory_id}/retract` : `/v1/memory/lineage/${m.id}/undo`); s.gone = op }
  } catch (e) {
    if (e.status === 409) { await memRead(m).catch(() => {}); Object.assign(MEM.get(m.id), { err: '这条记忆刚被改过，已显示最新内容' }) }
    else s.err = '没有成功，请重试';
  }
  Object.assign(MEM.get(m.id), { busy: false }); draw();
}

// 详情盖住助手栏。对话刷新时跟着更新，切走就关闭。私聊列出当前对话里这两个 Bot 的全部往来。
let view = null;
const chatKey = () => S.asst && S.atab === 'chat' ? S.ws + ':' + S.conv[S.ws] : '';
const marksNow = () => (S.msgs[S.ws][S.conv[S.ws]] || []).flatMap(m => m.marks || []);
const under = on => { for (const id of ['asstInner', 'sugs', 'composer']) document.getElementById(id).inert = on };
const face = id => LIVE.keyOf[id] ? av(LIVE.keyOf[id]) : '<span class="av gray">?</span>';
const seg = (a, text) => `<div class="md-seg" data-seg="${esc(a.task_id)}">${esc(text)}<span class="${a.status === 'waiting' || a.status === 'failed' ? 'warn' : ''}">${esc(stateOf(a))}</span></div>`;
function bodyHtml(mark) {
  if (mark.mems) return mark.mems.map(memRow).join('');
  const talk = mark.tasks[0].a.kind === 'handoff';
  const tasks = talk ? marksNow().filter(k => k.key === mark.key).flatMap(k => k.tasks) : mark.tasks;
  return (tasks.length ? tasks : mark.tasks).map(({ a, log }) => talk
    ? seg(a, `${nameOf(a.from_bot_id)} 交给 ${nameOf(a.bot_id)}`) + `<div class="msg">${face(a.from_bot_id)}<div class="b"><div class="h"><b>${esc(nameOf(a.from_bot_id))}</b>${esc(hhmm(a.created_at))}</div><p>${esc(a.detail || a.title)}</p></div></div>`
      + (log.map(msgHtml).join('') || '<p class="cnote">还没有回复</p>')
    : seg(a, `${hhmm(a.created_at)} · ${a.title}`) + `<p class="md-why">${esc(a.detail || a.title)}</p>` + log.map(msgHtml).join('')).join('');
}
function heads(mark) {
  if (mark.mems) return [markText(mark), `${mark.mems.length} 条`, '记错了可以当场改，或者撤销。'];
  const a = mark.tasks[0].a;
  return a.kind === 'handoff' ? [`${nameOf(a.from_bot_id)} 与 ${nameOf(a.bot_id)}`, 'Bot 私聊', '想补充要求，回到对话里 @ 其中一个 Bot。']
    : [nameOf(a.bot_id), `${WAKE[a.kind]}唤醒`, ''];
}
function open(id) {
  const mark = marksNow().find(k => k.id === id); if (!mark) return;
  // 每次进入都重新读，别处改过的也能看到；没写完的修改留着。
  for (const m of mark.mems || []) if (!MEM.get(m.id)?.draft && !MEM.get(m.id)?.gone) MEM.delete(m.id);
  const [title, sub, foot] = heads(mark);
  document.getElementById('mdet')?.remove();
  const box = Object.assign(document.createElement('section'), { id: 'mdet' });
  box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', title);
  box.innerHTML = `<div class="asst-head"><button type="button" class="iconbtn" data-mark-back aria-label="返回对话" title="返回">${ic('chevL', 18)}</button>
    <div class="who"><b>${esc(title)}</b><span>${esc(sub)}</span></div></div><div class="abody scroll"></div>${foot ? `<footer>${esc(foot)}</footer>` : ''}`;
  document.getElementById('asst').append(box);
  view = { id, mark, chat: chatKey(), html: '' };
  draw(); under(true);
  const body = box.querySelector('.abody'), at = body.querySelector(`[data-seg="${cssId(id)}"]`);
  body.scrollTop = at ? at.getBoundingClientRect().top - body.getBoundingClientRect().top - 14 : 0;
  box.querySelector('[data-mark-back]').focus();
  if (mark.mems) void memLoad(mark.mems);
}
function draw() {
  const body = document.querySelector('#mdet .abody'); if (!view || !body) return;
  // 已滑出加载范围的动态保留最后的内容，不打断阅读。
  view.mark = marksNow().find(k => k.id === view.id) || view.mark;
  if (view.mark.mems) void memLoad(view.mark.mems);
  const html = bodyHtml(view.mark);
  if (html === view.html) return;
  const talk = view.mark.tasks, end = talk && view.html && body.scrollHeight - body.scrollTop - body.clientHeight < 40, top = body.scrollTop;
  view.html = html; body.innerHTML = html;
  body.scrollTop = end ? body.scrollHeight : top;
}
function close(refocus) {
  const id = view?.id; view = null;
  document.getElementById('mdet')?.remove(); under(false);
  if (refocus) document.querySelector(`#abody [data-mark="${cssId(id)}"]`)?.focus();
}
new MutationObserver(() => { if (view) chatKey() === view.chat ? draw() : close() })
  .observe(document.getElementById('asstInner'), { childList: true });
document.addEventListener('click', e => {
  const mark = e.target.closest('[data-mark]'), act = e.target.closest('[data-mem][data-op]');
  if (mark) open(mark.dataset.mark);
  else if (act) void memAct(act);
  else if (e.target.closest('[data-mark-back]')) close(true);
});
document.addEventListener('input', e => { const s = MEM.get(e.target.dataset?.memText); if (s) s.draft = e.target.value });
document.addEventListener('keydown', e => {
  if (!view || e.key !== 'Escape' || !e.target.closest('#mdet')) return;
  e.preventDefault(); e.stopPropagation(); close(true);
}, true);

// 输入 @ 时列出群成员。重名时填标识，服务端才能分清是谁。
const AT = { rows: [], i: 0, from: 0 };
function atMembers() {
  if (!LIVE.on || S.conv[S.ws] !== 'g') return [];
  const ids = LIVE.spaces?.[S.ws]?.bot_ids || [];
  return LIVE.bots.filter(b => ids.includes(b.id));
}
function atClose() { AT.rows = []; document.getElementById('atlist')?.remove(); document.getElementById('ask')?.removeAttribute('aria-activedescendant') }
function atShow() {
  const input = document.getElementById('ask'), before = input.value.slice(0, input.selectionStart);
  const hit = before.match(/(?:^|[^A-Za-z0-9._%+@＠-])[@＠]([^\s@＠]*)$/), members = hit ? atMembers() : [];
  if (!members.length) return atClose();
  const q = hit[1].toLowerCase();
  AT.rows = members.map(b => ({ label: b.name, put: members.filter(x => x.name === b.name).length > 1 ? b.slug : b.name, hint: b.slug || '' }));
  if (members.length > 1) AT.rows.push({ label: '所有人', put: '所有人', hint: `${members.length} 个 Bot 都会运行` });
  AT.rows = AT.rows.filter(r => r.label.toLowerCase().includes(q) || r.hint.toLowerCase().startsWith(q));
  if (!AT.rows.length) return atClose();
  AT.from = before.length - hit[1].length; AT.i = Math.min(AT.i, AT.rows.length - 1);
  let list = document.getElementById('atlist');
  if (!list) {
    list = Object.assign(document.createElement('div'), { id: 'atlist' });
    list.setAttribute('role', 'listbox'); list.setAttribute('aria-label', '选择 Bot');
    document.getElementById('composer').append(list);
  }
  list.innerHTML = AT.rows.map((r, i) => `<div role="option" id="at${i}" data-at="${i}" aria-selected="${i === AT.i}"><b>${esc(r.label)}</b><span>${esc(r.hint)}</span></div>`).join('');
  input.setAttribute('aria-activedescendant', 'at' + AT.i);
}
function atPick(i) {
  const input = document.getElementById('ask'), put = AT.rows[i].put + ' ';
  input.setRangeText(put, AT.from, input.selectionStart, 'end');
  atClose(); input.focus();
}
document.addEventListener('input', e => { if (e.target.id === 'ask') { AT.i = 0; atShow() } });
document.addEventListener('focusout', e => { if (e.target.id === 'ask') atClose() });
document.addEventListener('mousedown', e => {
  const row = e.target.closest('[data-at]'); if (!row) return;
  e.preventDefault(); atPick(+row.dataset.at);
});
document.addEventListener('keydown', e => {
  if (e.target.id !== 'ask' || !AT.rows.length || e.isComposing) return;
  const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
  if (step) AT.i = (AT.i + step + AT.rows.length) % AT.rows.length;
  else if (e.key === 'Enter' || e.key === 'Tab') atPick(AT.i);
  else if (e.key === 'Escape') atClose();
  else return;
  e.preventDefault(); e.stopPropagation();
  if (step) atShow();
}, true);
return { load, chatItems, wakeHtml };
}
