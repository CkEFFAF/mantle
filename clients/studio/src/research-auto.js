/* R-13 · deterministic research rules. The scope must come from the live
 * project selector. Firings have no scope field, so never request a global feed. */
let researchAuto = null;
const raBase = '/v1/research/auto/';
const raCurrent = state => !!state && state===researchAuto && state.scope===liveResearchScope();
const raKinds = {
  'exp.run.started':'运行开始','exp.run.stage':'进入阶段','exp.run.check':'阶段核验',
  'exp.run.error':'运行报错','exp.run.nonfinite':'数值异常','exp.run.stalled':'训练卡住',
  'exp.run.stopped':'运行停止','exp.run.finished':'运行结束','exp.run.custom':'自定义事件',
  'exp.run.best':'刷新最佳','exp.run.plateau':'没有提升','exp.run.evaluated':'完成评测','exp.run.checkpoint':'保存检查点','exp.run.artifact':'产出文件',
  'exp.run.phase':'阶段耗时','exp.run.resumed':'恢复训练','exp.run.note':'备注','exp.run.alert':'代码报警','exp.run.attention':'请 Bot 判断',
  'exp.queue.dispatched':'队列派发','exp.queue.failed_to_start':'启动失败','exp.queue.held':'队列暂停',
  'exp.gpu.freed':'GPU 空闲','exp.gpu.busy':'GPU 忙碌','exp.device.offline':'设备离线',
};
const raActions = {
  notify:'发送通知',requeue:'重新排队',hold_queue:'暂停派发',release_queue:'恢复派发',
  dispatch_next:'等待下一次派发',stop_run:'申请停止运行',mark_outcome:'标注结果',
  draft_finding:'起草发现',propose_baseline:'提出基线候选',escalate_to_bot:'请求 Bot 诊断',
};
const raOutcomes = {
  done:'已处理',failed:'处理失败',needs_approval:'需批准',skipped_limit:'已达每日上限',
  skipped_cooldown:'冷却中',dry_run:'试运行',
};
const raConditions = {err_class:'错误类别',result:'核验结果',seen:'曾经出现',source:'来源',
  status:'状态',end_reason:'结束原因',notable:'值得关注',name:'名称',stage:'阶段',rule:'核验项',metric:'指标',
  level:'级别',checkpoint:'检查点类型',artifact:'文件类型',ok:'是否成功'};
const raText = (map,key,fallback) => Object.hasOwn(map,key) ? map[key] : fallback;

