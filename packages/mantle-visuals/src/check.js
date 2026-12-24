// Checks for visuals and storyboards (docs/specs/0012 §5, §8a). Deterministic; every problem has
// {level: "error" | "warn", path, code, message, hint} so an author (bot or person) can fix it fast.

import { COMPONENT_TYPES, PICTOGRAMS, W, H, evaluate, render, sanitizeSvg, scopeFor } from "./visuals.js";

// Field catalog: the single source for check rules, the skill's component list and editors.
export const FIELDS = {
  label: { required: ["text"], optional: ["at", "size", "align", "caption", "role", "ring", "serif"], note: "一行文字；板上只放名字、数字、短状态" },
  box: { required: [], optional: ["text", "at", "fill"], note: "带文字的框" },
  arrow: { required: ["from", "to"], optional: ["text"], note: "from/to 是元素 id 或 [x,y]，自动连到框边" },
  tokens: { required: ["items"], optional: ["role", "at"], note: "词元行；子元素 id[i]" },
  vector: { required: ["values"], optional: ["role", "show_values", "at"], note: "一排方块；子元素 id[i]" },
  matrix: { required: ["values"], optional: ["row_labels", "col_labels", "role", "show_values", "max", "title", "note", "aspect", "fill", "at"], note: "矩阵；子元素 id.r{i}c{j}" },
  heatmap: { required: ["values"], optional: ["row_labels", "col_labels", "role", "max", "title", "note", "aspect", "at"], note: "按数值深浅着色的矩阵；对比的两张图给同一个 max，保证同一刻度" },
  bars: { required: ["items"], optional: ["max", "role", "at"], note: "柱状对比（同一刻度）；子元素 id[i]；配合 grow" },
  flowbox: { required: ["items"], optional: ["at"], note: "流程块；子元素 id[i]、连线 id.e{i}" },
  chain: { required: ["items"], optional: ["direction", "at"], note: "链表 / 版本链；子元素 id[i]、连线 id.e{i}" },
  pagetree: { required: ["levels"], optional: ["chain", "at"], note: "分页树（B+ 树）；id.l{L}、id.l{L}.p{P}、叶子键 id.keys[k]、id.chain；函数 child()/leaf()/key()" },
  lanes: { required: ["lanes"], optional: ["events", "at"], note: "泳道时序；事件 id.{lane}.e{j}" },
  numberline: { required: ["records"], optional: ["min", "max", "gaps", "at"], note: "数轴；记录 id[i]、空隙 id.gap{i}" },
  bitmap: { required: ["rows"], optional: ["role", "at"], note: "像素图（来自 trace）；配合 grow 逐格填出" },
  pictogram: { required: ["name"], optional: ["label", "at"], note: `火柴人式图标：${Object.keys(PICTOGRAMS).join("、")}` },
  svg: { required: ["markup"], optional: ["parts", "labels", "at"], note: "Agent 手写的 SVG（可含 SMIL 动画），清洗后显示；内部带 id 的元素成为可寻址的部件 <组件>.<id>，parts 给出它们在 SVG 坐标里的框" },
  image: { required: [], optional: ["src", "prompt", "style", "image_size", "hotspots", "labels", "alt", "at"], note: "图片：src 为 asset:<id>；只有 prompt 时是待生成的图片；hotspots 让图上区域参与步骤、记号与点选提问" },
};
const STEP_KEYS = new Set(["say", "caption", "show", "hi", "path", "scan", "grow", "o", "x", "dim", "move", "pause", "ask", "narrate", "cues"]);
const ROLES = new Set(["q", "k", "v", "o", "hi", "x", "mut", "fg", "teal", "note"]);
const ID = /^[A-Za-z][A-Za-z0-9_-]{0,31}$/;
const EMOJI = /\p{Extended_Pictographic}/gu;
const FORBIDDEN_TEXT = /(javascript:|<\s*script|\bon[a-z]+\s*=)/i;
const FREE = new Set(["svg", "image"]);

function issue(level, path, code, message, hint = "") { return { level, path, code, message, hint }; }

