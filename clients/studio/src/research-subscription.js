/* Project-scoped WebSocket hints. The only data rendered here comes from
 * the existing authenticated readers, never from the event envelope. */
let researchSubscription = null;
const researchChanges = new Map([
  ['research.queue.changed','queue'],['research.queue.dispatched','queue runs'],
  ['research.auto.fired','notices history automation'],['research.report.ready','report'],
  ['research.snapshot.stale','snapshots'],['research.board.changed','board'],
  ['research.baseline.changed','baseline board'],['research.doc.revised','library knowledge'],
  ['research.finding.changed','library'],['research.claim.changed','library'],
  ['research.idea.changed','archive'],['research.variant.changed','archive'],
  ['research.reminder.changed','reminders automation'],['research.candidate.changed','audit'],['research.run.changed','runs board'],
  ['research.run.ended','runs board queue'],['research.test_eval.requested','runs'],
  ['research.test_eval.completed','runs board baseline'],
]);
for (const name of ['started','stage','check','error','nonfinite','stalled','stopped','finished','custom','best','plateau','evaluated','checkpoint','artifact','phase','resumed','note','alert','attention'])
  researchChanges.set('exp.run.'+name,'runs board queue');
for (const name of ['queue.dispatched','queue.failed_to_start','queue.held','gpu.freed','gpu.busy','device.offline'])
  researchChanges.set('exp.'+name,'queue');

const subscriptionCurrent = s => researchSubscription===s && s.project===researchCurrent &&
  s.owner===LIVE.uid && S.ws==='research' && LIVE.on && liveResearchScope()===s.scope &&
  document.visibilityState==='visible' && navigator.onLine;
const subscriptionSeq = value => {
  if (typeof value!=='string' || !/^\d{1,20}\.\d{1,19}$/.test(value)) return null;
  const [xid,id] = value.split('.').map(BigInt);
  return xid<2n**64n && id<2n**63n ? (xid<<63n)+id : null;
};

