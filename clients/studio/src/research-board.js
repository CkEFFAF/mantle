/* RS-8. The API resolves all project references and computes the comparisons.
 * UI code only formats the returned cells. No model requests or simulated series. */
let liveBoard = null;
const boardPalette = ['var(--s1)','var(--s2)','var(--s3)','var(--s4)'];
function liveBoardReset() { liveBoard = null }
function liveBoardBaselineId() { return liveBoard?.current?.baseline_id || liveBoard?.base || null }
function liveBoardPaint() {
  document.querySelectorAll('[data-live-board]').forEach(host => { host.outerHTML = liveBoardPanel() });
}
const boardValid = state => state === liveBoard && state.scope === liveResearchScope();
function liveResearchRuns() {
  if (!researchCurrent) return [];
  const runs = new Map();
  for (const list of researchCurrent.runs.values()) {
    if (!Array.isArray(list)) continue;
    for (const row of list) runs.set(row.experiment_id, {
      variant_id:row.variant_id,run_id:row.experiment_id,end_reason:row.end_reason,metrics:Object.create(null),step:null,
    });
  }
  for (const widget of liveBoard?.widgets || []) {
    for (const cell of widget.cells || []) {
      const row = runs.get(cell.run_id);
      if (!row || cell.source?.kind !== 'run' || !Number.isFinite(cell.value) ||
          !Number.isInteger(cell.step) || cell.eval_set !== 'val') continue;
      if (row.step === null || cell.step > row.step) {
        row.step = cell.step;
        row.metrics = Object.create(null);
      }
      if (row.step === cell.step) row.metrics[cell.metric] = cell.value;
    }
  }
  return [...runs.values()];
}
function boardSync() {
  liveBoardPaint();
  liveBaselinePaint();
  boardView?.lab.paint();
}
async function boardFetch(state,selected) {
  const serial = ++state.serial;
  state.error = ''; state.busy = true;
  if (state.current?.id !== selected) state.widgets = null;
  liveBoardPaint();
  try {
    const list = await API.get('/v1/research/boards?scope=' + encodeURIComponent(state.scope));
    if (!boardValid(state) || serial !== state.serial) return;
    if (!Array.isArray(list) || list.some(b => b.scope_id !== state.scope || !researchId(b.id))) throw new Error();
    state.boards = list;
    const board = list.find(b => b.id === selected) || list[0];
    // Old figures stay until the new ones are in, unless the board itself is another one.
    if (board?.id !== state.current?.id || board?.revision !== state.current?.revision) state.widgets = null;
    state.current = board;
    if (!board) return;
    const result = await API.post('/v1/research/boards/' + board.id + '/refresh');
    if (!boardValid(state) || serial !== state.serial) return;
    if (result.revision !== board.revision || !Array.isArray(result.widgets) ||
        result.widgets.length !== board.definition.widgets.length ||
        result.widgets.some((w,i) => board.definition.widgets[i].type === 'query'
          ? !['frame','series','results'].includes(w.kind)
          : !Array.isArray(w.cells) || w.type !== board.definition.widgets[i].type ||
            !Array.isArray(w.warnings) || w.cells.some(c => !c || typeof c.metric !== 'string'))) throw new Error();
    state.widgets = result.widgets;
    state.updated = new Date().toLocaleTimeString('zh-CN',{hour12:false});
  } catch {
    if (boardValid(state) && serial === state.serial) state.error = '看板加载失败，请刷新重试';
  } finally {
    if (boardValid(state) && serial === state.serial) { state.busy = false; boardSync() }
  }
}
async function boardOpen() {
  const scope = liveResearchScope();
  if (!scope) return;
  if (liveBoard?.scope === scope) return liveBoard.initial;
  const state = liveBoard = {scope,boards:[],serial:0};
  state.initial = Promise.all([boardFetch(state), liveBaselineLoad(scope)]).then(() => {
    if (boardValid(state)) liveBoardPaint();
  });
  return state.initial;
}
async function liveBoardSetBaseline(id) {
  const scope = liveResearchScope();
  if (!scope) return false;
  const project = researchCurrent;
  await boardOpen();
  const state = liveBoard;
  if (!state || project !== researchCurrent || !boardValid(state) || state.saving || state.busy) return false;
  const board = state.current;
  if (state.error) { toast(state.error); return false }
  if (id !== null && !liveBaselines().some(b => b.id === id && b.scope_id === scope)) return false;
  // Without a board the choice lasts until the project is left.
  if (!board) { state.base = id; boardSync(); return true }
  if (board.baseline_id === id) return true;
  state.saving = true;
  liveBoardPaint();
  try {
    const saved = await API.req('PUT','/v1/research/boards/' + board.id,{
      version:board.version, name:board.name, definition:board.definition, baseline_id:id
    });
    if (!boardValid(state)) return false;
    if (saved.scope_id !== scope || saved.id !== board.id || saved.baseline_id !== id) throw new Error();
    await boardFetch(state,board.id);
    return boardValid(state) && state.current?.id === board.id && state.current.baseline_id === id;
  } catch (error) {
    if (boardValid(state)) {
      toast(error.status === 409 ? '看板已被修改，请核对最新版本后重试' : '未能确认基线变更，正在重新读取看板');
      await boardFetch(state,board.id);
    }
    return false;
  } finally {
    if (boardValid(state)) { state.saving = false; boardSync() }
  }
}
// 对比台和看板一起加载。从实验档案、基线和队列打开时各开自己的窗口。
const openLab = options => boardViews().then(v => v.lab.open(options)).catch(() => toast('没有加载出来，请重试'));
const labRuns = () => [...researchCurrent?.runs || []].flatMap(([id,rows]) => {
  const v = researchCurrent.variants.get(id), idea = v && researchCurrent.ideas.get(v.idea_id);
  return Array.isArray(rows) && idea ? rows.map(r => ({...r,run_id:r.experiment_id,slug:v.slug,title:v.title,parent_id:v.parent_id,idea:idea.slug,side:researchSide(idea)})) : [];
}).sort((a,b) => !!a.end_reason - !!b.end_reason || String(b.updated_at || '').localeCompare(String(a.updated_at || '')));
document.addEventListener('click',event => {
  const b = event.target.closest('[data-lab-open]'), d = b?.dataset;
  if (d) void openLab({mode:d.labOpen,a:d.a,b:d.b,on:d.on?.split(','),title:d.title,at:d.at});
});
const boardNumber = v => Number.isFinite(v) ? String(Number(v.toPrecision(6))) : '—';
const boardColor = i => boardPalette[i % boardPalette.length];
function boardCurve(cells) {
  const series = cells.map(cell => (Array.isArray(cell.points) ? cell.points : [])
    .filter(p => Array.isArray(p) && p.length === 2 && p.every(Number.isFinite)));
  const actual = series.flat();
  if (!actual.length) return '<p class="small muted">暂无指标序列</p>';
  const x = actual.map(p => p[0]), y = actual.map(p => p[1]);
  for (const cell of cells) if (cell.source?.kind === 'baseline' && Number.isFinite(cell.value)) y.push(cell.value);
  const left = Math.min(...x), right = Math.max(...x), low = Math.min(...y), high = Math.max(...y);
  const pos = (v,min,max) => max === min ? .5 : (v-min)/(max-min);
  const px = v => (62+pos(v,left,right)*411).toFixed(2), py = v => (148-pos(v,low,high)*128).toFixed(2);
  const lines = series.map((points,i) => {
    const color = boardColor(i), cell = cells[i];
    if (!points.length && cell.source?.kind === 'baseline' && Number.isFinite(cell.value))
      return `<path d="M62 ${py(cell.value)} H473" stroke="${color}" stroke-dasharray="5 4"/>`;
    return `<polyline fill="none" stroke="${color}" stroke-width="2" points="${points.map(([n,v])=>px(n)+','+py(v)).join(' ')}"/>` +
      points.map(([n,v])=>`<circle cx="${px(n)}" cy="${py(v)}" r="${points.length === 1 ? 3 : 1.4}" fill="${color}"><title>${n} · ${boardNumber(v)}</title></circle>`).join('');
  }).join('');
  return `<svg viewBox="0 0 490 178" role="img" aria-label="训练步数与指标值"><path stroke="var(--line)" fill="none" d="M62 20V148H473"/>
    <g fill="var(--muted)" font-size="11"><text x="55" y="23" text-anchor="end">${boardNumber(high)}</text>
    <text x="55" y="151" text-anchor="end">${boardNumber(low)}</text><text x="62" y="168">${left}</text><text x="473" y="168" text-anchor="end">${right}</text></g>${lines}</svg>`;
}
// The cards, their menu and the editor arrive with the first board on screen.
let boardView = null, boardLoading = null, boardFailed = false;
const boardViews = () => boardLoading ??= Promise.all([import('/studio/board-view.js?v=__BOARD_TAG__'),import('/studio/desk-windows.js?v=__WINDOWS_TAG__'),
  // The editor measures itself, so its style has to be there first.
  new Promise((done,fail) => document.head.append(Object.assign(document.createElement('link'),{rel:'stylesheet',href:'/studio/board.css?v=__BOARD_CSS__',onload:done,onerror:fail})))]).then(([m,w]) => {
  boardFailed = false;
  return boardView = m.mountBoards({S,API,esc,ic,uiState,toast,number:boardNumber,metricName,metricFamily,runs:labRuns,loadRuns:researchLoadRuns,variants:() => researchCurrent?.variants,place:snap => researchPlace(snap),job:id => LIVE.jobs?.ofRun(id),movable:w.movable,state:() => liveBoard,scope:liveResearchScope,uid:() => LIVE.uid,
    project:() => researchCurrent,family:researchFamily,variant:() => researchCurrent?.variant,side:id => { const i = researchCurrent?.ideas.get(id); return !!i && researchSide(i) },openVariant:liveResearchOpenVariant,setBaseline:liveBoardSetBaseline,ranked:() => { if (!document.querySelector('[data-live-baseline] :is(input:not([type=checkbox]),select,textarea):focus')) liveBaselinePaint() },scopeTitle:() => researchProjects.get(liveResearchScope()),repaint:liveBoardPaint,reload:boardFetch,baselines:liveBaselines,baselineId:liveBoardBaselineId,register:liveRegisterRun,
    manage:() => { openPanel('base'); renderMain() },
    eligible:() => new Map(liveResearchRuns().map(r => [r.run_id,liveResearchVariant(r.variant_id)]).filter(([,v]) => v).map(([id,v]) => [id,v.idea+' / '+v.slug]))});
}).catch(error => { boardLoading = null; boardFailed = true; throw error });
function liveBoardPanel() {
  const state = liveBoard, current = state?.current, lock = state?.saving || state?.busy;
  const shell = content => `<div class="pad" data-live-board>${content}</div>`;
  const make = icon => `<button class="btn ${icon} sm2" data-board-new>${ic('plus',14)}新建看板</button>`;
  const bot = kind => `<button type="button" class="btn ${kind} sm2" data-hand="board:new">${ic('chat',14)}叫 Bot 做</button>`;
  if (current || state && !state.busy && !state.error && boardView && boardView.at() !== 'board' && (boardView.at() !== 'sum' || labRuns().length)) {
    if (boardView) return shell(boardView.panel(state,lock));
    if (!boardFailed) void boardViews().then(liveBoardPaint,liveBoardPaint);
    return shell(boardFailed ? uiState('error','看板没有加载出来',{action:'<button class="btn sm2" data-board-refresh>重试</button>'}) : uiState('loading','正在读取看板…',{lines:4}));
  }
  return shell(!liveResearchScope() ? uiState('pick','请选择科研项目',{icon:'flask'}) :
    !state || state.busy && !state.widgets ? uiState('loading','正在读取看板…',{lines:4}) :
    state.error ? uiState('error',state.error,{action:'<button class="btn sm2" data-board-refresh>重试</button>'}) :
    (boardView ? `<div class="bdtabs">${boardView.tabs()}</div>` : '') + uiState('empty','这个项目还没有看板',{icon:'chart',hint:'把对比表、训练曲线和指标卡放在一起，数据随实验自动更新。说一句想看什么，Bot 就能搭好。',action:`<span class="wrap">${bot('primary')}${make('')}<button type="button" class="btn sm2" data-lab-open="all">${ic('chart',14)}看全部指标</button></span>`}) + '<div data-asks-of="board:new"></div>');
}
function liveBoardBind() {
  if (document.querySelector('[data-live-board]') && !liveBoard) void boardOpen();
}
function boardReload(id) {
  const state = liveBoard;
  if (!state || state.saving || state.busy) return;
  void boardFetch(state,id || state.current?.id);
  void liveBaselineLoad(state.scope,true).then(() => { if (boardValid(state)) liveBoardPaint() });
}
document.addEventListener('click',event => {
  if (event.target.closest('[data-board-refresh]')) { boardFailed = false; boardReload() }
  const edit = event.target.closest('[data-board-new],[data-board-edit]');
  if (edit && liveBoard) void boardViews().then(v => v.edit(edit.hasAttribute('data-board-edit') ? liveBoard?.current : null)).catch(() => toast('没有加载出来，请重试'));
});
document.addEventListener('change',event => {
  if (event.target.matches('[data-board-select]')) boardReload(event.target.value);
  if (event.target.matches('[data-board-base]')) void liveBoardSetBaseline(event.target.value || null);
});
setInterval(() => {
  if (S.autoRef && document.visibilityState === 'visible' && document.querySelector('[data-live-board]')) boardReload();
},300000);
let levelView;
SEC.level=()=>{
  if (LIVE.on) (levelView ??= import('/studio/research-level.js?v=__LEVEL_TAG__').then(m => m.mountLevel({API,esc,toast,stepUp})))
    .then(v => v.open()).catch(() => { levelView = null; toast('没有加载出来，请重试') });
  return '<div data-level-page></div>';
};
SEC.rank=()=>{
  if (LIVE.on) boardViews().then(v => v.lab.rankPage()).catch(() => toast('没有加载出来，请重试'));
  return '<div data-rank-page></div>';
};
