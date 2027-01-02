/* Project-local baseline registry. Values and export bytes always come from the server. */
let baselineState = null;
// val/mRecall_at_50_triplet 读作 mRecall@50 triplet；原名在悬停里。只差 @20/@50/@100 的是一组。
function metricName(k) { return String(k).replace(/^(val|valid|validation|eval|dev|test)[/._]/i,'').replace(/[_ -]at[_ -]?(?=\d)/gi,'@').replace(/_/g,' ') }
function metricFamily(k) { return metricName(k).replace(/@\d+/,'@K') }
// What the comparison module and the open record add; research.js fills it in.
const baselineLinks = {level:() => 1,placed:() => [],heads:() => [],against:{score:() => null,html:() => '',gap:() => ''},common:() => true,podium:() => () => '',tabs:() => '',ways:() => '',scale:() => '',way:() => '',paper:() => 'plain',family:() => '',named:k => metricName(k),head:() => null,edges:() => new Map(),chosen:() => false,value:() => null,current:() => null,picked:() => false,pick() {},load() {},paint() {}};
const baselineRules = {final:'最终结果',last:'最后一次',best_val:'最佳验证',step:'指定轮次'};
const baselineWarnings = {
  missing_value:'部分指标没有数值，导出时将留空或显示为 —。',
  mixed_eval_sets:'包含不同评测集，请确认是否可以直接比较。',
  different_steps:'各项指标取自不同轮次。',
  different_checkpoint_rules:'使用了不同的检查点选取规则。',
  unfinished_run:'包含未完成的运行，最终数值待更新。',
  reported_with_unfinished:'论文报告值与未完成的运行同时参与了比较。'
};
const baselineCurrent = s => !!s && s === baselineState && s.scope === liveResearchScope();
function liveBaselineReset() {
  if (baselineState?.phase === 'ready') keepResearch(baselineState.scope,'baseline',baselineState.rows);
  baselineState = null;
  liveBaselinePaint();
}
function liveBaselines() {
  return baselineCurrent(baselineState) ? baselineState.rows.slice() : [];
}
function baselineDraft() {
  return {source:'reproduced', method:'', citation:'', split:'', run:'', rule:'last',
    step:'', set:'val', pairs:[['','']], open:false, error:''};
}
function baselineSession(scope) {
  if (!scope || scope !== liveResearchScope()) return null;
  if (!baselineCurrent(baselineState)) {
    baselineState = {scope, rows:keptResearch(scope,'baseline') || [], phase:'idle', chosen:null, keys:null, format:'latex',
      options:{bold_best:true,underline_second:true}, folds:new Set(), form:baselineDraft(), evaluations:new Map()};
  }
  return baselineState;
}
function baselineValid(row,scope) {
  return row && row.scope_id === scope && researchId(row.id) &&
    ['reported','reproduced'].includes(row.source) && ['val','test'].includes(row.eval_set) &&
    typeof row.method === 'string' && typeof row.code === 'string' &&
    (!row.run_id || researchId(row.run_id)) && Object.hasOwn(baselineRules,row.checkpoint_rule) &&
    row.metrics && typeof row.metrics === 'object' && !Array.isArray(row.metrics) &&
    Object.values(row.metrics).every(Number.isFinite);
}
async function liveBaselineLoad(scope,refresh=false) {
  const s = baselineSession(scope);
  if (!s) return [];
  if (s.phase === 'loading') return s.pending;
  if (s.saving || (!refresh && s.phase === 'ready')) return liveBaselines();
  s.samples = new Map();
  s.phase = 'loading';
  s.preview = null;
  s.pending = (async () => {
    try {
      const rows = await API.get('/v1/research/baselines?scope=' + encodeURIComponent(scope));
      if (!baselineCurrent(s)) return [];
      if (!Array.isArray(rows) || !rows.every(r=>baselineValid(r,scope)) ||
          new Set(rows.map(r=>r.id)).size !== rows.length) throw new Error();
      s.rows = rows;
      s.phase = 'ready';
    } catch {
      if (!baselineCurrent(s)) return [];
      s.rows = [];
      s.phase = 'error';
    }
    liveBaselinePaint();
    liveBoardPaint();
    return liveBaselines();
  })();
  liveBaselinePaint();
  return s.pending;
}

