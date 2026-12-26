/* L-06. The open chapter owns its requests, selection and private annotations.
 * Never put these in the sample reader's state or in the saved layout. */
function closeReaderMarks() {
  document.getElementById('live-selection')?.remove();
  if (reader) reader.marks = null;
}
const markCurrent = (r,m) => LIVE.on && activeReader(r) && m && r.marks===m;
const markText = t => String(t).replace(/\[\[[\da-f-]{36}\|([^\]]+)\]\]/gi,'$1');
const markUrl = r => '/v1/learning/books/'+r.book.id+'/annotations';
function scrollMark(selector) {
  document.querySelector('[data-live-book] '+selector)?.scrollIntoView({block:'center'});
}
function validMark(a,r) {
  return readerId(a?.id) && a.book_id===r.book.id && a.anchor && typeof a.anchor==='object' &&
    validReaderVersion(a.section_revision) && validReaderVersion(a.version) &&
    typeof a.orphaned==='boolean' && typeof a.body==='string' &&
    ['highlight','comment','ink','pin'].includes(a.kind) && ['yellow','green','wavy'].includes(a.color) &&
    Array.isArray(a.replies) && a.replies.every(p=>typeof p?.text==='string');
}
function initReaderMarks(r) {
  if (!r.sections?.length) return;
  const m = r.marks = {rows:[], spots:new Map(), loading:true};
  void (async()=>{
    try {
      const data = await API.get(markUrl(r));
      if (!markCurrent(r,m)) return;
      if (!Array.isArray(data) || !data.every(a=>validMark(a,r)) ||
          new Set(data.map(a=>a.id)).size!==data.length) return readerFailure(r);
      await learningOwner(r.owner);
      if (!markCurrent(r,m)) return;
      m.total=data.length;
      m.rows = data.filter(a=>a.anchor.chapter_id===r.chapter.id &&
        r.sections.some(s=>s.id===a.anchor.section_id));
      indexReaderMarks(r,m);
    } catch (e) {
      if (!markCurrent(r,m)) return;
      if ([401,403,404].includes(e.status)) return readerFailure(r);
      m.error = true;
    }
    m.loading = false;
    updateMarkViews(r,true);
  })();
}

// Offsets refer to Unicode characters of the visible sentence. After a rewrite
// match the stable sentence first, then a unique quote within this section.
// An ambiguous match stays in the summary and never paints unrelated prose.
function markSpot(s,a) {
  const {quote,sid,offset,block_idx:j,kind,visual_id} = a.anchor;
  if (a.orphaned || a.section_revision>s.revision) return;
  if (kind==='visual') {
    const block = s.blocks[j];
    if (block?.t==='fig' && block.visual_id===visual_id && a.section_revision===s.revision)
      return {j,n:0,start:0,visual:true};
    return;
  }
  if (typeof quote!=='string' || !quote.trim() || !['comment','highlight'].includes(a.kind)) return;
  const all = [], same = [];
  for (const [b,block] of s.blocks.entries()) {
    if (block.t!=='p') continue;
    for (const [n,line] of block.s.entries()) {
      const t = markText(line.text);
      for (let p=t.indexOf(quote);p>=0;p=t.indexOf(quote,p+1)) {
        const loc = {j:b,n,start:p,end:p+quote.length};
        if (sid && sid===line.sid) {
          if (s.revision===a.section_revision && b===j && Array.from(t.slice(0,p)).length===offset) return loc;
          if (same.length<2) same.push(loc);
        }
        if (all.length<2) all.push(loc);
        if (same.length>=2 && s.revision!==a.section_revision) return;
        if (all.length>=2 && line.sid!==sid) break;
      }
    }
  }
  const choices = same.length?same:all;
  return choices.length===1 ? choices[0] : null;
}
function indexReaderMarks(r,m) {
  const rows = m.rows.map(a=>{
    const k = r.sections.findIndex(s=>s.id===a.anchor.section_id);
    return {a,k,pos:markSpot(r.sections[k],a)};
  });
  rows.sort((a,b)=>a.k-b.k || (a.pos?.j??Infinity)-(b.pos?.j??Infinity) ||
    a.pos?.n-b.pos?.n || a.pos?.start-b.pos?.start);
  m.items=rows;
  m.spots.clear();
  let num=0;
  rows.forEach((x,i)=>{
    x.i=i;
    if (x.a.kind==='comment') x.num=++num;
    if (!x.pos || x.pos.visual) return;
    const key=[x.k,x.pos.j,x.pos.n].join(':');
    if (!m.spots.has(key)) m.spots.set(key,[]);
    m.spots.get(key).push(x);
  });
}
function readerSentence(r,k,j,n,text) {
  if (S.readerView) return readerText(text);
  const t=markText(text), key=[k,j,n].join(':'), spots=r.marks?.spots.get(key) || [];
  // Split at boundaries before escaping. Intersecting annotations never splice
  // user HTML, citation buttons or other markup into the selected text.
  const edges=[...new Set([0,t.length,...spots.flatMap(x=>[x.pos.start,x.pos.end])])].sort((a,b)=>a-b);
  let html='';
  for (let p=1;p<edges.length;p++) {
    const first=edges[p-1], last=edges[p];
    const match=spots.filter(x=>x.pos.start<=first && x.pos.end>=last);
    let part=esc(t.slice(first,last));
    for (const type of new Set(match.map(x=>x.num?'comment':x.a.color))) {
      const cls={comment:'cmk',yellow:'hl-y',green:'hl-g',wavy:'hl-u'}[type];
      part=`<mark class="${cls}">${part}</mark>`;
    }
    html+=part;
  }
  return `<span data-mwrap><span class="snt" data-msentence="${key}">${html}</span>`+spots.filter(x=>x.num).map(x=>
    `<button data-mact="focus" data-mi="${x.i}" aria-label="批注 ${x.num}"><sup class="cmn">${x.num}</sup></button>`).join('')+'</span>';
}

