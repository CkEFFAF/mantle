/* References between research objects (0019 §3): [[F-01]], [[idea/variant]], [[paper:id#paragraph]].
 * Wherever such a text is shown the reference becomes a chip. Point at it for a summary, click it for a window
 * of its own that follows the connections both ways; type [[ in a text field to pick one.
 * Views only write the text, or an empty element with data-refs-of="kind:id" for the list of connections. */
const CSS = `
.lk[data-ref],.lk.refx{height:22px;padding:0 6px;margin:-2px 1px;vertical-align:middle;max-width:min(100%,340px);cursor:pointer}
.lk.refx{cursor:inherit}.lk[data-ref]>svg,.lk.refx>svg{flex:none}.lk[data-ref] span:first-of-type{flex:0 1 auto}
[data-refs-of]{margin-bottom:8px}.refrel{display:grid;gap:10px;font-size:13px}.refrel h5{margin:0 0 4px;font-size:12px;font-weight:500;color:var(--muted)}
.refrel ul{list-style:none;margin:0;padding:0;display:flex;flex-wrap:wrap;gap:6px}.refrel li{display:inline-flex;align-items:center;gap:4px;max-width:100%;min-width:0}
.refrel small{color:var(--muted);white-space:nowrap}.refrel p{margin:0}
.refcite{display:flex;flex-wrap:wrap;align-items:center;gap:4px;margin:4px 0 0;font:12px/1.5 var(--sans);color:var(--muted)}
.refw{position:fixed;z-index:88;display:flex;flex-direction:column;width:min(460px,calc(100vw - 32px));height:auto;max-height:min(620px,calc(100dvh - 90px));min-width:280px;min-height:160px;overflow:hidden;resize:both;border:1px solid var(--line);border-radius:14px;background:var(--surface);color:var(--fg);box-shadow:0 18px 56px var(--shadow);outline:0}
.refwh{display:flex;align-items:center;gap:6px;padding:10px 10px 10px 14px;border-bottom:1px solid var(--line2);cursor:grab;touch-action:none;user-select:none}.moving>.refwh{cursor:grabbing}
.refwh b{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:13px;font-weight:500;color:var(--muted)}.refwh>svg{flex:none;color:var(--accent)}
.refwb{flex:1;min-height:0;overflow:auto;padding:14px 16px 16px;display:grid;gap:12px;align-content:start;overflow-wrap:anywhere;font-size:14px;line-height:1.7}
.refwb h3{margin:0;font-size:16px;line-height:1.45}.refwb .refm{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;font-size:12.5px;color:var(--muted)}
.refwb blockquote,.refpop blockquote{margin:0;padding:2px 0 2px 12px;border-left:3px solid var(--accent-line);color:var(--fg)}
.refwb dl{margin:0;display:grid;grid-template-columns:auto minmax(0,1fr);gap:2px 12px;font-size:13px}.refwb dt{color:var(--muted)}.refwb dd{margin:0;font-variant-numeric:tabular-nums}
.refmd{display:grid;gap:8px}.refmd>*{margin:0}.refmd :is(h3,h4,h5){font-size:14.5px;line-height:1.45;margin-top:4px}.refmd :is(ul,ol){padding-left:20px}.refmd :is(pre,.kbtw){overflow:auto;max-width:100%}.refmd pre{padding:10px 12px;border-radius:8px;background:var(--panel);font-size:12.5px}.refmd code{font-family:ui-monospace,Menlo,monospace;font-size:.9em}.refmd td,.refmd th{padding:4px 10px;border:1px solid var(--line);text-align:left}.refmd :is(th,td){overflow-wrap:break-word}.refmd .c1{white-space:nowrap}.refmd .c2{min-width:8em}.refmd .c3{min-width:15em}:is(th,td)>.lk[data-ref]{max-width:220px}.refmd table{border-collapse:collapse;font-size:13px}.refmd a{color:var(--accent-ink);text-decoration:underline}
.refwf{display:flex;flex-wrap:wrap;gap:8px;padding:10px 14px;border-top:1px solid var(--line2)}
.refpop{position:fixed;z-index:410;width:min(340px,calc(100vw - 24px));padding:12px 14px;display:grid;gap:6px;border:1px solid var(--line);border-radius:12px;background:var(--surface);color:var(--fg);box-shadow:0 12px 40px var(--shadow);font:13px/1.6 var(--sans);overflow-wrap:anywhere;pointer-events:none}
.refpop small{color:var(--muted)}.refpop p{margin:0;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:5;overflow:hidden}
#refpick{position:fixed;z-index:410;padding:6px;overflow:auto;border:1px solid var(--line);border-radius:12px;background:var(--surface);color:var(--fg);box-shadow:0 14px 44px var(--shadow);font:14px/1.4 var(--sans)}
#refpick [role=option]{display:flex;align-items:center;gap:10px;min-height:38px;padding:4px 8px;border-radius:8px;cursor:pointer}#refpick .at{background:var(--gray-soft)}
#refpick svg{flex:none;color:var(--muted)}#refpick div>span{flex:1;min-width:0;display:grid}#refpick b,#refpick small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}#refpick b{font-weight:500}#refpick small{font-size:12px;color:var(--muted)}#refpick p{margin:0;padding:8px;font-size:13px;color:var(--muted)}
@media (max-width:760px){.refw{left:12px!important;right:12px!important;top:auto!important;bottom:calc(var(--navh,0px) + 12px)!important;width:auto!important;height:auto!important;max-height:72dvh;resize:none}.refwh{cursor:default}}
@media (pointer:coarse){#refpick [role=option]{min-height:46px}.lk[data-ref]{height:28px}}
`;
const KINDS = {
  idea: ['想法', 'bulb', 'idea'], variant: ['变体', 'flask', 'var'], finding: ['发现', 'bulb', 'find'], claim: ['论文结论', 'check2', 'claim'],
  doc: ['文档', 'books', 'doc'], baseline: ['基线', 'flag', 'base'], snapshot: ['图表', 'chart', 'board'], board: ['看板', 'chart', 'board'],
  report: ['周报', 'report', 'doc'], run: ['运行', 'play', 'var'], paper: ['论文', 'book', 'paper'],
};
const STATES = { idea: '想法', active: '推进中', concluded: '已结论', abandoned: '已放弃', ready: '已就绪', queued: '排队', running: '运行中', done: '已完成', open: '待解决', verified: '已验证', resolved: '已解决', rejected: '已驳回',
  consistent: '一致', partial: '部分一致', inconsistent: '不一致', unverified: '未验证', finished: '已结束', failed: '失败', crashed: '崩溃', reported: '论文报告', reproduced: '自己复现', manual: '实验手册', domain: '领域文档', unread: '未读', reading: '在读', read: '已读', table: '表', figure: '图' };
