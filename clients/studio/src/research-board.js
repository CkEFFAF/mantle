/* RS-8. The API resolves all project references and computes the comparisons.
 * UI code only formats the returned cells. No model requests or simulated series. */
let liveBoard = null;
const boardPalette = ['var(--accent)','var(--teal)','var(--amber)','var(--muted)'];
const boardWarnings = {
  missing_value:'部分指标没有数据', mixed_eval_sets:'包含不同评测集', different_steps:'对比轮次不同',
  different_checkpoint_rules:'检查点规则不同', unfinished_run:'包含尚未完成的运行',
  reported_with_unfinished:'论文报告值与未完成的运行同时展示', missing_baseline:'未选择对比基线',
};
function liveBoardReset() { liveBoard = null }
function liveBoardBaselineId() { return liveBoard?.current?.baseline_id || null }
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
    for (const cell of widget.cells) {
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
  if (!board || state.error) { toast(state.error || '项目还没有看板'); return false }
  if (id !== null && !liveBaselines().some(b => b.id === id && b.scope_id === scope)) return false;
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
const boardNumber = v => Number.isFinite(v) ? String(Number(v.toPrecision(6))) : '—';
const boardColor = i => boardPalette[i % boardPalette.length];
function boardLabel(config,cell) {
  const ref = (config.rows || config.runs || [config.run])[cell.row];
  return ref?.variant || ref?.baseline || ref?.run?.slice(0,8) || cell.citation?.split('@')[0] || '基线';
}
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
function boardWidget(widget,config) {
  const cells = widget.cells, kind = widget.type;
  const warnings = widget.warnings.map(k => boardWarnings[k]).filter(Boolean).join(' · ');
  const warn = warnings ? `<p class="bwarn">${esc(warnings)}</p>` : '';
  const caption = `<div class="small muted" style="overflow-wrap:anywhere">数据源 · ${esc([...new Set(cells.map(c=>c.citation).filter(Boolean))].join('、') || '暂无记录')}</div>`;
  if (kind === 'tile') {
    const c = cells[0], d = widget.delta;
    if (!c) return '';
    return `<div class="tile"><div class="small muted">${esc(c.metric)} · ${esc(boardLabel(config,c))}</div>
      <span class="v num">${boardNumber(c.value)}</span>${Number.isFinite(d)?`<span class="delta" style="color:${d < 0?'var(--warn)':'var(--teal)'}">${d>0?'+':''}${boardNumber(d)}</span>`:''}${warn}${caption}</div>`;
  }
  let content = '';
  if (kind === 'line') {
    content = `<b>${esc(config.metric)}</b> <span class="legend">${cells.map((c,i)=>`<span><i style="background:${boardColor(i)}"></i>${esc(boardLabel(config,c))}</span>`).join('')}</span>${boardCurve(cells)}`;
  } else if (kind === 'bars') {
    const max = Math.max(...cells.map(c => Number.isFinite(c.value) ? Math.abs(c.value) : 0)) || 1;
    content = `<b>${esc(config.metric_prefix)}</b>` + config.keys.map((k,j) => {
      const values = cells.filter(c => c.col === j);
      return `<div class="hbar" style="grid-template-columns:minmax(45px,1fr) 3fr auto"><span>${esc(k)}</span><span>${values.map((c,i) =>
        `<span class="b" title="${esc(boardLabel(config,c))} · ${boardNumber(c.value)}" style="margin:3px 0;background:${boardColor(i)};width:${Number.isFinite(c.value)?Math.abs(c.value)/max*100:0}%"></span>`).join('')}</span>
        <span class="num">${values.map(c=>boardNumber(c.value)).join(' / ')}</span></div>`;
    }).join('');
  } else if (kind === 'table') {
    content = `<div style="overflow:auto"><table class="ptab"><thead><tr><th>来源</th>${config.metrics.map(m=>`<th>${esc(m)}</th>`).join('')}</tr></thead><tbody>` +
      config.rows.map((_,i) => {
        const row = cells.filter(c => c.row === i);
        return row.length ? `<tr><th>${esc(boardLabel(config,row[0]))}</th>${row.map(c=>`<td class="num">${boardNumber(c.value)}</td>`).join('')}</tr>` : '';
      }).join('') + '</tbody></table></div>';
  }
  return `<div class="chart">${content}${warn}${caption}</div>`;
}
function liveBoardPanel() {
  const state = liveBoard, current = state?.current, lock = state?.saving || state?.busy;
  const refresh = `<button class="btn sm2" data-board-refresh ${lock?'disabled':''}>${ic('refresh',14)}刷新</button>`;
  const shell = content => `<div class="pad" data-live-board>${content}</div>`;
  if (!current) {
    const make = liveResearchScope() && state && !state.busy ? `<button class="btn sm2" data-board-new>${ic('plus',14)}新建看板</button>` : '';
    const view = !liveResearchScope() ? uiState('pick','请选择科研项目',{icon:'flask'}) :
      !state || state.busy && !state.widgets ? uiState('loading','正在读取看板…',{lines:4}) :
      state.error ? uiState('error',state.error) :
      uiState('empty','这个项目还没有看板',{icon:'chart',hint:'看板把运行曲线、基线对比和指标卡放在一起。点右上角「新建看板」从模板开始。'});
    return shell(`<div class="btool"><b>实验看板</b>${refresh}${make}</div>${view}`);
  }
  const baselines = liveBaselines();
  const selected = liveBoardBaselineId();
  const boardPicker = state.boards.map(b => `<option value="${b.id}" ${b.id===current.id?'selected':''}>${esc(b.name)}</option>`).join('');
  const choices = baselines.map(b => `<option value="${esc(b.id)}" ${b.id===selected?'selected':''}>${esc(b.code)} · ${esc(b.method)}</option>`).join('');
  const widgets = state.widgets || [];
  const eligible = new Map(liveResearchRuns().map(row => [row.run_id,row]));
  const shortcuts = new Map();
  for (const widget of widgets) {
    for (const cell of widget.cells || []) {
      const run = eligible.get(cell.run_id), v = run && liveResearchVariant(run.variant_id);
      if (!v || cell.source?.kind !== 'run' || !Number.isFinite(cell.value) ||
          !Number.isSafeInteger(cell.step) || cell.step !== run.step) continue;
      shortcuts.set(run.run_id, `<button class="btn sm2" data-board-register="${run.run_id}" data-step="${cell.step}">
        ${ic('plus',14)}登记 ${esc(v.idea)} / ${esc(v.slug)} 第 ${cell.step} 步为基线</button>`);
    }
  }
  const tiles = [], charts = [];
  widgets.forEach((w,i) => {
    const def = current.definition.widgets[i];
    if (def.type === 'query') (w.view === 'tile' ? tiles : charts).push(queryWidget(w,def));
    else (w.type === 'tile' ? tiles : charts).push(boardWidget(w,def));
  });
  return shell(`<div class="btool"><label class="small muted" for="liveBoardSel">看板</label>
    <select id="liveBoardSel" class="chip laysel" data-board-select ${lock?'disabled':''}>${boardPicker}</select>
    <span class="small muted">${current.designed_by?.kind === 'bot'?'Bot 设计 · ':''}定义 v${esc(current.revision)}</span>
    <span class="small muted num" style="margin-left:auto">${state.updated?'更新于 '+esc(state.updated):''}</span>${refresh}
    <button class="btn sm2" data-board-edit ${lock?'disabled':''}>${ic('pen',14)}编辑</button>
    <button class="btn sm2" data-board-new ${lock?'disabled':''}>${ic('plus',14)}新建</button></div>
    <p class="small muted" style="margin:6px 0 12px">刷新按定义读取运行数据，不调用模型。${S.autoRef?'每 5 分钟自动刷新。':''}
    <button class="link" data-act="autoRef">${S.autoRef?'关闭':'开启'}自动刷新</button></p>
    <div class="bsel"><span class="small muted">${ic('flag',14)} 对比基线</span>
    <select aria-label="选择对比基线" data-board-base ${lock || state.error || !choices?'disabled':''}>
      <option value="">${selected && !baselines.some(b=>b.id===selected)?'当前基线不可用':'不使用基线'}</option>${choices}</select>
    <button class="btn sm2" data-board-manage>基线登记</button>${[...shortcuts.values()].join('')}</div>
    ${state.error?`<p role="alert">${esc(state.error)}</p>`:state.busy && !state.widgets?'<p role="status">正在读取指标…</p>':''}
    ${tiles.length?`<div class="tiles">${tiles.join('')}</div>`:''}${charts.join('')}`);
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
  if (event.target.closest('[data-board-refresh]')) boardReload();
  const reg = event.target.closest('[data-board-register]');
  if (reg) liveRegisterRun(reg.dataset.boardRegister,Number(reg.dataset.step));
  if (event.target.closest('[data-board-manage]')) { openPanel('base'); renderMain() }
});
document.addEventListener('change',event => {
  if (event.target.matches('[data-board-select]')) boardReload(event.target.value);
  if (event.target.matches('[data-board-base]')) void liveBoardSetBaseline(event.target.value || null);
});
setInterval(() => {
  if (S.autoRef && document.visibilityState === 'visible' && document.querySelector('[data-live-board]')) boardReload();
},300000);
