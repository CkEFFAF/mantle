/* V-07. The reader and the gallery share the same owner- and space-bound list.
 * A pending candidate shows in the gallery, and in the one place of the text that asked for it. */
const visualLists = new Map();
const visualKinds = {flow:'流程动画',lab:'交互实验',structure:'结构图',sequence:'时序图'};
let visualListOwner, visualListSerial = 0;
function visualSpace(id) {
  if (visualListOwner !== LIVE.uid) {
    visualLists.clear();
    visualListOwner = LIVE.uid;
  }
  // learningOwner removes the shell immediately when a different account takes over.
  return LIVE.on && LIVE.uid && LEARN.on && document.getElementById('main') &&
    readerId(id) && LEARN.spaces.some(s=>s.id===id);
}
function currentVisualList(list) {
  return list && visualSpace(list.space) && list.owner===LIVE.uid && visualLists.get(list.space)===list;
}
function getLearningVisuals(spaceId) {
  return visualSpace(spaceId) && visualLists.get(spaceId)?.rows || [];
}
function validLearningVisual(v,space) {
  return v && readerId(v.id) && v.space_id===space && validReaderVersion(v.version) &&
    ['approved','candidate','rejected'].includes(v.status) && Object.hasOwn(visualKinds,v.kind) &&
    typeof v.title==='string' && typeof v.key==='string' && Array.isArray(v.spec?.steps) &&
    Array.isArray(v.spec.components) && typeof v.explanation?.what==='string';
}
async function loadLearningVisuals(spaceId,force=false) {
  if (!visualSpace(spaceId)) return [];
  const existing = visualLists.get(spaceId);
  if (!force && existing && !existing.failed) return existing.request;
  const list = {owner:LIVE.uid,space:spaceId,serial:++visualListSerial,limit:12,filter:'all'};
  visualLists.set(spaceId,list);
  list.request = (async()=>{
    try {
      const rows = await API.get('/v1/learning/visuals?space='+encodeURIComponent(spaceId));
      if (!currentVisualList(list)) return [];
      if (!Array.isArray(rows) || rows.length>500 || !rows.every(v=>validLearningVisual(v,spaceId)) ||
          new Set(rows.map(v=>v.id)).size!==rows.length) throw Error();
      await learningOwner(list.owner);
      if (!currentVisualList(list)) return [];
      list.rows = rows;
      showApprovedFigures(list);
      return rows;
    } catch (error) {
      if (!currentVisualList(list)) return [];
      list.failed = true;
      throw error;
    } finally {
      repaintVisuals(list);
    }
  })();
  return list.request;
}
// Replace only the corresponding placeholders so open feedback, notes, marks
// and other playing figures in a neighbouring split keep their state.
function showApprovedFigures(list) {
  const r = reader;
  if (S.ws!=='learning' || !activeReader(r) || r.book.space_id!==list.space) return;
  for (const placeholder of document.querySelectorAll('[data-live-book] [data-pending-figure]')) {
    const [k,j] = placeholder.dataset.pendingFigure.split('-').map(Number);
    const block = r.sections?.[k]?.blocks[j];
    if (block?.t==='fig' && list.rows.some(v=>figureShown(v,block) && [v.id,v.key].includes(block.visual_id)))
      placeholder.outerHTML = readerBlock(block,r,k,j);
  }
  const own = document.querySelector('[data-live-book] [data-chapter-figures]');
  if (own && !own.childElementCount) own.innerHTML = chapterFigures(r);
}
function repaintVisuals(list) {
  if (S.ws!=='learning' || !currentVisualList(list) || S.lc!==list.space) return;
  const panel = document.querySelector('[data-live-visuals]');
  if (!panel) return;
  const template = document.createElement('template');
  template.innerHTML = liveVisualsPanel(list);
  const next = template.content.firstElementChild;
  const frame = panel.querySelector('article > iframe');
  const replacement = next.querySelector('article > iframe');
  // Keep controls in place while a new sandbox renders the same preview.
  if (frame && replacement && ['liveVisual','space','version','mode'].every(
    key=>frame.dataset[key]===replacement.dataset[key]
  )) replacement.style.height = frame.style.height;
  panel.replaceWith(next);
}
function refreshVisuals(list) {
  void loadLearningVisuals(list.space,true).catch(()=>{});
  repaintVisuals(visualLists.get(list.space));
}
const sampleVisuals = PANEL_EXTRA.visuals;
PANEL_EXTRA.visuals = () => {
  if (!LIVE.on) return sampleVisuals();
  if (S.ws!=='learning') return '<div class="empty"><button class="btn sm2" data-vis-learning>在学习工作面打开图形库</button></div>';
  if (!visualSpace(S.lc)) return readerUnavailable('请先选择学习空间。');
  if (!visualLists.has(S.lc)) void loadLearningVisuals(S.lc).catch(()=>{});
  return liveVisualsPanel(visualLists.get(S.lc));
};
function visualControls(list,v) {
  const disabled = list.saving ? 'disabled' : '';
  if (v.status!=='candidate') return '';
  if (list.reject===v.id) return `<div class="fbk" style="flex-wrap:wrap">
    <input class="field" aria-label="退回原因" data-vis-reason maxlength="300" placeholder="退回原因（可留空）" value="${esc(list.reason)}" ${disabled}>
    <button class="btn primary sm2" data-vis="reject" ${disabled}>确认退回</button>
    <button class="btn sm2" data-vis="cancel" ${disabled}>取消</button></div>`;
  return `<button class="btn primary sm2" data-vis="approve" ${disabled}>批准</button>
    <button class="btn sm2" data-vis="reason" ${disabled}>退回</button>`;
}
function visualTile(list,v,skin,detail=false) {
  const candidate = v.status==='candidate';
  const count = Array.isArray(v.spec.params) ? v.spec.params.length : 0;
  const meta = candidate ? (v.executor || '图解师') : `${v.spec.steps.length} 步 · ${count} 个可调参数`;
  return `<article class="vcard${candidate?' cand':''}" data-vis-id="${esc(v.id)}" style="min-width:0;overflow-wrap:anywhere">
    ${detail?'':`<div class="dth">${visualCard(v,{compact:true,skin})}</div>`}
    <b>${esc(v.title)}</b>
    <span><span class="pill2 ${candidate?'f-open':'queue'}">${candidate?'候选 · 待你批准':visualKinds[v.kind]}</span>
    <span class="small muted">${esc(meta)}</span></span>
    ${detail?visualCard(v,{skin,sheet:candidate}):`<span class="small vdesc">${esc(v.explanation.what)}</span>`}
    <div style="display:flex;flex-wrap:wrap;gap:6px">
    ${detail?visualControls(list,v)+councilButton(`data-vis="council" ${list.saving?'disabled':''}`):`<button class="btn sm2" data-vis="preview" ${list.saving?'disabled':''}>${candidate?'预览':'播放'}</button>`}</div></article>`;
}
function liveVisualsPanel(list) {
  const dark = S.vtheme==='black', skin = dark?'chalk':'studio';
  const off = list.saving ? 'disabled' : '';
  const rows = (list.rows||[]).filter(v=>v.status!=='rejected');
  const detail = rows.find(v=>v.id===list.preview);
  const spaces = LEARN.spaces.filter(s=>readerId(s.id) && COURSES[s.id]?._real);
  const heading = `<div class="rvh" style="flex-wrap:wrap">
    ${detail?`<button class="btn sm2" data-vis="back" ${off}>${ic('left',14)}图形库</button>`:''}
    <div class="seg2">${[['white','白板'],['black','黑板']].map(([t,name])=>
      `<button aria-pressed="${S.vtheme===t}" data-vis="theme" data-t="${t}">${name}</button>`).join('')}</div>
    ${spaces.length>1?`<select class="chip laysel" aria-label="图形库学习空间" data-vis-space>
      ${spaces.map(s=>`<option value="${esc(s.id)}" ${s.id===list.space?'selected':''}>${esc(s.title)}</option>`).join('')}</select>`:''}
    <button class="btn sm2" style="margin-left:auto" data-act="vLegend">${ic('books',14)}图例规范</button>
    <button class="iconbtn sm" aria-label="刷新图形库" title="刷新图形库" data-vis="reload" ${off}>${ic('repeat',14)}</button></div>`;
  let body;
  if (list.failed) body='<div class="kempty">图形库载入失败。<button class="btn sm2" data-vis="reload">重试</button></div>';
  else if (!list.rows) body=uiState('loading','正在读取图形库…',{lines:4});
  else if (detail) body=visualTile(list,detail,skin,true);
  else {
    const subset = k=>rows.filter(v=>k==='all' || v.kind===k);
    const filtered = subset(list.filter).sort((a,b)=>Number(b.status==='candidate')-Number(a.status==='candidate'));
    body = `<div class="kfilter" style="margin:12px 0">${Object.entries({all:'全部',...visualKinds}).map(([k,label])=>
      `<button aria-pressed="${list.filter===k}" data-vis="filter" data-k="${k}">${label} ${subset(k).length}</button>`).join('')}</div>
      <div class="vgrid" style="grid-template-columns:repeat(auto-fill,minmax(min(250px,100%),1fr))">
      ${filtered.slice(0,list.limit).map(v=>visualTile(list,v,skin)).join('')}</div>
      ${filtered.length?'':uiState('empty','暂无图解',{icon:'image',hint:'在教材里点「生成图解」，审核通过后会收进这里。'})}
      ${filtered.length>list.limit?'<button class="btn sm2" data-vis="more">显示更多</button>':''}`;
  }
  return `<div class="pad vis ${dark?'dark-board':''}" data-live-visuals="${list.serial}">${heading}${body}</div>`;
}
async function decideLearningVisual(list,v,action) {
  if (list.saving || list.preview!==v.id || v.status!=='candidate' || (action==='reject' && list.reject!==v.id)) return;
  list.saving = true;
  repaintVisuals(list);
  try {
    await learningOwner(list.owner);
    if (S.ws!=='learning' || !currentVisualList(list) || S.lc!==list.space) return;
    const body = {action,version:v.version};
    if (action==='reject') body.reason = list.reason.trim();
    const saved = await API.post('/v1/learning/visuals/'+v.id+'/decide',body);
    if (!currentVisualList(list)) return;
    await learningOwner(list.owner);
    if (!currentVisualList(list)) return;
    if (!validLearningVisual(saved,list.space) || saved.id!==v.id || saved.version!==v.version+1 ||
        saved.status!==(action==='approve'?'approved':'rejected')) throw Error();
    list.rows[list.rows.indexOf(v)] = saved;
    list.reject = list.preview = list.reason = null;
    if (action==='approve') showApprovedFigures(list);
    if (S.ws==='learning' && S.lc===list.space) toast(action==='approve'?'已批准，加入图形库':'已退回图解');
  } catch (err) {
    if (!currentVisualList(list)) return;
    if (S.ws==='learning' && S.lc===list.space) toast(err.status===409?'图解已变化，请核对最新版本':
      err.status===422?'图解未通过校验，请退回修改':'未确认处理结果，请核对最新状态');
    // An interrupted POST may have committed. Never auto-replay a decision.
    if (err.status!==422) refreshVisuals(list);
  } finally {
    list.saving = false;
    repaintVisuals(list);
  }
}
function visualListFor(element) {
  const list = visualLists.get(S.lc);
  if (S.ws==='learning' && currentVisualList(list) &&
      element.closest('[data-live-visuals]')?.dataset.liveVisuals===String(list.serial)) return list;
}
document.addEventListener('change',e=>{
  const select = e.target;
  if (!select.matches('[data-vis-space]')) return;
  const old = visualListFor(select);
  if (!old || !visualSpace(select.value) || !COURSES[select.value]?._real) return;
  // Dropping this identity also fences late responses after a quick A → B → A.
  if (!old.rows || old.saving) visualLists.delete(old.space);
  S.lc = select.value;
  lrender();
});
document.addEventListener('input',e=>{
  if (!e.target.matches('[data-vis-reason]')) return;
  const list = visualListFor(e.target);
  if (list && !list.saving) list.reason = e.target.value;
});
document.addEventListener('click',e=>{
  if (LIVE.on && e.target.closest('[data-vis-learning]')) {
    S.ws='learning'; S.fs=S.maxG=S.addMenu=null;
    openPanel('visuals'); render();
    return;
  }
  const button = e.target.closest('[data-vis]');
  if (!button) return;
  const list = visualListFor(button);
  if (!list || list.saving) return;
  const {vis,k,t} = button.dataset;
  const id = button.closest('[data-vis-id]')?.dataset.visId;
  const row = list.rows?.find(v=>v.id===id);
  if (vis==='reload') return refreshVisuals(list);
  if (vis==='theme') S.vtheme = t;
  else if (vis==='filter') { list.filter = k; list.limit = 12 }
  else if (vis==='more') list.limit += 12;
  else if (vis==='back') list.preview = null;
  else if (!row || row.status==='rejected') return;
  else if (vis==='preview') list.preview = row.id;
  else if (vis==='council') return void councilWindow('learning_visual',row.id,()=>{ list.preview = null; refreshVisuals(list) });
  else if (vis==='approve' || vis==='reject') return void decideLearningVisual(list,row,vis);
  else if (vis==='reason') { list.reject = row.id; list.reason = '' }
  else if (vis==='cancel') list.reject = list.reason = null;
  else return;
  repaintVisuals(list);
  if (vis==='reason') document.querySelector('[data-vis-reason]')?.focus();
});
