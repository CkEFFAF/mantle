/* Project membership determines whose tools can be inspected here.
 * Research grants are Bot-wide. Policy previews never authorize an operation. */
const researchReadTools = ['ideas','idea','variant','search','backlinks'].map(n=>'research.'+n);
const researchProposals = new Map([
  ['idea.create','创建想法','archive.write'],['variant.derive','派生变体','archive.write'],
  ['finding.add','添加发现','finding.write'],['finding.update','修改发现','finding.write'],
  ['claim.update','更新论点','finding.write'],['board.design','设计看板','archive.write'],
  ['snapshot.create','创建快照','archive.write'],['baseline.register','登记基线','baseline.write'],
  ['queue.submit','提交队列'],['queue.reorder','调整顺序'],['run.stop','停止运行'],
  ['test_eval.request','申请测试集评测'],
].map(([tool,label,action])=>['research.'+tool,{label,action:'research.'+(action||tool)}]));
researchProposals.set('bot.remind',{label:'Bot 自提醒',action:'research.archive.write'});
// Drafting a document comes with the project, like the readers; the owner decides on each draft.
const researchGrantNames = new Set([...researchReadTools,'research.doc.draft',...researchProposals.keys()]);
let researchPermissions = null;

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
  const reason = local ? '在设备上运行，只读' : !native || unknown ? '请核对工具版本' :
    raw.status!=='active' ? '未启用' : '';
  return {id:raw.id,name:raw.name,version:raw.version,projects:raw.projects.length,reason,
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
  const rows=[...researchProposals].map(([tool,{label,action}])=>`<tr><th scope="row">${label}${tool.endsWith('test_eval.request')?ic('shield',12):''}</th>
    <td><code>${action}</code></td>${bots.map(bot=>{
      if (bot.reason) return `<td class="muted small">${bot.reason}</td>`;
      const selected=bot.tools.has(tool);
      return `<td><select class="permsel p-${selected?'ask':'deny'}" aria-label="${esc(bot.name)} · ${label}" data-grant-bot="${bot.id}" data-grant-tool="${tool}" ${draft?'disabled':''}>
        <option value="deny" ${selected?'':'selected'}>禁止</option><option value="ask" ${selected?'selected':''}>仅提案</option></select>
        <button class="iconbtn sm" data-grant-preview="${tool}" data-grant-bot="${bot.id}" aria-label="预览${esc(bot.name)}的${label}策略" title="预览执行策略" ${draft?'disabled':''}>${ic('shield',13)}</button></td>`;
    }).join('')}</tr>`).join('');
  return wrap(header+confirm+`<div class="tbl"><table class="ptab ptab2"><thead><tr><th scope="col">动作</th><th scope="col">策略</th>
    ${bots.map(bot=>`<th scope="col">${esc(bot.name)}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></div>`);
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
