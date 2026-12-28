/* RS-7: local draft order is keyed by queue item, never by variant. */
let rq = null, rqBound = false, rqMore = null, rqParts = null;
const rqCurrent = q => !!q && rq === q && q.scope === liveResearchScope();
const rqChanged = q => q.draft.some((row, i) => row.id !== q.queued[i].id);
const rqLocked = q => q.saving || q.blocked || !!q.previous;
const rqNatural = n => Number.isSafeInteger(n) && n >= 0;

function liveQueueReset() {
  if (rq && rq.revision !== null && !rq.saving && !rqChanged(rq)) keepResearch(rq.scope,'queue',rq);
  rq = null;
  rqPaint();
}

function rqPaint() {
  for (const panel of document.querySelectorAll('[data-live-queue]')) panel.outerHTML = liveQueuePanel();
  LIVE.scored?.(rq);
}

function rqFail(q, error, message) {
  if ([401,403,404].includes(error?.status)) {
    Object.assign(q, { running: [], queued: [], recent: [], draft: [], previous: null, revision: null });
    message = '当前项目的队列不可用。';
  }
  q.error = message;
  q.blocked = true;
  q.drag = null;
}

async function liveQueueLoad(scope) {
  if (!scope || scope !== liveResearchScope()) return;
  if (!rq || rq.scope !== scope) {
    rq = { scope, revision: null, queued: [], draft: [], request: 0, ...keptResearch(scope,'queue') };
    if (rq.revision !== null) { Object.assign(rq,{error:'',blocked:true,previous:null,drag:null}); rqPaint() }
  }
  const q = rq;
  rqParts ??= import('/studio/queue-parts.js?v=__QUEUE_TAG__').then(m => {
    rqMore = m.mountQueue({ API, esc, ic, toast, natural: rqNatural, name: rqName, duration: rqDuration, now: () => rq, current: rqCurrent, locked: rqLocked, changed: rqChanged, load: liveQueueLoad, paint: rqPaint });
  }).catch(error => { rqParts = null; throw error });
  // What the bots run on devices without the GPU queue (chat-jobs.js).
  if (typeof actsView === 'function') void actsView().then(() => LIVE.jobs.project(scope, rqPaint)).catch(() => {});
  if (q.saving) return;
  const request = ++q.request;
  if (q.revision === null) { q.error = ''; rqPaint() }
  try {
    const [reply] = await Promise.all([API.get('/v1/research/queue?scope=' + encodeURIComponent(scope)), rqParts]);
    if (!rqCurrent(q) || q.request !== request) return;
    if (q.drag) { q.reloadAfterDrag = true; return }
    rqMore.read(q, reply);
    void rqMore.names(q);
  } catch (error) {
    if (!rqCurrent(q) || q.request !== request) return;
    rqFail(q, error, '队列更新失败，请刷新后再提交。');
  }
  rqPaint();
}

async function rqSubmit(q) {
  if (!rqCurrent(q) || rqLocked(q) || !rqChanged(q)) return;
  q.request++; // Ignore an older GET even if it returns after the PUT.
  q.saving = true;
  q.error = '';
  rqPaint();
  try {
    const reply = await API.req('PUT', '/v1/research/queue/order', {
      scope: q.scope, revision: q.revision, item_ids: q.draft.map(row => row.id)
    });
    if (!rqCurrent(q)) return;
    rqMore.read(q, reply, true);
    toast('已提交队列顺序');
  } catch (error) {
    if (!rqCurrent(q)) return;
    if (error.status === 409) {
      q.saving = false;
      q.blocked = true;
      q.error = '队列已变更，正在获取最新顺序…';
      rqPaint();
      await liveQueueLoad(q.scope);
      return;
    }
    rqFail(q, error, '无法确认提交结果，草稿已保留。请刷新后核对。');
  } finally {
    if (rqCurrent(q)) { q.saving = false; rqPaint() }
  }
}

