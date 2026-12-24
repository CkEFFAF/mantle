/* One file in a window (0015 §8): look at it, see what a bot changed, select a part of it, then
 * comment, edit it here or ask the bot to. Works for text, Word, Excel, PowerPoint, PDF and pictures. */
export function mountReview({ LIVE, S, BOT, API, esc, ic, fileMark, uiState, toast, convId, WS }) {
  let box = null, at = null, turn = 0, back = null;
  const $ = selector => box?.querySelector(selector);
  const points = text => [...text].length;
  const pct = n => Math.round(n * 100) + '%';
  const letters = n => { let out = ''; for (; n > 0; n = Math.floor((n - 1) / 26)) out = String.fromCharCode(65 + (n - 1) % 26) + out; return out };
  const counts = i => i.added === undefined ? '' : `<em class="frn">${[i.added && `<b>+${i.added}</b>`, i.removed && `<s>−${i.removed}</s>`].filter(Boolean).join(" ")}</em>`;
  const viewer = fileViewer({ API, esc, ic, fileMark, uiState }, {
    view: () => $('.fpview'), device: () => at.device, tools, painted, pdf: pages,
  });

  // Opening -----------------------------------------------------------------------------------
  /* { device, path, items?: a bot's changed files, bot?: its id, tab? } */
  async function open(want) {
    if (!box) {
      back = document.activeElement;
      box = Object.assign(document.createElement('div'), { className: 'lmodal frw' });
      box.innerHTML = `<div class="frbox fp" tabindex="-1" role="dialog" aria-modal="true" aria-label="文件"><section class="fpview" aria-label="文件内容"></section>
        <aside class="frside"><div class="frtabs" role="tablist"></div><div class="frlist scroll"></div></aside></div><form class="frpop" hidden></form>`;
      document.body.append(box); listen();
    }
    const now = ++turn;
    at = { items: [], ...want, rows: null, sel: null, stat: null, name: '', problem: '' };
    at.change = at.items.find(i => i.path === at.path && i.device_id === at.device) || null;
    at.tab = want.tab || (at.change?.diff ? 'diff' : 'notes');
    shut(); side();
    void API.get('/v1/devices').then(r => { if (now === turn) { at.name = r.items?.find(d => d.id === at.device)?.name || ''; side() } }, () => {});
    let stat = null;
    try { stat = await API.get(filesApi(at.device) + '/stat?' + new URLSearchParams({ path: at.path, hash: 'true' })) }
    catch (e) { if (now === turn && box) at.problem = e?.status === 404 && at.change?.op === 'delete' ? '文件已经删除' : fileProblem(e) }
    if (now !== turn || !box) return;
    at.stat = stat;
    if (!stat) {
      viewer.leave();
      $('.fpview').hidden = false;
      $('.fpview').innerHTML = `<header>${fileMark(base(at.path))}<div class="fpn"><b title="${esc(at.path)}">${esc(base(at.path))}</b></div><button type="button" class="iconbtn sm" data-fp="close" aria-label="关闭">${ic('x', 15)}</button></header><div class="fpbody">${uiState(at.problem === '文件已经删除' ? 'empty' : 'error', at.problem, { icon: 'file' })}</div>`;
      at.rows = []; return side();
    }
    await Promise.all([viewer.open({ path: at.path, size: stat.size, mtime: stat.mtime, ...(at.find ? { mode: 'source' } : {}) }), notes(now)]);
    if (now === turn && box && at.find) cited();
  }
  function close() {
    const field = $('.fredit');
    if (field && field.value !== field.defaultValue && !confirm('修改还没有保存，要放弃吗？')) return;
    turn++; viewer.leave(); box.remove(); box = null; at = null;
    globalThis.CSS?.highlights?.delete('fr-note'); globalThis.CSS?.highlights?.delete('fr-now');
    back?.focus?.();
  }
  async function notes(now = turn) {
    try {
      const rows = [], query = { target: 'device:' + at.device, path: at.path, limit: '50' };
      for (let cursor = null, n = 0; n < 6; n++) {
        const page = await API.get('/v1/comments?' + new URLSearchParams({ ...query, ...(cursor ? { cursor } : {}) }));
        if (now !== turn) return;
        rows.push(...page.items); at.revision = page.revision; cursor = page.next_cursor;
        if (!cursor) break;
      }
      at.rows = rows.sort((a, b) => a.created_at.localeCompare(b.created_at)); at.problem = '';
    } catch (e) { if (now !== turn) return; at.rows ??= []; at.problem = '批注没有读取出来：' + fileProblem(e) }
    side(); marks();
  }

  // The file ----------------------------------------------------------------------------------
  const editable = f => f.kind === 'text' && f.enc === 'utf-8' && !f.cut && typeof f.text === 'string';
  function tools(f) {
    return `${f.kind === 'text' ? `<button type="button" class="btn sm2" data-fr="edit" hidden>${ic('pen', 14)} 编辑</button>` : ''}${
      f.kind === 'pdf' ? `<button type="button" class="btn sm2" data-fr="box" aria-pressed="false" title="拖动框出图表或公式">框选</button>` : ''}<button type="button" class="iconbtn sm" data-fr="folder" aria-label="在文件面板打开" title="在文件面板打开">${ic('folder', 15)}</button>`;
  }
  function painted(f, body) {
    const edit = $('[data-fr=edit]'); if (edit) edit.hidden = !editable(f);
    if (f.kind === 'image') {
      const img = body.querySelector('img'); if (!img) return;
      img.removeAttribute('data-fp-zoom'); img.draggable = false;
      const frame = Object.assign(document.createElement('span'), { className: 'frpage frimg' });
      img.replaceWith(frame); frame.append(img);
    }
    marks();
  }
  /* PDF pages with their words, so that both can be selected. The browser's own viewer hides them. */
  async function pages(f, body, alive) {
    let task = null;
    try {
      body.innerHTML = uiState('loading', '正在读取 PDF…', { lines: 6 });
      const folder = '/studio/pdfjs-__PDFJS__/', lib = await import(folder + 'pdf.js');
      lib.GlobalWorkerOptions.workerSrc = folder + 'pdf.worker.js';
      task = lib.getDocument({ url: fileAddress(at.device, f.path, true), cMapUrl: folder + 'cmaps/', standardFontDataUrl: folder + 'standard_fonts/', disableAutoFetch: true });
      const doc = await task.promise, first = (await doc.getPage(1)).getViewport({ scale: 1 });
      if (!alive()) { void task.destroy(); return true }
      body.innerHTML = `<div class="frpdf">${Array.from({ length: doc.numPages }, (_, i) => `<div class="frpage" data-page="${i + 1}" style="aspect-ratio:${first.width}/${first.height}"></div>`).join('')}</div>`;
      const draw = async slot => {
        const page = await doc.getPage(+slot.dataset.page), size = page.getViewport({ scale: 1 });
        slot.style.aspectRatio = size.width + '/' + size.height;
        const scale = slot.clientWidth / size.width, viewport = page.getViewport({ scale }), sharp = Math.min(devicePixelRatio || 1, 2);
        const canvas = Object.assign(document.createElement('canvas'), { width: viewport.width * sharp, height: viewport.height * sharp });
        const words = Object.assign(document.createElement('div'), { className: 'textLayer' });
        slot.style.setProperty('--total-scale-factor', scale); slot.style.setProperty('--scale-factor', scale);
        slot.prepend(canvas, words);
        await page.render({ canvas, viewport, transform: sharp === 1 ? null : [sharp, 0, 0, sharp, 0, 0] }).promise;
        await new lib.TextLayer({ textContentSource: page.streamTextContent(), container: words, viewport }).render();
      };
      const watch = new IntersectionObserver(seen => {
        if (!alive()) { watch.disconnect(); return void task.destroy() }
        for (const e of seen) if (e.isIntersecting) { watch.unobserve(e.target); void draw(e.target).catch(() => {}) }
      }, { root: body, rootMargin: '600px' });
      body.querySelectorAll('.frpage').forEach(slot => watch.observe(slot));
      painted(f, body);
      return true;
    } catch { void task?.destroy(); return !alive() }
  }

  // Finding words in what is drawn, and in the source behind it --------------------------------
  function strings(root) {
    const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, n => n.parentElement.closest('.fpln,.frmark,.fpslide>small') ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT), list = [];
    let text = '';
    while (walk.nextNode()) { list.push([text.length, walk.currentNode]); text += walk.currentNode.data }
    return { text, list };
  }
  function rangeOf({ list }, start, end) {
    const spot = i => { let n = list.length - 1; while (n > 0 && list[n][0] > i) n--; return [list[n][1], Math.min(i - list[n][0], list[n][1].length)] };
    if (!list.length) return null;
    const range = document.createRange();
    range.setStart(...spot(start)); const [node, offset] = spot(end - 1); range.setEnd(node, Math.min(offset + 1, node.length));
    return range;
  }
  // Spaces and Markdown signs do not count: a rendered paragraph is found in its source.
  function squeeze(text, signs) {
    let out = ''; const map = [], skip = signs ? /[\s*_`#>~|\\-]/ : /\s/;
    for (let i = 0; i < text.length; i++) if (!skip.test(text[i])) { out += text[i]; map.push(i) }
    return { out, map };
  }
  function locate(text, quote, nth = 0, signs = false) {
    const a = squeeze(text, signs), b = squeeze(quote, signs).out;
    let i = -1; do i = b ? a.out.indexOf(b, i + 1) : -1; while (i >= 0 && nth-- > 0);
    return i < 0 ? null : [a.map[i], a.map[i + b.length - 1] + 1, a.out.indexOf(b, i + 1) >= 0];
  }
  const lineOf = (text, i) => text.slice(0, i).split('\n').length;
  const shownCode = () => $('.fpbody .fpcode code');
  // The page shows \n for \r\n; the file and the server count both characters.
  const clean = text => text.replace(/\r\n?/g, '\n');
  function rawIndex(text, i) {
    if (!text.includes('\r')) return i;
    let n = 0; for (let k = 0; k < text.length; k++) { if (n === i) return k; if (!(text[k] === '\r' && text[k + 1] === '\n')) n++ }
    return text.length;
  }

  // Selecting ---------------------------------------------------------------------------------
  function textAnchor(f, start, end) {
    const a = rawIndex(f.text, start), b = rawIndex(f.text, end), quote = f.text.slice(a, b), flat = clean(f.text);
    const from = lineOf(flat, start), to = lineOf(flat, Math.max(start, end - 1)), label = from === to ? `第 ${from} 行` : `第 ${from}–${to} 行`;
    if (f.ext === 'csv' || f.ext === 'tsv') return { label, quote, anchor: { kind: 'cells', sheet: f.name.slice(0, 255), row: from, column: 1, end_row: to, end_column: 100 } };
    if (f.ext === 'ipynb') return { label, quote, anchor: null };
    return { label, quote, raw: [a, b], anchor: { kind: 'text', quote: [...quote].slice(0, 2000).join(''), start: points(f.text.slice(0, a)) } };
  }
  function chosen() {
    const s = getSelection(), body = $('.fpbody'), f = viewer.file;
    if (!s.rangeCount || s.isCollapsed || !body || !f || f.kind === 'image') return null;
    const range = s.getRangeAt(0);
    if (!body.contains(range.commonAncestorContainer)) return null;
    const quote = s.toString().trim(), rect = [...range.getClientRects()].filter(r => r.width).at(-1);
    if (!quote || !rect) return null;
    const page = (range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentElement).closest('.frpage');
    if (f.kind === 'pdf') {
      if (!page) return null;
      const p = page.getBoundingClientRect(), rects = [...range.getClientRects()].filter(r => r.width > 1 && r.top < p.bottom && r.bottom > p.top);
      const box = area(p, Math.min(...rects.map(r => r.left)), Math.min(...rects.map(r => r.top)), Math.max(...rects.map(r => r.right)), Math.max(...rects.map(r => r.bottom)));
      return box && { label: `第 ${page.dataset.page} 页`, quote, rect, anchor: { kind: 'pdf', page: +page.dataset.page, ...box } };
    }
    const code = shownCode();
    if (code && f.kind === 'text' && code.contains(range.startContainer) && (f.mode === 'source' || !RICH.has(f.ext) || f.ext === 'json')) {
      const before = document.createRange(); before.setStart(code, 0); before.setEnd(range.startContainer, range.startOffset);
      const inside = document.createRange(); inside.setStart(range.startContainer, range.startOffset);
      if (code.contains(range.endContainer)) inside.setEnd(range.endContainer, range.endOffset); else inside.setEnd(code, code.childNodes.length);
      const start = before.toString().length;
      return { ...textAnchor(f, start, start + inside.toString().length), rect };
    }
    if (f.kind === 'text' && f.ext !== 'ipynb') {
      // Rendered Markdown and JSON: point at the same words in the source.
      const spot = locate(clean(f.text), quote, 0, true);
      return spot ? { ...textAnchor(f, spot[0], spot[1]), rect } : { label: '', quote, rect, anchor: null, hint: '这段在源代码里分散着，要批注请切到「源代码」再选。' };
    }
    if (f.mode === 'source') return { label: 'XML 源代码', quote, rect, anchor: null };
    const text = strings(body), lead = document.createRange(); lead.setStart(body, 0); lead.setEnd(range.startContainer, range.startOffset);
    const slide = (range.startContainer.parentElement || body).closest('.fpslide'), number = slide && [...body.querySelectorAll('.fpslide')].indexOf(slide) + 1;
    const start = squeeze(lead.toString()).out.length; let nth = 0;
    const all = squeeze(text.text).out, word = squeeze(quote).out; for (let i = all.indexOf(word); i >= 0 && i < start - 8 * (number || 0); i = all.indexOf(word, i + 1)) nth++;
    return { label: number ? `第 ${number} 张幻灯片` : '', quote, rect, anchor: { kind: 'excerpt', quote: [...quote].slice(0, 2000).join(''), nth, ...(number ? { slide: number } : {}) } };
  }
  function area(frame, x1, y1, x2, y2) {
    const clamp = n => Math.min(1, Math.max(0, n)), round = n => Math.round(n * 1e5) / 1e5;
    const x = clamp((Math.min(x1, x2) - frame.left) / frame.width), y = clamp((Math.min(y1, y2) - frame.top) / frame.height);
    const width = clamp((Math.max(x1, x2) - frame.left) / frame.width) - x, height = clamp((Math.max(y1, y2) - frame.top) / frame.height) - y;
    return width * frame.width > 4 && height * frame.height > 4 ? { x: Math.min(round(x), .99999), y: Math.min(round(y), .99999), width: round(width), height: round(height) } : null;
  }
  // Cells know their column unless a merged neighbour hides some before them.
  const spot = td => ({ row: td.parentElement.rowIndex + 1 - (viewer.file.kind === 'office' ? 1 : 0), column: +td.dataset.x || td.cellIndex });
  function cellBox(a, b) {
    const p = spot(a), q = spot(b), box = { row: Math.min(p.row, q.row), column: Math.min(p.column, q.column), end_row: Math.max(p.row + a.rowSpan, q.row + b.rowSpan) - 1, end_column: Math.max(p.column + a.colSpan, q.column + b.colSpan) - 1 };
    return box;
  }
  const inBox = (td, b) => { const p = spot(td); return p.row >= b.row && p.row <= b.end_row && p.column >= b.column && p.column <= b.end_column };
  const cellName = b => letters(b.column) + b.row + (b.row === b.end_row && b.column === b.end_column ? '' : ':' + letters(b.end_column) + b.end_row);
  const sheetName = grid => { const pane = grid.closest('[data-sheet]'); return pane ? $(`[data-fp-sheet="${pane.dataset.sheet}"]`).textContent : viewer.file.name.slice(0, 255) };
  // Where a rectangle is, for someone who opens the file elsewhere.
  function region(a, page) {
    const img = page ? null : $('.frimg img');
    const pixels = img?.naturalWidth ? `，像素 x ${Math.round(a.x * img.naturalWidth)} y ${Math.round(a.y * img.naturalHeight)}，${Math.round(a.width * img.naturalWidth)}×${Math.round(a.height * img.naturalHeight)}` : '';
    return `${page ? `第 ${page} 页的` : '图片的'}一块区域（左 ${pct(a.x)} 上 ${pct(a.y)}，宽 ${pct(a.width)} 高 ${pct(a.height)}${pixels}）`;
  }
  let drag = null;
  function down(e) {
    if (e.button || e.target.closest('.frmark')) return;
    const f = viewer.file, frame = e.target.closest('.frpage'), td = e.target.closest('.fpgrid td, .fpgrid thead th:not(:first-child)');
    if (frame && (f.kind === 'image' || box.classList.contains('boxing'))) {
      e.preventDefault(); shut();
      const mark = Object.assign(document.createElement('i'), { className: 'frdraw' });
      frame.append(mark); drag = { frame, mark, x: e.clientX, y: e.clientY };
    } else if (td && !(f.kind === 'office' && td.tagName === 'TH')) {
      e.preventDefault(); shut(); drag = { grid: td.closest('.fpgrid'), from: td, to: td }; shade();
    }
    if (drag) $('.fpbody').setPointerCapture?.(e.pointerId);
  }
  function shade(b = cellBox(drag.from, drag.to), grid = drag.grid) { grid.querySelectorAll('td,thead th:not(:first-child)').forEach(td => td.classList.toggle('frsel', !(viewer.file.kind === 'office' && td.tagName === 'TH') && inBox(td, b))) }
  function move(e) {
    if (!drag) return;
    if (drag.frame) {
      const p = drag.frame.getBoundingClientRect(); drag.area = area(p, drag.x, drag.y, e.clientX, e.clientY);
      if (drag.area) Object.assign(drag.mark.style, { left: drag.area.x * 100 + '%', top: drag.area.y * 100 + '%', width: drag.area.width * 100 + '%', height: drag.area.height * 100 + '%' });
    } else {
      const td = document.elementFromPoint(e.clientX, e.clientY)?.closest('td,th');
      if (td && td !== drag.to && drag.grid.contains(td) && td.cellIndex && (viewer.file.kind !== 'office' || td.tagName === 'TD')) { drag.to = td; shade() }
    }
  }
  function up(e) {
    if (!drag) return void setTimeout(() => { const sel = box && chosen(); if (sel) ask(sel) });
    const d = drag; drag = null;
    if (d.frame) {
      if (!d.area) return d.mark.remove();
      const page = d.frame.dataset.page, a = d.area;
      return ask({ label: region(a, page), short: page ? `第 ${page} 页的选区` : '图片选区', quote: '', rect: d.mark.getBoundingClientRect(), anchor: { kind: page ? 'pdf' : 'image', ...(page ? { page: +page } : {}), ...a } });
    }
    const b = cellBox(d.from, d.to), rows = new Map();
    for (const td of d.grid.querySelectorAll('.frsel')) { const r = spot(td).row; rows.set(r, [...(rows.get(r) || []), td.textContent]) }
    const sheet = sheetName(d.grid), name = cellName(b);
    ask({ label: viewer.file.kind === 'office' ? `工作表「${sheet}」的 ${name}` : name + ' 单元格', quote: [...rows.values()].map(r => r.join('\t')).join('\n'), rect: d.to.getBoundingClientRect(), anchor: { kind: 'cells', sheet, ...b } });
  }

  // What to do with the selection ---------------------------------------------------------------
  const target = () => {
    const cid = S.conv[S.ws], id = at.bot || null, key = id ? LIVE.keyOf[id] : null, conv = WS[S.ws].convs.find(c => c.id === cid);
    const group = !!conv && (cid === 'g' || !!LIVE.rooms?.[cid]), named = key || (BOT[cid] ? cid : conv?.members?.[0]);
    return { group, key: named, name: BOT[named]?.n || 'Bot', bot: LIVE.bots.find(b => LIVE.keyOf[b.id] === named) };
  };
  function ask(sel) {
    at.sel = sel;
    const pop = $('.frpop'), who = target(), f = viewer.file;
    pop.innerHTML = `<b>${esc(sel.short || sel.label || '选中的内容')}</b>${sel.quote ? `<q>${esc(sel.quote.replace(/\s+/g, ' ').slice(0, 90))}</q>` : ''}${sel.hint ? `<small>${esc(sel.hint)}</small>` : ''}
      <textarea class="field" name="note" rows="2" maxlength="8000" aria-label="批注或修改要求" placeholder="写批注，或说明想怎么改"></textarea>
      <div><button type="button" class="btn sm2" data-fr="note"${sel.anchor ? '' : ' disabled'}>批注</button>${sel.raw && editable(f) ? '<button type="button" class="btn sm2" data-fr="direct">自己改</button>' : ''}<button type="button" class="btn sm2" data-fr="quote" title="把这一段放进输入框，接着写">引用</button><button class="btn primary sm2">让${esc(who.name)}改</button></div>`;
    pop.hidden = false;
    const r = sel.rect, edge = $('.frbox').getBoundingClientRect(), w = pop.offsetWidth, h = pop.offsetHeight, below = r.bottom + 8 + h < innerHeight - 8;
    pop.style.left = Math.max(edge.left + 8, Math.min(r.right - w / 2, edge.right - w - 8)) + 'px';
    pop.style.top = Math.max(8, Math.min(below ? r.bottom + 8 : r.top - h - 8, innerHeight - h - 8)) + 'px';
    keep(sel); pop.elements.note.focus({ preventScroll: true });
  }
  // Typing in the note moves the browser's selection away: keep the words marked.
  function keep(sel) {
    const range = sel.raw && shownCode() ? null : getSelection().rangeCount && getSelection().getRangeAt(0).cloneRange();
    const code = shownCode(), f = viewer.file, flat = sel.raw && code ? clean(f.text.slice(0, sel.raw[0])).length : 0;
    const drawn = sel.raw && code ? rangeOf(strings(code), flat, flat + clean(f.text.slice(...sel.raw)).length) : range;
    if (drawn && globalThis.Highlight && CSS.highlights && sel.anchor?.kind !== 'cells' && sel.anchor?.kind !== 'image') CSS.highlights.set('fr-now', new Highlight(drawn));
  }
  // Redrawing takes the focused button away; the keys still belong to this window.
  function hold() { if (box?.isConnected && !box.contains(document.activeElement)) $('.frbox').focus({ preventScroll: true }) }
  function shut() {
    const pop = $('.frpop'); if (pop) { pop.hidden = true; pop.innerHTML = '' }
    hold();
    if (at) at.sel = null;
    box?.querySelectorAll('.frdraw').forEach(x => x.remove()); box?.querySelectorAll('.frsel').forEach(x => x.classList.remove('frsel'));
    globalThis.CSS?.highlights?.delete('fr-now');
  }
  const block = (sel, note = '') => ({ type: 'file', device_id: at.device, name: at.name, path: at.path, ...(sel?.label ? { at: sel.label.slice(0, 300) } : {}), ...(sel?.quote ? { quote: [...sel.quote].slice(0, 2000).join('') } : {}), ...(note ? { note: note.slice(0, 8000) } : {}) });
  async function toBot(text, blocks) {
    const who = target(), runs = who.bot?.runtime?.device_id;
    // An agent works on one device at a time: a file elsewhere takes the work there.
    const place = runs && runs !== at.device ? [{ type: 'device', device_id: at.device, name: at.name, path: parent(at.path) }] : [];
    await LIVE.say((who.group ? '@' + who.name + ' ' : '') + text, [...blocks, ...place]);
    toast('已发给' + who.name + '，改好后会在对话里列出来');
  }
  const refused = e => toast(e?.code === 'version_conflict' || e?.status === 409 ? '文件刚被修改，已重新读取，请再选一次' : e?.offline ? '网络断开了' : e?.code === 'workspace_changed' ? '工作面成员刚变过，请再发一次' : fileProblem(e));
  async function work(button, run) {
    if (button) button.disabled = true;
    try { await run() } catch (e) { refused(e); if (e?.status === 409 && at) void open({ ...at, tab: at.tab }) }
    finally { if (button) button.disabled = false }
  }
  async function save(text, base = at.stat.content_hash) {
    const f = viewer.file, raw = f.text.includes('\r\n') ? clean(text).replaceAll('\n', '\r\n') : text;
    const data = new TextEncoder().encode((f.bom ? '\uFEFF' : '') + raw);
    const reply = await fetch(filesApi(at.device) + '/content?' + new URLSearchParams({ path: at.path, base_hash: base }), { method: 'PUT', credentials: 'same-origin', headers: { 'Content-Type': 'application/octet-stream', 'X-CSRF-Token': await API.session(), 'X-Mantle-Confirm': 'files.write' }, body: data });
    if (!reply.ok) throw Object.assign(Error('write'), { status: reply.status });
    const mode = viewer.file.mode, tab = at.tab;
    toast('已保存'); await open({ ...at, tab }); if (mode === 'source' && viewer.file && RICH.has(viewer.file.ext)) { viewer.file.mode = 'source'; await viewer.fill() }
  }
  function edit() {
    const f = viewer.file, body = $('.fpbody'), field = Object.assign(document.createElement('textarea'), { className: 'fredit', spellcheck: false });
    shut(); field.defaultValue = field.value = clean(f.text); field.setAttribute('aria-label', '编辑 ' + f.name);
    body.replaceChildren(field); field.focus(); field.setSelectionRange(0, 0);
    $('[data-fr=edit]').outerHTML = '<button type="button" class="btn sm2" data-fr="undo">取消</button><button type="button" class="btn primary sm2" data-fr="save">保存</button>';
  }

  // Beside the file: comments and changes ---------------------------------------------------------
  const roots = () => (at.rows || []).filter(r => !r.thread_root), live = () => roots().filter(r => r.status === 'open' || r.status === 'orphaned');
  const when = t => new Date(t).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  function placeOf(row) {
    const a = row.anchor;
    if (a.kind === 'cells') return a.end_column === 100 && a.column === 1 ? `第 ${a.row}–${a.end_row} 行` : (viewer.file?.kind === 'office' ? a.sheet + ' ' : '') + cellName(a);
    if (a.kind === 'pdf') return `第 ${a.page} 页`;
    if (a.kind === 'image') return '图片选区';
    if (a.kind === 'excerpt') return a.slide ? `第 ${a.slide} 张幻灯片` : '正文';
    const f = viewer.file; if (typeof f?.text !== 'string' || row.start === null) return '';
    const from = lineOf(f.text, [...f.text].slice(0, row.start).join('').length); return `第 ${from} 行`;
  }
  function side() {
    if (!box) return;
    const list = live(), n = at.rows ? list.length : '', c = at.change;
    $('.frtabs').innerHTML = [['notes', '批注' + (n ? ' ' + n : '')], ...(at.items.length ? [['diff', '改动']] : [])].map(([k, l]) => `<button type="button" role="tab" data-fr-tab="${k}" aria-selected="${at.tab === k}">${l}</button>`).join('') + `<small title="${esc(at.path)}">${ic('monitor', 13)} ${esc(at.name || '设备')}</small>`;
    $('.frlist').innerHTML = at.tab === 'diff' ? changes(c) : comments(list);
    hold();
  }
  function changes(c) {
    const others = at.items.length > 1 ? `<ul class="frfiles">${at.items.map((i, n) => `<li><button type="button" data-fr-file="${n}"${i === c ? ' aria-current="true"' : ''}>${fileMark(base(i.path))}<span>${esc(base(i.path))}</span>${counts(i)}</button></li>`).join('')}</ul>` : '';
    if (!c) return others;
    if (!c.diff) return others + `<p class="fpnote">${c.op === 'delete' ? '这个文件被删除了。' : c.op === 'create' ? '这是新文件。' : '没有逐行的改动可看：不是文本文件，或设备客户端还没有更新。'}</p>`;
    let a = 0, b = 0;
    return others + `<div class="frdiff" tabindex="0">${c.diff.split('\n').map(line => {
      const m = /^@@ -(\d+),\d+ \+(\d+)/.exec(line); if (m) { a = +m[1]; b = +m[2]; return '<hr>' }
      const k = line[0]; return `<div class="${k === '+' ? 'a' : k === '-' ? 'r' : ''}"><i>${k === '-' ? a++ : (k === '+' || a++, b++)}</i><code>${esc(line.slice(1)) || ' '}</code></div>`;
    }).join('')}</div>${c.cut ? '<p class="fpnote">改动太多，只显示了一部分。</p>' : ''}`;
  }
  const HOW = { image: '在图片上拖动框出一块，', pdf: '选中文字，或点「框选」框出图表，', office: '选中文字或拖选单元格，', text: '选中文字，' };
  function comments(list) {
    if (!at.rows) return uiState('loading', '正在读取批注…', { lines: 3 });
    const f = viewer.file, who = target(), done = roots().length - list.length;
    const one = (r, n) => {
      const say = x => `<div class="frsay"><small>${x.author_kind === 'user' ? '你' : esc(BOT[LIVE.keyOf[x.author_id]]?.n || 'Bot')} · ${when(x.created_at)}</small><p>${esc(x.body)}</p>${x.kind === 'suggestion' ? `<p class="frswap"><del>${esc(x.anchor.quote || '')}</del><ins>${esc(x.replacement)}</ins></p>${x.status === 'open' ? `<div><button type="button" class="btn sm2" data-fr="accept" data-id="${x.id}"${x.can_accept ? '' : ' disabled title="原文已经变了"'}>采纳</button><button type="button" class="btn sm2" data-fr="reject" data-id="${x.id}">不用</button></div>` : ''}` : ''}</div>`;
      return `<li data-note="${r.id}"><button type="button" class="frgo" data-fr="go" data-id="${r.id}"><i>${n + 1}</i>${esc(placeOf(r))}${r.status === 'orphaned' ? '<em>原文已变</em>' : ''}</button>${r.anchor.quote ? `<q>${esc(r.anchor.quote.replace(/\s+/g, ' ').slice(0, 80))}</q>` : ''}${say(r)}${at.rows.filter(x => x.thread_root === r.id).map(say).join('')}
        <div class="fract"><button type="button" data-fr="fix" data-id="${r.id}">让${esc(who.name)}改</button><button type="button" data-fr="resolve" data-id="${r.id}">解决</button><button type="button" data-fr="drop" data-id="${r.id}">删除</button></div></li>`;
    };
    return `${at.problem ? `<p class="fperr" role="alert">${esc(at.problem)}</p>` : ''}${list.length ? `<ol class="frnotes">${list.map(one).join('')}</ol>` : `<p class="fpnote">${!f ? '' : f.kind === 'binary' || f.kind === 'video' || f.kind === 'audio' ? '这类文件不能选中内容。' : (HOW[f.kind] || '') + `就能写批注、引用，或让${esc(who.name)}改。`}</p>`}${done ? `<p class="fpnote">已解决 ${done} 条</p>` : ''}${
      list.length > 1 ? `<button type="button" class="btn primary sm2 frall" data-fr="all">把 ${list.length} 条批注一起发给${esc(who.name)}</button>` : ''}`;
  }
  /* Numbers on pages, pictures and cells; an underline in text. */
  function marks() {
    const body = $('.fpbody'), f = viewer.file; if (!body || !f || !at.rows) return;
    body.querySelectorAll('.frmark').forEach(x => x.remove()); body.querySelectorAll('.frhit').forEach(x => x.classList.remove('frhit'));
    at.spots = new Map(); const ranges = [];
    const code = f.kind === 'text' && shownCode(), words = (code || f.kind === 'office' || f.kind === 'text') && typeof document.createTreeWalker === 'function' ? strings(code || body) : null;
    live().forEach((r, n) => {
      const a = r.anchor;
      if (a.kind === 'pdf' || a.kind === 'image') {
        const page = a.kind === 'pdf' ? body.querySelector(`.frpage[data-page="${a.page}"]`) : body.querySelector('.frimg'); if (!page) return;
        const mark = Object.assign(document.createElement('button'), { type: 'button', className: 'frmark', innerHTML: `<b>${n + 1}</b>`, title: r.body.slice(0, 200) });
        mark.dataset.fr = 'see'; mark.dataset.id = r.id;
        Object.assign(mark.style, { left: a.x * 100 + '%', top: a.y * 100 + '%', width: a.width * 100 + '%', height: a.height * 100 + '%' });
        page.append(mark); at.spots.set(r.id, mark);
      } else if (a.kind === 'cells') {
        const pane = [...body.querySelectorAll('.fpgrid')].find(g => f.kind !== 'office' || sheetName(g) === a.sheet); if (!pane) return;
        for (const td of pane.querySelectorAll('td,thead th:not(:first-child)')) if (!(f.kind === 'office' && td.tagName === 'TH') && inBox(td, a)) { td.classList.add('frhit'); if (!at.spots.has(r.id)) at.spots.set(r.id, td) }
      } else if (words) {
        let range = null;
        if (a.kind === 'text' && code && r.start !== null) {
          const all = [...f.text], from = clean(all.slice(0, r.start).join('')).length, to = clean(all.slice(0, r.end).join('')).length;
          if (to > from) range = rangeOf(words, from, to);
        } else { const hit = locate(words.text, a.quote, a.nth || 0, a.kind === 'text'); if (hit) range = rangeOf(words, hit[0], hit[1]) }
        if (range) { ranges.push(range); at.spots.set(r.id, range) }
      }
    });
    if (globalThis.Highlight && globalThis.CSS?.highlights) CSS.highlights.set('fr-note', new Highlight(...ranges));
    side();
  }
  function go(id) {
    const spot = at.spots?.get(id); if (!spot) return toast(viewer.file?.mode === 'preview' && viewer.file.kind === 'text' ? '切到「源代码」能看到位置' : '找不到原来的位置，内容可能已经变了');
    const node = spot instanceof Range ? spot.startContainer.parentElement : spot, pane = node.closest('[data-sheet]');
    if (pane?.hidden) $(`[data-fp-sheet="${pane.dataset.sheet}"]`).click();
    if (spot instanceof Range) { const body = $('.fpbody'), r = spot.getBoundingClientRect(), b = body.getBoundingClientRect(); body.scrollBy({ top: r.top - b.top - b.height / 3, left: r.left < b.left || r.right > b.right ? r.left - b.left - 60 : 0 }) }
    else node.scrollIntoView({ block: 'center', inline: 'nearest' });
    if (globalThis.Highlight && spot instanceof Range) { CSS.highlights.set('fr-now', new Highlight(spot)); setTimeout(() => { if (!at?.sel) CSS.highlights.delete('fr-now') }, 1600) }
  }
  // The words a document quotes from this file (0019): shown at once and left marked for a while.
  function cited() {
    const body = $('.fpbody'), code = shownCode(), words = strings(code || body), hit = locate(words.text, at.find.quote), range = hit && rangeOf(words, hit[0], hit[1]);
    if (!range) return toast(viewer.file?.cut ? `这句在第 ${at.find.line} 行，超出了预览范围` : '文件改过了，现在找不到引用的那句');
    const r = range.getBoundingClientRect(), b = body.getBoundingClientRect();
    body.scrollBy({ top: r.top - b.top - b.height / 3 });
    if (globalThis.Highlight && CSS.highlights) { CSS.highlights.set('fr-now', new Highlight(range)); setTimeout(() => { if (!at?.sel) CSS.highlights.delete('fr-now') }, 8000) }
  }
  const asSel = r => ({ label: ['image', 'pdf'].includes(r.anchor.kind) ? region(r.anchor, r.anchor.page) : placeOf(r), quote: r.anchor.quote || '' });

  // Events ------------------------------------------------------------------------------------
  function listen() {
    const act = {
      edit, box(b) { const on = box.classList.toggle('boxing'); b.setAttribute('aria-pressed', String(on)); shut() },
      folder() { const { device, path } = at; close(); void LIVE.files(device, parent(path)) },
      undo: () => void viewer.open({ path: at.path, size: at.stat.size, mtime: at.stat.mtime }),
      save: b => work(b, () => { const field = $('.fredit'); field.defaultValue = field.value; return save(field.value) }),
      note: b => work(b, async () => {
        const text = $('.frpop').elements.note.value.trim(); if (!text) return $('.frpop').elements.note.focus();
        await API.post('/v1/comments', { target: { device_id: at.device, path: at.path, content_hash: at.stat.content_hash }, anchor: at.sel.anchor, body: text });
        shut(); at.tab = 'notes'; await notes();
      }),
      direct() {
        const sel = at.sel, pop = $('.frpop'), f = viewer.file;
        pop.innerHTML = `<b>改${esc(sel.label)}</b><textarea class="field" name="text" rows="6" aria-label="新的内容" spellcheck="false"></textarea><div><button type="button" class="btn sm2" data-fr="shut">取消</button><button type="button" class="btn primary sm2" data-fr="put">保存到文件</button></div>`;
        pop.elements.text.value = clean(f.text.slice(...sel.raw)); pop.elements.text.focus();
      },
      put: b => work(b, () => { const [a, z] = at.sel.raw, f = viewer.file; return save(f.text.slice(0, a) + $('.frpop').elements.text.value + f.text.slice(z)) }),
      quote() { const note = $('.frpop').elements.note.value.trim(), made = block(at.sel); close(); void LIVE.quote(made, note) },
      shut, go: b => go(b.dataset.id),
      see(b) { at.tab = 'notes'; side(); const li = $(`[data-note="${b.dataset.id}"]`); li?.scrollIntoView({ block: 'nearest' }); li?.classList.add('on') },
      fix: b => work(b, async () => { const r = at.rows.find(x => x.id === b.dataset.id); await toBot('按批注改这个文件选中的部分。', [block(asSel(r), r.body)]) }),
      all: b => work(b, async () => { const list = live().slice(0, 40); await toBot(`按下面 ${list.length} 条批注改文件，改完说明每条怎么处理。`, list.map(r => block(asSel(r), r.body))) }),
      resolve: b => change(b, 'resolve'), reject: b => change(b, 'reject'),
      accept: b => work(b, async () => {
        const r = at.rows.find(x => x.id === b.dataset.id);
        const reply = await fetch(`/v1/comments/${r.id}/accept`, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': await API.session(), 'Idempotency-Key': crypto.randomUUID(), 'X-Mantle-Confirm': 'files.write' }, body: JSON.stringify({ version: r.version, revision: at.revision, start: r.start }) });
        if (!reply.ok) throw Object.assign(Error('accept'), { status: reply.status });
        toast('已改好'); await open({ ...at });
      }),
      drop: b => work(b, async () => { const r = at.rows.find(x => x.id === b.dataset.id); await API.req('DELETE', `/v1/comments/${r.id}?version=${r.version}`); await notes() }),
    };
    const change = (b, how) => work(b, async () => { const r = at.rows.find(x => x.id === b.dataset.id); await API.post(`/v1/comments/${r.id}/${how}`, { version: r.version }); await notes() });
    box.addEventListener('click', e => {
      if (e.target === box) return close();
      const b = e.target.closest('button,[data-fp-zoom]'); if (!b) return;
      if (b.dataset.fr) return void act[b.dataset.fr]?.(b);
      if (b.dataset.frTab) { at.tab = b.dataset.frTab; return side() }
      if (b.dataset.frFile) { const i = at.items[+b.dataset.frFile]; return void open({ device: i.device_id, path: i.path, items: at.items, bot: at.bot, tab: 'diff' }) }
      if (b.dataset.fp === 'close') return close();
      if (b.dataset.fp === 'copy') return void navigator.clipboard.writeText(at.path).then(() => toast('已复制路径'), () => toast(at.path));
      if (b.closest('.frpop')) return;   // its submit button: the form still needs what is in it
      shut(); viewer.click(b);
    });
    box.addEventListener('change', e => viewer.change(e.target));
    box.addEventListener('pointerdown', e => { if (e.target.closest('.fpbody')) down(e); if (!e.target.closest('.frpop') && !drag) shut() });
    box.addEventListener('pointermove', move);
    box.addEventListener('pointerup', e => { if (drag || e.target.closest('.fpview')) up(e) });
    box.addEventListener('pointercancel', () => { drag = null; shut() });
    // A selection made with the keyboard.
    box.addEventListener('keyup', e => { if (e.shiftKey && e.key.startsWith('Arrow') && !e.target.closest('textarea')) { const sel = chosen(); if (sel) ask(sel) } });
    box.addEventListener('submit', e => {
      e.preventDefault(); const pop = e.target, note = pop.elements.note?.value.trim(); if (!pop.elements.note) return;
      if (!note) return pop.elements.note.focus();
      void work(pop.querySelector('.primary'), async () => { await toBot(note, [block(at.sel)]); shut() });
    });
    box.addEventListener('keydown', e => {
      e.stopPropagation();
      if (e.key === 'Escape') { e.preventDefault(); if (!$('.frpop').hidden) shut(); else close() }
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && e.target.name === 'note') e.target.form.requestSubmit();
      if (e.key === 's' && (e.ctrlKey || e.metaKey) && $('.fredit')) { e.preventDefault(); $('[data-fr=save]').click() }
      if (e.key === 'Tab') {
        const all = [...box.querySelectorAll('button:not(:disabled),a[href],textarea,select,[tabindex="0"]')].filter(x => x.offsetParent), edge = e.shiftKey ? all[0] : all.at(-1);
        if (document.activeElement === edge) { e.preventDefault(); (e.shiftKey ? all.at(-1) : all[0])?.focus() }
      }
    });
  }
  return { open, close };
}
