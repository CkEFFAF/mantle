/* ---------- 群聊：唤醒标识与 Bot 间交接（0015） ----------
 * 私聊：两个小头像、双向箭头、头像下写名字。唤醒：图标 + 类别 + 一句说明，写在 Bot 那条回复的名字下面；
 * 没有回复时单独一行。记忆是图标加一行灰色小字，请求批准是一行灰色小字。都点进去才是详情。
 * 紧挨着的同类动态合成一行。记忆正文在进入详情时才读，可以当场改或撤销（0016）。
 * 请求批准也是一行：谁想做什么、结果如何；详情在自己的小窗口里，可以拖动，不挡住对话。
 * 按需加载，控制首屏体积；加载失败时对话照常显示，只是没有标识。
 * 数据来自 /v1/conversations/{id}/activity 与 /memories，由任务来源和记忆谱系推导，旧对话同样适用。
 */
import { movable } from '/studio/desk-windows.js?v=__WINDOWS_TAG__';
const CSS = `
.marks{display:flex;flex-direction:column;align-items:center;margin:-6px 0}
.mark{display:flex;align-items:center;gap:4px;max-width:100%;padding:3px 8px;border-radius:8px;color:var(--muted);font-size:12px;line-height:1.5}
.mark:hover,.mark:focus-visible{background:var(--gray-soft);color:var(--fg)}
.mark span{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap} .mark em{flex:none;font-style:normal;color:var(--warn)}
.mark>svg{flex:none;opacity:.6;transform:rotate(180deg)} .mark em.no{color:var(--rose)} .mark em.ok{color:inherit}
.mark.pair{align-items:flex-start;gap:6px;padding:6px 10px;line-height:1.3} .mark.pair>span{display:flex;flex-direction:column;align-items:center;gap:3px;min-width:48px;max-width:80px} .mark.pair small{max-width:100%;font-size:11.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mark.pair>svg{margin-top:5px;transform:none} .mark.pair.live>svg{color:var(--ok);opacity:1;animation:pulse 1.4s ease-in-out infinite} .mark.pair em{align-self:center}
.wk{display:inline-flex;align-items:center;gap:6px;max-width:100%;font-size:12px;line-height:1.5;color:var(--muted);text-align:left} button.wk{align-self:flex-start;border-radius:6px} button.wk:hover b,.mark:hover .wk b{text-decoration:underline;text-underline-offset:2px}
.wk b{flex:none;font-weight:600;color:var(--fg)} .wk>span{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap} .wk em{flex:none;font-style:normal;color:var(--warn)} .mark .wk{flex:0 1 auto}
.wk>i{display:grid;place-items:center;width:18px;height:18px;flex:none;border-radius:5px} .wk>.event{background:var(--amber-soft);color:var(--amber)} .wk>.schedule{background:var(--accent-soft);color:var(--accent)} .wk>.reminder{background:var(--violet-soft);color:var(--violet)} .wk>.automation{background:var(--teal-soft);color:var(--teal)}
.mk{box-sizing:border-box;padding:0;display:grid;place-items:center;width:18px;height:18px;flex:none;border-radius:5px;background:var(--gray-soft);color:var(--fg)} .mark:hover .mk{background:var(--surface)} #mdet .mk{width:24px;height:24px;border-radius:7px}
#mdet .duo{display:flex;flex:none;align-items:center;gap:5px;color:var(--muted)}
#mdet .talk .msg .b{flex:0 1 auto;max-width:84%;padding:8px 12px;border-radius:12px 12px 12px 4px;background:var(--gray-soft)} #mdet .talk.r .msg{flex-direction:row-reverse} #mdet .talk.r .msg .b{border-radius:12px 12px 4px 12px;background:var(--accent-soft)}
@media (prefers-reduced-motion:reduce){.mark.pair.live>svg{animation:none}}
#mdet{position:fixed;z-index:92;display:flex;flex-direction:column;width:min(560px,calc(100vw - 24px));height:min(600px,calc(100vh - 24px));min-width:320px;min-height:220px;border:1px solid var(--line);border-radius:14px;background:var(--surface);box-shadow:0 24px 70px var(--shadow);overflow:hidden;resize:both}
#mdet.moving{opacity:.94} #mdet>header{flex:none;display:flex;align-items:center;gap:8px;padding:8px 8px 8px 16px;border-bottom:1px solid var(--line2);cursor:move;user-select:none}
#mdet>header>div{flex:1;min-width:0;line-height:1.35} #mdet>header>div b,#mdet>header>div span{display:block;font-size:13.5px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap} #mdet>header>div span{font-size:12px;font-weight:400;color:var(--muted)}
#mdet .abody{padding:14px 16px 18px;gap:14px;overflow:auto}
#mdet .md-ask{display:flex;flex-direction:column;gap:8px;line-height:1.6} #mdet .md-ask+.md-ask{padding-top:14px;border-top:1px solid var(--line2)} #mdet .md-ask p{margin:0;overflow-wrap:anywhere}
#mdet .md-ask pre{margin:0;padding:10px 12px;border-radius:8px;background:var(--gray-soft);font:12px/1.6 var(--mono,ui-monospace,monospace);white-space:pre-wrap;overflow-wrap:anywhere}
#mdet .md-ask>div:not(.cvq){display:flex;gap:8px;font-size:12px;color:var(--muted)} #mdet .md-ask .cvq{padding:0;border:0;background:none}
#mdet .md-st{font-weight:600;color:var(--ok)} #mdet .md-st.no{color:var(--rose)} #mdet .md-st.warn{color:var(--warn)}
@media (max-width:760px){#mdet{inset:0!important;width:100%!important;height:100%!important;border:0;border-radius:0;resize:none}#mdet>header{cursor:auto}}
#mdet .md-seg{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--muted)} #mdet .md-seg::before,#mdet .md-seg::after{content:'';flex:1;border-top:1px solid var(--line2)}
#mdet .cvt{display:none}
#mdet textarea{display:block;width:100%;box-sizing:border-box}
#mdet .warn{color:var(--warn)}
#mdet .msg p,#mdet .md-why p{white-space:pre-wrap;overflow-wrap:anywhere} #mdet .md-why,#mdet .md-why p{margin:0;line-height:1.6}
#mdet .md-doc{margin-top:6px} .md-doc .btn{max-width:100%} .md-doc .btn span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap} .md-doc small{color:var(--muted);flex:none}
.md-doc pre{margin:6px 0 0;padding:10px 12px;max-height:320px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.6 var(--mono,monospace);border:1px solid var(--line);border-radius:10px}
#mdet footer{padding:10px 14px calc(12px + env(safe-area-inset-bottom,0px));border-top:1px solid var(--line2);font-size:12px;color:var(--muted)}
.mem{display:flex;flex-direction:column;gap:4px} .mem+.mem{padding-top:14px;border-top:1px solid var(--line2)}
.mem p{margin:0;white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.6} .mem.gone p{text-decoration:line-through;color:var(--muted)}
.mem .mf{font-size:12px;color:var(--muted);overflow-wrap:anywhere}
.mem .mm{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--muted)} .mem .mm span:first-child{flex:1;min-width:0}
.mem .mm button{color:var(--accent);padding:2px 4px}
.mem textarea{width:100%;min-height:64px;padding:8px;border:1px solid var(--line);border-radius:8px;background:var(--surface);color:inherit;font:inherit;resize:vertical}
#mdet .mem+.mem{margin-top:12px} .mem.pick{position:relative;padding-left:30px} .mem.pick>input{position:absolute;left:4px;top:4px;width:17px;height:17px;margin:0;accent-color:var(--accent)} .mem.pick+.mem.pick>input{top:18px}
#mdet .memb{position:sticky;z-index:1;top:-14px;margin:-14px -16px 0;padding:10px 16px;background:var(--surface);display:flex;flex:none;flex-wrap:wrap;align-items:center;gap:8px;font-size:13px} #mdet .memb>span{flex:1;min-width:0}
#mdet .mhead{margin:0;font-size:13px;font-weight:600} #mdet .mfold{display:flex;flex:none;align-items:center;gap:8px;width:100%;padding:9px 12px;border-radius:10px;background:var(--gray-soft);font-size:13px;text-align:left} #mdet .mfold span{flex:1;min-width:0;color:var(--muted)} #mdet .mfold svg{flex:none;transform:rotate(180deg)} #mdet .mfold[aria-expanded=true] svg{transform:rotate(-90deg)}
.cvsent{align-self:flex-end;margin-top:2px;font-size:11.5px;color:var(--muted)}
#askWork{display:flex;flex-direction:column;gap:2px;margin:0 12px 6px;padding:5px 6px 5px 10px;border:1px solid color-mix(in srgb,var(--accent) 35%,var(--line));border-radius:12px;background:var(--accent-soft);font-size:13px} #askWork[hidden]{display:none}
#askWork.rest{border-color:var(--line);background:var(--gray-soft)} #askWork.lost{border-color:var(--warn)}
#askWork>div{display:flex;align-items:center;gap:8px;min-width:0;min-height:30px} #askWork p{flex:1;min-width:0;margin:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap} #askWork p small{color:var(--muted);font-size:inherit}
#askWork time,.cvbusy time{flex:none;color:var(--accent-ink);font-variant-numeric:tabular-nums} #askWork>div>i.wait{flex:none;width:8px;height:8px;margin:0 3px;border-radius:50%;background:var(--muted)} #askWork .end{flex:none;display:inline-flex;color:var(--ok)} #askWork .end.bad{color:var(--warn)}
.spin{flex:none;width:14px;height:14px;box-sizing:border-box;border:2.5px solid color-mix(in srgb,var(--accent) 25%,transparent);border-top-color:var(--accent);border-radius:50%;animation:cvspin .8s linear infinite} @keyframes cvspin{to{transform:rotate(1turn)}}
@media (prefers-reduced-motion:reduce){.spin{animation:cvwork 2s ease-in-out infinite}} @keyframes cvwork{50%{opacity:.35}}
.cvbusy{display:flex;width:fit-content;align-items:center;gap:8px;margin-top:8px;padding:5px 12px 5px 9px;border-radius:999px;background:var(--accent-soft);color:var(--accent-ink);font-size:13px;font-weight:500}
#askWork>.farw{display:block;min-height:0;padding:0 4px 4px 0} .farw>button{display:flex;align-items:flex-start;gap:6px;width:100%;text-align:left} .farw>button>svg{flex:none;margin-top:9px;color:var(--muted);transition:transform .15s} .farw>button[aria-expanded=true]>svg{transform:rotate(90deg)} .farw>button:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:6px}
.far{flex:1;min-width:0;display:flex;flex-direction:column;gap:4px;font-size:12px;color:var(--muted)} .farb{display:flex;gap:3px;height:5px} .farb i{flex:1;border-radius:3px;background:color-mix(in srgb,var(--muted) 24%,transparent)} .farb .s-done{background:var(--accent)} .farb .s-doing{background:var(--accent);animation:farp 1.6s ease-in-out infinite} .farb .part{background:linear-gradient(90deg,var(--accent) var(--p),color-mix(in srgb,var(--muted) 24%,transparent) var(--p))} @keyframes farp{50%{opacity:.35}}
.fart{display:flex;gap:10px;justify-content:space-between} .fart>span{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap} .fart time{flex:none;color:var(--accent-ink);font-variant-numeric:tabular-nums}
.fars{list-style:none;margin:6px 0 2px;padding:0;display:flex;flex-direction:column;gap:3px;max-height:180px;overflow:auto;font-size:12.5px} .fars li{display:flex;gap:7px;align-items:flex-start;color:var(--muted);line-height:1.5} .fars li>svg,.fars li>i{flex:none;width:12px;height:12px;margin-top:4px;color:var(--accent)} .fars li>i{border:1.5px solid var(--line);border-radius:50%} .fars .s-doing{color:var(--fg);font-weight:500} .fars .s-doing>i{border-color:var(--accent);background:radial-gradient(var(--accent) 42%,transparent 48%)} @media (prefers-reduced-motion:reduce){.farb .s-doing{animation:none;opacity:.6}}
#askWork button{flex:none} #askWork .apart{display:inline-flex;align-items:center;gap:4px;padding:3px 8px;border-radius:8px;color:var(--muted)} #askWork .apart:hover{color:var(--fg)} #askWork .apart[aria-pressed=true]{background:var(--accent-soft);color:var(--accent-ink)}
.cnote{margin:0;text-align:center;font-size:12px;color:var(--muted)}
`;
export function mount({ LIVE, S, API, BOT, av, esc, ic, hhmm, textOf, msgHtml, stepped }) {
const sheet = new CSSStyleSheet();
sheet.replaceSync(CSS + TEAM_CSS + JOBS_CSS);
document.adoptedStyleSheets.push(sheet);
const WAKE = { schedule: ['定时任务', 'clock'], event: ['事件唤醒', 'bolt'], reminder: ['自提醒', 'bell'], automation: ['自动化', 'repeat'] };
const SWAP = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 9h16l-4-4M20 15H4l4 4"/></svg>';
const STATE = { queued: '排队', running: '进行中', paused: '已暂停', done: '已完成', failed: '没有完成', cancelled: '已取消' };
const NAMES = new Map();  // 群里别人的 Bot：编号 → 名字，来自消息
const nameOf = id => BOT[LIVE.keyOf[id]]?.n || NAMES.get(id) || '已移除的 Bot';
const cssId = id => window.CSS.escape(id);
// 两份动态一起取；取不到时对话照常显示，只是没有标识。
async function load(id) {
  const get = part => API.get(`/v1/conversations/${id}/${part}`).catch(() => []);
  const [acts, mems, teams, now] = await Promise.all([get('activity'), get('memories'), get('teams'), API.get(`/v1/conversations/${id}/work`).catch(() => null), jobs.read(id)]);
  team.set(id, teams);
  if (now) took(id, now); else { LOST.add(id); strip() }
  return { acts, mems, teams };
}
// 正在做的事（0017 §5）：输入框上方一行，写谁在做什么，可以停下，也可以另开一件事。
// 你在它工作时说的话，在消息下面写明它看到了没有。
const WORK = new Map(), HEARD = new Map(), APART = new Set(), STOPPING = new Set(), ENDED = new Map(), LOST = new Set();
let workTimer = 0;
const chatNow = () => S.asst && S.atab === 'chat' && LIVE.chatId?.() || '';
function took(id, rows) {
  const before = WORK.get(id) || [], was = JSON.stringify(WORK.get(id));
  WORK.set(id, rows); LOST.delete(id);
  for (const w of before) if (w.status === 'running' && !rows.some(x => x.task_id === w.task_id)) void ended(id, w);
  const waits = new Set(rows.flatMap(w => w.unread));
  for (const key of waits) HEARD.set(key, false);
  for (const [key, heard] of HEARD) if (!heard && !waits.has(key)) HEARD.set(key, true);
  for (const run of STOPPING) if (!rows.some(w => w.run_id === run && w.status === 'running')) STOPPING.delete(run);
  if (!rows.some(w => w.status !== 'waiting')) APART.delete(id);
  strip();
  return was !== JSON.stringify(rows);
}
// 跑了多久：每秒只改数字，不重画对话。
const spent = (from, to = Date.now()) => { const s = Math.max(0, Math.round((to - Date.parse(from)) / 1000)), m = Math.floor(s / 60); return m >= 60 ? `${Math.floor(m / 60)} 小时 ${m % 60} 分` : m ? `${m} 分 ${s % 60} 秒` : `${s} 秒` };
const since = from => from ? `<time data-since="${esc(from)}"></time>` : '';
// 做到哪了、大概什么时候好（0021）：分段是步骤，亮的是做完的，闪的是正在做的。
const span = m => m >= 60 ? `${Math.floor(m / 60)} 小时${m % 60 ? ` ${m % 60} 分` : ''}` : `${m} 分钟`;
const dueText = due => { const m = Math.ceil((Date.parse(due) - Date.now()) / 6e4); return m > 0 ? `约 ${span(m)}后完成` : m > -2 ? '快好了' : `比预计晚了 ${span(-m)}` };
const clock = at => new Date(at).toTimeString().slice(0, 5);
function far(r, from) {
  const quiet = Math.floor((Date.now() - Math.max(Date.parse(r?.at) || 0, Date.parse(from) || 0)) / 6e4), steps = r?.steps || [], done = steps.filter(s => s.state === 'done').length;
  if (!r) return from && quiet >= 5 ? '<span class="far"><span class="fart"><span>还没有汇报进度</span></span></span>' : '';
  const bar = steps.length ? steps.map(s => `<i class="s-${s.state}"></i>`).join('') : r.percent != null ? `<i class="part" style="--p:${r.percent}%"></i>` : '';
  const where = steps.length ? done === steps.length ? '收尾' : `第 ${Math.min(done + 1, steps.length)}/${steps.length} 步` : r.percent != null ? r.percent + '%' : '';
  // 上一轮的预计不算数：它停下来等过你。
  const due = r.due && (!from || Date.parse(r.at) >= Date.parse(from)) ? `<time data-due="${esc(r.due)}" title="预计 ${esc(clock(r.due))} 完成">${dueText(r.due)}</time>` : '';
  return `<span class="far">${bar ? `<span class="farb" role="progressbar" aria-valuemin="0" aria-valuemax="100"${r.percent == null ? '' : ` aria-valuenow="${r.percent}"`} aria-label="进度">${bar}</span>` : ''}<span class="fart"><span title="${esc(r.now || '')}">${[where, esc(r.now || (r.next ? '接下来：' + r.next : ''))].filter(Boolean).join(' · ')}</span>${due}</span>${
    from && quiet >= 10 ? `<span class="fart"><span>${span(quiet)}没有新的进度</span></span>` : ''}</span>`;
}
LIVE.far = far;
const OPEN = new Set();
const steps = w => `<ol class="fars">${w.report.steps.map(s => `<li class="s-${s.state}">${s.state === 'done' ? ic('check', 12, 2.5) : '<i></i>'}<span>${esc(s.title)}</span></li>`).join('')}</ol>`;
const progress = w => {
  const html = far(w.report, w.status === 'running' ? w.resumed_at || w.started_at : null), more = w.report?.steps.length > 0, open = OPEN.has(w.task_id);
  return html && `<div class="farw">${more ? `<button type="button" data-work-steps="${esc(w.task_id)}" aria-expanded="${open}" aria-label="${open ? '收起步骤' : '看全部步骤'}">${html}${ic('caret', 13)}</button>` : html}${more && open ? steps(w) : ''}</div>`;
};
const tick = () => { for (const t of document.querySelectorAll('time[data-due]')) { const now = dueText(t.dataset.due); if (t.textContent !== now) t.textContent = now } for (const t of document.querySelectorAll('time[data-since]')) { const now = spent(t.dataset.since); if (t.textContent !== now) t.textContent = now } };
setInterval(() => { if (document.visibilityState === 'visible') tick() }, 1000);
// 做完、没做完、被停下，都留一行，直到你说下一句话或关掉它。
const END = { done: ['check', '做完了'], failed: ['x', '没有完成'], cancelled: ['x', '已停止'] };
async function ended(id, w) {
  // 一起做的事由卡片说明，不逐个报。
  if (team.of(w)) return;
  const took = w.started_at && spent(w.started_at), task = await API.get('/v1/tasks/' + w.task_id).catch(() => null);
  if (!END[task?.status]) return;
  ENDED.set(id, [...(ENDED.get(id) || []).filter(x => x.bot_id !== w.bot_id), { ...w, status: task.status, took }].slice(-3));
  strip();
}
// 正在写的那条消息末尾。
function busy(r) {
  const w = (WORK.get(chatNow()) || []).find(x => x.task_id === r.task_id && x.status === 'running');
  setTimeout(tick, 0);
  return `<span class="cvbusy" role="status"><i class="spin"></i>正在工作${w ? since(w.started_at) : ''}</span>`;
}
const sent = m => `<small class="cvsent" role="status">${HEARD.get(m.id) ? '已送达' : '等这一步做完'}</small>`;
function strip() {
  const id = chatNow(), all = (WORK.get(id) || []).filter(w => LIVE.keyOf[w.bot_id] && (w.status !== 'waiting' || w.waiting_on === 'device')), rows = all.filter(w => !team.of(w)), teams = team.list(id).filter(t => team.live(t) && team.shown(t)), form = document.getElementById('composer');
  const left = jobs.of(id);
  team.choice();
  const over = (ENDED.get(id) || []).filter(x => !all.some(w => w.bot_id === x.bot_id));
  let box = document.getElementById('askWork');
  if (!box) { if (!rows.length && !over.length && !teams.length && !left.length || !form) return; box = Object.assign(document.createElement('div'), { id: 'askWork' }); box.setAttribute('role', 'region'); box.setAttribute('aria-label', '正在做'); form.before(box) }
  const html = teams.slice(-2).map(team.strip).join('') + rows.slice(0, 3).map(w => `<div><i class="${w.status === 'running' ? 'spin' : 'wait'}"></i><p title="${esc(w.title)}">${esc(nameOf(w.bot_id))} ${w.status === 'running' ? '正在做' : w.status === 'queued' ? '排队中' : '等设备上线'} <small data-work="${esc(w.title)}" data-by="${LIVE.keyOf[w.bot_id]}" data-bare>${esc(w.title)}</small></p>${w.status === 'running' ? since(w.started_at) : ''}${
    w.status === 'running' && w.run_id ? `<button type="button" class="btn sm2" data-work-stop="${esc(w.run_id)}"${STOPPING.has(w.run_id) ? ' disabled' : ''}>${STOPPING.has(w.run_id) ? '正在停…' : '停止'}</button>` : ''}</div>${w.status === 'queued' ? '' : progress(w)}`).join('')
    + jobs.strip(id, new Set(all.map(w => w.task_id)))
    + over.map(x => `<div><span class="end${x.status === 'done' ? '' : ' bad'}">${ic(END[x.status][0], 15, 2.5)}</span><p title="${esc(x.title)}">${esc(nameOf(x.bot_id))} ${END[x.status][1]}${x.took ? `，用时 ${x.took}` : ''} <small>${esc(x.title)}</small></p><button type="button" class="iconbtn sm" data-work-seen="${esc(x.task_id)}" aria-label="知道了">${ic('x', 13)}</button></div>`).join('')
    + (LOST.has(id) && (rows.length || teams.length || left.length) ? '<div><p><small>暂时连不上，状态可能不是最新的，正在重试</small></p></div>' : '')
    + (rows.length || teams.length ? `<div><p><small>${rows.length > 3 ? `还有 ${rows.length - 3} 件。` : ''}${APART.has(id) ? '下一条消息会单独开始，不影响正在做的事' : teams.length ? `直接说话，由 ${esc(nameOf(teams.at(-1).lead))} 转达` : '直接说话，会加进正在做的事'}</small></p><button type="button" class="apart" data-work-apart aria-pressed="${APART.has(id)}">${ic('plus', 12)}另开一件事</button></div>` : left.length ? '<div><p><small>不占用 Bot，可以照常说话；跑完会叫醒它接着做</small></p></div>' : '');
  box.hidden = !rows.length && !over.length && !teams.length && !left.length; box.classList.toggle('rest', !teams.length && !rows.some(w => w.status === 'running')); box.classList.toggle('lost', LOST.has(id));
  if (box.dataset.html !== html) {
    const at = box.contains(document.activeElement) && document.activeElement, held = at && (at.matches('[data-work-apart]') ? '[data-work-apart]' : at.dataset.workSteps && `[data-work-steps="${cssId(at.dataset.workSteps)}"]`);
    box.innerHTML = html; box.dataset.html = html;
    if (held) box.querySelector(held)?.focus();
    tick();
  }
  clearTimeout(workTimer);
  if (all.length || teams.length || left.length) workTimer = setTimeout(async () => {
    if (id !== chatNow() || document.visibilityState !== 'visible') return void (workTimer = setTimeout(strip, 2500));
    const was = JSON.stringify(left), [now] = await Promise.all([API.get(`/v1/conversations/${id}/work`).catch(() => null), jobs.read(id)]);
    const moved = was !== JSON.stringify(jobs.of(id));
    // 状态变了，对话里多半也有新内容。
    // 大家刚交回、牵头的还没被叫醒时，没有在做的事，但还没完。
    if (now ? took(id, now) || moved || !now.length && team.openHere(id) : (LOST.add(id), strip(), false)) LIVE.reload?.();
  }, all.length || teams.length ? 2500 : 5000);
}
// 发送时取走「另开一件事」；发出后恢复。
const apart = id => ({ ...(APART.has(id) ? { new_topic: true } : {}), ...team.outgoing() });
const sentOff = id => { APART.delete(id); ENDED.delete(id); team.sent(id); strip() };
document.addEventListener('click', async e => {
  const stop = e.target.closest('[data-work-stop]');
  if (e.target.closest('[data-work-apart]')) { const id = chatNow(); if (!APART.delete(id)) APART.add(id); strip(); if (APART.has(id)) document.getElementById('ask')?.focus() }
  const list = e.target.closest('[data-work-steps]')?.dataset.workSteps;
  if (list) { if (!OPEN.delete(list)) OPEN.add(list); return strip() }
  const seen = e.target.closest('[data-work-seen]');
  if (seen) { const id = chatNow(); ENDED.set(id, (ENDED.get(id) || []).filter(x => x.task_id !== seen.dataset.workSeen)); return strip() }
  if (!stop) return;
  const run = stop.dataset.workStop;
  STOPPING.add(run); strip();
  try { await API.post(`/v1/runs/${run}/interrupt`) } catch (error) { STOPPING.delete(run); strip(); if (error.status !== 404) LIVE.toast?.('没有停下，请重试') }
});
const pairOf = a => [a.from_bot_id, a.bot_id].sort().join('|');
// 一条标识 { id, key, tasks: [{ a, log }] } 或 { id, key, mems }；key 相同且紧挨着的合并。
function chatItems(rows, { acts, mems, teams = [] }, show) {
  const tasks = new Map(), asked = new Map(), found = [];
  const since = rows.length >= 40 ? Date.parse(rows[0].created_at) : 0;
  const add = (at, item) => { if (Date.parse(at) >= since) found.push({ at: Date.parse(at), item }) };
  for (const a of acts) {
    // 交回结果后，发起方自己的话照常显示，不再多一行。
    if (a.kind !== 'handoff' && !WAKE[a.kind]) continue;
    const entry = { a, log: [] };
    tasks.set(a.task_id, entry);
    if (a.kind === 'handoff') add(a.created_at, { mark: { id: a.task_id, key: 'chat:' + pairOf(a), tasks: [entry] } });
  }
  // 分工合作：各部分收进一张卡，原文仍可点开；成员替这部分做的后续也算在它名下。
  const inTeam = new Set();
  for (const t of teams.filter(team.shown)) {
    const marks = t.parts.map(p => {
      const a = { kind: 'handoff', detail: p.title, created_at: p.started_at, ...tasks.get(p.task_id)?.a, task_id: p.task_id, bot_id: p.bot_id, from_bot_id: p.from_bot_id, title: p.title, status: p.status, waiting_on: p.waiting_on };
      const entry = { a, log: [] };
      for (const id of p.task_ids) { tasks.set(id, entry); inTeam.add(id) }
      return { id: p.task_id, key: 'chat:' + pairOf(a), tasks: [entry] };
    });
    if (Date.parse(t.updated_at) >= since) found.push({ at: Math.max(Date.parse(t.created_at) + 1, since), item: { wake: 1, team: t, marks } });
  }
  for (const [i, f] of [...found.entries()].reverse()) if (f.item.mark?.tasks && inTeam.has(f.item.mark.id)) found.splice(i, 1);
  for (const m of mems) add(m.created_at, { mark: { id: m.id, key: 'mem:' + (m.by_bot_id || m.bot_id || m.personal), mems: [m] } });
  for (const m of rows) {
    if (m.author_kind === 'bot' && m.author_name) NAMES.set(m.author_id, m.author_name);
    const entry = tasks.get(m.task_id), text = textOf(m), item = show(m);
    if (HEARD.has(m.id)) item.sent = sent(m);
    if (asksFor(m)) {
      asked.set(m.id, item);
      add(m.created_at, { mark: { id: m.id, key: 'ask:' + m.author_id, asks: [item] } });
      continue;
    }
    // 批准后的答复由那一行说明，不再另起一条。
    const parent = asked.get(m.reply_to), only = m.content?.length === 1 && m.content[0];
    if (parent && only?.type === 'notice' && /^(Approv|Denied|Not allowed)/.test(only.text)) { parent.told = only.text; continue }
    SAID.set(m.id, [m.author_name || (m.author_kind === 'user' ? '你' : nameOf(m.author_id)), text]);
    if (entry && m.id === entry.a.message_id) continue;
    if (m.author_kind === 'system' && m.content?.[0]?.type === 'notice') {
      // Going on after your answer or approval needs no line of its own.
      if (!entry && m.content[0].kind !== 'wake') add(m.created_at, { note: text });
      continue;
    }
    entry?.log.push(item);
    if (entry?.a.kind !== 'handoff') add(m.created_at, item);
  }
  // 唤醒写在它带来的第一条回复上；还没有回复就单独一行。
  for (const { a, log } of tasks.values()) {
    if (a.kind === 'handoff') continue;
    const first = log.find(x => !x.me);
    if (first) first.why = a; else add(a.created_at, { mark: { id: a.task_id, key: a.kind + ':' + a.bot_id, tasks: [{ a, log }] } });
  }
  const items = [];
  for (const { item } of found.sort((x, y) => x.at - y.at)) {
    if (!item.mark) { items.push(item); continue }
    if (!items.at(-1)?.wake || items.at(-1).team) items.push({ wake: 1, marks: [] });
    const marks = items.at(-1).marks, same = marks.find(k => k.key === item.mark.key);
    if (same) for (const part of ['tasks', 'mems', 'asks']) same[part]?.push(...item.mark[part]);
    else marks.push(item.mark);
  }
  return items;
}
const needsYou = a => a.status === 'waiting' && ['user', 'approval'].includes(a.waiting_on);
const stateOf = a => needsYou(a) ? '等你处理' : a.status === 'waiting' ? '等待中' : STATE[a.status] || a.status;
const asksFor = m => m.author_kind === 'bot' && m.status !== 'redacted' && m.content?.some(b => b.type === 'choice' && ['once', 'deny'].every(id => b.options?.some(o => o.id === id)));
const askBlock = m => m.raw.content.find(b => b.type === 'choice');
const lapsed = m => /^Approval expired/.test(m.told || '');
// [字, 样式]：等你批准 / 已允许 / 未允许 / 已过期
function askState(m) {
  const answer = askBlock(m).answered;
  return lapsed(m) ? [/said something first/.test(m.told) ? '已搁置' : '已过期', 'no'] : !answer ? ['等你批准', 'warn'] : answer === 'deny' ? ['未允许', 'no'] : ['已允许', 'ok'];
}
const asker = m => m.name || nameOf(m.raw.author_id);
// 说法由 chat-asks.js 提供，它读懂服务端的英文提示；没到之前先写概括。
function askText(m) {
  const who = asker(m), line = LIVE.plain?.(askBlock(m).prompt).replace(/\s+/g, ' ');
  return !line ? `${who} 有一个请求` : line.startsWith(who) ? line : `${who} ${line}`;
}
function askMark(asks) {
  const open = asks.filter(m => askState(m)[1] === 'warn'), last = open[0] || asks.at(-1), states = asks.map(askState);
  const same = states.every(s => s[0] === states[0][0]), count = text => states.filter(s => s[0] === text).length;
  const [text, tone] = open.length ? [open.length > 1 ? `${open.length} 个等你批准` : '等你批准', 'warn'] : same ? states[0]
    : [['已允许', '未允许', '已搁置', '已过期'].filter(count).map(t => `${t} ${count(t)}`).join('，'), 'no'];
  return [askText(last) + (asks.length > 1 ? ` 等 ${asks.length} 个请求` : ''), text, tone];
}
function markText({ tasks, mems, asks }) {
  if (asks) return askMark(asks)[0];
  if (mems) {
    const m = mems[0], bot = m.by_bot_id || m.bot_id;
    return bot ? `${nameOf(bot)} 更新了记忆` : m.personal ? '更新了关于你的记忆' : '更新了项目记忆';
  }
  const a = tasks[0].a, n = tasks.length;
  if (a.kind === 'handoff') return `${nameOf(a.from_bot_id)} 与 ${nameOf(a.bot_id)} 私聊 · ${tasks.at(-1).a.title}`;
  return `${nameOf(a.bot_id)} ${WAKE[a.kind][0]} · ${n > 1 ? `${n} 次` : a.title}`;
}
const alertOf = a => needsYou(a) || a.status === 'failed' ? `<em>${esc(stateOf(a))}</em>` : '';
const wakeLine = (a, n = 1) => `<i class="${a.kind}">${ic(WAKE[a.kind][1], 12, 2)}</i><b>${WAKE[a.kind][0]}</b>${n > 1 ? `<span>${n} 次</span>` : `<span data-work="${esc(a.title)}" data-by="${LIVE.keyOf[a.bot_id] || ''}" data-bare>${esc(a.title)}</span>`}`;
const whyHtml = a => `<button type="button" class="wk" data-mark="${esc(a.task_id)}" title="${esc(a.title)}">${wakeLine(a)}${alertOf(a)}</button>`;
// 小头像点了也是打开这一条，不是 Bot 设置。
const small = id => LIVE.keyOf[id] ? av(LIVE.keyOf[id], 1).replace(/ data-studio-bot="[^"]*"/, '') : `<span class="av gray sm">${LIVE.face()}</span>`;
// 平时不写状态，只有要你处理或没做完时才提示。
function wakeHtml({ marks, team: whole }) {
  if (whole) return team.card(whole);
  if (!LIVE.plain && marks.some(k => k.asks)) LIVE.chat?.needAsks();
  return `<div class="marks">${marks.map(k => {
    if (k.asks) {
      const [text, state, tone] = askMark(k.asks);
      return `<button type="button" class="mark" data-mark="${esc(k.id)}" title="${esc(text)}"><span data-does="${esc(text)}">${esc(text)}</span><em class="${tone}">${esc(state)}</em>${ic('chevL', 11)}</button>`;
    }
    const all = (k.tasks || []).map(t => t.a), alert = all.find(needsYou) || (all.at(-1)?.status === 'failed' && all.at(-1));
    if (all[0]?.kind === 'handoff') {
      const seat = id => `<span>${small(id)}<small>${esc(nameOf(id))}</small></span>`, live = all.some(a => ['queued', 'running'].includes(a.status));
      return `<button type="button" class="mark pair${live ? ' live' : ''}" data-mark="${esc(k.id)}" title="${esc(markText(k))}" aria-label="${esc(markText(k))}${live ? '，正在进行' : ''}">${seat(all[0].from_bot_id)}${SWAP}${seat(all[0].bot_id)}${alert ? `<em>${esc(stateOf(alert))}</em>` : ''}</button>`;
    }
    if (all.length) return `<button type="button" class="mark" data-mark="${esc(k.id)}" title="${esc(markText(k))}" aria-label="${esc(markText(k))}">${small(all[0].bot_id)}<span class="wk">${wakeLine(all[0], all.length)}</span>${alert ? `<em>${esc(stateOf(alert))}</em>` : ''}</button>`;
    return `<button type="button" class="mark" data-mark="${esc(k.id)}"><i class="mk">${ic('brain', 12, 2)}</i><span>${esc(markText(k))}</span>${ic('chevL', 11)}</button>`;
  }).join('')}</div>`;
}

const team = mountTeams({ LIVE, S, API, esc, ic, small, nameOf, far, since, spent, tick, chatNow, redraw: strip });
const jobs = mountJobs({ LIVE, S, API, esc, ic, nameOf, spent, since, far, dueText, tick, chatNow, redraw: strip, stepped });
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
// 旧版本在外部内容前面写了出处编号，看的人用不上。
const memText = item => item.content.replace(/^Reported in message [0-9a-f-]{36}: /, '');
const shelved = m => m.status === 'archived', goneMem = m => m.undone || !!MEM.get(m.id)?.gone;
const keyMem = m => m.importance >= .8 || m.tier === 'confirmed';
// 同一条记忆改过几次，只看最近一次。
function memNow(mems) {
  const last = new Map();
  for (const m of [...mems].sort((a, b) => a.undone - b.undone || (a.created_at < b.created_at ? 1 : -1))) if (!last.has(m.memory_id)) last.set(m.memory_id, m);
  return [...last.values()];
}
const memOpen = mems => memNow(mems).filter(m => !goneMem(m) && !shelved(m));
// 重点直接看，其余按种类收起，打开才读正文。
function memParts(mems) {
  const all = memNow(mems), live = all.filter(m => !shelved(m)), rest = live.filter(m => !keyMem(m)), few = live.length <= 5;
  const kinds = [...new Set(rest.map(m => m.kind))].map(kind => { const rows = rest.filter(m => m.kind === kind); return { id: kind, name: MEM_KIND[kind] || '其他', note: rows.every(m => m.tier === 'tentative') ? '待核实，没用上会自动归档' : '', rows } });
  const old = all.filter(shelved);
  return { top: few ? live : live.filter(keyMem), few, folds: [...few ? [] : kinds, ...old.length ? [{ id: 'archived', name: '已归档', note: 'Bot 不再用到，可以恢复', rows: old }] : []] };
}
const memSeen = mems => { const { top, folds } = memParts(mems); return [...top, ...folds.filter(f => view?.folds?.has(f.id)).flatMap(f => f.rows)] };
function memHtml(mems) {
  const { top, few, folds } = memParts(mems), open = memOpen(mems), n = view?.pick?.size || 0, off = view?.busy ? ' disabled' : '';
  const bar = open.length < 2 ? '' : view?.pick ? `<div class="memb"><span role="status">${view.busy ? '正在撤销…' : `已选 ${n} 条`}</span><button type="button" class="btn sm2 primary" data-mem-bulk="off"${n ? off : ' disabled'}>撤销选中的</button><button type="button" class="btn sm2" data-mem-bulk="stop"${off}>取消</button></div>`
    : `<div class="memb"><span role="status">${view?.busy ? '正在撤销…' : ''}</span><button type="button" class="btn sm2" data-mem-bulk="pick"${off}>多选</button><button type="button" class="btn sm2" data-mem-bulk="all"${off}>这批都不要</button></div>`;
  return bar + (top.length && !few ? '<h3 class="mhead">重点</h3>' : '') + (top.length ? `<div>${top.map(memRow).join('')}</div>` : '')
    + folds.map(f => { const on = !!view?.folds?.has(f.id); return `<button type="button" class="mfold" data-mem-fold="${f.id}" aria-expanded="${on}"><b>${esc(f.name)} ${f.rows.length}</b><span>${esc(f.note)}</span>${ic('chevL', 12)}</button>${on ? `<div>${f.rows.map(memRow).join('')}</div>` : ''}` }).join('');
}
async function memOff(m) {
  try {
    if (!MEM.get(m.id)?.item) await memRead(m);
    const s = MEM.get(m.id), op = s.item.lineage?.length && s.item.lineage[0].id !== m.id ? 'forget' : 'undo';
    await API.post(op === 'forget' ? `/v1/memory/${m.memory_id}/retract` : `/v1/memory/lineage/${m.id}/undo`);
    s.gone = op;
    return true;
  } catch { MEM.set(m.id, { ...MEM.get(m.id), err: '没有成功，请重试' }) }
}
async function memBulk(what) {
  const now = view;
  if (!now?.mark.mems || now.busy) return;
  if (what === 'pick' || what === 'stop') { now.pick = what === 'pick' ? new Set() : null; return draw() }
  const rows = memOpen(now.mark.mems).filter(m => what === 'all' || now.pick?.has(m.id));
  if (!rows.length || what === 'all' && !confirm(`这 ${rows.length} 条都不要？Bot 以后不会再用到它们。`)) return;
  now.busy = true; draw();
  let left = rows.length;
  const queue = [...rows];
  await Promise.all([1, 2, 3, 4].map(async () => { for (let m; (m = queue.shift());) if (await memOff(m)) { left--; now.pick?.delete(m.id) } }));
  now.busy = false; now.note = left ? `${left} 条没有撤销成功，请重试` : '';
  if (!left) now.pick = null;
  if (view === now) draw();
}
function memRow(m) {
  const s = MEM.get(m.id) || {}, item = s.item, gone = m.undone || s.gone;
  const seen = !item ? (s.err || '读取中…') : item.sensitivity === 'sensitive' ? '敏感内容，请到设置的「记忆」里查看' : memText(item);
  // 之后又改过的记忆不能只退回这一步，改为整条忘掉。
  const changed = item?.lineage?.length && item.lineage[0].id !== m.id;
  const kept = item?.status === 'active' && item.sensitivity !== 'sensitive', off = shelved(m), pick = view?.pick && !gone && !off;
  const act = (op, text) => `<button type="button" data-mem="${esc(m.id)}" data-op="${op}"${s.busy ? ' disabled' : ''}>${text}</button>`;
  const what = [memWhere(m), MEM_KIND[item?.kind], MEM_OP[m.operation], item?.tier === 'tentative' ? '待核实' : item?.tier === 'confirmed' && '你说过'].filter(Boolean).join(' · ');
  return `<div class="mem${gone ? ' gone' : ''}${pick ? ' pick' : ''}">${pick ? `<input type="checkbox" data-mem-pick="${esc(m.id)}" aria-label="选中这条"${view.pick.has(m.id) ? ' checked' : ''}>` : ''}${s.edit ? `<textarea aria-label="修改记忆" data-mem-text="${esc(m.id)}" maxlength="4000">${esc(s.draft ?? memText(item))}</textarea>` : `<p>${esc(seen)}</p>`}
    ${memFrom(m, item) ? `<div class="mf">${esc(memFrom(m, item))}</div>` : ''}<div class="mm"><span>${esc(gone ? (s.gone === 'forget' ? '已忘掉' : '已撤销') : s.err && item ? s.err : what)}</span>${gone || !item || pick ? '' : off ? act('restore', '恢复') : s.edit ? act('save', '保存') + act('cancel', '取消') : (kept ? act('edit', '修改') : '') + (changed ? act('forget', '忘掉') : act('undo', '撤销'))}</div></div>`;
}
const memRead = async m => MEM.set(m.id, { item: await API.get('/v1/memory/' + m.memory_id) });
async function memLoad(mems) {
  const todo = memSeen(mems).filter(m => !m.undone && !MEM.has(m.id));
  await Promise.all(todo.map(m => { MEM.set(m.id, {}); return memRead(m).catch(e => MEM.set(m.id, { err: e.status === 404 ? '这条记忆已删除' : '没有读到，返回后再进来重试' })) }));
  if (todo.length) draw();
}
async function memAct(button) {
  const m = view?.mark.mems?.find(x => x.id === button.dataset.mem), s = m && MEM.get(m.id), op = button.dataset.op;
  if (!s || s.busy) return;
  s.err = '';
  if (op === 'edit' || op === 'cancel') { s.edit = op === 'edit'; delete s.draft; draw(); if (s.edit) document.querySelector(`[data-mem-text="${cssId(m.id)}"]`)?.focus(); return }
  const text = s.draft?.trim();
  if (op === 'save' && (!text || text === memText(s.item))) { s.edit = false; return draw() }
  s.busy = true; draw();
  try {
    if (op === 'save') { await API.patch('/v1/memory/' + m.memory_id, { content: text, version: s.item.version }); await memRead(m) }
    else if (op === 'restore') { await API.post(`/v1/memory/${m.memory_id}/feedback`, { signal: 'restore', version: s.item.version }); m.status = 'active'; await memRead(m) }
    else { await API.post(op === 'forget' ? `/v1/memory/${m.memory_id}/retract` : `/v1/memory/lineage/${m.id}/undo`); s.gone = op }
  } catch (e) {
    if (e.status === 409) { await memRead(m).catch(() => {}); Object.assign(MEM.get(m.id), { err: '这条记忆刚被改过，已显示最新内容' }) }
    else s.err = '没有成功，请重试';
  }
  Object.assign(MEM.get(m.id), { busy: false }); draw();
}

// 详情在自己的小窗口里，对话照常可用。对话刷新时跟着更新，切走就关闭。私聊列出当前对话里这两个 Bot 的全部往来。
let view = null;
const chatKey = () => S.asst && S.atab === 'chat' ? S.ws + ':' + S.conv[S.ws] : '';
const marksNow = () => {
  const items = S.msgs[S.ws][S.conv[S.ws]] || [];
  return items.flatMap(m => m.marks || (m.why ? [{ id: m.why.task_id, key: 'why', tasks: [{ a: m.why, log: items.filter(x => x.raw?.task_id === m.why.task_id).map(x => ({ ...x, why: null })) }] }] : []));
};
const holds = (k, id) => k.id === id || k.asks?.some(m => m.id === id) || k.tasks?.some(t => t.a.task_id === id);
const face = id => LIVE.keyOf[id] ? av(LIVE.keyOf[id]) : `<span class="av gray">${LIVE.face()}</span>`;
const seg = (a, text) => `<div class="md-seg" data-seg="${esc(a.task_id)}">${esc(text)}<span class="${a.status === 'waiting' || a.status === 'failed' ? 'warn' : ''}">${esc(stateOf(a))}</span></div>`;
// 附件只写了名字和编号，点开时才读全文。
const DOC_LINE = /^- 《(.+)》（(\d+) 字）· ([0-9a-f-]{36})$/, DOCS = new Map();
function said(a) {
  const kept = [], docs = [];
  for (const line of (a.detail || a.title).split('\n')) {
    const m = DOC_LINE.exec(line);
    if (m) docs.push(m); else if (!line.startsWith('附件原文（用 ')) kept.push(line);
  }
  return `<p>${esc(kept.join('\n').trim())}</p>` + docs.map(([, name, size, id]) => {
    const s = DOCS.get(id);
    return `<div class="md-doc"><button type="button" class="btn sm2" data-doc="${esc(id)}" data-doc-task="${esc(a.task_id)}" aria-expanded="${!!s}">${ic('file', 13)}<span>${esc(name)}</span><small>${esc(size)} 字</small></button>${
      s ? `<pre tabindex="0" aria-label="${esc(name)}">${esc(s.text ?? s.err ?? '正在读取…')}</pre>` : ''}</div>`;
  }).join('');
}
async function docToggle(b) {
  const id = b.dataset.doc, uid = LIVE.uid;
  if (DOCS.delete(id)) draw();
  else {
    DOCS.set(id, {}); draw();
    try {
      const rows = await API.get(`/v1/tasks/${b.dataset.docTask}/documents`);
      if (LIVE.uid !== uid || !DOCS.has(id)) return;
      const found = rows.find(r => r.id === id);
      DOCS.set(id, found ? { text: found.text } : { err: '这份附件已不在' });
    } catch { if (DOCS.has(id)) DOCS.set(id, { err: '没有读到，请再点一次' }) }
    draw();
  }
  document.querySelector(`#mdet [data-doc="${cssId(id)}"]`)?.focus();
}
// 谁、想做什么、在哪里、什么时候、结果如何；还没决定的就在这里批准。
function askHtml(m) {
  const b = askBlock(m), [state, tone] = askState(m), full = b.answered && b.options.find(o => o.id === b.answered);
  return `<div class="md-ask" data-seg="${esc(m.id)}"><div><span class="md-st ${tone}">${esc(state)}</span><span>${esc(hhmm(m.raw.created_at))}</span>${full && !['once', 'deny'].includes(full.id) ? `<span>${esc(LIVE.plain?.(full.label) || full.label)}</span>` : ''}</div>${
    LIVE.askHtml ? LIVE.askHtml(b.prompt, asker(m)) : `<p>${esc(b.prompt)}</p>`}${tone === 'warn' && LIVE.askButtons ? `<div class="cvq">${LIVE.askButtons(m)}</div>` : ''}</div>`;
}
function bodyHtml(mark) {
  if (mark.asks) return mark.asks.map(askHtml).join('');
  if (mark.mems) return memHtml(mark.mems);
  const talk = mark.tasks[0].a.kind === 'handoff';
  const left = mark.tasks[0].a.from_bot_id, side = (id, html) => `<div class="talk${id === left ? '' : ' r'}">${html}</div>`;
  const tasks = talk ? marksNow().filter(k => k.key === mark.key).flatMap(k => k.tasks) : mark.tasks;
  return (tasks.length ? tasks : mark.tasks).map(({ a, log }) => talk
    ? seg(a, `${nameOf(a.from_bot_id)} 交给 ${nameOf(a.bot_id)}`) + side(a.from_bot_id, `<div class="msg">${face(a.from_bot_id)}<div class="b"><div class="h"><b>${esc(nameOf(a.from_bot_id))}</b>${esc(hhmm(a.created_at))}</div>${said(a)}</div></div>`)
      + (log.map(m => side(m.raw?.author_id, msgHtml(m))).join('') || '<p class="cnote">还没有回复</p>')
    : seg(a, `${hhmm(a.created_at)} · ${a.title}`) + `<div class="md-why">${said(a)}</div>` + log.map(msgHtml).join('')).join('');
}
const memCount = mems => { const open = memOpen(mems), key = open.filter(keyMem).length; return `记了 ${open.length} 条${key && key < open.length ? `，重点 ${key} 条` : ''}` };
function heads(mark) {
  if (mark.mems) return [markText(mark), memCount(mark.mems), view?.note || '不用逐条看，也不用批准。记错了可以改，或者撤销。'];
  if (mark.asks) return [`${asker(mark.asks[0])} 的请求`, `${mark.asks.length} 个`, ''];
  const a = mark.tasks[0].a;
  return a.kind === 'handoff' ? [`${nameOf(a.from_bot_id)} 与 ${nameOf(a.bot_id)}`, 'Bot 私聊', '想补充要求，回到对话里 @ 其中一个 Bot。']
    : [nameOf(a.bot_id), WAKE[a.kind][0], ''];
}
function open(id) {
  const mark = marksNow().find(k => holds(k, id)); if (!mark) return;
  // 每次进入都重新读，别处改过的也能看到；没写完的修改留着。
  for (const m of mark.mems || []) if (!MEM.get(m.id)?.draft && !MEM.get(m.id)?.gone) MEM.delete(m.id);
  const [title, sub, foot] = heads(mark), talk = mark.tasks?.[0].a;
  const old = document.getElementById('mdet'), spot = old && [old.offsetLeft, old.offsetTop];
  old?.remove();
  const box = Object.assign(document.createElement('section'), { id: 'mdet' });
  box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', title);
  box.innerHTML = `<header tabindex="0" title="按住拖动">${talk ? `<span class="duo">${talk.kind === 'handoff' ? small(talk.from_bot_id) + SWAP : ''}${small(talk.bot_id)}</span>` : mark.mems ? `<i class="mk">${ic('brain', 14, 2)}</i>` : ''}<div><b>${esc(title)}</b><span>${esc(sub)}</span></div>
    <button type="button" class="iconbtn" data-mark-back aria-label="关闭" title="关闭">${ic('x', 16)}</button></header><div class="abody scroll"></div>${foot ? `<footer>${esc(foot)}</footer>` : ''}`;
  document.body.append(box);
  view = { id, mark, chat: chatKey(), html: '', folds: new Set() };
  draw();
  // 内容少时窗口也小；挨着助手栏打开，拖到哪里，下一个就在哪里。
  const put = movable(box, 'header', () => {}), wide = document.getElementById('asst').getBoundingClientRect().left;
  if (innerWidth > 760) {
    const inner = box.querySelector('.abody'), extra = inner.scrollHeight - inner.clientHeight;
    if (extra <= 0) box.style.height = Math.max(240, box.offsetHeight - inner.clientHeight + [...inner.children].reduce((n, el) => n + el.offsetHeight + 14, 24)) + 'px';
    put(...(spot || [wide - box.offsetWidth - 12, (innerHeight - box.offsetHeight) / 2]));
  }
  const body = box.querySelector('.abody'), at = body.querySelector(`[data-seg="${cssId(id)}"]`);
  body.scrollTop = at ? at.getBoundingClientRect().top - body.getBoundingClientRect().top - 14 : 0;
  box.querySelector('[data-mark-back]').focus();
  if (mark.mems) void memLoad(mark.mems);
  return true;
}
function draw() {
  const body = document.querySelector('#mdet .abody'); if (!view || !body) return;
  // 已滑出加载范围的动态保留最后的内容，不打断阅读。
  view.mark = marksNow().find(k => holds(k, view.id)) || view.mark;
  if (view.mark.mems) void memLoad(view.mark.mems);
  const html = bodyHtml(view.mark), [, sub, foot] = heads(view.mark), head = document.querySelector('#mdet>header>div>span'), end0 = document.querySelector('#mdet>footer');
  if (view.mark.mems) { if (head.textContent !== sub) head.textContent = sub; if (end0.textContent !== foot) end0.textContent = foot }
  if (html === view.html) return;
  const talk = view.mark.tasks, end = talk && view.html && body.scrollHeight - body.scrollTop - body.clientHeight < 40, top = body.scrollTop;
  // 重画会丢掉焦点，Esc 就关不掉了：回到同一个附件，否则回到返回按钮。
  const at = body.contains(document.activeElement) && !document.activeElement.matches('textarea') ? document.activeElement : null;
  const same = at && ['doc', 'memFold', 'memPick', 'memBulk'].filter(k => at.dataset[k]).map(k => `[data-${k.replace(/[A-Z]/g, c => '-' + c.toLowerCase())}="${cssId(at.dataset[k])}"]:not(:disabled)`)[0];
  view.html = html; body.innerHTML = html;
  if (at) (same && body.querySelector(same) || document.querySelector('#mdet [data-mark-back]'))?.focus({ preventScroll: true });
  body.scrollTop = end ? body.scrollHeight : top;
}
function close(refocus) {
  const id = view?.id; view = null;
  const mark = refocus && marksNow().find(k => holds(k, id));
  document.getElementById('mdet')?.remove();
  if (mark) document.querySelector(`#abody [data-mark="${cssId(mark.id)}"]`)?.focus();
}
new MutationObserver(() => { if (view) chatKey() === view.chat ? draw() : close() })
  .observe(document.getElementById('asstInner'), { childList: true });
document.addEventListener('click', e => {
  const fold = e.target.closest('[data-mem-fold]')?.dataset.memFold, bulk = e.target.closest('[data-mem-bulk]'), pick = e.target.closest('[data-mem-pick]');
  if (view && fold) { if (!view.folds.delete(fold)) view.folds.add(fold);
    // 展开后内容变长，窗口跟着长到平常的高度。
    const box = document.getElementById('mdet'); draw();
    if (innerWidth > 760 && box.offsetHeight < 600) { box.style.height = ''; box.style.top = Math.max(12, Math.min(box.offsetTop, innerHeight - box.offsetHeight - 12)) + 'px' }
    return }
  if (view && bulk) return void memBulk(bulk.dataset.memBulk);
  if (view?.pick && pick) { if (!view.pick.delete(pick.dataset.memPick)) view.pick.add(pick.dataset.memPick); return draw() }
  const mark = e.target.closest('[data-mark]'), act = e.target.closest('[data-mem][data-op]'), doc = e.target.closest('#mdet [data-doc]');
  if (mark) open(mark.dataset.mark);
  else if (act) void memAct(act);
  else if (doc) void docToggle(doc);
  else if (e.target.closest('[data-mark-back]')) close(true);
});
document.addEventListener('input', e => { const s = MEM.get(e.target.dataset?.memText); if (s) s.draft = e.target.value });
document.addEventListener('keydown', e => {
  if (!view || e.key !== 'Escape' || !e.target.closest('#mdet')) return;
  e.preventDefault(); e.stopPropagation(); close(true);
}, true);

return { load, chatItems, wakeHtml, whyHtml, open, strip, busy, apart, sentOff, named: team.choice };
}
