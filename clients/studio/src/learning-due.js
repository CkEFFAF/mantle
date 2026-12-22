/* L-10. The queue is a server snapshot. Only a rating records a repetition.
 * Adding an angle and verifying a material link each require a separate click. */
const dueRatings = ['忘记了','困难','记得','轻松'];
const duePrompts = {
  对立:'它和什么正好相反，或者最容易混淆？', 类比:'它像你懂的哪个东西？',
  举例:'举一个具体的例子。', 因果:'它为什么会这样？或者它导致了什么？',
  前置:'学它之前必须先懂什么？', 组成:'它由哪几部分组成？',
};
const dueSuggestionText = l => (l.note || l.reason || l.evidence?.[0]?.quote || '').trim();
function dueSelection(p) {
  const r=p.review;
  const nodes=new Map(p.graph.nodes.filter(n=>readerId(n.id)).map(n=>[n.id,n]));
  const queue=p.due.filter(d=>nodes.has(d.node_id));
  const id=p.node || queue[0]?.node_id, node=nodes.get(id);
  const row=queue.find(d=>d.node_id===id);
  const local=l=>readerId(l.id) && nodes.has(l.src) && nodes.has(l.dst) && l.src!==l.dst &&
    (l.src===id || l.dst===id) && LT.includes(LT_NAME[l.type]);
  const links=p.graph.links.filter(local);
  const pending=links.filter(l=>l.status==='accepted' && l.verified===false && validReaderVersion(l.version)).slice(0,p.askBatch ?? 5);
  const have=LT.filter(t=>row ? row.angles.includes(t) : links.some(l=>LT_NAME[l.type]===t));
  const need=row ? row.add_next : Object.keys(duePrompts).find(t=>!have.includes(t));
  const suggestions=p.graph.suggestions.filter(l=>local(l) && l.status==='suggested' &&
    validReaderVersion(l.version) && dueSuggestionText(l));
  const suggest=suggestions.find(l=>LT_NAME[l.type]===need) || suggestions[0];
  const drafts=r.drafts ||= new Map();
  if (node && !drafts.has(id)) drafts.set(id,{text:'',to:'',type:null});
  const draft=drafts.get(id);
  const angle=draft?.type || (LT.includes(need) ? need : null);
  return {nodes,queue,id,node,row,pending,have,suggest,draft,angle};
}
function dueAngleForm(s,off) {
  if (s.nodes.size<2) return '';
  const {id,draft,angle,suggest,nodes}=s;
  const options=[...nodes.values()].filter(n=>n.id!==id);
  const prompt=angle ? `这次补一个 <span class="pill2" style="color:var(${LTC[angle]})">${angle}</span>` : '六个角度已齐，可继续补充联系';
  return `<div class="kbox"><div class="ksr"><b>${prompt}</b>
    ${suggest?`<button class="btn sm2" data-due="suggest" ${off}>用材料里的建议</button>`:''}</div>
    ${angle?`<p style="margin:6px 0">${duePrompts[angle]}</p>`:''}
    ${suggest?`<p class="small muted">${esc(nodes.get(suggest.src).label)} → ${esc(nodes.get(suggest.dst).label)} · ${LT_NAME[suggest.type]}
      ${suggest.evidence?.[0]?.quote?` · 原文「${esc(suggest.evidence[0].quote)}」`:''}</p>`:''}
    <label class="small muted">和哪个知识点<select data-due-to class="field" style="margin:4px 0 8px;width:100%" ${off}>
    <option value="">选择知识点</option>${options.map(n=>`<option value="${n.id}" ${draft.to===n.id?'selected':''}>${esc(n.label)}${n.known_state==='confirmed'?'（已懂）':''}</option>`).join('')}</select></label>
    <div class="kfilter">${LT.map(t=>`<button data-due="angle" data-type="${t}" aria-pressed="${angle===t}" ${off}>${t}</button>`).join('')}</div>
    <div class="ksr"><input class="field" data-due-note aria-label="用一句话说明" style="flex:1;min-width:min(100%,180px)" maxlength="200" value="${esc(draft.text)}" placeholder="用一句话说明" ${off}>
    <button class="btn primary sm2" data-due="connect" ${off}>加上这条联系</button></div></div>`;
}
function liveDueHtml(p) {
  const r=p.review, s=dueSelection(p), {id,node,row,have,queue}=s;
  const off=r.busy || p.loading ? 'disabled':'';
  const status=r.error?`<div class="kbox badc" role="alert">${esc(r.error)}</div>`:
    r.message?`<div class="kbox ok2" role="status">${esc(r.message)}</div>`:'';
  const mastery=p.mastery.find(m=>m.node_id===id);
  const memory=row?.reps ? `复习 ${row.reps} 次${row.retrievability==null?'':` · 记得率 ${Math.round(row.retrievability*100)}%`}` : row?'新卡':'不在当前复习队列';
  const checks=mastery && LV[mastery.level] && Number.isInteger(mastery.level) ?
    `<details class="exam"><summary>${ic('medal',14)} 掌握度 ${lvPill(mastery.level)} · 已确认 ${esc(mastery.confirmed_links)} 条联系</summary>
      <ul class="examl">${mastery.checks.map(c=>`<li class="${c.ok?'ok':''}">${c.ok?ic('check',13):'○'} L${esc(c.level)} ${esc(c.label)}</li>`).join('')}</ul></details>`:'';
  const card=node?`<div class="kbox"><div class="rvnode"><div style="flex:1;min-width:min(100%,150px)">
    <h2 style="margin:0">${esc(node.label)}</h2>${node.gist?/[?？]\s*$/.test(node.label)?
      `<details style="margin:4px 0"><summary class="small">想好了再看答案</summary><p style="margin:4px 0">${esc(node.gist)}</p></details>`:`<p style="margin:4px 0">${esc(node.gist)}</p>`:''}
    <span class="small muted">${have.length}/6 个角度 · ${esc(memory)}</span></div>${hexSvg(id,have)}</div>
    ${checks}
    ${row?`<div class="ksr" style="margin-top:8px"><b>回忆难度</b>${dueRatings.map((label,i)=>`<button class="btn sm2" data-due="rate" data-rating="${i+1}" ${off}>${label}</button>`).join('')}</div>`:''}</div>
    ${s.pending.length?`<div class="kbox verify"><b>顺带验证 ${s.pending.length} 条自动接入的联系</b>
    ${s.pending.map(l=>`<div class="ksr" style="margin-top:6px" data-due-link="${l.id}" data-version="${l.version}">
      <span class="kn2 old">${esc(s.nodes.get(l.src).label)}</span><span class="karrow">${LT_NAME[l.type]} →</span>
      <span class="kn2">${esc(s.nodes.get(l.dst).label)}</span><span class="small muted">${esc(l.note||l.reason||'')}</span>
      <button class="btn sm2" data-due="verify" ${off}>对</button><button class="btn sm2" data-due="withdraw" ${off}>不对，撤回</button></div>`).join('')}</div>`:''}
    ${dueAngleForm(s,off)}`:(p.node?uiState('empty','该知识点已不在当前空间',{icon:'cards'}):uiState('empty','当前空间暂无待复习的卡片',{icon:'check2',hint:'到期的卡片会按间隔重复自动出现。'}));
  return `<div data-live-due="${esc(p.space)}" data-due-node="${esc(id||'')}" aria-busy="${!!r.busy}" style="overflow-wrap:anywhere">
    <h3 class="kmh">复习 · 多一个角度</h3>
    ${status}${r.rated && !p.node && queue.length?`<button data-due="next" class="btn primary sm2" style="margin-bottom:10px" ${off}>下一张</button>`:card}
    ${queue.length?`<div class="kbox"><b>复习队列</b>${queue.map(d=>`<button class="kqrow${id===d.node_id&&!r.rated?' on':''}" data-due="pick" data-id="${d.node_id}" ${off}>
      <span>${esc(d.label)}</span><span class="small muted">${d.reps?'到期':'新卡'}</span>
      <span class="small muted">${d.angles.length}/6</span></button>`).join('')}</div>`:''}</div>`;
}
function duePanel(el) {
  const root=el.closest('[data-live-due]');
  if (!root || !root.isConnected) return;
  const p=currentPractice();
  if (p && practiceActive(p,'review') && !p.review.busy && !p.loading && !p.error &&
      p.space===root.dataset.liveDue && root.dataset.dueNode===(p.node || p.due[0]?.node_id || '')) return p;
}
async function saveDue(p,s,path,body,check) {
  const r=p.review, graph=!body.rating;
  const valid=()=>practiceActive(p,'review') && document.getElementById('main') && dueSelection(p).id===s.id;
  let sent=false;
  r.busy=true;
  paintPractice(p);
  try {
    await learningOwner(p.owner);
    if (!valid()) return;
    sent=true;
    const reply=await API.post('/v1/learning/'+path,body);
    await learningOwner(p.owner);
    if (!valid()) return;
    if (!check(reply)) throw Error();
    if (graph) {
      r.message=body.correct===false?'已撤回联系':body.correct?'已核实联系':'已添加联系';
      if (body.src || body.items) r.drafts.delete(s.id);
    } else {
      r.message=`${s.node.label} · ${dueRatings[body.rating-1]} · 已复习 ${reply.reps} 次 · 记忆强度 ${reply.stability} 天 · 下次 ${new Date(reply.due_at).toLocaleString('zh-CN')}`;
      r.rated=true;
      p.node=null;
    }
  } catch (e) {
    if (!valid()) return;
    r.error=e.status===409?'内容已变化，请核对最新状态。':e.status===422?'提交内容无效，请检查后重试。':'未能确认提交结果，请核对最新状态。';
  } finally {
    // A lost response may still have committed. Read the queue, never retry the POST.
    try {
      if (practiceActive(p,'review') && document.getElementById('main')) await reloadPractice(p,graph);
      else if (sent) {
        // The old space may be restored from cache after the request completes.
        p.loaded=false;
        if (graph) p.retryGraph=true;
        else if (!practiceCurrent(p) && p.node===s.id) p.node=null;
      }
    } finally {
      r.busy=false;
      if (practiceActive(p,'review') && document.getElementById('main')) paintPractice(p);
    }
  }
}
document.addEventListener('input',e=>{
  if (!e.target.matches('[data-due-note]')) return;
  const p=duePanel(e.target);
  if (p) p.review.drafts.get(p.node || p.due[0]?.node_id).text=e.target.value;
});
document.addEventListener('change',e=>{
  if (!e.target.matches('[data-due-to]')) return;
  const p=duePanel(e.target);
  if (p) dueSelection(p).draft.to=e.target.value;
});
document.addEventListener('click',e=>{
  const b=e.target.closest('[data-due]');
  if (!b || b.disabled || e.detail>1) return;
  const p=duePanel(b);
  if (!p) return;
  const r=p.review, s=dueSelection(p), {due,id,type}=b.dataset;
  r.error=r.message='';
  if (due==='pick' || due==='next') {
    const next=due==='pick'?id:s.queue[0]?.node_id;
    if (!s.queue.some(d=>d.node_id===next)) return;
    p.node=next; r.rated=false;
  } else if (!s.node) return;
  else if (due==='rate' && s.row) {
    const rating=Number(b.dataset.rating);
    if (!Number.isInteger(rating) || !dueRatings[rating-1]) return;
    return void saveDue(p,s,'review/'+s.id,{rating,expected_reps:s.row.reps},v=>v?.node_id===s.id &&
      v.reps===s.row.reps+1 && Number.isFinite(v.stability) && v.stability>0 && Number.isFinite(Date.parse(v.due_at)));
  } else if (due==='angle' && LT.includes(type)) s.draft.type=type;
  else if (due==='suggest' && s.suggest) {
    const l=s.suggest;
    Object.assign(s.draft,{proposal:l,to:l.src===s.id?l.dst:l.src,type:LT_NAME[l.type],text:dueSuggestionText(l)});
  } else if (due==='connect') {
    const {to,text}=s.draft, note=text.trim();
    if (!s.angle || !s.nodes.has(to) || to===s.id || !note || note.length>200)
      return toast('选择知识点和联系类型，再用一句话说明。');
    const code=LT_CODE[s.angle], l=s.draft.proposal;
    // Identical handwritten text alone does not consent to a suggestion.
    const proposed=l && (l.src===s.id?l.dst:l.src)===to;
    if (proposed && code===l.type && note===dueSuggestionText(l)) {
      if (l.id!==s.suggest?.id || l.version!==s.suggest.version)
        return toast('材料建议已更新，请重新核对。');
      return void saveDue(p,s,'links/decide',{items:[{id:l.id,action:'accept',type:code}]},
        v=>Array.isArray(v) && v.length===1 && v[0]?.id===l.id && v[0].result==='ok');
    }
    const [src,dst]=proposed?[l.src,l.dst]:[s.id,to];
    return void saveDue(p,s,'links',{src,dst,type:code,note},v=>readerId(v?.id) &&
      v.src===src && v.dst===dst && v.type===code && v.verified===true && v.status==='accepted');
  } else if (due==='verify' || due==='withdraw') {
    const {dueLink,version}=b.closest('[data-due-link]').dataset;
    const l=s.pending.find(x=>x.id===dueLink && x.version===Number(version));
    if (!l) return;
    return void saveDue(p,s,'links/'+l.id+'/verify',{correct:due==='verify',version:l.version},v=>v===null);
  } else return;
  paintPractice(p);
});