function subscriptionClose(s) {
  clearTimeout(s.retry);
  clearTimeout(s.timer);
  s.retry = s.timer = null;
  s.dirty.clear();
  const socket = s.socket;
  s.socket = null;
  if (socket) {
    socket.onopen = socket.onmessage = socket.onclose = null;
    socket.close();
  }
}
function liveResearchSubscriptionReset() {
  if (researchSubscription) subscriptionClose(researchSubscription);
  researchSubscription = null;
}
function liveResearchSubscriptionBind() {
  const scope = liveResearchScope();
  if (!LIVE.on || S.ws!=='research' || !researchProjects.has(scope) ||
      !scope.startsWith('user:'+LIVE.uid+'/domain:research/project:')) {
    liveResearchSubscriptionReset();
    return;
  }
  if (researchSubscription?.project!==researchCurrent || researchSubscription.owner!==LIVE.uid) {
    liveResearchSubscriptionReset();
    researchSubscription = {project:researchCurrent,scope,owner:LIVE.uid,channel:'research:'+scope,
      attempts:0,dirty:new Set(),cursor:null};
  }
  const s = researchSubscription;
  if (!subscriptionCurrent(s)) { subscriptionClose(s); return }
  if (!s.socket && !s.retry && !s.denied) subscriptionOpen(s);
}
function subscriptionRetry(s) {
  subscriptionClose(s);
  if (!subscriptionCurrent(s) || s.denied) return;
  s.retry = setTimeout(()=>{
    s.retry = null;
    if (subscriptionCurrent(s)) subscriptionOpen(s);
  },Math.min(1000*2**s.attempts++,15000));
}
function subscriptionOpen(s) {
  const endpoint = new URL('/v1/ws',location.href);
  endpoint.protocol = location.protocol==='https:' ? 'wss:' : 'ws:';
  let socket, subscribed = false;
  try { socket = s.socket = new WebSocket(endpoint) }
  catch { subscriptionRetry(s); return }
  const valid = () => s.socket===socket && subscriptionCurrent(s);
  function subscribe() {
    if (!valid()) return;
    const channel = {name:s.channel};
    if (s.cursor) channel.cursor = s.cursor;
    socket.send(JSON.stringify({op:'subscribe',channels:[channel]}));
  }
  socket.onopen = subscribe;
  socket.onclose = ({code})=>{
    if (s.socket!==socket) return;
    if ([4401,4403,1008].includes(code)) s.denied = true;
    subscriptionRetry(s);
  };
  socket.onmessage = event=>{
    if (!valid() || typeof event.data!=='string' || event.data.length>4096) return;
    let f;
    try { f = JSON.parse(event.data) } catch { return }
    if (f?.ch!==s.channel) return;
    if (f.op==='revoked' || f.op==='error') {
      s.denied = f.code!=='rate_limited' || f.op==='revoked';
      subscriptionRetry(s);
      return;
    }
    if (f.op==='resync') {
      subscribed = false;
      s.cursor = null;
      s.dirty.clear();
      subscribe();
      return;
    }
    const seq = subscriptionSeq(f.seq);
    if (seq===null) return;
    if (f.op==='subscribed') {
      if (subscribed) return;
      subscribed = true;
      s.attempts = 0;
      // The server sends the high-water mark before replaying (cursor, seq].
      // Do not skip the replay by moving a valid resume cursor to that mark.
      if (!s.cursor || seq<subscriptionSeq(s.cursor)) s.cursor = f.seq;
      if (s.connected || seq>0n) {
        for (const key of ['queue','archive','board','baseline','library','knowledge','snapshots','report','history','audit','reminders'])
          s.dirty.add(key);
        if (s.connected) s.dirty.add('notices');
        subscriptionSchedule(s);
      }
      s.connected = true;
      return;
    }
    if (!subscribed || f.op!==undefined || seq<=subscriptionSeq(s.cursor) || !researchChanges.has(f.type) ||
        !f.data || Object.keys(f.data).length!==1 ||
        !(researchId(f.data.id) || (f.type==='research.queue.changed' && Number.isInteger(f.data.id) && f.data.id>0))) return;
    s.cursor = f.seq;
    for (const key of researchChanges.get(f.type).split(' ')) s.dirty.add(key);
    if (f.type.startsWith('research.')) s.dirty.add('audit');
    subscriptionSchedule(s);
  };
}
window.addEventListener('pagehide',liveResearchSubscriptionReset);
for (const name of ['pageshow','online','offline']) window.addEventListener(name,liveResearchSubscriptionBind);
document.addEventListener('visibilitychange',liveResearchSubscriptionBind);

