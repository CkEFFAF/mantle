/* Frozen research workspace. Only the bootstrapped account's active research projects
 * are selectable. Each switch owns its requests, queue draft and report cache. */
const researchProjects = new Map();
const researchId = value => typeof value === 'string' && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(value);
const researchLabels = { idea:'想法', active:'推进中', concluded:'已结论', abandoned:'已放弃', ready:'已就绪', queued:'排队', running:'运行中', done:'已完成' };
const researchState = status => ({running:'run',queued:'queue',concluded:'done',done:'done',abandoned:'fail'})[status] || 'idea';
const researchStatus = status => `<span class="pill2 ${researchState(status)}">${esc(researchLabels[status] || '未知')}</span>`;
let researchCurrent = null, researchIndex = 0, researchIndexError = false, researchMore = false;
function liveResearchScope() { return researchCurrent?.scope || '' }
// Side jobs (运维) pile up by the hundred: last in the list, newest first, a few at a time.
const researchSide = i => i.tags.includes('运维');
const researchCut = (i,rows) => researchSide(i) ? rows.filter((v,n) => n < (researchCurrent.older || 8) || v.id === researchCurrent.variant) : rows;
const researchOlder = (all,shown,i) => all.length > shown.length ? `<button class="link small xolder" data-research-older>更早的 ${all.length - shown.length} 条</button>` : i.archived ? `<button class="link small xolder" data-research-older="past">已归档 ${i.archived} 条</button>` : '';
// An idea and its variants are one family: the same coloured label on every page. Ids grow with time, so a
// new idea never changes the colour of an older one; neighbours stand far apart on the colour wheel.
let researchHues = null;
function researchFamily(ideaId) {
  const ideas = researchCurrent?.ideas, i = ideas?.get(ideaId);
  if (!i) return '';
  if (researchHues?.of !== ideas) researchHues = {of:ideas,at:new Map([...ideas.keys()].sort().map((id,n) => [id,Math.round(n * 137.5) % 360]))};
  return `<span class="fam4" style="--h:${researchHues.at.get(ideaId)}" title="${esc(i.title)}">${esc(i.slug)}</span>`;
}
function liveResearchVariant(id) {
  const v = researchCurrent?.variants.get(id);
  const i = v && researchCurrent.ideas.get(v.idea_id);
  return v ? {idea:i.slug, family:v.idea_id, slug:v.slug, title:v.title, side:researchSide(i)} : null;
}
function liveResearchOpenVariant(id) {
  const state = researchCurrent, v = state?.variants.get(id);
  if (!v) { toast('当前项目中找不到此变体'); return }
  // Under a full screen the record's own panel is out of sight: a window over it shows the record.
  if (S.fs ? S.fs !== 'exprec' : S.maxG && !document.querySelector('[data-live-archive]')) return void boardViews().then(b => b.lab.record(id),() => toast('没有加载出来，请重试'));
  state.selected = v.idea_id;
  state.variant = id;
  S.xopen[v.idea_id] = true;
  S.browse.exp = false;
  if (S.ws !== 'research') { S.ws = 'research'; render() }
  openPanel('exprec');
  renderMain();
  void researchLoadRuns(state, id);
}
function researchReset() {
  const last = researchCurrent;
  if (last && !last.error && last.ideas.size) keepResearch(last.scope, 'archive', last);
  liveResearchSubscriptionReset();
  liveGpuReset();
  researchCurrent = null;
  void liveProjectBots();
  S.xq.exp = ''; S.xf = 'all'; S.xopen = {}; S.browse.exp = false;
  WS.research.title = '科研';
  liveNoticesReset();
  liveRulesReset();
  liveQueueReset(); liveReportReset(); liveLibraryReset(); liveDraftReset(); liveBoardReset(); liveBaselineReset();
}
async function liveResearchStart() {
  const index = ++researchIndex;
  const parent = 'user:' + LIVE.uid + '/domain:research';
  const project = id => typeof id === 'string' && id.startsWith(parent + '/project:') &&
    /^[a-z0-9][a-z0-9-]{0,63}$/.test(id.slice(parent.length + 9));
  const hub = LIVE.hub.research;
  const options = new Map();
  researchIndexError = false;
  if (LIVE.scope.research === parent) {
    const cursors = new Set();
    try {
      let cursor = '';
      do {
        const params = new URLSearchParams({parent,limit:'100'});
        if (cursor) params.set('cursor',cursor);
        const page = await API.get('/v1/scopes?' + params);
        if (index !== researchIndex) return;
        for (const row of page.items) {
          if (row.kind === 'project' && row.parent_id === parent && row.status === 'active' &&
              row.owner_kind === 'user' && row.owner_id === LIVE.uid && project(row.id)) {
            options.set(row.id, row.title || row.id.split(':').pop());
          }
        }
        cursor = page.next_cursor;
        if (cursor && cursors.has(cursor)) throw new Error('cursor');
        cursors.add(cursor);
      } while (cursor);
    } catch {
      if (index !== researchIndex) return;
      options.clear();
      researchIndexError = true;
      // A fresh bootstrap also proves membership of the workspace's own hub.
      if (project(hub)) options.set(hub,'科研项目');
    }
  }
  if (index !== researchIndex) return;
  const prior = liveResearchScope();
  researchProjects.clear();
  options.forEach((label,id) => researchProjects.set(id,label));
  const scope = options.has(prior) ? prior : options.has(hub) ? hub : options.keys().next().value;
  if (scope) await researchSelect(scope);
  else {
    researchReset();
    if (S.ws === 'research') { renderTop(); renderMain() }
  }
}
async function researchSelect(scope) {
  if (!researchProjects.has(scope)) return;
  researchReset();
  const kept = keptResearch(scope, 'archive');
  const state = researchCurrent = {
    scope, loading:!kept, ideas:kept?.ideas || new Map(), variants:kept?.variants || new Map(),
    runs:new Map([...kept?.runs || []].filter(([,rows]) => rows)), summaries:new Map(), events:new Map(kept?.events || []), opened:new Set(),
    selected:kept?.selected, variant:kept?.variant, old:new Set(kept?.runs.keys()),
  };
  if (kept?.selected) S.xopen[kept.selected] = true;
  WS.research.title = researchProjects.get(scope);
  void liveProjectBots();
  if (S.ws === 'research') { renderTop(); renderMain() }
  void liveQueueLoad(scope);
  await researchLoadArchive(state);
}
async function researchLoadArchive(state, paint = renderMain) {
  const revision = state.revision = (state.revision || 0) + 1;
  // Known records stay on screen while they are read again.
  state.loading = !state.ideas.size; state.error = false; state.code = null; state.codeOrigin = null;
  liveCodePaint();
  try {
    const result = await API.get('/v1/research/ideas?scope=' + encodeURIComponent(state.scope) + (state.past ? '&archived=true' : ''));
    if (researchCurrent !== state || revision !== state.revision) return;
    const ideas = new Map(), variants = new Map();
    for (const idea of result.sort((a,b) => researchSide(a) - researchSide(b))) {
      if (!researchId(idea.id) || idea.scope_id !== state.scope || ideas.has(idea.id)) throw new Error('idea');
      if (researchSide(idea)) idea.variants.reverse().sort((a,b) => (b.status === 'running') - (a.status === 'running'));
      ideas.set(idea.id,idea);
      for (const v of idea.variants) {
        if (!researchId(v.id) || v.idea_id !== idea.id || variants.has(v.id)) throw new Error('variant');
        variants.set(v.id,v);
      }
    }
    state.ideas = ideas; state.variants = variants;
    if (!ideas.has(state.selected)) state.selected = ideas.keys().next().value;
    const idea = ideas.get(state.selected);
    if (idea) {
      S.xopen[idea.id] = true;
      if (variants.get(state.variant)?.idea_id !== idea.id) state.variant = idea.variants[0]?.id;
    } else state.variant = null;
  } catch (error) {
    if (researchCurrent !== state || revision !== state.revision) return;
    if (state.ideas.size && passing(error)) {
      state.loading = false;
      toast('实验记录更新失败，显示的是上次读到的内容');
      return;
    }
    state.error = true; state.ideas.clear(); state.variants.clear(); state.runs.clear(); state.variant = null;
  }
  for (const id of state.runs.keys()) if (!state.variants.has(id)) state.runs.delete(id);
  state.old = new Set(state.runs.keys()); state.summaries.clear(); state.loading = false;
  if (S.ws === 'research') paint();
  if (state.variant) void researchLoadRuns(state,state.variant);
}
// One variant or a list of at most 50, in one request.
async function researchLoadRuns(state,want) {
  const ids = [want].flat().filter(id => state.variants.has(id) && (!state.runs.has(id) || state.old?.has(id)));
  if (!ids.length) return;
  const old = new Map(ids.map(id => [id,state.old?.delete(id) && state.runs.get(id)])), revision = state.revision;
  for (const id of ids) if (!old.get(id)) state.runs.set(id,null);
  let rows, bad;
  try {
    rows = await API.get('/v1/research/runs?variant_id=' + ids.join('&variant_id='));
    if (!Array.isArray(rows) || rows.some(row => !ids.includes(row.variant_id) || !researchId(row.experiment_id))) throw new Error('run');
  } catch (error) { bad = error }
  if (state !== researchCurrent || revision !== state.revision) return;
  for (const id of ids) state.runs.set(id,!bad ? rows.filter(r => r.variant_id === id) : old.get(id) && passing(bad) ? old.get(id) : false);
  liveCodePaint();
  liveBaselinePaint();
  liveBoardPaint();
  boardView?.lab.paint();
  if (ids.includes(state.variant)) document.querySelectorAll('[data-live-runs]').forEach(el => researchPaintRuns(el,researchRuns(state,state.variant)));
}
// An open test review keeps its form.
function researchPaintRuns(el,html) {
  const review = el.querySelector('[data-test-review][open]');
  el.innerHTML = html;
  if (review) el.querySelector('[data-test-review]')?.replaceWith(review);
}
const researchSummaryText = summary => summary === false ? '暂时无法获取摘要，重新展开以重试' : !summary ? '正在读取摘要…' :
  [['minutes','分钟'],['gpu_hours','GPU 小时'],['errors','次错误']].filter(([key]) => Number.isFinite(summary[key]))
    .map(([key,unit]) => summary[key] + ' ' + unit).join(' · ') || '尚无摘要';
