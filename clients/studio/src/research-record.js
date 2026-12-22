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
    const code = /^(flat|up[1-4]|down[1-4])$/.test(item.code) ? item.code : 'flat';
    const arrow = code==='flat' ? '→' : code.startsWith('up') ? '↑'.repeat(Math.min(+code.slice(-1),3)) : '↓'.repeat(Math.min(+code.slice(-1),3));
    return `<span class="gd ${code}" title="${esc(key)}：${esc(item.label)}"><i aria-hidden="true">${arrow}</i>${esc(key)} · ${esc(item.label)} ${item.delta>0?'+':''}${boardNumber(item.delta)}</span>`;
  };
  const rows = table.cells.filter(cell=>cell.row===index).map(cell=>{
    const change = Object.hasOwn(deltas,cell.metric) ? deltas[cell.metric] : null;
    const parent = grade('父变体',change?.parent);
    const baselines = Object.entries(change?.baselines || {}).map(([key,item])=>grade(key,item)).join(' ');
    return `<tr><th scope="row">${esc(cell.metric)}</th><td class="num">${boardNumber(cell.value)}</td>
      <td>${parent || '—'}</td><td>${baselines || '—'}</td><td class="muted">${esc(cell.citation || '—')}</td></tr>`;
  }).join('');
  if (!rows) return '';
  const legend = ['up4','up3','up2','up1','flat','down1','down2','down3','down4'].map(c=>`<span class="gd ${c}"></span>`).join('');
  return `<h4>指标对比 <span class="gdlegend" title="非常高 → 非常低">${legend}</span></h4><div style="overflow:auto"><table class="ptab">
    <thead><tr><th>指标</th><th>当前值</th><th>相对父变体</th><th>相对基线</th><th>来源</th></tr></thead>
    <tbody>${rows}</tbody></table></div><p class="small muted">按优化方向计算差值，正数表示改善。</p>`;
}
function recordDetail(view,entry) {
  const notes = entry.notes || {};
  const fields = [['依据',notes.rationale],['假设',notes.hypothesis],['分析',notes.analysis]];
  const text = fields.filter(([,v])=>typeof v==='string' && v.trim())
    .map(([label,v])=>`<dt>${label}</dt><dd>${esc(v)}</dd>`).join('');
  const verdict = entry.analysis?.verdict;
  const vtone = {'符合预期':'ok','部分符合预期':'warn','不符合预期':'bad'}[verdict] || '';
  const explain = (verdict?`<p><span class="rst ${vtone}">${esc(verdict)}</span></p>`:'') +
    (entry.analysis?.lines || []).map(line=>`<p class="small muted">${esc(line)}</p>`).join('');
  const curves = (view.figures || []).filter(f=>f.kind==='curve').map(f=>{
    const labels = f.spec.rows.map((r,i)=>`<span style="color:${boardColor(i)}">${esc(r.label)}</span>`).join(' · ');
    return `<h4>${esc(f.metric)} · ${labels}</h4>` + boardCurve(f.cells);
  }).join('');
  const detail = (text ? `<dl class="xdl">${text}</dl>` : '') + recordParams(view.config) +
    recordMetrics(view.table,entry.id) + explain + curves;
  return detail || '<p class="small muted">当前变体暂无参数变化、指标或分析。</p>';
}
function recordFold(variant) {
  const open = researchCurrent?.recordView===variant.id;
  return `<details class="rrun" data-live-record="${variant.id}"${open?' open':''}>
    <summary>${ic('table',14)}参数与指标对比 · ${esc(variant.slug)}</summary>
    <div data-record-body class="pad" style="overflow-wrap:anywhere" role="status"></div></details>`;
}
const recordReads = new WeakMap();
async function loadRecord(el, message='') {
  if (!el.isConnected) return;
  if (!el.open) {
    if (researchCurrent?.recordView===el.dataset.liveRecord) researchCurrent.recordView = null;
    recordReads.delete(el);
    el.querySelector('[data-record-body]').replaceChildren();
    return;
  }
  const state = researchCurrent, id = el.dataset.liveRecord, v = state?.variants.get(id);
  if (!v || state.loading || state.variant!==id || v.idea_id!==state.selected) return;
  state.recordView = id;
  const host = el.querySelector('[data-record-body]'), revision = state.revision;
  const ticket = {};
  recordReads.set(el,ticket);
  const current = () => el.isConnected && el.open && recordReads.get(el)===ticket && state===researchCurrent &&
    !state.loading && state.variant===id && state.selected===v.idea_id && state.revision===revision;
  host.innerHTML = uiState('loading', '正在读取实验记录…', {compact:true});
  try {
    const data = await API.get('/v1/research/ideas/'+v.idea_id+'/record?variant_id='+id);
    if (!current()) return;
    if (data.idea?.id!==v.idea_id || data.variant!==id) throw new Error('record');
    const entries = data.lineage.filter(item=>item.id===id);
    if (entries.length!==1 || entries[0].parent_id!==v.parent_id || entries[0].slug!==v.slug) throw new Error('lineage');
    const ctx = {current, el, host, data, id, idea:v.idea_id, scope:state.scope,
      drafts:state.recordDrafts ??= new Map()};
    host.innerHTML = `<div class="wrap" data-record-tools>
      <button class="btn sm2" data-record-open="notes">${ic('pen',14)}编辑备注</button>
      <button class="btn sm2" data-record-open="variant">${ic('table',14)}记录模板</button>
      <button class="btn sm2" data-record-open="image">${ic('clip',14)}关联图片</button>
      <button class="btn sm2" data-record-open="discuss">${ic('comment',14)}与 Bot 讨论</button></div>
      <div data-record-slot></div><p class="small muted" data-record-message role="status">${esc(message)}</p>
      ${recordDetail(data,entries[0])}${recordAttachments(data)}`;
    host.onclick = event=>{
      const button = event.target.closest('button');
      if (!current() || !button) return;
      const action = button.dataset.recordOpen;
      if (action) void recordOpen(ctx,action);
      else if (button.hasAttribute('data-record-file')) void recordFile(ctx,button);
    };
    if (ctx.drafts.has(id)) void recordOpen(ctx,ctx.drafts.get(id).kind);
  } catch {
    if (current()) host.textContent = message + '无法核实当前变体记录，请收起后重新展开。';
  }
}
document.addEventListener('toggle',e=>{
  if (e.target.matches?.('details[data-live-record]')) void loadRecord(e.target);
},true);

