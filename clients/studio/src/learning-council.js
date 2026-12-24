/* The review council for learning content (0018 §7): a section, a visual or a question beside the
 * opinions on it, in a window of its own. The text is the one the Bots read, so every quote is found. */
import { movable } from '/studio/desk-windows.js?v=__WINDOWS_TAG__';
import { mountCouncil } from '/studio/review-council.js?v=__COUNCIL_TAG__';
import { chatMarkdown } from '/studio/chat-markdown.js?v=__CHAT_MD_TAG__';

const KINDS = {
  learning_section: ['讲义', '改好后通知你，在原文里逐段看，留不留由你定'],
  learning_visual: ['图解', '改好后通知你，作为候选图解等你批准'],
  learning_question: ['题目', '改好后通知你，作为新的草稿题等你审'],
};
let kit;

export function mountLearningCouncil(tools) { return kit ??= build(tools) }

function build({ LIVE, API, av, esc, ic, uiState, toast }) {
  document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: '/studio/library-view.css?v=__KB_CSS__' }),
    Object.assign(document.createElement('style'), { textContent: '.kbfig{display:block;width:100%;height:320px;border:0;border-radius:12px;margin:0 0 16px}.kbwin .kbmd pre{white-space:pre-wrap;overflow-wrap:anywhere}' }));
  const hall = mountCouncil({ LIVE, API, av, esc, ic, uiState, toast });
  let win = null;
  const draw = chatMarkdown({ esc, mathReady: () => win?.paint() });
  LIVE.learningCouncil = () => win?.room?.council();

  // The figure runs in its own sandbox and only tells how tall it is.
  addEventListener('message', event => {
    const frame = win?.box.querySelector('.kbfig');
    if (!frame || event.source !== frame.contentWindow || event.origin !== 'null' || event.data?.type !== 'mantle.visual.ready' || event.ports.length !== 1) return;
    const f = win.content.figure, port = event.ports[0], spec = { skin: 'studio', ...f.spec, title: f.title, id: f.id };
    if (!spec.renderer && spec.components.every(c => !c.id)) spec.components = spec.components.map((c, i) => ({ ...c, id: 'part' + i }));
    port.onmessage = ({ data }) => { if (Number.isFinite(data?.height)) frame.style.height = Math.max(80, Math.min(1800, data.height + 2)) + 'px' };
    port.postMessage({ spec, explanation: f.explanation, mode: 'player', canAsk: false });
  });

  /* `after` runs once something was sent back. */
  function open({ kind, id, after }) {
    win?.close();
    const [name, then] = KINDS[kind], scope = `user:${LIVE.uid}/domain:learning/project:hub`;
    const box = Object.assign(document.createElement('section'), { className: 'kbwin rv', tabIndex: -1, innerHTML:
      `<header tabindex="0" title="按住拖动"><b>审议${name}</b><button type="button" class="iconbtn" data-close aria-label="关闭">${ic('x', 16)}</button></header><div class="kbwb scroll"></div>` });
    box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', '审议' + name);
    const body = box.querySelector('.kbwb');
    const me = win = { box, room: null, content: null, close() { me.room?.close(); box.remove(); if (win === me) win = null }, paint() {
      const text = box.querySelector('.kbmd');
      if (text) text.innerHTML = draw(me.content.text, new Map());
      me.room?.repaint();
    } };
    document.body.append(box);
    const put = movable(box, 'header', () => {});
    if (innerWidth > 760) put((innerWidth - box.offsetWidth) / 2, (innerHeight - box.offsetHeight) / 2);
    box.addEventListener('click', e => {
      if (e.target.closest('[data-close]')) me.close();
      else if (e.target.closest('[data-again]')) void load();
    });
    box.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); me.close() } });
    box.focus({ preventScroll: true });
    async function load() {
      body.innerHTML = `<div class="xdoc">${uiState('loading', `正在打开${name}…`, { lines: 5 })}</div>`;
      try { me.content = await API.get('/v1/reviews/content?' + new URLSearchParams({ kind, scope, subject_id: id })) }
      catch (e) {
        if (win !== me) return;
        const gone = e.status === 404 || e.status === 409;
        body.innerHTML = `<div class="xdoc">${uiState(gone ? 'empty' : 'error', gone ? `这份${name}已经处理过或不在了，不用再审。` : `${name}没有打开`, gone ? { icon: 'check' } : { action: '<button class="btn sm2" data-again>重试</button>' })}</div>`;
        return;
      }
      if (win !== me) return;
      body.innerHTML = `<div class="xdoc">${me.content.figure ? `<iframe class="kbfig" title="${esc(me.content.title)}" sandbox="allow-scripts" referrerpolicy="no-referrer" src="/studio/visual-player.html?v=__VISUAL_TAG__"></iframe>` : ''}<div class="kbmd"></div></div>`;
      me.paint();
      me.room = hall.open({ box, text: () => box.querySelector('.kbmd'), kind, scope, id, version: me.content.version, author: me.content.author, then,
        sent() { me.close(); after?.() },
        go: me.content.place && (async () => {
          const { place } = me.content;
          me.close();
          if (!LIVE.readSection) location.hash = 'learning/shelf';   // Loads what draws a book.
          for (let n = 0; n < 40 && !LIVE.readSection; n++) await new Promise(next => setTimeout(next, 150));
          LIVE.readSection ? LIVE.readSection(place, id) : toast('没有打开，请从学习收纳进入这一章');
        }) });
    }
    void load();
  }
  return { open };
}
