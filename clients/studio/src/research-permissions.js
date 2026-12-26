/* Project membership determines whose tools can be inspected here.
 * Research grants are Bot-wide. Policy previews never authorize an operation. */
const researchReadTools = ['ideas','idea','variant','search','backlinks','codebase','cite','read'].map(n=>'research.'+n);
const researchProposals = new Map([
  ['idea.create','创建想法','archive.write'],['idea.update','修改想法','archive.write'],
  ['variant.derive','派生变体','archive.write'],['variant.update','修改变体','archive.write'],
  ['finding.add','添加发现','finding.write'],['finding.update','修改发现','finding.write'],
  ['claim.update','更新论点','finding.write'],['board.design','设计看板','archive.write'],
  ['snapshot.create','创建快照','archive.write'],['baseline.register','登记基线','baseline.write'],
  ['queue.submit','提交队列'],['queue.reorder','调整顺序'],['run.stop','停止运行'],
  ['test_eval.request','申请测试集评测'],
].map(([tool,label,action])=>['research.'+tool,{label,action:'research.'+(action||tool)}]));
researchProposals.set('bot.remind',{label:'Bot 自提醒',action:'research.archive.write'});
// Drafting a document comes with the project, like the readers; the owner decides on each draft.
const researchGrantNames = new Set([...researchReadTools,'research.doc.draft',...researchProposals.keys()]);
// What the owner reads before it is kept: every Bot of the project may suggest it (0023 §4).
const researchReviewed = new Set(['idea.create','idea.update','variant.derive','variant.update','finding.add','finding.update',
  'claim.update','baseline.register','board.design','snapshot.create'].map(n=>'research.'+n).concat('bot.remind'));
let researchPermissions = null;
const grantPicked = 'mantle.permission-bot:';
const grantAsk = fn=>{ try { return fn() } catch { return null } };

