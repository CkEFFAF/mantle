/* m32 §4.4. These are server-owned policies fetched by the SDK at startup.
 * Switching projects invalidates outstanding reads, edits and write receipts. */
let liveStops = null;
const stopOps = {nonfinite:'非有限值', below_value:'低于阈值', below_baseline:'低于复现基线', no_improve:'连续未提升', overfit:'过拟合（验证指标变差）'};
const stopPath = '/v1/research/stop-rules';
const stopCurrent = s => !!s && liveStops === s && s.scope === liveResearchScope();
const stopObject = v => !!v && typeof v === 'object' && !Array.isArray(v);
const stopList = v => v === undefined || (Array.isArray(v) && v.every(x=>typeof x==='string' && !!x));
function stopValid(row,scope) {
  if (!row || row.scope_id!==scope || !researchId(row.id) || typeof row.code!=='string' || !row.code ||
      !Number.isSafeInteger(row.version) || row.version<1 || typeof row.enabled!=='boolean') return false;
  const {rule:r,applies_to:a} = row;
  if (!stopObject(a) || !stopList(a.ideas) || !stopList(a.variants) ||
      (a.derived_only!=null && typeof a.derived_only!=='boolean') ||
      !stopObject(r) || typeof r.op!=='string' || !Object.hasOwn(stopOps,r.op) ||
      typeof r.metric!=='string' || !r.metric.trim()) return false;
  if (r.op==='nonfinite') return true;
  if (r.op==='overfit') return Number.isSafeInteger(r.patience) && r.patience>1 && r.patience<=1000 && (r.then==null || ['stop','tell'].includes(r.then));
  if (r.op==='no_improve') return Number.isSafeInteger(r.patience) && r.patience>0 && r.patience<=10000 &&
    (r.and_below_parent_same_step==null || typeof r.and_below_parent_same_step==='boolean');
  if (!Number.isSafeInteger(r.at_step) || r.at_step<0) return false;
  return r.op==='below_value' ? Number.isFinite(r.value) : typeof r.baseline==='string' && !!r.baseline &&
    (r.same_step==null || typeof r.same_step==='boolean');
}
function stopRepaint() {
  for (const panel of document.querySelectorAll('[data-live-stops]')) panel.outerHTML = liveStopsPanel();
}
function liveStopsReset() { liveStops = null; stopRepaint() }
function liveStopsBind() {
  const scope = liveResearchScope();
  if (!scope || stopCurrent(liveStops) || !document.querySelector('[data-live-stops]')) return;
  liveStops = {scope, rows:[], loading:false, saving:false, draft:null, bases:null, notice:''};
  void stopReload(liveStops);
}
async function stopReload(s) {
  if (!stopCurrent(s) || s.loading || s.saving) return;
  s.loading = true;
  s.failed = false;
  stopRepaint();
  try {
    const rows = await API.get(stopPath+'/all?scope='+encodeURIComponent(s.scope));
    if (!stopCurrent(s)) return;
    if (!Array.isArray(rows) || rows.some(r=>!stopValid(r,s.scope)) || new Set(rows.map(r=>r.id)).size!==rows.length)
      throw new Error('rules');
    s.rows = rows;
  } catch {
    s.rows = [];
    s.failed = true;
  } finally {
    s.loading = false;
    if (stopCurrent(s)) stopRepaint();
  }
}
async function stopBaselines(s) {
  if (s.fetching) return;
  s.fetching = true;
  s.bases = null;
  stopRepaint();
  try {
    const rows = await API.get('/v1/research/baselines?scope='+encodeURIComponent(s.scope));
    if (!stopCurrent(s)) return;
    if (!Array.isArray(rows) || !rows.every(row=>baselineValid(row,s.scope)) ||
        new Set(rows.map(r=>r.code)).size!==rows.length) throw new Error('baselines');
    s.bases = rows.filter(r=>r.source==='reproduced');
  } catch { s.bases = false }
  finally {
    s.fetching = false;
    if (stopCurrent(s) && s.draft?.op==='below_baseline') stopRepaint();
  }
}
function stopRange(a) {
  const parts = [];
  if (a.ideas?.length) parts.push('想法 '+a.ideas.join('、'));
  if (a.variants?.length) parts.push('变体 '+a.variants.join('、'));
  if (a.derived_only) parts.push('仅派生变体');
  return parts.join(' · ') || '当前项目全部实验';
}
function stopSummary(r) {
  switch (r.op) {
    case 'nonfinite': return '出现 NaN 或无穷值';
    case 'below_value': return '第 '+r.at_step+' 步低于 '+r.value;
    case 'below_baseline': return '第 '+r.at_step+' 步低于 '+r.baseline+(r.same_step===false?' 登记值':' 同一步的值');
    case 'overfit': return '过了最佳点、之后 '+r.patience+' 次验证更差且还在下降时'+(r.then==='tell'?'提醒 Bot':'停训并叫 Bot 分析');
    case 'no_improve': return '连续 '+r.patience+' 次未提升'+(r.and_below_parent_same_step?'且低于父变体同一步':'');
  }
}
function stopTargets() {
  const options = new Map([['all',{label:'当前项目全部实验',range:{}}]]);
  if (researchCurrent?.loading || researchCurrent?.error) return options;
  for (const idea of researchCurrent.ideas.values()) {
    options.set('i:'+idea.id,{label:'想法 · '+idea.title+' ('+idea.slug+')',range:{ideas:[idea.slug]}});
    for (const variant of idea.variants) {
      const ref = idea.slug+'/'+variant.slug;
      options.set('v:'+variant.id,{label:'变体 · '+ref,range:{variants:[ref]}});
    }
  }
  return options;
}
function stopEdit(s,row) {
  const r = row?.rule || (row===undefined ? {op:'overfit',metric:'primary'} : {}), a = row?.applies_to || {};
  const target = !a.ideas?.length && !a.variants?.length ? 'all' : 'existing';
  s.draft = {
    row, target, op:r.op || 'nonfinite', metric:r.metric || '', step:r.at_step ?? '', value:r.value ?? '',
    patience:r.patience ?? (r.op==='overfit'||row===undefined?5:10), then:r.then || 'stop', drop:Math.round((r.drop ?? 0)*1e4)/100, goal:r.goal || '', baseline:r.baseline || '', sameStep:r.same_step!==false,
    parent:!!r.and_below_parent_same_step, derived:!!a.derived_only, enabled:row?.enabled ?? false,
  };
  s.notice = '';
  if (r.op==='below_baseline') void stopBaselines(s);
  stopRepaint();
}
function stopForm(s) {
  const d = s.draft, options = stopTargets();
  const select = (key,label,value) => `<option value="${esc(key)}" ${key===value?'selected':''}>${esc(label)}</option>`;
  const check = (key,label) => `<label><input type="checkbox" name="${key}" ${d[key]?'checked':''}>${label}</label>`;
  const number = (key,label,limits) => `<label style="display:grid;min-width:0">${label}<input class="field" name="${key}" type="number" value="${esc(d[key])}" ${limits} required></label>`;
  const baseline = d.op==='below_baseline';
  const targets = [...options].map(([key,item])=>select(key,item.label,d.target)).join('');
  const refs = (s.bases || []).map(b=>select(b.code,b.code+' · '+b.method,d.baseline)).join('');
  const disabled = s.loading || s.failed || s.saving || d.conflict;
  return `<form class="bform" data-stop-form>
    <div class="bopts"><b>${d.row?'编辑 '+esc(d.row.code):'新建止损规则'}</b>
      <button type="button" class="link" data-stop-action="cancel" ${s.saving?'disabled':''}>取消</button></div>
    <fieldset ${disabled?'disabled':''} style="display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,180px),1fr));gap:10px;min-width:0">
      <label style="display:grid;min-width:0">触发条件<select class="field" name="op">
        ${Object.entries(stopOps).map(([op,name])=>select(op,name,d.op)).join('')}</select></label>
      <label style="display:grid;min-width:0">指标<input class="field" name="metric" maxlength="128" placeholder="${d.op==='overfit'?'primary 表示项目主指标':'例如 val/accuracy'}" value="${esc(d.metric)}" required></label>
      ${baseline || d.op==='below_value' ? number('step','判断步数','min="0" step="1"') : ''}
      ${d.op==='below_value' ? number('value','阈值','step="any"') : ''}
      ${d.op==='overfit' ? number('patience','最佳之后再看几次验证','min="2" max="1000" step="1"')+number('drop','至少比最佳低（%，0 表示只看平时波动）','min="0" max="99" step="any"')+
        `<label style="display:grid;min-width:0">满足后<select class="field" name="then">${select('stop','停训并叫 Bot 分析',d.then)}${select('tell','只提醒 Bot',d.then)}</select></label>
         <label style="display:grid;min-width:0">方向<select class="field" name="goal">${select('','跟主指标设置',d.goal)}${select('max','越高越好',d.goal)}${select('min','越低越好',d.goal)}</select></label>` : ''}
      ${d.op==='no_improve' ? number('patience','连续记录次数','min="1" max="10000" step="1"') : ''}
      ${baseline?`<label style="display:grid;min-width:0">复现基线<select class="field" name="baseline" required>
        <option value="">${s.fetching?'读取中…':refs?'选择基线':s.bases===false?'读取失败':'暂无复现基线'}</option>${refs}</select></label>`:''}
      <label style="display:grid;min-width:0">适用范围<select class="field" name="target">
        ${d.row && (d.row.applies_to.ideas?.length || d.row.applies_to.variants?.length)
          ? select('existing','保留 · '+stopRange({...d.row.applies_to,derived_only:false}),d.target) : ''}
        ${targets}</select></label>
    </fieldset>
    <fieldset ${disabled?'disabled':''}>
      ${baseline?check('sameStep','对比基线同一步，否则使用登记值'):''}
      ${d.op==='no_improve'?check('parent','同时低于父变体同一步'):''}
      ${check('derived','仅派生变体')}${check('enabled','保存后启用')}
    </fieldset>
    ${baseline?`<div class="bopts small muted">仅支持复现基线。同一步缺少指标时规则不生效。
      <button type="button" class="link" data-stop-action="bases" ${s.fetching || disabled?'disabled':''}>刷新基线</button></div>`:''}
    ${d.op==='no_improve'?'<span class="small muted">适用于越高越好的指标，按有效记录次数判断。</span>':''}
    <button type="submit" class="btn primary sm2" ${disabled || (baseline && !refs)?'disabled':''}>${s.saving?'正在保存…':'保存规则'}</button>
  </form>`;
}
function liveStopsPanel() {
  const s = liveStops;
  if (!stopCurrent(s)) return `<div data-live-stops>${uiAuto(liveResearchScope()?'正在读取止损规则…':'请选择科研项目')}</div>`;
  const busy = s.loading || s.saving;
  const rows = s.rows.map(row=>`<div class="aud" data-stop-id="${row.id}" style="flex-wrap:wrap">
    <div class="audm" style="flex:1 1 155px;overflow-wrap:anywhere">
      <b>${esc(row.code)} · ${esc(row.rule.op==='overfit' && row.rule.metric==='primary' ? '主指标' : metricName(row.rule.metric))}</b><span>${esc(stopSummary(row.rule))}</span>
      <span class="small muted">${esc(stopRange(row.applies_to))} · v${row.version}</span>
    </div>
    <div class="bopts">
      ${s.removing===row.id?`<span class="small">删除后不可恢复</span><button class="link" data-stop-action="keep" ${busy?'disabled':''}>取消</button><button class="link" style="color:var(--rose)" data-stop-action="remove" ${busy?'disabled':''}>确认删除</button>`:
        `<button class="link" data-stop-action="ask" ${busy||s.draft?'disabled':''}>删除</button>`}
      <button class="link" data-stop-action="edit" ${busy||s.draft?'disabled':''}>编辑</button>
      <label class="switch" title="${row.enabled?'停用规则':'启用规则'}"><input type="checkbox" data-stop-action="toggle"
        role="switch" aria-checked="${row.enabled}" aria-label="${esc(row.code)} 止损规则" ${row.enabled?'checked':''}
        ${busy||s.draft?'disabled':''}><span></span></label>
    </div></div>`).join('');
  return `<div data-live-stops style="display:grid;gap:10px;grid-template-columns:minmax(0,1fr)">
    <div class="bopts">
      <span class="small muted" style="margin-right:auto">${s.loading?'':s.failed?'读取止损规则失败':'已启用 '+s.rows.filter(r=>r.enabled).length+' / '+s.rows.length}</span>
      <button class="btn sm2" data-stop-action="refresh" ${busy?'disabled':''}>${ic('refresh',14)}刷新</button>
      ${s.draft?'':`<button class="btn sm2 primary" data-stop-action="add" ${busy||s.failed?'disabled':''}>新建规则</button>`}
    </div>
    ${s.loading || s.failed || s.draft || s.rows.some(r=>r.rule.op==='overfit')?'':`<div class="aud" style="flex-wrap:wrap"><div class="audm" style="flex:1 1 155px"><b>过拟合自动停 · 默认开</b><span>主指标过了最佳点，之后 5 次验证更差、差得比平时波动明显、还在下降时，停训并叫 Bot 分析</span><span class="small muted">主指标在「实验看板 → 全部指标」里选</span></div><div class="bopts"><button class="link" data-stop-action="overfit" ${busy?'disabled':''}>修改或关闭</button></div></div>`}
    <span class="small muted">过拟合由服务端每分钟按验证曲线判断，改完马上生效。其余规则由 SDK 在训练启动时读取，下次启动生效。</span>
    ${s.notice?`<div class="bwarn" role="status">${esc(s.notice)}</div>`:''}
    ${s.draft ? stopForm(s) : ''}
    ${rows || (s.failed || s.draft ? '' : s.loading ? uiState('loading','正在读取止损规则…',{lines:3}) :
      uiState('empty','本项目暂无止损规则',{icon:'shield',hint:'例如「验证集 mR@50 连续 5 轮不升就停」。点「新建规则」添加。'}))}
  </div>`;
}
function stopPayload(s) {
  const d = s.draft, metric = d.metric.trim();
  if (!metric || [...metric].length>128 || !Object.hasOwn(stopOps,d.op)) return null;
  const rule = {op:d.op,metric};
  if (d.op==='below_value' || d.op==='below_baseline') {
    if (d.step==='' || !Number.isSafeInteger(+d.step) || +d.step<0) return null;
    rule.at_step = +d.step;
    if (d.op==='below_value') {
      if (d.value==='' || !Number.isFinite(+d.value)) return null;
      rule.value = +d.value;
    } else {
      const base = s.bases && s.bases.find(r=>r.code===d.baseline);
      if (!base || (d.sameStep ? !base.run_id : !Object.hasOwn(base.metrics,metric))) {
        s.notice = '请选择包含对应运行或登记指标的复现基线。';
        return null;
      }
      rule.baseline = base.code;
      rule.same_step = d.sameStep;
    }
  } else if (d.op==='overfit') {
    if (!Number.isSafeInteger(+d.patience) || +d.patience<2 || +d.patience>1000 || d.drop==='' || !(+d.drop>=0 && +d.drop<100)) return null;
    Object.assign(rule,{patience:+d.patience,drop:+d.drop/100,then:d.then==='tell'?'tell':'stop'},d.goal && {goal:d.goal});
  } else if (d.op==='no_improve') {
    if (!Number.isSafeInteger(+d.patience) || +d.patience<1 || +d.patience>10000) return null;
    rule.patience = +d.patience;
    rule.and_below_parent_same_step = d.parent;
  }
  const range = d.target==='existing' ? d.row?.applies_to : stopTargets().get(d.target)?.range;
  if (!range) { s.notice = '适用范围已发生变化，请重新选择。'; return null }
  const applies_to = {};
  if (range.ideas?.length) applies_to.ideas = range.ideas;
  if (range.variants?.length) applies_to.variants = range.variants;
  if (d.derived) applies_to.derived_only = true;
  return {rule,applies_to,enabled:d.enabled};
}
async function stopWrite(s,row,changes) {
  if (!stopCurrent(s) || s.loading || s.saving || s.failed || s.draft?.conflict) return;
  s.saving = true;
  s.notice = '';
  stopRepaint();
  try {
    const saved = row ? await API.patch(stopPath+'/'+row.id,{...changes,version:row.version}) :
      await API.post(stopPath,{...changes,scope:s.scope});
    if (!stopCurrent(s)) return;
    if (!stopValid(saved,s.scope) || saved.enabled!==changes.enabled ||
        (row ? saved.id!==row.id || saved.version<=row.version : s.rows.some(r=>r.id===saved.id))) throw new Error('receipt');
    s.rows = row ? s.rows.map(r=>r.id===row.id?saved:r) : [...s.rows,saved];
    s.draft = null;
  } catch (err) {
    if (!stopCurrent(s)) return;
    if (err.status===409 || err.status===404) {
      s.notice = '规则已变化，请核对最新列表。'+(s.draft?'已保留草稿，请取消后重新编辑。':'');
      if (s.draft) s.draft.conflict = true;
      s.saving = false;
      await stopReload(s);
      return;
    }
    if (err.status===422) s.notice = '规则未保存，请核对条件、范围和基线。';
    else if (err.status===403 || err.status===401) s.notice = '没有保存权限，请确认登录状态和项目权限。';
    else {
      s.notice = '无法确认是否保存，请刷新并核对列表后再操作。';
      s.failed = true;
    }
  } finally {
    s.saving = false;
    if (stopCurrent(s)) stopRepaint();
  }
}
// The version shown on screen goes with the delete, so a rule changed elsewhere survives it.
async function stopRemove(s,row) {
  s.saving = true;
  s.notice = '';
  stopRepaint();
  try {
    await API.req('DELETE',stopPath+'/'+row.id+'?version='+row.version);
    if (!stopCurrent(s)) return;
    s.rows = s.rows.filter(r=>r.id!==row.id);
    s.notice = '已删除 '+row.code+'。';
  } catch (err) {
    if (!stopCurrent(s)) return;
    if (err.status===409 || err.status===404) {
      s.notice = '规则已变化，未删除。请核对最新列表。';
      s.saving = false;
      await stopReload(s);
    } else if (err.status===403 || err.status===401) s.notice = '没有删除权限，请确认登录状态和项目权限。';
    else { s.notice = '无法确认是否删除，请刷新并核对列表后再操作。'; s.failed = true }
  } finally {
    s.removing = null;
    s.saving = false;
    if (stopCurrent(s)) stopRepaint();
  }
}
function stopInput(event) {
  const s = liveStops, field = event.target;
  if (!stopCurrent(s) || !s.draft || s.saving || s.loading || s.draft.conflict ||
      !field.closest?.('[data-live-stops] [data-stop-form]') || !Object.hasOwn(s.draft,field.name)) return;
  s.draft[field.name] = field.type==='checkbox' ? field.checked : field.value;
  if (field.name==='op' && event.type==='change') {
    s.notice = '';
    if (field.value==='below_baseline') void stopBaselines(s);
    stopRepaint();
  }
}
document.addEventListener('input',stopInput);
document.addEventListener('change',stopInput);
document.addEventListener('submit',event=>{
  if (!event.target.matches('[data-live-stops] [data-stop-form]')) return;
  event.preventDefault();
  const s = liveStops;
  if (!stopCurrent(s) || !s.draft || s.saving || s.loading || s.failed || s.draft.conflict) return;
  s.notice = '';
  const body = stopPayload(s);
  if (!body) { s.notice ||= '请核对指标名称和数值。'; stopRepaint(); return }
  void stopWrite(s,s.draft.row,body);
});
document.addEventListener('click',event=>{
  const s = liveStops, btn = event.target.closest('[data-live-stops] [data-stop-action]');
  if (!btn || btn.disabled || !stopCurrent(s) || s.saving || s.loading) return;
  const action = btn.dataset.stopAction;
  if (action==='refresh') { if (!s.draft?.conflict) s.notice = ''; void stopReload(s); return }
  if (action==='cancel') { s.draft = null; s.notice = ''; stopRepaint(); return }
  if (action==='bases') { void stopBaselines(s); return }
  if (s.failed || s.draft) return;
  if (action==='add') { stopEdit(s,null); return }
  if (action==='overfit') { stopEdit(s); s.draft.enabled = true; stopRepaint(); return }
  const id = btn.closest('[data-stop-id]')?.dataset.stopId;
  const row = s.rows.find(r=>r.id===id);
  if (!row) return;
  if (action==='ask' || action==='keep') { s.removing = action==='ask' ? id : null; s.notice = ''; stopRepaint(); return }
  if (action==='remove' && s.removing===id) { void stopRemove(s,row); return }
  s.removing = null;
  if (action==='edit') stopEdit(s,row);
  if (action==='toggle') void stopWrite(s,row,{enabled:!row.enabled});
});
