/* L-10. Keep answers in this space's in-memory practice state only. The
 * Feynman GET may create a question, so even that request needs Start. */
const drillNodes = p => p.graph.nodes.filter(n=>readerId(n.id) && typeof n.label==='string');
function newDrill(p,mode,node) {
  return p.practice[mode]={node,focus:p.node,draft:'',broken:[],queued:new Set()};
}
function drillResult(d) {
  const {item,checked}=d, coach=d.coach;
  const covered=coach?.covered || d.covered;
  if (!covered) return '';
  const all=covered.length===item.chain.length, lines=checked.split(/[。！？\n]/).filter(Boolean);
  const ring=i=>coach?.rings?.find(r=>r?.idx===i);
  return `<div class="kres"><div class="krs"><b class="${all?'okc':'badc'}">${covered.length}/${item.chain.length}</b>
    <span>${all?'因果链完整。':'上次讲解有断口，补上遗漏的环节再检查。'}</span></div>
    <ol class="kchain">${item.chain.map((link,i)=>{
      const hit=covered.includes(i), judged=ring(i);
      // The coach quotes the learner verbatim; the keyword pass only points at a sentence.
      const quote=hit && (judged?.quote || lines.find(line=>link.keys.some(key=>line.toLowerCase().includes(key.toLowerCase()))) || checked);
      return `<li class="${hit?'ok':'miss'}"><span>${esc(link.text)}${hit?
        `<small class="kq2">你写的：「${esc(quote)}」</small>`:''}</span>${hit?'':`<em>${esc(judged?.why || '讲解里缺了这一环')}</em>`}</li>`;
    }).join('')}</ol>
    <p class="small muted">${coach?'学习教练已逐环检查。':d.coachPending?'关键词初判 · 学习教练正在逐环检查…':'关键词初判，请自己核对。'}</p></div>`;
}
function drillTurns(item) {
  const n=item.turns.filter(t=>t.follow_up).length;
  return `<div class="kfollow">${ic('chat',14)}${esc(item.question)}</div>
    <div class="kres"><div class="krs"><b class="${item.finished?(item.passed?'okc':'badc'):''}">${item.covered.length}/${item.rings}</b>
      <span>${item.finished?(item.passed?'每一环都讲到了。':'追问已结束，仍有未讲到的环节。'):
        n?'第 '+n+' 次追问（最多 4 次）':'先试着说一遍，最多追问 4 次。'}</span></div>
      ${item.turns.slice(1).map(t=>t.hint?`<p class="small muted">提示：${esc(t.hint)}</p>`:
        t.a?`<div class="mine" style="margin:6px 0 0 auto;width:fit-content;max-width:100%;white-space:pre-wrap">${esc(t.a)}</div>`:
          `<div class="kfollow">${ic('chat',14)}${esc(t.follow_up)}</div>`).join('')}</div>`;
}
function drillOutline(d) {
  const i=d.item;
  return i?.finished && typeof i.summary==='string' && i.summary.trim();
}
function drillExtras(p,d) {
  if (!d.item || d.stale) return '';
  const text=drillOutline(d), off=d.busy?'disabled':'';
  const gaps=drillNodes(p).filter(n=>d.broken.includes(n.id));
  return (text?`<div class="k30"><b>30 秒答法 · 参考提纲</b><p>${esc(text)}</p>
    <button class="link" data-drill="note" ${off}>存为面试笔记</button></div>`:'')+
    gaps.map(n=>`<div class="row" style="gap:8px;margin-top:6px">
      <span class="small">${esc(n.label)}</span>${d.queued.has(n.id)?'<span class="small okc">已加入复习</span>':
        `<button class="btn sm2" data-drill="enqueue" data-gap="${n.id}" ${off}>把断口加入复习</button>`}</div>`).join('');
}
function livePracticeHtml(p,mode) {
  const nodes=drillNodes(p), f=mode==='feynman';
  const title=f?'费曼：讲一遍':'面试：追问链';
  if (!nodes.length) return `<h3 class="kmh">${title}</h3><p class="muted">这个空间还没有可练习的知识点。</p>`;
  let d=p.practice[mode];
  if (!d || !nodes.some(n=>n.id===d.node) || (p.node && p.node!==d.focus))
    d=newDrill(p,mode,nodes.find(n=>n.id===p.node)?.id || nodes[0].id);
  const {item,busy}=d, off=busy?'disabled':'', next=item?.turns?.some(t=>t.follow_up);
  const pending=!f && d.coachPending;
  const start=!item || item.finished || d.stale;
  const button=(act,text,primary=false)=>`<button class="btn sm2 ${primary?'primary':''}" data-drill="${act}" ${off}>${text}</button>`;
  return `<div data-live-drill="${mode}" style="overflow-wrap:anywhere">
    <h3 class="kmh">${title}</h3>
    <div class="row" style="gap:8px;flex-wrap:wrap">
      <select class="chip laysel" style="max-width:100%;min-width:0" aria-label="练习知识点" data-drill-node ${off}>
      ${nodes.map(n=>`<option value="${n.id}" ${n.id===d.node?'selected':''}>${esc(n.label)}</option>`).join('')}</select>
      ${start?button('start',d.stale?(f?'重新读取题目':'重新开始'):item?'再练一次':f?'开始练习':'开始面试',true):''}
    </div>
    ${item?(f?`<div class="kfollow">${esc(item.question)}</div>`:drillTurns(item)):''}
    ${item && !item.finished && !pending?`<label class="small muted" style="display:block;margin:8px 0">${f?'你的讲解':next?'回答追问':'你的回答'}
      <textarea class="kta" rows="${f?4:next?2:3}" data-drill-text autocomplete="off"
        ${busy||d.stale?'readonly':''} placeholder="${f?'用自己的话讲清楚为什么…':next?'接着回答…':'用说的口气写下你的回答…'}">${esc(d.draft)}</textarea></label>
      ${d.stale?'':`<div style="display:flex;gap:6px;flex-wrap:wrap">${button('answer',f?ic('link2',14)+'检查因果链':next?'回答追问':'回答',true)}
      ${!f && item.turns.filter(t=>t.hint).length<2?button('hint','要提示'):''}</div>`}`:''}
    ${busy?'<p role="status" class="small muted">正在同步…</p>':''}
    ${d.error?`<p role="alert" class="small badc">${esc(d.error)}</p>`:''}
    ${f && item?drillResult(d):''}${drillExtras(p,d)}
    ${!f && d.coachPending?'<p role="status" class="small muted">学习教练在想下一个追问…</p>':''}
    <p class="small muted">${f && item?.note?esc(item.note):d.coachPending?'':'学习教练追问；没有教练时按关键词规则追问。'}</p></div>`;
}
function drillCoverage(indices,rings) {
  return Array.isArray(indices) && new Set(indices).size===indices.length &&
    indices.every(i=>Number.isInteger(i) && i>=0 && i<rings);
}
function drillReply(p,d,f,act,text,reply) {
  const start=act==='start', old=start?null:d.item, item=f && !start?reply?.feynman:reply;
  if (!readerId(item?.id) || !validReaderVersion(item.version) || item.node_id!==d.node ||
      typeof item.question!=='string' || !item.question.trim() ||
      (old && (item.id!==old.id || item.question!==old.question ||
        (item.version!==old.version+1 && (f || act!=='answer' || item.coach_task_id ||
          item.version!==old.version+2))))) throw Error();
  if (f) {
    const chain=item.chain;
    if (!Array.isArray(chain) || !chain.length || chain.length>8 ||
        !chain.every(t=>readerId(t?.node_id) && typeof t.text==='string' &&
          Array.isArray(t.keys) && t.keys.every(x=>typeof x==='string' && x)) ||
        !Number.isInteger(item.attempts) || item.attempts<0 ||
        (item.note!=null && typeof item.note!=='string')) throw Error();
    if (old && (item.attempts!==old.attempts+1 || !drillCoverage(reply.covered,chain.length) ||
        reply.complete!==(reply.covered.length===chain.length))) throw Error();
    d.checked=old?text:null;
    d.covered=old?reply.covered:null;
    d.coach=null;
    d.coachPending=!!(old && readerId(reply.review_task_id));
    d.broken=chain.filter((ring,i)=>old && !d.covered.includes(i) &&
      p.graph.nodes.some(n=>n.id===ring.node_id)).map(r=>r.node_id);
  } else {
    const {rings,turns,covered,finished,passed}=item;
    if (!Number.isInteger(rings) || rings<1 || rings>8 || !drillCoverage(covered,rings) ||
        typeof finished!=='boolean' || passed!==(finished?covered.length===rings:null) ||
        !Array.isArray(turns) || turns.length>12 || turns[0]?.q!==item.question ||
        !turns.slice(1).every(t=>t && Object.keys(t).length===1 &&
          ['hint','follow_up','a'].some(k=>typeof t[k]==='string' && t[k])) ||
        turns.filter(t=>t.hint).length>2 || turns.filter(t=>t.follow_up).length>4) throw Error();
    if (!old) {
      if (turns.length!==1 || finished || covered.length) throw Error();
    } else {
      const added=turns.slice(old.turns.length), hint=act==='hint';
      if (rings!==old.rings || old.covered.some(i=>!covered.includes(i)) ||
          old.turns.some((t,i)=>JSON.stringify(t)!==JSON.stringify(turns[i])) ||
          (hint ? finished || added.length!==1 || !added[0].hint || covered.length!==old.covered.length :
            added[0]?.a!==text || (readerId(item.coach_task_id) ? finished || added.length!==1 :
              added.length!==(finished?1:2) || (!finished && !added[1].follow_up)))) throw Error();
      d.coachPending=!hint && readerId(item.coach_task_id);
      if (!hint) d.draft='';
    }
    d.broken=finished && Array.isArray(item.gaps)?item.gaps.filter(readerId):[];
  }
  if (start) d.queued.clear();
  d.item=item;
  d.stale=false;
}
async function submitDrill(p,mode,d,act,panel) {
  // A→B→A can restore the same cached space but not its original panel.
  const alive=()=>panel?.isConnected && practiceActive(p,mode) && p.practice[mode]===d;
  const f=mode==='feynman', start=act==='start', hint=act==='hint', old=d.item;
  if (!alive() || d.busy || (!f && d.coachPending) || !['start','answer','hint'].includes(act) ||
      !drillNodes(p).some(n=>n.id===d.node) ||
      (start?old && !old.finished && !d.stale:!old || old.finished || d.stale) ||
      (hint && (f || old.turns.filter(t=>t.hint).length>=2))) return;
  const text=d.draft.trim();
  if (act==='answer') {
    if (!text || [...text].length>4000 || text.includes('\0')) return toast('请填写 1 至 4000 字');
    if (f && text===d.checked) return toast('已检查过，请先调整讲解');
  }
  d.busy=true; d.error='';
  paintPractice(p);
  let sent=false, saved=false;
  try {
    await learningOwner(p.owner);
    if (!alive()) return;
    const base='/v1/learning/'+(f?'feynman':'interviews');
    sent=true;
    const reply=start?(f?await API.get(base+'?node='+encodeURIComponent(d.node)):
      await API.post(base,{node_id:d.node})):
      await API.post(base+'/'+old.id+(f?'/attempts':'/answers'),{
        expected_version:old.version,...(hint?{hint:true}:{text}),
      });
    if (!alive()) return;
    await learningOwner(p.owner);
    if (!alive()) return;
    drillReply(p,d,f,act,text,reply);
    saved=true;
  } catch (err) {
    if (!alive()) return;
    if ([401,403,404].includes(err.status)) {
      newDrill(p,mode,d.node).error='练习不可用，请重新选择知识点';
    } else if (err.status===422) d.error='请检查输入后重试';
    else {
      d.stale=!!old;
      d.error=err.status===409?'练习已更新，请重新核对':'未确认练习结果，请重新核对';
    }
  } finally {
    d.busy=false;
    if (!alive() && sent && !saved) {
      d.stale=true;
      d.error='已切换练习，请重新核对进度';
    }
    if (practiceActive(p,mode)) paintPractice(p);
  }
  if (saved && act==='answer' && alive() && d.coachPending) void awaitCoach(p,mode,d,panel);
  if (saved && act==='answer' && alive()) await reloadPractice(p);
  else if (f && practiceActive(p,mode)) refreshPracticeGraph(p);
}
// The learning coach answers through its duty task; re-read until its judgment lands.
async function awaitCoach(p,mode,d,panel) {
  const f=mode==='feynman', item=d.item, until=Date.now()+180000;
  const alive=()=>panel?.isConnected && practiceActive(p,mode) && p.practice[mode]===d && d.item?.id===item.id;
  while (Date.now()<until) {
    await new Promise(ok=>setTimeout(ok,2000));
    if (!alive() || !d.coachPending) return;
    try {
      if (f) {
        const now=await API.get('/v1/learning/feynman?node='+encodeURIComponent(d.node));
        const c=now?.last_check;
        if (now?.id!==item.id || now.attempts!==item.attempts || !c) continue;
        if (!drillCoverage(c.covered,item.chain.length) || !Array.isArray(c.rings)) throw Error();
        d.coach=c;
        d.item=now;
      } else {
        const now=await API.get('/v1/learning/interviews/'+item.id);
        if (now?.id!==item.id || now.version===item.version) continue;
        if (!Array.isArray(now.turns) || now.turns.length<item.turns.length ||
            !drillCoverage(now.covered,now.rings)) throw Error();
        d.item=now;
        d.broken=now.finished && Array.isArray(now.gaps)?now.gaps.filter(readerId):[];
      }
      d.coachPending=false;
      if (alive()) paintPractice(p);
      return;
    } catch { break }
  }
  if (!alive()) return;
  d.coachPending=false;
  if (!f) d.stale=true;
  d.error=f?'学习教练暂时没有回复，先以关键词初判为准。':'暂时无法确认追问，请重新开始面试。';
  paintPractice(p);
}
async function useDrillResult({p,mode,d},btn) {
  const panel=btn.closest('[data-study-mode]'), id=btn.dataset.gap;
  const alive=()=>panel?.isConnected && practiceActive(p,mode) && p.practice[mode]===d;
  const note=btn.dataset.drill==='note', text=drillOutline(d);
  if (!alive() || d.busy || d.stale || !d.item ||
      (note?!text:!d.broken.includes(id) || d.queued.has(id) || !drillNodes(p).some(n=>n.id===id))) return;
  d.busy=true; d.error='';
  paintPractice(p);
  try {
    await learningOwner(p.owner);
    if (!alive()) return;
    if (note) return openLiveNote(p.space, d.item.question+'\n\n30 秒答法 · 参考提纲\n'+text,'interview');
    const saved=await API.post('/v1/learning/review/'+id+'/enqueue',{});
    if (!alive()) return;
    await learningOwner(p.owner);
    if (!alive()) return;
    if (saved?.node_id!==id || !Number.isInteger(saved.reps) || saved.reps<0 ||
        typeof saved.due_at!=='string' || !Number.isFinite(Date.parse(saved.due_at))) throw Error();
    d.queued.add(id);
    await reloadPractice(p);
  } catch (err) {
    if (!alive()) return;
    if ([401,403,404].includes(err.status)) newDrill(p,mode,d.node).error='该知识点不可用，请重新选择';
    else d.error=note?'无法打开笔记，请重试':'未确认加入结果，请核对复习列表';
  } finally {
    d.busy=false;
    if (practiceActive(p,mode)) paintPractice(p);
  }
}
function drillEvent(target) {
  const host=target.closest('[data-live-drill]');
  if (!host) return;
  const p=currentPractice(), mode=host.dataset.liveDrill;
  if (!p || !['interview','feynman'].includes(mode) || !practiceActive(p,mode)) return;
  const d=p.practice[mode];
  if (d && !d.busy) return {p,mode,d};
}
document.addEventListener('change',e=>{
  if (!e.target.matches('[data-drill-node]')) return;
  const ctx=drillEvent(e.target);
  if (!ctx) return;
  const {p,mode,d}=ctx, id=e.target.value;
  if (id===d.node || !drillNodes(p).some(n=>n.id===id)) return;
  if (d.draft.trim() && d.draft.trim()!==d.checked && !uiGuard('换一个知识点？当前写的内容会放弃。','换')) {
    e.target.value=d.node; return;
  }
  newDrill(p,mode,id); paintPractice(p);
  if (mode==='feynman') refreshPracticeGraph(p);
});
document.addEventListener('input',e=>{
  if (!e.target.matches('[data-drill-text]')) return;
  const ctx=drillEvent(e.target);
  if (ctx && !ctx.d.stale) ctx.d.draft=e.target.value;
});
document.addEventListener('click',e=>{
  const btn=e.target.closest('[data-drill]');
  if (!btn) return;
  const ctx=drillEvent(btn);
  if (!ctx) return;
  if (['note','enqueue'].includes(btn.dataset.drill)) return void useDrillResult(ctx,btn);
  void submitDrill(ctx.p,ctx.mode,ctx.d,btn.dataset.drill,btn.closest('[data-study-mode]'));
});