function livePermissionsReset() { researchPermissions = null }
function grantCurrent(s) {
  return !!s && researchPermissions===s && LIVE.on && S.ws==='research' &&
    s.owner===LIVE.uid && s.scope===liveResearchScope() && !!document.querySelector('[data-live-permissions]');
}
function grantPaint(s) {
  if (grantCurrent(s))
    for (const panel of document.querySelectorAll('[data-live-permissions]')) panel.outerHTML=livePermissionsPanel();
}
function grantBot(raw,scope) {
  if (!researchId(raw?.id) || !Array.isArray(raw.projects) || !raw.projects.includes(scope) ||
      typeof raw.name!=='string' || !['active','paused','degraded'].includes(raw.status) ||
      !Number.isSafeInteger(raw.version) || raw.version<1 || !Array.isArray(raw.tools) ||
      !raw.tools.every(t=>typeof t==='string')) return null;
  const native = raw.executor?.kind==='native' && (!raw.runtime || raw.runtime.kind==='native');
  const local = ['local_agent','acp'].includes(raw.executor?.kind);
  const unknown = raw.tools.some(t=>t.startsWith('research.') && !researchGrantNames.has(t));
  const reason = !(native || local) || unknown ? '请核对工具版本' :
    raw.status!=='active' ? '未启用' : '';
  return {id:raw.id,name:raw.name,version:raw.version,projects:raw.projects.length,reason,local,
    status:raw.status,executor:raw.executor?.kind==='local_agent'?raw.executor:null,
    tools:new Set(raw.tools.filter(n=>researchGrantNames.has(n)))};
}
async function grantLoad(scope,message='') {
  if (!scope || !scope.startsWith('user:'+LIVE.uid+'/domain:research/project:')) return;
  const s = researchPermissions = {owner:LIVE.uid,scope,bots:new Map(),loading:true,message};
  grantPaint(s);
  try {
    const bots = await API.get('/v1/bots');
    if (!grantCurrent(s)) return;
    for (const raw of bots) {
      const bot=grantBot(raw,scope);
      if (!bot) continue;
      if (s.bots.has(bot.id)) throw new Error();
      s.bots.set(bot.id,bot);
    }
  } catch {
    s.bots.clear();
    s.message='无法核对项目成员，请重新加载。';
  } finally { s.loading=false; grantPaint(s) }
}
function livePermissionsBind() {
  if (!LIVE.on || !liveResearchScope() || S.ws!=='research' || !document.querySelector('[data-live-permissions]'))
    return livePermissionsReset();
  if (!grantCurrent(researchPermissions)) void grantLoad(liveResearchScope());
}
// One Bot at a time: the last one looked at in this project, or the first that can be changed.
function grantChosen(s) {
  const bots=[...s.bots.values()], last=s.picked || grantAsk(()=>localStorage.getItem(grantPicked+s.scope));
  return s.bots.get(last) || bots.find(b=>!b.reason) || bots[0];
}
const grantWhy = {
  '未启用':'这个 Bot 没有启用，启用后才能修改权限。',
  '请核对工具版本':'这个 Bot 带有当前页面不认识的工具，为避免误改，这里只能查看。',
};
function livePermissionsPanel() {
  const s=researchPermissions;
  const wrap = content=>`<div data-live-permissions>${content}</div>`;
  if (!liveResearchScope()) return wrap('<p class="muted">请选择科研项目。</p>');
  if (!s || s.scope!==liveResearchScope() || s.owner!==LIVE.uid || s.loading)
    return wrap('<p class="muted" role="status">正在读取项目成员…</p>');
  const bots = [...s.bots.values()], draft=s.draft;
  const header=`<div class="qhead" style="padding:0;flex-wrap:wrap"><span class="small muted">本项目默认提供想法、变体、搜索和反向链接查询，也可以起草文档。提案和草稿都由你确认。</span>
    <button class="btn sm2" data-grant-refresh ${draft?'disabled':''}>刷新</button></div>
    <p class="small" role="status">${esc(s.message)}</p>`;
  if (!bots.length) return wrap(header+(s.message?'':'<p class="muted">项目暂无 Bot。</p>'));
  const confirm=draft ? `<div class="qhead" style="padding:0;flex-wrap:wrap" role="group" aria-label="确认权限变更">
    <span class="small">${esc(draft.bot.name)} · ${researchProposals.get(draft.tool).label} · ${draft.add?'仅提案':'禁止'}。
    此授权影响该 Bot 所属的全部项目（${draft.bot.projects} 个）。</span>
    <button class="btn sm2" data-grant-cancel ${s.busy?'disabled':''}>取消</button>
    <button class="btn sm2 primary" data-grant-save ${s.busy?'disabled':''}>${s.busy?'提交中…':'确认更改'}</button></div>` : '';
  const bot=grantChosen(s), off=draft || s.busy ? 'disabled' : '';
  const names=bots.map(b=>`<option value="${b.id}" ${b===bot?'selected':''}>${esc(b.name)}${b.status==='paused'?'（已暂停）':''}</option>`).join('');
  const spare=bot.executor ? `<label class="grantpick"><span class="small muted">设备离线时</span><select class="field" data-grant-fallback ${off}>
      <option value="native" ${bot.executor.fallback==='native'?'selected':''}>改用内置模型（计入模型用量）</option>
      <option value="wait" ${bot.executor.fallback==='native'?'':'selected'}>等设备上线</option></select></label>` : '';
  const picker=`<div class="grantbar"><label class="grantpick"><span class="small muted">Bot</span><select class="field" data-grant-pick ${off}>${names}</select></label>${spare}
    <span class="small muted" data-grant-runs>${bot.executor?esc(agentAt(bot.executor)):bot.local?'设备上的 Agent':'内置模型'}</span></div>`;
  if (bot.reason) return wrap(header+picker+`<p class="grantnote"><b>${bot.reason}</b><span>${grantWhy[bot.reason]}</span></p>`);
  const rows=[...researchProposals].sort((a,b)=>researchReviewed.has(a[0])-researchReviewed.has(b[0])).map(([tool,{label,action}])=>{
    const selected=bot.tools.has(tool);
    const given=researchReviewed.has(tool);
    return `<tr><th scope="row">${label}${tool.endsWith('test_eval.request')?ic('shield',12):''}<code>${action}</code></th>
      <td class="r">${given?`<span class="small muted" data-grant-given="${tool}" title="项目里的 Bot 都有。${tool==='bot.remind'?'只提醒它自己。':'它只是提议，你采纳后才会改动研究库。'}">${tool==='bot.remind'?'随项目自带':'随项目自带 · 你采纳后生效'}</span>`:`<select class="permsel p-${selected?'ask':'deny'}" aria-label="${esc(bot.name)} · ${label}" data-grant-bot="${bot.id}" data-grant-tool="${tool}" ${off}>
        <option value="deny" ${selected?'':'selected'}>禁止</option><option value="ask" ${selected?'selected':''}>仅提案</option></select>`}
        <button class="iconbtn sm" data-grant-preview="${tool}" data-grant-bot="${bot.id}" aria-label="预览${esc(bot.name)}的${label}策略" title="预览执行策略" ${off}>${ic('shield',13)}</button></td></tr>`;
  }).join('');
  return wrap(header+picker+confirm+`<div class="tbl"><table class="ptab grantlist"><thead><tr><th scope="col">动作</th><th scope="col" class="r">权限</th></tr></thead><tbody>${rows}</tbody></table></div>`);
}
// What a Bot on a device does while that device is away.
async function grantFallback(s,bot,fallback) {
  s.busy=true; s.message=''; grantPaint(s);
  const send=()=>API.patch('/v1/bots/'+bot.id,{version:bot.version,executor:{...bot.executor,fallback}});
  try {
    let reply;
    try { reply=await send() }
    catch (err) {
      if (err.code!=='step_up_required') throw err;
      if (!await stepUp() || !grantCurrent(s)) return;
      reply=await send();
    }
    if (!grantCurrent(s)) return;
    const saved=grantBot(reply,s.scope);
    if (!saved || saved.id!==bot.id || saved.executor?.fallback!==fallback) throw new Error();
    s.bots.set(bot.id,saved);
    s.message=fallback==='native' ? bot.name+' 的设备离线时会改用内置模型。' : bot.name+' 会等设备上线。';
  } catch (err) {
    if (grantCurrent(s)) return grantLoad(s.scope,err.status===409 ? '这个 Bot 刚被改过，已重新读取，请核对后再操作。' : '无法确认变更结果，已重新读取，请核对。');
  } finally { s.busy=false; grantPaint(s) }
}
async function grantPreview(s,bot,tool) {
  const {label,action}=researchProposals.get(tool);
  const request=s.preview={};
  let result;
  try {
    const q=new URLSearchParams({action,scope:s.scope});
    const row=await API.get('/v1/bots/'+bot.id+'/permissions/preview?'+q);
    result=new Map([['allow','策略允许'],['ask','需审批'],['deny','策略拒绝']]).get(row.result);
  } catch { /* Policy previews may be unavailable on this instance. */ }
  if (!grantCurrent(s) || s.preview!==request) return;
  s.message=bot.name+' · '+label+' · '+(result||'暂时无法预览策略')+'。预览不授予工具，也不会执行操作。';
  grantPaint(s);
}
async function grantSave(s) {
  if (s.busy || !s.draft) return;
  const {bot,add,tool}=s.draft;
  const tools=new Set(bot.tools);
  if (add) tools.add(tool); else tools.delete(tool);
  const payload={version:bot.version,research_tools:[...tools].sort()};
  const send=()=>API.patch('/v1/bots/'+bot.id,payload);
  s.busy=true;
  grantPaint(s);
  try {
    let reply;
    try { reply=await send() }
    catch (err) {
      if (!grantCurrent(s)) return;
      if (err.code!=='step_up_required') throw err;
      if (!await stepUp() || !grantCurrent(s)) return;
      reply=await send();
    }
    if (!grantCurrent(s)) return;
    const saved=grantBot(reply,s.scope);
    if (!saved || saved.id!==bot.id || saved.version!==bot.version+1 ||
        saved.tools.size!==tools.size || ![...tools].every(t=>saved.tools.has(t))) throw new Error();
    s.bots.set(bot.id,saved);
    s.message='已更新 '+bot.name+' 的提案权限。';
  } catch (err) {
    if (!grantCurrent(s)) return;
    if (err.status===409) return grantLoad(s.scope,'权限版本已变化，已重新读取，请核对后再操作。');
    if (err.status===403 || err.status===404) return grantLoad(s.scope,'请核对当前项目的成员和管理权限。');
    return grantLoad(s.scope,'无法确认变更结果，已重新读取，请核对。');
  } finally {
    s.draft=null;
    s.busy=false;
    grantPaint(s);
  }
}
document.addEventListener('change',e=>{
  const pick=e.target.closest('[data-live-permissions] :is([data-grant-pick],[data-grant-fallback])'), now=researchPermissions;
  if (pick && grantCurrent(now) && !now.draft && !now.busy) {
    if (pick.hasAttribute('data-grant-fallback')) { const bot=grantChosen(now); if (bot?.executor) void grantFallback(now,bot,pick.value); return }
    now.picked=pick.value; now.message=''; now.preview=null;
    grantAsk(()=>localStorage.setItem(grantPicked+now.scope,pick.value));
    grantPaint(now);
    document.querySelector('[data-grant-pick]')?.focus();
    return;
  }
  const el=e.target.closest('[data-live-permissions] [data-grant-tool]'), s=researchPermissions;
  if (!el || !grantCurrent(s) || s.draft) return;
  const bot=s.bots.get(el.dataset.grantBot), tool=el.dataset.grantTool, add=el.value==='ask';
  if (!bot || bot.reason || !researchProposals.has(tool) || add===bot.tools.has(tool)) return;
  s.preview=null;
  s.message='';
  s.draft={bot,tool,add};
  grantPaint(s);
});
document.addEventListener('click',e=>{
  const el=e.target.closest('[data-live-permissions] button'), s=researchPermissions;
  if (!el || !grantCurrent(s) || s.busy) return;
  if (el.hasAttribute('data-grant-cancel')) { s.draft=null; grantPaint(s); return }
  if (el.hasAttribute('data-grant-save')) { void grantSave(s); return }
  if (s.draft) return;
  if (el.hasAttribute('data-grant-refresh')) { void grantLoad(s.scope); return }
  const bot=s.bots.get(el.dataset.grantBot), tool=el.dataset.grantPreview;
  if (bot && !bot.reason && researchProposals.has(tool)) void grantPreview(s,bot,tool);
});
