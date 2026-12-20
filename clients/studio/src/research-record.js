/* Expand the current variant's record in place. Only the server's safe comparison
 * projection is shown. Never dump the archive's raw config or the entire record. */
function recordParams(view) {
  if (!view?.rows?.length) return '';
  const value = v => v == null ? '—' : typeof v === 'object' ? '复合值' : esc(String(v));
  const rows = view.rows.map(row=>`<tr>
    <th scope="row">${esc(row.key)}</th><td>${value(row.parent)}</td>
    <td>${row.removed?'已移除':value(row.value)}</td>
    <td>${esc(row.set_in || '—')}</td></tr>`).join('');
  return `<h4>参数变化与固定项</h4><div style="overflow:auto"><table class="ptab">
    <thead><tr><th>参数</th><th>父变体</th><th>当前值</th><th>来自</th></tr></thead>
    <tbody>${rows}</tbody></table></div>`;
}
function recordMetrics(table,variant) {
  if (!table) return '';
  const index = table.spec.rows.findIndex(r=>r.kind==='variant' && r.id===variant);
  if (index < 0) return '<p class="small muted">此表未包含当前变体。</p>';
  const deltas = table.deltas?.[variant] || {};
  const grade = (key,item) => {
    if (!Number.isFinite(item?.delta)) return '';
    const tone = item.level > 0 ? 'ok' : item.level < 0 ? 'warn' : '';
    return `<span class="rst ${tone}">${esc(key)} · ${esc(item.label)} ${item.delta>0?'+':''}${boardNumber(item.delta)}</span>`;
  };
  const rows = table.cells.filter(cell=>cell.row===index).map(cell=>{
    const change = Object.hasOwn(deltas,cell.metric) ? deltas[cell.metric] : null;
    const parent = grade('父变体',change?.parent);
    const baselines = Object.entries(change?.baselines || {}).map(([key,item])=>grade(key,item)).join(' ');
    return `<tr><th scope="row">${esc(cell.metric)}</th><td class="num">${boardNumber(cell.value)}</td>
      <td>${parent || '—'}</td><td>${baselines || '—'}</td><td class="muted">${esc(cell.citation || '—')}</td></tr>`;
  }).join('');
  if (!rows) return '';
  return `<h4>指标对比</h4><div style="overflow:auto"><table class="ptab">
    <thead><tr><th>指标</th><th>当前值</th><th>相对父变体</th><th>相对基线</th><th>来源</th></tr></thead>
    <tbody>${rows}</tbody></table></div><p class="small muted">按优化方向计算差值，正数表示改善。</p>`;
}
function recordDetail(view,entry) {
  const notes = entry.notes || {};
  const fields = [['依据',notes.rationale],['假设',notes.hypothesis],['分析',notes.analysis]];
  const text = fields.filter(([,v])=>typeof v==='string' && v.trim())
    .map(([label,v])=>`<dt>${label}</dt><dd>${esc(v)}</dd>`).join('');
  const explain = (entry.analysis?.lines || []).map(line=>`<p class="small muted">${esc(line)}</p>`).join('');
  const curves = (view.figures || []).filter(f=>f.kind==='curve').map(f=>{
    const labels = f.spec.rows.map((r,i)=>`<span style="color:${boardColor(i)}">${esc(r.label)}</span>`).join(' · ');
    return `<h4>${esc(f.metric)} · ${labels}</h4>` + boardCurve(f.cells);
  }).join('');
  const detail = (text ? `<dl class="xdl">${text}</dl>` : '') + recordParams(view.config) +
    recordMetrics(view.table,entry.id) + explain + curves;
  return detail || '<p class="small muted">当前变体暂无参数变化、指标或分析。</p>';
}
function recordFold(variant) {
  return `<details class="rrun" data-live-record="${variant.id}">
    <summary>${ic('table',14)}参数与指标对比 · ${esc(variant.slug)}</summary>
    <div data-record-body class="pad" style="overflow-wrap:anywhere" role="status"></div></details>`;
}
const recordReads = new WeakMap();
async function loadRecord(el) {
  if (!el.open) { recordReads.delete(el); return }
  const state = researchCurrent, id = el.dataset.liveRecord, v = state?.variants.get(id);
  if (!v || state.loading || state.variant!==id || v.idea_id!==state.selected) return;
  const host = el.querySelector('[data-record-body]'), revision = state.revision;
  const ticket = {};
  recordReads.set(el,ticket);
  const current = () => el.isConnected && el.open && recordReads.get(el)===ticket && state===researchCurrent &&
    state.variant===id && state.selected===v.idea_id && state.revision===revision;
  host.textContent = '正在读取实验记录…';
  try {
    const data = await API.get('/v1/research/ideas/'+v.idea_id+'/record?variant_id='+id);
    if (!current()) return;
    if (data.idea?.id!==v.idea_id || data.variant!==id) throw new Error('record');
    const entries = data.lineage.filter(item=>item.id===id);
    if (entries.length!==1 || entries[0].parent_id!==v.parent_id || entries[0].slug!==v.slug) throw new Error('lineage');
    host.innerHTML = recordDetail(data,entries[0]);
  } catch {
    if (current()) host.textContent = '无法核实当前变体记录，请收起后重新展开。';
  }
}
document.addEventListener('toggle',e=>{
  if (e.target.matches?.('details[data-live-record]')) void loadRecord(e.target);
},true);
