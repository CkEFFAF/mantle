/* ---------- 后台命令与权限请求（0011 §1.4、§4.6） ----------
 * Bot 放在设备上跑的命令：对话输入框上方单独的「后台」栏里一行、实验队列里一行，点开是自己的小窗口，有日志和停止。
 * Bot 缺管理员权限或实验 SDK 时，像手机一样弹出请求；当前对话的输入框上方已经有同一张卡时不重复弹。
 * 构建时并进 chat-activity.js。数据来自 /v1/background，由服务端记录，关掉页面不影响命令。
 */
const JOBS_CSS = `
#askJobs{container-type:inline-size;margin:0 12px 6px;border:1px solid var(--line);border-radius:10px;font-size:12.5px;color:var(--muted)} #askJobs[hidden]{display:none}
#askJobs .bgh,#askJobs [data-job]{box-sizing:border-box;display:flex;align-items:center;gap:8px;min-width:0;min-height:30px;width:100%;padding:2px 6px 2px 10px;text-align:left} #askJobs .bgh{color:inherit} #askJobs .bgh>svg:last-child{margin-left:auto;flex:none;transition:transform .15s} #askJobs .bgh[aria-expanded=true]>svg:last-child{transform:rotate(90deg)}
#askJobs .bgj{flex:none;display:inline-flex} #askJobs p{flex:1;min-width:0;margin:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--fg);cursor:pointer} #askJobs p small{display:block;overflow:hidden;text-overflow:ellipsis;color:var(--muted);font-size:11.5px;line-height:1.35} .qt>.jwh{white-space:normal;overflow-wrap:anywhere} #askJobs button,#askJobs time{flex:none} #askJobs time{font-variant-numeric:tabular-nums}
#askJobs .bge,.bge{flex:none;color:var(--fg);font-variant-numeric:tabular-nums} #askJobs .bgs{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap} #askJobs .bgl{max-height:220px;overflow:auto;border-top:1px solid var(--line2)} #askJobs [data-job] button{border:0;background:none;box-shadow:none;padding:4px;color:var(--muted)} #askJobs [data-job] button:hover{color:var(--fg);text-decoration:underline} @container (max-width:440px){#askJobs .bge~time{display:none}}
@media (max-width:760px){#askJobs .bgh,#askJobs [data-job]{min-height:44px}#askJobs [data-job]>time{display:none}}
#mjob{position:fixed;z-index:93;display:flex;flex-direction:column;width:min(640px,calc(100vw - 24px));height:min(480px,calc(100vh - 24px));min-width:320px;min-height:240px;border:1px solid var(--line);border-radius:14px;background:var(--surface);box-shadow:0 24px 70px var(--shadow);overflow:hidden;resize:both}
#mjob.moving{opacity:.94} #mjob>header{flex:none;display:flex;align-items:center;gap:8px;padding:8px 8px 8px 16px;border-bottom:1px solid var(--line2);cursor:move;user-select:none}
#mjob>header>div{flex:1;min-width:0;line-height:1.35} #mjob>header b,#mjob>header span{display:block;font-size:13.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap} #mjob>header span{font-size:12px;color:var(--muted)}
#mjob .jst{flex:none;display:flex;flex-wrap:wrap;align-items:center;gap:4px 14px;padding:10px 16px;font-size:12.5px;color:var(--muted)} #mjob .jst b{color:var(--fg);font-weight:600} #mjob .jst b.ok{color:var(--ok)} #mjob .jst b.no{color:var(--rose)} #mjob .jst .jgo{margin-left:auto;display:flex;gap:6px}
[data-live-queue] .qrow[data-job]{flex-wrap:wrap;row-gap:4px} [data-live-queue] .qrow[data-job] .qmain{flex:1 1 300px} [data-live-queue] .qrow[data-job] .qact{margin-left:auto;gap:6px;display:flex}
.jtr{align-self:flex-start;max-width:100%;padding:1px 7px;border-radius:8px;font-size:11.5px;line-height:1.6;white-space:normal;background:var(--amber-soft);color:var(--amber)} .jtr.down{background:var(--rose-soft);color:var(--rose)}
#mjob pre{margin:0;font:12px/1.6 var(--mono,ui-monospace,monospace);white-space:pre-wrap;overflow-wrap:anywhere} #mjob .jcmd{flex:none;margin:0 16px 10px;padding:8px 12px;max-height:84px;overflow:auto;border-radius:8px;background:var(--gray-soft)}
#mjob .jlog{flex:1;min-height:0;overflow:auto;padding:12px 16px;border-top:1px solid var(--line2)} #mjob .jlog:empty::before{content:attr(data-none);color:var(--muted);font-family:inherit}
@media (max-width:760px){#mjob{inset:0!important;width:100%!important;height:100%!important;border:0;border-radius:0;resize:none}#mjob>header{cursor:auto}}
#mperm{position:fixed;z-index:120;top:64px;left:50%;transform:translateX(-50%);box-sizing:border-box;width:min(400px,calc(100vw - 24px));padding:14px 16px;border:1px solid var(--line);border-radius:16px;background:var(--surface);box-shadow:0 18px 60px var(--shadow);animation:mpermin .22s ease-out} @keyframes mpermin{from{opacity:0;transform:translate(-50%,-14px)}}
@media (prefers-reduced-motion:reduce){#mperm{animation:none}} #mperm .cvpm{padding:0;border:0;background:none;box-shadow:none} #mperm .later{display:block;margin:8px auto 0;color:var(--muted);font-size:12px}
`;
const JOB_END = { done: ['成功', 'ok'], failed: ['失败', 'no'], stopped: ['已停止', ''], lost: ['失去联系', 'no'] };
function mountJobs({ LIVE, S, API, esc, ic, nameOf, spent, since, far, dueText, tick, chatNow, redraw, stepped }) {
  let queue = () => {};
  const CHAT = new Map(), LANES = new Map(), STOPS = new Set(), KNOWN = new Map(), LATER = new Set();
  const keep = rows => { for (const j of rows) KNOWN.set(j.id, j); return rows };
  const stateText = j => j.status === 'running' ? j.analysing ? '正在停下，停好就分析' : j.stopped_by ? '已请求停止' : '运行中' : JOB_END[j.status][0] + (j.exit_code ? `，退出码 ${j.exit_code}` : '') + ({ user: '（你停的）', rule: '（验证指标变差，自动停的）' }[j.stopped_by] || '') + (j.analysing && j.waking ? '，Bot 正要分析' : '');
  const read = async id => { const rows = await API.get('/v1/background?conversation_id=' + id).catch(() => null); if (Array.isArray(rows)) CHAT.set(id, keep(rows)); return rows };
  const of = id => (CHAT.get(id) || []).filter(j => LIVE.keyOf[j.bot_id]);
  const stopper = j => j.status !== 'running' ? '' : `<button type="button" class="btn sm2" data-job-stop="${esc(j.id)}"${STOPS.has(j.id) ? ' disabled' : ''}>${STOPS.has(j.id) ? '正在停…' : j.stopped_by ? '立即停止' : '停止'}</button>`;
  // 停下来并叫它的 Bot 分析这次运行。只在有实验记录时出现。
  const analyser = j => j.status !== 'running' || !j.run_id || j.analysing ? '' : `<button type="button" class="btn sm2" data-job-analyse="${esc(j.id)}" title="停止训练，由 ${esc(nameOf(j.bot_id))} 分析这次的结果"${STOPS.has(j.id) ? ' disabled' : ''}>停止并分析</button>`;
  // 主指标过了最佳点之后怎么样，由服务端按验证曲线算。
  const at = j => `第 ${j.best_step} ${j.epochs && j.best_step <= j.epochs ? '轮' : '步'}`;
  const course = j => !j.trend || j.trend === 'up' ? '' : `<span class="jtr ${j.trend}" title="${esc(j.trend_metric)}：${at(j)}最佳">${j.trend === 'down' ? '验证指标在变差' : '不再提高'} · ${at(j)}最佳，之后 ${j.after_best} 次没有超过</span>`;
  const due = j => j.due_at && j.status === 'running' ? `<time data-due="${esc(j.due_at)}">${esc(dueText(j.due_at))}</time>` : '';

  // 第几轮：每分钟从日志末尾读一次（0023 §3）。总轮数日志里没写时只显示当前轮。
  const epoch = j => j.epoch == null ? '' : j.epochs ? `第 ${j.epoch}/${j.epochs} 轮` : `第 ${j.epoch} 轮`;
  const ran = j => j.epoch != null && j.epochs ? Math.min(100, Math.round(100 * j.epoch / j.epochs)) : null;

  // 在哪台设备、哪块显卡。显卡先按命令里写的，之后以设备上看到的为准；还不知道时只写设备。
  const cards = j => j.gpus?.length ? 'GPU ' + j.gpus.join('、') : '';
  const where = j => esc([j.device, cards(j)].filter(Boolean).join(' · '));

  // 对话里单独的「后台」一栏，和「正在做」分开：Bot 这时不占用，说话也不会加进这些命令。
  const UNFOLD = new Set();
  function strip(id, busy) {
    const rows = of(id), form = document.getElementById('composer');
    let box = document.getElementById('askJobs');
    if (!box) { if (!rows.length || !form) return; box = Object.assign(document.createElement('div'), { id: 'askJobs' }); box.setAttribute('role', 'region'); box.setAttribute('aria-label', '后台命令') }
    const work = document.getElementById('askWork');
    if (form && box.nextElementSibling !== (work || form)) (work || form).before(box);
    box.hidden = !rows.length;
    // Chat rows disappear once delivered. An ended row with waking=false is waiting for the owner.
    const heldForReply = j => j.status !== 'running' && j.waking === false;
    const waiting = rows.filter(heldForReply).length;
    const outcome = j => stateText(j) + (heldForReply(j) ? '，等你答复后继续' : '，正在叫醒 ' + nameOf(j.bot_id));
    const line = j => `<div data-job="${esc(j.id)}"><span class="bgj">${ic('monitor', 14)}</span><p title="${esc(j.label)}" data-job-open="${esc(j.id)}">${esc(j.label)} <small>${j.status === 'running' ? `${where(j)} 后台` : esc(outcome(j))}</small></p>${j.status === 'running' ? `${epoch(j) ? `<span class="bge">${epoch(j)}</span>` : ''}${due(j) || since(j.started_at)}` : ''}<button type="button" class="btn sm2" data-job-open="${esc(j.id)}">日志</button>${stopper(j)}</div>${
      j.report && !busy.has(j.task_id) && !epoch(j) ? `<div class="farw">${far({ ...j.report, due: j.due_at }, null)}</div>` : ''}`;
    const open = UNFOLD.has(id);
    const html = rows.length < 2 ? rows.map(line).join('') : `<button type="button" class="bgh" data-jobs-fold="${esc(id)}" aria-expanded="${open}"><span class="bgj">${ic('monitor', 14)}</span><span class="bge">后台 ${rows.length} 个${waiting ? ` · ${waiting} 个等你答复` : ''}</span><span class="bgs">${[...rows].sort((a, b) => !epoch(a) - !epoch(b)).map(j => esc(j.label) + (epoch(j) ? ` ${j.epoch}${j.epochs ? '/' + j.epochs : ''}` : '') + (cards(j) ? `（${cards(j)}）` : '')).join(' · ')}</span>${ic('caret', 13)}</button>${open ? `<div class="bgl">${rows.map(line).join('')}</div>` : ''}`;
    if (box.dataset.html === html) return;
    const held = box.contains(document.activeElement) && document.activeElement.matches('[data-jobs-fold]');
    box.innerHTML = box.dataset.html = html;
    if (held) box.querySelector('[data-jobs-fold]')?.focus();
    tick();
  }

  // 实验队列里的行。训练走 GPU 队列，其余由 Bot 直接在设备上跑的在这里。
  async function project(scope, paint) {
    queue = paint; laned = scope;
    const rows = await API.get('/v1/background?scope=' + encodeURIComponent(scope)).catch(() => null);
    if (!Array.isArray(rows)) return;
    const was = JSON.stringify(LANES.get(scope) || []);
    LANES.set(scope, keep(rows));
    if (was !== JSON.stringify(rows)) paint();
  }
  // 轮数一直在涨，开着队列面板时隔一会儿读一次。
  setInterval(() => { if (laned && document.visibilityState === 'visible' && document.querySelector('[data-live-queue]')) void project(laned, queue) }, 30000);
  // 哪个实验；Bot 起它时没有登记的，可以叫它补上。
  const record = j => j.variant_id ? `<button type="button" class="btn sm2" data-research-variant="${esc(j.variant_id)}">记录</button>` : `<button type="button" class="btn sm2" data-hand="job:${esc(j.id)}" title="这个命令还没有实验记录">补登记</button>`;
  function lanes(scope) {
    const rows = LANES.get(scope) || [], on = rows.filter(j => j.status === 'running'), over = rows.filter(j => j.status !== 'running');
    setTimeout(tick, 0);
    const part = j => { if (ran(j) != null) return ran(j); const all = Date.parse(j.due_at) - Date.parse(j.started_at); return all > 0 ? Math.min(95, Math.max(0, Math.round(100 * (Date.now() - Date.parse(j.started_at)) / all))) : 0 };
    return { n: on.length, m: over.length,
      run: on.map(j => `<div class="qrow" role="listitem" data-job="${esc(j.id)}"><button class="qmain" data-job-open="${esc(j.id)}"><span class="qring" aria-hidden="true" style="--p:${part(j)}"></span><span class="qt"><b>${esc(j.label)}</b><span class="small muted jwh">${where(j)} · ${esc(nameOf(j.bot_id))}</span>${course(j)}</span><span class="qw"><span class="bge">${epoch(j) || since(j.started_at)}</span><span class="small muted">${due(j) || (epoch(j) ? since(j.started_at) : '')}</span></span></button><span class="qact qkeep">${record(j)}${analyser(j)}${stopper(j)}</span></div>`).join(''),
      past: over.map(j => ({ job: j.id, name: j.label, said: stateText(j), bad: JOB_END[j.status][1] === 'no', ok: j.status === 'done', where: j.device, from: j.started_at, to: j.ended_at })) };
  }

  // 日志窗口：自己的窗口，可以拖动和改大小；运行时每 5 秒读一次末尾。
  let view = null, timer = 0, laned = '';
  function draw() {
    const box = document.getElementById('mjob'), j = view && KNOWN.get(view.id);
    if (!box || !j) return;
    const [text, tone] = j.status === 'running' ? ['运行中', ''] : [stateText(j), JOB_END[j.status][1]];
    const html = `<b class="${tone}">${esc(text)}</b><span>${j.status === 'running' ? '已运行 ' + since(j.started_at) : '用时 ' + esc(spent(j.started_at, Date.parse(j.ended_at)))}</span>${epoch(j) ? `<b class="bge">${epoch(j)}</b>` : ''}${due(j)}${j.admin ? '<span>管理员身份</span>' : ''}<span>${esc(view.note || '')}</span>${course(j)}<span class="jgo">${analyser(j)}${stopper(j)}</span>`;
    box.querySelector('.jat').textContent = [nameOf(j.bot_id), j.device, cards(j), j.gpu_name].filter(Boolean).join(' · ');
    const line = box.querySelector('.jst'), log = box.querySelector('.jlog'), end = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
    if (line.dataset.html !== html) line.innerHTML = line.dataset.html = html;
    log.dataset.none = view.log == null ? '正在读取日志…' : '还没有输出';
    if (log.textContent !== (view.log || '')) { log.textContent = view.log || ''; if (end) log.scrollTop = log.scrollHeight }
    tick();
  }
  async function follow() {
    clearTimeout(timer);
    const now = view;
    if (!now) return;
    if (document.visibilityState === 'visible') {
      const found = await API.get(`/v1/background/${now.id}/log`).catch(() => null), j = KNOWN.get(now.id);
      if (view !== now) return;
      if (found) {
        now.log = found.text; now.note = !found.live && j.status === 'running' ? '设备暂时连不上，日志可能不是最新的' : '';
        if (found.status !== j.status) { if (j.conversation_id) await read(j.conversation_id); if (KNOWN.get(now.id).status === j.status) KNOWN.set(now.id, { ...j, status: found.status, ended_at: j.ended_at || new Date().toISOString() }) }
      } else { now.log ??= ''; now.note = '日志没有读到，正在重试' }
      if (view !== now) return;
      draw();
    }
    if (KNOWN.get(now.id).status === 'running') timer = setTimeout(follow, 5000);
  }
  function open(id, from) {
    const j = KNOWN.get(id);
    if (!j) return;
    document.getElementById('mjob')?.remove();
    const box = Object.assign(document.createElement('section'), { id: 'mjob' });
    box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', j.label);
    box.innerHTML = `<header tabindex="0" title="按住拖动">${ic('monitor', 16)}<div><b>${esc(j.label)}</b><span class="jat"></span></div><button type="button" class="iconbtn" data-job-close aria-label="关闭">${ic('x', 16)}</button></header><div class="jst"></div><pre class="jcmd">${esc(j.command)}</pre><pre class="jlog" tabindex="0" aria-label="日志"></pre>`;
    document.body.append(box);
    view = { id, log: null, from };
    draw();
    const put = movable(box, 'header', () => {}), r = from?.getBoundingClientRect();
    if (innerWidth > 760) put(r ? Math.min(r.left, innerWidth - box.offsetWidth - 12) : (innerWidth - box.offsetWidth) / 2, r && r.top > innerHeight / 2 ? r.top - box.offsetHeight - 10 : r ? r.bottom + 10 : 80);
    box.querySelector('[data-job-close]').focus();
    void follow();
  }
  function close() { const from = view?.from; view = null; clearTimeout(timer); document.getElementById('mjob')?.remove(); if (from?.isConnected) from.focus?.() }
  async function stop(id, analyse) {
    const j = KNOWN.get(id), best = j?.trend && j.after_best ? `现在第 ${j.epoch ?? '—'} 轮，${at(j)}最佳，之后 ${j.after_best} 次验证没有超过。\n` : '';
    if (STOPS.has(id) || !await uiAsk(analyse ? `停止「${j?.label || '这次训练'}」并分析？\n${best}先让代码保存，再由 ${nameOf(j?.bot_id)} 对比上一版和基线，写出结论。检查点和指标都保留。` : `停止「${j?.label || '这个命令'}」？它启动的进程会一起结束，已写出的文件保留。`, analyse ? '停止并分析' : '停止', !analyse) || STOPS.has(id)) return;
    const paint = () => { redraw(); draw(); queue() };
    STOPS.add(id); paint();
    try {
      const now = await API.post(`/v1/background/${id}/stop${analyse ? '?analyse=true' : ''}`);
      KNOWN.set(id, now);
      for (const map of [CHAT, LANES]) for (const [k, rows] of map) map.set(k, rows.map(j => j.id === id ? now : j));
    } catch (error) { LIVE.toast?.(error.status === 409 ? '它已经结束了' : error.status === 503 ? '设备没有回应，可能还在运行。连上后再试一次' : '没有停下，请重试') }
    STOPS.delete(id); paint();
  }

  // 权限请求。S.pending 由页面自己的轮询更新，这里不另外取。
  const wants = p => p.type === 'approval' && /run as administrator|use the experiment SDK/.test(p.title);
  function ask() {
    const box = document.getElementById('mperm'), inTray = document.querySelector('#askTray:not([hidden]) .cvpm');
    const p = inTray || !LIVE.on || document.visibilityState !== 'visible' ? null : (S.pending || []).find(x => wants(x) && !LATER.has(x.id));
    if (!p) return void box?.remove();
    if (!LIVE.permCard) return void LIVE.chat?.needAsks?.();
    if (box?.dataset.id === p.id) return;
    box?.remove();
    const el = Object.assign(document.createElement('section'), { id: 'mperm' });
    el.dataset.id = p.id; el.dataset.real = p.real;
    el.setAttribute('role', 'alertdialog'); el.setAttribute('aria-label', '权限请求');
    el.innerHTML = LIVE.permCard(/^May /.test(p.title) ? p.title : `May ${nameOf(LIVE.idOf[p.by])} ${p.title}?`, 'data-perm') + '<button type="button" class="later" data-perm-later>稍后再说</button>';
    document.body.append(el);
  }
  async function decide(button) {
    const box = button.closest('#mperm'), pick = button.dataset.option, all = box.querySelectorAll('button');
    for (const b of all) b.disabled = true;
    try {
      await stepped(() => API.post(`/v1/approvals/${box.dataset.real}/decide`, { decision: pick }));
      LATER.add(box.dataset.id); box.remove();
      LIVE.toast?.(pick === 'deny' ? '没有允许，Bot 会先做不需要它的部分' : '已允许，Bot 接着做'); void LIVE.reload?.();
    } catch (error) {
      for (const b of all) b.disabled = false;
      if (error.code === 'cancelled') return;
      if (error.status === 409 && !error.details?.reason) { LATER.add(box.dataset.id); box.remove() }
      LIVE.toast?.(LIVE.permTrouble(error));
    }
  }
  setInterval(ask, 2000);
  document.addEventListener('click', e => {
    const study = e.target.closest('[data-job-analyse]'), halt = e.target.closest('[data-job-stop]'), show = e.target.closest('[data-job-open]'), perm = e.target.closest('[data-perm]');
    const fold = e.target.closest('[data-jobs-fold]')?.dataset.jobsFold;
    if (fold) { if (!UNFOLD.delete(fold)) UNFOLD.add(fold); return redraw() }
    if (study) return void stop(study.dataset.jobAnalyse, true);
    if (halt) return void stop(halt.dataset.jobStop);
    if (show) return open(show.dataset.jobOpen, show);
    if (e.target.closest('[data-job-close]')) return close();
    if (perm) return void decide(perm);
    if (e.target.closest('[data-perm-later]')) { const box = document.getElementById('mperm'); LATER.add(box.dataset.id); box.remove() }
  });
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || !view || !e.target.closest('#mjob')) return;
    e.preventDefault(); e.stopPropagation(); close();
  }, true);
  LIVE.jobs = { project, lanes, known: id => KNOWN.get(id), ofRun: id => [...KNOWN.values()].find(j => j.run_id === id) };
  return { read, of, strip };
}
