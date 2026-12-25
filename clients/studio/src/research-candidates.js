/* m32 §4.21 Bot proposals: review what project bots proposed and accept-and-run, accept as a draft,
 * or reject. Running goes through the same server services people use; if it cannot run the
 * proposal stays pending and the reason is shown. Proposals are untrusted text: escaped, never run here. */
let liveCandidates = null;
const candidateTools = {
  'research.idea.create': '新建想法', 'research.idea.update': '修改想法', 'research.variant.derive': '派生变体', 'research.variant.update': '修改变体', 'research.finding.add': '登记发现',
  'research.finding.update': '修改发现', 'research.claim.update': '核验论断', 'research.queue.submit': '提交到队列',
  'research.queue.reorder': '调整队列顺序', 'research.run.stop': '停止运行', 'research.baseline.register': '登记基线',
  'research.test_eval.request': '申请测试集评测', 'research.board.design': '设计看板', 'research.snapshot.create': '冻结快照',
  'research.doc.draft': '起草文档',
};
function candidateValue(v, depth = 0) {
  if (v === null || typeof v !== 'object') return `<span>${esc(String(v)).slice(0, 2000)}</span>`;
  if (depth > 2) return '<span class="muted">…</span>';
  if (Array.isArray(v)) return `<ol class="small">${v.slice(0, 20).map(x => `<li>${candidateValue(x, depth + 1)}</li>`).join('')}</ol>`;
  return `<dl class="xdl">${Object.entries(v).slice(0, 30).map(([k, x]) => `<dt>${esc(k)}</dt><dd>${candidateValue(x, depth + 1)}</dd>`).join('')}</dl>`;
}
function liveCandidatesPanel() {
  const s = liveCandidates;
  if (!s || s.scope !== liveResearchScope()) return '<div data-live-candidates>'+uiAuto('正在读取 Bot 提案…')+'</div>';
  if (s.error) return `<div data-live-candidates role="alert">${esc(s.error)}</div>`;
  const rows = s.items.map(c => {
    const open = s.open === c.id, detail = s.details.get(c.id);
    return `<div class="rrun" data-cand="${c.id}"><div class="row" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
      <b>${esc(candidateTools[c.tool] || c.tool)}</b><span class="small muted">Bot ${esc(c.bot_id.slice(0, 8))} · ${esc(new Date(c.created_at).toLocaleString('zh-CN'))}</span>
      <button class="btn sm2" data-cand-open style="margin-left:auto">${open ? '收起' : '查看'}</button></div>
      ${open ? `<div class="pad">${detail ? candidateValue(detail.proposal) : uiAuto('正在读取提案…',{compact:true})}
        <div class="wrap"><button class="btn primary sm2" data-cand-apply ${detail ? '' : 'disabled'}>采纳并执行</button>
        <button class="btn sm2" data-cand-accept ${detail ? '' : 'disabled'}>只采纳为草稿</button>
        <button class="btn sm2" data-cand-reject ${detail ? '' : 'disabled'}>拒绝</button>
        <span class="small muted" role="status" data-cand-status>${esc(s.notes.get(c.id) || '')}</span></div></div>` : ''}</div>`;
  }).join('');
  return `<div data-live-candidates style="display:grid;gap:8px">
    <p class="small muted" style="margin:0">项目 Bot 只能提出建议。「采纳并执行」会用和你手动操作相同的服务执行一次；执行不了时保持待审核并说明原因。</p>
    ${rows || '<p class="small muted">没有待审核的提案。</p>'}</div>`;
}
function candidatesPaint() {
  for (const el of document.querySelectorAll('[data-live-candidates]')) el.outerHTML = liveCandidatesPanel();
}
async function candidatesLoad() {
  const scope = liveResearchScope();
  if (!scope) return;
  const s = liveCandidates = {scope, items: [], details: new Map(), notes: new Map(), open: null};
  try {
    const items = await API.get('/v1/research/candidates?scope=' + encodeURIComponent(scope) + '&status=pending');
    if (liveCandidates !== s) return;
    s.items = Array.isArray(items) ? items.filter(c => c.scope_id === scope && researchId(c.id)) : [];
  } catch { if (liveCandidates === s) s.error = '无法读取 Bot 提案' }
  if (liveCandidates === s) candidatesPaint();
}
function liveCandidatesBind() {
  if (document.querySelector('[data-live-candidates]') && liveCandidates?.scope !== liveResearchScope()) void candidatesLoad();
}
function liveCandidatesReset() { liveCandidates = null }
document.addEventListener('click', async e => {
  const b = e.target.closest('[data-live-candidates] button'), s = liveCandidates;
  if (!b || !s) return;
  const id = b.closest('[data-cand]')?.dataset.cand, c = s.items.find(x => x.id === id);
  if (!c) return;
  if (b.hasAttribute('data-cand-open')) {
    s.open = s.open === id ? null : id;
    candidatesPaint();
    if (s.open && !s.details.has(id)) {
      try {
        const d = await API.get('/v1/research/candidates/' + id + '?scope=' + encodeURIComponent(s.scope));
        if (liveCandidates === s && d.id === id) { s.details.set(id, d); candidatesPaint() }
      } catch { s.notes.set(id, '读取失败'); candidatesPaint() }
    }
    return;
  }
  const d = s.details.get(id);
  if (!d) return;
  b.disabled = true;
  const run = async send => {
    try { return await send() } catch (err) {
      if (err.code !== 'step_up_required') throw err;
      if (!await stepUp()) throw Object.assign(new Error('cancelled'), {code: 'cancelled'});
      return await send();
    }
  };
  try {
    if (b.hasAttribute('data-cand-apply')) {
      const r = await run(() => API.post('/v1/research/candidates/' + id + '/apply', {scope: s.scope, version: d.version}));
      toast('已执行：' + Object.entries(r.applied || {}).map(([k, v]) => k + ' ' + String(v).slice(0, 8)).join('，'));
    } else {
      const status = b.hasAttribute('data-cand-accept') ? 'accepted' : 'rejected';
      await run(() => API.post('/v1/research/candidates/' + id + '/decide', {scope: s.scope, status, version: d.version}));
      toast(status === 'accepted' ? '已采纳为草稿' : '已拒绝');
    }
    if (liveCandidates === s) void candidatesLoad();
  } catch (err) {
    if (liveCandidates !== s) return;
    s.notes.set(id, err.code === 'cancelled' ? '已取消' : err.status === 409 ? '提案已变化，请刷新' : err.status === 422 ? '执行不了（详见服务器说明），提案仍待审核' : '操作失败');
    candidatesPaint();
  }
});
