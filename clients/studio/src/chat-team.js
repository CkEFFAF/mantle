/* ---------- 分工合作（0022） ----------
 * 几个 Bot 做一件事：对话里一张卡，每人一行，写它那部分、做到哪了、用了多久；点开看往来原文。
 * 输入框里 @ 了两个以上 Bot 时，上面多一行「分工合作 / 各自回答」，发送前点一下就能换。
 * 构建时并进 chat-activity.js。数据来自 /v1/conversations/{id}/teams，由任务推导，不另存。
 */
const TEAM_CSS = `
.team{flex:none;margin:4px 0;border:1px solid var(--line);border-radius:12px;background:var(--surface);overflow:hidden;font-size:13px}
.team>header{display:flex;align-items:center;gap:8px;padding:8px 8px 8px 12px;min-height:44px;box-sizing:border-box} .team>header>button:first-child{flex:1;min-width:0;display:flex;align-items:center;gap:8px;text-align:left;border-radius:6px} .team>header>button:first-child:focus-visible,.team li>button:focus-visible{outline:2px solid var(--accent);outline-offset:-1px}
.team .tmn{flex:1;min-width:0;line-height:1.4} .team .tmn b,.team .tmn small{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap} .team .tmn b{font-weight:600} .team small{font-size:12px;color:var(--muted)}
.team .tmf{flex:none;display:flex} .team .tmf>*+*{margin-left:-7px} .team .tmf .av{box-shadow:0 0 0 2px var(--surface)} .team header button>svg:last-child{flex:none;color:var(--muted);transition:transform .15s} .team:not(.fold) header button:first-child>svg:last-child{transform:rotate(90deg)}
.team ul{list-style:none;margin:0;padding:0;border-top:1px solid var(--line2)} .team.fold ul,.team.fold footer{display:none}
.team li{display:flex;align-items:flex-start;gap:4px;padding-right:8px} .team li+li{border-top:1px solid var(--line2)} .team li>:first-child{flex:1;min-width:0;display:flex;align-items:flex-start;gap:9px;padding:9px 8px 9px 12px;text-align:left} .team li>button:first-child:hover{background:var(--gray-soft)}
.team .tmb{flex:1;min-width:0;display:flex;flex-direction:column;gap:3px} .team .tmw{display:flex;align-items:baseline;gap:8px;min-width:0} .team .tmw>b{flex:0 1 auto;min-width:0;font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap} .team .tmw i{flex:none;padding:0 6px;border-radius:8px;background:var(--accent-soft);color:var(--accent-ink);font-size:11px;font-style:normal;line-height:18px}
.team .tms{margin-left:auto;flex:none;font-size:12px;color:var(--muted);font-variant-numeric:tabular-nums} .team .tms.run{color:var(--accent-ink)} .team .tms.ok{color:var(--ok)} .team .tms.warn{color:var(--warn)} .team .tms.no{color:var(--rose)}
.team .tmt{color:var(--muted);line-height:1.5;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden;overflow-wrap:anywhere} .team li.sub>:first-child{padding-left:30px} .team li>.iconbtn{flex:none;margin-top:7px}
.team footer{padding:7px 12px;border-top:1px solid var(--line2);font-size:12px;color:var(--muted)}
#askTeam{display:flex;align-items:center;flex-wrap:wrap;gap:4px 10px;margin:0 12px 6px;font-size:12.5px;color:var(--muted)} #askTeam[hidden]{display:none} #askTeam>span:last-child{flex:1 1 150px;min-width:0}
#askTeam .tmsw{display:inline-flex;padding:2px;border-radius:9px;background:var(--gray-soft)} #askTeam .tmsw button{padding:3px 10px;border-radius:7px;color:var(--muted);font-size:12.5px} #askTeam .tmsw button[aria-pressed=true]{background:var(--surface);color:var(--fg);font-weight:500;box-shadow:0 1px 3px var(--shadow)}
@media (pointer:coarse){#askTeam .tmsw button{min-height:36px;padding:3px 14px}.team li>.iconbtn{min-width:36px;min-height:36px}}
`;
// 和服务端的判断一致（runtime/teamwork.py）；发送时明说，不让两边各猜各的。
const EACH = /各自|各说|各抒|各写|各做|各给|分别(?:说|谈|讲|回答|评价|给出|发表|写|做)|(?:都|每人|每位|每个人|大家|你们).{0,6}(?:说说|谈谈|聊聊|怎么看|看法|意见|观点|想法|建议|投票|选哪|选一)|\b(?:each of you|separately|independently)\b/i;
const ALL = ['所有人', '全体成员', 'everyone', 'all'];
function mountTeams({ LIVE, S, API, esc, ic, small, nameOf, far, since, spent, tick, chatNow, redraw }) {
  const TEAMS = new Map(), CHOSEN = new Map(), FLIPPED = new Set(), STOPS = new Set();
  const list = id => TEAMS.get(id) || [];
  // 接着上次的事说话时，牵头的可能自己就做完了：没有分出去就不画卡。
  const shown = t => t.parts.length > 0 || !t.follows && t.state === 'splitting';
  const live = t => ['splitting', 'working', 'merging'].includes(t.state);
  const of = w => w.team && list(chatNow()).find(t => t.task_id === w.team && shown(t));
  const openHere = id => list(id).some(t => live(t) && shown(t));
  const took = p => p.ended_at ? spent(p.started_at, Date.parse(p.ended_at)) : '';
  function partState(t, p) {
    if (p.status === 'waiting') return p.waiting_on === 'user' ? ['等你回答', 'warn'] : p.waiting_on === 'approval' ? ['等你批准', 'warn']
      : [(p.waiting_on === 'device' ? '设备离线' : p.waiting_on === 'quota' ? '额度用完' : '等待中') + (p.held_up ? `，已告诉${nameOf(t.lead)}` : ''), 'warn'];
    if (p.status === 'running') return [since(p.started_at) || '进行中', 'run', 1];
    return { queued: ['排队', ''], paused: ['已暂停', ''], done: [`已交回 · ${took(p)}`, 'ok'], failed: ['没有完成', 'no'], cancelled: ['已停止', ''] }[p.status] || [p.status, ''];
  }
  function leadState(t) {
    if (t.lead_status === 'waiting' && live(t)) return t.lead_waiting_on === 'user' ? ['等你回答', 'warn'] : t.lead_waiting_on === 'approval' ? ['等你批准', 'warn'] : ['等设备上线', 'warn'];
    const busy = ['queued', 'running'].includes(t.lead_status);
    return { splitting: ['正在分工', 'run'], working: busy ? ['正在做自己的部分', 'run'] : ['等大家交回', ''], merging: ['正在核对、合并', 'run'], done: ['已给出结果', 'ok'], stopped: ['已停止', ''], failed: ['没有完成', 'no'] }[t.state];
  }
  const back = t => t.parts.filter(p => p.status === 'done').length;
  const STATE = t => ({ splitting: '正在分工', working: `已交回 ${back(t)}/${t.parts.length}`, merging: '都交回了，正在合并', done: `做完了，用时 ${spent(t.created_at, Date.parse(t.updated_at))}`, stopped: '已停止', failed: '没有完成' })[t.state];
  const amount = n => n >= 1e4 ? `${(n / 1e4).toFixed(n >= 1e5 ? 0 : 1)} 万` : String(n);
  const cost = c => Object.entries(c).filter(([, v]) => v >= .005).map(([k, v]) => ({ usd: '$', cny: '¥' }[k] || k + ' ') + v.toFixed(2)).join(' + ');
  const usage = t => t.usage.tokens ? `共用 ${amount(t.usage.tokens)} tokens${cost(t.usage.cost) ? `，约 ${cost(t.usage.cost)}` : ''}` : '';
  const line = (who, [state, tone, raw], what, extra = '', tag = '') => `${small(who)}<span class="tmb"><span class="tmw"><b>${esc(nameOf(who))}</b>${tag}<span class="tms ${tone}">${raw ? state : esc(state)}</span></span>${what}${extra}</span>`;
  function card(t) {
    const on = live(t), fold = on ? FLIPPED.has(t.task_id) : !FLIPPED.has(t.task_id), all = [...new Set([t.lead, ...t.members])];
    setTimeout(tick, 0);
    const rows = t.parts.map(p => {
      const running = p.status === 'running', open = !['done', 'failed', 'cancelled'].includes(p.status), sub = p.from_bot_id !== t.lead;
      return `<li${sub ? ' class="sub"' : ''}><button type="button" data-mark="${esc(p.task_id)}" title="看往来原文">${line(p.bot_id, partState(t, p), `<span class="tmt">${sub ? `${esc(nameOf(p.from_bot_id))} 请它做：` : ''}<span data-work="${esc(p.title)}" data-by="${LIVE.keyOf[p.bot_id] || ''}" data-bare>${esc(p.title)}</span></span>`, running ? far(p.report, p.started_at) : '')}</button>${
        open && on ? `<button type="button" class="iconbtn sm" data-team-stop="${esc(p.task_ids.at(-1))}" data-one aria-label="只停下 ${esc(nameOf(p.bot_id))} 这部分" title="只停下这部分"${STOPS.has(p.task_ids.at(-1)) ? ' disabled' : ''}>${ic('x', 13)}</button>` : ''}</li>`;
    });
    const idle = t.state === 'splitting' ? all.filter(id => id !== t.lead).map(id => `<li><div>${line(id, ['等分工', ''], '')}</div></li>`) : [];
    const lead = `<li><div>${line(t.lead, leadState(t), '', on && t.lead_status === 'running' ? far(t.lead_report, null) : '', '<i>牵头</i>')}</div></li>`;
    return `<section class="team${fold ? ' fold' : ''}" data-team="${esc(t.task_id)}" aria-label="分工合作"><header><button type="button" data-team-fold aria-expanded="${!fold}"><span class="tmf">${all.slice(0, 4).map(small).join('')}</span><span class="tmn"><b>${all.length} 个 Bot 分工合作</b><small role="status">${esc(STATE(t))}</small></span>${ic('caret', 13)}</button>${
      on ? `<button type="button" class="btn sm2" data-team-stop="${esc(t.task_id)}"${STOPS.has(t.task_id) ? ' disabled' : ''}>${STOPS.has(t.task_id) ? '正在停…' : '全部停止'}</button>` : ''}</header><ul>${lead}${rows.join('')}${idle.join('')}</ul>${usage(t) ? `<footer>${esc(usage(t))}</footer>` : ''}</section>`;
  }
  const strip = t => `<div><i class="spin"></i><p title="${esc(t.title)}">${esc(nameOf(t.lead))} 等 ${new Set([t.lead, ...t.members]).size} 个 Bot 正在合作 <small>${esc(t.title)}</small></p>${since(t.created_at)}<button type="button" class="btn sm2" data-team-stop="${esc(t.task_id)}"${STOPS.has(t.task_id) ? ' disabled' : ''}>${STOPS.has(t.task_id) ? '正在停…' : '停止'}</button></div>`;

  // 输入框里 @ 到的 Bot，按出现顺序；名字取最长的那个，和服务端一样。
  function named(text) {
    const cid = S.conv[S.ws], room = LIVE.rooms[cid], ids = cid === 'g' ? LIVE.spaces?.[S.ws]?.bot_ids : room?.bot_ids;
    const bots = (ids || []).map(id => LIVE.bots.find(b => b.id === id)).filter(b => b?.status === 'active'), found = new Set();
    let everyone = false;
    for (const at of text.matchAll(/(?<![A-Za-z0-9._%+@＠-])[@＠](?=\S)/g)) {
      const rest = text.slice(at.index + 1).toLowerCase();
      const fits = word => word && rest.startsWith(word.toLowerCase()) && !(/[a-z0-9_-]$/i.test(word) && /^[a-z0-9_-]/.test(rest.slice(word.length)));
      const hits = bots.flatMap(b => [b.slug, b.name].filter(fits).map(w => [w.length, b])).sort((x, y) => y[0] - x[0]);
      if (hits.length) found.add(hits[0][1]); else if (!room?.shared && ALL.some(fits)) { everyone = true; bots.forEach(b => found.add(b)) }
    }
    return { bots: [...found], everyone };
  }
  const input = () => document.getElementById('ask');
  function plan() {
    const id = chatNow(), text = id && input()?.value || '';
    if (!/[@＠]/.test(text)) return CHOSEN.delete(id), null;
    const { bots, everyone } = named(text);
    if (bots.length < 2) return null;
    return { bots, together: CHOSEN.get(id) ?? (!everyone && !EACH.test(text)) };
  }
  function choice() {
    const now = plan(), form = document.getElementById('composer');
    let box = document.getElementById('askTeam');
    if (!box) { if (!now || !form) return; box = Object.assign(document.createElement('div'), { id: 'askTeam' }); box.setAttribute('role', 'group'); box.setAttribute('aria-label', '几个 Bot 怎么做'); form.before(box) }
    box.hidden = !now;
    const pick = (on, text) => `<button type="button" data-team-pick="${on}" aria-pressed="${now.together === on}">${text}</button>`;
    const html = now ? `<span class="tmsw">${pick(true, '分工合作')}${pick(false, '各自回答')}</span><span>${now.together ? `${esc(now.bots[0].name)} 牵头分工，最后给一份结果` : `${now.bots.length} 个 Bot 各答各的`}</span>` : '';
    if (box.dataset.html === html) return;
    const held = box.contains(document.activeElement);
    box.innerHTML = box.dataset.html = html;
    if (held) box.querySelector('[aria-pressed=true]')?.focus();
  }
  document.addEventListener('input', e => { if (e.target.id === 'ask') choice() });
  document.addEventListener('click', async e => {
    const pick = e.target.closest('[data-team-pick]'), fold = e.target.closest('[data-team-fold]'), stop = e.target.closest('[data-team-stop]');
    if (pick) { CHOSEN.set(chatNow(), pick.dataset.teamPick === 'true'); return choice() }
    if (fold) {
      const box = fold.closest('.team'), id = box.dataset.team;
      if (!FLIPPED.delete(id)) FLIPPED.add(id);
      return void fold.setAttribute('aria-expanded', String(!box.classList.toggle('fold')));
    }
    if (!stop) return;
    const id = stop.dataset.teamStop, one = 'one' in stop.dataset;
    STOPS.add(id); stop.disabled = true;
    try { await API.post(`/v1/tasks/${id}/${one ? 'cancel' : 'team/stop'}`) }
    catch (error) { if (![404, 409].includes(error.status)) LIVE.toast?.('没有停下，请重试') }
    STOPS.delete(id); stop.disabled = false;
    await LIVE.reload?.(); redraw();
  });
  return { set: (id, rows) => TEAMS.set(id, Array.isArray(rows) ? rows : []), list, shown, live, of, openHere, card, strip, choice,
    outgoing: () => { const now = plan(); return now ? { together: now.together } : {} }, sent: id => { CHOSEN.delete(id); choice() } };
}