// Keep the composer, other open panes and the archive search field mounted.
function subscriptionArchivePaint() {
  for (const old of document.querySelectorAll('[data-live-archive]')) {
    const shell = old.closest('.xcq');
    const template = document.createElement('template');
    template.innerHTML = researchArchive();
    const next = template.content.querySelector('[data-live-archive]');
    const record = old.querySelector('[data-live-record][open]')?.dataset.liveRecord;
    if (shell && template.content.querySelector('.xcq')) {
      shell.querySelector('[data-list="exp"]').replaceChildren(...template.content.querySelector('[data-list="exp"]').childNodes);
      old.replaceWith(next);
    } else (shell || old).replaceWith(template.content);
    const fold = next.querySelector('[data-live-record]');
    if (fold && fold.dataset.liveRecord===record) fold.open = true;
  }
  void liveCodeBind();
}
// Only recheck already selected, verified snapshot IDs. A push must never
// cause the local draft text to be posted or create a new snapshot version.
async function subscriptionSnapshots(s, draft) {
  const socket = s.socket;
  for (const [id,snap] of draft.snaps) {
    const current = () => subscriptionCurrent(s) && s.socket===socket && draftCurrent(draft) && !draft.saving;
    if (!current()) return;
    try {
      const status = await API.get('/v1/research/snapshots/'+id+'/status');
      if (!current() || typeof status.stale!=='boolean' || !Array.isArray(status.changes)) return;
      for (const m of draft.check.materials) {
        if (m.id!==id || m.code!==snap.code || m.kind!==snap.kind) continue;
        m.status = status.stale?'stale':'current';
        const warnings = draft.check.warnings.filter(w=>w.reason!=='stale_snapshot' || w.code!==m.code || w.kind!==m.kind);
        if (status.stale) warnings.push({kind:m.kind,code:m.code,reason:'stale_snapshot'});
        draft.check.warnings = warnings;
      }
      draft.diff.delete(id);
      liveDraftPaint();
    } catch { /* Preserve the last confirmed check on a transient failure. */ }
  }
}
function subscriptionSchedule(s,delay=220) {
  if (!s.timer && s.dirty.size) s.timer = setTimeout(()=>{
    s.timer = null;
    if (!subscriptionCurrent(s) || !s.socket || !s.cursor) return;
    subscriptionFlush(s);
    subscriptionSchedule(s,700);
  },delay);
}
function subscriptionFlush(s) {
  // Never interrupt a confirmation, reorder, editor, or write in progress.
  const dialogs = [...document.querySelectorAll('dialog[open],[role="dialog"]')].filter(el=>el.getClientRects().length);
  // A Bot detail is itself a settings dialog. Only its read-only list can refresh
  // here, and only when there is no other dialog or outstanding decision.
  if (s.dirty.has('reminders') && dialogs.every(el=>el.closest('#mgmt'))) {
    const panel=document.querySelector('#mgmt [data-live-reminders]');
    if (!panel || !document.querySelector('#mgmt [data-reminder-refresh]:disabled')) {
      s.dirty.delete('reminders');
      if (panel) void liveProjectBots();
    }
  }
  if (s.dirty.delete('automation')) automationRefresh();
  if (dialogs.length) return;
  const take = (key,blocked) => !blocked && s.dirty.delete(key);
  const project = s.project, scope = s.scope, socket = s.socket;
  const baselineBusy = baselineState?.form.open || baselineState?.saving || baselineState?.phase==='loading';
  const archiveBusy = project.loading || baselineBusy || document.querySelector('[data-record-editor],[data-research-run][open],[data-test-review][open]');
  if (take('archive',archiveBusy)) {
    s.dirty.delete('runs');
    void researchLoadArchive(project,()=>{
      if (s.socket!==socket || !subscriptionCurrent(s)) return;
      if (document.querySelector('[data-record-editor]')) {
        s.dirty.add('archive');
        subscriptionSchedule(s);
      } else subscriptionArchivePaint();
    });
  } else if (take('runs',archiveBusy || project.runs.get(project.variant)===null)) {
    project.runs.clear();
    project.summaries.clear();
    if (project.variant) void researchLoadRuns(project,project.variant);
    for (const el of document.querySelectorAll('[data-live-record][open]')) void loadRecord(el);
  }
  if (take('queue',rq && (rq.drag || rq.saving || rq.previous || rqChanged(rq)))) void liveQueueLoad(scope);
  if (take('report',['loading','generating'].includes(liveReportState.phase)) && liveReportCurrent(liveReportState))
    void liveReportLoad(scope);
  if (take('board',baselineBusy || liveBoard?.busy || liveBoard?.saving) && liveBoard)
    void boardFetch(liveBoard,liveBoard.current?.id);
  if (take('baseline',baselineBusy) && baselineState) void liveBaselineLoad(scope,true);
  if (take('library',researchLibrary?.loading || researchLibrary?.saving) && libraryCurrent(researchLibrary))
    void libraryFetch(scope,researchLibrary.selected);
  if (take('knowledge',researchKnowledge?.loading || researchKnowledge?.opening) && knowledgeCurrent(researchKnowledge))
    void knowledgeLoad(scope);
  if (take('snapshots',researchDraft?.busy || researchDraft?.saving || s.checking) && researchDraft?.check) {
    s.checking = true;
    void subscriptionSnapshots(s,researchDraft).finally(()=>{s.checking=false});
  }
  if (take('history',researchAuto?.busy) && raCurrent(researchAuto) && researchAuto.detail?.history) {
    const rule = researchAuto.rules.get(researchAuto.detail.id);
    if (rule) void raPerform(researchAuto,'history',rule);
  }
  if (take('audit',liveAudit?.saving || liveAudit?.loading || liveAudit?.confirm) && auditCurrent(liveAudit) &&
      liveAudit.cursors.size<=1) auditStart(liveAudit.actor,liveAudit.notice,liveAudit.blocked);
  if (take('notices',liveInbox.request)) void livePending();
}
