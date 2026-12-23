/* Small windows of the top bar: one for each thing, opened beside what was clicked, moved by the title bar. Loaded with desk.js. */

// Drag an element by its title bar; arrow keys do the same. `done` gets where it ended.
export function movable(el, grip, done) {
  const roomy = () => innerWidth > 760, clamp = (v, max) => Math.max(8, Math.min(Math.max(8, max), v));
  const put = (x, y) => { x = clamp(x, innerWidth - el.offsetWidth - 8); y = clamp(y, innerHeight - el.offsetHeight - 8); Object.assign(el.style, { left: x + 'px', top: y + 'px', right: 'auto', bottom: 'auto' }); return [x, y] };
  el.addEventListener('pointerdown', e => {
    if (e.button || !roomy() || !e.target.closest(grip) || e.target.closest('button,a,input,select')) return;
    const off = [e.clientX - el.offsetLeft, e.clientY - el.offsetTop];
    let at = null;
    e.preventDefault();
    const move = ev => { if (at || Math.hypot(ev.clientX - e.clientX, ev.clientY - e.clientY) > 3) { at = put(ev.clientX - off[0], ev.clientY - off[1]); el.classList.add('moving') } };
    const up = () => { for (const [k, f] of [['pointermove', move], ['pointerup', up], ['pointercancel', up]]) removeEventListener(k, f); el.classList.remove('moving'); if (at) done(at) };
    addEventListener('pointermove', move); addEventListener('pointerup', up); addEventListener('pointercancel', up);
  });
  el.addEventListener('keydown', e => {
    const step = { ArrowLeft: [-24, 0], ArrowRight: [24, 0], ArrowUp: [0, -24], ArrowDown: [0, 24] }[e.key];
    if (!step || !roomy() || !e.target.matches(grip)) return;
    e.preventDefault();
    done(put(el.offsetLeft + step[0], el.offsetTop + step[1]));
  });
  return put;
}

