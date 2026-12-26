/* Paper reader: reading list, structured body, key points, comments, questions and notes
 * (m33 §1, 0013 §6). Account data stays in memory only and goes when the account changes. */
export function installPapers(shell) {
const {S, LIVE, API, esc, ic, uiState, toast, render, renderMain, openPanel, load, save, fileMark, projects, project, isId} = shell;
const base = '/v1/papers';
const CAT = {goal:['研究目标','goal'], contribution:['贡献 / 创新点','contrib'], method:['方法 / Pipeline','method'],
  claim:['核心观点','claim'], observation:['实验现象','obs'], limitation:['局限','limit']};
const ERR = {
  fetch_not_found:'arXiv 上没有找到这篇论文，请核对编号。', fetch_unavailable:'暂时连不上 arXiv，请稍后重试，或上传 PDF。',
  too_large:'文件超过 50 MB。', source_missing:'原文件已不在资料库里。', no_text:'这份 PDF 没有文字层，可能是扫描件。',
  no_structure:'没能识别出章节结构。', garbled:'PDF 的文字编码异常，读出来是乱码。', encrypted:'PDF 有密码保护。',
  timeout:'解析超时。', too_many_pages:'页数太多。',
};
const STAGE = {queued:'排队中', fetch:'下载原文', extract:'提取文字与图表', structure:'识别章节结构', save:'保存'};
const STATUS = {unread:'未读', reading:'在读', read:'已读'};
const PARSER = {latex:'LaTeX 源码', pdf_layout:'PDF 版面识别', mineru_device:'MinerU', mineru_cloud:'MinerU 云端'};
const view = Object.assign({zh:true, hl:true, side:innerWidth > 760, tab:'toc', fs:16.5, cat:'all', auto:true, brief:true}, load('paper-view', {}));
const saveView = () => save('paper-view', view);
const cp = (text, i) => [...text.slice(0, i)].length;              // UTF-16 → code points (server)
const at = (text, n) => [...text].slice(0, n).join('').length;     // code points → UTF-16 (DOM)
const when = iso => {
  if (!iso) return '';
  const d = new Date(iso), n = new Date(), two = x => String(x).padStart(2, '0');
  const time = two(d.getHours()) + ':' + two(d.getMinutes());
  return d.toDateString() === n.toDateString() ? '今天 ' + time : `${d.getMonth() + 1}月${d.getDate()}日 ${time}`;
};
const btn = (act, icon, label, more = '') => `<button data-pa="${act}" ${more}>${icon ? ic(icon, 13) : ''}${label}</button>`;
const send = (method, path, body) => API.req(method, base + path, body);

let st, chat = null;
function fresh() {
  clearTimeout(st?.timer); clearTimeout(st?.saver); chat?.remove(); if (chat) chat.paper = null;
  st = {uid:LIVE.uid, list:null, listError:false, query:'', filter:'all', scope:'', open:null, docs:new Map(), chats:new Map(),
    notes:null, noteFilter:'all', noteQuery:'', edit:null, reply:null, goal:null, watch:0, timer:null, saver:null};
}
const mine = () => { if (st.uid !== LIVE.uid) fresh(); return st };
document.head.append(Object.assign(document.createElement('link'), {rel:'stylesheet', href:'/studio/papers.css?v=__PAPERS_CSS__'}));

fresh();

/* ---------- roots: one live node per panel, kept across shell redraws ---------- */
const roots = {};
function mount(slot) {
  mine();
  const kind = slot.dataset.papers, had = roots[kind];
  if (had && slot.contains(had)) return;
  const root = had && had.uid === st.uid ? had : Object.assign(document.createElement('div'), {uid:st.uid});
  roots[kind] = root;
  slot.replaceChildren(root);
  if (kind === 'paper') { sized.disconnect(); const g = box(); if (g) sized.observe(g) }
  if (!root.firstChild || root.full !== S.fs) { root.full = S.fs; paint(kind) }
  if (kind === 'paper') { restore(); fit(); if (st.open) placeChat() }
  if (kind === 'paper') { if (!st.list) void readList(); if (st.open && !doc()) void readDoc(st.open) }
  else void readNotes();
}
const visible = kind => !!roots[kind]?.isConnected;
function paint(kind = 'paper') {
  const root = roots[kind];
  if (!root) return;
  if (kind === 'notes') return paintNotes(root);
  const d = doc();
  if (!st.open) root.innerHTML = root.shown = listHtml();
  else if (!d?.data || d.error && !d.blocks.length) setFrame(root, readerFrame(d, d?.error ?
    uiState('error', '论文没有打开', {hint:d.error, action:'<button class="btn sm2" data-pa="reload">重试</button>'}) :
    uiState('loading', '正在打开论文…', {lines:5})));
  else if (d.data.paper.structure_version === 0) setFrame(root, readerFrame(d, parseHtml(d.data.paper)));
  else paintReader(root, d);
}
// Redraw around the chat, which stays in the page.
function setFrame(root, html) {
  const box = document.createElement('template'); box.innerHTML = html;
  const next = box.content.firstElementChild, old = root.querySelector(':scope > .reader');
  if (old) {
    old.className = next.className; old.style.cssText = next.style.cssText;
    old.querySelector('.rtool').replaceWith(next.querySelector('.rtool'));
    const aside = next.querySelector('.rside'), had = old.querySelector('.rside');
    if (had && aside) had.replaceWith(aside); else if (aside) old.querySelector('.rbody').prepend(aside); else had?.remove();
    old.querySelector('.paper2').replaceWith(next.querySelector('.paper2'));
  } else root.replaceChildren(next);
  fit(); placeChat();
}
// The side columns are as tall as the panel shows below the toolbar.
function fit() {
  const reader = roots.paper?.querySelector(':scope > .reader'), body = box();
  if (reader && body) { reader.style.setProperty('--rt', reader.querySelector('.rtool').offsetHeight + 'px'); reader.style.setProperty('--rh', body.clientHeight + 'px') }
}
const sized = new ResizeObserver(() => { fit(); if (chat?.isConnected || chatOn()) placeChat() });
const doc = () => st.docs.get(st.open);
const box = () => roots.paper?.closest('.gbody');

/* ---------- reading list ---------- */
async function readList() {
  const mineNow = st;
  try {
    const rows = await API.get(base);
    if (mineNow !== st) return;
    const before = new Map((st.list || []).map(p => [p.id, p.parse_status]));
    st.list = rows; st.listError = false;
    for (const p of rows) if (p.parse_status !== before.get(p.id) && before.has(p.id)) {
      const d = st.docs.get(p.id);
      if (p.parse_status === 'ready') { if (d) void readDoc(p.id); toast('《' + p.title.slice(0, 40) + '》可以阅读了') }
      else if (d?.data && !d.data.paper.structure_version) d.data.paper = {...d.data.paper, ...p};
    }
    const d = doc();
    if (d?.data && !d.data.paper.structure_version) {
      const p = rows.find(x => x.id === st.open);
      // Once it is ready the reader itself loads; until then only the progress moves.
      if (p && !p.structure_version) d.data.paper = p;
      paint();
    }
  } catch { if (mineNow !== st) return; st.listError = true }
  if (!st.open) paintList();
  clearTimeout(st.timer);
  if (st.list?.some(p => ['pending', 'parsing'].includes(p.parse_status)))
    st.timer = setTimeout(function again() {
      if (document.visibilityState === 'visible' && visible('paper')) void readList();
      else st.timer = setTimeout(again, 4000);
    }, 2000);
}
function paintList() {
  const root = roots.paper, search = root?.querySelector('[data-paper-search]');
  if (!root || st.open) return;
  const focus = search && document.activeElement === search ? search.selectionStart : null;
  // A refresh that changed nothing must not take the search box away while someone types in it.
  const html = listHtml();
  if (root.shown === html && search) return;
  root.innerHTML = html;
  root.shown = html;
  if (focus !== null) { const s = root.querySelector('[data-paper-search]'); s?.focus(); s?.setSelectionRange(focus, focus) }
}
const state = p => p.parse_status === 'failed' ? '<span class="pill2 bad2">解析失败</span>' :
  p.parse_status !== 'ready' ? `<span class="pill2 queue">${STAGE[p.parse_stage] || '解析中'} ${Math.round(p.parse_progress * 100)}%</span>` :
  `<span class="pill2 ${p.reading_status === 'reading' ? 'run' : 'done'}">${STATUS[p.reading_status]}</span>`;
function row(p) {
  const ready = p.parse_status === 'ready', part = Math.round((ready ? p.progress : p.parse_progress) * 100);
  const people = p.authors.slice(0, 3).join('、') + (p.authors.length > 3 ? ' 等' : '');
  const notes = [p.keys && p.keys + ' 条重点', p.comments && p.comments + ' 条批注', p.read_at && '上次读 ' + when(p.read_at)].filter(Boolean).join(' · ');
  const about = [people, p.venue, p.year, p.arxiv_id && 'arXiv:' + p.arxiv_id].filter(Boolean).join(' · ');
  return `<li><button class="prow" data-pa="open" data-id="${p.id}"><span class="prfig">${p.figure ? `<img src="${base}/${p.id}/media/${p.figure}" alt="" loading="lazy">` : ic('book', 22)}</span><span class="prmain"><b>${esc(p.title)}</b>
      ${about ? `<span class="small muted">${esc(about)}</span>` : ''}
      ${ready && (notes || p.proposed) ? `<span class="prmeta small muted">${p.proposed ? `<span class="pill2 f-open">${p.proposed} 条重点待确认</span>` : ''}${notes}</span>` : ''}</span>
      <span class="prend">${p.parse_status !== 'failed' && part && !(ready && part >= 100) ? `<span class="prpart num"><i style="--p:${part}%"></i>${ready ? part + '%' : ''}</span>` : ''}${state(p)}</span></button></li>`;
}
function listHtml() {
  const add = `<button class="btn primary sm2" data-pa="import">${ic('plus', 14)}导入论文</button>`, formulas = `<button class="btn sm2 pfkey" data-pa="formulaKey">公式识别</button>`;
  if (!st.list) return `<div class="pad">${st.listError ? uiState('error', '论文列表没有加载出来', {action:'<button class="btn sm2" data-pa="relist">重试</button>'}) :
    uiState('loading', '正在读取论文…', {lines:5})}</div>`;
  if (!st.list.length) return `<div class="pad">${uiState('empty', '打开一篇论文', {icon:'book',
    hint:'粘贴 arXiv 链接，或从资料库选一份 PDF。正文、公式和图表会排成适合阅读的版面，可以翻译、批注和提问。', action:add})}</div>`;
  const q = st.query.trim().toLowerCase();
  const rows = st.list.filter(p => (st.filter === 'all' || p.reading_status === st.filter) && (!st.scope || p.scope_id === st.scope) &&
    (!q || (p.title + ' ' + p.authors.join(' ') + ' ' + (p.arxiv_id || '')).toLowerCase().includes(q)));
  const count = k => st.list.filter(p => p.reading_status === k).length;
  const scopes = [...new Set(st.list.map(p => p.scope_id).filter(Boolean))];
  return `<div class="pad plist"><header><h2>论文</h2><span class="small muted num">${st.list.length} 篇</span>${formulas}${add}</header>
    <div class="pfilter"><input class="field" type="search" data-paper-search value="${esc(st.query)}" placeholder="搜标题、作者或编号" aria-label="搜索论文">
      <div class="kfilter" role="group" aria-label="阅读状态">${[['all', '全部'], ['unread', '未读'], ['reading', '在读'], ['read', '已读']].map(([k, n]) =>
        `<button data-pa="filter" data-v="${k}" aria-pressed="${st.filter === k}">${n}${k === 'all' ? '' : ' ' + count(k)}</button>`).join('')}</div>
      ${scopes.length > 1 || st.scope ? `<select class="chip" data-paper-scope aria-label="按项目筛选"><option value="">所有项目</option>${scopes.map(s =>
        `<option value="${esc(s)}" ${s === st.scope ? 'selected' : ''}>${esc(projects.get(s) || '其他项目')}</option>`).join('')}</select>` : ''}</div>
    ${st.listError ? '<p class="small" role="alert">更新失败，显示的是上次读到的列表。</p>' : ''}
    <ul>${rows.map(row).join('') ||
      `<li>${uiState('empty', '没有符合条件的论文', {compact:true})}</li>`}</ul></div>`;
}
function parseHtml(p) {
  const steps = ['queued', 'fetch', 'extract', 'structure', 'save'], now = steps.indexOf(p.parse_stage);
  if (p.parse_status === 'failed') return `<div class="pparse">${uiState('error', '这篇论文没有解析成功', {
    hint:ERR[p.parse_error] || '解析时出错了。', action:`<span class="pacts2"><button class="btn primary sm2" data-pa="reparse">重试</button>${original(p) ?
      `<a class="btn sm2" href="${original(p)}" target="_blank" rel="noopener">用 PDF 查看</a>` : ''}<button class="btn sm2" data-pa="delete">删除</button></span>`})}</div>`;
  return `<div class="pparse" role="status"><b>正在解析</b><ol>${steps.map((s, i) =>
    `<li class="${i < now ? 'ok' : i === now ? 'on' : ''}">${i < now ? ic('check', 13) : '<i></i>'}${STAGE[s]}</li>`).join('')}</ol>
    <i class="prbar" style="--p:${Math.round(p.parse_progress * 100)}%"></i><p class="small muted">一般几秒到半分钟。可以先去做别的，解析好会提示你。</p>
    <div class="ust-sk" aria-hidden="true">${'<i></i>'.repeat(5)}</div></div>`;
}
const original = p => p.arxiv_id ? 'https://arxiv.org/pdf/' + encodeURI(p.arxiv_id) :
  p.entry_id ? '/v1/library/' + p.entry_id + '/content' : '';

/* ---------- one paper ---------- */
async function open(id, anchor) {
  mine();
  if (!isId(id)) return;
  keepPlace();
  st.open = id; st.goal = anchor || null; st.edit = st.reply = null;
  paint();
  const d = doc();
  if (d?.data) { const b = box(); if (b && !anchor) b.scrollTop = d.top || 0; if (anchor) jump(anchor) }
  await readDoc(id);
}
async function readDoc(id) {
  const now = st, d = st.docs.get(id) || {blocks:[], marks:[], top:0};
  st.docs.set(id, d);
  const turn = d.turn = (d.turn || 0) + 1, live = () => now === st && d.turn === turn;
  try {
    const [data, marks] = await Promise.all([API.get(`${base}/${id}`), API.get(`${base}/${id}/marks`)]);
    if (!live()) return;
    const loaded = data.paper.structure_version + ':' + data.translated, same = d.loaded === loaded;
    const apply = () => { d.data = data; d.marks = marks; d.error = '' };
    if (!same) {
      let next = 0; const blocks = [];
      while (next !== null && data.paper.structure_version) {
        const page = await API.get(`${base}/${id}/blocks?start=${next}`);
        if (!live()) return;
        if (page.structure_version != null && page.structure_version !== data.paper.structure_version) throw {status:409};
        blocks.push(...page.items); next = page.next;
        // Show the first screen at once; an unchanged reader keeps its text until all is here.
        if (blocks.length === page.items.length && !d.blocks.length) { apply(); d.blocks = blocks.slice(); d.fresh = true; if (st.open === id) { paint(); place(d) } }
      }
      d.blocks = blocks; d.loaded = loaded; d.done = data.paper.structure_version > 0;
    }
    apply(); index(d);
    if (st.open === id) { paint(); place(d) }
    if (['pending', 'parsing'].includes(data.paper.parse_status) && !st.list) void readList();
    follow(d);
  } catch (e) {
    if (!live()) return;
    d.error = e.status === 404 ? '这篇论文已经删除，或你没有权限查看。' : '网络或服务暂时不可用。';
    if (st.open !== id) return;
    if (!d.done) { if (d.blocks.length) index(d); paint() }
    else toast('没能更新论文，显示的是上次读到的内容');
  }
}
function index(d) {
  d.order = new Map(d.blocks.map((b, i) => [b.anchor, i]));
  d.refs = new Map(d.blocks.filter(b => b.kind === 'reference').map(b => [String(b.number || b.anchor.slice(4)), b]));
  d.comments = d.marks.filter(m => m.kind === 'comment').sort((a, b) => place2(d, a) - place2(d, b));
  d.keys = d.marks.filter(m => m.kind === 'key' && m.status !== 'rejected').sort((a, b) => place2(d, a) - place2(d, b));
}
const place2 = (d, m) => (d.order.get(m.anchor) ?? 1e6) * 1e5 + (m.start ?? 99999);
function place(d) {
  if (st.goal) { if (d.order?.has(st.goal)) { const goal = st.goal; st.goal = null; jump(goal) } return }
  if (d.placed || !d.data) return;
  const last = d.data.reading.last_anchor;
  if (!last) { d.placed = true; return }
  if (!d.order?.has(last)) return;
  d.placed = true;
  jump(last, true);
}
function keepPlace() { const d = doc(), b = box(); if (d && b) d.top = b.scrollTop; return flushReading() }
function restore() { const d = doc(), b = box(); if (b && d?.top) b.scrollTop = d.top }

/* ---------- formulas ---------- */
let math = window.katex || null, mathWait = null;
function needMath() {
  if (math || mathWait) return;
  const root = '/studio/katex-__KATEX__/';
  const css = Object.assign(document.createElement('link'), {rel:'stylesheet', href:root + 'katex.min.css'});
  const js = Object.assign(document.createElement('script'), {src:root + 'katex.min.js'});
  mathWait = new Promise((ok, no) => { js.onload = ok; js.onerror = no }).then(() => {
    math = window.katex;
    roots.paper?.querySelectorAll('[data-tex]:not(.katexed)').forEach(typeset);
  }).catch(() => { mathWait = null; js.remove(); css.remove() });
  document.head.append(css, js);
}
function tex(source, display) {
  // Until the renderer is here, and whenever a formula is beyond it, the source itself is shown.
  if (!math) { needMath(); return [esc(source), false] }
  try {
    return [math.renderToString(source, {displayMode:display, throwOnError:true, strict:'ignore', trust:false, maxExpand:1000, maxSize:30}), true];
  } catch { return [`<span class="texbad">${esc(source)}</span>`, true] }
}
function typeset(el) {
  const [html, ok] = tex(el.dataset.tex, el.dataset.display === '1');
  if (ok) { el.innerHTML = html; el.classList.add('katexed') }
}

/* ---------- body ---------- */
// Tokens keep source offsets (UTF-16) so a selection can be mapped back to the stored text.
function tokens(text) {
  const out = [], re = /\\\$|\$((?:[^$\\]|\\[\s\S])+)\$/g;
  let i = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > i) out.push({s:i, e:m.index});
    out.push(m[1] ? {s:m.index, e:re.lastIndex, tex:m[1]} : {s:m.index, e:re.lastIndex, plain:'$'});
    i = re.lastIndex;
  }
  if (i < text.length) out.push({s:i, e:text.length});
  return out;
}
const LINK = /\[(\d{1,3}(?:\s*[,–-]\s*\d{1,3})*)\]|\b(Figure|Fig\.|Table|Tab\.|Equation|Eq\.|Section|Sec\.)\s*\(?([A-Z]?\d*(?:\.\d+)*)\)?/g;
const KIND = {F:'fig-', T:'tab-', E:'eq-', S:'s-'};
function linked(d, raw) {
  let out = '', i = 0;
  for (const m of raw.matchAll(LINK)) {
    let html = '';
    if (m[1]) html = '[' + esc(m[1]).replace(/\d+/g, n => d.refs?.has(n) ? `<button class="pref" data-pa="ref" data-n="${n}">${n}</button>` : n) + ']';
    else {
      const to = KIND[m[2][0]] + m[3].toLowerCase().replace(/\./g, '-');
      if (m[3] && d.order?.has(to)) html = `<button class="pref" data-pa="go" data-to="${to}">${esc(m[0])}</button>`;
    }
    if (!html) continue;
    out += esc(raw.slice(i, m.index)) + html; i = m.index + m[0].length;
  }
  return out + esc(raw.slice(i));
}
function rich(d, text, marks = []) {
  const spans = marks.filter(m => m.start !== null && !m.orphaned).map(m => ({m, s:at(text, m.start), e:at(text, m.end)}));
  const cuts = [...new Set(spans.flatMap(x => [x.s, x.e]))].sort((a, b) => a - b);
  let html = '';
  for (const t of tokens(text)) {
    const inner = t.tex || t.plain ? [t.s, t.e] : [t.s, ...cuts.filter(c => c > t.s && c < t.e), t.e];
    for (let i = 0; i + 1 < inner.length; i++) {
      const [a, b] = [inner[i], inner[i + 1]], on = spans.filter(x => x.s < b && x.e > a);
      let piece;
      if (t.tex) { const [h, ok] = tex(t.tex, false); piece = `<span class="pm${ok ? ' katexed' : ''}" data-tex="${esc(t.tex)}" data-o="${a}" data-e="${b}">${h}</span>` }
      else piece = `<span data-o="${a}" data-e="${b}"${t.plain ? ' data-plain' : ''}>${t.plain || linked(d, text.slice(a, b))}</span>`;
      for (const {m} of on) piece = m.kind === 'comment' ? `<mark class="cmk" data-cm="${m.id}">${piece}</mark>` :
        m.kind === 'key' ? `<mark class="hl c-${CAT[m.category]?.[1]}${m.status === 'proposed' ? ' prop' : ''}" data-key="${m.id}" title="${CAT[m.category]?.[0]}：${esc(m.summary)}"${a <= at(text, m.start) ? ` data-label="${CAT[m.category]?.[0].split(' ')[0]}"` : ''}>${piece}</mark>` :
        `<mark class="hl hl-y" data-hl="${m.id}">${piece}</mark>`;
      for (const {m, e} of on) if (m.kind === 'comment' && e <= b) piece += badge(d, m);
      html += piece;
    }
  }
  return html;
}
// The translation carries the same marks when it has one sentence for each of the original's.
const pieces = (text, stop) => { const out = []; let from = 0; for (const m of text.matchAll(stop)) { out.push([from, m.index + m[0].length]); from = m.index + m[0].length } if (text.slice(from).trim()) out.push([from, text.length]); return out };
function zhHtml(d, b, marks) {
  const keys = marks.filter(m => m.kind === 'key' && m.start !== null && !m.orphaned);
  if (!keys.length) return plainRich(d, b.translation);
  const en = pieces(b.text, /[.!?](?:["”)\]]|\[\d+\])*\s+(?=[A-Z("“[$\d])/g), zh = pieces(b.translation, /[。！？]["”）」]*/g);
  if (en.length !== zh.length || zh.some(([s, e]) => (b.translation.slice(s, e).match(/\$/g) || []).length % 2)) return plainRich(d, b.translation);
  return zh.map(([s, e], i) => {
    const html = plainRich(d, b.translation.slice(s, e)), key = keys.find(m => at(b.text, m.start) < en[i][1] - 1 && at(b.text, m.end) > en[i][0] + 1);
    return key ? `<mark class="hl c-${CAT[key.category]?.[1]}">${html}</mark>` : html;
  }).join('');
}
const num = (d, m) => d.comments.indexOf(m) + 1;
const badge = (d, m) => `<sup class="cmn" data-cm="${m.id}" data-pa="focus" data-id="${m.id}" role="button" tabindex="0" title="批注 ${num(d, m)}">${num(d, m)}</sup>`;
const who = a => a.kind === 'user' ? '你' : a.name || 'Bot';
function card(d, m) {
  const editing = st.edit === m.id, replying = st.reply === m.id;
  return `<div class="cmc" data-cm="${m.id}" id="pcm-${m.id}"><div class="cmh"><span class="cmb">${num(d, m)}</span><b>${esc(who(m.created_by))}</b><span class="small muted">${when(m.updated_at || m.created_at)}</span>
    <span class="cmtools"><button class="iconbtn sm" data-pa="edit" data-id="${m.id}" aria-label="编辑批注 ${num(d, m)}">${ic('pen', 13)}</button><button class="iconbtn sm" data-pa="unmark" data-id="${m.id}" aria-label="删除批注 ${num(d, m)}">${ic('x', 13)}</button></span></div>
    ${m.orphaned ? '<p class="small muted">重新解析后没找到这句原文：</p><p class="nq">' + esc(m.quote) + '</p>' : ''}
    ${editing ? `<form data-pform="edit" data-id="${m.id}">${st.editVersion !== m.version ? `<p role="alert">其他窗口已修改，保存将覆盖以下内容：</p><p class="cmt">${esc(m.body)}</p>` : ''}<textarea class="cmta" rows="3" maxlength="8000" aria-label="批注内容">${esc(m.body)}</textarea><div class="cmbtn"><button type="button" class="btn sm2" data-pa="cancel">取消</button><button class="btn primary sm2">保存</button></div></form>` : `<p class="cmt">${esc(m.body)}</p>`}
    ${m.replies.map(r => `<div class="cmr"><b>${esc(who(r.author))}</b> <span class="small muted">${when(r.created_at)}</span><p>${esc(r.body)}</p></div>`).join('')}
    ${replying ? `<form class="cmrf" data-pform="reply" data-id="${m.id}"><input class="field" maxlength="4000" aria-label="回复" placeholder="回复…"><button class="btn sm2">回复</button></form>` : editing ? '' : `<button class="link cmrb" data-pa="reply" data-id="${m.id}">回复</button>`}</div>`;
}
const side = (d, list) => list.length ? `<aside class="cmside" aria-label="批注">${list.map(m => card(d, m)).join('')}</aside>` : '';
function draftHtml(b) {
  return st.edit?.anchor === b.anchor ? `<form class="cmc pdraft" data-pform="new"><b>新批注</b>${st.edit.quote ? `<p class="nq">${esc(st.edit.quote.slice(0, 160))}</p>` : ''}
    <textarea class="cmta" rows="3" maxlength="8000" aria-label="批注内容" placeholder="写下你的想法…">${esc(st.edit.body || '')}</textarea>
    <div class="cmbtn"><button type="button" class="btn sm2" data-pa="cancel">取消</button><button class="btn primary sm2">保存</button></div></form>` : '';
}
function tableHtml(d, cells) {
  const rows = Array.isArray(cells) ? cells : [];
  return `<div class="ptscroll" tabindex="0"><table class="ptab">${rows.map(r => `<tr>${(Array.isArray(r) ? r : []).map(c => {
    const tag = c.header ? 'th' : 'td', n = /^[\s$\\+\-−±.\d%()a-z{}]*\d[\s$\\+\-−±.\d%()]*$/i.test(c.text || '');
    return `<${tag}${c.colspan > 1 ? ` colspan="${+c.colspan}"` : ''}${c.rowspan > 1 ? ` rowspan="${+c.rowspan}"` : ''} class="${n ? 'r num' : ''}">${c.bold ? '<b>' : ''}${plainRich(d, c.text || '')}${c.bold ? '</b>' : ''}</${tag}>`;
  }).join('')}</tr>`).join('')}</table></div>`;
}
const plainRich = (d, text, links = true) => tokens(text).map(t => {
  if (t.plain) return t.plain;
  if (!t.tex) return links ? linked(d, text.slice(t.s, t.e)) : esc(text.slice(t.s, t.e));
  const [h, ok] = tex(t.tex, false);
  return `<span class="pm${ok ? ' katexed' : ''}" data-tex="${esc(t.tex)}">${h}</span>`;
}).join('');
const media = (d, b) => `${base}/${d.data.paper.id}/media/${b.media_id}`;
function doubt(d, b) {
  const url = b.confidence < .6 && original(d.data.paper);
  return url ? `<a class="pdoubt" href="${url}#page=${b.page || 1}" target="_blank" rel="noopener">${ic('eye', 13)}这里可能识别有误，看原页</a>` : '';
}
function blockHtml(d, b) {
  const marks = d.marks.filter(m => m.anchor === b.anchor && m.status !== 'rejected');
  const cms = marks.filter(m => m.kind === 'comment'), whole = marks.filter(m => m.start === null), key = whole.find(m => m.kind === 'key');
  const tail = side(d, cms) + draftHtml(b), id = `id="p-${b.anchor}" data-b="${b.anchor}"`;
  const tools = label => `<span class="ptools">${btn('ask', 'ask', '问' + label, `data-b="${b.anchor}"`)}${btn('comment', 'comment', '批注', `data-b="${b.anchor}"`)}</span>`;
  const figs = whole.filter(m => m.kind === 'comment').map(m => badge(d, m)).join('');
  if (b.kind === 'heading') return `<h${Math.min(4, 1 + Math.max(1, b.level))} ${id} class="psec">${b.section_no ? `<span class="sn">${esc(b.section_no)}</span>` : ''}${plainRich(d, b.text)}</h${Math.min(4, 1 + Math.max(1, b.level))}>`;
  if (b.kind === 'figure' || b.kind === 'table') {
    const name = (b.kind === 'figure' ? '图 ' : '表 ') + (b.number || '');
    const body = b.cells ? tableHtml(d, b.cells) : b.media_id ? `<button class="pzoom" data-pa="zoom" data-b="${b.anchor}" aria-label="放大${name}"><img src="${media(d, b)}" alt="${esc(name)}" loading="lazy" decoding="async"></button>` : `<p class="small muted">这${b.kind === 'figure' ? '张图' : '个表'}没有提取出来。</p>`;
    return `<figure class="pfig${key ? ' hl-block c-' + CAT[key.category]?.[1] : ''}" ${id}>${tools(b.kind === 'figure' ? '这张图' : '这张表')}${body}<figcaption><b>${name}</b> ${plainRich(d, b.caption)}${figs}</figcaption>${doubt(d, b)}${tail}</figure>`;
  }
  if (b.kind === 'equation') {
    // The scanned formula stays one click away, and is what shows when the LaTeX cannot be drawn.
    const [h, ok] = b.latex ? tex(b.latex, true) : ['', true], image = b.media_id ? `<img src="${media(d, b)}" alt="公式 ${esc(b.number || '')}" loading="lazy">` : '';
    const shown = b.latex ? `<span class="pdisp${ok ? ' katexed' : ''}" data-tex="${esc(b.latex)}" data-display="1">${h}</span>${image ? `<span class="eqimg">${image}</span>` : ''}` : `<span>${image || esc(b.text)}</span>`;
    const more = b.latex ? btn('tex', 'copy', 'LaTeX', `data-b="${b.anchor}" title="复制 LaTeX"`) + (image ? btn('picture', 'image', '原图', `data-b="${b.anchor}"`) : '') : '';
    return `<div class="peq${key ? ' hl-block c-' + CAT[key.category]?.[1] : ''}" ${id}>${shown}${b.number && (b.latex ? !/\\tag/.test(b.latex) : !image) ? `<span class="eqn">(${esc(b.number)})</span>` : ''}<span class="ptools">${more}${btn('ask', 'ask', '问这个公式', `data-b="${b.anchor}"`)}${btn('comment', 'comment', '批注', `data-b="${b.anchor}"`)}</span>${figs}${tail}</div>`;
  }
  if (b.kind === 'reference') return `<p ${id} class="pcite"><span class="num muted">[${esc(b.number || '')}]</span> ${plainRich(d, b.text)}</p>`;
  if (b.kind === 'footnote') return `<p ${id} class="pfoot">${plainRich(d, b.text)}</p>`;
  if (b.kind === 'chrome') return '';
  return `<div class="pp${marks.some(m => m.kind === 'key') ? ' haskey' : ''}" ${id}><p class="en" data-text="${b.anchor}">${rich(d, b.text, marks)}</p>${figs}
    ${view.zh && b.translation ? `<p class="zh">${zhHtml(d, b, marks)}</p>` : ''}${doubt(d, b)}
    <div class="pacts">${btn('ask', 'ask', '问', `data-b="${b.anchor}"`)}${btn('comment', 'comment', '批注', `data-b="${b.anchor}"`)}${btn('learn', 'cards', '加入学习', `data-b="${b.anchor}"`)}</div>${tail}</div>`;
}
// What the figure list shows of each: the picture, the top of the table, or the formula itself.
function figCard(d, b) {
  const image = `<img src="${media(d, b)}" alt="" loading="lazy">`;
  const mini = b.kind === 'equation' ? (b.latex ? tex(b.latex, true)[0] : b.media_id ? image : esc(b.text)) :
    b.cells?.length ? `<table class="ptab">${b.cells.slice(0, 4).map(r => `<tr>${(Array.isArray(r) ? r : []).slice(0, 4).map(c => `<td>${plainRich(d, String(c.text || '').slice(0, 24), false)}</td>`).join('')}</tr>`).join('')}</table>` : b.media_id ? image : '';
  const name = {figure:'图', table:'表', equation:'式'}[b.kind] + ' ' + (b.kind === 'equation' ? b.number ? `(${b.number})` : '' : b.number || '');
  const text = b.kind === 'equation' ? '' : plainRich(d, short(b.caption || ''), false);
  return `<div class="figcard fc-${b.kind}"><button class="figjump" data-pa="go" data-to="${b.anchor}">${mini ? `<div class="mini">${mini}</div>` : ''}<span><b>${esc(name)}</b> ${text}${b.page ? `<small class="muted"> · 第 ${+b.page} 页</small>` : ''}</span></button>
    <div class="kacts">${btn('go', 'target', '跳到', `data-to="${b.anchor}"`)}${btn('ask', 'ask', '问…', `data-b="${b.anchor}"`)}</div></div>`;
}
// The paper at a glance: what it set out to do, what is new, how, and what came of it.
function briefHtml(d) {
  const keys = d.keys || [], busy = working(d, 'keys');
  if (!keys.length) return busy ? `<section class="pbrief busy" role="status"><header>${ic('star', 15)}<b>速读</b><span class="small muted">${esc(busy.bot || 'Bot')}正在通读，会标出目标、创新点、方法和结论</span></header><div class="pbg" aria-hidden="true">${['goal', 'contrib', 'method', 'obs'].map(c => `<div class="c-${c}"><i></i><i></i><i></i></div>`).join('')}</div></section>` : '';
  return `<details class="pbrief" ${view.brief ? 'open' : ''}><summary data-pa="brief">${ic('star', 15)}<b>速读</b><span class="small muted">${keys.length} 处重点，点一条跳到原文</span>${ic('chevD', 14)}</summary><div class="pbg">${Object.entries(CAT).map(([c, [name, k]]) => {
    const list = keys.filter(x => x.category === c);
    return list.length ? `<div class="c-${k}"><h5>${name}</h5>${list.slice(0, 4).map(x => `<button data-pa="go" data-to="${x.anchor}">${esc(x.summary)}</button>`).join('')}${list.length > 4 ? `<button class="muted" data-pa="cat" data-v="${c}">还有 ${list.length - 4} 条</button>` : ''}</div>` : '';
  }).join('')}</div></details>`;
}
// Cut a caption for the list without splitting a formula.
const short = text => { let out = ''; for (const t of tokens(text)) { out += text.slice(t.s, t.e); if (out.length > 120) return t.tex ? out + '…' : out.slice(0, 120) + '…' } return out };
function sideHtml(d) {
  const {headings, artifacts} = d.data, keys = d.keys || [];
  if (view.tab === 'toc') {
    const dots = new Map();
    let cur = null;
    for (const b of d.blocks) { if (b.kind === 'heading') cur = b.anchor; for (const k of keys) if (k.anchor === b.anchor && cur) dots.set(cur, (dots.get(cur) || new Set()).add(k.category)) }
    return headings.map(h => `<button class="ti${h.level > 1 ? ' l2' : ''}" data-pa="go" data-to="${h.anchor}" data-sec="${h.anchor}"><span class="tn">${esc(h.section_no)}</span><span class="tt">${plainRich(d, h.text, false)}</span><span class="tdots">${[...dots.get(h.anchor) || []].map(c => `<i class="c-${CAT[c]?.[1]}" title="${CAT[c]?.[0]}"></i>`).join('')}</span></button>`).join('') || '<p class="small muted">没有识别出章节。</p>';
  }
  if (view.tab === 'figs') {
    const all = artifacts.filter(b => b.kind !== 'equation' || b.number || b.latex || b.media_id);
    return [['figure', '图'], ['table', '表'], ['equation', '公式']].map(([kind, name]) => {
      const list = all.filter(b => b.kind === kind);
      return list.length ? `<div class="kbh">${name} <span class="num">${list.length}</span></div>` + list.map(b => figCard(d, b)).join('') : '';
    }).join('') || uiState('empty', '这篇没有图表', {icon:'image'});
  }
  if (view.tab === 'keys') {
    const waiting = keys.filter(k => k.status === 'proposed').length, shown = keys.filter(k => view.cat === 'all' || k.category === view.cat);
    if (!keys.length) return uiState('empty', '还没有标出重点', {compact:false, icon:'star', hint:'Bot 通读全文后，会标出目标、创新点、方法、核心观点、实验现象和局限。也可以自己选中句子标注。',
      action:delegateButton(d, 'keys', '请 Bot 标重点')});
    return `<div class="kfilter"><button aria-pressed="${view.cat === 'all'}" data-pa="cat" data-v="all">全部 ${keys.length}</button>${Object.entries(CAT).map(([c, [n, k]]) => {
      const total = keys.filter(x => x.category === c).length;
      return total ? `<button class="c-${k}" aria-pressed="${view.cat === c}" data-pa="cat" data-v="${c}"><i></i>${n.split(' ')[0]} ${total}</button>` : '';
    }).join('')}</div>${waiting ? `<div class="pwait"><span>${waiting} 条待你确认</span><button class="btn sm2" data-pa="acceptAll">全部采用</button></div>` : ''}
    ${shown.map(k => st.edit === k.id ? `<form class="kitem c-${CAT[k.category]?.[1]}" data-pform="key" data-id="${k.id}"><select class="chip" name="category" aria-label="类别">${Object.entries(CAT).map(([c, [n]]) => `<option value="${c}" ${c === k.category ? 'selected' : ''}>${n}</option>`).join('')}</select><textarea class="cmta" name="summary" rows="2" maxlength="300" aria-label="概括">${esc(k.summary)}</textarea><div class="cmbtn"><button type="button" class="btn sm2" data-pa="cancel">取消</button><button class="btn primary sm2">保存</button></div></form>` :
      `<div class="kitem c-${CAT[k.category]?.[1]}${k.status === 'proposed' ? ' prop' : ''}"><button class="ksum" data-pa="go" data-to="${k.anchor}" data-key="${k.id}"><span class="kcat">${CAT[k.category]?.[0]}</span>${esc(k.summary)}</button>
      <div class="kacts">${k.status === 'proposed' ? btn('accept', 'check', '采用', `data-id="${k.id}"`) + btn('reject', 'x', '不要', `data-id="${k.id}"`) : btn('keyCite', 'quote', '引用', `data-id="${k.id}"`) + btn('keyAsk', 'ask', '问', `data-id="${k.id}"`) + btn('keyLearn', 'cards', '学习', `data-id="${k.id}"`)}${btn('edit', 'pen', '修改', `data-id="${k.id}"`)}${['claim', 'observation'].includes(k.category) ? btn('verify', 'flag', '核验', `data-id="${k.id}"`) : ''}${k.status === 'proposed' ? '' : btn('unmark', 'x', '删除', `data-id="${k.id}"`)}</div></div>`).join('')}
    <p class="small muted" style="margin:8px 4px">${delegateButton(d, 'keys', '再请 Bot 标一次')}</p>`;
  }
  const hls = d.marks.filter(m => m.kind === 'highlight');
  return (d.comments || []).map(m => `<button class="nitem" data-pa="focus" data-id="${m.id}"><span class="nqr"><span class="cmb">${num(d, m)}</span><span class="nq">${esc(m.quote || label(d, m.anchor))}</span></span><span>${esc(m.body)}</span><span class="small muted">${esc(who(m.created_by))} · ${when(m.updated_at)}${m.replies.length ? ` · ${m.replies.length} 条回复` : ''}</span></button>`).join('') +
    (hls.length ? `<div class="kbh">${ic('mark', 13)}高亮 <span class="num">${hls.length}</span></div>` + hls.map(m => `<div class="nitem"><button class="nq" data-pa="go" data-to="${m.anchor}">${esc(m.quote)}</button><span class="kacts">${btn('unmark', 'x', '去掉高亮', `data-id="${m.id}"`)}</span></div>`).join('') : '') ||
    '<p class="small muted" style="margin:8px">还没有批注。选中正文，或点图表旁的「批注」。</p>';
}
function label(d, anchor) {
  const b = d.blocks[d.order?.get(anchor)];
  return !b ? anchor : b.kind === 'figure' ? '图 ' + b.number : b.kind === 'table' ? '表 ' + b.number : b.kind === 'equation' ? '式 (' + (b.number || '') + ')' : (b.section_no ? '§' + b.section_no + ' ' : '') + b.text.slice(0, 40);
}
function delegateButton(d, task, text) {
  const a = working(d, task), last = d.data.paper.assist?.[task];
  if (a) return `<span class="small muted pwork" role="status"><span class="dotpulse"></span> ${esc(a.bot || 'Bot')}正在${WORK[task]}${a.total ? `　${a.done} / ${a.total}` : ''}</span>`;
  return `${last?.status === 'failed' ? `<span class="small bad" role="alert">上次没有完成：${esc(WORK_ERR[last.error] || '请重试')}</span>` : ''}<button class="btn sm2" data-pa="delegate" data-task="${task}" ${bots().length ? '' : 'disabled title="科研工作面还没有可用的 Bot"'}>${text}</button>`;
}
function readerFrame(d, body) {
  const full = S.fs === 'paper', p = d?.data?.paper, ready = p?.structure_version > 0;
  const tool = (act, icon, text, on, more = '') => `<button class="tool" data-pa="${act}" ${`aria-pressed="${on}"`} ${more}>${ic(icon, 15)}<span>${text}</span></button>`;
  const tab = (k, n, c) => `<button role="tab" aria-selected="${view.tab === k}" data-pa="tab" data-v="${k}">${n}${c ? ` <span class="num muted">${c}</span>` : ''}</button>`;
  return `<div class="reader${view.hl ? '' : ' nohl'}${view.side && ready ? '' : ' noside'}" style="--pfs:${view.fs}px"><div class="rtool">${`<button class="tool plain" data-pa="list">${ic('chevL', 15)}<span>论文列表</span></button>`}
    ${ready ? tool('side', 'list', '侧栏', view.side) + tool('zh', 'lang', '译文', view.zh) + tool('hl', 'mark', '高亮', view.hl) + tool('keys', 'star', '阅读重点', view.side && view.tab === 'keys') : ''}
    <span class="rtr">${ready ? `<button class="tool" data-pa="chat" aria-pressed="${chatOn()}">${ic('chat', 15)}<span>对话</span></button>` + '<button class="tool" data-pa="font" data-v="-1" aria-label="缩小字号">A−</button><button class="tool" data-pa="font" data-v="1" aria-label="放大字号">A+</button>' : ''}
    <button class="tool" data-act="${full ? 'fsOff' : 'fsOn'}" data-pid="paper">${ic(full ? 'shrink' : 'expand', 15)}<span>${full ? '还原' : '全屏'}</span></button>
    ${p ? `<details class="pmore"><summary class="tool" aria-label="更多">${ic('more', 16)}</summary><div class="ctxmenu">${Object.entries(STATUS).map(([k, n]) => k === p.reading_status ? '' : btn('status', 'check', '标为' + n, `data-v="${k}"`)).join('')}
      ${original(p) ? `<a href="${original(p)}" target="_blank" rel="noopener">${ic('eye', 13)}查看原 PDF</a>` : ''}${btn('auto', view.auto ? 'check' : 'lang', view.auto ? '读到哪译到哪：开' : '读到哪译到哪：关')}${btn('move', 'layers', '归入项目…')}${btn('reparse', 'refresh', '重新解析')}${btn('delete', 'x', '删除论文')}</div></details>` : ''}</span>
    <div class="rprog"><i></i></div></div>
    <div class="rbody">${ready ? `<aside class="rside" aria-label="阅读侧栏"><div class="stabs" role="tablist">${tab('toc', '目录')}${tab('figs', '图表', d.data.artifacts.filter(b => b.kind !== 'equation').length)}${tab('keys', '重点', d.keys?.length)}${tab('marks', '批注', d.comments?.length)}</div><div class="slist">${sideHtml(d)}</div></aside>` : ''}
      <div class="rmain"><article class="paper2" ${p ? `data-cites="${p.id}"` : ''}>${body}</article></div></div></div>`;
}
// Formulas of a PDF are pictures until a recognition service has read them (0013 §4.4).
const readFormulas = d => d.data.paper.parse_attempts?.findLast?.(a => a.route === 'formulas');
const formulaNote = d => { const a = readFormulas(d); return a?.done ? `，公式 ${a.done}/${a.total} 由 SimpleTex 识别` : '' };
const skippedBar = d => {
  const lost = d.data.paper.parse_attempts?.flatMap?.(a => a.skipped_pages || []) || [];
  return lost.length ? `<p class="ptrans" role="note">${ic('eye', 15)}<span>第 ${lost.map(Number).join('、')} 页损坏，没有读出来，下面的正文缺这${lost.length > 1 ? '几' : '一'}页。</span></p>` : '';
};
function formulaBar(d) {
  const p = d.data.paper, n = d.data.artifacts.filter(b => b.kind === 'equation' && !b.latex && b.media_id).length, a = readFormulas(d);
  if (p.parser !== 'pdf_layout' || !n || a?.done) return '';
  return `<p class="ptrans" ${a?.result === 'key_rejected' ? 'role="alert"' : ''}>${ic('eye', 15)}<span>${a?.result === 'key_rejected' ? 'SimpleTex 拒绝了保存的令牌，公式还是图片。' : `${n} 个公式还是图片，识别后可以选中、复制和提问。`}</span><button class="btn sm2" data-pa="formulaKey">${a?.result === 'key_rejected' ? '更换令牌' : '识别公式'}</button></p>`;
}
async function formulaKey() {
  let has;
  try { has = (await API.get(base + '/formula-key')).configured } catch { return toast('没有读出来，请重试') }
  const d = doc(), again = d?.data?.paper.parser === 'pdf_layout';
  const el = dialog('公式识别', `<p class="small">PDF 里的公式会发给 SimpleTex 识别成 LaTeX，只发公式那一小块图片。令牌在 <a href="https://simpletex.cn/user/center" target="_blank" rel="noopener">simpletex.cn 用户中心</a> 创建，加密保存，保存后不再显示。</p>
    <label>用户授权令牌${has ? '（已保存，填写新的会替换）' : ''}<input class="field" type="password" name="key" autocomplete="off" spellcheck="false" maxlength="200" placeholder="${has ? '••••••••' : ''}"></label>
    ${again ? '<label class="pcheck"><input type="checkbox" name="again" checked>重新解析这篇论文（批注会保留）</label>' : ''}<p class="small bad" role="alert" hidden></p><footer>${has ? '<button type="button" class="btn" data-drop>停用</button>' : ''}<button class="btn primary">${has && again ? '确定' : '保存'}</button></footer>`, async el => {
    const f = el.querySelector('form').elements, key = f.key.value.trim(), bad = el.querySelector('[role=alert]'), go = el.querySelector('.btn.primary');
    if (!key && !(has && f.again?.checked)) return f.key.focus();
    go.disabled = true;
    try { if (key) await send('PUT', '/formula-key', {key}) }
    catch (e) { go.disabled = false; bad.hidden = false; bad.textContent = e.status === 422 ? '这不像 SimpleTex 的令牌，请重新复制。' : '没有保存，请重试。'; return }
    el.close();
    if (f.again?.checked) await ACT.reparse(); else toast('已保存，之后导入的 PDF 会识别公式');
  });
  el.querySelector('[data-drop]')?.addEventListener('click', async () => { try { await send('PUT', '/formula-key', {key:null}); el.close(); toast('已停用公式识别') } catch { toast('没有停用，请重试') } });
}
function translationBar(d) {
  const {translated:n, translatable:all} = d.data;
  if (!view.zh || !all || n >= all) return '';
  const busy = working(d, 'translate'), auto = view.auto && bots().length;
  return `<div class="ptrans">${ic('lang', 15)}<span>已译 ${n} / ${all} 段${auto && !busy ? '，读到哪译到哪' : ''}</span><i class="prbar" style="--p:${Math.round(n / all * 100)}%"></i>${delegateButton(d, 'translate', '翻译全文')}</div>`;
}
let paintTurn = 0;
function paintReader(root, d) {
  if (!d.order) index(d);
  const p = d.data.paper, top = box()?.scrollTop, turn = ++paintTurn, first = 60;
  const typed = [...root.querySelectorAll('[data-pform]:not([data-pform="new"])')].map(f => [f.dataset.pform + (f.dataset.id || ''), [...f.querySelectorAll('textarea,input,select')].map(x => x.value)]);
  const focus = root.contains(document.activeElement) && document.activeElement.closest('[data-pform]')?.dataset.pform;
  const head = `<h1>${plainRich(d, p.title)}</h1><p class="paper-meta">${esc(p.authors.slice(0, 12).join('、') + (p.authors.length > 12 ? ' 等' : ''))}</p>
    <p class="paper-meta">${[p.venue, p.year, p.page_count && p.page_count + ' 页', p.arxiv_id && `<a href="https://arxiv.org/abs/${encodeURI(p.arxiv_id)}" target="_blank" rel="noopener">arXiv:${esc(p.arxiv_id)}</a>`, '解析：' + (PARSER[p.parser] || '未知') + formulaNote(d)].filter(Boolean).join(' · ')}</p>
    ${['pending', 'parsing'].includes(p.parse_status) ? '<p class="ptrans" role="status"><span class="dotpulse"></span> 正在重新解析，现在显示的是上一版。</p>' : p.parse_status === 'failed' ? `<p class="ptrans" role="alert">重新解析没有成功：${esc(ERR[p.parse_error] || '出错了。')}显示的是上一版。</p>` : ''}${skippedBar(d)}${formulaBar(d)}${translationBar(d)}${briefHtml(d)}`;
  const parts = d.blocks.map(b => () => blockHtml(d, b));
  const sideTop = root.querySelector('.slist')?.scrollTop;
  // Long papers fill in after the first screen, so opening one never blocks typing or scrolling.
  // A redraw of an open reader is done in one go: its height must not collapse under the reader.
  const now = root.querySelector('.paper2') && !d.fresh ? parts.length : first;
  d.fresh = false;
  setFrame(root, readerFrame(d, head + parts.slice(0, now).map(f => f()).join('')));
  const page = root.querySelector('.paper2');
  if (sideTop) root.querySelector('.slist').scrollTop = sideTop;
  for (const [key, values] of typed) for (const f of root.querySelectorAll('[data-pform]')) if (f.dataset.pform + (f.dataset.id || '') === key) {
    f.querySelectorAll('textarea,input,select').forEach((x, i) => { x.value = values[i] ?? x.value });
    if (f.dataset.pform === focus) f.querySelector('textarea,input')?.focus({preventScroll:true});
  }
  if (top) box().scrollTop = top;
  let i = now;
  const end = () => { if (d.error && !d.done) page.insertAdjacentHTML('beforeend', uiState('error', '后面的内容没有加载出来', {compact:true, hint:d.error, action:'<button class="btn sm2" data-pa="rest">重试</button>'})); if (d.done) { page.insertAdjacentHTML('beforeend', endHtml(d)); clearTimeout(d.soon); d.soon = setTimeout(ahead, 600) } spread(page); spy() };
  const more = () => {
    if (turn !== paintTurn || !page.isConnected) return;
    page.insertAdjacentHTML('beforeend', parts.slice(i, i + 40).map(f => f()).join(''));
    i += 40;
    if (st.goal2) { const el = find(st.goal2); if (el) { const [g, quiet] = [st.goal2, st.quiet]; st.goal2 = null; jump(g, quiet) } }
    if (i < parts.length) setTimeout(more); else end();
  };
  spread(page);
  if (i < parts.length) setTimeout(more); else end();
}
// Notes in the margin start beside their paragraph; push one down when the one above is taller.
let spreading = 0;
const resized = new ResizeObserver(() => { cancelAnimationFrame(spreading); spreading = requestAnimationFrame(layoutNotes) });
function spread(page) {
  resized.disconnect(); resized.observe(page);
  page.querySelectorAll('.cmside').forEach(x => resized.observe(x));
  layoutNotes();
}
function layoutNotes() {
  const all = [...(roots.paper?.querySelectorAll('.paper2 .cmside') || [])];
  const margin = all[0] && getComputedStyle(all[0]).position === 'absolute';
  let floor = -Infinity;
  const at = margin ? all.map(x => [x.parentElement.getBoundingClientRect().top + 6, x.offsetHeight]) : [];
  all.forEach((x, i) => {
    if (!margin) { x.style.top = ''; return }
    const down = Math.max(0, floor - at[i][0]);
    x.style.top = 6 + down + 'px'; floor = at[i][0] + down + at[i][1] + 10;
  });
}
function endHtml(d) {
  const claims = (d.keys || []).filter(k => k.category === 'claim' && k.status === 'accepted');
  return `<footer class="pend"><b>${d.data.paper.reading_status === 'read' ? '这篇已读' : '读完了？'}</b><span class="pacts2">${d.data.paper.reading_status === 'read' ? '' : '<button class="btn primary sm2" data-pa="status" data-v="read">标为已读</button>'}
    ${claims.length ? `<button class="btn sm2" data-pa="verifyAll">把 ${claims.length} 条核心观点加入核验</button>` : ''}<button class="btn sm2" data-pa="learnAll">把重点加入学习</button></span></footer>`;
}
const find = anchor => roots.paper?.querySelector(`#p-${CSS.escape(anchor)}`);
function jump(anchor, quiet) {
  const el = find(anchor), body = box();
  if (!el || !body) { st.goal2 = anchor; st.quiet = quiet; return }
  const top = el.getBoundingClientRect().top - body.getBoundingClientRect().top + body.scrollTop - 64;
  body.scrollTo({top, behavior:quiet || matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
  if (quiet) return;
  el.classList.remove('flash'); void el.offsetWidth; el.classList.add('flash');
}

/* ---------- where the reader is ---------- */
function spy() {
  const body = box(), d = doc(), root = roots.paper;
  if (!body || !d?.data?.paper.structure_version || !root.isConnected) return;
  const line = body.getBoundingClientRect().top + 110;
  let sec = null, last = null;
  for (const el of root.querySelectorAll('.paper2 [data-b]')) {
    if (el.getBoundingClientRect().top > line) break;
    last = el.dataset.b;
    if (el.classList.contains('psec')) sec = last;
  }
  root.querySelectorAll('.slist .ti').forEach(x => x.classList.toggle('on', x.dataset.sec === (sec || d.data.headings[0]?.anchor)));
  const done = Math.min(1, body.scrollTop / Math.max(1, body.scrollHeight - body.clientHeight));
  const bar = root.querySelector('.rprog i'); if (bar) bar.style.width = done * 100 + '%';
  return {last, done};
}
document.addEventListener('scroll', e => {
  if (e.target !== box() || !doc()) return;
  const d = doc(), where = spy();
  d.top = e.target.scrollTop;
  if (!where?.last || !d.placed && d.data.reading.last_anchor) return;
  clearTimeout(st.saver);
  const id = st.open;
  st.pendingReading = () => {
    const progress = Math.max(where.done, 0);
    if (Math.abs(progress - d.data.reading.progress) < .01 && where.last === d.data.reading.last_anchor) return;
    d.data.reading = {...d.data.reading, last_anchor:where.last, progress};
    const row = st.list?.find(p => p.id === id); if (row) Object.assign(row, {progress, read_at:new Date().toISOString()});
    return send('PUT', `/${id}/reading-state`, {last_anchor:where.last, progress}).catch(() => {});
  };
  st.saver = setTimeout(() => { flushReading(); ahead() }, 1200);
}, true);
function flushReading() {
  clearTimeout(st.saver);
  const save = st.pendingReading;
  st.pendingReading = null;
  return save?.();
}
addEventListener('pagehide', flushReading);

/* ---------- selection ---------- */
const element = n => n?.nodeType === 1 ? n : n?.parentElement;
// The words of a range with its formulas as LaTeX; a rendered formula has no readable text of its own.
function sourceOf(r) {
  const whole = element(r.commonAncestorContainer)?.closest('[data-tex]');
  if (whole) return `$${whole.dataset.tex}$`;
  const part = r.cloneContents();
  part.querySelectorAll('[data-tex]').forEach(x => { x.textContent = `$${x.dataset.tex}$` });
  part.querySelectorAll('.cmside,.pacts,.ptools,.pdraft,.cmn').forEach(x => x.remove());
  return part.textContent.replace(/\s+/g, ' ').trim();
}
function picked() {
  const sel = getSelection();
  if (!sel.rangeCount || sel.isCollapsed) return null;
  const r = sel.getRangeAt(0), host = n => element(n)?.closest('.en[data-text]');
  const block = host(r.startContainer), d = doc(), rect = r.getBoundingClientRect();
  if (!d?.order || !roots.paper?.querySelector('.paper2')?.contains(r.startContainer)) return null;
  if (!block) {
    // A translation, caption or formula: the question belongs to its paragraph.
    if (element(r.startContainer).closest('.cmside,.pdraft')) return null;
    const anchor = element(r.startContainer).closest('[data-b]')?.dataset.b, quote = sourceOf(r).slice(0, 600);
    return anchor && quote ? {anchor, quote, loose:true, rect} : null;
  }
  const b = d.blocks[d.order.get(block.dataset.text)];
  const spot = (node, offset, end) => {
    const cell = element(node).closest('[data-o]');
    if (!cell || !block.contains(cell)) return null;
    if (cell.dataset.tex || 'plain' in cell.dataset) return +(end ? cell.dataset.e : cell.dataset.o);
    const before = document.createRange(); before.selectNodeContents(cell); before.setEnd(node, offset);
    return Math.min(+cell.dataset.e, +cell.dataset.o + before.toString().length);
  };
  let s = spot(r.startContainer, r.startOffset, false);
  // A drag that ends in the next paragraph keeps the part inside the first one.
  let e = host(r.endContainer) === block ? spot(r.endContainer, r.endOffset, true) : b.text.length;
  if (s === null || e === null || e <= s) return null;
  while (s < e && /\s/.test(b.text[s])) s++;
  while (e > s && /\s/.test(b.text[e - 1])) e--;
  if (e <= s || e - s > 2000) return null;
  return {anchor:b.anchor, start:cp(b.text, s), end:cp(b.text, e), quote:b.text.slice(s, e), rect};
}
function selectionBar() {
  document.getElementById('ppick')?.remove();
  const p = picked();
  if (!p || document.querySelector('dialog[open]')) return quiet(false);
  quiet(true);
  const bar = document.createElement('div');
  bar.id = 'ppick'; bar.className = 'selbar'; bar.setAttribute('role', 'toolbar'); bar.setAttribute('aria-label', '选中文字的操作');
  bar.innerHTML = `<button class="primary" data-v="ask">${ic('ask', 14)}问</button><button data-v="explain">解释</button><button data-v="comment">${ic('comment', 14)}批注</button>${p.loose ? '' : '<button data-v="highlight">高亮</button><button data-v="key">重点</button>'}<button data-v="learn">加入学习</button><button data-v="note">${ic('bulb', 14)}记进研究库</button><button data-v="ref" title="复制引用，粘贴到任意正文里">复制引用</button>`;
  document.body.append(bar);
  const above = p.rect.top - 48, top = above > 60 ? above : Math.min(innerHeight - 48, p.rect.bottom + 8);
  bar.style.cssText = `position:fixed;margin:0;z-index:80;left:${Math.max(8, Math.min(innerWidth - bar.offsetWidth - 8, p.rect.left))}px;top:${top}px`;
  bar.onmousedown = e => e.preventDefault();
  bar.onclick = e => {
    const v = e.target.closest('button')?.dataset.v;
    if (!v) return;
    bar.remove(); quiet(false);
    const {rect, loose, ...part} = p;
    if (v === 'ask') openAsk(part);
    if (v === 'explain') openAsk(part, '解释这段');
    if (v === 'comment') draft(part);
    if (v === 'highlight') void addMark({...part, kind:'highlight'});
    if (v === 'key') chooseKey(part);
    if (v === 'learn') void toLearning([part]);
    if (v === 'note') toLibrary(part);
    if (v === 'ref') void navigator.clipboard?.writeText(`[[paper:${doc().data.paper.id}#${part.anchor}]]`).then(() => toast('已复制引用，粘贴到文档、发现或对话里就会连到这一段'), () => toast('没能复制'));
    getSelection().removeAllRanges();
  };
}
/* Browser add-ons put their own buttons over a selection. Inside the paper the selection belongs to
 * the reader: its events stop here before an add-on on the page hears them, and whatever an add-on
 * attaches to the page stays hidden while text is selected. */
let inside = false, watching = null;
const ours = el => el.id === 'ppick' || el.matches('dialog,script,style,link');
const foreign = el => !ours(el) && (el.parentElement !== document.body || el.tagName.includes('-') || !!el.shadowRoot || !el.firstElementChild && !el.textContent.trim());
const hide = el => { if (el.nodeType === 1 && !el.matches('head,body')) el.setAttribute('data-outsider', '') };
function quiet(on) {
  if (!on) { watching?.disconnect(); watching = null; document.querySelectorAll('[data-outsider]').forEach(x => x.removeAttribute('data-outsider')); return }
  if (watching) return;
  [...document.documentElement.children, ...document.body.children].forEach(x => { if (foreign(x)) hide(x) });
  watching = new MutationObserver(all => { for (const m of all) for (const x of m.addedNodes) if (x.nodeType === 1 && !ours(x)) hide(x) });
  watching.observe(document.documentElement, {childList:true}); watching.observe(document.body, {childList:true});
}
const inPaper = n => !!element(n)?.closest?.('[data-papers="paper"] .paper2');
for (const type of ['pointerdown', 'mousedown', 'touchstart']) addEventListener(type, e => {
  if (e.target.closest?.('#ppick')) return;
  inside = inPaper(e.target);
  if (type === 'mousedown' || type === 'touchstart') { document.getElementById('ppick')?.remove(); quiet(false) }
}, true);
for (const type of ['mouseup', 'pointerup', 'touchend', 'selectionchange', 'dblclick', 'contextmenu']) addEventListener(type, e => {
  const sel = getSelection();
  if (!inside || sel.isCollapsed || !inPaper(sel.anchorNode)) return;
  if (type === 'contextmenu') return e.stopImmediatePropagation();   // The browser's own menu still opens.
  e.stopImmediatePropagation();
  if (type === 'mouseup' || type === 'touchend') setTimeout(selectionBar);
}, true);
document.addEventListener('keyup', e => { if ((e.shiftKey || e.key === 'Shift') && inPaper(getSelection().anchorNode)) selectionBar() });
document.addEventListener('scroll', () => { if (document.getElementById('ppick') && !picked()) { document.getElementById('ppick').remove(); quiet(false) } }, true);

/* ---------- marks ---------- */
function changed(d) { index(d); st.notes = null; const row = st.list?.find(p => p.id === d.data.paper.id);
  if (row) Object.assign(row, {keys:d.keys.filter(k => k.status === 'accepted').length, proposed:d.keys.filter(k => k.status === 'proposed').length, comments:d.comments.length});
  if (st.open === d.data.paper.id) paint(); if (visible('notes')) void readNotes() }
async function change(work, fail = '没有保存，请重试') {
  const now = st, d = doc();
  try { const got = await work(d); if (now === st) changed(d); return got ?? true }
  catch (e) {
    if (now !== st) return null;
    toast(e.status === 409 ? '内容在别处改过了，请核对后重试' : fail);
    if ([404, 409].includes(e.status)) await readDoc(d.data.paper.id);
    return null;
  }
}
const swap = (d, m) => { const i = d.marks.findIndex(x => x.id === m.id); if (i < 0) d.marks.push(m); else d.marks[i] = m };
async function writeMark(d, id, body) {
  const path = `/${d.data.paper.id}/marks`;
  const mark = id ? await send('PATCH', path + '/' + id, {version:d.marks.find(x => x.id === id).version, ...body}) :
    await send('POST', path, body);
  swap(d, mark);
  return mark;
}
const addMark = body => change(d => writeMark(d, null, body));
const editMark = (id, body) => change(d => writeMark(d, id, body));
const dropMark = id => change(async d => { await send('DELETE', `/${d.data.paper.id}/marks/${id}`); d.marks = d.marks.filter(m => m.id !== id) }, '没有删除，请重试');
function discardDraft(d, draft) {
  const {body, ...target} = draft;
  d.drafts.delete(JSON.stringify(target));
}
function draft(part) {
  const drafts = doc().drafts ??= new Map();
  const target = {anchor:part.anchor, start:part.start ?? null, end:part.end ?? null, quote:part.quote || ''};
  const key = JSON.stringify(target);
  st.edit = drafts.get(key) || {...target, body:part.body || ''};
  drafts.set(key, st.edit);
  paint();
  const f = roots.paper.querySelector('[data-pform="new"]');
  f?.scrollIntoView({block:'nearest'}); f?.querySelector('textarea').focus({preventScroll:true});
}
function dialog(title, body, submit) {
  const el = document.createElement('dialog');
  el.className = 'pdlg'; el.setAttribute('aria-label', title);
  el.innerHTML = `<form method="dialog"><header><h2>${esc(title)}</h2><button class="iconbtn sm" type="button" data-close aria-label="关闭">${ic('x', 15)}</button></header>${body}</form>`;
  document.body.append(el);
  el.querySelector('[data-close]').onclick = () => el.close();
  el.onclose = () => el.remove();
  el.querySelector('form').onsubmit = e => { e.preventDefault(); void submit(el) };
  el.showModal();
  return el;
}
function chooseKey(part) {
  dialog('标为重点', `<blockquote class="nq">${esc(part.quote.slice(0, 240))}</blockquote><label>类别<select class="field" name="category">${Object.entries(CAT).map(([c, [n]]) => `<option value="${c}">${n}</option>`).join('')}</select></label>
    <label>一句话概括<textarea class="cmta" name="summary" rows="2" maxlength="300" required></textarea></label><footer><button class="btn primary">标注</button></footer>`, async el => {
    const f = el.querySelector('form').elements, summary = f.summary.value.trim();
    if (!summary) return f.summary.focus();
    if (await addMark({...part, kind:'key', category:f.category.value, summary})) { el.close(); view.hl = true }
  });
}

/* ---------- the chat beside the paper (m33 §4.4) ----------
 * One lasting thread per paper. It sits in its own column, or floats and can be dragged and resized.
 * The element outlives redraws of the reader, so typing and scrolling are never interrupted. */
function bots() {
  const domain = LIVE.scope.research;
  return ['research-partner', 'paper-reader', 'reviewer', 'writer', 'study-coach'].map(slug => LIVE.bots.find(b => b.slug === slug && b.status === 'active' && domain &&
    b.projects?.some(x => x === domain || x.startsWith(domain + '/')))).filter(Boolean);
}
const chatKey = () => 'paper-chat:' + LIVE.uid;
const saved = () => { const all = load(chatKey(), {}); return all && typeof all === 'object' ? all : {} };
function remember(c) {
  const all = saved();
  delete all[c.paper];
  if (c.thread) all[c.paper] = {thread:c.thread, bot:c.bot, kept:c.kept};
  save(chatKey(), Object.fromEntries(Object.entries(all).slice(-40)));
}
function talk() {
  let c = st.chats.get(st.open);
  if (c || !st.open) return c;
  const old = saved()[st.open], list = bots();
  c = {paper:st.open, thread:isId(old?.thread) ? old.thread : null, kept:!!old?.kept, bot:list.find(b => b.id === old?.bot)?.id || list[0]?.id,
    turns:[], refs:[], draft:'', busy:false, error:'', reading:false};
  st.chats.set(st.open, c);
  if (c.thread) void readTalk(c);
  return c;
}
// Read an earlier thread back. The first message carries the quote in its own text.
const FIRST = /^关于《[^]*?》 (\S+?)「([^]*)」：([^]*)$/;
const WHOLE = '就整篇论文回答，不限于这一段。';
const words = m => (m.content || []).map(x => x.text || x.prompt || '').filter(Boolean).join('\n');
async function readTalk(c) {
  c.reading = true;
  try {
    const rows = await API.get(`/v1/conversations/${c.thread}/messages?limit=100`);
    const turns = [];
    for (const m of rows) {
      const text = words(m);
      if (m.author_kind === 'user') {
        const f = FIRST.exec(text);
        if (f) {
          const lines = f[3].split('\n'), n = lines.findIndex(x => x.startsWith('> ')), more = quoted(n < 0 ? '' : lines.slice(n).join('\n')).refs;
          const q = (n < 0 ? lines : lines.slice(0, n)).join('\n'), all = q.startsWith(WHOLE);
          turns.push({q:all ? q.slice(WHOLE.length) : q, refs:all ? [] : more[0]?.anchor === f[1] ? more : [{anchor:f[1], quote:f[2]}, ...more]});
        } else { const more = quoted(text); turns.push({q:more.q, refs:more.refs}) }
      } else if (m.author_kind === 'bot' && turns.length && text) turns.at(-1).a = (turns.at(-1).a ? turns.at(-1).a + '\n\n' : '') + text;
    }
    if (!c.turns.length) c.turns = turns.filter(t => t.a);
  } catch (e) { if ([403, 404, 410].includes(e.status) && !c.turns.length) { c.thread = null; c.kept = false; remember(c) } }
  c.reading = false;
  paintTalk();
}
// Quotes sent with a later question are written above it, one per line.
const quoteLine = r => `> ${r.anchor}「${(r.quote || label(doc(), r.anchor)).replace(/\s*\n\s*/g, ' ').slice(0, 600)}」`;
function quoted(text) {
  const refs = [], lines = text.split('\n');
  while (lines.length) { const m = /^> (\S+?)「(.*)」$/.exec(lines[0]); if (!m) break; refs.push({anchor:m[1], quote:m[2]}); lines.shift() }
  return {refs, q:lines.join('\n').trim()};
}
const POP = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><rect x="11" y="11" width="7" height="6" rx="1" fill="currentColor"/></svg>';
let held = false;
const wide = () => (roots.paper?.clientWidth || 0) >= 900;
const chatOn = () => S.fs === 'paper' ? view.chatFull !== false : !!view.chat;
const docked = () => view.chatMode !== 'float' && wide();
function setChat(on) { view[S.fs === 'paper' ? 'chatFull' : 'chat'] = on; saveView(); paint() }
function chatEl() {
  if (chat) return chat;
  chat = document.createElement('section');
  chat.className = 'pchat'; chat.setAttribute('aria-label', '论文对话');
  chat.innerHTML = `<i class="pcgrip" aria-hidden="true"></i><header><select aria-label="回答者"></select><span class="small muted" data-note></span>
      <button class="iconbtn sm" data-v="fresh" aria-label="新对话" title="新对话">${ic('plus', 15)}</button><button class="iconbtn sm" data-v="mode"></button><button class="iconbtn sm" data-v="close" aria-label="收起对话" title="收起对话">${ic('x', 15)}</button></header>
    <div class="pclist" aria-live="polite" tabindex="-1"></div><div class="pcrefs"></div><div class="pcquick"></div>
    <form><textarea rows="1" maxlength="1000" aria-label="问题"></textarea><button class="send" aria-label="提问">${ic('up', 15, 2)}</button></form>`;
  const input = chat.querySelector('textarea');
  input.oninput = () => { const c = talk(); if (c) c.draft = input.value; grow(input) };
  input.onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); void ask() } };
  input.onfocus = () => { held = true };
  chat.querySelector('form').onsubmit = e => { e.preventDefault(); void ask() };
  chat.querySelector('select').onchange = e => { const c = talk(); Object.assign(c, {bot:e.target.value, thread:null, kept:false, turns:[], error:''}); remember(c); paintTalk() };
  chat.onclick = e => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.to) return jump(b.dataset.to);
    if (b.dataset.v) void chatAct(b.dataset.v, b);
  };
  chat.addEventListener('keydown', e => { if (e.key === 'Escape' && !e.isComposing) { e.preventDefault(); e.stopPropagation(); setChat(false) } });
  chat.addEventListener('pointerdown', dragChat);
  return chat;
}
const grow = el => { el.style.height = 'auto'; el.style.height = Math.min(140, el.scrollHeight) + 'px' };
// Put the chat where it belongs after the reader was drawn or moved.
function placeChat() {
  const root = roots.paper, reader = root?.querySelector(':scope > .reader'), d = doc();
  if (!reader || !d?.data?.paper.structure_version || !chatOn()) { chat?.remove(); reader?.classList.remove('withchat'); return }
  const el = chatEl(), dock = docked(), home = dock ? reader.querySelector('.rbody') : root, list = el.querySelector('.pclist'), top = list.scrollTop;
  reader.classList.toggle('withchat', dock);
  if (el.parentElement !== home) home.append(el);
  el.classList.toggle('float', !dock);
  if (dock) { if (el.matches(':popover-open')) el.hidePopover(); el.removeAttribute('popover'); el.style.cssText = `width:${chatWidth(root.clientWidth)}px` }
  else { el.setAttribute('popover', 'manual'); if (!el.matches(':popover-open')) el.showPopover(); boxChat() }
  if (el.paper !== st.open) paintTalk(); else { list.scrollTop = top; tools() }
  if (held && document.activeElement === document.body) el.querySelector('textarea').focus({preventScroll:true});
}
const chatWidth = room => Math.max(300, Math.min(view.chatW || 380, 720, room - 480));
function boxChat() {
  const b = view.chatBox || {}, w = Math.min(b.w || 400, innerWidth - 16), h = Math.min(b.h || 520, innerHeight - 16);
  const x = Math.max(8, Math.min(innerWidth - w - 8, b.x ?? innerWidth - w - 24)), y = Math.max(8, Math.min(innerHeight - h - 8, b.y ?? innerHeight - h - 24));
  chat.style.cssText = `width:${w}px;height:${h}px;left:${x}px;top:${y}px`;
}
function dragChat(e) {
  const grip = e.target.closest('.pcgrip'), float = chat.classList.contains('float');
  if (e.button || !(grip || float && e.target.closest('header') && !e.target.closest('button,select'))) return;
  e.preventDefault();
  const r = chat.getBoundingClientRect(), from = [e.clientX, e.clientY], target = grip || e.target.closest('header');
  target.setPointerCapture(e.pointerId);
  const move = ev => {
    const dx = ev.clientX - from[0], dy = ev.clientY - from[1];
    if (!float) { view.chatW = Math.round(r.width - dx); chat.style.width = chatWidth(roots.paper.clientWidth) + 'px'; return }
    view.chatBox = grip ? {x:Math.min(r.left + dx, r.right - 300), y:Math.min(r.top + dy, r.bottom - 280), w:Math.max(300, r.width - dx), h:Math.max(280, r.height - dy)} :
      {x:r.left + dx, y:r.top + dy, w:r.width, h:r.height};
    boxChat();
  };
  const done = () => { target.removeEventListener('pointermove', move); saveView() };
  target.addEventListener('pointermove', move);
  for (const t of ['pointerup', 'pointercancel']) target.addEventListener(t, done, {once:true});
}
addEventListener('resize', () => { if (chat?.isConnected) placeChat() });
addEventListener('pointerdown', e => { if (!e.target.closest?.('.pchat')) held = false }, true);

