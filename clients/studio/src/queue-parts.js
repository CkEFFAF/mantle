// What the queue panel needs once it is open: who takes work, why an item waits, how one ended,
// and the changes a person makes. Loaded with the panel, so the first screen does not carry it.
export function mountQueue({ API, esc, ic, toast, natural, name, duration, now, current, locked, changed, load, paint }) {
  document.head.insertAdjacentHTML('beforeend', `<style>
.qtags{display:flex;flex-wrap:wrap;justify-content:flex-end;align-items:center;gap:4px;margin-top:3px}
.qtag{box-sizing:border-box;max-width:180px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;padding:0 7px;border:1px solid transparent;border-radius:6px;font-size:11.5px;line-height:18px;font-weight:500;color:color-mix(in srgb,var(--tag) 55%,var(--fg));background:color-mix(in srgb,var(--tag) 16%,transparent)}
.qtag.card{background:none;border-color:color-mix(in srgb,var(--tag) 65%,transparent)}
.qtag.plain{color:var(--muted);background:var(--line2);border-color:var(--line)}
.qdevs{display:flex;flex-wrap:wrap;align-items:center;gap:6px 14px;padding:0 14px 8px;font-size:13px}.qdev small{color:var(--muted)}.qdev::before{content:"";display:inline-block;width:7px;height:7px;margin-right:6px;border-radius:50%;background:var(--ok)}.qdev.off::before{background:var(--amber)}
.qskip{display:inline-flex;align-items:center;gap:8px;margin-left:auto;color:var(--muted)}
.qdev{display:inline-flex;align-items:center;gap:6px}.qdev::before{margin-right:0!important}
.quse{height:26px;max-width:120px;padding:0 4px;border:1px solid var(--line);border-radius:7px;background:var(--surface);color:var(--fg);font-size:12px}
.qlost{color:var(--amber)}
.qact:has([data-rq-stop]){flex:none;width:auto}[data-rq-stop]:not(:disabled):hover{color:var(--rose);border-color:var(--rose)}
.qend{margin-bottom:0}.qend .qmain{display:grid;grid-template-columns:16px minmax(0,1fr) 136px minmax(0,120px) 124px 92px;gap:0 12px;padding:6px 8px;font-size:12.5px;color:var(--muted)}.qend .qmain>*{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.qend b{font-weight:500;font-size:13px;color:var(--fg)}.qmark{display:flex}.qat{text-align:right;color:var(--fg)}.qat,.qtook{font-variant-numeric:tabular-nums}.qend .ok{color:var(--ok)}.qend .bad{color:var(--rose)}.qend .qact{flex:0 0 32px}
.qmore{margin:6px 16px 4px}
@container (max-width:760px){.qend .qmain{grid-template-columns:16px minmax(0,1fr) auto}.qend b{grid-area:1/2}.qend .qat{grid-area:1/3}.qend .qsaid{grid-area:2/2}.qend .qtook{grid-area:2/3;text-align:right}.qend .qon{display:none}}
.qside{border-top:1px solid var(--line);margin-top:10px}.qside>summary{cursor:pointer;padding:11px 14px;font-size:13px;color:var(--muted)}.qside>summary b{color:var(--fg);font-weight:600;margin-right:8px}
@container (max-width:460px){.qtags{flex-direction:column;align-items:flex-end;gap:2px}.qtag{max-width:96px}.qact:has(.qhome){flex-wrap:wrap;justify-content:flex-end;max-width:124px}.qhome{order:1;flex:0 0 104px;width:104px}}
/* 贴着内容居中，右下角留给小墨。 */
.qbar{width:fit-content;max-width:calc(100% - 16px);box-sizing:border-box;margin:8px auto;padding:6px 6px 6px 16px;border-radius:999px;flex-wrap:nowrap;gap:14px}
.qbar>span:first-child{display:flex;align-items:center;gap:10px;color:var(--fg)}.qbar b{font-weight:600;white-space:nowrap}.qbar .qbtns{flex:none;flex-wrap:nowrap}.qbar .btn{border-radius:999px;white-space:nowrap}
.qmoves{display:flex;gap:12px;min-width:0;color:var(--muted)}.qmoves>span{display:flex;gap:5px;min-width:0;white-space:nowrap}.qmoves i{font-style:normal;overflow:hidden;text-overflow:ellipsis;max-width:180px}
.qbar.stale{border-radius:14px}
@container (max-width:460px){.qmoves{display:none}.qrow .qkeep:not(:has(.qhome)):has([data-rq=top]){flex-wrap:wrap;max-width:64px}}
.qscore{flex:none;display:flex;flex-direction:column;align-items:flex-end;gap:3px;margin:0 clamp(4px,3vw,48px) 0 4px;white-space:nowrap;font-size:12px;color:var(--muted)}.qscore small{font-size:12px}.qscore b{color:inherit}.qscore small b{color:var(--fg)}
@container (max-width:620px){.qscore small{display:none}.qscore{margin-inline:0}}
/* 窄面板：名字独占一行，分数和进度排在下一行，谁也不挤谁。 */
@container (max-width:760px){.qmain:has(>.qscore){flex-wrap:wrap;gap:5px 12px}.qmain:has(>.qscore)>.qt{flex:1 1 calc(100% - 34px)}.qmain>.qscore{margin:0 auto 0 34px;align-items:flex-start}.qmain:has(>.qscore)>.qw{margin-left:34px;max-width:calc(100% - 34px)}.qmain>.qscore:empty{display:none}.qmain:has(>.qscore:empty)>.qw{flex:1;align-items:flex-start;text-align:left}}
/* 排队的一行：名字先占位置，状态和要的资源放不下就排到下一行，不压到右边的按钮。 */
[data-live-queue] .qdrag .qw{min-width:0;max-width:50%;white-space:normal}
@container (max-width:1000px){[data-live-queue] .qdrag .qmain{display:grid;grid-template-columns:auto minmax(0,1fr);gap:2px 12px}[data-live-queue] .qdrag .qw{grid-column:2;flex-flow:row wrap;align-items:baseline;gap:0 10px;max-width:none;text-align:left}}
</style>`);
  function read(q, reply, submitted = false) {
    if (reply.scope_id !== q.scope || !natural(reply.revision)) throw new Error('queue');
    // Do not retain or render command, workdir, environment, submitted_by or notes.
    const seen = new Set();
    const pick = item => {
      if (typeof item.id !== 'string' || !item.id || typeof item.variant_id !== 'string' ||
        !item.variant_id || item.scope_id !== q.scope || seen.has(item.id)) throw new Error('item');
      seen.add(item.id);
      return { id: item.id, variant: item.variant_id, state: item.state, run: item.run_id,
        need: item.resources || {}, wait: item.wait_seconds, remaining: item.remaining_seconds,
        why: item.waiting, outcome: item.outcome, code: item.exit_code, device: item.device_id,
        epoch: item.epoch, total: item.epochs, usual: item.epochs_usual, cards: item.gpu_indexes, course: item.course,
        from: item.started_at, to: item.ended_at };
    };
    const running = reply.running.map(pick), recent = reply.recent.map(pick);
    const queued = [...reply.queued].sort((a,b) => a.rank - b.rank).map(pick);
    const same = q.revision === reply.revision && queued.length === q.queued.length &&
      queued.every((row,i) => q.queued[i].id === row.id);
    if (submitted) q.previous = null;
    else if (!same && changed(q)) q.previous = q.draft;
    const byId = new Map(queued.map(item => [item.id, item]));
    const draft = !submitted && same ? q.draft.map(row => byId.get(row.id)) : queued.slice();
    const devices = (reply.devices || []).filter(d => typeof d.device_id === 'string' && natural(d.gpus) && natural(d.free));
    q.names ||= new Map();
    for (const d of devices) if (d.name) q.names.set(d.device_id, String(d.name).slice(0,120));
    Object.assign(q, { devices, backfill: !!reply.backfill, held: !!reply.held, allowed: reply.allowed_devices || [] });
    Object.assign(q, { running, queued, recent, draft, revision: reply.revision, error: '', blocked: false, drag: null });
    void registered(q);
    void halts(q);
  }

  // Running items someone asked to stop: the device takes the request within seconds, or once it is back.
  let again = 0;
  const halting = (q, row) => !!row.run && !!q.halts?.has(row.run);
  async function halts(q) {
    clearTimeout(again);
    if (!q.running.some(row => row.run)) return void (q.halts = new Map());
    const request = q.request;
    let rows;
    try { rows = await API.get('/v1/research/stops?scope=' + encodeURIComponent(q.scope)) } catch { return }
    if (!current(q) || request !== q.request || !Array.isArray(rows)) return;
    const asked = new Map(rows.filter(s => s.run_id && ['approved', 'delivered'].includes(s.state)).map(s => [s.run_id, Date.parse(s.created_at) || 0]));
    const next = new Map(q.running.filter(row => asked.has(row.run)).map(row => [row.run, asked.get(row.run)]));
    const same = next.size === (q.halts?.size || 0) && [...next.keys()].every(id => q.halts.has(id));
    q.halts = next;
    if (!same && !q.drag) paint();
    // Look again soon, so the row leaves when the process does; the minute timer covers the rest.
    if (q.running.some(row => halting(q, row) && !lost(q, row) && Date.now() - next.get(row.run) < 3e5))
      again = setTimeout(() => { if (current(q) && document.visibilityState === 'visible' && document.querySelector('[data-live-queue]')) void load(q.scope) }, 6000);
  }
  async function halt(q, id) {
    const row = q.running.find(x => x.id === id);
    if (!row?.run || halting(q, row)) return;
    const more = (natural(row.epoch) ? `现在第 ${row.epoch} 轮。` : '') + '进程会直接结束，还没保存的进度会丢；已存的检查点和指标保留，停下后可以重新排队，从头再跑。' + (lost(q, row) ? '\n这台设备现在没有回应，要等它恢复连接才会停。' : '');
    if (!await uiAsk(`停止「${name(row)}」？\n${more}`, '停止', true) || !current(q) || halting(q, row)) return;
    // Not a change of the order: an unsent draft stays and does not block it.
    (q.halts ||= new Map()).set(row.run, Date.now());
    q.request++;
    paint();
    try {
      await API.req('POST', '/v1/research/runs/' + encodeURIComponent(row.run) + '/stop', { scope: q.scope, queue_item_id: row.id, reason: '所有者在队列里停止' });
      toast(lost(q, row) ? '已记下，设备恢复连接后停止' : '已通知设备停止');
    } catch (error) {
      q.halts.delete(row.run);
      toast(error?.status === 404 ? '它已经不在运行了' : '没有停下，请重试');
    }
    if (current(q)) { paint(); await load(q.scope) }
  }
  document.addEventListener('click', e => {
    const b = e.target.closest?.('[data-live-queue] [data-rq-stop]'), q = now();
    if (b && !b.disabled && current(q)) void halt(q, b.dataset.rqStop);
  });

  // Names are optional: without them a device shows the end of its id.
  async function names(q) {
    const missing = new Set(q.devices.filter(d => !q.names.has(d.device_id)).map(d => d.device_id));
    if (!missing.size) return;
    const request = q.request;
    try {
      const page = await API.get('/v1/devices?limit=100');
      if (!current(q) || request !== q.request) return;
      const before = q.names.size;
      for (const d of page.items) if (missing.has(d.id) && d.name) q.names.set(d.id, String(d.name).slice(0,120));
      if (q.names.size !== before && !q.drag) paint();
    } catch { /* The queue remains usable. */ }
  }
  // Where each repository is registered: a run of a fixed commit goes to those devices only.
  const fixed = n => !n.workdirs && n.code?.repo && mode(n) !== 'cpu';
  async function registered(q) {
    q.repos = null;
    q.repoFailed = false;
    if (!q.queued.some(row => fixed(row.need))) return;
    const request = q.request;
    try {
      const found = Object.create(null);
      for (const repo of await API.get('/v1/research/repos?scope=' + encodeURIComponent(q.scope)))
        if (repo.device_id) (found[repo.name] ||= []).push(repo.device_id);
      if (!current(q) || request !== q.request) return;
      q.repos = found;
    } catch {
      if (!current(q) || request !== q.request) return;
      q.repoFailed = true;
    }
    if (q.drag) q.reloadAfterDrag = true;
    else paint();
  }
  const device = (q, id) => q.names?.get(id) || '设备 ' + id.slice(-6);

  // One change to the queue, then the state the server has now.
  async function change(q, send, done) {
    if (!current(q) || locked(q) || changed(q)) return;
    q.request++;
    q.saving = true;
    paint();
    let failed = '';
    try { await send() }
    catch (error) { failed = error?.status === 409 ? '队列已变更，请核对后再试' : '没有成功，请重试' }
    if (!current(q)) return;
    q.saving = false;
    q.blocked = true;
    toast(failed || done);
    await load(q.scope);
  }

  // What a run takes. The bots plan it (m32 Q-02); one without a mode has not been planned yet.
  const mode = n => n.mode || (n.gpus === 0 ? 'cpu' : 'auto');
  const cards = n => natural(n.gpus) ? n.gpus : 1, num = n => Number.isFinite(n) && n > 0;
  function need({ need: n }) {
    const kind = mode(n), many = cards(n);
return [kind === 'cpu' ? '只用 CPU' : (kind === 'exclusive' ? '独占 ' : '') + many + ' 张卡' + (num(n.gpu_mem_gb) ? '，要 ' + n.gpu_mem_gb + ' GB 显存' : ''),
      num(n.cpus) && n.cpus + ' 线程', num(n.ram_gb) && '内存 ' + n.ram_gb + ' GB'].filter(Boolean).join(' · ');
  }
  const plan = row => `<span title="${esc(row.need.reason || '')}">${esc(need(row))}${num(row.need.gpu_mem_gb) || mode(row.need) !== 'auto' ? '' : ' · 等 Bot 规划'}</span>`;
  function why(row, changed) {
    const n = row.need, kind = mode(n);
    const card = kind === 'cpu' ? 'CPU' : num(n.gpu_mem_gb) ? '等卡上有位置' : '等 ' + cards(n) + ' 张空卡';
    return !changed && { held: '队列已暂停', offline: '设备没在接活', unplaceable: '没有合适的设备', behind: '等前面的', soon: '马上开始',
      spare: '空着的卡留给别人，在等', no_memory: '显存不够，在等', no_host: 'CPU 或内存不够，在等' }[row.why] || card;
  }
  // 在哪张卡上、第几轮、多少轮没有提升。轮次来自训练自己报的；总轮数没写明时按项目里最近的实验估。
  // 一眼看出在哪：服务器是实底标签，卡是描边标签，两组颜色不重复；CPU 用灰色。
  // 设备 id 按登记时间递增，排序后取色，新加的设备不会改掉原来的颜色。
  const hue = (list, i) => `--tag:var(--s${list[i % list.length]})`, MACHINES = [1, 7, 3, 5], CARDS = [2, 6, 4, 8];
  function machine(q, id, text) {
    const all = [...new Set([...(q.devices || []).map(d => d.device_id), ...(q.running || []).map(r => r.device)])].filter(Boolean).sort();
    return `<span class="qtag" data-tag="machine" style="${hue(MACHINES, Math.max(0, all.indexOf(id)))}" title="${esc(text)}">${esc(text)}</span>`;
  }
  const card = (text, i) => `<span class="qtag ${i === undefined ? 'plain' : 'card'}" data-tag="card"${i === undefined ? '' : ` style="${hue(CARDS, i)}"`}>${esc(text)}</span>`;
  const where = (q, row) => `<span class="qtags">${num(row.need.gpu_mem_gb) ? `<span class="small muted">显存 ${esc(row.need.gpu_mem_gb)} GB</span>` : ''}${row.device ? machine(q, row.device, device(q, row.device)) : ''}${
    row.cards?.length ? row.cards.map(i => card('GPU ' + i, i)).join('') : card(mode(row.need) === 'cpu' ? 'CPU' : cards(row.need) + ' 张 GPU')}</span>`;
  const far = row => row.state === 'dispatching' ? '派发中' : !natural(row.epoch) ? '运行中' : row.total ? `第 ${row.epoch}/${row.usual ? '约 ' : ''}${row.total} 轮` : `第 ${row.epoch} 轮`;
  function course(row) {
    const c = row.course;
    if (!c || !natural(c.after_best) || !c.after_best || !natural(c.best_step)) return '';
    const flat = natural(row.epoch) && row.epoch > c.best_step ? row.epoch - c.best_step : null;
    const tone = c.way === 'down' ? 'var(--rose);background:var(--rose-soft)' : c.way === 'flat' ? 'var(--amber);background:var(--amber-soft)' : 'var(--muted);background:var(--line2)';
    return `<span class="qcourse" data-way="${esc(c.way)}" title="${esc(c.metric)}：第 ${c.best_step} 轮最好 ${Number(c.best_value).toFixed(2)}，之后 ${c.after_best} 次验证没有超过" style="align-self:flex-start;max-width:100%;padding:1px 7px;border-radius:8px;font-size:11.5px;line-height:1.6;white-space:normal;color:${tone}">${flat ? flat + ' 轮未提升' : c.after_best + ' 次验证未提升'}${c.way === 'down' ? '，在变差' : ''} · 第 ${c.best_step} 轮最佳</span>`;
  }
  // The machine's queue worker went quiet: the run may go on or may be gone, nobody knows until it is back.
  const lost = (q, row) => q.devices?.some(d => d.device_id === row.device && !d.online);
  function run(q, row, title) {
    const gone = lost(q, row), left = !gone && !halting(q, row) && natural(row.remaining) ? '预计剩余 ' + duration(row.remaining) : '';
    const state = gone ? `<span class="qlost" title="这台机器没有回应，不确定还在不在跑；恢复连接后会更新">失联${natural(row.epoch) ? '，最后报到第 ' + row.epoch + ' 轮' : ''}</span>` : `<span>${halting(q, row) ? '正在停止…' : far(row)}</span>`;
    const said = halting(q, row) ? gone ? '已请求停止，等设备恢复连接' : '正在停止' : row.run && row.state === 'running' ? '停止' : '刚派发，开始后才能停';
    return `<div class="qrow" role="listitem"><button class="qmain" data-rq="open" data-variant="${esc(row.variant)}">
      <span class="qring" aria-hidden="true" style="--p:${row.total ? 100 * row.epoch / row.total : 0}"></span>
      ${title.replace(/<\/span>$/, () => course(row) + '</span>')}<span class="qscore" data-lab-score="${esc(row.variant)}"></span><span class="qw">${state}${where(q, row)}${left && `<span class="small muted">${left}</span>`}</span></button>
      <span class="qact qkeep" title="${said}"><button class="btn sm2" data-rq-stop="${esc(row.id)}" aria-label="${said} ${esc(name(row))}" ${said === '停止' ? '' : 'disabled'}>停止</button></span></div>`;
  }
  function tally(q, rows, more) {
    const gone = rows.filter(row => lost(q, row)).length;
    return `<span class="num">${rows.length - gone + more}</span>${gone ? ` <span class="qlost">失联 ${gone}</span>` : ''}`;
  }
  // Side jobs in one folded line: reading logs, importing results, offline analysis.
  let open = false;
  // Read at the click: the toggle event comes later and is lost when the panel repaints in between.
  document.addEventListener('click', e => { const fold = e.target.closest?.('[data-live-queue] .qside>summary'); if (fold) open = !fold.parentElement.open }, true);
  function side(q, main, title, label, lock) {
    const not = list => list.filter(row => !main(row)), on = not(q.running), next = not(q.draft), old = not(q.recent);
    if (!on.length && !next.length && !old.length) return '';
    const gone = on.filter(row => lost(q, row)).length;
    const said = [on.length - gone && '运行中 ' + (on.length - gone), gone && '失联 ' + gone, next.length && '排队 ' + next.length, old.length && '最近完成 ' + old.length].filter(Boolean).join(' · ');
    const waiting = row => `<div class="qrow" role="listitem" data-qv="${esc(row.id)}"><button class="qmain" data-rq="open" data-variant="${esc(row.variant)}">${title(row)}
      <span class="qw"><span>${why(row)}</span></span></button><span class="qact qkeep"><button class="iconbtn sm" data-rq="cancel" aria-label="取消 ${label(row)}" ${lock ? 'disabled' : ''}>${ic('x', 14)}</button></span></div>`;
    return `<details class="qside"${open ? ' open' : ''}><summary><b>后台任务</b>${said}</summary><div role="list">${on.map(row => run(q, row, title(row))).join('')}${next.map(waiting).join('')}</div>
      ${past(old.map(row => result(q, row, label)), 'side', lock)}</details>`;
  }

  // 每台设备让实验用几张卡，存在设备上，对所有项目的队列都有效（m32 Q-04）。
  function use(q, d, lock) {
    if (!d.gpus) return '';
    const most = Math.max(0, d.gpus - (d.spare_gpus || 0));
    const said = n => n === d.gpus ? '全部可用' : n ? '最多用 ' + n + ' 张' : '不派实验';
    return `<select class="quse" data-rq-use="${esc(d.device_id)}" title="实验最多用这台设备的几张卡，其余留给别人；正在跑的不会停" aria-label="${esc(device(q, d.device_id))} 给实验用几张卡" ${lock ? 'disabled' : ''}>${
      Array.from({ length: d.gpus + 1 }, (_, i) => d.gpus - i).map(n => `<option value="${n}"${n === most ? ' selected' : ''}>${said(n)}</option>`).join('')}</select>`;
  }
  // 在哪台跑：默认去任何一台代码已准备好的设备，指定一台是可选的设置（m32 Q-05）。
  // 固定提交的任务没有目录清单：登记了这个仓库的 GPU 设备都能跑，一台都没登记就不限。
  function able(q, n) {
    if (n.workdirs || !n.code?.repo) return Object.keys(n.workdirs || {});
    if (!q.repos) return [];
    const at = q.repos[n.code.repo];
    return (q.devices || []).filter(d => d.gpus && (!at || at.includes(d.device_id)) && (!q.allowed?.length || q.allowed.includes(d.device_id))).map(d => d.device_id);
  }
  function home(q, row, lock) {
    const n = row.need, pin = n.device_id || '', on = able(q, n);
    if (mode(n) === 'cpu') return '';
    if (fixed(n) && !q.repos) return q.repoFailed
      ? '<button class="lk qhome" data-rq="refresh" title="仓库设备查询失败，刷新队列重试">查询失败，重试</button>'
      : '<span class="small muted qhome" role="status">正在查询设备…</span>';
    const stale = fixed(n) && pin && !on.includes(pin);
    const all = [...new Set([...on, stale ? '' : pin].filter(Boolean))].sort();
    if (!all.length && !stale) return fixed(n) ? '<span class="small muted qhome">无可选设备</span>' : '';
    const names = all.map(id => device(q, id)).join('、');
    const hint = stale ? '已固定的 ' + device(q, pin) + ' 不在候选设备中，可改为自动或重新选择' :
      on.length > 1 ? '代码在 ' + names + ' 都准备好了，自动时哪台有空卡就去哪台' : '代码目前只在 ' + names + ' 准备好，所以只能去那里';
    return `<select class="quse qhome" data-rq-home title="${esc(hint)}" aria-label="${esc(name(row))} 在哪台设备跑" ${lock ? 'disabled' : ''}>
      ${stale ? `<option value="${esc(pin)}" selected disabled>固定设备不可选 · ${esc(device(q, pin))}</option>` : ''}
      <option value="">自动 · ${all.length} 台可跑</option>${all.map(id => `<option value="${esc(id)}"${id === pin ? ' selected' : ''}>只在 ${esc(device(q, id))}</option>`).join('')}</select>`;
  }
  function bar(q, lock) {
    const places = (q.devices || []).map(d => `<span class="qdev${d.online ? '' : ' off'}">${machine(q, d.device_id, device(q, d.device_id))}
      <small>${!d.online ? '没在接活' : d.free ? '空 ' + d.free + ' / ' + d.gpus + ' 张' : d.gpus + ' 张都在用'}${d.online && d.others > 0 ? ' · ' + d.others + ' 张有别人' : ''}</small>${use(q, d, lock)}</span>`).join('');
    if (!places && q.draft.length < 2) return '';
    return `<div class="qdevs">${places}<label class="qskip"><span class="switch"><input type="checkbox" data-rq-skip ${q.backfill ? 'checked' : ''} ${lock ? 'disabled' : ''} aria-label="前面的等卡时，让后面能跑的先跑"><span></span></span>能跑的先跑</label></div>`;
  }
  // ---- 调整顺序 ----
  // 只有人动过的项算移动过；被它们挤开的不算。草稿回到原样后重新记。
  const moved = (q, row) => !!q.touched?.has(row.id);
  const plain = row => !(typeof liveResearchVariant === 'function' && liveResearchVariant(row.variant)?.side);
  // 后台任务不在这个列表里：它们留在原来的名次，实验在其余名次里调整。
  function place(q, id, at) {
    const list = q.draft.filter(plain), old = list.findIndex(x => x.id === id), rest = list.filter(x => x.id !== id);
    const index = old < 0 ? -1 : at(rest, old);
    if (index < 0 || index > rest.length || index === old) return false;
    if (!changed(q) || !q.touched) q.touched = new Set();
    q.touched.add(id);
    rest.splice(index, 0, list[old]);
    q.draft = q.draft.map(x => plain(x) ? rest.shift() : x);
    return true;
  }
  const step = (q, to, id) => place(q, id, (rest, old) => ({ top: 0, up: old - 1, down: old + 1, last: rest.length })[to] ?? -1);
  const TOP = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 4h14M12 20V9M6.5 14.5 12 9l5.5 5.5"/></svg>';
  function tools(i, n, label, lock, dirty) {
    const b = (act, name, icon, off) => `<button class="iconbtn sm" data-rq="${act}" aria-label="${name} ${label}" title="${name}" ${off ? 'disabled' : ''}>${icon}</button>`;
    return b('top', '移到最前', TOP, lock || !i) + b('up', '上移', ic('up2', 14), lock || !i) + b('down', '下移', ic('chevD', 14), lock || i === n - 1) + b('cancel', '取消', ic('x', 14), lock || dirty);
  }
  function pending(q, main, draft, was, label, lock) {
    const wait = q.saving ? 'disabled' : '';
    if (q.previous) {
      const gone = q.previous.filter(row => main(row) && !was.has(row.id)), few = gone.slice(0, 2).map(label).join('、');
      return `<div class="qbar stale" role="status"><span>队列已变更，上方为最新顺序。${gone.length ? `原草稿里 ${few}${gone.length > 2 ? ` 等 ${gone.length} 项` : ''} 已离队。` : '原草稿还在。'}</span>
        <span class="qbtns"><button class="btn sm2" data-rq="reset" ${wait}>放弃草稿</button><button class="btn primary sm2" data-rq="restore">重用草稿</button></span></div>`;
    }
    const list = draft.map((row, i) => ({ row, from: was.get(row.id) + 1, to: i + 1 })).filter(x => moved(q, x.row) && x.from !== x.to);
    const said = list.slice(0, 2).map(x => `<span title="${label(x.row)}"><i>${label(x.row).split(' / ').slice(1).join(' / ') || label(x.row)}</i><span class="num">${x.from} → ${x.to}</span></span>`).join('');
    return `<div class="qbar" role="status"><span><b>${list.length ? `移动了 ${list.length} 项` : '顺序已改'}</b><span class="qmoves">${said}</span></span>
      <span class="qbtns"><button class="btn sm2" data-rq="reset" ${wait}>撤销</button><button class="btn primary sm2" data-rq="commit" ${lock ? 'disabled' : ''}>${q.saving ? '正在提交…' : '提交到队列'}</button></span></div>`;
  }
  // 右键菜单（right-click.js）。
  function menu(el) {
    const q = now(), id = el.dataset.qv, i = q?.draft.filter(plain).findIndex(x => x.id === id), n = q?.draft.filter(plain).length;
    if (!current(q) || i < 0) return [];
    const go = to => () => { if (current(q) && !locked(q) && step(q, to, id)) paint(); };
    const drop = el.querySelector('[data-rq=cancel]');
    return [{ icon: 'right', name: '打开变体档案', run: () => el.querySelector('[data-rq=open]').click() },
      { icon: 'up2', name: '移到最前', run: go('top'), off: locked(q) || !i }, { icon: 'chevD', name: '移到最后', run: go('last'), off: locked(q) || i === n - 1 },
      { icon: 'x', name: '取消排队', run: () => drop.click(), off: drop.disabled }];
  }

  // 最近完成：实验和 Bot 直接跑的命令排在一起，后完成的在上面。
  const SHORT = 8, whole = new Set();
  function clock(at) {
    const d = new Date(at || NaN);
    if (isNaN(d)) return '';
    const two = n => String(n).padStart(2, '0'), today = new Date(), days = Math.round((new Date(today).setHours(0,0,0,0) - new Date(d).setHours(0,0,0,0)) / 864e5);
    const day = days === 0 ? '今天' : days === 1 ? '昨天' : (d.getFullYear() === today.getFullYear() ? '' : d.getFullYear() + '-') + two(d.getMonth() + 1) + '-' + two(d.getDate());
    return `<time datetime="${esc(d.toISOString())}" title="完成于 ${esc(d.toLocaleString('zh-CN', { hour12: false }))}">${day} ${two(d.getHours())}:${two(d.getMinutes())}</time>`;
  }
  function result(q, row, label) {
    const said = { failed: '失败' + (Number.isSafeInteger(row.code) ? '（退出码 ' + row.code + '）' : ''), stopped: '已停止', lost: '中断，进程不在了' };
    const bad = row.state === 'failed_to_start' || ['failed', 'lost'].includes(row.outcome);
    const text = row.state === 'cancelled' ? '已取消' : row.state === 'failed_to_start' ? '启动失败' : said[row.outcome] || '已完成';
    return { id: row.id, variant: row.variant, html: label(row), said: text, bad, ok: text === '已完成', where: row.device ? device(q, row.device) : '', from: row.from, to: row.to };
  }
  function past(rows, key, lock) {
    const at = r => Date.parse(r.to) || 0, all = [...rows].sort((a, b) => at(b) - at(a)), open = whole.has(key);
    const line = r => {
      const took = (Date.parse(r.to) - Date.parse(r.from)) / 1000, name = r.html || esc(r.name);
      return `<div class="qrow qend" role="listitem"><button class="qmain" ${r.job ? `data-job-open="${esc(r.job)}"` : `data-rq="open" data-variant="${esc(r.variant)}"`}>
        <span class="qmark${r.bad ? ' bad' : r.ok ? ' ok' : ''}" aria-hidden="true">${ic(r.job ? 'monitor' : 'flask', 14)}</span>
        <b title="${name}">${name}</b><span class="qsaid${r.bad ? ' bad' : r.ok ? ' ok' : ''}">${esc(r.said)}</span><span class="qon">${esc(r.where || '')}</span>
        <span class="qtook">${took >= 0 ? '用时 ' + duration(Math.max(1, took)) : r.from ? '' : '没有开始'}</span><span class="qat">${clock(r.to)}</span></button>
        <span class="qact qkeep">${r.job ? '' : `<button class="iconbtn sm" data-rq="again" data-id="${esc(r.id)}" aria-label="重新排队 ${name}" title="重新排队" ${lock ? 'disabled' : ''}>${ic('refresh', 13)}</button>`}</span></div>`;
    };
    return !all.length ? '' : `<div role="list">${(open ? all : all.slice(0, SHORT)).map(line).join('')}</div>${
      all.length > SHORT ? `<button class="btn sm2 qmore" data-rq="more" data-key="${key}" aria-expanded="${open}">${open ? '收起' : `再看 ${all.length - SHORT} 条`}</button>` : ''}`;
  }
  const ended = (q, main, label, lock, jobs = []) => past([...q.recent.filter(main).map(row => result(q, row, label)), ...jobs], 'main', lock);
  // Before the panel's own click handler, which then repaints.
  document.addEventListener('click', e => {
    const key = e.target.closest?.('[data-live-queue] [data-rq="more"]')?.dataset.key;
    if (key) whole.has(key) ? whole.delete(key) : whole.add(key);
  }, true);
  function act(q, kind, b) {
    const at = '/v1/research/queue/items/';
    if (kind === 'again') return void change(q, () => API.req('POST', at + encodeURIComponent(b.dataset.id) + '/requeue'), '已排到最后');
    const row = q.queued.find(x => x.id === b.closest('[data-qv]').dataset.qv);
    if (row) void uiAsk(`不跑「${name(row)}」了？可以在最近完成里重新排队。`, '取消排队', true).then(yes => {
      if (yes) void change(q, () => API.req('DELETE', at + encodeURIComponent(row.id)), '已取消排队');
    });
  }
  document.addEventListener('change', e => {
    const at = now(), where = e.target.closest?.('[data-live-queue] [data-rq-home]');
    if (where && current(at)) {
      const id = where.closest('[data-qv]').dataset.qv, to = where.value || null;
      if (where.disabled || where.selectedOptions[0]?.disabled) return;
      return void change(at, () => API.req('PATCH', '/v1/research/queue/items/' + encodeURIComponent(id), { device_id: to }),
        to ? '只在 ' + device(at, to) + ' 跑' : '哪台有空卡就在哪台跑');
    }
    const pick = e.target.closest?.('[data-live-queue] [data-rq-use]');
    if (!pick || !current(at)) return;
    const d = at.devices.find(x => x.device_id === pick.dataset.rqUse), most = Number(pick.value);
    if (d) void change(at, () => API.req('PATCH', '/v1/research/queue/devices/' + encodeURIComponent(d.device_id), { spare_gpus: d.gpus - most }),
      device(at, d.device_id) + (most === d.gpus ? '：卡都可以用' : most ? `：最多用 ${most} 张，其余留给别人` : '：不再派占卡的实验'));
  });
  document.addEventListener('change', e => {
    const box = e.target.closest?.('[data-live-queue] [data-rq-skip]'), q = now();
    if (!box || !current(q)) return;
    const on = box.checked;
    void change(q, () => API.req('PATCH', '/v1/research/queue', { scope: q.scope, backfill: on, revision: q.revision }),
      on ? '能跑的会先跑' : '严格按顺序跑');
  });

  // 轮次一直在涨：开着面板时每分钟读一次，正在调顺序时不打扰。
  setInterval(() => {
    const q = now();
    if (document.visibilityState !== 'visible' || !current(q) || q.saving || q.drag || q.revision === null) return;
    if (q.running?.some(row => row.run) && document.querySelector('[data-live-queue]')) void load(q.scope);
  }, 60000);

  // Capture real queue drags before the prototype's document-level sample handlers.
  const clear = () => document.querySelectorAll('[data-live-queue] .qdrag').forEach(row =>
    row.classList.remove('before','after','dragging'));
  // One drag at a time: its list, the box that scrolls it, the pointer, and where a drop would put the row.
  let pull = null;
  // The nearest row counts, so the gaps between rows and the space beyond either end are places too.
  function aim() {
    const { list, y } = pull, rows = [...list.querySelectorAll('.qdrag')];
    rows.forEach(n => n.classList.remove('before','after'));
    pull.spot = null;
    const row = rows.find(n => y < n.getBoundingClientRect().bottom + 2) || rows.at(-1);
    if (!row) return;
    const rect = row.getBoundingClientRect(), after = y >= rect.top + rect.height / 2;
    pull.spot = { id: row.dataset.qv, after };
    if (row.dataset.qv !== now()?.drag) row.classList.add(after ? 'after' : 'before');
  }
  // Near the upper or lower edge the list scrolls by itself, faster closer to it, until its end is in view.
  function glide(time) {
    const p = pull, q = now();
    if (!p || !current(q) || !q.drag || !p.list.isConnected) { pull = null; return; }
    const passed = Math.min(50, time - (p.time || time)), box = p.box.getBoundingClientRect(), zone = Math.min(90, box.height / 4);
    p.time = time;
    p.frame = requestAnimationFrame(glide);
    if (time - p.seen > 600) return;   // The pointer left the window.
    const low = Math.min(box.bottom, innerHeight) - (p.list.closest('.qlanes')?.querySelector('.qbar')?.offsetHeight || 0);
    const up = Math.max(box.top, 0) + zone - p.y, down = p.y - (low - zone), ends = p.list.getBoundingClientRect();
    const way = up > 0 && ends.top < box.top + zone ? -up : down > 0 && ends.bottom > low - zone ? down : 0;
    if (!way) return;
    p.box.scrollTop += Math.sign(way) * Math.max(1, Math.min(1, Math.abs(way) / zone) * 1.6 * passed);
    aim();
  }
  function scroller(el) {
    for (let n = el; n; n = n.parentElement) if (/auto|scroll/.test(getComputedStyle(n).overflowY) && n.scrollHeight > n.clientHeight) return n;
    return document.scrollingElement;
  }
  for (const type of ['dragstart','dragover','drop','dragend']) document.addEventListener(type, e => {
    const q = now();
    if (!current(q)) return;
    if (type === 'dragstart') {
      const row = e.target.closest?.('[data-live-queue] .qdrag');
      if (!row || !row.draggable) return;
      e.stopPropagation();
      q.drag = row.dataset.qv;
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('text/plain', q.drag);
      row.classList.add('dragging');
      if (pull) cancelAnimationFrame(pull.frame);
      pull = { list: row.parentElement, box: scroller(row), y: e.clientY, seen: performance.now(), spot: null };
      pull.frame = requestAnimationFrame(glide);
      return;
    }
    if (!q.drag) return;
    e.stopPropagation();
    if (type === 'dragover') {
      if (!pull) return;
      const wide = pull.list.getBoundingClientRect();
      // Sideways out of the list there is nothing to drop on; above and below it there is.
      if (e.clientX < wide.left || e.clientX > wide.right) { pull.spot = null; pull.seen = 0; clear(); return; }
      e.preventDefault();
      pull.y = e.clientY;
      pull.seen = performance.now();
      aim();
      return;
    }
    const source = q.drag, spot = pull?.spot;
    if (pull) cancelAnimationFrame(pull.frame);
    pull = null;
    q.drag = null;
    clear();
    if (q.reloadAfterDrag) { q.reloadAfterDrag = false; void load(q.scope) }
    if (type !== 'drop') return;
    e.preventDefault();
    if (!spot || spot.id === source || q.saving || q.previous || q.blocked) return;
    if (place(q, source, rest => { const i = rest.findIndex(x => x.id === spot.id); return i < 0 ? -1 : i + Number(spot.after) })) paint();
  }, true);
  return { menu, moved, step, tools, pending, read, names, why, plan, home, bar, ended, act, run, tally, side };
}