const recordNotes = [['rationale','依据',2000],['hypothesis','假设',1000],['analysis','分析',4000]];
const recordLevels = {variant:'当前变体',idea:'当前想法',project:'整个项目'};
function recordEndpoint(ctx,kind) {
  if (kind==='project') return '/v1/research/record-template?scope='+encodeURIComponent(ctx.scope);
  const subject = kind==='idea'?'ideas/'+ctx.idea:'variants/'+ctx.id;
  return '/v1/research/'+subject+'/record-template?scope='+encodeURIComponent(ctx.scope);
}
async function recordSource(ctx,kind) {
  const row = await API.get(recordEndpoint(ctx,kind));
  if (kind==='project' && row.scope_id!==undefined && row.scope_id!==ctx.scope) throw new Error('scope');
  if (kind!=='project' && (row.scope_id!==ctx.scope || row.subject_id!==(kind==='idea'?ctx.idea:ctx.id))) throw new Error('scope');
  const data = kind==='notes'?row.notes:row.spec;
  if (!data || typeof data!=='object' || Array.isArray(data) ||
      (row.version!==null && (!Number.isSafeInteger(row.version) || row.version<1))) throw new Error('record');
  return {version:row.version,data};
}
function recordOptions(options,selected) {
  return Object.entries(options).map(([value,label])=>`<option value="${esc(value)}"${selected===value?' selected':''}>${esc(label)}</option>`).join('');
}
function recordMemoFields(data,spec) {
  const directions = {'':'未设',up:'上升',down:'下降',flat:'持平'};
  const keys = new Set([...(spec?.metrics || []).map(m=>m.key),...Object.keys(data.expect || {})]);
  const expected = Array.from(keys,key=>`<label class="small">${esc(key)}
    <select class="field" data-record-expect="${esc(key)}">${recordOptions(directions,data.expect?.[key])}</select></label>`).join('');
  return recordNotes.map(([key,label,max])=>`<label>${label}
    <textarea name="${key}" class="field" maxlength="${max}" style="height:${key==='analysis'?96:64}px;padding:8px;resize:vertical">${esc(data[key] || '')}</textarea></label>`).join('') +
    (expected?`<details><summary>预期指标方向</summary><div class="wrap">${expected}</div></details>`:'');
}
function recordMetricField(metric={}) {
  return `<div class="wrap" data-record-metric>
    <input class="field" style="flex:2;min-width:100px" aria-label="指标键" placeholder="指标键" maxlength="160" name="key" value="${esc(metric.key||'')}" required>
    <input class="field" style="flex:1;min-width:72px" aria-label="显示名称" placeholder="显示名称" name="label" value="${esc(metric.label||'')}">
    <select class="field" style="width:auto" aria-label="优化方向" name="goal">${recordOptions({max:'越大越好',min:'越小越好'},metric.goal)}</select>
    <select class="field" style="width:auto" aria-label="取值方式" name="pick">${recordOptions({latest:'最近一次',best_val:'验证集最佳'},metric.pick)}</select>
    <button type="button" class="btn sm2" data-drop-metric>移除</button></div>`;
}
function recordTemplateFields(data,kind,effective) {
  const metrics = (effective?.metrics || []).map(m=>esc(m.key)).join('、') || '未设置';
  return `<label>生效范围<select class="field" name="level">${recordOptions(recordLevels,kind)}</select></label>
    <div class="small muted">当前变体的生效指标 · ${metrics}<br>只编辑所选范围的设置，留空沿用上层。单项移除请填写排除项。</div>
    <div data-record-metrics>${(data.metrics || []).map(recordMetricField).join('')}</div>
    <div><button type="button" class="btn sm2" data-add-metric>${ic('plus',14)}添加指标</button></div>
    <div class="wrap"><label style="flex:1;min-width:112px">主指标<input class="field" maxlength="160" name="primary" value="${esc(data.primary || '')}"></label>
    <label>评测集<select class="field" name="eval_set">${recordOptions({'':'继承',val:'验证集',test:'测试集'},data.eval_set)}</select></label></div>
    ${[['params','固定参数'],['baselines','基线编号'],['remove','排除项']].map(([key,label])=>`<label>${label}
      <textarea class="field" name="${key}" placeholder="每行一项" style="height:52px;padding:6px;resize:vertical">${esc((data[key] || []).join('\n'))}</textarea></label>`).join('')}
    <label>主指标曲线<select class="field" name="curve">${recordOptions({'':'继承',curve:'显示'},data.figures?.some(f=>f.kind==='curve')?'curve':'')}</select></label>`;
}
function recordCollect(form,draft) {
  const data = draft.base.data, patch = {}, values = new FormData(form);
  if (draft.kind==='notes') {
    for (const [key] of recordNotes) {
      if ((data[key]??'')!==values.get(key)) patch[key] = values.get(key);
    }
    const expect = Object.fromEntries([...form.querySelectorAll('[data-record-expect]')].filter(e=>e.value)
      .map(e=>[e.dataset.recordExpect,e.value]));
    if (Object.keys(expect).length!==Object.keys(data.expect||{}).length ||
        Object.entries(expect).some(([key,value])=>value!==data.expect?.[key])) patch.expect = expect;
  } else {
    for (const key of ['primary','eval_set']) {
      const value = values.get(key).trim();
      if ((data[key]??'')!==value) patch[key] = value || undefined;
    }
    for (const key of ['params','baselines','remove']) {
      const lines = values.get(key).split('\n').map(s=>s.trim()).filter(Boolean);
      if (JSON.stringify(data[key]||[])!==JSON.stringify(lines)) patch[key] = lines;
    }
    const prev = data.metrics || [];
    const metrics = [...form.querySelectorAll('[data-record-metric]')].map(row=>{
      const field = key=>row.querySelector('[name="'+key+'"]').value.trim();
      const key = field('key'), old = prev.find(m=>m.key===key);
      const next = {...old,key};
      for (const [name,defaultValue] of [['goal','max'],['pick','latest'],['label','']]) {
        const value = field(name);
        if ((old?.[name]??defaultValue)!==value) next[name] = value;
      }
      return next;
    });
    if (JSON.stringify(metrics)!==JSON.stringify(prev)) patch.metrics = metrics;
    const figures = data.figures || [], curve = Boolean(values.get('curve'));
    if (curve!==figures.some(f=>f.kind==='curve')) {
      patch.figures = curve ? [...figures,{kind:'curve'}] : figures.filter(f=>f.kind!=='curve');
    }
  }
  return patch;
}

