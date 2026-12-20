/* L-05. Keep a single open book like the prototype. Chapter details are
 * loaded on demand, and only the server can record a section as read. */
let reader = null;
const readableChapter = ch => ['draft','final'].includes(ch.status);
const readerId = id => typeof id === 'string' && /^[a-z0-9-]{1,64}$/i.test(id);
const readerBack = `<button class="btn sm2" data-act="bkBack">${ic('left',14)}返回收纳</button>`;
const readerUnavailable = text => `<div class="empty">${text} ${readerBack}</div>`;
function closeReader() {
  reader = null; S.bk.id = null;
  document.getElementById('citepop')?.remove();
}
function activeReader(r) {
  return r && r === reader && r.owner === LIVE.uid && S.bk.id === r.book.id;
}
async function learningOwner(owner) {
  // Cookies may have switched in another tab while a response was in flight.
  const session = await API.get('/v1/auth/session');
  if (!owner || owner !== LIVE.uid || session.user_id !== owner) {
    closeReader();
    document.body.replaceChildren();
    location.reload();
    throw Error();
  }
}
function readerFailure(r) {
  if (!activeReader(r)) return;
  closeReader(); render();
  toast('学习内容不可用，请重新打开');
}
async function openLiveBook(book) {
  if (!readerId(book.id) || !LIVE.uid) return;
  closeReader();
  const r = reader = {owner:LIVE.uid, book, chapters:[], sections:null};
  S.ws = 'learning'; S.bk.id = book.id; S.bk.ch = 0;
  openPanel('book'); render();
  try {
    const detail = await API.get('/v1/learning/books/' + book.id);
    if (!activeReader(r)) return;
    if (detail.book.id !== book.id || detail.book.space_id !== book.space_id ||
        detail.book.status === 'archived' || !detail.chapters.every(ch =>
          readerId(ch.id) && ch.book_id === book.id)) throw Error();
    await learningOwner(r.owner);
    if (!activeReader(r)) return;
    r.book = dutyBook(detail.book);
    r.chapters = detail.chapters.sort((a,b) => a.idx - b.idx);
    const index = r.chapters.findIndex(readableChapter);
    if (index >= 0) return openLiveChapter(index);
    r.sections = [];
    renderMain();
  } catch { readerFailure(r) }
}
async function openLiveChapter(i) {
  if (!activeReader(reader) || !reader.chapters[i]) return;
  const chapter = reader.chapters[i];
  document.getElementById('citepop')?.remove();
  // Use a new identity even on A → B → A, so old requests cannot win.
  const r = reader = {...reader, chapter, sections:null, marking:new Set()};
  S.bk.ch = i;
  renderMain();
  const body = document.querySelector('[data-live-book]')?.closest('.gbody');
  if (body) body.scrollTop = 0;
  try {
    const detail = await API.get('/v1/learning/chapters/' + chapter.id);
    if (!activeReader(r)) return;
    const {chapter:current, sections} = detail;
    if (current.id !== chapter.id || current.book_id !== r.book.id ||
        !sections.every(s => readerId(s.id) && s.chapter_id === chapter.id && Array.isArray(s.blocks))) throw Error();
    await learningOwner(r.owner);
    if (!activeReader(r)) return;
    r.chapter = r.chapters[i] = current;
    r.sections = readableChapter(current) ? sections.sort((a,b) => a.idx - b.idx) : [];
    renderMain();
  } catch { readerFailure(r) }
}
async function readLiveSection(r,i) {
  const section = r.sections?.[i];
  if (!activeReader(r) || !section || section.read_at || r.marking.has(i)) return;
  r.marking.add(i); renderMain();
  try {
    const saved = await API.post('/v1/learning/sections/' + section.id + '/read');
    if (!activeReader(r)) return;
    await learningOwner(r.owner);
    if (!activeReader(r)) return;
    if (saved.id !== section.id || saved.chapter_id !== r.chapter.id ||
        !Number.isFinite(Date.parse(saved.read_at)) || saved.revision !== section.revision) throw Error();
    section.read_at = saved.read_at;
  } catch (err) {
    if (!activeReader(r)) return;
    if (err.status === 409) return openLiveChapter(S.bk.ch);
    if (!err.status || [401,403,404].includes(err.status)) return readerFailure(r);
    toast('进度未保存，请重试');
  }
  r.marking.delete(i); renderMain();
}
const readerText = text => esc(String(text).replace(/\[\[[\da-f-]{36}\|([^\]]+)\]\]/gi,'$1'));
function readerBlock(b,r) {
  switch (b.t) {
    case 'p': return `<p>${b.s.map(({text,cite}) => {
      const label = readerText(text);
      if (!cite || cite.kind === 'unsourced') return `${label}<span class="nocite-tag">无出处</span>`;
      const i = r.cites.push(cite);
      return `${label}<sup class="cite"><button data-act="readerCite" data-i="${i-1}" aria-label="出处 ${i}">${i}</button></sup>`;
    }).join('')}</p>`;
    case 'sum': case 'ans30':
      return `<div class="lsum"><b>${b.t==='sum'?'小结':'面试怎么答（30 秒）'}</b><span>${readerText(b.text)}</span></div>`;
    case 'note': return `<div class="bnote">${ic('help',15)}<span>易错：${readerText(b.text)}</span></div>`;
    case 'list': return `<ol>${b.items.map(t=>`<li>${readerText(t)}</li>`).join('')}</ol>`;
    case 'flow': return blockHtml(['flow',{t:esc(b.title),steps:b.steps.map(pair=>pair.map(esc))}]);
    case 'cmp': {
      const side = s => ({h:esc(s.h),steps:s.steps.map(esc),end:esc(s.end)});
      return blockHtml(['cmp',{t:esc(b.title),start:esc(b.start),a:side(b.a),b:side(b.b)}]);
    }
    case 'fig': return `<figure class="bfig"><figcaption>${esc(b.caption)} · 暂不支持显示图解</figcaption></figure>`;
    default: return '<p class="small muted">暂不支持显示此内容</p>';
  }
}
function showReaderCite(r,button) {
  const cite = r.cites[button.dataset.i];
  if (!cite) return;
  const source = LEARN.sources.get(r.book.space_id)?.find(s=>s.id===cite.source_id);
  const kind = {source:'资料',link:'联系',feynman:'费曼练习',chapter:'章节',visual:'图解',research:'科研',
    paper:'论文',calc:'计算',edited:'修改'}[cite.kind];
  const pop = document.createElement('div'), rect = button.getBoundingClientRect();
  document.getElementById('citepop')?.remove();
  pop.id = 'citepop'; pop.className = 'ctxmenu';
  pop.style.cssText = `width:320px;padding:12px;left:${rect.left}px;top:${rect.bottom+6}px`;
  pop.innerHTML = `<b>${esc(source?.title || kind || '出处')}</b><blockquote class="ansq">${esc(cite.quote || cite.expr || '未提供摘录')}</blockquote>`;
  document.body.appendChild(pop);
}
function liveReaderHtml() {
  const r = reader;
  if (!activeReader(r)) return readerUnavailable('请从学习收纳打开一本书。');
  const {book:b, chapters, chapter:ch, sections} = r, i = S.bk.ch;
  const forge = `<button class="btn sm2" data-act="goForge" data-id="${b.id}">${ic('wand',14)}生成工坊</button>`;
  if (!ch) return sections ? `<div class="empty">暂无可阅读的章节 ${forge} ${readerBack}</div>` : readerUnavailable('正在读取书籍…');
  const parts = sections || [], count = parts.filter(s=>s.read_at).length;
  const move = j => chapters[j] ? `<button class="btn sm2 ${j>i?'primary':''}" data-act="bkCh" data-i="${j}">${j<i?'← ':''}${esc(chapters[j].title)}${j>i?' →':''}</button>` : '<span></span>';
  const nodes = LEARN.graphs.get(b.space_id)?.nodes.filter(n=>ch.node_ids?.includes(n.id)) || [];
  const sources = LEARN.sources.get(b.space_id) || [];
  r.cites = [];
  return `<div class="bk" data-live-book style="--bfs:${S.bk.fs}px;overflow-wrap:anywhere"><div class="bkbar">${readerBack}
    <span class="bkcrumb small muted">${esc(b.title)} / 第 ${i+1} 章</span>
    <select class="bkchsel" data-act="bkChSel" aria-label="跳到章节">${chapters.map((c,j)=>`<option value="${j}" ${i===j?'selected':''}>${j+1}. ${esc(c.title)}</option>`).join('')}</select>
    <span class="bktools"><button class="tool" data-act="bkFs" data-d="-1" aria-label="缩小字号">A−</button>
      <button class="tool" data-act="bkFs" data-d="1" aria-label="放大字号">A+</button><button class="tool" data-act="lReader" aria-pressed="${!!S.readerView}">读者视图</button></span></div>
    <div class="bkgrid"><nav class="bktoc" aria-label="目录"><b class="small muted">目录</b><ol>
    ${chapters.map((c,j)=>`<li class="${i===j?'on':''}"><button data-act="bkCh" data-i="${j}" ${i===j?'aria-current="true"':''}>
      <span class="tci">${j+1}</span><span>${esc(c.title)}</span>${i===j&&count&&count===parts.length?ic('check',13):''}</button>
      ${i===j ? `<ol>${parts.map((s,k)=>`<li><button data-act="bkSec" data-i="${k}">${esc(s.title)} ${s.read_at?ic('check',13):''}</button></li>`).join('')}</ol>` : ''}</li>`).join('')}</ol></nav>
    <article class="bkcard${S.readerView?' readerv':''}"><header class="bkhead">${coverSvg(b,112)}
      <div><span class="tlk"><b class="kind">${esc(b.kind)}</b> 第 ${i+1} / ${chapters.length} 章</span><h1>${esc(ch.title)}</h1>
      <div class="bkmeta small muted">${ch.status==='draft'?'草稿':ch.status==='final'?'定稿':''}
        ${parts.length ? `已读 ${count} / ${parts.length} 节` : ''} ${ch.read_minutes>0 ? `约 ${Number(ch.read_minutes)} 分钟阅读` : ''}</div></div></header>
      <div class="bkbody">${parts.map((s,k)=>`<section class="bsec"><div class="bsh"><h2>${esc(s.title)}</h2></div>
        ${s.blocks.map(block=>readerBlock(block,r)).join('')}
        <div class="bprov"><span class="small muted">${(s.authors||[]).filter(a=>a.role==='write').map(a=>'写作 · '+esc(a.executor)).join('、')}
          ${({ok:'已核对',wrong:'需修改',pending:'待核对'})[s.review] || ''}</span>
          <label class="chk small" style="margin-left:auto"><input type="checkbox" data-act="secRead" data-i="${k}" ${s.read_at?'checked disabled':r.marking.has(k)?'disabled':''}> ${r.marking.has(k)?'保存中…':'读完了'}</label></div></section>`).join('') ||
        `<div class="genph">${sections ? '本章暂无正文' : '正在读取章节…'} ${forge}</div>`}</div>
      <section class="bend"><div class="bnav">${move(i-1)}${move(i+1)}</div></section></article>
    <aside class="bkrail"><div class="rcard"><b>本章知识点</b><ul class="rnodes">${nodes.map(n=>`<li>${esc(n.label)}</li>`).join('')||'<li>暂无知识点</li>'}</ul></div>
      <div class="rcard"><b>学习空间资料 ${sources.length}</b><ul class="rsrc">${sources.map(s=>`<li>${esc(s.title)}</li>`).join('')}</ul></div>
      ${forge}</aside></div></div>`;
}
const sampleBook = PANEL_EXTRA.book;
PANEL_EXTRA.book = () => LIVE.on ? liveReaderHtml() : sampleBook();
for (const id of ['course','visuals','exam','lover','topics','lnote','review','cards','kmap']) {
  const example = PANEL_EXTRA[id];
  PANEL_EXTRA[id] = () => !LIVE.on || (id === 'kmap' && realCourse()) ? example() :
    readerUnavailable(id === 'kmap' ? '暂无可用的知识网。' : '此面板尚未接入学习数据。');
}
document.addEventListener('click', e => {
  const b = e.target.closest('[data-live-book] [data-act]');
  if (!b || !LIVE.on || !activeReader(reader)) return;
  const i = Number(b.dataset.i);
  if (b.dataset.act === 'bkCh') void openLiveChapter(i);
  else if (b.dataset.act === 'bkSec') b.closest('.bk').querySelectorAll('.bsec')[i]?.scrollIntoView({block:'start'});
  else if (b.dataset.act === 'readerCite') showReaderCite(reader,b);
  else return;
  e.stopImmediatePropagation();
}, true);
document.addEventListener('change', e => {
  const b = e.target.closest('[data-live-book] [data-act]');
  if (!b || !LIVE.on || !activeReader(reader)) return;
  if (b.dataset.act === 'bkChSel') void openLiveChapter(Number(b.value));
  else if (b.dataset.act === 'secRead') void readLiveSection(reader,Number(b.dataset.i));
  else return;
  e.stopImmediatePropagation();
}, true);
