/* RS-7: local draft order is keyed by queue item, never by variant. */
let rq = null, rqBound = false;
const rqCurrent = q => !!q && rq === q && q.scope === liveResearchScope();
const rqChanged = q => q.draft.some((row, i) => row.id !== q.queued[i].id);
const rqNatural = n => Number.isSafeInteger(n) && n >= 0;

function liveQueueReset() {
  if (rq && rq.revision !== null && !rq.saving && !rqChanged(rq)) keepResearch(rq.scope,'queue',rq);
  rq = null;
  rqPaint();
}

function rqPaint() {
  for (const panel of document.querySelectorAll('[data-live-queue]')) panel.outerHTML = liveQueuePanel();
}

function rqRead(q, reply, submitted = false) {
  if (reply.scope_id !== q.scope || !rqNatural(reply.revision)) throw new Error('queue');
  // Do not retain or render command, workdir, environment, submitted_by or notes.
  const seen = new Set();
  const pick = item => {
    if (typeof item.id !== 'string' || !item.id || typeof item.variant_id !== 'string' ||
      !item.variant_id || item.scope_id !== q.scope || seen.has(item.id)) throw new Error('item');
    seen.add(item.id);
    return { id: item.id, variant: item.variant_id, state: item.state, run: item.run_id,
      gpus: item.resources?.gpus, wait: item.wait_seconds, remaining: item.remaining_seconds };
  };
  const running = reply.running.map(pick), recent = reply.recent.map(pick);
  const active = new Map(q.running?.map(row => [row.id,row]));
  for (const row of running) {
    const prior = active.get(row.id);
    if (prior?.total && prior.run === row.run && rqNatural(row.remaining) && prior.remaining === row.remaining) {
      Object.assign(row, { total: prior.total, epoch: prior.epoch, requested: true });
    }
  }
  const queued = [...reply.queued].sort((a,b) => a.rank - b.rank).map(pick);
  const same = q.revision === reply.revision && queued.length === q.queued.length &&
    queued.every((row,i) => q.queued[i].id === row.id);
  if (submitted) q.previous = null;
  else if (!same && rqChanged(q)) q.previous = q.draft;
  const byId = new Map(queued.map(item => [item.id, item]));
  const draft = !submitted && same ? q.draft.map(row => byId.get(row.id)) : queued.slice();
  Object.assign(q, { running, queued, recent, draft, revision: reply.revision, error: '', blocked: false, drag: null });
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
    if (rq.revision !== null) { Object.assign(rq,{error:'',blocked:false,previous:null,drag:null}); rqPaint() }
  }
  const q = rq;
  // What the bots run on devices without the GPU queue (chat-jobs.js).
  if (typeof actsView === 'function') void actsView().then(() => LIVE.jobs.project(scope, rqPaint)).catch(() => {});
  if (q.saving) return;
  const request = ++q.request;
  if (q.revision === null) { q.error = ''; rqPaint() }
  try {
    const reply = await API.get('/v1/research/queue?scope=' + encodeURIComponent(scope));
    if (!rqCurrent(q) || q.request !== request) return;
    if (q.drag) { q.reloadAfterDrag = true; return }
    rqRead(q, reply);
  } catch (error) {
    if (!rqCurrent(q) || q.request !== request) return;
    rqFail(q, error, '队列更新失败，请刷新后再提交。');
  }
  rqPaint();
}

