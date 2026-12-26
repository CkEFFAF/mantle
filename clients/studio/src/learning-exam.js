// L-11. The prototype's QB and QZ are for examples only. The live panel owns no
// answer key. Its per-attempt forms, feedback and hints stay outside the layout.
const realExamsUrl='/v1/learning/exam/sessions';
const examTabs={ch:'章节考核',comp:'综合考核',per:'定期考核',log:'记录'};
const examKind={chapter:'章节考核',comprehensive:'综合考核',periodic:'本周小测',retry:'错题重做'};
const examSample=PANEL_EXTRA.exam;
let liveExam=null;
const examBooks=()=>DUTY.books.filter(b=>b.status!=='archived' && readerId(b.id));
const examBook=m=>examBooks().find(b=>b.id===m.bookId && b.space_id===m.space);
const examLabel=t=>Object.hasOwn(QT,t)?QT[t][0]:'未知题型';
const examHost=()=>document.querySelector('[data-live-exam]');
const examCurrent=m=>m && liveExam===m && LIVE.on && LIVE.uid===m.owner && S.ws==='learning' && !!examBook(m);
const examPct=n=>Number.isFinite(n)?Math.round(n*100)+'%':'—';
const examDay=t=>t && Number.isFinite(Date.parse(t))?new Date(t).toLocaleDateString('zh-CN'):'—';
function newExamState(book,tab='ch') {
  return liveExam={bookId:book.id,space:book.space_id,owner:LIVE.uid,tab,chapters:[],questions:[],
    history:[],count:8,hints:true,types:new Set(),loading:true,seq:0,notice:'',error:'',busy:false};
}
function examBtn(action,title,value='',cls='btn sm2',disabled=false) {
  return `<button class="${cls}" data-exam="${action}" data-value="${esc(value)}" ${disabled?'disabled':''}>${title}</button>`;
}
let examClock;
function examRemaining(m) {
  // Only the server sets a limit and enforces it. Reopening a session resynchronizes it.
  return m.deadline==null || m.run?.state!=='running'?null:
    Math.max(0,Math.ceil((m.deadline-performance.now())/1000));
}
function remainingText(seconds) {
  return '剩余 '+Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0');
}
function tickExam(m) {
  if (!examCurrent(m) || !examHost() || m.loading || m.paused) return;
  const seconds=examRemaining(m);
  if (seconds===null) return;
  if (!seconds) { if (!m.busy) paintLiveExam(m);return }
  const field=examHost().querySelector('[data-exam-time]');
  if (field) field.textContent=remainingText(seconds);
  examClock=setTimeout(()=>tickExam(m),500);
}
function examTime(m) {
  const seconds=examRemaining(m);
  if (seconds!==null) {
    clearTimeout(examClock);
    examClock=setTimeout(()=>tickExam(m),500);
    return `<span class="small muted" role="timer" data-exam-time style="margin-left:auto;font-variant-numeric:tabular-nums">${remainingText(seconds)}</span>`;
  }
  const s=m.run;
  if (!s || s.state!=='running' || !s.started_at) return '';
  return `<span class="small muted" style="margin-left:auto">开始于 ${esc(new Date(s.started_at).toLocaleTimeString('zh-CN'))}</span>`;
}
function examNode(m,id) {
  // An exam over several books also asks about points of other spaces.
  for (const graph of [LEARN.graphs.get(m.space),...LEARN.graphs.values()]) {
    const found=graph?.nodes.find(n=>n.id===id);
    if (found) return found;
  }
}
function examChapter(m,idx) {
  return m.chapters.find(c=>c.idx===idx);
}
function examTitle(m,s) {
  const name=examChapter(m,s.config?.chapter_idx)?.title;
  if (s.config?.plan) return examPlanNames[s.config.plan]||'定期考核';
  return s.kind==='chapter' && name?name:examKind[s.kind]||'考核';
}
function checkExamQuestion(q,m,status) {
  if (!readerId(q?.id) || q.book_id!==m.bookId || q.status!==status ||
      !Number.isInteger(q.chapter_idx) || !Object.hasOwn(QT,q.type) || !q.body ||
      typeof q.body.q!=='string' || !validReaderVersion(q.version)) return false;
  if (status!=='draft' && (q.answer!=null || q.explain!=null || q.hints!=null)) return false;
  if (q.type!=='case') return true;
  const subs=q.body.subs;
  return Array.isArray(subs) && subs.length>=2 && subs.length<=4 &&
    subs.every(c=>c && c.type!=='case' && Object.hasOwn(QT,c.type) && typeof c.q==='string');
}
const isExamSession=(s,m)=>readerId(s?.id) && (s.book_id===m.bookId || s.book_id===null && s.kind!=='chapter') && Object.hasOwn(examKind,s.kind)
  && validReaderVersion(s.version) && s.config && ['running','finished'].includes(s.state);
