/* Your own messages: links to every one of them beside the chat, and changing one (0021 §8, §9).
 * Loaded by group-chat.js when a chat has something to link to, or with the first change. */
const TICKS = 24, PAGE = 200;
const clock = at => { const d = new Date(at), now = new Date(), time = { hour: '2-digit', minute: '2-digit', hour12: false }; return d.toLocaleString('zh-CN', d.toDateString() === now.toDateString() ? time : d.getFullYear() === now.getFullYear() ? { month: 'numeric', day: 'numeric', ...time } : { year: 'numeric', month: 'numeric', day: 'numeric' }) };

const STYLE = `
:where(.asst){position:relative}
#askRail{position:absolute;left:0;z-index:8;width:14px;pointer-events:none}#askRail[hidden]{display:none}#askRail>*{pointer-events:auto}
.rlt{position:absolute;left:0;top:50%;transform:translateY(-50%);display:flex;flex-direction:column;width:14px;max-height:100%;padding:6px 0;overflow:hidden}.rlt i{flex:0 1 9px;display:grid;align-items:center;padding-left:3px;cursor:pointer}.rlt i::before{content:'';width:6px;height:2px;border-radius:2px;background:var(--muted);opacity:.4;transition:width .12s,opacity .12s}.rlt i.on::before{width:10px;background:var(--accent);opacity:1}.rlt i:hover::before{width:10px;opacity:1}
.rll{position:absolute;left:14px;top:50%;transform:translateY(-50%);width:min(290px,calc(var(--asst-w,384px) - 40px));max-height:min(460px,calc(100% - 16px));overflow:auto;overscroll-behavior:contain;padding:5px;border:1px solid var(--line);border-radius:12px;background:var(--surface);box-shadow:0 12px 32px var(--shadow)}.rll[hidden]{display:none}
.rll>button{display:flex;align-items:baseline;gap:10px;width:100%;min-height:32px;padding:6px 8px;border-radius:8px;font-size:13px;text-align:left;content-visibility:auto;contain-intrinsic-size:auto 32px}.rll>button span{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.rll time{flex:none;font-size:11.5px;color:var(--muted);font-variant-numeric:tabular-nums}.rll>button:hover,.rll>button:focus-visible{background:var(--gray-soft)}.rll>[aria-current]{background:var(--accent-soft);color:var(--accent-ink)}.rll>[aria-busy]{opacity:.6;cursor:progress}.rll p{margin:0;padding:6px 8px;font-size:12px;color:var(--muted);text-align:center}.rll p button{color:var(--accent)}
@media (pointer:coarse){#askRail,.rlt{width:20px}.rll{left:20px}.rll>button{min-height:42px}}
.cvm.changing .mine{width:100%;max-width:100%;box-sizing:border-box}.cved{display:flex;flex-direction:column;gap:6px}.cved textarea{width:100%;box-sizing:border-box;height:auto;min-height:60px;max-height:40vh;padding:8px 10px;resize:vertical;line-height:1.6;field-sizing:content}.cved small{color:var(--muted);font-size:12px}.cved>div{display:flex;justify-content:flex-end;flex-wrap:wrap;gap:6px}
`;
export function mountOwn({ LIVE, S, API, esc, toast, here, cidNow, rows, find, redraw, reload }) {
  const sheet = new CSSStyleSheet();
  sheet.replaceSync(STYLE);
  document.adoptedStyleSheets.push(sheet);
  const host = document.getElementById('asst'), calm = matchMedia('(prefers-reduced-motion:reduce)');

  // Earlier messages join the chat with the next loadMessages; what changed in them is put right here.
  async function older(id, limit) {
    const rows = await API.get(`/v1/conversations/${id}/messages?limit=${limit}&before=${LIVE.oldest[id]}`);
    if (rows.length) { LIVE.older[id] = [...rows, ...(LIVE.older[id] || [])]; LIVE.oldest[id] = rows[0].id }
    return rows.length;
  }
  async function earlier(button) {
    const id = here(), ws = S.ws, cid = cidNow(), box = document.getElementById('abody'), first = box.querySelector('[data-m]'), top = first?.getBoundingClientRect().top;
    if (!await older(id, 40)) { button.replaceWith(Object.assign(document.createElement('small'), { className: 'muted', textContent: '没有更早的消息了' })); return }
    await reload(ws, cid);
    // The message that was on top stays where it was.
    if (first?.isConnected) box.scrollTop += first.getBoundingClientRect().top - top;
  }
  function amend(id, row) { for (const kept of [LIVE.older[id], LIVE.latest[id]]) { const at = kept?.findIndex(o => o.id === row.id) ?? -1; if (at >= 0) kept[at] = { ...kept[at], ...row } } }

  // Links -----------------------------------------------------------------------------------
  // The chat holds its latest messages. Earlier ones come from a light list, asked for when the links are first looked at.
  const lists = new Map();   // conversation -> {rows, before, more, wait}
  const rail = document.createElement('nav');
  rail.id = 'askRail'; rail.hidden = true; rail.setAttribute('aria-label', '我发过的消息');
  rail.innerHTML = '<button type="button" class="rlt" aria-expanded="false" aria-controls="askRailList"></button><div class="rll" id="askRailList" hidden></div>';
  host.append(rail);
  const [ticks, panel] = rail.children;
  let links = [], drawn = '', current = -1, spots = [], body = null, frame = 0, closing = 0, going = '';
  const said = m => (m.raw.content || []).filter(b => b.type === 'text').map(b => b.text).join(' ').trim() || (m.raw.content || []).map(b => b.type === 'code' ? b.language : b.type === 'attachment' ? '附件' : b.type === 'file' ? b.path.split(/[\\/]/).pop() : '').filter(Boolean).join('、') || '附件';
  function gather() {
    const id = here(), first = LIVE.oldest[id], loaded = (rows() || []).filter(m => m.me && m.raw.status === 'complete').map(m => ({ id: m.id, text: said(m).slice(0, 160), at: m.raw.created_at }));
    const early = first ? (lists.get(id)?.rows || []).filter(r => r.id < first && r.id !== loaded[0]?.id) : [];
    return [...early, ...loaded];
  }
  function draw() {
    const box = S.asst && S.atab === 'chat' && document.getElementById('abody'), id = box && here();
    if (!id) { rail.hidden = true; return shut() }
    links = gather();
    rail.hidden = links.length < 2 && !LIVE.oldest[id];
    if (rail.hidden) return shut();
    if (body !== box) { sizes.disconnect(); body = box; sizes.observe(box); box.addEventListener('scroll', moved, { passive: true }); place() }
    const own = new Map([...box.querySelectorAll('.cvm[data-m]')].map(el => [el.dataset.m, el]));
    spots = links.map((l, i) => [i, own.get(l.id)]).filter(s => s[1]);
    const key = id + JSON.stringify(links);
    if (key !== drawn) { drawn = key; current = -1; ticks.setAttribute('aria-label', '我发过的消息'); if (!panel.hidden) list() }
    where();
  }
  const place = () => { const a = host.getBoundingClientRect(), b = body.getBoundingClientRect(); rail.style.top = b.top - a.top + 'px'; rail.style.height = b.height + 'px' };
  const sizes = new ResizeObserver(() => { if (body?.isConnected) place() });
  const moved = () => { frame ||= requestAnimationFrame(() => { frame = 0; if (body?.isConnected) where() }) };
  // The message being read is the last one above the upper third. Halving keeps this to a few measurements.
  function where() {
    const line = body.getBoundingClientRect().top + body.clientHeight / 3;
    let lo = 0, hi = spots.length;
    while (lo < hi) { const mid = lo + hi >> 1; if (spots[mid][1].getBoundingClientRect().top <= line) lo = mid + 1; else hi = mid }
    if (spots.length && body.scrollHeight - body.scrollTop - body.clientHeight < 4) lo = spots.length;
    const at = spots.length ? spots[Math.max(0, lo - 1)][0] : links.length - 1;
    if (at === current) return;
    current = at;
    const from = Math.max(0, Math.min(at - TICKS / 2, links.length - TICKS));
    ticks.innerHTML = links.slice(from, from + TICKS).map((l, i) => `<i data-to="${l.id}"${from + i === at ? ' class="on"' : ''}></i>`).join('') || '<i></i>';
    panel.querySelector('[aria-current]')?.removeAttribute('aria-current');
    if (links[at]) panel.querySelector(`[data-to="${links[at].id}"]`)?.setAttribute('aria-current', 'true');
  }
  function list() {
    const state = lists.get(here()), held = panel.contains(document.activeElement) && document.activeElement.dataset.to, below = panel.scrollHeight - panel.scrollTop;
    panel.innerHTML = (state?.wait ? '<p role="status">正在读取更早的…</p>' : state?.failed ? '<p><button type="button" data-more>更早的没有读到，重试</button></p>' : state?.more ? '<p><button type="button" data-more>更早的</button></p>' : '')
      + (links.map((l, i) => `<button type="button" data-to="${l.id}"${i === current ? ' aria-current="true"' : ''}${going === l.id ? ' aria-busy="true"' : ''} title="${esc(l.text)}"><span>${esc(l.text)}</span><time>${esc(clock(l.at))}</time></button>`).join('') || (state?.wait ? '' : '<p>这里还没有你发的消息</p>'));
    panel.scrollTop = panel.scrollHeight - below;
    if (held) panel.querySelector(`[data-to="${held}"]`)?.focus({ preventScroll: true });
  }
  async function early(next = false) {
    const id = here(), first = LIVE.oldest[id];
    let state = lists.get(id);
    if (!first || state?.wait) return;
    // New messages push others out of the loaded part, past what the list knew: start again from there.
    if (!state || !next && state.before < first) state = { rows: [], before: first, more: true };
    else if (!next && !state.failed || !state.more) return;
    lists.set(id, state); state.wait = true; state.failed = false;
    if (!panel.hidden) list();
    try {
      const got = await API.get(`/v1/conversations/${id}/sent?limit=${PAGE}&before=${state.rows[0]?.id || state.before}`);
      state.rows = [...got.map(r => ({ id: r.id, text: r.text.trim() || '附件', at: r.created_at })), ...state.rows]; state.more = got.length === PAGE;
    } catch { state.failed = true }
    state.wait = false;
    if (id !== here()) return;
    current = -1; draw(); if (!panel.hidden) list();
  }
  function show() {
    clearTimeout(closing);
    if (!panel.hidden) return;
    panel.hidden = false; ticks.setAttribute('aria-expanded', 'true'); void early(); list();
    panel.querySelector('[aria-current]')?.scrollIntoView({ block: 'center' });
  }
  function shut() { clearTimeout(closing); if (panel.hidden) return; panel.hidden = true; ticks.setAttribute('aria-expanded', 'false'); panel.innerHTML = '' }
  const seek = id => document.querySelector(`#abody [data-m="${CSS.escape(id)}"]`);
  async function jump(id) {
    const chat = here(), ws = S.ws, cid = cidNow();
    let el = seek(id);
    if (!el && going) return;
    if (!el) {
      going = id; if (!panel.hidden) list();
      try {
        while (LIVE.oldest[chat] && LIVE.oldest[chat] > id && await older(chat, PAGE)) if (chat !== here()) return;
        await reload(ws, cid);
      } catch { return toast('没有读到这条消息，请重试') } finally { going = ''; if (!panel.hidden) list() }
      if (chat !== here()) return;
      el = seek(id);
      if (!el) return toast('这条消息已经不在了');
    }
    shut();
    const far = Math.abs(el.getBoundingClientRect().top - body.getBoundingClientRect().top) > body.clientHeight * 2;
    el.scrollIntoView({ block: 'start', behavior: far || calm.matches ? 'instant' : 'smooth' });
    // What is off screen has a guessed height until it is drawn, so a long way is aimed again until it stays.
    let left = 12, still = 0;
    const aim = () => {
      const was = body.scrollTop; el.scrollIntoView({ block: 'start', behavior: 'instant' });
      still = Math.abs(body.scrollTop - was) < 1 ? still + 1 : 0;
      if (el.isConnected && still < 3 && --left) requestAnimationFrame(aim);
    };
    if (far) requestAnimationFrame(aim);
    document.querySelectorAll('#abody .flash').forEach(x => x.classList.remove('flash')); el.classList.add('flash');
  }
  rail.addEventListener('pointerenter', e => { if (e.pointerType === 'mouse') show() });
  rail.addEventListener('pointerleave', e => { if (e.pointerType === 'mouse') closing = setTimeout(shut, 250) });
  let kind = 'mouse';
  rail.addEventListener('pointerdown', e => { kind = e.pointerType });
  rail.addEventListener('click', e => {
    if (e.target.closest('[data-more]')) return void early(true);
    const to = e.target.closest('[data-to]')?.dataset.to, mark = ticks.contains(e.target);
    // The marks are too small for a finger: a touch opens the list.
    if (to && !(mark && kind !== 'mouse')) return void jump(to);
    if (mark) { if (panel.hidden) { show(); if (!e.detail) (panel.querySelector('[aria-current]') || panel.querySelector('[data-to]'))?.focus() } else if (kind !== 'mouse' || !e.detail) shut() }
  });
  rail.addEventListener('keydown', e => {
    if (e.key === 'Escape' && !panel.hidden) { e.stopPropagation(); shut(); return ticks.focus() }
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' || !panel.contains(e.target)) return;
    const all = [...panel.querySelectorAll('[data-to]')], next = all[all.indexOf(e.target) + (e.key === 'ArrowDown' ? 1 : -1)];
    e.preventDefault(); next?.focus();
  });
  panel.addEventListener('scroll', () => { const state = lists.get(here()); if (panel.scrollTop < 40 && state?.more && !state.failed) void early(true) }, { passive: true });
  document.addEventListener('pointerdown', e => { if (!rail.contains(e.target)) shut() }, true);

  // Changing one ----------------------------------------------------------------------------
  // The same form element goes back in after every drawing of the chat: the words, the undo history and the caret stay.
  let edit = null;
  const words = m => (m.raw.content || []).filter(b => b.type === 'text').map(b => b.text).join('\n');
  function change(id) {
    const m = find(id); if (!m) return;
    const form = document.createElement('form'), first = words(m);
    form.className = 'cved'; form.dataset.own = id;
    form.innerHTML = `<textarea class="field" aria-label="修改消息" rows="2" maxlength="60000"></textarea><small>保存只改这条消息；重新发送会当作新消息发出，让 Bot 按新的来</small><div><button type="button" class="btn sm2" data-own="cancel">取消</button><button type="button" class="btn sm2" data-own="save">保存</button><button type="submit" class="btn primary sm2">重新发送</button></div>`;
    const area = form.firstChild; area.value = first;
    edit = { id, chat: here(), form, area, first, busy: false };
    const typed = () => { form.querySelector('[data-own=save]').disabled = edit?.busy || area.value.trim() === first.trim() || empty(); form.querySelector('[type=submit]').disabled = edit?.busy || empty() };
    const empty = () => !area.value.trim() && !(find(id)?.raw.content || []).some(b => b.type !== 'text');
    edit.typed = typed;
    area.addEventListener('input', typed);
    // While an input method is composing, the chat waits with drawing.
    area.addEventListener('compositionstart', () => { LIVE.composing = area });
    area.addEventListener('compositionend', () => { LIVE.composing = null; setTimeout(redraw, 0) });
    form.addEventListener('keydown', e => {
      if (e.isComposing) return;
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); stop() }
      else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); form.requestSubmit() }
    });
    form.addEventListener('click', e => { const what = e.target.closest('[data-own]:not(form)')?.dataset.own; if (what === 'cancel') stop(); else if (what === 'save') void save() });
    form.addEventListener('submit', e => { e.preventDefault(); e.stopPropagation(); void again() });
    typed(); redraw();
    area.focus({ preventScroll: true }); area.setSelectionRange(first.length, first.length);
    form.scrollIntoView({ block: 'nearest' });
  }
  function stop() { edit = null; LIVE.composing = null; redraw() }
  const content = m => [...(edit.area.value.trim() ? [{ type: 'text', text: edit.area.value.trim() }] : []), ...m.raw.content.filter(b => b.type !== 'text')];
  async function run(work, wrong) {
    const mine = edit, m = find(mine.id);
    if (!m || mine.busy) return;
    mine.busy = true; mine.typed();
    try { await work(m); if (edit === mine) stop(); return true }
    catch (e) { mine.busy = false; if (edit === mine) mine.typed(); toast(wrong[e?.status] || (e?.offline ? '网络断开，请稍后再试' : '没有成功，内容还在，请重试')) }
  }
  const GONE = { 404: '这条消息已经不能修改', 422: '消息太长，或里面的设备已经移除' };
  async function save() {
    const ws = S.ws, cid = cidNow(), chat = here();
    if (await run(async m => amend(chat, await API.patch('/v1/messages/' + m.id, { content: content(m) })), GONE)) { toast('已保存'); void reload(ws, cid) }
  }
  async function again() {
    if (await run(m => { const [head, ...rest] = content(m), text = head?.type === 'text' ? head.text : ''; return LIVE.say(text, text ? rest : [head, ...rest], m.raw.reply_to ? { reply_to: m.raw.reply_to } : {}) }, GONE)) { const box = document.getElementById('abody'); if (box) box.scrollTop = box.scrollHeight }
  }
  function mend() {
    if (!edit) return;
    const slot = edit.chat === here() && document.querySelector(`#abody [data-own-slot="${edit.id}"]`);
    if (slot) slot.replaceWith(edit.form);
  }
  // Moving the form takes the focus away, so it is noted before the chat is drawn.
  function hold() { const a = edit?.area; return a && document.activeElement === a ? () => { if (a.isConnected) { const at = [a.selectionStart, a.selectionEnd, a.scrollTop]; a.focus({ preventScroll: true }); a.setSelectionRange(at[0], at[1]); a.scrollTop = at[2] } } : null }
  return { earlier, draw() { mend(); draw() }, change, hold, editing: id => edit?.id === id && edit.chat === here() };
}