// The editor's state belongs to this project's archive. Never persist free text in storage.
async function recordOpen(ctx,kind) {
  if (!ctx.current()) return;
  const slot = ctx.host.querySelector('[data-record-slot]'), tools = ctx.host.querySelector('[data-record-tools]');
  const pane = document.createElement('section');
  pane.setAttribute('data-record-editor',kind);
  slot.replaceChildren(pane);
  tools.style.display = 'none';
  ctx.host.querySelector('[data-record-message]').textContent = '';
  const active = ()=>ctx.current() && pane.isConnected;
  const close = ()=>{
    if (!active()) return;
    ctx.drafts.delete(ctx.id);
    slot.replaceChildren();
    tools.style.display = '';
  };
  const dismiss = text=>{
    pane.innerHTML = `<p class="small muted" role="status">${esc(text)}</p><button class="btn sm2">关闭</button>`;
    pane.querySelector('button').onclick = close;
  };
  if (kind==='image') {
    recordPicker(ctx,pane,active,close);
    return;
  }
  if (kind==='discuss') {
    void recordDiscuss(ctx,pane,active,close);
    return;
  }
  const draft = ctx.drafts.get(ctx.id);
  pane.innerHTML = uiState('loading', '正在读取当前版本…', {compact:true});
  try {
    if (draft?.pending) {
      await draft.pending;
      if (!active()) return;
      if (!ctx.drafts.has(ctx.id)) return loadRecord(ctx.el,'已保存。');
    }
    const latest = await recordSource(ctx,kind);
    if (!active()) return;
    if (draft && draft.kind!==kind) throw new Error('draft');
    recordEditor(ctx,pane,active,close,draft || {kind,base:latest,patch:{}},latest);
  } catch {
    if (active()) {
      if (draft) recordEditor(ctx,pane,active,close,draft,null);
      else dismiss('无法核实记录版本，暂不能编辑。');
    }
  }
}
function recordEditor(ctx,pane,active,close,draft,latest) {
  const {kind,base,patch} = draft, memo = kind==='notes';
  const fields = data=>memo ? recordMemoFields(data,ctx.data.spec) : recordTemplateFields(data,kind,ctx.data.spec);
  const conflict = !latest || latest.version!==base.version;
  const compare = !latest ? '读取最新版本失败。' : `<details open><summary>服务器版本 · ${latest.version || '尚未创建'}</summary>
    <fieldset disabled style="border:0;padding:0;min-width:0;display:grid;gap:6px">${fields(latest.data)}</fieldset></details>`;
  pane.innerHTML = `<h4>${memo?'变体备注':'记录模板'} · ${base.version?'v'+base.version:'首次设置'}</h4>
    ${conflict?`<div data-record-conflict role="alert">版本已变化，草稿已保留。${compare}
      <button type="button" class="btn sm2" data-record-review>${latest?'按最新版本核对草稿':'重新读取'}</button></div>`:''}
    <form data-record-form style="display:grid;gap:8px;min-width:0">
      ${fields({...base.data,...patch})}
      <div class="wrap"><button class="btn primary sm2" type="submit">保存${memo?'备注':'模板'}</button>
      <button type="button" class="btn sm2" data-record-close>取消</button></div>
      <div class="small muted" role="status" data-edit-status></div>
    </form>`;
  const form = pane.querySelector('form'), status = form.querySelector('[data-edit-status]');
  const save = form.querySelector('button[type="submit"]'), level = form.elements.namedItem('level');
  function changed() {
    draft.patch = recordCollect(form,draft);
    const dirty = Object.keys(draft.patch).length>0;
    if (dirty || conflict) ctx.drafts.set(ctx.id,draft);
    else ctx.drafts.delete(ctx.id);
    if (level) level.disabled = dirty || conflict;
    save.disabled = !dirty || conflict;
    form.querySelector('[data-record-close]').textContent = dirty?'放弃草稿':'取消';
  }
  changed();
  form.oninput = changed;
  form.onchange = changed;
  form.querySelector('[data-record-close]').onclick = close;
  if (level) {
    level.onchange = ()=>{ if (!level.disabled) void recordOpen(ctx,level.value) };
    form.querySelector('[data-add-metric]').onclick = ()=>{
      const list = form.querySelector('[data-record-metrics]');
      if (list.children.length>=20) { status.textContent = '每层最多设置 20 个指标。'; return }
      list.insertAdjacentHTML('beforeend',recordMetricField());
      list.lastElementChild.querySelector('input').focus();
      changed();
    };
    form.onclick = event=>{
      if (!event.target.closest('[data-drop-metric]')) return;
      event.target.closest('[data-record-metric]').remove();
      changed();
    };
  }
  if (conflict) pane.querySelector('[data-record-review]').onclick = ()=>{
    if (!active()) return;
    if (!latest) return void recordOpen(ctx,kind);
    draft.base = latest;
    recordEditor(ctx,pane,active,close,draft,latest);
    pane.querySelector('[data-edit-status]').textContent = '已载入最新版本，请核对改动后再保存。';
  };
  form.onsubmit = async event=>{
    event.preventDefault();
    if (!active() || draft.pending || conflict || save.disabled) return;
    const changes = recordCollect(form,draft);
    const spec = {...base.data,...changes};
    if (!memo && (new Set(spec.metrics?.map(m=>m.key)).size!==(spec.metrics?.length || 0) ||
        spec.metrics?.some(m=>!m.key))) {
      status.textContent = '请填写每个指标的键，且不能重复。';
      return;
    }
    const endpoint = memo ? '/v1/research/variants/'+ctx.id+'/notes' : recordEndpoint(ctx,kind);
    const body = {...(memo?changes:{spec}),...(base.version===null?{create_only:true}:{version:base.version})};
    const controls = [...form.elements].filter(e=>!e.disabled);
    controls.forEach(e=>e.disabled=true);
    status.textContent = '正在保存…';
    draft.pending = API.req('PUT',endpoint,body);
    try {
      const result = await draft.pending;
      if (!Number.isSafeInteger(result.version) || result.version!==(base.version||0)+1) throw new Error('version');
      ctx.drafts.delete(ctx.id);
      if (active()) await loadRecord(ctx.el,memo?'备注已保存。':'模板已保存。');
    } catch (error) {
      if (!active()) return;
      if (error.status===409) {
        draft.pending = null;
        return void recordOpen(ctx,kind);
      }
      controls.forEach(e=>e.disabled=false);
      status.textContent = error.status===422?'请检查内容、数量和长度。草稿已保留。':'保存未确认，请核对版本。草稿已保留。';
    } finally { draft.pending = null }
  };
}

