/* m32 §4.20 composable board queries: render any query result, and compose boards from
 * rows → metrics / results → point → transforms → view. The server computes everything;
 * this file only formats returned frames and edits definitions. Domain-agnostic. */
const qViews = [['table','表格'],['line','曲线'],['bar','柱状'],['scatter','散点'],['heatmap','热力图'],['tile','指标卡']];
const qModes = [['last','最后'],['best','某指标最优处'],['at','某轴的某个值'],['series','整条序列']];
const qGradeArrow = c => !c || c === 'flat' ? '→' : (c.startsWith('up') ? '↑' : '↓').repeat(Math.min(+c.slice(-1),3));

function qTable(r) {
  const cols = r.columns || [];
  const extra = new Set();
  for (const row of r.rows) for (const k of Object.keys(row.values || {})) if (!cols.includes(k)) extra.add(k);
  const all = [...cols, ...[...extra].filter(k => !k.endsWith(':level'))];
  const head = all.map(k => `<th>${esc(k.replace(/:(mean|std|n|min|max|delta|ratio)$/,' · $1'))}</th>`).join('');
  const body = r.rows.map(row => `<tr><th>${esc(row.label)}${row.runs > 1 ? ` <span class="small muted">n=${row.runs}</span>` : ''}</th>${all.map(k => {
    const v = row.values?.[k], g = row.grades?.[k];
    return `<td class="num">${boardNumber(v)}${g ? ` <span class="gd ${esc(g.code)}" title="${esc(g.label)}"><i>${qGradeArrow(g.code)}</i>${esc(g.label)}</span>` : ''}</td>`;
  }).join('')}</tr>`).join('');
  return `<div style="overflow:auto"><table class="ptab"><thead><tr><th>行</th>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}
function qPlot(series, opts = {}) {
  const pts = series.flatMap(s => s.points.filter(p => p.every(Number.isFinite)));
  if (!pts.length) return '<p class="small muted">暂无数据</p>';
  const logY = !!opts.log_y && pts.every(p => p[1] > 0), ty = v => logY ? Math.log10(v) : v;
  const xs = pts.map(p => p[0]), ys = pts.map(p => ty(p[1]));
  const [l, r, lo, hi] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const pos = (v, a, b) => b === a ? .5 : (v - a) / (b - a);
  const px = v => (62 + pos(v, l, r) * 411).toFixed(1), py = v => (148 - pos(ty(v), lo, hi) * 128).toFixed(1);
  const smooth = Math.min(Math.max(Number(opts.smooth) || 0, 0), .99);
  const lines = series.map((s, i) => {
    let ema = null;
    const ps = s.points.filter(p => p.every(Number.isFinite)).map(([x, y]) => [x, ema = ema === null || !smooth ? y : ema * smooth + y * (1 - smooth)]);
    const color = boardColor(i);
    return opts.scatter ? ps.map(([x, y]) => `<circle cx="${px(x)}" cy="${py(y)}" r="3" fill="${color}"><title>${esc(s.label)} · ${boardNumber(x)}, ${boardNumber(y)}</title></circle>`).join('')
      : `<polyline fill="none" stroke="${color}" stroke-width="1.8" points="${ps.map(([x, y]) => px(x) + ',' + py(y)).join(' ')}"><title>${esc(s.label)}</title></polyline>`;
  }).join('');
  const legend = series.map((s, i) => `<span><i style="background:${boardColor(i)}"></i>${esc(s.label)}</span>`).join('');
  const fmt = v => boardNumber(logY ? 10 ** v : v);
  return `<span class="legend">${legend}</span><svg viewBox="0 0 490 178" role="img" aria-label="${esc(opts.x || '')}"><path stroke="var(--line)" fill="none" d="M62 20V148H473"/>
    <g fill="var(--muted)" font-size="11"><text x="55" y="23" text-anchor="end">${fmt(hi)}</text><text x="55" y="151" text-anchor="end">${fmt(lo)}</text>
    <text x="62" y="168">${boardNumber(l)}</text><text x="473" y="168" text-anchor="end">${boardNumber(r)}</text><text x="268" y="176" text-anchor="middle">${esc(opts.x || '')}</text></g>${lines}</svg>`;
}
function qHeat(item) {
  const p = item.payload, v = p.values;
  if (!Array.isArray(v)) return '';
  const rows = Array.isArray(v[0]) ? v : [v];
  const flat = rows.flat().filter(Number.isFinite), lo = Math.min(0, ...flat), hi = Math.max(...flat, 0);
  const lab = (a, i) => p.axes?.[a]?.labels?.[i] ?? i;
  const color = x => {
    if (!Number.isFinite(x)) return 'transparent';
    const t = x >= 0 ? (hi ? x / hi : 0) : (lo ? x / lo : 0);
    return `color-mix(in srgb, ${x >= 0 ? 'var(--accent)' : 'var(--rose)'} ${Math.round(t * 85)}%, transparent)`;
  };
  const head = Array.isArray(v[0]) ? `<tr><th></th>${rows[0].map((_, j) => `<th class="small">${esc(lab(1, j))}</th>`).join('')}</tr>` : '';
  const body = rows.map((row, i) => `<tr><th class="small">${Array.isArray(v[0]) ? esc(lab(0, i)) : ''}</th>${row.map((x, j) =>
    `<td class="num small" style="background:${color(x)}" title="${esc(lab(0, i))} → ${esc(lab(1, j))}: ${boardNumber(x)}">${boardNumber(x)}</td>`).join('')}</tr>`).join('');
  const top = (item.top || []).map(c => `<li>${esc(c.labels.join(' → '))} · ${boardNumber(c.value)}</li>`).join('');
  return `<div style="overflow:auto"><table class="ptab heat">${head}${body}</table></div>${top ? `<ol class="small">${top}</ol>` : ''}`;
}
function qBars(r) {
  const key = (r.columns || [])[0];
  const max = Math.max(...r.rows.map(x => Math.abs(x.values?.[key] ?? 0))) || 1;
  return (r.columns || []).slice(0, 12).map(k => `<div class="small muted" style="margin-top:6px">${esc(k)}</div>` + r.rows.map((row, i) => {
    const v = row.values?.[k];
    return `<div class="hbar" style="grid-template-columns:minmax(60px,1fr) 3fr auto"><span>${esc(row.label)}</span><span><span class="b" style="background:${boardColor(i)};width:${Number.isFinite(v) ? Math.abs(v) / max * 100 : 0}%"></span></span><span class="num">${boardNumber(v)}</span></div>`;
  }).join('')).join('');
}
function queryWidget(r, def = {}) {
  const title = `<b>${esc(r.title || def.title || (def.metrics || []).join('、') || def.result || '查询')}</b>`;
  let body = '';
  if (r.kind === 'series') {
    body = qPlot(r.series.map(s => ({label: `${s.label} · ${s.metric}`, points: s.points})), {...r.encode, x: r.axis});
  } else if (r.kind === 'results') {
    body = r.items.map(it => `<div class="small muted">${esc(it.label)} ${esc(Object.entries(it.at || {}).map(([k, v]) => k + '=' + v).join(' '))}</div>` +
      (it.kind === 'array' ? qHeat(it) : qTable({columns: it.payload.columns, rows: it.payload.rows.slice(0, 200).map((row, i) => ({label: String(i + 1), values: Object.fromEntries(it.payload.columns.map((c, j) => [c, row[j]]))}))}))).join('') || '<p class="small muted">暂无结构化结果</p>';
  } else if (r.view === 'tile') {
    const row = r.rows[0], k = r.columns[0];
    return `<div class="tile"><div class="small muted">${esc(k)} · ${esc(row?.label || '')}</div><span class="v num">${boardNumber(row?.values?.[k])}</span></div>`;
  } else if (r.view === 'bar') {
    body = qBars(r);
  } else if (r.view === 'scatter' && r.columns.length >= 2) {
    const [a, b] = r.columns;
    body = qPlot(r.rows.map(row => ({label: row.label, points: [[row.values[a], row.values[b]]]})), {scatter: true, x: `${a} → ${b}`});
  } else if (r.view === 'heatmap') {
    body = qHeat({payload: {axes: [{labels: r.rows.map(x => x.label)}, {labels: r.columns}], values: r.rows.map(row => r.columns.map(k => row.values[k] ?? null))}});
  } else {
    body = qTable(r);
  }
  return `<div class="chart">${title}${body}</div>`;
}

/* ---------- editor ---------- */
const boardEdit = {catalog: null};
function qTemplates(idea) {
  const metrics = (boardEdit.catalog?.metrics || []).map(m => m.key);
  const axis = (boardEdit.catalog?.axes || []).find(a => a !== 'step') || 'step';
  const pick = n => metrics.filter(k => !k.startsWith('train')).slice(0, n);
  const result = boardEdit.catalog?.results?.[0]?.key;
  return [
    ['变体对比表', {title: '变体对比', view: 'table', select: {idea}, metrics: pick(6), point: {mode: 'last'}, transforms: [{op: 'delta', ref: 'parent'}]}],
    ['训练曲线', {title: '训练过程', view: 'line', select: {idea}, metrics: metrics.filter(k => /loss/i.test(k)).slice(0, 2).concat(pick(1)).slice(0, 3), point: {mode: 'series', axis}, encode: {smooth: .6}}],
    ['多次运行汇总', {title: '多次运行', view: 'table', select: {idea, runs: 'all'}, metrics: pick(4), point: {mode: 'last'}, transforms: [{op: 'aggregate'}, {op: 'sort', by: pick(1)[0]}]}],
    ...(result ? [['结构化结果', {title: result, view: 'heatmap', select: {idea}, result, point: {mode: 'last'}, transforms: [{op: 'normalize', axis: 'row'}, {op: 'top_cells', n: 5}]}]] : []),
  ];
}
function qEditor(q, i) {
  const st = researchCurrent, cat = boardEdit.catalog || {metrics: [], axes: ['step'], results: []};
  const ideas = st ? [...st.ideas.values()] : [];
  const variants = st ? [...st.variants.values()] : [];
  const sel = q.select || {};
  const chosen = new Set((sel.rows || []).map(r => r.variant));
  const opt = (v, cur, label = v) => `<option value="${esc(v)}" ${v === cur ? 'selected' : ''}>${esc(label)}</option>`;
  const metricSet = new Set(q.metrics || []);
  const t = name => (q.transforms || []).find(x => x.op === name);
  const p = q.point || {mode: 'last'};
  return `<fieldset class="qedit" data-q="${i}"><legend><input class="field" data-f="title" value="${esc(q.title || '')}" placeholder="部件标题"></legend>
    <div class="wrap"><label>视图<select class="field" data-f="view">${qViews.map(([v, l]) => opt(v, q.view || 'table', l)).join('')}</select></label>
      <label>想法（全部变体）<select class="field" data-f="idea"><option value="">—</option>${ideas.map(x => opt(x.slug, sel.idea)).join('')}</select></label>
      <label>运行<select class="field" data-f="runs">${opt('latest', sel.runs || 'latest', '每个变体最新')}${opt('all', sel.runs, '全部运行')}</select></label></div>
    <details><summary class="small">指定变体（${chosen.size}）</summary><div class="qchips">${variants.map(v => {
      const ref = st.ideas.get(v.idea_id).slug + '/' + v.slug;
      return `<label class="small"><input type="checkbox" data-f="row" value="${esc(ref)}" ${chosen.has(ref) ? 'checked' : ''}>${esc(ref)}</label>`;
    }).join('')}</div></details>
    <div class="wrap"><label>数据<select class="field" data-f="source">${opt('metrics', q.result ? 'result' : 'metrics', '标量指标')}${opt('result', q.result ? 'result' : '', '结构化结果')}</select></label>
      ${q.result !== undefined && q.result !== null ? `<label>结果键<select class="field" data-f="result">${cat.results.map(r => opt(r.key, q.result, `${r.key}（${r.kind === 'array' ? (r.axes || []).map(a => a.size ?? '?').join('×') : '表格'}）`)).join('')}</select></label>` : ''}</div>
    ${q.result ? '' : `<details ${metricSet.size ? '' : 'open'}><summary class="small">指标（${metricSet.size}）</summary>
      <input class="field" data-f="msearch" placeholder="搜索，或输入通配如 val/*/R@*，回车添加">
      <div class="qchips" data-mlist>${cat.metrics.map(m => `<label class="small" data-key="${esc(m.key)}"><input type="checkbox" data-f="metric" value="${esc(m.key)}" ${metricSet.has(m.key) ? 'checked' : ''}>${esc(m.key)} <span class="muted">${m.runs}</span></label>`).join('')}
      ${[...metricSet].filter(k => !cat.metrics.some(m => m.key === k)).map(k => `<label class="small"><input type="checkbox" data-f="metric" value="${esc(k)}" checked>${esc(k)}</label>`).join('')}</div></details>`}
    <div class="wrap"><label>取点<select class="field" data-f="mode">${qModes.map(([v, l]) => opt(v, p.mode, l)).join('')}</select></label>
      ${p.mode === 'at' || p.mode === 'series' ? `<label>轴<select class="field" data-f="axis">${cat.axes.map(a => opt(a, p.axis || 'step')).join('')}</select></label>` : ''}
      ${p.mode === 'at' ? `<label>值<input class="field" type="number" data-f="value" value="${p.value ?? ''}" style="width:90px"></label>` : ''}
      ${p.mode === 'best' ? `<label>按<select class="field" data-f="by">${cat.metrics.map(m => opt(m.key, p.by)).join('')}</select></label><label>方向<select class="field" data-f="goal">${opt('max', p.goal || 'max', '越大越好')}${opt('min', p.goal, '越小越好')}</select></label>` : ''}</div>
    <div class="wrap small">
      <label><input type="checkbox" data-t="aggregate" ${t('aggregate') ? 'checked' : ''}>同变体聚合（均值±标准差）</label>
      <label><input type="checkbox" data-t="delta" ${t('delta') ? 'checked' : ''}>对比<select data-f="ref">${opt('parent', t('delta')?.ref ?? 'parent', '父变体')}${opt('first', t('delta')?.ref, '第一行')}</select></label>
      <label><input type="checkbox" data-t="sort" ${t('sort') ? 'checked' : ''}>排序</label>
      <label><input type="checkbox" data-t="top" ${t('top') ? 'checked' : ''}>前<input type="number" data-f="topn" value="${t('top')?.n ?? 10}" style="width:52px"></label>
      <label><input type="checkbox" data-t="normalize" ${t('normalize') ? 'checked' : ''}>归一<select data-f="naxis">${opt('row', t('normalize')?.axis ?? 'row', '按行')}${opt('column', t('normalize')?.axis, '按列')}${opt('all', t('normalize')?.axis, '全局')}</select></label>
      <label><input type="checkbox" data-t="diff" ${t('diff') ? 'checked' : ''}>相对第一行求差</label>
      <label><input type="checkbox" data-t="top_cells" ${t('top_cells') ? 'checked' : ''}>最大格</label>
      ${q.view === 'line' ? `<label>平滑<input type="number" step="0.1" min="0" max="0.99" data-f="smooth" value="${q.encode?.smooth ?? 0}" style="width:58px"></label><label><input type="checkbox" data-f="logy" ${q.encode?.log_y ? 'checked' : ''}>对数纵轴</label>` : ''}</div>
    <div class="wrap"><button type="button" class="btn sm2" data-qpreview>预览</button><button type="button" class="btn sm2" data-qup>上移</button><button type="button" class="btn sm2" data-qdel>删除</button></div>
    <div data-qout></div></fieldset>`;
}
function qRead(el, old) {
  const f = n => el.querySelector(`[data-f="${n}"]`), on = n => el.querySelector(`[data-t="${n}"]`)?.checked;
  const q = {type: 'query', title: f('title').value.trim() || undefined, view: f('view').value, select: {}};
  const rows = [...el.querySelectorAll('[data-f="row"]:checked')].map(x => ({variant: x.value}));
  if (rows.length) q.select.rows = rows;
  if (f('idea').value) q.select.idea = f('idea').value;
  if (f('runs').value === 'all') q.select.runs = 'all';
  if (f('source').value === 'result') q.result = f('result')?.value || boardEdit.catalog?.results?.[0]?.key || old.result || '';
  else q.metrics = [...el.querySelectorAll('[data-f="metric"]:checked')].map(x => x.value);
  const mode = f('mode').value, point = {mode};
  if (f('axis')) point.axis = f('axis').value;
  if (f('value') && f('value').value !== '') point.value = Number(f('value').value);
  if (f('by')) { point.by = f('by').value; point.goal = f('goal').value }
  q.point = point;
  const tr = [];
  if (on('aggregate')) tr.push({op: 'aggregate'});
  if (on('delta')) tr.push({op: 'delta', ref: f('ref').value});
  if (on('sort')) tr.push({op: 'sort', by: q.metrics?.[0]});
  if (on('top')) tr.push({op: 'top', n: Math.max(1, Math.min(200, Number(f('topn').value) || 10))});
  if (on('normalize')) tr.push({op: 'normalize', axis: f('naxis').value});
  if (on('diff')) tr.push({op: 'diff', ref: 0});
  if (on('top_cells')) tr.push({op: 'top_cells', n: 5});
  if (tr.length) q.transforms = tr;
  if (f('smooth') || f('logy')) q.encode = {smooth: Number(f('smooth')?.value) || 0, log_y: !!f('logy')?.checked};
  return JSON.parse(JSON.stringify(q));
}
async function boardEditor(board) {
  const state = liveBoard, scope = liveResearchScope();
  if (!state || !scope) return;
  try { boardEdit.catalog = await API.get('/v1/research/board-catalog?scope=' + encodeURIComponent(scope)) }
  catch { boardEdit.catalog = {metrics: [], axes: ['step'], results: []} }
  const widgets = JSON.parse(JSON.stringify(board?.definition?.widgets || []));
  const idea = researchCurrent?.ideas.get(researchCurrent.selected)?.slug || [...(researchCurrent?.ideas.values() || [])][0]?.slug;
  const d = codeViewer(board ? '编辑看板 · ' + board.name : '新建看板', `<div class="pad">
    <div class="wrap"><label style="flex:1">名称<input class="field" data-bname value="${esc(board?.name || '')}" maxlength="120" style="width:100%"></label></div>
    <div class="wrap small"><span class="muted">从模板添加：</span>${qTemplates(idea).map(([l], i) => `<button type="button" class="btn sm2" data-qtpl="${i}">${esc(l)}</button>`).join('')}
      <button type="button" class="btn sm2" data-qadd>${ic('plus', 14)}空白部件</button></div>
    <div data-qlist></div>
    <div class="wrap"><button type="button" class="btn primary sm2" data-bsave>保存看板</button><span class="small muted" role="status" data-bstatus></span></div></div>`);
  d.querySelector('[data-codeov-copy]').remove();
  const list = d.querySelector('[data-qlist]'), status = d.querySelector('[data-bstatus]');
  const sync = () => list.querySelectorAll('fieldset.qedit').forEach(el => { widgets[+el.dataset.q] = qRead(el, widgets[+el.dataset.q]) });
  const paint = () => {
    list.innerHTML = widgets.map((w, i) => w.type === 'query' ? qEditor(w, i)
      : `<fieldset class="qedit" data-legacy="${i}"><legend>原有部件 · ${esc(w.type)}</legend><p class="small muted">保留不变。</p><button type="button" class="btn sm2" data-qdel>删除</button></fieldset>`).join('')
      || '<p class="small muted">还没有部件，从模板或空白开始。</p>';
  };
  paint();
  d.addEventListener('change', e => { if (e.target.closest('fieldset.qedit[data-q]')) { sync(); paint() } });
  d.addEventListener('keydown', e => {
    if (e.key === 'Enter' && e.target.matches('[data-f="msearch"]')) {
      e.preventDefault();
      const v = e.target.value.trim(), i = +e.target.closest('[data-q]').dataset.q;
      if (v) { sync(); widgets[i].metrics = [...new Set([...(widgets[i].metrics || []), v])]; paint() }
    }
  });
  d.addEventListener('input', e => {
    if (!e.target.matches('[data-f="msearch"]')) return;
    const term = e.target.value.toLowerCase();
    e.target.closest('details').querySelectorAll('[data-mlist] [data-key]').forEach(x => { x.style.display = x.dataset.key.toLowerCase().includes(term) ? '' : 'none' });
  });
  d.addEventListener('click', async e => {
    const b = e.target.closest('button');
    if (!b) return;
    const box = b.closest('fieldset'), i = box ? +(box.dataset.q ?? box.dataset.legacy) : -1;
    if (b.dataset.qtpl !== undefined) { sync(); widgets.push({type: 'query', ...qTemplates(idea)[+b.dataset.qtpl][1]}); paint() }
    else if (b.hasAttribute('data-qadd')) { sync(); widgets.push({type: 'query', view: 'table', select: {idea}, metrics: [], point: {mode: 'last'}}); paint() }
    else if (b.hasAttribute('data-qdel')) { sync(); widgets.splice(i, 1); paint() }
    else if (b.hasAttribute('data-qup') && i > 0) { sync(); [widgets[i - 1], widgets[i]] = [widgets[i], widgets[i - 1]]; paint() }
    else if (b.hasAttribute('data-qpreview')) {
      sync();
      const out = box.querySelector('[data-qout]');
      out.textContent = '正在计算…';
      try {
        const r = await API.post('/v1/research/board-query', {scope, query: widgets[i]});
        out.innerHTML = queryWidget(r, widgets[i]);
      } catch (err) { out.textContent = err.status === 422 ? '查询不完整：至少选择行和指标（或结果）。' : '预览失败' }
    } else if (b.hasAttribute('data-bsave')) {
      sync();
      const name = d.querySelector('[data-bname]').value.trim();
      if (!name || !widgets.length) { status.textContent = '需要名称和至少一个部件'; return }
      b.disabled = true; status.textContent = '正在保存…';
      try {
        const body = {name, definition: {widgets}, baseline_id: board?.baseline_id ?? null};
        const saved = board ? await API.req('PUT', '/v1/research/boards/' + board.id, {...body, version: board.version})
          : await API.post('/v1/research/boards', {...body, scope});
        d.remove();
        toast('看板已保存');
        void boardFetch(state, saved.id);
      } catch (err) {
        status.textContent = err.status === 409 ? '看板已被修改，请关闭后刷新再改' : err.status === 422 ? '定义不完整，请先逐个预览' : '保存失败';
        b.disabled = false;
      }
    }
  });
}
document.addEventListener('click', e => {
  const b = e.target.closest('[data-board-new],[data-board-edit]');
  if (!b || !liveBoard) return;
  void boardEditor(b.hasAttribute('data-board-edit') ? liveBoard.current : null);
});