function readerSectionMarks(r,k) {
  return S.readerView?'':`<button class="link small" data-mact="history" data-mi="${k}">修订历史 · ${r.sections[k].revision}</button>`;
}
function readerMarkButton(r) {
  const m=r.marks;
  if (!m || S.readerView) return '';
  return `<button class="tool" data-mact="summary">${ic('comment',14)} 本章标注 ${m.loading?'…':m.error?'!':m.rows.length}</button>`;
}
function historyBlock(b) {
  const parts = b.t==='p' ? b.s.map(s=>s.text) : b.t==='list' ? b.items :
    b.t==='flow' ? [b.title,...b.steps.flat()] : b.t==='cmp' ? [b.title,b.start,b.a.h,...b.a.steps,b.a.end,b.b.h,...b.b.steps,b.b.end] :
    b.t==='table' ? [b.title,...b.head,...b.rows.flat()].filter(Boolean) : b.t==='code' ? [b.title,b.text].filter(Boolean) :
    [b.t==='fig'?'图解 · '+b.caption:b.text||'暂不支持此内容'];
  return `<p class="cmt">${parts.map(readerText).join(b.t==='p'?'':' · ')}</p>`;
}
async function readerHistory(r,m,k) {
  const s=r.sections[k];
  if (!s) return;
  const h=m.history={title:s.title,body:uiState('loading','正在读取修订历史…',{compact:true})};
  updateMarkViews(reader); scrollMark('[data-mhistory]');
  try {
    const items=await API.get('/v1/learning/sections/'+s.id+'/revisions');
    if (!markCurrent(r,m) || m.history!==h) return;
    await learningOwner(r.owner);
    if (!markCurrent(r,m) || m.history!==h) return;
    if (!Array.isArray(items) || !items.every(x=>validReaderVersion(x.revision) &&
        typeof x.source==='string' && Array.isArray(x.blocks)) ||
        new Set(items.map(x=>x.revision)).size!==items.length) throw Error();
    items.sort((a,b)=>b.revision-a.revision);
    if (items.length && items[0].revision!==s.revision) return refreshReader(r);
    h.body=items.map(v=>`<details><summary>第 ${v.revision} 版${s.revision===v.revision?' · 当前':''} · ${esc(v.source)}</summary>
      <div class="small muted">${esc(v.created_at||'')}</div>${v.blocks.map(historyBlock).join('')}</details>`).join('') || '暂无修订记录';
  } catch (e) {
    if (!markCurrent(r,m) || m.history!==h) return;
    if ([401,403,404].includes(e.status)) return readerFailure(r);
    h.body='修订历史加载失败，请重试';
  }
  updateMarkViews(reader); scrollMark('[data-mhistory]');
}

