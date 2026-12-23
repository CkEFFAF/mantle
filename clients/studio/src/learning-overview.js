/* L-14. The overview covers the whole account. Review and interview
 * panels always use the selected learning space, including on a phone. */
const sampleLearningOverview=PANEL_EXTRA.lover;
const overviewStates={running:'进行中',finished:'已完成',abandoned:'已结束'};
let learningOverview=null;
const overviewCount=n=>Number.isSafeInteger(n) && n>=0;
function overviewLevels(row) {
  return overviewCount(row.points) && Array.isArray(row.levels) && row.levels.length===5 &&
    row.levels.every(overviewCount) && row.levels.reduce((a,b)=>a+b,0)===row.points;
}
function validOverview(v) {
  const x=v?.last_exam;
  return v && overviewLevels(v) && overviewCount(v.spaces) && overviewCount(v.due_reviews) && v.due_reviews<=50 &&
    (v.week===undefined || (v.week &&
      ['links','reviews','feynman_pass','interview_pass'].every(key=>overviewCount(v.week[key])))) &&
    Array.isArray(v.books) && v.books.length<=20 && v.books.every(b=>readerId(b?.book_id) &&
      typeof b.title==='string' && [b.chapters,b.final,b.sections,b.read].every(overviewCount) &&
      b.final<=b.chapters && b.read<=b.sections &&
      (b.levels===undefined || (overviewLevels(b) && overviewCount(b.joined) && b.joined<=b.points))) &&
    new Set(v.books.map(b=>b.book_id)).size===v.books.length &&
    (x===null || (x && Object.hasOwn(examKind,x.kind) && Object.hasOwn(overviewStates,x.state) &&
      (x.id==null || readerId(x.id)) && (x.book_id==null || readerId(x.book_id)) &&
      (x.score===null || (Number.isFinite(x.score) && x.score>=0 && x.score<=1)) &&
      (x.finished_at===null || (typeof x.finished_at==='string' && Number.isFinite(Date.parse(x.finished_at))))));
}
function overviewBar(levels) {
  if (!levels) return '';
  const segments=levels.map((n,i)=>n?`<span class="lv${i}" style="flex:${n}">L${i} ${n}</span>`:'').join('');
  return segments?`<div class="mbar" style="overflow-x:auto" role="img" aria-label="${levels.map((n,i)=>'L'+i+' '+n).join('，')}">${segments}</div>`:'';
}
function overviewStats(rows) {
  return `<div class="kstats">${rows.map(([label,n])=>
    `<div><span class="small muted">${label}</span><b class="num">${n}</b></div>`).join('')}</div>`;
}
function overviewBody(o) {
  const {data:v,busy}=o;
  const top=`<div class="rvh"><b style="font-size:18px">学习总览</b>
    <span class="small muted">全部空间</span><button class="link" data-overview-refresh ${busy?'disabled':''}>刷新</button></div>`;
  if (busy) return top+uiState('loading','正在读取学习进度…',{lines:5});
  if (!v) return top+'<p role="alert">无法读取学习总览，请刷新重试。</p>';
  const exam=v.last_exam, latest=exam?.id && exam.state!=='abandoned' && examBooks().some(b=>b.id===exam.book_id);
  const cards=v.books.map(b=>{
    const known=DUTY.books.some(book=>book.id===b.book_id);
    const link=known?`<button class="link" data-act="bkOpen" data-id="${b.book_id}" ${b.sections?'data-read':''}>${b.sections?'打开阅读器':'查看工坊'}</button>`:'';
    return `<section class="lcard lovr" data-overview-book="${b.book_id}">
      <div class="row"><b>${esc(b.title)}</b>${link}</div>
      <div class="row small muted"><span>${b.final}/${b.chapters} 章已定稿 · 已读 ${b.read}/${b.sections} 节${b.levels?' · 已接入 '+b.joined+'/'+b.points+' 个点':''}</span>
      ${known?`<button class="link" data-overview-exam="${b.book_id}">本书考核</button>`:''}</div>
      ${overviewBar(b.levels)}</section>`;
  }).join('');
  const w=v.week;
  return top+overviewStats([['学习空间',v.spaces],['知识点',v.points],['L2 及以上',v.levels[2]+v.levels[3]+v.levels[4]],
    ['待复习',v.due_reviews===50?'50+':v.due_reviews]])+`
    ${w?`<section data-overview-week><div class="rvh"><b>本周</b><span class="small muted">周一 00:00 UTC 起</span></div>
      ${overviewStats([['新联系',w.links],['复习次数',w.reviews],['费曼通过',w.feynman_pass],['面试通过',w.interview_pass]])}
      <span class="small muted">只统计本周新建且已确认的联系。费曼和面试按通过记录计次。</span></section>`:''}
    <div class="lcard"><b>掌握度分布</b>${overviewBar(v.levels)||'<p class="small muted">暂无知识点</p>'}</div>
    <div class="lcard lovr"><div class="row"><b>最近考核</b>
       ${latest?'<button class="link" data-overview-exam="">查看考核</button>':''}</div>
      <span class="small muted">${exam?examKind[exam.kind]+' · '+overviewStates[exam.state]+
        (exam.score!=null?' · '+examPct(exam.score):'')+
        (exam.finished_at?' · '+esc(new Date(exam.finished_at).toLocaleString()):''):'暂无考核记录'}</span></div>
    <div><div class="rvh"><b>书籍进度</b><span class="small muted">最近 20 本</span></div>
    ${cards||'<p class="small muted">暂无可查看的书籍</p>'}</div>`;
}
const overviewActive=o=>o && learningOverview===o && LIVE.on && LIVE.uid===o.owner && S.ws==='learning' &&
  document.querySelector('[data-live-overview]');