export function deskWindows({ ic, esc, load, save }, views) {
  const layer = Object.assign(document.createElement('div'), { id: 'fwins' }), live = new Map();
  let spots = load('win.spots', {}), front = 1;
  if (!spots || typeof spots !== 'object') spots = {};
  document.body.append(layer);
  const opener = key => document.querySelector(`#top [data-win="${key}"]`) || document.querySelector(`[data-win="${key}"]`);
  const mark = key => { for (const b of document.querySelectorAll(`[data-win="${key}"]`)) b.setAttribute('aria-expanded', String(live.has(key))) };
  function place(key, anchor) {
    const w = live.get(key);
    if (innerWidth <= 760) return void (w.el.style.cssText = `z-index:${w.el.style.zIndex}`);
    if (spots[key]) return void w.put(spots[key][0] * innerWidth, spots[key][1] * innerHeight);
    // Beside the pet, clear of its bubbles; anything else opens under what was clicked.
    const pet = anchor?.closest?.('#xm')?.getBoundingClientRect();
    if (pet) { w.pet = true; const x = pet.left + 38, wide = w.el.offsetWidth; return void w.put(x > innerWidth / 2 ? x - 224 - wide : x + 224, pet.top + 55 - w.el.offsetHeight / 2) }
    const r = (anchor?.isConnected ? anchor : opener(key))?.getBoundingClientRect() || { left: innerWidth / 2, bottom: 60, top: 60 };
    const h = w.el.offsetHeight, under = r.bottom + 8;
    w.put(r.left, under + h < innerHeight ? under : r.top - h - 8);
  }
  function redraw(key) {
    const w = live.get(key), view = views[key];
    if (!w) return;
    // The same content is left alone, so a poll never drops a selection or the focus.
    const html = view.body();
    if (html !== w.html) {
      const at = w.body.scrollTop, end = view.follow && w.body.scrollHeight - at - w.body.clientHeight < 60, had = w.body.contains(document.activeElement);
      w.html = html; w.body.innerHTML = html; w.body.scrollTop = end ? w.body.scrollHeight : at;
      if (had) w.el.focus({ preventScroll: true });
    }
    w.el.querySelector('h3').textContent = view.title();
  }
  function open(key, anchor) {
    if (live.has(key)) return raise(key);
    const view = views[key], el = document.createElement('section');
    el.className = 'xm-win fwin'; el.dataset.fwin = key; el.tabIndex = -1;
    el.setAttribute('role', 'dialog'); el.setAttribute('aria-label', view.title());
    el.innerHTML = `<div class="xm-win-h" tabindex="0" title="按住拖动"><h3>${esc(view.title())}</h3>${view.tools?.() || ''}<button type="button" class="iconbtn" data-fwin-close aria-label="关闭小窗">${ic('x', 16)}</button></div>
      <div class="xm-win-b scroll"></div>${view.foot ? `<footer>${view.foot()}</footer>` : ''}`;
    layer.append(el);
    const w = { el, body: el.querySelector('.xm-win-b'), html: '' };
    w.put = movable(el, '.xm-win-h', ([x, y]) => { w.pet = false; spots[key] = [x / innerWidth, y / innerHeight]; save('win.spots', spots) });
    live.set(key, w); redraw(key); place(key, anchor); raise(key); mark(key);
    view.ready?.(el);
    if (!el.contains(document.activeElement)) el.focus({ preventScroll: true });
  }
  function raise(key) { live.get(key).el.style.zIndex = ++front }
  function close(key) {
    const w = live.get(key);
    if (!w) return;
    const had = w.el.contains(document.activeElement);
    w.el.remove(); live.delete(key); mark(key); views[key].closed?.();
    if (had) opener(key)?.focus({ preventScroll: true });
  }
  function home(key) { delete spots[key]; save('win.spots', spots); place(key) }
  layer.addEventListener('pointerdown', e => { const key = e.target.closest('.fwin')?.dataset.fwin; if (key) raise(key) });
  layer.addEventListener('click', e => { if (e.target.closest('[data-fwin-close]')) close(e.target.closest('.fwin').dataset.fwin) });
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || !live.size || document.getElementById('sidemenu')) return;
    const inside = document.activeElement?.closest?.('.fwin')?.dataset.fwin;
    if (!inside && document.activeElement !== document.body) return;
    e.preventDefault(); e.stopPropagation();
    close(inside || [...live].sort((a, b) => b[1].el.style.zIndex - a[1].el.style.zIndex)[0][0]);
  }, true);
  addEventListener('resize', () => { for (const key of live.keys()) place(key) });
  return { open, close, home, redraw, has: key => live.has(key), aside() { for (const [key, w] of live) if (w.pet) close(key) }, keys: () => [...live.keys()], toggle: (key, anchor) => live.has(key) ? close(key) : open(key, anchor), all() { for (const key of live.keys()) redraw(key) } };
}

