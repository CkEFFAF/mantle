/* The experiment board: cards in a grid, a menu on each card, and the window that edits them. Loaded when a board is shown. */
/*@CHARTS@*/
/*@EDITOR@*/
/*@LAB@*/

export function mountBoards(ctx) {
  const { S, API, esc, ic, uiState, toast, number, state: board, repaint, reload, baselines, baselineId, register, eligible, movable } = ctx;
  const charts = boardCharts(ctx);
  const lab = boardLab({ ...ctx, menu: (...a) => menu(...a), onBoard: id => onBoard(id), putOnBoard: (...a) => putOnBoard(...a) }, charts);
  const slots = new Map();
  const colour = id => { if (!slots.has(id)) slots.set(id, new Map()); return charts.colours(slots.get(id)) };
  const copy = value => JSON.parse(JSON.stringify(value));
  let undo = null;

  const span = { s: 3, m: 6, l: 12 };
  // Cards fill their row: what is left over goes to the last wide card of it.
  function widths(defs) {
    const out = defs.map(d => span[charts.sizeOf(d)]);
    let from = 0, used = 0;
    const close = to => { const left = 12 - used; if (left > 0) for (let i = to - 1; i >= from; i--) if (out[i] > 3) { out[i] += left; break } };
    out.forEach((w, i) => { if (used + w > 12) { close(i); from = i; used = 0 } used += w });
    close(out.length);
    return out;
  }
  // The width the board was last drawn for; a panel that is resized is drawn again.
  let room = 760, seen = null, waiting = null;
  const watch = new ResizeObserver(([e]) => {
    const now = e.contentRect.width;
    if (!now || Math.abs(now - room) < 24) return;
    clearTimeout(waiting); waiting = setTimeout(() => { room = now; if (seen?.isConnected) repaint() }, 120);
  });
  function follow() {
    const el = document.querySelector('[data-live-board]');
    if (el && el !== seen) { watch.disconnect(); watch.observe(seen = el) }
  }
  const pixels = width => { const cols = room <= 720 ? width === 3 ? 6 : 12 : width; return (room + 12) * cols / 12 - 12 - 30 };
  function card(w, def, i, width) {
    let shown;
    try { shown = charts.picture(w, def, colour(board().current.id), pixels(width)) } catch { shown = { body: uiState('error', '这个部件没有画出来', { compact: true }) } }
    const title = esc(charts.titleOf(def)), note = [shown.sub, charts.sub(def)].filter(Boolean).map(esc).join(' · ');
    return `<section class="chart bdw" data-bw="${i}" style="--w:${width}" tabindex="-1" aria-label="${title}"><header><div><b title="${title}">${title}</b>${note ? `<span class="small muted">${note}</span>` : ''}</div>
      <button type="button" class="iconbtn sm" data-bw-menu aria-haspopup="menu" aria-label="${title} 的操作" title="更多"><b aria-hidden="true">⋯</b></button></header>${shown.body}${shown.foot || ''}</section>`;
  }
  // 总览、看板、全部指标、两两对比是同一个面板的四页。总览自动列出每条变体，看板是自己挑的几条。
  const PAGES = [['sum', '总览'], ['board', '看板'], ['all', '全部指标'], ['pair', '两两对比']];
  let page = 'sum';
  try { const was = localStorage.getItem('mantle.board.page'); if (PAGES.some(p => p[0] === was)) page = was } catch { /* Private mode. */ }
  const tabs = () => `<div class="seg2 bdpages" role="group" aria-label="实验看板的页">${PAGES.map(([k, l]) => `<button type="button" aria-pressed="${page === k}" data-board-page="${k}">${l}</button>`).join('')}</div>`;
  // 和谁比：总览、看板、实验记录和基线页共用这一个选择。
  function against(state, lock) {
    const list = baselines(), chosen = baselineId(), gone = chosen && !list.some(b => b.id === chosen);
    return `<label class="bdbase" title="总览、看板、实验记录和基线页都按它比">${ic('flag', 14)}<span>对比</span><select aria-label="选择对比基线" data-board-base ${lock || state?.error || !list.length && !gone ? 'disabled' : ''}><option value="">${gone ? '当前基线不可用' : page === 'sum' ? '对照' : '不使用基线'}</option>${list.map(b => `<option value="${esc(b.id)}" ${b.id === chosen ? 'selected' : ''}>${esc(b.code)} · ${esc(b.method)}</option>`).join('')}</select></label>`;
  }
  function panel(state, lock) {
    if (page !== 'board' || !state?.current) {
      const scope = ctx.scope(), mode = page === 'board' ? 'all' : page;
      queueMicrotask(() => { for (const el of document.querySelectorAll('[data-live-board] [data-lab-host]')) if (!el.dataset.on) { el.dataset.on = '1'; lab.fill(el, mode, scope) } });
      return `<div class="bdtabs">${tabs()}${mode === 'sum' ? against(state, lock) : ''}</div><div class="lab" data-lab-host="${mode}"></div>`;
    }
    const el = document.querySelector('[data-live-board]'), style = el && getComputedStyle(el);
    if (el?.clientWidth) room = el.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    queueMicrotask(follow);
    const now = state.current, defs = now.definition.widgets;
    const off = lock ? 'disabled' : '', width = widths(defs);
    const cards = state.widgets ? defs.map((def, i) => card(state.widgets[i], def, i, width[i])).join('') : '';
    return `<div class="bdtabs">${tabs()}</div><header class="bdhead"><select class="bdpick" aria-label="选择看板" data-board-select ${off}>${state.boards.map(b => `<option value="${b.id}" ${b.id === now.id ? 'selected' : ''}>${esc(b.name)}</option>`).join('')}</select>
      ${now.designed_by?.kind === 'bot' ? '<span class="chip">Bot 设计</span>' : ''}<span class="bdgap"></span>
      ${against(state, lock)}
      <button type="button" class="iconbtn" data-board-refresh ${off} aria-label="刷新" title="${state.updated ? '更新于 ' + esc(state.updated) + ' · ' : ''}点击重新读取运行数据">${ic('refresh', 16)}</button>
      <button type="button" class="btn sm2" data-hand="board:${now.id}" aria-label="叫 Bot 做">${ic('chat', 14)}<span>叫 Bot 做</span></button><button type="button" class="btn sm2" data-board-edit ${off} aria-label="编辑">${ic('pen', 14)}<span>编辑</span></button><button type="button" class="btn sm2" data-board-new ${off} aria-label="新建">${ic('plus', 14)}<span>新建</span></button>
      <button type="button" class="iconbtn" data-board-menu aria-haspopup="menu" aria-label="看板操作" title="更多">${'<b aria-hidden="true">⋯</b>'}</button></header>
      <div class="kbasks" data-asks-of="board:${now.id} board:new"></div>
      ${undo && undo.scope === state.scope ? `<p class="bdundo" role="status">${esc(undo.text)}<button type="button" class="link" data-board-undo>撤销</button></p>` : ''}
      ${state.error ? `<p class="bwarn" role="alert">${esc(state.error)}</p>` : ''}
      ${state.widgets ? `<div class="bdgrid">${cards || uiState('empty', '这个看板还没有部件', { icon: 'chart', action: `<button type="button" class="btn sm2" data-board-edit>${ic('plus', 14)}添加部件</button>` })}</div>` : state.error ? '' : uiState('loading', '正在读取指标…', { lines: 4 })}
      <p class="bdfoot small muted">${state.updated ? `更新于 ${esc(state.updated)} · ` : ''}${S.autoRef ? '每 5 分钟自动刷新' : '自动刷新已关闭'} <button type="button" class="link" data-act="autoRef">${S.autoRef ? '关闭' : '开启'}</button></p>`;
  }

  function menu(acts, left, top, back) {
    document.getElementById('sidemenu')?.remove();
    acts = acts.filter(Boolean);
    const box = Object.assign(document.createElement('div'), { id: 'sidemenu', className: 'sdmenu' });
    box.setAttribute('role', 'menu');
    box.innerHTML = acts.map(([icon, label, , no], i) => `<button type="button" role="menuitem" data-i="${i}"${no ? ' disabled' : ''}>${ic(icon, 15)}${esc(label)}</button>`).join('');
    document.body.append(box);
    box.style.left = Math.max(8, Math.min(left, innerWidth - box.offsetWidth - 8)) + 'px';
    box.style.top = Math.max(8, Math.min(top, innerHeight - box.offsetHeight - 8)) + 'px';
    const close = () => { box.remove(); removeEventListener('pointerdown', out, true) }, out = e => { if (!box.contains(e.target)) close() };
    addEventListener('pointerdown', out, true);
    box.onclick = e => { const b = e.target.closest('[data-i]'); if (b) { close(); acts[+b.dataset.i][2]() } };
    box.onkeydown = e => {
      const list = [...box.querySelectorAll('button:enabled')], i = list.indexOf(document.activeElement);
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); back?.focus?.() }
      else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); list.at((i + (e.key === 'ArrowDown' ? 1 : -1)) % list.length).focus() }
    };
    box.querySelector('button:enabled')?.focus();
  }

  // One change to the board on screen, saved at once.
  async function change(edit, done) {
    const state = board(), now = state?.current;
    if (!now || state.saving || state.busy) return void toast('看板正在更新，请稍后再试');
    const widgets = copy(now.definition.widgets), before = copy(widgets);
    if (edit(widgets) === false) return;
    let ok = false;
    state.saving = true; undo = null; repaint();
    try {
      await API.req('PUT', '/v1/research/boards/' + now.id, { version: now.version, name: now.name, definition: { ...now.definition, widgets }, baseline_id: now.baseline_id });
      ok = true;
      if (done) undo = { scope: state.scope, text: done, run: () => change(list => { list.splice(0, list.length, ...before) }) };
    } catch (e) { toast(e.status === 409 ? '看板刚刚被改过，已重新读取，请再试一次' : '没有保存成功，请重试') }
    finally { state.saving = false; if (state === board()) await reload(state, now.id) }
    return ok;
  }
  // 从实验记录和总览把一条变体放进看板：每个按变体列的部件都加上它；一个都没有时加一条主指标曲线。
  const pathOf = id => { const v = ctx.variants()?.get(id), idea = v && ctx.project()?.ideas.get(v.idea_id); return idea ? idea.slug + '/' + v.slug : '' };
  const listed = def => def.type === 'query' && (def.select?.rows || []).some(r => r.variant);
  function onBoard(id) { const path = pathOf(id); return !!path && (board()?.current?.definition.widgets || []).some(d => listed(d) && d.select.rows.some(r => r.variant === path)) }
  async function putOnBoard(id, metric) {
    const now = board()?.current, path = pathOf(id), row = { variant: path, label: path.split('/').at(-1).slice(0, 160) };
    if (!path) return;
    if (!now) return void toast(board()?.busy ? '看板还在读取，请稍后再试' : '项目还没有看板，先在实验看板里新建一个');
    const said = `已把「${row.label}」放进看板「${now.name}」`;
    const ok = await change(widgets => {
      const into = widgets.filter(listed);
      let n = 0;
      for (const d of into) if (d.select.rows.length < 40 && !d.select.rows.some(r => r.variant === path)) { d.select.rows.push({ ...row }); n++ }
      if (!into.length && metric) { widgets.push({ type: 'query', view: 'line', title: ctx.metricName(metric) + ' 随轮次', point: { axis: 'step', mode: 'series' }, select: { rows: [{ ...row }] }, metrics: [metric] }); n++ }
      if (!n) { toast('看板里的部件都放满了，请先删掉几条'); return false }
    }, said);
    if (ok) { toast(said); lab.paint() }
  }
  async function remove() {
    const state = board(), now = state?.current;
    if (!now || state.saving || state.busy) return;
    state.saving = true; repaint();
    let next = now.id;
    try {
      await API.req('DELETE', `/v1/research/boards/${now.id}?version=${now.version}`);
      next = undefined;
      undo = { scope: state.scope, text: `已删除看板「${now.name}」`, run: async () => {
        undo = null;
        try { const back = await API.post('/v1/research/boards', { name: now.name, definition: now.definition, baseline_id: now.baseline_id, scope: state.scope }); if (state === board()) await reload(state, back.id) }
        catch { toast('没有恢复成功，请重试') }
      } };
    } catch (e) { toast(e.status === 409 ? '看板刚刚被改过，已重新读取，请再试一次' : '没有删除成功，请重试') }
    finally { state.saving = false; if (state === board()) await reload(state, next) }
  }
  function runsOf(w) {
    const runs = new Map(), known = eligible();
    const add = (id, step) => { const v = known.get(id); if (v && Number.isSafeInteger(step)) runs.set(id, [step, v]) };
    for (const c of w?.cells || []) if (c.source?.kind === 'run' && Number.isFinite(c.value)) add(c.run_id, c.step);
    for (const r of w?.kind === 'frame' ? w.rows : []) add(r.run_id, r.at?.step);
    return [...runs].slice(0, 5);
  }
  function cardMenu(i, left, top, back) {
    const state = board(), now = state.current, defs = now.definition.widgets, def = defs[i], size = charts.sizeOf(def), busy = state.saving || state.busy;
    const swap = to => change(w => { [w[i], w[to]] = [w[to], w[i]] });
    const wide = to => change(w => { w[i].encode = { ...w[i].encode, w: to } });
    menu([
      ['pen', '编辑这个部件', () => edit(now, i)],
      ['copy', '复制一份', () => change(w => { w.splice(i + 1, 0, copy(w[i])) }), busy],
      ['up', '往前移', () => swap(i - 1), busy || !i],
      ['down', '往后移', () => swap(i + 1), busy || i === defs.length - 1],
      def.type === 'query' && ['grid', size === 'l' ? '改为半行宽' : '占满整行', () => wide(size === 'l' ? 'm' : 'l'), busy],
      ['copy', '复制数据', () => navigator.clipboard.writeText(charts.copyText(state.widgets[i], def)).then(() => toast('已复制数据'), () => toast('浏览器不允许复制')), !state.widgets],
      ...runsOf(state.widgets?.[i]).map(([id, [step, name]]) => ['flag', `登记 ${name} 第 ${step} 步为基线`, () => register(id, step)]),
      ['x', '删除部件', () => change(w => { w.splice(i, 1) }, `已删除部件「${charts.titleOf(def)}」`), busy],
    ], left, top, back);
  }
  function boardMenu(left, top, back) {
    const now = board()?.current;
    if (!now) return;
    menu([['pen', '编辑看板', () => edit(now)], ['plus', '新建看板', () => edit(null)],
      ['copy', '另存一份', () => edit({ ...copy(now), id: null, name: now.name + ' 副本' })],
      ['flag', '管理基线', () => ctx.manage()], ['x', '删除看板', () => void remove()]], left, top, back);
  }
  const edit = (from, at) => boardEditor({ ...ctx, charts, menu, colour, copy }, from, at);

  document.addEventListener('click', e => {
    const host = e.target.closest?.('[data-live-board]'), b = host && e.target.closest('button');
    if (!b) return;
    const r = b.getBoundingClientRect();
    if (b.dataset.boardPage) { page = b.dataset.boardPage; try { localStorage.setItem('mantle.board.page', page) } catch { /* Private mode. */ } return repaint() }
    if (b.hasAttribute('data-bw-menu')) cardMenu(+b.closest('[data-bw]').dataset.bw, r.right - 200, r.bottom + 4, b);
    else if (b.hasAttribute('data-board-menu')) boardMenu(r.right - 180, r.bottom + 4, b);
    else if (b.hasAttribute('data-board-undo')) { const back = undo; undo = null; void back?.run() }
  });
  // Before the general menus, which would list every button of the card.
  document.addEventListener('contextmenu', e => {
    const host = e.target.closest?.('[data-live-board]');
    if (!host || page !== 'board' || e.shiftKey || !board()?.current || e.target.closest('input,select,textarea') || !getSelection().isCollapsed) return;
    e.preventDefault();
    const box = e.target.closest('[data-bw]'), r = e.target.getBoundingClientRect(), x = e.clientX || r.left, y = e.clientY || r.bottom;
    if (box) cardMenu(+box.dataset.bw, x, y, box); else boardMenu(x, y);
  }, true);
  return { panel, edit, lab, tabs, at: () => page };
}