function overviewStart() {
  const o=learningOverview={owner:LIVE.uid,busy:true};
  queueMicrotask(async()=>{
    try {
      if (!overviewActive(o)) return;
      await learningOwner(o.owner);
      if (!overviewActive(o)) return;
      const data=await API.get('/v1/learning/overview');
      if (!overviewActive(o)) return;
      await learningOwner(o.owner);
      if (!overviewActive(o) || !validOverview(data)) return;
      o.data=data;
    } catch { /* Show a retry button without leaking response details. */ }
    finally {
      o.busy=false;
      const host=overviewActive(o);
      if (host) host.innerHTML=overviewBody(o);
    }
  });
  return o;
}
PANEL_EXTRA.lover=()=>{
  if (!LIVE.on) return sampleLearningOverview();
  if (S.ws!=='learning' || !LIVE.uid) return '<div class="empty">请在学习工作面打开学习总览。</div>';
  if (!LEARN.on) return uiState('loading','正在读取学习空间…',{lines:5});
  const o=overviewActive(learningOverview)?learningOverview:overviewStart();
  return `<div class="pad lc-wrap" data-live-overview style="overflow-wrap:anywhere">${overviewBody(o)}</div>`;
};
document.addEventListener('click',e=>{
  const b=e.target.closest('[data-overview-refresh],[data-overview-exam]');
  const o=learningOverview;
  if (!b || o?.busy || !overviewActive(o)) return;
  if (b.hasAttribute('data-overview-refresh')) {
    b.closest('[data-live-overview]').innerHTML=overviewBody(overviewStart());
    return;
  }
  const id=b.dataset.overviewExam;
  if (id && o.data?.books.some(x=>x.book_id===id)) openLiveExam(id);
  else if (!id && o.data?.last_exam?.id && o.data.last_exam.book_id)
    openLiveExam(o.data.last_exam.book_id,o.data.last_exam.id);
});