function baselineRuns() {
  return liveResearchRuns().filter(r=>researchId(r.run_id) && researchId(r.variant_id) &&
    liveResearchVariant(r.variant_id)).map(r=>{
    const v = liveResearchVariant(r.variant_id);
    const sample = baselineState?.samples?.get(r.run_id);
    const extra = !Number.isSafeInteger(r.step) && sample ? sample : {};
    return {...r,...extra,name:v.idea+'/'+v.slug,slug:v.slug,title:v.title,family:v.family,side:v.side};
  });
}
// The archive can contain runs without a board widget. Only fetch keys for
// runs already resolved by the current project, never from an input or a citation.
async function baselineSample(s) {
  const samples=s.samples;
  if (s.sampling===samples) return;
  const table=baselineTable(s), missing=[...new Set([...table.selected,...baselinePage(s,table.rows).shown].map(r=>r.run))].filter(r=>r && !Number.isSafeInteger(r.step) && !samples.has(r.run_id)).slice(0,40);
  if (!missing.length) return;
  s.sampling=samples;
  const current=()=>baselineCurrent(s) && s.samples===samples;
  async function sample() {
    while (current() && missing.length) {
      const id=missing.shift().run_id;
      try {
        const rows=await API.get('/v1/experiments/'+id+'/metrics');
        if (!current()) return;
        if (!Array.isArray(rows) || !rows.every(m=>typeof m.key==='string' &&
            Number.isSafeInteger(m.last_step) && m.last_step>=0 && Number.isFinite(m.last_value))) throw new Error();
        const step=rows.reduce((n,m)=>Math.max(n,m.last_step),-1);
        const metrics=Object.fromEntries(rows.filter(m=>m.last_step===step).map(m=>[m.key,m.last_value]));
        samples.set(id,{step:step<0?null:step,metrics});
      } catch { if (current()) samples.set(id,false) }
    }
  }
  await Promise.all(Array.from({length:Math.min(4,missing.length)},sample));
  if (current()) { s.sampling=null; liveBaselinePaint() }
}
function baselineTable(s) {
  const runs = baselineRuns();
  const rows = s.rows.map(b=>({
    kind:'baseline',id:b.id,metrics:b.metrics,label:b.method+' ('+b.source+')',base:b,
    run:runs.find(r=>r.run_id===b.run_id)
  }));
  // Runs of real experiments, the best first as the overview ranks them. The table shows them in pages.
  const at = baselineLinks.placed(), place = r => (at.indexOf(r.variant_id) + 1 || 1e4) - (r.variant_id === baselineLinks.current() ? 1e5 : 0);
  const seen = new Set(), mine = runs.filter(r=>!r.side && (!at.length || at.includes(r.variant_id) && !seen.has(r.variant_id) && seen.add(r.variant_id))).sort((a,b)=>place(a)-place(b));
  for (const r of mine) rows.push({kind:'run',id:r.run_id,metrics:r.metrics || {},
    label:r.name+' · '+r.run_id.slice(0,8),run:r});
  // The same metric written in two ways is one column. A run needs its own spelling, a baseline does not.
  const plain = k => metricName(k).toLowerCase().replace(/[^a-z0-9]+/g,'');
  const known = new Map();
  for (const row of rows) for (const k of Object.keys(row.metrics)) if (row.kind==='run' || !known.has(plain(k))) known.set(plain(k),k);
  const level = k => baselineLinks.level(k), keys = [...known.values()].filter(k=>!/^(epoch|step)$/i.test(k) && baselineLinks.common(k)).sort((a,b)=>level(a)-level(b));
  const names = (metrics,key) => Object.hasOwn(metrics,key) ? metrics[key] : metrics[Object.keys(metrics).find(k=>plain(k)===plain(key))];
  const selected = rows.filter((row,i)=>s.chosen ? s.chosen.has(row.id) : i<Math.min(40,s.rows.length+12));
  const metrics = keys.filter((k,i)=>s.keys ? s.keys.has(k) : i<20);
  return {runs,rows,keys,selected,metrics,names,level};
}
// Baselines stay on every page; our own runs turn below them.
function baselinePage(s,rows) {
  const q=(s.q || '').trim().toLowerCase(), mine=rows.filter(r=>!r.base && (!q || [r.run.name,r.run.title,r.run.family].join(' ').toLowerCase().includes(q))), size=s.size || 10, pages=Math.ceil(mine.length/size) || 1, page=Math.min(s.page || 0,pages-1), from=page*size;
  return {shown:[...rows.filter(r=>r.base),...mine.slice(from,from+size)],page,pages,size,from,total:mine.length,q};
}
function baselinePager({page,pages,size,from,total,q}) {
  if (total<=10) return q && !total?'<p class="small muted">没有符合的实验</p>':'';
  const go=(n,text,off)=>`<button type="button" class="btn sm2" data-base-action="page" data-id="${n}" ${off?'disabled':''}>${text}</button>`;
  return `<nav class="bpages bopts" aria-label="实验翻页"><span class="small muted">第 ${from+1}–${Math.min(total,from+size)} 个，共 ${total} 个实验</span>${go(page-1,'上一页',!page)}
    <select class="field" name="page" aria-label="跳到哪一页">${Array.from({length:pages},(_,i)=>`<option value="${i}" ${i===page?'selected':''}>${i+1} / ${pages}</option>`).join('')}</select>${go(page+1,'下一页',page===pages-1)}
    <select class="field" name="size" aria-label="每页几个">${[10,20,50].map(n=>`<option value="${n}" ${n===size?'selected':''}>每页 ${n} 个</option>`).join('')}</select></nav>`;
}
function baselineSpec(table) {
  const {selected,metrics} = table;
  if (!selected.length || !metrics.length || selected.length>40 || metrics.length>20) return null;
  return {rows:selected.map(({kind,id,label,run})=>{
    const row = {kind,id,label:label.replace(/[\x00-\x1f]+/g,' ').slice(0,160)};
    if (kind==='run' && Number.isSafeInteger(run.step)) row.pick = 'step:'+run.step;
    return row;
  }),metrics:metrics.map(key=>({key,label:metricName(key)}))};
}
function baselineExport(s) {
  const spec = baselineSpec(baselineTable(s));
  if (!spec) return null;
  return {scope:s.scope,spec,format:s.format,options:{...s.options}};
}
function baselinePreview(s) {
  const p = s.preview, valid = p?.text && !p.error;
  const note = !p ? '请勾选 1–40 行、1–20 个指标。' : p.error ? '导出失败，请检查所选指标后重试。' : p.text || '正在生成对比表…';
  return (p?.warnings || []).map(w=>`<p class="bwarn">${Object.hasOwn(baselineWarnings,w) ? baselineWarnings[w] : '请检查对比表来源。'}</p>`).join('') +
    `<div class="bcode"><button class="btn sm2 bcopy" data-base-action="copy" ${valid?'':'disabled'}>${ic('copy',14)}复制</button><pre data-base-output>${esc(note)}</pre></div>
    <div class="bopts">${p?.error?'<button class="btn sm2" data-base-action="retry">重试</button>':''}
    <button class="btn sm2" data-base-action="snapshot" ${!valid || s.freezing?'disabled':''}>${s.freezing?'正在保存…':'存为快照'}</button></div>`;
}
async function baselineRequest(s) {
  const body = baselineExport(s);
  if (!body) { s.preview = null; return }
  const key = JSON.stringify(body);
  if (s.preview?.key === key) return;
  const p = s.preview = {key};
  try {
    const result = await API.post('/v1/research/exports/table',body);
    if (typeof result.text !== 'string' || !result.text || !Array.isArray(result.warnings)) throw new Error();
    p.text = result.text;
    p.warnings = result.warnings;
  } catch { p.error = true }
  if (!baselineCurrent(s) || s.preview !== p) return;
  for (const target of document.querySelectorAll('[data-base-preview]')) target.innerHTML = baselinePreview(s);
}
async function baselineUsePreview(s,action,host) {
  const p = s.preview, body = baselineExport(s);
  if (!p?.text || p.key !== JSON.stringify(body)) { liveBaselinePaint(); return }
  if (action === 'copy') {
    try {
      await navigator.clipboard.writeText(p.text);
      if (baselineCurrent(s)) toast('已复制对比表');
    } catch {
      if (!baselineCurrent(s) || s.preview !== p) return;
      const pre = host.querySelector('[data-base-output]');
      if (pre) window.getSelection()?.selectAllChildren(pre);
      toast('复制不可用，请按 Ctrl/⌘+C');
    }
    return;
  }
  if (s.freezing) return;
  s.freezing = true;
  liveBaselinePaint();
  try {
    const snap = await API.post('/v1/research/snapshots',{scope:s.scope,kind:'table',spec:body.spec});
    if (snap.scope_id !== s.scope || !researchId(snap.id)) throw new Error();
    if (baselineCurrent(s)) toast('已保存对比表快照');
  } catch { if (baselineCurrent(s)) toast('快照保存失败，请刷新后重试') }
  finally { s.freezing=false; if (baselineCurrent(s)) liveBaselinePaint() }
}