// What the script said with the SDK, and what Mantle saw: one line each, newest first.
function researchEventText(e) {
  const p = e.payload || {}, num = v => Number.isFinite(v) ? +v.toPrecision(5) : '', step = Number.isSafeInteger(p.step) ? '第 ' + p.step + ' 步' : '';
  const said = {
    best: [p.metric, num(p.value), step], plateau: [p.metric, '连续 ' + p.waited + ' 次没有变好', '最好 ' + num(p.value)], check: [p.rule, {pass:'通过',fail:'未通过'}[p.result] || '无法比较', num(p.actual)],
    evaluated: [p.name, ...Object.entries(p.metrics || {}).slice(0,4).map(([k,v]) => k + ' ' + num(v)), step],
    checkpoint: [p.path, step], artifact: [p.name, p.note], phase: [p.name, num(p.seconds) + ' 秒', p.ok === false ? '中断' : ''],
    stage: [p.stage, step], resumed: [p.checkpoint, step], error: [e.err_class, p.exc_type, p.where], nonfinite: [p.metric, step],
    custom: [p.name], stopped: [p.note], finished: [p.summary?.metric, num(p.summary?.best)],
  }[e.kind.slice(8)] || [p.text, step];
  return said.filter(v => typeof v === 'number' || typeof v === 'string' && v).join(' · ').slice(0,300);
}
const researchEventList = rows => !rows ? '' : !rows.length ? '' : `<h5>事件 <span class="muted num">${rows.length}</span></h5><ol class="rev" tabindex="0" aria-label="运行事件">${[...rows].reverse().slice(0,100).map(e =>
  `<li${['error','nonfinite','alert'].includes(e.kind.slice(8)) || e.payload?.result === 'fail' ? ' class="bad"' : ''}><time class="muted">${e.created_at ? esc(hhmm(e.created_at)) : ''}</time><b>${esc(raText(raKinds,e.kind,'事件'))}</b><span>${esc(researchEventText(e))}</span></li>`).join('')}</ol>`;