const RELS = { about: '核验', run_of: '运行', compares: '对比基线', source: '来源', evidence: '证据', derived_from: '派生', uses_code: '用到代码', baseline_of: '基线', resolves: '解决', embeds: '内嵌' };
const ID = '[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}';
const SHAPE = new RegExp(`^(?:[FCBDMTG]-\\d{1,10}|(?:board|report|run):${ID}|paper:${ID}(?:#[a-z][a-z0-9.-]{0,79})?|[a-z0-9][a-z0-9-]{0,47}(?:/[a-z0-9][a-z0-9.-]{0,47})?)$`);
const MARK = /\[\[([^[\]\n]{1,160})\]\]/g;
const PLACES = '#main,#abody,#askTray,#mdet,#phpage,.fwin,.refw,.lmodal,dialog', RAW = 'pre,code,a,textarea,input,select,svg,[data-ref],[contenteditable]';

export function mountRefs(h) {
  const { S, LIVE, API, P, esc, ic, uiState, toast } = h;
  const mathReady = () => { for (const w of wins) draw(w); hand?.redraw() }, chip = () => '';
/*@MARKDOWN@*/
  const sheet = new CSSStyleSheet();
  sheet.replaceSync(CSS);
  document.adoptedStyleSheets.push(sheet);
  const icon = (kind, size = 13) => P[KINDS[kind]?.[1]] ? ic(KINDS[kind][1], size) : '';
  const scopeOf = el => el?.closest('[data-ref-scope]')?.dataset.refScope || (el?.closest('#abody,#askTray,#ask') ? chatScope() : S.ws === 'research' || el?.closest('.refw') ? h.scope() : '');
  const place = cut => !cut ? '' : { figure: '图 ', table: '表 ', equation: '式 ' }[cut.kind] && cut.label ? { figure: '图 ', table: '表 ', equation: '式 ' }[cut.kind] + cut.label : cut.page ? `第 ${cut.page} 页` : '';

  // The project of the open chat, which need not be the one on screen.
  function chatScope() {
    const c = S.conv[S.ws], own = c === 'g' ? LIVE.spaces?.[S.ws]?.hub_id : LIVE.rooms?.[c]?.scope_id;
    return own?.includes('/domain:research/project:') ? own : S.ws === 'research' ? h.scope() : '';
  }
  // False when the panel does not have it.
  async function reveal(kind, id, anchor, c) {
    if (kind === 'paper') return h.openPaper(id, anchor);
    if (kind === 'run') { kind = 'variant'; id = c.facts.variant_id }
    const state = h.research();
    if (kind === 'variant') return state?.variants.has(id) ? h.variant(id) : false;
    if (kind === 'idea') { if (!state?.ideas.has(id)) return false; Object.assign(state, { selected: id, variant: null }); S.browse.exp = false }
    const library = ['doc', 'finding', 'claim'].includes(kind);
    S.ws = 'research'; h.openPanel(library ? 'kb' : { idea: 'exprec', baseline: 'base', report: 'report' }[kind] || 'exp'); h.render();
    if (library) { S.xq.kb = ''; S.browse.kb = false; await h.libraryFetch(h.scope(), kind + ':' + id); h.renderMain() }
  }

  /* ---- what a reference stands for ---- */
  const known = new Map(), asked = new Map();
  const FRESH = 120000, keyOf = (scope, raw) => scope + '\n' + raw;
  let timer = null;
  function lookup(scope, raw) {
    const hit = known.get(keyOf(scope, raw));
    if (hit && Date.now() - hit.at < FRESH) return hit;
    if (!asked.has(scope)) asked.set(scope, new Set());
    asked.get(scope).add(raw);
    timer ??= setTimeout(ask, 30);
    return hit;
  }
  async function ask() {
    timer = null;
    const lists = [...asked]; asked.clear();
    await Promise.all(lists.map(async ([scope, raws]) => {
      const all = [...raws];
      for (let i = 0; i < all.length; i += 100) {
        try { for (const row of await API.post('/v1/research/refs/resolve', { scope, refs: all.slice(i, i + 100) })) known.set(keyOf(scope, row.ref), { ...row, at: Date.now() }) }
        // Left as written; the next look asks again.
        catch { for (const raw of all.slice(i, i + 100)) if (!known.has(keyOf(scope, raw))) known.set(keyOf(scope, raw), { object: null, at: Date.now() - FRESH + 15000 }) }
      }
    }));
    for (const root of document.querySelectorAll(PLACES)) scan(root);
  }
  const CODED = ['finding', 'claim', 'doc', 'baseline', 'snapshot'];
  function chipHtml(raw, o, cut, scope, plain) {
    const [name, , tone] = KINDS[o.kind], where = place(cut), coded = CODED.includes(o.kind), label = coded || o.kind === 'variant' ? o.ref : o.title || name;
    const rest = coded || o.kind === 'variant' ? o.title : where;
    return `<${plain ? 'span' : 'button type="button"'} class="lk lk-${o.kind === 'doc' && o.status === 'manual' ? 'man' : tone}${plain ? ' refx' : ''}" ${plain ? '' : `data-ref="${esc(raw)}" data-kind="${o.kind}" data-id="${o.id}" data-ref-scope="${esc(scope)}" aria-label="${esc(`${name} ${label} ${rest}`)}"`}>${icon(o.kind)}<span>${esc(label)}</span>${rest ? `<span class="lsub">${esc(rest)}</span>` : ''}</${plain ? 'span' : 'button'}>`;
  }
  const node = html => { const t = document.createElement('template'); t.innerHTML = html; return t.content.firstChild };
  // Checked sources and file names (research-cites.js), once a text has some.
  let cites = null, citesWait = null;
  const cited = root => root.textContent.includes('[^') || [...(root.closest('.kbmd') ? [root] : root.querySelectorAll('.kbmd'))].some(d => [...d.querySelectorAll('code')].some(c => /^(?:\/[^/]+\/|[A-Za-z]:\\)/.test(c.textContent) && !c.closest('pre')));
  function withCites(root) {
    if (!cited(root)) return;
    if (cites) return cites.scan(root);
    citesWait ??= import('/studio/research-cites.js?v=__CITES_TAG__').then(m => {
      cites = m.mountCites({ API, LIVE, esc, ic, toast, fileMark: h.fileMark, node, scopeOf, chipIcon: icon, kindName: k => KINDS[k][0], openRef: open, openPaper: h.openPaper, places: PLACES, raw: RAW + ',button',
        movable: async () => movable ??= (await import('/studio/desk-windows.js?v=__WINDOWS_TAG__')).movable });
      document.querySelectorAll(PLACES).forEach(cites.scan);
    }).catch(() => { citesWait = null });
  }
  function scan(root) {
    withCites(root);
    if (!root.textContent.includes('[[')) return;
    const texts = [], walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walk.nextNode()) { const n = walk.currentNode; if (n.data.includes('[[') && n.parentElement.closest(PLACES) && !n.parentElement.closest(RAW)) texts.push(n) }
    for (const n of texts) {
      const scope = scopeOf(n.parentElement);
      if (!scope) continue;
      const plain = !!n.parentElement.closest('button,summary,label'), parts = []; let at = 0;
      for (const m of n.data.matchAll(MARK)) {
        const raw = m[1].trim(), hit = SHAPE.test(raw) && lookup(scope, raw);
        if (!hit?.object) continue;
        parts.push(n.data.slice(at, m.index), node(chipHtml(raw, hit.object, hit.excerpt, scope, plain)));
        at = m.index + m[0].length;
      }
      if (parts.length) n.replaceWith(...parts, n.data.slice(at));
    }
  }

  /* ---- connections ---- */
  const cards = new Map(), reading = new Map();
  function card(scope, kind, id, fresh) {
    const key = [scope, kind, id].join('\n'), hit = cards.get(key);
    if (hit && !fresh && Date.now() - hit.at < 20000) return Promise.resolve(hit);
    if (!reading.has(key)) reading.set(key, API.get(`/v1/research/refs/${kind}/${id}?scope=${encodeURIComponent(scope)}`)
      .then(c => { if (!c?.object || !Array.isArray(c.out) || !Array.isArray(c.into)) throw Error('card'); const got = { ...c, at: Date.now() }; cards.set(key, got); return got }).finally(() => reading.delete(key)));
    return reading.get(key);
  }
  const cached = (scope, kind, id) => cards.get([scope, kind, id].join('\n'));
  function relHtml(c, scope) {
    const list = (rows, out) => rows.length ? `<ul>${rows.map(r => {
      const raw = r.object.ref + (out && r.anchor && r.object.kind === 'paper' ? '#' + r.anchor : '');
      return `<li>${chipHtml(raw, r.object, null, scope)}${RELS[r.rel] ? `<small>${RELS[r.rel]}</small>` : ''}</li>`;
    }).join('')}</ul>` : '';
    // One line for each object, however many of its paragraphs are meant.
    const once = rows => [...new Map(rows.map(r => [r.object.kind + r.object.id + (RELS[r.rel] || '') + (r.object.kind === 'paper' ? r.anchor : ''), r])).values()];
    const out = list(once(c.out), true), into = list(once(c.into));
    return out || into ? `<div class="refrel">${out ? `<div><h5>引用了</h5>${out}</div>` : ''}${into ? `<div><h5>被引用</h5>${into}</div>` : ''}</div>` : '<p class="small muted" style="margin:0">还没有和别的条目联系。在正文里输入 [[ 就能引用想法、实验、论文和发现。</p>';
  }
  function fill(el) {
    const [kind, id] = el.dataset.refsOf.split(':'), scope = scopeOf(el);
    if (!scope || !KINDS[kind] || !id) return;
    const had = cached(scope, kind, id), show = html => { if (el.isConnected && el.refsHtml !== html) { el.refsHtml = html; el.innerHTML = html } };
    const draw = c => el.dataset.rel ? [...new Map(c.out.filter(r => r.rel === el.dataset.rel).map(r => [r.object.id, chipHtml(r.object.ref, r.object, null, scope)])).values()].join('') || '<span class="muted">—</span>' : relHtml(c, scope);
    show(had ? draw(had) : uiState('loading', '正在读取关联…', { compact: true }));
    card(scope, kind, id).then(c => show(draw(c)), () => { if (!had) show('<p class="small muted" style="margin:0">关联没有读到，稍后再看。</p>') });
  }
  // In the paper itself: which of my findings and documents lean on this paragraph.
  function cite(root) {
    const id = root.dataset.cites, scope = scopeOf(root);
    if (!scope) return;
    const put = c => {
      const by = new Map();
      for (const r of c.into) if (r.anchor) by.set(r.anchor, [...(by.get(r.anchor) || []), r]);
      for (const [anchor, rows] of by) {
        const block = root.isConnected && root.querySelector(`[data-b="${CSS_ESC(anchor)}"][id]`);
        if (block && !block.querySelector('.refcite')) block.append(node(`<div class="refcite">被引用 ${[...new Map(rows.map(r => [r.object.id, r])).values()].map(r => chipHtml(r.object.ref, r.object, null, scope)).join('')}</div>`));
      }
    };
    const had = cached(scope, 'paper', id);
    if (had) put(had);
    card(scope, 'paper', id).then(put, () => {});
  }
  const CSS_ESC = s => globalThis.CSS.escape(s);

  /* ---- a window of its own ---- */
  const wins = new Set(); let front = 0, movable = null;
  async function open(scope, raw, kind, id, from) {
    movable ??= (await import('/studio/desk-windows.js?v=__WINDOWS_TAG__')).movable;
    const inside = from?.closest?.('.refw'), here = [...wins].find(w => w.el === inside), to = { scope, raw, kind, id };
    if (here) { here.past.push(here.at); here.at = to; return void show(here) }
    const twin = [...wins].find(w => w.at.id === id && w.at.scope === scope);
    if (twin) { twin.at = to; raise(twin); return void show(twin) }
    const el = document.createElement('section'), w = { el, at: to, past: [], from };
    el.className = 'refw'; el.tabIndex = -1; el.setAttribute('role', 'dialog'); el.dataset.refScope = scope;
    // A modal dialog keeps everything outside of it from being clicked, so the window opens inside.
    (from?.closest?.('dialog[open]') || document.body).append(el);
    wins.add(w);
    w.put = movable(el, '.refwh', () => {});
    el.addEventListener('pointerdown', () => raise(w));
    el.addEventListener('click', e => {
      const b = e.target.closest('[data-rw]');
      if (!b) return;
      e.preventDefault();
      if (b.dataset.rw === 'close') close(w);
      if (b.dataset.rw === 'back') { w.at = w.past.pop(); void show(w) }
      if (b.dataset.rw === 'retry') void show(w);
      if (b.dataset.rw === 'copy') void copy(w.at.raw);
      if (b.dataset.rw === 'go') void go(w);
    });
    draw(w); raise(w);
    const r = from?.getBoundingClientRect?.() || { left: innerWidth / 3, bottom: 90, top: 90 }, high = Math.min(480, innerHeight - 100);
    w.put(r.left, r.bottom + 8 + high < innerHeight ? r.bottom + 8 : Math.max(60, r.top - high - 8));
    el.focus({ preventScroll: true });
    await show(w);
  }
  const raise = w => { w.el.style.zIndex = 88 + (++front % 200) };
  function close(w) { const had = w.el.contains(document.activeElement); w.el.remove(); wins.delete(w); if (had && w.from?.isConnected) w.from.focus({ preventScroll: true }) }
  async function show(w) {
    const at = w.at;
    w.card = cached(at.scope, at.kind, at.id) || null; w.failed = false; w.text = undefined; draw(w);
    w.el.querySelector('.refwb').scrollTop = 0;
    lookup(at.scope, at.raw);
    try {
      const c = await card(at.scope, at.kind, at.id, true);
      if (w.at !== at) return;
      w.card = c; draw(w);
      if (at.kind === 'doc') { const text = await API.get('/v1/documents/' + c.facts.entry_id).then(d => h.researchDocumentText(d, d.id, () => true)).catch(() => null); if (w.at === at) { w.text = text; draw(w) } }
    } catch { if (w.at === at) { w.failed = !w.card; draw(w) } }
  }
  const FACTS = { split: '划分', eval_set: '评测集', venue: '发表于', year: '年份', anchor: '位置', end_reason: '结束原因' };
  const number = v => typeof v === 'number' ? +v.toFixed(4) : v;
  function facts(c) {
    const rows = [], f = c.facts || {};
    if (Array.isArray(f.authors) && f.authors.length) rows.push(['作者', f.authors.slice(0, 6).join('、') + (f.authors.length > 6 ? ' 等' : '')]);
    for (const [k, name] of Object.entries(FACTS)) if (['string', 'number'].includes(typeof f[k]) && f[k] !== '') rows.push([name, f[k]]);
    for (const group of [f.metric, f.metrics]) if (group && typeof group === 'object') for (const [k, v] of Object.entries(group).slice(0, 8)) if (['string', 'number'].includes(typeof v)) rows.push([k, number(v)]);
    return rows.length ? `<dl>${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(String(v))}</dd>`).join('')}</dl>` : '';
  }
  function draw(w) {
    const { at, card: c } = w, [name] = KINDS[at.kind], o = c?.object, cut = known.get(keyOf(at.scope, at.raw))?.excerpt, coded = CODED.includes(at.kind) || at.kind === 'variant';
    const inside = w.el.contains(document.activeElement), had = inside && document.activeElement.dataset.rw, top = w.el.querySelector('.refwb')?.scrollTop || 0;
    const body = at.kind === 'doc' ? w.text : c?.body;
    w.el.setAttribute('aria-label', `${name} ${o?.title || ''}`);
    w.el.innerHTML = `<div class="refwh" tabindex="0" title="按住拖动">${w.past.length ? `<button type="button" class="iconbtn sm" data-rw="back" aria-label="返回上一条">${ic('left', 15)}</button>` : icon(at.kind, 16)}<b>${esc(name)}${coded ? ' · ' + esc(o?.ref || at.raw) : ''}</b><button type="button" class="iconbtn sm" data-rw="copy" aria-label="复制引用" title="复制引用，粘贴到任意正文里">${P.copy ? ic('copy', 15) : ic('clip', 15)}</button><button type="button" class="iconbtn sm" data-rw="close" aria-label="关闭">${ic('x', 15)}</button></div>
      <div class="refwb">${w.failed ? uiState('error', '这个条目没有读到，可能已经删除', { action: '<button type="button" class="btn sm2" data-rw="retry">重试</button>' }) : !c ? uiState('loading', '正在读取…', { lines: 4 }) : `<h3>${esc(o.title)}</h3>
        <div class="refm">${STATES[o.status] ? `<span class="pill2">${STATES[o.status]}</span>` : ''}${o.updated_at ? `<span>${new Date(o.updated_at).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })} 更新</span>` : ''}</div>
        ${cut?.text ? `<div class="refm">引用的原文${place(cut) ? ' · ' + place(cut) : ''}</div><blockquote>${esc(cut.text)}</blockquote>` : ''}
        ${facts(c)}${body ? `<div class="refmd">${markdown(body, new Map())}</div>` : at.kind === 'doc' && w.text === undefined ? uiState('loading', '正在读取正文…', { compact: true }) : at.kind === 'doc' && w.text === null ? `<p class="small muted" style="margin:0">${esc(o.summary) || '正文没有读到。'}</p>` : ''}
        ${relHtml(c, at.scope)}`}</div>
      ${c ? `<div class="refwf"><button type="button" class="btn sm2 primary" data-rw="go">${at.kind === 'paper' ? '打开原文' : '在面板中打开'}</button></div>` : ''}`;
    w.el.querySelector('.refwb').scrollTop = top;
    // What had the focus was drawn anew; the window keeps it, so Escape still closes it.
    if (inside) ((had && w.el.querySelector(`[data-rw="${had}"]`)) || w.el).focus({ preventScroll: true });
  }
  async function copy(raw) {
    const text = `[[${raw}]]`;
    try { await navigator.clipboard.writeText(text); toast('已复制 ' + (text.length > 40 ? '引用' : text)) } catch { toast('没有复制成功') }
  }
  async function go(w) {
    const { at, card: c } = w;
    if (at.scope !== h.scope() && at.kind !== 'paper') return toast('它在另一个科研项目里，先切换到那个项目');
    if (await reveal(at.kind, at.id, at.raw.split('#')[1], c) === false) return toast('面板里没有找到它，刷新后再试');
    w.from?.closest?.('dialog[open]')?.close();
    close(w);
  }

  /* ---- a summary on pointing ---- */
  let pop = null, wait = null;
  const unpop = () => { clearTimeout(wait); pop?.remove(); pop = null };
  document.addEventListener('pointerover', e => {
    const el = e.pointerType === 'mouse' && e.target.closest?.('[data-ref]');
    if (!el) return;
    unpop();
    wait = setTimeout(() => {
      const scope = el.dataset.refScope, hit = known.get(keyOf(scope, el.dataset.ref)) || lookup(scope, el.dataset.ref), o = hit?.object || cached(scope, el.dataset.kind, el.dataset.id)?.object;
      if (!el.isConnected || !o) return;
      const cut = hit?.excerpt;
      pop = node(`<div class="refpop" role="tooltip"><small>${esc(KINDS[o.kind][0])}${CODED.includes(o.kind) || o.kind === 'variant' ? ' ' + esc(o.ref) : ''}${STATES[o.status] ? ' · ' + STATES[o.status] : ''}${place(cut) ? ' · ' + place(cut) : ''}</small><b>${esc(o.title)}</b>${cut?.text ? `<blockquote><p>${esc(cut.text)}</p></blockquote>` : o.summary ? `<p>${esc(o.summary.replace(MARK, '$1'))}</p>` : ''}</div>`);
      (el.closest('dialog[open]') || document.body).append(pop);
      const r = el.getBoundingClientRect(), under = r.bottom + 6 + pop.offsetHeight < innerHeight;
      pop.style.left = Math.max(8, Math.min(r.left, innerWidth - pop.offsetWidth - 8)) + 'px';
      pop.style.top = (under ? r.bottom + 6 : r.top - pop.offsetHeight - 6) + 'px';
    }, 280);
  });
  document.addEventListener('pointerout', e => { if (e.target.closest?.('[data-ref]')) unpop() });
  addEventListener('scroll', unpop, true);
  addEventListener('click', e => {
    const b = e.target.closest?.('[data-ref]');
    if (!b) return;
    e.preventDefault(); e.stopPropagation(); unpop();
    const { ref, kind, id, refScope } = b.dataset;
    if (kind && id) return void open(refScope || scopeOf(b), ref, kind, id, b);
    const scope = refScope || scopeOf(b), hit = lookup(scope, ref);
    if (hit?.object) void open(scope, ref, hit.object.kind, hit.object.id, b);
    else setTimeout(() => { const o = known.get(keyOf(scope, ref))?.object; if (o) void open(scope, ref, o.kind, o.id, b); else toast('没有找到 ' + ref) }, 700);
  }, true);
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || !wins.size) return;
    const w = [...wins].find(x => x.el.contains(document.activeElement));
    if (!w) return;
    e.preventDefault(); e.stopPropagation(); close(w);
  }, true);

  /* ---- [[ in a text field ---- */
  let pick = null, seq = 0, soon = null;
  const drop = () => { clearTimeout(soon); seq++; pick?.box.remove(); pick = null };
  const typed = el => /\[\[([^[\]\n]{0,60})$/.exec(el.value.slice(0, el.selectionStart));
  async function find(el) {
    const m = typed(el), scope = scopeOf(el);
    if (!m || !scope || document.activeElement !== el) return drop();
    const turn = ++seq, rows = await API.post('/v1/research/refs/search', { scope, q: m[1].trim(), kinds: [] }).catch(() => null);
    if (turn !== seq || !rows || !typed(el)) return;
    pick?.box.remove();
    const box = node(`<div id="refpick" role="listbox" aria-label="选择要引用的条目">${rows.length ? rows.map((o, i) => `<div role="option" data-i="${i}" class="${i ? '' : 'at'}">${icon(o.kind, 15)}<span><b>${esc(o.title)}</b><small>${esc(KINDS[o.kind][0])}${CODED.includes(o.kind) || o.kind === 'variant' ? ' · ' + esc(o.ref) : ''}${STATES[o.status] ? ' · ' + STATES[o.status] : ''}</small></span></div>`).join('') : '<p>没有找到。可以搜编号、标题或论文名。</p>'}</div>`);
    (el.closest('dialog[open]') || document.body).append(box);
    pick = { el, box, rows, i: 0 };
    const r = el.getBoundingClientRect(), below = innerHeight - r.bottom - 12, above = r.top - 12, up = below < 200 && above > below;
    box.style.width = Math.min(420, Math.max(260, r.width), innerWidth - 16) + 'px';
    box.style.maxHeight = Math.min(300, Math.max(120, up ? above : below)) + 'px';
    box.style.left = Math.max(8, Math.min(r.left, innerWidth - box.offsetWidth - 8)) + 'px';
    box.style.top = (up ? r.top - box.offsetHeight - 4 : Math.min(r.bottom + 4, innerHeight - box.offsetHeight - 8)) + 'px';
    box.onmousedown = e => { e.preventDefault(); const row = e.target.closest('[role=option]'); if (row) take(+row.dataset.i) };
  }
  function take(i) {
    const { el, rows } = pick, m = typed(el), o = rows[i];
    drop();
    if (!m || !o) return;
    const from = el.selectionStart - m[0].length, tail = el.value.startsWith(']]', el.selectionEnd) ? 2 : 0;
    el.setRangeText(`[[${o.ref}]]`, from, el.selectionEnd + tail, 'end');
    el.dispatchEvent(new Event('input', { bubbles: true }));
  }
  document.addEventListener('input', e => {
    const el = e.target;
    if (!(el.localName === 'textarea' || el.localName === 'input' && ['text', 'search'].includes(el.type)) || el.closest('.xterm')) return;
    clearTimeout(soon);
    if (e.isComposing || !el.value.includes('[[') || !typed(el)) return pick && drop();
    soon = setTimeout(() => void find(el), 160);
  });
  addEventListener('keydown', e => {
    if (!pick || e.isComposing) return;
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (step && pick.rows.length) {
      pick.i = (pick.i + step + pick.rows.length) % pick.rows.length;
      pick.box.querySelectorAll('[role=option]').forEach((x, i) => { x.classList.toggle('at', i === pick.i); if (i === pick.i) x.scrollIntoView({ block: 'nearest' }) });
    } else if ((e.key === 'Enter' || e.key === 'Tab') && pick.rows.length) take(pick.i);
    else if (e.key === 'Escape') drop();
    else return;
    e.preventDefault(); e.stopImmediatePropagation();
  }, true);
  document.addEventListener('focusout', e => { if (pick?.el === e.target) drop() });

/*@HAND@*/
  /* ---- keep up with what the views draw ---- */
  let citing = null;
  function look(root) {
    if (root.nodeType !== 1 || !root.isConnected) return;
    hand.look(root); // Markdown is laid out first, while its references are still plain text.
    scan(root);
    if (root.matches('[data-refs-of]')) fill(root);
    root.querySelectorAll('[data-refs-of]').forEach(fill);
    const paper = root.matches('[data-cites]') ? root : root.querySelector('[data-cites]') || root.closest('[data-cites]');
    if (paper && !root.closest('.refcite')) { clearTimeout(citing); citing = setTimeout(() => cite(paper), 60) }
  }
  const hand = mountHand();
  new MutationObserver(all => { for (const m of all) for (const n of m.addedNodes) if (n.nodeType === 1) look(n); else if (n.nodeType === 3 && /\[[[^]/.test(n.data) && n.parentElement?.closest(PLACES)) scan(n.parentElement) })
    .observe(document.body, { childList: true, subtree: true });
  look(document.body);
  // What was just written shows its connections at once.
  LIVE.refsChanged = () => { cards.clear(); known.clear(); cites?.clear(); document.querySelectorAll('[data-refs-of]').forEach(fill); document.querySelectorAll('[data-cites]').forEach(cite) };
}
