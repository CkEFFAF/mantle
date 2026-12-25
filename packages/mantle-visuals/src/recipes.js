// Recipes: teaching patterns that expand into a full spec (docs/specs/0012 §3).
// Most visuals should start here: pick the pattern, fill in the data, then adjust the spec.
// Every recipe returns a plain spec, so authors can keep editing it like any other.

export const RECIPES = {
  // Two ways side by side on the same scale: same input, different method or result.
  compare({ title, left, right, verdict, skin }) {
    const side = (id, s) => {
      const comps = [{ id: `${id}T`, type: "label", text: s.title, align: "center", size: 15 }];
      if (s.picto) comps.push({ id: `${id}P`, type: "pictogram", name: s.picto, label: s.label || "", weight: 2 });
      if (s.items) comps.push({ id, type: "tokens", items: s.items, role: s.role || (id === "L" ? "q" : "k"), weight: 1 });
      if (s.value !== undefined) comps.push({ id: `${id}V`, type: "bars", items: [{ label: s.metric || "", value: s.value, role: s.role }], max: Math.max(left.value || 0, right.value || 0) || undefined, weight: 2 });
      return comps;
    };
    const L = side("L", left), R = side("R", right);
    const components = [...L, ...R];
    if (title) components.unshift({ id: "title", type: "label", text: title, align: "center", size: 16 });
    const col = (cs) => ({ type: "column", items: cs.map((c) => c.id), gap: 10 });
    const steps = [
      { say: left.say || `先看左边：${left.title}`, show: L.map((c) => c.id) },
      { say: right.say || `再看右边：${right.title}`, show: R.map((c) => c.id) },
    ];
    if (verdict) steps.push({ say: verdict, grow: [left.value !== undefined ? "LV" : "L", right.value !== undefined ? "RV" : "R"], hi: [right.value !== undefined ? "RV" : "R"] });
    return {
      renderer: "1", skin: skin || "paper", components,
      layout: title ? { type: "column", items: ["title", { type: "beside", items: [col(L), col(R)], weight: 6 }] } : { type: "beside", items: [col(L), col(R)], gap: 40 },
      steps,
    };
  },

  // A process walked one stage at a time, with the current stage in focus.
  pipeline({ items, says = [], result, skin }) {
    const steps = items.map((_, i) => ({ say: says[i] || items[i], show: i ? [`flow[${i}]`, `flow.e${i}`] : ["flow[0]"], hi: [`flow[${i}]`] }));
    if (result) steps.push({ say: result, o: [`flow[${items.length - 1}]`] });
    return { renderer: "1", skin: skin || "paper", components: [{ id: "flow", type: "flowbox", items }], steps };
  },

  // Looking one key up in a page tree (B+ tree), then optionally scanning a range along the leaves.
  treeLookup({ levels, param = { id: "key", label: "查找键", min: 1, max: 30, default: 15 }, range = true, skin }) {
    const L = levels.length;
    const id = param.id;
    const node = (l) => (l === 0 ? "tree.l0.p0" : l === L - 1 ? `tree.l${l}.p{leaf(${id})}` : `tree.l${l}.p{child(${id})}`);
    const steps = [];
    const path = [];
    for (let l = 0; l < L; l++) {
      path.push(node(l));
      steps.push({
        say: l === 0 ? `从根页开始，比较 ${param.label} 落在哪个区间。读第 1 页。` : l === L - 1 ? `到叶子页找到这个键：一共读 ${L} 页。` : `到第 ${l + 1} 层再比较一次。读第 ${l + 1} 页。`,
        show: [`tree.l${l}`],
        hi: [node(l)],
        ...(l > 0 ? { path: [...path] } : {}),
        ...(l === L - 1 ? { o: [`tree.keys[{key(${id})}]`] } : {}),
      });
    }
    if (range) steps.push({ say: "范围查询：顺着叶子链表往右走，不回到根。", show: ["tree.chain"], scan: "tree.chain" });
    return {
      renderer: "1", skin: skin || "paper", params: [param],
      components: [
        { id: "tree", type: "pagetree", levels, chain: range, at: [20, 20, 600, 230] },
        { id: "q", type: "label", text: `${param.label} = {${id}}`, at: [20, 270, 300, 24] },
      ],
      steps,
    };
  },

  // A row of options with probabilities, then a check that keeps or rejects each (sampling, voting, filters).
  checkEach({ items, probs, keep, says = [], skin }) {
    const n = items.length;
    const steps = [
      { say: says[0] || "先摆出候选。", show: ["cand"] },
      { say: says[1] || "每个候选有一个概率。", show: ["p"], grow: ["p"] },
    ];
    items.forEach((_, i) => steps.push({ say: says[i + 2] || `看第 ${i + 1} 个：${keep[i] ? "留下" : "拒绝"}。`, hi: [`cand[${i}]`], [keep[i] ? "o" : "x"]: [`cand[${i}]`] }));
    return {
      renderer: "1", skin: skin || "chalk", components: [
        { id: "cand", type: "tokens", items, weight: 1 },
        { id: "p", type: "bars", items: items.map((t, i) => ({ label: t, value: probs[i] })), max: 1, weight: 2 },
      ],
      steps: steps.slice(0, Math.min(12, 2 + n)),
    };
  },

  // Two writers work from the same old value; the later one wipes out the earlier (lost update).
  overwrite({ who = ["事务 A", "事务 B"], name = "库存", start, writes, want, title, skin }) {
    const [a, b] = who;
    const cell = `{step < 3 ? ${start} : step < 4 ? ${writes[0]} : ${writes[1]}}`;
    return {
      renderer: "1", skin: skin || "studio", title: title || `${name}被盖掉了一次`,
      components: [
        { id: "A", type: "box", text: a, size: 16, at: [50, 40, 150, 44] }, { id: "B", type: "box", text: b, size: 16, at: [440, 40, 150, 44] },
        { id: "ma", type: "box", text: `手里：{step < 3 ? ${start} : ${writes[0]}}`, fill: "q", size: 16, at: [65, 100, 120, 40] },
        { id: "mb", type: "box", text: `手里：{step < 4 ? ${start} : ${writes[1]}}`, fill: "k", size: 16, at: [455, 100, 120, 40] },
        { id: "row", type: "matrix", values: [[name, cell]], aspect: 2.4, at: [210, 220, 220, 60] },
        ...(want !== undefined ? [{ id: "want", type: "label", text: `应该是 ${want}`, role: "o", align: "center", at: [230, 300, 180, 22] }] : []),
      ],
      steps: [
        { say: `${a}先读，拿到 ${start}。`, show: ["A", "B", "row", "ma"], send: [{ from: "row.r0c1", to: "ma", text: String(start), role: "q" }] },
        { say: `${b}也读，拿到的还是 ${start}。`, show: ["mb"], send: [{ from: "row.r0c1", to: "mb", text: String(start), role: "k" }] },
        { say: `${a}算好，写回 ${writes[0]}。`, send: [{ from: "ma", to: "row.r0c1", text: String(writes[0]), role: "q" }] },
        { say: `${b}用手里的旧值算，写回 ${writes[1]}，盖掉了 ${a}写的。`, send: [{ from: "mb", to: "row.r0c1", text: String(writes[1]), role: "k" }], x: ["row.r0c1"], ...(want !== undefined ? { show: ["want"] } : {}) },
      ],
    };
  },

  // One thing walks through its states: a marker moves from state to state, and says why.
  states({ items, moves, title, skin }) {
    const n = items.length, w = Math.min(130, (600 - (n - 1) * 40) / n), gap = n > 1 ? (600 - w * n) / (n - 1) : 0;
    const at = (i) => [20 + i * (w + gap), 140, w, 50];
    const steps = [{ say: moves[0].say || `一开始在「${items[moves[0].to ?? 0]}」。`, show: [...items.map((_, i) => `s${i}`), "me"], hi: [`s${moves[0].to ?? 0}`] }];
    moves.slice(1).forEach((m) => steps.push({ say: m.say, move: [{ id: "me", to: [at(m.to)[0] + w / 2, 104] }], hi: [`s${m.to}`] }));
    const from = at(moves[0].to ?? 0);
    return {
      renderer: "1", skin: skin || "studio", title,
      components: [...items.map((t, i) => ({ id: `s${i}`, type: "box", text: t, size: 16, at: at(i) })), { id: "me", type: "box", text: moves[0].label || "现在", fill: "hi", at: [from[0] + w / 2 - 32, 90, 64, 28] }],
      steps,
    };
  },

  // Data goes from place to place; each hop carries a named value and fills the place it reaches.
  transfer({ places, hops, title, skin }) {
    const n = places.length, w = Math.min(150, (600 - (n - 1) * 60) / n), gap = n > 1 ? (600 - w * n) / (n - 1) : 0;
    const comps = places.flatMap((p, i) => {
      const x = 20 + i * (w + gap);
      return [{ id: `p${i}`, type: "label", text: p.name, align: "center", size: 15, at: [x, 88, w, 22] }, { id: `v${i}`, type: "box", text: p.value ?? "空", size: 16, at: [x, 134, w, 60] }];
    });
    hops.forEach((h, k) => { const c = comps.find((x) => x.id === `v${h.to}`); c.text = `{step < ${k + 2} ? ${lit(c.text)} : '${words(h.text)}'}`; });
    return {
      renderer: "1", skin: skin || "studio", title, components: comps,
      steps: [{ say: places[0].say || "数据先在这里。", show: comps.map((c) => c.id), hi: ["v0"] }, ...hops.map((h) => ({ say: h.say, send: [{ from: `v${h.from}`, to: `v${h.to}`, text: String(h.text) }], hi: [`v${h.to}`] }))],
    };
  },

  // A formula, filled in one number at a time, then worked out.
  substitute({ terms, result, title, skin }) {
    const wide = terms.map((t) => (t.value === undefined ? 34 : 64)), sum = wide.reduce((a, v) => a + v, 0) + 8 * (terms.length - 1);
    const k = Math.min(1, 590 / sum), given = terms.filter((t) => t.value !== undefined);
    let x = 320 - sum * k / 2;
    const comps = [], steps = [{ say: "先看公式，再看手里有哪些数。", show: [] }];
    terms.forEach((t, i) => {
      const at = [Math.round(x), 210, Math.round(wide[i] * k), 46];
      x += (wide[i] + 8) * k;
      if (t.value === undefined) { comps.push({ id: `t${i}`, type: "label", text: t.text, align: "center", size: 20, at }); steps[0].show.push(`t${i}`); return; }
      const g = given.indexOf(t), gw = Math.min(110, 560 / given.length - 12);
      comps.push({ id: `t${i}`, type: "box", text: t.text, size: 18, at }, { id: `n${i}`, type: "box", text: String(t.value), size: 18, fill: "o", at }, { id: `g${i}`, type: "box", text: `${t.text} = ${t.value}`, size: 16, fill: "q", at: [Math.round(320 - given.length * (gw + 12) / 2 + g * (gw + 12) + 6), 80, Math.round(gw), 40] });
      steps[0].show.push(`t${i}`, `g${i}`);
      steps.push({ say: t.say || `把 ${t.text} 换成 ${t.value}。`, show: [`n${i}`], hide: [`t${i}`], send: [{ from: `g${i}`, to: `n${i}`, text: String(t.value), role: "o" }] });
    });
    if (result) { comps.push({ id: "res", type: "label", text: result.text, align: "center", size: 20, role: "o", at: [120, 285, 400, 30] }); steps.push({ say: result.say || "算出结果。", show: ["res"] }); }
    return { renderer: "1", skin: skin || "studio", title, components: comps, steps };
  },

  // A curve and a point that travels along it; a slider bends the curve.
  curve({ expr, x, y, x_label, y_label, label, stops, param, title, skin }) {
    const at = stops.slice(0, -1).reduceRight((rest, s, i) => `step < ${i + 2} ? ${s.x} : ${rest}`, String(stops[stops.length - 1].x));
    return {
      renderer: "1", skin: skin || "studio", title, ...(param ? { params: [param] } : {}),
      components: [{ id: "plot", type: "plot", x, y, x_label, y_label, curves: [{ expr, role: "q", label }], points: [{ x: `{${at}}`, label: stops.some((s) => s.label) ? `{${stops.slice(0, -1).reduceRight((rest, s, i) => `step < ${i + 2} ? '${words(s.label)}' : ${rest}`, `'${words(stops[stops.length - 1].label)}'`)}}` : undefined }], at: [40, 20, 560, 310] }],
      steps: stops.map((s, i) => ({ say: s.say, ...(i ? {} : { show: ["plot"] }), hi: ["plot.p0"] })),
    };
  },

  // The whole first, then lean in on one part to see what is inside, then back out.
  zoom({ parts, focus, inside, says = [], title, skin }) {
    const n = parts.length, w = Math.min(230, (600 - (n - 1) * 24) / n), at = (i) => [20 + i * (w + 24) + (600 - n * w - (n - 1) * 24) / 2, 90, w, 170];
    const f = at(focus), row = (f[3] - 50) / inside.length;
    const comps = parts.map((t, i) => ({ id: `p${i}`, type: "box", text: "", at: at(i).map(Math.round) }));
    parts.forEach((t, i) => comps.push({ id: `t${i}`, type: "label", text: t, align: "center", size: 16, at: [Math.round(at(i)[0]), 98, Math.round(w), 20] }));
    inside.forEach((t, i) => comps.push({ id: `in${i}`, type: "box", text: typeof t === "string" ? t : t.text, fill: "q", at: [Math.round(f[0] + 14), Math.round(126 + i * row), Math.round(w - 28), Math.round(row - 8)] }));
    return {
      renderer: "1", skin: skin || "studio", title, components: comps,
      steps: [
        { say: says[0] || "先看整体。", show: parts.flatMap((_, i) => [`p${i}`, `t${i}`]) },
        { say: says[1] || `走近「${parts[focus]}」。`, camera: `p${focus}`, hi: [`p${focus}`] },
        ...inside.map((t, i) => ({ say: (typeof t === "object" && t.say) || `里面有${typeof t === "string" ? t : t.text}。`, show: [`in${i}`], hi: [`in${i}`] })),
        { say: says[2] || "退回来，看它在整体里的位置。", camera: "all", o: [`p${focus}`] },
      ],
    };
  },

  // Items in a row compared and exchanged (sorting, reordering, eviction).
  swap({ items, swaps, done, title, skin }) {
    const n = items.length, w = Math.min(64, 560 / n - 14), x = (i) => Math.round(320 - (n * (w + 14) - 14) / 2 + i * (w + 14));
    const where = items.map((_, i) => i);
    const steps = [{ say: "先看原来的顺序。", show: items.map((_, i) => `i${i}`) }];
    for (const s of swaps) {
      const [a, b] = [where.indexOf(s.a), where.indexOf(s.b)];
      if (a < 0 || b < 0) throw new Error("swap: a and b are positions in the row");
      steps.push({ say: s.say, move: [{ id: `i${a}`, to: [x(s.b) + w / 2, 180] }, { id: `i${b}`, to: [x(s.a) + w / 2, 180] }], hi: [`i${a}`, `i${b}`] });
      where[a] = s.b; where[b] = s.a;
    }
    if (done) steps.push({ say: done, o: items.map((_, i) => `i${i}`) });
    return { renderer: "1", skin: skin || "studio", title, components: items.map((t, i) => ({ id: `i${i}`, type: "box", text: String(t), fill: "q", size: 22, at: [x(i), Math.round(180 - w / 2), w, w] })), steps };
  },

  // Numbers added into a running total, one after the other.
  accumulate({ items, unit = "", name = "合计", title, skin }) {
    let sum = 0;
    const sums = items.map((i) => (sum += i.value));
    const total = sums.slice(0, -1).reduceRight((rest, v, i) => `step < ${i + 3} ? ${v} : ${rest}`, String(sum));
    const n = items.length, w = Math.min(120, 600 / n - 14), x = (i) => Math.round(320 - (n * (w + 14) - 14) / 2 + i * (w + 14));
    return {
      renderer: "1", skin: skin || "studio", title,
      components: [
        ...items.map((it, i) => ({ id: `i${i}`, type: "box", text: `${it.label} ${it.value}${unit}`, size: 16, fill: "q", at: [x(i), 60, Math.round(w), 44] })),
        { id: "bar", type: "bars", items: [{ label: name, value: `{step < 2 ? 0 : ${total}}`, role: "o" }], max: sum, at: [250, 130, 140, 200] },
      ],
      steps: [{ say: "先摆出每一项。", show: [...items.map((_, i) => `i${i}`), "bar"] }, ...items.map((it, i) => ({ say: it.say || `加上${it.label}，到 ${sums[i]}${unit}。`, send: [{ from: `i${i}`, to: "bar[0]", text: `+${it.value}`, role: "o" }] }))],
    };
  },
};
// Words inside an expression: {step < 2 ? '空' : 'v2'}. Quotes and braces would end it early.
const words = (t) => String(t ?? "").replace(/['"<>&{}\\]/g, "");
const lit = (t) => (/^\{.*\}$/.test(t) ? `(${t.slice(1, -1)})` : `'${words(t)}'`);

export function fromRecipe(name, data) {
  const fn = RECIPES[name];
  if (!fn) throw new Error(`unknown recipe ${name}; available: ${Object.keys(RECIPES).join(", ")}`);
  return fn(data);
}
