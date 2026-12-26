/* L-06. Suggestions are separate from the text. Only a confirmed keep,
 * revert or body insertion changes it, followed by a fresh chapter read. */
const editCurrent = (r,m) => LIVE.on && activeReader(r) && m && m===r.edits;
const editKinds = {p:2407,list:1607,sum:120,note:200,ans30:300};
const editUrl = '/v1/learning/';
function editBlockText(b) {
  if (b?.t==='p') return b.s.map(x=>x.text).join('\n');
  if (b?.t==='list') return b.items.join('\n');
  return b?.text;
}
function editValidText(t,text) {
  if (typeof text!=='string' || !text.trim() || !Object.hasOwn(editKinds,t) ||
      [...text].length>editKinds[t]) return false;
  if (t!=='p' && t!=='list') return true;
  const lines=text.split('\n');
  return lines.length>=(t==='p'?1:2) && lines.length<=8 &&
    lines.every(line=>line.trim() && [...line].length<=(t==='p'?300:200));
}
function editValid(row,s,isEdit) {
  if (!readerId(row?.id) || row.section_id!==s.id ||
      !(row.section_revision===null || validReaderVersion(row.section_revision))) return false;
  if (isEdit) return ['pending','kept','reverted','dismissed'].includes(row.state) &&
    Number.isInteger(row.block_idx) && row.block_idx>=0 && row.block_idx<64 &&
    typeof row.source==='string' && typeof row.reason==='string' && typeof row.edited==='string' &&
    typeof editBlockText(row.original)==='string';
  return ['draft','body','note'].includes(row.state) && typeof row.text==='string' &&
    Number.isInteger(row.after_block_idx) && row.after_block_idx>=-1 && row.after_block_idx<64 &&
    (row.note_id==null || readerId(row.note_id));
}
async function initReaderEdits(r) {
  const m=r.edits={rows:new Map(),loading:true};
  if (!r.sections?.length) return;
  try {
    const data=await API.get(editUrl+'chapters/'+r.chapter.id+'/changes');
    if (!editCurrent(r,m)) return;
    if (!Array.isArray(data?.sections) || data.sections.length!==r.sections.length) throw Error();
    const rows=new Map();
    for (const group of data.sections) {
      const k=r.sections.findIndex(s=>s.id===group.section_id), s=r.sections[k];
      if (!s || rows.has(k) || group.section_revision!==s.revision) throw Error();
      for (const [kind,list] of [['edit',group.edits],['add',group.additions]]) {
        if (!Array.isArray(list) || list.length>50 ||
            !list.every(x=>editValid(x,s,kind==='edit')) || new Set(list.map(x=>x.id)).size!==list.length)
          throw Error();
      }
      rows.set(k,group);
    }
    await learningOwner(r.owner);
    if (!editCurrent(r,m)) return;
    m.rows=rows;
  } catch (e) {
    if (!editCurrent(r,m)) return;
    if ([401,403,404].includes(e.status)) return readerFailure(r);
    m.error=true;
  }
  m.loading=false;
  paintEdits(r,m);
}
function leaveReaderEdit(r,again) {
  const m=r?.edits;
  if (m?.busy) { toast('修改正在保存，请稍后再试'); return false }
  return !m?.form || m.form.text===m.form.initial || uiGuard('放弃没有保存的修改或补充？','放弃修改',again);
}
function paintEdits(r,m) {
  if (!editCurrent(r,m) || S.readerView || S.ws!=='learning') return;
  for (const host of document.querySelectorAll('[data-live-book] [data-eslot]')) {
    const [k,j]=host.dataset.eslot.split(':').map(Number);
    if (r.sections?.[k]?.blocks[j]) host.innerHTML=readerEditRows(r,k,j);
  }
  for (const host of document.querySelectorAll('[data-live-book] [data-estatus]'))
    host.outerHTML=readerEditStatus(r,Number(host.dataset.estatus));
}
function readerEditStatus(r,k) {
  if (S.readerView || !r.edits) return '';
  return `<span data-estatus="${k}">${r.edits.error?
    '<button class="link small" data-eact="reload">修改建议未同步，刷新本章</button>':r.edits.loading?'':'<button class="link small" data-eact="refresh">刷新建议</button>'}</span>`;
}
function editBlocked(r,m) {
  if (!editCurrent(r,m) || S.ws!=='learning' || S.readerView || m.busy) return true;
  if (m.error || m.loading) { toast('请先同步本章的修改建议'); return true }
  if (r.edit || r.saving || r.marks?.busy || r.marks?.form) {
    toast('请先完成当前审核或批注'); return true;
  }
  return false;
}
function openReaderEdit(r,k,j,mode,text,instruction) {
  const m=r?.edits, block=r?.sections?.[k]?.blocks[j];
  if (!block || editBlocked(r,m) || !['edit','add'].includes(mode)) return;
  if (mode==='edit' && (r.chapter.status!=='draft' || !Object.hasOwn(editKinds,block.t)))
    return toast('此处不能修改正文');
  if (!leaveReaderEdit(r)) return;
  const initial=mode==='edit'?editBlockText(block):'';
  const ai=mode==='edit' && typeof text==='string' && instruction!==null;
  m.form={k,j,mode,initial,text:text??initial, instruction:ai?(instruction || 'custom:AI 建议'):null};
  if (r.confirm) { r.confirm=false; renderMain() } else paintEdits(r,m);
  const input=document.querySelector('[data-live-book] [data-edraft]');
  input?.focus({preventScroll:true}); input?.scrollIntoView({block:'center'});
}
function readerEditBlock(r,k,j,html) {
  if (S.readerView || !r.edits) return html;
  const b=r.sections[k].blocks[j], change=r.chapter.status==='draft' && Object.hasOwn(editKinds,b.t);
  const tools=`<span class="ptools" role="toolbar" aria-label="这一段的操作" style="max-width:100%;flex-wrap:wrap">
    ${change?`<button data-eact="edit">${ic('pen',13)}修改</button><button data-eact="ai">${ic('wand',13)}AI 改</button>`:''}
    <button data-eact="add">${ic('plus',13)}补充</button>
    ${b.t==='p'?`<button data-eact="comment">${ic('comment',13)}批注</button><button data-eact="ask">${ic('ask',13)}问</button>`:''}</span>`;
  return `<div class="bpara" data-eblock="${k}:${j}">${b.t==='fig'?'':tools}${html}
    <div data-eslot="${k}:${j}">${readerEditRows(r,k,j)}</div></div>`;
}
function editActions(rows,busy) {
  return `<div class="fgact">${rows.filter(Boolean).map(([act,label],i)=>
    `<button class="btn sm2 ${i===0?'primary':''}" data-eact="${act}" ${busy?'disabled':''}>${label}</button>`).join('')}</div>`;
}
// Surface literal changes for the reviewer. A matching number is not a factual verdict.
function editReviewHint(change,before,after) {
  const excerpts=change.original.t==='p'?change.original.s.flatMap(line=>{
    const ref=line.cite?.kind==='edited'?line.cite.orig_cite:line.cite;
    return ref?.kind==='source' && typeof ref.quote==='string' && ref.quote.trim()?[ref.quote]:[];
  }):[];
  const plain=t=>t.replace(/\[\[[\da-f-]{36}\|([^\]]+)\]\]/gi,'$1').normalize('NFKC');
  const numbers=t=>plain(t).match(/[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?%?/g)||[];
  const known=new Set(numbers([before,...excerpts].join('\n')));
  const added=[...new Set(numbers(after).filter(n=>!known.has(n)))];
  const words=['一定','从不','所有','必然','全部','绝对','完全','唯一','总是'];
  const stronger=words.filter(w=>after.includes(w) && ![before,...excerpts].some(t=>t.includes(w)));
  const issues=[];
  if (added.length) issues.push('新增数字 '+added.slice(0,5).join('、')+(added.length>5?'…':''));
  if (stronger.length) issues.push('新增绝对表述「'+stronger.join('」「')+'」');
  if (!issues.length && !excerpts.length && change.source==='user' && !change.instruction) return '';
  const label=issues.length?'请核对'+issues.join('，'):excerpts.length?'对照原文摘录':'暂无出处摘录，请核对事实';
  const summary='<span class="small '+(issues.length?'badc':'muted')+'">'+esc(label)+'</span>';
  return excerpts.length?'<details><summary>'+summary+'</summary>'+
    [...new Set(excerpts)].map(q=>'<blockquote class="ansq">'+esc(q)+'</blockquote>').join('')+'</details>':summary;
}
function editSuggestion(x,s,j,draft,off) {
  const pending=x.state==='pending';
  if (!pending && x.state!=='kept') return '';
  const before=editBlockText(x.original), after=x.edited;
  const current=x.block_idx===j && x.section_revision===s.revision &&
    editBlockText(s.blocks[j])===(pending?before:after);
  if (!pending && !current) return '';
  const change=draft && current, ai=x.source!=='user' || !!x.instruction;
  const parts=lcsDiff(before,after);
  const count=t=>parts.reduce((n,[type,text])=>type===t?n+[...text].length:n,0);
  const actions=pending?[change && ['keep',ai?'接受':'保留修改'],['dismiss','不要，保持原文'],
    change && ['again','再改改']]:[change && ['revert','撤销，恢复原文']];
  const card=`<div data-eid="${x.id}"><p class="pending" style="white-space:pre-wrap">${diffHtml(before,after)}</p>
    ${pending && current?editReviewHint(x,before,after):''}
    <div class="edbar"><b>${ai?(x.auto?'Bot 主动建议':'AI 建议'):'你的修改'}</b>
    <span>删 ${count('-')} 字，增 ${count('+')} 字</span>${x.reason?`<span class="small muted">${esc(x.reason)}</span>`:''}
    ${!current?'原文已变化':!draft && pending?'本章已定稿':''}${editActions(actions,off)}</div></div>`;
  return pending?card:`<details><summary class="editmark">已改 · 查看对比</summary>${card}</details>`;
}
function readerEditRows(r,k,j) {
  const m=r.edits, group=m.rows.get(k), s=r.sections[k], draft=r.chapter.status==='draft';
  if (!group) return '';
  const off=m.busy || !!m.form, form=m.form;
  const last=s.blocks.length-1;
  const edits=group.edits.filter(x=>Math.min(x.block_idx,last)===j)
    .map(x=>editSuggestion(x,s,j,draft,off)).join('');
  const adds=group.additions.map(x=>{
    const current=x.section_revision===s.revision;
    if (x.state==='body') return current && x.after_block_idx+1===j?'<span class="editmark">你的补充</span>':'';
    if (Math.max(0,Math.min(x.after_block_idx,last))!==j) return '';
    if (x.state==='note') return `<span class="small muted">你的补充 · ${x.note_id?'已存为私有笔记':'笔记不可用'}</span>`;
    const body=current && draft && editValidText('p',x.text) && s.blocks.length<64;
    return `<div class="myadd" data-eid="${x.id}"><b class="small">你的补充 · 草稿</b>
      <p style="white-space:pre-wrap">${esc(x.text)}</p>
      ${body?'':`<span class="small muted">${!current?'原文已变化':!draft?'本章已定稿':'不符合正文段落限制'}</span>`}
      ${editActions([body && ['body','加进正文'],['note','只作笔记'],current && polishAt(s,j)>=0 && ['polish','请 Bot 润色'],['delete','删除草稿']],off)}</div>`;
  }).join('');
  if (form?.k!==k || form.j!==j) return edits+adds;
  const add=form.mode==='add', type=s.blocks[j].t;
  const hint=add?'最多 2000 字。保存为草稿后，选择加进正文或只作笔记。':
    type==='p'?'每行一句，最多 8 句，每句最多 300 字。':type==='list'?'每行一项，共 2 至 8 项，每项最多 200 字。':
    '最多 '+editKinds[type]+' 字。';
  return `<div class="${add?'myadd':'bpara editing'}"><label class="small muted">
    ${add?'你的补充':form.instruction?'AI 建议 · 保存后仍需确认':'自己改 · 保存后对比'} · ${hint}
    <textarea class="kta edta" data-edraft rows="5" ${m.busy?'disabled':''}>${esc(form.text)}</textarea></label>
    ${editActions([!m.error && ['save',add?'保存草稿':'完成修改'],['cancel','取消']],m.busy)}</div>${edits}${adds}`;
}
// A question needs a sentence to point at. Use the paragraph the addition follows.
const polishAt=(s,j)=>{ for (let i=j;i>=0;i--) if (s.blocks[i]?.t==='p') return i; return s.blocks.findIndex(b=>b.t==='p') };
async function refreshReaderEdits(r) {
  const m=r?.edits;
  if (!editCurrent(r,m) || S.ws!=='learning' || m.loading || m.busy || m.form ||
      r.edit || r.saving || r.marks?.busy || r.marks?.form) return false;
  await initReaderEdits(r);
  return !!(activeReader(r) && !r.edits.error && !r.edits.loading);
}
async function writeEdit(r,m,k,j,act,id) {
  if (editBlocked(r,m)) return;
  const s=r.sections[k], group=m.rows.get(k), form=m.form;
  if (!s || !group || (form && act!=='save')) return;
  const revision=s.revision, draft=r.chapter.status==='draft', block=s.blocks[j];
  const change=['keep','revert','body'].includes(act);
  if (change && !draft) return;
  let path, payload, state, isEdit;
  if (act==='save') {
    if (!form || form.k!==k || form.j!==j) return;
    const text=form.text.trim();
    isEdit=form.mode==='edit';
    if (isEdit) {
      if (!draft || !editValidText(block.t,text)) return toast('请检查字数和每行的内容');
      if (text===form.initial) return toast('内容没有变化');
      path=`sections/${s.id}/edits`; state='pending';
      payload={block_idx:j,edited:text};
      if (form.instruction) Object.assign(payload,{instruction:form.instruction,reason:'AI 建议，由你提交'});
    } else {
      if (!text || [...text].length>2000 || text.includes('[[')) return toast('请填写 1 至 2000 字纯文本，不含术语链接');
      path=`sections/${s.id}/additions`; state='draft';
      payload={after_block_idx:j,text};
    }
  } else if (['keep','revert','dismiss'].includes(act)) {
    const x=group.edits.find(row=>row.id===id);
    if (!x || x.state!==(act==='revert'?'kept':'pending')) return;
    if (change && (x.section_revision!==revision || x.block_idx!==j ||
        editBlockText(block)!==(act==='keep'?editBlockText(x.original):x.edited))) return;
    isEdit=true; path=`edits/${id}/decide`; payload={action:act};
    state={keep:'kept',revert:'reverted',dismiss:'dismissed'}[act];
  } else {
    const x=group.additions.find(row=>row.id===id && row.state==='draft');
    if (!x) return;
    if (act==='delete') {
      if (!await uiAsk('删除这条补充草稿吗？', '删除', true)) return;
      path=`additions/${id}`;
    } else {
      if (!['body','note'].includes(act) || (change && (x.section_revision!==revision ||
          !editValidText('p',x.text) || s.blocks.length>=64))) return;
      state=act; payload={state}; path=`sections/${s.id}/additions/${id}/file`;
    }
  }
  m.busy=true;
  if (r.confirm) { r.confirm=false; renderMain() } else paintEdits(r,m);
  try {
    await learningOwner(r.owner);
    if (!editCurrent(r,m)) return;
    if (S.ws!=='learning') { m.busy=false; return }
    const result=payload ? await API.post(editUrl+path,{...payload,expected_revision:revision}) :
      await API.req('DELETE',editUrl+path);
    if (!editCurrent(r,m)) return;
    await learningOwner(r.owner);
    if (!editCurrent(r,m)) return;
    if (payload ? (!editValid(result,s,isEdit) || result.state!==state || (id && result.id!==id) ||
        (change && result.section_revision!==revision+1) || (state==='note' && !readerId(result.note_id)) ||
        (act==='save' && (result.section_revision!==revision || (isEdit ?
          result.block_idx!==j || result.edited!==payload.edited :
          result.after_block_idx!==j || result.text!==payload.text)))) : result!==null) throw Error();
    m.busy=false; m.form=null;
    if (state==='note' && currentNotes(liveNotes) && liveNotes.space===r.book.space_id &&
        !liveNotes.busy && !liveNotes.edit) void loadNotes(liveNotes);
    if (change) return openLiveChapter(S.bk.ch);
    return initReaderEdits(r);
  } catch (err) {
    if (!editCurrent(r,m)) return;
    m.busy=false;
    if ([401,403,404].includes(err.status)) return readerFailure(r);
    if (err.status===409) {
      if (!form) { toast('正文或修改建议已变化，请重新核对'); return openLiveChapter(S.bk.ch) }
      m.error=true;
      toast('原文已变化。请复制需要的内容，取消后刷新本章');
    } else if (err.status===422) toast('请检查字数、分行和术语链接，仅可保留原有链接');
    else toast('未确认保存结果，请核对后再试');
    paintEdits(r,m);
  }
}
document.addEventListener('input',e=>{
  if (e.target.matches('[data-live-book] [data-edraft]') && activeReader(reader) && reader.edits?.form)
    reader.edits.form.text=e.target.value;
});
document.addEventListener('click',e=>{
  const el=e.target.closest('[data-live-book] [data-eact]'), r=reader, m=r?.edits;
  if (!el || !editCurrent(r,m) || S.readerView || S.ws!=='learning' || m.busy) return;
  const act=el.dataset.eact;
  if (act==='reload') return void openLiveChapter(S.bk.ch);
  if (act==='refresh') {
    void refreshReaderEdits(r).then(ok=>{ if (!ok && activeReader(r)) toast('请先完成当前操作，再刷新建议') });
    return;
  }
  const [k,j]=el.closest('[data-eblock]').dataset.eblock.split(':').map(Number);
  const s=r.sections[k], b=s?.blocks[j], id=el.closest('[data-eid]')?.dataset.eid;
  if (!b) return;
  if (act==='cancel') { m.form=null; paintEdits(r,m); return }
  if (act==='ask') return openReaderQuestion(r,k,j,el);
  if (act==='comment') {
    if (m.form || !mayAddMark(r.marks)) return;
    const line=b.s[0];
    return markForm(r.marks,{chapter_id:r.chapter.id,section_id:s.id,block_idx:j,
      sid:line.sid,quote:markText(line.text),offset:0});
  }
  if (editBlocked(r,m)) return;
  if (act==='card') {
    const title=s.title||r.chapter.title;
    return openReaderCard(r,k,j,el.getBoundingClientRect(),title,markText(b.text));
  }
  if (act==='polish') {
    const x=m.rows.get(k)?.additions.find(row=>row.id===id && row.state==='draft'), at=polishAt(s,j);
    if (!x || at<0 || m.form) return;
    const line=s.blocks[at].s[0];
    return openReaderQuestion(r,k,j,el,{chapter_id:r.chapter.id,section_id:s.id,block_idx:at,sid:line.sid,offset:0,quote:markText(line.text)},
      {draft:'请润色我的这段补充，不要增加新的事实，只返回润色后的文字：'+x.text.replace(/\s*\n\s*/g,' '),polish:true});
  }
  if (act==='ai' && !m.form) return openReaderRewrite(r,k,j,el);
  if (act==='edit' || act==='add') return openReaderEdit(r,k,j,act);
  if (act==='again') {
    const x=m.rows.get(k)?.edits.find(row=>row.id===id && row.state==='pending');
    if (x) openReaderEdit(r,k,j,'edit',x.edited,x.source==='user' && !x.instruction?null:x.instruction || 'custom:AI 建议');
    return;
  }
  void writeEdit(r,m,k,j,act,id);
});
