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
};

export function fromRecipe(name, data) {
  const fn = RECIPES[name];
  if (!fn) throw new Error(`unknown recipe ${name}; available: ${Object.keys(RECIPES).join(", ")}`);
  return fn(data);
}
