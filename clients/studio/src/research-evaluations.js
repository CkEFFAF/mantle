/* R-13. Only the SDK reports results. A decision always targets a specific
 * persisted request, never the most recently selected run in the archive. */
const testReviewStates=new WeakMap();
const testReviewLabels=new Map([['best_val','验证集最佳'],['last','最后一次'],['step_n','指定步']]);
function testReviewCurrent(s) {
  return LIVE.on && S.ws==='research' && s.project===researchCurrent && s.revision===s.project.revision &&
    s.variant===s.project.variant && s.el.isConnected && s.el.open && testReviewStates.get(s.el)===s;
}
function testReviewPoints(rows) {
  const result=[];
  for (const run of rows) {
    if (run.end_reason!=='finished' || !Array.isArray(run.snapshot?.checkpoints)) continue;
    for (const cp of run.snapshot.checkpoints) {
      if (!['best_val','last','periodic'].includes(cp?.kind) || typeof cp.path!=='string' ||
          !cp.path.trim() || cp.path.length>500 || !Number.isSafeInteger(cp.step) || cp.step<0) continue;
      const rule=cp.kind==='periodic'?'step_n':cp.kind;
      result.push({run_id:run.experiment_id,checkpoint:{rule,step:cp.step,path:cp.path}});
    }
  }
  return result;
}
function testPointMatches(a,b) {
  return a.run_id===b.run_id && a.checkpoint.rule===b.checkpoint?.rule &&
    a.checkpoint.step===b.checkpoint?.step && a.checkpoint.path===b.checkpoint?.path;
}
function testRequestPoint(points,row) {
  // SDK best_val/last requests may omit the step. Never choose between
  // different checkpoints or infer the step of an explicit step_n request.
  const cp=row.checkpoint;
  if (!cp || !['best_val','last'].includes(cp.rule) || Object.hasOwn(cp,'step'))
    return points.find(p=>testPointMatches(p,row));
  const matches=points.filter(p=>p.run_id===row.run_id && p.checkpoint.rule===cp.rule &&
    p.checkpoint.path===cp.path);
  return matches.length===1 ? matches[0] : null;
}
function testPointLabel(row) {
  return `运行 ${row.run_id.slice(0,8)} · ${testReviewLabels.get(row.checkpoint.rule)} · 第 ${row.checkpoint.step} 步`;
}
function testReviewValid(row,s) {
  return researchId(row?.id) && row.variant_id===s.variant && researchId(row.run_id) &&
    s.runs.some(run=>run.experiment_id===row.run_id) && Number.isSafeInteger(row.version) && row.version>0 &&
    ['requested','approved','rejected','done'].includes(row.state) &&
    (row.superseded_by===null || researchId(row.superseded_by));
}
function testReviewMarkup(s) {
  const r=s.row;
  if (s.loading) return uiState('loading','读取评测记录…',{compact:true});
  if (s.error) return '';
  if (s.intent) {
    const label={request:'申请测试集评测',approve:'批准该次评测',reject:'拒绝该次评测'}[s.intent];
    return `<div class="rtline" style="flex-wrap:wrap"><span>${label} · ${s.point?testPointLabel(s.point):'运行 '+r.run_id.slice(0,8)}</span>
      <button class="btn sm2" data-eval-op="cancel" ${s.busy?'disabled':''}>取消</button>
      <button class="btn sm2 primary" data-eval-op="confirm" ${s.busy?'disabled':''}>${s.busy?'提交中…':'确认'}</button></div>`;
  }
  if (!r && s.project.variants.get(s.variant)?.status!=='done') return '变体完成后才能申请评测。';
  if (!r && !s.points.length) return '尚无已完成运行的可用检查点。';
  if (!r) return `<div class="rtline" style="flex-wrap:wrap">
    <select class="field" style="max-width:100%" aria-label="评测检查点" data-eval-point><option value="">选择检查点</option>
      ${s.points.map((point,i)=>`<option value="${i}">${i+1}. ${testPointLabel(point)}</option>`).join('')}</select>
    <button class="btn sm2" data-eval-op="request" disabled>申请测试集评测</button></div>`;
  const status={requested:'待批准',approved:'已批准，等待 SDK 回填',done:'已评测'}[r.state];
  const match=testRequestPoint(s.points,r);
  const values=r.state==='done' && r.metrics && typeof r.metrics==='object' ?
    Object.entries(r.metrics).filter(([,v])=>Number.isFinite(v)).map(([k,v])=>esc(k)+' '+v).join(' · ') : '';
  return `<div class="rtline" style="flex-wrap:wrap"><span class="rst ${r.state==='requested'?'warn':'ok'}">${status}</span>
    <span class="small">${match?testPointLabel(match):'运行 '+r.run_id.slice(0,8)+' · 无法核实检查点'}</span>
    ${r.state==='requested'?`<button class="btn sm2 primary" data-eval-op="approve" ${match?'':'disabled'}>批准</button>
      <button class="btn sm2" data-eval-op="reject">拒绝</button>`:''}</div>
    ${values?`<p class="small">${values}</p>`:''}
    <div class="small muted">评测编号 <code>${r.id}</code></div>`;
}
function testReviewPaint(s) {
  if (!testReviewCurrent(s)) return;
  s.el.querySelector('[data-eval-content]').innerHTML=`<div class="rtline">
    <span class="small muted">每个变体仅保留一次有效评测，须由你批准。</span>
    <button class="btn sm2" data-eval-op="reload" ${s.busy||s.loading||s.intent?'disabled':''}>刷新</button></div>
    <div role="status" class="small">${esc(s.message)}</div>${testReviewMarkup(s)}`;
}
async function testReviewLoad(el,message='') {
  const project=researchCurrent, variant=el.dataset.testReview;
  if (!project || variant!==project.variant || !project.variants.has(variant)) return;
  const s={el,project,variant,revision:project.revision,message,loading:true};
  testReviewStates.set(el,s);
  if (!testReviewCurrent(s)) return;
  testReviewPaint(s);
  try {
    s.runs=project.runs.get(variant);
    if (!Array.isArray(s.runs)) throw new Error();
    s.points=testReviewPoints(s.runs);
    const rows=await API.get('/v1/research/test-evals?variant_id='+variant);
    if (!testReviewCurrent(s)) return;
    if (!Array.isArray(rows) || !rows.every(r=>testReviewValid(r,s))) throw new Error();
    const current=rows.filter(r=>r.superseded_by===null && r.state!=='rejected');
    if (current.length>1) throw new Error();
    s.row=current[0];
    if (!s.row && rows.length && !message) s.message='暂无有效申请，历史申请已拒绝或被取代。';
  } catch {
    s.error=true;
    s.message='无法核对当前变体的评测记录，请刷新后再试。';
  } finally { s.loading=false; testReviewPaint(s) }
}
async function testReviewSubmit(s) {
  s.busy=true;
  testReviewPaint(s);
  const request=s.intent==='request', approve=s.intent==='approve', r=s.row;
  const send=()=>request ?
    API.post('/v1/research/variants/'+s.variant+'/test-evals',s.point) :
    API.post('/v1/research/test-evals/'+r.id+'/decision',{approve,version:r.version});
  try {
    let row;
    try { row=await send() }
    catch (error) {
      if (!testReviewCurrent(s)) return;
      if (request || error.code!=='step_up_required') throw error;
      if (!await stepUp() || !testReviewCurrent(s)) return;
      row=await send();
    }
    if (!testReviewCurrent(s)) return;
    if (!testReviewValid(row,s) || row.superseded_by!==null || (request ?
        row.state!=='requested' || !testPointMatches(s.point,row) :
        row.id!==r.id || row.run_id!==r.run_id || row.version<=r.version ||
        row.state!==(approve?'approved':'rejected'))) throw new Error();
    void testReviewLoad(s.el,request?'已提交评测申请。':approve?'已批准，请由 SDK 上报评测结果。':'已拒绝申请。');
  } catch (error) {
    if (testReviewCurrent(s)) void testReviewLoad(s.el,error.status===409 ?
      '评测状态已变化，请核对最新记录。':'无法确认操作结果，请核对最新记录。');
  } finally { s.intent=null; s.busy=false; testReviewPaint(s) }
}
document.addEventListener('toggle',e=>{
  const el=e.target;
  if (!el.matches?.('details[data-test-review]')) return;
  if (el.open) void testReviewLoad(el);
  else testReviewStates.delete(el);
},true);
document.addEventListener('change',e=>{
  const select=e.target.closest('[data-eval-point]');
  if (select) select.closest('[data-test-review]').querySelector('[data-eval-op="request"]').disabled=!select.value;
});
document.addEventListener('click',e=>{
  const button=e.target.closest('[data-test-review] [data-eval-op]');
  if (!button || button.disabled) return;
  const s=testReviewStates.get(button.closest('[data-test-review]')), op=button.dataset.evalOp;
  if (!s || !testReviewCurrent(s) || s.busy || s.loading) return;
  if (op==='reload') return void testReviewLoad(s.el);
  if (s.error) return;
  if (s.intent) {
    if (op==='confirm') return void testReviewSubmit(s);
    if (op!=='cancel') return;
    s.intent=null;
  } else if (op==='request' && !s.row) {
    const index=s.el.querySelector('[data-eval-point]').value;
    if (!index || !s.points[Number(index)]) return;
    s.point=s.points[Number(index)];
    s.intent=op;
  } else if (['approve','reject'].includes(op) && s.row?.state==='requested') {
    s.point=testRequestPoint(s.points,s.row);
    if (!s.point && op==='approve') return;
    s.intent=op;
  } else return;
  testReviewPaint(s);
});
