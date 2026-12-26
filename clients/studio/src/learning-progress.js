// L-10. Only the selected real course can own the active queue or a practice draft.
// Keep this outside S and KMS: saved layouts never contain answers or feedback.
const practiceModes=['review','feynman','interview'];
const practiceSessions=new WeakMap();
function currentPractice() {
  const c=realCourse(), graph=c && LEARN.graphs.get(c.id);
  if (!LIVE.on || !LIVE.uid || !graph) return null;
  let p=practiceSessions.get(graph);
  if (!p || p.owner!==LIVE.uid || p.space!==c.id) {
    p={owner:LIVE.uid,space:c.id,graph,due:[],mastery:[],levels:new Map(),loaded:false,
      loading:false,error:false,sequence:0,node:null,review:{},practice:{}};
    practiceSessions.set(graph,p);
  }
  return p;
}
function practiceCurrent(p) {
  return p && p.owner===LIVE.uid && p.space===S.lc && p===currentPractice() && S.ws==='learning';
}
function practiceActive(p,mode) {
  return practiceCurrent(p) && Array.from(document.querySelectorAll('[data-study-mode]'))
    .some(el=>el.dataset.studySpace===p.space && el.dataset.studyMode===mode);
}
function ensurePractice() {
  const p=currentPractice();
  if (p && !p.loaded && !p.loading && !p.error) queueMicrotask(()=>{
    if (practiceCurrent(p) && !p.loaded && !p.loading && !p.error) void reloadPractice(p);
  });
  return p;
}
function practiceTitle(c) {
  ensurePractice();
  return spaceName(c)+`<button class="iconbtn sm" data-act="spMore" data-space="${esc(c.id)}" aria-haspopup="menu" aria-expanded="false" aria-label="${esc(c.title)}：更多操作" title="更多操作">⋯</button>`;
}
function spaceName(c) {
  const list=Object.values(COURSES).filter(x=>x._real);
  return list.length<2?'<b class="km2t">'+esc(c.title)+'</b>':
    '<select class="chip laysel" data-act="lcSelect" aria-label="切换学习空间">'+list.map(x=>
      '<option value="'+esc(x.id)+'"'+(c.id===x.id?' selected':'')+'>'+esc(x.title)+'</option>').join('')+'</select>';
}
function practiceCount() {
  const p=ensurePractice();
  return !p?.loaded || p.error?'—':p.due.length===50?'50+':String(p.due.length);
}
function practicePass() {
  const p=currentPractice();
  return p?.loaded && !p.error?km().joined.filter(id=>p.levels.get(id)?.level>=2).length:'—';
}
function liveMastery(id) {
  const p=currentPractice(), m=p && !p.error && p.levels.get(id);
  return m?{lv:m.level,chk:m.checks.map(x=>[x.level,esc(x.label),x.ok])}:{lv:null,chk:[]};
}
function practiceContents(p,mode) {
  if (p.error) return uiState('error','复习进度读取失败。',{action:'<button class="btn sm2" data-study-retry>重试</button>'});
  if (!p.loaded || p.loading) return uiState('loading','正在读取学习进度…',{lines:4});
  return mode==='review'?liveDueHtml(p):livePracticeHtml(p,mode);
}
function practicePanel(mode) {
  const p=ensurePractice();
  return p?'<div data-study-mode="'+mode+'" data-study-space="'+esc(p.space)+'">'+
    practiceContents(p,mode)+'</div>':readerUnavailable('请先打开一个学习空间。');
}
const sampleReviewPanel=PANEL_EXTRA.review;
PANEL_EXTRA.review=()=>LIVE.on?'<div class="pad kmap">'+practicePanel('review')+'</div>':sampleReviewPanel();

