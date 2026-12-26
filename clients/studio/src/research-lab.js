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
  const { API, esc, ic, uiState, toast, metricName: nice, metricFamily: family, movable, runs: known, baselines, refOf } = ctx;
  const data = new Map(), hosts = new Map(), slots = new Map();
  let serial = 0, top = 88;
  const worse = k => LOWER.test(k);
  const fine = v => !Number.isFinite(v) ? '—' : Number.isInteger(v) ? String(v) : Math.abs(v) >= 1000 ? v.toFixed(1) : String(Number(v.toPrecision(4)));
  const plain = k => k.toLowerCase().replace(/^(val|valid|validation|eval|dev|test)[/._ :-]+/, '').replace(/(^|[^a-z])at(?=[ _-]?\d)/g, '$1').replace(/[^a-z0-9]+/g, '');
  const find = (keys, k) => keys.includes(k) ? k : (hit => hit.length === 1 ? hit[0] : null)(keys.filter(x => plain(x) === plain(k)));
  const isTrain = k => /^train(ing)?[/._]|(^|[/._])(epoch|epoch_seconds|lr|learning_rate|step|grad_norm|time)$/i.test(k);
  // 颜色跟着运行走，筛选和换页都不变。
  const colour = charts.colours(slots);

  function sources() {
    const out = new Map(), count = new Map();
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
    now.wait = (async () => {
      try {
        const rows = await API.get('/v1/experiments/' + id + '/metrics');
        const keys = rows.map(m => m.key).slice(0, 200), curves = new Map(), parts = [];
        for (let i = 0; i < keys.length; i += 20) parts.push(keys.slice(i, i + 20));
        await Promise.all(parts.map(async part => {
          for (const s of await API.get('/v1/experiments/' + id + '/series?max_points=600&' + part.map(k => 'key=' + encodeURIComponent(k)).join('&')))
            curves.set(s.key, s.steps.map((step, i) => [step, s.values[i]]).filter(p => p.every(Number.isFinite)));
        }));
        Object.assign(now, { keys, curves, failed: false, done: !!sources().get('r:' + id)?.end_reason });
      } catch { now.failed = true }
      now.busy = false; paint();
    })();
    return now.wait;
  }
  const curvesOf = src => src?.kind === 'run' ? data.get(src.run_id)?.curves : null;
  const keysOf = src => src?.kind === 'run' ? data.get(src.run_id)?.keys || [] : Object.keys(src?.metrics || {});
  const line = (src, k) => { const c = curvesOf(src), hit = c && find([...c.keys()], k); return hit ? c.get(hit) : [] };
  function primary(list) {
    const said = specs.get(ctx.scope())?.spec?.primary, keys = [...new Set(list.flatMap(keysOf))];
    return said && find(keys, said) || keys.find(k => !isTrain(k) && /@|recall|acc|map|f1|auc|bleu|score/i.test(nice(k))) || keys.find(k => !isTrain(k)) || keys[0] || '';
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
  async function setMain(key) {
    const scope = ctx.scope(), now = specs.get(scope);
    if (!now) return toast('还没有读到项目设置，请稍后再试');
    const spec = { ...now.spec, primary: key };
    if (!(spec.metrics || []).some(m => m.key === key)) spec.metrics = [{ key, goal: worse(key) ? 'min' : 'max' }, ...spec.metrics || []].slice(0, 20);
    try { specs.set(scope, await API.req('PUT', '/v1/research/record-template?scope=' + encodeURIComponent(scope), { spec, ...(now.version ? { version: now.version } : { create_only: true }) })); toast('已设为主指标，过拟合也按它判断') }
    catch (e) { specs.delete(scope); void loadSpec(); toast(e.status === 409 ? '项目设置刚刚变过，请再选一次' : '没有保存成功，请重试') }
    paint();
  }
  // 训练损失这类差几倍的不参与定比例，否则别的条都看不见。
  const widest = rows => Math.max(...(rows.filter(r => !isTrain(r.k)).length ? rows.filter(r => !isTrain(r.k)) : rows).map(r => Math.abs(r.rel ?? 0)), 1e-9);
  const best = (points, k) => points.length ? points.reduce((a, b) => (worse(k) ? b[1] < a[1] : b[1] > a[1]) ? b : a) : null;
  // 某一边在选定轮次的值：最佳按主指标取那一轮，所有指标都看同一轮。
  function stepOf(src, at, main) {
    if (src?.kind !== 'run') return src?.step ?? null;
    if (at === 'best') return best(line(src, main), main)?.[0] ?? null;
    if (at !== 'last') return Number(at);
    return line(src, main).at(-1)?.[0] ?? Math.max(-1, ...[...(curvesOf(src)?.values() || [])].map(p => p.at(-1)?.[0] ?? -1));
  }
  function valueAt(src, k, step) {
    if (src?.kind === 'baseline') { const hit = find(Object.keys(src.metrics), k); return hit ? src.metrics[hit] : null }
    return line(src, k).find(p => p[0] === step)?.[1] ?? null;
  }
  function groups(keys, main) {
    const out = new Map(), seen = new Set();
    for (const k of keys) { if (seen.has(plain(k))) continue; seen.add(plain(k)); const f = (isTrain(k) ? '训练 · ' : '') + family(k); if (!out.has(f)) out.set(f, []); out.get(f).push(k) }
    const size = k => Number(/@(\d+)/.exec(nice(k))?.[1] || 0), first = f => out.get(f).includes(main) ? 0 : f.startsWith('训练') ? 2 : 1;
    for (const list of out.values()) list.sort((a, b) => size(a) - size(b));
    return [...out].sort((a, b) => first(a[0]) - first(b[0]) || (b[1].length > 1) - (a[1].length > 1));
  }
  // 训练代码按轮记的写「轮」，按步记又登记了 epoch 的两个都写。
  function when(src, step) {
    if (step == null || step < 0) return '—';
    if (src?.kind !== 'run') return `第 ${step} 轮`;
    const total = Number(src.snapshot?.config?.epochs), c = curvesOf(src), e = c?.get('epoch')?.find(p => p[0] === step)?.[1];
    if (e !== undefined && e !== step) return `第 ${step} 步（第 ${fine(e)} 轮）`;
    return `第 ${step} ${e !== undefined || total && Math.max(0, ...[...(c?.values() || [])].map(p => p.at(-1)?.[0] ?? 0)) <= total ? '轮' : '步'}`;
  }
  const matches = (s, k) => !s.q || (k + ' ' + nice(k)).toLowerCase().includes(s.q.toLowerCase());

  const empty = s => !known().length ? uiState('empty', '这个项目还没有运行', { icon: 'chart', hint: 'Bot 起实验后，指标会出现在这里。' }) : null;
  function pickRuns(s, all) {
    // 没有手动选过就跟着读到的运行走：每个变体最新的一次。
    if (s.picked && [...s.on].some(k => all.has(k))) { for (const k of s.on) if (!all.has(k)) s.on.delete(k); return }
    const seen = new Set(), on = [];
    for (const r of all.values()) if (r.kind === 'run' && !seen.has(r.variant_id) && on.length < 6) { seen.add(r.variant_id); on.push(r.key) }
    s.on = new Set(on);
  }
  function wall(s, all) {
    pickRuns(s, all);
    const on = [...s.on].map(k => all.get(k)), chips = [...all.values()].map(r => `<button type="button" class="labchip" aria-pressed="${s.on.has(r.key)}" data-lab-run="${esc(r.key)}" title="${esc(r.about)}"><i style="--c:${s.on.has(r.key) ? colour(r.key) : 'var(--line)'}"></i>${esc(r.label)}${r.live ? '<small>运行中</small>' : ''}</button>`).join('');
    const main = primary(on), keys = [...new Set(on.flatMap(keysOf))].filter(k => matches(s, k)), busy = on.some(r => r.kind === 'run' && !data.get(r.run_id)?.curves && !data.get(r.run_id)?.failed);
    const wide = s.big ? 1 : Math.max(1, Math.min(4, Math.floor((s.room + 16) / 276))), px = (s.room - 16 * (wide - 1)) / wide - 2;
    const plots = groups(keys, main).map(([name, list]) => `<section class="labgrp"><h4>${esc(name)}${list.includes(main) ? '<span class="gd flat">主指标</span>' : ''}</h4><div class="labgrid" style="--n:${wide}">${list.map(k => {
      const series = on.map(r => r.kind === 'run' ? { label: r.label, colour: colour(r.key), points: line(r, k), src: r } : { label: r.label, colour: colour(r.key), points: [], level: valueAt(r, k) }).filter(x => x.points.length || Number.isFinite(x.level));
      const tops = series.map(x => [x, best(x.points, k)]).filter(x => x[1]), lead = tops.length ? tops.reduce((a, b) => (worse(k) ? b[1][1] < a[1][1] : b[1][1] > a[1][1]) ? b : a) : null;
      return `<figure data-fig="${esc(nice(k))}" title="${esc(k)}"><figcaption><b>${esc(nice(k))}</b>${lead ? `<span class="muted">最好 <em class="num">${fine(lead[1][1])}</em> · ${esc(lead[0].label)} ${when(lead[0].src, lead[1][0])}</span>` : ''}</figcaption>${charts.plot(series, { x: '步数', px, tall: s.big ? 300 : 168, late: !s.early, name: nice(k) })}</figure>`;
    }).join('')}</div></section>`).join('');
    return `<div class="labchips" role="group" aria-label="参与对比的运行和基线">${chips}</div>
      <div class="labbar"><input class="field" type="search" data-lab-q placeholder="筛选指标" aria-label="筛选指标" value="${esc(s.q)}"><span class="small muted">${groups(keys, main).reduce((n, g) => n + g[1].length, 0)} 项指标 · 悬停看数值</span><span class="bdgap"></span>
      <label class="labmain">主指标<select class="field" data-lab-main aria-label="主指标">${groups([...new Set(on.flatMap(keysOf))].filter(k => !isTrain(k)), main).flatMap(g => g[1]).map(k => `<option value="${esc(k)}" ${k === main ? 'selected' : ''}>${esc(nice(k))}</option>`).join('')}</select></label>
      <button type="button" class="btn sm2" data-lab-early aria-pressed="${!!s.early}" title="前四分之一轮次变化很大，会把后段压平">${s.early ? '放大后段' : '从头看'}</button><button type="button" class="btn sm2" data-lab-big aria-pressed="${s.big}">${ic('grid', 14)}${s.big ? '小图' : '大图'}</button><button type="button" class="btn sm2" data-lab-png ${plots ? '' : 'disabled'}>${ic('download', 14)}导出图片</button></div>
      ${on.length > 1 ? charts.legend(on.map(r => ({ label: r.label, colour: colour(r.key), ...(r.kind === 'run' ? {} : { level: 0 }) }))) : ''}
      ${busy && !plots ? uiState('loading', '正在读取全部指标…', { lines: 5 }) : plots || uiState('empty', s.q ? '没有符合的指标' : '选中的运行还没有指标', { icon: 'chart', compact: true })}`;
  }

  function side(s, name, all, main) {
    const now = s[name], src = all.get(now.key), steps = src?.kind === 'run' ? line(src, main).map(p => p[0]).reverse() : [];
    const pick = [['运行', 'run'], ['基线', 'baseline']].map(([title, kind]) => { const rows = [...all.values()].filter(r => r.kind === kind); return rows.length ? `<optgroup label="${title}">${rows.map(r => `<option value="${esc(r.key)}" ${r.key === now.key ? 'selected' : ''}>${esc(r.label)}</option>`).join('')}</optgroup>` : '' }).join('');
    const at = src?.kind === 'run' ? `<select class="field" data-lab-at="${name}" aria-label="${name.toUpperCase()} 看哪一轮"><option value="best" ${now.at === 'best' ? 'selected' : ''}>最佳（${when(src, stepOf(src, 'best', main))}）</option><option value="last" ${now.at === 'last' ? 'selected' : ''}>最后（${when(src, stepOf(src, 'last', main))}）</option>${steps.map(n => `<option value="${n}" ${String(n) === now.at ? 'selected' : ''}>${when(src, n)} · ${fine(valueAt(src, main, n))}</option>`).join('')}</select>` : `<span class="small muted">${src?.step != null ? '第 ' + src.step + ' 轮' : '登记值'}</span>`;
    return `<div class="labside" style="--c:var(--s${name === 'a' ? 1 : 2})"><b>${name.toUpperCase()}</b><select class="field" data-lab-of="${name}" aria-label="${name.toUpperCase()} 是哪一个">${pick}</select>${at}<span class="small muted lababout">${esc(src?.about || '')}</span></div>`;
  }
  function duel(s, all) {
    const rows = [...all.values()];
    if (rows.length < 2 && !rows[0]) return empty(s);
    if (!all.has(s.a?.key) || s.a.auto) s.a = { key: rows[0].key, at: 'best', auto: true };
    if (!all.has(s.b?.key) || s.b.auto) { const mine = all.get(s.a.key), up = rows.find(r => r.kind === 'run' && r.variant_id === mine.parent_id) || rows.find(r => r.key !== s.a.key) || rows[0]; s.b = { key: up.key, at: 'best', auto: true } }
    const a = all.get(s.a.key), b = all.get(s.b.key), main = primary([a, b].filter(r => r.kind === 'run').length ? [a, b].filter(r => r.kind === 'run') : [a, b]);
    const wait = [a, b].some(r => r.kind === 'run' && !data.get(r.run_id)?.curves && !data.get(r.run_id)?.failed), at = { a: stepOf(a, s.a.at, main), b: stepOf(b, s.b.at, main) };
    const seen = [];
    for (const k of new Set([...keysOf(a), ...keysOf(b)])) {
      if (!matches(s, k) || seen.some(r => plain(r.k) === plain(k))) continue;
      const x = valueAt(a, k, at.a), y = valueAt(b, k, at.b);
      if (!Number.isFinite(x) && !Number.isFinite(y)) continue;
      const d = Number.isFinite(x) && Number.isFinite(y) ? x - y : null, rel = d === null ? null : d / (Math.abs(y) || Math.abs(x) || 1);
      seen.push({ k, x, y, d, rel, good: d === null || !d ? 0 : (d > 0) !== worse(k) ? 1 : -1 });
    }
    s.rows = seen; s.names = [a.label, b.label, at.a == null ? '' : when(a, at.a), at.b == null ? '' : when(b, at.b)];
    const most = widest(seen), up = seen.filter(r => r.good > 0).length, down = seen.filter(r => r.good < 0).length;
    const focus = seen.find(r => r.k === s.focus)?.k || seen.find(r => r.k === main)?.k || seen[0]?.k;
    const row = r => `<tr data-lab-focus="${esc(r.k)}" class="${r.k === focus ? 'sel' : ''}" tabindex="0"><th title="${esc(r.k)}">${esc(nice(r.k))}</th><td class="num r">${fine(r.x)}</td><td class="num r">${fine(r.y)}</td><td class="labdiff"><span class="labaxis"><i class="${r.good > 0 ? 'up' : 'down'}" style="${r.d === null || !r.d ? 'display:none' : `width:${Math.min(50, Math.max(1, Math.abs(r.rel) / most * 50))}%;${r.d > 0 ? 'left:50%' : 'right:50%'}`}"></i></span></td><td class="num r">${r.d === null ? '—' : (r.d > 0 ? '+' : '') + fine(r.d)}</td><td class="num r muted">${r.rel === null ? '' : (r.rel > 0 ? '+' : '') + (r.rel * 100).toFixed(1) + '%'}</td></tr>`;
    const list = s.by === 'gap' ? [['按差距从大到小', [...seen].sort((p, q) => Math.abs(q.rel ?? -1) - Math.abs(p.rel ?? -1))]] : groups(seen.map(r => r.k), main).map(([n, ks]) => [n, ks.map(k => seen.find(r => r.k === k))]);
    const room = s.room > 860 ? s.room * .42 - 18 : s.room;
    const picture = focus ? charts.plot([[a, s.a, 1, at.a], [b, s.b, 2, at.b]].map(([r, , n, mark]) => ({ label: (n === 1 ? 'A ' : 'B ') + r.label, colour: `var(--s${n})`, ...(r.kind === 'run' ? { points: line(r, focus), mark } : { points: [], level: valueAt(r, focus) }) })), { x: '步数', px: room, tall: 250, late: !s.early, name: nice(focus) }) : '';
    const same = Number.isFinite(at.a) && Number.isFinite(at.b) && at.a !== at.b;
    return `<div class="labvs">${side(s, 'a', all, main)}<button type="button" class="iconbtn" data-lab-swap aria-label="交换 A 和 B" title="交换">⇄</button>${side(s, 'b', all, main)}</div>
      ${wait ? uiState('loading', '正在读取两边的指标…', { lines: 4 }) : `<p class="labsum"><b>A 相比 B</b><span><i class="up"></i>${up} 项更好</span><span><i class="down"></i>${down} 项更差</span>${same ? `<span class="muted">两边不是同一轮（${when(a, at.a)}，${when(b, at.b)}）</span><button type="button" class="link" data-lab-same>改看同一轮</button>` : ''}</p>
      <div class="labbar"><input class="field" type="search" data-lab-q placeholder="筛选指标" aria-label="筛选指标" value="${esc(s.q)}"><div class="seg2">${[['set', '按组'], ['gap', '按差距']].map(([k, l]) => `<button type="button" aria-pressed="${(s.by || 'set') === k}" data-lab-by="${k}">${l}</button>`).join('')}</div><span class="bdgap"></span><button type="button" class="btn sm2" data-lab-copy ${seen.length ? '' : 'disabled'}>${ic('copy', 14)}复制表格</button><button type="button" class="btn sm2" data-lab-png ${seen.length ? '' : 'disabled'}>${ic('download', 14)}导出图片</button></div>
      <div class="labduel"><div class="labtable scroll"><table class="ptab"><thead><tr><th>指标</th><th class="r">A</th><th class="r">B</th><th class="labdiff">差距</th><th class="r">A − B</th><th class="r">相对</th></tr></thead>${list.map(([n, rs]) => `<tbody><tr class="labhead"><th colspan="6">${esc(n)}</th></tr>${rs.map(row).join('')}</tbody>`).join('') || '<tbody><tr><td colspan="6" class="muted">两边没有可以对比的指标</td></tr></tbody>'}</table></div>
      ${focus ? `<figure class="labfocus" data-fig="${esc(nice(focus))}"><figcaption><b>${esc(nice(focus))}</b><span class="muted">圆点是选中的轮次；点表里的行换指标</span></figcaption>${charts.legend([{ label: 'A ' + a.label, colour: 'var(--s1)' }, { label: 'B ' + b.label, colour: 'var(--s2)', ...(b.kind === 'run' ? {} : { level: 0 }) }])}${picture}</figure>` : ''}</div>`}`;
  }

  // 图片：把屏幕上的图按主题色写成一张 SVG，再画成 PNG。
  const solid = text => text.replace(/var\((--[\w-]+)\)/g, (_, n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim() || '#888');
  const words = (x, y, t, more = '') => `<text x="${x}" y="${y}" ${more}>${esc(t)}</text>`;
  function sheet(s, host) {
    const ink = 'var(--fg)', quiet = 'var(--muted)', pad = 28;
    let body = '', W, y = 34;
    if (s.mode === 'pair') {
      W = 900; const [an, bn, as, bs] = s.names, most = widest(s.rows);
      body += words(pad, y, `A  ${an}  ${as}`, `font-size="15" font-weight="600" fill="${ink}"`) + words(pad, y += 22, `B  ${bn}  ${bs}`, `font-size="15" font-weight="600" fill="${ink}"`);
      y += 30;
      for (const [x, t] of [[pad, '指标'], [430, 'A'], [510, 'B'], [640, '差距'], [800, 'A − B'], [872, '相对']]) body += words(x, y, t, `font-size="12" fill="${quiet}" text-anchor="${x === pad ? 'start' : x === 640 ? 'middle' : 'end'}"`);
      for (const r of s.rows) { y += 24; const w = r.rel === null ? 0 : Math.min(80, Math.abs(r.rel) / most * 80); body += `<path d="M${pad} ${y + 7}H${W - pad}" stroke="var(--line2)"/><path d="M640 ${y - 11}v16" stroke="var(--line)"/>` + words(pad, y, nice(r.k), `font-size="13" fill="${ink}"`) + words(430, y, fine(r.x), `font-size="13" text-anchor="end" fill="${ink}"`) + words(510, y, fine(r.y), `font-size="13" text-anchor="end" fill="${ink}"`) + (w ? `<rect x="${r.d > 0 ? 640 : 640 - w}" y="${y - 9}" width="${w}" height="11" rx="3" fill="var(--s${r.good > 0 ? 1 : 8})"/>` : '') + words(800, y, r.d === null ? '—' : (r.d > 0 ? '+' : '') + fine(r.d), `font-size="13" text-anchor="end" fill="${ink}"`) + words(872, y, r.rel === null ? '' : (r.rel > 0 ? '+' : '') + (r.rel * 100).toFixed(1) + '%', `font-size="12" text-anchor="end" fill="${quiet}"`) }
      y += 34; body += `<rect x="${pad}" y="${y - 10}" width="11" height="11" rx="3" fill="var(--s1)"/>` + words(pad + 17, y, 'A 更好', `font-size="12" fill="${quiet}"`) + `<rect x="${pad + 80}" y="${y - 10}" width="11" height="11" rx="3" fill="var(--s8)"/>` + words(pad + 97, y, 'A 更差', `font-size="12" fill="${quiet}"`);
    } else {
      const figs = [...host.querySelectorAll('[data-fig]')].map(f => [f.dataset.fig, f.querySelector('svg[data-plot]')]).filter(f => f[1]), n = Math.min(4, Math.max(1, Math.ceil(Math.sqrt(figs.length / 1.5)))), all = sources();
      const [, , w, h] = (figs[0]?.[1].getAttribute('viewBox') || '0 0 300 168').split(' ').map(Number); W = pad * 2 + n * w + (n - 1) * 20;
      let x = pad; for (const k of s.on) { const t = all.get(k).label; if (x + t.length * 9 > W - pad) { x = pad; y += 22 } body += `<path d="M${x} ${y - 5}h16" stroke="${colour(k)}" stroke-width="3"/>` + words(x + 22, y, t, `font-size="13" fill="${ink}"`); x += 40 + [...t].reduce((n, c) => n + (c > '⺀' ? 13 : 7.6), 0) }
      y += 18;
      figs.forEach(([name, svg], i) => { const cx = pad + (i % n) * (w + 20), cy = y + Math.floor(i / n) * (h + 34), copy = svg.cloneNode(true); copy.querySelector('.hv')?.remove(); body += `<g transform="translate(${cx} ${cy})">${words(0, 16, name, `font-size="13" font-weight="600" fill="${ink}"`)}<g transform="translate(0 24)" class="p">${new XMLSerializer().serializeToString(copy).replace(/^<svg[^>]*>|<\/svg>$/g, '')}</g></g>` });
      y += Math.ceil(figs.length / n) * (h + 34);
    }
    const H = Math.round(y + 24);
    return [solid(`<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" font-family="system-ui,-apple-system,'PingFang SC','Microsoft YaHei',sans-serif"><style>.p text{fill:var(--muted);font-size:11px}.p .g{stroke:var(--line2)}.p polyline{stroke-width:2;fill:none}.p .ref{stroke-width:1.5;stroke-dasharray:5 4;fill:none}</style><rect width="100%" height="100%" fill="var(--surface)"/>${body}</svg>`), W, H];
  }
  async function png(s, host) {
    try {
      const [svg, W, H] = sheet(s, host), img = new Image(), k = Math.min(2, 16000 / Math.max(W, H));
      await new Promise((ok, no) => { img.onload = ok; img.onerror = no; img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg) });
      const c = Object.assign(document.createElement('canvas'), { width: Math.round(W * k), height: Math.round(H * k) });
      c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
      Object.assign(document.createElement('a'), { href: c.toDataURL('image/png'), download: (s.mode === 'pair' ? '两两对比' : '全部指标') + '.png' }).click();
      toast('图片已导出');
    } catch { toast('图片没有导出成功，请重试') }
  }
  const sheetText = s => [['指标', 'A ' + s.names[0], 'B ' + s.names[1], 'A-B', '相对'].join('\t'), ...s.rows.map(r => [r.k, r.x ?? '', r.y ?? '', r.d ?? '', r.rel === null ? '' : (r.rel * 100).toFixed(2) + '%'].join('\t'))].join('\n');

  function draw(host, s) {
    const all = sources();
    for (const k of s.mode === 'pair' ? [s.a?.key, s.b?.key] : s.on || []) { const r = all.get(k); if (r?.kind === 'run') void read(r.run_id) }
    const inner = empty(s) || (s.mode === 'pair' ? duel(s, all) : wall(s, all));
    // 首次选中之后才知道要读哪些。
    for (const k of s.mode === 'pair' ? [s.a?.key, s.b?.key] : s.on || []) { const r = all.get(k); if (r?.kind === 'run' && !data.has(r.run_id)) void read(r.run_id) }
    if (s.html === inner) return;
    const field = host.contains(document.activeElement) && document.activeElement, back = field?.matches?.('[data-lab-q]') ? [field.selectionStart] : null, table = host.querySelector('.labtable')?.scrollTop;
    host.innerHTML = s.html = inner;
    if (back) { const q = host.querySelector('[data-lab-q]'); q.focus(); q.setSelectionRange(back[0], back[0]) }
    if (table) host.querySelector('.labtable')?.scrollTo(0, table);
  }
  let queued = false;
  function paint() {
    if (queued) return;
    queued = true;
    queueMicrotask(() => { queued = false; for (const [host, s] of hosts) if (host.isConnected) draw(host, s); else hosts.delete(host); for (const el of document.querySelectorAll('[data-run-page]')) page(el) });
  }
  const size = new ResizeObserver(rows => { for (const r of rows) { const s = hosts.get(r.target); if (s && r.contentRect.width && Math.abs(r.contentRect.width - s.room) > 20) { s.room = r.contentRect.width; draw(r.target, s) } } });
  function bind(host, s) {
    s.room = host.clientWidth || 760; hosts.set(host, s); size.observe(host); draw(host, s);
    host.addEventListener('input', e => { if (e.target.matches('[data-lab-q]')) { s.q = e.target.value; draw(host, s) } });
    host.addEventListener('change', e => {
      const d = e.target.dataset;
      if ('labMain' in d) return void setMain(e.target.value);
      if (d.labOf) s[d.labOf] = { key: e.target.value, at: 'best' }; else if (d.labAt) s[d.labAt].at = e.target.value; else return;
      for (const side of [s.a, s.b]) if (side) side.auto = false;
      draw(host, s);
    });
    const act = e => {
      const b = e.target.closest('button,[data-lab-focus]'), d = b?.dataset;
      if (!d) return;
      if (d.labRun) { s.picked = true; s.on.has(d.labRun) ? s.on.size > 1 && s.on.delete(d.labRun) : s.on.size < 8 ? s.on.add(d.labRun) : toast('最多同时画 8 条') }
      else if ('labBig' in d) s.big = !s.big;
      else if ('labEarly' in d) s.early = !s.early;
      else if ('labSwap' in d) { [s.a, s.b] = [s.b, s.a]; s.a.auto = s.b.auto = false }
      else if (d.labBy) s.by = d.labBy;
      else if (d.labFocus) s.focus = d.labFocus;
      else if ('labSame' in d) { const all = sources(), a = all.get(s.a.key), b = all.get(s.b.key), main = primary([a, b]), have = new Set(line(b, main).map(p => p[0])), both = line(a, main).map(p => p[0]).filter(n => have.has(n)); if (!both.length) return toast('两边没有共同的轮次'); s.a.at = s.b.at = String(both.at(-1)); s.a.auto = s.b.auto = false }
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
    bind(host, s); void ctx.loadRuns(); void loadSpec();
  }

  // 自己的窗口：从基线、实验档案和队列打开。
  function open({ mode = 'all', a, b, on, title } = {}) {
    const id = 'lab' + ++serial, box = Object.assign(document.createElement('section'), { className: 'bdwin labwin', id, tabIndex: -1 });
    const s = { mode, q: '', big: false, a: a && { key: a, at: 'best' }, b: b && { key: b, at: 'best' }, on: on && new Set(on), picked: !!on };
    const head = () => `${ic('chart', 16)}<b>${esc(title || (s.mode === 'pair' ? '两两对比' : '全部指标'))}</b><div class="seg2">${[['all', '全部指标'], ['pair', '两两对比']].map(([k, l]) => `<button type="button" aria-pressed="${s.mode === k}" data-lab-mode="${k}">${l}</button>`).join('')}</div><span class="bdgap"></span><button type="button" class="iconbtn" data-lab-close aria-label="关闭">${ic('x', 16)}</button>`;
    box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', title || '指标对比');
    box.innerHTML = `<header tabindex="0" title="按住拖动">${head()}</header><div class="labbody scroll"><div class="lab"></div></div>`;
    document.body.append(box); box.style.zIndex = ++top;
    const put = movable(box, 'header', () => {}), shift = (serial % 5) * 22;
    if (innerWidth > 760) put((innerWidth - box.offsetWidth) / 2 + shift, Math.max(16, (innerHeight - box.offsetHeight) / 2) + shift);
    const host = box.querySelector('.lab'), close = () => { hosts.delete(host); size.unobserve(host); box.remove() };
    bind(host, s); void ctx.loadRuns(); void loadSpec(); box.focus({ preventScroll: true });
    box.addEventListener('pointerdown', () => { box.style.zIndex = ++top });
    box.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); close() } });
    box.querySelector('header').addEventListener('click', e => {
      if (e.target.closest('[data-lab-close]')) return close();
      const m = e.target.closest('[data-lab-mode]')?.dataset.labMode;
      if (m) { if (m === 'pair' && !s.a && s.on) { const [x, y] = [...s.on]; s.a = { key: x, at: 'best' }; if (y) s.b = { key: y, at: 'best' } } if (m === 'all' && !s.on && s.a) s.picked = true, s.on = new Set([s.a.key, s.b?.key].filter(Boolean)); s.mode = m; box.querySelector('header').innerHTML = head(); draw(host, s) }
    });
  }

  // 一次运行的完整档案。能自动得到的都自动填：参数来自命令和 SDK 配置，指标来自曲线。
  const infos = new Map(), chosen = new Map();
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
      `<ul class="rpck">${snap.checkpoints.slice(-20).reverse().map(c => `<li><code>${esc(c.path)}</code>${Number.isSafeInteger(c.step) ? ' ' + when({ ...r, kind: 'run' }, c.step) : ''}</li>`).join('')}</ul>`;
  }
  function page(host) {
    const vid = host.dataset.runPage, all = [...sources().values()].filter(r => r.kind === 'run'), mine = all.filter(r => r.variant_id === vid);
    if (!mine.length) { const none = uiState('empty', '还没有运行', { icon: 'flask', compact: true, hint: '起实验后，参数、指标和过程会自动记在这里。' }); if (host.shown !== none) host.innerHTML = host.shown = none; return }
    const r = mine.find(x => x.run_id === chosen.get(vid)) || mine.find(x => x.live) || mine[0], up = all.find(x => x.variant_id === r.parent_id && x.end_reason !== 'failed') || all.find(x => x.variant_id === r.parent_id);
    const job = ctx.job?.(r.run_id), x = info(r.run_id), snap = r.snapshot || {}, have = data.get(r.run_id);
    void read(r.run_id); if (up) { void read(up.run_id); info(up.run_id) }
    if (have?.keys?.length) void loadSpec();
    const me = { ...r, kind: 'run' }, ref = up && { ...up, kind: 'run' }, main = primary([me]), points = main ? line(me, main) : [], tops = best(points, main), last = points.at(-1), refBest = ref && best(line(ref, main), main);
    const delta = (v, w, k) => !Number.isFinite(v) || !Number.isFinite(w) || v === w ? '' : `<span class="gd ${(v > w) !== worse(k) ? 'up1' : 'down1'}">${v > w ? '+' : ''}${fine(v - w)}</span>`;
    const began = Date.parse(job?.started_at || x.created_at), over = Date.parse(job?.ended_at || x.finished_at) || (r.live ? Date.now() : Date.parse(r.updated_at));
    const epochs = job?.epochs || Number(snap.config?.epochs) || null, epoch = job?.epoch ?? null;
    const tile = (name, value, more = '') => `<div class="rptile"><span>${name}</span><b>${value}</b>${more ? `<small>${more}</small>` : ''}</div>`;
    const tiles = [
      tile('状态', `<span class="rst ${r.live ? 'run' : r.end_reason === 'finished' ? 'ok' : 'warn'}">${r.live ? '运行中' : labEnds[r.end_reason] || '已结束'}</span>`, r.live && epoch != null ? `第 ${epoch}${epochs ? '/' + epochs : ''} 轮` : r.end_reason === 'stopped_by_rule' ? '验证指标变差后自动停' : ''),
      tops && tile(`最佳 ${esc(nice(main))}`, fine(tops[1]), `${when(me, tops[0])}${refBest ? ' · 比上一版 ' + (delta(tops[1], refBest[1], main) || '持平') : ''}`),
      last && tile('最新一次', fine(last[1]), `${when(me, last[0])}${tops && last[0] !== tops[0] ? ' · 离最佳 ' + fine(last[1] - tops[1]) : ''}`),
      Number.isFinite(began) && tile('用时', span(over - began), `${new Date(began).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false })} 开始`),
      ctx.place(snap) && tile('设备', esc(snap.host || '—'), esc(ctx.place({ ...snap, host: '' }))),
    ].filter(Boolean).join('');
    const now = settings(r), was = up ? settings(up) : new Map(), names = [...new Set([...now.keys(), ...was.keys()])], changed = up ? names.filter(k => now.get(k) !== was.get(k)) : [], rest = names.filter(k => !changed.includes(k) && now.has(k));
    const param = (k, diff) => `<tr class="${diff ? 'rpdiff' : ''}"><th>${esc(k)}</th><td>${now.has(k) ? esc(now.get(k)) : '<span class="muted">没有设</span>'}</td>${up ? `<td class="muted">${was.has(k) ? esc(was.get(k)) : '没有设'}</td>` : ''}</tr>`;
    const params = !names.length ? '<p class="small muted">命令里没有读到参数。训练代码用 SDK 的 init(config=…) 登记后会显示在这里。</p>' : `<div class="labtable scroll"><table class="ptab rpparam"><thead><tr><th>参数</th><th>本次</th>${up ? `<th>上一版 ${esc(up.slug)}</th>` : ''}</tr></thead><tbody>${changed.map(k => param(k, true)).join('')}${(up ? rest.slice(0, changed.length ? 0 : 8) : rest).map(k => param(k)).join('')}</tbody></table></div>${up && rest.length > (changed.length ? 0 : 8) ? `<details class="rpmore"><summary>另外 ${rest.length - (changed.length ? 0 : 8)} 项相同</summary><div class="labtable scroll"><table class="ptab rpparam"><tbody>${rest.slice(changed.length ? 0 : 8).map(k => param(k)).join('')}</tbody></table></div></details>` : ''}`;
    const sets = groups(keysOf(me).filter(k => !isTrain(k)), main), few = sets.slice(0, 6).flatMap(([, ks]) => ks).slice(0, 14), step = tops?.[0], refStep = refBest?.[0];
    const metrics = few.length ? `<div class="labtable scroll"><table class="ptab"><thead><tr><th>指标</th><th class="r">最佳<small>${when(me, step)}</small></th><th class="r">最新<small>${when(me, last?.[0])}</small></th>${ref ? `<th class="r">上一版最佳<small>${when(ref, refStep)}</small></th><th class="r">相比</th>` : ''}</tr></thead><tbody>${few.map(k => { const v = valueAt(me, k, step), w = ref ? valueAt(ref, k, refStep) : null; return `<tr class="${k === main ? 'sel' : ''}"><th title="${esc(k)}">${esc(nice(k))}</th><td class="num r">${fine(v)}</td><td class="num r">${fine(valueAt(me, k, last?.[0]))}</td>${ref ? `<td class="num r">${fine(w)}</td><td class="r">${delta(v, w, k) || '—'}</td>` : ''}</tr>` }).join('')}</tbody></table></div>` : '';
    const train = keysOf(me).filter(k => /loss/i.test(k)).slice(0, 1), wide = Math.max(1, Math.min(3, Math.floor(((host.clientWidth || 700) + 14) / 250))), px = ((host.clientWidth || 700) - 14 * (wide - 1)) / wide;
    const figs = [...(sets[0]?.[1] || []).slice(0, train.length ? 2 : 3), ...train].map(k => `<figure title="${esc(k)}"><figcaption><b>${esc(nice(k))}</b></figcaption>${charts.plot([{ label: r.label, colour: 'var(--s1)', points: line(me, k), ...(k === main && tops ? { mark: tops[0] } : {}) }, ...(ref ? [{ label: up.label, colour: 'var(--s2)', points: line(ref, k) }] : [])].filter(s => s.points.length), { x: '步数', px, tall: 170, late: true, name: nice(k) })}</figure>`).join('');
    const git = snap.git || {}, marks = Array.isArray(snap.checkpoints) ? snap.checkpoints : [];
    const fact = (k, v) => v ? `<dt>${k}</dt><dd>${v}</dd>` : '';
    const facts = fact('代码', git.commit ? `<code>${esc(String(git.commit).slice(0, 10))}</code> ${esc(git.branch || '')}${git.dirty ? ` <span class="gd flat">有未提交改动${Array.isArray(git.changed) && git.changed.length ? ' ' + git.changed.length + ' 个文件' : ''}</span>` : ''}` : '<span class="muted">没有登记代码版本</span>') +
      fact('随机种子', Number.isSafeInteger(snap.seed) ? String(snap.seed) : now.has('seed') ? esc(now.get('seed')) : '') + fact('环境', [snap.env?.python && 'Python ' + snap.env.python, snap.env?.torch && 'PyTorch ' + snap.env.torch].filter(Boolean).map(esc).join(' · ')) +
      fact('检查点', marks.length ? marks.length + ' 个' : '') + fact('运行编号', `<code>${r.run_id}</code>`);
    const trend = job?.trend && job.trend !== 'up' ? `<p class="rptrend ${job.trend}">${ic('chart', 14)}<span>${job.trend === 'down' ? '验证指标在变差' : '验证指标不再提高'}：${when(me, job.best_step)}最佳（${fine(job.best_value)}），之后 ${job.after_best} 次验证没有超过</span></p>` : '';
    const tabs = mine.length > 1 ? `<div class="labchips" role="group" aria-label="哪一次运行">${mine.map(m => `<button type="button" class="labchip" aria-pressed="${m === r}" data-rp-run="${m.run_id}">${esc(m.run_id.slice(0, 8))}<small>${m.live ? '运行中' : labEnds[m.end_reason] || ''}</small></button>`).join('')}</div>` : '';
    const html = `${tabs}<div class="rptiles">${tiles}</div>${trend}
      ${snap.note ? `<section><h4>为什么跑</h4><p class="rpwhy">${esc(snap.note)}</p></section>` : ''}
      <section><h4>参数${up ? ` <span class="muted small">${changed.length ? `和 ${esc(up.slug)} 有 ${changed.length} 处不同` : `和 ${esc(up.slug)} 没有不同`}</span>` : ''}</h4>${params}</section>
      <section><h4>指标<span class="rpact"><button type="button" class="btn sm2" data-lab-open="all" data-on="r:${r.run_id}${up ? ',r:' + up.run_id : ''}">${ic('chart', 14)}全部指标</button><button type="button" class="btn sm2" data-lab-open="pair" data-a="r:${r.run_id}"${up ? ` data-b="r:${up.run_id}"` : ''}>${up ? '和上一版逐项比' : '逐项对比'}</button></span></h4>
        ${have?.failed ? '<p class="small muted">指标没有读到，稍后会重试。</p>' : !have?.curves ? uiState('loading', '正在读取指标…', { compact: true }) : keysOf(me).length ? `${figs ? `${ref ? charts.legend([{ label: r.label, colour: 'var(--s1)' }, { label: '上一版 ' + up.label, colour: 'var(--s2)' }]) : ''}<div class="labgrid" style="--n:${wide}">${figs}</div>` : ''}${metrics}` : '<p class="small muted">还没有指标。</p>'}</section>
      <section><h4>代码与环境</h4><dl class="xdl">${facts}</dl>${[['ckpt', '检查点', marks.length], ['cmd', '启动命令', snap.command], ['end', '结束说明', r.end_note]].filter(f => f[2]).map(([k, t]) => `<details class="rpmore" data-rp-fold="${k}"><summary>${t}</summary><div></div></details>`).join('')}</section>`;
    if (host.shown === html) return;
    const folds = new Set([...host.querySelectorAll('details[open]')].map(d => d.dataset.rpFold || 'same'));
    host.innerHTML = host.shown = html;
    host.querySelectorAll('details').forEach(d => { d.open = folds.has(d.dataset.rpFold || 'same'); d.ontoggle = () => fold(d, r) });
  }
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-rp-run]');
    if (b) { const host = b.closest('[data-run-page]'); chosen.set(host.dataset.runPage, b.dataset.rpRun); page(host) }
  });
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') paint() });
  setInterval(() => { if (document.visibilityState === 'visible' && ([...hosts.keys()].some(h => h.isConnected) || document.querySelector('[data-run-page]'))) paint() }, 60000);
  return { fill, open, page, paint, fine };
}