function strings(value, path, out) {
  if (typeof value === "string") out.push([path, value]);
  else if (Array.isArray(value)) value.forEach((v, i) => strings(v, `${path}[${i}]`, out));
  else if (value && typeof value === "object") for (const [k, v] of Object.entries(value)) strings(v, `${path}.${k}`, out);
  return out;
}
function overlap(a, b) {
  const x = Math.max(0, Math.min(a[0] + a[2], b[0] + b[2]) - Math.max(a[0], b[0]));
  const y = Math.max(0, Math.min(a[1] + a[3], b[1] + b[3]) - Math.max(a[1], b[1]));
  const small = Math.min(a[2] * a[3], b[2] * b[3]);
  return small > 0 ? (x * y) / small : 0;
}
const shown = (text) => String(text ?? "").replace(/\{[^{}]*\}/g, "00");
function textWidth(text, size) { let w = 0; for (const ch of shown(text)) w += /[⺀-￿]/.test(ch) ? size : size * 0.56; return w; }
// The words of a hand-drawn SVG with their boxes. Transformed ones are left out: their place is unknown.
function drawnTexts(markup) {
  if (/transform\s*=/.test(markup)) return [];
  const attr = (tag, name) => (tag.match(new RegExp(`\\s${name}\\s*=\\s*"([^"]*)"`)) || [])[1];
  return [...markup.matchAll(/<text\b([^>]*)>([^<]+)<\/text>/g)].map(([, tag, text]) => {
    const size = parseFloat(attr(tag, "font-size")) || 16, w = textWidth(text.trim(), size), x = parseFloat(attr(tag, "x")) || 0;
    const anchor = attr(tag, "text-anchor");
    return [anchor === "middle" ? x - w / 2 : anchor === "end" ? x - w : x, (parseFloat(attr(tag, "y")) || 0) - size * 0.85, w, size];
  });
}
const root = (sel) => String(sel).split(/[.[]/)[0];

export function check(spec, explanation = null) {
  const out = [];
  if (!spec || typeof spec !== "object") return [issue("error", "", "spec", "spec 必须是对象")];
  const comps = Array.isArray(spec.components) ? spec.components : null;
  if (!comps || !comps.length) return [issue("error", "components", "components", "至少要有一个组件", "从配方开始：recipes.compare / pipeline / treeLookup")];
  if (comps.length > 24) out.push(issue("error", "components", "too_many", `组件 ${comps.length} 个，上限 24`, "一张图只讲一件事，拆成两张"));
  const freeOnly = comps.every((c) => FREE.has(c.type));
  const soft = (level) => (freeOnly && level === "error" ? "warn" : level);

  // 1. structure
  const seen = new Set();
  comps.forEach((c, i) => {
    const p = `components[${i}]`;
    if (!ID.test(c.id || "")) out.push(issue("error", `${p}.id`, "id", `组件 id「${c.id}」不合法`, "字母开头，字母数字 _ -，≤32"));
    else if (seen.has(c.id)) out.push(issue("error", `${p}.id`, "dup_id", `组件 id「${c.id}」重复`));
    seen.add(c.id);
    if (!COMPONENT_TYPES.includes(c.type)) { out.push(issue("error", `${p}.type`, "type", `未知组件「${c.type}」`, `可用：${COMPONENT_TYPES.join("、")}`)); return; }
    const f = FIELDS[c.type];
    for (const k of f.required) if (c[k] === undefined) out.push(issue("error", `${p}.${k}`, "required", `${c.type} 缺少 ${k}`, f.note));
    for (const k of Object.keys(c)) if (!["id", "type", "weight", ...f.required, ...f.optional].includes(k)) out.push(issue("warn", `${p}.${k}`, "unknown_field", `${c.type} 不认识字段 ${k}`, `可用字段：${[...f.required, ...f.optional].join("、")}`));
    if (c.at && !(Array.isArray(c.at) && (c.at.length === 2 || c.at.length === 4) && c.at.every((n) => typeof n === "number"))) out.push(issue("error", `${p}.at`, "at", "at 必须是 [x,y] 或 [x,y,w,h]", "或者省略 at，用 layout 自动排版"));
    if (c.role && !ROLES.has(c.role)) out.push(issue("error", `${p}.role`, "role", `角色色「${c.role}」不存在`, "用图例变量：q k v o hi x mut fg teal"));
    if (c.type === "pictogram" && !PICTOGRAMS[c.name]) out.push(issue("error", `${p}.name`, "pictogram", `没有图标「${c.name}」`, `可用：${Object.keys(PICTOGRAMS).join("、")}；没有合适的就自己画 svg 组件`));
  });
  const params = spec.params || [];
  if (params.length > 2) out.push(issue("warn", "params", "params", `参数 ${params.length} 个，建议 ≤ 2`, "读者只动一两个旋钮"));
  params.forEach((p, i) => {
    if (!ID.test(p.id || "")) out.push(issue("error", `params[${i}].id`, "param_id", "参数 id 不合法"));
    if (p.kind === "choice") { if (!Array.isArray(p.options) || p.options.length < 2 || p.options.length > 6) out.push(issue("error", `params[${i}].options`, "param_choice", "选择参数需要 2–6 个选项")); return; }
    if (p.kind !== "bool" && (typeof p.min !== "number" || typeof p.max !== "number" || p.min > p.max)) out.push(issue("error", `params[${i}]`, "param_range", "数值参数需要 min ≤ max"));
  });
  const steps = Array.isArray(spec.steps) ? spec.steps : [];
  if (!steps.length) out.push(issue(soft("error"), "steps", "steps", "至少一步", "自由素材也要一步，用来放字幕"));
  if (steps.length > 12) out.push(issue("error", "steps", "too_many_steps", `步数 ${steps.length}，上限 12`, "拆成两张图"));
  else if (steps.length > 8) out.push(issue("warn", "steps", "many_steps", `步数 ${steps.length}，超过 8 步`, "一张图只讲一件事；考虑拆分"));
  steps.forEach((s, k) => { for (const key of Object.keys(s)) if (!STEP_KEYS.has(key)) out.push(issue("warn", `steps[${k}].${key}`, "step_field", `步骤不认识字段 ${key}`, [...STEP_KEYS].join("、"))); });

  // render at defaults and at parameter extremes: every reference must resolve
  const settings = [{}];
  for (const p of params) if (p.kind !== "bool") { settings.push({ [p.id]: p.min }); settings.push({ [p.id]: p.max }); }
  let base = null;
  for (const params_ of settings) {
    let frames;
    try {
      frames = steps.map((_, k) => render(spec, { step: k, params: params_ }));
      if (!steps.length) frames = [render(spec, { params: params_ })];
    } catch (err) {
      out.push(issue("error", "spec", "render", `渲染失败：${err.message}`, "检查 {表达式} 与字段类型"));
      continue;
    }
    if (!base) base = frames;
    const label = Object.keys(params_).length ? `（参数 ${JSON.stringify(params_)}）` : "";
    frames.forEach((f, k) => f.warnings.forEach((w) => out.push(issue("error", `steps[${k}]`, "render_warning", `${w}${label}`, "用 ids 命令看可用的元素 id"))));
    // references
    const ids = frames[0] ? frames[0].ids : [];
    const scope = scopeFor(spec, params_);
    steps.forEach((s, k) => {
      for (const key of ["show", "hi", "o", "x", "dim", "grow", "path"]) for (const [j, sel] of (s[key] || []).entries()) {
        if (sel === "…" || sel === "...") continue;
        let one;
        try { one = String(sel).replace(/\{([^{}]+)\}/g, (_, e) => String(evaluate(e, scope))); } catch (err) { out.push(issue("error", `steps[${k}].${key}[${j}]`, "expr", err.message)); continue; }
        const range = one.match(/^(.*)\[(\d+)\.\.(\d+)\](.*)$/);
        const probe = range ? `${range[1]}[${range[2]}]${range[4]}` : one.replace(/\.\*$/, "");
        if (!ids.some((id) => id === probe || id.startsWith(probe + ".") || id.startsWith(probe + "["))) {
          const near = ids.filter((id) => id.startsWith(root(probe))).slice(0, 6);
          out.push(issue("error", `steps[${k}].${key}[${j}]`, "missing_id", `「${one}」不存在${label}`, near.length ? `可用：${near.join("、")}…` : "用 ids 命令列出元素"));
        }
      }
    });
  }

  // interaction references: in-figure questions and hover tips
  const allIds = base && base[0] ? base[0].ids : [];
  const exists = (sel) => allIds.some((id) => id === sel || id.startsWith(sel + ".") || id.startsWith(sel + "["));
  steps.forEach((s, k) => {
    if (!s.ask) return;
    if (!s.ask.q) out.push(issue("error", `steps[${k}].ask.q`, "ask_q", "图中提问缺少问题"));
    if (!Array.isArray(s.ask.answer) || !s.ask.answer.length) out.push(issue("error", `steps[${k}].ask.answer`, "ask_answer", "图中提问要给出答案元素 id", "学习者点中这些元素即为答对"));
    else s.ask.answer.forEach((a, j) => { if (!exists(a)) out.push(issue("error", `steps[${k}].ask.answer[${j}]`, "missing_id", `答案「${a}」不存在`, "用 ids 命令列出元素")); });
    if (!s.ask.explain) out.push(issue("warn", `steps[${k}].ask.explain`, "ask_explain", "图中提问没有解释", "答对 / 看答案后显示一句为什么"));
  });
  // narration: cues must name a word that is actually spoken, and things that exist
  steps.forEach((s, k) => {
    const spoken = String(s.narrate || s.say || s.caption || "");
    if ([...spoken].length > 140) out.push(issue("warn", `steps[${k}].narrate`, "long_narration", `这一步要读 ${[...spoken].length} 字`, "一步一两句；细节放进讲解"));
    (s.cues || []).forEach((c, j) => {
      if (!c.word || !spoken.includes(c.word)) out.push(issue("error", `steps[${k}].cues[${j}].word`, "cue_word", `提示词「${c.word || ""}」不在这一步的配音里`, "cue 在读到这个词时触发，必须是配音原文里的词"));
      for (const key of ["show", "hi", "o", "x"]) for (const [m, sel] of (c[key] || []).entries()) if (!exists(String(sel).replace(/\{[^}]*\}/g, "0"))) out.push(issue("error", `steps[${k}].cues[${j}].${key}[${m}]`, "missing_id", `「${sel}」不存在`, "用 ids 命令列出元素"));
    });
  });
  for (const id of Object.keys(spec.tips || {})) if (!exists(id)) out.push(issue("warn", `tips.${id}`, "tip_missing", `提示指向的「${id}」不存在`));

  // 2. safety
  for (const [path, text] of strings(spec, "", [])) {
    if (path.endsWith(".markup")) continue;
    if (FORBIDDEN_TEXT.test(text)) out.push(issue("error", path.slice(1), "unsafe_text", "文字里不能有脚本或事件属性"));
  }
  comps.forEach((c, i) => {
    if (c.type === "svg") {
      const clean = sanitizeSvg(c.markup || "");
      if (clean.replace(/\s+/g, "") !== String(c.markup || "").replace(/\s+/g, "")) out.push(issue("warn", `components[${i}].markup`, "sanitized", "SVG 里有脚本 / 事件 / 外部链接，显示时会被去掉", "动画用 <animate>/<animateTransform>/<animateMotion>；图片先存为资产再用 asset:"));
      if (String(c.markup || "").length > 200000) out.push(issue("error", `components[${i}].markup`, "too_big", "SVG 超过 200 KB", "简化路径或改用 image"));
    }
    if (c.type === "svg") {
      const words = drawnTexts(String(c.markup || ""));
      const view = (String(c.markup || "").match(/viewBox\s*=\s*"([^"]+)"/i) || [])[1];
      const [vx, vy, vw, vh] = view ? view.trim().split(/[\s,]+/).map(Number) : [];
      if (vw && words.some(([x, y, w, h]) => x < vx - 2 || y < vy - 2 || x + w > vx + vw + 2 || y + h > vy + vh + 2)) out.push(issue("warn", `components[${i}].markup`, "svg_text_out", "SVG 里有文字超出 viewBox", "移进画面或缩短"));
      if (words.some((a, m) => words.slice(m + 1).some((b) => overlap(a, b) > 0.25))) out.push(issue("warn", `components[${i}].markup`, "svg_text_overlap", "SVG 里有文字互相重叠", "核对每段文字的 x、y 和宽度"));
    }
    if (c.type === "image") {
      if (c.src !== undefined && !String(c.src).startsWith("asset:")) out.push(issue("error", `components[${i}].src`, "image_src", "图片只能引用资产 asset:<id>", "先用 asset.put 上传生成的图片"));
      if (c.src === undefined && !c.prompt) out.push(issue("error", `components[${i}]`, "image_empty", "图片需要 src 或 prompt", "已有图片给 src；要生成就写 prompt（和 style）"));
      if (c.src === undefined && c.prompt) out.push(issue("warn", `components[${i}].prompt`, "needs_generation", "这张图还没生成", "本地 Agent 用自己的图像工具生成后 asset.put，再填 src；或由 Mantle 的图像模型生成（needs 命令列出所有待生成的图）"));
      for (const [name, r] of Object.entries(c.hotspots || {})) if (!Array.isArray(r) || r.length !== 4 || r.some((v) => typeof v !== "number")) out.push(issue("error", `components[${i}].hotspots.${name}`, "hotspot", "热点是 [x, y, w, h]（像素配 image_size，或 0–1 比例）"));
    }
  });

  // 3. layout (warnings; free-form material never blocks on these)
  if (base && base.length) {
    const last = render(spec, { step: steps.length - 1 });
    const els = last.elements.map((e) => ({ ...e, box: last.boxes[e.id] }));
    for (const e of els) {
      const [x, y, w, h] = e.box;
      if (x < -1 || y < -1 || x + w > W + 1 || y + h > H + 1) out.push(issue("warn", e.id, "out_of_frame", `「${e.id}」超出 640×360 画面`, "缩小、换行或调整布局"));
    }
    for (const e of els) if (e.kind === "shape" && e.text && e.box[2] < 400 && !/^(bars|numberline|bitmap|image|pictogram|svg)$/.test((comps.find((c) => c.id === root(e.id)) || {}).type) && textWidth(e.text, 9) > e.box[2] - 2) out.push(issue("warn", e.id, "text_too_long", `「${e.id}」里的文字比框长`, "缩短文字，或把框加宽"));
    const texts = els.filter((e) => e.kind === "text" || (e.text && e.kind === "shape"));
    for (let i = 0; i < texts.length; i++) for (let j = i + 1; j < texts.length; j++) {
      const a = texts[i], b = texts[j];
      if (root(a.id) === root(b.id) && a.kind !== b.kind) continue; // text inside its own component
      if (overlap(a.box, b.box) > 0.3) out.push(issue("warn", `${a.id} × ${b.id}`, "overlap", `「${a.id}」与「${b.id}」重叠`, "给 layout 加 gap，或把其中一个移开"));
    }
  }
  steps.forEach((s, k) => {
    const say = s.say || s.caption || "";
    if ([...say].length > 60) out.push(issue("warn", `steps[${k}].say`, "long_caption", `字幕 ${[...say].length} 字，建议 ≤ 60`, "细节放到讲解里"));
  });

  // 4. teaching
  comps.forEach((c, i) => {
    if (c.type === "label" && !c.caption && [...shown(c.text)].length > 16) out.push(issue("warn", `components[${i}].text`, "board_prose", "板上文字超过 16 字", "板上只放名字、数字、一行状态；结论写进讲解的「一句话记住」"));
  });
  const emoji = strings(spec, "", []).flatMap(([, t]) => t.match(EMOJI) || []);
  if (emoji.length > 2) out.push(issue("warn", "", "emoji", `表情符号 ${emoji.length} 个，上限 2`, "人群和数量用计数、条形或图标画出来"));
  if (new Set(emoji).size < emoji.length) out.push(issue("warn", "", "emoji_repeat", "表情符号重复使用", "重复的东西画出来，不要复制图标"));
  const picto = {};
  comps.filter((c) => c.type === "pictogram").forEach((c) => { picto[c.name] = (picto[c.name] || 0) + 1; });
  for (const [n, k] of Object.entries(picto)) if (k > 6) out.push(issue("warn", "components", "repeated_icon", `图标「${n}」重复 ${k} 次`, "数量用条形或计数表示"));
  const panels = spec.layout && ["row", "beside", "grid"].includes(spec.layout.type) ? (spec.layout.items || []).length : 1;
  if (panels > 2) out.push(issue("warn", "layout", "panels", `并排 ${panels} 个面板`, "一张图最多两个面板对比"));
  steps.forEach((s, k) => {
    const fresh = new Set((s.show || []).map(root));
    if (fresh.size > 1 && k > 0) out.push(issue("warn", `steps[${k}].show`, "many_new", `这一步同时出现 ${fresh.size} 组新东西`, "每一步只引入一个新东西"));
    const his = new Set((s.hi || []).map(root));
    if (his.size > 1) out.push(issue("warn", `steps[${k}].hi`, "many_focus", "同时有多组焦点", "每一步只有一个焦点"));
  });
  if (steps.length && steps[steps.length - 1].dim && steps[steps.length - 1].dim.length) out.push(issue("warn", `steps[${steps.length - 1}].dim`, "final_dim", "末帧有淡化的元素", "末帧要单独能讲清全部内容（打印与减少动态效果只看末帧）"));

  // 5. explanation consistency (m31a §3.4)
  if (explanation) {
    for (const key of ["what", "legend", "steps", "myths", "remember", "quiz"]) if (!explanation[key] || (Array.isArray(explanation[key]) && !explanation[key].length)) out.push(issue("error", `explanation.${key}`, "explanation", `讲解缺少「${key}」`, "六部分 + 自测：讲什么、图例、逐步讲解、常见误区、一句话记住、自测题"));
    if (Array.isArray(explanation.steps) && explanation.steps.length !== steps.length) out.push(issue("error", "explanation.steps", "steps_mismatch", `讲解 ${explanation.steps.length} 步，图 ${steps.length} 步`, "一一对应"));
    if (Array.isArray(explanation.myths) && explanation.myths.length !== 2) out.push(issue("warn", "explanation.myths", "myths", "常见误区建议 2 条"));
    const ids = base && base[0] ? base[0].ids : [];
    for (const [path, text] of strings(explanation, "explanation", [])) for (const m of text.matchAll(/\[\[([^|\]]+)\|[^\]]+\]\]/g)) {
      if (!ids.some((id) => id === m[1] || id.startsWith(m[1] + ".") || id.startsWith(m[1] + "["))) out.push(issue("warn", path, "explain_ref", `讲解引用的「${m[1]}」不在图里`));
    }
  }
  return out.map((i) => ({ ...i, level: soft(i.level) === "warn" && FREE_SAFE.has(i.code) ? "error" : soft(i.level) }));
}
// Safety and structure problems stay errors even for free-form material.
const FREE_SAFE = new Set(["unsafe_text", "image_src", "image_empty", "too_big", "id", "dup_id", "type", "required", "explanation", "steps_mismatch"]);