function liveRegisterRun(id,step=null) {
  const s = baselineSession(liveResearchScope());
  if (!s) return;
  const run = baselineRuns().find(r=>r.run_id===id);
  if (!run) { toast('当前项目找不到这次运行'); return }
  s.form = {...baselineDraft(), open:true, run:id, method:run.name,
    rule:Number.isSafeInteger(step)?'step':'last', step:step??''};
  openPanel('base');
  renderMain();
  document.querySelector('[data-live-baseline] .breg')?.scrollIntoView({block:'nearest'});
}
async function baselineEvaluations(s,run) {
  const id = run.variant_id;
  if (s.evaluations.has(id)) return;
  s.evaluations.set(id,null);
  liveBaselinePaint();
  try {
    const rows = await API.get('/v1/research/test-evals?variant_id='+id);
    if (!Array.isArray(rows) || !rows.every(e=>e.variant_id===id)) throw new Error();
    s.evaluations.set(id,rows.filter(e=>researchId(e.id) && e.state==='done' &&
      e.superseded_by===null && e.decided_at && e.executed_at));
  } catch { s.evaluations.set(id,false) }
  if (baselineCurrent(s)) liveBaselinePaint();
}
function baselineEval(s,run) {
  const rows = run && s.evaluations.get(run.variant_id);
  return rows && rows.find(e=>e.run_id===run.run_id);
}
function baselinePayload(s) {
  const f=s.form, method=f.method.trim();
  if (!method || !['val','test'].includes(f.set)) return null;
  const body={scope:s.scope,source:f.source,method,split:f.split.trim(),eval_set:f.set};
  if (f.source==='reported') {
    if (!f.citation.trim()) return null;
    const pairs=new Map();
    for (const [key,value] of f.pairs) {
      const k=key.trim(), v=value.trim();
      if (!k && !v) continue;
      if (!k || !v || pairs.has(k) || !Number.isFinite(Number(v)) || k.length>160) return null;
      pairs.set(k,Number(v));
    }
    return {...body,citation:f.citation.trim(),metrics:Object.fromEntries(pairs)};
  }
  const run=baselineRuns().find(r=>r.run_id===f.run);
  if (!run || f.source!=='reproduced') return null;
  body.run_id=run.run_id;
  if (f.set==='test') {
    const evaluation=baselineEval(s,run);
    if (!evaluation) return null;
    body.test_eval_id=evaluation.id;
    const checkpoint=evaluation.checkpoint;
    body.checkpoint_rule=checkpoint?.rule==='step_n' ? 'step' : checkpoint?.rule;
    if (!['step','last','best_val'].includes(body.checkpoint_rule)) return null;
    if (Number.isSafeInteger(checkpoint.step) && checkpoint.step>=0) body.step=checkpoint.step;
    else if (body.checkpoint_rule==='step') return null;
  } else {
    if (!['last','best_val','step'].includes(f.rule)) return null;
    body.checkpoint_rule=f.rule;
    if (f.rule==='step') {
      if (!/^\d{1,12}$/.test(f.step)) return null;
      body.step=Number(f.step);
    }
  }
  return body;
}
async function baselineSubmit(s) {
  if (s.phase!=='ready' || s.saving) return;
  const body=baselinePayload(s);
  if (!body) {
    s.form.error='请检查方法名、出处、轮次与指标，指标名不能重复。';
    liveBaselinePaint();
    return;
  }
  s.saving=true;
  s.form.error='';
  liveBaselinePaint();
  try {
    const saved=await API.post('/v1/research/baselines',body);
    if (!baselineCurrent(s)) return;
    if (!baselineValid(saved,s.scope) || saved.source!==body.source ||
        (body.run_id && saved.run_id!==body.run_id)) throw new Error();
    s.rows=[...s.rows.filter(b=>b.id!==saved.id),saved];
    s.chosen?.add(saved.id);
    s.form=baselineDraft();
    s.preview=null;
    toast('已登记基线 '+saved.code);
  } catch (error) {
    s.form.error=error?.status===409?'登记冲突，请刷新后重试。':'登记失败，请核对出处和指标后重试。';
  } finally {
    s.saving=false;
    if (baselineCurrent(s)) { liveBaselinePaint(); liveBoardPaint() }
  }
}
function baselineForm(s,runs) {
  const f=s.form, paper=f.source==='reported', run=runs.find(r=>r.run_id===f.run);
  const radio=(source,label)=>`<label><input type="radio" name="source" value="${source}" ${source===f.source?'checked':''}>${label}</label>`;
  const option=(value,label,current)=>`<option value="${esc(value)}" ${value===current?'selected':''}>${esc(label)}</option>`;
  const field=(key,title,max,required=false)=>`<label>${title}<input class="field" name="${key}" maxlength="${max}" value="${esc(f[key])}" ${required?'required':''}></label>`;
  let controls='', ready=true;
  if (paper) {
    controls=field('citation','原文出处',500,true)+f.pairs.map(([key,value],i)=>`<div class="bmets">
      <label>指标名<input class="field" data-key="${i}" maxlength="160" value="${esc(key)}"></label>
      <label>数值<input class="field" data-value="${i}" inputmode="decimal" value="${esc(value)}"></label></div>`).join('')+
      (f.pairs.length<200?'<button type="button" class="link" data-base-action="add">＋ 添加指标</button>':'');
  } else {
    controls=`<label>运行<select class="field" name="run" required><option value="">${runs.length?'选择运行':'请先在实验记录中打开一项运行'}</option>
      ${runs.map(r=>option(r.run_id,r.name+' · '+r.run_id.slice(0,8),f.run)).join('')}</select></label>`;
    ready=!!run;
    if (f.set==='val') {
      controls+=`<label>轮次<select class="field" name="rule">${['last','best_val','step'].map(k=>option(k,baselineRules[k],f.rule)).join('')}</select></label>`+
        (f.rule==='step'?field('step','指定轮次',12,true):'')+
        '<span class="small muted">指标将从运行记录中自动读取。</span>';
    } else if (run) {
      const e=baselineEval(s,run), rows=s.evaluations.get(run.variant_id);
      ready=!!e;
      controls+=`<span class="small muted">${e?'已完成测试集评测 · '+e.id.slice(0,8):
        rows===false?'评测读取失败':!rows?'正在读取评测…':'尚无经批准且已完成的测试集评测'}</span>
        <button type="button" class="link" data-base-action="eval">刷新评测</button>`;
    }
  }
  return `<details class="breg" ${f.open?'open':''}><summary>${ic('plus',14)} 登记新基线</summary>
    <form class="bform" data-base-form ${s.saving?'inert':''}>
      <fieldset><legend class="small muted">来源</legend>${radio('reproduced','从我们的运行登记')}${radio('reported','从论文表格登记')}</fieldset>
      ${field('method','方法名',120,true)}${field('split','划分',120)}
      <label>评测集<select name="set" class="field">${option('val','验证集',f.set)}${option('test','测试集',f.set)}</select></label>
      ${controls}${f.error?`<p role="alert" class="bwarn">${esc(f.error)}</p>`:''}
      <button class="btn primary sm2" type="submit" ${!ready || s.saving?'disabled':''}>${s.saving?'登记中…':'登记'}</button></form></details>`;
}

