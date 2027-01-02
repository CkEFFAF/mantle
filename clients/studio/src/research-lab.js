/*@WHY@*/
/* 对比台（0024 §2）：全部指标的曲线小图、任选两边各自一轮逐项对比，以及一次运行的完整档案。
 * 并进 board-view.js，打开时才加载。数字都来自服务端，这里只排版。 */
const labEnds = { finished: '完成', failed: '失败', crashed: '崩溃', stopped_by_user: '手动停止', stopped_by_bot: 'Bot 停止', stopped_by_rule: '规则停止' };

// 命令行里的参数：--a b、--a=b、--set a=b、a=b、A.B c 和开头的环境变量。不针对哪一种训练脚本。
function labParams(command) {
  const tokens = [];
  for (const m of String(command || '').matchAll(/(?:"((?:\\.|[^"\\])*)"|'([^']*)'|\\(.)|(&&|\|\||[;|\n])|(\s+)|([^\s"'\\;|&]+|&))/g)) {
    if (m[4]) tokens.push({ cut: true }, null);
    else if (m[5]) tokens.push(null);
    else { const text = m[1] ?? m[2] ?? m[3] ?? m[6]; if (tokens.length && tokens.at(-1) && !tokens.at(-1).cut) tokens.at(-1).text += text; else tokens.push({ text }) }
  }
  const parts = [[]];
  for (const t of tokens) if (t?.cut) parts.push([]); else if (t) parts.at(-1).push(t.text);
  const found = new Map(), runs = /(^|\/)(python[\d.]*|torchrun|accelerate|deepspeed|bash|sh|srun|uv|node|java|julia)$/;
  const part = parts.findLast(p => p.some(t => runs.test(t))) || parts.at(-1) || [];
  const put = (k, v, from) => { if (k && k.length <= 120 && v.length <= 2000) found.set(k, { value: v, from }) };
  const pair = (t, from) => { const m = /^([A-Za-z_][\w.\-/]*)=([\s\S]*)$/.exec(t); if (m) put(m[1], m[2], from); return !!m };
  let i = 0;
  while (i < part.length && pair(part[i], 'env')) i++;
  for (; i < part.length; i++) {
    const t = part[i], next = part[i + 1];
    if (/^\d?>>?/.test(t) || t === '&') { if (/^\d?>>?$/.test(t)) i++; continue }
    if (/^--?[A-Za-z]/.test(t)) {
      const m = /^--?([\w.\-]+)=([\s\S]*)$/.exec(t);
      if (m) { put(m[1], m[2], 'flag'); continue }
      const name = t.replace(/^--?/, '');
      if (next !== undefined && !/^-{1,2}[A-Za-z]/.test(next) && !/^\d?>/.test(next)) {
        if (/^(set|override|overrides|opts?|options|cfg-options|o)$/i.test(name) && /=/.test(next)) { while (part[i + 1] && /=/.test(part[i + 1]) && !part[i + 1].startsWith('-')) pair(part[++i], 'set'); continue }
        if (!runs.test(part[i - 1] || '') || !/\.(py|sh|js|jl)$/.test(next)) { put(name, next, 'flag'); i++; continue }
      }
      if (name.length > 1) put(name, 'true', 'flag');
    } else if (!pair(t, 'set') && /^[A-Z][A-Z0-9_]*(\.[A-Z0-9_]+)+$/.test(t) && next !== undefined && !next.startsWith('--')) { put(t, next, 'set'); i++ }
  }
  return found;
}