// Refresh only the private controls and changed phrases. A frame in the
// same section may be playing a visual and must not lose its playback state.
function updateMarkViews(r,paint=false) {
  if (!activeReader(r) || !r.marks || S.readerView) return;
  for (const book of document.querySelectorAll('[data-live-book]')) {
    const summary=book.querySelector('[data-mact="summary"]'), rail=book.querySelector('[data-mrail]');
    if (!summary || !rail) continue;
    summary.outerHTML=readerMarkButton(r);
    book.querySelector('[data-mhistory]')?.remove();
    rail.outerHTML=readerMarkRail(r);
    if (paint) book.querySelectorAll('iframe[data-section]').forEach(syncFigurePins);
    if (paint) for (const span of book.querySelectorAll('[data-msentence]')) {
      const key=span.dataset.msentence;
      if (!r.marks.spots.has(key) && !span.querySelector('mark')) continue;
      const [k,j,n]=key.split(':').map(Number);
      const line=r.sections[k]?.blocks[j]?.s?.[n];
      if (line) span.closest('[data-mwrap]').outerHTML=readerSentence(r,k,j,n,line.text);
    }
  }
}
function markCaption(anchor) {
  if (anchor.kind==='visual' && Number.isSafeInteger(anchor.step) && anchor.step>=0)
    return '图解 · 第 '+(anchor.step+1)+' 步';
  return typeof anchor.quote==='string' ? anchor.quote : '原文';
}
function markComposer(m) {
  if (!m.form) return '';
  const f=m.form, reply=!!f.reply, edit=!!f.edit, off=m.busy?'disabled':'';
  return `<div class="cmc on" data-mform>
    <b>${reply?'回复批注':edit?'编辑批注':'添加批注'}</b><span class="cmq nq">${esc(markCaption(f.anchor))}</span>
    <textarea class="cmta" aria-label="${reply?'回复内容':'批注内容'}" maxlength="${reply?1000:2000}" rows="3" ${off}>${esc(f.text)}</textarea>
    <div class="cmbtn"><button class="btn sm2" data-mact="cancel" ${off}>取消</button>
    <button class="btn primary sm2" data-mact="save" ${off}>${reply?'保存回复':edit?'保存修改':'保存批注'}</button></div></div>`;
}
function readerMarkRail(r) {
  const m=r.marks;
  if (!m || S.readerView) return '';
  const h=m.history, off=m.busy?'disabled':'';
  const history=h?`<div class="rcard" data-mhistory><div class="row"><b>修订历史 · ${esc(h.title)}</b>
    <button class="tool" aria-label="关闭修订历史" data-mact="noHistory">${ic('x',14)}</button></div>${h.body}</div>`:'';
  const rows=(m.items||[]).map(x=>{
    const a=x.a;
    return `<div class="cmc" data-mcard="${x.i}">
      <div class="cmh">${x.num?`<span class="cmb">${x.num}</span> 批注`:a.kind==='highlight'?'勾画':'图上标注'}
        ${x.pos?'':'<span class="small muted">原文已改</span>'}
        <div class="cmtools">${x.num?`<button class="tool" data-mact="rewrite" data-mi="${x.i}" ${off}>编辑</button>`:''}<button class="tool" data-mact="delete" data-mi="${x.i}" ${off}>删除</button></div></div>
      <button class="link cmq" data-mact="jump" data-mi="${x.i}" ${x.pos?'':'disabled'}>${esc(markCaption(a.anchor))}</button>
      ${a.body?`<p class="cmt">${esc(a.body)}</p>`:''}
      ${a.replies.map(p=>`<div class="cmr"><b>${p.who==='me'?'我':esc(p.name||p.who||'回复')}</b><p style="white-space:pre-wrap">${esc(p.text)}</p></div>`).join('')}
      ${x.num && a.replies.length<50 ? `<button class="link cmrb" data-mact="reply" data-mi="${x.i}" ${off}>回复</button>${x.pos && !x.pos.visual?` <button class="link cmrb" data-mact="askReply" data-mi="${x.i}" ${off}>请 Bot 回答</button>`:''}`:''}</div>`;
  }).join('');
  return history+`<div class="rcard" data-mrail><div class="row"><b>本章标注</b>
      <button class="tool" data-mact="reload" ${m.loading || m.busy?'disabled':''}>刷新</button></div>
    ${m.total>=2000?'<p class="small muted">本书已达读取上限，请整理后再新增标注。</p>':''}
    <div class="cmside">${markComposer(m)}${rows || `<span class="small muted">${m.loading?'正在读取标注…':m.error?'无法读取标注，请刷新':'选中一句里的文字，添加批注或勾画。'}</span>`}</div></div>`;
}
// The bot sees the current passage and the comment. The user files its answer as a reply.
function askForMark(r,x,element) {
  const s=r.sections[x.k], line=s.blocks[x.pos.j].s[x.pos.n];
  openReaderQuestion(r,x.k,x.pos.j,element,{chapter_id:r.chapter.id,section_id:s.id,block_idx:x.pos.j,sid:line.sid,
    quote:x.a.anchor.quote,offset:Array.from(markText(line.text).slice(0,x.pos.start)).length},{draft:x.a.body,reply:x.a});
}
function mayAddMark(m) {
  if (reader?.edits?.busy || reader?.edits?.form) { toast('请先处理当前修改或补充'); return false }
  if (!m || m.busy || S.readerView) return false;
  if (m.loading) { toast('正在读取标注，请稍后再试'); return false }
  if (m.error || m.total>=2000) { toast(m.error?'请先刷新标注':'本书标注已达读取上限'); return false }
  return true;
}
function markForm(m,anchor,text='',reply=null,edit=null) {
  if (reader?.edits?.busy || reader?.edits?.form) return toast('请先处理当前修改或补充');
  if (m.busy || (m.form?.text && !uiGuard('放弃没有保存的批注？'))) return;
  m.form={anchor,text,reply,edit};
  updateMarkViews(reader); scrollMark('[data-mform]');
  document.querySelector('[data-live-book] [data-mform] textarea')?.focus({preventScroll:true});
}
function readerVisualNote(r,section,anchor,text) {
  if (!activeReader(r) || !r.sections?.includes(section) || !mayAddMark(r.marks)) return;
  const b=section.blocks[anchor.block_idx];
  if (anchor.kind!=='visual' || b?.t!=='fig' || b.visual_id!==anchor.visual_id ||
      anchor.chapter_id!==r.chapter.id || anchor.section_id!==section.id ||
      !Number.isSafeInteger(anchor.step) || anchor.step<0 || typeof text!=='string') return;
  markForm(r.marks,anchor,text);
}
function sameAnchor(a,b) {
  return Object.keys(a).length===Object.keys(b).length &&
    Object.keys(a).every(k=>Object.hasOwn(b,k) && JSON.stringify(a[k])===JSON.stringify(b[k]));
}
async function writeReaderMark(r,m,{anchor,text='',color,reply,remove,edit,message}) {
  if (!markCurrent(r,m) || m.busy || m.loading || m.error || S.readerView) return;
  if (r.edits?.busy || r.edits?.form) return toast('请先处理当前修改或补充');
  if (r.saving) { toast('正在保存本章，请稍后再试'); return }
  const s=r.sections.find(s=>s.id===anchor.section_id);
  if (!s || r.chapter.id!==anchor.chapter_id) return;
  const body=text.trim();
  if (edit && body===edit.body) { m.form=null; updateMarkViews(reader); return }
  if (!remove && !color && !message && (!body || body.length>(reply?1000:2000))) {
    toast('请检查批注内容和长度'); return;
  }
  const current=remove||reply||edit;
  if (current ? !m.rows.includes(current) : !mayAddMark(m)) return;
  m.busy=true;
  updateMarkViews(reader);
  try {
    await learningOwner(r.owner);
    if (!markCurrent(r,m)) return;
    const kind=color?'highlight':'comment';
    const saved=remove ? await API.req('DELETE',`/v1/learning/annotations/${remove.id}?version=${remove.version}`) :
      reply ? await API.post(`${markUrl(r)}/${reply.id}/replies`,message?{message_id:message,version:reply.version}:{text:body,version:reply.version}) :
      edit ? await API.req('PATCH',`${markUrl(r)}/${edit.id}`,{body,version:edit.version}) :
      await API.post(markUrl(r),{anchor,body,kind,color:color||'yellow',expected_revision:s.revision});
    if (!markCurrent(r,m)) return;
    await learningOwner(r.owner);
    if (!markCurrent(r,m)) return;
    if (remove) {
      if (saved!==null) throw Error();
      m.rows=m.rows.filter(a=>a!==remove);
      if (m.form?.reply===remove) m.form=null;
      if (m.total>=2000) {
        // An older client may already have more rows than the book endpoint returns.
        initReaderMarks(r); updateMarkViews(r); toast('已删除标注'); return;
      }
      m.total--;
    } else {
      if (!validMark(saved,r) || !sameAnchor(anchor,saved.anchor)) throw Error();
      if (reply) {
        if (saved.id!==reply.id || saved.kind!==reply.kind || saved.version!==reply.version+1 ||
            saved.section_revision!==reply.section_revision || saved.replies.length!==reply.replies.length+1 ||
            (message ? saved.replies.at(-1).who==='me' : saved.replies.at(-1).text!==body || saved.replies.at(-1).who!=='me')) throw Error();
        m.rows[m.rows.indexOf(reply)]=saved;
      } else if (edit) {
        if (saved.id!==edit.id || saved.body!==body || saved.version!==edit.version+1 ||
            saved.replies.length!==edit.replies.length) throw Error();
        m.rows[m.rows.indexOf(edit)]=saved;
      } else {
        if (saved.kind!==kind || saved.body!==body || saved.color!==(color||'yellow') ||
            saved.section_revision!==s.revision || saved.version!==1 || m.rows.some(a=>a.id===saved.id)) throw Error();
        m.rows.push(saved); m.total++;
      }
      if (!color && !message) m.form=null;
    }
    indexReaderMarks(r,m);
    m.busy=false; updateMarkViews(r,true);
    if (!remove && !color) scrollMark(`[data-mcard="${m.items.find(x=>x.a===saved).i}"]`);
    toast(remove?'已删除标注':reply?'已保存回复':edit?'已修改批注':color?'已保存勾画':'已保存批注');
  } catch (e) {
    if (!markCurrent(r,m)) return;
    m.busy=false;
    if ([401,403,404].includes(e.status)) return readerFailure(r);
    if (e.status===409) {
      if (!r.saving) return refreshReader(r);
      toast('标注或章节有更新，请重新打开本章');
      m.error=true; updateMarkViews(r); return;
    }
    if (e.status===422) { updateMarkViews(reader); toast('标注未保存，请检查内容'); return }
    // A lost or malformed response is not proof of failure. Read back the
    // authoritative list before allowing another non-idempotent write.
    toast('未确认标注结果，请核对后重试');
    initReaderMarks(r); updateMarkViews(reader);
  }
}

