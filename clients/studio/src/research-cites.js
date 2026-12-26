/* Checked sources in a document (0019 §2): [^s3] becomes a small number, [^推论:s3,s5] a tag. Pointing shows the
 * quoted words, a click opens a small window that leads to the source. The list at the end and the line at the
 * top are made here; the text itself only holds the marks. Loaded by research-refs.js with the first of them. */
const CSS = `
.cn{display:inline-flex;align-items:center;justify-content:center;min-width:17px;height:17px;padding:0 4px;margin:0 1px 0 2px;border-radius:6px;background:var(--accent-soft);color:var(--accent-ink);font:600 11px/1 var(--sans);font-variant-numeric:tabular-nums;vertical-align:4px;cursor:pointer;position:relative}
.cn:hover{background:var(--accent);color:var(--on-accent)}.cn.inf{background:var(--gray-soft);color:var(--muted);font-weight:500}.cn.inf:hover{background:var(--line);color:var(--fg)}
.cn.bad{background:var(--amber-soft);color:var(--amber);box-shadow:inset 0 0 0 1px var(--amber-line)}.cn.at{outline:2px solid var(--accent);outline-offset:2px}
.citebar{display:flex;flex-wrap:wrap;align-items:center;gap:4px 14px;font:12.5px/1.6 var(--sans);color:var(--muted)}.citebar button{color:var(--accent-ink)}.citebar button:hover{text-decoration:underline}.citebar .warn{color:var(--amber);font-weight:500}
.cites{border-top:1px solid var(--line2);padding-top:14px;margin-top:22px!important;font:13px/1.55 var(--sans)}.cites h4{margin:0 0 8px;font-size:13.5px}
.cites ol{list-style:none;margin:0;padding:0;display:grid;gap:2px}.cites li{display:flex;align-items:center;gap:8px;margin:0;min-width:0}
.cites li>button:last-child{flex:1;min-width:0;display:flex;align-items:center;gap:7px;min-height:32px;padding:3px 8px;border-radius:8px;text-align:left}.cites li>button:last-child:hover{background:var(--gray-soft)}
.cites .cn{vertical-align:0;margin:0;flex:none}.cites li svg,.cites li .fmk{flex:none}.cites b{font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.cites small{flex:1 1 0;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--muted)}.cites em{flex:none;font-style:normal;font-size:12px;color:var(--amber)}
.cpath{display:inline-flex;align-items:center;gap:4px;max-width:100%;padding:0 6px;border-radius:6px;background:var(--gray-soft);font:inherit;font-size:.93em;color:var(--fg);vertical-align:bottom;cursor:pointer}.cpath:hover{background:var(--line)}.cpath span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.citew .src{display:grid;gap:8px}.citew .src+.src{border-top:1px solid var(--line2);padding-top:14px}.citew .src>b{display:flex;align-items:center;gap:8px;font-weight:600;font-size:14.5px}
.citew blockquote{white-space:pre-wrap}.citew blockquote.code{font:12.5px/1.6 ui-monospace,Menlo,monospace}.citew .st{font-size:12.5px;color:var(--muted);display:flex;gap:6px;align-items:center}.citew .st svg{color:var(--ok)}.citew .st.bad{color:var(--amber)}.citew .st.bad svg{color:var(--amber)}
.citew .do{display:flex;flex-wrap:wrap;gap:8px}
@media (pointer:coarse){.cn{min-width:24px;height:24px}.cites li>button:last-child{min-height:42px}.cn::after{content:"";position:absolute;inset:-8px}}
`;
const NOTE = /\[\^([^\]\n]{1,200})\]/g, FORM = /^(推论[:：]\s*)?(s[1-9]\d{0,8}(?:\s*[,，]\s*s[1-9]\d{0,8})*)$/;
const PATH = /^(?:\/(?:[^/\0\n]+\/)+[^/\0\n]*|[A-Za-z]:\\(?:[^\\\0\n]+\\)*[^\\\0\n]+)$/;

