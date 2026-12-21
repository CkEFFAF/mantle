/* Existing Bot management panel: project rules use the same segmented controls. */
let researchRulesView = 'auto';
const researchRulePages = new Map([['auto','自动处理'],['stop','止损规则'],['know','知识'],['audit','审计'],['perm','权限'],['cand','Bot 提案']]);
function liveRulesPanel() {
  if (S.ws !== 'research') return '<div class="bwrap"><p class="muted">请切换到科研工作面查看项目规则。</p></div>';
  const tabs = [...researchRulePages].map(([key,label]) =>
    `<button aria-pressed="${key===researchRulesView}" data-rules-view="${key}">${label}</button>`).join('');
  const page = {auto:liveAutoPanel,stop:liveStopsPanel,know:liveKnowledgePanel,audit:liveAuditPanel,perm:livePermissionsPanel,cand:liveCandidatesPanel}[researchRulesView]();
  return `<div class="bwrap" data-live-rules><div class="qhead" style="padding:0;flex-wrap:wrap">
    <b>Bot 管理</b><div class="seg2" style="flex-wrap:wrap">${tabs}</div></div>${page}</div>`;
}
function liveRulesBind() {
  livePermissionsBind();
  liveAuditBind();
  liveKnowledgeBind();
  if (S.ws !== 'research') return;
  liveCandidatesBind();
  liveAutoBind();
  liveStopsBind();
}
function liveRulesReset() {
  livePermissionsReset();
  liveAuditReset();
  liveKnowledgeReset();
  liveAutoReset();
  liveStopsReset();
  liveCandidatesReset();
}
document.addEventListener('click',e=>{
  const b = e.target.closest('[data-rules-view],[data-open-rules]');
  if (!b || S.ws !== 'research') return;
  const key = b.dataset.rulesView || b.dataset.openRules;
  if (!researchRulePages.has(key)) return;
  if (b.dataset.rulesView===researchRulesView) return;
  researchRulesView = key;
  if (b.dataset.openRules) openPanel('bots');
  renderMain();
});
