/* Pictures of a board: every widget is a card, and every number in it comes from the server.
 * A colour belongs to a run or variant for the whole board, so the same line keeps it in each card. */
const LOWER = /loss|err(or)?\b|fid|perplex|latency|\bmae\b|\brmse?\b|\bmse\b/i;
const viewNames = { table: '表格', line: '曲线', bar: '柱状', tile: '指标卡', scatter: '散点', heatmap: '热力图' };
const pointNames = { last: '最后一步', best: '最优一步', at: '指定位置', series: '整条序列' };
const boardWarnings = {
  missing_value: '部分指标没有数据', mixed_eval_sets: '包含不同评测集', different_steps: '对比轮次不同',
  different_checkpoint_rules: '检查点规则不同', unfinished_run: '包含尚未完成的运行',
  reported_with_unfinished: '论文报告值与未完成的运行同时展示', missing_baseline: '未选择对比基线',
};
const sketches = {
  table: '<path class="f" d="M6 6h84v9H6z"/><path d="M6 6h84v36H6zM6 15h84M6 24h84M6 33h84M34 6v36M62 6v36"/>',
  line: '<path d="M8 5v37h82"/><path class="a" d="M10 12c12 2 14 20 30 23s30 2 48 2"/><path class="b" d="M10 8c16 4 20 14 36 18s26 3 42 4"/>',
  bar: '<path class="a w" d="M8 11h66M8 24h46M8 37h28"/>',
  tile: '<rect x="8" y="7" width="80" height="34" rx="6"/><path class="a w" d="M18 27h28"/><path d="M18 16h20M54 27h12"/>',
  scatter: '<path d="M8 5v37h82"/><path class="a w" d="M22 34h.1M36 28h.1M48 29h.1M58 18h.1M74 12h.1"/>',
  heatmap: '<g class="h"><path opacity=".9" d="M10 6h18v11H10z"/><path opacity=".25" d="M30 6h18v11H30z"/><path opacity=".5" d="M50 6h18v11H50z"/><path opacity=".15" d="M70 6h18v11H70z"/><path opacity=".3" d="M10 19h18v11H10z"/><path opacity=".8" d="M30 19h18v11H30z"/><path opacity=".2" d="M50 19h18v11H50z"/><path opacity=".45" d="M70 19h18v11H70z"/><path opacity=".15" d="M10 32h18v11H10z"/><path opacity=".4" d="M30 32h18v11H30z"/><path opacity=".9" d="M50 32h18v11H50z"/><path opacity=".6" d="M70 32h18v11H70z"/></g>',
};
const sketch = view => `<svg class="bdsk" viewBox="0 0 96 48" aria-hidden="true">${sketches[view] || sketches.table}</svg>`;