// Keep newly arrived entries in their server positions, omit entries already dispatched.
function rqRestore(q) {
  const prior = new Set(q.previous.map(row => row.id));
  const pending = new Map(q.queued.map(row => [row.id,row]));
  const remaining = q.previous.filter(row => pending.has(row.id)).map(row => pending.get(row.id));
  let i = 0;
  q.draft = q.queued.map(row => prior.has(row.id) ? remaining[i++] : row);
  q.previous = null;
}

function rqName(row) {
  const v = liveResearchVariant(row.variant);
  return v ? v.idea + ' / ' + v.slug : '变体 ' + row.variant.slice(0,8);
}

function rqDuration(n) {
  const mins = Math.ceil(n / 60);
  return mins < 60 ? mins + ' 分钟' : Math.floor(mins / 60) + ' 小时' + (mins % 60 ? ' ' + mins % 60 + ' 分钟' : '');
}

function liveQueuePanel() {
  const q = rqCurrent(rq) ? rq : null;
  const shell = html => `<div class="qwrap" data-live-queue><div class="qhead"><b>实验队列</b><button class="btn sm2" data-open-rules="auto">自动处理</button>
    <span class="small muted">拖动排队项调整优先级，提交后生效；点一行打开变体档案</span>
    ${q ? `<button class="iconbtn sm" data-rq="refresh" aria-label="刷新队列" ${q.saving?'disabled':''}>${ic('refresh',14)}</button>` : ''}</div>
    ${q?.error ? `<div class="qgrp" role="alert">${esc(q.error)}</div>` : ''}${html}</div>`;
  if (!q || q.revision === null) return shell(q?.error ? '' :
    `<div style="padding:0 14px">${liveResearchScope()?uiState('loading','正在读取队列…',{lines:4}):uiState('pick','请选择科研项目',{icon:'flask'})}</div>`);
  const bg = LIVE.jobs?.lanes(q.scope) || {n:0,m:0,run:'',past:[]};
  const changed = rqChanged(q), lock = rqLocked(q);
  const count = new Map();
  for (const row of q.queued) count.set(row.variant, (count.get(row.variant) || 0) + 1);
  const label = row => esc(rqName(row) + (count.get(row.variant) > 1 ? ' · ' + row.id.slice(0,8) : ''));
  const named = row => { const v = liveResearchVariant(row.variant), tag = v?.family && typeof researchFamily === 'function' && researchFamily(v.family); return tag ? tag + label(row).slice(esc(v.idea + ' / ').length) : label(row) };
  const title = row => `<span class="qt"><b>${named(row)}</b><span class="small muted">${esc(liveResearchVariant(row.variant)?.title || '')}</span></span>`;
  // Side jobs (ideas tagged 运维) are no experiments: queue-parts.js folds them into one line.
  const main = row => !liveResearchVariant(row.variant)?.side;
  const draft = q.draft.filter(main), on = q.running.filter(main);
  const runRow = row => rqMore.run(q,row,title(row));
  const positions = new Map(q.queued.filter(main).map((row,i) => [row.id,i]));
  const queuedRow = (row,i) => {
    const moved = positions.get(row.id) - i;
    const wait = !changed && rqNatural(row.wait) && row.wait > 0 ? '预计等待 ' + rqDuration(row.wait) : '';
    return `<div class="qrow qdrag${moved?' moved':''}" draggable="${!lock}" data-qv="${esc(row.id)}" role="listitem">
      <span class="qgrip" aria-hidden="true">${ic('grip',14)}</span>
      <button class="qmain" data-rq="open" data-variant="${esc(row.variant)}"><span class="qpos num">${i+1}</span>${title(row)}
      <span class="qw"><span>${rqMore.why(row,changed)}</span><span class="small muted">${moved?`<b class="qmv">${moved>0?'↑':'↓'}${Math.abs(moved)}</b>` : wait || rqMore.plan(row)}</span></span></button>
      <span class="qact qkeep">${rqMore.home(q,row,lock||changed)}<button class="iconbtn sm" data-rq="up" aria-label="上移 ${label(row)}" ${lock||!i?'disabled':''}>${ic('up2',14)}</button>
      <button class="iconbtn sm" data-rq="down" aria-label="下移 ${label(row)}" ${lock||i===draft.length-1?'disabled':''}>${ic('chevD',14)}</button>
      <button class="iconbtn sm" data-rq="cancel" aria-label="取消 ${label(row)}" ${lock||changed?'disabled':''}>${ic('x',14)}</button></span></div>`;
  };
  const recent = rqMore.ended(q, main, label, lock||changed, bg.past);
  const order = (q.previous?.filter(main) || draft).map((row,i) => `${i+1}. ${label(row)}${positions.has(row.id)?'':'（已离队）'}`).join('　');
  const slot = (text, mark) => `<div class="qslot">${mark === 'ring' ? '<span class="qring" style="--p:0"></span>' : mark ? `<span class="qpos num">${mark}</span>` : ic('history',16)}<span>${text}<i></i></span></div>`;
  return shell(`<div class="qlanes${on.length+draft.length+recent.length+bg.n+bg.m?'':' none'}"><section><div class="qgrp">运行中 ${rqMore.tally(q,on,bg.n)}</div><div role="list">${on.map(runRow).join('')+bg.run || slot('没有在跑的实验','ring')}</div></section>
    <section><div class="qgrp">排队 <span class="num">${draft.length}</span>${changed||q.previous?'<span class="qdirty">未提交</span>':''}</div>
    ${rqMore.bar(q, lock||changed)}
    <div role="list">${draft.map(queuedRow).join('') || slot('下一个会排在这里','1') + slot('','2')}</div></section>
    ${changed||q.previous?`<div class="qbar" role="status"><span style="max-height:6em;overflow:auto;overflow-wrap:anywhere">
      ${q.previous?'队列已变更，上方为最新顺序。原草稿：':'新顺序：'}${order}</span>
      <span class="qbtns"><button class="btn sm2" data-rq="reset" ${q.saving?'disabled':''}>${q.previous?'放弃草稿':'撤销'}</button>
      ${q.previous?'<button class="btn primary sm2" data-rq="restore">重用草稿</button>':
      `<button class="btn primary sm2" data-rq="commit" ${lock?'disabled':''}>${q.saving?'正在提交…':'提交到队列'}</button>`}</span></div>`:''}
    <section><div class="qgrp">最近完成</div>${recent||slot('暂无记录','')}</section></div>${rqMore.side(q, main, title, label, lock||changed)}
    <p class="small muted" style="padding:10px 14px 16px;margin:0">${typeof labAsk === 'function' ? labAsk() : ''}怎么提交、怎么命名见 ${typeof liveResearchOpenManual === 'function' ?
      '<button class="lk lk-man" data-rq="manual">M-02</button>' : '手册 M-02'}</p>`);
}