function boardLab(ctx, charts) {
  const { API, esc, ic, uiState, toast, metricName, metricFamily, movable, runs: known, baselines, refOf } = ctx;
  const data = new Map(), hosts = new Map(), slots = new Map();
  let serial = 0, top = 88;
  // 指标名就那么几十个，每次重画却要解析上万次：结果记下来。
  const once = f => { const kept = new Map(); return k => { if (!kept.has(k)) kept.set(k, f(k)); return kept.get(k) } };
  const nice = once(metricName), family = once(metricFamily), worse = once(k => LOWER.test(k));
  const fine = v => !Number.isFinite(v) ? '—' : Number.isInteger(v) ? String(v) : Math.abs(v) >= 1000 ? v.toFixed(1) : String(Number(v.toPrecision(4)));
  const plain = once(k => k.toLowerCase().replace(/^(val|valid|validation|eval|dev|test)[/._ :-]+/, '').replace(/(^|[^a-z])at(?=[ _-]?\d)/g, '$1').replace(/[^a-z0-9]+/g, ''));
  const find = (keys, k) => keys.includes(k) ? k : (hit => hit.length === 1 ? hit[0] : null)(keys.filter(x => plain(x) === plain(k)));
  const isTrain = once(k => /^train(ing)?[/._]|(^|[/._])(epoch|epoch_seconds|lr|learning_rate|step|grad_norm|time)$/i.test(k));
  // 颜色跟着运行走，筛选和换页都不变。
  const colour = charts.colours(slots);

  // 同一刻里只整理一次。
  let sorted = null;
  function sources() {
    if (sorted) return sorted;
    queueMicrotask(() => { sorted = null });
    const out = sorted = new Map(), count = new Map();
    for (const r of known()) count.set(r.variant_id, (count.get(r.variant_id) || 0) + 1);
    for (const r of known()) out.set('r:' + r.run_id, { ...r, kind: 'run', key: 'r:' + r.run_id, label: r.slug + (count.get(r.variant_id) > 1 ? ' · ' + r.run_id.slice(0, 8) : ''), about: r.idea + ' / ' + r.title, live: !r.end_reason });
    for (const b of baselines()) out.set('b:' + b.id, { kind: 'baseline', key: 'b:' + b.id, label: b.code + ' ' + b.method, about: [b.source === 'reported' ? '论文报告' : '我们复现', b.citation, b.eval_set === 'test' ? '测试集' : '验证集'].filter(Boolean).join(' · '), metrics: b.metrics, step: b.step, run_id: b.run_id });
    return out;
  }
  async function read(id, again) {
    const old = data.get(id);
    if (old && (old.busy || !again && (old.done || Date.now() - old.at < 60000))) return old.wait;
    const now = { ...old, busy: true, at: Date.now() };
    data.set(id, now);
    if (!asked.length) queueMicrotask(readAsked);
    return now.wait = new Promise(done => asked.push([id, now, done]));
  }
  // 同一刻要读的合成一批，五十次运行一个请求；画面只在一批读完后重画。
  const asked = [];
  let read4all = 0;
  async function readAsked() {
    const all = asked.splice(0);
    await Promise.all(Array.from({ length: Math.ceil(all.length / 50) }, async (_, i) => {
      const part = all.slice(i * 50, i * 50 + 50);
      try {
        const got = new Map((await API.get('/v1/research/runs/curves?run_id=' + part.map(x => x[0]).join('&run_id='))).map(r => [r.run_id, r.series])), runs = sources();
        for (const [id, now] of part) {
          const curves = new Map((got.get(id) || []).map(s => [s.key, s.steps.map((step, n) => [step, s.values[n]]).filter(p => p.every(Number.isFinite))]));
          Object.assign(now, { keys: [...curves.keys()], curves, failed: false, done: !!runs.get('r:' + id)?.end_reason });
        }
      } catch { for (const x of part) x[1].failed = true }
      read4all++;
      for (const x of part) { x[1].busy = false; x[2]() }
      paint();
    }));
  }
  const curvesOf = src => src?.kind === 'run' ? data.get(src.run_id)?.curves : null;
  // 排进分组的才是大家通用的指标（0024 §2.4）；实验自己记的别的数留在数据里，要看时再打开。
  // 一次运行一项通用的都没有（小测试）时，照原样全列。没有分过组就不筛。
  let grouped = null;
  function common4(k) {
    const list = tables();
    if (!list.length) return true;
    if (grouped?.of !== list) grouped = { of: list, names: new Set(list.flatMap(t => t.parts.flatMap(p => p.rows.map(x => plain(x.key))))), kept: new Map() };
    if (!grouped.kept.has(k)) grouped.kept.set(k, isTrain(k) || grouped.names.has(plain(k)) || grouped.names.has(plain(family(k))));
    return grouped.kept.get(k);
  }
  function keysOf(src, extra = false) {
    const all = src?.kind === 'run' ? data.get(src.run_id)?.keys || [] : Object.keys(src?.metrics || {});
    if (extra === true || !tables().length) return all;
    const some = all.filter(common4);
    return some.some(k => !isTrain(k)) ? some : all;
  }
  const line = (src, k) => { const c = curvesOf(src), hit = c && find([...c.keys()], k); return hit ? c.get(hit) : [] };
  function primary(list) {
    const said = specs.get(ctx.scope())?.spec?.primary, keys = [...new Set(list.flatMap(r => keysOf(r)))];
    return said && find(keys, said) || keys.find(k => !isTrain(k) && /@|recall|acc|map|f1|auc|bleu|score/i.test(nice(k))) || keys.find(k => !isTrain(k)) || keys[0] || '';
  }
  // 自选的指标（0024 §2.2）：总览和基线页的列，全部指标和两两对比里「只看自选」。每个项目一份，记在这台浏览器里；没选过就是重点指标。
  const picks = new Map();
  function picked4() {
    const scope = ctx.scope();
    if (!picks.has(scope)) { let said = null; try { said = JSON.parse(localStorage.getItem('mantle.lab.columns.' + scope)) } catch { /* Private mode. */ } said = Array.isArray(said) ? said.filter(k => typeof k === 'string') : []; picks.set(scope, { keys: said, set: new Set(said.map(plain)) }) }
    return picks.get(scope);
  }
  // 正在看哪一组；空着是重点或自选的那些。
  function tableNow() { const scope = ctx.scope(); if (!shownTable.has(scope)) { let said = null; try { said = localStorage.getItem('mantle.lab.table.' + scope) } catch { /* Private mode. */ } shownTable.set(scope, said) } const name = shownTable.get(scope); return name === '' ? null : tables().find(t => t.name === name) || tables()[0] || null }
  const shownTable = new Map();
  function showTable(name) { shownTable.set(ctx.scope(), name); try { localStorage.setItem('mantle.lab.table.' + ctx.scope(), name) } catch { /* Private mode. */ } paint(); ctx.ranked?.() }
  // 我们的运行拿什么数去比（0024 §2.5）：后段的平均，或主指标最高的那一轮。所有页面和综合分共用一个选择；整行总取同一轮，不逐项挑最高。
  const ways = new Map(), NONE = { kind: 'baseline', key: '' };
  function way4() { const scope = ctx.scope(); if (!ways.has(scope)) { let said = null; try { said = localStorage.getItem('mantle.lab.way.' + scope) } catch { /* Private mode. */ } ways.set(scope, said === 'best' ? 'best' : 'shared') } return ways.get(scope) }
  function setWay(way) { ways.set(ctx.scope(), way); try { localStorage.setItem('mantle.lab.way.' + ctx.scope(), way) } catch { /* Private mode. */ } const p = paperState(); p.round = null; keepPaper(p); paint(); ctx.ranked?.() }
  const pickOf = (r, other = NONE) => way4() === 'best' ? stepOf(r, 'best', lead4) : shared(r, other, lead4);
  // 格子里写不写相差多少，记在这台浏览器里。
  let gaps4 = true; try { gaps4 = localStorage.getItem('mantle.lab.gaps') !== '0' } catch { /* Private mode. */ }
  const wayTabs = () => `<label class="chk gaps4" title="每格下面写和参照相差多少"><input type="checkbox" data-lab-gaps ${gaps4 ? 'checked' : ''}> 差距</label><div class="seg2 way4" role="group" aria-label="我们的结果取哪个数">${[['shared', '平均', '训练后段几次验证的平均'], ['best', '最佳轮', '主指标最高的那一轮，所有指标都取这一轮']].map(([k, l, about]) => `<button type="button" data-lab-way="${k}" aria-pressed="${way4() === k}" title="${about}">${l}</button>`).join('')}</div>`;
  // 指标在分组里的叫法：块名加短名，例如 Unseen A@50。
  function named(k) { for (const t of tables()) for (const p of t.parts) for (const x of p.rows) if (plain(x.key) === plain(k) || plain(x.key) === plain(family(k))) return `${p.name} ${x.label || x.leaf || ''}${sizeOf(k) ? '@' + sizeOf(k) : ''}`.replace(' @', '@'); return nice(k) }
  // 一类指标在分组里叫什么；不计分的不写。
  function kindName(kind) { const out = new Set(); for (const t of tables()) for (const p of t.parts) for (const x of p.rows) if (inKind(x.key, kind) && levelOf(x.key) !== 'off') out.add(p.name); return out.size && out.size < 5 ? [...out].join('/') : kind }
  const tableTabs = () => !tables().length ? '' : `<div class="tabs4" role="group" aria-label="看哪一组指标">${[['', own4() ? '自选' : '重点'], ...tables().map(t => [t.name, t.name])].map(([k, l]) => `<button type="button" data-lab-table="${esc(k)}" aria-pressed="${(tableNow()?.name || '') === k}">${esc(l)}</button>`).join('')}</div>`;
  // 分组表的表头：块、行、@K 三层。first 和 last 是前后不属于指标的格数；cell 画最下面一格。
  function tableHead(first, last, cell) {
    const parts = tableNow() && laid(tableNow(), known4(true)), span = n => `colspan="${n}"`;
    if (!parts?.length) return null;
    const pad = n => n ? `<th ${span(n)}></th>` : '', count = p => p.runs.reduce((n, x) => n + x.keys.length, 0);
    return { top: `<tr class="tpart">${pad(first)}${parts.map(p => `<th ${span(count(p))} class="tp">${esc(p.name)}</th>`).join('')}${pad(last)}</tr><tr class="trow">${pad(first)}${parts.map(p => p.runs.map((x, i) => `<th ${span(x.keys.length)} class="${i ? 'tr1' : 'tp'}">${esc(x.label)}</th>`).join('')).join('')}${pad(last)}</tr>`, cells: parts.flatMap(p => p.runs.flatMap((x, i) => x.keys.map((k, j) => cell(k, /@\d+/.exec(nice(k))?.[0] || nice(k), j ? '' : i ? 'tr1' : 'tp')))).join('') };
  }
  // 一列里最高的和第二高的（损失类指标反过来）；一样高的都算。
  function podium(k, values) {
    const own = [...new Set(values.filter(Number.isFinite).map(v => v.toFixed(2)))].map(Number).sort((a, b) => worse(k) ? a - b : b - a);
    return v => !Number.isFinite(v) || own.length < 2 ? '' : Number(v.toFixed(2)) === own[0] ? 'top1' : own.length > 2 && Number(v.toFixed(2)) === own[1] ? 'top2' : '';
  }
  const two = v => Number.isFinite(v) ? v.toFixed(2) : '—';
  // 每块、每行从哪一列开始，好画竖线。
  function edges() { const out = new Map(); if (tableNow()) for (const p of laid(tableNow(), known4(true))) p.runs.forEach((x, i) => out.set(x.keys[0], i ? 'tr1' : 'tp')); return out }
  const own4 = () => picked4().keys.length ? picked4().set : null;
  function choose(keys) {
    const scope = ctx.scope();
    picks.set(scope, { keys, set: new Set(keys.map(plain)) });
    try { keys.length ? localStorage.setItem('mantle.lab.columns.' + scope, JSON.stringify(keys)) : localStorage.removeItem('mantle.lab.columns.' + scope) } catch { /* Private mode. */ }
    paint(); ctx.ranked?.();
  }
  // 主指标：对比、最佳轮和过拟合判断都按它。没有设时按名字猜一个。
  const specs = new Map();
  async function loadSpec() {
    const scope = ctx.scope();
    if (!scope || specs.has(scope)) return;
    specs.set(scope, null);
    try { specs.set(scope, await API.get('/v1/research/record-template?scope=' + encodeURIComponent(scope))) } catch { specs.delete(scope) }
    paint();
  }
  // 所有项目共用的一份排序；项目里自己排过的以项目为准，门槛总是项目自己的（0024 §3.2）。
  const shared4all = new Map(), common = () => shared4all.get(ctx.uid());
  async function loadCommon() {
    const uid = ctx.uid();
    if (!uid || shared4all.has(uid)) return;
    shared4all.set(uid, null);
    try { shared4all.set(uid, await API.get('/v1/research/scoring')) } catch { shared4all.delete(uid) }
    paint();
  }
  // 所有项目最近的实验记过的指标名：设置里没有打开项目，也要说清每一类是哪些。
  const logged = new Map();
  async function loadNames() {
    const uid = ctx.uid();
    if (!uid) return;
    try { logged.set(uid, await API.get('/v1/research/metric-names')) } catch { if (!logged.has(uid)) logged.set(uid, []) }
    paint();
  }
  async function saveCommon(score) {
    const uid = ctx.uid(), now = common();
    if (!now) { toast('还没有读到排序，请稍后再试'); return false }
    let ok = false;
    try { shared4all.set(uid, await API.req('PUT', '/v1/research/scoring', { score: { ...(now.score?.tables ? { tables: now.score.tables } : {}), ...score }, ...(now.version ? { version: now.version } : {}) })); ok = true }
    catch (e) { shared4all.delete(uid); void loadCommon(); toast(e.status === 409 ? '排序刚刚在别处改过，请再试一次' : '没有保存成功，请重试') }
    paint();
    return ok;
  }
  let basis = null;
  function ruling() {
    const spec = specs.get(ctx.scope()), all = common();
    if (basis && basis.spec === spec && basis.all === all && basis.at === ctx.scope()) return basis;
    const own = spec?.spec?.score, said = own?.order ? own : all?.score;
    const conf = said ? { order: said.order, mean: said.mean || 1, ...(said.weights ? { weights: said.weights } : {}), ...(said.levels ? { levels: said.levels } : {}), ...(own?.gate ? { gate: own.gate } : {}) } : {};
    return basis = { spec, all, at: ctx.scope(), said: !!said, conf };
  }
  const scoring = () => ruling().said ? ruling().conf : undefined;
  // 重要度（0024 §3.3）：一类里的每一行（只差 @K 的算一行）或单独一项各有一档。说过的按说的；
  // 没说过的：主指标和模板里的目标是重点，non- / all- 开头的不计分，别的都是一般。这里不认识任何指标名。
  const LEVELS = { key: ['重点', 2], normal: ['一般', 1], minor: ['次要', .25], off: ['不计分', 0] }, LEVEL = Object.keys(LEVELS);
  const levelled = new WeakMap();
  function usualLevel(k) {
    const spec = specs.get(ctx.scope())?.spec, tier = spec?.metrics?.find(m => plain(m.key) === plain(k))?.tier;
    return tier === 'main' || tier === 'target' || spec?.primary && plain(spec.primary) === plain(k) ? 'key' : tier ? 'normal' : /(^|[\s/])(non|all)-/i.test(nice(k)) ? 'off' : 'normal';
  }
  function levelOf(k, conf = ruling().conf) {
    let kept = levelled.get(conf);
    if (!kept) levelled.set(conf, kept = { said: new Map(Object.entries(conf.levels || {}).map(([n, v]) => [plain(n), v])), out: new Map() });
    if (!kept.out.has(k)) kept.out.set(k, kept.said.get(plain(k)) ?? kept.said.get(plain(family(k))) ?? usualLevel(k));
    return kept.out.get(k);
  }
  const minor = (k, conf) => LEVEL.indexOf(levelOf(k, conf)) > 1;
  // 给一行定档时，行里单独定过的一起改。
  function withLevel(levels, name, level) {
    const row = /@K/.test(name), same = n => row ? plain(family(n)) === plain(name) : plain(n) === plain(name);
    return { ...Object.fromEntries(Object.entries(levels || {}).filter(([n]) => !same(n))), [name]: level };
  }
  async function setLevel(name, level) {
    const own = specs.get(ctx.scope())?.spec?.score, mine = !!own?.order, from = mine ? own : common()?.score;
    if (!from) { toast('先排一次各类指标的先后，再给单项定重要度'); return rank() }
    const next = { ...from, levels: withLevel(from.levels, name, level) }, said = `「${nice(name).replace('@K', '')}」已设为${LEVELS[level][0]}`;
    if (mine) await saveSpec(spec => ({ ...spec, score: next }), said); else if (await saveCommon(next)) toast(said);
  }
  // 改项目设置里的几项，别的原样留着。
  async function saveSpec(change, done) {
    const scope = ctx.scope(), now = specs.get(scope);
    if (!now) { toast('还没有读到项目设置，请稍后再试'); return false }
    let ok = false;
    try { specs.set(scope, await API.req('PUT', '/v1/research/record-template?scope=' + encodeURIComponent(scope), { spec: change({ ...now.spec }), ...(now.version ? { version: now.version } : { create_only: true }) })); ok = true; toast(done) }
    catch (e) { specs.delete(scope); void loadSpec(); toast(e.status === 409 ? '项目设置刚刚变过，请再试一次' : '没有保存成功，请重试') }
    paint();
    return ok;
  }
  const setMain = key => saveSpec(spec => {
    if (!(spec.metrics || []).some(m => m.key === key)) spec.metrics = [{ key, goal: worse(key) ? 'min' : 'max' }, ...spec.metrics || []].slice(0, 20);
    return { ...spec, primary: key };
  }, '已设为主指标，过拟合也按它判断');
  // 训练损失这类不参与定比例，否则别的条都看不见。
  const widest = rows => Math.max(...(rows.filter(r => !isTrain(r.k)).length ? rows.filter(r => !isTrain(r.k)) : rows).map(r => r.force ?? 0), 1e-9);
  const best = (points, k) => points.length ? points.reduce((a, b) => (worse(k) ? b[1] < a[1] : b[1] > a[1]) ? b : a) : null;
  // 某一边在选定轮次的值：最佳按主指标取那一轮，所有指标都看同一轮。
  function stepOf(src, at, main) {
    if (src?.kind !== 'run') return src?.step ?? null;
    if (at === 'mean') { const c = line(src, main); return c.length > 1 ? c.slice(-5).map(p => p[0]) : c.at(-1)?.[0] ?? null }
    if (at === 'best') return best(line(src, main), main)?.[0] ?? null;
    if (at !== 'last') return Number(at);
    return line(src, main).at(-1)?.[0] ?? Math.max(-1, ...[...(curvesOf(src)?.values() || [])].map(p => p.at(-1)?.[0] ?? -1));
  }
  function valueAt(src, k, step) {
    if (src?.kind === 'baseline') { const hit = find(Object.keys(src.metrics), k); return hit ? src.metrics[hit] : null }
    if (Array.isArray(step)) { const v = line(src, k).filter(p => step.includes(p[0])); return v.length ? v.reduce((n, p) => n + p[1], 0) / v.length : null }
    return line(src, k).find(p => p[0] === step)?.[1] ?? null;
  }
  // 同类的放在一块：说的是同一样东西（obj、pred、SGcls、zero-shot……）就是一类，类里只差 @20/@50/@100 的占一行。
  // 只看名字：去掉「怎么算的」那些词，剩下的第一个（@K 后面有词时用后面的）就是类别；名字里带路径的用路径。
  const HOW = /^(m|mean|avg|average|micro|macro|weighted|recall|mrecall|acc|accuracy|precision|prec|map|ap|f1|auc|iou|miou|loss|score|rate|top|w|wo|with|without|at|k|\d+)$/i;
  const kindOf = once(k => {
    if (isTrain(k)) return '训练';
    const name = family(k), path = name.split('/'), [front, after = ''] = path.at(-1).split('@K'), words = t => t.trim().split(/\s+/).filter(w => w && !HOW.test(w.replace(/@.*/, '')));
    return path.length > 1 ? path[0] : (words(after).at(-1) || words(front)[0] || '其他').replace(/^(non|all|any)-/i, '');
  });
  // 对比表的分组（0024 §2.3）：每组几块，每块几行指标，存在所有项目共用的设置里。代码里没有任何指标名。
  const none4 = [], tables = () => common()?.score?.tables || none4;
  // 一块里的指标，按写好的行排；挨着的同名行并成一格。
  function partOf(part, keys) {
    const runs = [];
    for (const row of part.rows) {
      const name = plain(row.key), mine = keys.filter(k => plain(k) === name || plain(family(k)) === name).sort((a, b) => sizeOf(a) - sizeOf(b)), label = row.label ?? row.key.replace('@K', '').trim();
      if (!mine.length) continue;
      if (runs.at(-1)?.label === label) runs.at(-1).keys.push(...mine); else runs.push({ label, keys: [...mine] });
    }
    return runs;
  }
  const sizeOf = k => Number(/@(\d+)/.exec(nice(k))?.[1] || 0);
  const laid = (table, keys) => table.parts.map(p => ({ name: p.name, runs: partOf(p, keys) })).filter(p => p.runs.length);
  // 排进分组的先按分组，剩下的按名字归类。
  function tree(keys, main) {
    const used = new Set(), out = [];
    for (const t of tables()) for (const p of t.parts) {
      const mine = partOf(p, keys.filter(k => !used.has(k))).flatMap(x => x.keys), rows = new Map();
      for (const k of mine) { used.add(k); rows.set(family(k), [...rows.get(family(k)) || [], k]) }
      if (rows.size) out.push([p.name, [...rows]]);
    }
    return [...out, ...byName(keys.filter(k => !used.has(k)), main)];
  }
  function byName(keys, main) {
    const rows = new Map(), seen = new Set(), size = k => Number(/@(\d+)/.exec(nice(k))?.[1] || 0);
    for (const k of keys) { if (seen.has(plain(k))) continue; seen.add(plain(k)); const f = family(k); if (!rows.has(f)) rows.set(f, []); rows.get(f).push(k) }
    // mRecallA@10 obj 这种多写了一个字母的，归到 mRecall obj 那一行；两行有同样的 @K 就是两样东西（Predcls w 和 wo），不并。
    for (const [f, ks] of [...rows]) { const to = f.replace(/[A-Za-z]@K/, '@K'); if (to !== f && rows.has(to) && !ks.some(k => rows.get(to).some(x => size(x) === size(k)))) { rows.get(to).push(...ks); rows.delete(f) } }
    const kinds = new Map();
    for (const [f, ks] of rows) { ks.sort((a, b) => size(a) - size(b)); const at = kindOf(ks[0]), same = [...kinds.keys()].find(x => x.toLowerCase() === at.toLowerCase()) || at; if (!kinds.has(same)) kinds.set(same, []); kinds.get(same).push([f, ks]) }
    // 只有一项的零散指标合成一块。
    const lone = [...kinds].filter(([at, fs]) => at !== '训练' && fs.length === 1 && fs[0][1].length === 1 && !fs[0][1].includes(main));
    if (lone.length > 1) { for (const [at] of lone) kinds.delete(at); kinds.set('其他', lone.flatMap(x => x[1])) }
    const first = fs => fs.some(([, ks]) => ks.includes(main)) ? 0 : 1, last = at => at === '训练' ? 2 : at === '其他' ? 1 : 0;
    for (const fs of kinds.values()) fs.sort((a, b) => first([a]) - first([b]) || a[0].replace('@K', '').localeCompare(b[0].replace('@K', '')));
    return [...kinds].sort((a, b) => first(a[1]) - first(b[1]) || last(a[0]) - last(b[0]) || b[1].flatMap(f => f[1]).length - a[1].flatMap(f => f[1]).length);
  }
  // 次要的和不计分的单独一组，总在最后。
  function groups(keys, main) {
    const less = keys.filter(k => k !== main && !isTrain(k) && minor(k)), flat = list => tree(list, main).map(([at, fs]) => [at, fs.flatMap(f => f[1])]);
    return [...flat(keys.filter(k => !less.includes(k))), ...(less.length ? [['次要', flat(less).flatMap(g => g[1])]] : [])];
  }
  // 训练代码按轮记的写「轮」，按步记又登记了 epoch 的两个都写。
  function when(src, step) {
    if (Array.isArray(step)) return `第 ${step[0]}–${step.at(-1)} ${when(src, step.at(-1)).endsWith('步') ? '步' : '轮'} ${step.length} 次平均`;
    if (step == null || step < 0) return '—';
    if (src?.kind !== 'run') return `第 ${step} 轮`;
    const total = Number(src.snapshot?.config?.epochs), c = curvesOf(src), e = c?.get('epoch')?.find(p => p[0] === step)?.[1];
    if (e !== undefined && e !== step) return `第 ${step} 步（第 ${fine(e)} 轮）`;
    return `第 ${step} ${e !== undefined || total && Math.max(0, ...[...(c?.values() || [])].map(p => p.at(-1)?.[0] ?? 0)) <= total ? '轮' : '步'}`;
  }
  // 两两对比和全部指标里只看某一组。
  function ofGroup(name, k) { const t = tables().find(t => t.name === name); return !t || t.parts.some(p => p.rows.some(x => plain(x.key) === plain(k) || plain(x.key) === plain(family(k)))) }
  const groupPick = s => !tables().length ? '' : `<select class="field" data-lab-group aria-label="看哪一组指标"><option value="">全部分组</option>${tables().map(t => `<option value="${esc(t.name)}" ${s.group === t.name ? 'selected' : ''}>${esc(t.name)}</option>`).join('')}</select>`;
  const matches = (s, k) => (!s.group || ofGroup(s.group, k)) && (!s.own || (own4() ? own4().has(plain(k)) : levelOf(k) === 'key')) && (!s.q || (k + ' ' + nice(k)).toLowerCase().includes(s.q.toLowerCase()));

  const empty = s => !known().some(r => !r.side) ? uiState('empty', '这个项目还没有运行', { icon: 'chart', hint: 'Bot 起实验后，指标会出现在这里。' }) : null;
  function pickRuns(s, all) {
    // 没有手动选过就跟着读到的运行走：每个变体最新的一次。
    if (s.picked && [...s.on].some(k => all.has(k))) { for (const k of s.on) if (!all.has(k)) s.on.delete(k); return }
    const seen = new Set(), on = [];
    for (const r of all.values()) if (r.kind === 'run' && !r.side && !seen.has(r.variant_id) && on.length < 6) { seen.add(r.variant_id); on.push(r.key) }
    s.on = new Set(on);
  }
  // 大图：一项一张，带坐标。导出图片也用它。
  function grid(s, sets, main, seriesOf, lead) {
    const wide = Math.max(1, Math.min(4, Math.floor((s.room + 16) / 276))), px = (s.room - 16 * (wide - 1)) / wide - 2;
    return sets.map(([name, list]) => `<section class="labgrp"><h4>${esc(name)}<small class="muted">${list.length} 项</small></h4><div class="labgrid" style="--n:${wide}">${list.map(k => {
      const series = seriesOf(k), one = lead(series, k);
      return `<figure data-fig="${esc(nice(k))}" title="${esc(k)}"><figcaption><b>${esc(nice(k))}${k === main ? ' <span class="gd flat">主指标</span>' : ''}</b>${one ? `<span class="muted">最好 <em class="num">${fine(one[1][1])}</em> · ${esc(one[0].label)} ${when(one[0].src, one[1][0])}</span>` : ''}</figcaption>${charts.plot(series, { x: '步数', px, tall: 168, late: !s.early, name: nice(k) })}</figure>`;
    }).join('')}</div></section>`).join('');
  }
  // 小图墙：全部指标尽量在一屏里，只看形状和最好的数；点一格，大图换成它。重点指标（模板里分了级的）排最前。
  function mini(series, late) {
    const W = 150, H = 36, clean = (late ? charts.lateOf(series) : series), all = clean.flatMap(x => x.points), flat = clean.filter(x => Number.isFinite(x.level)).map(x => x.level);
    if (!all.length) return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true"></svg>`;
    const xs = all.map(p => p[0]), ys = [...all.map(p => p[1]), ...flat], l = Math.min(...xs), w = Math.max(...xs) - l || 1, lo = Math.min(...ys), h = Math.max(...ys) - lo || 1, x = v => (2 + (v - l) / w * (W - 4)).toFixed(1), y = v => (H - 3 - (v - lo) / h * (H - 6)).toFixed(1);
    return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">${clean.map(s => Number.isFinite(s.level) ? `<path class="ref" d="M0 ${y(s.level)}H${W}" stroke="${s.colour}"/>` : `<polyline points="${s.points.map(p => x(p[0]) + ',' + y(p[1])).join(' ')}" stroke="${s.colour}"/>`).join('')}</svg>`;
  }
  function mosaic(s, keys, main, seriesOf, lead) {
    const said = specs.get(ctx.scope())?.spec?.metrics || [], own = k => said.find(m => plain(m.key) === plain(k)), order = ['main', 'target', 'locate', 'guard'];
    const sets = groups(keys, main), all = sets.flatMap(g => g[1]), place = k => (order.indexOf(own(k)?.tier) + 5) % 5, key = all.filter(k => levelOf(k) === 'key').sort((a, b) => place(a) - place(b));
    const shown = [...(key.length ? [['重点', key]] : []), ...sets.map(([name, list]) => [name, list.filter(k => !key.includes(k))]).filter(g => g[1].length)], now = all.includes(s.focus) ? s.focus : all.includes(main) ? main : key[0] || all[0];
    const short = (k, one) => { const min = own(k)?.min; return one && Number.isFinite(min) && one[1][1] < min };
    // 组里不再重复组名：triplet 组的「mRecall@50 triplet」写「mRecall@50」。
    const brief = (k, name) => { const full = nice(k), cut = full.replace(new RegExp('(^|\\s)' + name.replace(/[^\w\u2e80-\uffff]/g, '\\$&') + '(?=\\s|$)', 'i'), ' ').replace(/\s+/g, ' ').trim(); return /[a-z]/i.test(cut) ? cut : full };
    const tile = (k, name) => { const series = seriesOf(k), one = lead(series, k); return `<button type="button" class="labtile" data-lab-focus="${esc(k)}" aria-pressed="${k === now}" title="${esc(nice(k))}${one ? `：最好 ${fine(one[1][1])}，${esc(one[0].label)} ${when(one[0].src, one[1][0])}` : ''}"><span>${esc(brief(k, name))}</span>${mini(series, !s.early)}<small class="num${short(k, one) ? ' bad' : ''}">${one ? `<i style="--c:${one[0].colour}"></i>${fine(one[1][1])}` : ''}${short(k, one) ? ` 不到 ${fine(own(k).min)}` : ''}</small></button>` };
    const side = s.room >= 940, px = side ? s.room * .36 - 28 : s.room - 28, series = seriesOf(now), min = own(now)?.min, top = lead(series, now);
    const rows = series.map(x => { const b = best(x.points, now), last = x.points.at(-1); return `<tr><th><i style="--c:${x.colour}"></i>${esc(x.label)}</th>${b ? `<td class="num r${x === top?.[0] ? ' won' : ''}">${fine(b[1])} <small class="muted">${when(x.src, b[0])}</small></td><td class="num r">${fine(last[1])} <small class="muted">${when(x.src, last[0])}</small></td>` : `<td class="num r">${fine(x.level)}</td><td class="r muted">基线</td>`}</tr>` }).join('');
    const TIER = { main: '主指标', target: '目标', locate: '定位', guard: '底线' }, tier = now === main ? '主指标' : TIER[own(now)?.tier] || (levelOf(now) === 'normal' ? '' : LEVELS[levelOf(now)][0]);
    return `<div class="labwall${side ? ' two' : ''}"><figure class="labbig" data-fig="${esc(nice(now))}"><figcaption><b title="${esc(now)}">${esc(nice(now))}</b>${tier ? `<span class="gd flat">${tier}</span>` : ''}${Number.isFinite(min) ? `<span class="muted">要求 ≥ ${fine(min)}</span>` : ''}</figcaption>${charts.plot(series, { x: '步数', px, tall: side ? 300 : 200, late: !s.early, name: nice(now) })}<div class="scroll"><table class="ptab"><thead><tr><th></th><th class="r">最好</th><th class="r">最新</th></tr></thead><tbody>${rows}</tbody></table></div></figure>
      <div class="labtiles">${shown.map(([name, list]) => `<h4>${esc(name)}<small class="muted">${list.length} 项</small></h4>${list.map(k => tile(k, name)).join('')}`).join('')}</div></div>`;
  }
  function wall(s, all) {
    pickRuns(s, all);
    const on = [...s.on].map(k => all.get(k)), chips = listed4(all, s.on).map(r => `<button type="button" class="labchip" aria-pressed="${s.on.has(r.key)}" data-lab-run="${esc(r.key)}" title="${esc(r.about)}"><i style="--c:${s.on.has(r.key) ? colour(r.key) : 'var(--line)'}"></i>${esc(r.label)}${r.live ? '<small>运行中</small>' : ''}</button>`).join('');
    const main = primary(on), keys = [...new Set(on.flatMap(r => keysOf(r, s.extra)))].filter(k => matches(s, k)), busy = on.some(r => r.kind === 'run' && !data.get(r.run_id)?.curves && !data.get(r.run_id)?.failed);
    const seriesOf = k => on.map(r => r.kind === 'run' ? { label: r.label, colour: colour(r.key), points: line(r, k), src: r } : { label: r.label, colour: colour(r.key), points: [], level: valueAt(r, k) }).filter(x => x.points.length || Number.isFinite(x.level));
    const lead = (series, k) => { const tops = series.map(x => [x, best(x.points, k)]).filter(x => x[1]); return tops.length ? tops.reduce((a, b) => (worse(k) ? b[1][1] < a[1][1] : b[1][1] > a[1][1]) ? b : a) : null };
    const plots = !keys.length ? '' : s.big ? grid(s, groups(keys, main), main, seriesOf, lead) : mosaic(s, keys, main, seriesOf, lead);
    return `<div class="labtop"><div class="labchips" role="group" aria-label="参与对比的运行和基线">${chips}</div>
      <div class="labbar"><input class="field" type="search" data-lab-q placeholder="筛选指标" aria-label="筛选指标" value="${esc(s.q)}"><span class="small muted">${groups(keys, main).reduce((n, g) => n + g[1].length, 0)} 项指标</span>
      <label class="labmain">主指标<select class="field" data-lab-main aria-label="主指标">${groups([...new Set(on.flatMap(r => keysOf(r)))].filter(k => !isTrain(k)), main).flatMap(g => g[1]).map(k => `<option value="${esc(k)}" ${k === main ? 'selected' : ''}>${esc(nice(k))}</option>`).join('')}</select></label>
      ${groupPick(s)}<button type="button" class="btn sm2" data-lab-own aria-pressed="${!!s.own}" title="只看自选的指标；没选过就是重点指标">只看自选</button><button type="button" class="btn sm2" data-lab-pick>选指标</button>${tables().length ? `<button type="button" class="btn sm2" data-lab-extra aria-pressed="${!!s.extra}" title="实验自己记的、不是通用口径的指标">自定义指标</button>` : ''}<button type="button" class="btn sm2" data-lab-open="rank">指标优先级</button><button type="button" class="btn sm2" data-lab-early aria-pressed="${!!s.early}" title="前四分之一轮次变化很大，会把后段压平">${s.early ? '放大后段' : '从头看'}</button><button type="button" class="btn sm2" data-lab-big aria-pressed="${s.big}">${ic('grid', 14)}${s.big ? '一屏看完' : '逐张大图'}</button><button type="button" class="btn sm2" data-lab-png ${plots ? '' : 'disabled'}>${ic('download', 14)}导出图片</button></div></div>
      ${busy && !plots ? uiState('loading', '正在读取全部指标…', { lines: 5 }) : plots || uiState('empty', s.q || s.own || s.group ? '没有符合的指标' : '选中的运行还没有指标', { icon: 'chart', compact: true })}`;
  }

  // 涨跌分九级。每个指标用自己的尺子：它相邻两次验证平时差多少，这次的差是平时的几倍（和服务端 noise.py 一样）。
  // 1、2、3、5 倍分档；验证次数不够算不出平时波动时才按相对幅度 0.2%、1%、3%、8%；记录模板里自己定了档位的按它的。
  // 颜色说的是变好还是变差，箭头说的是数值升还是降。
  const TIMES = [1, 2, 3, 5], LADDER = [.002, .01, .03, .08], WORDS = ['持平', '略', '较', '很', '极'];
  const lvName = n => !n ? '持平' : WORDS[Math.abs(n)] + (n > 0 ? '好' : '差');
  let rulers = new Map(), measured = 0;
  function usual(k) {
    if (measured !== read4all) { measured = read4all; rulers = new Map() }
    const name = plain(k);
    if (rulers.has(name)) return rulers.get(name);
    const moves = [];
    for (const d of data.values()) {
      const hit = d.curves && find([...d.curves.keys()], k), c = hit ? d.curves.get(hit) : [];
      if (c.length < 2) continue;
      const late = c.filter(p => p[0] >= c[0][0] + .4 * (c.at(-1)[0] - c[0][0]));
      for (let i = 1; i < late.length; i++) moves.push(Math.abs(late[i][1] - late[i - 1][1]));
    }
    moves.sort((a, b) => a - b);
    const mid = moves.length >> 1, out = moves.length < 5 ? null : 1.4826 * (moves.length % 2 ? moves[mid] : (moves[mid - 1] + moves[mid]) / 2) || null;
    rulers.set(name, out);
    return out;
  }
  // n 是两边各平均了几次：平均过的数波动小，尺子也跟着变细。
  function gradeOf(k, x, y, n = [1, 1]) {
    if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
    const d = x - y, rel = d / Math.max(Math.abs(y), 1e-12), list = specs.get(ctx.scope())?.spec?.metrics || [], own = list.find(m => plain(m.key) === plain(k)), rule = own?.grades;
    const u = rule ? null : usual(k), unit = u && u * Math.sqrt((1 / n[0] + 1 / n[1]) / 2), times = unit ? Math.abs(d) / unit : null;
    const down = own?.goal ? own.goal === 'min' : worse(k), size = times ?? (rule?.mode === 'absolute' ? Math.abs(d) : Math.abs(rel)), lv = (times !== null ? TIMES : rule?.steps || LADDER).filter(t => size >= t).length;
    // 比大小用「几倍」；算不出倍数的按档位折成差不多的数，仍能排在一起。
    return { d, rel, unit, times, size: Math.max(Math.abs(x), Math.abs(y)), force: times ?? Math.abs(rel) / .01, lv: lv && ((d > 0) !== down ? lv : -lv) || 0 };
  }
  const why = r => r.times === null ? '还算不出平时波动，按相对幅度分级' : `平时波动 ±${fine(Number(r.unit.toPrecision(2)))}，这次是 ${r.times.toFixed(1)} 倍`;
  const force = r => r.lv === null ? '' : r.times === null ? pct(r) : (r.times < 1 ? '波动内' : r.times.toFixed(1) + ' 倍');
  // 差值按原值的大小留小数：66.93 的差写两位，0.27 的差写四位。
  const gap = r => sign(r.d, r.d === 0 ? '0' : Math.abs(r.d) >= 100 ? r.d.toFixed(1) : r.size >= 10 ? r.d.toFixed(2) : r.size >= 1 ? r.d.toFixed(3) : r.d.toFixed(4));
  const sign = (v, text = fine(v)) => (v > 0 ? '+' : '') + text;
  const pct = r => sign(r.rel, (r.rel * 100).toFixed(Math.abs(r.rel) < .1 ? 1 : 0) + '%');
  const arrow = d => !d ? '' : `<i aria-hidden="true">${d > 0 ? '▲' : '▼'}</i>`;
  const lvClass = n => 'lv' + (n < 0 ? 'm' + -n : n ? 'p' + n : '0');
  // 表格里的相差按幅度分五档深浅（0024 §2.5）；平时波动以内不上色。0 到 1 的指标按百分点算。
  const CUTS = [.5, 1.5, 3, 5], toneOf = r => { const by = Math.abs(r.d) * (r.size <= 1 ? 100 : 1); return !r.lv ? '' : ` ${r.lv > 0 ? 'up' : 'down'} g${CUTS.filter(n => by >= n).length + 1}` };
  const change4 = r => !gaps4 || !r || !Number.isFinite(r.lv) ? '' : `<small class="chg4${toneOf(r)}" title="${lvName(r.lv)} · ${pct(r)} · ${why(r)}">${gap(r)}</small>`;
  const scale4 = () => !gaps4 ? '' : `<span class="scale4" role="img" aria-label="相差的颜色：越深幅度越大，灰色是平时波动以内">相差 ${[5, 4, 3, 2, 1].map(n => `<i class="chg4 down g${n}">${n > 1 ? '−' + CUTS[n - 2] : ''}</i>`).join('')}<i class="chg4">波动内</i>${[1, 2, 3, 4, 5].map(n => `<i class="chg4 up g${n}">${n > 1 ? '+' + CUTS[n - 2] : ''}</i>`).join('')}</span>`;
  const step = r => !r ? '<span class="muted">—</span>' : `<span class="lvc ${lvClass(r.lv)}" title="${lvName(r.lv)} · ${pct(r)} · ${why(r)}">${arrow(r.lv ? r.d : 0)}${gap(r)}</span>`;

  // 两边都验证过的轮次，去掉开头 40% 的爬升段：同轮平均比只看一轮稳，跑了多久也不影响（和服务端 noise.same_step 一样）。
  function shared(a, b, main) {
    if (a.key === b.key || a.kind !== 'run' && b.kind !== 'run') return null;
    // 基线只有一个数：运行这边取自己后段的平均。
    if (a.kind !== 'run' || b.kind !== 'run') { const own = line(a.kind === 'run' ? a : b, main).map(p => p[0]), end = own.filter(n => n >= own[0] + .4 * (own.at(-1) - own[0])); return !own.length ? null : end.length >= 3 ? end : own.at(-1) }
    const have = new Set(line(b, main).map(p => p[0])), all = line(a, main).map(p => p[0]).filter(n => have.has(n)), late = all.filter(n => n >= all[0] + .4 * (all.at(-1) - all[0]));
    return !all.length ? null : late.length >= 3 ? late : all.at(-1);
  }
  // 两边各是谁、各看哪一轮，以及逐项的差。涨跌图、曲线、明细表都用它。
  function versus(s, all) {
    const a = all.get(s.a.key), b = all.get(s.b.key), runs = [a, b].filter(r => r.kind === 'run'), main = primary(runs.length ? runs : [a, b]);
    const near = (src, n) => { const c = line(src, main); return c.length ? c.reduce((x, y) => Math.abs(y[0] - n) < Math.abs(x[0] - n) ? y : x)[0] : null };
    const both = s.a.at === 'shared' || s.b.at === 'shared' ? shared(a, b, main) : null, of = (src, x) => src.kind !== 'run' ? src.step ?? null : x.at !== 'shared' ? stepOf(src, x.at, main) : both ?? stepOf(src, 'best', main);
    const sa = of(a, s.a), sb = s.b.at === 'same' ? Array.isArray(sa) ? [...new Set(sa.map(n => near(b, n)))] : near(b, sa) : of(b, s.b), rows = [], seen = new Set(), n = [sa, sb].map(v => Array.isArray(v) ? v.length : 1);
    for (const k of new Set([...keysOf(a, s.extra), ...keysOf(b, s.extra)])) {
      // 专项检测只对自己的创新有意义，另有一块，不混进指标涨跌。
      if (seen.has(plain(k)) || k === 'epoch' || k.startsWith('probe/')) continue;
      const x = valueAt(a, k, sa), y = valueAt(b, k, sb);
      if (!Number.isFinite(x) && !Number.isFinite(y)) continue;
      seen.add(plain(k)); rows.push({ k, x, y, ...(gradeOf(k, x, y, n) || { d: null, rel: null, lv: null, times: null }) });
    }
    const wait = runs.some(r => !data.get(r.run_id)?.curves && !data.get(r.run_id)?.failed);
    s.rows = rows; s.names = [a.label, b.label, sa == null ? '' : when(a, sa), sb == null ? '' : when(b, sb)];
    return { a, b, main, sa, sb, rows, wait, test: rows.filter(r => !isTrain(r.k)), told: rows.filter(r => !isTrain(r.k) && !minor(r.k)), focus: rows.find(r => r.k === s.focus) || rows.find(r => r.k === main) || rows[0] };
  }
  function defaults(s, all) {
    const rows = [...all.values()].filter(r => !r.side);
    if (!all.has(s.a?.key) || s.a.auto) s.a = { key: rows[0].key, at: 'best', auto: true };
    if (!all.has(s.b?.key) || s.b.auto) { const mine = all.get(s.a.key), up = startRun(mine) || rows.find(r => r.key !== s.a.key) || rows[0]; s.b = { key: up.key, at: 'best', auto: true } }
  }

  // 滑块（0025 §6.1）：拖动时只换 data-lab-live 里的内容，滑块自己留在原处，手不会脱开。
  const nearest = (steps, n) => steps.reduce((x, y) => Math.abs(y - n) < Math.abs(x - n) ? y : x, steps[0]);
  const live = (name, html) => `<div data-lab-live="${name}">${html}</div>`;
  function slider(name, src, steps, at, marks, buttons, about) {
    if (steps.length < 2) return '';
    const i = steps.indexOf(nearest(steps, Array.isArray(at) ? at.at(-1) : at ?? steps.at(-1))), left = n => `calc(9px + (100% - 18px) * ${(steps.indexOf(nearest(steps, n)) / (steps.length - 1)).toFixed(4)})`;
    return `<div class="labslide"><span class="labtrack">${marks.map(([n, colour, text]) => `<i style="left:${left(n)};--c:${colour}" title="${esc(text)}"></i>`).join('')}<input type="range" min="0" max="${steps.length - 1}" step="1" value="${i}" data-lab-slide="${name}" data-steps="${steps.join()}" aria-label="${esc(about)}" aria-valuetext="${esc(when(src, steps[i]))}"></span>${live('go-' + name, buttons)}</div>`;
  }
  const top1 = (src, main, steps) => best(line(src, main).filter(p => !steps || steps.includes(p[0])), main)?.[0];
  const goButton = (name, n, text, on) => `<button type="button" class="btn sm2" data-lab-go="${name}" data-n="${n}" aria-pressed="${on}">${text}</button>`;
  function slid(s, name, src, c) {
    if (src.kind !== 'run') return '';
    const steps = line(src, c.main).map(p => p[0]), now = name === 'a' ? c.sa : c.sb, peak = top1(src, c.main), last = steps.at(-1);
    return slider(name, src, steps, now, peak == null ? [] : [[peak, `var(--s${name === 'a' ? 1 : 2})`, '最佳 ' + when(src, peak)]], `<b class="num">${esc(when(src, now))}</b>${goButton(name, peak, '最佳', now === peak)}${goButton(name, last, '最新', now === last)}`, name.toUpperCase() + ' 看哪一轮');
  }
  // 两边默认各滑各的；勾上「一起滑」，另一边跟到最近的一轮。选择记在这台浏览器里。
  let tied = false;
  try { tied = localStorage.getItem('mantle.lab.tied') === '1' } catch { /* Private mode. */ }
  const tie = () => `<label class="labloose small muted"><input type="checkbox" data-lab-tie ${tied ? 'checked' : ''}> 两边一起滑</label>`;
  function goTo(s, name, n) {
    const all = sources(), other = name === 'a' ? 'b' : 'a', src = all.get(s[other]?.key), page = s.mode === 'page', put = (k, v) => { if (page) (s.ep ??= {})[k] = v; else { s[k].at = String(v); s[k].auto = false; s.a.set = true } };
    // 另一边还停在「同轮平均」时没有自己的轮次，先停在它自己的最佳，之后各走各的。
    if (src?.kind === 'run' && (tied || (page ? s.ep?.[other] == null : s[other].at === 'shared'))) { const main = primary([all.get(s.a.key), all.get(s.b.key)].filter(x => x.kind === 'run')), steps = line(src, main).map(p => p[0]); if (steps.length) put(other, tied ? nearest(steps, n) : stepOf(src, 'best', main)) }
    put(name, n);
  }

  // 能拿来比的：后台任务不是实验，不列；已经选中的照留。
  const listed4 = (all, on) => [...all.values()].filter(r => !r.side || on.has(r.key));
  const scoreOf = r => { const g = r.kind === 'run' && totals.get(r.variant_id); return g && g.a.key === r.key ? g : null };
  const scoreText = g => `累计 ${g.parts ? points4(g.score) + ' 分' : gap(g.lead)}`;
  const points4 = n => (n > 0 ? '+' : '') + n;
  // 下拉框：代号、说的是什么、综合分，按分数从高到低。
  function choices(all, now, label) {
    const option = (r, more) => `<option value="${esc(r.key)}" ${r.key === now ? 'selected' : ''}>${esc([label(r), r.kind === 'run' ? [...r.title || ''].slice(0, 26).join('') + ([...r.title || ''].length > 26 ? '…' : '') : '', more].filter(Boolean).join('  ·  '))}</option>`;
    const list = listed4(all, new Set([now])), runs = list.filter(r => r.kind === 'run'), rated = runs.filter(scoreOf).sort((a, b) => worth(scoreOf(b)) - worth(scoreOf(a))), rest = runs.filter(r => !scoreOf(r));
    const base = rest.filter(r => r.variant_id === control), other = rest.filter(r => r.variant_id !== control), box = (title, rows, f) => rows.length ? `<optgroup label="${title}">${rows.map(r => option(r, f?.(r))).join('')}</optgroup>` : '';
    return box('基线', list.filter(r => r.kind === 'baseline')) + box('对照', base) + box('实验，累计分从高到低', rated, r => scoreText(scoreOf(r))) + box('还没有综合分', other);
  }
  function side(s, name, all, c) {
    const now = s[name], src = all.get(now.key), run = src.kind === 'run', main = c.main, steps = run ? line(src, main).map(p => p[0]).reverse() : [], both = shared(all.get(s.a.key), all.get(s.b.key), main);
    const label = r => r.key === s.a.key && name === 'b' ? `${r.label}（自己）` : r.run_id && name === 'b' && startRun(c.a)?.run_id === r.run_id ? `${r.label}（起点）` : r.label;
    const pick = choices(all, now.key, label);
    const opt = (v, t) => `<option value="${v}" ${String(v) === now.at ? 'selected' : ''}>${t}</option>`;
    const at = run ? `<select class="field" data-lab-at="${name}" aria-label="${name.toUpperCase()} 看哪一轮">${both ? opt('shared', `${all.get(s.a.key).kind === all.get(s.b.key).kind ? '同轮' : '后段'}平均（${when(src, both)}）`) : ''}${opt('best', `最佳（${when(src, stepOf(src, 'best', main))}）`)}${opt('last', `最新（${when(src, stepOf(src, 'last', main))}）`)}${steps.length > 1 ? opt('mean', `最近几次平均（${when(src, stepOf(src, 'mean', main))}）`) : ''}${name === 'b' && c.a.kind === 'run' ? opt('same', '和 A 同一轮') : ''}${steps.map(n => opt(n, `${when(src, n)} · ${fine(valueAt(src, main, n))}`)).join('')}</select>` : `<span class="small muted">${src?.step != null ? '第 ' + src.step + ' 轮' : '登记值'}</span>`;
    return `<div class="labside" style="--c:var(--s${name === 'a' ? 1 : 2})"><b>${name.toUpperCase()}</b><select class="field" data-lab-of="${name}" aria-label="${name.toUpperCase()} 是哪一个">${pick}</select>${live('at-' + name, at)}<small class="labwho">${run ? esc(src.title || '') : esc(src.about || '')}${run ? gain4(src) : ''}</small>${slid(s, name, src, c)}</div>`;
  }

  // 一句话结论和一条分级条：各级有几项，点一级只看这一级。
  function verdict(s, c) {
    const every = c.test.filter(r => r.lv !== null), rated = every.filter(r => !minor(r.k)), up = rated.filter(r => r.lv > 0).length, down = rated.filter(r => r.lv < 0).length, main = c.rows.find(r => r.k === c.main);
    if (!every.length) return '<p class="small muted">两边没有相同的指标，换一个对比对象。</p>';
    const tone = up + down < rated.length * .25 ? ['基本持平', ''] : (up + down) * 2 < rated.length ? up > down * 1.5 ? ['多数持平，变好的更多', 'good'] : down > up * 1.5 ? ['多数持平，变差的更多', 'bad'] : ['多数持平，有好有差', ''] : up > down * 1.5 ? ['多数变好', 'good'] : down > up * 1.5 ? ['多数变差', 'bad'] : ['有好有差', ''];
    const bars = [-4, -3, -2, -1, 0, 1, 2, 3, 4].map(n => [n, rated.filter(r => r.lv === n).length]).filter(x => x[1]);
    return `<div class="labsum"><div class="labsay"><b class="${tone[1]}">${tone[0]}</b><span>${up} 项变好、${down} 项变差、${rated.length - up - down} 项持平${every.length > rated.length ? `<small class="muted">，次要的 ${every.length - rated.length} 项没有算进来</small>` : ''}</span>${main?.lv !== null && main ? `<span class="labkey">主指标 ${esc(nice(main.k))} <b class="num">${fine(main.x)}</b> ${step(main)}</span>` : ''}</div>
      <div class="labladder" role="group" aria-label="各级有几项">${bars.map(([n, m]) => `<button type="button" class="${lvClass(n)}" style="flex-grow:${m}" data-lab-lv="${n}" aria-pressed="${s.lv === n}" title="${lvName(n)}：${m} 项${n ? `（是平时波动的 ${['', '1–2', '2–3', '3–5', '5 以上'][Math.abs(n)]} 倍）` : '（在平时波动以内）'}"><b>${m}</b><small>${lvName(n)}</small></button>`).join('')}</div><small class="muted">颜色按每个指标自己的波动分级：变化是它平时两次验证之差的几倍。单轮的数有起伏，想更稳可以选「最近几次平均」。</small></div>`;
  }
  const cellOf = (s, c, r) => `<button type="button" class="lvb ${r.lv === null ? 'none' : lvClass(r.lv)}${r.k === c.focus?.k ? ' sel' : ''}" data-lab-focus="${esc(r.k)}" title="${esc(nice(r.k))}：${fine(r.y)} → ${fine(r.x)}${r.lv === null ? '' : `，${lvName(r.lv)} ${pct(r)}。${why(r)}`}"><small>${esc(/@\d+/.exec(nice(r.k))?.[0] || '')}</small><b class="num">${r.lv === null ? fine(r.x ?? r.y) : arrow(r.lv ? r.d : 0) + gap(r)}</b></button>`;
  // 次要的收起来，只写几升几降。
  function folded(rows, body) {
    if (!rows.length) return '';
    const up = rows.filter(r => r.lv > 0).length, down = rows.filter(r => r.lv < 0).length;
    return `<details class="labminor"><summary>次要指标 ${rows.length} 项${up ? `，${up} 好` : ''}${down ? `，${down} 差` : ''}<small class="muted">不计入几好几差</small></summary>${body(rows)}</details>`;
  }
  // 涨跌图：先看动得最多的几项，再看每一组。
  function map(s, c) {
    const shown = c.test.filter(r => matches(s, r.k) && (s.lv == null || r.lv === s.lv)), most = widest(c.test), rank = (way, n) => shown.filter(r => way * r.lv > 0 && !minor(r.k)).sort((p, q) => q.force - p.force).slice(0, n);
    const bar = r => `<button type="button" class="labmove${r.k === c.focus?.k ? ' sel' : ''}" data-lab-focus="${esc(r.k)}" title="${fine(r.y)} → ${fine(r.x)}，${pct(r)}。${why(r)}"><span>${esc(nice(r.k))}</span><b class="num">${arrow(r.d)}${gap(r)}</b><small class="num">${force(r)}</small><span class="tr"><i class="${lvClass(r.lv)}" style="width:${Math.max(3, Math.min(100, r.force / most * 100))}%"></i></span></button>`;
    const list = (title, rows) => `<div><h5>${title}</h5>${rows.map(bar).join('') || '<p class="small muted">没有</p>'}</div>`;
    const by = new Map(shown.map(r => [r.k, r])), less = [...by.keys()].filter(k => k !== c.main && minor(k)), kinds = tree([...by.keys()].filter(k => !less.includes(k)), c.main), all = c.test.length;
    const tally = rows => { const up = rows.filter(r => r.lv > 0).length, down = rows.filter(r => r.lv < 0).length; return `<small>${rows.length} 项${up ? ` <b class="up">${up} 好</b>` : ''}${down ? ` <b class="down">${down} 差</b>` : ''}</small>` };
    const block = ([at, fs]) => `<section><h5>${esc(at)}${tally(fs.flatMap(f => f[1]).map(k => by.get(k)))}</h5>${fs.map(([name, ks]) => `<div><span title="${esc(name)}">${esc(name.replace('@K', ''))}${ks.includes(c.main) ? '<em>主指标</em>' : ks.some(k => levelOf(k) === 'key') ? '<em>重点</em>' : ''}</span><div>${ks.map(k => cellOf(s, c, by.get(k))).join('')}</div></div>`).join('')}</section>`;
    return `<div class="labmoves">${list('变好最多', rank(1, 5))}${list('变差最多', rank(-1, 5))}</div>
      <p class="labcount small muted">${shown.length === all ? `全部 ${all} 项指标，同类放在一起` : `符合的 ${shown.length} 项，共 ${all} 项`}</p>
      <div class="labmap">${kinds.map(block).join('') || (less.length ? '' : '<p class="small muted">这一级没有指标</p>')}</div>${folded(less.map(k => by.get(k)), rows => `<div class="labmap">${tree(rows.map(r => r.k), '').map(block).join('')}</div>`)}`;
  }
  function detail(s, c) {
    const shown = c.rows.filter(r => matches(s, r.k) && (s.lv == null || r.lv === s.lv));
    const row = r => `<tr data-lab-focus="${esc(r.k)}" class="${r.k === c.focus?.k ? 'sel' : ''}" tabindex="0"><th title="${esc(r.k)}">${esc(nice(r.k))}</th><td class="num r">${fine(r.x)}</td><td class="num r">${fine(r.y)}</td><td class="r">${step(r.lv === null ? null : r)}</td><td class="num r muted">${r.lv === null ? '' : pct(r)}</td><td class="num r muted">${r.unit ? '±' + fine(Number(r.unit.toPrecision(2))) : '—'}</td><td class="num r">${force(r)}</td></tr>`;
    const list = s.by === 'gap' ? [['按倍数从大到小', [...shown].sort((p, q) => (q.force ?? -1) - (p.force ?? -1))]] : groups(shown.map(r => r.k), c.main).map(([n, ks]) => [n, ks.map(k => shown.find(r => r.k === k))]);
    return `<div class="labtable scroll"><table class="ptab"><thead><tr><th>指标</th><th class="r">A<small>${esc(s.names[2])}</small></th><th class="r">B<small>${esc(s.names[3])}</small></th><th class="r">变化</th><th class="r">幅度</th><th class="r" title="这个指标相邻两次验证平时差多少">平时波动</th><th class="r" title="变化是平时波动的几倍，颜色按它分级">倍数</th></tr></thead>${list.map(([n, rs]) => `<tbody><tr class="labhead"><th colspan="7">${esc(n)}</th></tr>${rs.map(row).join('')}</tbody>`).join('') || '<tbody><tr><td colspan="7" class="muted">没有符合的指标</td></tr></tbody>'}</table></div>`;
  }
  // 两边在一张图上：蓝是这次（A），橙是对比（B），圆点是选中的那一轮。同一次运行只画一条线、两个点。
  const pairLines = (c, k) => c.a.key === c.b.key ? [{ label: c.a.label, colour: 'var(--s1)', points: line(c.a, k), mark: c.sa, mark2: c.sb }] :
    [[c.a, 1, c.sa], [c.b, 2, c.sb]].map(([r, n, mark]) => ({ label: r.label, colour: `var(--s${n})`, ...(r.kind === 'run' ? { points: line(r, k), mark } : { points: [], level: valueAt(r, k) }) })).filter(x => x.points.length || Number.isFinite(x.level));
  const pairLegend = c => charts.legend(c.a.key === c.b.key ? [] : [{ label: c.a.label, colour: 'var(--s1)' }, { label: c.b.label, colour: 'var(--s2)', ...(c.b.kind === 'run' ? {} : { level: 0 }) }]);
  function close(s, c, px) {
    const r = c.focus;
    return !r ? '' : `<figure class="labfocus" data-fig="${esc(nice(r.k))}"><figcaption><b title="${esc(r.k)}">${esc(nice(r.k))}</b>${step(r.lv === null ? null : r)}</figcaption><p class="labft"><span>A <b class="num">${fine(r.x)}</b> <small>${esc(s.names[2])}</small></span><span>B <b class="num">${fine(r.y)}</b> <small>${esc(s.names[3])}</small></span>${r.lv === null ? '' : `<span>幅度 <b class="num">${pct(r)}</b></span><span>${esc(why(r))}</span>`}</p>${pairLegend(c)}${charts.plot(pairLines(c, r.k), { x: '步数', px, tall: 220, late: !s.early, name: nice(r.k) })}</figure>`;
  }
  function curves(s, c) {
    const wide = Math.max(1, Math.min(4, Math.floor((s.room + 14) / 262))), px = (s.room - 14 * (wide - 1)) / wide - 26, by = new Map(c.rows.map(r => [r.k, r]));
    return pairLegend(c) + groups(c.rows.filter(r => matches(s, r.k) && (s.lv == null || r.lv === s.lv)).map(r => r.k), c.main).map(([name, ks]) => `<section class="labgrp"><h4>${esc(name)}<small class="muted">${ks.length} 项</small></h4><div class="labgrid" style="--n:${wide}">${ks.map(k => `<figure data-fig="${esc(nice(k))}" title="${esc(k)}"><figcaption><b>${esc(nice(k))}</b>${step(by.get(k).lv === null ? null : by.get(k))}</figcaption>${charts.plot(pairLines(c, k), { x: '步数', px, tall: 160, late: !s.early, name: nice(k) })}</figure>`).join('')}</div></section>`).join('');
  }
  const VIEWS = [['map', '涨跌图', 'grid'], ['lines', '曲线', 'chart'], ['table', '明细表', 'table']];
  function views(s, c) {
    const view = s.view || 'map', room = s.room > 860 ? s.room * .38 - 30 : s.room - 26;
    const body = view === 'lines' ? curves(s, c) : `<div class="labduel">${view === 'map' ? `<div class="labmapbox">${map(s, c)}</div>` : detail(s, c)}${close(s, c, room)}</div>`;
    return `<div class="labbar labviews"><div class="seg2" role="group" aria-label="怎么看">${VIEWS.map(([k, l]) => `<button type="button" aria-pressed="${view === k}" data-lab-view="${k}">${l}</button>`).join('')}</div><span class="bdgap"></span><input class="field" type="search" data-lab-q placeholder="筛选指标" aria-label="筛选指标" value="${esc(s.q)}">${groupPick(s)}<button type="button" class="btn sm2" data-lab-own aria-pressed="${!!s.own}" title="只看自选的指标；没选过就是重点指标">只看自选</button><button type="button" class="btn sm2" data-lab-pick>选指标</button>${tables().length ? `<button type="button" class="btn sm2" data-lab-extra aria-pressed="${!!s.extra}" title="实验自己记的、不是通用口径的指标">自定义指标</button>` : ''}${view === 'table' ? `<button type="button" class="btn sm2" data-lab-by="${s.by === 'gap' ? 'set' : 'gap'}">${s.by === 'gap' ? '按组排' : '按倍数排'}</button><button type="button" class="btn sm2" data-lab-copy>${ic('copy', 14)}复制</button>` : `<button type="button" class="btn sm2" data-lab-early aria-pressed="${!!s.early}" title="前四分之一轮次变化很大，会把后段压平">${s.early ? '放大后段' : '从头看'}</button>`}<button type="button" class="btn sm2" data-lab-png ${c.rows.length ? '' : 'disabled'}>${ic('download', 14)}导出图片</button></div>${s.lv == null ? '' : `<p class="small muted">只看「${lvName(s.lv)}」的指标 <button type="button" class="link" data-lab-lv="${s.lv}">看全部</button></p>`}${body}`;
  }
  const bar = (s, all, c) => { const apart = c.a.key !== c.b.key && c.a.kind === c.b.kind && c.sa != null && c.sb != null && String(c.sa) !== String(c.sb); return `<div class="labvs">${side(s, 'a', all, c)}<button type="button" class="iconbtn" data-lab-swap aria-label="交换 A 和 B" title="交换">⇄</button>${side(s, 'b', all, c)}</div>${c.a.kind === 'run' && c.b.kind === 'run' && c.a.key !== c.b.key ? tie() : ''}${live('apart', apart ? `<p class="labapart small muted">两边不是同一轮（${esc(when(c.a, c.sa))}，${esc(when(c.b, c.sb))}）<button type="button" class="link" data-lab-same>改看同一轮</button></p>` : '')}` };
  function duel(s, all) {
    if (!all.size) return empty(s);
    defaults(s, all);
    const c = versus(s, all);
    return bar(s, all, c) + (c.wait ? uiState('loading', '正在读取两边的指标…', { lines: 4 }) : live('body', verdict(s, c) + views(s, c)));
  }

  // 图片：把屏幕上的图按主题色写成一张 SVG，再画成 PNG。
  const solid = text => text.replace(/var\((--[\w-]+)\)/g, (_, n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim() || '#888');
  const words = (x, y, t, more = '') => `<text x="${x}" y="${y}" ${more}>${esc(t)}</text>`;
  function sheet(s, host) {
    const ink = 'var(--fg)', quiet = 'var(--muted)', pad = 28;
    let body = '', W, y = 34;
    if (s.mode !== 'all' && s.view !== 'lines') {
      W = 900; const [an, bn, as, bs] = s.names, rows = [...s.rows].filter(r => !isTrain(r.k)).sort((p, q) => (q.lv ?? -9) - (p.lv ?? -9) || (q.lv < 0 ? -1 : 1) * ((q.force ?? 0) - (p.force ?? 0))), most = widest(s.rows), fill = n => `color-mix(in srgb,var(--${n > 0 ? 'ok' : 'rose'}) ${[0, 28, 50, 74, 100][Math.abs(n)]}%,var(--surface))`;
      body += words(pad, y, `${an}  ${as}`, `font-size="15" font-weight="600" fill="${ink}"`) + words(pad, y += 22, `对比 ${bn}  ${bs}`, `font-size="13" fill="${quiet}"`);
      y += 28; let x = pad; for (const n of [-4, -3, -2, -1, 0, 1, 2, 3, 4]) { const m = rows.filter(r => r.lv === n).length; body += `<rect x="${x}" y="${y - 11}" width="12" height="12" rx="3" fill="${n ? fill(n) : 'var(--line)'}"/>` + words(x + 17, y, `${lvName(n)} ${m}`, `font-size="12" fill="${quiet}"`); x += 90 }
      y += 28;
      for (const [x, t] of [[pad, '指标'], [430, '这次'], [510, '对比'], [640, ''], [800, '变化'], [872, '倍数']]) body += words(x, y, t, `font-size="12" fill="${quiet}" text-anchor="${x === pad ? 'start' : 'end'}"`);
      for (const r of rows) { y += 24; const w = !r.rel ? 0 : Math.max(1.5, Math.min(80, r.force / most * 80)); body += `<path d="M${pad} ${y + 7}H${W - pad}" stroke="var(--line2)"/><path d="M640 ${y - 11}v16" stroke="var(--line)"/>` + words(pad, y, nice(r.k), `font-size="13" fill="${ink}"`) + words(430, y, fine(r.x), `font-size="13" text-anchor="end" fill="${ink}"`) + words(510, y, fine(r.y), `font-size="13" text-anchor="end" fill="${ink}"`) + (w ? `<rect x="${r.d > 0 ? 640 : 640 - w}" y="${y - 9}" width="${w}" height="11" rx="3" fill="${r.lv ? fill(r.lv) : 'var(--line)'}"/>` : '') + words(800, y, r.d === null ? '—' : gap(r), `font-size="13" text-anchor="end" fill="${ink}"`) + words(872, y, force(r), `font-size="12" text-anchor="end" fill="${quiet}"`) }
      y += 10;
    } else {
      // 小图墙没有坐标，导出时换成带坐标的大图。
      const from = s.mode === 'all' && !s.big ? Object.assign(document.createElement('div'), { innerHTML: wall({ ...s, big: true, room: 1200 }, sources()) }) : host;
      const figs = [...from.querySelectorAll('[data-fig]')].map(f => [f.dataset.fig, f.querySelector('svg[data-plot]')]).filter(f => f[1]), n = Math.min(4, Math.max(1, Math.ceil(Math.sqrt(figs.length / 1.5)))), all = sources();
      const [, , w, h] = (figs[0]?.[1].getAttribute('viewBox') || '0 0 300 168').split(' ').map(Number); W = pad * 2 + n * w + (n - 1) * 20;
      let x = pad; for (const k of s.mode === 'all' ? s.on : [...new Set([s.a.key, s.b.key])]) { const t = all.get(k).label; if (x + t.length * 9 > W - pad) { x = pad; y += 22 } body += `<path d="M${x} ${y - 5}h16" stroke="${s.mode === 'all' ? colour(k) : `var(--s${k === s.a.key ? 1 : 2})`}" stroke-width="3"/>` + words(x + 22, y, t, `font-size="13" fill="${ink}"`); x += 40 + [...t].reduce((n, c) => n + (c > '⺀' ? 13 : 7.6), 0) }
      y += 18;
      figs.forEach(([name, svg], i) => { const cx = pad + (i % n) * (w + 20), cy = y + Math.floor(i / n) * (h + 34), copy = svg.cloneNode(true); copy.querySelector('.hv')?.remove(); body += `<g transform="translate(${cx} ${cy})">${words(0, 16, name, `font-size="13" font-weight="600" fill="${ink}"`)}<g transform="translate(0 24)" class="p">${new XMLSerializer().serializeToString(copy).replace(/^<svg[^>]*>|<\/svg>$/g, '')}</g></g>` });
      y += Math.ceil(figs.length / n) * (h + 34);
    }
    const H = Math.round(y + 24);
    return [solid(`<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" font-family="system-ui,-apple-system,'PingFang SC','Microsoft YaHei',sans-serif"><style>.p text{fill:var(--muted);font-size:11px}.p .g{stroke:var(--line2)}.p polyline{stroke-width:2;fill:none}.p .ref{stroke-width:1.5;stroke-dasharray:5 4;fill:none}</style><rect width="100%" height="100%" fill="var(--surface)"/>${body}</svg>`), W, H];
  }
  async function savePicture(svg, W, H, name) {
    const img = new Image(), k = Math.min(3, 16000 / Math.max(W, H));
    await new Promise((ok, no) => { img.onload = ok; img.onerror = no; img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg) });
    const c = Object.assign(document.createElement('canvas'), { width: Math.round(W * k), height: Math.round(H * k) });
    c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
    Object.assign(document.createElement('a'), { href: c.toDataURL('image/png'), download: name }).click();
  }
  async function png(s, host) {
    try {
      const [svg, W, H] = sheet(s, host);
      await savePicture(svg, W, H, (s.mode === 'all' ? '全部指标' : s.view === 'lines' ? '两边曲线' : '涨跌对比') + '.png');
      toast('图片已导出');
    } catch { toast('图片没有导出成功，请重试') }
  }
  const sheetText = s => [['指标', 'A ' + s.names[0], 'B ' + s.names[1], 'A-B', '相对', '平时波动', '倍数'].join('\t'), ...s.rows.map(r => [r.k, r.x ?? '', r.y ?? '', r.d ?? '', r.rel === null ? '' : (r.rel * 100).toFixed(2) + '%', r.unit ?? '', r.times?.toFixed(2) ?? ''].join('\t'))].join('\n');

  const needs = s => s.mode === 'sum' ? [] : s.mode === 'all' ? [...s.on || []] : [s.a?.key, s.b?.key];
  // 拖动中：算出新的一页，只把要变的几块换进来。
  let sliding = 0;
  function slide(host, s) {
    cancelAnimationFrame(sliding);
    sliding = requestAnimationFrame(() => {
      const all = sources(), next = document.createElement('div'), inner = s.mode === 'page' ? sheetOf(s, all) : duel(s, all);
      next.innerHTML = inner;
      const now = host.querySelectorAll('[data-lab-live]'), then = new Map([...next.querySelectorAll('[data-lab-live]')].map(e => [e.dataset.labLive, e]));
      if (now.length !== then.size) return draw(host, s);
      for (const e of now) if (e.innerHTML !== then.get(e.dataset.labLive)?.innerHTML) e.replaceChildren(...then.get(e.dataset.labLive).childNodes);
      for (const e of next.querySelectorAll('[data-lab-slide]')) { const mine = host.querySelector(`[data-lab-slide="${e.dataset.labSlide}"]`); if (mine) { if (mine !== document.activeElement) mine.value = e.getAttribute('value'); mine.setAttribute('aria-valuetext', e.getAttribute('aria-valuetext')) } }
      s.html = inner;
    });
  }
  function draw(host, s) {
    const all = sources(), load = () => { for (const k of needs(s)) { const r = all.get(k); if (r?.kind === 'run') void read(r.run_id) } };
    load();
    const before = needs(s).join(), inner = s.mode === 'page' ? sheetOf(s, all) : empty(s) || s.mode === 'sum' && standings(s, all) || (s.mode === 'pair' ? duel(s, all) : wall(s, all));
    // 首次选中之后才知道要读哪些。
    if (needs(s).join() !== before) load();
    if (s.html === inner) return;
    const focus = host.contains(document.activeElement) && document.activeElement, q = focus?.matches?.('[data-lab-q]') && focus.selectionStart, table = host.querySelector('.labtable')?.scrollTop;
    const again = focus && Object.entries(focus.dataset).filter(([k]) => k.startsWith('lab')).map(([k, v]) => `[data-${k.replace(/[A-Z]/g, c => '-' + c.toLowerCase())}="${CSS.escape(v)}"]`).join('');
    const opened = new Set([...host.querySelectorAll('details[open]')].map(d => d.dataset.rpFold || d.className));
    host.innerHTML = s.html = inner;
    for (const d of host.querySelectorAll('details')) { if (d.dataset.rpFold) d.ontoggle = () => fold(d, s.at); d.open = opened.has(d.dataset.rpFold || d.className) }
    const back = Number.isInteger(q) ? host.querySelector('[data-lab-q]') : again ? host.querySelector(again) : null;
    back?.focus({ preventScroll: true }); if (back && Number.isInteger(q)) back.setSelectionRange(q, q);
    if (table) host.querySelector('.labtable')?.scrollTo(0, table);
  }
  let queued = false;
  function paint() {
    if (queued) return;
    queued = true;
    queueMicrotask(() => { queued = false; if (document.querySelector('[data-lab-gain],.rankwin,.lab,[data-lab-host=sum],[data-lab-beat],[data-lab-score]')) weigh(sources()); for (const again of rankings) again(); for (const [host, s] of hosts) if (host.isConnected) draw(host, s); else hosts.delete(host); for (const el of document.querySelectorAll('[data-run-page]')) page(el); glance() });
  }
  const size = new ResizeObserver(rows => { for (const r of rows) { const s = hosts.get(r.target); if (s && r.contentRect.width && Math.abs(r.contentRect.width - s.room) > 20) { s.room = r.contentRect.width; draw(r.target, s) } } });
  function bind(host, s) {
    s.room = host.clientWidth || 760; hosts.set(host, s); size.observe(host); draw(host, s);
    host.addEventListener('input', e => { if (e.target.matches('[data-lab-q]')) { s.q = e.target.value; draw(host, s) } else if (e.target.matches('[data-lab-slide]')) { s.lv = null; goTo(s, e.target.dataset.labSlide, Number(e.target.dataset.steps.split(',')[e.target.value])); slide(host, s) } });
    host.addEventListener('change', e => {
      const d = e.target.dataset;
      if ('labMain' in d) return void setMain(e.target.value);
      if (d.labTick) { e.target.checked ? s.ticks.add(d.labTick) : s.ticks.delete(d.labTick); return draw(host, s) }
      if ('labGroup' in d) { s.group = e.target.value; return draw(host, s) }
      if ('labIdea' in d) { s.idea = e.target.value; return draw(host, s) }
      if ('labTie' in d) { tied = e.target.checked; try { localStorage.setItem('mantle.lab.tied', tied ? '1' : '0') } catch { /* Private mode. */ } if (tied) { const n = versus(s, sources()).sa; if (Number.isFinite(n)) goTo(s, 'a', n) } for (const [el, x] of hosts) { x.html = null; draw(el, x) } return }
      if (d.labOf) s[d.labOf] = { key: e.target.value, at: 'best' }; else if (d.labAt) { const at = e.target.value; if (at === 'shared') s.a.at = s.b.at = at; else { for (const x of [s.a, s.b]) if (x.at === 'shared') x.at = 'best'; s[d.labAt].at = at } } else return;
      if (d.labOf === 'b' && s.b.key === s.a.key && s.a.at === 'best') s.a.at = 'last';
      for (const side of [s.a, s.b]) if (side) side.auto = false;
      s.a.set = true; s.lv = null;
      draw(host, s);
    });
    const act = e => {
      const b = e.target.closest('button,[data-lab-focus]'), d = b?.dataset;
      if (!d) return;
      if (d.labOnly) s.only = d.labOnly;
      else if (d.labSort) s.sort = d.labSort;
      else if ('labMore' in d) s.more = true;
      else if (d.labActs) { const at = b.getBoundingClientRect(); return void acts(d.labActs, at.right - 200, at.bottom + 4, b) }
      else if (d.labRun) { s.picked = true; s.on.has(d.labRun) ? s.on.size > 1 && s.on.delete(d.labRun) : s.on.size < 8 ? s.on.add(d.labRun) : toast('最多同时画 8 条') }
      else if ('labOwn' in d) s.own = !s.own;
      else if ('labExtra' in d) s.extra = !s.extra;
      else if ('labBig' in d) s.big = !s.big;
      else if ('labEarly' in d) s.early = !s.early;
      else if ('labSwap' in d) { [s.a, s.b] = [s.b, s.a]; s.a.auto = s.b.auto = false }
      else if (d.labGo) { s.lv = null; if (d.labGo !== 'ep') goTo(s, d.labGo, Number(d.n)); else if (d.n === 'shared') s.ep = null; else { const [a, b] = d.n.split(',').map(Number); s.ep = { a, b } } }
      else if (d.labView) s.view = d.labView;
      else if (d.labLv) s.lv = s.lv === +d.labLv ? null : +d.labLv;
      else if (d.rpRun) { s.run = d.rpRun; s.b = null; s.ep = null }
      else if (d.labBy) s.by = d.labBy;
      else if (d.labFocus) { s.focus = d.labFocus; if (s.mode === 'all' && s.room < 940) queueMicrotask(() => host.querySelector('.labbig')?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })); if (s.mode === 'page') queueMicrotask(() => host.querySelector('[data-rp-curve]')?.nextElementSibling?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })) }
      else if ('labSame' in d) { const all = sources(), a = all.get(s.a.key), b = all.get(s.b.key), main = primary([a, b].filter(x => x.kind === 'run')), have = new Set(line(b, main).map(p => p[0])), both = line(a, main).map(p => p[0]).filter(n => have.has(n)); if (!both.length) return toast('两边没有共同的轮次'); s.a.at = s.b.at = String(both.at(-1)); s.a.set = true; s.a.auto = s.b.auto = false }
      else if ('labPng' in d) return void png(s, host);
      else if ('labCopy' in d) return void navigator.clipboard.writeText(sheetText(s)).then(() => toast('已复制表格'), () => toast('浏览器不允许复制'));
      else return;
      draw(host, s);
    };
    host.addEventListener('click', act);
    host.addEventListener('keydown', e => { if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('[data-lab-focus]')) { e.preventDefault(); act(e) } });
  }

  // 看板面板里的两页：同一项目切走再回来还是原来的选择。
  const kept = new Map();
  function fill(host, mode, scope) {
    const key = scope + mode;
    if (!kept.has(key)) kept.set(key, { mode, q: '', big: false });
    const s = kept.get(key); s.html = '';
    bind(host, s); void loadAll(); void loadSpec();
  }

  // 自己的窗口：从基线、实验档案和队列打开。
  function open({ mode = 'all', a, b, on, title, at = 'best' } = {}) {
    if (mode === 'rank') return rank();
    const id = 'lab' + ++serial, box = Object.assign(document.createElement('section'), { className: 'bdwin labwin', id, tabIndex: -1 });
    const [atA, atB = atA] = String(at).split(',');
    const s = { mode, q: '', big: false, a: a && { key: a, at: atA }, b: b && { key: b, at: atB }, on: on && new Set(on), picked: !!on };
    const head = () => `${ic('chart', 16)}<b>${esc(title || (s.mode === 'pair' ? '两两对比' : '全部指标'))}</b><div class="seg2">${[['all', '全部指标'], ['pair', '两两对比']].map(([k, l]) => `<button type="button" aria-pressed="${s.mode === k}" data-lab-mode="${k}">${l}</button>`).join('')}</div><span class="bdgap"></span><button type="button" class="iconbtn" data-lab-close aria-label="关闭">${ic('x', 16)}</button>`;
    box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', title || '指标对比');
    box.innerHTML = `<header tabindex="0" title="按住拖动">${head()}</header><div class="labbody scroll"><div class="lab"></div></div>`;
    document.body.append(box); box.style.zIndex = ++top;
    const put = movable(box, 'header', () => {}), shift = (serial % 5) * 22;
    if (innerWidth > 760) put((innerWidth - box.offsetWidth) / 2 + shift, Math.max(16, (innerHeight - box.offsetHeight) / 2) + shift);
    const host = box.querySelector('.lab'), close = () => { hosts.delete(host); size.unobserve(host); box.remove() };
    bind(host, s); void loadAll(); void loadSpec(); box.focus({ preventScroll: true });
    box.addEventListener('pointerdown', () => { box.style.zIndex = ++top });
    box.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); close() } });
    box.querySelector('header').addEventListener('click', e => {
      if (e.target.closest('[data-lab-close]')) return close();
      const m = e.target.closest('[data-lab-mode]')?.dataset.labMode;
      if (m) { if (m === 'pair' && !s.a && s.on) { const [x, y] = [...s.on]; s.a = { key: x, at: 'best' }; if (y) s.b = { key: y, at: 'best' } } if (m === 'all' && !s.on && s.a) s.picked = true, s.on = new Set([s.a.key, s.b?.key].filter(Boolean)); s.mode = m; box.querySelector('header').innerHTML = head(); draw(host, s) }
    });
  }

  // 全屏时点开一条变体：它自己的窗口，原来的表留在下面。同一条再点一次是提到最前。
  const records = new Map();
  function record(id) {
    const v = ctx.variants()?.get(id), was = records.get(id);
    if (!v) return;
    if (was?.isConnected) { was.style.zIndex = ++top; return was.focus({ preventScroll: true }) }
    const box = Object.assign(document.createElement('section'), { className: 'bdwin labwin recwin', tabIndex: -1 }), from = ctx.variants().get(v.parent_id);
    const prose = (name, text, none) => `<dt>${name}</dt><dd>${text?.trim() ? `<div class="xmd" data-md>${esc(text)}</div>` : `<span class="muted">${none}</span>`}</dd>`;
    box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', '实验记录：' + v.slug);
    box.innerHTML = `<header tabindex="0" title="按住拖动">${ic('flask', 16)}${ctx.family(v.idea_id)}<b>${esc(v.slug)}</b><span class="rectitle" title="${esc(v.title)}">${esc(v.title)}</span><span class="bdgap"></span><button type="button" class="btn sm2" data-rec-full>到实验记录页</button><button type="button" class="iconbtn" data-rec-close aria-label="关闭">${ic('x', 16)}</button></header>
      <div class="labbody scroll"><dl class="xdl"><dt>起点</dt><dd>${from ? `<button type="button" class="lk" data-research-variant="${from.id}" title="${esc(from.title)}">${esc(from.slug)}</button>` : '<span class="muted">没有登记</span>'}</dd>${prose('改动', v.change_summary, '—')}${prose('结论', v.result_summary, '还没有结论')}</dl><div class="rp"></div></div>`;
    document.body.append(box); box.style.zIndex = ++top; records.set(id, box);
    const put = movable(box, 'header', () => {}), shift = (serial++ % 5) * 22, host = box.querySelector('.rp');
    if (innerWidth > 760) put((innerWidth - box.offsetWidth) / 2 + shift, Math.max(16, (innerHeight - box.offsetHeight) / 2) + shift);
    const close = () => { hosts.delete(host); size.unobserve(host); records.delete(id); box.remove() };
    bind(host, { mode: 'page', vid: id, q: '' }); void ctx.loadRuns(ctx.project(), id); void loadAll(); box.focus({ preventScroll: true });
    box.addEventListener('pointerdown', () => { box.style.zIndex = ++top });
    box.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); close() } });
    box.querySelector('header').addEventListener('click', e => {
      if (e.target.closest('[data-rec-close]')) close();
      else if (e.target.closest('[data-rec-full]')) { close(); ctx.S.fs = ctx.S.maxG = null; ctx.openVariant(id) }
    });
  }

  // 一次运行的完整档案。上面是现在怎样，中间是和谁比、涨跌多少，参数和代码单独一页。能自动得到的都自动填。
  const infos = new Map(), pages = new Map();
  let pageScope = '';
  const span = ms => { const m = Math.max(0, Math.round(ms / 60000)); return m >= 60 ? `${Math.floor(m / 60)} 小时 ${m % 60} 分` : `${m} 分钟` };
  const flat = (v, at = '', out = new Map()) => { if (v && typeof v === 'object' && !Array.isArray(v)) for (const [k, x] of Object.entries(v)) flat(x, at ? at + '.' + k : k, out); else if (at) out.set(at, typeof v === 'string' ? v : JSON.stringify(v)); return out };
  function settings(r) {
    const out = new Map();
    for (const [k, v] of labParams(r.snapshot?.command)) if (v.from !== 'env' || !/^(REG_|PYTHONPATH$)/.test(k)) out.set(k, v.value);
    for (const [k, v] of [...flat(r.snapshot?.config), ...flat(infos.get(r.run_id)?.config)]) out.set(k, v);
    return out;
  }
  function info(id) {
    const old = infos.get(id);
    if (old && (old.finished_at || Date.now() - old.read < 60000)) return old;
    infos.set(id, { ...old, read: Date.now() });
    API.get('/v1/experiments/' + id).then(x => { infos.set(id, { ...x, read: Date.now() }); paint() }, () => {});
    return old || {};
  }
  // 脚本自己写的文字和路径，点开才放进页面。
  function fold(d, r) {
    const box = d.dataset.rpFold && d.querySelector('div'), snap = r.snapshot || {};
    if (!box || !d.open) return void box?.replaceChildren();
    box.innerHTML = d.dataset.rpFold === 'cmd' ? `<pre class="rpcmd">${esc(snap.command)}</pre>` : d.dataset.rpFold === 'end' ? `<p class="rpwhy">${esc(r.end_note)}</p>` :
      `<ul class="rpck">${snap.checkpoints.slice(-20).reverse().map(c => `<li><code>${esc(c.path)}</code>${Number.isSafeInteger(c.step) ? ' ' + when(r, c.step) : ''}</li>`).join('')}</ul>`;
  }
  // 小走势线：只看形状，圆点是最佳。
  function spark(points, k, w = 84, h = 24) {
    if (points.length < 2) return '';
    const from = points.slice(Math.floor(points.length / 4)), xs = from.map(p => p[0]), ys = from.map(p => p[1]), lo = Math.min(...ys), hi = Math.max(...ys), x = v => 3 + (v - xs[0]) / (xs.at(-1) - xs[0] || 1) * (w - 6), y = v => h - 4 - (v - lo) / (hi - lo || 1) * (h - 8), top = best(from, k);
    return `<svg class="labspark" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" aria-hidden="true"><polyline points="${from.map(p => x(p[0]).toFixed(1) + ',' + y(p[1]).toFixed(1)).join(' ')}"/><circle cx="${x(top[0]).toFixed(1)}" cy="${y(top[1]).toFixed(1)}" r="2.6"/></svg>`;
  }
  function setup(r, up) {
    const snap = r.snapshot || {}, now = settings(r), was = up ? settings(up) : new Map(), names = [...new Set([...now.keys(), ...was.keys()])], changed = up ? names.filter(k => now.get(k) !== was.get(k)) : [], rest = names.filter(k => !changed.includes(k) && now.has(k));
    const param = (k, diff) => `<tr class="${diff ? 'rpdiff' : ''}"><th>${esc(k)}</th><td>${now.has(k) ? esc(now.get(k)) : '<span class="muted">没有设</span>'}</td>${up ? `<td class="muted">${was.has(k) ? esc(was.get(k)) : '没有设'}</td>` : ''}</tr>`;
    const params = !names.length ? '<p class="small muted">命令里没有读到参数。训练代码用 SDK 的 init(config=…) 登记后会显示在这里。</p>' : `<div class="labtable scroll"><table class="ptab rpparam"><thead><tr><th>参数</th><th>这次</th>${up ? `<th>${esc(up.slug)}</th>` : ''}</tr></thead><tbody>${changed.map(k => param(k, true)).join('')}${rest.map(k => param(k)).join('')}</tbody></table></div>`;
    const git = snap.git || {}, marks = Array.isArray(snap.checkpoints) ? snap.checkpoints : [], fact = (k, v) => v ? `<dt>${k}</dt><dd>${v}</dd>` : '';
    const facts = fact('代码', git.commit ? `<code>${esc(String(git.commit).slice(0, 10))}</code> ${esc(git.branch || '')}${git.dirty ? ` <span class="gd flat">有未提交改动${Array.isArray(git.changed) && git.changed.length ? ' ' + git.changed.length + ' 个文件' : ''}</span>` : ''}` : '<span class="muted">没有登记代码版本</span>') +
      fact('随机种子', Number.isSafeInteger(snap.seed) ? String(snap.seed) : now.has('seed') ? esc(now.get('seed')) : '') + fact('环境', [snap.env?.python && 'Python ' + snap.env.python, snap.env?.torch && 'PyTorch ' + snap.env.torch].filter(Boolean).map(esc).join(' · ')) +
      fact('检查点', marks.length ? marks.length + ' 个' : '') + fact('运行编号', `<code>${r.run_id}</code>`);
    return `<section><h4>参数${up ? ` <span class="muted small">${changed.length ? `和 ${esc(up.slug)} 有 ${changed.length} 处不同，排在最前` : `和 ${esc(up.slug)} 没有不同`}</span>` : ''}</h4>${params}</section><section><h4>代码与环境</h4><dl class="xdl">${facts}</dl>${[['ckpt', '检查点', marks.length], ['cmd', '启动命令', snap.command], ['end', '结束说明', r.end_note]].filter(f => f[2]).map(([k, t]) => `<details class="rpmore" data-rp-fold="${k}"><summary>${t}</summary><div></div></details>`).join('')}</section>`;
  }
  const ofVariant = vid => [...sources().values()].filter(r => r.kind === 'run' && r.variant_id === vid);
  const newest = rows => rows.find(x => x.live) || rows.find(x => x.end_reason === 'finished') || rows[0];
  function sheetOf(s, all) {
    const mine = ofVariant(s.vid), told = story(s.vid, mine);
    if (!mine.length) return expected(told) + uiState('empty', '还没有运行', { icon: 'flask', compact: true, hint: '起实验后，参数、指标和过程会自动记在这里。' });
    const r = mine.find(x => x.run_id === s.run) || newest(mine), up = startRun(r);
    s.at = r;
    const job = ctx.job?.(r.run_id), x = info(r.run_id), snap = r.snapshot || {}, have = data.get(r.run_id), pair = { a: { key: r.key, at: up ? 'shared' : 'last' }, b: { key: up?.key || r.key, at: up ? 'shared' : 'best' } };
    if (up && s.ep) { pair.a.at = String(s.ep.a); pair.b.at = String(s.ep.b) }
    s.a = pair.a; s.b = pair.b; pair.focus = s.focus;
    if (up) info(up.run_id);
    if (have?.keys?.length) { void loadSpec(); if (pageScope !== ctx.scope()) { pageScope = ctx.scope(); void loadAll() } }
    const c = versus(pair, all), points = line(r, c.main), top = best(points, c.main), last = points.at(-1), same = up && shared(r, up, c.main) != null;
    const began = Date.parse(job?.started_at || x.created_at), over = Date.parse(job?.ended_at || x.finished_at) || (r.live ? Date.now() : Date.parse(r.updated_at)), epochs = job?.epochs || Number(snap.config?.epochs) || null, epoch = job?.epoch ?? (epochs && last && last[0] <= epochs ? last[0] : null);
    const facts = [
      `<span class="rst ${r.live ? 'run' : r.end_reason === 'finished' ? 'ok' : 'warn'}">${r.live ? '运行中' : labEnds[r.end_reason] || '已结束'}</span>${epoch != null ? ` 第 ${epoch}${epochs ? '/' + epochs : ''} 轮` : ''}`,
      top && `最佳 <b>${fine(top[1])}</b> <small>${when(r, top[0])}</small>`,
      Number.isFinite(began) && `用时 ${span(over - began)}`,
    ].filter(Boolean).map(f => `<span>${f}</span>`).join('');
    const trend = r.live && job?.trend && job.trend !== 'up' ? `<div class="rptrend ${job.trend}">${ic('chart', 14)}<span>${job.trend === 'down' ? '验证指标在变差' : '验证指标不再提高'}：${when(r, job.best_step)}最佳，之后 ${job.after_best} 次没有超过</span>${!job.analysing ? `<button type="button" class="btn sm2" data-job-analyse="${esc(job.id)}">停止并分析</button>` : ''}</div>` : '';
    const tabs = mine.length > 1 ? `<div class="labchips" role="group" aria-label="哪一次运行">${mine.map(m => `<button type="button" class="labchip" aria-pressed="${m === r}" data-rp-run="${m.run_id}">${esc(m.run_id.slice(0, 8))}<small>${m.live ? '运行中' : labEnds[m.end_reason] || ''}</small></button>`).join('')}</div>` : '';
    const ready = keysOf(r).length, waiting = have?.failed ? '<p class="small muted">指标没有读到，稍后会重试。</p>' : c.wait ? uiState('loading', '正在读取指标…', { compact: true }) : !ready ? ' ' : '';
    const wide = same && s.room >= 720, f = c.focus, k = f?.k || c.main, mark = Array.isArray(c.sa) ? best(line(r, k), k)?.[0] : c.sa;
    const chart = waiting || `<div class="rphead" data-rp-curve><b title="${esc(k)}">${esc(nice(k))}</b>${same && f?.lv != null ? `${step(f)}<small class="muted">${fine(f.y)} → ${fine(f.x)}，${esc(why(f))}</small>` : ''}${up ? pairLegend(c) : ''}</div>${charts.plot(up ? pairLines({ ...c, sa: mark, sb: s.ep ? c.sb : null }, k) : [{ label: r.label, colour: 'var(--s1)', points: line(r, k), mark: best(line(r, k), k)?.[0] }], { x: '步数', px: wide ? s.room * .4 : s.room, tall: wide ? 260 : 150, late: true, name: nice(k) })}`;
    const open = ready ? up ? `<button type="button" class="btn sm2" data-lab-open="pair" data-at="${s.ep ? s.ep.a + ',' + s.ep.b : 'shared'}" data-a="${esc(r.key)}" data-b="${esc(up.key)}">更细的对比</button>` : `<button type="button" class="btn sm2" data-lab-open="all" data-on="${esc(r.key)}">看全部指标</button>` : '';
    const mark4 = baselines().find(b => b.run_id === r.run_id), link = !ready ? '' : `<button type="button" class="btn sm2" data-lab-put="${s.vid}" ${ctx.onBoard(s.vid) ? 'disabled' : ''}>${ctx.onBoard(s.vid) ? '已在看板' : '放进看板'}</button>${mark4 ? `<span class="gd flat">已登记为基线 ${esc(mark4.code)}</span>` : `<button type="button" class="btn sm2" data-lab-reg="${r.run_id}" data-step="${top?.[0] ?? ''}">登记为基线</button>`}`;
    const parts = [['setup', '参数与代码', true], ['probe', '专项检测', told?.probes.length], ['core', '核心代码', told?.core.length], ['said', '假设与决定', told?.decision || told?.hypothesis]].filter(p => p[2]);
    const part = { probe: probes, core: coreCode, said }[s.view];
    const tops = same ? [top1(r, c.main), top1(up, c.main)] : [], lane = (name, src) => `<div class="rplane" style="--c:var(--s${name === 'a' ? 1 : 2})"><b title="${esc(src.label)}">${esc(src.slug)}</b>${slid(s, name, src, c)}</div>`;
    const epochs2 = waiting || !same ? '' : `<div class="rplanes">${lane('a', r)}${lane('b', up)}<div class="wrap">${tie()}${live('go-ep', goButton('ep', 'shared', '同轮平均', !s.ep) + goButton('ep', tops.join(), '各自最佳', !!s.ep && s.ep.a === tops[0] && s.ep.b === tops[1]) + (s.ep && s.ep.a !== s.ep.b ? '<small class="muted">两边不是同一轮</small>' : ''))}</div></div>`;
    const better = have?.failed || c.wait ? '' : verdictOf(r, all);
    return `${tabs}<div class="rpfacts">${facts}</div>${better}${waiting ? '' : way(s.vid)}${waiting ? '' : against(r, all)}${trend}${told ? whyView(told.analysis, esc, told.gaps) : ''}${expected(told)}${epochs2}${waiting || !same ? chart : `<div data-lab-live="duo" class="rpduo${wide ? ' two' : ''}"><div>${overview(r, up, c)}</div><div>${chart}</div></div>`}<div class="wrap">${open}${parts.map(([k, name]) => `<button type="button" class="btn sm2" data-lab-view="${s.view === k ? 'map' : k}" aria-expanded="${s.view === k}">${name}</button>`).join('')}${link}</div>${part && told ? part(told) : ''}${s.view === 'setup' ? (snap.note ? `<p class="rpwhy">${esc(snap.note)}</p>` : '') + (ctx.place(snap) ? `<p class="small muted">${esc(ctx.place(snap))}</p>` : '') + setup(r, up) : ''}`;
  }
  // 登记过的基线逐条比：主指标差多少，重点指标几好几差。看板选中的那条排最前。
  const chosen = all => all.get('b:' + ctx.baselineId()) || null;
  function toBaseline(r, b, all) {
    const c = versus({ a: { key: r.key, at: way4() }, b: { key: b.key, at: way4() } }, all), rows = c.told.filter(x => x.lv !== null), key = rows.filter(x => levelOf(x.k) === 'key');
    return { b, c, lead: rows.find(x => x.k === c.main), of: key.length > 1 ? key : rows, key: key.length > 1 };
  }
  function against(r, all) {
    const now = chosen(all), list = [...all.values()].filter(x => x.kind === 'baseline' && x.run_id !== r.run_id).sort((a, b) => (b === now) - (a === now)).map(b => toBaseline(r, b, all)).filter(x => x.of.length);
    if (!list.length) return '';
    const tally = x => { const up = x.of.filter(m => m.lv > 0).length, down = x.of.filter(m => m.lv < 0).length; return `${x.key ? '重点' : '共同的'} ${x.of.length} 项 <b class="up">${up} 好</b> <b class="down">${down} 差</b>` };
    return `<div class="rpbase"><b>比基线</b>${list.slice(0, 3).map(x => `<button type="button" data-lab-open="pair" data-at="shared" data-a="${esc(r.key)}" data-b="${esc(x.b.key)}" title="${esc([x.b.label, x.b.about].join(' · '))}：逐项对比"><b>${esc(x.b.label)}</b>${x.lead ? `<span>${esc(nice(x.lead.k))} ${step(x.lead)}</span>` : ''}<small>${tally(x)}</small></button>`).join('')}<small class="muted">这次取${esc(when(r, list[0].c.sa))}</small></div>`;
  }
  // 总览（0024 §2.1）：实验记录里每条变体一行，自动进来，不用手工往看板里加。
  // 每格是同轮平均和相差多少；和谁比，用的就是看板、基线页共用的那一条，没选基线时比对照。
  const worth = g => !g ? -1e6 : (g.state === 'gate' ? -1e3 : 0) + (g.parts ? g.score ?? -999 : g.tone === 'up' ? g.lead.force : g.tone === 'down' ? -g.lead.force : g.lead.force * Math.sign(g.lead.lv) / 1e3);
  const placed = () => [...heldBy.keys()].filter(id => line(heldBy.get(id), lead4).length).sort((a, b) => worth(totals.get(b)) - worth(totals.get(a)));
  // 我们的运行和基线记过的全部指标，同一个写法只留一个。
  function known4(extra) {
    const seen = new Set(), keys = [];
    for (const src of heldBy.values()) for (const k of keysOf(src, extra)) if (!isTrain(k) && !k.startsWith('probe/') && (extra || common4(k)) && !seen.has(plain(k))) { seen.add(plain(k)); keys.push(k) }
    return keys;
  }
  const MOST = 16;
  function heads(main, plainly) {
    if (!plainly && tableNow()) { const all = laid(tableNow(), known4(true)).flatMap(p => p.runs.flatMap(x => x.keys)); if (all.length) return all }
    const keys = known4(), mine = own4() && known4(true).filter(k => own4().has(plain(k)));
    const order = (scoring()?.order || []).map(k => k.toLowerCase()), at = k => k === main ? -1 : order.indexOf(kindOf(k).toLowerCase()) + 1 || 99, key = keys.filter(k => k === main || levelOf(k) === 'key').sort((a, b) => at(a) - at(b));
    if (mine?.length) return tree(mine, main).flatMap(g => g[1].flatMap(f => f[1])).slice(0, MOST);
    // 没有定过重点时，每一类拿第一项。
    return (key.length > 1 ? key : [main, ...tree(keys.filter(k => !minor(k)), main).map(g => g[1][0][1][0]).filter(k => k !== main)]).slice(0, 7);
  }
  // 导出论文表（0024 §2.5）：看到的就是导出的。数都由服务端给，LaTeX 也由服务端写。
  const papers = new Map(), SERIF = "'Times New Roman',Times,'Noto Serif CJK SC',serif";
  function paperState() {
    const scope = ctx.scope();
    if (!papers.has(scope)) { let said = null; try { said = JSON.parse(localStorage.getItem('mantle.lab.paper.' + scope)) } catch { /* Private mode. */ } papers.set(scope, { table: '', rows: null, off: {}, round: null, digits: {}, second: false, ...(said && typeof said === 'object' ? said : {}) }) }
    return papers.get(scope);
  }
  function keepPaper(p) { const { sent, text, cells, notes, failed, of, places, ...rest } = p; try { localStorage.setItem('mantle.lab.paper.' + ctx.scope(), JSON.stringify(rest)) } catch { /* Private mode. */ } }
  const paperTable = p => tables().find(t => t.name === p.table) || tables()[0];
  const shortName = r => r.kind === 'baseline' ? r.label.replace(/^\S+\s+/, '').split(/[\s·（(]/)[0] : r.slug;
  const digits4 = p => p.digits?.[paperTable(p).name] ?? paperTable(p).digits ?? 2;
  function paperRows(p, all) {
    if (!p.rows) p.rows = [...[...all.values()].filter(r => r.kind === 'baseline').map(r => ({ key: r.key, name: shortName(r) })), ...placed().slice(0, 1).map(id => ({ key: heldBy.get(id).key, name: heldBy.get(id).slug, ours: true }))];
    return p.rows.filter(r => all.has(r.key));
  }
  // 这一组能选的列，以及没说过时带哪些：写了 ks 的按它，都没写就全要。
  function paperColumns(p) {
    const t = paperTable(p), keys = known4(true), plainly = !t.parts.some(x => x.rows.some(y => y.ks)), off = p.off[t.name] || {};
    return t.parts.map(part => ({ part, rows: part.rows.map(row => ({ row, keys: keys.filter(k => plain(k) === plain(row.key) || plain(family(k)) === plain(row.key)).sort((a, b) => sizeOf(a) - sizeOf(b)).map(k => ({ k, on: off[k] ?? (plainly || !!row.ks?.includes(sizeOf(k))) })) })).filter(x => x.keys.length) })).filter(x => x.rows.length);
  }
  function paperSpec(p, all) {
    const cols = paperColumns(p), rows = paperRows(p, all), main = lead4, metrics = [], over = cols.some(c => c.part.over);
    for (const { part, rows: list } of cols) {
      const shown = list.filter(x => x.keys.some(k => k.on)), names = shown.map(x => x.row.leaf || x.row.label || ''), seen = new Map();
      for (const x of shown) for (const k of x.keys.filter(k => k.on)) { const n = (x.row.leaf || x.row.label) + '@' + sizeOf(k.k); seen.set(n, (seen.get(n) || 0) + 1) }
      const clash = [...seen.values()].some(n => n > 1);
      shown.forEach((x, i) => { for (const { k, on } of x.keys) if (on) metrics.push({ key: k, label: (clash ? x.row.label : names[i]) + (sizeOf(k) ? '@' + sizeOf(k) : ''), goal: worse(k) ? 'min' : 'max', group: over ? [part.over || part.name, ...(part.over ? [part.name] : [])] : [part.name] }) });
    }
    const pick = r => { const steps = line(r, main).map(x => x[0]), how = p.round || way4(); if (!steps.length) return null; if (how === 'shared') { const at = shared(r, NONE, main); return Array.isArray(at) ? `mean:${at[0]}-${at.at(-1)}` : 'step:' + at } return 'step:' + (how === 'last' ? steps.at(-1) : how === 'best' ? best(line(r, main), main)[0] : nearest(steps, Number(how))) };
    const out = rows.map(x => { const r = all.get(x.key), base = r.kind === 'baseline', step = base ? null : pick(r); return { kind: r.kind, id: base ? r.key.slice(2) : r.run_id, label: (x.name || shortName(r)).slice(0, 160), ...(x.ours ? { ours: true } : {}), ...(step === null ? {} : { pick: step }) } });
    return { rows: out.sort((a, b) => !!a.ours - !!b.ours), metrics };
  }
  async function paperAsk(p, all) {
    const spec = paperSpec(p, all), body = { scope: ctx.scope(), spec, format: 'latex', options: { bold_best: true, underline_second: !!p.second, decimals: digits4(p), sources: false } }, key = JSON.stringify(body);
    if (p.sent === key || !spec.rows.length || spec.rows.length > 40 || !spec.metrics.length || spec.metrics.length > 40) return;
    p.sent = key; p.failed = false;
    try { const got = await API.post('/v1/research/exports/table', body); if (p.sent !== key) return; Object.assign(p, { text: got.text, cells: got.cells || [], notes: got.warnings || [], of: spec, places: body.options.decimals }) }
    catch { if (p.sent === key) p.failed = true }
    paperPaint();
  }
  const paperOther = async format => { const p = paperState(), spec = paperSpec(p, sources()); return (await API.post('/v1/research/exports/table', { scope: ctx.scope(), spec, format, options: { bold_best: true, underline_second: !!p.second, decimals: digits4(p), sources: false } })).text };
  // 三线表：预览和下载的图片是同一张。
  function paperSvg(p) {
    const { rows, metrics } = p.of, ctx2 = paperSvg.pen ??= document.createElement('canvas').getContext('2d'), wide = (t, bold) => { ctx2.font = `${bold ? 700 : 400} 15px ${SERIF}`; return ctx2.measureText(t).width };
    const cell = (i, j) => p.cells.find(c => c.row === i && c.col === j), num = c => Number.isFinite(c?.value) ? c.value.toFixed(p.places) : '—';
    const rank = metrics.map((m, j) => [...new Set(rows.map((_, i) => cell(i, j)?.value).filter(Number.isFinite))].sort((a, b) => m.goal === 'min' ? a - b : b - a));
    const name = rows.map((r, i) => r.label + (p.cells.some(c => c.row === i && c.unfinished) ? '†' : '')), first = Math.max(wide('Method'), ...name.map((n, i) => wide(n, rows[i].ours))) + 30;
    const w = metrics.map((m, j) => Math.max(wide(m.label), ...rows.map((_, i) => wide(num(cell(i, j)), true))) + 22), depth = Math.max(...metrics.map(m => m.group.length)), H = 27, x = [first]; for (const n of w) x.push(x.at(-1) + n);
    const W = Math.ceil(x.at(-1)) + 12, top = 14, head = top + (depth + 1) * H, all = head + rows.length * 25 + 10, foot = name.some(n => n.endsWith('†')) ? 24 : 0, out = [];
    const text = (t, cx, y, o = '') => `<text x="${cx.toFixed(1)}" y="${y.toFixed(1)}" ${o}>${esc(t)}</text>`, rule = (a, b, y, h) => `<path d="M${a.toFixed(1)} ${y}H${b.toFixed(1)}" stroke="#111" stroke-width="${h}"/>`;
    out.push(rule(6, W - 6, top, 1.6), text('Method', first / 2, top + (depth + 1) * H / 2 + 5, 'text-anchor="middle"'));
    for (let d = 0; d < depth; d++) for (let j = 0; j < metrics.length;) {
      const path = m => [...Array(depth - m.group.length).fill(''), ...m.group].slice(0, d + 1).join('\u0000'), own = path(metrics[j]); let e = j; while (e < metrics.length && path(metrics[e]) === own) e++;
      const said = own.split('\u0000').at(-1); if (said) out.push(text(said, (x[j] + x[e]) / 2, top + d * H + 18, 'text-anchor="middle"'), rule(x[j] + 6, x[e] - 6, top + (d + 1) * H - 2, .8)); j = e;
    }
    metrics.forEach((m, j) => out.push(text(m.label, (x[j] + x[j + 1]) / 2, head - 8, 'text-anchor="middle"')));
    out.push(rule(6, W - 6, head, 1));
    rows.forEach((r, i) => { const y = head + 5 + i * 25; if (r.ours) out.push(`<path fill="#efefef" d="M6 ${y}H${W - 6}v25H6z"/>`); out.push(text(name[i], 12, y + 17, r.ours ? 'font-weight="700"' : ''));
      metrics.forEach((m, j) => { const c = cell(i, j), one = Number.isFinite(c?.value) && c.value === rank[j][0], two4 = p.second && Number.isFinite(c?.value) && c.value === rank[j][1]; out.push(text(num(c), (x[j] + x[j + 1]) / 2, y + 17, `text-anchor="middle"${one ? ' font-weight="700"' : two4 ? ' text-decoration="underline"' : ''}`)) }) });
    out.push(rule(6, W - 6, all, 1.6)); if (foot) out.push(text('† 还没有跑完，数会变', 12, all + 18, 'font-size="12"'));
    return [`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${all + foot + 8}" width="${W}" height="${all + foot + 8}" font-family="${SERIF.replaceAll('"', '')}" font-size="15" fill="#111" role="img" aria-label="论文表预览"><rect width="100%" height="100%" fill="#fff"/>${out.join('')}</svg>`, W, all + foot + 8];
  }
  const NOTES = { missing_value: '有的格子没有数', different_steps: '各行不是同一轮', unfinished_run: '有没跑完的运行', mixed_eval_sets: '评测集不同', reported_with_unfinished: '', different_checkpoint_rules: '' };
  function paperHtml(p, all) {
    const t = paperTable(p), cols = paperColumns(p), rows = paperRows(p, all), n = cols.reduce((m, c) => m + c.rows.reduce((q, x) => q + x.keys.filter(k => k.on).length, 0), 0), ready = p.text && p.of && !p.failed;
    const notes = [...new Set((p.notes || []).map(k => NOTES[k] ?? '').filter(Boolean))], bad = !rows.length ? '还没有选方法，在上面的表里勾选' : rows.length > 40 ? '一张表最多 40 行' : !n ? '还没有选指标' : n > 40 ? '一张表最多 40 列' : p.failed ? '没有生成出来，请改一下行或指标再试' : '';
    const label = r => r.kind === 'baseline' ? r.label : r.slug;
    return `<div class="tabbar4"><div class="tabs4" role="group" aria-label="导出哪一张表">${tables().map(x => `<button type="button" data-paper="table:${esc(x.name)}" aria-pressed="${x === t}">${esc(x.name)}</button>`).join('')}</div><span class="wrap"><button type="button" class="btn primary sm2" data-paper="tex" ${ready ? '' : 'disabled'}>${ic('copy', 14)}复制 LaTeX</button><button type="button" class="btn sm2" data-paper="png" ${ready ? '' : 'disabled'}>${ic('download', 14)}下载图片</button><button type="button" class="btn sm2" data-paper="markdown" ${ready ? '' : 'disabled'}>Markdown</button><button type="button" class="btn sm2" data-paper="csv" ${ready ? '' : 'disabled'}>CSV</button></span></div>
      <div class="paperbox"><div><div class="paper4 scroll">${bad ? `<p class="muted">${bad}</p>` : ready ? paperSvg(p)[0] : uiState('loading', '正在排表…', { compact: true })}</div>
      ${notes.length ? `<p class="small muted">${notes.join('；')}。</p>` : ''}
      ${ready ? `<details class="papertex"><summary>LaTeX 源码</summary><pre data-paper-text>${esc(p.text)}</pre></details>` : ''}</div>
      <div class="paperset"><section><h5>方法 ${rows.length} 个<small> · 在上面的表里勾选</small></h5>${rows.map((r, i) => `<div class="paperrow"><input class="field" data-paper-name="${esc(r.key)}" value="${esc(r.name)}" maxlength="80" aria-label="${esc(label(all.get(r.key)))} 在表里的名字" title="${esc(label(all.get(r.key)))}"><button type="button" data-paper="ours:${esc(r.key)}" aria-pressed="${!!r.ours}" title="排在最后，加粗、灰底">我们的</button><button type="button" class="iconbtn sm" data-paper="up:${esc(r.key)}" aria-label="上移" ${i ? '' : 'disabled'}>${ic('chevU', 13)}</button><button type="button" class="iconbtn sm" data-paper="cut:${esc(r.key)}" aria-label="去掉这一行">${ic('x', 13)}</button></div>`).join('')}</section>
      <section><h5>指标</h5>${cols.map(c => `<div class="papercol"><b>${esc(c.part.name)}</b>${[...c.rows.reduce((m, x) => m.set(x.row.label || x.row.leaf || '', [...m.get(x.row.label || x.row.leaf || '') || [], ...x.keys]), new Map())].map(([name, keys]) => `<span><i>${esc(name)}</i>${keys.map(k => `<button type="button" data-paper="col:${esc(k.k)}" aria-pressed="${k.on}" title="${esc(k.k)}">${sizeOf(k.k) ? '@' + sizeOf(k.k) : '选用'}</button>`).join('')}</span>`).join('')}</div>`).join('')}</section>
      <section><h5>取数</h5><label>我们的取<select class="field" data-paper-round><option value="shared" ${(p.round || way4()) === 'shared' ? 'selected' : ''}>后段平均</option><option value="best" ${(p.round || way4()) === 'best' ? 'selected' : ''}>各自最佳轮（${esc(nice(lead4))}）</option><option value="last" ${p.round === 'last' ? 'selected' : ''}>最新一轮</option>${[...new Set(['50', ...(Number(p.round) ? [String(p.round)] : []), '100'])].map(x => `<option value="${x}" ${String(p.round) === x ? 'selected' : ''}>最接近第 ${x} 轮</option>`).join('')}</select></label><label>小数<select class="field" data-paper-digits>${[1, 2, 3].map(x => `<option ${digits4(p) === x ? 'selected' : ''}>${x}</option>`).join('')}</select></label><label class="chk"><input type="checkbox" data-paper-second ${p.second ? 'checked' : ''}> 第二高加下划线</label></section></div>
      </div>`;
  }
  // 有没有分组要先读到设置才知道；只读一次，读不到就用普通的导出。
  const asked4 = new Set();
  function paperKind() {
    if (tables().length) return 'paper';
    const uid = ctx.uid();
    if (uid && common() === undefined && !asked4.has(uid)) { asked4.add(uid); void loadCommon().then(() => ctx.ranked?.()) }
    return common() === null ? 'wait' : 'plain';
  }
  function paperPaint() {
    const all = sources();
    for (const el of document.querySelectorAll('[data-paper-host]')) {
      if (!tables().length || !lead4 || !placed().length) { const html = `<p class="small muted">${loading || [...data.values()].some(d => d.busy) ? '正在读取指标…' : '有运行记下指标后，这里排出论文表。'}</p>`; if (el.shown !== html) el.innerHTML = el.shown = html; continue }
      const p = paperState(), html = paperHtml(p, all);
      void paperAsk(p, all);
      if (el.shown === html || el.contains(document.activeElement) && document.activeElement.matches('input:not([type=checkbox])')) continue;
      const open = el.querySelector('details')?.open, y = el.querySelector('.paper4')?.scrollLeft; el.innerHTML = el.shown = html;
      if (open) el.querySelector('details')?.setAttribute('open', ''); if (y) el.querySelector('.paper4').scrollLeft = y;
    }
  }
  const paperDone = p => { keepPaper(p); paperPaint() };
  // 选哪几行在上面的对比表里勾：那张表能搜、能翻页。
  const picked = key => !!(tables().length && lead4 && placed().length) && paperRows(paperState(), sources()).some(r => r.key === key);
  function pick(key, on) {
    const p = paperState(), r = sources().get(key);
    if (!r || !tables().length || !lead4 || !placed().length) return;
    paperRows(p, sources());
    p.rows = p.rows.filter(x => x.key !== key);
    if (on) p.rows.push({ key, name: shortName(r), ours: r.kind === 'run' });
    paperDone(p);
  }
  document.addEventListener('change', e => {
    const d = e.target.closest?.('[data-paper-host]') && e.target.dataset, p = d && paperState();
    if (!d) return;
    e.stopPropagation();
    if (d.paperName) { const row = p.rows.find(x => x.key === d.paperName); if (row) row.name = e.target.value.trim() || row.name; e.target.blur() }
    else if ('paperRound' in d) p.round = e.target.value; else if ('paperDigits' in d) p.digits = { ...Object(p.digits), [paperTable(p).name]: Number(e.target.value) }; else if ('paperSecond' in d) p.second = e.target.checked; else return;
    paperDone(p);
  }, true);
  document.addEventListener('click', async e => {
    const said = e.target.closest?.('[data-paper-host] [data-paper]')?.dataset.paper;
    if (!said) return;
    const p = paperState(), i = said.indexOf(':'), what = i < 0 ? said : said.slice(0, i), arg = said.slice(i + 1), at = p.rows.findIndex(x => x.key === arg);
    if (what === 'table') p.table = arg;
    else if (what === 'ours') p.rows[at].ours = !p.rows[at].ours;
    else if (what === 'up') { const shown = paperRows(p, sources()), j = p.rows.indexOf(shown[shown.findIndex(x => x.key === arg) - 1]); [p.rows[at], p.rows[j]] = [p.rows[j], p.rows[at]] }
    else if (what === 'cut') { p.rows.splice(at, 1); for (const x of document.querySelectorAll(`[data-base-row="${CSS.escape(arg.slice(2))}"]`)) x.checked = false }
    else if (what === 'col') { const t = paperTable(p).name, now = paperColumns(p).flatMap(c => c.rows.flatMap(x => x.keys)).find(x => x.k === arg)?.on; p.off[t] = { ...p.off[t], [arg]: !now } }
    else {
      try {
        if (what === 'png') { const [svg, W, H] = paperSvg(p); await savePicture(svg, W, H, paperTable(p).name.replace(/[^\w\u2e80-\uffff]+/g, '-') + '.png'); return toast('图片已下载') }
        await navigator.clipboard.writeText(what === 'tex' ? p.text : await paperOther(what)); return toast('已复制 ' + { tex: 'LaTeX', markdown: 'Markdown', csv: 'CSV' }[what]);
      } catch { return toast('没有成功，请重试；也可以展开 LaTeX 源码手动复制') }
    }
    paperDone(p);
  });
  // 选指标：按类列出，点一项选一项，点行名选整行；改了马上生效。
  function picker() {
    document.querySelector('.pickwin')?.remove();
    const box = Object.assign(document.createElement('section'), { className: 'bdwin rankwin pickwin', tabIndex: -1 }), scope = ctx.scope(), main = lead4;
    let q = '';
    box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', '选指标');
    box.innerHTML = `<header tabindex="0" title="按住拖动">${ic('grid', 16)}<b>选指标</b><span class="bdgap"></span><button type="button" class="iconbtn" data-pick="close" aria-label="关闭">${ic('x', 16)}</button></header><div class="rankbody scroll"><div class="picktop"><input class="field" type="search" data-pick-q placeholder="找指标" aria-label="找指标"><span class="small muted" data-pick-n></span><span class="bdgap"></span><button type="button" class="btn sm2" data-pick="reset">恢复重点指标</button></div><form class="picksave"><input class="field" maxlength="40" data-pick-name placeholder="给选中的起个名字，存成一组" aria-label="组名"><button type="submit" class="btn sm2">存成一组</button></form><div class="rankrest" data-pick-groups></div><div data-pick-list></div></div>`;
    document.body.append(box); box.style.zIndex = ++top;
    const put = movable(box, 'header', () => {}), list = box.querySelector('[data-pick-list]'), now = () => own4() || new Set(heads(main, true).map(plain));
    if (innerWidth > 760) put((innerWidth - box.offsetWidth) / 2, Math.max(16, innerHeight * .12));
    function show() {
      if (ctx.scope() !== scope) return box.remove();
      const on = now(), at = list.contains(document.activeElement) && document.activeElement.dataset.pick, keys = known4(true).filter(k => (k + ' ' + nice(k)).toLowerCase().includes(q)), less = keys.filter(k => !common4(k)), wasOpen = list.querySelector('details')?.open;
      const rows = some => tree(some, main).map(([kind, fs]) => `<h4>${esc(kind)}</h4>${fs.map(([f, ks]) => { const name = f.replace('@K', '').trim(), full = ks.every(k => on.has(plain(k))); return `<div class="pickrow"><button type="button" data-pick="row:${esc(f)}" aria-pressed="${full}" title="选或不选整行">${esc(name)}</button><span>${ks.map(k => `<button type="button" class="labchip" data-pick="one:${esc(k)}" aria-pressed="${on.has(plain(k))}" title="${esc(k)}">${esc(/@\d+/.exec(nice(k))?.[0] || '选用')}</button>`).join('')}</span></div>` }).join('')}`).join('');
      list.innerHTML = rows(keys.filter(common4)) + (less.length ? `<details class="labminor" ${wasOpen ? 'open' : ''}><summary>自定义指标 ${less.length} 项<small class="muted">实验自己记的，不是通用口径</small></summary>${rows(less)}</details>` : '') || '<p class="small muted">没有符合的指标</p>';
      box.querySelector('[data-pick-groups]').innerHTML = tables().length ? `<span>已有的组</span>${tables().map(t => `<button type="button" data-pick="drop:${esc(t.name)}" title="删除这一组">${esc(t.name)}${ic('x', 12)}</button>`).join('')}` : '';
      box.querySelector('[data-pick-n]').textContent = `${own4() ? '自选 ' : '现在是重点指标，'}${on.size} 项${on.size > MOST ? `，表格里最多排 ${MOST} 列` : ''}`;
      if (at) list.querySelector(`[data-pick="${CSS.escape(at)}"]`)?.focus({ preventScroll: true });
    }
    async function keep(list, said) {
      if (!common()?.score) return void toast('先在「指标优先级」里排一次，才能存分组');
      if (await saveCommon({ ...common().score, tables: list })) { toast(said); if (box.isConnected) show(); ctx.ranked?.(); return true }
    }
    box.querySelector('form').addEventListener('submit', async e => {
      e.preventDefault();
      const field = box.querySelector('[data-pick-name]'), name = field.value.trim();
      if (!name) return field.focus();
      const on = now(), kinds = new Map();
      for (const k of known4(true).filter(k => on.has(plain(k)))) { const at = kindOf(k), rows = kinds.get(at) || kinds.set(at, new Map()).get(at); rows.set(family(k), [...rows.get(family(k)) || [], k]) }
      const parts = [...kinds].slice(0, 12).map(([at, rows]) => [at, [...rows]]).map(([at, fs]) => ({ name: at.slice(0, 40), rows: fs.slice(0, 40).map(([f, ks]) => ks.length === known4(true).filter(k => family(k) === f).length ? [{ key: f }] : ks.map(k => ({ key: k, label: f.replace('@K', '').trim().slice(0, 40) }))).flat().slice(0, 40) }));
      if (await keep([...tables().filter(t => t.name !== name), { name, parts }].slice(-12), `已存成「${name}」`)) { field.value = ''; showTable(name) }
    });
    box.addEventListener('pointerdown', () => { box.style.zIndex = ++top });
    box.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); box.remove() } });
    box.addEventListener('input', e => { if (e.target.matches('[data-pick-q]')) { q = e.target.value.trim().toLowerCase(); show() } });
    box.addEventListener('click', e => {
      const said = e.target.closest('[data-pick]')?.dataset.pick;
      if (!said) return;
      if (said === 'close') return box.remove();
      if (said === 'reset') { choose([]); return show() }
      if (said.startsWith('drop:')) return void keep(tables().filter(t => t.name !== said.slice(5)), `已删除「${said.slice(5)}」`);
      const name = said.slice(4), every = known4(true), on = new Set(now()), these = said.startsWith('row:') ? every.filter(k => family(k) === name) : [name], add = !these.every(k => on.has(plain(k)));
      for (const k of these) add ? on.add(plain(k)) : on.delete(plain(k));
      if (!on.size) return toast('至少留一项');
      choose(every.filter(k => on.has(plain(k)))); showTable(''); show();
    });
    show(); box.focus({ preventScroll: true });
  }
  document.addEventListener('change', e => { if (!e.target.matches?.('[data-lab-gaps]')) return; e.stopPropagation(); gaps4 = e.target.checked; try { localStorage.setItem('mantle.lab.gaps', gaps4 ? '1' : '0') } catch { /* Private mode. */ } const home = e.target.closest('[data-live-baseline]'); paint(); ctx.ranked?.(); home?.querySelector('[data-lab-gaps]')?.focus({ preventScroll: true }) }, true);
  document.addEventListener('click', e => { const w = e.target.closest?.('[data-lab-way]'); if (w) return setWay(w.dataset.labWay); const t = e.target.closest?.('[data-lab-table]'); if (t) return showTable(t.dataset.labTable); if (e.target.closest?.('[data-lab-pick]')) lead4 && placed().length ? picker() : toast('还在读取指标，请稍后再试') });
  function standings(s, all) {
    weigh(all);
    const vs = ctx.variants?.(), ideas = ctx.project()?.ideas, ids = placed();
    if (!ids.length) return loading || [...data.values()].some(d => d.busy) || !specs.get(ctx.scope()) ? uiState('loading', '正在读取各变体的指标…', { lines: 5 }) : uiState('empty', '还没有能放在一起看的运行', { icon: 'chart', hint: '有验证指标的变体会自动出现在这里。' });
    s.ticks ??= new Set(); s.only ??= 'all'; s.sort ??= 'score';
    const main = lead4, cols = heads(main), base = chosen(all), top = control && heldBy.get(control), late = v => heldBy.get(v), g = id => totals.get(id), step4 = id => gains.get(id), idea = id => ideas?.get(vs.get(id)?.idea_id);
    const at = id => base || !g(id) ? pickOf(late(id), base || NONE) : g(id).c.sa, val = (id, k) => valueAt(late(id), k, at(id));
    const line3 = edges(), sorter = (k, text, edge) => `<th class="r ${edge}"><button type="button" data-lab-sort="${esc(k)}" aria-pressed="${s.sort === k}" title="${esc(k)}：点一下按它排">${esc(text)}</button></th>`, head = tableHead(4, 1, sorter);
    const only = { all: () => true, up: id => step4(id)?.state === 'up', down: id => step4(id)?.tone === 'down', live: id => late(id).live, now: id => vs.get(id)?.idea_id === vs.get(ctx.variant())?.idea_id };
    const names = { all: '全部', up: '综合提升', down: '综合变差', live: '运行中', now: '当前想法' }, q = s.q.trim().toLowerCase();
    const near = ids.filter(id => id !== control && (!s.idea || vs.get(id)?.idea_id === s.idea) && (!q || [vs.get(id)?.slug, vs.get(id)?.title, idea(id)?.slug, idea(id)?.title].join(' ').toLowerCase().includes(q)));
    if (!['score', 'step'].includes(s.sort) && !cols.includes(s.sort)) s.sort = 'score';
    if (s.sort === 'step') near.sort((a, b) => worth(step4(b)) - worth(step4(a)));
    else if (s.sort !== 'score') near.sort((a, b) => { const x = val(a, s.sort), y = val(b, s.sort); return !Number.isFinite(x) ? 1 : !Number.isFinite(y) ? -1 : worse(s.sort) ? x - y : y - x });
    const rows = near.filter(only[s.only]), shown = s.more ? rows : rows.slice(0, 80);
    // 看得见的都一起比：基线、对照和符合筛选的变体。
    const ours = k => valueAt(top, k, pickOf(top)), refs = [...all.values()].filter(b => b.kind === 'baseline');
    const most = new Map(cols.map(k => [k, podium(k, [...rows.map(id => val(id, k)), ...refs.map(b => valueAt(b, k)), top ? ours(k) : null])]));
    const number4 = (k, v) => `<span class="nv ${most.get(k)(v)}">${two(v)}</span>`;
    const cell = (id, k) => {
      const x = val(id, k), y = base ? valueAt(base, k) : null, n = Array.isArray(at(id)) ? at(id).length : 1, r = base ? gradeOf(k, x, y, [n, 1]) : g(id)?.c.rows.find(r => plain(r.k) === plain(k));
      return `<td class="num r ${line3.get(k) || ''}">${number4(k, x)}${change4(r)}</td>`;
    };
    const mark4 = (g, run) => { if (!g) return '<span class="muted">—</span>'; const tone = g.state === 'gate' && g.tone !== 'down' ? 'gate' : g.tone; return `<span class="sc4 ${tone}" title="${esc(gainTitle(g))}"><b class="num">${g.parts ? points4(g.score) + ' 分' : gap(g.lead)}</b><small>${base && toChosen(run)?.score != null ? `比 ${esc(base.label.split(' ')[0])} ${points4(toChosen(run).score)}` : g.state === 'gate' ? '未过门槛' : g.state === 'early' ? '初步' : ''}</small></span>` };
    const mark5 = id => { const g = step4(id); return !g ? '<span class="muted">—</span>' : `<span class="sc4 ${g.state === 'gate' && g.tone !== 'down' ? 'gate' : g.tone}" title="${esc(gainTitle(g))}"><b class="num">${g.parts ? points4(g.score) + ' 分' : gap(g.lead)}</b><small>${g.loose ? (vs.get(id).parent_id ? '起点没有指标，比对照' : '没写起点，比对照') : '比 ' + esc(g.b.slug)}</small></span>` };
    const row = id => { const v = vs.get(id), src = late(id); return `<tr data-lab-row="${id}" class="${id === ctx.variant() ? 'sel' : ''}"><td><input type="checkbox" data-lab-tick="${esc(src.key)}" ${s.ticks.has(src.key) ? 'checked' : ''} aria-label="画 ${esc(v.slug)} 的曲线"></td><th><button type="button" class="link" data-research-variant="${id}" title="${esc(v.title)}：打开实验记录">${esc(v.slug)}</button><small>${ctx.family?.(v.idea_id) || esc(idea(id)?.title || '')}${src.live ? ' <span class="up">运行中</span>' : ''}</small></th><td>${mark4(g(id), src.run_id)}</td><td>${mark5(id)}</td>${cols.map(k => cell(id, k)).join('')}<td><button type="button" class="iconbtn sm" data-lab-acts="${id}" aria-haspopup="menu" aria-label="${esc(v.slug)} 的操作"><b aria-hidden="true">⋯</b></button></td></tr>` };
    const fixed = (name, about, values, on, first = '') => `<tr class="labfix${on ? ' vsnow' : ''}"><td></td><th>${name}<small>${about}</small></th><td>${first}</td><td></td>${cols.map(k => `<td class="num r ${line3.get(k) || ''}">${number4(k, values(k))}</td>`).join('')}<td></td></tr>`;
    const pins = refs.map(b => fixed(`<span title="${esc([b.label, b.about].join(' · '))}">${esc(b.label)}</span>`, esc(b.about.split(' · ')[0]), k => valueAt(b, k), b === base, b === base ? '<span class="ref4">参照</span>' : `<button type="button" class="link small" data-lab-ref="${esc(b.key.slice(2))}">设为参照</button>`)).join('') +
      (top ? fixed(`<button type="button" class="link" data-research-variant="${control}">${esc(vs.get(control).slug)}</button>`, '对照', ours, !base, base ? '<button type="button" class="link small" data-lab-ref="">设为参照</button>' : '<span class="ref4">参照</span>') : '');
    const some = [...s.ticks].filter(k => all.has(k)).slice(0, 7), lines4 = [...(some.length ? some : shown.slice(0, 5).map(id => late(id).key)), base?.key || top?.key].filter(Boolean);
    const from = [...new Set(ids.map(id => vs.get(id)?.idea_id))].map(id => ideas?.get(id)).filter(Boolean), quiet = [...heldBy.keys()].length - ids.length;
    return `<div class="labbar"><div class="seg2" role="group" aria-label="看哪些变体">${Object.entries(names).map(([k, l]) => `<button type="button" aria-pressed="${s.only === k}" data-lab-only="${k}">${l} <small>${near.filter(only[k]).length}</small></button>`).join('')}</div>
      <select class="field" data-lab-idea aria-label="哪个想法"><option value="">所有想法</option>${from.map(i => `<option value="${i.id}" ${s.idea === i.id ? 'selected' : ''}>${esc(i.title)}</option>`).join('')}</select><input class="field" type="search" data-lab-q placeholder="找变体" aria-label="找变体" value="${esc(s.q)}"><span class="bdgap"></span>
      <button type="button" class="btn sm2" data-lab-open="rank">指标优先级</button><button type="button" class="btn sm2" data-lab-open="all" data-on="${esc(lines4.join())}">${ic('chart', 14)}${some.length ? `画选中的 ${some.length} 条` : '画前几名的曲线'}</button></div>
      <div class="tabbar4">${tableTabs()}<span class="wrap">${wayTabs()}<button type="button" class="btn sm2" data-lab-pick>选指标</button></span></div><div class="labtable labsumtab scroll${head ? ' tabled' : ''}"><table class="ptab"><thead>${head?.top || ''}<tr><th></th><th>变体</th><th><button type="button" data-lab-sort="score" aria-pressed="${s.sort === 'score'}">累计<small> 比对照</small></button></th><th><button type="button" data-lab-sort="step" aria-pressed="${s.sort === 'step'}">本步<small> 比起点</small></button></th>${head?.cells || cols.map(k => sorter(k, nice(k), '')).join('')}<th></th></tr></thead><tbody>${pins}</tbody><tbody>${shown.map(row).join('') || `<tr><td colspan="${cols.length + 5}" class="muted">没有符合的变体</td></tr>`}</tbody></table></div>
      <p class="small muted">${rows.length > shown.length ? `<button type="button" class="link" data-lab-more>还有 ${rows.length - shown.length} 条</button> · ` : ''}<span class="nv top1">蓝底</span>最高，<span class="nv top2">下划线</span>第二。我们的数取${way4() === 'best' ? '主指标最高的那一轮，整行同一轮' : base ? '每次运行后段的平均' : '和对照同轮的平均'}，都是单次运行${gaps4 ? `；格子里的相差比 ${base ? esc(base.label) : '对照'}` : ''}。${scale4()}${quiet > 0 ? `另有 ${quiet} 条没有记 ${esc(nice(main))}，不在表里。` : ''}</p>`;
  }
  // 一条变体能做的事：总览里点 ⋯ 或右键，基线页的表里右键。
  function acts(id, x, y, back) {
    const v = ctx.variants()?.get(id), r = heldBy.get(id), all = sources(), up = bases.get(id), top = control && heldBy.get(control), base = chosen(all), pair = b => () => open({ mode: 'pair', a: r.key, b: b.key, at: 'shared' });
    if (!v) return;
    const record = ['flask', '打开实验记录', () => ctx.openVariant(id)];
    // 还没有指标的也能去看记录，只是没有东西可比。
    if (!r) return ctx.menu([record], x, y, back);
    ctx.menu([record, up && up !== top && ['chart', `和起点 ${up.slug} 逐项对比`, pair(up)], top && top !== r && ['chart', `和对照 ${top.slug} 逐项对比`, pair(top)], base && ['chart', `和基线 ${base.label} 逐项对比`, pair(base)],
      ['plus', ctx.onBoard(id) ? '已在看板' : '放进看板', () => void ctx.putOnBoard(id, lead4), ctx.onBoard(id)], ['flag', '登记为基线', () => ctx.register(r.run_id, best(line(r, lead4), lead4)?.[0]), baselines().some(b => b.run_id === r.run_id)]], x, y, back);
  }
  document.addEventListener('contextmenu', e => {
    if (e.shiftKey || !getSelection().isCollapsed) return;
    const row = e.target.closest?.('[data-lab-row]'), k = !row && e.target.closest?.('[data-lab-focus]')?.dataset.labFocus;
    if (!row && (!k || isTrain(k))) return;
    e.preventDefault(); e.stopPropagation();
    if (row) return acts(row.dataset.labRow, e.clientX, e.clientY, row);
    const f = family(k), now = levelOf(k), many = f !== nice(k), name = f.replace('@K', '');
    ctx.menu([...LEVEL.map(l => ['chart', `${name}${many ? ' 整行' : ''}：${LEVELS[l][0]}`, () => void setLevel(many ? f : k, l), !many && l === now]),
      ...(many ? LEVEL.map(l => ['chart', `只有 ${/@\d+/.exec(nice(k))[0]}：${LEVELS[l][0]}`, () => void setLevel(k, l), l === now]) : []), ['flag', '设为主指标', () => void setMain(k), k === lead4]], e.clientX, e.clientY, e.target.closest('[data-lab-focus]'));
  }, true);
  document.addEventListener('click', e => {
    const d = e.target.closest?.('[data-lab-put],[data-lab-reg],[data-lab-ref]')?.dataset;
    if (!d) return;
    if (d.labPut) void ctx.putOnBoard(d.labPut, lead4);
    else if (d.labReg) ctx.register(d.labReg, d.step === '' ? null : Number(d.step));
    else void ctx.setBaseline(d.labRef || null);
  });
  // 基线页：每条基线被多少变体超过，最好的是谁。
  function beaten(id, all) {
    const b = all.get('b:' + id), y = b && valueAt(b, lead4);
    if (!Number.isFinite(y)) return '';
    const rows = placed().filter(v => heldBy.get(v).run_id !== b.run_id).map(v => [v, valueAt(heldBy.get(v), lead4, pickOf(heldBy.get(v), b))]).filter(x => Number.isFinite(x[1])).sort((p, q) => worse(lead4) ? p[1] - q[1] : q[1] - p[1]);
    const over = rows.filter(x => worse(lead4) ? x[1] < y : x[1] > y).length, first = rows[0];
    return !first ? '' : `${over ? `<b class="up">${over} 个变体超过它</b>` : `${rows.length} 个变体都没有超过它`}，最好 <button type="button" class="link" data-research-variant="${first[0]}">${esc(ctx.variants().get(first[0]).slug)}</button> ${fine(first[1])}（${esc(nice(lead4))}）`;
  }
  // 队列里的一行：和实验记录同一个综合分，再加主指标到现在最好的一次。没有指标时留空。
  function scored(id) {
    const r = heldBy.get(id), top = r && best(line(r, lead4), lead4);
    return !top ? '' : `${gain(id)}<small title="${esc(nice(lead4))} 到现在最好的一次">${esc(nice(lead4))} 最佳 <b class="num">${fine(top[1])}</b> · ${when(r, top[0])}</small>`;
  }
  // 基线页里的好坏都和选中的那条基线比：我们取哪个数由 way4 定，算法和综合分一样。
  const judged = new Map();
  function toChosen(run) {
    const all = sources(), base = chosen(all), r = [...heldBy.values()].find(x => x.run_id === run), key = [run, base?.key, way4(), read4all, parted, ruling().conf.order?.join()].join('|');
    if (!base || !r) return null;
    if (judged.size > 400) judged.clear();
    if (!judged.has(key) || judged.get(key).conf !== ruling().conf) {
      const c = versus({ a: { key: r.key, at: way4() }, b: { key: base.key, at: way4() } }, all), conf = scoring(), q = conf ? rate(c, conf) : { score: null };
      judged.set(key, { conf: ruling().conf, score: q.score, title: q.parts ? q.parts.filter(p => p.n).map(p => kindName(p.kind) + ' ' + points4(Math.round(p.value))).join('、') : '', by: new Map(c.rows.map(x => [plain(x.k), x])) });
    }
    return judged.get(key);
  }
  function chosenScore(run) {
    const g = toChosen(run);
    if (!g || g.score === null) return '<span class="muted">—</span>';
    const tone = g.score >= GREEN ? 'up' : g.score <= -GREEN ? 'down' : 'flat';
    return `<span class="sc4 ${tone}" title="${esc(g.title)}"><b class="num">${points4(g.score)} 分</b></span>`;
  }
  function chosenGap(run, k) { return change4(toChosen(run)?.by.get(plain(k))) }
  // 基线页的表用总览的列和数。
  const columns = plainly => lead4 && placed().length ? heads(lead4, plainly) : [];
  function lateValue(run, k) { const r = [...heldBy.values()].find(x => x.run_id === run); return r ? valueAt(r, find(keysOf(r), k) || k, pickOf(r)) : null }
  // 预期写在开跑之前，对照由服务端算（0025）；这里只排版。
  const stories = new Map();
  function story(vid, mine) {
    const mark = mine.map(r => r.run_id + r.end_reason).join(), old = stories.get(vid), live = mine.some(r => r.live);
    if (!old || old.mark !== mark || Date.now() - old.at > (live || old.failed ? 60000 : 600000)) {
      const now = { mark, at: Date.now(), told: old?.told };
      stories.set(vid, now);
      API.get('/v1/research/variants/' + vid + '/story').then(x => { now.told = Array.isArray(x?.expect) ? x : null }, () => { now.failed = true }).finally(paint);
    }
    return stories.get(vid).told;
  }
  const ROLE = { main: '主指标', target: '目标', locate: '定位', guard: '底线' }, WAY = { up: '变好', down: '变差', flat: '不变', hold: '不变差' };
  const STATE = { met: ['ok', '符合'], missed: ['bad', '不符'], unclear: ['warn', '看不出'], waiting: ['', '等数据'] };
  const LACK = { expect: '开跑前的预期', core: '核心代码', probe: '专项检测', analysis: '分析', decision: '去留决定' };
  const DECIDE = { keep: '保留', drop: '放弃', retest: '补实验再定', combine: '与别的合并' };
  // probe/contact/shuffle/mR_50 → contact：互相打乱后 mR@50 掉多少
  function called(k) {
    const m = /^probe\/([^/]+)\/([^/]+)\/(.+)$/.exec(k);
    if (!m) return nice(k);
    const what = nice(m[3]).replace(/(m?R(?:ecall)?) (\d+)/g, '$1@$2');
    return m[1] + '：' + (WAYS[m[2]] ? `${WAYS[m[2]]}后 ${what} 掉多少` : m[2] === 'pairs' ? `${what} 互相认错` : what);
  }
  function expected(t) {
    if (!t) return '';
    const lack = t.missing.filter(k => LACK[k] && (t.run_id || k === 'expect')), count = k => t.expect.filter(x => x.state === k).length;
    const want = x => [WAY[x.dir], x.min != null && '≥ ' + fine(x.min), x.max != null && '≤ ' + fine(x.max)].filter(Boolean).join('，');
    const moved = x => x.moved ? `<span class="${x.moved.level > 0 ? 'up' : x.moved.level < 0 ? 'down' : 'muted'}" title="${esc(x.moved.label)}">${x.moved.delta > 0 ? '+' : ''}${fine(x.moved.delta)}</span>${x.against === 'parent' ? '' : ` <small class="muted">比 ${esc(x.against)}</small>`}` : '';
    const row = x => `<li title="${esc(x.why || '')}"><span class="rst ${STATE[x.state][0]}">${STATE[x.state][1]}</span><b title="${esc(x.metric)}">${esc(x.label || called(x.metric))}</b><small class="muted">${x.project ? '项目要求' : ROLE[x.role] || '目标'}</small><span>${esc(want(x))}</span><span class="num">${x.value == null ? '' : fine(x.value)} ${moved(x)}</span></li>`;
    const head = t.expect.length ? `<div class="rphead"><b>预期与实际</b>${Object.keys(STATE).filter(count).map(k => `<span>${STATE[k][1]} ${count(k)}</span>`).join('')}${t.decision ? `<span class="tag2">${DECIDE[t.decision.do] || ''}</span>` : ''}${t.late ? '<small class="muted">预期是开跑之后写的，不能当预测</small>' : ''}</div><ul class="rpxp">${t.expect.map(row).join('')}</ul>` : '';
    return `<div class="rpstory">${head}${lack.length ? `<p class="small muted">还缺：${lack.map(k => LACK[k]).join('、')}</p>` : ''}</div>`;
  }
  const HEADS = { module: '模块', loss: '损失', pull: '梯度占比', norm: '梯度大小', against: '最冲突的损失', cosine: '夹角余弦', group: '分组', mean: '平均', n: '样本数', how: '怎么打乱', metric: '指标', normal: '正常', disturbed: '打乱后', drop: '掉了多少', spread: '波动', one: '甲', other: '乙', 'mixed up': '互相认错', 'one as other': '甲认成乙', 'other as one': '乙认成甲', truth: '实际', guess: '认成', share: '占比', name: '项目', value: '数值' };
  const KINDS = { groups: ['分组看', '创新该起作用的那一组，应该涨得更多'], ablate: ['拿掉新输入', '同一权重。掉得越多，说明模型越依赖它；几乎不掉，说明提升来自别处'], pairs: ['容易混的两类', '越低越好'], gradients: ['每个损失在推动哪个模块', '占比是这个模块收到的梯度里来自该损失的部分；夹角余弦为负，说明和那个损失方向相反'], mistakes: ['最常见的认错', ''], values: ['其他数值', ''] };
  const WAYS = { shuffle: '互相打乱', zero: '置零', mean: '换成平均值' };
  function probes(t) {
    const cell = (v, c, was) => `<td class="${typeof v === 'number' ? 'num r' : ''}">${typeof v === 'number' ? fine(v) : esc(c === 'how' ? WAYS[v] || v : c === 'metric' ? nice(v) : v ?? '—')}${typeof v === 'number' && typeof was === 'number' && c !== 'n' ? ` <small class="muted">上一版 ${fine(was)}</small>` : ''}</td>`;
    // 同一行：文字的那几格都相同。
    const id = row => row.filter(v => typeof v === 'string').join('\u0000');
    return t.probes.map(p => { const before = new Map(p.before.map(r => [id(r), r])); return `<section class="rpprobe"><h4>${esc(p.name)} · ${KINDS[p.kind]?.[0] || esc(p.kind)}${Number.isInteger(p.step) ? ` <small class="muted">第 ${p.step} 轮</small>` : ''}</h4>${KINDS[p.kind]?.[1] || p.meta.note ? `<p class="small muted">${esc([KINDS[p.kind]?.[1], p.meta.note].filter(Boolean).join('。'))}</p>` : ''}<div class="labtable scroll"><table class="ptab"><thead><tr>${p.columns.map(c => `<th>${esc(HEADS[c] || c)}</th>`).join('')}</tr></thead><tbody>${p.rows.map(r => `<tr>${r.map((v, i) => cell(v, p.columns[i], before.get(id(r))?.[i])).join('')}</tr>`).join('')}</tbody></table></div></section>` }).join('');
  }
  const coreCode = t => t.core.map(c => `<section class="rpcore"><h4><code>${esc(c.name)}</code> <small class="muted">${esc(c.file)}:${Number(c.line)}${c.compared ? '，和上一版对照' : ''}</small></h4>${c.what ? `<p>${esc(c.what)}</p>` : ''}<pre>${c.lines.map(([m, l]) => m === '+' ? `<ins>${esc(l) || ' '}</ins>` : m === '-' ? `<del>${esc(l) || ' '}</del>` : `<span>${esc(l) || ' '}</span>`).join('')}</pre></section>`).join('');
  function said(t) {
    const item = (k, v) => v ? `<dt>${k}</dt><dd class="rpsaid">${esc(v)}</dd>` : '';
    return `<dl class="xdl">${item('假设', t.hypothesis)}${item('决定', t.decision && [DECIDE[t.decision.do], t.decision.why].filter(Boolean).join('：'))}</dl>`;
  }
  // 一张图看全部指标：同类放一起，只差 @K 的在一行，颜色是好坏和幅度，数字是变了多少。点一格，下面的曲线换成它。
  function overview(r, up, c) {
    const every = c.test.filter(m => m.lv !== null), by = new Map(every.map(m => [m.k, m])), rated = every.filter(m => m.k === c.main || !minor(m.k)), count = way => rated.filter(m => Math.sign(m.lv) === way).length;
    const cell = m => `<button type="button" class="lvc ${lvClass(m.lv)}${m === c.focus ? ' sel' : ''}" data-lab-focus="${esc(m.k)}" title="${esc(nice(m.k))}：${fine(m.y)} → ${fine(m.x)}，${lvName(m.lv)} ${pct(m)}。${why(m)}"><small>${esc(/@\d+/.exec(nice(m.k))?.[0] || '')}</small>${gap(m)}</button>`;
    const block = rows => `<div class="rpmap">${tree(rows.map(m => m.k), c.main).map(([at, fs]) => `<section aria-label="${esc(at)}">${fs.map(([name, ks]) => `<div${ks.some(k => levelOf(k) === 'key') ? ' class="key"' : ''}><span title="${esc(name)}">${esc(name.replace('@K', '').trim())}</span><div>${ks.map(k => cell(by.get(k))).join('')}</div></div>`).join('')}</section>`).join('')}</div>`;
    return !every.length ? '' : `<div class="rphead"><b>全部指标比 ${esc(up.slug)}</b><span class="up">${count(1)} 升</span><span class="down">${count(-1)} 降</span><span class="muted">${count(0)} 持平</span><small class="muted">${String(c.sa) === String(c.sb) ? when(r, c.sa) : `${when(r, c.sa)}，对它的${when(up, c.sb)}`}</small></div>
      ${block(rated)}${folded(every.filter(m => !rated.includes(m)), block)}`;
  }
  function page(host) {
    if (hosts.has(host)) return;
    const vid = host.dataset.runPage;
    if (!pages.has(vid)) pages.set(vid, { mode: 'page', vid, q: '' });
    const s = pages.get(vid); s.html = '';
    host.replaceChildren(); bind(host, s);
  }
  // 综合分（0024 §3.2）：排好的几类指标，越靠前占得越多；一类里平均类的指标多算几倍。
  // 每项按九级折成 -100 到 100，再加权平均。门槛那一项没有超过要求时不算分。
  const GREEN = 10, isMean = once(k => /(^|[\s/])(mean\b|m(?=R|AP|IoU|F1|Acc))/i.test(nice(k))), inKind = (k, kind) => kindOf(k).toLowerCase() === kind.toLowerCase();
  // 一个平均值由哪些部分组成（SDK 的 mantle.parts）：各部分的值和样本数，运行自己报的，这里不认识任何名字。
  const made = new Map(), wanted = new Map();
  let parted = 0;
  function partsOf(src, key) {
    const id = src.run_id + '|' + key, old = made.get(id);
    if ((!old || !old.busy && src.live && Date.now() - old.at > 60000) && !wanted.has(id)) {
      if (!wanted.size) queueMicrotask(readParts);
      wanted.set(id, [src.run_id, key]);
    }
    return old?.rows;
  }
  async function readParts() {
    const all = [...wanted]; wanted.clear();
    for (const [id] of all) made.set(id, { ...made.get(id), busy: true, at: Date.now() });
    for (const key of new Set(all.map(x => x[1][1]))) {
      const mine = all.filter(x => x[1][1] === key);
      for (let i = 0; i < mine.length; i += 40) {
        const some = mine.slice(i, i + 40), found = new Map();
        try {
          for (const t of await API.get('/v1/research/results?scope=' + encodeURIComponent(ctx.scope()) + '&key=' + encodeURIComponent('parts/' + key) + some.map(x => '&run_id=' + x[1][0]).join(''))) { if (!found.has(t.run_id)) found.set(t.run_id, []); found.get(t.run_id).push(t.payload) }
          for (const [id, [run]] of some) made.set(id, { at: Date.now(), rows: found.get(run) || [] });
        } catch { for (const [id] of some) made.set(id, { at: Date.now(), rows: made.get(id)?.rows || [] }) }
      }
    }
    parted++; paint();
  }
  // 样本太少的部分，一次对错就让平均值跳一大截。这次运行里它对过，就按它最好的一次算在门槛上。
  function rescue(src, g) {
    const tables = src.kind === 'run' ? partsOf(src, find(keysOf(src), g.key) || g.key) : [];
    if (!tables) return { add: 0, small: '', held: '正在读取分项' };
    const few = new Map();
    for (const t of tables) for (const [name, value, n] of t.rows || []) if (n <= g.few && Number.isFinite(value)) { const was = few.get(name); few.set(name, { n, best: Math.max(was?.best ?? 0, value), of: t.meta?.total || t.rows.length }) }
    const right = [...few].filter(([, p]) => p.best > 0), names = list => list.slice(0, 3).map(([name, p]) => `${name} ${p.n} 个样本`).join('、') + (list.length > 3 ? ` 等 ${list.length} 类` : '');
    return { add: right.reduce((n, [, p]) => n + p.best / p.of, 0), small: names(right), held: !tables.length ? '没有分项记录，不补分' : few.size && !right.length ? `${names([...few])}，没有对过，不补分` : '' };
  }
  function rate(c, conf) {
    let sum = 0, full = 0;
    const parts = conf.order.map((kind, i) => {
      const rows = c.test.filter(r => r.lv !== null && inKind(r.k, kind) && levelOf(r.k, conf) !== 'off'), of = rows.map(r => (isMean(r.k) ? conf.mean || 1 : 1) * LEVELS[levelOf(r.k, conf)][1]), all = of.reduce((n, w) => n + w, 0);
      if (!all) return { kind, n: 0 };
      const value = rows.reduce((n, r, at) => n + r.lv * 25 * of[at], 0) / all, weight = conf.weights ? conf.weights[i] || 0 : conf.order.length - i;
      sum += value * weight; full += weight;
      return { kind, n: rows.length, value, weight };
    });
    for (const p of parts) p.share = p.n ? p.weight / full : 0;
    const g = conf.gate, x = g ? c.rows.find(r => plain(r.k) === plain(g.key))?.x : null;
    const { add, small, held } = g?.few ? rescue(c.a, g) : { add: 0, small: '', held: '' };
    return { score: full ? Math.round(sum / full) : null, parts, gate: g && { ...g, name: g.label || nice(g.key), x, add, small, held, open: Number.isFinite(x) && x + add > g.min } };
  }
  // 按比例凑成合计 100 的整数，每类至少 1。
  function whole(list) {
    const sum = list.reduce((n, x) => n + x, 0) || 1, raw = list.map(x => x / sum * 100), out = raw.map(x => Math.max(1, Math.floor(x))), by = raw.map((x, i) => i).sort((a, b) => raw[b] % 1 - raw[a] % 1);
    for (let left = 100 - out.reduce((n, x) => n + x, 0), i = 0; left; i++) { if (left > 0) { out[by[i % by.length]]++; left-- } else { out[out.indexOf(Math.max(...out))]--; left++ } }
    return out;
  }
  const byPlace = n => whole(Array.from({ length: n }, (_, i) => n - i));
  const judge = q => q.gate && !q.gate.open ? 'gate' : q.score === null ? 'none' : q.score >= GREEN ? 'up' : 'flat';
  const points = n => (n > 0 ? '+' : '') + n;
  const short = g => Number.isFinite(g.x) ? `${g.name} ${fine(g.x)}${g.add ? `，补 ${fine(g.add)} 仍` : '，'}未过 ${fine(g.min)}${g.held ? `（${g.held}）` : ''}` : `没有 ${g.name}`;
  // 靠补的分过线时要写出来，不让人以为它自己就过了。
  const helped = g => g?.open && g.x <= g.min ? `${g.name} ${fine(g.x)}，补 ${fine(g.add)} 后过 ${fine(g.min)}（${g.small}）` : '';
  // 没有排过优先级时：主指标的变化超出平时波动，而且变好的项数是变差的一倍半以上。
  // 两个分（0024 §2.6）：gains 是本步，比这次改动的起点；totals 是累计，比全项目同一个对照，用来排名。
  const gains = new Map(), totals = new Map(), pairs = new Map(), starts = new Map();
  // 只换种子的重复：同一个想法里，去掉末尾的 -s2021 之后同名。
  const seedOf = v => /-s(?:eed)?(\d+)$/.exec(v.slug)?.[1], stem = v => v.slug.replace(/-s(?:eed)?\d+$/, ''), isRepeat = (v, p) => !!p && v.idea_id === p.idea_id && stem(v) === stem(p) && seedOf(v) !== seedOf(p);
  // 起点：登记的那一版；自己只是换了种子时，取被重复的那条的起点。
  function startOf(v, vs) {
    const seen = new Set([v.id]);
    let p = vs.get(v.parent_id);
    while (p && isRepeat(v, p) && !seen.has(p.id)) { seen.add(p.id); p = vs.get(p.parent_id) }
    return p && !seen.has(p.id) ? p : null;
  }
  // 拿来比的那一条：起点有同种子的重复就用它；起点没有指标时往上一版找。
  function pairOf(v, vs, has) {
    const seen = new Set([v.id]);
    for (let p = startOf(v, vs); p && !seen.has(p.id); p = startOf(p, vs)) {
      seen.add(p.id);
      const twin = seedOf(v) && seedOf(v) !== seedOf(p) && [...vs.values()].find(x => x.id !== v.id && isRepeat(x, p) && seedOf(x) === seedOf(v) && has(x.id));
      if (twin) return twin.id;
      if (has(p.id)) return p.id;
    }
    return null;
  }
  const startRun = r => heldBy.get(starts.get(r.variant_id)) || (r.parent_id ? newest(ofVariant(r.parent_id)) : undefined);
  // 运行按想法轮着读：某个想法下面有几百条时，别的想法和对照也读得到。
  let loading = 0;
  function fairly() {
    const seen = new Map(), out = [];
    // 后台任务不是实验：不读，也不打分。
    for (const v of ctx.variants?.()?.values() || []) { if (ctx.side?.(v.idea_id)) continue; const n = seen.get(v.idea_id) || 0; seen.set(v.idea_id, n + 1); out.push([n, v.id]) }
    return out.sort((a, b) => a[0] - b[0]).map(x => x[1]);
  }
  async function loadAll() {
    loading++;
    const state = ctx.project(), ids = fairly().slice(0, 500), parts = [];
    while (ids.length) parts.push(ids.splice(0, 50));
    try { if (state) await Promise.all(parts.map(part => ctx.loadRuns(state, part))) } finally { loading--; paint() }
  }
  // 每条变体和谁比；control 是没有上一版可比时用的那条。
  const bases = new Map();
  let control = null, weighed = null, ruled = null, counted4 = null, heldBy = new Map(), lead4 = '';
  // 一次运行和对照比的结果。同轮验证不到三次时只算初步方向。
  function assess(a, b, all, conf) {
    const c = versus({ a: { key: a.key, at: way4() }, b: { key: b.key, at: way4() } }, all), lead = c.rows.find(r => r.k === c.main), both = shared(a, b, c.main);
    if (both === null || !lead || lead.lv === null) return null;
    const up = c.told.filter(r => r.lv > 0).length, down = c.told.filter(r => r.lv < 0).length, early = !Array.isArray(both), g = { a, b, c, up, down, lead, at: when(a, c.sa) };
    if (conf) { const q = rate(c, conf), state = judge(q); return state === 'none' ? null : { ...g, ...q, state: early ? 'early' : state, tone: q.score >= GREEN ? 'up' : q.score <= -GREEN ? 'down' : 'flat' } }
    const tone = lead.lv > 0 && up > down * 1.5 ? 'up' : lead.lv < 0 && down > up * 1.5 ? 'down' : 'flat';
    return { ...g, state: early ? 'early' : tone, tone };
  }
  function weigh(all) {
    const vs = ctx.variants?.();
    if (!vs?.size) { counted4 = null; heldBy = new Map(); for (const m of [pairs, bases, totals, starts]) m.clear(); control = null; return gains.clear() }
    if (weighed !== vs) { weighed = vs; void loadAll() }
    const of = new Map(fairly().map(id => [id, []])), held = new Map(), under = new Map();
    for (const r of all.values()) if (r.kind === 'run' && !r.side) { if (!of.has(r.variant_id)) of.set(r.variant_id, []); of.get(r.variant_id).push(r) }
    // 刚起的运行还没有指标时看它前面的。
    for (const [id, rows] of of) {
      const first = newest(rows);
      if (!first) continue;
      for (const r of [first, ...rows.filter(x => x !== first)].slice(0, 3)) {
        const d = data.get(r.run_id);
        if (!d?.busy) void read(r.run_id);
        if (d?.keys?.length) { held.set(id, r); break }
        if (!d?.keys && !d?.failed) break;
      }
    }
    // 有两条能比的才需要主指标；读不到时不反复问。
    if (held.size > 1 && ruled !== vs) { ruled = vs; void loadSpec(); void loadCommon() }
    if (!specs.get(ctx.scope()) || !common()) { counted4 = null; totals.clear(); return gains.clear() }
    // 曲线、分项、设置和运行都没变，上次算的就还对。
    const now = [vs, way4(), read4all, parted, specs.get(ctx.scope()), common(), [...held].map(([id, r]) => id + r.run_id + r.end_reason).join()];
    if (counted4?.every((x, i) => x === now[i])) return;
    counted4 = now; heldBy = held; queueMicrotask(() => ctx.ranked?.());
    const main = lead4 = primary([...held.values()]), has = id => held.has(id) && line(held.get(id), main).length > 0;
    const above = v => { const up = []; for (let p = vs.get(v.parent_id); p && !up.includes(p); p = vs.get(p.parent_id)) up.push(p); return up };
    for (const v of vs.values()) { const top = above(v).at(-1); if (top) under.set(top.id, (under.get(top.id) || 0) + 1) }
    control = [...under].filter(([id]) => has(id)).sort((a, b) => b[1] - a[1])[0]?.[0] || null;
    const conf = scoring();
    for (const m of [gains, totals, pairs, bases, starts]) m.clear();
    for (const v of vs.values()) {
      // 好坏看本步，排名看累计。没登记起点，或和起点没有同轮可比时，本步只好用累计，并写明。
      const from = pairOf(v, vs, has), run = has(v.id) && held.get(v.id);
      if (from) starts.set(v.id, from);
      if (v.id === control) continue;
      const total = run && control && assess(run, held.get(control), all, conf), own = from === control ? total : run && from && assess(run, held.get(from), all, conf), g = own || total;
      const base = own ? from : control || from;
      if (!base || base === v.id) continue;
      bases.set(v.id, held.get(base));
      if (!g) continue;
      gains.set(v.id, { ...g, loose: !own });
      totals.set(v.id, total || g);
      if ((total || g).state !== 'early') pairs.set(v.id, { slug: v.slug, c: (total || g).c });
    }
  }
  const gainTitle = g => `${g.parts ? `${g.state === 'gate' ? short(g.gate) + '，不算分' : '综合分 ' + points(g.score) + (helped(g.gate) && '，' + helped(g.gate))}。各类：${g.parts.filter(p => p.n).map(p => p.kind + ' ' + points(Math.round(p.value))).join('、')}。` : ''}比 ${g.b.slug}：${nice(g.lead.k)} ${fine(g.lead.y)} → ${fine(g.lead.x)}，${why(g.lead)}；${g.up} 项变好、${g.down} 项变差。${g.at}。单次运行的结果，还不能算成立`;
  // 好坏都标：绿是提升，红是变差，灰是差不多；没过门槛的和只有初步方向的另写。
  const SAID = { up: '综合提升', down: '综合变差', flat: '综合持平' }, EARLY = { up: '初步看好', down: '初步看差', flat: '初步持平' };
  const nameOf = g => g.state === 'early' ? EARLY[g.tone] : g.state === 'gate' && g.tone !== 'down' ? '未过门槛' : SAID[g.tone];
  // 'i:' 开头的是想法：写它下面有几个。
  function gain(key) {
    const g = gains.get(key);
    if (g) {
      const kind = g.state === 'early' ? 'labearly ' + g.tone : g.state === 'gate' && g.tone !== 'down' ? 'labgate' : { up: 'labgain', down: 'labbad', flat: 'labquiet' }[g.tone];
      return `<span class="${kind}" title="${esc(gainTitle(g))}">${nameOf(g)} <b class="num">${g.parts ? points(g.score) + ' 分' : arrow(g.lead.d) + gap(g.lead)}</b></span>${aside(key, g)}`;
    }
    if (key === control && bases.size) return '<span class="labquiet" title="累计分都从它算起">对照</span>';
    if (!key.startsWith('i:')) return '';
    const mine = [...gains].filter(([id]) => ctx.variants()?.get(id)?.idea_id === key.slice(2)).map(x => x[1]), up = mine.filter(x => x.state === 'up').length, down = mine.filter(x => x.state !== 'early' && x.tone === 'down').length;
    return (up ? `<span class="labgain">${up} 个综合提升</span>` : '') + (down ? `<span class="labbad">${down} 个综合变差</span>` : '');
  }
  // 分数后面的小字：本步比谁，累计多少。起点就是对照时两个数相同，不重复写。
  const totalText = (g, t) => !t || t.b.key === g.b.key ? '' : t.parts ? `累计 ${points(t.score)}` : `累计 ${gap(t.lead)}`;
  function aside(key, g) {
    const v = ctx.variants?.()?.get(key);
    if (g.loose) return `<small class="labfrom">${v?.parent_id ? '起点没有指标' : '没写起点'}，比的是对照</small>`;
    const said = [startOf(v, ctx.variants()) && isRepeat(v, ctx.variants().get(v.parent_id)) && '重复', g.b.variant_id !== control && '比 ' + g.b.slug, totalText(g, totals.get(key))].filter(Boolean).join(' · ');
    return said && `<small class="labfrom">${esc(said)}</small>`;
  }
  // 来路：从最早的一版到这条，每一步各涨了多少，点开就是那一条。
  function way(vid) {
    const vs = ctx.variants?.(), list = [], v = vs?.get(vid);
    for (let p = v; p && !list.includes(p); p = startOf(p, vs)) list.unshift(p);
    if (list.length < 2) return '';
    const mark = x => { const g = gains.get(x.id), r = heldBy.get(x.id); return g && !g.loose ? `<b class="${g.tone}" title="${esc(gainTitle(g))}">${g.parts ? points(g.score) : gap(g.lead)}</b>` : x.id === control ? '<small>对照</small>' : `<small>${r ? '' : '没有指标'}</small>` };
    const node = x => { const r = heldBy.get(x.id), top = r && best(line(r, lead4), lead4), text = `<span>${esc(x.slug)}</span>${mark(x)}${top ? `<small title="${esc(nice(lead4))} 最佳">${fine(top[1])}</small>` : ''}`; return x.id === vid ? `<li aria-current="true"><div>${text}</div></li>` : `<li><button type="button" data-research-variant="${x.id}" title="${esc(x.title)}">${text}</button></li>` };
    const cut = list.length > 7 ? list.length - 6 : 0;
    return `<div class="rpway"><b>来路</b><ol>${node(list[0])}${cut ? `<li class="muted">中间 ${cut} 步</li>` : ''}${list.slice(1 + cut).map(node).join('')}</ol><small class="muted">每一步的分只算比前一步多出来的；小字是 ${esc(nice(lead4))} 最佳</small></div>`;
  }
  // 看的是算分的那一次才写分。
  const gain4 = r => gains.get(r.variant_id)?.a.key === r.key || r.variant_id === control ? gain(r.variant_id) : '';
  const chips = q => q.parts.filter(p => p.n).map(p => { const n = Math.max(-4, Math.min(4, Math.round(p.value / 25))); return `<span class="lvc ${lvClass(n)}" title="${p.n} 项，占 ${Math.round(p.share * 100)}%">${esc(kindName(p.kind))} ${points(Math.round(p.value))}</span>` }).join('');
  const quietBox = (name, text) => `<div class="rpgain flat"><b>${name}</b><span>${text}</span></div>`;
  // 累计：和全项目同一个对照比，各条变体之间排名用它。看旧的一次运行时另算那一次的。
  function sumBox(g) {
    const top = control && heldBy.get(control), held = totals.get(g.a.variant_id), t = !top || top.key === g.b.key ? null : held?.a.key === g.a.key ? held : assess(g.a, top, sources(), scoring());
    return t ? `<span class="rpsum" title="${esc(gainTitle(t))}">累计 <b class="num">${t.parts ? points(t.score) + ' 分' : gap(t.lead)}</b> <small>比对照 ${esc(t.b.slug)}，含前面各步</small></span>` : '';
  }
  // 比的是谁：起点、起点的同种子重复，还是没有起点只好比对照。
  function whom(g) {
    const vs = ctx.variants(), v = vs.get(g.a.variant_id), p = v && startOf(v, vs), b = vs.get(g.b.variant_id);
    if (g.loose || !p) return p ? `和起点 ${p.slug} 没有同一轮可比，先比 ${g.b.slug}` : `没写起点，先比对照 ${g.b.slug}`;
    if (b?.id === p.id) return `比起点 ${p.slug}${seedOf(v) && seedOf(p) && seedOf(v) !== seedOf(p) ? '（种子不同）' : ''}`;
    return isRepeat(b, p) ? `比 ${b.slug}（起点 ${p.slug} 的同种子重复）` : `起点 ${p.slug} 没有指标，比更早的 ${b?.slug || g.b.slug}`;
  }
  function verdictBox(g) {
    const say = g.parts ? `<b class="num">${points(g.score)} 分</b>` : '', gate = g.state === 'gate' ? short(g.gate) + (g.tone === 'down' ? '' : '，过线后才算这个分') : helped(g.gate);
    return `<div class="rpgain ${g.state === 'gate' && g.tone !== 'down' ? 'gate' : g.tone}${g.state === 'early' ? ' early' : ''}"><b>${nameOf(g)}</b>${say}<span>${esc(whom(g))}：${esc(nice(g.lead.k))} ${step(g.lead)}，${g.up} 项变好、${g.down} 项变差</span>${gate ? `<small>${esc(gate)}</small>` : ''}${g.parts ? `<div class="rpparts">${chips(g)}</div>` : ''}${sumBox(g)}${g.loose && !ctx.variants().get(g.a.variant_id)?.parent_id ? '<button type="button" class="btn sm2" data-research-edit="variant-start">补上起点</button>' : ''}<small>${esc(g.at)} · ${g.state === 'early' ? '同轮验证不到 3 次，只是初步方向' : '单次运行，还不能算成立'}</small><span class="rpgo"><button type="button" class="btn sm2" data-lab-open="rank">指标优先级</button><button type="button" class="btn sm2" data-lab-open="pair" data-at="${way4()}" data-a="${esc(g.a.key)}" data-b="${esc(g.b.key)}">逐项对比</button></span></div>`;
  }
  // 每次运行都有一块；给不出好坏时写清为什么。看旧的一次运行时，算的是那一次。
  function verdictOf(r, all) {
    if (!keysOf(r).length) return quietBox('没有打分', r.live ? '还没有验证指标，第一次验证后开始比。' : '这次运行没有记录验证指标，没法和对照比。');
    if (r.variant_id === control && bases.size) return quietBox('对照', '累计分都从它算起，它自己不打分。');
    const b = bases.get(r.variant_id), held = gains.get(r.variant_id);
    if (b) { const g = held?.a.key === r.key ? held : assess(r, b, all, scoring()); return g ? verdictBox({ loose: held?.loose ?? !starts.has(r.variant_id), ...g }) : quietBox('没有打分', `和 ${esc(b.slug)} 没有同一轮的主指标，没法比。`) }
    const wait = loading || specs.get(ctx.scope()) === null || common() === null || [...data.values()].some(d => d.busy);
    return wait ? quietBox('正在打分', '正在读取对照的指标…') : quietBox('没有打分', '这个项目里还没有可以比的对照。');
  }

  // 指标优先级：拖动或用箭头排，右边马上看到各变体按这个顺序得几分，保存后才生效。
  const rankings = new Set();
  // host：设置里的那一页，只排所有项目共用的；没有 host 时是自己的窗口，能看到本项目的得分。
  function rank(host) {
    if (!host) document.querySelector('.rankwin')?.remove();
    const box = Object.assign(document.createElement('section'), { className: host ? 'rankpage' : 'bdwin rankwin', tabIndex: -1 }), scope = ctx.scope(), uid = ctx.uid();
    let conf = null, saving = false, dragged = null, mine = false, first = [];
    box.setAttribute('role', host ? 'region' : 'dialog'); box.setAttribute('aria-label', '指标优先级');
    box.innerHTML = `${host ? '' : `<header tabindex="0" title="按住拖动">${ic('chart', 16)}<b>指标优先级</b><span class="bdgap"></span><button type="button" class="iconbtn" data-rank-close aria-label="关闭">${ic('x', 16)}</button></header>`}<div class="rankbody scroll"></div>`;
    (host || document.body).append(box); if (!host) box.style.zIndex = ++top;
    const put = host ? null : movable(box, 'header', () => {}), body = box.querySelector('.rankbody');
    const close = () => { rankings.delete(again); box.remove() }, gone = () => !box.isConnected || ctx.uid() !== uid || !host && ctx.scope() !== scope;
    const copy = x => JSON.parse(JSON.stringify(x));
    const known = () => { const seen = new Set(), here = [...pairs.values()].flatMap(p => p.c.test.map(r => r.k)); return [...here, ...host || !here.length ? logged.get(uid) || [] : []].filter(k => !isTrain(k) && !k.startsWith('probe/') && common4(k) && !seen.has(plain(k)) && seen.add(plain(k))) };
    // 一类里有哪些：只差 @K 的一行，整行定档；点一项的原名单独换档。刚打开时不计分的排在后面，改了不跳位置。
    const unfolded = new Set(), stood = new Map();
    function members(kind, keys) {
      const own = keys.filter(k => inKind(k, kind)).sort((a, b) => plain(a).localeCompare(plain(b), 'en', { numeric: true })), rows = new Map();
      for (const k of own) { const f = family(k); rows.set(f, [...rows.get(f) || [], k]) }
      for (const [f, ks] of rows) if (!stood.has(f)) stood.set(f, Math.min(...ks.map(k => LEVEL.indexOf(levelOf(k, conf)))) === 3);
      const html = [...rows].sort((a, b) => stood.get(a[0]) - stood.get(b[0])).map(([f, ks]) => {
        const lv = ks.map(k => levelOf(k, conf)), same = lv.every(x => x === lv[0]), name = f.replace('@K', '').trim();
        return `<div class="rankfam ${same ? lv[0] : ''}"><strong>${esc(name)}${isMean(f) && (conf.mean || 1) !== 1 ? `<small title="平均类指标">×${conf.mean}</small>` : ''}</strong><div class="seg2" role="group" aria-label="${esc(name)} 的重要度">${LEVEL.map(l => `<button type="button" data-rank="lv:${l}:${esc(f)}" aria-pressed="${same && lv[0] === l}">${LEVELS[l][0]}</button>`).join('')}</div><p>${ks.map((k, i) => `<button type="button" data-rank="one:${esc(k)}" class="${lv[i]}" title="${LEVELS[lv[i]][0]}，点一下只给这一项换档"><code>${esc(k)}</code>${same ? '' : `<small>${LEVELS[lv[i]][0]}</small>`}</button>`).join('')}</p></div>`;
      }).join('');
      return { n: own.filter(k => levelOf(k, conf) !== 'off').length, less: own.filter(k => levelOf(k, conf) === 'minor').length, html: html || '<p>最近的实验里没有这一类指标</p>' };
    }
    const total = () => Math.round(conf.weights.reduce((n, w) => n + w, 0) * 10) / 10, right = () => !conf.weights || conf.weights.every(w => w > 0 && w <= 100) && total() === 100;
    function sumLine() {
      if (!conf.weights) return '<span>现在按名次自动分，可以直接改数字</span>';
      const off = Math.round((100 - total()) * 10) / 10;
      return `<span class="${right() ? '' : 'bad'}">${conf.weights.every(w => w > 0 && w <= 100) ? `合计 ${total()}%${off > 0 ? `，还差 ${off}%` : off < 0 ? `，多了 ${-off}%` : ''}` : '每一类要在 0 到 100 之间；不要的点右边的叉'}</span>${right() ? '' : '<button type="button" class="link" data-rank="fill">按比例凑满 100%</button>'}<button type="button" class="link" data-rank="auto">按名次自动分</button>`;
    }
    // 从大到小放，名次和占比总是一致。
    function settle() {
      if (!conf.weights) return;
      const by = conf.order.map((k, i) => [k, conf.weights[i]]).sort((a, b) => b[1] - a[1]);
      conf.order = by.map(x => x[0]); conf.weights = by.map(x => x[1]);
    }
    const preview = () => { const rows = [...pairs.values()].map(p => ({ slug: p.slug, q: rate(p.c, conf) })).sort((a, b) => (judge(a.q) === 'gate') - (judge(b.q) === 'gate') || (b.q.score ?? -999) - (a.q.score ?? -999)); return rows.map(({ slug, q }) => { const state = judge(q); return `<li class="${state === 'flat' && q.score <= -GREEN ? 'down' : state}"><code>${esc(slug)}</code><b class="num">${state === 'gate' ? '不算分' : q.score === null ? '—' : points(q.score) + ' 分'}</b><small class="muted">${state === 'gate' ? `${esc(short(q.gate))}；过线后 ${points(q.score ?? 0)}` : [state === 'up' ? '标绿' : q.score <= -GREEN ? '标红' : '', esc(helped(q.gate))].filter(Boolean).join(' · ')}</small></li>` }).join('') || '<li class="muted">还没有能和对照比的变体</li>' };
    function show() {
      if (gone()) return close();
      const said = host ? {} : specs.get(scope), all = common();
      if (!said || !all || !logged.get(uid) && !pairs.size) { body.innerHTML = uiState('loading', '正在读取排序…', { lines: 4 }); return }
      const keys = known(), kinds = byName(keys, '').map(x => x[0]).filter(x => x !== '训练' && x !== '其他');
      if (!conf) { mine = !!said.spec?.score?.order; conf = copy((host ? all.score : scoring()) || { order: kinds.slice(0, 20), mean: 2, ...(said.spec?.score?.gate ? { gate: said.spec.score.gate } : {}) }); first = [...conf.order]; if (host) for (const k of [...kinds, ...conf.order]) unfolded.add(k.toLowerCase()) }
      if (!conf.order.length && !kinds.length) { conf = null; body.innerHTML = uiState('empty', '还没有可以排的指标', { icon: 'chart', hint: host ? '先打开一个有实验的科研项目，在实验记录里点「指标优先级」排一次，之后就能在这里改。' : '有变体能和对照比之后，这里会列出各类指标。' }); return }
      const n = conf.order.length, shares = conf.weights || byPlace(n), pool = [...kinds, ...all.score?.order || [], ...first].filter((k, i, a) => a.findIndex(x => x.toLowerCase() === k.toLowerCase()) === i), rest = pool.filter(k => !conf.order.some(o => o.toLowerCase() === k.toLowerCase())), gate = conf.gate?.key || '';
      const options = keys.some(k => plain(k) === plain(gate)) || !gate ? keys : [gate, ...keys];
      const at = document.activeElement?.closest?.('.rankwin') && document.activeElement.dataset.rank;
      body.innerHTML = `${host ? '' : `<div class="rankfor"><div class="seg2" role="group" aria-label="这份排序用在哪"><button type="button" data-rank="for:all" aria-pressed="${!mine}">所有项目</button><button type="button" data-rank="for:mine" aria-pressed="${mine}">只用于本项目</button></div><small class="muted">${mine ? '本项目单独排，不影响别的项目' : '改了以后，没有单独排过的项目都跟着变'}</small></div>`}<div class="rankcols${host ? ' one' : ''}"><div><div class="ranktop"><h4>每一类占多少</h4><div class="ranksum" data-rank-sum>${sumLine()}</div></div><ol class="rankorder">${conf.order.map((k, i) => `<li draggable="true" data-i="${i}"><span class="rankgrip" aria-hidden="true">⠿</span><b>${esc(k)}</b><label class="ranknum"><input class="num" type="number" min="1" max="100" step="1" data-rank-share="${i}" aria-label="${esc(k)} 占百分之几" value="${shares[i]}"><i>%</i></label><button type="button" class="iconbtn sm" data-rank="up:${i}" aria-label="${esc(k)} 上移" ${i ? '' : 'disabled'}>${ic('chevU', 14)}</button><button type="button" class="iconbtn sm" data-rank="down:${i}" aria-label="${esc(k)} 下移" ${i < n - 1 ? '' : 'disabled'}>${ic('chevD', 14)}</button><button type="button" class="iconbtn sm" data-rank="drop:${i}" aria-label="${esc(k)} 不计分" title="不计分" ${n > 1 ? '' : 'disabled'}>${ic('x', 13)}</button>${fold(k, keys)}</li>`).join('')}</ol>
        ${rest.length ? `<div class="rankrest"><span>不计分</span>${rest.map(k => `<button type="button" data-rank="add:${esc(k)}" title="加进来计分">${ic('plus', 12)}${esc(k)}</button>`).join('')}</div><div class="rankoff">${rest.map(k => fold(k, keys, true)).join('')}</div>` : ''}
      </div>${host ? '' : `<div><h4>本项目按这个顺序的累计分</h4><ol class="rankscore" data-rank-preview>${preview()}</ol></div>`}</div>
      <h4>计分规则</h4><div class="rankrules">
        <div><span><b>平均类指标</b><small>同一类里，平均值比总体值多算几倍</small></span><div class="seg2" role="group" aria-label="平均类指标算几倍">${[...new Set([1, 1.5, 2, 3, conf.mean || 1])].sort((a, b) => a - b).map(x => `<button type="button" data-rank="mean:${x}" aria-pressed="${x === (conf.mean || 1)}">${x} 倍</button>`).join('')}</div></div>
        ${host ? '' : `<div><span><b>门槛</b><small>只用于本项目：这一项超过了才开始算分</small></span><div><select class="field" data-rank-gate aria-label="门槛指标"><option value="">不设门槛</option>${options.filter(k => !isTrain(k)).map(k => `<option value="${esc(k)}" ${plain(k) === plain(gate) ? 'selected' : ''}>${esc(nice(k))}</option>`).join('')}</select>${gate ? `<label class="ranknum"><i>大于</i><input class="num" type="number" step="any" data-rank-min aria-label="门槛" value="${conf.gate.min}"></label>` : ''}</div></div>`}
        ${gate && !host ? `<div><span><b>样本很少的类别</b><small>这次运行里对过一次，门槛上就按对算；填 0 不补</small></span><div><label class="ranknum"><i>不超过</i><input class="num" type="number" min="0" max="1000" step="1" data-rank-few aria-label="样本不超过几个的类别可以补分" value="${conf.gate.few || 0}"><i>个样本</i></label></div></div>` : ''}
      </div>
      <p class="ranknote">本步和这次改动的起点比，累计和项目对照比，都取两边同轮的平均。每项按它平时的波动折成 -100 到 100 分，再按占比平均，${GREEN} 分以上标绿。一类里重点算 2 倍，一般 1 倍，次要 0.25 倍；次要和不计分的不算进「几项变好、几项变差」，在记录和看板里收起来。${host ? '门槛因项目而异，在项目的实验记录里设。' : ''}</p>
      <footer>${host ? '' : '<button type="button" class="btn sm2" data-rank-close>取消</button>'}<button type="button" class="btn primary sm2" data-rank="save" ${saving || !right() ? 'disabled' : ''}>保存</button></footer>`;
      if (!host && innerWidth > 760 && box.offsetTop + box.offsetHeight > innerHeight - 12) box.style.top = Math.max(12, innerHeight - box.offsetHeight - 12) + 'px';
      if (at) (body.querySelector(`[data-rank="${CSS.escape(at)}"]:not(:disabled)`) || box).focus({ preventScroll: true });
    }
    const fold = (k, keys, named) => { const m = members(k, keys), id = k.toLowerCase(); return `<details class="rankhas" data-kind="${esc(id)}" ${unfolded.has(id) ? 'open' : ''}><summary>${named ? esc(k) + ' ' : ''}${m.n} 项指标${m.less ? `，其中 ${m.less} 项次要` : ''}</summary>${m.html}</details>` };
    const again = () => { if (gone()) return close(); if (host) return conf || show(); const list = body.querySelector('[data-rank-preview]'); if (!conf || !list) return show(); if (list.was !== pairs.size) { list.was = pairs.size; const busy = body.contains(document.activeElement) && document.activeElement.matches('input,select'); if (busy || dragged !== null) list.innerHTML = preview(); else { show(); body.querySelector('[data-rank-preview]').was = pairs.size } } };
    rankings.add(again);
    // 先存共用的，再存项目自己的；项目那份没有变就不写。
    async function save() {
      const { gate, ...ranks } = conf, was = host ? null : specs.get(scope).spec?.score;
      if (!mine && JSON.stringify(ranks) !== JSON.stringify((({ tables, ...rest }) => rest)(common().score || {})) && !await saveCommon(ranks)) return false;
      const own = mine ? conf : gate ? { gate } : undefined;
      if (host || JSON.stringify(own) === JSON.stringify(was)) { toast('已保存，综合分按新的优先级算'); return true }
      return saveSpec(({ score, ...spec }) => own ? { ...spec, score: own } : spec, '已保存，综合分按新的优先级算');
    }
    // 换名次就换占比：第几名占多少不变。
    const shift = (from, to) => { settle(); const [k] = conf.order.splice(from, 1); conf.order.splice(to, 0, k); show() };
    box.addEventListener('click', e => {
      if (e.target.closest('[data-rank-close]')) return close();
      const said = e.target.closest('[data-rank]')?.dataset.rank;
      if (!said) return;
      const [what, ...rest] = said.split(':'), arg = rest.join(':'), i = Number(arg);
      if (what === 'up') { shift(i, i - 1); body.querySelector(`[data-rank="up:${i - 1}"]:not(:disabled),[data-rank="down:${i - 1}"]`)?.focus() }
      else if (what === 'down') { shift(i, i + 1); body.querySelector(`[data-rank="down:${i + 1}"]:not(:disabled),[data-rank="up:${i + 1}"]`)?.focus() }
      else if (what === 'drop') { conf.order.splice(i, 1); if (conf.weights) { conf.weights.splice(i, 1); conf.weights = whole(conf.weights.map(w => w > 0 ? w : 1)) } show() }
      else if (what === 'fill') { conf.weights = whole(conf.weights.map(w => w > 0 ? w : 1)); show() }
      else if (what === 'auto') { settle(); delete conf.weights; show() }
      else if (what === 'lv' || what === 'one') {
        const name = what === 'lv' ? rest.slice(1).join(':') : arg, level = what === 'lv' ? rest[0] : LEVEL[(LEVEL.indexOf(levelOf(arg, conf)) + 1) % 4];
        conf = { ...conf, levels: withLevel(conf.levels, name, level) }; show();
      }
      else if (what === 'mean') { conf.mean = Number(arg); show() }
      else if (what === 'add') { if (conf.order.length < 20) { conf.order.push(arg); if (conf.weights) conf.weights = whole([...conf.weights, Math.min(...conf.weights)].map(w => w > 0 ? w : 1)) } show() }
      else if (what === 'for') {
        mine = arg === 'mine';
        const from = mine ? specs.get(scope).spec?.score : common().score;
        if (from?.order) { Object.assign(conf, { order: [...from.order], mean: from.mean || 1, weights: from.weights && [...from.weights], levels: from.levels && { ...from.levels } }); for (const k of ['weights', 'levels']) if (!conf[k]) delete conf[k]; conf = { ...conf } }
        show();
      }
      else if (what === 'save' && !saving && right()) { settle(); saving = true; show(); void save().then(ok => { saving = false; if (ok && !host) close(); else if (box.isConnected) show() }) }
    });
    box.addEventListener('change', e => {
      if (e.target.matches('[data-rank-gate]')) { const key = e.target.value; if (key) conf.gate = { key, min: 0 }; else delete conf.gate }
      else if (e.target.matches('[data-rank-min]')) { if (e.target.value !== '' && Number.isFinite(+e.target.value)) conf.gate.min = +e.target.value }
      else if (e.target.matches('[data-rank-few]')) { const n = Math.round(+e.target.value); if (n > 0 && n <= 1000) conf.gate.few = n; else delete conf.gate.few }
      else return;
      show();
    });
    // 只换合计和得分，不重画输入框，可以一路按 Tab 填下去。
    box.addEventListener('input', e => {
      const at = e.target.dataset?.rankShare;
      if (at === undefined) return;
      conf.weights ||= byPlace(conf.order.length);
      conf.weights[at] = e.target.value === '' ? 0 : Math.round(+e.target.value * 10) / 10;
      body.querySelector('[data-rank-sum]').innerHTML = sumLine();
      body.querySelector('[data-rank="save"]').disabled = saving || !right();
      const list = body.querySelector('[data-rank-preview]'); if (list && right()) list.innerHTML = preview();
    });
    box.addEventListener('toggle', e => { const k = e.target.dataset?.kind; if (k !== undefined) unfolded[e.target.open ? 'add' : 'delete'](k) }, true);
    box.addEventListener('dragstart', e => { if (e.target.closest?.('input,code')) return e.preventDefault(); const li = e.target.closest?.('.rankorder li'); if (li) { dragged = Number(li.dataset.i); li.classList.add('held'); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', '') } });
    box.addEventListener('dragover', e => { const li = e.target.closest('.rankorder li'); if (dragged === null || !li) return; e.preventDefault(); for (const x of body.querySelectorAll('.rankorder li')) x.classList.toggle('over', x === li && Number(li.dataset.i) !== dragged) });
    box.addEventListener('drop', e => { const li = e.target.closest('.rankorder li'); if (dragged === null || !li) return; e.preventDefault(); const from = dragged; dragged = null; shift(from, Number(li.dataset.i)) });
    box.addEventListener('dragend', () => { dragged = null; for (const x of body.querySelectorAll('.held,.over')) x.classList.remove('held', 'over') });
    if (!host) box.addEventListener('pointerdown', () => { box.style.zIndex = ++top });
    if (!host) box.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); close() } });
    show(); void loadCommon(); void loadNames();
    if (host) return;
    if (innerWidth > 760) put((innerWidth - box.offsetWidth) / 2, Math.max(16, (innerHeight - box.offsetHeight) / 3));
    box.focus({ preventScroll: true });
    void loadSpec(); void loadAll(); paint();
  }
  function rankPage() {
    const root = document.querySelector('#mgmt [data-rank-page]');
    if (!root || root.firstChild) return;
    root.innerHTML = '<div class="mgh"><div><h2>指标优先级</h2><p class="small muted">所有科研项目都按这里的占比算综合分；项目里单独排过的除外。</p></div></div>';
    rank(root);
  }
  // 变体列表里的每一行：主指标最佳值、比上一版涨跌、走势。
  function glance() {
    const all = sources();
    for (const el of document.querySelectorAll('[data-lab-gain]')) { const html = gain(el.dataset.labGain); if (el.shown !== html && (el.shown !== undefined || el.innerHTML || html)) el.innerHTML = el.shown = html }
    for (const el of document.querySelectorAll('[data-lab-score]')) { const html = scored(el.dataset.labScore); if (el.shown !== html) el.innerHTML = el.shown = html }
    paperPaint();
    for (const el of document.querySelectorAll('[data-lab-beat]')) { const html = beaten(el.dataset.labBeat, all); if (el.shown !== html) el.innerHTML = el.shown = html }
    for (const el of document.querySelectorAll('[data-lab-best]')) {
      const r = newest(ofVariant(el.dataset.labBest));
      if (!r) continue;
      void read(r.run_id);
      const main = primary([r]), top = main && best(line(r, main), main), up = startRun(r), by = up && shared(r, up, main), both = by != null && gradeOf(main, valueAt(r, main, by), valueAt(up, main, by), [1, 1].map(() => by.length || 1));
      if (!top) continue;
      const html = `${spark(line(r, main), main, 64, 20)}<span title="${esc(nice(main))} 最佳，${when(r, top[0])}"><b>${fine(top[1])}</b></span>${both ? step(both) : ''}`;
      if (el.shown !== html) el.innerHTML = el.shown = html;
    }
    return all;
  }
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') paint() });
  setInterval(() => { if (document.visibilityState === 'visible' && [...hosts.keys()].some(h => h.isConnected)) paint() }, 60000);
  return { fill, open, record, page, paint, fine, gain, rankPage, level: k => lead4 && plain(k) === plain(lead4) ? -1 : LEVEL.indexOf(levelOf(k)), placed, against: { score: run => toChosen(run)?.score ?? null, html: chosenScore, gap: chosenGap }, heads: columns, chosen: () => own4(), tabs: tableTabs, ways: wayTabs, scale: scale4, way: way4, named, paper: paperKind, picked, pick, podium, common: common4, edges, head: () => lead4 && placed().length ? tableHead(2, 1, (k, text, edge) => `<th scope="col" class="r ${edge}" title="${esc(k)}">${esc(text)}</th>`) : null, value: lateValue };
}