// Storyboard: the structure step before any drawing (0012 §8a "先想后画").
// {idea, story?, character?, recipe? | layout?, steps: [{say, show: ["名字"]}]}
export function checkStoryboard(board) {
  const out = [];
  if (!board || typeof board !== "object") return [issue("error", "", "storyboard", "分镜必须是对象")];
  const idea = String(board.idea || "");
  if (!idea) out.push(issue("error", "idea", "idea", "缺少「这张图说什么」", "一句话，≤ 40 字"));
  else if ([...idea].length > 40) out.push(issue("warn", "idea", "idea_long", "「这张图说什么」超过 40 字", "一张图只讲一件事"));
  if (!board.story && !board.character) out.push(issue("warn", "story", "story", "没有日常故事或角色", "先想：日常里像什么？谁是主角？抽象方框是退路"));
  if (!board.recipe && !board.layout) out.push(issue("warn", "recipe", "recipe", "没选配方或版式", "compare（并排对比）/ pipeline（流程逐步）/ treeLookup（树里查找），或自由素材"));
  const steps = Array.isArray(board.steps) ? board.steps : [];
  if (steps.length < 2 || steps.length > 8) out.push(issue("error", "steps", "steps", `分镜 ${steps.length} 步，需要 2–8 步`, "少于 2 步不需要动画；多于 8 步拆成两张"));
  steps.forEach((s, k) => {
    if (!s.say) out.push(issue("error", `steps[${k}].say`, "say", "每一步都要一句字幕"));
    else if ([...s.say].length > 60) out.push(issue("warn", `steps[${k}].say`, "long_caption", "字幕超过 60 字"));
    if ((s.show || []).length > 1 && k > 0) out.push(issue("warn", `steps[${k}].show`, "many_new", "这一步出现不止一个新东西", "每一步只引入一个新东西"));
  });
  return out;
}

export function summarize(issues) {
  const errors = issues.filter((i) => i.level === "error").length;
  return { ok: errors === 0, errors, warnings: issues.length - errors };
}