// Ask one bot without leaving what is on screen. It is a real message in the chat with that bot.
export function askWindow({ S, WS, BOT, LIVE, API, ic, esc, av, load, save, uiState, loadMessages, chatView, say, asks }) {
  let ws = null, cid = null, from = null, asked = false, busy = false, problem = '', timer = null, until = 0, win = null;
  const bots = () => (WS[ws || S.ws]?.convs || []).filter(c => LIVE.idOf?.[c.id]);
  const rows = () => S.msgs[ws]?.[cid] || [];
  const fresh = () => { const list = rows(), i = from ? list.findIndex(m => m.id === from) : -1; return asked ? list.slice(i + 1).filter(m => m.raw && (m.me || m.by)) : [] };
  const answered = () => { const last = fresh().at(-1); return !!last && !last.me && last.raw.status !== 'streaming' };
  function body() {
    if (!bots().length) return uiState('empty', '这个工作面还没有 Bot', { icon: 'chat', action: '<button type="button" class="btn sm2" data-bot-new>新建 Bot</button>' });
    const list = fresh();
    if (!asked) return `<p class="small muted qahint">不用离开当前页面。问题会发给选中的 Bot，对话里也会留下记录。</p><div class="qasug">${asks(cid).slice(0, 3).map(q => `<button type="button" class="btn sm2" data-ask-q>${esc(q)}</button>`).join('')}</div>`;
    const line = m => LIVE.chat ? LIVE.chat.message(m) : m.me ? `<div class="mine">${esc(m.text)}</div>` : `<div class="msg">${av(m.by, 1)}<div class="b"><p>${esc(m.text)}</p></div></div>`;
    return `<div class="qa">${list.map(line).join('')}${list.at(-1)?.me && !problem ? `<p class="small muted" role="status">${Date.now() < until ? `${esc(BOT[cid]?.n)} 正在处理…` : '还没答完，回复会出现在对话里。'}</p>` : ''}</div>${problem ? `<p class="cvnote bad" role="alert">${esc(problem)}</p>` : ''}
      <button type="button" class="link small" data-desk="ask-open" style="align-self:flex-start">打开完整对话</button>`;
  }
  const picker = () => bots().map(c => `<option value="${c.id}"${c.id === cid ? ' selected' : ''}>${esc(BOT[c.id].n)}</option>`).join('');
  const foot = () => bots().length ? `<form id="xmAsk"><label class="sr-only" for="xmTo">问谁</label><select id="xmTo" class="field">${picker()}</select>
      <div><label for="xmQ" class="sr-only">问题</label><textarea id="xmQ" class="field" rows="2" placeholder="问点什么，回车发送"></textarea><button class="send" type="submit" aria-label="发送">${ic('up', 16, 2)}</button></div></form>` : '';
  async function follow() {
    clearTimeout(timer);
    if (!win) return;
    await loadMessages(ws, cid); win?.redraw('ask');
    if (win && !answered() && Date.now() < until) timer = setTimeout(follow, 2000); else win?.redraw('ask');
  }
  async function send(text) {
    if (busy || !text.trim() || !cid) return;
    busy = true; problem = '';
    const box = document.getElementById('xmQ'), to = [ws, cid], button = document.querySelector('#xmAsk .send');
    if (button) button.disabled = true;
    try {
      if (!asked) { await loadMessages(...to); from = rows().findLast(m => m.raw)?.id || null }
      await say(...to, text.trim(), []);
      if (to[1] !== cid) return;
      asked = true; if (box?.value.trim() === text.trim()) box.value = '';
      until = Date.now() + 180000; void follow();
    } catch (error) { problem = error.code === 'workspace_changed' ? '工作面成员刚刚变过，请再发一次' : '没有发出去，请重试'; asked ||= !!problem; win?.redraw('ask') }
    finally { busy = false; if (button?.isConnected) button.disabled = false }
  }
  document.addEventListener('mantle:chat-parts', () => win?.redraw('ask'));
  const pick = id => { clearTimeout(timer); cid = id; from = null; asked = false; problem = ''; save('ask.bot', { ...load('ask.bot', {}), [ws]: id }); win?.redraw('ask') };
  return {
    bind(w) { win = w },
    where: () => [ws, cid],
    view: {
      follow: true, title: () => '问一句', body, foot,
      ready(el) {
        const form = el.querySelector('form');
        if (!form) return;
        form.onsubmit = e => { e.preventDefault(); void send(form.elements.xmQ.value) };
        form.elements.xmTo.onchange = e => pick(e.target.value);
        form.elements.xmQ.onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit() } };
        el.querySelector('.xm-win-b').addEventListener('click', e => { const q = e.target.closest('[data-ask-q]'); if (q) void send(q.textContent) });
        form.elements.xmQ.focus();
        if (asked && !answered()) void follow();
      },
      closed: () => clearTimeout(timer),
    },
    // Each opening starts from the workspace on screen; an answer still on its way keeps its place.
    start() {
      if (!LIVE.chat) void chatView().then(() => win?.redraw('ask'), () => {});
      const known = bots().some(c => c.id === cid);
      if (ws === S.ws && known) return;
      clearTimeout(timer); ws = S.ws; from = null; asked = false; problem = '';
      const list = bots(), last = load('ask.bot', {})?.[ws];
      cid = (list.find(c => c.id === last) || list.find(c => c.id === S.conv[ws]) || list[0])?.id || null;
    },
  };
}
