/* The fold of a variant's record. What it shows and edits (research-record.js) comes when it is
 * first opened, so the first screen does not carry it. */
const recordParts = () => import('/studio/research-record.js?v=__RECORD_TAG__').then(m =>
  m.mountRecord({API,esc,ic,toast,uiState,stepUp,researchId,boardColor,boardCurve,boardNumber,loadRecord,grantBot}));
function recordFold(variant) {
  const open = researchCurrent?.recordView===variant.id;
  return `<details class="rrun" data-live-record="${variant.id}"${open?' open':''}>
    <summary>${ic('table',14)}备注、附图和历代对比 · ${esc(variant.slug)}</summary>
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
    const [data,{recordDetail,recordAttachments,recordOpen,recordFile}] = await Promise.all([
      API.get('/v1/research/ideas/'+v.idea_id+'/record?variant_id='+id), recordParts()]);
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