async function rqSubmit(q) {
  if (!rqCurrent(q) || q.saving || q.blocked || q.previous || !rqChanged(q)) return;
  q.request++; // Ignore an older GET even if it returns after the PUT.
  q.saving = true;
  q.error = '';
  rqPaint();
  try {
    const reply = await API.req('PUT', '/v1/research/queue/order', {
      scope: q.scope, revision: q.revision, item_ids: q.draft.map(row => row.id)
    });
    if (!rqCurrent(q)) return;
    rqRead(q, reply, true);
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
  return mins < 60 ? mins + ' 分钟' : Math.floor(mins / 60) + ' 小时' + (mins % 60 ? mins % 60 + ' 分钟' : '');
}

// Only use explicit epoch metrics, not elapsed time or a guessed total.
async function rqProgress(q, row) {
  const path = '/v1/experiments/' + encodeURIComponent(row.run);
  try {
    // Only a matched project, variant, queue item and run yields a server ETA.
    // For early epochs with no estimate, verify that association explicitly.
    if (!rqNatural(row.remaining)) {
      const link = await API.get('/v1/research/runs/' + encodeURIComponent(row.run));
      if (!rqCurrent(q) || !q.running.includes(row) || link.experiment_id !== row.run ||
        link.variant_id !== row.variant || link.queue_item_id !== row.id) return;
    }
    const [run, metrics] = await Promise.all([API.get(path), API.get(path + '/metrics')]);
    if (!rqCurrent(q) || !q.running.includes(row) || run.id !== row.run) return;
    const total = run.config?.epochs, step = metrics.find(m => m.key === 'epoch_seconds')?.last_step;
    if (!Number.isSafeInteger(total) || !rqNatural(step) || step >= total) return;
    row.epoch = step + 1;
    row.total = total;
    if (!q.drag) rqPaint();
  } catch { /* Optional progress. The queue remains usable if experiment details are unavailable. */ }
}

function liveQueuePanel() {
  const q = rqCurrent(rq) ? rq : null;
  const shell = html => `<div class="qwrap" data-live-queue><div class="qhead"><b>实验队列</b><button class="btn sm2" data-open-rules="auto">自动处理</button>
    <span class="small muted">拖动排队项调整优先级，提交后生效；点一行打开变体档案</span>
    ${q ? `<button class="iconbtn sm" data-rq="refresh" aria-label="刷新队列" ${q.saving?'disabled':''}>${ic('refresh',14)}</button>` : ''}</div>
    ${q?.error ? `<div class="qgrp" role="alert">${esc(q.error)}</div>` : ''}${html}</div>`;
  if (!q || q.revision === null) return shell(q?.error ? '' :
    `<div style="padding:0 14px">${liveResearchScope()?uiState('loading','正在读取队列…',{lines:4}):uiState('pick','请选择科研项目',{icon:'flask'})}</div>`);
  const bg = LIVE.jobs?.lanes(q.scope) || {n:0,m:0,run:'',done:''};
  const changed = rqChanged(q), lock = q.saving || q.blocked || !!q.previous;
  const count = new Map();
  for (const row of q.queued) count.set(row.variant, (count.get(row.variant) || 0) + 1);
  const label = row => esc(rqName(row) + (count.get(row.variant) > 1 ? ' · ' + row.id.slice(0,8) : ''));
  const title = row => `<span class="qt"><b>${label(row)}</b><span class="small muted">${esc(liveResearchVariant(row.variant)?.title || '')}</span></span>`;
  const gpu = (row, wait) => !rqNatural(row.gpus) ? '' : !row.gpus ? 'CPU' :
    wait ? '等 ' + row.gpus + ' 张空卡' : row.gpus + ' 张 GPU';
  const runRow = row => {
    if (row.state === 'running' && row.run && !row.requested && liveResearchVariant(row.variant)) {
      row.requested = true;
      queueMicrotask(() => { if (rqCurrent(q) && q.running.includes(row)) void rqProgress(q,row) });
    }
    const epochs = row.total ? `第 ${row.epoch}/${row.total} 轮` : row.state === 'dispatching' ? '派发中' : '运行中';
    const remaining = rqNatural(row.remaining) ? '预计剩余 ' + rqDuration(row.remaining) : '';
    return `<div class="qrow" role="listitem"><button class="qmain" data-rq="open" data-variant="${esc(row.variant)}">
      <span class="qring" aria-hidden="true" style="--p:${row.total ? 100 * row.epoch / row.total : 0}"></span>
      ${title(row)}<span class="qw"><span>${[gpu(row,false),epochs].filter(Boolean).join(' · ')}</span>
      <span class="small muted">${remaining}</span></span></button>
      <span class="qact" title="设备暂不支持暂停并保存检查点"><button disabled class="iconbtn sm" aria-label="暂停暂不可用">${ic('pause',14)}</button></span></div>`;
  };
  const positions = new Map(q.queued.map((row,i) => [row.id,i]));
  const queuedRow = (row,i) => {
    const moved = positions.get(row.id) - i;
    const wait = !changed && rqNatural(row.wait) && row.wait > 0 ? '预计等待 ' + rqDuration(row.wait) : '';
    return `<div class="qrow qdrag${moved?' moved':''}" draggable="${!lock}" data-qv="${esc(row.id)}" role="listitem">
      <span class="qgrip" aria-hidden="true">${ic('grip',14)}</span>
      <button class="qmain" data-rq="open" data-variant="${esc(row.variant)}"><span class="qpos num">${i+1}</span>${title(row)}
      <span class="qw"><span>${gpu(row,true)}</span><span class="small muted">${moved?`<b class="qmv">${moved>0?'↑':'↓'}${Math.abs(moved)}</b>` : wait}</span></span></button>
      <span class="qact qkeep"><button class="iconbtn sm" data-rq="up" aria-label="上移 ${label(row)}" ${lock||!i?'disabled':''}>${ic('up2',14)}</button>
      <button class="iconbtn sm" data-rq="down" aria-label="下移 ${label(row)}" ${lock||i===q.draft.length-1?'disabled':''}>${ic('chevD',14)}</button></span></div>`;
  };
  const ended = { done: '已完成', failed_to_start: '启动失败', cancelled: '已取消' };
  const recent = q.recent.map(row => `<button class="lk lk-var" data-rq="open" data-variant="${esc(row.variant)}">
    ${ic('history',14)}<span class="lsub">${label(row)} · ${ended[row.state] || '已结束'}</span></button>`).join('')+bg.done;
  const order = (q.previous || q.draft).map((row,i) => `${i+1}. ${label(row)}${positions.has(row.id)?'':'（已离队）'}`).join('　');
  const slot = (text, mark) => `<div class="qslot">${mark === 'ring' ? '<span class="qring" style="--p:0"></span>' : mark ? `<span class="qpos num">${mark}</span>` : ic('history',16)}<span>${text}<i></i></span></div>`;
  return shell(`<div class="qlanes${q.running.length+q.draft.length+q.recent.length+bg.n+bg.m?'':' none'}"><section><div class="qgrp">运行中 <span class="num">${q.running.length+bg.n}</span></div><div role="list">${q.running.map(runRow).join('')+bg.run || slot('没有在跑的实验','ring')}</div></section>
    <section><div class="qgrp">排队 <span class="num">${q.draft.length}</span>${changed||q.previous?'<span class="qdirty">未提交</span>':''}</div>
    <div role="list">${q.draft.map(queuedRow).join('') || slot('下一个会排在这里','1') + slot('','2')}</div></section>
    ${changed||q.previous?`<div class="qbar" role="status"><span style="max-height:6em;overflow:auto;overflow-wrap:anywhere">
      ${q.previous?'队列已变更，上方为最新顺序。原草稿：':'新顺序：'}${order}</span>
      <span class="qbtns"><button class="btn sm2" data-rq="reset" ${q.saving?'disabled':''}>${q.previous?'放弃草稿':'撤销'}</button>
      ${q.previous?'<button class="btn primary sm2" data-rq="restore">重用草稿</button>':
      `<button class="btn primary sm2" data-rq="commit" ${lock?'disabled':''}>${q.saving?'正在提交…':'提交到队列'}</button>`}</span></div>`:''}
    <section><div class="qgrp">最近完成</div>${recent?`<div class="lks" style="padding:0 14px">${recent}</div>`:slot('暂无记录','')}</section></div>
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
    if (act === 'reset') { q.draft = q.queued.slice(); q.previous = null }
    else if (act === 'restore' && q.previous) rqRestore(q);
    else if (act === 'up' || act === 'down') {
      const i = q.draft.findIndex(row => row.id === b.closest('[data-qv]').dataset.qv);
      const j = i + (act === 'up' ? -1 : 1);
      if (i < 0 || j < 0 || j >= q.draft.length) return;
      [q.draft[i], q.draft[j]] = [q.draft[j], q.draft[i]];
    }
    rqPaint();
  });

  // Capture real queue drags before the prototype's document-level sample handlers.
  const clear = () => document.querySelectorAll('[data-live-queue] .qdrag').forEach(row =>
    row.classList.remove('before','after','dragging'));
  for (const type of ['dragstart','dragover','drop','dragend']) document.addEventListener(type, e => {
    const row = e.target.closest?.('[data-live-queue] .qdrag'), q = rq;
    if (!rqCurrent(q)) return;
    if (type === 'dragstart') {
      if (!row || !row.draggable) return;
      e.stopPropagation();
      q.drag = row.dataset.qv;
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('text/plain', q.drag);
      row.classList.add('dragging');
      return;
    }
    if (!q.drag) return;
    e.stopPropagation();
    const source = q.drag;
    const target = row && row.dataset.qv !== source ? row.dataset.qv : null;
    if (type === 'dragover') {
      document.querySelectorAll('[data-live-queue] .qdrag:is(.before,.after)').forEach(n => n.classList.remove('before','after'));
      if (!target) return;
      e.preventDefault();
      const rect = row.getBoundingClientRect();
      row.classList.add(e.clientY < rect.top + rect.height / 2 ? 'before':'after');
      return;
    }
    q.drag = null;
    const after = row?.classList.contains('after');
    clear();
    if (q.reloadAfterDrag) { q.reloadAfterDrag = false; void liveQueueLoad(q.scope) }
    if (type !== 'drop') return;
    e.preventDefault();
    if (!target || q.saving || q.previous || q.blocked) return;
    const moved = q.draft.find(item => item.id === source);
    const others = q.draft.filter(item => item.id !== source);
    const index = others.findIndex(item => item.id === target);
    if (!moved || index < 0) return;
    others.splice(index + Number(after), 0, moved);
    q.draft = others;
    rqPaint();
  }, true);
}
