/* L-05. A learning note belongs to one learning space, not a conversation.
 * Drafts stay in memory, and opening the editor never writes or publishes. */
const noteOrigins = {manual:'手写',reading:'阅读',feynman:'费曼练习',review:'复习',interview:'面试',answer:'问答'};
const notePath = '/v1/learning/notes';
const sampleNotes = PANEL_EXTRA.lnote;
let liveNotes = null;
const noteSpace = id => LEARN.spaces.find(s=>s.id===id && readerId(id));
const currentNotes = n => n && n===liveNotes && LIVE.on && LIVE.uid===n.owner &&
  S.ws==='learning' && S.lc===n.course && noteSpace(n.space);
function noteResponse(n) {
  if (currentNotes(n)) return true;
  // An inactive workspace must not keep a request marked as busy forever.
  if (liveNotes===n) liveNotes = null;
  return false;
}
const noteValid = (row,n) => readerId(row?.id) && row.space_id===n.space && validReaderVersion(row.version) &&
  typeof row.title==='string' && typeof row.body==='string' && typeof row.public==='boolean' &&
  (row.created_at==null || typeof row.created_at==='string') &&
  typeof row.origin==='string' && Object.hasOwn(noteOrigins,row.origin);
function paintNotes(n) {
  if (!currentNotes(n)) return;
  for (const host of document.querySelectorAll('[data-live-notes]')) host.outerHTML = PANEL_EXTRA.lnote();
}
function startNotes(space,edit=null) {
  const n = liveNotes = {space,owner:LIVE.uid,course:S.lc,edit,items:new Map(),busy:true};
  queueMicrotask(()=>loadNotes(n));
}
function leaveNotes() {
  const n = liveNotes;
  if (!currentNotes(n)) return true;
  if (n.saving) return false;
  if (!n.edit) return true;
  const old = n.items.get(n.edit.id);
  return n.edit.title===(old?.title || '') && n.edit.body===(old?.body || '') ||
    uiGuard('放弃没有保存的笔记？');
}
function openLiveNote(spaceId,text,origin='reading') {
  if (!LIVE.on || !LIVE.uid || !noteSpace(spaceId) || typeof origin!=='string' || !Object.hasOwn(noteOrigins,origin) ||
      (text!==undefined && typeof text!=='string')) return toast('学习空间不可用');
  if (text===undefined && currentNotes(liveNotes) && liveNotes.space===spaceId && liveNotes.edit) {
    openPanel('lnote'); render(); return;
  }
  if (!leaveNotes()) return;
  S.ws = 'learning';
  startNotes(spaceId,text===undefined ? null : {
    title:[...text.trim().split('\n')[0]].slice(0,60).join(''),body:text,origin,public:false,
  });
  openPanel('lnote'); render();
}
function unavailableNotes(n) {
  n.items.clear(); n.selected = n.edit = null;
  n.failed = true; n.busy = n.saving = false;
  n.error = '无法读取笔记，请刷新重试';
  paintNotes(n);
}
async function loadNotes(n,conflict=false) {
  if (!noteResponse(n)) return;
  n.busy = true; n.error = '';
  paintNotes(n);
  try {
    const rows = await API.get(notePath+'?space='+encodeURIComponent(n.space));
    if (!noteResponse(n)) return;
    await learningOwner(n.owner);
    if (!noteResponse(n)) return;
    if (!Array.isArray(rows) || rows.length>200 || rows.some(row=>!noteValid(row,n))) throw Error();
    const items = new Map(rows.map(row=>[row.id,row]));
    if (items.size!==rows.length) throw Error();
    n.items = items;
    if (!items.has(n.selected)) n.selected = null;
    n.failed = n.busy = n.saving = false;
    if (conflict) {
      n.conflict = !!n.edit;
      n.error = n.edit ? '笔记已变化，未覆盖新版本。请复制需要保留的草稿，取消编辑后再核对。' :
        '笔记已变化，未删除。请核对最新内容。';
    }
    paintNotes(n);
  } catch { if (noteResponse(n)) unavailableNotes(n) }
}
async function writeNote(n,remove=false) {
  if (!currentNotes(n) || n.busy || n.conflict || n.failed) return;
  const old = n.items.get(n.selected), edit = n.edit;
  if (remove ? (!old || edit) : (!edit || edit.id!==old?.id)) return;
  const title = edit?.title.trim(), body = edit?.body;
  if (!remove && (!title || [...title].length>120 || [...body].length>20000)) {
    toast('请输入 1 至 120 字的标题，正文最多 20000 字'); return;
  }
  if (remove && !await uiAsk('删除这条学习笔记？删除后不能恢复。', '删除', true)) return;
  if (!remove && old && edit.public && !await uiAsk(old.public?'保存对公开笔记的修改？':
    '把这条笔记标为公开？以后发布公开站时可以选择带上它。', '保存')) return;
  n.busy = n.saving = true; n.error = '';
  paintNotes(n);
  try {
    await learningOwner(n.owner);
    if (!noteResponse(n)) return;
    const path = old ? notePath+'/'+old.id : notePath;
    const saved = remove ? await API.req('DELETE',path+'?version='+old.version) :
      old ? await API.patch(path,{version:old.version,title,body,...(edit.public!==old.public?{public:edit.public}:{})}) :
      await API.post(path,{space_id:n.space,title,body,origin:edit.origin});
    if (!noteResponse(n)) return;
    await learningOwner(n.owner);
    if (!noteResponse(n)) return;
    if (remove) {
      if (saved!==null) throw Error();
      n.items.delete(old.id); n.selected = null;
    } else {
      if (!noteValid(saved,n) || saved.title!==title || saved.body!==body ||
          saved.origin!==edit.origin || saved.public!==edit.public ||
          (old ? saved.id!==old.id || saved.version!==old.version+1 : n.items.has(saved.id))) throw Error();
      if (old) n.items.set(old.id,saved);
      else n.items = new Map([[saved.id,saved],...n.items].slice(0,200));
      n.selected = saved.id;
    }
    n.edit = null;
  } catch (err) {
    if (!noteResponse(n)) return;
    if (err.status===409) return loadNotes(n,true);
    if ([401,403,404].includes(err.status)) return unavailableNotes(n);
    n.error = '未确认操作结果，请核对后重试';
  }
  n.busy = n.saving = false;
  paintNotes(n);
}
function noteMeta(row) {
  return `<span class="small muted">${noteOrigins[row.origin]}${row.created_at?' · '+esc(row.created_at.slice(0,10)):''}</span>
    <span class="pill2 ${row.public?'':'bot'}">${row.public?'公开':'私有'}</span>`;
}
function notesBody(n) {
  const row = n.items.get(n.selected), edit = n.edit;
  const off = n.busy ? 'disabled' : '';
  if (n.failed || (n.busy && !n.saving)) return n.failed ?
    '<button class="btn sm2" data-note="reload">刷新</button>' : uiState('loading','正在读取笔记…',{lines:4});
  if (edit) return `<div class="chm">${noteMeta(edit)}</div>
    <label class="small muted">标题<input class="field" data-note-title value="${esc(edit.title)}" ${off}></label>
    <label class="small muted">笔记正文<textarea class="kta" data-note-body rows="8" ${off}>${esc(edit.body)}</textarea></label>
    ${row?`<label class="chk small"><input type="checkbox" data-note-public ${edit.public?'checked':''} ${off}> 可用于公开站（发布时还要再选一次）</label>`:''}
    <div class="chend"><button class="btn primary sm2" data-note="save" ${n.conflict?'disabled':off}>保存</button>
      <button class="btn sm2" data-note="cancel" ${off}>取消</button></div>
    ${n.conflict && row ? `<details class="lcard"><summary>最新版本 · ${esc(row.title)}</summary>
      <div style="white-space:pre-wrap">${esc(row.body)}</div></details>` : ''}`;
  if (row) return `<button class="link small" data-note="back">${ic('left',13)}学习笔记</button>
    <h2 class="cht">${esc(row.title)}</h2><div class="chm">${noteMeta(row)}
      <div class="chtools"><button class="tool" data-note="edit" ${off}>${ic('pen',14)}编辑</button>
      <button class="tool" data-note="delete" ${off}>删除</button></div></div>
    <div class="chb" style="white-space:pre-wrap">${readerText(row.body)}</div>`;
  return `<section class="lcard"><h3>学习笔记<span class="chtools">
    <button class="tool" data-note="reload">刷新</button>
    <button class="btn primary sm2" data-note="new">${ic('plus',14)}新建笔记</button></span></h3>
    ${[...n.items.values()].map(row=>`<button class="lnote" data-note="view" data-id="${row.id}" style="width:100%;text-align:left">
      <b>${esc(row.title)}</b>${noteMeta(row)}</button>`).join('') || '<p class="small muted">这个学习空间还没有笔记。</p>'}
    ${n.items.size>=200?'<p class="small muted">仅列出最近 200 条笔记。</p>':''}</section>`;
}
PANEL_EXTRA.lnote = () => {
  if (!LIVE.on) return sampleNotes();
  if (S.ws!=='learning') { liveNotes = null; return readerUnavailable('请在学习工作面打开笔记。') }
  if (!LEARN.on || !LIVE.uid) return readerUnavailable('正在读取学习空间…');
  const spaces = LEARN.spaces.filter(s=>readerId(s.id));
  if (!spaces.length) { liveNotes = null; return readerUnavailable('暂无可用的学习空间。') }
  if (!currentNotes(liveNotes)) startNotes(noteSpace(S.lc)?.id || spaces[0].id);
  const n = liveNotes;
  return `<div class="pad" data-live-notes><article class="chap" style="--lfs:16px;overflow-wrap:anywhere">
    <div class="chm"><label class="small muted">学习空间
      <select class="chip laysel" data-note-space ${n.saving?'disabled':''}>${spaces.map(s=>
        `<option value="${s.id}" ${s.id===n.space?'selected':''}>${esc(s.title)}</option>`).join('')}</select>
    </label></div>${n.error?`<div class="draftbar" role="alert">${n.error}</div>`:''}
    ${notesBody(n)}</article></div>`;
};
document.addEventListener('visibilitychange',()=>{
  const n = liveNotes;
  if (document.visibilityState==='visible' && currentNotes(n) && document.querySelector('[data-live-notes]'))
    void learningOwner(n.owner).catch(()=>{ if (noteResponse(n)) unavailableNotes(n) });
});
document.addEventListener('change',e=>{
  const n = liveNotes, el = e.target;
  if (el.matches('[data-live-notes] [data-note-public]') && currentNotes(n) && n.edit && !n.busy) { n.edit.public = el.checked; return }
  if (!el.matches('[data-live-notes] [data-note-space]') || !currentNotes(n)) return;
  if (!noteSpace(el.value) || !leaveNotes()) { el.value = n.space; return }
  startNotes(el.value); paintNotes(liveNotes);
});
document.addEventListener('input',e=>{
  const n = liveNotes, el = e.target;
  if (!currentNotes(n) || !n.edit || n.busy || !el.closest('[data-live-notes]')) return;
  if (el.hasAttribute('data-note-body')) n.edit.body = el.value;
  if (el.hasAttribute('data-note-title')) n.edit.title = el.value;
});
document.addEventListener('click',e=>{
  const b = e.target.closest('[data-live-notes] [data-note]'), n = liveNotes;
  if (!b || !currentNotes(n) || n.busy) return;
  const row = n.items.get(n.selected);
  switch (b.dataset.note) {
    case 'view': if (!n.items.has(b.dataset.id)) return; n.selected = b.dataset.id; break;
    case 'back': n.selected = null; break;
    case 'new': n.edit = {title:'',body:'',origin:'manual',public:false}; break;
    case 'edit': if (!row) return; n.edit = {...row}; break;
    case 'cancel': n.edit = null; n.conflict = false; break;
    case 'reload': void loadNotes(n); return;
    case 'save': void writeNote(n); return;
    case 'delete': void writeNote(n,true); return;
    default: return;
  }
  n.error = '';
  paintNotes(n);
});
