/* Terminal, browser and desktop of a device, each in a window of its own (0014 §3.5). Loaded on first use. */
import { movable } from '/studio/desk-windows.js?v=__WINDOWS_TAG__';

const KIND = { terminal: ['终端', 'rmterm'], browser: ['浏览器', 'rmweb'], desktop: ['桌面', 'monitor'] };
const VK_TEXT = 229;   // What browsers report while an input method is composing.
const code = text => `<code>${text}</code>`;

export function mountRemote({ API, LIVE, stepUp, esc, ic, toast }) {
  const layer = Object.assign(document.createElement('div'), { id: 'rmwins' }), open = new Set();
  let front = 1;
  document.body.append(layer);

  // Why a session does not open, and what to do about it on that device.
  const WHY = {
    old_client: () => ['设备客户端版本过旧', '需要 0.3.6 或更高版本。客户端空闲时会自动更新，也可以在「管理设备」里立即更新。'],
    off: kind => [`这台设备关闭了远程${KIND[kind][0]}`, `要重新打开，在设备上运行 ${code('mantle device remote allow ' + kind)}`],
    root: () => ['浏览器没有启动', '设备客户端正以 root 运行，这时浏览器无法隔离网页。请改用普通用户运行客户端。'],
    missing: kind => kind === 'browser' ? ['没有找到浏览器', '在这台设备上安装 Chrome、Chromium 或 Edge 后重试。']
      : kind === 'desktop' ? ['这台设备不支持远程桌面', '远程桌面目前只支持 Windows 电脑。Linux 服务器可以用终端和浏览器。']
        : ['这台设备不支持远程终端', '需要 Windows 10 1809 或更高版本。'],
  };
  const PROBLEM = { 429: '同时打开的远程会话太多，请先关掉几个', 502: '设备没能启动这次会话', 503: '设备离线，上线后再试', 404: '找不到这台设备' };
  const ENDED = { idle: '15 分钟没有操作，已自动断开', expired: '已到 2 小时上限，自动断开', device_offline: '设备离线超过 1 分钟，会话已结束', left: '页面离开太久，会话已结束', closed: '会话已结束', lost: '连接断开，会话已结束' };

  function start(kind, device, options = {}) {
    if (open.size >= 6) return toast('远程窗口已经开了 6 个，请先关掉几个');
    const el = document.createElement('section'), [name, icon] = KIND[kind];
    el.className = `rmwin rm-${kind}`; el.tabIndex = -1;
    el.setAttribute('role', 'dialog'); el.setAttribute('aria-label', `${name} · ${device.name}`);
    el.innerHTML = `<header class="rmh" tabindex="0" title="按住拖动">${ic(icon, 15)}<h3>${name} · ${esc(device.name)}</h3><span class="rmst" role="status"></span>
      <button type="button" class="iconbtn sm" data-rm="wide" aria-label="放大" title="放大 / 还原">${ic('rmwide', 14)}</button><button type="button" class="iconbtn sm" data-rm="close" aria-label="断开并关闭" title="断开并关闭">${ic('x', 16)}</button></header><div class="rmbar" hidden></div><div class="rmbody"></div>`;
    layer.append(el);
    const body = el.querySelector('.rmbody'), bar = el.querySelector('.rmbar'), state = el.querySelector('.rmst');
    const put = movable(el, '.rmh', () => {}), n = open.size;
    const win = { el, closed: false };
    open.add(win);
    put(innerWidth / 2 - el.offsetWidth / 2 + n * 28, innerHeight / 2 - el.offsetHeight / 2 + n * 28);
    const raise = () => { if (+el.style.zIndex !== front) el.style.zIndex = ++front };
    raise();
    let socket = null, view = null, session = null, tries = 0, finished = false, queue = [], flushing = false;

    const say = (text, live = false) => { state.textContent = text; state.classList.toggle('on', live) };
    const send = (...items) => {
      queue.push(...items);
      if (!flushing) { flushing = true; requestAnimationFrame(flush) }
    };
    function flush() {
      flushing = false;
      if (socket?.readyState !== 1 || !queue.length) return;
      // Only the last of several pointer positions in a row matters.
      const items = queue.filter((item, i) => !(item.k === 'move' && queue[i + 1]?.k === 'move'));
      queue = [];
      for (let at = 0; at < items.length; at += 200) socket.send(JSON.stringify({ items: items.slice(at, at + 200) }));
    }
    const card = (title, text, buttons = '') => {
      view?.dispose?.(); view = null; bar.hidden = true;
      body.innerHTML = `<div class="rmcard" role="alert"><b>${esc(title)}</b>${text ? `<p>${text}</p>` : ''}<div>${buttons}</div></div>`;
    };
    const again = label => `<button type="button" class="btn primary sm2" data-rm="again">${label}</button>`;
    const busy = text => { body.innerHTML = `<div class="rmcard" role="status"><span class="rmspin" aria-hidden="true"></span><b>${esc(text)}</b></div>` };

    async function confirmed(run) {
      try { return await run() }
      catch (e) {
        if (e?.code !== 'step_up_required') throw e;
        if (!await stepUp()) throw Object.assign(Error(), { cancelled: true });
        return run();
      }
    }
    function refuse(error) {
      if (win.closed) return;
      say('');
      if (error?.cancelled) return void close();
      const reason = error?.details?.reason;
      if (reason === 'ask') return void card('需要先在那台电脑上允许一次', `点下面的按钮后，「${esc(device.name)}」的屏幕上会出现询问，请在 60 秒内点“是”。也可以在那台电脑上运行 ${code('mantle device remote allow desktop')}`,
        '<button type="button" class="btn primary sm2" data-rm="ask">在那台电脑上询问</button>' + '<button type="button" class="btn sm2" data-rm="again">已允许，重试</button>');
      if (WHY[reason]) return void card(...WHY[reason](kind), again('重试'));
      card(error?.offline ? '网络断开了' : PROBLEM[error?.status] || '没有打开', '', again('重试'));
    }
    async function begin() {
      finished = false; view = session = null; tries = 0; queue = [];
      busy(kind === 'browser' ? '正在启动设备上的浏览器…' : '正在连接…'); say('');
      try {
        const size = await prepare();
        const made = await confirmed(() => API.post(`/v1/devices/${device.id}/remote-sessions`, { kind, ...size, ...(options.url ? { url: options.url } : {}) }));
        session = made.id;
        if (win.closed) return connect();   // Closed while it opened: connect once, to end it.
        connect();
      } catch (e) { refuse(e) }
    }
    // The size of the picture is that of the window, so text stays sharp.
    const room = () => ({ width: Math.max(200, Math.min(3840, Math.round(body.clientWidth))), height: Math.max(150, Math.min(2160, Math.round(body.clientHeight))) });
    let made = null;
    async function prepare() {
      made ??= kind === 'terminal' ? await terminal() : null;
      if (made) return made.size();
      bar.hidden = kind !== 'browser';
      return room();
    }
    function connect() {
      const ws = socket = new WebSocket(`${location.origin.replace(/^http/, 'ws')}/v1/remote-sessions/${session}`);
      ws.onopen = () => {
        if (win.closed) return void ws.send('{"close":true}');
        if (!view) { view = kind === 'terminal' ? made : screen(); view.show(); }
        say('已连接', true); flush();
      };
      ws.onmessage = e => {
        if (win.closed || ws !== socket) return;
        const message = JSON.parse(e.data);
        tries = 0;
        if (message.t === 'waiting') say('设备暂时断开，正在等它回来…');
        else if (message.t === 'back') say('已连接', true);
        else if (message.t === 'end') finish(message.reason);
        else for (const event of message.events || []) view?.take(event);
      };
      ws.onclose = e => {
        if (win.closed || finished || ws !== socket) return;
        // The page's own connection broke, or signing in again renewed it. The session waits a minute.
        if (e.code === 4404 || ++tries > 25) return finish('lost');
        say('连接断开，正在重连…');
        setTimeout(() => { if (!win.closed && !finished) connect() }, Math.min(3000, 400 * tries));
      };
    }
    function finish(reason) {
      finished = true; say('');
      const text = reason === 'device_ended' ? kind === 'terminal' ? '命令行已退出' : '设备结束了这次会话' : ENDED[reason] || '会话已结束';
      if (kind === 'terminal' && view) {   // What was printed stays readable.
        view.end();
        bar.hidden = false; bar.innerHTML = `<span>${esc(text)}</span>${again('重新打开')}`;
      } else card(text, '', again('重新打开'));
    }
    function close() {
      if (win.closed) return;
      win.closed = true; open.delete(win);
      if (socket?.readyState === 1) socket.send('{"close":true}');
      watcher.disconnect(); view?.dispose?.(); made?.dispose?.(); el.remove();
    }

    // Terminal ----------------------------------------------------------------------------------
    async function terminal() {
      const at = '/studio/xterm-__XTERM__/';
      if (!document.querySelector('link[data-xterm]')) {
        const css = Object.assign(document.createElement('link'), { rel: 'stylesheet', href: at + 'xterm.css?v=__XTERM__' });
        css.dataset.xterm = '';
        await new Promise(done => { css.onload = css.onerror = done; document.head.append(css) });
      }
      const [{ Terminal }, { FitAddon }] = await Promise.all([import('/studio/xterm-__XTERM__/xterm.js?v=__XTERM__'), import('/studio/xterm-__XTERM__/addon-fit.js?v=__XTERM__')]);
      let term = null, fit = null, over = false;
      const make = () => {
        term = new Terminal({ fontFamily: 'ui-monospace,"Cascadia Mono","JetBrains Mono",Menlo,Consolas,monospace', fontSize: 13, lineHeight: 1.15, cursorBlink: true, scrollback: 5000,
          theme: { background: '#16181d', foreground: '#e6e7ea', cursor: '#e6e7ea', selectionBackground: '#4a5c9e' } });
        fit = new FitAddon(); term.loadAddon(fit);
        term.onData(d => { if (!over) for (let i = 0; i < d.length; i += 50000) send({ t: 'data', d: d.slice(i, i + 50000) }) });
        term.onResize(({ cols, rows }) => send({ t: 'size', cols, rows }));
        term.attachCustomKeyEventHandler(e => {
          if (e.type !== 'keydown' || !(e.ctrlKey || e.metaKey) || e.altKey) return true;
          const key = e.key.toLowerCase();
          if (key === 'v') return false;   // The browser pastes.
          if (key === 'c' && (e.shiftKey || term.hasSelection())) { e.preventDefault(); if (term.hasSelection()) { navigator.clipboard?.writeText(term.getSelection()); term.clearSelection() } return false }
          return true;
        });
      };
      return {
        size() {
          body.textContent = ''; over = false;
          term?.dispose(); make(); term.open(body); fit.fit();
          const at = { cols: term.cols, rows: term.rows };
          body.insertAdjacentHTML('beforeend', '<p class="rmwait" role="status">正在连接…</p>');
          return at;
        },
        show() { body.querySelector('.rmwait')?.remove(); bar.hidden = true; fit.fit(); send({ t: 'size', cols: term.cols, rows: term.rows }); term.focus() },
        take(event) { if (event.t === 'data') term.write(Uint8Array.from(atob(event.d), c => c.charCodeAt(0))) },
        resized() { if (term?.element?.isConnected) fit.fit() },
        end() { over = true; term.options.cursorBlink = false },
        focus() { term?.focus() },
        dispose() { term?.dispose(); term = null },
      };
    }

    // Browser and desktop -----------------------------------------------------------------------
    function screen() {
      body.innerHTML = `<div class="rmscreen"><img alt="${name}画面" draggable="false" hidden><textarea class="rmkeys" aria-label="${name}键盘输入" autocapitalize="off" autocomplete="off" spellcheck="false"></textarea><p class="rmwait" role="status">正在等待画面…</p></div>`;
      const stage = body.firstElementChild, picture = stage.querySelector('img'), keys = stage.querySelector('textarea'), wait = stage.querySelector('.rmwait');
      const held = new Set(), stop = new AbortController(), on = (target, type, run, more = {}) => target.addEventListener(type, run, { signal: stop.signal, ...more });
      let size = null, buttons = 0, timer = 0, tabs = [], shown = null, screens = { screens: 1, at: 0 };
      const mods = e => (e.altKey ? 1 : 0) | (e.ctrlKey ? 2 : 0) | (e.metaKey ? 4 : 0) | (e.shiftKey ? 8 : 0);
      const spot = e => {
        const r = picture.getBoundingClientRect(), clamp = (v, max) => Math.max(0, Math.min(max - 1, Math.round(v)));
        return { x: clamp((e.clientX - r.left) / r.width * size.w, size.w), y: clamp((e.clientY - r.top) / r.height * size.h, size.h) };
      };
      const mouse = (e, k, more) => { if (size) send({ t: 'mouse', k, ...spot(e), m: mods(e), bs: e.buttons & 31, ...more }) };
      const NAMES = ['left', 'middle', 'right', 'back', 'forward'];
      on(stage, 'mousedown', e => { e.preventDefault(); raise(); keys.focus({ preventScroll: true }); buttons++; mouse(e, 'down', { b: NAMES[e.button], c: Math.min(3, e.detail || 1) }) });
      on(window, 'mouseup', e => { if (buttons) { buttons = Math.max(0, buttons - 1); mouse(e, 'up', { b: NAMES[e.button], c: Math.min(3, e.detail || 1) }) } });
      on(window, 'mousemove', e => { if (buttons || stage.contains(e.target)) mouse(e, 'move', { b: ['none', 'left', 'right', 'left', 'middle'][e.buttons & 7] || 'left' }) });
      on(stage, 'wheel', e => { e.preventDefault(); const by = e.deltaMode ? 33 : 1; mouse(e, 'wheel', { dx: Math.round(e.deltaX * by), dy: Math.round(e.deltaY * by) }) }, { passive: false });
      on(stage, 'contextmenu', e => e.preventDefault());
      const key = (e, k, text = '') => send({ t: 'key', k, key: e.key.slice(0, 40), code: e.code.slice(0, 40), vk: e.keyCode & 255, m: mods(e), text });
      on(keys, 'keydown', e => {
        e.stopPropagation();
        if (e.isComposing || e.keyCode === VK_TEXT) return;
        const pasting = (e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === 'v';
        if (pasting) return;   // Its text arrives with the paste event.
        e.preventDefault();
        const typed = e.key.length === 1 && (!(e.ctrlKey || e.metaKey) || e.getModifierState('AltGraph'));
        if (kind === 'desktop' && typed && e.key.codePointAt(0) > 126) return send({ t: 'text', s: e.key });
        held.add(e.code);
        key(e, 'down', kind === 'browser' ? typed ? e.key : e.key === 'Enter' ? '\r' : '' : '');
      });
      on(keys, 'keyup', e => { e.stopPropagation(); if (held.delete(e.code)) { e.preventDefault(); key(e, 'up') } });
      const text = s => { keys.value = ''; if (s) send({ t: 'text', s: s.slice(0, 10000) }) };
      on(keys, 'compositionend', e => text(e.data));
      on(keys, 'paste', e => { e.preventDefault(); text(e.clipboardData.getData('text')) });
      on(keys, 'input', e => { if (!e.isComposing && keys.value) text(keys.value) });
      on(keys, 'focus', () => stage.classList.add('live'));
      on(keys, 'blur', () => { stage.classList.remove('live'); held.clear() });

      function drawBar() {
        if (kind === 'desktop') {
          bar.hidden = screens.screens < 2;
          bar.innerHTML = Array.from({ length: screens.screens }, (_, i) => `<button type="button" class="btn sm2" data-rm="screen" data-i="${i}" aria-pressed="${i === screens.at}">屏幕 ${i + 1}</button>`).join('');
          return;
        }
        bar.hidden = false;
        if (!bar.querySelector('form')) bar.innerHTML = `<div class="rmtabs" role="tablist"></div><button type="button" class="iconbtn sm" data-rm="back" aria-label="后退" title="后退">${ic('rmback', 15)}</button><button type="button" class="iconbtn sm" data-rm="forward" aria-label="前进" title="前进">${ic('rmnext', 15)}</button><button type="button" class="iconbtn sm" data-rm="reload" aria-label="重新加载" title="重新加载">${ic('refresh', 14)}</button>
          <form data-rm-go><input class="field" name="url" aria-label="网址" placeholder="输入网址，或 localhost:6006 打开设备上的本地服务" autocomplete="off" spellcheck="false"></form>`;
        bar.querySelector('.rmtabs').innerHTML = tabs.map(t => { const title = t.title && t.title !== 'about:blank' ? t.title : t.url === 'about:blank' ? '新标签页' : t.url; return `<span class="rmtab${t.id === shown ? ' on' : ''}"><button type="button" role="tab" aria-selected="${t.id === shown}" data-rm="tab" data-id="${esc(t.id)}" title="${esc(title)}">${esc(title)}</button><button type="button" data-rm="tab_close" data-id="${esc(t.id)}" aria-label="关闭标签页 ${esc(title)}">${ic('x', 11)}</button></span>` }).join('') + `<button type="button" class="iconbtn sm" data-rm="tab_new" aria-label="新标签页" title="新标签页">${ic('plus', 14)}</button>`;
        const field = bar.querySelector('[name=url]'), url = tabs.find(t => t.id === shown)?.url || '';
        if (document.activeElement !== field) field.value = url === 'about:blank' ? '' : url;
      }
      return {
        show() { drawBar(); if (kind === 'browser') { this.resized(true); if (!options.url) bar.querySelector('[name=url]').focus() } else keys.focus({ preventScroll: true }) },
        take(event) {
          if (event.t === 'frame') { size = event; picture.src = 'data:image/jpeg;base64,' + event.d; picture.hidden = false; wait.hidden = true }
          else if (event.t === 'tabs') { tabs = event.tabs; shown = event.active; drawBar() }
          else if (event.t === 'screen') { screens = event; drawBar(); wait.hidden = !event.locked && !!size; if (event.locked) { picture.hidden = true; wait.textContent = '那台电脑已锁屏，或正在显示系统权限提示，请在本机处理。' } else wait.textContent = '正在等待画面…' }
          else if (event.t === 'failed') toast(`没有打开 ${event.url}：${/REFUSED/.test(event.why) ? '这个地址没有服务在运行' : /NAME_NOT/.test(event.why) ? '找不到这个网址' : /TIMED/.test(event.why) ? '连接超时' : event.why}`);
          else if (event.t === 'dialog') toast('网页提示：' + event.text);
        },
        resized(now) {
          if (kind !== 'browser') return;
          clearTimeout(timer);
          timer = setTimeout(() => { const r = room(); send({ t: 'size', w: r.width, h: r.height }) }, now ? 0 : 250);
        },
        focus() { keys.focus({ preventScroll: true }) },
        dispose() { stop.abort(); clearTimeout(timer) },
      };
    }

    const watcher = new ResizeObserver(() => view?.resized?.());
    watcher.observe(body);
    el.addEventListener('pointerdown', raise);
    el.addEventListener('submit', e => { e.preventDefault(); const url = e.target.elements.url.value.trim(); if (url) { send({ t: 'go', url }); view?.focus() } });
    el.addEventListener('keydown', e => { if (e.key !== 'Tab') e.stopPropagation() });   // Shortcuts of the page belong to the device here.
    el.addEventListener('click', async e => {
      const b = e.target.closest('[data-rm]'), act = b?.dataset.rm;
      if (!act) return;
      if (act === 'close') return close();
      if (act === 'wide') { el.classList.toggle('wide'); return view?.focus?.() }
      if (act === 'again') return void begin();
      if (act === 'ask') {
        busy(`正在等「${device.name}」上的回答…`);
        try {
          const { allowed } = await confirmed(() => API.post(`/v1/devices/${device.id}/remote/consent`));
          if (win.closed) return;
          if (allowed) return void begin();
          card('没有得到允许', '那台电脑上选了“否”，或 60 秒内没有人回答。', '<button type="button" class="btn primary sm2" data-rm="ask">再问一次</button>');
        } catch (x) { if (x?.cancelled) refuse({ details: { reason: 'ask' } }); else if (x?.status === 409 && !x.details?.reason) card('那台电脑上已经有一个询问', '请先在那里回答。', again('重试')); else refuse(x) }
        return;
      }
      if (act === 'screen') send({ t: 'screen', at: +b.dataset.i });
      else send({ t: act, ...(b.dataset.id ? { id: b.dataset.id } : {}) });
      view?.focus();
    });
    void begin();
  }
  return { start };
}
