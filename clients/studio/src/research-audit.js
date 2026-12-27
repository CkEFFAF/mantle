/* m32 §§5.2,16. Project history contains summaries only. Inverses and
 * version checks stay on the server, undo is an explicit browser action. */
let liveAudit = null;
const auditActors = {bot:'Bot',user:'用户',sdk:'SDK',rule:'规则',system:'系统'};
const auditLimit = 40;
const auditCurrent = s => !!s && s === liveAudit && s.scope === liveResearchScope() && s.owner === LIVE.uid;
const auditAttached = s => auditCurrent(s) && S.ws === 'research' && !!document.querySelector('[data-live-audit]');
// Only operations supported by the project restore handlers, never root links,
// dispatch, stop, test evaluation, or a previous undo. The server has final say.
const auditRestores = new Map([
  ['idea.update',['修改研究想法','恢复修改前的想法字段']],
  ['variant.create',['创建实验变体','将派生变体标为已放弃，保留谱系与引用']],
  ['variant.update',['修改实验变体','恢复修改前的变体字段']],
  ['record.update',['修改实验记录','恢复修改前的预期、分析和去留']],
  ['board.update',['修改看板','恢复原看板定义']],
  ['queue.submit',['提交排队任务','取消仍在排队的任务']],
  ['queue.reorder',['调整队列','恢复调整前的队列顺序']],
  ['run.outcome',['修改运行结论','恢复原运行结论']],
  ['finding.status',['修改发现状态','恢复原发现状态']],
  ['claim.check',['核验论文结论','恢复原核验状态与说明']],
  ['baseline.register',['登记复现基线','移除本次登记的基线']],
  ['doc.update',['修改文档','恢复原文档元数据']],
]);
const auditNames = new Map([
  ['undo','撤销操作'],['idea.create','创建研究想法'],['board.create','创建看板'],
  ['doc.create','创建文档'],['finding.add','登记发现'],['queue.dispatch','派发任务'],
  ['queue.cancel','取消任务'],['run.register','登记运行'],['run.finish','结束运行'],
  ['stop.request','请求停止'],['stop.approve','批准停止'],['stop.reject','拒绝停止'],
  ['stop.deliver','下发停止信号'],['stop_rule.write','保存止损规则'],['auto_rule.write','保存自动处理规则'],
  ['test_eval.request','请求测试集评测'],['test_eval.complete','完成测试集评测'],
]);
function auditRow(s,r) {
  if (!r || r.scope_id !== s.scope || r.target_owner_id !== s.owner ||
      !researchId(r.id) || !researchId(r.target_id) || (r.actor_id != null && !researchId(r.actor_id)) ||
      typeof r.actor !== 'string' || !Object.hasOwn(auditActors,r.actor) || (s.actor && s.actor !== r.actor) ||
      typeof r.action !== 'string' || !/^research\.[a-z_]+(\.[a-z_]+)*$/.test(r.action) ||
      !Number.isSafeInteger(r.before_version) || !Number.isSafeInteger(r.after_version) ||
      typeof r.created_at !== 'string' || !Number.isFinite(Date.parse(r.created_at)) ||
      !(r.undone_at === null || (typeof r.undone_at === 'string' && Number.isFinite(Date.parse(r.undone_at)))) ||
      typeof r.undoable !== 'boolean') throw new Error('audit');
  const kind = r.action.slice('research.'.length), restore = auditRestores.get(kind);
  const bot = r.actor === 'bot' && LIVE.bots.find(b=>b.id === r.actor_id);
  const actor = bot?.name || auditActors[r.actor] + (r.actor_id && r.actor_id !== s.owner ? ' · '+r.actor_id.slice(0,8) : '');
  return {id:r.id, actor, target:r.target_id, kind, name:restore?.[0] || auditNames.get(kind) || r.action,
    before:r.before_version, after:r.after_version, at:new Date(r.created_at).toLocaleString('zh-CN',{hour12:false}),
    undone:!!r.undone_at, undo:r.undoable && !r.undone_at ? restore?.[1] : null};
}
function auditPaint() {
  for (const panel of document.querySelectorAll('[data-live-audit]')) panel.outerHTML = liveAuditPanel();
}
function liveAuditReset() { liveAudit = null; auditPaint() }
function liveAuditBind() {
  if (!document.querySelector('[data-live-audit]')) { liveAudit = null; return }
  if (liveResearchScope() && !auditCurrent(liveAudit)) auditStart('bot');
}
function auditStart(actor,notice='',blocked='') {
  const s = liveAudit = {scope:liveResearchScope(), owner:LIVE.uid, actor, notice, blocked, rows:[], cursors:new Set()};
  void auditLoad(s);
}
async function auditLoad(s) {
  if (!auditCurrent(s) || s.loading || s.saving) return;
  s.loading = true;
  s.failed = false;
  s.confirm = null;
  auditPaint();
  try {
    const query = new URLSearchParams({scope:s.scope, limit:auditLimit});
    if (s.actor) query.set('actor',s.actor);
    if (s.next) query.set('cursor',s.next);
    const page = await API.get('/v1/research/actions?'+query);
    if (!auditCurrent(s)) return;
    const next = page.next_cursor;
    if (!Array.isArray(page.items) || page.items.length > auditLimit ||
        (next !== null && (typeof next !== 'string' || !next || next.length > 96 || !page.items.length ||
          s.cursors.has(next)))) throw new Error('page');
    const rows = [...s.rows,...page.items.map(r=>auditRow(s,r))];
    if (new Set(rows.map(r=>r.id)).size !== rows.length) throw new Error('duplicate');
    s.rows = rows;
    s.next = next;
    if (next) s.cursors.add(next);
  } catch {
    s.failed = true;
  } finally {
    s.loading = false;
    if (auditCurrent(s)) auditPaint();
  }
}
function auditItem(s,r) {
  const selected = s.confirm === r.id, disabled = s.loading || s.saving ? 'disabled' : '';
  let controls = '';
  if (r.undone) controls = '<span class="small muted">已撤销</span>';
  else if (r.undo && r.id !== s.blocked && !s.failed) {
    controls = selected ? `<div class="bopts">
      <button class="btn sm2" data-audit-action="cancel" ${disabled}>取消</button>
      <button class="btn primary sm2" data-audit-action="confirm" ${disabled}>${s.saving?'正在处理…':'确认撤销'}</button></div>`
      : `<button class="btn sm2" data-audit-action="undo" ${disabled}>撤销</button>`;
  }
  return `<div class="aud${r.undone?' undone':''}" data-audit-row="${r.id}" style="flex-wrap:wrap">
    <div class="audm" style="overflow-wrap:anywhere;flex-basis:180px">
      <div><b>${esc(r.actor)}</b> ${esc(r.name)} · <span title="${r.target}">${r.target.slice(0,8)}</span></div>
      <div class="small muted">${esc(r.at)} · v${r.before} → v${r.after}</div>
      ${selected?`<div class="small">${r.undo}。目标 ${r.target}</div>`:''}
    </div>${controls}</div>`;
}
function liveAuditPanel() {
  const s = liveAudit;
  if (!auditCurrent(s)) return `<div data-live-audit>${uiAuto(liveResearchScope()?'正在读取审计记录…':'请选择科研项目',{lines:5})}</div>`;
  const options = Object.entries({...auditActors,'':'全部来源'}).map(([id,label])=>
    `<option value="${id}" ${s.actor === id?'selected':''}>${label}</option>`).join('');
  return `<div data-live-audit style="display:grid;gap:10px;grid-template-columns:minmax(0,1fr)">
    <div class="bopts"><select class="chip laysel" data-audit-filter aria-label="操作来源" ${s.saving?'disabled':''}>${options}</select>
      <button class="btn sm2" data-audit-action="refresh" ${s.saving||s.loading?'disabled':''}>刷新</button>
      <span class="small muted">仅显示当前项目。撤销也会留下记录。</span></div>
    ${s.notice?`<div class="small" role="status">${esc(s.notice)}</div>`:''}
    ${s.rows.map(r=>auditItem(s,r)).join('')}
    ${s.failed?uiState('error','审计记录读取失败，请刷新后重试。'):
      s.loading?uiState('loading','正在读取审计记录…',{lines:4,compact:s.rows.length>0}):
      !s.rows.length?uiState('empty','当前来源暂无审计记录。',{icon:'audit',hint:'Bot 与你对项目的写入、撤销都会记在这里。'}):''}
    ${s.next&&!s.loading?`<div><button class="btn sm2" data-audit-action="more" ${s.saving?'disabled':''}>加载更多</button></div>`:''}
  </div>`;
}
async function auditUndo(s,r) {
  if (!auditAttached(s) || s.saving || s.loading || s.failed || !r.undo || s.confirm !== r.id || s.blocked === r.id) return;
  s.saving = true;
  auditPaint();
  const submit = async () => {
    const result = await API.req('POST','/v1/actions/'+r.id+'/undo');
    if (result !== null) throw new Error('undo');
  };
  try {
    try { await submit() }
    catch (err) {
      if (err.code !== 'step_up_required' || !auditAttached(s)) throw err;
      if (!await stepUp() || !auditAttached(s) || s.confirm !== r.id) return;
      await submit();
    }
    if (!auditAttached(s)) return;
    auditStart(s.actor,'已撤销该操作。',r.id);
    if (r.kind.startsWith('queue.')) void liveQueueLoad(s.scope);
    if (/^(idea|variant|run)\./.test(r.kind)) void researchLoadArchive(researchCurrent);
  } catch (err) {
    if (!auditAttached(s)) return;
    const notice = err.status===409?'目标版本或状态已变化，无法撤销。':
      err.status===403 || err.status===404?'记录不可用或没有撤销权限。':'未能确认撤销结果，请核对最新记录。';
    auditStart(s.actor,notice,r.id);
  } finally {
    s.saving = false;
    s.confirm = null;
    if (auditCurrent(s)) auditPaint();
  }
}
document.addEventListener('change',event=>{
  const field = event.target, s = liveAudit;
  if (!field.matches('[data-live-audit] [data-audit-filter]') || !auditAttached(s) || s.saving) return;
  if (!field.value || Object.hasOwn(auditActors,field.value)) auditStart(field.value);
});
document.addEventListener('click',event=>{
  const btn = event.target.closest('[data-live-audit] [data-audit-action]'), s = liveAudit;
  if (!btn || btn.disabled || !auditAttached(s) || s.loading || s.saving) return;
  const action = btn.dataset.auditAction;
  if (action === 'refresh') return auditStart(s.actor);
  if (action === 'more' && s.next) return void auditLoad(s);
  const r = s.rows.find(row=>row.id === btn.closest('[data-audit-row]')?.dataset.auditRow);
  if (!r?.undo || s.failed || s.blocked === r.id) return;
  if (action === 'confirm') return void auditUndo(s,r);
  if (action === 'undo' || action === 'cancel') {
    s.confirm = action === 'undo' ? r.id : null;
    auditPaint();
  }
});