function recordImages(data) {
  return (data.attachments || []).filter(a=>a.kind==='asset' && researchId(a.id) &&
    (a.from==='idea' || a.from==='variant'));
}
function recordAttachments(data) {
  const assets = recordImages(data);
  return assets.length ? `<h4>关联图片 · ${assets.length}</h4><div class="wrap">${assets.map(a=>
    `<button type="button" class="btn sm2" data-record-file="${a.id}">${a.from==='variant'?'变体':'想法'}图片 · ${a.id.slice(0,8)}</button>`).join('')}</div>` : '';
}
function recordImageItem(item,scope) {
  return item?.scope_id===scope && item.kind==='file' && !item.deleted_at &&
    researchId(item.id) && researchId(item.current_version_id);
}
// Resolve only catalog metadata. Never open an arbitrary URL or read a device path.
async function recordImageMeta(ctx,id,active) {
  const item = await API.get('/v1/library/'+id);
  if (!active() || !recordImageItem(item,ctx.scope) || item.id!==id) throw new Error('asset');
  const page = await API.get('/v1/library/'+id+'/versions?limit=100');
  const version = page.items.find(v=>v.item_id===id && v.id===item.current_version_id);
  if (!['image/png','image/jpeg','image/webp','image/gif','image/avif'].includes(version?.media_type)) throw new Error('image');
  return item;
}
async function recordFile(ctx,button) {
  const id = button.dataset.recordFile;
  if (button.disabled || !recordImages(ctx.data).some(a=>a.id===id)) return;
  button.disabled = true;
  try {
    const item = await recordImageMeta(ctx,id,ctx.current);
    if (!ctx.current()) return;
    const link = document.createElement('a');
    link.className = 'btn sm2';
    link.href = '/v1/library/'+id+'/content?version='+item.current_version_id;
    link.textContent = '下载 · '+item.name;
    button.replaceWith(link);
  } catch {
    if (ctx.current()) { button.textContent = '图片不可用，重试'; button.disabled = false }
  }
}
function recordPicker(ctx,pane,active,close) {
  pane.innerHTML = `<h4>关联项目资料库图片</h4>
    <div class="wrap"><label>关联到<select class="field" name="subject"><option value="variant">当前变体</option><option value="idea">当前想法</option></select></label>
      <label style="flex:1;min-width:120px">文件夹或文件<select class="field" name="asset"></select></label></div>
    <div class="wrap"><button type="button" class="btn sm2" data-record-up>上一级</button>
      <button type="button" class="btn sm2" data-record-next>下一页</button>
      <button type="button" class="btn primary sm2" data-record-attach>关联图片</button>
      <button type="button" class="btn sm2" data-record-close>取消</button></div>
    <p class="small muted" data-edit-status role="status"></p>`;
  const status = pane.querySelector('[data-edit-status]'), select = pane.querySelector('[name=asset]');
  const target = pane.querySelector('[name=subject]'), submit = pane.querySelector('[data-record-attach]');
  const up = pane.querySelector('[data-record-up]'), next = pane.querySelector('[data-record-next]');
  const cancel = pane.querySelector('[data-record-close]');
  const path = [null], pages = [null];
  let files = new Map(), cursor = null, busy = false;
  cancel.onclick = close;
  function update() {
    select.disabled = target.disabled = busy;
    up.disabled = busy;
    up.style.display = path.length===1 && pages.length===1?'none':'';
    up.textContent = pages.length>1?'上一页':'上一级';
    next.style.display = cursor?'':'none';
    next.disabled = busy;
    const duplicate = recordImages(ctx.data).some(a=>a.from===target.value && a.id===select.value);
    submit.disabled = busy || duplicate || files.get(select.value)?.kind!=='file';
    if (!busy) status.textContent = duplicate?'图片已关联。':files.size?'选择文件夹可进入下一级，仅能关联本项目已有图片。':'当前目录没有可用文件。';
  }
  async function read() {
    if (busy || !active()) return;
    busy = true;
    cursor = null;
    files.clear();
    select.replaceChildren(new Option('请选择',''));
    update();
    status.textContent = '正在读取目录…';
    const parent = path.at(-1), params = new URLSearchParams({scope_id:ctx.scope,limit:'100'});
    if (parent) params.set('parent_id',parent);
    if (pages.at(-1)) params.set('cursor',pages.at(-1));
    try {
      const page = await API.get('/v1/library?'+params);
      if (!active()) return;
      for (const item of page.items) {
        if (item.scope_id!==ctx.scope || item.parent_id!==parent || item.deleted_at || !researchId(item.id) || path.includes(item.id)) continue;
        if (item.kind!=='folder' && !recordImageItem(item,ctx.scope)) continue;
        files.set(item.id,item);
        select.add(new Option((item.kind==='folder'?'文件夹 · ':'')+item.name,item.id));
      }
      if (researchId(page.next_cursor) && !pages.includes(page.next_cursor)) cursor = page.next_cursor;
      busy = false;
      update();
    } catch {
      if (active()) { busy=false; update(); status.textContent = '读取资料库失败，请取消后重试。' }
    }
  }
  target.onchange = update;
  select.onchange = ()=>{
    if (files.get(select.value)?.kind==='folder') {
      path.push(select.value); pages.splice(1); void read();
    } else update();
  };
  up.onclick = ()=>{ if (pages.length>1) pages.pop(); else if (path.length>1) path.pop(); void read() };
  next.onclick = ()=>{ if (cursor) { pages.push(cursor); void read() } };
  submit.onclick = async ()=>{
    const chosen = files.get(select.value), idea = target.value==='idea';
    if (!active() || busy || submit.disabled || !chosen) return;
    busy = cancel.disabled = true;
    update();
    status.textContent = '正在核实图片…';
    let verified = false;
    try {
      const item = await recordImageMeta(ctx,chosen.id,active);
      if (!active()) return;
      if (item.current_version_id!==chosen.current_version_id) throw new Error('version');
      verified = true;
      const saved = await API.post('/v1/research/'+(idea?'ideas/'+ctx.idea:'variants/'+ctx.id)+'/attachments',{asset_id:item.id});
      if (!researchId(saved.id)) throw new Error('attachment');
      if (active()) await loadRecord(ctx.el,'图片已关联。');
    } catch {
      if (!active()) return;
      busy = cancel.disabled = false;
      update();
      status.textContent = verified?'关联未确认，重新展开记录后再核对。':'文件已更改、不可用或并非支持的图片。';
      if (verified) {
        select.disabled = target.disabled = up.disabled = next.disabled = submit.disabled = true;
        cancel.textContent = '重新读取';
        cancel.onclick = ()=>void loadRecord(ctx.el);
      }
    }
  };
  void read();
}