function pickReaderText() {
  const r=reader,m=r?.marks,sel=getSelection();
  document.getElementById('live-selection')?.remove();
  if (!markCurrent(r,m) || !sel?.rangeCount || sel.isCollapsed || S.readerView || m.busy) return;
  const range=sel.getRangeAt(0), node=range.startContainer;
  const span=(node.nodeType===1?node:node.parentElement)?.closest('[data-live-book] [data-msentence]');
  if (!span || !span.contains(range.endContainer)) return;
  const [k,j,n]=span.dataset.msentence.split(':').map(Number);
  const section=r.sections[k], sentence=section?.blocks[j]?.s?.[n];
  const quote=range.toString();
  if (!sentence?.sid || !quote.trim() || span.textContent!==markText(sentence.text)) return;
  const prefix=range.cloneRange();
  prefix.selectNodeContents(span); prefix.setEnd(node,range.startOffset);
  const anchor={chapter_id:r.chapter.id,section_id:section.id,block_idx:j,sid:sentence.sid,
    quote,offset:Array.from(prefix.toString()).length};
  const bar=document.createElement('div'), rect=range.getBoundingClientRect();
  bar.id='live-selection'; bar.className='bksel';
  bar.setAttribute('role','toolbar'); bar.setAttribute('aria-label','选中文字的操作');
  bar.style.maxWidth='calc(100vw - 16px)'; bar.style.flexWrap='wrap';
  bar.innerHTML=`<button data-pick="ask">${ic('ask',14)}问</button><button data-pick="comment">${ic('comment',14)}批注</button><span class="bsep"></span>
    <button data-pick="yellow" aria-label="黄色勾画"><i class="sw y"></i></button>
    <button data-pick="green" aria-label="绿色勾画"><i class="sw g"></i></button>
    <button data-pick="wavy"><u>划线</u></button>
    ${r.chapter.status==='draft'?'<button data-pick="edit">修改</button><button data-pick="ai">AI 改</button>':''}
    <button data-pick="add">补充</button>`;
  bar.onclick=e=>{
    const pick=e.target.closest('[data-pick]')?.dataset.pick;
    if (!pick || !markCurrent(r,m) || !span.isConnected) return;
    bar.remove(); sel.removeAllRanges();
    if (pick==='ask') return openReaderQuestion(r,k,j,rect,anchor);
    if (pick==='ai') return openReaderRewrite(r,k,j,rect);
    if (pick==='edit'||pick==='add') return openReaderEdit(r,k,j,pick);
    if (!mayAddMark(m)) return;
    if (pick==='comment') markForm(m,anchor);
    else void writeReaderMark(r,m,{anchor,color:pick});
  };
  document.body.appendChild(bar);
  bar.style.left=Math.max(8,Math.min(innerWidth-bar.offsetWidth-8,rect.left))+'px';
  bar.style.top=Math.max(8,Math.min(innerHeight-bar.offsetHeight-8,rect.top>60?rect.top-bar.offsetHeight-8:rect.bottom+8))+'px';
}
for (const type of ['mouseup','keyup','touchend']) document.addEventListener(type,e=>{
  if (e.target.closest('[data-live-book] .bkbody')) pickReaderText();
});
document.addEventListener('pointerdown',e=>{
  if (!e.target.closest('#live-selection')) document.getElementById('live-selection')?.remove();
});
document.addEventListener('keydown',e=>{
  if (e.key==='Escape') document.getElementById('live-selection')?.remove();
});
document.addEventListener('input',e=>{
  if (activeReader(reader) && reader.marks?.form && e.target.matches('[data-live-book] [data-mform] textarea'))
    reader.marks.form.text=e.target.value;
});
document.addEventListener('click',e=>{
  const b=e.target.closest('[data-live-book] [data-mact]'), r=reader, m=r?.marks;
  if (!b || !markCurrent(r,m) || S.readerView) return;
  const i=Number(b.dataset.mi), x=m.items?.[i];
  switch(b.dataset.mact) {
    case 'history': return void readerHistory(r,m,i);
    case 'noHistory': m.history=null; updateMarkViews(reader); return;
    case 'summary': return scrollMark('[data-mrail]');
    case 'focus': if (x) scrollMark(`[data-mcard="${i}"]`); return;
    case 'jump':
      if (x?.pos?.visual) jumpToFigure(x);
      else if (x?.pos) scrollMark(`[data-msentence="${x.k}:${x.pos.j}:${x.pos.n}"]`);
      return;
    case 'reload':
      if (!m.loading && !m.busy && (!m.form?.text || uiGuard('放弃没有保存的批注？'))) { initReaderMarks(r); updateMarkViews(reader) }
      return;
    case 'reply': if (x?.num) markForm(m,x.a.anchor,'',x.a); return;
    case 'rewrite': if (x?.num) markForm(m,x.a.anchor,x.a.body,null,x.a); return;
    case 'askReply': if (x?.num && x.pos && !x.pos.visual) askForMark(r,x,b); return;
    case 'cancel': if (!m.busy) { m.form=null; updateMarkViews(reader) } return;
    case 'save': if (m.form) void writeReaderMark(r,m,m.form); return;
    case 'delete':
      if (x && !m.busy) void uiAsk('删除这条标注及其回复？','删除',true).then(yes=>{ if (yes && markCurrent(r,m) && !m.busy) void writeReaderMark(r,m,{anchor:x.a.anchor,remove:x.a}) });
  }
});
