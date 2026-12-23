/* R-14: unread status always belongs to the inbox, never to a run or a rule.
 * Keep only opaque firing IDs until the active project has authorized their text. */
const liveInbox = {approvals:[], items:[], version:0, saving:new Set(), request:null};
let noticeProject = null;

// The group avatar is already built in. The pending/approval headings also
// look up the sender name for system notices, which have no Bot assigned.
if (!BOT.g) Object.defineProperty(BOT,'g',{value:{n:'系统'}});

function noticeBadge(selector, count) {
  for (const host of document.querySelectorAll(selector)) {
    let badge = host.querySelector(':scope > .badge');
    if (!count) { badge?.remove(); continue }
    if (!badge) {
      badge = document.createElement('span');
      badge.className = 'badge';
      host.append(badge);
    }
    badge.textContent = count;
  }
}
function pendingSaving() {
  for (const b of document.querySelectorAll('[data-act="resolve"]')) b.disabled = liveInbox.saving.has(b.dataset.id);
}
function noticesPaint() {
  const next = liveInbox.approvals.slice();
  for (const item of liveInbox.items) {
    if (!item.firing) { next.push(item); continue }
    if (S.ws!=='research' || !noticeProject || noticeProject.scope!==liveResearchScope()) continue;
    const detail = noticeProject.byFiring.get(item.firing);
    if (!detail) continue;
    next.push({...item,title:'科研 · '+detail.time,body:[...detail.lines].join(' · ')});
  }
  if (JSON.stringify(S.pending)===JSON.stringify(next)) return;
  S.pending = next;
  desk?.windows.redraw('pending');
  // Updating a count must not recreate the chat composer or the quick-question form.
  if (!S.asst || S.atab==='pending') renderAsst();
  else noticeBadge('#asst [data-act="atab"][data-t="pending"]',next.length);
  if (S.xmWin==='note' || S.xmWin==='appr') {
    const top = document.querySelector('#xmWin .xm-win-b')?.scrollTop;
    renderXm();
    const body = document.querySelector('#xmWin .xm-win-b');
    if (body && top) body.scrollTop = top;
  } else {
    noticeBadge('#xm .xm-face', S.xm ? 0 : next.length);
    noticeBadge('#xm [data-w="appr"]',apprCount());
    noticeBadge('#xm [data-w="note"]',infoCount());
  }
  for (const button of document.querySelectorAll('#side [data-act="conv"]')) {
    const id = button.dataset.id;
    if (id!=='g' && /^b[0-9a-f]+$/.test(id))
      noticeBadge('#side [data-act="conv"][data-id="'+id+'"]',next.filter(p=>p.ws===S.ws && p.by===id).length);
  }
  pendingSaving();
}
function noticeItems(rows) {
  const items = [], seen = new Set(), firings = new Set();
  for (const n of rows) {
    if (!researchId(n?.id) || seen.has(n.id) || n.read_at || n.delivered?.in_app===false) continue;
    const firing = n.source?.research_firing_id;
    const item = {id:'n:'+n.id,real:n.id,type:'notice',kind:'info',k:'通知',acts:[['知道了','','已标为已读']]};
    if (n.kind==='connector.tools_changed') {
      if (!researchId(n.source?.connector_change_id) || firing!=null) continue;
      items.push({...item,by:'g',ws:S.ws,title:'连接器工具已变化',body:'请在设置的「连接器」中核对变更，再决定是否启用。'});
    } else if (n.kind==='learning.exam.due') {
      items.push({...item,by:'g',ws:'learning',title:'定期考核到时间了',body:'题目已经备好，在考核中心的「定期考核」里开始。',
        open:'learning/exam',acts:[['去考核','primary','已打开考核中心'],['知道了','','已标为已读']]});
    } else if (n.kind==='research.notice' || firing!=null) {
      if (n.kind!=='research.notice' || !researchId(firing) || firings.has(firing)) continue;
      items.push({...item,by:'g',ws:'research',firing});
      firings.add(firing);
    } else {
      items.push({...item,by:LIVE.keyOf[n.source?.bot_id] || 'g',ws:S.ws,title:n.title,body:n.body || ''});
    }
    seen.add(n.id);
  }
  return items;
}
async function noticeDetails(context) {
  const revision = ++context.revision;
  const needed = new Set(liveInbox.items.filter(n=>n.firing).map(n=>n.firing));
  const current = () => noticeProject===context && revision===context.revision &&
    S.ws==='research' && context.scope===liveResearchScope() && context.owner===LIVE.uid;
  const byFiring = new Map();
  if (needed.size && document.visibilityState==='visible') {
    try {
      const params = new URLSearchParams({scope:context.scope,days:'30'});
      const rows = await API.get('/v1/research/auto/notifications?'+params);
      if (!current()) return;
      for (const row of rows) {
        if (row?.scope_id!==context.scope || !needed.has(row.firing_id) || !researchId(row.rule_id) ||
            typeof row.text!=='string' || !row.text.trim() || typeof row.at!=='string' || !Number.isFinite(Date.parse(row.at))) continue;
        let detail = byFiring.get(row.firing_id);
        if (!detail) {
          detail = {time:hhmm(row.at),lines:new Set()};
          byFiring.set(row.firing_id,detail);
        }
        detail.lines.add(row.text.trim().slice(0,500));
      }
    } catch { byFiring.clear() }
  }
  if (!current()) return;
  context.byFiring = byFiring;
  noticesPaint();
}
function liveNoticesReset() {
  if (!noticeProject) return;
  noticeProject = null;
  noticesPaint();
}
function liveNoticesBind() {
  const scope = LIVE.on && S.ws==='research' && liveResearchScope();
  if (!scope) { liveNoticesReset(); return }
  if (noticeProject?.scope===scope && noticeProject.owner===LIVE.uid) return;
  liveNoticesReset();
  noticeProject = {scope,owner:LIVE.uid,revision:0,byFiring:new Map()};
  void noticeDetails(noticeProject);
}