function installRun(m,s,expected) {
  if (!isExamSession(s,m) || (expected && s.id!==expected)) throw Error();
  const parts=[];
  if (s.state==='running') {
    if (!Array.isArray(s.questions) || !s.questions.length || s.question_count!==s.questions.length ||
        !Array.isArray(s.progress) || !s.questions.every(q=>{
          const from=s.book_id===null && examBooks().some(b=>b.id===q?.book_id)?{bookId:q.book_id}:m;
          return checkExamQuestion(q,from,'approved') || checkExamQuestion(q,from,'retired');
        })) throw Error();
    for (const root of s.questions) {
      const subs=root.type==='case'?root.body.subs:null;
      for (const [idx,q] of (subs?subs.map(body=>({...root,body,type:body.type,hint_count:body.hint_count})):[root]).entries()) {
        const progress=s.progress.find(a=>a.question_id===root.id && a.sub_idx===idx);
        if (!progress || typeof progress.final!=='boolean' || ![0,1,2].includes(progress.tries) ||
            ![0,1,2,3].includes(progress.hints_used) || ![0,1,2,3].includes(q.hint_count)) throw Error();
        parts.push({root,q,idx,progress,form:{},hints:[]});
      }
    }
    if (parts.length!==s.progress.length) throw Error();
  } else if (!s.report || !Number.isFinite(s.score)) throw Error();
  m.deadline=null;
  if (s.state==='running' && s.config.time_limit_seconds!=null) {
    if (s.kind!=='comprehensive' || s.config.time_limit_seconds!==1200 ||
        !Number.isInteger(s.remaining_seconds) || s.remaining_seconds<0 || s.remaining_seconds>1200) throw Error();
    m.deadline=performance.now()+s.remaining_seconds*1000;
  }
  m.history=[s,...m.history.filter(h=>h.id!==s.id)];
  m.run=s; m.parts=parts; m.pos=parts.findIndex(p=>!p.progress.final);
  if (m.pos<0) m.pos=parts.length-1;
  m.tab=({chapter:'ch',comprehensive:'comp',periodic:'per',retry:'log'})[s.kind];
  m.drafts=null; m.paused=false; m.notice='';
}
async function loadExamData(m,sessionId=null) {
  const seq=++m.seq;
  m.loading=true;m.error='';
  paintLiveExam(m);
  try {
    const root='/v1/learning/';
    const [book,bank,history,session,plans]=await Promise.all([
      API.get(root+'books/'+m.bookId),API.get(root+'questions?book='+m.bookId+'&status=approved'),
      API.get(realExamsUrl),sessionId?API.get(realExamsUrl+'/'+sessionId):null,examPlansRead()]);
    if (!examCurrent(m) || seq!==m.seq) return;
    await learningOwner(m.owner);
    if (!examCurrent(m) || seq!==m.seq) return;
    if (book.book.id!==m.bookId || book.book.space_id!==m.space || book.book.status==='archived' ||
        !book.chapters.every(c=>readerId(c.id) && c.book_id===m.bookId && Number.isInteger(c.idx)) ||
        !bank.every(q=>checkExamQuestion(q,m,'approved')) || !Array.isArray(history)) throw Error();
    m.chapters=book.chapters.sort((a,b)=>a.idx-b.idx);
    m.questions=bank; m.history=history.filter(s=>isExamSession(s,m));
    m.plans=plans; m.planForms={};
    // Opened from the reminder, or simply by chance while one waits: show it first.
    if (m.opening && !sessionId && m.tab==='ch' && plans?.some(p=>p.enabled && p.due_at)) m.tab='per';
    m.opening=false;
    m.drafts=null; m.paused=false;
    if (sessionId) installRun(m,session,sessionId);
    else m.run=null;
  } catch {
    if (!examCurrent(m) || seq!==m.seq) return;
    m.error='无法读取考核，请核对教材后刷新。';
    m.paused=true;m.run=null;m.drafts=null;m.history=[];m.questions=[];m.chapters=[];
  } finally {
    if (examCurrent(m) && seq===m.seq) { m.loading=false; paintLiveExam(m) }
  }
}
function currentExamQuestion() {
  const m=liveExam, part=m?.parts?.[m.pos];
  if (!examCurrent(m) || !examHost() || m.run?.state!=='running' || examRemaining(m)===0 || !part) return null;
  return {q:part.q,form:part.form,disabled:m.busy || m.loading || m.paused || part.progress.final};
}
function paintLiveQuestion() {
  const ctx=currentExamQuestion(), host=examHost()?.querySelector('[data-exam-controls]');
  if (ctx && host) host.innerHTML=liveQuestionHtml(ctx.q,ctx.form,ctx.disabled);
}
function runCard(m) {
  if (examRemaining(m)===0) {
    const left=m.parts.filter(p=>!p.progress.final).length;
    return `<div class="qcard"><b role="status">答题时间已到</b>
      <p class="small muted">${left?'还有 '+left+' 道题或小题未完成，交卷时按零分计入。':'已完成全部题目。'}</p>
      ${examBtn('finish','交卷并查看结果','','btn primary sm2',m.busy)}</div>`;
  }
  const {parts,pos}=m, part=parts[pos], {q,root,form,progress,result}=part;
  const done=progress.final, complete=parts.every(p=>p.progress.final), off=m.paused||done||m.busy;
  const hint=m.run.config.allow_hints!==false && q.hint_count>0;
  const dots=parts.map((p,i)=>examBtn('goto','<span class="sr-only">第 '+(i+1)+' 题</span>',i,
    'qdot '+(p.progress.final?(p.progress.score>=.8?'ok':'bad'):i===pos?'cur':''))).join('');
  const next=complete?examBtn('finish','交卷并查看结果','','btn primary sm2',m.paused):
    examBtn('next','下一题 →','','btn primary sm2',m.paused);
  return `<div class="qsess"><div class="qprog" style="flex-wrap:wrap">${dots}${examTime(m)}</div>
    ${root.type==='case'?`<div class="qcase"><p class="qcaseh">${esc(root.body.q)}</p>
    <p style="white-space:pre-wrap">${esc(root.body.scenario)}</p><span class="small muted">第 ${part.idx+1} / ${root.body.subs.length} 小题</span></div>`:''}
    <div class="qcard ${done?progress.score>=.8?'ok':'bad':''}"><div class="qhead"><span class="qtype">${esc(examLabel(q.type))}</span>
    ${m.run.book_id===null?`<span class="small muted">${esc(examBooks().find(b=>b.id===q.book_id)?.title||'')}</span>`:''}    <span class="small muted" style="margin-left:auto">${pos+1} / ${parts.length}</span></div>
    <p class="qq">${esc(q.body.q)}</p><div data-exam-controls style="overflow:auto">${liveQuestionHtml(q,form,off)}</div>
    <div class="qhints">${part.hints.map(h=>`<div class="qhint">${ic('bulb',14)}${esc(h)}</div>`).join('')}</div>
    ${done?`<div class="qres ${result?.correct?'ok':'bad'}"><b>${result?esc(result.feedback):'已提交'} · ${examPct(progress.score)}</b>
      ${result?.reveal?quizRevealHtml(q,result.reveal):''}
      ${examReviewHtml(part)}
      ${q.book_id===m.bookId && readableChapterForExam(m,q.chapter_idx)?examBtn('read','回到原文章节',q.chapter_idx,'link small'):''}</div>`:
      progress.tries?`<p class="small badc">${esc(result?.feedback||'已作答一次')}，还可再试一次</p>${examReviewHtml(part)}`:''}
    <div class="qfoot">${done?next:`${hint?examBtn('hint','提示 '+progress.hints_used+'/'+q.hint_count,'','btn sm2',off || progress.hints_used>=q.hint_count):''}
      ${examBtn('give','看答案 · 记 0 分','','btn sm2',off)}${examBtn('answer','提交','','btn primary sm2',off)}`}</div></div></div>`;
}
function readableChapterForExam(m,idx) {
  const chapter=examChapter(m,idx);
  return chapter && readableChapter(chapter);
}
function examBars(rows,label) {
  return Object.entries(rows||{}).map(([key,pair])=>{
    if (!Array.isArray(pair) || !Number.isFinite(pair[0]) || !Number.isFinite(pair[1]) || pair[1]<=0) return '';
    const pct=examPct(pair[0]/pair[1]);
    return `<div class="rbar"><span>${esc(label(key))}</span><i><b style="width:${pct}"></b></i><em>${pct}</em></div>`;
  }).join('') || '<span class="small muted">暂无数据</span>';
}
function examReportChapter(m,key) {
  const [book,idx]=key.includes(':')?key.split(':'):[m.bookId,key];
  if (book===m.bookId) return examChapter(m,+idx)?.title||'跨章题';
  return (examBooks().find(b=>b.id===book)?.title||'其他教材')+(+idx>=0?' · 第 '+(+idx+1)+' 章':'');
}
function liveExamReport(m) {
  const s=m.run,r=s.report,pct=Math.round(s.score*100),weak=(r.weak||[]).filter(id=>examNode(m,id));
  const groups=[['按章',r.by_chapter,k=>examReportChapter(m,k)],['按知识点',r.by_node,k=>examNode(m,k)?.label||'未关联'],['按题型',r.by_type,examLabel]];
  return `<div class="qresult"><div class="qrh">
    <svg viewBox="0 0 80 80" class="ringsc" aria-label="得分 ${pct}%"><circle cx="40" cy="40" r="32" class="rbg"/>
    <circle cx="40" cy="40" r="32" class="rfg ${pct>=80?'good':pct>=60?'mid':'low'}" pathLength="100" stroke-dasharray="${pct} 100" transform="rotate(-90 40 40)"/>
    <text x="40" y="46" text-anchor="middle">${pct}</text></svg><div><b>${esc(examTitle(m,s))}</b>
    <p class="small muted">${s.question_count} 题 · ${esc(r.minutes)} 分钟 · 提示 ${esc(r.hints)} 次${r.timed_out?' · 限时结束':''}</p>
    ${weak.length?'薄弱点 '+weak.map(id=>LEARN.graphs.get(m.space)?.nodes.some(n=>n.id===id)?examBtn('node',esc(examNode(m,id).label),id,'link'):esc(examNode(m,id).label)).join('、'):''}</div></div>
    <div class="rgrid">${groups.map(([title,rows,label])=>`<div><b class="small">${title}</b>${examBars(rows,label)}</div>`).join('')}</div>
    <div class="qfoot">${s.score<1?examBtn('retry','只重做错题'):''}
      ${weak.length?examBtn('queue','薄弱点加入复习','','btn sm2',m.queued===s.id):''}
      ${s.kind!=='retry'?examBtn('again','重新考'):''}</div></div>`;
}
function liveExamDraft(q) {
  const parts=q.type==='case'?q.body.subs.map((body,i)=>({...q,body,type:body.type,answer:q.answer?.[i],explain:body.explain||''})):[q];
  return `<details class="qcard" data-exam-draft="${esc(q.id)}" ${q.open?'open':''}><summary>${esc(examLabel(q.type))} · ${esc(q.body.q)}</summary>
    ${q.type==='case'?esc(q.body.scenario):''}
    ${parts.map(item=>`<p class="qq">${esc(item.body.q)}</p>${liveQuestionHtml(item,{},true)}
      ${quizRevealHtml(item,{answer:item.answer,explain:item.explain,outcomes:item.body.outcomes,points:item.body.points})}`).join('')}
    ${q.hints?.length?`<p class="small">提示 · ${q.hints.map(esc).join(' → ')}</p>`:''}
    <div class="qfoot">${councilButton(`data-exam-council="${esc(q.id)}"`)}${examBtn('reject','不采用',q.id)}${examBtn('approve','采用这道题',q.id,'btn primary sm2')}</div></details>`;
}
function examChapters(m) {
  const drafts=m.drafts;
  const assigned=DUTY.assigned?.['learning.questions'];
  return `<div class="exset"><div class="exf">${examBtn('bank',drafts?'收起草稿':'审核草稿题')}
    <select class="chip" data-ex-field="writer" aria-label="出题 Bot">
      <option value="">选择出题 Bot</option>${dutyChoices(m.writer??assigned,id=>dutyBot(id).name)}</select></div>
    ${drafts?drafts.map(liveExamDraft).join('')||'<span class="small muted">没有待审核的题目</span>':''}
    ${!m.questions.length&&!drafts?.length?'<p class="small muted">本书暂无已采用的考题，可先由 Bot 出题并审核草稿。</p>':''}</div>
    <div class="exlist">${m.chapters.map(c=>{
      const pool=m.questions.filter(q=>q.chapter_idx===c.idx);
      const recent=m.history.find(s=>s.kind==='chapter' && s.config.chapter_idx===c.idx && s.state==='finished');
      return `<div class="exrow" style="flex-wrap:wrap"><span class="tci">${c.idx+1}</span>
        <div style="flex:1;min-width:min(100%,140px)"><b>${esc(c.title)}</b>
        <div class="small muted">${pool.length} 题 · ${[...new Set(pool.map(q=>examLabel(q.type)))].join('、')||'待出题'}</div></div>
        ${recent?examBtn('resume',examPct(recent.score)+' · '+examDay(recent.finished_at),recent.id,'link small'):''}
        ${readableChapter(c)?examBtn('generate','出题',c.id,'link small'):''}
        ${examBtn('start',recent?'再考':'开始',c.idx,'btn sm2',!pool.length)}</div>`;
    }).join('')||'<p class="small muted">教材还没有章节</p>'}</div>`;
}
function examComprehensive(m) {
  return `<div class="exset"><p class="small muted">从已采用的题目中按薄弱程度组卷。题库数量不足时，以实际题数为准。</p>
    <div class="exf">题量 <div class="seg2">${[8,12,16].map(n=>`<button data-exam="count" data-value="${n}" aria-pressed="${n===m.count}">${n} 题</button>`).join('')}</div></div>
    <div class="exf">偏好题型 <div class="seg2" style="flex-wrap:wrap">${Object.keys(QT).filter(t=>t!=='case').map(t=>
      `<button data-exam="type" data-value="${t}" aria-pressed="${m.types.has(t)}">${examLabel(t)}</button>`).join('')}</div></div>
    <label class="chk"><input type="checkbox" data-ex-field="timed" ${m.timed?'checked':''}>限时 20 分钟，到时未完成的题目计 0 分</label>
    <label class="chk"><input type="checkbox" data-ex-field="hints" ${m.hints?'checked':''}>允许提示，每次扣本题 15%</label>
    <div class="qfoot">${examBtn('comprehensive','开始综合考核','','btn primary sm2',!m.questions.length)}</div></div>`;
}
function examHistory(m) {
  return m.history.length?`<div style="overflow:auto"><table class="ptab"><thead><tr><th>日期</th><th>考核</th><th>题数</th><th>得分</th><th>薄弱点</th></tr></thead>
    <tbody>${m.history.map(s=>`<tr><td>${examDay(s.finished_at||s.started_at)}</td>
      <td>${examBtn('resume',esc(examTitle(m,s)),s.id,'link')}</td><td>${s.question_count}</td>
      <td>${s.state==='running'?'进行中':examPct(s.score)}</td><td>${(s.report?.weak||[]).map(id=>esc(examNode(m,id)?.label||'')).filter(Boolean).join('、')||'—'}</td></tr>`).join('')}</tbody></table></div>`:
    uiState('empty','这本书还没有考核记录',{icon:'medal',hint:'在考核中心出题、审核草稿后即可开考。'});
}
function examContent(m) {
  const books=examBooks(), active=m.history.filter(s=>s.state==='running');
  const body=m.loading?uiState('loading','正在读取考核…',{lines:4}):m.paused?'':m.run?
    (m.run.state==='finished'?liveExamReport(m):runCard(m)):
    ({ch:examChapters,comp:examComprehensive,per:examPeriodic,log:examHistory})[m.tab](m);
  return `<div class="rvh"><b style="font-size:18px">${ic('medal',18)} 考核中心</b>
    <select class="chip" style="max-width:55%" aria-label="选择考核教材" data-ex-field="book">
      ${books.map(b=>`<option value="${esc(b.id)}" ${b.id===m.bookId?'selected':''}>${esc(b.title)}</option>`).join('')}</select>
    ${examBtn('reload',ic('refresh',14)+'<span class="sr-only">刷新考核</span>','','iconbtn sm')}</div>
    <div class="seg2 extabs" style="flex-wrap:wrap" role="tablist">${Object.entries(examTabs).map(([k,name])=>
      `<button role="tab" aria-selected="${k===m.tab}" aria-pressed="${k===m.tab}" data-exam="tab" data-value="${k}">${name}</button>`).join('')}</div>
    ${m.error?`<p class="small badc" role="alert">${esc(m.error)}</p>`:''}
    ${m.notice?`<p class="small muted" role="status">${esc(m.notice)}</p>`:''}
    ${m.run?examBtn('back','← 返回'+examTabs[m.tab],'','link small'):
      !m.loading && !m.paused && m.tab!=='log'?active.map(s=>examBtn('resume','继续 · '+esc(examTitle(m,s)),s.id,'btn sm2')).join(''):''}
    <div aria-busy="${m.busy}" ${m.busy?'inert':''}>${body}</div>`;
}
function paintLiveExam(m) {
  if (!examCurrent(m)) return;
  const host=examHost();
  if (host) { host.innerHTML=examContent(m); host.inert=m.busy }
}
PANEL_EXTRA.exam=()=>{
  if (!LIVE.on) return examSample();
  const books=examBooks();
  if (!books.length) return readerUnavailable('暂无可考核的教材。请先在生成工坊生成一本，或从学习收纳打开。');
  if (!examCurrent(liveExam)) {
    const b=books.find(x=>x.id===reader?.book?.id)||books.find(x=>x.space_id===S.lc)||books[0];
    const m=newExamState(b);
    m.opening=true;
    queueMicrotask(()=>{if (examCurrent(m) && !m.seq) void loadExamData(m)});
  }
  return `<div class="pad exam" data-live-exam style="overflow-wrap:anywhere" ${liveExam.busy?'inert':''}>${examContent(liveExam)}</div>`;
};
async function showChapterQuiz(r,host) {
  const current=()=>host.isConnected && activeReader(r) && LIVE.on && S.ws==='learning';
  const bookId=r.book.id, ch=r.chapter;
  host.innerHTML=uiState('loading','正在读取本章考核…',{compact:true});
  try {
    const [bank,history]=await Promise.all([
      API.get('/v1/learning/questions?book='+bookId+'&status=approved'),API.get(realExamsUrl)]);
    if (!current()) return;
    await learningOwner(r.owner);
    if (!current()) return;
    if (!bank.every(q=>checkExamQuestion(q,{bookId},'approved'))) throw Error();
    const pool=bank.filter(q=>q.chapter_idx===ch.idx).slice(0,5);
    const previous=history.find(s=>isExamSession(s,{bookId}) && s.kind==='chapter' &&
      s.config.chapter_idx===ch.idx && s.state==='running');
    if (!pool.length && !previous) {
      host.textContent='本章还没有已采用的题目，可在考核中心出题并审阅草稿。';
      return;
    }
    const minutes=pool.reduce((n,q)=>n+(q.type==='case'?q.body.subs.length:1),0)*2;
    const types=[...new Set(pool.map(q=>examLabel(q.type)))].join('、');
    host.innerHTML=`<p class="small muted">${previous?'有未完成的考核 · '+previous.question_count+' 题':
      pool.length+' 题 · 约 '+minutes+' 分钟 · '+esc(types)}。每次提示扣本题 15%，看答案记 0 分。</p>
      <button class="btn sm2 primary" data-start-chapter>${previous?'继续考核':'开始考核'}</button>`;
    host.querySelector('[data-start-chapter]').onclick=()=>{
      if (current()) void openLiveExam(bookId,previous?.id,previous?null:ch);
    };
  } catch {
    if (current()) host.innerHTML='<button class="link" data-reader-quiz>无法读取，重试</button>';
  }
}
async function openLiveExam(bookId,sessionId=null,startChapter=null) {
  const b=examBooks().find(x=>x.id===bookId);
  if (!b || (sessionId && !readerId(sessionId))) return toast('教材不可用，请重新打开');
  if (liveExam?.busy || !leaveReview(()=>void openLiveExam(bookId,sessionId,startChapter))) return;
  const m=newExamState(b); S.ws='learning'; S.fs=null;
  openPanel('exam'); render(); await loadExamData(m,sessionId);
  if (startChapter && examCurrent(m) && m.seq===1 && !m.loading && !m.paused && !m.busy &&
      m.tab==='ch' && !m.run && examHost() && examChapter(m,startChapter.idx)?.id===startChapter.id &&
      m.questions.some(q=>q.chapter_idx===startChapter.idx))
    await examWrite(m,'start',startChapter.idx);
}
function examStartBody(m,act,value) {
  if (act==='retry') return {kind:'retry',retry_of:m.run.id};
  const base={book_id:m.bookId};
  if (act==='start') return {...base,kind:'chapter',chapter_idx:Number(value)};
  if (act==='periodic') return {...base,kind:'periodic'};
  if (act==='again') {
    const {kind,config:c}=m.run;
    if (kind==='chapter') return {...base,kind,chapter_idx:c.chapter_idx};
    if (m.run.book_id===null) delete base.book_id;
    if (kind==='periodic') return {...base,kind};
    return {...base,kind,count:Math.max(4,Math.min(16,c.requested_count||c.count||8)),
      preferred_types:c.preferred_types||[],allow_hints:c.allow_hints!==false,timed:c.time_limit_seconds===1200};
  }
  return {...base,kind:'comprehensive',count:act==='monthly'?16:m.count,timed:act!=='monthly' && !!m.timed,allow_hints:m.hints,preferred_types:[...m.types]};
}
async function examStep(m,act) {
  const s=m.run,part=m.parts[m.pos], a=part.progress;
  if (a.final || m.paused) return;
  const ask=act==='hint', give=act==='give';
  const response=ask||give?null:quizResponse(part.q,part.form);
  if (response===undefined) { m.error='请先完成本题作答';return }
  const body={question_id:part.root.id,sub_idx:part.idx,expected_tries:a.tries,expected_hints_used:a.hints_used};
  const reply=await API.post(realExamsUrl+'/'+s.id+'/'+(ask?'hints':'answers'),
    ask?body:{...body,give_up:give,response});
  await learningOwner(m.owner);
  if (!examCurrent(m) || m.run!==s) return;
  if (ask) {
    if (reply.hints_used!==a.hints_used+1 || typeof reply.hint!=='string') throw Error();
    a.hints_used=reply.hints_used;
    part.hints.push(reply.hint);
  } else {
    if (typeof reply.final!=='boolean'||!Number.isFinite(reply.score)||reply.score<0||reply.score>1||
        (!reply.final && (reply.reveal || give || a.tries>=1)) || reply.hints_used!==a.hints_used) throw Error();
    a.tries++; a.final=reply.final; a.score=reply.score;
    part.result=reply; part.review=null;
    // 0009 LS-3-3: the learning coach grades short answers after the keyword pass.
    part.coachPending=readerId(reply.review_task_id);
    if (part.coachPending) void awaitExamReview(m,s,part);
  }
}
async function awaitExamReview(m,s,part) {
  const until=Date.now()+180000, tries=part.progress.tries;
  while (Date.now()<until) {
    await new Promise(ok=>setTimeout(ok,2500));
    if (!examCurrent(m) || m.run!==s || !part.coachPending || part.progress.tries!==tries) return;
    try {
      const now=await API.get(realExamsUrl+'/'+s.id);
      if (now?.id!==s.id) return;
      const slot=now.progress?.find(a=>a.question_id===part.root.id && a.sub_idx===part.idx);
      if (!slot) return;
      if (slot.review && typeof slot.review==='object') {
        if (!Number.isFinite(slot.score)) return;
        part.review=slot.review; part.progress.score=slot.score;
        part.progress.final=slot.final;
        part.coachPending=false;
        if (examCurrent(m) && m.run===s) paintLiveExam(m);
        return;
      }
      if (now.state!=='running') break;
    } catch { break }
  }
  part.coachPending=false;
  if (examCurrent(m) && m.run===s) paintLiveExam(m);
}
function examReviewHtml(part) {
  if (part.coachPending) return '<p role="status" class="small muted">关键词初判 · 学习教练复核中，交卷前会更新得分…</p>';
  const r=part.review;
  if (!r) return '';
  const pts=Array.isArray(r.points)?r.points:[];
  return `<div class="small" style="margin-top:6px"><b>学习教练复核 · ${examPct(part.progress.score)}</b>
    ${r.feedback?`<p style="white-space:pre-wrap;margin:4px 0">${esc(r.feedback)}</p>`:''}
    <ul style="margin:4px 0;padding-left:18px">${pts.map(p=>`<li>${esc(p?.label||'')} · ${p?.covered?
      '讲到了「'+esc(p.quote||'')+'」':'没讲到'+(p?.why?'：'+esc(p.why):'')}</li>`).join('')}</ul></div>`;
}
async function examWrite(m,act,value) {
  const id=m.run?.id, path=realExamsUrl+'/'+id;
  const valid=()=>examCurrent(m)&&!!examHost();
  if (act==='give' && !await uiAsk('现在看答案？本题会记 0 分。', '看答案')) return;
  if (act==='reject' && !await uiAsk('不采用这道草稿题？', '不采用', true)) return;
  m.busy=true;m.error=m.notice='';
  paintLiveExam(m);
  try {
    await learningOwner(m.owner);
    if (!valid()) return;
    if (['answer','hint','give'].includes(act)) {
      if (examRemaining(m)===0) return;
      return await examStep(m,act);
    }
    if (act==='bank') {
      const rows=await API.get('/v1/learning/questions?book='+m.bookId+'&status=draft');
      await learningOwner(m.owner);
      if (!valid()) return;
      if (!rows.every(q=>checkExamQuestion(q,m,'draft'))) throw Error();
      m.drafts=rows;
    } else if (act==='approve'||act==='reject') {
      const q=m.drafts?.find(x=>x.id===value);
      if (!q) return;
      const approved=act==='approve';
      const updated=await API.post('/v1/learning/questions/'+q.id+'/status',{version:q.version,approved});
      await learningOwner(m.owner);
      if (!valid()) return;
      if (updated.id!==q.id || updated.book_id!==m.bookId || updated.status!==(approved?'approved':'retired')) throw Error();
      m.drafts=m.drafts.filter(x=>x!==q);
      if (approved) m.questions.push({id:q.id,chapter_idx:q.chapter_idx,type:q.type});
      m.notice=approved?'题目已采用，可用于考核':'已移出待审列表';
    } else if (act==='generate') {
      const ch=m.chapters.find(c=>c.id===value),duty='learning.questions';
      const bot=m.writer??DUTY.assigned?.[duty];
      if (!bot || !ch || dutyBot(bot)?.status!=='active') {m.error='请先选择可用的出题 Bot';return}
      if (bot!==DUTY.assigned?.[duty]) {
        if (!await uiAsk('将「'+dutyBot(bot).name+'」设为出题 Bot 并为本章生成一道草稿题？', '生成')) return;
        const team=await API.get('/v1/duties');
        if (!valid()) return;
        if ((team[duty]||null)!==(DUTY.assigned?.[duty]||null)) throw {status:409};
        const assigned=await API.req('PUT','/v1/duties/assignments/'+duty,{bot_id:bot});
        if (!valid()||assigned.bot_id!==bot) return;
        DUTY.assigned[duty]=bot;
        await learningOwner(m.owner);
        if (!valid()) return;
      }
      const task=await API.post('/v1/duties/tasks',{duty,target_id:ch.id});
      if (task.duty!==duty || task.bot_id!==bot || task.subject?.chapter_id!==ch.id) throw Error();
      m.notice='已交给出题 Bot，可在生成工坊查看进度。完成后请审核草稿题。';
    } else if (act==='schedule') {
      const start=new Date(m.when||'');
      if (!Number.isFinite(start.getTime())) {m.error='请选择考核时间';return}
      const event=await API.post('/v1/daily/events',{kind:'study',title:(m.plan||'本周小测')+' · '+examBook(m).title,
        starts_at:start.toISOString(),ends_at:new Date(start.getTime()+(m.minutes||10)*60000).toISOString(),
        all_day:false,remind_minutes:[10]});
      if (!readerId(event?.id)) throw Error();
      m.when='';m.notice='已在个人日历中创建一次学习日程';
    } else if (act==='plan') {
      await examPlanSave(m,value,valid);
    } else if (act==='queue') {
      const ids=[...new Set(m.run.report.weak.filter(k=>examNode(m,k)))];
      for (const node of ids) {
        await learningOwner(m.owner);
        if (!valid()) return;
        const reply=await API.post('/v1/learning/review/'+node+'/enqueue');
        if (reply.node_id!==node) throw Error();
      }
      m.queued=id;m.notice='已将 '+ids.length+' 个薄弱点加入复习';
      if (currentPractice()?.space===m.space) void reloadPractice(currentPractice());
    } else {
      const session=act==='finish'?await API.post(path+'/finish',{version:m.run.version}):
        act==='planStart'?await API.post(examPlansUrl+'/'+value+'/start',{}):
        await API.post(realExamsUrl,examStartBody(m,act,value));
      await learningOwner(m.owner);
      if (!valid()) return;
      installRun(m,session,act==='finish'?id:null);
      if (act==='planStart') m.plans=m.plans?.map(p=>p.id===value?{...p,due_at:null,due_count:0}:p);
      if (act==='finish' && currentPractice()?.space===m.space) void reloadPractice(currentPractice());
    }
  } catch (e) {
    if (!examCurrent(m)) return;
    if ([401,403,404].includes(e.status)) {
      Object.assign(m,{run:null,parts:[],drafts:null,history:[],paused:true,error:'考核不可用，请刷新后核对'});
    } else if (e.status===422) {
      m.error=act==='planStart'?'现在没有可考的题目：先采用考题，或等知识点到期':act==='periodic'?'本书没有与到期知识点匹配的已采用题目':'请核对输入与可用题目后重试';
    } else {
      m.paused=true;
      m.error=e.status===409?'考核状态已变化，请刷新后继续':'未能确认结果，请先刷新核对，系统不会自动重发';
    }
  } finally {
    m.busy=false;
    paintLiveExam(m);
  }
}
document.addEventListener('change',e=>{
  const el=e.target.closest('[data-live-exam] [data-ex-field]'), m=liveExam;
  if (!el || !examCurrent(m) || m.busy) return;
  const key=el.dataset.exField;
  if (key==='book') {
    const book=examBooks().find(x=>x.id===el.value);
    if (book) void loadExamData(newExamState(book,m.tab));
  } else if (key==='hints'||key==='timed') m[key]=el.checked;
  else if (key==='minutes') m.minutes=+el.value;
  else if (['writer','plan','when'].includes(key)) m[key]=el.value;
});
document.addEventListener('click',e=>{
  const b=e.target.closest('[data-exam-council]'), m=liveExam;
  if (!b || !examCurrent(m) || !m.drafts?.some(q=>q.id===b.dataset.examCouncil)) return;
  // Sent back, the draft leaves the list. Its next version comes in as a new one.
  void councilWindow('learning_question',b.dataset.examCouncil,()=>{
    if (!examCurrent(m) || !m.drafts) return;
    m.drafts=m.drafts.filter(q=>q.id!==b.dataset.examCouncil);
    paintLiveExam(m);
  });
});
document.addEventListener('click',e=>{
  if (!LIVE.on || S.ws!=='learning') return;
  const summary=e.target.closest('[data-reader-quiz]');
  if (summary && activeReader(reader)) return void showChapterQuiz(reader,summary.closest('[data-chapter-quiz]'));
  const open=e.target.closest('[data-reader-exam]');
  if (open && activeReader(reader)) return openLiveExam(reader.book.id);
  const b=e.target.closest('[data-live-exam] [data-exam]'), m=liveExam;
  if (!b || !examCurrent(m) || m.busy || b.disabled) return;
  const {exam:act,value}=b.dataset;
  if (act==='reload') return void loadExamData(m,m.run?.id);
  if (m.loading||m.paused) return;
  if (act==='tab'||act==='back') {
    m.opening=false;
    m.tab=act==='back'?m.tab:value;
    m.run=null;m.drafts=null;m.parts=[];
  } else if (act==='resume') {
    if (m.history.some(s=>s.id===value)) void loadExamData(m,value);
    return;
  } else if (act==='count') m.count=+value;
  else if (act==='type') {if (m.types.has(value)) m.types.delete(value);else m.types.add(value)}
  else if (act==='bank' && m.drafts) m.drafts=null;
  else if (act==='goto') m.pos=+value;
  else if (act==='next') {
    const i=m.parts.findIndex((p,i)=>i>m.pos && !p.progress.final);
    m.pos=i>=0?i:m.parts.findIndex(p=>!p.progress.final);
  } else if (act==='read') {
    if (readableChapterForExam(m,+value)) return void openLiveBook(examBook(m),+value);
  } else if (act==='node') {
    if (!examNode(m,value) || !COURSES[m.space]?._real) return;
    S.lc=m.space; km().sel=value;openPanel('kmap');render();return;
  } else return void examWrite(m,act,value);
  m.error=m.notice='';paintLiveExam(m);
});
