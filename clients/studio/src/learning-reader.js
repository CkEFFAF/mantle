/* L-05. Keep a single open book like the prototype. Chapter details are
 * loaded on demand, and only the server can record a section as read. */
let reader = null;
const readableChapter = ch => ['draft','final'].includes(ch.status);
const readerId = id => typeof id === 'string' && /^[a-z0-9-]{1,64}$/i.test(id);
const readerBack = `<button class="btn sm2" data-act="bkBack">${ic('left',14)}返回收纳</button>`;
const readerUnavailable = text => uiAuto(text,{icon:'book',lines:5,action:/^正在/.test(text)?'':readerBack});
function closeReader() {
  stopListening(); closeBoard();
  closeReaderPop();
  closeReaderMarks();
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
function leaveReview() {
  if (!activeReader(reader)) return true;
  if (!leaveReaderEdit(reader)) return false;
  if (reader.marks?.busy) { toast('标注正在保存，请稍后再试'); return false }
  if (reader.marks?.form?.text && !confirm('批注还未保存。要放弃当前输入吗？')) return false;
  if (!reader.edit) return true;
  const {id,text} = reader.edit;
  const saved = reader.sections.find(s=>s.id===id)?.feedback || '';
  return text===saved || confirm('本节反馈还未保存。要放弃当前输入吗？');
}
async function openLiveBook(book,chapterIdx=null,chapterId=null) {
  if (!readerId(book.id) || !LIVE.uid || !leaveReview()) return;
  closeReader();
  if (COURSES[book.space_id]?._real) S.lc=book.space_id;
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
    const index = r.chapters.findIndex(c=>readableChapter(c) && (chapterIdx===null || c.idx===chapterIdx)
      && (chapterId===null || (c.id===chapterId && c.status==='final')));
    if (index >= 0) return openLiveChapter(index);
    if (chapterId!==null) throw Error();
    r.sections = [];
    renderMain();
  } catch { readerFailure(r) }
}
async function openLiveChapter(i,editing=null) {
  if (!activeReader(reader) || !reader.chapters[i]) return;
  if (!editing && !leaveReview()) { renderMain(); return }
  closeReaderPop();
  closeReaderMarks();
  stopListening(); closeBoard();
  const chapter = reader.chapters[i];
  document.getElementById('citepop')?.remove();
  // Use a new identity even on A → B → A, so old requests cannot win.
  const r = reader = {...reader, chapter, sections:null, saving:false, marking:null, confirm:false, edit:null};
  S.bk.ch = i;
  renderMain();
  const body = document.querySelector('[data-live-book]')?.closest('.gbody');
  if (body) body.scrollTop = 0;
  try {
    const detail = await API.get('/v1/learning/chapters/' + chapter.id);
    if (!activeReader(r)) return;
    const {chapter:current, sections} = detail;
    if (current.id !== chapter.id || current.book_id !== r.book.id || !validReaderVersion(current.version) ||
        new Set(sections.map(s=>s.id)).size !== sections.length ||
        !sections.every(s => readerId(s.id) && s.chapter_id === chapter.id && Array.isArray(s.blocks) &&
          validReaderVersion(s.version) && validReaderVersion(s.revision) &&
          ['pending','ok','wrong'].includes(s.review))) throw Error();
    await learningOwner(r.owner);
    if (!activeReader(r)) return;
    r.chapter = r.chapters[i] = current;
    r.sections = readableChapter(current) ? sections.sort((a,b) => a.idx - b.idx) : [];
    if (editing && current.status==='draft' && r.sections.some(s=>s.id===editing.id && s.revision===editing.revision))
      r.edit = editing;
    initReaderMarks(r);
    void initReaderEdits(r);
    if (r.sections.length) {
      // A large gallery or a stalled response must never block the chapter.
      // showApprovedFigures hydrates just the matching placeholders when ready.
      void loadLearningVisuals(r.book.space_id).catch(()=>{});
    }
    renderMain();
  } catch { readerFailure(r) }
}
const validReaderVersion = v => Number.isSafeInteger(v) && v > 0;
function reviewControls(r,s,i) {
  const off = r.saving ? 'disabled' : '';
  if (r.edit?.id === s.id) return `<div class="fbk"><label class="small muted" for="fb-${i}">哪里不对（可留空）</label>
    <input id="fb-${i}" data-feedback class="field" maxlength="500" value="${esc(r.edit.text)}" ${off}>
    <button class="btn primary sm2" data-act="dFeedback" data-i="${i}" ${off}>保存反馈</button>
    <button class="btn sm2" data-act="dRevNo" ${off}>取消</button></div>`;
  return `<div class="dact">
    <button class="btn sm2" data-act="dRev" data-i="${i}" data-v="ok" ${off || r.edit || s.review==='ok'?'disabled':''}>${ic('check',13,2)}采纳</button>
    <button class="btn sm2" data-act="dRev" data-i="${i}" data-v="wrong" ${off || r.edit?'disabled':''}>有误</button>
    ${s.feedback ? `<span class="small muted">你的反馈：${esc(s.feedback)}</span>` : ''}</div>`;
}
function reviewFooter(r) {
  const n = r.sections.filter(s=>s.review!=='ok').length;
  return `<div class="chend"><b>定稿</b><span class="small muted">${n ? `还有 ${n} 节未采纳` : '全部采纳'}</span>
    ${r.confirm ? `<span class="small badc">仍有未采纳的节，确定定稿？会记录审核状态快照。</span>
      <button class="btn primary sm2" data-act="dFinal" data-f="1">确定定稿</button>
      <button class="btn sm2" data-act="dFinalNo">再看看</button>` :
      `<button class="btn primary sm2" data-act="dFinal" ${r.saving||r.edit?'disabled':''}>定稿</button>`}</div>`;
}
function refreshReader(r) {
  toast('章节已变化，请核对最新内容后重试');
  return openLiveChapter(S.bk.ch,r.edit);
}
async function saveReader(r,action,i) {
  if (r?.edits?.busy || r?.edits?.form) { renderMain(); return toast('请先处理当前修改或补充') }
  if (!activeReader(r) || !r.sections?.length || r.saving) return;
  const ch = r.chapter, section = r.sections[i];
  const read = action==='read', final = action==='final';
  if ((!read && ch.status!=='draft') || (!final && !section) || (read && section.read_at)) return;
  if (action==='wrong' && r.edit?.id!==section.id) return;
  if (!read && action!=='wrong' && r.edit) return;
  const body = final ? {version:ch.version, confirm:r.confirm,
    section_versions:Object.fromEntries(r.sections.map(s=>[s.id,s.version]))} :
    read ? undefined : {version:section.version,state:action,feedback:r.edit?.text.trim() || ''};
  r.confirm = false; r.saving = true; r.marking = read ? section.id : null;
  renderMain();
  try {
    await learningOwner(r.owner);
    if (!activeReader(r)) return;
    const path = final ? `chapters/${ch.id}/finalize` : `sections/${section.id}/${read?'read':'review'}`;
    const saved = await API.post('/v1/learning/' + path, body);
    if (!activeReader(r)) return;
    await learningOwner(r.owner);
    if (!activeReader(r)) return;
    if (final) {
      if (saved?.id!==ch.id || saved.book_id!==ch.book_id || saved.version!==ch.version+1 ||
          saved.status!=='final') return refreshReader(r);
      r.chapter = r.chapters[S.bk.ch] = saved;
      void liveDuties().then(()=>{
        if (r.owner!==LIVE.uid) return;
        renderSide();
        if (!reader || document.querySelector('.forge')) renderMain();
      });
    } else {
      // The read endpoint is idempotent. It may return a newer review or rewrite
      // from another tab. Never implicitly adopt those versions for finalization.
      if (saved?.id!==section.id || saved.chapter_id!==ch.id || saved.revision!==section.revision ||
          saved.version!==section.version+1 || saved.rewrites!==section.rewrites ||
          saved.review!==(read ? section.review : action) ||
          saved.feedback!==(read ? section.feedback : body.feedback || (action==='wrong'?'未写原因':'')) ||
          (read ? !Number.isFinite(Date.parse(saved.read_at)) : saved.read_at!==section.read_at))
        return refreshReader(r);
      Object.assign(section,{read_at:saved.read_at,version:saved.version,review:saved.review,feedback:saved.feedback});
      if (!read) r.edit = null;
    }
  } catch (err) {
    if (!activeReader(r)) return;
    if (err.status===409) return refreshReader(r);
    if ([401,403,404].includes(err.status)) return readerFailure(r);
    toast(read?'进度未保存，请重试':'未确认保存结果，请核对后重试');
  }
  r.saving = false; r.marking = null;
  renderMain();
}
function reviewAction(r,b,i) {
  if (r.edits?.busy || r.edits?.form) return toast('请先处理当前修改或补充');
  if (r.saving || r.chapter.status!=='draft' || !r.sections?.length) return;
  const s = r.sections[i], {act,v,f} = b.dataset;
  if (act==='dFinal' && !r.edit) {
    if (!!f!==r.confirm) return;
    if (!r.confirm && r.sections.some(row=>row.review!=='ok')) { r.confirm = true; renderMain(); return }
    return void saveReader(r,'final');
  }
  r.confirm = false;
  if (act==='dRev' && !r.edit && s) {
    if (v==='ok' && s.review!=='ok') return void saveReader(r,'ok',i);
    if (v==='wrong') r.edit = {id:s.id,revision:s.revision,text:s.feedback || ''};
  }
  if (act==='dFeedback') return void saveReader(r,'wrong',i);
  if (act==='dRevNo') r.edit = null;
  renderMain();
  if (r.edit) document.querySelector('[data-live-book] [data-feedback]')?.focus();
}
const readerText = text => esc(String(text).replace(/\[\[[\da-f-]{36}\|([^\]]+)\]\]/gi,'$1'));
function readerBlock(b,r,k,j) {
  switch (b.t) {
    case 'p': return `<p>${b.s.map(({text,cite},n) => {
      const label = readerSentence(r,k,j,n,text);
      if (!cite || cite.kind === 'unsourced') return `${label}<span class="nocite-tag">无出处</span>`;
      const i = r.cites.push(cite);
      return `${label}<sup class="cite"><button data-act="readerCite" data-i="${i-1}" aria-label="出处 ${i}">${i}</button></sup>`;
    }).join('')}</p>`;
    case 'sum': case 'ans30':
      return `<div class="lsum"><b>${b.t==='sum'?'小结':'面试怎么答（30 秒）'}</b><span>${readerText(b.text)}</span>${b.t==='ans30'?'<button class="link small" data-eact="card">存为面试卡片</button>':''}</div>`;
    case 'note': return `<div class="bnote">${ic('help',15)}<span>易错：${readerText(b.text)}</span></div>`;
    case 'list': return `<ol>${b.items.map(t=>`<li>${readerText(t)}</li>`).join('')}</ol>`;
    case 'flow': return blockHtml(['flow',{t:esc(b.title),steps:b.steps.map(pair=>pair.map(esc))}]);
    case 'cmp': {
      const side = s => ({h:esc(s.h),steps:s.steps.map(esc),end:esc(s.end)});
      return blockHtml(['cmp',{t:esc(b.title),start:esc(b.start),a:side(b.a),b:side(b.b)}]);
    }
    case 'fig': {
      const rows = getLearningVisuals(r.book.space_id);
      const v = rows.find(x=>x.id===b.visual_id) || rows.find(x=>x.key===b.visual_id);
      if (!v || v.status!=='approved') return `<figure class="bfig" data-pending-figure="${k}-${j}"><figcaption>${esc(b.caption || '图解')} · 暂无可用图解</figcaption></figure>`;
      return visualCard(v,{section:r.sections[k], block:j, caption:b.caption});
    }
    default: return '<p class="small muted">暂不支持显示此内容</p>';
  }
}
// Diagrams the owner approved for this chapter's points, unless a section already shows them.
function chapterFigures(r) {
  const own = new Set(r.chapter?.node_ids || []), shown = new Set((r.sections||[]).flatMap(s=>s.blocks.filter(b=>b.t==='fig').map(b=>b.visual_id)));
  const rows = r.sections?.length ? getLearningVisuals(r.book.space_id).filter(v=>v.status==='approved' && !shown.has(v.id) && !shown.has(v.key) && v.node_ids?.some(n=>own.has(n))) : [];
  return rows.length ? `<section class="bsec"><div class="bsh"><h2>本章图解</h2></div>${rows.slice(0,3).map(v=>visualCard(v,{})).join('')}</section>` : '';
}
function showReaderCite(r,button) {
  const cite = r.cites[button.dataset.i];
  if (!cite) return;
  const ref=cite.kind==='edited' && cite.orig_cite ? cite.orig_cite : cite;
  const source = LEARN.sources.get(r.book.space_id)?.find(s=>s.id===ref.source_id);
  const kind = {source:'资料',link:'联系',feynman:'费曼练习',chapter:'章节',visual:'图解',research:'科研',
    paper:'论文',calc:'计算',edited:'修改'}[cite.kind];
  const pop = document.createElement('div'), rect = button.getBoundingClientRect();
  document.getElementById('citepop')?.remove();
  pop.id = 'citepop'; pop.className = 'ctxmenu';
  pop.style.cssText = `width:320px;padding:12px;left:${rect.left}px;top:${rect.bottom+6}px`;
  pop.innerHTML = `<b>${esc(source?.title || kind || '出处')}</b>${cite.kind==='edited'?' · 经你确认，原出处仅供参考':''}<blockquote class="ansq">${esc(ref.quote || ref.expr || '未提供摘录')}</blockquote>${source?webSource(source):''}`;
  if (source?.kind==='research' && readerId(source.id) && ['source','research'].includes(ref.kind))
    addResearchSnapshot(r,button,pop,source.id);
  document.body.appendChild(pop);
  // The writer may have added this source after the list was read.
  if (!source && ref.kind==='source' && readerId(ref.source_id)) void API.get('/v1/learning/sources/'+ref.source_id).then(late => {
    if (!pop.isConnected || !activeReader(r) || late.id!==ref.source_id || late.space_id!==r.book.space_id) return;
    pop.firstElementChild.textContent=late.title;
    pop.insertAdjacentHTML('beforeend',webSource(late));
  }).catch(()=>{});
}
function liveReaderHtml() {
  const r = reader;
  if (S.ws!=='learning' || !activeReader(r)) return readerUnavailable('请从学习收纳打开一本书。');
  const {book:b, chapters, chapter:ch, sections} = r, i = S.bk.ch;
  const forge = `<button class="btn sm2" data-act="goForge" data-id="${b.id}">${ic('wand',14)}生成工坊</button>`;
  if (!ch) return sections ? uiState('empty','暂无可阅读的章节',{icon:'book',action:forge+' '+readerBack}) : readerUnavailable('正在读取书籍…');
  const parts = sections || [], count = parts.filter(s=>s.read_at).length;
  const draft = parts.length && ch.status==='draft';
  const move = j => chapters[j] ? `<button class="btn sm2 ${j>i?'primary':''}" data-act="bkCh" data-i="${j}">${j<i?'← ':''}${esc(chapters[j].title)}${j>i?' →':''}</button>` : '<span></span>';
  const nodes = LEARN.graphs.get(b.space_id)?.nodes.filter(n=>ch.node_ids?.includes(n.id)) || [];
  const sources = LEARN.sources.get(b.space_id) || [];
  r.cites = [];
  return `<div class="bk" data-live-book style="--bfs:${S.bk.fs}px;overflow-wrap:anywhere"><div class="bkbar">${readerBack}
    <span class="bkcrumb small muted">${esc(b.title)} / 第 ${i+1} 章</span>
    <select class="bkchsel" data-act="bkChSel" aria-label="跳到章节">${chapters.map((c,j)=>`<option value="${j}" ${i===j?'selected':''}>${j+1}. ${esc(c.title)}</option>`).join('')}</select>
    <span class="bktools"><button class="tool" data-act="bkFs" data-d="-1" aria-label="缩小字号">A−</button>
      <button class="tool" data-act="bkFs" data-d="1" aria-label="放大字号">A+</button><button class="tool" data-act="lReader" aria-pressed="${!!S.readerView}">读者视图</button>${readerMarkButton(r)}<button class="tool" data-act="bookNotes">学习笔记</button><button class="tool" data-reader-site>公开站</button></span></div>
    <div class="bkgrid"><nav class="bktoc" aria-label="目录"><b class="small muted">目录</b><ol>
    ${chapters.map((c,j)=>`<li class="${i===j?'on':''}"><button data-act="bkCh" data-i="${j}" ${i===j?'aria-current="true"':''}>
      <span class="tci">${j+1}</span><span>${esc(c.title)}</span>${i===j&&count&&count===parts.length?ic('check',13):''}</button>
      ${i===j ? `<ol>${parts.map((s,k)=>`<li><button data-act="bkSec" data-i="${k}">${esc(s.title)} ${s.read_at?ic('check',13):''}</button></li>`).join('')}</ol>` : ''}</li>`).join('')}</ol></nav>
    <article class="bkcard${S.readerView?' readerv':''}"><header class="bkhead">${coverSvg(b,112)}
      <div><span class="tlk"><b class="kind">${esc(b.kind)}</b> 第 ${i+1} / ${chapters.length} 章</span><h1>${esc(ch.title)}</h1>
      <div class="bkmeta small muted">${ch.status==='draft'?'草稿':ch.status==='final'?'定稿':''}
        ${parts.length ? `已读 ${count} / ${parts.length} 节` : ''} ${ch.read_minutes>0 ? `约 ${Number(ch.read_minutes)} 分钟阅读` : ''}
        ${parts.length ? listenChapter() : ''}</div></div></header>
      <div class="bkbody">${parts.map((s,k)=>`<section class="bsec${draft?' dsecx '+s.review:''}">
        <div class="bsh${draft?' dsech':''}"><h2>${esc(s.title)}</h2>${listenButton(k)}
        ${draft ? `<span class="pill2 ${s.review==='ok'?'run':s.review==='wrong'?'bad2':''}">${({ok:'已采纳',wrong:'有误',pending:'待审核'})[s.review]}</span>
          ${s.rewrites?'<span class="pill2 f-open">已按反馈重写</span>':''}${councilButton(`data-reader-council="${k}" style="margin-left:auto"`)}` : ''}</div>
        ${s.blocks.map((block,j)=>readerEditBlock(r,k,j,readerBlock(block,r,k,j))).join('')}
        <div class="bprov"><span class="small muted">${(s.authors||[]).filter(a=>a.role==='write').map(a=>'写作 · '+esc(a.executor)).join('、')}
          ${draft ? '' : ({ok:'已采纳',wrong:'有误',pending:'未审核'})[s.review]}</span>
          ${readerSectionMarks(r,k)}${readerEditStatus(r,k)}<label class="chk small" style="margin-left:auto"><input type="checkbox" data-act="secRead" data-i="${k}" ${s.read_at?'checked disabled':r.saving?'disabled':''}> ${r.marking===s.id?'保存中…':'读完了'}</label></div>
        ${draft ? reviewControls(r,s,k) : ''}</section>`).join('') ||
        `<div class="genph">${sections ? '本章暂无正文 '+forge : uiState('loading','正在读取章节…',{lines:5})}</div>`}<div data-chapter-figures>${chapterFigures(r)}</div></div>
      ${draft ? reviewFooter(r) : ''}<section class="bend"><div class="qbox"><div class="qboxh"><h2>${ic('medal',18)} 本章考核</h2><button class="link small" data-reader-exam>考核中心 →</button></div>${parts.length?'<div data-chapter-quiz><button class="btn sm2" data-reader-quiz>查看本章考题与进度</button></div>':''}</div><div class="bnav">${move(i-1)}${nodes.length?'<button class="btn sm2" data-reader-review>进入复习</button>':''}${move(i+1)}</div></section></article>
    <aside class="bkrail">${readerMarkRail(r)}<div class="rcard"><b>本章知识点</b><ul class="rnodes">${nodes.map(n=>`<li>${esc(n.label)}</li>`).join('')||'<li>暂无知识点</li>'}</ul></div>
      <div class="rcard"><b>学习空间资料 ${sources.length}</b>${learningMaterials(b.space_id,sources,'rsrc')}</div>
      ${forge}</aside></div></div>`;
}
const sampleBook = PANEL_EXTRA.book;
PANEL_EXTRA.book = () => LIVE.on ? liveReaderHtml() : sampleBook();
document.addEventListener('click',e=>{
  if (LIVE.on && S.ws==='learning' && e.target.closest('[data-reader-site]') && activeReader(reader))
    openLiveSite(reader.book.id);
  const hall = LIVE.on && e.target.closest('[data-reader-council]'), s = hall && activeReader(reader) && reader.sections?.[hall.dataset.readerCouncil];
  if (s) void councilWindow('learning_section',s.id);
});