async function researchLoadEvents(id,mine) {
  let rows;
  try { rows = await API.get('/v1/research/events?limit=300&run_id=' + id) } catch { return }
  if (!Array.isArray(rows) || !mine()) return;
  researchCurrent.events.set(id,rows);
  document.querySelectorAll('[data-research-run="' + id + '"] [data-events]').forEach(el => { el.innerHTML = researchEventList(rows) });
}
async function researchLoadSummary(detail) {
  const state = researchCurrent, id = detail.dataset.researchRun;
  if (!state || !detail.open || !state.runs.get(state.variant)?.some?.(r => r.experiment_id === id)) return;
  const revision = state.revision;
  if (state.summaries.has(id) && state.summaries.get(id) !== false) return;
  state.summaries.set(id,null);
  void researchLoadEvents(id,() => state === researchCurrent && revision === state.revision);
  let result;
  try {
    result = await API.get('/v1/research/runs/' + id + '/summary');
    if (result.run_id !== id) throw new Error('summary');
  } catch { result = false }
  if (state !== researchCurrent || revision !== state.revision) return;
  state.summaries.set(id,result);
  document.querySelectorAll('[data-research-run="' + id + '"] [data-summary]').forEach(el => { el.textContent = researchSummaryText(result) });
}
function researchRuns(state,id) {
  const rows = state.runs.get(id);
  if (!rows) return rows === false ? '<span class="small muted">运行记录加载失败</span> <button class="btn sm2" data-research-refresh>重试</button>' : '<span class="small muted">正在读取运行记录…</span>';
  if (!rows.length) return '<span class="small muted">还没有运行记录</span>';
  const ends = {finished:'完成',failed:'失败',crashed:'崩溃',stopped_by_user:'用户停止',stopped_by_bot:'Bot 停止',stopped_by_rule:'规则停止'};
  return `<h4>${ic('history',14)}运行 <span class="muted num">${rows.length}</span></h4>` + rows.map(row => {
    const key = row.experiment_id, snap = row.snapshot || {};
    const status = row.end_reason ? ends[row.end_reason] || '已结束' : '运行中';
    const tone = status === '运行中' ? 'run' : status === '完成' ? 'ok' : 'warn';
    const git = snap.git?.commit;
    return `<details class="rrun" data-research-run="${key}"${state.opened.has(key) ? ' open' : ''}><summary><span class="rst ${tone}">${status}</span><code>${key.slice(0,8)}</code><span class="small muted">${row.updated_at ? esc(hhmm(row.updated_at)) : ''}</span>${researchPlace(snap) ? `<span class="small">${esc(researchPlace(snap))}</span>` : ''}</summary>
      ${typeof snap.note === 'string' && snap.note ? `<div class="pad small" data-md>${esc(snap.note)}</div>` : ''}
      <p class="rreason" data-summary>${esc(researchSummaryText(state.summaries.get(key)))}</p>
      <dl class="xdl rsnap"><dt>运行编号</dt><dd><code>${key}</code></dd>
      <dt>机器</dt><dd>${esc(researchPlace(snap)) || '—'}</dd>
      <dt>种子</dt><dd>${Number.isSafeInteger(snap.seed) ? snap.seed : '—'}</dd>
      <dt>代码</dt><dd>${typeof git === 'string' && /^[a-f0-9]{7,64}$/i.test(git) ? git : '—'}</dd>
      <dt>检查点</dt><dd>${Array.isArray(snap.checkpoints) ? snap.checkpoints.length : 0}</dd></dl><div data-events>${researchEventList(state.events.get(key))}</div></details>`;
  }).join('') + `<details class="rtest" data-test-review="${id}"><summary>${ic('shield',14)} 测试集评测</summary><div data-eval-content></div></details>`;
}