function raAction(action) {
  const kind = action.do;
  let label = raText(raActions,kind,'不支持的动作');
  if (kind==='stop_run' && 'approve' in action && !action.approve) label = '直接停止运行（无需审批）';
  if (kind==='requeue') {
    if (action.halve) label += '（参数减半）';
    if (Number.isSafeInteger(action.max)) label += '最多 '+action.max+' 次';
  }
  if (action.only_notable) label += '（仅值得关注时）';
  if (action.else?.length) label += '，达到重试上限后'+action.else.map(raAction).join('、');
  return label;
}
function raProjectRule(row) {
  const {name,trigger,actions} = row;
  if (typeof name!=='string' || !name.trim() || typeof trigger?.kind!=='string' ||
      !Array.isArray(actions) || !actions.length) throw new Error('rule');
  const conditions = Object.entries(trigger.where || {}).map(([key,raw])=>{
    const label = raText(raConditions,key,'其他条件');
    const values = (Array.isArray(raw) ? raw : [raw]).map(value =>
      typeof value==='boolean' ? value?'是':'否' :
      typeof value==='string' && /^[a-z0-9_.-]{1,48}$/i.test(value) ? value : '自定义值');
    return label+' '+values.join(' / ');
  });
  const supported = Object.hasOwn(raKinds,trigger.kind) && actions.every(a=>
    Object.hasOwn(raActions,a.do) && (!a.else || a.else.every(b=>Object.hasOwn(raActions,b.do))));
  return {name,kind:trigger.kind,supported,conditions,actions:actions.map(raAction),
    steps:actions.map(a=>a.do)};
}
function raRules(rows,scope) {
  const rules = new Map();
  for (const row of rows) {
    const {id,scope_id,enabled,version,cooldown_s,max_per_day,template} = row;
    if (scope_id!==scope || !researchId(id) || rules.has(id) || typeof enabled!=='boolean' ||
        !Number.isSafeInteger(version) || version<1 || !Number.isSafeInteger(cooldown_s) ||
        !Number.isSafeInteger(max_per_day)) throw new Error('scope');
    rules.set(id,{...raProjectRule(row),id,enabled,version,cooldown_s,max_per_day,template});
  }
  return rules;
}
function liveAutoReset() { researchAuto = null }
function raPaint(state) {
  if (raCurrent(state)) for (const host of document.querySelectorAll('[data-live-auto]')) host.outerHTML = liveAutoPanel();
}
function liveAutoBind() {
  const scope = liveResearchScope();
  if (scope && !raCurrent(researchAuto) && document.querySelector('[data-live-auto]')) void raLoad(scope);
}
async function raLoad(scope,notice='') {
  const state = researchAuto = {scope,query:'?scope='+encodeURIComponent(scope),busy:true,notice};
  raPaint(state);
  try {
    const rows = await API.get(raBase+'rules'+state.query);
    if (raCurrent(state)) state.rules = raRules(rows,scope);
  } catch { state.error = '无法读取当前项目的自动处理规则，请刷新。' }
  finally { state.busy = false; raPaint(state) }
}
async function raTemplates(state) {
  const raw = await API.get(raBase+'templates');
  const installed = new Set([...state.rules.values()].map(r=>r.template));
  return Object.entries(raw).filter(([key])=>!installed.has(key)).map(([key,row])=>{
    if (typeof row.default!=='boolean') throw new Error('defaults');
    return {...raProjectRule(row),key,enabled:row.default};
  });
}
function raReplay(rows,rule) {
  if (!Array.isArray(rows) || rows.length>200) throw new Error('response');
  const events = new Set();
  for (const item of rows) {
    if (item.kind!==rule.kind || !researchId(item.event_id) || events.has(item.event_id) ||
        item.actions.length!==rule.steps.length ||
        item.actions.some((a,i)=>a.would!==true || a.do!==rule.steps[i])) throw new Error('preview');
    events.add(item.event_id);
  }
  return [...events];
}
function raFirings(rows,rule) {
  if (!Array.isArray(rows) || rows.length>10) throw new Error('response');
  return rows.map(row=>{
    if (row.rule_id!==rule.id || !researchId(row.id) || !researchId(row.event_id) ||
        (row.run_id!=null && !researchId(row.run_id))) throw new Error('firing');
    const result = raText(raOutcomes,row.outcome,'未知状态');
    const date = Date.parse(row.created_at);
    const when = Number.isFinite(date) ? new Date(date).toLocaleString('zh-CN',{hour12:false}) : '时间未知';
    const actions = row.actions.map(a=>{
      const act = raText(raActions,a.do,'动作');
      return act+(a.skipped?'（跳过）':a.ok===false?'（未执行）':a.needs_approval?'（待批准）':'');
    });
    return {when,result,actions,run:row.run_id?.slice(0,8),event:row.event_id.slice(0,8)};
  });
}
async function raPerform(state,op,rule) {
  state.busy = true;
  state.notice = '';
  state.error = '';
  state.detail = null;
  raPaint(state);
  try {
    if (op==='templates') {
      state.templates = await raTemplates(state);
    } else if (op==='install') {
      const pending = state.templates;
      state.templates = null;
      const rows = await API.post(raBase+'rules/defaults'+state.query);
      if (!raCurrent(state)) return;
      const rules = raRules(rows,state.scope);
      const installed = new Set([...rules.values()].map(r=>r.template));
      if (pending.some(t=>!installed.has(t.key))) throw new Error('install');
      state.rules = rules;
      state.notice = '已读取安装后的项目规则。';
    } else if (op==='toggle') {
      const row = await API.patch(raBase+'rules/'+rule.id+state.query,{enabled:!rule.enabled,version:rule.version});
      if (!raCurrent(state)) return;
      const updated = raRules([row],state.scope).get(rule.id);
      if (!updated || updated.enabled===rule.enabled || updated.version<=rule.version) throw new Error('version');
      state.rules.set(rule.id,updated);
      state.notice = updated.enabled ? '规则已启用。' : '规则已停用。';
    } else if (op==='remove') {
      await API.req('DELETE',raBase+'rules/'+rule.id+'?version='+rule.version);
      if (!raCurrent(state)) return;
      state.rules.delete(rule.id);
      state.notice = '规则已删除。';
    } else if (op==='replay') {
      const rows = await API.post(raBase+'rules/'+rule.id+'/dry-run'+state.query+'&limit=200');
      state.detail = {id:rule.id,replay:raReplay(rows,rule)};
    } else if (op==='history') {
      const rows = await API.get(raBase+'firings?rule_id='+rule.id+'&limit=10');
      state.detail = {id:rule.id,history:raFirings(rows,rule)};
    }
  } catch (e) {
    if (!raCurrent(state)) return;
    if (e.status===409 || e.status===404) {
      await raLoad(state.scope,'规则已变化，请核对最新状态后再操作。');
      return;
    }
    state.error = e.status===403 ? '当前账号没有此操作的权限。' :
      ['install','toggle','remove'].includes(op) ? '未能确认保存结果，请刷新核对。' : '无法读取结果，请刷新后重试。';
    if (['install','toggle','remove'].includes(op)) state.rules = null;
  } finally {
    if (['install','toggle','remove'].includes(op)) automationRefresh();
    state.busy = false;
    raPaint(state);
  }
}
function raButton(state,op,label,id='',primary=false) {
  return `<button type="button" class="btn sm2${primary?' primary':''}" data-ra-op="${op}" data-ra-id="${id}" ${state.busy?'disabled':''}>${label}</button>`;
}
function raDescription(rule) {
  const kind = raText(raKinds,rule.kind,'未识别的事件');
  return `<div class="small muted">${esc([kind,...rule.conditions].join(' · '))}</div>
    <div class="small">${esc(rule.actions.join(' → '))}</div>`;
}
function raDetail(state,r) {
  const item = state.detail;
  if (item?.id!==r.id) return '';
  const close = raButton(state,'close','收起',r.id);
  const cancel = raButton(state,'close','取消',r.id);
  if (item.remove) {
    return `<div class="xcta" role="group" aria-label="确认删除">
      <div>删除这条规则和它的触发记录，不可恢复。只想暂停的话，用「停用」。</div>
      <div class="darow">${cancel}${raButton(state,'remove','确认删除',r.id,true)}</div></div>`;
  }
  if (item.confirm) {
    return `<div class="xcta" role="group" aria-label="确认更改">
      <div>${r.enabled ? '停用后不再处理后续事件。' : '启用后，后续匹配事件将按上述动作自动处理。'}</div>
      <div class="darow">${cancel}${raButton(state,'toggle',r.enabled?'确认停用':'确认启用',r.id,true)}</div></div>`;
  }
  if (item.replay) {
    const rows = item.replay;
    return `<div class="dasset" role="status">
      <div class="darow"><b>试运行 · 命中 ${rows.length} 个事件</b>${close}</div>
      <p class="small muted">最近最多 200 个事件，仅预览匹配和计划动作。未执行，不模拟去重、冷却或重试上限。</p>
      ${rows.length?`<div class="small">计划动作 · ${esc(r.actions.join(' → '))}</div>
      <div class="small muted">事件编号 · ${rows.slice(-5).map(id=>id.slice(0,8)).join('、')}${rows.length>5?'（最近 5 个）':''}</div>`:''}</div>`;
  }
  return `<div class="dasset">
    <div class="darow"><b>最近触发</b>${close}</div>
    ${item.history.map(f=>`<div class="aud"><div class="audm">
      <div class="darow"><b>${f.result}</b><span class="small muted">${esc(f.when)} · 事件 ${f.event}${f.run?' · 运行 '+f.run:''}</span></div>
      <div class="small">${f.actions.join('、')}</div></div></div>`).join('') || '<p class="small muted">暂无触发记录。</p>'}
  </div>`;
}
function raCard(state,r) {
  const action = r.enabled || r.supported ? raButton(state,'confirm',r.enabled?'停用':'启用',r.id) : '';
  return `<section class="dsec" data-ra-rule="${r.id}">
    <div class="darow"><b>${esc(r.name)}</b><span class="rst ${r.enabled?'ok':''}">${r.enabled?'已启用':'已停用'}</span>
      <span class="small muted">${r.cooldown_s?'冷却 '+r.cooldown_s+' 秒 · ':''}每日最多 ${r.max_per_day} 次</span></div>
    ${raDescription(r)}
    <div class="darow">${raButton(state,'replay','试运行',r.id)}${raButton(state,'history','最近触发',r.id)}${action}${raButton(state,'askRemove','删除',r.id)}</div>
    ${raDetail(state,r)}</section>`;
}
function raInstall(state) {
  const templates = state.templates;
  if (!templates) return '';
  const enabled = templates.filter(t=>t.enabled).length;
  const confirm = templates.length && templates.every(t=>t.supported) ?
    raButton(state,'install','确认安装','',true) : '';
  return `<section class="dsec" data-ra-templates>
    <div class="darow"><b>内置模板</b><span class="small muted">${templates.length?'将新增 '+templates.length+' 条，其中 '+enabled+' 条立即启用。':'所有模板均已安装。'}</span></div>
    ${templates.map(t=>`<div class="dasset"><div class="darow"><b>${esc(t.name)}</b>
      <span class="rst ${t.enabled?'warn':''}">${t.enabled?'立即启用':'默认停用'}</span></div>${raDescription(t)}</div>`).join('')}
    ${templates.length && !confirm ? '<p class="dwarn">模板包含当前版本不支持的事件或动作，无法安装。</p>' : ''}
    <div class="darow">${raButton(state,'close',templates.length?'取消':'收起')}${confirm}</div>
  </section>`;
}
function liveAutoPanel() {
  const s = raCurrent(researchAuto) ? researchAuto : null;
  if (!s) return `<div data-live-auto>${uiAuto(liveResearchScope()?'正在读取自动处理规则…':'请选择科研项目。')}</div>`;
  const rules = s.rules ? [...s.rules.values()] : [];
  const tools = `<div class="darow">${s.rules?`<span class="small muted">已启用 ${rules.filter(r=>r.enabled).length} / ${rules.length}</span>`:''}
    ${s.rules && !s.templates ? raButton(s,'templates','内置模板') : ''}${raButton(s,'refresh','刷新')}</div>`;
  const status = s.error || s.notice || (s.busy?'正在处理…':'');
  return `<div data-live-auto class="dsec2" style="overflow-wrap:anywhere;gap:10px" aria-busy="${s.busy}">
    ${tools}${status?`<div role="status" class="small ${s.error?'dwarn':'muted'}">${status}</div>`:''}
    ${raInstall(s)}
    ${rules.map(r=>raCard(s,r)).join('') || (s.rules && !s.templates?'<p class="small muted">当前项目暂无自动处理规则，可从内置模板开始。</p>':'')}
  </div>`;
}
document.addEventListener('click',event=>{
  const b = event.target.closest('[data-live-auto] [data-ra-op]'), state = researchAuto;
  if (!b || b.disabled || !b.isConnected || S.ws!=='research' || !raCurrent(state) || state.busy) return;
  const op = b.dataset.raOp, rule = state.rules?.get(b.dataset.raId);
  if (op==='refresh') return void raLoad(state.scope);
  if (op==='close') {
    state.templates = null;
    state.detail = null;
    raPaint(state);
    return;
  }
  if (op==='install' && state.templates?.length && state.templates.every(t=>t.supported))
    return void raPerform(state,op);
  state.templates = null;
  if (op==='templates' && state.rules) return void raPerform(state,op);
  if (!rule) return;
  if (op==='confirm' && (rule.enabled || rule.supported)) {
    state.detail = {id:rule.id,confirm:true};
    state.error = state.notice = '';
    raPaint(state);
  } else if (op==='askRemove') {
    state.detail = {id:rule.id,remove:true};
    state.error = state.notice = '';
    raPaint(state);
  } else if (op==='replay' || op==='history' || (op==='remove' && state.detail?.remove && state.detail.id===rule.id) || (op==='toggle' && state.detail?.confirm && state.detail.id===rule.id)) {
    void raPerform(state,op,rule);
  }
});