function boardCharts({ esc, ic, number: exact, metricName: nice = k => k, metricFamily: family = k => k }) {
  // Four digits are read, the rest is noise; the whole number is in the title of its cell.
  const number = v => !Number.isFinite(v) || Number.isInteger(v) ? exact(v) : Math.abs(v) >= 1000 ? v.toFixed(1) : String(Number(v.toPrecision(4)));
  const plots = new Map();
  let nextPlot = 0;
  const colours = seen => label => {
    if (!seen.has(label)) seen.set(label, seen.size + 1);
    const slot = seen.get(label);
    return slot > 8 ? 'var(--faint)' : `var(--s${slot})`;
  };
  function ticks(lo, hi, most) {
    if (lo === hi) return [lo];
    const raw = (hi - lo) / most, mag = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 5, 10].find(n => n * mag >= raw) * mag;
    const out = [];
    for (let v = Math.ceil(lo / step - 1e-9) * step; v <= hi + step * 1e-9; v += step) out.push(Number(v.toPrecision(12)));
    return out;
  }
  const none = (text = '还没有数据') => `<p class="bdnone">${ic('chart', 16)}${esc(text)}</p>`;

  // One metric per plot: two metrics of different size never share an axis.
  // Without the first quarter the end of the curves, where they differ, fills the picture. What is
  // left out is not drawn at all: a line that leaves the frame and comes back looks broken. A short
  // run keeps its last three points, and an epoch somebody picked is always in it.
  function lateOf(series) {
    const xs = series.flatMap(s => s.points.map(p => p[0]));
    if (!xs.length) return series;
    const l = Math.min(...xs), r = Math.max(...xs);
    const from = Math.min(l + (r - l) * .25, ...series.filter(s => s.points.length).map(s => s.points.at(-Math.min(3, s.points.length))[0]), ...series.flatMap(s => [s.mark, s.mark2]).filter(Number.isFinite));
    return series.map(s => ({ ...s, points: s.points.filter(p => p[0] >= from) }));
  }
  function plot(series, { x = '', log, smooth = 0, px: room = 520, dots, name = '', tall = 210, late } = {}) {
    let clean = series.map(s => ({ ...s, points: s.points.filter(p => Array.isArray(p) && p.every(Number.isFinite)) }));
    if (late) clean = lateOf(clean);
    const all = clean.flatMap(s => s.points);
    const flat = clean.filter(s => Number.isFinite(s.level)).map(s => s.level);
    if (!all.length) return none();
    const logged = log && [...all.map(p => p[1]), ...flat].every(v => v > 0), up = v => logged ? Math.log10(v) : v;
    // Drawn at the size it is shown, so letters stay readable in every card.
    const W = Math.round(Math.max(260, Math.min(1400, room))), H = tall, L = 52, R = W - 12, T = 10, B = H - 26;
    let [l, r] = [Math.min(...all.map(p => p[0])), Math.max(...all.map(p => p[0]))];
    const ys = [...all.map(p => up(p[1])), ...flat.map(up)];
    let [lo, hi] = [Math.min(...ys), Math.max(...ys)];
    if (l === r) { l -= .5; r += .5 }
    const gap = (hi - lo || Math.abs(hi) || 1) * .06; lo -= gap; hi += gap;
    const px = v => L + (v - l) / (r - l) * (R - L), py = v => B - (up(v) - lo) / (hi - lo) * (B - T);
    const s = Math.min(Math.max(Number(smooth) || 0, 0), .99);
    const drawn = clean.map(item => { let e = null; return { ...item, points: dots || !s ? item.points : item.points.map(([a, b]) => [a, e = e === null ? b : e * s + b * (1 - s)]) } });
    const level = v => logged ? 10 ** v : v;
    const grid = ticks(lo, hi, 5).map(v => `<path class="g" d="M${L} ${py(level(v)).toFixed(1)}H${R}"/><text x="${L - 7}" y="${(py(level(v)) + 3.5).toFixed(1)}" text-anchor="end">${number(Number(level(v).toPrecision(3)))}</text>`).join('');
    const foot = ticks(l, r, Math.max(4, Math.round(W / 70))).map(v => `<text x="${px(v).toFixed(1)}" y="${H - 9}" text-anchor="middle">${number(v)}</text>`).join('');
    const marks = drawn.map(item => {
      if (Number.isFinite(item.level)) return `<path class="ref" d="M${L} ${py(item.level).toFixed(1)}H${R}" stroke="${item.colour}"/>`;
      const at = item.points.map(([a, b]) => px(a).toFixed(1) + ',' + py(b).toFixed(1));
      if (dots || at.length === 1) return item.points.map(([a, b], i) => `<circle cx="${at[i].split(',')[0]}" cy="${at[i].split(',')[1]}" r="4.5" fill="${item.colour}"/>${dots && clean.length <= 12 ? `<text x="${(px(a) + (px(a) > R - 90 ? -8 : 8)).toFixed(1)}" y="${(py(b) + 3.5).toFixed(1)}" text-anchor="${px(a) > R - 90 ? 'end' : 'start'}">${esc(item.label)}</text>` : ''}`).join('');
      const picks = [item.mark, item.mark2].map(m => item.points.find(q => q[0] === m)).filter(Boolean);
      return `<polyline fill="none" stroke="${item.colour}" points="${at.join(' ')}"/>` + picks.map((q, i) => `<path class="mk" d="M${px(q[0]).toFixed(1)} ${T}V${B}" stroke="${item.colour}"/><circle cx="${px(q[0]).toFixed(1)}" cy="${py(q[1]).toFixed(1)}" r="5.5" ${i ? `class="hollow" stroke="${item.colour}"` : `fill="${item.colour}"`}/>`).join('');
    }).join('');
    const key = 'p' + ++nextPlot;
    plots.set(key, { drawn, px, py, W, H, T, B, x, dots });
    if (plots.size > 160) for (const k of plots.keys()) { if (!document.querySelector(`[data-plot="${k}"]`)) plots.delete(k); if (plots.size <= 120) break }
    return `<div class="bdplot"><svg viewBox="0 0 ${W} ${H}" data-plot="${key}" role="img" aria-label="${esc(name || x)}">${grid}${foot}<g>${marks}</g><g class="hv"></g></svg></div>`;
  }
  const legend = items => items.length < 2 ? '' : `<div class="bdleg">${items.map(s => `<span title="${esc(s.label)}"><i class="${Number.isFinite(s.level) ? 'ref' : ''}" style="--c:${s.colour}"></i>${esc(s.label)}</span>`).join('')}</div>`;
  const chip = (delta, g) => !Number.isFinite(delta) ? '' : ` <span class="gd ${esc(g?.code || 'flat')}" title="${esc(g?.label || '')}">${delta > 0 ? '+' : ''}${number(Number(delta.toPrecision(3)))}</span>`;

  // Spread and difference sit beside their value; other summaries get a column of their own.
  function cell(row, k) {
    const v = row.values?.[k], std = row.values?.[k + ':std'], ratio = row.values?.[k + ':ratio'];
    return number(v) + (Number.isFinite(std) && row.runs > 1 ? `<span class="muted"> ±${number(Number(std.toPrecision(2)))}</span>` : '') +
      chip(row.values?.[k + ':delta'], row.grades?.[k]) + (Number.isFinite(ratio) ? ` <span class="muted">×${number(Number(ratio.toPrecision(3)))}</span>` : '');
  }
  function columns(r) {
    const more = new Set();
    for (const row of r.rows) for (const k of Object.keys(row.values || {})) if (/:(min|max)$/.test(k)) more.add(k);
    return [...(r.columns || []), ...more];
  }
  const table = (head, rows) => `<div class="bdtab scroll"><table class="ptab"><thead><tr>${head.map((h, i) => `<th${i ? ' class="r"' : ''}>${h}</th>`).join('')}</tr></thead><tbody>${rows.map(r => `<tr><th>${r[0]}</th>${r.slice(1).map(c => `<td class="num r">${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
  const heading = k => esc(nice(k).replace(/:(min|max)$/, (_, w) => w === 'min' ? ' 最小' : ' 最大'));
  function frame(r, colour) {
    const all = columns(r), top = new Map();
    // The best of a column is bold; columns that differ in @20 / @50 only share one heading.
    for (const k of all) { const v = r.rows.map(x => x.values?.[k]).filter(Number.isFinite); if (v.length > 1 && new Set(v).size > 1) top.set(k, LOWER.test(k) ? Math.min(...v) : Math.max(...v)) }
    const sets = []; for (const k of all) { const f = family(k); if (sets.at(-1)?.[0] === f) sets.at(-1)[1].push(k); else sets.push([f, [k]]) }
    const row = x => `<tr><th><i class="bddot" style="--c:${colour(x.label)}"></i>${esc(x.label)}${x.runs > 1 ? ` <span class="muted">${x.runs} 次</span>` : ''}</th>${all.map(k => `<td class="num r${top.has(k) && x.values?.[k] === top.get(k) ? ' tbest' : ''}" title="${esc(k)} ${exact(x.values?.[k])}">${cell(x, k)}</td>`).join('')}</tr>`;
    if (sets.some(s => s[1].length > 1)) return `<div class="bdtab scroll"><table class="ptab"><thead><tr><th rowspan="2"></th>${sets.map(([f, ks]) => ks.length > 1 ? `<th colspan="${ks.length}" class="grp">${esc(f.replace(/@K/, ''))}</th>` : `<th rowspan="2" class="r" title="${esc(ks[0])}">${heading(ks[0])}</th>`).join('')}</tr><tr>${sets.filter(s => s[1].length > 1).flatMap(s => s[1]).map(k => `<th class="r" title="${esc(k)}">${esc(/@\d+/.exec(nice(k))?.[0] || nice(k))}</th>`).join('')}</tr></thead><tbody>${r.rows.map(row).join('')}</tbody></table></div>`;
    return `<div class="bdtab scroll"><table class="ptab"><thead><tr><th></th>${all.map(k => `<th class="r" title="${esc(k)}">${heading(k)}</th>`).join('')}</tr></thead><tbody>${r.rows.map(row).join('')}</tbody></table></div>`;
  }
  function bars(r) {
    return (r.columns || []).slice(0, 12).map(k => {
      const most = Math.max(...r.rows.map(x => Math.abs(x.values?.[k] ?? 0))) || 1;
      return `<div class="bdbars">${r.columns.length > 1 ? `<div class="small muted" title="${esc(k)}">${esc(nice(k))}</div>` : ''}${r.rows.map(row => {
        const v = row.values?.[k];
        return `<div class="hbar" title="${esc(row.label)} · ${esc(k)} ${number(v)}"><span>${esc(row.label)}</span><span class="tr"><span class="b" style="width:${Number.isFinite(v) ? Math.max(.5, Math.abs(v) / most * 100) : 0}%"></span></span><span class="num">${cell(row, k)}</span></div>`;
      }).join('')}</div>`;
    }).join('');
  }
  function heat(values, rows, cols, perColumn) {
    const grid = Array.isArray(values[0]) ? values : [values];
    const span = list => { const f = list.filter(Number.isFinite); return [Math.min(...f), Math.max(...f)] };
    const whole = span(grid.flat()), each = perColumn ? grid[0].map((_, j) => span(grid.map(row => row[j]))) : null;
    const tint = (x, j) => {
      if (!Number.isFinite(x)) return 'transparent';
      const [lo, hi] = each ? each[j] : whole;
      if (each) return `color-mix(in srgb,var(--s1) ${Math.round(8 + (hi > lo ? (x - lo) / (hi - lo) : .5) * 47)}%,transparent)`;
      const t = x >= 0 ? (hi > 0 ? x / hi : 0) : x / lo;
      return `color-mix(in srgb,${x >= 0 ? 'var(--s1)' : 'var(--s8)'} ${Math.round(t * 55)}%,transparent)`;
    };
    const head = cols?.length ? `<tr><th></th>${grid[0].map((_, j) => `<th>${esc(cols[j] ?? j)}</th>`).join('')}</tr>` : '';
    return `<div class="bdtab scroll"><table class="ptab heat">${head}${grid.map((row, i) => `<tr><th>${esc(rows?.[i] ?? (grid.length > 1 ? i : ''))}</th>${row.map((x, j) => `<td class="num" style="background:${tint(x, j)}" title="${esc(rows?.[i] ?? i)} → ${esc(cols?.[j] ?? j)}：${number(x)}">${Number.isFinite(x) ? number(Number(x.toPrecision(3))) : '—'}</td>`).join('')}</tr>`).join('')}</table></div>`;
  }
  const stat = (label, value, extra = '') => `<div class="bdstat"><span class="small muted">${label}</span><b class="num">${value}</b>${extra}</div>`;

  const titleOf = def => def.title || def.result || (def.metrics || []).slice(0, 3).map(nice).join('、') + ((def.metrics || []).length > 3 ? ` 等 ${def.metrics.length} 项` : '') || def.metric && nice(def.metric) || def.metric_prefix || viewNames[def.view || def.type] || '未命名部件';
  function sub(def) {
    if (def.type !== 'query') return '';
    const p = def.point || {}, bits = [def.select?.runs === 'all' ? '全部运行' : '每个变体最新一次'];
    if (def.view !== 'line' && !def.result) bits.push(p.mode === 'at' ? `${p.axis || 'step'} = ${p.value ?? '?'}` : p.mode === 'best' ? `${p.by} 最${p.goal === 'min' ? '低' : '高'}处` : pointNames.last);
    return bits.join(' · ');
  }
  function legacy(w, def, colour) {
    const refs = def.rows || def.runs || [def.run], cells = w.cells;
    const name = c => { const ref = refs[c.row]; return ref?.variant || ref?.baseline || ref?.run?.slice(0, 8) || c.citation?.split('@')[0] || '基线' };
    const notes = w.warnings.map(k => boardWarnings[k]).filter(Boolean).join(' · ');
    const source = [...new Set(cells.map(c => c.citation).filter(Boolean))].join('、');
    const foot = `${notes ? `<p class="bdwarn">${ic('help', 13)}${esc(notes)}</p>` : ''}${source ? `<p class="bdsrc">数据源 · ${esc(source)}</p>` : ''}`;
    if (w.type === 'tile') {
      const c = cells[0];
      return c ? { body: `<div class="bdstats">${stat(`${esc(c.metric)} · ${esc(name(c))}`, number(c.value), Number.isFinite(w.delta) ? `<span class="delta ${w.delta < 0 ? 'dn' : ''}">${w.delta > 0 ? '+' : ''}${number(w.delta)}</span>` : '')}</div>`, foot } : { body: none(), foot };
    }
    if (w.type === 'line') {
      const series = cells.map(c => ({ label: name(c), colour: colour(name(c)), points: Array.isArray(c.points) ? c.points : [], ...(c.source?.kind === 'baseline' && !c.points?.length ? { level: c.value } : {}) }));
      return { body: legend(series) + plot(series, { x: 'step', name: def.metric, px: def.px }), foot };
    }
    if (w.type === 'bars') return { body: `<div class="bdbars">${def.keys.map((k, j) => {
      const values = cells.filter(c => c.col === j), most = Math.max(...cells.map(c => Math.abs(c.value) || 0)) || 1;
      return `<div class="hbar"><span>${esc(k)}</span><span class="tr">${values.map(c => `<span class="b" title="${esc(name(c))} · ${number(c.value)}" style="background:${colour(name(c))};width:${Number.isFinite(c.value) ? Math.abs(c.value) / most * 100 : 0}%"></span>`).join('')}</span><span class="num">${values.map(c => number(c.value)).join(' / ')}</span></div>`;
    }).join('')}</div>`, foot };
    return { body: table(['', ...def.metrics.map(esc)], def.rows.map((_, i) => cells.filter(c => c.row === i)).filter(r => r.length).map(r => [esc(name(r[0])), ...r.map(c => number(c.value))])), foot };
  }
  function picture(r, def, colour, px) {
    if (def.type !== 'query') return legacy(r, { ...def, px }, colour);
    if (r.kind === 'series') {
      const metrics = [...new Set(r.series.map(s => s.metric))], labels = [...new Set(r.series.map(s => s.label))];
      const across = Math.max(1, Math.min(metrics.length, Math.floor((px + 18) / 318)));
      const opts = { x: r.axis, smooth: r.encode?.smooth, log: r.encode?.log_y, px: (px - 18 * (across - 1)) / across };
      return { body: legend(labels.map(label => ({ label, colour: colour(label) }))) + `<div class="bdmulti">${metrics.map(m => `<figure>${metrics.length > 1 ? `<figcaption class="small muted" title="${esc(m)}">${esc(nice(m))}</figcaption>` : ''}${plot(r.series.filter(s => s.metric === m).map(s => ({ label: s.label, colour: colour(s.label), points: s.points })), { ...opts, name: m })}</figure>`).join('') || none()}</div>` };
    }
    if (r.kind === 'results') return { body: r.items.map(it => {
      const p = it.payload, at = Object.entries(it.at || {}).filter(([, v]) => v !== null && v !== undefined).map(([k, v]) => k + ' ' + v).join(' ');
      const top = (it.top || []).map(c => `<li>${esc(c.labels.join(' → '))} <span class="num muted">${number(c.value)}</span></li>`).join('');
      return `<div class="small muted">${esc(it.label)} ${esc(at)}</div>` + (it.kind === 'array' ? heat(p.values, p.axes?.[Array.isArray(p.values[0]) ? 0 : -1]?.labels, p.axes?.[Array.isArray(p.values[0]) ? 1 : 0]?.labels) : table(p.columns.map(esc), p.rows.slice(0, 200).map(row => row.map(x => typeof x === 'number' ? number(x) : esc(x ?? '—'))))) + (top ? `<ol class="bdtop">${top}</ol>` : '');
    }).join('') || none('这些运行没有上报这项结果') };
    if (!r.rows.length || !(r.columns || []).length) return { body: none() };
    if (r.view === 'tile') { const k = r.columns[0]; return { body: `<div class="bdstats">${r.rows.slice(0, 6).map(row => stat(esc(row.label), number(row.values?.[k]), chip(row.values?.[k + ':delta'], row.grades?.[k]))).join('')}</div>`, sub: nice(k) } }
    if (r.view === 'bar') return { body: bars(r) };
    if (r.view === 'scatter') {
      if (r.columns.length < 2) return { body: none('散点需要两个指标') };
      const [a, b] = r.columns;
      return { body: plot(r.rows.map(row => ({ label: row.label, colour: 'var(--s1)', points: [[row.values[a], row.values[b]]] })), { dots: true, x: a, name: `${a} 与 ${b}`, px }) + `<p class="bdsrc">横轴 ${esc(a)} · 纵轴 ${esc(b)}</p>` };
    }
    if (r.view === 'heatmap') return { body: heat(r.rows.map(row => r.columns.map(k => row.values[k] ?? null)), r.rows.map(x => x.label), r.columns, true) + (r.columns.length > 1 ? '<p class="bdsrc">每列单独着色，颜色越深数值越大</p>' : '') };
    return { body: frame(r, colour) };
  }
  // Plain text of what a card shows, for a sheet or a note.
  function copyText(r, def) {
    const line = cells => cells.map(c => c ?? '').join('\t');
    if (def.type !== 'query') return [line(['metric', 'source', 'step', 'value']), ...r.cells.map(c => line([c.metric, c.citation, c.step, c.value]))].join('\n');
    if (r.kind === 'series') return [line(['label', 'metric', r.axis, 'value']), ...r.series.flatMap(s => s.points.map(p => line([s.label, s.metric, ...p])))].join('\n');
    if (r.kind === 'results') return JSON.stringify(r.items, null, 2);
    const keys = [...new Set([...r.columns, ...r.rows.flatMap(x => Object.keys(x.values || {}))])];
    return [line(['', ...keys]), ...r.rows.map(x => line([x.label, ...keys.map(k => x.values[k])]))].join('\n');
  }

  // The nearest step under the pointer, with the value of every line there.
  const tip = Object.assign(document.createElement('div'), { className: 'bdtip', hidden: true });
  document.body.append(tip);
  let last = null;
  const leave = () => { tip.hidden = true; if (last) last.querySelector('.hv').innerHTML = ''; last = null };
  document.addEventListener('pointermove', e => {
    const svg = e.target.closest?.('svg[data-plot]'), p = svg && plots.get(svg.dataset.plot);
    if (!p) return last && leave();
    if (last && last !== svg) leave();
    last = svg;
    const box = svg.getBoundingClientRect(), x = (e.clientX - box.left) / box.width * p.W, y = (e.clientY - box.top) / box.height * p.H;
    let near = null;
    for (const s of p.drawn) for (const q of s.points) { const d = p.dots ? Math.hypot(p.px(q[0]) - x, p.py(q[1]) - y) : Math.abs(p.px(q[0]) - x); if (!near || d < near.d) near = { d, q, s } }
    if (!near || p.dots && near.d > 40) return leave();
    const rows = p.dots ? [[near.s, near.q]] : p.drawn.map(s => Number.isFinite(s.level) ? [s, [near.q[0], s.level]] : [s, s.points.reduce((a, b) => !a || Math.abs(b[0] - near.q[0]) < Math.abs(a[0] - near.q[0]) ? b : a, null)]).filter(r => r[1] && Math.abs(p.px(r[1][0]) - p.px(near.q[0])) < 14).sort((a, b) => b[1][1] - a[1][1]);
    const inside = q => p.py(q[1]) < p.B + 2;
    const cx = p.px(near.q[0]).toFixed(1);
    svg.querySelector('.hv').innerHTML = (p.dots ? '' : `<path d="M${cx} ${p.T}V${p.B}"/>`) + rows.slice(0, 10).filter(([, q]) => inside(q)).map(([s, q]) => `<circle cx="${p.px(q[0]).toFixed(1)}" cy="${p.py(q[1]).toFixed(1)}" r="4" fill="${s.colour}"/>`).join('');
    tip.innerHTML = `<b>${esc(p.x)} ${number(near.q[0])}</b>${rows.slice(0, 10).map(([s, q]) => `<span><i style="--c:${s.colour}"></i>${esc(s.label)}<em class="num">${number(Number(q[1].toPrecision(5)))}</em></span>`).join('')}${rows.length > 10 ? `<span class="muted">另外 ${rows.length - 10} 条</span>` : ''}`;
    tip.hidden = false;
    const w = tip.offsetWidth;
    tip.style.left = (e.clientX + 16 + w > innerWidth ? e.clientX - w - 12 : e.clientX + 16) + 'px';
    tip.style.top = Math.max(8, Math.min(e.clientY + 12, innerHeight - tip.offsetHeight - 8)) + 'px';
  }, { passive: true });
  addEventListener('scroll', leave, { capture: true, passive: true });

  const sizeOf = def => ['s', 'm', 'l'].includes(def.encode?.w) ? def.encode.w : (def.view || def.type) === 'tile' ? 's' : def.view === 'heatmap' || (def.metrics || []).length > 4 && (def.view || def.type) === 'table' || def.view === 'line' && (def.metrics || []).length > 1 ? 'l' : 'm';
  return { colours, plot, lateOf, legend, picture, titleOf, sub, copyText, sizeOf };
}