function liveQueueBind() {
  if (rqBound) return;
  rqBound = true;
  document.addEventListener('click', e => {
    const b = e.target.closest?.('[data-live-queue] [data-rq]'), q = rq;
    if (!b || b.disabled || !rqCurrent(q)) return;
    const act = b.dataset.rq;
    if (act === 'open') return liveResearchVariant(b.dataset.variant) ?
      liveResearchOpenVariant(b.dataset.variant) : toast('当前项目中找不到这个变体');
    if (act === 'manual') return liveResearchOpenManual('M-02');
    if (q.saving) return;
    if (act === 'refresh') return void liveQueueLoad(q.scope);
    if (act === 'commit') return void rqSubmit(q);
    if (act === 'cancel' || act === 'again') return void rqMore.act(q, act, b);
    if (act === 'reset') { q.draft = q.queued.slice(); q.previous = null }
    else if (act === 'restore' && q.previous) rqRestore(q);
    else if (act === 'up' || act === 'down') {
      const i = q.draft.findIndex(row => row.id === b.closest('[data-qv]').dataset.qv);
      const step = act === 'up' ? -1 : 1;
      let j = i + step;
      while (q.draft[j] && liveResearchVariant(q.draft[j].variant)?.side) j += step;
      if (i < 0 || !q.draft[j]) return;
      [q.draft[i], q.draft[j]] = [q.draft[j], q.draft[i]];
    }
    rqPaint();
  });
}
