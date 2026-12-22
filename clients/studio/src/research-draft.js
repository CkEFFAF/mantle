/* RS-4. Check an explicitly chosen saved project document, never write its text.
 * Replacing the state object invalidates requests on every selection and project switch. */
let researchDraft = null;
const draftCurrent = state => !!state && researchDraft === state && state.scope === liveResearchScope();
const draftNotes = {
  unsourced_number:'数字缺少来源', invalid_reference:'引用格式不正确', missing_reference:'未找到引用',
  unverified_test_metric:'测试集指标尚未核实', open_finding:'问题尚未解决',
  inconsistent_claim:'论文结论与证据不一致', unverified_claim:'论文结论尚未验证',
  stale_snapshot:'快照已过期', inconsistent_baseline:'基线对比条件不一致', missing_value:'快照含缺失值',
};
function liveDraftReset() { researchDraft = null }
function liveDraftPaint() {
  for (const host of document.querySelectorAll('[data-live-draft]')) host.outerHTML = liveDraftPanel();
}
function liveDraftBind() {
  const scope = liveResearchScope();
  if (scope && !researchDraft && document.querySelector('[data-live-draft]')) void draftList(scope);
}
async function draftList(scope) {
  const state = researchDraft = {scope,docs:new Map(),busy:true};
  liveDraftPaint();
  try {
    let cursor = '';
    const visited = new Set();
    do {
      const query = new URLSearchParams({scope_id:scope,limit:'100'});
      if (cursor) query.set('cursor',cursor);
      const page = await API.get('/v1/documents?' + query);
      if (!draftCurrent(state)) return;
      for (const d of page.items) {
        if (d.scope_id === scope && researchId(d.id) && ['markdown','richtext'].includes(d.format)) state.docs.set(d.id,d.name);
      }
      cursor = page.next_cursor;
      if (cursor && (!researchId(cursor) || visited.has(cursor))) throw new Error('cursor');
      visited.add(cursor);
    } while (cursor);
  } catch {
    state.docs.clear();
    state.error = '无法读取当前项目的文档列表';
  } finally {
    state.busy = false;
    if (draftCurrent(state)) liveDraftPaint();
  }
}
async function draftCheck(id) {
  const prior = researchDraft;
  if (!draftCurrent(prior) || prior.saving || (id && !prior.docs.has(id))) return;
  const state = researchDraft = {scope:prior.scope,docs:prior.docs,id,busy:!!id,snaps:new Map(),diff:new Map()};
  liveDraftPaint();
  if (!id) return;
  try {
    const doc = await API.get('/v1/documents/' + id);
    if (!draftCurrent(state)) return;
    if (doc.scope_id !== state.scope || doc.id !== id || doc.library_item_id !== id ||
        !researchId(doc.snapshot_version_id) || !['markdown','richtext'].includes(doc.format)) throw new Error('scope');
    const text = await researchDocumentText(doc,id,() => draftCurrent(state));
    if (!draftCurrent(state)) return;
    if ([...text].length > 262144) { state.error = '文档过长，请按章节分别检查'; return }
    const check = await API.post('/v1/research/drafts/check',{scope:state.scope,text});
    if (!draftCurrent(state)) return;
    if (!Array.isArray(check.materials) || !Array.isArray(check.warnings)) throw new Error('report');
    const needed = new Map(check.materials.filter(m => ['table','figure'].includes(m.kind) && m.id).map(m => [m.id,m]));
    if (needed.size) {
      const rows = await API.get('/v1/research/snapshots?scope=' + encodeURIComponent(state.scope));
      if (!draftCurrent(state)) return;
      for (const row of rows) {
        const m = needed.get(row.id);
        if (m && researchId(row.id) && row.scope_id === state.scope && row.kind === m.kind &&
            row.code === m.code && Array.isArray(row.cells)) state.snaps.set(row.id,row);
      }
      if (state.snaps.size !== needed.size) throw new Error('snapshot');
    }
    state.text = text; state.check = check; state.old = doc.snapshot_seq !== doc.seq;
  } catch { state.error = '无法检查已保存的文档，请刷新后重试' }
  finally { state.busy = false; if (draftCurrent(state)) liveDraftPaint() }
}
async function draftDifference(id) {
  const state = researchDraft;
  if (!draftCurrent(state) || !state.snaps?.has(id) || state.diff.get(id) === null) return;
  state.diff.set(id,null);
  liveDraftPaint();
  try {
    const result = await API.get('/v1/research/snapshots/' + id + '/status');
    if (!draftCurrent(state)) return;
    if (!Array.isArray(result.changes)) throw new Error('changes');
    state.diff.set(id,result.changes.map(({old:a,new:b}) => [a.metric,a.value,b.value,b.citation]));
  } catch { state.diff.set(id,false) }
  if (draftCurrent(state)) liveDraftPaint();
}
async function draftUpdate(id) {
  const state = researchDraft;
  if (!draftCurrent(state) || state.saving || !state.snaps?.has(id)) return;
  const snap = state.snaps.get(id);
  state.saving = true;
  liveDraftPaint();
  try {
    const saved = await API.post('/v1/research/snapshots/' + id + '/versions');
    if (!draftCurrent(state)) return;
    if (saved.scope_id !== state.scope || saved.code !== snap.code || !researchId(saved.id) ||
        saved.id === id || !Number.isSafeInteger(saved.version_no) || saved.version_no <= snap.version_no) throw new Error('version');
    state.saving = false;
    await draftCheck(state.id);
  } catch (error) {
    if (!draftCurrent(state)) return;
    state.saving = false;
    state.error = error.status === 409 ? '快照版本已变化，请重新检查' : '未确认快照更新，请重新检查';
    liveDraftPaint();
  }
}
function draftSnapshot(state,snap) {
  const stale = state.check.materials.some(m=>m.id === snap.id && m.status === 'stale');
  const changes = state.diff.get(snap.id);
  const diff = changes === undefined ? '' : changes === null ? '正在读取差异…' : changes === false ? '差异读取失败' :
    changes.map(([metric,old,next,ref])=>`<div>${esc(metric)} · ${boardNumber(old)} → ${boardNumber(next)} · ${esc(ref || '')}</div>`).join('') || '暂无变化';
  const buttons = stale ? `<p class="dwarn"><button class="link" data-draft-diff="${snap.id}">查看差异</button>
    <button class="link" data-draft-update="${snap.id}" ${state.saving?'disabled':''}>更新快照</button></p>` : '';
  const details = snap.cells.map(c => `<tr><th scope="row">${esc(c.metric)}</th><td class="r num" title="${esc(c.citation || '无来源')}">${boardNumber(c.value)}</td>
    <td class="r small muted">${esc(c.citation || '无来源')}</td></tr>`).join('');
  return `<div class="dasset${stale?' stale':''}"><div class="darow"><b>${esc(snap.code)}</b><span>${snap.kind==='table'?'对比表':'指标图'} · v${esc(snap.version_no)}</span>
    <span class="rst ${stale?'warn':'ok'}">${stale?'已过期':'最新'}</span></div>${buttons}
    <div class="small muted" role="status">${diff}</div>${snap.kind==='figure'?boardCurve(snap.cells):''}
    <table class="ptab dtab"><thead><tr><th>指标</th><th class="r">数值</th><th class="r">来源</th></tr></thead><tbody>${details}</tbody></table></div>`;
}
// Plain text only. Neither source TeX commands nor pasted HTML are executable.
const draftTeXText = value => String(value).replace(/[\x00-\x1f\x7f]/g,' ').replace(/[\\{}%$#&_~^]/g,c=>({
  '\\':'\\textbackslash{}','~':'\\textasciitilde{}','^':'\\textasciicircum{}',
})[c] || '\\' + c);
function draftTeX(state) {
  const lines = ['% Mantle · '+draftTeXText(state.docs.get(state.id))];
  if (state.old) lines.push('% 已保存的文档版本，有未保存更新');
  for (const w of state.check.warnings) {
    lines.push('% ' + draftTeXText(w.code) + ' · ' + draftTeXText(draftNotes[w.reason] || '请核实此处引用'));
  }
  const cited = new Map([...state.snaps.values()].map(s=>[s.code,s]));
  for (const line of state.text.split(/\r?\n/)) {
    const heading = /^(#{1,3})\s+(.+)/.exec(line);
    lines.push(heading ? '\\' + ['','section','subsection','subsubsection'][heading[1].length] +
      '{' + draftTeXText(heading[2]) + '}' : draftTeXText(line));
    for (const match of line.matchAll(/\{\{(?:table|figure):([TG]-\d+)\}\}/g)) {
      const snap = cited.get(match[1]);
      if (!snap) continue;
      cited.delete(match[1]);
      lines.push('\\begin{tabular}{llr}');
      for (const c of snap.cells) {
        const source = draftTeXText(c.citation || 'unavailable');
        lines.push(draftTeXText(c.metric)+' & '+source+' & '+boardNumber(c.value)+' \\\\ % '+source);
      }
      lines.push('\\end{tabular}');
    }
    lines.push('');
  }
  return lines.join('\n');
}
function liveDraftPanel() {
  const state = researchDraft, check = state?.check;
  const options = [...(state?.docs || [])].map(([id,name]) => `<option value="${id}" ${id===state.id?'selected':''}>${esc(name)}</option>`).join('');
  const exportable = !!check && !state.saving && !state.error && !!state.text.trim();
  const head = `<div class="qhead" style="padding:0;flex-wrap:wrap"><b>论文草稿</b>
    <select aria-label="选择项目草稿" class="chip laysel" data-draft-select style="max-width:100%" ${!options || state.saving?'disabled':''}>
      <option value="">选择项目文档</option>${options}</select>
    <button class="btn sm2" data-draft-reload ${state?.saving?'disabled':''}>${ic('refresh',14)}刷新</button>
    ${state?.id?`<button class="btn sm2" data-draft-check ${state.busy || state.saving?'disabled':''}>重新检查</button>`:''}
    <button class="btn sm2" data-draft-tex ${exportable?'':'disabled'} title="导出已检查的正文与快照数据，图以数值表导出">导出 LaTeX</button></div>`;
  const msg = state?.error || (state?.busy ? '正在读取已保存的文档…' : !liveResearchScope() ? '请选择科研项目' :
    !options ? '该项目暂无已保存的文档' : !check ? '选择项目文档后，按已保存的版本检查引用和数字来源。' : '');
  const notes = (check?.warnings || []).map(w => `<p class="dwarn">${w.kind==='text'?'第 '+esc(w.code)+' 行':esc(w.code)} · ${esc(draftNotes[w.reason] || '请核实此处引用')}</p>`).join('');
  let content = '';
  if (check) {
    const heading = state.old ? '当前文档有未保存的更新，检查结果仅对应上次快照' :
      notes ? '投稿前检查 · 请核实以下项目' : '投稿前检查 · 未发现规则所列问题';
    const ref = check.materials.filter(m=>!state.snaps.has(m.id)).map(m => `<span class="tag2">${esc(m.code)}</span>`).join('');
    content = `<div class="dsec"><h3>${heading}</h3>${notes}<div class="lks">${ref}</div></div>
      <div class="dsec" style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(state.text || '文档为空')}</div>
      ${[...state.snaps.values()].map(s=>draftSnapshot(state,s)).join('')}`;
  }
  return `<div class="bwrap" data-live-draft>${head}${msg?uiState(state?.error?'error':state?.busy?'loading':!liveResearchScope()?'pick':'empty',msg,{icon:'file',compact:!!check}):''}${content}</div>`;
}
document.addEventListener('change',event => {
  if (event.target.matches('[data-draft-select]')) void draftCheck(event.target.value);
});
document.addEventListener('click',event => {
  const state = researchDraft;
  if (!draftCurrent(state) || state.saving || !event.target.closest('[data-live-draft]')) return;
  const b = event.target.closest('button');
  if (!b || b.disabled) return;
  if (b.hasAttribute('data-draft-reload')) void draftList(state.scope);
  if (b.hasAttribute('data-draft-check')) void draftCheck(state.id);
  if (b.dataset.draftDiff) void draftDifference(b.dataset.draftDiff);
  if (b.dataset.draftUpdate) void draftUpdate(b.dataset.draftUpdate);
  if (b.hasAttribute('data-draft-tex') && state.check && !state.error && state.text.trim()) {
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([draftTeX(state)],{type:'text/plain;charset=utf-8'}));
    link.download = 'mantle-draft.tex';
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),10000);
  }
});