// These three were separate panels in an old layout. Say where the same thing lives now.
const oldPanel = id => {
  if (id==='kmap') return uiState('empty','还没有知识网',{icon:'graph',hint:'新建学习空间并导入一份资料，抽取出的知识点会出现在这里。'});
  const [text,panel,label] = {course:['章节已并入阅读器','book','打开阅读器'],topics:['话题已并入知识网','kmap','打开知识网'],
    cards:['卡片已并入知识网的「复习到期」','kmap','去复习']}[id];
  return uiState('empty',text,{icon:'book',action:`<button class="btn sm2" data-old-panel="${panel}" data-mode="${id==='cards'?'review':''}">${label}</button>`});
};
document.addEventListener('click',e=>{
  const b=e.target.closest('[data-old-panel]');
  if (!b || !LIVE.on) return;
  if (b.dataset.mode && realCourse()) km().mode=b.dataset.mode;
  openPanel(b.dataset.oldPanel); render();
});
for (const id of ['course','topics','cards','kmap']) {
  const example = PANEL_EXTRA[id];
  PANEL_EXTRA[id] = () => !LIVE.on || (id === 'kmap' && realCourse()) ? example() : oldPanel(id);
}
document.addEventListener('click', e => {
  const b = e.target.closest('[data-live-book] [data-act]');
  if (!b || !LIVE.on || !activeReader(reader)) return;
  const i = Number(b.dataset.i);
  if (['dRev','dRevNo','dFeedback','dFinal','dFinalNo'].includes(b.dataset.act)) reviewAction(reader,b,i);
  else if (b.dataset.act === 'bookNotes') openLiveNote(reader.book.space_id);
  else if (b.dataset.act === 'bkCh') void openLiveChapter(i);
  else if (b.dataset.act === 'bkSec') b.closest('.bk').querySelectorAll('.bsec')[i]?.scrollIntoView({block:'start'});
  else if (b.dataset.act === 'readerCite') showReaderCite(reader,b);
  else return;
  e.stopImmediatePropagation();
}, true);
document.addEventListener('input', e => {
  if (activeReader(reader) && reader.edit && e.target.matches('[data-live-book] [data-feedback]'))
    reader.edit.text = e.target.value;
});
document.addEventListener('change', e => {
  const b = e.target.closest('[data-live-book] [data-act]');
  if (!b || !LIVE.on || !activeReader(reader)) return;
  if (b.dataset.act === 'bkChSel') void openLiveChapter(Number(b.value));
  else if (b.dataset.act === 'secRead') void saveReader(reader,'read',Number(b.dataset.i));
  else return;
  e.stopImmediatePropagation();
}, true);