function paintPractice(p) {
  if (!practiceCurrent(p)) return;
  document.querySelectorAll('[data-study-mode]').forEach(el=>{
    if (el.dataset.studySpace===p.space) el.innerHTML=practiceContents(p,el.dataset.studyMode);
  });
}
function refreshPracticeGraph(p) {
  if (!practiceCurrent(p)) return;
  for (const el of document.querySelectorAll('.ltoday [data-m="review"] em')) el.textContent=practiceCount();
  for (const el of document.querySelectorAll('[data-pass-count]')) el.textContent=practicePass();
  // Re-render only the graph layer. A network reply must not replace the reader or its editor.
  const el=document.querySelector('.kmap2 .kgraph2');
  if (el) {
    g2invalidate();
    el.innerHTML=kmGraph();
  }
}
function usablePractice(graph,due,levels) {
  const nodes=new Set(graph.nodes.map(n=>n.id));
  return [due,levels].every(rows=>Array.isArray(rows) && rows.every(x=>x && nodes.has(x.node_id)) &&
    new Set(rows.map(x=>x.node_id)).size===rows.length) &&
    due.length<=50 && due.every(x=>Array.isArray(x.angles) && Number.isInteger(x.reps) && x.reps>=0) &&
    levels.every(m=>Number.isInteger(m.level) && m.level>=0 && m.level<=4 && Array.isArray(m.checks) &&
      m.checks.every(x=>x && Number.isInteger(x.level) && x.level>=1 && x.level<=4 &&
        typeof x.label==='string' && typeof x.ok==='boolean'));
}
async function reloadPractice(p,withGraph=!!p.retryGraph) {
  if (!practiceCurrent(p)) return false;
  const seq=++p.sequence;
  const current=()=>practiceCurrent(p) && p.sequence===seq;
  p.loading=true;
  p.error=false;
  paintPractice(p);
  try {
    const read=name=>API.get('/v1/learning/'+name+'?space='+encodeURIComponent(p.space)+
      (name==='review/due'?'&limit=50':''));
    const [due,levels,graph,settings]=await Promise.all([
      read('review/due'),read('mastery'),withGraph?read('graph'):p.graph,
      API.get('/v1/learning/settings').catch(()=>null),
    ]);
    if (!current()) return false;
    await learningOwner(p.owner);
    if (!current()) return false;
    if (!usablePractice(graph,due,levels)) throw Error();
    if (withGraph) {
      const space=LEARN.spaces.find(x=>x.id===p.space);
      if (!space || !['memberships','links','suggestions'].every(key=>Array.isArray(graph[key]))) throw Error();
      installLearningGraph(space,graph,LEARN.sources.get(p.space)||[]);
      p.graph=graph;
      practiceSessions.set(graph,p);
    }
    const batch=settings?.ask_batch;
    p.askBatch=Number.isInteger(batch) && batch>=3 && batch<=10?batch:5;
    p.due=due;
    p.mastery=levels;
    p.levels=new Map(levels.map(m=>[m.node_id,m]));
    p.loaded=true;
    p.retryGraph=false;
    return true;
  } catch {
    if (current()) { p.error=true; p.retryGraph=withGraph }
    return false;
  } finally {
    if (p.sequence===seq) {
      p.loading=false;
      if (current()) { refreshPracticeGraph(p); paintPractice(p) }
      else { p.loaded=false; p.retryGraph=withGraph }
    }
  }
}
document.addEventListener('click',e=>{
  if (!LIVE.on || S.ws!=='learning') return;
  const b=e.target.closest('[data-act],[data-study-retry],[data-reader-review]');
  if (!b) return;
  const {act,m,id}=b.dataset;
  if (b.hasAttribute('data-reader-review')) {
    if (!activeReader(reader) || !COURSES[reader.book.space_id]?._real || !leaveReview()) return;
    S.lc=reader.book.space_id;
    km().mode='review'; currentPractice().node=null;
    S.fs=null;
    openPanel('kmap'); render();
    return;
  }
  const p=currentPractice();
  if (!p) return;
  if (b.hasAttribute('data-study-retry')) {
    if (!p.loading) void reloadPractice(p,p.retryGraph);
    return;
  }
  const targeted=act==='kmReviewNode'||(act==='g2Ctx'&&b.dataset.do==='review');
  if (!targeted && (act!=='kmMode'||!practiceModes.includes(m))) return;
  if (id && !p.graph.nodes.some(n=>n.id===id)) {
    e.stopImmediatePropagation();toast('请先切换到该知识点所属的学习空间');return;
  }
  p.node=id||null;
  if (targeted) p.review.rated=false;
  if (!p.loading && !p.error) void reloadPractice(p);
},true);