// Filled in by the comparison module: better than the control on the whole, or nothing.
const researchGain = key => `<span data-lab-gain="${key}">${boardView?.lab.gain(key) || ''}</span>`;
function researchTree() {
  const state = researchCurrent;
  if (!state || state.loading || state.error) return '';
  const q = S.xq.exp.trim().toLowerCase();
  const matches = fields => fields.join(' ').toLowerCase().includes(q);
  let html = '';
  for (const i of state.ideas.values()) {
    const hit = matches([i.title,i.slug,i.origin,...i.tags]);
    const vs = i.variants.filter(v => (S.xf === 'all' || S.xf === researchState(v.status)) &&
      (hit || matches([v.slug,v.title,v.change_summary,v.result_summary])));
    if (!vs.length && !(hit && (S.xf === 'all' || S.xf === researchState(i.status)))) continue;
    const open = !!(q || S.xf !== 'all' || S.xopen[i.id]);
    html += `<div class="xi${state.selected === i.id?' on':''}"><button class="xcaret" data-act="xToggle" data-id="${i.id}" aria-expanded="${open}" aria-label="展开或收起 ${esc(i.slug)}">${ic('caret',13)}</button>
      <button class="xih" data-research-idea="${i.id}"><span class="sd ${researchState(i.status)}"></span><span class="xit"><b>${hlq(i.title,q)}</b><span class="small muted">${hlq(i.slug,q)} · ${i.variants.length} 个变体</span>${researchGain('i:'+i.id)}</span></button></div>`;
    const cut = researchCut(i,vs), side = researchSide(i);
    if (open) html += `<div class="xvs${side?' sidejobs':''}">${cut.map(v => `<button class="xv${state.variant === v.id?' on':''}" style="padding-left:${i.variants.some(p => p.id===v.parent_id)?24:10}px" data-research-variant="${v.id}"${side?` title="${esc(v.slug+' '+v.title)}"`:''}><span class="sd ${researchState(v.status)}"></span>${side && /^job-[0-9a-f]{12}$/.test(v.slug)?'':`<span class="xvn">${hlq(v.slug,q)}</span>`}${side?`<span>${hlq(v.title,q)}</span>`:hlq(v.title,q)}${researchGain(v.id)}</button>`).join('')}${researchOlder(vs,cut,i)}</div>`;
  }
  return html && `<button class="btn sm2" data-lab-open="rank">${ic('chart',14)}指标优先级</button>` + html || '<p class="small muted" style="padding:12px">没有匹配的想法或变体</p>';
}
function researchLineage(idea,selected) {
  const children = new Map(), visited = new Set(), here = new Set(idea.variants.map(v => v.id));
  for (const v of idea.variants) {
    const up = here.has(v.parent_id) ? v.parent_id : null;
    if (!children.has(up)) children.set(up,[]);
    children.get(up).push(v);
  }
  const stack = idea.variants.map(v => [v,0]).reverse();
  for (const root of [...(children.get(null) || [])].reverse()) stack.push([root,0]);
  let rows = '';
  while (stack.length) {
    const [v,depth] = stack.pop();
    if (visited.has(v.id)) continue;
    visited.add(v.id);
    const metric = v.key_metric;
    rows += `<button class="xlr${selected === v.id?' on':''}" data-research-variant="${v.id}" title="${esc(v.change_summary)}" style="--d:${Math.min(depth,10)}"><span class="xlrn"><span class="sd ${researchState(v.status)}"></span><b>${esc(v.slug)}</b><span>${esc(v.title)}</span>${researchGain(v.id)}</span><span class="num xlrm" data-lab-best="${v.id}">${Number.isFinite(metric?.value)?esc(metric.key || '') + ' ' + metric.value:'—'}</span></button>`;
    for (const child of [...(children.get(v.id) || [])].reverse()) stack.push([child,depth+1]);
  }
  return rows || '<p class="small muted">还没有变体</p>';
}
const researchHand = (key,label = '叫 Bot 做') => `<button type="button" class="btn sm2" data-hand="${key}">${ic('chat',14)}${label}</button>`;
const researchDelete = key => `<button type="button" class="btn sm2 xdel" data-del="${key}" title="删除" aria-label="删除">${ic('x',14)}</button>`;
// Markdown (drawn by research-refs.js). A long text starts folded, so the variants below stay in reach.
function researchProse(state,key,text,none) {
  if (!text?.trim()) return `<p class="muted">${none}</p>`;
  const long = text.length > 320 || text.split('\n').length > 6, open = state.prose?.has(key);
  return `<div class="xmd${long && !open ? ' cut' : ''}" data-md>${esc(text)}</div>${long ? `<button type="button" class="link small" data-research-prose="${key}" aria-expanded="${!!open}">${open ? '收起' : '展开全文'}</button>` : ''}`;
}
// One chip per file, at the commit it ran; a click opens that file under 代码. Only files whose
// repository belongs to the project are named, so the names come with the list of repositories.
function researchCodeChips(v) {
  const code = researchCurrent?.code, refs = v.code_refs, known = (code?.byVariant?.get(v.id) || []).map(key => code.files.get(key));
  return known.slice(0,8).map(r => `<button class="lk lk-file" data-code-origin="${v.id}" data-code-key="${esc(r.key)}" title="${esc(r.path)} @ ${r.commit}">${ic('code',13)}<span>${esc(r.path.split('/').slice(-2).join('/'))}</span><span class="lsub">@${r.commit.slice(0,7)}</span></button>`).join('') +
    (known.length > 8 || known.length < refs.length ? `<button class="lk" data-code-origin="${v.id}">全部 ${refs.length} 条</button>` : '');
}
// Where a run is: the device, its GPUs and their model.
const researchPlace = snap => {
  const gpus = Array.isArray(snap.gpus) ? snap.gpus.filter(Number.isSafeInteger) : [];
  return [snap.host,gpus.length ? 'GPU ' + gpus.join('、') : '',snap.gpu_name].filter(x => typeof x === 'string' && x).join(' · ');
};
function researchArchive() {
  const state = researchCurrent, idea = state?.ideas.get(state.selected), v = state?.variants.get(state.variant);
  const refresh = `<button class="btn sm2" data-research-refresh title="刷新" aria-label="刷新">${ic('refresh',14)}${idea?'':'刷新'}</button>`;
  if (!idea || state.loading || state.error) {
    const view = !LIVE.on || state?.loading ? uiState('loading','正在读取实验记录…',{lines:5}) :
      !state ? (researchIndexError ? uiState('error','科研项目加载失败') : uiState('pick','暂无可用科研项目',{icon:'flask'})) :
      state.error ? uiState('error','实验记录加载失败') :
      uiState('empty','项目中还没有实验记录',{icon:'flask',hint:'先写下第一个想法；Bot 起实验时也会把想法、变体和代码记在这里。',action:`<span class="wrap">${researchEditButton('idea-new','新建想法','plus')}</span>`});
    return `<div class="pad" data-live-archive><div class="row"><b>实验记录</b>${refresh}</div><div data-asks-of="idea:new"></div>${view}</div>`;
  }
  const parent = state.variants.get(v?.parent_id);
  const origin = `<section class="xorigin"><div class="small muted">最初想法 · ${esc(idea.created_at?.slice(0,10) || '—')}</div>${researchProse(state,'origin:'+idea.id,idea.origin,'尚无说明')}<div class="wrap" data-idea-sources="${idea.id}">${ideaSourcesHtml(state,idea)}</div></section>`;
  const doc = `<div class="xdoc" data-live-archive>
    <div class="xhead"><h2>${esc(idea.title)}</h2>${researchStatus(idea.status)}${idea.tags.map(t=>`<span class="tag2">${esc(t)}</span>`).join('')}<span class="xhact">${researchHand('idea:'+idea.id)}${researchEditButton('idea','编辑')}${researchEditButton('idea-new','新建想法','plus')}${refresh}${researchDelete('idea:'+idea.id)}</span></div>
    <div data-asks-of="idea:${idea.id} idea:new"></div>
    ${v?'':origin}
    <section><h3>变体 <span class="muted num small">${idea.variants.length}</span> ${researchEditButton('variant-new',v?'派生变体':'新建变体','plus')}</h3><div class="xline">${researchLineage({variants:researchCut(idea,idea.variants)},v?.id)}${researchOlder(idea.variants,researchCut(idea,idea.variants),idea)}</div></section>
    ${v ? `<div class="xvd" id="xvd"><div class="xvdh"><b>${esc(v.slug)}</b><span>${esc(v.title)}</span><span class="xhact">${researchHand('variant:'+v.id)}${researchEditButton('variant','编辑')}${researchDelete('variant:'+v.id)}</span></div>
      <div data-asks-of="variant:${v.id}"></div>
      <dl class="xdl"><dt>起点</dt><dd class="xstart">${parent ? `<button class="lk" data-research-variant="${parent.id}" title="${esc(parent.title)}">${esc(parent.slug)}</button>${parent.idea_id === idea.id ? '' : researchFamily(parent.idea_id)}` : '<span class="muted">没有登记，综合分只能和项目对照比</span>'}<button type="button" class="link small" data-research-edit="variant-start">${parent ? '改' : '补上'}</button></dd><dt>改动</dt><dd>${researchProse(state,'change:'+v.id,v.change_summary,'—')}</dd><dt>结论</dt><dd>${researchProse(state,'result:'+v.id,v.result_summary,'还没有结论')}</dd></dl>
      <section class="rp" data-run-page="${v.id}">${uiState('loading','正在读取运行…',{lines:4})}</section></div>
    <details class="xmore"${researchMore?' open':''}><summary>更多：起因、来源、代码、备注和运行过程</summary><div>
      ${origin}
      <dl class="xdl"><dt>来源</dt><dd data-refs-of="variant:${v.id}" data-rel="source"><span class="muted">—</span></dd>
      ${v.code_refs?.length ? `<dt>代码</dt><dd data-code-chips="${v.id}">${researchCodeChips(v)}</dd>` : ''}</dl>
      ${recordFold(v)}
      <section class="rruns" data-live-runs>${researchRuns(state,v.id)}</section>
      <section class="xbl"><h4>${ic('backlink',14)}关联</h4><div data-refs-of="variant:${v.id}"></div></section></div></details>` : ''}
    ${v && !idea.conclusion?.trim() ? '' : `<section><h3>整个想法的结论</h3>${researchProse(state,'conclusion:'+idea.id,idea.conclusion,'还没有结论。')}</section>`}
    ${v ? '' : `<section class="xbl"><h4>${ic('backlink',14)}关联 · ${esc(idea.slug)}</h4><div data-refs-of="idea:${idea.id}"></div></section>`}</div>`;
  return browseShell('exp',researchTree(),doc,'搜想法、变体、改动、结果');
}
document.addEventListener('toggle',e => { if (e.target.isConnected && e.target.matches?.('.xmore')) researchMore = e.target.open },true);
// The page of a run is drawn by the board module, which comes when a variant is first shown.
function researchPages() {
  if (!researchCurrent || !document.querySelector('[data-run-page],[data-lab-gain],[data-lab-score]')) return;
  // The baselines and the one chosen on the board: a record is compared with them too.
  if (!liveBoard) void boardOpen();
  void boardViews().then(v => { v.lab.paint(); const up = researchCurrent?.variants.get(researchCurrent.variants.get(researchCurrent.variant)?.parent_id); if (up) void researchLoadRuns(researchCurrent,up.id) })
    .catch(() => document.querySelectorAll('[data-run-page]').forEach(el => { el.innerHTML = uiState('error','没有加载出来，请刷新重试',{compact:true}) }));
}
WS.research.title = '科研'; WS.research.sub = '论文与实验';
PANEL_EXTRA.exprec = researchArchive;
PANEL_EXTRA.code = liveCodePanel;
PANEL_EXTRA.kb = liveLibraryPanel;
PANEL_EXTRA.draft = liveDraftPanel;
PANEL_EXTRA.exp = liveBoardPanel;
PANEL_EXTRA.base = liveBaselinePanel;
Object.assign(baselineLinks,{level:k => boardView?.lab.level(k) ?? 1,placed:() => boardView?.lab.placed() || [],heads:main => boardView?.lab.heads(main) || [],against:{score:run => boardView?.lab.against.score(run) ?? null,html:run => boardView?.lab.against.html(run) || '',gap:(run,k) => boardView?.lab.against.gap(run,k) || ''},common:k => boardView?.lab.common(k) ?? true,podium:(k,values) => boardView?.lab.podium(k,values) || (() => ''),tabs:() => boardView?.lab.tabs() || '',ways:() => boardView?.lab.ways() || '',scale:() => boardView?.lab.scale() || '',way:() => boardView?.lab.way() || '',picked:k => boardView?.lab.picked(k),pick:(k,on) => boardView?.lab.pick(k,on),family:id => researchFamily(id),paper:() => boardView ? boardView.lab.paper() : baselineLinks.lost ? 'plain' : 'wait',named:k => boardView?.lab.named(k) || metricName(k),head:() => boardView?.lab.head(),edges:() => boardView?.lab.edges() || new Map(),chosen:() => !!boardView?.lab.chosen(),value:(run,k) => boardView?.lab.value(run,k),current:() => researchCurrent?.variant,
  load:() => { if (!boardView && researchCurrent) void boardViews().then(liveBaselinePaint,() => { baselineLinks.lost = true; liveBaselinePaint() }) },paint:() => boardView?.lab.paint()});
