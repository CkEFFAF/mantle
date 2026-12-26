/* A learning plan led by a Bot (0020): give a topic, a local agent looks for the sources and proposes
 * points and an outline; the owner drops what they do not want and uses the rest. Its own window. */
import { movable } from '/studio/desk-windows.js?v=__WINDOWS_TAG__';

const css = `
.lpw{position:fixed;z-index:92;display:flex;flex-direction:column;width:min(820px,calc(100vw - 24px));height:min(780px,calc(100vh - 24px));min-width:320px;min-height:280px;box-sizing:border-box;border:1px solid var(--line);border-radius:14px;background:var(--surface);color:var(--fg);box-shadow:0 18px 60px var(--shadow);overflow:hidden;resize:both;font-size:14px}
.lpw>header{flex:none;display:flex;align-items:center;gap:8px;height:44px;padding:0 8px 0 18px;border-bottom:1px solid var(--line2);cursor:move;user-select:none}.lpw>header b{flex:1;font-size:13.5px}
.lpb{flex:1;min-height:0;overflow:auto;display:flex;flex-direction:column;gap:14px;padding:16px 18px;overflow-wrap:anywhere;line-height:1.6}.lpb>*{flex:none;margin:0}
.lpf{flex:none;display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:10px 18px;border-top:1px solid var(--line2)}.lpf>span{flex:1;min-width:160px;font-size:12.5px;color:var(--muted)}.lpf select{max-width:240px}
.lpr{display:grid;gap:6px}.lpr>label,.lpr>b{font-size:13px;font-weight:600}.lpr :is(input,select,textarea){box-sizing:border-box;width:100%}.lpr textarea{resize:vertical;min-height:64px}
.lp2{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}
.lpwho{display:grid;gap:6px;grid-template-columns:repeat(auto-fill,minmax(230px,1fr))}.lpwho button{display:grid;gap:1px;text-align:left;padding:8px 12px;border:1px solid var(--line);border-radius:10px;background:var(--surface);color:inherit;font:inherit}
.lpwho button[aria-pressed=true]{border-color:var(--accent);box-shadow:0 0 0 1px var(--accent)}.lpwho small{color:var(--muted);font-size:12.5px}
.lpc{display:grid;grid-template-columns:auto minmax(0,1fr);gap:4px 10px;padding:10px 12px;border:1px solid var(--line);border-radius:12px}.lpc.off{opacity:.55}.lpc>input{width:18px;height:18px;margin:2px 0 0;accent-color:var(--accent)}
.lpc>div{display:grid;gap:4px;min-width:0}.lpc p{margin:0}.lpc small{color:var(--muted);font-size:12.5px}.lpc a{color:var(--accent-ink)}.lpc blockquote{margin:4px 0 0;padding-left:10px;border-left:2px solid var(--line);white-space:pre-wrap;font-size:13px;max-height:220px;overflow:auto}
.lpc ul{margin:2px 0 0;padding-left:18px}.lpc summary{cursor:pointer;font-size:12.5px;color:var(--accent-ink)}
.lpb h3{font-size:14.5px}.lplist{display:grid;gap:8px}.lptell{padding:10px 12px;border-radius:10px;background:var(--gray-soft)}.lptell.bad{background:var(--rose-soft);color:var(--rose)}
.lpw.small{width:min(520px,calc(100vw - 24px));height:auto;min-height:0;resize:none}.lpwait{display:flex;gap:12px;align-items:flex-start;padding:16px;border:1px solid var(--line);border-radius:12px}.lpwait i{flex:none;width:14px;height:14px;margin-top:4px;box-sizing:border-box;border:2.5px solid color-mix(in srgb,var(--accent) 25%,transparent);border-top-color:var(--accent);border-radius:50%;animation:lpspin .8s linear infinite}@keyframes lpspin{to{transform:rotate(1turn)}}
@media (prefers-reduced-motion:reduce){.lpwait i{animation:none}}
@media (max-width:760px){.lpw{inset:0!important;width:100%;height:100%;border:0;border-radius:0;resize:none}.lpw>header{cursor:auto}.lpf{padding:10px 14px}.lpb{padding:14px}.lpf select{max-width:100%}.lpf>.primary{flex:1 0 100%}}
`;
const GOALS = { interview: '面试', research: '科研入门', work: '工作上手', hobby: '兴趣' };
const DEPTHS = { quick: '速览', system: '系统学', deep: '深入' };
const LIVE_STATE = new Set(['queued', 'running', 'waiting']);
let kit;

