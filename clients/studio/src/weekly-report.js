/* 周报的一页（0027）：结论在最上面，然后是图、重点实验、发现、论文、指标表和下周。
 * 内容由 Bot 分工写，数字由服务器给；框架图从节点和连线排版，不接收现成的 SVG。 */
export function mountWeekly({ esc, ic, toast, variant }) {
  document.head.insertAdjacentHTML('beforeend', `<style>
.wkpage{container-type:inline-size;box-sizing:border-box;width:100%;max-width:980px;margin:14px auto 40px;display:grid;gap:34px;overflow-wrap:anywhere}.wkpage>*{min-width:0}
.wkpage h3{margin:0 0 12px;font-size:15px;font-weight:650}.wkpage p{margin:0}
.wkhero h2{margin:6px 0 0;font-size:25px;line-height:1.4;font-weight:680;text-wrap:balance}.wkmeta{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:12.5px;color:var(--muted)}.wkmeta b{color:var(--fg);font-weight:600}
.wkhero ul{margin:16px 0 0;padding:0;list-style:none;display:grid;gap:8px;font-size:14.5px;line-height:1.65}.wkhero li{display:flex;gap:10px}.wkhero li::before{content:"";flex:none;width:6px;height:6px;margin-top:9px;border-radius:50%;background:var(--accent)}
.wknote{padding:9px 14px;border-radius:10px;background:var(--amber-soft);font-size:13px}
.wkexp{display:grid;gap:14px;padding:18px 20px 20px;border:1px solid var(--line);border-radius:14px;background:var(--surface)}.wkexp+.wkexp{margin-top:14px}
.wkexp header{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px}.wkexp h4{margin:0;font-size:16.5px;font-weight:650}.wkexp header .lk{margin-left:auto}
.wkrole{padding:1px 9px;border-radius:9px;font-size:12px;font-weight:600;white-space:nowrap;background:var(--line2);color:var(--fg)}.wkrole.lead{background:var(--ok-soft);color:var(--ok)}.wkrole.edge{background:var(--accent-soft);color:var(--accent-ink)}.wkrole.clue{background:var(--amber-soft);color:var(--amber)}
.wkwhy{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px 22px;font-size:13.5px;line-height:1.65}.wkwhy b,.wknext b{display:block;margin-bottom:2px;font-size:12px;font-weight:600;color:var(--muted)}
.wknext{font-size:13.5px;line-height:1.6}
.wkfig{margin:0;overflow-x:auto;padding:12px 10px 8px;border-radius:12px;background:var(--gray-soft)}.wkfig svg{display:block;margin:0 auto;height:auto}.wkfig figcaption{margin-top:6px;text-align:center;font-size:12.5px;color:var(--muted)}
.wkfig text{font:600 13px system-ui,sans-serif;fill:var(--fg);text-anchor:middle}.wkfig .n{font-weight:400;font-size:11.5px;fill:var(--muted)}.wkfig .l{font-weight:400;font-size:11px;fill:var(--muted);paint-order:stroke;stroke:var(--gray-soft);stroke-width:5px}
.wkfig rect{fill:var(--surface);stroke:var(--line);stroke-width:1.2}.wkfig .new rect{fill:var(--accent-soft);stroke:var(--accent);stroke-width:2}.wkfig .loss rect{stroke-dasharray:5 4;stroke:var(--muted)}.wkfig .input rect,.wkfig .output rect{fill:var(--line2)}
.wkfig path{fill:none;stroke:var(--muted);stroke-width:1.5}.wkfig .tip{fill:var(--muted);stroke:none}
.wkbars{display:grid;grid-auto-flow:dense;grid-template-columns:auto minmax(120px,1fr) auto;gap:7px 14px;align-items:center;font-size:13px}.wkbars>small{grid-column:1/-1;color:var(--muted);font-size:12px}.wkbar{position:relative;height:16px}.wkbar::before{content:"";position:absolute;inset:-4px auto -4px 50%;width:1px;background:var(--line)}.wkbar i{position:absolute;top:2px;bottom:2px;background:var(--s1)}.wkbar i.up{left:calc(50% + 1px);border-radius:0 4px 4px 0}.wkbar i.down{right:50%;border-radius:4px 0 0 4px;background:var(--s2)}
.wkbars .wkbar{grid-column:2}.wkbars .wkval{grid-column:3}.wkval{font-variant-numeric:tabular-nums;white-space:nowrap}.wkval span{color:var(--muted)}.wktop{margin-left:6px;padding:0 6px;border-radius:6px;font-size:11px;font-weight:650;background:var(--accent-soft);color:var(--accent-ink)}
.wkplot{display:grid;grid-template-columns:minmax(90px,auto) minmax(140px,1fr) auto;gap:9px 14px;align-items:center;font-size:13px}.wkplot .t{position:relative;height:18px;background:linear-gradient(var(--line),var(--line)) center/100% 1px no-repeat}.wkplot .t i{position:absolute;top:4px;width:10px;height:10px;margin-left:-5px;border-radius:50%;background:var(--s1);box-shadow:0 0 0 2px var(--surface)}.wkplot .base i{background:var(--muted)}.wkplot .t u{position:absolute;inset:-5px auto -5px;width:0;border-left:1px dashed var(--muted)}.wkplot .base{color:var(--muted)}
.wkfound{display:grid;gap:0}.wkfound>div{display:grid;grid-template-columns:64px 52px minmax(0,1fr);gap:4px 10px;padding:10px 0;border-top:1px solid var(--line2);font-size:13.5px;line-height:1.6}.wkfound>div:first-child{border-top:0;padding-top:0}.wkfound small{display:block;color:var(--muted);font-size:13px}.wkkind{color:var(--muted);font-size:12.5px;line-height:1.75}
.wktab{overflow-x:auto}.wktab table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums;border-block:1.5px solid var(--fg)}.wktab th,.wktab td{padding:7px 10px;text-align:right;white-space:nowrap}.wktab th:first-child{text-align:left;font-weight:500}.wktab thead th{border-bottom:1px solid var(--muted);font-weight:600}.wktab .ours td,.wktab .ours th{background:var(--gray-soft)}.wktab .cut>*{border-top:1px solid var(--muted)}.wktab u{text-underline-offset:3px}
.wkfold{margin-top:10px;font-size:13px}.wkfold summary{cursor:pointer;color:var(--muted)}.wkfold pre{margin:8px 0;padding:12px;border-radius:10px;background:var(--gray-soft);overflow:auto;font-size:12px;line-height:1.55}
.wkplan{margin:0;padding-left:22px;display:grid;gap:8px;font-size:14px;line-height:1.6}.wkplan small{display:block;color:var(--muted);font-size:13px}
.wkpaper{font-size:14px;line-height:1.7}.wkpaper ul{margin:6px 0;padding-left:20px}
@container (max-width:620px){.wkhero h2{font-size:20px}.wkexp{padding:14px}.wkwhy{grid-template-columns:1fr}.wkexp header .lk{margin-left:0}.wkbars{grid-template-columns:minmax(0,1fr) auto}.wkbars{grid-auto-flow:row}.wkbars .wkval{grid-column:2}.wkbars .wkbar{grid-column:1/-1;margin-bottom:6px}.wkfound>div{grid-template-columns:auto 1fr}.wkfound>div>div{grid-column:1/-1}.wkplot{grid-template-columns:minmax(0,96px) minmax(90px,1fr) auto}}
</style>`);
  const ROLE = { lead: '总体领先', edge: '单项 SOTA', clue: '指出方向' };
  const KIND = { problem: '问题', phenomenon: '现象', result: '结果', conclusion: '结论' };
  const num = v => v == null ? '—' : v.toFixed(2), signed = v => (v > 0 ? '+' : v < 0 ? '−' : '±') + Math.abs(v).toFixed(2);

  // ---- 框架图：按数据流分层，跨层的线绕开中间的框 ----
  const wide = (text, size) => [...text].reduce((n, c) => n + (c.charCodeAt(0) > 255 ? size : size * .58), 0);
  function wrap(text, size, most) {
    const lines = [''];
    for (const word of text.match(/[A-Za-z0-9_.+\-/]+\s*|./gu) || []) {
      if (lines.at(-1) && wide(lines.at(-1) + word, size) > most) lines.push('');
      lines[lines.length - 1] += word;
    }
    return lines.map(l => l.trim()).filter(Boolean);
  }
  function figure(f, id) {
    const nodes = new Map(f.nodes.map(n => [n.id, { ...n, lines: wrap(n.label, 13, 122), notes: n.note ? wrap(n.note, 11.5, 140) : [], layer: 0 }]));
    for (let k = 0; k < nodes.size; k++) for (const e of f.edges) nodes.get(e.to).layer = Math.max(nodes.get(e.to).layer, Math.min(nodes.size, nodes.get(e.from).layer + 1));
    // 没有上游的节点紧挨着用它的那一层，线不会从最左边拉过来。
    for (const n of nodes.values()) if (!f.edges.some(e => e.to === n.id)) n.layer = Math.max(0, Math.min(...f.edges.filter(e => e.from === n.id).map(e => nodes.get(e.to).layer)) - 1);
    for (const n of nodes.values()) { n.w = Math.max(76, ...n.lines.map(l => wide(l, 13)), ...n.notes.map(l => wide(l, 11.5))) + 24; n.h = 20 + n.lines.length * 18 + n.notes.length * 15 }
    const layers = [];
    for (const n of nodes.values()) (layers[n.layer] ||= []).push(n);
    const routes = f.edges.map((e, i) => {
      const a = nodes.get(e.from), b = nodes.get(e.to), way = [a];
      for (let l = a.layer + 1; l < b.layer; l++) { const d = { dummy: true, w: 0, h: 14, id: `${i}:${l}` }; (layers[l] ||= []).push(d); way.push(d) }
      return { ...e, way: [...way, b] };
    });
    const near = new Map();
    for (const r of routes) r.way.slice(1).forEach((n, i) => { const m = r.way[i]; near.set(n, [...near.get(n) || [], m]); near.set(m, [...near.get(m) || [], n]) });
    const place = () => layers.forEach(l => l.forEach((n, i) => { n.at = (i + .5) / l.length }));
    place();
    for (let k = 0; k < 6; k++) { for (const l of k % 2 ? [...layers].reverse() : layers) { const key = new Map(l.map(n => { const x = near.get(n) || []; return [n, x.length ? x.reduce((s, m) => s + m.at, 0) / x.length : n.at] })); l.sort((a, b) => key.get(a) - key.get(b)) } place() }
    const GAP = 18, tall = Math.max(...layers.map(l => l.reduce((s, n) => s + n.h + GAP, -GAP)));
    let x = 4;
    layers.forEach((l, i) => {
      const w = Math.max(...l.map(n => n.w)), words = Math.max(0, ...routes.flatMap(r => r.label && r.way[0].layer === i ? [wide(r.label, 11)] : []));
      let y = 4 + (tall - l.reduce((s, n) => s + n.h + GAP, -GAP)) / 2;
      for (const n of l) { n.x = x + (w - n.w) / 2; n.y = y; n.cx = x + w / 2; n.cy = y + n.h / 2; y += n.h + GAP; if (n.dummy) { n.x = x; n.w = w } }
      x += w + Math.max(44, words + 22);
      l.end = x;
    });
    const W = Math.ceil(Math.max(...[...nodes.values()].map(n => n.x + n.w)) + 4), H = Math.ceil(tall + 8);
    const lines = routes.map(r => {
      let d = '';
      r.way.slice(1).forEach((b, i) => { const a = r.way[i], x1 = a.x + a.w, x2 = b.x - (b.dummy ? 0 : 7), m = (x1 + x2) / 2; d += `${i ? 'L' : 'M'}${x1} ${a.cy}C${m} ${a.cy} ${m} ${b.cy} ${x2} ${b.cy}` });
      const b = r.way.at(-1), a = r.way[0], n = r.way[1], mx = (a.x + a.w + n.x) / 2, my = (a.cy + n.cy) / 2;
      return `<path d="${d}"/><path class="tip" d="M${b.x - 8} ${b.cy - 4.5}L${b.x - .5} ${b.cy}L${b.x - 8} ${b.cy + 4.5}Z"/>${r.label ? `<text class="l" x="${mx}" y="${my - 5}">${esc(r.label)}</text>` : ''}`;
    }).join('');
    const boxes = [...nodes.values()].map(n => `<g class="${esc(n.kind)}"><rect x="${n.x}" y="${n.y}" width="${n.w}" height="${n.h}" rx="9"/>${
      n.lines.map((l, i) => `<text x="${n.x + n.w / 2}" y="${n.y + 24 + i * 18}">${esc(l)}</text>`).join('')}${
      n.notes.map((l, i) => `<text class="n" x="${n.x + n.w / 2}" y="${n.y + 24 + n.lines.length * 18 + i * 15 - 2}">${esc(l)}</text>`).join('')}</g>`).join('');
    return `<figure class="wkfig"><svg viewBox="0 0 ${W} ${H}" width="${W}" style="max-width:max(100%,${Math.round(W * .72)}px);min-width:${Math.round(W * .72)}px" role="img" aria-label="${esc(f.caption)}">${lines}${boxes}</svg><figcaption>${esc(f.caption)}（蓝框是这次新加或改动的部分）</figcaption></figure>`;
  }

  // ---- 数字：和第一条基线比，差多少画多长 ----
  function bars(r, item) {
    const cells = r.picks[item.ref].values, meta = new Map(r.metrics.map(m => [m.key, m])), base = r.baselines[0];
    const rows = item.metrics.filter(k => cells[k] && meta.has(k)).map(k => ({ ...cells[k], ...meta.get(k) }));
    if (!rows.length) return '';
    const most = Math.max(1e-9, ...rows.map(m => Math.abs(m.delta || 0))), step = r.picks[item.ref].step;
    return `<div class="wkbars"><small>${base ? `和 ${esc(base.name)} 相差多少` : ''}${step == null ? '' : ` · 取主指标最好的第 ${step} 轮`}</small>${rows.map(m => {
      const good = m.goal === 'min' ? -m.delta : m.delta;
      return `<span class="wkname">${esc(m.label)}</span><span class="wkval">${num(m.value)} <span>${m.delta == null ? '基线没有这项' : signed(m.delta)}</span>${m.top ? `<b class="wktop" title="${m.delta == null ? '在本项目的实验里最好' : '超过登记的基线和本项目其他实验'}">${m.delta == null ? '项目最好' : 'SOTA'}</b>` : ''}</span>
        <span class="wkbar" title="${esc(m.label)} ${num(m.value)}${m.delta == null ? '' : `，${signed(m.delta)}`}">${m.delta == null ? '' : `<i class="${good >= 0 ? 'up' : 'down'}" style="width:${(Math.abs(m.delta) / most * 49).toFixed(1)}%"></i>`}</span>`;
    }).join('')}</div>`;
  }
  // 主指标在哪里：重点实验和基线排在一条轴上。
  function standing(r) {
    const t = r.table, j = t ? t.metrics.indexOf(r.metrics.find(m => m.tier === 'main')?.key ?? t.metrics[0]) : -1;
    if (j < 0) return '';
    const m = r.metrics.find(x => x.key === t.metrics[j]), rows = t.rows.map(x => ({ ...x, v: x.values[j] })).filter(x => x.v != null).sort((a, b) => m.goal === 'min' ? a.v - b.v : b.v - a.v);
    if (rows.length < 3) return '';
    const all = rows.map(x => x.v), lo = Math.min(...all), hi = Math.max(...all), at = v => (4 + (hi > lo ? (v - lo) / (hi - lo) : .5) * 92).toFixed(1);
    const title = ref => r.parts.experiments.items.find(i => i.ref === ref)?.title || ref, line = rows.find(x => !x.ref);
    return `<section><h3>${esc(m.label)}：重点实验站在哪里</h3><div class="wkplot">${rows.map(x => `<span class="${x.ref ? '' : 'base'}">${esc(x.ref ? title(x.ref) : x.label)}</span>
      <span class="t${x.ref ? '' : ' base'}" title="${esc(x.ref || x.label)} ${num(x.v)}">${line ? `<u style="left:${at(line.v)}%"></u>` : ''}<i style="left:${at(x.v)}%"></i></span><span class="wkval">${num(x.v)}</span>`).join('')}</div></section>`;
  }
  function experiment(r, item, i, figures) {
    const p = r.picks[item.ref], part = (name, text) => text ? `<div><b>${name}</b>${esc(text)}</div>` : '', drawn = figures.find(f => f.ref === item.ref);
    return `<article class="wkexp"><header><span class="wkrole ${esc(item.role)}">${ROLE[item.role] || ''}</span><h4>${esc(item.title)}</h4><button type="button" class="lk" data-wk-variant="${esc(p.variant_id)}">${esc(item.ref)}</button></header>
      ${drawn ? figure(drawn, i) : ''}<div class="wkwhy">${part('为什么做', item.why)}${part('怎么设计', item.design)}${part('说明什么', item.result)}</div>
      ${bars(r, item)}${item.next ? `<div class="wknext"><b>接下来</b>${esc(item.next)}</div>` : ''}</article>`;
  }
  function table(r) {
    const t = r.table;
    if (!t) return '';
    const label = new Map(r.metrics.map(m => [m.key, m.label])), cell = (v, j) => v == null ? '—' : v === t.best[j][0] ? `<b>${num(v)}</b>` : v === t.best[j][1] ? `<u>${num(v)}</u>` : num(v);
    const first = t.rows.findIndex(x => x.ref);
    return `<section><h3>指标表</h3><div class="wktab"><table><thead><tr><th>方法</th>${t.metrics.map(k => `<th>${esc(label.get(k))}</th>`).join('')}</tr></thead><tbody>${
      t.rows.map((x, i) => `<tr class="${x.ref ? 'ours' : ''}${i === first && i ? ' cut' : ''}"><th scope="row">${esc(x.label)}</th>${x.values.map((v, j) => `<td>${cell(v, j)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
      <details class="wkfold" data-fold="tex"><summary>LaTeX 源码</summary><pre>${esc(t.latex)}</pre><button type="button" class="btn sm2" data-wk-tex>${ic('copy', 14)}复制 LaTeX</button></details></section>`;
  }
  function page(r) {
    const { summary, experiments, figures, findings, paper } = r.parts, s = r.stats, items = experiments.items, drawn = figures?.items || [];
    const day = t => new Date(t).toLocaleDateString('zh-CN', { month: 'long', day: 'numeric' });
    const auto = [experiments.auto && '实验', findings.auto && '发现', !summary && '总结'].filter(Boolean).join('、');
    const note = r.state === 'writing' ? `Bot 正在写${auto ? `，${auto}还没交` : ''}。写好一部分就显示一部分。` : r.state === 'stalled' ? 'Bot 没有写完，缺的部分按实验记录整理。可以点「现在汇总」重来。' : r.state === 'draft' ? '这一份是服务器按实验记录整理的，还没有 Bot 写过。' : '';
    return `<div class="wkpage"><section class="wkhero"><div class="wkmeta"><span>${day(r.period_start)} 至 ${day(r.period_end)}</span><span>跑完 <b>${s.experiments}</b> 个实验</span><span>新发现 <b>${s.findings}</b> 条</span><span>在跑 <b>${s.running}</b>，排队 <b>${s.queued}</b></span></div>
        <h2>${esc(summary?.headline || (items.length ? `${items.length} 个实验值得看` : '这周没有值得单独写的实验'))}</h2>
        ${summary ? `<ul>${summary.points.map(p => `<li><span>${esc(p.text)}</span></li>`).join('')}</ul>` : ''}</section>
      ${note ? `<p class="wknote" role="status">${note}</p>` : ''}
      ${standing(r)}
      ${items.length ? `<section><h3>重点实验</h3>${items.map((x, i) => experiment(r, x, i, drawn)).join('')}</section>` : ''}
      ${drawn.filter(f => !items.some(x => x.ref === f.ref)).map((f, i) => `<section><h3>方法图：${esc(f.ref)}</h3>${figure(f, 'x' + i)}</section>`).join('')}
      ${findings.items.length ? `<section><h3>发现、现象和问题</h3><div class="wkfound">${findings.items.map(f => `<div>${f.id ? `<button type="button" class="lk" data-ref="${esc(f.ref)}" data-kind="finding" data-id="${esc(f.id)}" data-ref-scope="${esc(r.scope_id)}">${esc(f.ref)}</button>` : `<b>${esc(f.ref)}</b>`}<span class="wkkind">${KIND[f.kind] || ''}</span><div>${esc(f.say)}${f.so ? `<small>${esc(f.so)}</small>` : ''}</div></div>`).join('')}</div></section>` : ''}
      ${table(r)}
      ${paper ? `<section class="wkpaper"><h3>论文草稿</h3><p>${esc(paper.say)}</p>${paper.items.length ? `<ul>${paper.items.map(t => `<li>${esc(t)}</li>`).join('')}</ul>` : ''}${paper.gap ? `<p><b>还缺：</b>${esc(paper.gap)}</p>` : ''}</section>` : ''}
      ${summary ? `<section><h3>下周先做</h3><ol class="wkplan">${summary.next.map(n => `<li>${esc(n.text)}${n.why ? `<small>${esc(n.why)}</small>` : ''}</li>`).join('')}</ol></section>` : ''}
      ${r.left.length ? `<details class="wkfold" data-fold="left"><summary>另外 ${r.left.length} 个实验没有写</summary><p class="small muted" style="margin-top:8px">${r.left.map(esc).join('、')}</p></details>` : ''}</div>`;
  }
  function bind(host, r) {
    for (const b of host.querySelectorAll('[data-wk-variant]')) b.onclick = () => variant(b.dataset.wkVariant);
    const tex = host.querySelector('[data-wk-tex]');
    if (tex) tex.onclick = () => navigator.clipboard.writeText(r.table.latex).then(() => toast('已复制 LaTeX'), () => toast('复制失败，请允许剪贴板访问后重试'));
  }
  return { page, bind };
}