// Preserve the prototype shell and reuse the real practice controls. A
// horizontal swipe selects a different card; only a rating writes a review.
const sampleLearningPhone=mobModal;
function overviewSwipe(root) {
  root.style.touchAction='pan-y pinch-zoom';
  let start;
  root.addEventListener('touchstart',e=>{
    start=e.touches.length===1 && !e.target.closest('input,button,textarea,select')?e.touches[0]:null;
  },{passive:true});
  root.addEventListener('touchend',e=>{
    const prev=start, end=e.changedTouches[0];
    start=null;
    if (!prev || !end) return;
    const dx=end.clientX-prev.clientX, dy=end.clientY-prev.clientY;
    if (Math.abs(dx)<55 || Math.abs(dx)<Math.abs(dy)*2) return;
    const queue=Array.from(root.querySelectorAll('[data-due="pick"]'));
    const i=queue.findIndex(b=>b.classList.contains('on'));
    if (i<0) return;
    queue[i+(dx<0?1:-1)]?.click();
  },{passive:true});
}
function mobileChapters() {
  const list=DUTY.books.filter(b=>b.space_id===S.lc);
  return `<div class="mcard"><span>听章节</span>
    <p class="small muted">暂无可播放的章节音频。${list.length?'可以先打开教材。':''}</p>
    ${list.map(b=>`<button class="kq" data-act="bkOpen" data-id="${b.id}">${esc(b.title)}</button>`).join('')}</div>`;
}
mobModal=function() {
  if (!LIVE.on) return sampleLearningPhone();
  document.getElementById('lmob')?.remove();
  if (!mob || S.ws!=='learning' || !LIVE.uid) return;
  const {tab}=mob, owner=LIVE.uid, space=S.lc;
  const root=document.createElement('div');
  root.id='lmob'; root.className='lmodal';
  root.setAttribute('role','dialog'); root.setAttribute('aria-modal','true');
  root.setAttribute('aria-label','手机端预览');
  root.innerHTML=`<div class="phone"><div class="phtabs">${[['review','今日复习'],['listen','听章节'],['interview','面试练习']].map(([k,n])=>
    `<button aria-pressed="${tab===k}" data-act="mobTab" data-t="${k}">${n}</button>`).join('')}</div>
    <div class="phscr" style="height:min(520px,calc(100dvh - 164px));min-height:0;overflow:auto;overflow-wrap:anywhere">正在读取…</div>
    <button class="btn sm2" data-act="mobClose" style="margin:8px auto 0;display:block">关闭手机预览</button></div>`;
  document.body.appendChild(root);
  root.querySelector('[aria-pressed=true]').focus({preventScroll:true});
  const screen=root.querySelector('.phscr');
  const active=()=>root.isConnected && LIVE.uid===owner && space===S.lc && S.ws==='learning';
  if (tab==='review') overviewSwipe(screen);
  root.addEventListener('click',e=>{
    if (e.target.closest('[data-drill="note"]')) root.wantNote=true;
  });
  const watch=new MutationObserver(()=>{
    if (!root.isConnected) { watch.disconnect(); return }
    if (!active() || (root.wantNote && currentNotes(liveNotes) && liveNotes.edit?.origin==='interview' &&
        document.querySelector('[data-live-notes]'))) {
      mob=null; root.remove(); watch.disconnect();
    }
  });
  watch.observe(document.body,{childList:true});
  watch.observe(document.getElementById('main'),{childList:true});
  void learningOwner(owner).then(()=>{
    if (!active()) return;
    if (tab==='listen') { screen.innerHTML=mobileChapters(); return }
    const p=currentPractice();
    if (!p) { screen.textContent='请先打开一个学习空间。'; return }
    screen.innerHTML=practicePanel(tab);
    if (p.loaded && !p.loading && !p.review.busy && !p.practice.interview?.busy) void reloadPractice(p);
  }).catch(()=>{ if (active()) screen.textContent='无法读取学习进度，请重新打开。' });
};
window.addEventListener('click',e=>{
  if (LIVE.on && e.target.closest('#lmob [data-act="bkOpen"]')) queueMicrotask(()=>{
    mob=null; document.getElementById('lmob')?.remove();
  });
},true);