export function mountPlan(tools) { return kit ??= build(tools) }

function build({ LIVE, API, esc, ic, toast }) {
  document.head.append(Object.assign(document.createElement('style'), { textContent: css }));
  const bot = id => LIVE.bots?.find(b => b.id === id), name = id => bot(id)?.name || 'Bot';
  const local = b => b?.runtime?.kind === 'acp';
  const agent = b => ({ claude: 'Claude Code', codex: 'Codex', gemini: 'Gemini CLI', opencode: 'OpenCode' })[b.runtime.agent?.split('-')[0]] || b.runtime.agent;
  const where = b => local(b) ? `${agent(b)}${LIVE.hosts?.[b.runtime.device_id] ? ' · ' + LIVE.hosts[b.runtime.device_id] : ''} · 会上网找` : '内置模型 · 只用已有资料';
  const choices = () => (LIVE.bots || []).filter(b => b.status === 'active').sort((a, b) => local(b) - local(a));
  // Only an address a browser may open: the text came from an agent.
  const address = raw => { try { const u = new URL(raw); return /^https?:$/.test(u.protocol) ? u : null } catch { return null } };
  let el = null, state = null, timer = 0, put = null, moved = false;
  const live = () => state?.view === 'plan' && LIVE_STATE.has(state.plan?.status);
  const spent = at => { const m = Math.floor((Date.now() - Date.parse(at)) / 6e4); return m >= 1 ? `已用 ${m} 分` : '刚开始' };
  const changed = () => void LIVE.plansChanged?.();

  // Closing never stops the work; it says where to find it again.
  function close() {
    if (live()) toast('在后台继续，进度在「学习收纳」顶部，做好会通知你');
    clearTimeout(timer); el?.remove(); el = state = put = null;
  }
  const center = () => { if (innerWidth > 760) put((innerWidth - el.offsetWidth) / 2, (innerHeight - el.offsetHeight) / 2) };
  // Waiting needs little room, a plan needs a lot.
  function fit() {
    if (el.classList.contains('small') === live()) return;
    el.style.width = el.style.height = '';
    el.classList.toggle('small', live());
    moved && innerWidth > 760 ? put(el.offsetLeft, el.offsetTop) : center();
  }
  function frame() {
    if (el) return el.focus();
    el = Object.assign(document.createElement('section'), { className: 'lpw', tabIndex: -1 });
    el.setAttribute('role', 'dialog'); el.setAttribute('aria-label', '学习方案');
    el.innerHTML = `<header tabindex="0" aria-label="学习方案，拖动或用方向键移动"><b>学习方案</b><button class="iconbtn" data-lp="close" aria-label="关闭">${ic('x', 16) || '×'}</button></header><div class="lpb"></div><footer class="lpf"></footer>`;
    document.body.append(el);
    moved = false;
    put = movable(el, 'header', () => { moved = true });
    center();
    el.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); close() } });
    el.addEventListener('click', act);
    el.addEventListener('input', typed); el.addEventListener('change', typed);
    el.focus();
  }
  const parts = (main, foot) => {
    const box = el.querySelector('.lpb'), top = box.scrollTop, inside = el.contains(document.activeElement), on = inside && document.activeElement.id, at = on && document.activeElement.selectionStart;
    box.innerHTML = main; el.querySelector('.lpf').innerHTML = foot; el.querySelector('.lpf').hidden = !foot; box.scrollTop = top; fit();
    const again = on && document.getElementById(on);
    if (again) { again.focus({ preventScroll: true }); if (at != null && again.setSelectionRange) try { again.setSelectionRange(at, at) } catch { /* a select */ } }
    // The button that was pressed may be gone. The keyboard stays in the window.
    else if (inside && !el.contains(document.activeElement)) el.focus({ preventScroll: true });
  };
  const wrong = () => state.error ? `<p class="lptell bad" role="alert">${esc(state.error)}</p>` : '';

  /* ---------- asking ---------- */
  function ask() {
    const f = state.form, all = choices(), some = all.some(local), chosen = bot(f.bot_id);
    const spaces = state.spaces;
    parts(`<p class="muted small">写下想学什么就行，不用先准备资料。Agent 自己找资料、定知识点、拟大纲，你看过再采用。</p>
      <div class="lpr"><label for="lp-topic">想学什么</label><input id="lp-topic" class="field big" data-f="topic" maxlength="80" value="${esc(f.topic)}" placeholder="例如：Kafka 为什么快"></div>
      <div class="lp2"><div class="lpr"><label for="lp-goal">目标</label><select id="lp-goal" class="field" data-f="goal">${Object.entries(GOALS).map(([k, n]) => `<option value="${k}" ${f.goal === k ? 'selected' : ''}>${n}</option>`).join('')}</select></div>
      <div class="lpr"><label for="lp-depth">深度</label><select id="lp-depth" class="field" data-f="depth">${Object.entries(DEPTHS).map(([k, n]) => `<option value="${k}" ${f.depth === k ? 'selected' : ''}>${n}</option>`).join('')}</select></div>
      <div class="lpr"><label for="lp-space">放进</label><select id="lp-space" class="field" data-f="space_id"><option value="">新建学习空间</option>${spaces.map(s => `<option value="${esc(s.id)}" ${f.space_id === s.id ? 'selected' : ''}>${esc(s.title)}</option>`).join('')}</select></div></div>
      <div class="lpr"><label for="lp-note">要求或参考链接（可不填）</label><textarea id="lp-note" class="field" data-f="instruction" maxlength="500" rows="3" placeholder="例如：侧重源码，少讲运维；先看官方文档">${esc(f.instruction)}</textarea></div>
      <div class="lpr"><b>交给谁</b><div class="lpwho" role="group" aria-label="交给谁">${all.map(b => `<button data-lp="who" data-id="${esc(b.id)}" aria-pressed="${f.bot_id === b.id}"><span>${esc(b.name)}</span><small>${esc(where(b))}</small></button>`).join('')}</div>
      ${some ? '' : '<p class="small muted">还没有本地 Agent。内置 Bot 不能上网，只能用已有资料；在「Bot」里添加 Claude Code 或 Codex 后就能自己搜索。</p>'}</div>
      ${state.last ? `<p class="small">这个空间里有${LIVE_STATE.has(state.last.status) ? '一份正在做的' : '上次的'}方案「${esc(state.last.topic)}」。<button class="link" data-lp="last">打开</button></p>` : ''}${wrong()}`,
    `<span>${local(chosen) ? '它在一个空文件夹里工作，能上网、能查你的论文和这个空间的资料，读不到你电脑上的文件和科研项目。' : ''}</span>
      <button class="btn primary sm2" data-lp="ask" ${state.busy || !f.topic.trim() || !chosen ? 'disabled' : ''}>${state.busy ? '正在提交…' : '开始找资料、拟大纲'}</button>`);
  }
  async function look() {
    const id = state?.form.space_id, mine = state;
    state.last = null;
    if (!id) return;
    const found = await API.get('/v1/learning/plans?space_id=' + encodeURIComponent(id)).catch(() => null);
    if (state !== mine || state.view !== 'ask' || state.form.space_id !== id) return;
    state.last = found && !found.decision && (LIVE_STATE.has(found.status) || found.status === 'done') ? found : null;
    if (state.last) ask();
  }
  const why = x => x.details?.reason === 'client_outdated' ? '这台设备的 Mantle 客户端太旧，更新后才能让 Agent 上网。'
    : x.status === 429 ? '这一小时提交得太多了，请稍后再试。' : x.status === 409 ? '没有提交：内容或 Bot 刚有变化，请重试。' : '没有提交成功，请重试。';
  async function submit(extra = {}) {
    const mine = state, f = state.form;
    Object.assign(state, { busy: true, error: '' }); draw();
    try {
      let space = f.space_id;
      if (!space) {
        space = (await API.post('/v1/learning/spaces', { title: f.topic.trim(), kind: f.goal })).id;
        // Kept, so trying again after a refusal does not make a second space.
        f.space_id = space; mine.spaces = [...mine.spaces, { id: space, title: f.topic.trim() }];
      }
      const plan = await API.post('/v1/learning/plans', { space_id: space, bot_id: f.bot_id, topic: f.topic.trim(), goal: f.goal, depth: f.depth, instruction: f.instruction.trim(), ...extra });
      if (state !== mine) return;
      follow(plan); changed();
    } catch (x) { if (state === mine) Object.assign(state, { busy: false, error: why(x) }) }
    if (state === mine) draw();
  }

  /* ---------- waiting and reading ---------- */
  function follow(plan) {
    Object.assign(state, { view: 'plan', plan, busy: false, error: '', dropS: new Set(), dropC: new Set(), note: '', since: Date.now() });
    state.form = { topic: plan.topic, goal: plan.goal, depth: plan.depth, instruction: plan.instruction, space_id: plan.space_id, bot_id: plan.bot_id };
    poll();
  }
  function poll() {
    clearTimeout(timer);
    if (!state || !LIVE_STATE.has(state.plan?.status)) return;
    const mine = state, id = state.plan.id;
    timer = setTimeout(async () => {
      if (state !== mine) return;
      if (!document.hidden) {
        const next = await API.get('/v1/learning/plans/' + id).catch(() => null);
        if (state !== mine || state.plan?.id !== id) return;
        if (next && next.status !== state.plan.status) { state.plan = next; draw(); changed() }
        else { const t = el.querySelector('[data-spent]'); if (t) t.textContent = spent(state.plan.created_at) }
      }
      poll();
    }, 4000);
  }
  function source(s, web) {
    const at = address(s.url), off = state.dropS.has(s.key), from = s.url ? `由 ${name(state.plan.bot_id)} 摘录，未核对` : s.paper_id ? '你的论文，原文' : '已有资料';
    return `<article class="lpc${off ? ' off' : ''}"><input type="checkbox" data-src="${esc(s.key)}" aria-label="使用来源：${esc(s.title)}" ${off ? '' : 'checked'} ${state.plan.decision ? 'disabled' : ''}><div>
      ${at ? `<a href="${esc(at.href)}" target="_blank" rel="noopener noreferrer">${esc(s.title)}</a>` : `<b>${esc(s.title)}</b>`}<small>${at ? esc(at.host) + ' · ' : ''}${esc(from)}</small>${s.why ? `<p>${esc(s.why)}</p>` : ''}
      ${s.excerpt ? `<details><summary>看摘录</summary><blockquote>${esc(s.excerpt)}</blockquote></details>` : ''}</div></article>`;
  }
  function chapter(c, i, titles) {
    const off = state.dropC.has(i), uses = c.sources.filter(k => !state.dropS.has(k)).map(k => titles.get(k));
    return `<article class="lpc${off ? ' off' : ''}"><input type="checkbox" data-ch="${i}" aria-label="保留章节：${esc(c.title)}" ${off ? '' : 'checked'} ${state.plan.decision ? 'disabled' : ''}><div><b>${i + 1}. ${esc(c.title)}</b>
      <ul>${c.parts.map(p => `<li>${esc(p.heading)}：${esc(p.labels.join('、'))}</li>`).join('')}</ul>
      ${c.missing.length ? `<small>还缺依据：${esc(c.missing.join('、'))}</small>` : ''}<small>${uses.length ? '依据：' + esc(uses.join('；')) : '没有指定来源，写作时会标出无出处的句子'}</small></div></article>`;
  }
  function plan() {
    const p = state.plan, who = esc(name(p.bot_id));
    if (LIVE_STATE.has(p.status)) return parts(`<h3>${esc(p.topic)}</h3><div class="lpwait" role="status"><i></i><div>${p.status === 'waiting' ? `等 ${who} 的设备上线，或等它的客户端更新` : p.status === 'queued' ? `已交给 ${who}，排队中` : p.web ? `${who} 正在搜索、阅读和拟大纲` : `${who} 正在按已有资料拟大纲`}<br>
      <small class="muted"><span data-spent>${spent(p.created_at)}</span>，通常要几分钟，最长 20 分钟</small></div></div>${wrong()}`,
      `<span></span><button class="btn sm2" data-lp="stop" ${state.busy ? 'disabled' : ''}>${state.busy ? '正在停止…' : '停止'}</button><button class="btn primary sm2" data-lp="close">转到后台</button>`);
    if (!p.plan) return parts(`<h3>${esc(p.topic)}</h3><p class="lptell bad">${p.status === 'cancelled' ? '已停止。' : `${who} 没有交出可用的方案。`}可以重试，或换一个 Bot。</p>${wrong()}`,
      `<span></span>${p.status === 'failed' ? `<button class="btn sm2" data-lp="drop" ${state.busy ? 'disabled' : ''}>不要了</button>` : ''}<button class="btn sm2" data-lp="edit">改要求或换 Bot</button><button class="btn primary sm2" data-lp="retry" ${state.busy ? 'disabled' : ''}>重试</button>`);
    const { title, summary, sources, nodes, chapters } = p.plan, titles = new Map(sources.map(s => [s.key, s.title]));
    const writers = choices(), left = chapters.length - state.dropC.size;
    parts(`<div><h3 style="margin:0">${esc(title)}</h3>${summary ? `<p style="margin:4px 0 0">${esc(summary)}</p>` : ''}<p class="small muted" style="margin:4px 0 0">${who} 拟的 · ${sources.length} 个来源 · ${nodes.length} 个知识点 · ${chapters.length} 章</p></div>
      ${p.decision ? `<p class="lptell">${p.decision === 'adopt' ? '这份方案已经采用。' : p.decision === 'reject' ? '这份方案没有采用。' : '这份方案已退回修改。'}</p>` : ''}
      <h3>大纲</h3><div class="lplist">${chapters.map((c, i) => chapter(c, i, titles)).join('')}</div>
      <h3>来源</h3>${sources.length ? `<div class="lplist">${sources.map(source).join('')}</div>` : `<p class="lptell">没有来源${p.web ? '' : '：这个 Bot 不能上网，空间里也没有可用资料'}。写作时没有依据的句子会标为无出处。</p>`}
      ${p.decision ? '' : `<div class="lpr"><label for="lp-change">要它改什么</label><textarea id="lp-change" class="field" data-change maxlength="500" rows="2" placeholder="例如：第 2 章太浅，补上源码；来源多用官方文档">${esc(state.note)}</textarea><div><button class="btn sm2" data-lp="change" ${state.busy || !state.note.trim() ? 'disabled' : ''}>退回，让它重做</button></div></div>`}${wrong()}`,
    p.decision ? '' : `<span>采用后来源存进学习资料，大纲不用再逐章批准。本地 Agent 写作时还会上网补依据。</span><label class="small" for="lp-writer">谁来写</label><select id="lp-writer" class="field" data-writer><option value="">先不写</option>${writers.map(b => `<option value="${esc(b.id)}" ${chosen() === b.id ? 'selected' : ''} ${ready(b) ? '' : 'disabled'}>${esc(b.name)}${ready(b) ? '' : ' · 先在生成工坊的分工里允许它自动启动'}</option>`).join('')}</select><button class="btn sm2" data-lp="drop" ${state.busy ? 'disabled' : ''}>不要了</button>
      <button class="btn primary sm2" data-lp="use" ${state.busy || !left ? 'disabled' : ''}>${state.busy === 'use' ? '正在采用…' : `采用 ${left} 章`}</button>`);
  }
  // Stops it, or puts away a result that is not wanted.
  async function drop(stop) {
    const mine = state, id = state.plan.id;
    Object.assign(state, { busy: true, error: '' }); draw();
    try { await API.req('DELETE', '/v1/learning/plans/' + id) }
    catch { if (state === mine) { Object.assign(state, { busy: false, error: '没有成功，请重试。' }); draw() } return }
    changed();
    if (state !== mine) return;
    if (!stop) { toast('已放到一边'); return close() }
    const now = await API.get('/v1/learning/plans/' + id).catch(() => null);
    if (state !== mine) return;
    // A space opened only for this went with it; asking again opens a new one.
    const spaces = await API.get('/v1/learning/spaces').catch(() => null);
    if (state !== mine) return;
    if (spaces && !spaces.some(s => s.id === state.form.space_id)) { state.form.space_id = ''; state.spaces = spaces }
    // It may have finished just before it was stopped: then the result counts as not wanted.
    Object.assign(state, { busy: false, plan: now || { ...state.plan, status: 'cancelled' } }); draw();
  }
  async function use() {
    const mine = state, p = state.plan;
    Object.assign(state, { busy: 'use', error: '' }); draw();
    try {
      const pen = chosen();
      if (pen) await writes(pen);
      const made = await API.post(`/v1/learning/plans/${p.id}/apply`, { drop_sources: [...state.dropS], drop_chapters: [...state.dropC], writer: pen || null });
      toast(pen ? `已采用，${name(pen)} 开始写了` : '已采用，大纲在生成工坊里');
      if (state === mine) close();
      changed();
      if (LIVE.planUsed) LIVE.planUsed(made.book.id, p.space_id); else location.hash = 'learning/forge';
    } catch (x) {
      if (state !== mine) return;
      Object.assign(state, { busy: false, error: x.message === 'writer' ? '写作分工没有改成，请到生成工坊里指定写作 Bot，或先选「先不写」。' : x.status === 409 ? '没有采用：方案已经处理过，或写作 Bot 不可用。' : '没有采用成功。再点一次不会重复写入。' });
      draw();
    }
  }
  // Writing runs in the background, where nobody can be asked whether an agent may start.
  function ready(b) {
    const mode = b.permission_mode, at = b.runtime?.device_id;
    if (!local(b) || !mode) return true;
    const rules = (mode.rules || []).filter(r => r.class === 'agent.elevate' && !r.scope && (!r.device || r.device === at)), rule = rules.find(r => r.device) || rules[0];
    return rule ? rule.decision === 'allow' : ['autopilot_within_limits', 'full_trust'].includes(mode.preset);
  }
  // A local agent that led the plan goes on to write it, unless the owner picks someone else.
  function chosen() {
    if (state.writer !== undefined) return state.writer;
    const lead = bot(state.plan.bot_id), able = id => choices().some(b => b.id === id && ready(b));
    return lead && local(lead) && able(lead.id) ? lead.id : able(state.standing) ? state.standing : able(lead?.id) ? lead.id : '';
  }
  // Writing is a standing duty: a different writer has to be given it first.
  async function writes(id) {
    const now = (await API.get('/v1/duties'))['learning.write'];
    if (now === id) return;
    if (now && !confirm(`以后所有学习空间的写作都会交给 ${name(id)}，${name(now)} 还没做的写作任务会取消。确定？`)) throw Error('writer');
    await API.req('PUT', '/v1/duties/assignments/learning.write', { bot_id: id }).catch(() => { throw Error('writer') });
  }

  const draw = () => { if (state) state.view === 'ask' ? ask() : plan() };
  function typed(e) {
    const t = e.target, f = t.dataset.f;
    if (f) {
      if (state.form[f] === t.value) return;
      state.form[f] = t.value;
      if (f === 'space_id') { state.last = null; draw(); void look() } else if (f === 'topic') el.querySelector('[data-lp="ask"]').disabled = !t.value.trim() || !bot(state.form.bot_id) || !!state.busy;
    } else if ('change' in t.dataset) { state.note = t.value; el.querySelector('[data-lp="change"]').disabled = !t.value.trim() || !!state.busy }
    else if ('writer' in t.dataset) state.writer = t.value;
    else if (e.type === 'change' && ('src' in t.dataset || 'ch' in t.dataset)) {
      const [set, key] = 'src' in t.dataset ? [state.dropS, t.dataset.src] : [state.dropC, Number(t.dataset.ch)];
      if (t.checked) set.delete(key); else set.add(key);
      draw();
    }
  }
  function act(e) {
    const b = e.target.closest('[data-lp]'); if (!b || !state) return;
    const what = b.dataset.lp;
    if (what === 'close') close();
    else if (what === 'who') { state.form.bot_id = b.dataset.id; draw() }
    else if (what === 'ask' || what === 'retry') void submit();
    else if (what === 'last') { follow(state.last); void writer(); draw() }
    else if (what === 'edit') { state.view = 'ask'; state.error = ''; draw() }
    else if (what === 'change') { state.form.instruction = state.note.trim(); void submit({ previous_id: state.plan.id }) }
    else if (what === 'use') void use();
    else if (what === 'stop' || what === 'drop') void drop(what === 'stop');
  }
  async function writer() {
    const mine = state, now = (await API.get('/v1/duties').catch(() => ({})))['learning.write'];
    if (state === mine && now) { state.standing = now; draw() }
  }
  async function open(form = {}) {
    frame(); clearTimeout(timer);
    const mine = state = { view: 'ask', spaces: [], last: null, form: { topic: '', goal: 'hobby', depth: 'system', instruction: '', space_id: '', bot_id: choices().find(local)?.id || choices()[0]?.id || '', ...form } };
    draw(); void writer();
    const spaces = await API.get('/v1/learning/spaces').catch(() => []);
    if (state !== mine) return;
    state.spaces = spaces;
    if (!spaces.some(s => s.id === state.form.space_id)) state.form.space_id = '';
    if (state.view === 'ask') { draw(); void look() }
  }
  async function show(id) {
    const p = await API.get('/v1/learning/plans/' + encodeURIComponent(id));
    frame(); state = { view: 'plan', spaces: [], form: {} };
    follow(p); draw(); void writer();
  }
  return { open, show };
}