function baselineContent() {
  if (!liveResearchScope()) return uiState('pick','请先选择科研项目。',{icon:'flask'});
  const s=baselineState;
  const reload='<button class="btn sm2" data-base-action="refresh">刷新</button>';
  if (!baselineCurrent(s) || !s.rows.length && ['loading','idle'].includes(s.phase)) return uiState('loading','正在读取基线…',{lines:4});
  if (s.phase==='error') return '<div class="qhead">基线读取失败。'+reload+'</div>';
  const {rows,keys,selected,metrics,runs,names,level}=baselineTable(s);
  const current=liveBoardBaselineId();
  // The metrics that matter first; every other group is a choice away.
  const of=f=>f.split('@K ')[1] || f.replace(/^(non|all)-/,'');
  const low=ks=>Math.min(...ks.map(level));
  const at=k=>+(/@(\d+)/.exec(metricName(k))?.[1] || 0);
  const sets=[...keys.reduce((m,k)=>m.set(metricFamily(k),[...m.get(metricFamily(k)) || [],k]),new Map())].map(([f,ks])=>[f,ks.sort((a,b)=>at(a)-at(b))]).sort(([a,x],[b,y])=>low(x)-low(y) || of(a).localeCompare(of(b)));
  const heads=baselineLinks.heads(), few=!heads.length && keys.length<=6, shown=sets.find(([f])=>f===s.family) || !heads.length && sets[0], cols=few?keys:shown?shown[1].slice(0,8):heads;
  const head=!shown && baselineLinks.head(), edge=head?baselineLinks.edges():new Map(), own4=baselineLinks.heads(true);
  const value=(row,k)=>row.kind==='run' && baselineLinks.value(row.id,k) || names(row.metrics,k);
  const best=new Map(cols.map(k=>[k,baselineLinks.podium(k,rows.map(r=>value(r,k)))]));
  const from=b=>b.source==='reported'?'论文报告':'我们复现';
  // A baseline is a card: what it is, its numbers, who passed it. Where the numbers come from is folded away.
  const card=({id,base:b,run})=>{
    const has=k=>Number.isFinite(names(b.metrics,k)), key=own4.filter(has), own=(key.length?key:keys.filter(has)).slice(0,8), about=[Number.isSafeInteger(b.step)?'第 '+b.step+' 轮':baselineRules[b.checkpoint_rule],b.eval_set==='test'?'测试集':'验证集',b.split].filter(Boolean).join(' · ');
    return `<article class="bcard${id===current?' on':''}"><header><button type="button" class="kbid" data-ref="${esc(b.code)}" data-kind="baseline" data-id="${b.id}">${esc(b.code)}</button><b>${esc(b.method)}</b><span class="pill2${b.source==='reported'?'':' run'}">${from(b)}</span></header>
      <dl>${own.map(k=>`<div title="${esc(k)}"><dt>${esc(baselineLinks.named(k))}</dt><dd class="num">${fmtN(names(b.metrics,k),2)}</dd></div>`).join('') || '<div><dt>还没有指标</dt></div>'}</dl>
      <p class="small" data-lab-beat="${id}"></p>
      <footer>${id===current?'<span class="pill2 queue">参照基线</span>':`<button type="button" class="btn sm2" data-base-action="board" data-id="${id}">设为参照基线</button>`}<button type="button" class="btn sm2" data-lab-open="pair" data-a="b:${id}">逐项对比</button></footer>
      <details class="bfrom" data-base-fold="${id}"><summary>出处</summary><p>${esc(about)}</p><p>${b.citation?esc(b.citation):''}${run?`<button type="button" class="link" data-base-action="variant" data-id="${run.variant_id}">${esc(run.name)} · ${esc(run.run_id.slice(0,8))}</button>`:''}</p></details></article>`;
  };
  // With a baseline chosen, everything here is measured against it; without one, against the control.
  const chief=heads.length && rows.find(r=>r.base && r.id===current)?.base, versus=baselineLinks.against;
  if (chief) { const s=new Map(rows.map(r=>[r,r.base?Infinity:versus.score(r.id) ?? -1e9])); rows.sort((a,b)=>s.get(b)===s.get(a)?0:s.get(b)-s.get(a)) }
  const paged=baselinePage(s,rows), paper=baselineLinks.paper()!=='plain', ticked=new Set(selected.map(r=>r.id));
  const rowHtml=row=>{
    const {id,base:b,run}=row, step=!b && !Number.isFinite(baselineLinks.value(id,cols[0])) && Number.isSafeInteger(run.step)?'第 '+run.step+' 轮 · 验证集':'';
    return `<tr ${run?`data-lab-row="${run.variant_id}"`:''} class="${b?'base':''}${id===current?' on':''}${run && !b && run.variant_id===baselineLinks.current()?' sel':''}"><th scope="row" class="bname"><input type="checkbox" data-base-row="${id}" ${(paper?baselineLinks.picked((b?'b:':'r:')+id):ticked.has(id))?'checked':''} aria-label="放进论文表" title="放进论文表"> ${b?`<span class="kbid">${esc(b.code)}</span> ${esc(b.method)}`:`${baselineLinks.family(run.family)}<button type="button" class="link" data-base-action="variant" data-id="${run.variant_id}">${esc(baselineLinks.family(run.family) && run.slug || run.name)}</button>${run.end_reason==='finished'?'':' <small class="muted">未跑完</small>'}`}${step?`<div class="small muted">${step}</div>`:''}</th>
      <td>${b?`<span class="small muted">${from(b)}</span>`:chief?versus.html(id):`<span data-lab-gain="${run.variant_id}"></span>`}</td>
      ${cols.map(k=>{ const v=value(row,k); return `<td class="r num ${edge.get(k)||''}" title="${esc(k)}${Number.isFinite(v)?' '+v:''}"><span class="nv ${best.get(k)(v)}">${Number.isFinite(v)?fmtN(v,2):'—'}</span>${chief && !b?versus.gap(id,k):''}</td>` }).join('')}<td class="r"><button type="button" class="link" data-lab-open="pair" data-a="${b?'b':'r'}:${id}">对比</button></td></tr>`;
  };
  const option=(key,name)=>`<label class="chk"><input type="checkbox" data-base-option="${key}" ${s.options[key]?'checked':''}> ${name}</label>`;
  const keyRow=([f,ks])=>`<div role="group" aria-label="${esc(f)}"><span title="${esc(f)}">${esc(f.replace('@K',''))}</span>${ks.map(k=>`<label class="bkey" title="${esc(k)}"><input type="checkbox" data-base-key="${keys.indexOf(k)}" ${metrics.includes(k)?'checked':''}>${esc(ks.length>1&&/@\d+/.exec(metricName(k))?.[0]||(ks.length>1?metricName(k):'选用'))}</label>`).join('')}</div>`;
  const main=sets.filter(x=>low(x[1])<2), less=sets.filter(x=>low(x[1])>1), cards=rows.filter(r=>r.base);
  return `<div class="qhead" style="padding:0"><b>基线登记</b><span class="small muted">参照基线在看板、实验记录和这里通用</span><span style="flex:1"></span><button type="button" class="btn sm2" data-lab-open="all" data-on="${rows.slice(0,6).map(r=>r.kind==='run'?'r:'+r.id:'b:'+r.id).join(',')}" ${rows.length?'':'disabled'}>${ic('chart',14)}全部指标</button>${reload}</div>
    ${[...s.samples.values()].includes(false)?'<p class="bwarn">部分运行的指标读取失败，请刷新重试。</p>':''}
    ${cards.length?`<div class="bcards">${cards.map(card).join('')}</div>`:uiState('empty','本项目还没有基线。',{icon:'flag',hint:'从下方表单登记论文报告值或我们复现的运行。'})}
    ${baselineForm(s,runs)}
    ${rows.length?`<section class="bmine"><div class="bexph"><b>和我们的结果放在一起</b><span class="small muted">勾选的进下面的论文表</span><input class="field" type="search" name="q" value="${esc(s.q || '')}" placeholder="找实验" aria-label="找实验">${few?'':`<label class="bfam">指标<select class="field" name="family">${heads.length?`<option value="">${head?'按分组':baselineLinks.chosen()?'自选指标':'重点指标'}</option>`:''}${sets.map(([f,ks])=>`<option value="${esc(f)}" ${f===shown?.[0]?'selected':''}>${esc(f.replace('@K',''))}${ks.length>1?'（'+ks.length+' 项）':''}</option>`).join('')}</select></label>`}${heads.length?baselineLinks.ways()+'<button type="button" class="btn sm2" data-lab-pick>选指标</button>':''}</div>
    ${heads.length?baselineLinks.tabs():''}<div class="tbl${head?' tabled':''}"><table class="ptab btab"><thead>${head?head.top:''}<tr><th scope="col">方法</th><th scope="col">${chief?'综合分<small> 比 '+esc(chief.code)+'</small>':heads.length?'综合分<small> 比对照</small>':''}</th>
    ${head?head.cells:cols.map(k=>`<th scope="col" class="r" title="${esc(k)}">${esc(shown && !few && cols.length>1 && /@\d+/.exec(metricName(k))?.[0] || metricName(k))}</th>`).join('')}<th></th></tr></thead>
    <tbody>${paged.shown.map(rowHtml).join('')}</tbody></table></div>
    ${baselinePager(paged)}
    <p class="small muted">${heads.length?`我们的数取${baselineLinks.way()==='best'?'主指标最高的那一轮，整行同一轮':'每次运行后段的平均'}，和看板总览一样；基线是它登记的数。底色是这一列最高，下划线是第二高，所有页一起比。${chief?baselineLinks.scale():''}`:''}</p></section>`:''}
    ${baselineLinks.paper()!=='plain'?'<section class="bpaper"><div class="bexph"><b>导出论文表</b><span class="small muted">看到的就是导出的</span></div><div data-paper-host></div></section>':`<details class="bexp" data-base-fold="export"><summary><b>导出论文对比表</b><span class="small muted">已选 ${selected.length} 行、${metrics.length} 个指标（最多 20 个）</span></summary>
    <div class="bopts"><div class="seg2" style="flex-wrap:wrap;max-width:100%">${[['latex','LaTeX'],['markdown','Markdown'],['csv','CSV']].map(([k,l])=>`<button aria-pressed="${s.format===k}" data-base-action="format" data-id="${k}">${l}</button>`).join('')}</div>
      ${option('bold_best','最优加粗')}${option('underline_second','次优下划线')}</div>
      <div class="bkeys">${main.map(keyRow).join('')}</div>${less.length?`<details class="labminor" data-base-fold="less"><summary>次要指标</summary><div class="bkeys">${less.map(keyRow).join('')}</div></details>`:''}
      <div data-base-preview>${baselinePreview(s)}</div></details>`}`;
}
function liveBaselinePanel() {
  return `<div class="bwrap" data-live-baseline>${baselineContent()}</div>`;
}
function liveBaselinePaint() {
  const hosts=document.querySelectorAll('[data-live-baseline]');
  if (!hosts.length) return;
  const s=baselineState;
  if (baselineCurrent(s) && s.phase==='ready') {
    void baselineSample(s);
    if (baselineLinks.paper()!=='plain') { /* The paper table asks for itself. */ }
    else if (s.sampling===s.samples) s.preview={};
    else void baselineRequest(s);
  }
  if (s?.typing) return;
  for (const host of hosts) {
    // Where the reader was: the place in the wide table and the word being typed.
    const x=host.querySelector('.bmine .tbl')?.scrollLeft, on=document.activeElement, at=on?.name==='q' && host.contains(on) && on.selectionStart;
    host.innerHTML=baselineContent();
    baselineBindHost(host,s);
    if (x) host.querySelector('.bmine .tbl')?.scrollTo(x,0);
    const q=Number.isInteger(at) && host.querySelector('[name=q]');
    if (q) { q.focus({preventScroll:true}); q.setSelectionRange(at,at) }
  }
  baselineLinks.paint();
}
function baselineBindHost(host,s) {
  const valid=()=>baselineCurrent(s) && host.isConnected;
  for (const d of host.querySelectorAll('[data-base-fold]')) { d.open=!!s?.folds.has(d.dataset.baseFold); d.ontoggle=()=>{ if (valid() && d.isConnected) s.folds[d.open?'add':'delete'](d.dataset.baseFold) } }
  const details=host.querySelector('.breg');
  if (details) details.ontoggle=()=>{ if (valid() && details.isConnected) s.form.open=details.open };
  const form=host.querySelector('[data-base-form]');
  if (form) {
    form.oninput=({target:t})=>{
      if (!valid() || s.saving) return;
      if (['method','split','citation','step'].includes(t.name)) s.form[t.name]=t.value;
      if (t.dataset.key!==undefined) s.form.pairs[t.dataset.key][0]=t.value;
      if (t.dataset.value!==undefined) s.form.pairs[t.dataset.value][1]=t.value;
    };
    form.onsubmit=event=>{
      event.preventDefault();
      if (valid() && form.isConnected) return baselineSubmit(s);
    };
  }
  const find=e=>{
    if (e.target.name!=='q' || !valid()) return;
    s.q=e.target.value; s.page=0;
    // Letters of an unfinished Chinese word are not a search yet.
    s.typing=e.type==='input' && e.isComposing;
    liveBaselinePaint();
  };
  host.oninput=find;
  host.addEventListener('compositionend',find,{signal:(baselineBindHost.stop?.abort(),baselineBindHost.stop=new AbortController()).signal});
  host.onchange=({target:t})=>{
    if (!valid() || s.phase!=='ready') return;
    const table=baselineTable(s), d=t.dataset;
    if (t.name==='page' || t.name==='size') { s.page=t.name==='page'?+t.value:0; if (t.name==='size') s.size=+t.value; return liveBaselinePaint() }
    if (t.name==='family') { s.family=t.value; return liveBaselinePaint() }
    if (['run','rule','set','source'].includes(t.name)) {
      const f=s.form;
      f.open=true;
      f[t.name]=t.value;
      f.error='';
      const run=table.runs.find(r=>r.run_id===f.run);
      if (run && !f.method && t.name==='run') f.method=run.name;
      if (run && f.set==='test' && f.source==='reproduced') void baselineEvaluations(s,run);
    } else if (d.baseRow && baselineLinks.paper()!=='plain') {
      return baselineLinks.pick((table.rows.find(r=>r.id===d.baseRow)?.base?'b:':'r:')+d.baseRow,t.checked);
    } else if (d.baseRow) {
      s.chosen??=new Set(table.selected.map(r=>r.id));
      s.chosen[t.checked?'add':'delete'](d.baseRow);
    } else if (d.baseKey!==undefined) {
      s.keys??=new Set(table.metrics);
      s.keys[t.checked?'add':'delete'](table.keys[d.baseKey]);
    } else if (Object.hasOwn(s.options,d.baseOption)) s.options[d.baseOption]=t.checked;
    else return;
    liveBaselinePaint();
  };
  host.onclick=async event=>{
    const button=event.target.closest('[data-base-action]');
    // Another group of metrics replaces the single one chosen here.
    if (event.target.closest('[data-lab-table]')) s.family='';
    if (!valid() || !button || button.disabled) return;
    const {baseAction:action,id}=button.dataset;
    if (action==='refresh') return liveBaselineLoad(s.scope,true);
    if (s.phase!=='ready') return;
    if (action==='variant' && baselineRuns().some(r=>r.variant_id===id)) return liveResearchOpenVariant(id);
    if (action==='board' && s.rows.some(b=>b.id===id)) {
      button.disabled=true;
      try { await liveBoardSetBaseline(id) }
      catch { if (valid()) toast('无法设置看板基线') }
      finally { if (valid()) liveBaselinePaint() }
      return;
    }
    if (action==='page') s.page=+id;
    if (action==='format' && ['latex','markdown','csv'].includes(id)) s.format=id;
    if (action==='add' && s.form.pairs.length<200) s.form.pairs.push(['','']);
    if (action==='eval') {
      const run=baselineRuns().find(r=>r.run_id===s.form.run);
      if (!run) return;
      s.evaluations.delete(run.variant_id);
      return baselineEvaluations(s,run);
    }
    if (action==='retry') s.preview=null;
    if (action==='copy' || action==='snapshot') return baselineUsePreview(s,action,host);
    liveBaselinePaint();
  };
}
function liveBaselineBind() {
  if (!document.querySelector('[data-live-baseline]')) return;
  const s=baselineSession(liveResearchScope());
  baselineLinks.load();
  if (s?.phase==='idle') void liveBaselineLoad(s.scope);
  else liveBaselinePaint();
}