/* Start a discussion or innovation round with a project bot from this record. The server builds
 * the brief (lineage, notes, graded results, codebase card) and posts it into a project chat the
 * bot belongs to; posting needs a recent sign-in confirmation. */
async function recordDiscuss(ctx,pane,active,close) {
  pane.innerHTML = uiState('loading', '正在读取项目 Bot 与项目会话…', {compact:true});
  let bots, chats;
  try {
    [bots, chats] = await Promise.all([API.get('/v1/bots'), API.get('/v1/conversations?limit=200')]);
    if (!active()) return;
    const projectBots = bots.filter(b=>grantBot(b,ctx.scope));
    const members = new Set(projectBots.map(b=>b.id));
    bots = projectBots.filter(b=>b.status==='active');
    chats = chats.filter(c=>researchId(c?.id) && c.kind==='project' && c.scope_id===ctx.scope &&
      !c.archived_at && Array.isArray(c.bot_ids) && c.bot_ids.every(id=>members.has(id)));
  } catch {
    if (active()) { pane.innerHTML = '<p class="small muted">无法读取项目 Bot。</p><button class="btn sm2">关闭</button>'; pane.querySelector('button').onclick = close }
    return;
  }
  const slug = esc(ctx.data.lineage.find(e=>e.id===ctx.id)?.slug || '');
  pane.innerHTML = `<h4>基于当前记录与 Bot 讨论 · ${slug}</h4>
    <div class="wrap"><label>Bot<select class="field" name="bot">${bots.map(b=>`<option value="${b.id}">${esc(b.name)}</option>`).join('')}</select></label>
      <label style="flex:1;min-width:140px">项目会话<select class="field" name="chat"></select></label></div>
    <div class="wrap">${[['为什么这一步提升/下降了？下一步改什么？','分析'],['基于数据集和网络结构，提出 3 个可实现的创新点，并说明改哪些模块。','创新'],['检查这条结论是否可靠：缺哪些对照、种子或基线？','核查']].map(([q,l])=>`<button type="button" class="btn sm2" data-q="${esc(q)}">${l}</button>`).join('')}</div>
    <textarea class="field" name="question" rows="4" maxlength="2000" style="width:100%" placeholder="想让 Bot 讨论什么"></textarea>
    <p class="small muted">Bot 会收到实验谱系、每步的依据与分析、分级对比和基准代码库的数据集/网络结构（不含源码）。</p>
    <div class="wrap"><button type="button" class="btn primary sm2" data-send>发送到会话</button><button type="button" class="btn sm2" data-cancel>取消</button>
      <span class="small muted" role="status" data-status></span></div>`;
  const bot = pane.querySelector('[name=bot]'), chat = pane.querySelector('[name=chat]');
  const question = pane.querySelector('[name=question]'), send = pane.querySelector('[data-send]'), status = pane.querySelector('[data-status]');
  const fill = () => {
    const mine = chats.filter(c=>c.bot_ids.includes(bot.value));
    chat.innerHTML = mine.map(c=>`<option value="${c.id}">${esc(c.title || '项目会话')}</option>`).join('');
    send.disabled = !mine.length || !bot.value;
    status.textContent = !bots.length ? '这个项目还没有可用 Bot。' : !mine.length ? '这个 Bot 还没有加入任何项目会话，请先在项目里创建一个会话。' : '';
  };
  bot.onchange = fill; fill();
  pane.querySelectorAll('[data-q]').forEach(b=>b.onclick=()=>{ question.value = b.dataset.q; question.focus() });
  pane.querySelector('[data-cancel]').onclick = close;
  send.onclick = async () => {
    if (!active() || send.disabled || !bots.some(b=>b.id===bot.value) ||
        !chats.some(c=>c.id===chat.value && c.bot_ids.includes(bot.value))) return;
    const text = question.value.trim();
    if (!text) { status.textContent = '请先写下要讨论的问题。'; return }
    send.disabled = true; status.textContent = '正在发送…';
    const body = {bot_id:bot.value, conversation_id:chat.value, question:text, variant_id:ctx.id};
    const post = () => API.post('/v1/research/ideas/'+ctx.idea+'/discuss',body);
    try {
      try { await post() } catch (err) {
        if (err.code!=='step_up_required') throw err;
        if (!active()) return;
        const confirmed = await stepUp();
        if (!active()) return;
        if (!confirmed) { send.disabled = false; status.textContent = '已取消。'; return }
        await post();
      }
      if (!active()) return;
      close();
      ctx.host.querySelector('[data-record-message]').textContent = '已发到项目会话，Bot 会基于这份记录回复。';
      toast('已开始与 Bot 讨论');
    } catch (err) {
      if (!active()) return;
      send.disabled = false;
      status.textContent = err.status===404 ? '会话或 Bot 已不可用，请刷新。' : '发送失败。';
    }
  };
}