export function mountCites({ API, LIVE, esc, ic, toast, fileMark, node, scopeOf, chipIcon, kindName, openRef, openPaper, movable, places, raw }) {
  const sheet = new CSSStyleSheet();
  sheet.replaceSync(CSS);
  document.adoptedStyleSheets.push(sheet);
  const base = path => path.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || path;
  const docOf = el => el.closest('.kbmd,.refmd');

  /* ---- what a mark stands for ---- */
  const known = new Map(), asked = new Map(); let timer = null;
  const FRESH = 60000, key = (scope, n) => scope + '\n' + n;
  function lookup(scope, n) {
    const hit = known.get(key(scope, n));
    if (!hit || Date.now() - hit.at > FRESH) { if (!asked.has(scope)) asked.set(scope, new Set()); asked.get(scope).add(n); timer ??= setTimeout(ask, 20) }
    return hit;
  }
  async function ask() {
    timer = null;
    const lists = [...asked]; asked.clear();
    await Promise.all(lists.map(async ([scope, set]) => {
      const all = [...set];
      for (let i = 0; i < all.length; i += 100) {
        const part = all.slice(i, i + 100);
        try {
          const rows = new Map((await API.post('/v1/research/refs/citations', { scope, numbers: part })).map(r => [r.number, r]));
          for (const n of part) known.set(key(scope, n), { row: rows.get(n) || null, at: Date.now() });
        } catch { for (const n of part) if (!known.has(key(scope, n))) known.set(key(scope, n), { row: null, at: Date.now() - FRESH + 15000 }) }
      }
    }));
    document.querySelectorAll(places).forEach(scan);
  }
  const bad = r => r.state !== 'checked';
  const WHY = { changed: '原文已变', gone: '来源已删除' };
  const source = r => r.path ? (r.device_id || r.device_name) + '\n' + r.path : r.ref.split('#')[0];
  const title = r => r.path ? base(r.path) : r.object ? (['paper', 'run', 'report', 'board'].includes(r.object.kind) ? '' : r.object.ref + ' ') + r.object.title : r.ref.replace(/:.*/, '') === 'paper' ? '论文' : r.ref;
  const icon = (r, big) => r.path ? big ? fileMark(base(r.path)) : ic('file', 13) : r.object ? chipIcon(r.object.kind) : ic('link', 13);
  const spot = at => { const m = /^s-?([\d.-]*\d)[.-]p(\d+)$/.exec(at || ''); return m ? ` · 第 ${m[1].replace(/-/g, '.')} 节第 ${m[2]} 段` : '' };
  const only = r => r.path && r.device_id && !r.kept;
  const where = r => r.path ? `${r.kept ? '已存原件' : r.device_name}${r.line ? ` · 第 ${r.line} 行` : ''}` : r.object ? kindName(r.object.kind) + spot(r.ref.split('#')[1]) : '';

  /* ---- in the text ---- */
  function scan(root) {
    const texts = [], walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walk.nextNode()) { const n = walk.currentNode; if (n.data.includes('[^') && n.parentElement.closest(places) && !n.parentElement.closest(raw + ',.cites')) texts.push(n) }
    const docs = new Set(root.matches?.('.kbmd,.refmd') ? [root] : root.querySelectorAll('.kbmd,.refmd'));
    for (const n of texts) {
      const scope = scopeOf(n.parentElement);
      if (!scope) continue;
      const parts = []; let at = 0;
      for (const m of n.data.matchAll(NOTE)) {
        const form = FORM.exec(m[1].trim());
        if (!form) continue;
        const numbers = [...form[2].matchAll(/\d+/g)].map(x => +x[0]), hits = numbers.map(x => lookup(scope, x));
        if (hits.some(h => !h?.row)) continue;
        const one = node(`<button type="button" class="cn${form[1] ? ' inf' : ''}${hits.some(h => bad(h.row)) ? ' bad' : ''}" data-cs="${numbers}" data-ref-scope="${esc(scope)}">${form[1] ? '推论' : numbers.join(',')}</button>`);
        parts.push(n.data.slice(at, m.index), one); at = m.index + m[0].length;
      }
      if (!parts.length) continue;
      const doc = docOf(n.parentElement);
      n.replaceWith(...parts, n.data.slice(at));
      if (doc) docs.add(doc);
    }
    docs.forEach(finish);
  }
  // Numbers follow the order in the text, one for each source however many of its sentences are quoted.
  function finish(doc) {
    const marks = [...doc.querySelectorAll('.cn[data-cs]')].filter(b => !b.closest('.cites')), files = new Map(), order = new Map();
    for (const b of marks) for (const n of b.dataset.cs.split(',')) {
      const r = known.get(key(b.dataset.refScope, n)).row, id = source(r);
      if (!order.has(id)) order.set(id, { rows: new Map(), first: b });
      order.get(id).rows.set(r.number, r);
      if (r.path && r.device_id) files.set(r.path, r.device_id);
    }
    const list = [...order.values()], no = new Map([...order.keys()].map((id, i) => [id, i + 1]));
    for (const b of marks) {
      const rows = b.dataset.cs.split(',').map(n => known.get(key(b.dataset.refScope, n)).row), nos = [...new Set(rows.map(r => no.get(source(r))))];
      if (!b.classList.contains('inf')) b.textContent = nos.join(',');
      b.setAttribute('aria-label', `${b.classList.contains('inf') ? '推论，依据' : '来源'} ${nos.join('、')}：${rows.map(title).join('、')}${rows.some(bad) ? '，没对上' : ''}`);
    }
    paths(doc, files);
    const sign = marks.map(b => b.dataset.cs + b.className).join('|') + list.map(s => [...s.rows.values()].map(r => +!!r.kept).join('')).join();
    if (doc.citeSign === sign && (!marks.length || doc.querySelector(':scope>.cites'))) return;
    doc.citeSign = sign;
    doc.querySelectorAll(':scope>.cites,:scope>.citebar').forEach(x => x.remove());
    if (!marks.length) return;
    const wrong = marks.filter(b => b.classList.contains('bad')), off = list.filter(s => [...s.rows.values()].some(bad)).length;
    const lone = list.flatMap(s => [...s.rows.values()]).filter(only);
    const bare = [...doc.querySelectorAll('p,li')].filter(p => !p.closest('.cites') && !p.querySelector('p,li') && p.textContent.trim().length > 24 && !p.querySelector('.cn,[data-ref],a')).length;
    const bar = node(`<div class="citebar"><button type="button" data-cb="list">${list.length} 个来源</button>${wrong.length ? `<button type="button" class="warn" data-cb="bad">${off} 个没对上，逐个看</button>` : '<span>引用的原句都在</span>'}${lone.length ? `<button type="button" data-cb="keep" title="设备坏了或文件删了就只剩引用的那一句">${new Set(lone.map(source)).size} 个文件只在设备上，存一份</button>` : ''}${bare ? `<span>${bare} 段没有标出处</span>` : ''}</div>`);
    const tail = node(`<section class="cites" aria-label="来源"><h4>来源</h4><ol>${list.map((s, i) => {
      const rows = [...s.rows.values()], r = rows[0], w = rows.find(bad);
      return `<li><button type="button" class="cn" data-cb="back" data-i="${i}" title="回到正文" aria-label="回到正文里的来源 ${i + 1}">${i + 1}</button><button type="button" data-cs="${rows.map(x => x.number)}" data-ref-scope="${esc(s.first.dataset.refScope)}">${icon(r)}<b>${esc(title(r))}</b><small>${esc(rows.length > 1 ? (r.path ? (r.kept ? '已存原件' : r.device_name) + ' · ' : '') + `引用了 ${rows.length} 处` : where(r))}</small>${w ? `<em>${WHY[w.state]}</em>` : ''}</button></li>`;
    }).join('')}</ol></section>`);
    const go = b => { b.scrollIntoView({ block: 'center', behavior: 'smooth' }); b.classList.add('at'); setTimeout(() => b.classList.remove('at'), 1800); b.focus({ preventScroll: true }) };
    let turn = 0;
    const act = e => {
      const b = e.target.closest('[data-cb]');
      if (!b) return;
      e.preventDefault(); e.stopPropagation();
      if (b.dataset.cb === 'list') tail.scrollIntoView({ block: 'start', behavior: 'smooth' });
      if (b.dataset.cb === 'bad') go(wrong[turn++ % wrong.length]);
      if (b.dataset.cb === 'keep') void keep(b, list[0].first.dataset.refScope, lone.map(r => r.number));
      if (b.dataset.cb === 'back') go(list[+b.dataset.i].first);
    };
    bar.addEventListener('click', act); tail.addEventListener('click', act);
    doc.prepend(bar); doc.append(tail);
  }
  // Citations from before the server kept whole files (0019 §7).
  async function keep(b, scope, numbers) {
    b.disabled = true; b.textContent = '正在从设备读取…';
    const sum = { kept: 0, changed: 0, failed: 0 };
    try {
      for (let i = 0; i < numbers.length; i += 100) {
        const done = await API.post('/v1/research/refs/citations/keep', { scope, numbers: numbers.slice(i, i + 100) });
        for (const k in sum) sum[k] += done[k].length;
      }
      toast([sum.kept && `已存下 ${sum.kept} 处引用的原件`, sum.changed && `${sum.changed} 处的文件已经改过，找不到原句，只留着那一句`, sum.failed && `${sum.failed} 处没有读到，设备上线后再试`].filter(Boolean).join('；') || '都已经存好了');
    } catch { toast('没有存成功，请重试') }
    for (const n of numbers) known.delete(key(scope, n));
    for (const n of numbers) lookup(scope, n);
    b.disabled = false; b.textContent = '再试一次';
  }
  // A full path is long and says little: the name with its icon, and the rest on pointing.
  function paths(doc, files) {
    for (const c of doc.querySelectorAll('code')) {
      const path = c.textContent.trim();
      if (c.closest('pre,a,button') || !PATH.test(path)) continue;
      const folder = /[\\/]$/.test(path), device = files.get(path) || doc.closest('[data-device]')?.dataset.device || '', name = LIVE.devices?.find?.(d => d.id === device)?.name;
      c.replaceWith(node(`<button type="button" class="cpath" data-cp="${esc(path)}" data-device="${esc(device)}" ${folder ? 'data-folder' : ''} title="${esc((name ? name + '：' : '') + path)}">${folder ? ic('folder', 13) : ic('file', 13)}<span>${esc(base(path))}</span></button>`));
    }
  }

  /* ---- the card ---- */
  let win = null, pop = null, wait = null;
  const unpop = () => { clearTimeout(wait); pop?.remove(); pop = null };
  const rowsOf = b => b.dataset.cs.split(',').map(n => known.get(key(b.dataset.refScope, n))?.row).filter(Boolean);
  const time = at => new Date(at).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  const state = r => `<div class="st${bad(r) ? ' bad' : ''}">${ic(bad(r) ? 'x' : 'check2', 14)}<span>${r.state === 'changed' ? '来源改过了，现在找不到这句' : r.state === 'gone' ? r.path ? '这台设备已经移除，打不开原文件' : '来源已经删除' : r.path ? `${time(r.checked_at)} 引用时核对过，原文有这句${r.kept ? '。整份文件已存在服务器，设备不在也能看' : '。整份文件还只在设备上'}` : '原文有这句'}</span></div>`;
  const words = r => `<blockquote class="${r.path ? 'code' : ''}">${esc(r.quote)}</blockquote>`;
  function near(el, b) {
    (b.closest('dialog[open]') || document.body).append(el);
    const r = b.getBoundingClientRect(), under = r.bottom + 6 + el.offsetHeight < innerHeight;
    return [Math.max(8, Math.min(r.left, innerWidth - el.offsetWidth - 8)), Math.max(8, under ? r.bottom + 6 : r.top - el.offsetHeight - 6)];
  }
  document.addEventListener('pointerover', e => {
    const b = e.pointerType === 'mouse' && e.target.closest?.('.cn[data-cs]');
    if (!b) return;
    unpop();
    wait = setTimeout(() => {
      const rows = b.isConnected ? rowsOf(b) : [];
      if (!rows.length) return;
      pop = node(`<div class="refpop citew" role="tooltip">${b.classList.contains('inf') ? '<small>推论，依据下面的来源</small>' : ''}${rows.slice(0, 3).map(r => `<div class="src"><b>${icon(r)}${esc(title(r))}</b><small>${esc(where(r))}</small>${words(r)}${bad(r) ? state(r) : ''}</div>`).join('')}${rows.length > 3 ? `<small>还有 ${rows.length - 3} 条，点开看</small>` : ''}</div>`);
      const [x, y] = near(pop, b);
      pop.style.left = x + 'px'; pop.style.top = y + 'px';
    }, 200);
  });
  document.addEventListener('pointerout', e => { if (e.target.closest?.('.cn')) unpop() });
  addEventListener('scroll', unpop, true);
  function close() { const had = win?.el.contains(document.activeElement), from = win?.from; win?.el.remove(); win = null; if (had && from?.isConnected) from.focus({ preventScroll: true }) }
  async function copy(scope, r) {
    try {
      const c = await API.post('/v1/research/refs/citations/copy', { scope, number: r.number });
      // The window shows the first megabyte; the quote may stand further on.
      const at = c.text.length > 3e5 ? c.text.indexOf(c.quote) : 0, from = at > 1e5 ? c.text.lastIndexOf('\n', at - 1e5) + 1 : 0, text = from ? c.text.slice(from, from + 3e5) : c.text;
      if (from) toast('文件很长，从引用的地方附近开始显示');
      LIVE.showFile({ row: { path: r.device_name + '：' + r.path, size: new Blob([text]).size, updated_at: c.checked_at }, name: c.name, text, find: c.quote });
    } catch { toast('原件没有打开，请重试') }
  }
  async function card(b) {
    const rows = rowsOf(b), scope = b.dataset.refScope, inf = b.classList.contains('inf');
    if (!rows.length) return;
    close();
    const el = node(`<section class="refw citew" role="dialog" tabindex="-1" data-ref-scope="${esc(scope)}" aria-label="来源"><div class="refwh" tabindex="0" title="按住拖动"><b>${inf ? '推论的依据' : b.closest('.cites') && rows.length > 1 ? `引用了 ${rows.length} 处` : '来源'}</b><button type="button" class="iconbtn sm" data-cw="close" aria-label="关闭">${ic('x', 15)}</button></div><div class="refwb">${rows.map((r, i) => `<div class="src"><b>${icon(r, true)}<span>${esc(title(r))}</span></b><div class="refm" ${r.path ? `title="${esc(r.path)}"` : ''}>${esc(where(r))}</div>${r.path ? `<div class="refm">${esc(r.device_name + '：' + r.path)}</div>` : ''}${words(r)}${state(r)}<div class="do">${r.state === 'gone' ? '' : `<button type="button" class="btn sm2${i ? '' : ' primary'}" data-cw="open" data-i="${i}">打开原文</button>`}${r.kept && r.device_id ? `<button type="button" class="btn sm2" data-cw="live" data-i="${i}">设备上现在的文件</button>` : ''}<button type="button" class="btn sm2" data-cw="copy" data-i="${i}">复制原句</button></div></div>`).join('')}</div></section>`);
    win = { el, from: b };
    el.style.zIndex = 300;
    const [x, y] = near(el, b), put = (await movable())(el, '.refwh', () => {});
    if (win?.el !== el) return;
    put(x, y); el.focus({ preventScroll: true });
    el.addEventListener('click', e => {
      const hit = e.target.closest('[data-cw]'), r = hit && rows[+hit.dataset.i];
      if (!hit) return;
      if (hit.dataset.cw === 'close') return close();
      if (hit.dataset.cw === 'copy') return void navigator.clipboard.writeText(r.quote).then(() => toast('已复制原句'), () => toast('没有复制成功'));
      const at = b.isConnected ? b : document.body;
      close();
      if (r.path && r.kept && hit.dataset.cw === 'open') return void copy(scope, r);
      if (r.path) return void LIVE.review('open', { device: r.device_id, path: r.path, find: { quote: r.quote, line: r.line } });
      const [ref, anchor] = r.ref.split('#');
      if (r.object.kind === 'paper') { b.closest('dialog[open]')?.close(); return void openPaper(r.object.id, anchor) }
      void openRef(scope, ref, r.object.kind, r.object.id, at);
    });
  }
  addEventListener('click', e => {
    const b = e.target.closest?.('[data-cs],.cpath');
    if (!b) return;
    e.preventDefault(); e.stopPropagation(); unpop();
    if (b.dataset.cs) return void card(b);
    const { cp: path, device } = b.dataset;
    if (!device) return void navigator.clipboard.writeText(path).then(() => toast('不知道在哪台设备上，已复制完整路径'), () => toast(path));
    if ('folder' in b.dataset) void LIVE.files(device, path); else void LIVE.review('open', { device, path });
  }, true);
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && win?.el.contains(document.activeElement)) { e.preventDefault(); e.stopPropagation(); close() } }, true);
  return { scan, clear: () => known.clear() };
}
