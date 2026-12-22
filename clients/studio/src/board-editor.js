/* The window that builds a board: its parts on the left, the picture in the middle, a few settings on the right. */
let openEditor = null;
function boardEditor({ API, esc, ic, uiState, toast, number, charts, menu, colour, copy, movable, scope: scopeNow, scopeTitle, project, baselines, state: live, reload }, from, at) {
  const scope = scopeNow(), state = live(), known = project();
  if (!scope || !state) return;
  if (openEditor) return openEditor.focus();
  const old = from?.id ? from : null, paint = colour(old?.id || 'new:' + Date.now());
  const ideas = [...(known?.ideas.values() || [])], variants = [...(known?.variants.values() || [])];
  const first = known?.ideas.get(known.selected) || ideas.find(i => variants.some(v => v.idea_id === i.id)) || ideas[0];
  const nameOf = i => i.title || i.slug, plan = from?.definition || {};
  let cat = null, widgets = copy(plan.widgets || []), now = widgets.length ? Math.min(at ?? 0, widgets.length - 1) : -1;
  let gallery = !widgets.length, saved = '', timer = null, turn = 0, saving = false, find = '', more = false, empty = false, put = null;
  const results = new Map();
  if (state.widgets && old && old.id === state.current?.id) widgets.forEach((w, i) => { if (state.widgets[i]) results.set(JSON.stringify(w), { r: state.widgets[i] }) });

  const el = document.createElement('section');
  el.className = 'bdwin'; el.tabIndex = -1; el.setAttribute('role', 'dialog'); el.setAttribute('aria-label', old ? '编辑看板' : '新建看板');
  const start = from?.name || [scopeTitle(), '看板'].filter(Boolean).join(' ').slice(0, 120);
  el.innerHTML = `<header title="按住拖动"><span class="bdwi">${ic('chart', 18)}</span><label class="sr-only" for="bdName">看板名称</label><input id="bdName" data-bname maxlength="120" value="${esc(start)}" placeholder="给看板起个名字">
      <button type="button" class="btn primary sm2" data-bsave>${old ? '保存' : '创建看板'}</button><button type="button" class="iconbtn" data-bclose aria-label="关闭">${ic('x', 18)}</button></header>
    <div class="bdnote" role="status" hidden></div>
    <div class="bdbody"><nav class="bdlist scroll" aria-label="部件"></nav><main class="bdmain scroll"></main><aside class="bdset scroll" aria-label="部件设置"></aside></div>`;
  document.body.append(el);
  const $ = q => el.querySelector(q), list = $('.bdlist'), main = $('.bdmain'), side = $('.bdset'), note = $('.bdnote'), title = $('[data-bname]');
  const snapshot = () => JSON.stringify([title.value, widgets]);
  const say = (text, acts = '') => { note.hidden = !text; note.innerHTML = text ? `<span>${esc(text)}</span>${acts}` : '' };
  const close = () => { clearTimeout(timer); turn++; el.remove(); openEditor = null };
  const leave = () => snapshot() === saved ? close() : say('改动还没有保存。', '<button type="button" class="btn sm2" data-bdrop>放弃改动</button><button type="button" class="link" data-bstay>继续编辑</button>');
  openEditor = el; saved = snapshot();
  put = movable(el, 'header', () => {});
  if (innerWidth > 760) { el.style.left = Math.max(8, (innerWidth - el.offsetWidth) / 2) + 'px'; el.style.top = Math.max(8, (innerHeight - Math.min(680, innerHeight - 24)) / 2.4) + 'px' }

  const metrics = () => cat?.metrics || [], keyed = () => metrics().map(m => m.key);
  const scores = n => { const all = keyed().filter(k => !/^(train|sys|system|gpu|lr|time|epoch)\b/i.test(k)); return (all.length ? all : keyed()).slice(0, n) };
  const goals = keys => Object.fromEntries(keys.filter(k => LOWER.test(k)).map(k => [k, 'min']));
  const axis = () => (cat?.axes || []).find(a => a !== 'step') || 'step';
  function templates() {
    const idea = first?.slug, one = scores(1), loss = keyed().filter(k => /loss/i.test(k)).slice(0, 1), result = cat?.results?.[0], select = { idea };
    const lead = one[0] && { op: 'sort', by: one[0], desc: !LOWER.test(one[0]) };
    return [
      ['table', '变体对比表', '每个变体一行，并标出相对父变体的升降', { title: '变体对比', view: 'table', select, metrics: scores(5), point: { mode: 'last' }, transforms: [{ op: 'delta', ref: 'parent', goals: goals(scores(5)) }] }],
      ['line', '训练曲线', '看收敛快慢，每个指标单独一张图', { title: '训练过程', view: 'line', select, metrics: [...new Set([...loss, ...one])], point: { mode: 'series', axis: axis() }, encode: { smooth: .6 } }],
      ['bar', '排名柱状图', '按一个指标从好到差排列', { title: one[0] ? one[0] + ' 排名' : '排名', view: 'bar', select, metrics: one, point: { mode: 'last' }, transforms: lead ? [lead] : [] }],
      ['tile', '指标卡', '只看当前最好的一个数', { title: '当前最好', view: 'tile', select, metrics: one, point: { mode: 'last' }, transforms: lead ? [lead, { op: 'top', n: 1 }] : [{ op: 'top', n: 1 }] }],
      ['scatter', '两个指标的关系', '例如精度与速度的取舍', { title: '指标关系', view: 'scatter', select, metrics: scores(2), point: { mode: 'last' } }],
      ['table', '多次运行汇总', '不同随机种子的均值 ± 标准差', { title: '多次运行', view: 'table', select: { idea, runs: 'all' }, metrics: scores(4), point: { mode: 'last' }, transforms: [{ op: 'aggregate' }, ...(lead ? [lead] : [])] }],
      ...(result ? [['heatmap', '结果矩阵', `上报的数组或表格，例如 ${result.key}`, { title: result.key, view: 'heatmap', select, result: result.key, point: { mode: 'last' }, ...(result.kind === 'array' ? { transforms: [{ op: 'top_cells', n: 5 }] } : {}) }]] : []),
    ];
  }

  // What is still missing, in words; nothing is sent to the server until it can be answered.
  function lacks(w) {
    if (w.type !== 'query') return '';
    const s = w.select || {};
    if (!s.idea && !s.rows?.length) return '选择要比较的实验';
    if (w.result === undefined && !w.metrics?.length) return '选择至少一个指标';
    if (w.view === 'scatter' && w.result === undefined && w.metrics.length < 2) return '散点需要两个指标';
    if (w.point?.mode === 'at' && !Number.isFinite(w.point.value)) return '填写要取的位置';
    if (w.point?.mode === 'best' && !w.point.by) return '选择按哪个指标取最优';
    return '';
  }
  function drawList() {
    list.innerHTML = `${widgets.map((w, i) => `<div class="bdli" draggable="true" data-li="${i}"${i === now && !gallery ? ' aria-current="true"' : ''}><button type="button" data-bgo="${i}">${sketch(w.view || { bars: 'bar' }[w.type] || w.type)}<span><b>${esc(charts.titleOf(w))}</b><small class="${lacks(w) ? 'bad' : 'muted'}">${esc(lacks(w) || viewNames[w.view || { bars: 'bar' }[w.type] || w.type] || w.type)}</small></span></button><button type="button" class="iconbtn sm" data-bmenu="${i}" aria-haspopup="menu" aria-label="${esc(charts.titleOf(w))} 的操作"><b aria-hidden="true">⋯</b></button></div>`).join('')}
      <button type="button" class="bdadd" data-badd${gallery ? ' aria-current="true"' : ''}>${ic('plus', 15)}添加部件</button>`;
    // Only as tall as the choices; the full height comes with the first part.
    if (el.classList.toggle('bdempty', !widgets.length) !== empty) { empty = !empty; if (put && !empty) put(el.offsetLeft, el.offsetTop) }
  }
  function drawMain() {
    if (gallery) {
      const none = !ideas.length && !baselines().length;
      main.innerHTML = !cat ? uiState('loading', '正在读取这个项目的指标…', { lines: 3 }) : `<h3>${widgets.length ? '再加一个部件' : '想看什么？'}</h3>
        <p class="small muted">${none ? '这个项目还没有实验记录。先在实验记录里新建想法和变体，或让 Bot 跑一次实验，再回来做看板。' : metrics().length ? `选一种就会用「${esc(first ? nameOf(first) : '这个项目')}」的真实数据画出来，之后都能改。` : '运行还没有上报指标。可以先把看板搭好，有数据后会自动画出来。'}</p>
        <div class="bdtpl">${templates().map(([view, name, about], i) => `<button type="button" data-btpl="${i}"${none ? ' disabled' : ''}>${sketch(view)}<b>${name}</b><span class="small muted">${esc(about)}</span></button>`).join('')}</div>`;
      return;
    }
    const w = widgets[now], got = results.get(JSON.stringify(w)), want = lacks(w);
    let body;
    if (want) body = uiState('pick', want, { icon: 'target', hint: '在右侧设置里补上就会画出来。' });
    else if (!got) body = w.type === 'query' ? uiState('loading', '正在计算…', { lines: 4 }) : uiState('empty', '保存后显示', { icon: 'chart' });
    else if (got.error) body = uiState('error', got.error, { action: '<button type="button" class="btn sm2" data-bagain>重试</button>' });
    else { let p; try { p = charts.picture(got.r, w, paint, main.clientWidth - 62) } catch { p = { body: uiState('error', '这个部件没有画出来') } } body = p.body + (p.foot || '') }
    main.innerHTML = `<section class="chart bdw"><header><div><b>${esc(charts.titleOf(w))}</b><span class="small muted">${esc(charts.sub(w))}</span></div></header>${body}</section>`;
  }
  const opt = (v, cur, label = v) => `<option value="${esc(v)}"${v === cur ? ' selected' : ''}>${esc(label)}</option>`;
  const field = (label, control) => `<label class="bdf"><span>${label}</span>${control}</label>`;
  const flag = (name, on, label) => `<label class="bdck"><input type="checkbox" data-k="${name}"${on ? ' checked' : ''}>${label}</label>`;
  function drawSide() {
    side.hidden = gallery;
    el.classList.toggle('bdpicking', gallery);
    if (gallery) return;
    const w = widgets[now], keep = side.scrollTop;
    if (w.type !== 'query') { side.innerHTML = `<p class="small muted">这个部件由 Bot 或接口定义，会原样保留。需要调整内容时，可以让 Bot 修改，或添加一个新部件代替它。</p>`; return }
    const s = w.select || {}, p = w.point || { mode: 'last' }, t = op => (w.transforms || []).find(x => x.op === op), metric = w.result === undefined;
    const rows = new Set((s.rows || []).filter(r => r.variant).map(r => r.variant)), bases = new Set((s.rows || []).filter(r => r.baseline).map(r => r.baseline));
    const chosen = w.metrics || [], shown = metrics().filter(m => !chosen.includes(m.key) && m.key.toLowerCase().includes(find.toLowerCase()));
    const own = variants.map(v => [known.ideas.get(v.idea_id), v]).filter(([i]) => i);
    side.innerHTML = `${field('标题', `<input class="field" data-k="title" maxlength="160" value="${esc(w.title || '')}" placeholder="${esc(charts.titleOf({ ...w, title: '' }))}">`)}
      <fieldset><legend>图形</legend><div class="bdviews" role="radiogroup">${Object.entries(viewNames).map(([v, n]) => `<button type="button" role="radio" data-view="${v}" aria-checked="${(w.view || 'table') === v}">${sketch(v)}${n}</button>`).join('')}</div></fieldset>
      <fieldset><legend>比较哪些实验</legend>
        ${field('想法', `<select class="field" data-k="idea"><option value="">不按想法选</option>${ideas.map(i => opt(i.slug, s.idea, `${nameOf(i)}（全部变体）`)).join('')}</select>`)}
        ${field('运行', `<select class="field" data-k="runs">${opt('latest', s.runs || 'latest', '每个变体最新一次')}${opt('all', s.runs, '全部运行')}</select>`)}
        ${own.length ? `<details${rows.size ? ' open' : ''}><summary>单独指定变体${rows.size ? ` · ${rows.size}` : ''}</summary><div class="bdpicks scroll">${own.map(([i, v]) => { const ref = i.slug + '/' + v.slug; return `<label class="bdck"><input type="checkbox" data-row="${esc(ref)}"${rows.has(ref) ? ' checked' : ''}>${esc(ref)}</label>` }).join('')}</div></details>` : ''}
        ${baselines().length && metric && w.view !== 'line' ? `<details${bases.size ? ' open' : ''}><summary>加入基线${bases.size ? ` · ${bases.size}` : ''}</summary><div class="bdpicks scroll">${baselines().map(b => `<label class="bdck"><input type="checkbox" data-base="${esc(b.code)}"${bases.has(b.code) ? ' checked' : ''}>${esc(b.code)} ${esc(b.method)}</label>`).join('')}</div></details>` : ''}</fieldset>
      <fieldset><legend>${metric ? '指标' : '数据'}</legend>
        ${cat?.results?.length ? `<div class="seg bdseg"><button type="button" data-src="metrics" aria-pressed="${metric}">指标</button><button type="button" data-src="result" aria-pressed="${!metric}">结果矩阵</button></div>` : ''}
        ${metric ? `<div class="bdchips">${chosen.map(k => `<button type="button" data-unpick="${esc(k)}" title="移除">${esc(k)}${ic('x', 12)}</button>`).join('')}</div>
          <input class="field" data-find value="${esc(find)}" placeholder="搜索指标，或输入 val/* 回车添加" aria-label="搜索指标">
          <div class="bdpicks scroll">${shown.slice(0, 80).map(m => `<button type="button" data-pick="${esc(m.key)}">${ic('plus', 12)}<span>${esc(m.key)}</span><small class="muted">${m.runs} 次运行</small></button>`).join('') || `<p class="small muted">${metrics().length ? '没有更多匹配的指标' : '还没有运行上报指标，可以直接输入名称'}</p>`}</div>`
        : field('结果', `<select class="field" data-k="result">${[...(cat?.results || []), ...(cat?.results?.some(r => r.key === w.result) ? [] : [{ key: w.result }])].map(r => opt(r.key, w.result)).join('')}</select>`)}</fieldset>
      ${w.view === 'line' && metric ? `<fieldset><legend>曲线</legend>${field('横轴', `<select class="field" data-k="axis">${[...new Set([...(cat?.axes || ['step']), p.axis || 'step'])].map(a => opt(a, p.axis || 'step')).join('')}</select>`)}${field(`平滑 <output>${w.encode?.smooth ?? 0}</output>`, `<input type="range" min="0" max="0.95" step="0.05" data-k="smooth" value="${w.encode?.smooth ?? 0}">`)}${flag('log', w.encode?.log_y, '纵轴用对数')}</fieldset>`
      : `<fieldset><legend>取哪一步的数</legend>${field('位置', `<select class="field" data-k="mode">${Object.entries(pointNames).filter(([k]) => k !== 'series').map(([k, n]) => opt(k, p.mode, n)).join('')}</select>`)}
        ${p.mode === 'at' ? field('横轴', `<select class="field" data-k="axis">${(cat?.axes || ['step']).map(a => opt(a, p.axis || 'step')).join('')}</select>`) + field('值', `<input class="field" type="number" data-k="value" value="${p.value ?? ''}">`) : ''}
        ${p.mode === 'best' ? field('按', `<select class="field" data-k="by"><option value="">选择指标</option>${keyed().map(k => opt(k, p.by)).join('')}</select>`) + field('方向', `<select class="field" data-k="goal">${opt('max', p.goal || 'max', '越大越好')}${opt('min', p.goal, '越小越好')}</select>`) : ''}</fieldset>`}
      <details class="bdmore"${more ? ' open' : ''}><summary>更多选项</summary>
        ${field('宽度', `<select class="field" data-k="w">${[['', '自动'], ['s', '四分之一行'], ['m', '半行'], ['l', '整行']].map(([v, n]) => opt(v, w.encode?.w || '', n)).join('')}</select>`)}
        ${w.view === 'line' && metric ? '' : metric ? `${field('排序', `<select class="field" data-k="sort">${opt('', t('sort') ? '-' : '', '不排序')}${chosen.map(k => opt(k, t('sort') && (t('sort').by || chosen[0]))).join('')}</select>`)}${t('sort') ? flag('desc', t('sort').desc !== false, '从大到小') : ''}
          ${field('只看前几名', `<input class="field" type="number" min="1" max="200" data-k="top" value="${t('top')?.n ?? ''}" placeholder="全部">`)}
          ${field('显示差值', `<select class="field" data-k="delta">${opt('', t('delta') ? '-' : '', '不显示')}${opt('parent', t('delta') && String(t('delta').ref), '相对父变体')}${opt('first', t('delta') && String(t('delta').ref ?? 'first'), '相对第一行')}${typeof t('delta')?.ref === 'number' ? opt(String(t('delta').ref), String(t('delta').ref), `相对第 ${t('delta').ref + 1} 行`) : ''}</select>`)}
          ${flag('aggregate', t('aggregate'), '同一变体的多次运行取均值')}`
        : `${field('归一', `<select class="field" data-k="normalize">${opt('', t('normalize') ? '-' : '', '不归一')}${opt('row', t('normalize')?.axis, '按行')}${opt('column', t('normalize')?.axis, '按列')}${opt('all', t('normalize')?.axis, '全局')}</select>`)}
          ${field('列出最大的几格', `<input class="field" type="number" min="1" max="50" data-k="cells" value="${t('top_cells')?.n ?? ''}" placeholder="不列出">`)}${flag('diff', t('diff'), '减去第一个实验')}`}</details>`;
    side.scrollTop = keep;
  }
  // Keeps what a bot set and this form does not show.
  function step(w, op, value) {
    const rest = w.transforms || [], i = rest.findIndex(t => t.op === op);
    if (!value) { if (i >= 0) rest.splice(i, 1) }
    else if (i >= 0) rest[i] = { ...rest[i], ...value };
    else {
      const order = ['aggregate', 'delta', 'ratio', 'normalize', 'diff', 'sort', 'top', 'top_cells'], to = rest.findIndex(t => order.indexOf(t.op) > order.indexOf(op));
      rest.splice(to < 0 ? rest.length : to, 0, { op, ...value });
    }
    if (rest.length) w.transforms = rest; else delete w.transforms;
  }
  function fit(w) {
    const line = w.view === 'line' && w.result === undefined;
    if (line && w.point?.mode !== 'series') w.point = { mode: 'series', axis: w.point?.axis || axis() };
    if (!line && w.point?.mode === 'series') w.point = { mode: 'last' };
    if (line && w.select?.rows) w.select.rows = w.select.rows.filter(r => !r.baseline);
    const by = (w.transforms || []).find(t => t.op === 'sort'), delta = (w.transforms || []).find(t => t.op === 'delta');
    if (by && by.by && !w.metrics?.includes(by.by) && !/[*?[]/.test((w.metrics || []).join())) { if (w.metrics?.length) by.by = w.metrics[0]; else step(w, 'sort', null) }
    if (delta) delta.goals = { ...goals(w.metrics || []), ...delta.goals };
    if (w.select && !w.select.rows?.length) delete w.select.rows;
  }
  const enc = (w, k, v) => { w.encode = { ...w.encode, [k]: v }; if (v === undefined || v === '' || v === false) delete w.encode[k]; if (!Object.keys(w.encode).length) delete w.encode };
  const setters = {
    title: (w, v) => { if (v.trim()) w.title = v.trim(); else delete w.title },
    idea: (w, v) => { w.select = { ...w.select, idea: v }; if (!v) delete w.select.idea },
    runs: (w, v) => { w.select = { ...w.select, runs: v } },
    result: (w, v) => { w.result = v },
    axis: (w, v) => { w.point = { ...w.point, axis: v } },
    mode: (w, v) => { w.point = v === 'best' ? { mode: v, by: w.metrics?.[0], goal: LOWER.test(w.metrics?.[0] || '') ? 'min' : 'max' } : v === 'at' ? { mode: v, axis: 'step' } : { mode: v } },
    value: (w, v) => { w.point = { ...w.point, value: v === '' ? undefined : Number(v) } },
    by: (w, v) => { w.point = { ...w.point, by: v || undefined, goal: LOWER.test(v) ? 'min' : 'max' } },
    goal: (w, v) => { w.point = { ...w.point, goal: v } },
    smooth: (w, v) => enc(w, 'smooth', Number(v) || undefined), log: (w, v) => enc(w, 'log_y', v), w: (w, v) => enc(w, 'w', v),
    sort: (w, v) => step(w, 'sort', v && { by: v, desc: !LOWER.test(v) }), desc: (w, v) => step(w, 'sort', { desc: v }),
    top: (w, v) => step(w, 'top', v && { n: Math.max(1, Math.min(200, Math.round(+v) || 1)) }),
    delta: (w, v) => step(w, 'delta', v && { ref: /^\d+$/.test(v) ? +v : v }),
    aggregate: (w, v) => step(w, 'aggregate', v && {}), diff: (w, v) => step(w, 'diff', v && { ref: 0 }),
    normalize: (w, v) => step(w, 'normalize', v && { axis: v }), cells: (w, v) => step(w, 'top_cells', v && { n: Math.max(1, Math.min(50, Math.round(+v) || 1)) }),
  };
  function compute(wait = 0) {
    clearTimeout(timer);
    const w = widgets[now], mine = ++turn;
    if (gallery || !w || w.type !== 'query' || lacks(w) || results.has(JSON.stringify(w))) return;
    const query = copy(w), key = JSON.stringify(w);
    timer = setTimeout(async () => {
      let got;
      try { got = { r: await API.post('/v1/research/board-query', { scope, query }) } }
      catch (e) { got = { error: e.status === 422 ? '这个组合算不出来：换一种图形，或检查指标和取数位置。' : e.status === 404 ? '选中的实验已经不在这个项目里。' : '没有算出来，请重试。' } }
      if (openEditor !== el) return;
      if (!got.error) results.set(key, got);
      if (mine === turn) { if (got.error) results.set(key, got); drawMain(); if (got.error) results.delete(key) }
    }, wait);
  }
  const draw = (wait, partial) => { drawList(); drawMain(); if (!partial) drawSide(); compute(wait) };
  function set(name, value, partial) {
    const w = widgets[now];
    setters[name](w, value); fit(w); say(''); draw(250, partial);
  }
  function add(w) { widgets.push(w); now = widgets.length - 1; gallery = false; find = ''; fit(w); say(''); draw(0); if (innerWidth > 760) side.scrollTop = 0 }
  function drop(i) { widgets.splice(i, 1); now = Math.min(now > i ? now - 1 : now, widgets.length - 1); gallery = !widgets.length; draw(0) }
  function move(i, to) { if (to < 0 || to >= widgets.length || to === i) return; const open = widgets[now]; widgets.splice(to, 0, widgets.splice(i, 1)[0]); now = widgets.indexOf(open); drawList() }
  function rowMenu(i, x, y, back) {
    menu([['copy', '复制一份', () => { widgets.splice(i + 1, 0, copy(widgets[i])); now = i + 1; gallery = false; draw(0) }], ['up', '往前移', () => move(i, i - 1), !i], ['down', '往后移', () => move(i, i + 1), i === widgets.length - 1], ['x', '删除', () => drop(i)]], x, y, back);
  }
  function pick(key) { const w = widgets[now]; w.metrics = [...new Set([...(w.metrics || []), key])].slice(0, 60); fit(w); draw(250) }
  async function save() {
    if (saving) return;
    const name = title.value.trim(), bad = widgets.findIndex(lacks);
    if (!name) { say('给看板起个名字。'); return title.focus() }
    if (!widgets.length) return say('先选一种图，看板至少要有一个部件。');
    if (bad >= 0) { now = bad; gallery = false; draw(0); return say(`「${charts.titleOf(widgets[bad])}」还没配好：${lacks(widgets[bad])}。`) }
    saving = true; $('[data-bsave]').disabled = true; say('正在保存…');
    try {
      const body = { name, definition: { ...plan, widgets }, baseline_id: from?.baseline_id ?? null };
      const done = old ? await API.req('PUT', '/v1/research/boards/' + old.id, { ...body, version: old.version }) : await API.post('/v1/research/boards', { ...body, scope });
      close(); toast(old ? '看板已保存' : '看板已创建');
      if (state === live()) void reload(state, done.id);
    } catch (e) {
      if (openEditor === el) say(e.status === 409 ? '看板刚被别处改过。关闭后重新打开，再改一次。' : e.status === 422 ? '有部件的设置服务器不接受，请逐个点开看看预览。' : '没有保存成功，请重试。');
    } finally { saving = false; const b = $('[data-bsave]'); if (b) b.disabled = false }
  }

  el.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b) return;
    const d = b.dataset, w = widgets[now];
    if ('bclose' in d) leave(); else if ('bdrop' in d) close(); else if ('bstay' in d) say('');
    else if ('bsave' in d) void save();
    else if ('btpl' in d) add({ type: 'query', ...copy(templates()[+d.btpl][3]) });
    else if ('badd' in d) { gallery = true; draw() }
    else if ('bgo' in d) { now = +d.bgo; gallery = false; find = ''; draw(0) }
    else if ('bmenu' in d) { const r = b.getBoundingClientRect(); rowMenu(+d.bmenu, r.left, r.bottom + 4, b) }
    else if ('bagain' in d) { drawMain(); compute(0) }
    else if ('view' in d) { w.view = d.view; fit(w); draw(100); side.querySelector(`[data-view="${d.view}"]`)?.focus({ preventScroll: true }) }
    else if ('src' in d) {
      if (d.src === 'result' && w.result === undefined) { w.result = cat.results[0].key; delete w.metrics; delete w.transforms; w.view = 'heatmap' }
      else if (d.src === 'metrics' && w.result !== undefined) { delete w.result; delete w.transforms; w.metrics = scores(3); w.view = 'table' }
      fit(w); draw(0);
    }
    else if ('pick' in d) pick(d.pick);
    else if ('unpick' in d) { w.metrics = w.metrics.filter(k => k !== d.unpick); fit(w); draw(250) }
  });
  el.addEventListener('change', e => {
    const f = e.target, w = widgets[now];
    if (f.dataset.k) set(f.dataset.k, f.type === 'checkbox' ? f.checked : f.value, f.dataset.k === 'title' || f.type === 'range');
    else if (f.dataset.row || f.dataset.base) {
      const key = f.dataset.row ? 'variant' : 'baseline', ref = f.dataset.row || f.dataset.base, rows = (w.select?.rows || []).filter(r => r[key] !== ref);
      w.select = { ...w.select, rows: f.checked ? [...rows, { [key]: ref }] : rows };
      fit(w); draw(250);
    }
  });
  el.addEventListener('input', e => {
    if (e.target.matches('[data-find]')) {
      find = e.target.value; const pos = e.target.selectionStart;
      drawSide(); const f = side.querySelector('[data-find]'); f.focus(); f.setSelectionRange(pos, pos);
    } else if (e.target.dataset.k === 'smooth') { const o = e.target.closest('label').querySelector('output'); o.textContent = e.target.value; set('smooth', e.target.value, true) }
    else if (e.target.dataset.k === 'title') { setters.title(widgets[now], e.target.value); drawList(); drawMain() }
  });
  side.addEventListener('toggle', e => { if (e.target.matches('.bdmore')) more = e.target.open }, true);
  el.addEventListener('keydown', e => {
    if (e.key === 'Enter' && e.target.matches('[data-find]') && find.trim() && !e.isComposing) { e.preventDefault(); const key = find.trim(); find = ''; pick(key); side.querySelector('[data-find]')?.focus() }
    else if (e.key === 'Escape' && !document.getElementById('sidemenu')) { e.preventDefault(); e.stopPropagation(); leave() }
  });
  el.addEventListener('contextmenu', e => { const li = e.target.closest('[data-li]'); if (li && !e.shiftKey) { e.preventDefault(); e.stopPropagation(); rowMenu(+li.dataset.li, e.clientX || li.getBoundingClientRect().left, e.clientY || li.getBoundingClientRect().bottom, li.querySelector('button')) } });
  let held = -1;
  list.addEventListener('dragstart', e => { held = +e.target.closest('[data-li]')?.dataset.li; e.dataTransfer.effectAllowed = 'move' });
  list.addEventListener('dragover', e => { if (held >= 0 && e.target.closest('[data-li]')) e.preventDefault() });
  list.addEventListener('drop', e => { const to = e.target.closest('[data-li]'); if (held >= 0 && to) { e.preventDefault(); move(held, +to.dataset.li) } held = -1 });

  draw(0); el.focus({ preventScroll: true });
  API.get('/v1/research/board-catalog?scope=' + encodeURIComponent(scope)).then(c => { cat = c }, () => { cat = { metrics: [], axes: ['step'], results: [] }; say('指标列表没有读出来，可以直接输入指标名，或关闭后重试。') })
    .then(() => { if (openEditor === el) { drawMain(); drawSide(); compute(0) } });
}