// live.js owns the shared 30-second visible-page poll. A project switch reuses
// the last inbox page and invalidates only that project's pending detail fetch.
async function liveNoticesLoad() {
  if (liveInbox.request) return liveInbox.request;
  const version = liveInbox.version, owner = LIVE.uid;
  const request = liveInbox.request = Promise.allSettled([
    API.get('/v1/approvals?status=pending&limit=50'),
    API.get('/v1/notifications?view=unread&limit=100'),
  ]).then(([appr,notes])=>{
    if (version!==liveInbox.version || owner!==LIVE.uid) return;
    if (appr.status==='fulfilled' && Array.isArray(appr.value)) {
      liveInbox.approvals = appr.value.filter(a=>researchId(a?.id)).map(a=>({
        id:'a:'+a.id,real:a.id,type:'approval',kind:'appr',k:'审批',by:LIVE.keyOf[a.bot_id] || 'g',ws:S.ws,
        title:LIVE.plain?.(a.summary) || a.summary || a.op,body:[a.op_class,a.path].filter(Boolean).join(' · '),
        acts:[['允许一次','primary','已允许'],['拒绝','','已拒绝']],
      }));
    } else if (appr.reason?.status===403) liveInbox.approvals=[];
    if (notes.status==='fulfilled' && Array.isArray(notes.value?.items)) {
      liveInbox.items = noticeItems(notes.value.items);
    } else if (notes.reason?.status===403) liveInbox.items=[];
    noticesPaint();
    if (noticeProject) void noticeDetails(noticeProject);
  });
  try { await request }
  finally { if (liveInbox.request===request) liveInbox.request=null }
}
async function liveNoticesResolve(p,i) {
  if (!p.acts[i] || !S.pending.includes(p) || liveInbox.saving.has(p.id)) return;
  liveInbox.saving.add(p.id);
  pendingSaving();
  const project = noticeProject;
  try {
    if (p.type==='notice') {
      await API.post('/v1/notifications/read',{ids:[p.real]});
      liveInbox.items = liveInbox.items.filter(n=>n.real!==p.real);
    } else if (p.type==='approval') {
      await API.post('/v1/approvals/'+p.real+(i===0?'/approve':'/deny'),i===0?{remember:false}:{});
      liveInbox.approvals = liveInbox.approvals.filter(a=>a.real!==p.real);
    } else return;
    // A poll begun before this acknowledgement must not restore the old row.
    liveInbox.version++;
    noticesPaint();
    if (p.open && i===0) location.hash = p.open;
    if (!p.firing || project===noticeProject) toast(p.acts[i][2]);
  } catch (err) {
    if (!p.firing || project===noticeProject)
      toast(err.code==='step_up_required' ? '需要先确认身份：请在「设置 · 安全」里完成二次验证后再批准' : '没处理成功，请稍后重试');
  } finally {
    liveInbox.saving.delete(p.id);
    pendingSaving();
  }
}
document.addEventListener('visibilitychange',()=>{
  if (LIVE.on && document.visibilityState==='visible') void livePending();
});