// An answer is light Markdown with formulas; paragraph numbers of this paper become links.
const ANCHOR = /(?:s-[a-z0-9]+(?:-[a-z0-9]+)*(?:\.p\d+)?|(?:fig|tab|eq|ref)-[a-z0-9]+)/;
function line(d, text) {
  const math = text.replace(/\\\(([^]*?)\\\)/g, (_, t) => `$${t}$`);
  return tokens(math).map(t => {
    if (t.plain) return t.plain;
    if (t.tex) return plainRich(d, math.slice(t.s, t.e), false);
    return linked(d, math.slice(t.s, t.e)).replace(/`([^`<>]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
      .replace(new RegExp(`(<code>)?(?<![\\w-])(${ANCHOR.source})(?![\\w-])(</code>)?`, 'g'), (all, a, to) => d.order?.has(to) ? `<button class="pref" data-to="${to}">${esc(spotName(d, to))}</button>` : all);
  }).join('');
}
function prose(d, text) {
  let out = '', list = '', code = null;
  const close = () => { if (list) { out += `</${list}>`; list = '' } };
  const body = text.replace(/(?:\$\$|\\\[)([^]*?)(?:\$\$|\\\])/g, (_, t) => `\n\u0001${t.trim().replace(/\n/g, ' ')}\n`);
  for (const raw of body.split('\n')) {
    if (/^\s*```/.test(raw)) { close(); if (code === null) code = ''; else { out += `<pre><code>${esc(code)}</code></pre>`; code = null } continue }
    if (code !== null) { code += raw + '\n'; continue }
    const item = /^\s*(?:([-*•])|\d+[.、)])\s+(.*)$/.exec(raw), head = /^#{1,6}\s+(.*)$/.exec(raw);
    if (raw[0] === '\u0001') { close(); const [h, ok] = tex(raw.slice(1), true); out += `<div class="pdisp${ok ? ' katexed' : ''}" data-tex="${esc(raw.slice(1))}" data-display="1">${h}</div>` }
    else if (item) { const kind = item[1] ? 'ul' : 'ol'; if (list !== kind) { close(); out += `<${kind}>`; list = kind } out += `<li>${line(d, item[2])}</li>` }
    else { close(); if (head) out += `<h5>${line(d, head[1])}</h5>`; else if (raw.trim()) out += `<p>${line(d, raw)}</p>` }
  }
  close();
  if (code !== null) out += `<pre><code>${esc(code)}</code></pre>`;
  return out;
}
// Where a quote comes from, short enough for a chip: §3.2 ¶4.
function spotName(d, anchor) {
  const m = /^(s-[^.]+)\.p(\d+)$/.exec(anchor), head = m && d.blocks[d.order?.get(m[1])];
  return !m ? label(d, anchor).slice(0, 26) : (head?.section_no ? '§' + head.section_no : head ? head.text.replace(/\$/g, '').slice(0, 18) : '§' + m[1].slice(2).replace(/-/g, '.')) + ' ¶' + m[2];
}
const refHtml = (d, r, i = -1) => `<div class="pcq"><button data-to="${esc(r.anchor)}" title="跳到原文"><small>${esc(spotName(d, r.anchor))}</small>${plainRich(d, clip(r.quote || ''), false)}</button>${i < 0 ? '' : `<button class="iconbtn sm" data-v="unref" data-i="${i}" aria-label="去掉这段引用">${ic('x', 12)}</button>`}</div>`;
// Cut a long quote without splitting a formula.
function clip(text, room = 220) { let out = ''; for (const t of tokens(text)) { out += text.slice(t.s, t.e); if (out.length > room) return t.tex ? out + '…' : out.slice(0, room) + '…' } return out }
function tools() {
  const b = chat.querySelector('[data-v=mode]'), dock = docked(), name = dock ? '改为浮窗' : '停靠到右侧';
  b.hidden = !wide(); b.title = name; b.setAttribute('aria-label', name); b.innerHTML = dock ? POP : ic('splitR', 15);
}
function paintTalk() {
  const c = talk(), d = doc();
  if (!chat || !c || !d) return;
  chat.paper = st.open;
  const list = chat.querySelector('.pclist'), end = list.scrollHeight - list.scrollTop - list.clientHeight < 60, off = c.busy || !c.bot;
  tools();
  const pick = chat.querySelector('select');
  pick.innerHTML = bots().map(b => `<option value="${b.id}" ${b.id === c.bot ? 'selected' : ''}>${esc(b.name)}</option>`).join('');
  pick.disabled = off;
  chat.querySelector('[data-note]').innerHTML = c.turns.some(t => t.a) ? c.kept ? '已存为会话' : '<button class="link" data-v="keep" title="不保存的对话 7 天后清理">存为会话</button>' : '';
  list.innerHTML = c.turns.map((t, i) => `<div class="pcme">${(t.refs || []).map(r => refHtml(d, r)).join('')}<p>${esc(t.q)}</p></div>${t.a ? `<div class="pca">${prose(d, t.a)}<span class="pcacts">${[['mark', 'comment', '存为批注'], ['learn', 'cards', '加入学习'], ['copy', 'copy', '复制']].map(([v, icon, n]) => `<button data-v="${v}" data-i="${i}">${ic(icon, 12)}${n}</button>`).join('')}</span></div>` : ''}`).join('') +
    (c.busy ? '<p class="muted small"><span class="dotpulse"></span> 正在看原文…</p>' : '') + (c.error ? `<p class="small bad" role="alert">${esc(c.error)}</p>` : '') ||
    (c.bot ? c.reading ? '<p class="muted small">正在读取对话…</p>' : `<div class="pcblank">${ic('chat', 22)}<b>问问这篇论文</b><span>选中正文、公式或图表，点「问」就会带到这里。</span>${['这篇解决了什么问题？', '方法的关键步骤是什么？', '实验说明了什么，有哪些局限？'].map(q => `<button data-v="say">${q}</button>`).join('')}</div>` :
      '<p class="small">科研工作面还没有可用的 Bot，请先在设置里添加研究伙伴。</p>');
  if (end || c.jump) { list.scrollTop = list.scrollHeight; c.jump = false }
  chat.querySelector('.pcrefs').innerHTML = c.refs.map((r, i) => refHtml(d, r, i)).join('');
  const eq = c.refs.some(r => r.anchor.startsWith('eq-'));
  chat.querySelector('.pcquick').innerHTML = c.refs.length && !off ? (eq ? ['解释每个符号', '推导这个公式'] : ['解释这段', '举个例子', '和全文的关系']).map(q => `<button data-v="say">${q}</button>`).join('') : '';
  const input = chat.querySelector('textarea');
  if (input.value !== c.draft) input.value = c.draft;
  input.disabled = !c.bot; input.placeholder = c.refs.length ? '这里是什么意思？' : c.turns.length ? '继续问…' : '问这篇论文…';
  chat.querySelector('.send').disabled = off;
  grow(input);
}
function openAsk(part, question) {
  const c = talk(), {anchor, start = null, end = null, quote = '', whole = false} = part;
  if (!c) return;
  if (!c.refs.some(r => r.anchor === anchor && r.quote === quote)) c.refs = [...c.refs, {anchor, start, end, quote, whole}].slice(-5);
  c.error = '';
  if (chatOn()) placeChat(); else setChat(true);
  paintTalk();
  if (question && !c.busy) return void ask(question);
  chat.querySelector('textarea').focus({preventScroll:true});
}
// Without a selection the question belongs to where the reader is.
const hereNow = d => d.order.has(spy()?.last) ? spy().last : d.blocks.find(b => b.kind === 'para')?.anchor || d.blocks[0]?.anchor;
async function ask(text) {
  const c = talk(), d = doc(), q = (text || c.draft).trim() || (c.refs.length ? '这里是什么意思？' : '');
  if (c.busy || !c.bot || !q) return;
  const now = st, refs = c.refs, first = !c.thread, live = () => now === st && st.chats.get(c.paper) === c && c.turns.at(-1) === turn;
  const turn = {q, refs};
  c.busy = true; c.error = ''; c.refs = []; if (!text || text === c.draft) c.draft = ''; c.turns.push(turn); c.jump = true; paintTalk();
  try {
    let sent;
    if (first) {
      const r = refs[0] || {anchor:hereNow(d), start:null, end:null}, exact = r.start !== null;
      // Text that is not a stretch of the original (a translation, a caption) travels with the question.
      const extra = [...(!exact && r.quote && !r.whole ? [r] : []), ...refs.slice(1)].map(quoteLine).join('\n');
      const made = await send('POST', `/${c.paper}/ask`, {bot_id:c.bot, anchor:r.anchor, start:r.start, end:r.end, quote:exact ? r.quote : '',
        question:((refs.length ? '' : WHOLE) + q + (extra ? '\n' + extra : '')).slice(0, 1000)});
      c.thread = made.conversation_id; sent = made.message_id; remember(c);
    } else sent = (await API.post(`/v1/conversations/${c.thread}/messages`, {content:[{type:'text', text:[...refs.map(quoteLine), q].join('\n')}]})).id;
    const until = Date.now() + 180000;
    for (;;) {
      if (Date.now() > until) throw {status:504};
      await new Promise(ok => setTimeout(ok, 1500));
      if (!live()) return;
      const rows = await API.get(`/v1/conversations/${c.thread}/messages?limit=50`);
      const i = rows.findIndex(m => m.id === sent), reply = i < 0 ? null : rows.slice(i + 1).find(m => m.author_kind === 'bot');
      if (reply?.status === 'failed') throw {};
      if (reply?.status === 'complete') { turn.a = words(reply) || '（没有文字回答）'; break }
    }
  } catch (e) {
    if (!live()) return;
    c.turns.pop(); c.draft ||= q; c.refs = refs;
    if (e.status === 404 && !first) { c.thread = null; c.kept = false; remember(c) }
    c.error = e.status === 429 ? '问得太快了，请稍等一分钟。' : e.status === 504 ? '还没有等到回答，可以稍后再问。' : e.status === 422 ? '原文已经变化，请重新选中再问。' : e.status === 404 && !first ? '上次的对话已经清理，再发一次会开始新对话。' : '没有得到回答，请重试。';
  }
  c.busy = false; c.jump = true;
  if (now === st && st.open === c.paper) paintTalk();
}
async function chatAct(v, b) {
  const c = talk(), t = c.turns[b.dataset.i], part = t?.refs?.[0] || {anchor:hereNow(doc())};
  if (v === 'close') return setChat(false);
  if (v === 'mode') { view.chatMode = docked() ? 'float' : 'dock'; saveView(); return placeChat() }
  if (v === 'unref') { c.refs.splice(b.dataset.i, 1); return paintTalk() }
  if (v === 'say') return ask(b.textContent);
  if (v === 'fresh') { Object.assign(c, {thread:null, kept:false, turns:[], busy:false, error:''}); remember(c); paintTalk(); return chat.querySelector('textarea').focus({preventScroll:true}) }
  if (v === 'mark') return draft({...part, body:t.q + '\n' + t.a});
  if (v === 'learn') return toLearning([part], t.q + '\n' + t.a);
  if (v === 'copy') return navigator.clipboard?.writeText(t.a).then(() => toast('已复制'), () => toast('没能复制'));
  if (v === 'keep') try { await API.post(`/v1/conversations/${c.thread}/keep`, {}); c.kept = true; remember(c); paintTalk(); toast('已存为会话') } catch { toast('没能保存，可能已过期') }
}
const WORK = {keys:'标重点', translate:'翻译'};
const WORK_ERR = {usage_limit:'用量到上限了', model_unavailable:'模型暂时不可用，请检查「设置 → 模型」', bot_unavailable:'Bot 已暂停或没有写入权限', timeout:'时间太长，已保存完成的部分', too_many:'这篇的标注太多了', nothing_usable:'模型返回的内容没通过核对，没有保存'};
const working = (d, task) => { const a = d.data?.paper.assist?.[task]; return a?.status === 'running' && Date.now() - Date.parse(a.at) < 15 * 60000 ? a : null };
/* Translate a little ahead of the reader, and mark the key points of a paper nobody marked yet. */
const NEAR = 8;
function ahead() {
  const d = doc();
  if (!view.auto || !d?.done || !d.order || !visible('paper') || document.visibilityState !== 'visible' || !bots().length || d.data.paper.parse_status !== 'ready') return;
  const assist = d.data.paper.assist || {}, failed = t => assist[t]?.status === 'failed' && Date.now() - Date.parse(assist[t].at) < 600000;
  d.tried ??= new Set();
  if (!assist.keys && !d.keys.length && !d.tried.has('keys')) { d.tried.add('keys'); void delegate(d, 'keys', {}, true) }
  if (!view.zh || working(d, 'translate') || failed('translate')) return;
  const from = d.order.get(spy()?.last) ?? 0, near = d.blocks.slice(from).filter(b => b.kind === 'para').slice(0, NEAR).filter(b => !b.translation && !d.tried.has(b.anchor));
  if (!near.length) return;
  near.forEach(b => d.tried.add(b.anchor));   // A part the bot left out is not asked for again.
  void delegate(d, 'translate', {anchor:near[0].anchor}, true);
}
async function delegate(d, task, more = {}, quiet = false) {
  const list = bots();
  if (!list.length || working(d, task)) return;
  // Parsing, key points and translation are the paper reader's standing duties.
  const bot = list.find(b => b.slug === 'paper-reader') || list[0], now = st;
  try {
    const paper = await send('POST', `/${d.data.paper.id}/delegate`, {bot_id:bot.id, task, ...more});
    if (now !== st) return;
    d.data.paper = paper;
    if (!roots.paper.querySelector('[data-pform]')) paint();
    follow(d);
  } catch (e) { if (!quiet) toast(e.status === 429 ? '交代得太频繁了，请稍等' : e.status === 409 ? '现在不需要这样做，或 Bot 已暂停' : '没有交给 ' + bot.name + '，请重试') }
}
// While a bot works on the open paper, show each part as it is saved.
function follow(d) {
  clearTimeout(d.follow);
  if (!Object.keys(WORK).some(t => working(d, t))) return;
  const now = st, id = d.data.paper.id;
  d.follow = setTimeout(async function again() {
    if (now !== st || st.open !== id) return;
    // Do not redraw a hidden page, or a form being filled in.
    if (document.visibilityState !== 'visible' || !visible('paper') || roots.paper.querySelector('[data-pform]')) { d.follow = setTimeout(again, 3000); return }
    const before = d.data.paper.assist;
    await readDoc(id);
    if (now === st) for (const [t, name] of Object.entries(WORK)) {
      const a = d.data.paper.assist?.[t];
      if (before?.[t]?.status !== 'running' || a?.status === 'running') continue;
      if (t === 'translate' && a?.status === 'done' && !a.whole) continue;   // One more part of a page being read.
      toast(a.status === 'done' ? (t === 'keys' ? `标好了 ${a.done} 条重点，请确认` : '翻译完成') : `${name}没有完成：${WORK_ERR[a.error] || '请重试'}`);
    }
  }, 2500);
}

/* ---------- out to the rest of the workspace ---------- */
async function toLearning(parts, extra = '') {
  const d = doc(), p = d.data.paper;
  let spaces;
  try { spaces = await API.get('/v1/learning/spaces') } catch { return toast('学习空间没有读出来，请重试') }
  if (!spaces.length) return toast('还没有学习空间，请先在学习工作面建一个');
  const text = parts.map(x => `${x.note ? x.note + '\n' : ''}「${x.quote || label(d, x.anchor)}」\n（${label(d, x.anchor).slice(0, 60)} · ${x.anchor}）`).join('\n\n') + (extra ? '\n\n' + extra : '') + `\n\n来源：${p.title}${p.arxiv_id ? '，arXiv:' + p.arxiv_id : ''}`;
  dialog('加入学习', `<label>学习空间<select class="field" name="space">${spaces.map(s => `<option value="${s.id}">${esc(s.title)}</option>`).join('')}</select></label>
    <label>材料内容<textarea class="cmta" name="text" rows="9" maxlength="200000">${esc(text)}</textarea></label><p class="small muted">会作为材料放进学习空间，之后可以抽取知识点、出题和做复习卡。</p><footer><button class="btn primary">加入</button></footer>`, async el => {
    const f = el.querySelector('form').elements, b = el.querySelector('.btn.primary');
    if (!f.text.value.trim()) return f.text.focus();
    b.disabled = true;
    try { await API.post('/v1/learning/sources', {title:('论文 · ' + p.title).slice(0, 200), text:f.text.value, kind:'paper', space_id:f.space.value}); el.close(); toast('已加入学习材料') }
    catch { b.disabled = false; toast('没有加入，请重试') }
  });
}
// What was read becomes a finding or a claim to check, linked to its paragraph from the start.
function toLibrary(part) {
  const p = doc().data.paper, own = p.scope_id || project(), quote = part.quote.slice(0, 600);
  if (!projects.size) return toast('还没有科研项目，先新建一个');
  dialog('记进研究库', `<blockquote class="nq">${esc(quote.slice(0, 240))}</blockquote>
    <label>记为<select class="field" name="kind"><option value="phenomenon">发现 · 现象</option><option value="result">发现 · 结果</option><option value="problem">发现 · 问题</option><option value="conclusion">发现 · 结论</option><option value="claim">论文结论，等我核验</option></select></label>
    <label>科研项目<select class="field" name="scope">${[...projects].map(([id, n]) => `<option value="${esc(id)}" ${id === own ? 'selected' : ''} ${p.scope_id && id !== p.scope_id ? 'disabled' : ''}>${esc(n)}</option>`).join('')}</select></label>
    <label>一句话<input class="field" name="title" maxlength="200" required autocomplete="off" placeholder="这段说明了什么"></label>
    <label>我的想法<textarea class="cmta" name="note" rows="3" maxlength="3000" placeholder="可选。输入 [[ 可以引用想法、实验和文档"></textarea></label><footer><button class="btn primary">保存</button></footer>`, async el => {
    const f = el.querySelector('form').elements, b = el.querySelector('footer button'), title = f.title.value.trim(), note = f.note.value.trim(), scope = f.scope.value;
    if (!title) return;
    b.disabled = true;
    try {
      const made = f.kind.value === 'claim' ? await API.post('/v1/research/claims', {scope, paper_kind:'record', paper_id:p.id, anchor:part.anchor, statement:(title + '\n原文：' + quote).slice(0, 1000)})
        : await API.post('/v1/research/findings', {scope, kind:f.kind.value, title, body:`${note ? note + '\n\n' : ''}> ${quote.replace(/\n+/g, ' ')}\n\n出处：[[paper:${p.id}#${part.anchor}]]`});
      // The claim is kept even when my note to it is not.
      if (f.kind.value === 'claim' && note) await API.patch('/v1/research/claims/' + made.id, {version:made.version, status:made.status, note}).catch(() => toast('结论已保存，说明没有存上，请到研究库里补'));
      el.close(); toast(`已记为 ${made.code || '研究库条目'}`); LIVE.refsChanged?.();
    } catch { b.disabled = false; toast('没有保存，请重试') }
  });
}
async function toClaims(list) {
  const d = doc(), scope = d.data.paper.scope_id || project();
  if (!scope || !projects.has(scope)) return toast('请先把论文归入一个科研项目');
  let done = 0;
  try {
    for (const k of list) { await API.post('/v1/research/claims', {scope, paper_kind:'record', paper_id:d.data.paper.id, anchor:k.anchor, statement:(k.summary + (k.quote ? '\n原文：' + k.quote : '')).slice(0, 1000)}); done++ }
    toast(`已把 ${done} 条加入「${projects.get(scope)}」的结论核验`);
  } catch { toast(done ? `加入了 ${done} 条，其余没有成功` : '没有加入，请重试') }
}
function move() {
  const p = doc().data.paper;
  dialog('归入项目', `<label>科研项目<select class="field" name="scope"><option value="">不归入项目</option>${[...projects].map(([id, n]) => `<option value="${esc(id)}" ${id === p.scope_id ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select></label><footer><button class="btn primary">保存</button></footer>`,
    async el => { if (await patch({scope_id:el.querySelector('select').value || null})) el.close() });
}
async function patch(body) {
  return change(async d => {
    d.data.paper = await send('PATCH', '/' + d.data.paper.id, {version:d.data.paper.version, ...body});
    const row = st.list?.find(p => p.id === d.data.paper.id); if (row) Object.assign(row, d.data.paper);
  });
}

/* ---------- import ---------- */
const ARXIV = /(?:^|arxiv\.org\/(?:abs|pdf|html)\/|arxiv:\s*)(\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?\/\d{7})(?:v\d+)?(?:\.pdf)?\/?(?:[?#].*)?$/i;
const PAPER_FILE = /\.(pdf|zip|tgz|tar|gz)$/i;
const megabytes = n => n >= 1e6 ? (n / 1e6).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1e3)) + ' KB';
function importDialog() {
  let tab = 'link', link = '', file = null, files = null, query = '', entry = null, busy = false;
  const el = dialog('导入论文', `<div class="seg2 pimpt" role="tablist">${[['link', 'link2', 'arXiv 链接'], ['file', 'upload', '上传文件'], ['library', 'cloud', '从资料库选']].map(([k, i, n]) =>
      `<button type="button" role="tab" data-tab="${k}">${ic(i, 14)}${n}</button>`).join('')}</div>
    <div class="pimp" data-body></div>
    ${projects.size ? `<label class="pimpp">归入项目<select class="field" name="scope"><option value="">不归入项目</option>${[...projects].map(([id, n]) => `<option value="${esc(id)}" ${id === project() ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select></label>` : ''}
    <footer><span class="small" role="status"></span><button type="button" class="btn" data-cancel>取消</button><button class="btn primary" data-go>导入</button></footer>`, submit);
  el.classList.add('pimport');
  const body = el.querySelector('[data-body]'), go = el.querySelector('[data-go]'), status = el.querySelector('footer [role=status]');
  const say = (t, bad) => { status.textContent = t; status.classList.toggle('bad', !!bad) };
  const known = () => tab === 'link' ? st.list?.find(p => p.arxiv_id && p.arxiv_id.replace(/v\d+$/, '') === ARXIV.exec(link.trim())?.[1]) :
    tab === 'library' ? st.list?.find(p => p.entry_id && p.entry_id === entry) : null;
  const ready = () => tab === 'link' ? !!link.trim() : tab === 'file' ? !!file : !!entry;
  const sync = () => { go.disabled = busy || !ready(); go.textContent = known() ? '打开已有' : '导入' };
  const pick = f => {
    if (!f) return;
    if (!PAPER_FILE.test(f.name)) return say('只支持 PDF 和 LaTeX 源码包（zip、tar、tar.gz）', true);
    if (f.size > 50e6) return say('文件超过 50 MB', true);
    file = f; tab = 'file'; show();
  };
  function rows() {
    const box = body.querySelector('[data-rows]'), q = query.trim().toLowerCase();
    const found = files.filter(f => !q || f.name.toLowerCase().includes(q));
    box.innerHTML = found.map(f => `<label class="pimpf"><input type="radio" name="entry" value="${f.id}" ${f.id === entry ? 'checked' : ''}>${fileMark(f.name)}
      <span><b>${esc(f.name)}</b><small class="muted">${megabytes(f.size)}${f.updated_at ? ' · ' + when(f.updated_at) : ''}</small></span>${st.list?.some(p => p.entry_id === f.id) ? '<em class="pill2 done">已导入</em>' : ''}</label>`).join('') ||
      uiState('empty', '没有匹配的文件', {compact:true});
  }
  async function show() {
    for (const b of el.querySelectorAll('[data-tab]')) b.setAttribute('aria-selected', String(b.dataset.tab === tab)), b.setAttribute('aria-pressed', String(b.dataset.tab === tab));
    say('');
    if (tab === 'link') {
      body.innerHTML = `<label>链接或编号<input class="field" name="link" maxlength="300" autocomplete="off" spellcheck="false" value="${esc(link)}" placeholder="https://arxiv.org/abs/1706.03762"></label>
        <p class="small pimph" data-hint></p>`;
      hint();
      body.querySelector('input').focus();
    }
    if (tab === 'file') body.innerHTML = file ? `<div class="pimpf on">${fileMark(file.name)}<span><b>${esc(file.name)}</b><small class="muted">${megabytes(file.size)}</small></span>
        <button type="button" class="iconbtn sm" data-unpick aria-label="换一个文件">${ic('x', 14)}</button></div><p class="small muted">文件会存进资料库。</p>` :
      `<label class="pdrop"><input type="file" class="sr-only" name="file" accept=".pdf,.zip,.tgz,.gz,.tar">${ic('upload', 22)}<b>把文件拖到这里，或点击选择</b><small class="muted">PDF 或 LaTeX 源码包，最大 50 MB</small></label>`;
    sync();
    if (tab !== 'library') return;
    if (!files) {
      body.innerHTML = uiState('loading', '正在读取资料库…', {lines:4});
      try { files = (await API.get('/v1/library?limit=100&scope_id=' + encodeURIComponent('user:' + LIVE.uid))).items.filter(f => f.kind === 'file' && PAPER_FILE.test(f.name)) }
      catch { if (tab === 'library') body.innerHTML = uiState('error', '资料库没有读出来', {compact:true, action:'<button type="button" class="btn sm2" data-tab="library">重试</button>'}); return }
      if (tab !== 'library' || !el.isConnected) return;
    }
    if (!files.length) { body.innerHTML = uiState('empty', '资料库里没有 PDF 或源码包', {compact:true, action:'<button type="button" class="btn sm2" data-tab="file">上传文件</button>'}); return }
    body.innerHTML = `<input class="field" type="search" data-find value="${esc(query)}" placeholder="搜文件名" aria-label="搜索资料库里的论文"><div class="pimpl" data-rows></div>`;
    rows();
  }
  function hint() {
    const box = body.querySelector('[data-hint]'), code = ARXIV.exec(link.trim())?.[1], had = known();
    box.classList.toggle('ok', !!code);
    box.textContent = had ? `这篇已经在列表里：${had.title}` : code ? `已识别 arXiv:${code}，会优先用 LaTeX 源码解析，公式和表格最准。` :
      link.trim() ? '没认出 arXiv 编号。DOI 或其他网站的论文，请下载 PDF 后用「上传文件」。' : '粘贴 arXiv 的摘要页、PDF 链接，或直接填编号。其他网站的论文请上传 PDF。';
  }
  el.addEventListener('click', e => {
    if (busy) return;
    if (e.target.closest('[data-cancel]')) return el.close();
    if (e.target.closest('[data-unpick]')) { file = null; return void show() }
    const k = e.target.closest('[data-tab]')?.dataset.tab;
    if (k) { tab = k; void show() }
  });
  body.addEventListener('input', e => {
    if (e.target.name === 'link') { link = e.target.value; say(''); hint() }
    if ('find' in e.target.dataset) { query = e.target.value; rows() }
    sync();
  });
  body.addEventListener('change', e => {
    if (e.target.name === 'file') { const f = e.target.files[0]; e.target.value = ''; pick(f) }
    if (e.target.name === 'entry') { entry = e.target.value; say(''); sync() }
  });
  el.addEventListener('dragover', e => { if (!busy && [...e.dataTransfer?.types || []].includes('Files')) { e.preventDefault(); el.classList.add('dropping') } });
  el.addEventListener('dragleave', e => { if (!el.contains(e.relatedTarget)) el.classList.remove('dropping') });
  el.addEventListener('drop', e => { el.classList.remove('dropping'); if (!busy && e.dataTransfer?.files.length) { e.preventDefault(); pick(e.dataTransfer.files[0]) } });
  el.addEventListener('paste', e => { const f = e.clipboardData?.files[0]; if (!busy && f) { e.preventDefault(); pick(f) } });
  async function submit() {
    if (busy || !ready()) return;
    const had = known();
    if (had) { el.close(); return void open(had.id) }
    const made = {scope_id:el.querySelector('[name=scope]')?.value || null};
    if (tab === 'link') made.link = link.trim();
    if (tab === 'library') made.entry_id = entry;
    busy = true; sync();
    el.setAttribute('aria-busy', 'true');
    try {
      if (tab === 'file') made.entry_id = await upload(file, say);
      say('正在创建…');
      const r = await send('POST', '', made);
      el.close();
      if (!r.created) toast('这篇已经在列表里，直接打开');
      await readList();
      void open(r.paper.id);
    } catch (e) {
      say(e.status === 422 && tab === 'link' ? '没认出 arXiv 编号。DOI 或其他网站的论文，请下载 PDF 后上传。' : e.status === 413 || e.status === 507 ? '资料库空间不够。' : '没有导入成功，请重试。', true);
      busy = false; sync();
      el.removeAttribute('aria-busy');
    }
  }
  void show();
}
async function upload(file, say) {
  const u = await API.post('/v1/uploads', {scope_id:'user:' + LIVE.uid, name:file.name, size:file.size}), path = '/v1/uploads/' + u.id;
  try {
    for (let from = 0, n = 1; from < file.size; from += u.part_size, n++) {
      const end = Math.min(from + u.part_size, file.size);
      const r = await fetch(`${path}/parts/${n}`, {method:'PUT', credentials:'same-origin', redirect:'error', body:file.slice(from, end),
        headers:{'Content-Type':'application/octet-stream', 'X-CSRF-Token':await API.session()}});
      if (!r.ok) throw {status:r.status};
      say(`上传中 ${Math.floor(end / file.size * 100)}%`);
    }
    return (await API.post(path + '/complete', {})).id;
  } catch (e) { API.req('DELETE', path).catch(() => {}); throw e }
}

/* ---------- notes across papers ---------- */
async function readNotes() {
  const now = st;
  try { const rows = await API.get(base + '/notes'); if (now !== st) return; st.notes = rows; st.notesError = false }
  catch { if (now !== st) return; st.notesError = true }
  paint('notes');
}
function notesShown() {
  const q = st.noteQuery.trim().toLowerCase();
  return (st.notes || []).filter(n => n.status !== 'rejected' && (st.noteFilter === 'all' || n.kind === st.noteFilter) &&
    (!q || (n.paper_title + n.quote + n.body + n.summary).toLowerCase().includes(q)));
}
function noteGroups() {
  const groups = new Map();
  for (const n of notesShown()) {
    if (!groups.has(n.paper_id)) groups.set(n.paper_id, []);
    groups.get(n.paper_id).push(n);
  }
  return groups;
}
function paintNotes(root) {
  if (!st.notes) { root.innerHTML = `<div class="pad">${st.notesError ? uiState('error', '阅读笔记没有加载出来', {action:'<button class="btn sm2" data-pa="renotes">重试</button>'}) : uiState('loading', '正在读取阅读笔记…', {lines:4})}</div>`; return }
  if (!st.notes.length) { root.innerHTML = `<div class="pad">${uiState('empty', '还没有阅读笔记', {icon:'pen', hint:'读论文时写下的批注、高亮和重点会按论文汇总在这里。'})}</div>`; return }
  const old = root.querySelector('[data-note-search]'), pos = old && document.activeElement === old ? old.selectionStart : null;
  const groups = noteGroups();
  root.innerHTML = `<div class="pad plist"><header><h2>阅读笔记</h2><span class="small muted num">${st.notes.length} 条</span><button class="btn sm2" data-pa="export">${ic('download', 14)}导出 Markdown</button></header>
    <div class="pfilter"><input class="field" type="search" data-note-search value="${esc(st.noteQuery)}" placeholder="搜原文或笔记" aria-label="搜索阅读笔记"><div class="kfilter" role="group">${[['all', '全部'], ['comment', '批注'], ['highlight', '高亮'], ['key', '重点']].map(([k, n]) => `<button data-pa="nfilter" data-v="${k}" aria-pressed="${st.noteFilter === k}">${n}</button>`).join('')}</div></div>
    ${[...groups].map(([id, rows]) => `<section><h3>${esc(rows[0].paper_title)}</h3>${rows.map(n => `<button class="nitem${n.kind === 'key' ? ' c-' + CAT[n.category]?.[1] : ''}" data-pa="note" data-id="${id}" data-to="${n.anchor}">${n.quote ? `<span class="nq">${esc(n.quote.slice(0, 300))}</span>` : ''}${n.body || n.summary ? `<span>${esc(n.body || n.summary)}</span>` : ''}<span class="small muted">${n.kind === 'key' ? CAT[n.category]?.[0] + (n.status === 'proposed' ? ' · 待确认' : '') : n.kind === 'comment' ? '批注' : '高亮'}${n.section_no ? ' · §' + esc(n.section_no) : ''} · ${when(n.updated_at)}</span></button>`).join('')}</section>`).join('') || uiState('empty', '没有符合条件的笔记', {compact:true})}</div>`;
  if (pos !== null) { const s = root.querySelector('[data-note-search]'); s.focus(); s.setSelectionRange(pos, pos) }
}
function exportNotes() {
  const groups = noteGroups(), counts = new Map();
  for (const [{paper_title:t}] of groups.values()) counts.set(t, (counts.get(t) || 0) + 1);
  const title = n => counts.get(n.paper_title) > 1 ? `${n.paper_title} （${n.paper_id}）` : n.paper_title;
  const text = [...groups.values()].map(rows => `# ${title(rows[0])}\n\n` + rows.map(n => (n.quote ? '> ' + n.quote.replace(/\n/g, '\n> ') + '\n\n' : '') + (n.summary ? `**${CAT[n.category]?.[0] || '重点'}** ${n.summary}\n\n` : '') + (n.body ? n.body + '\n\n' : '') + n.replies.map(r => `- ${who(r.author)}：${r.body}\n`).join('') + (n.section_no ? `（§${n.section_no}）\n` : '')).join('\n')).join('\n\n');
  const a = Object.assign(document.createElement('a'), {href:URL.createObjectURL(new Blob([text], {type:'text/markdown'})), download:'阅读笔记.md'});
  a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/* ---------- events ---------- */
const setView = (k, v) => { view[k] = v; saveView(); paint() };
const keyOf = b => doc().keys.find(k => k.id === b.dataset.id);
const ACT = {
  import:importDialog, formulaKey:() => void formulaKey(), relist:() => { st.listError = false; paint(); void readList() }, renotes:() => { st.notesError = false; paint('notes'); void readNotes() },
  open:b => void open(b.dataset.id), rest:b => { b.disabled = true; void readDoc(st.open) }, reload:() => { st.docs.delete(st.open); paint(); void readDoc(st.open) },
  async list() {
    const now = st, saved = keepPlace();
    st.open = null; paint(); const g = box(); if (g) g.scrollTop = 0;
    await saved;
    if (now === st && !st.open) void readList();
  },
  filter:b => { st.filter = b.dataset.v; paintList() }, nfilter:b => { st.noteFilter = b.dataset.v; paint('notes') },
  side:() => setView('side', !view.side), zh:() => setView('zh', !view.zh), hl:() => setView('hl', !view.hl), tab:b => setView('tab', b.dataset.v),
  keys:() => { const on = view.side && view.tab === 'keys'; view.tab = 'keys'; setView('side', !on) },
  auto() { setView('auto', !view.auto); toast(view.auto ? '会跟着你的阅读位置往下翻译' : '不再自动翻译，需要时点「翻译全文」') },
  chat:() => setChat(!chatOn()),
  brief() { view.brief = !view.brief; saveView() },
  keyCite:b => { const k = keyOf(b); openAsk({anchor:k.anchor, quote:k.quote || k.summary}) }, keyAsk:b => { const k = keyOf(b); openAsk({anchor:k.anchor, quote:k.quote || ''}) },
  keyLearn:b => { const k = keyOf(b); void toLearning([{anchor:k.anchor, quote:k.quote, note:CAT[k.category][0] + '：' + k.summary}]) },
  font:b => setView('fs', Math.max(14, Math.min(21, view.fs + +b.dataset.v))),
  cat(b) {
    const c = b.dataset.v, keys = doc().keys.filter(k => k.category === c);
    setView('cat', c);
    if (!keys.length) return;
    const n = doc().step = view.cat === doc().stepCat ? ((doc().step ?? -1) + 1) % keys.length : 0; doc().stepCat = c;
    jump(keys[n].anchor);
  },
  go:b => jump(b.dataset.to),
  ref(b) { const r = doc().refs.get(b.dataset.n); if (!r) return; const d = dialog('参考文献 [' + b.dataset.n + ']', `<p>${plainRich(doc(), r.text)}</p><footer><button class="btn">跳到参考文献</button></footer>`, () => { d.close(); jump(r.anchor) }) },
  zoom(b) { const d = doc(), x = d.blocks[d.order.get(b.dataset.b)]; dialog(label(d, x.anchor), `<img class="pbig" src="${media(d, x)}" alt=""><p>${plainRich(d, x.caption)}</p>`, () => {}).classList.add('wide') },
  ask(b) { const x = doc().blocks[doc().order.get(b.dataset.b)]; openAsk({anchor:x.anchor, whole:true, quote:x.kind === 'equation' ? x.latex ? `$${x.latex}$` : '' : x.kind === 'para' ? x.text : x.caption || ''}) },
  comment:b => draft({anchor:b.dataset.b}),
  tex:b => void navigator.clipboard?.writeText(doc().blocks[doc().order.get(b.dataset.b)].latex).then(() => toast('已复制 LaTeX'), () => toast('没能复制')),
  picture(b) { b.closest('.peq').classList.toggle('orig') },
  learn(b) { const x = doc().blocks[doc().order.get(b.dataset.b)]; void toLearning([{anchor:x.anchor, quote:x.text}]) },
  learnAll() { const k = doc().keys.filter(x => x.status === 'accepted'); k.length ? void toLearning(k.map(x => ({anchor:x.anchor, quote:x.quote, note:CAT[x.category][0] + '：' + x.summary}))) : toast('还没有已采用的重点') },
  focus(b) { const m = doc().marks.find(x => x.id === b.dataset.id), el = roots.paper.querySelector('#pcm-' + b.dataset.id); m && jump(m.anchor); if (el) { el.classList.remove('flash'); void el.offsetWidth; el.classList.add('flash') } },
  edit(b) { if (st.edit !== b.dataset.id) st.editVersion = doc().marks.find(m => m.id === b.dataset.id).version; st.edit = b.dataset.id; st.reply = null; paint(); roots.paper.querySelector(`[data-pform][data-id="${b.dataset.id}"] textarea`)?.focus({preventScroll:true}) },
  reply(b) { st.reply = b.dataset.id; paint(); roots.paper.querySelector('[data-pform="reply"] input')?.focus({preventScroll:true}) },
  cancel() { if (st.edit?.anchor) discardDraft(doc(), st.edit); st.edit = st.reply = null; paint() },
  unmark:b => void dropMark(b.dataset.id), accept:b => void editMark(b.dataset.id, {status:'accepted'}), reject:b => void editMark(b.dataset.id, {status:'rejected'}),
  acceptAll:() => void change(async d => { for (const k of d.keys.filter(x => x.status === 'proposed')) swap(d, await send('PATCH', `/${d.data.paper.id}/marks/${k.id}`, {version:k.version, status:'accepted'})) }),
  verify:b => void toClaims([doc().marks.find(m => m.id === b.dataset.id)]), verifyAll:() => void toClaims(doc().keys.filter(k => k.category === 'claim' && k.status === 'accepted')),
  delegate:b => void delegate(doc(), b.dataset.task, b.dataset.task === 'translate' ? {whole:true} : {}), status:b => void patch({reading_status:b.dataset.v}), move,
  async reparse() { const id = st.open; try { doc().data.paper = await send('POST', `/${id}/reparse`, {}); paint(); void readList() } catch (e) { toast(e.status === 409 ? '正在解析，请稍等' : '没有开始，请重试') } },
  delete() { const p = doc().data.paper; const el = dialog('删除论文', `<p>删除《${esc(p.title)}》和它的批注、重点与译文？资料库里的原文件不受影响。</p><footer><button class="btn dark">删除</button></footer>`, async () => {
    try { await send('DELETE', '/' + p.id); el.close(); st.docs.delete(p.id); st.list = st.list?.filter(x => x.id !== p.id); st.open = null; st.notes = null; paint(); void readList() } catch { toast('没有删除，请重试') } }) },
  note:b => { if (S.ws !== 'learning') S.ws = 'research'; openPanel('paper'); render(); void open(b.dataset.id, b.dataset.to) }, export:exportNotes,
};
document.addEventListener('click', e => {
  const b = e.target.closest('[data-pa]');
  if (!b || !Object.values(roots).some(r => r.contains(b))) return;
  b.closest('details')?.removeAttribute('open');
  mine(); ACT[b.dataset.pa]?.(b);
});
document.addEventListener('keydown', e => {
  if (e.key === 'Enter' && e.target.matches?.('sup[data-pa]')) e.target.click();
  if (e.key === 'Escape' && st.edit && roots.paper?.contains(e.target)) { e.stopPropagation(); ACT.cancel() }
});
document.addEventListener('input', e => {
  if (e.target.matches?.('[data-pform="new"] textarea') && roots.paper?.contains(e.target)) st.edit.body = e.target.value;
  if (e.target.matches?.('[data-paper-search]')) { st.query = e.target.value; if (!e.isComposing) paintList() }
  if (e.target.matches?.('[data-note-search]')) { st.noteQuery = e.target.value; if (!e.isComposing) paint('notes') }
});
document.addEventListener('compositionend', e => {
  if (e.target.matches?.('[data-paper-search]')) paintList();
  if (e.target.matches?.('[data-note-search]')) paint('notes');
});
document.addEventListener('change', e => { if (e.target.matches?.('[data-paper-scope]')) { st.scope = e.target.value; paintList() } });
document.addEventListener('mouseover', e => {
  const id = e.target.closest?.('[data-cm]')?.dataset.cm, root = roots.paper;
  root?.querySelectorAll('[data-cm].on').forEach(x => { if (x.dataset.cm !== id) x.classList.remove('on') });
  if (id && root?.contains(e.target)) root.querySelectorAll(`[data-cm="${id}"]`).forEach(x => x.classList.add('on'));
});
document.addEventListener('submit', async e => {
  const f = e.target.closest('[data-pform]');
  if (!f || !roots.paper?.contains(f)) return;
  e.preventDefault();
  const kind = f.dataset.pform, id = f.dataset.id, value = f.querySelector('textarea,input').value.trim(), submit = f.querySelector('button:not([type])');
  if (!value) return f.querySelector('textarea,input').focus();
  submit.disabled = true;
  const editing = st.edit, replying = st.reply;
  // On conflict the refreshed reader needs the still-open form to restore the local text.
  const ok = await change(async d => {
    if (kind === 'reply') {
      swap(d, await send('POST', `/${d.data.paper.id}/marks/${id}/replies`, {body:value}));
      if (doc() === d && st.reply === replying) st.reply = null;
      return;
    }
    if (kind === 'new') {
      await writeMark(d, null, {...editing, kind:'comment', body:value});
      discardDraft(d, editing);
    } else await writeMark(d, id, kind === 'edit' ? {body:value} : {summary:value, category:f.elements.category.value});
    if (doc() === d && st.edit === editing) st.edit = null;
  });
  if (!ok) submit.disabled = false;
});
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible' && visible('paper') && !st.open) void readList() });
return {mount, open};
}