PANEL_EXTRA.queue = liveQueuePanel;
// The queue shows the same score as the records; a run that started since is read first.
const queueSeen = new Set();
LIVE.scored = q => {
  const state = researchCurrent;
  if (!state || !document.querySelector('[data-lab-score]')) return;
  if (boardView) boardView.lab.paint(); else void boardViews().then(v => v.lab.paint(),() => {});
  for (const row of q?.running || []) {
    const had = state.runs.get(row.variant);
    if (!row.run || queueSeen.has(row.run) || !Array.isArray(had) || had.some(r => r.experiment_id === row.run)) continue;
    queueSeen.add(row.run); (state.old ??= new Set()).add(row.variant);
    void researchLoadRuns(state,row.variant);
  }
};
PANEL_EXTRA.bots = liveRulesPanel;
PANEL_EXTRA.gpu = liveGpuPanel;
PANEL_EXTRA.report = liveReportPanel;
expTree = researchTree;
function researchPicker() {
  if (S.ws !== 'research' || researchProjects.size < 2) return null;
  const select = document.createElement('select');
  select.className = 'chip laysel';
  select.dataset.researchProject = '';
  select.setAttribute('aria-label','切换科研项目');
  for (const [scope,label] of researchProjects) select.add(new Option(label,scope,false,scope === liveResearchScope()));
  select.addEventListener('change',() => researchSelect(select.value));
  return select;
}
const researchTopBase = renderTop;
renderTop = function () {
  researchTopBase();
  resourceView?.usage();
  liveGpuBind();
  if (S.ws !== 'research') return;
  const title = document.querySelector('#top .crumb h1');
  if (!title || !researchProjects.size) return;
  const select = researchPicker();
  if (select) title.replaceChildren(select);
  if (researchIndexError) title.title = '项目列表加载失败，当前仅显示工作面项目';
};
const researchMainBase = renderMain;
renderMain = function () {
  researchMainBase();
  liveTabsReveal();
  liveNoticesBind();
  liveRulesBind();
  liveGpuBind();
  liveResearchSubscriptionBind();
  liveReportBind();
  liveLibraryBind();
  liveDraftBind();
  void liveCodeBind();
  ideaSourcesBind();
  liveBoardBind();
  liveBaselineBind();
  researchPages();
};
liveQueueBind();
document.addEventListener('toggle',event => {
  if (!event.target.matches?.('details[data-research-run]')) return;
  // Remembered with the data: a redraw at any moment must not close what the reader opened.
  researchCurrent?.opened[event.target.open ? 'add' : 'delete'](event.target.dataset.researchRun);
  void researchLoadSummary(event.target);
},true);
document.addEventListener('click',event => {
  const prose = event.target.closest('[data-research-prose]')?.dataset.researchProse;
  if (prose && researchCurrent) { const open = researchCurrent.prose ??= new Set(); if (!open.delete(prose)) open.add(prose); return renderMain() }
  const older = event.target.closest('[data-research-older]');
  if (older) {
    researchCurrent.older = (researchCurrent.older || 8) + 30;
    // Side jobs used long ago are archived: read only when asked for.
    if (older.dataset.researchOlder) { researchCurrent.past = true; return void researchLoadArchive(researchCurrent) }
    return renderMain();
  }
  const button = event.target.closest('[data-research-idea],[data-research-variant],[data-research-refresh]');
  if (!button || S.ws !== 'research') return;
  const state = researchCurrent;
  if (button.hasAttribute('data-research-refresh')) {
    if (!state || researchIndexError) void liveResearchStart();
    else void researchLoadArchive(state);
    return;
  }
  if (button.dataset.researchVariant) return liveResearchOpenVariant(button.dataset.researchVariant);
  const idea = state?.ideas.get(button.dataset.researchIdea);
  if (idea) {
    state.selected = idea.id; S.xopen[idea.id] = true; S.browse.exp = false;
    state.variant = idea.variants[0]?.id;
    renderMain();
    if (state.variant) void researchLoadRuns(state,state.variant);
  }
});
