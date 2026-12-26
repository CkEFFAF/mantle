/* R-14: unread status always belongs to the inbox, never to a run or a rule.
 * Keep only opaque firing IDs until the active project has authorized their text. */
const liveInbox = {approvals:[], items:[], version:0, saving:new Set(), request:null, failed:false};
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
function noticesPaint(force=false) {
  const next = liveInbox.approvals.slice();
  for (const item of liveInbox.items) {
    if (!item.firing) { next.push(item); continue }
    if (S.ws!=='research' || !noticeProject || noticeProject.scope!==liveResearchScope()) continue;
    const detail = noticeProject.byFiring.get(item.firing);
    if (!detail) continue;
    next.push({...item,title:'科研 · '+detail.time,body:[...detail.lines].join(' · ')});
  }
  if (!force && JSON.stringify(S.pending)===JSON.stringify(next)) return;
  S.pending = next;
  renderTop();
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
// How a notice reads, where it leads and how the list looks load with the first one (notices.js, 0015 §5.3).
// Browsers cache a rejected module import by URL, including a transient 503.
let noticeWait=null, noticeKit=null, noticeAttempt=0;
const noticeView=()=>noticeWait ??= import('/studio/notices.js?v=__NOTICES_TAG__' + (noticeAttempt ? '&retry='+noticeAttempt : ''))
  .then(m=>noticeKit=m.mountNotices({LIVE,S,WS,BOT,API,esc,ic,av,uiState,toast,hhmm,convId,sideGo,spaceOfScope,researchId,liveInbox,noticesPaint,chatView,openDraft:openDraftWindow,closeXm:()=>{ if (S.xmWin) { S.xmWin=null; renderXm() } }}))
  .then(()=>{ desk?.windows.redraw('tasks'); renderTop(); if (S.asst && S.atab==='tasks') renderAsst() }).catch(()=>{noticeAttempt++; noticeWait=null});
LIVE.taskItems = () => !S.tasks.length ? '' : noticeKit ? noticeKit.tasks() : uiState('loading','正在读取…',{lines:2});
document.addEventListener('click',e=>{ const b=e.target.closest?.('[data-task-go]'); if (b) void noticeView().then(()=>{ if (!noticeKit) toast('没有打开，请重试'); else if (noticeKit.task(b.dataset.taskGo)) desk?.windows.close('tasks') }) });
LIVE.pendHtml = items => {
  const error = liveInbox.failed || (items.length && !noticeKit);
  return (error ? uiState('error','待处理没有加载完整',{action:'<button class="btn sm2" data-act="retryPending">重试</button>'}) : '') +
    (items.length && noticeKit ? noticeKit.html(items) : '');
};
document.addEventListener('click',e=>{ if (e.target.closest?.('[data-act="retryPending"]')) void livePending() });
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
  ]).then(async ([appr,notes])=>{
    let about = new Map();
    if (notes.status==='fulfilled' && notes.value?.items?.some(n=>/^task\./.test(n?.kind) && !n.read_at)) {
      const rows = await API.get('/v1/notifications/tasks').catch(()=>[]);
      if (Array.isArray(rows)) about = new Map(rows.map(t=>[t.notice_id,t]));
    }
    if (notes.value?.items?.length || appr.value?.length || S.tasks.length) await noticeView();
    if (version!==liveInbox.version || owner!==LIVE.uid) return;
    if (appr.status==='fulfilled' && Array.isArray(appr.value)) {
      liveInbox.approvals = appr.value.filter(a=>researchId(a?.id)).map(a=>({
        id:'a:'+a.id,real:a.id,type:'approval',kind:'appr',k:'等你批准',by:LIVE.keyOf[a.bot_id] || 'g',ws:S.ws,
        title:a.summary || a.op,path:a.path,at:a.created_at,task:a.task_id,
        acts:[['允许一次','primary','已允许'],['拒绝','','已拒绝']],
      }));
    } else if (appr.reason?.status===403) liveInbox.approvals=[];
    if (notes.status==='fulfilled' && Array.isArray(notes.value?.items) && (noticeKit || !notes.value.items.length)) {
      liveInbox.items = !noticeKit ? [] : noticeKit.items(notes.value.items,about);
    } else if (notes.reason?.status===403) liveInbox.items=[];
    const failed = (appr.reason?.status!==403 && !Array.isArray(appr.value)) ||
      (notes.reason?.status!==403 && !Array.isArray(notes.value?.items)) ||
      (!noticeKit && !!(notes.value?.items?.length || appr.value?.length));
    const changed = failed!==liveInbox.failed;
    liveInbox.failed = failed;
    noticesPaint(changed);
    noticeKit?.seen();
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
      await stepped(()=>API.post('/v1/approvals/'+p.real+(i===0?'/approve':'/deny'),i===0?{remember:false}:{}));
      liveInbox.approvals = liveInbox.approvals.filter(a=>a.real!==p.real);
    } else return;
    // A poll begun before this acknowledgement must not restore the old row.
    liveInbox.version++;
    noticesPaint();
    if (p.open && i===0) location.hash = p.open;
    if (p.go && i===0) return noticeKit.go(p.go);
    if (p.resend && i===0) return noticeKit.resend(p.resend);
    if (p.review && i===0) return noticeKit.review(p.review);
    if (p.plan && i===0) return noticeKit.plan(p.plan);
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
