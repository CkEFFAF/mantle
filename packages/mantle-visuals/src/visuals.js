// @mantle/visuals — Mantle's own chalkboarding renderer (docs/specs/0012).
//
// One pure function renders any moment of a visual from scratch:
//   render(spec, {t, step, params, skin, chalk, reduced}) -> {svg, ids, boxes, warnings, steps, duration}
// Replay, reduced motion, print, contact sheets and video export all call it; nothing accumulates.
// No DOM, no network, no storage. Works in browsers, Node and sandboxed JS runtimes.

export const VERSION = "1";
export const W = 640;
export const H = 360;
export const STEP_S = 3.2;
export const DRAW_S = 0.9;
export const FADE_S = 0.6;
export const ROLES = ["q", "k", "v", "o", "hi", "x", "mut", "fg", "surface", "line", "teal", "note"];

// ---------------------------------------------------------------- small helpers
const clamp = (v, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, v));
const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
const r1 = (v) => Math.round(v * 10) / 10;
function hash(str) {
  let h = 2166136261;
  for (let i = 0; i < str.length; i++) h = Math.imul(h ^ str.charCodeAt(i), 16777619);
  return (h >>> 0) / 4294967295;
}
function textWidth(text, size) {
  let w = 0;
  for (const ch of String(text)) w += /[⺀-￿]/.test(ch) ? size : size * 0.56;
  return w;
}

// ---------------------------------------------------------------- safe expressions
// {…} inside strings and ids: numbers, params, + - * / %, comparisons, ?:, and component functions.
export function evaluate(src, scope) {
  const toks = String(src).match(/\s*(\d+(?:\.\d+)?|[A-Za-z_][A-Za-z0-9_]*|>=|<=|==|!=|&&|\|\||[-+*/%()<>?:,!])/g);
  if (!toks || toks.join("").replace(/\s+/g, "") !== String(src).replace(/\s+/g, "")) throw new Error(`bad expression: ${src}`);
  const t = toks.map((x) => x.trim());
  let i = 0;
  const peek = () => t[i];
  const take = (v) => { if (v !== undefined && t[i] !== v) throw new Error(`expected ${v} in ${src}`); return t[i++]; };
  function primary() {
    const tok = take();
    if (tok === "(") { const v = ternary(); take(")"); return v; }
    if (tok === "-") return -primary();
    if (tok === "!") return primary() ? 0 : 1;
    if (/^\d/.test(tok)) return parseFloat(tok);
    if (/^[A-Za-z_]/.test(tok)) {
      if (peek() === "(") {
        take("(");
        const args = [];
        if (peek() !== ")") { args.push(ternary()); while (peek() === ",") { take(","); args.push(ternary()); } }
        take(")");
        const fn = scope.fns && scope.fns[tok];
        if (typeof fn !== "function") throw new Error(`unknown function ${tok}`);
        return fn(...args);
      }
      if (!(tok in scope.vars)) throw new Error(`unknown name ${tok}`);
      const v = scope.vars[tok];
      return typeof v === "boolean" ? (v ? 1 : 0) : v;
    }
    throw new Error(`unexpected ${tok} in ${src}`);
  }
  function mul() { let v = primary(); while (["*", "/", "%"].includes(peek())) { const o = take(); const r = primary(); v = o === "*" ? v * r : o === "/" ? v / r : v % r; } return v; }
  function add() { let v = mul(); while (["+", "-"].includes(peek())) { const o = take(); const r = mul(); v = o === "+" ? v + r : v - r; } return v; }
  function cmp() { let v = add(); while ([">", "<", ">=", "<=", "==", "!="].includes(peek())) { const o = take(); const r = add(); v = { ">": v > r, "<": v < r, ">=": v >= r, "<=": v <= r, "==": v === r, "!=": v !== r }[o] ? 1 : 0; } return v; }
  function and() { let v = cmp(); while (peek() === "&&") { take(); const r = cmp(); v = v && r ? 1 : 0; } return v; }
  function or() { let v = and(); while (peek() === "||") { take(); const r = and(); v = v || r ? 1 : 0; } return v; }
  function ternary() { const c = or(); if (peek() === "?") { take("?"); const a = ternary(); take(":"); const b = ternary(); return c ? a : b; } return c; }
  const out = ternary();
  if (i !== t.length) throw new Error(`trailing input in ${src}`);
  return out;
}

function interpolate(text, scope) {
  return String(text).replace(/\{([^{}]+)\}/g, (_, e) => {
    const v = evaluate(e, scope);
    return Number.isInteger(v) ? String(v) : String(Math.round(v * 100) / 100);
  });
}

// ---------------------------------------------------------------- skins
const SKINS = {
  paper: {
    bg: "#fbfaf6", fg: "#24272b", surface: "#ffffff", line: "#9aa0a6", mut: "#b6bac0",
    q: "#3b6fd8", k: "#d0882f", v: "#3c9a63", o: "#1f8f5f", hi: "#e3a21a", x: "#d1453b", teal: "#1f9e9a", note: "#c2417a",
    font: "ui-sans-serif, system-ui, -apple-system, 'PingFang SC', 'Noto Sans CJK SC', sans-serif", stroke: 1.6,
  },
  // Mantle 黑板 (owner's reference, 2026-12-20): deep navy board with a faint grid, chalk-white
  // strokes, yellow focus circles, teal results, pink side notes; kaiti handwriting + chalk serif.
  chalk: {
    bg: "#1b2646", fg: "#eef1f6", surface: "rgba(238,241,246,.03)", line: "rgba(238,241,246,.86)", mut: "rgba(238,241,246,.5)",
    q: "#9cc4ff", k: "#f4a65c", v: "#c7b4f3", o: "#5ed3b6", hi: "#f2c14e", x: "#ff7a7a", teal: "#5ed3b6", note: "#ee7fb0",
    heat: "#c7a653", cell: "#3a4052",
    font: "'LXGW WenKai', '霞鹜文楷', 'Kaiti SC', 'STKaiti', 'KaiTi', 'Iowan Old Style', Georgia, serif", stroke: 2,
  },
  // The studio prototype's figure look (app.css .dsvg): inherits the page's variables so it follows
  // light / dark mode; fallbacks are the prototype's light values.
  studio: {
    bg: "transparent", fg: "var(--dtx, #26304A)", surface: "var(--dnode, #FFFFFF)", line: "var(--dln, #C8D0E6)", mut: "var(--dmut, #6B7590)",
    q: "var(--accent, #3B57C4)", k: "var(--warn, #B45309)", v: "var(--violet, #6A3FA6)", o: "var(--ok, #1E7F4F)", hi: "var(--amber, #7A4E00)",
    x: "var(--rose, #B42318)", teal: "light-dark(#11695A, #6CC9B4)", note: "var(--rose, #B42318)", heat: "var(--amber, #7A4E00)", cell: "var(--dnode, #FFFFFF)",
    font: "ui-monospace, SFMono-Regular, Menlo, 'Noto Sans SC', monospace", stroke: 1.2,
  },
  whiteboard: {
    bg: "#fbfcfb", fg: "#22304a", surface: "rgba(34,48,74,.03)", line: "#2b3a55", mut: "#8a93a6",
    q: "#2f6fd6", k: "#e8833a", v: "#7a4fc2", o: "#2e9b5f", hi: "#f08c1a", x: "#d9363e", teal: "#1f9e9a", note: "#b14fc5",
    heat: "#f08c1a", cell: "#eef1f5", font: "'LXGW WenKai', 'Kalam', 'Comic Neue', 'Kaiti SC', 'KaiTi', cursive", stroke: 2.4,
  },
  notebook: {
    bg: "#fbf7ec", fg: "#2d3142", surface: "rgba(45,49,66,.02)", line: "#3b4053", mut: "#8b8778",
    q: "#3557a8", k: "#c7792b", v: "#6d4c9b", o: "#2f7d4f", hi: "#f2b705", x: "#c0392b", teal: "#2a8c86", note: "#c2417a",
    heat: "#f2b705", cell: "#efe9d8", font: "'LXGW WenKai', '霞鹜文楷', 'Kaiti SC', 'STKaiti', 'KaiTi', cursive", stroke: 1.8,
  },
  ink: {
    bg: "#f3efe4", fg: "#1d1d1b", surface: "rgba(29,29,27,.02)", line: "#2a2a27", mut: "#8f897a",
    q: "#2f4d7a", k: "#a0662e", v: "#6a4f7c", o: "#3f6f5a", hi: "#b5452f", x: "#8c2f39", teal: "#3f6f5a", note: "#b5452f",
    heat: "#2a2a27", cell: "#e8e2d2", font: "'LXGW WenKai', 'Kaiti SC', 'STKaiti', 'KaiTi', 'Songti SC', serif", stroke: 2.2,
  },
  blueprint: {
    bg: "#123a6b", fg: "#eaf3ff", surface: "rgba(234,243,255,.05)", line: "rgba(234,243,255,.88)", mut: "rgba(234,243,255,.55)",
    q: "#9cc4ff", k: "#ffb86b", v: "#cdb6ff", o: "#7be0c3", hi: "#ffd166", x: "#ff8c8c", teal: "#7be0c3", note: "#ff9ecb",
    heat: "#ffd166", cell: "rgba(234,243,255,.08)", font: "'IBM Plex Mono', 'JetBrains Mono', ui-monospace, 'Sarasa Mono SC', monospace", stroke: 1.6,
  },
};
let SCOPE = "s0"; // set per render: styles and filter ids are scoped so many figures can share a page
const fid = (name) => `${name}-${SCOPE}`;
// Feature switches of each built-in style. Any spec can define its own (spec.theme), based on one of these.
const STYLE = {
  paper: { hand: false, grain: 0, marks: "color", bg: "plain", slots: false, ghost: false, grid: false },
  studio: { hand: false, grain: 0, marks: "color", bg: "none", slots: false, ghost: false, grid: false, badge: true, captions: false },
  chalk: { hand: true, grain: 1, marks: "teacher", bg: "board", slots: true, ghost: true, grid: true },
  whiteboard: { hand: true, grain: 0, marks: "teacher", bg: "whiteboard", slots: true, ghost: false, grid: true },
  notebook: { hand: true, grain: 0, marks: "teacher", bg: "ruled", slots: true, ghost: false, grid: true },
  ink: { hand: true, grain: 0.45, marks: "teacher", bg: "rice", slots: true, ghost: true, grid: true },
  blueprint: { hand: false, grain: 0, marks: "color", bg: "blueprint", slots: true, ghost: false, grid: true },
};
export const STYLES = Object.keys(STYLE);
export function theme(name, custom = null) {
  const base = STYLE[custom && custom.base ? custom.base : name] ? (custom && custom.base ? custom.base : name) : "paper";
  const t = { name: custom ? "custom" : base, base, badge: false, captions: true, ...STYLE[base], colors: { ...SKINS[base] } };
  if (custom) {
    for (const k of ["hand", "grain", "marks", "bg", "slots", "ghost", "grid"]) if (custom[k] !== undefined) t[k] = custom[k];
    for (const [k, v] of Object.entries(custom.colors || {})) if (/^[#a-z0-9(),.% -]{3,60}$/i.test(String(v))) t.colors[k] = v;
    if (typeof custom.font === "string" && /^[\w '",.\-\u4e00-\u9fff]{1,200}$/.test(custom.font)) t.colors.font = custom.font;
    if (custom.background && typeof custom.background === "object") t.background = custom.background;
  }
  return t;
}

const CHALK = {
  tidy: { scale: 1.2, p: 0.35, tilt: 0.4, jitter: 0.7, over: 2, grain: 1.9 },
  rough: { scale: 2.4, p: 0.65, tilt: 0.9, jitter: 1.5, over: 3, grain: 2.5 },
  shaky: { scale: 3.6, p: 0.9, tilt: 1.4, jitter: 2.4, over: 4.5, grain: 3 },
};

function styleBlock(th, chalk) {
  const s = th.colors;
  return rawStyle(th, chalk, s).replace(/\.mv(?=[\s.{\[,:>])/g, `.mv.${SCOPE}`);
}
function rawStyle(th, chalk, s) {
  const vars = [...ROLES, "heat", "cell"].map((r) => `--${r}:${s[r] || (r === "heat" ? s.hi : r === "cell" ? s.surface : s.fg)}`).join(";");
  return `<style>.mv{${vars};font-family:${s.font}}` +
    `.mv text{fill:var(--fg);font-size:14px;dominant-baseline:middle}` +
    `.mv .s{fill:var(--surface);stroke:var(--line);stroke-width:${s.stroke}}` +
    `.mv .ln{fill:none;stroke:var(--line);stroke-width:${s.stroke};stroke-linecap:round;stroke-linejoin:round}` +
    `.mv .r-hi{stroke:var(--hi)!important;stroke-width:${s.stroke + 1.2}}` +
    `.mv .r-o{stroke:var(--o)!important}.mv .r-x{stroke:var(--x)!important}` +
    `.mv text.r-hi{fill:var(--hi);stroke:none!important;font-weight:600}.mv text.r-o{fill:var(--o);stroke:none!important}.mv text.r-x{fill:var(--x);stroke:none!important}` +
    `.mv .flow{fill:none;stroke:var(--hi);stroke-width:${s.stroke + 1.4};stroke-dasharray:8 10;stroke-linecap:round}` +
    `.mv .probe{fill:var(--hi)}.mv .cap{font-size:15px}` +
    `.mv .selbox{fill:none;stroke:var(--q);stroke-width:2;stroke-dasharray:5 4;pointer-events:none}` +
    `.mv.pick [data-id]{cursor:pointer}.mv.pick [data-id]:hover>*{opacity:.85}` +
    `.mv.teacher .s.r-hi,.mv.teacher .s.r-o,.mv.teacher .s.r-x{stroke:var(--line)!important;stroke-width:${s.stroke}}` +
    `.mv .mark{fill:none;stroke-linecap:round;stroke-linejoin:round;stroke-width:2.6}.mv .ghost{fill:none;stroke:var(--fg);opacity:.28;stroke-width:1.2}` +
    `.mv .ledge text{fill:var(--mut);font-size:10px}.mv .serif{font-family:'Iowan Old Style',Georgia,'Times New Roman',serif}` +
    `.mv.slots .title{fill:var(--hi);font-size:26px}.mv.slots .foot{fill:var(--hi);font-size:14px}.mv.slots .formula{font-size:22px}` +
    `.mv.theme-studio .s.r-hi{fill:var(--hi);fill-opacity:.16;stroke-width:2}.mv.theme-studio text.r-o{font-weight:700}.mv.theme-studio text.r-hi{fill:var(--fg)}` +
    `.mv.theme-studio .probe{stroke:#fff;stroke-width:2;filter:drop-shadow(0 0 4px var(--hi))}.mv.theme-studio .flow{stroke-width:2.4;stroke-dasharray:7 5}` +
    `.mv.theme-studio .chainl{stroke:var(--teal);stroke-width:1.6}.mv.theme-studio .badge circle{fill:var(--hi)}.mv.theme-studio .badge text{fill:#fff;font-size:12px;font-weight:700;font-family:system-ui,sans-serif}` +
    `.mv.theme-ink .title{fill:var(--fg)}.mv.theme-notebook .title{fill:var(--q)}.mv.theme-whiteboard .title{fill:var(--fg)}</style>` +
    (th.hand || th.grain ? chalkDefs(chalk, th.grain) : "");
}
function chalkDefs(level, amount = 1) {
  const c0 = CHALK[level] || CHALK.tidy;
  const c = { ...c0, grain: 0.6 + (c0.grain - 0.6) * (amount || 0) };
  const U = `filterUnits="userSpaceOnUse" x="0" y="0" width="${W}" height="${H}"`;
  const grain = `<filter id="${fid("grain")}" ${U}><feTurbulence type="fractalNoise" baseFrequency="1.15" numOctaves="1" seed="3" result="n"/><feColorMatrix in="n" type="matrix" values="0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  0 0 0 -${c.grain} 1.75" result="m"/><feComposite in="SourceGraphic" in2="m" operator="in"/></filter>`;
  const smudge = `<filter id="${fid("smudge")}" ${U}><feGaussianBlur stdDeviation="1.6"/></filter>`;
  const slate = `<filter id="${fid("slate")}" ${U}><feTurbulence type="fractalNoise" baseFrequency="0.011 0.018" numOctaves="3" seed="11"/><feColorMatrix type="matrix" values="0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  0 0 0 .085 -.012"/></filter>`;
  return `<defs>${grain}${smudge}${slate}${[1, 2, 3].map((n) => `<filter id="${fid("slip" + n)}" filterUnits="userSpaceOnUse" x="0" y="0" width="${W}" height="${H}"><feTurbulence type="fractalNoise" baseFrequency="${0.02 * n}" numOctaves="2" seed="${n * 7}"/><feDisplacementMap in="SourceGraphic" scale="${r1(c.scale * n * 0.7)}"/></filter>`).join("")}</defs>`;
}
function chalkAttr(id, length, skin, level) {
  if (skin !== "hand") return "";
  const c = CHALK[level] || CHALK.tidy;
  const h = hash(id);
  const p = clamp(c.p * (0.4 + Math.min(length, 400) / 400));
  const filt = h < p ? ` filter="url(#${fid("slip" + (1 + Math.floor(hash(id + "f") * 3)))})"` : "";
  return filt;
}

// ---------------------------------------------------------------- pictograms (5–10 round-capped strokes each)
export const PICTOGRAMS = {
  person: "M50 18a10 10 0 1 0 0.1 0M50 30v34M50 40l-16 14M50 40l16 14M50 64l-12 26M50 64l12 26",
  runner: "M56 16a9 9 0 1 0 0.1 0M54 28l-8 30M50 38l16 6M50 38l-14 10M46 58l14 12 -4 18M46 58l-16 22",
  cat: "M30 40l6-16 10 12h12l10-12 6 16M30 40q0 30 26 30t26-30M42 50h2M60 50h2M50 58l3 3 3-3M80 66q14 2 12 18",
  dog: "M28 44l-8-14 16 4M72 44l8-14-16 4M28 44q0 34 22 34t22-34q-4-10-22-10t-22 10M42 52h2M58 52h2M46 62q4 6 8 0",
  server: "M28 18h44v20h-44zM28 42h44v20h-44zM28 66h44v20h-44zM36 28h4M36 52h4M36 76h4",
  database: "M28 24q22-12 44 0v52q-22 12-44 0zM28 24q22 12 44 0M28 50q22 12 44 0",
  file: "M32 14h26l14 14v58h-40zM58 14v14h14M40 46h24M40 58h24M40 70h16",
  lock: "M32 46h36v36h-36zM40 46v-12q10-16 20 0v12M50 60v10",
  key: "M30 50a10 10 0 1 0 0.1 0M40 50h36M66 50v10M74 50v8",
  cloud: "M30 70q-14 0-14-12t14-12q2-16 20-14 12-12 24 2 16 0 16 14t-14 12z",
  desk: "M18 50h64M24 50v30M76 50v30M30 50v-18h18v18",
  router: "M24 54h52v20h-52zM34 54l-8-18M66 54l8-18M34 64h4M44 64h4",
  phone: "M36 14h28v72h-28zM46 78h8M40 22h20",
  book: "M50 26q-14-8-30-4v56q16-4 30 4 14-8 30-4v-56q-16-4-30 4zM50 26v56",
  gpu: "M20 34h60v32h-60zM28 42h20v16h-20zM56 42h16v16h-16zM20 70v8M80 70v8M30 34v-6M70 34v-6",
};

// ---------------------------------------------------------------- free-form material (agent-made SVG / images)
// Agents (Codex, Claude Code, image models) may hand-write animated SVG or generate pictures.
// They are not restricted in what they draw; we only make the markup safe to display:
// no scripts, no foreignObject, no event handlers, no external references (only #fragment
// links and host-resolved asset: URLs).
export function sanitizeSvg(markup) {
  let s = String(markup);
  s = s.replace(/<\?xml[^>]*>|<!DOCTYPE[^>]*>|<!--[\s\S]*?-->/gi, "");
  s = s.replace(/<\s*(script|foreignObject|iframe|object|embed|audio|video|style)\b[\s\S]*?<\s*\/\s*\1\s*>/gi, "");
  s = s.replace(/<\s*(script|foreignObject|iframe|object|embed|audio|video)\b[^>]*\/?>/gi, "");
  s = s.replace(/\son[a-z]+\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)/gi, "");
  s = s.replace(/\s(xlink:href|href)\s*=\s*("([^"]*)"|'([^']*)')/gi, (m, attr, q, a, b) => {
    const v = (a ?? b ?? "").trim();
    return v.startsWith("#") || v.startsWith("asset:") ? ` ${attr}="${v}"` : "";
  });
  s = s.replace(/url\(\s*['"]?\s*(?!#)[^)]*\)/gi, "none");
  s = s.replace(/javascript:/gi, "");
  return s;
}

// ---------------------------------------------------------------- element model
// Every component yields elements {id, kind, box, center, len, draw(st)} where st = {vis, draw, role, dim, grow}.
function el(id, kind, box, draw, extra = {}) {
  return { id, kind, box, center: [box[0] + box[2] / 2, box[1] + box[3] / 2], len: extra.len || 2 * (box[2] + box[3]), draw, ...extra };
}
function roleClass(st) { return st.role ? ` r-${st.role}` : ""; }
function chalkBox(id, x, y, w, h, level) {
  const c = CHALK[level] || CHALK.tidy;
  const j = (k) => (hash(id + k) - 0.5) * 2 * c.jitter;
  const o = (k) => c.over * (0.4 + hash(id + "o" + k));
  const P = (px, py) => `${r1(px)} ${r1(py)}`;
  return `M${P(x - o(1), y + j(1))} L${P(x + w + o(2), y + j(2))}` +
    ` M${P(x + w + j(3), y - o(3))} L${P(x + w + j(4), y + h + o(4))}` +
    ` M${P(x + w + o(5), y + h + j(5))} L${P(x - o(6), y + h + j(6))}` +
    ` M${P(x + j(7), y + h + o(7))} L${P(x + j(8), y - o(8))}`;
}
function boxSvg(e, st, text, ctx, opts = {}) {
  const [x, y, w, h] = e.box;
  const rx = opts.rx ?? 6;
  const fillRole = opts.fill ? ` style="fill:var(--${opts.fill});fill-opacity:${opts.fillOpacity ?? 0.18}"` : "";
  if (ctx.skin === "hand" && !opts.round) {
    let s = `<rect x="${r1(x)}" y="${r1(y)}" width="${r1(w)}" height="${r1(h)}" style="fill:${opts.fill ? `var(--${opts.fill})` : "var(--surface)"};fill-opacity:${opts.fill ? opts.fillOpacity ?? 0.18 : 1};stroke:none"/>`;
    s += `<path class="ln s${roleClass(st)}" d="${chalkBox(e.id, x, y, w, h, ctx.chalk)}" style="fill:none"${dash(st, e.len)}${chalkAttr(e.id, e.len, ctx.skin, ctx.chalk)}/>`;
    if (text !== undefined && text !== "") {
      const size = opts.size || Math.min(15, Math.max(9, (w - 6) / Math.max(1, textWidth(text, 1))));
      s += `<text class="${roleClass(st).trim()}" x="${r1(x + w / 2)}" y="${r1(y + h / 2)}" text-anchor="middle" style="font-size:${r1(size)}px">${esc(text)}</text>`;
    }
    return s;
  }
  let s = `<rect class="s${roleClass(st)}" x="${r1(x)}" y="${r1(y)}" width="${r1(w)}" height="${r1(h)}" rx="${rx}"${fillRole}${dash(st, e.len)}${chalkAttr(e.id, e.len, ctx.skin, ctx.chalk)}/>`;
  if (text !== undefined && text !== "") {
    const size = opts.size || Math.min(14, Math.max(9, (w - 6) / Math.max(1, textWidth(text, 1))));
    s += `<text class="${roleClass(st).trim()}" x="${r1(x + w / 2)}" y="${r1(y + h / 2)}" text-anchor="middle" style="font-size:${r1(size)}px">${esc(text)}</text>`;
  }
  return s;
}
function dash(st, len) {
  if (st.draw >= 1) return "";
  return ` pathLength="1" stroke-dasharray="1" stroke-dashoffset="${r1((1 - st.draw) * 100) / 100}"`;
}
function lineSvg(id, pts, st, ctx, cls = "ln", arrow = false) {
  const d = "M" + pts.map((p) => `${r1(p[0])} ${r1(p[1])}`).join(" L");
  let len = 0;
  for (let i = 1; i < pts.length; i++) len += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
  let s = `<path class="${cls}${roleClass(st)}" d="${d}"${dash(st, len)}${chalkAttr(id, len, ctx.skin, ctx.chalk)}/>`;
  if (ctx.skin === "hand" && ctx.ghost && cls.startsWith("ln")) s += `<path class="ghost" d="${d}" transform="translate(0.8 0.6)"${dash(st, len)}/>`;
  if (arrow && pts.length > 1 && st.draw > 0.85) {
    const [a, b] = [pts[pts.length - 2], pts[pts.length - 1]];
    const ang = Math.atan2(b[1] - a[1], b[0] - a[0]);
    const p1 = [b[0] - 9 * Math.cos(ang - 0.45), b[1] - 9 * Math.sin(ang - 0.45)];
    const p2 = [b[0] - 9 * Math.cos(ang + 0.45), b[1] - 9 * Math.sin(ang + 0.45)];
    s += `<path class="${cls}${roleClass(st)}" d="M${r1(p1[0])} ${r1(p1[1])} L${r1(b[0])} ${r1(b[1])} L${r1(p2[0])} ${r1(p2[1])}"/>`;
  }
  return { svg: s, len };
}
function ringPath(id, box, role, progress = 1, pad = [12, 10]) {
  const [x, y, w, h] = box;
  const cx = x + w / 2, cy = y + h / 2, rx = w / 2 + pad[0], ry = h / 2 + pad[1];
  const start = Math.PI * (1.05 + (hash(id + "s") - 0.5) * 0.3), turn = Math.PI * 2 * 0.93; // an open loop: the ends do not meet
  const pts = [];
  for (let i = 0; i <= 30; i++) {
    const a = start + (i / 30) * turn;
    const grow = 1 + (i / 30) * 0.07;
    pts.push([cx + rx * grow * Math.cos(a), cy + ry * grow * Math.sin(a) - (i / 30) * 2]);
  }
  const dashA = progress < 1 ? ` pathLength="1" stroke-dasharray="1" stroke-dashoffset="${r1((1 - clamp(progress)) * 100) / 100}"` : "";
  return `<path class="mark" style="stroke:var(--${role})" d="M${pts.map((p) => `${r1(p[0])} ${r1(p[1])}`).join(" L")}"${dashA}/>`;
}

// Teacher's marks on the board: circle the focus, underline a hit, cross out an error.
function teacherMark(id, box, role, progress, level) {
  if (progress <= 0) return "";
  const c = CHALK[level] || CHALK.tidy;
  const [x, y, w, h] = box;
  const d0 = (k) => (hash(id + role + k) - 0.5) * 2 * (c.jitter + 1);
  const dash = progress < 1 ? ` pathLength="1" stroke-dasharray="1" stroke-dashoffset="${r1((1 - progress) * 100) / 100}"` : "";
  if (role === "hi") return ringPath(id, box, "hi", progress, [Math.max(10, w * 0.12), Math.max(9, h * 0.14)]);
  if (role === "o") {
    // results: a teal frame drawn around (like the output matrix in the reference)
    const p = 5;
    return `<path class="mark" style="stroke:var(--o)" d="${chalkBox(id + "o", x - p, y - p, w + 2 * p, h + 2 * p, level)}"${dash}/>`;
  }
  if (role === "x") {
    return `<path class="mark" style="stroke:var(--x)" d="M${r1(x - 3 + d0(1))} ${r1(y - 3)} L${r1(x + w + 3)} ${r1(y + h + 3 + d0(2))} M${r1(x + w + 3 + d0(3))} ${r1(y - 3)} L${r1(x - 3)} ${r1(y + h + 3 + d0(4))}"${dash}/>`;
  }
  return "";
}

function edgePoint(box, toward) {
  const [x, y, w, h] = box;
  const cx = x + w / 2, cy = y + h / 2;
  const dx = toward[0] - cx, dy = toward[1] - cy;
  if (!dx && !dy) return [cx, cy];
  const sx = dx ? (w / 2) / Math.abs(dx) : Infinity, sy = dy ? (h / 2) / Math.abs(dy) : Infinity;
  const k = Math.min(sx, sy);
  return [cx + dx * k, cy + dy * k];
}

// Fit content of a given aspect into a box (like preserveAspectRatio meet): [x, y, w, h, scale].
function fitBox(b, cw, ch) {
  const k = Math.min(b[2] / (cw || 1), b[3] / (ch || 1));
  const w = (cw || 1) * k, h = (ch || 1) * k;
  return [b[0] + (b[2] - w) / 2, b[1] + (b[3] - h) / 2, w, h, k];
}
// A part (inside free-form SVG or on an image): an invisible pick area; on flat styles its role is
// shown as a soft outline (hand-drawn styles get teacher's marks instead).
function partSvg(e, st, ctx, sized) {
  const [x, y, w, h] = e.box;
  const outline = st.role && sized && ctx.skin !== "hand" ? `<rect x="${r1(x - 3)}" y="${r1(y - 3)}" width="${r1(w + 6)}" height="${r1(h + 6)}" rx="6" style="fill:var(--${st.role});fill-opacity:.12;stroke:var(--${st.role});stroke-width:2"/>` : "";
  return `${outline}<rect x="${r1(x)}" y="${r1(y)}" width="${r1(w)}" height="${r1(h)}" fill="transparent"/>`;
}

// ---------------------------------------------------------------- components
const COMPONENTS = {
  label(c, b, scope) {
    const text = interpolate(c.text ?? "", scope);
    const size = c.size || 14;
    const anchor = c.align === "center" ? "middle" : c.align === "right" ? "end" : "start";
    const x = c.align === "center" ? b[0] + b[2] / 2 : c.align === "right" ? b[0] + b[2] : b[0];
    const w = textWidth(text, size);
    const box = [anchor === "middle" ? x - w / 2 : anchor === "end" ? x - w : x, b[1] + b[3] / 2 - size / 2, w, size];
    const color = c.role ? ` style="font-size:${size}px;fill:var(--${c.role})"` : ` style="font-size:${size}px"`;
    return [el(c.id, "text", box, (st) => `<text class="${roleClass(st).trim()}${c.caption ? " cap" : ""}${c.serif ? " serif" : ""}" x="${r1(x)}" y="${r1(b[1] + b[3] / 2)}" text-anchor="${anchor}"${st.role ? ` style="font-size:${size}px"` : color}>${esc(text)}</text>` +
      (c.ring ? ringPath(c.id, box, c.ring === true ? c.role || "note" : c.ring, st.draw) : ""), { len: w, text })];
  },
  box(c, b, scope, ctx) {
    const text = interpolate(c.text ?? "", scope);
    return [el(c.id, "shape", b, (st, e) => boxSvg(e, st, text, ctx, { fill: c.fill }), { text })];
  },
  pictogram(c, b, scope, ctx) {
    const d = PICTOGRAMS[c.name];
    const s = Math.min(b[2], b[3]) / 100;
    const ox = b[0] + (b[2] - 100 * s) / 2, oy = b[1] + (b[3] - 100 * s) / 2;
    const label = c.label ? interpolate(c.label, scope) : "";
    return [el(c.id, "shape", [ox + 8 * s, oy + 8 * s, 84 * s, 84 * s], (st) => `<g transform="translate(${r1(ox)} ${r1(oy)}) scale(${r1(s * 100) / 100})"><path class="ln${roleClass(st)}" d="${d || ""}" style="stroke:var(--fg);stroke-width:${r1(3 / Math.max(s, 0.3))}"${dash(st, 300)}${chalkAttr(c.id, 300, ctx.skin, ctx.chalk)}/></g>` + (label ? `<text x="${r1(b[0] + b[2] / 2)}" y="${r1(b[1] + b[3] - 4)}" text-anchor="middle" style="font-size:14px">${esc(label)}</text>` : ""), { len: 300 })];
  },
  tokens(c, b, scope, ctx) {
    const items = c.items || [];
    const gap = 6, n = items.length || 1;
    const h = Math.min(30, b[3]);
    const widths = items.map((t) => Math.max(28, textWidth(interpolate(t, scope), 13) + 16));
    const total = widths.reduce((a, v) => a + v, 0) + gap * (n - 1);
    const k = total > b[2] ? b[2] / total : 1;
    let x = b[0] + (b[2] - total * k) / 2;
    return items.map((t, i) => {
      const w = widths[i] * k, box = [x, b[1] + (b[3] - h) / 2, w, h];
      x += w + gap * k;
      const text = interpolate(t, scope);
      return el(`${c.id}[${i}]`, "shape", box, (st, e) => boxSvg(e, st, text, ctx, { rx: h / 2, fill: c.role }), { text });
    });
  },
  vector(c, b, scope, ctx) {
    const vals = c.values || [];
    const n = vals.length || 1;
    const size = Math.min(b[3], (b[2] - (n - 1) * 3) / n, 40);
    const x0 = b[0] + (b[2] - (size * n + 3 * (n - 1))) / 2;
    const max = Math.max(1e-9, ...vals.map((v) => Math.abs(Number(v) || 0)));
    return vals.map((v, i) => el(`${c.id}[${i}]`, "shape", [x0 + i * (size + 3), b[1] + (b[3] - size) / 2, size, size], (st, e) => boxSvg(e, st, c.show_values === false ? "" : String(v), ctx, { rx: 3, fill: c.role || "q", fillOpacity: 0.12 + 0.6 * Math.abs(Number(v) || 0) / max * st.grow }), { text: String(v) }));
  },
  matrix(c, b, scope, ctx, heat = false) {
    const vals = c.values || [];
    const rows = vals.length || c.rows || 1, cols = (vals[0] || []).length || c.cols || 1;
    const lw = c.row_labels ? 40 : 0, th = (c.col_labels ? 18 : 0) + (c.title ? 26 : 0), bh = c.note ? 20 : 0;
    const cw = Math.min((b[2] - lw) / cols, ((b[3] - th - bh) / rows) * (c.aspect || 1));
    const ch = cw / (c.aspect || 1);
    const x0 = b[0] + lw + (b[2] - lw - cw * cols) / 2;
    const y0 = c.title ? b[1] + th : b[1] + th + (b[3] - th - bh - ch * rows) / 2; // titled grids line up at the top
    const flat = vals.flat().map((v) => Number(v) || 0);
    const max = c.max || Math.max(1e-9, ...flat.map(Math.abs)); // share `max` across panels to keep one scale
    const board = ctx.skin === "hand" || ctx.gridMatrix;
    const out = [];
    for (let r = 0; r < rows; r++) for (let q = 0; q < cols; q++) {
      const v = vals[r] ? vals[r][q] : "";
      const box = [x0 + q * cw, y0 + r * ch, cw, ch];
      const label = heat || c.show_values === false ? "" : typeof v === "string" ? interpolate(v, scope) : String(v ?? "");
      if (board) {
        out.push(el(`${c.id}.r${r}c${q}`, "shape", box, (st) => {
          const share = Math.abs(Number(v) || 0) / max;
          const inset = Math.min(cw, ch) * 0.16;
          let svg = heat || c.fill ? `<rect x="${r1(box[0] + inset)}" y="${r1(box[1] + inset)}" width="${r1(cw - 2 * inset)}" height="${r1(ch - 2 * inset)}" rx="3" style="fill:var(--cell);opacity:.95"/>` +
            `<rect x="${r1(box[0] + inset)}" y="${r1(box[1] + inset)}" width="${r1(cw - 2 * inset)}" height="${r1(ch - 2 * inset)}" rx="3" style="fill:${c.role ? `var(--${c.role})` : "var(--heat)"};opacity:${r1(Math.pow(share, 1.4) * st.grow * 100) / 100}"/>` : "";
          if (label) svg += `<text class="${roleClass(st).trim()}" x="${r1(box[0] + cw / 2)}" y="${r1(box[1] + ch / 2)}" text-anchor="middle" style="font-size:${r1(Math.min(15, ch * 0.5))}px">${esc(label)}</text>`;
          return svg;
        }, { text: String(v ?? ""), owner: `${c.id}.grid` }));
      } else {
        out.push(el(`${c.id}.r${r}c${q}`, "shape", box, (st, e) => boxSvg(e, st, label, ctx, { rx: 2, fill: c.role || "q", fillOpacity: heat ? (0.08 + 0.8 * Math.abs(Number(v) || 0) / max) * st.grow : 0.06 }), { text: String(v ?? "") }));
      }
    }
    if (board) {
      // the grid itself: outer frame and inner lines, drawn like chalk on a ruler
      const gid = `${c.id}.grid`;
      const gx = x0, gy = y0, gw = cw * cols, gh = ch * rows;
      out.unshift(el(gid, "shape", [gx, gy, gw, gh], (st, e) => {
        let d = chalkBox(gid, gx, gy, gw, gh, ctx.chalk);
        for (let q = 1; q < cols; q++) d += ` M${r1(gx + q * cw + (hash(gid + q) - 0.5))} ${r1(gy + 1)} L${r1(gx + q * cw + (hash(gid + q + "b") - 0.5))} ${r1(gy + gh - 1)}`;
        for (let r = 1; r < rows; r++) d += ` M${r1(gx + 1)} ${r1(gy + r * ch + (hash(gid + "r" + r) - 0.5))} L${r1(gx + gw - 1)} ${r1(gy + r * ch + (hash(gid + "s" + r) - 0.5))}`;
        const roleStroke = st.role === "o" || st.role === "teal" ? ' style="stroke:var(--o);fill:none"' : ' style="fill:none"';
        return `<path class="ln" d="${d}"${roleStroke}${dash(st, e.len)}${chalkAttr(gid, e.len, ctx.skin, ctx.chalk)}/>`;
      }, { len: 2 * (gw + gh) + (cols - 1) * gh + (rows - 1) * gw }));
    }
    if (c.title) out.push(el(`${c.id}.title`, "text", [x0, y0 - (c.col_labels ? 18 : 0) - 26, cw * cols, 22], (st) => `<text class="${roleClass(st).trim()}" x="${r1(x0 + (cw * cols) / 2)}" y="${r1(y0 - (c.col_labels ? 18 : 0) - 14)}" text-anchor="middle" style="font-size:20px">${esc(interpolate(c.title, scope))}</text>`, { text: c.title, owner: board ? `${c.id}.grid` : undefined }));
    if (c.note) out.push(el(`${c.id}.note`, "text", [x0, y0 + ch * rows + 6, cw * cols, 16], (st) => `<text x="${r1(x0 + (cw * cols) / 2)}" y="${r1(y0 + ch * rows + 15)}" text-anchor="middle" style="font-size:12px;fill:var(--mut)">${esc(interpolate(c.note, scope))}</text>`, { text: c.note, owner: board ? `${c.id}.grid` : undefined }));
    (c.row_labels || []).forEach((t, r) => out.push(el(`${c.id}.row${r}`, "text", [b[0], y0 + r * ch, lw - 4, ch], (st) => `<text class="${roleClass(st).trim()}" x="${r1(b[0] + lw - 6)}" y="${r1(y0 + r * ch + ch / 2)}" text-anchor="end" style="font-size:12px">${esc(t)}</text>`, { text: t })));
    (c.col_labels || []).forEach((t, q) => out.push(el(`${c.id}.col${q}`, "text", [x0 + q * cw, y0 - 18, cw, 18], (st) => `<text class="${roleClass(st).trim()}" x="${r1(x0 + q * cw + cw / 2)}" y="${r1(y0 - 9)}" text-anchor="middle" style="font-size:12px">${esc(t)}</text>`, { text: t })));
    return out;
  },
  heatmap(c, b, scope, ctx) { return COMPONENTS.matrix(c, b, scope, ctx, true); },
  bars(c, b, scope, ctx) {
    const items = c.items || [];
    const n = items.length || 1;
    const max = c.max || Math.max(1e-9, ...items.map((i) => Number(i.value) || 0));
    const bw = Math.min(56, (b[2] - (n - 1) * 12) / n);
    const x0 = b[0] + (b[2] - (bw * n + 12 * (n - 1))) / 2;
    const base = b[1] + b[3] - 18;
    return items.map((it, i) => {
      const full = (b[3] - 40) * (Number(it.value) || 0) / max;
      const x = x0 + i * (bw + 12);
      return el(`${c.id}[${i}]`, "shape", [x, base - full, bw, full], (st) => {
        const h = full * st.grow;
        return `<rect class="s${roleClass(st)}" x="${r1(x)}" y="${r1(base - h)}" width="${r1(bw)}" height="${r1(h)}" rx="3" style="fill:var(--${it.role || c.role || "q"});fill-opacity:.35"${chalkAttr(c.id + i, full, ctx.skin, ctx.chalk)}/>` +
          `<text x="${r1(x + bw / 2)}" y="${r1(base + 10)}" text-anchor="middle" style="font-size:12px">${esc(it.label)}</text>` +
          (st.grow > 0.95 ? `<text x="${r1(x + bw / 2)}" y="${r1(base - h - 9)}" text-anchor="middle" style="font-size:12px">${esc(it.value)}</text>` : "");
      }, { text: String(it.label) });
    });
  },
  flowbox(c, b, scope, ctx) {
    const items = c.items || [];
    const n = items.length || 1;
    const gap = 26, w = (b[2] - gap * (n - 1)) / n, h = Math.min(56, b[3]);
    const y = b[1] + (b[3] - h) / 2;
    const out = [];
    items.forEach((t, i) => {
      const text = interpolate(t, scope);
      out.push(el(`${c.id}[${i}]`, "shape", [b[0] + i * (w + gap), y, w, h], (st, e) => boxSvg(e, st, text, ctx), { text }));
      if (i) out.push(el(`${c.id}.e${i}`, "line", [b[0] + i * (w + gap) - gap, y + h / 2 - 4, gap, 8], (st) => lineSvg(`${c.id}.e${i}`, [[b[0] + i * (w + gap) - gap + 3, y + h / 2], [b[0] + i * (w + gap) - 3, y + h / 2]], st, ctx, "ln", true).svg, { len: gap }));
    });
    return out;
  },
  chain(c, b, scope, ctx) {
    const items = c.items || [];
    const n = items.length || 1;
    const vertical = c.direction === "down";
    const gap = 24;
    const out = [];
    const w = vertical ? Math.min(b[2], 160) : (b[2] - gap * (n - 1)) / n;
    const h = vertical ? Math.min(44, (b[3] - gap * (n - 1)) / n) : Math.min(50, b[3]);
    items.forEach((it, i) => {
      const x = vertical ? b[0] + (b[2] - w) / 2 : b[0] + i * (w + gap);
      const y = vertical ? b[1] + i * (h + gap) : b[1] + (b[3] - h) / 2;
      const label = interpolate(typeof it === "string" ? it : it.label, scope);
      const meta = typeof it === "string" ? "" : interpolate(it.meta || "", scope);
      out.push(el(`${c.id}[${i}]`, "shape", [x, y, w, h], (st, e) => boxSvg(e, st, label, ctx) + (meta ? `<text x="${r1(x + w / 2)}" y="${r1(y + h + 11)}" text-anchor="middle" style="font-size:11px;fill:var(--mut)">${esc(meta)}</text>` : ""), { text: label }));
      if (i) {
        const a = vertical ? [x + w / 2, y - gap + 2] : [x - gap + 2, y + h / 2];
        const z = vertical ? [x + w / 2, y - 2] : [x - 2, y + h / 2];
        out.push(el(`${c.id}.e${i}`, "line", [Math.min(a[0], z[0]), Math.min(a[1], z[1]), Math.abs(z[0] - a[0]) || 2, Math.abs(z[1] - a[1]) || 2], (st) => lineSvg(`${c.id}.e${i}`, [a, z], st, ctx, "ln", true).svg, { len: gap }));
      }
    });
    return out;
  },
  pagetree(c, b, scope, ctx) {
    const levels = c.levels || [];
    const L = levels.length || 1;
    const rowH = (b[3] - (c.chain ? 20 : 0)) / L;
    const out = [];
    const centers = [];
    let keyIndex = 0, leafW = 0;
    levels.forEach((pages, l) => {
      const n = pages.length;
      const pw = Math.min(110, (b[2] - (n - 1) * (c.chain && l === L - 1 ? 16 : 8)) / n);
      if (l === L - 1) leafW = pw;
      const gap = c.chain && l === L - 1 ? 16 : 8;
      const total = pw * n + gap * (n - 1);
      const ph = Math.min(30, rowH - 18);
      const y = b[1] + l * rowH + (rowH - ph) / 2;
      centers[l] = [];
      out.push(el(`${c.id}.l${l}`, "group", [b[0] + (b[2] - total) / 2, y, total, ph], () => ""));
      pages.forEach((keys, p) => {
        const x = b[0] + (b[2] - total) / 2 + p * (pw + gap);
        centers[l][p] = [x + pw / 2, y, y + ph];
        const id = `${c.id}.l${l}.p${p}`;
        out.push(el(id, "shape", [x, y, pw, ph], (st, e) => boxSvg(e, st, "", ctx, { rx: 3 }) + (keys.length > 1 && ctx.skin !== "hand" ? keys.slice(1).map((_, j) => `<line x1="${r1(x + (pw / keys.length) * (j + 1))}" y1="${r1(y)}" x2="${r1(x + (pw / keys.length) * (j + 1))}" y2="${r1(y + ph)}" style="stroke:var(--line);stroke-width:1"/>`).join("") : ""), {}));
        const kw = pw / Math.max(1, keys.length);
        keys.forEach((k, j) => {
          const kid = l === L - 1 ? `${c.id}.keys[${keyIndex++}]` : `${id}.k${j}`;
          out.push(el(kid, "text", [x + j * kw, y, kw, ph], (st) => `<text class="${roleClass(st).trim()}" x="${r1(x + j * kw + kw / 2)}" y="${r1(y + ph / 2)}" text-anchor="middle" style="font-size:${r1(Math.min(13, kw * 0.6))}px">${esc(k)}</text>`, { text: String(k), owner: id }));
        });
      });
    });
    // parent → child edges (children split evenly among parents)
    for (let l = 1; l < L; l++) {
      const parents = centers[l - 1], kids = centers[l];
      kids.forEach((kc, p) => {
        const parent = parents[Math.min(parents.length - 1, Math.floor(p * parents.length / kids.length))];
        const id = `${c.id}.l${l}.p${p}.up`;
        out.push(el(id, "line", [Math.min(parent[0], kc[0]), parent[2], Math.abs(kc[0] - parent[0]) || 2, kc[1] - parent[2]], (st) => lineSvg(id, [[parent[0], parent[2]], [kc[0], kc[1]]], st, ctx).svg, { len: rowH }));
      });
    }
    if (c.chain && L) {
      // like the prototype: short arrows between neighbouring leaves, at mid height
      const leaves = centers[L - 1];
      const ph = leaves[0][2] - leaves[0][1];
      const pw = leafW;
      const y = leaves[0][1] + ph / 2;
      const segs = leaves.slice(1).map((p, i) => [[leaves[i][0] + pw / 2 + 1, y], [p[0] - pw / 2 - 1, y]]);
      out.push(el(`${c.id}.chain`, "line", [leaves[0][0], y - 3, leaves[leaves.length - 1][0] - leaves[0][0] || 2, 6], (st) => segs.map((sg, i) => lineSvg(`${c.id}.chain${i}`, sg, st, ctx, "ln chainl", true).svg).join(""), { len: segs.length * 14, ordered: leaves.map((_, p) => `${c.id}.l${L - 1}.p${p}`) }));
    }
    return out;
  },
  lanes(c, b, scope, ctx) {
    const lanes = c.lanes || [];
    const n = lanes.length || 1;
    const lh = b[3] / n;
    const tmax = Math.max(1, ...(c.events || []).map((e) => Number(e.t) || 0));
    // The lane's name comes first; events start and end half a pill inside the line.
    const name = Math.min(b[2] / 3, Math.max(60, ...lanes.map((n) => textWidth(n, 13))) + 10);
    const half = Math.max(15, ...(c.events || []).map((e) => textWidth(e.label || "", 12) / 2 + 6)) + 4;
    const out = [];
    lanes.forEach((lane, i) => {
      const y = b[1] + i * lh + lh / 2;
      out.push(el(`${c.id}.${lane}`, "line", [b[0] + name, y - 1, b[2] - name, 2], (st) => `<text x="${r1(b[0])}" y="${r1(y)}" style="font-size:13px">${esc(lane)}</text>` + lineSvg(`${c.id}.${lane}`, [[b[0] + name, y], [b[0] + b[2], y]], st, ctx).svg, { len: b[2] - name, text: lane }));
    });
    (c.events || []).forEach((ev, j) => {
      const i = Math.max(0, lanes.indexOf(ev.lane));
      const x = b[0] + name + half + (b[2] - name - 2 * half) * (Number(ev.t) || 0) / tmax;
      const y = b[1] + i * lh + lh / 2;
      const w = Math.max(30, textWidth(ev.label || "", 12) + 12);
      out.push(el(`${c.id}.${ev.lane}.e${j}`, "shape", [x - w / 2, y - 12, w, 24], (st, e) => boxSvg(e, st, ev.label || "", ctx, { rx: 12, size: 12 }), { text: ev.label || "" }));
    });
    return out;
  },
  numberline(c, b, scope, ctx) {
    const recs = c.records || [];
    const lo = c.min ?? Math.min(0, ...recs), hi = c.max ?? Math.max(1, ...recs);
    const y = b[1] + b[3] / 2;
    const X = (v) => b[0] + 10 + (b[2] - 20) * (v - lo) / (hi - lo || 1);
    const out = [el(`${c.id}.axis`, "line", [b[0], y - 1, b[2], 2], (st) => lineSvg(`${c.id}.axis`, [[b[0], y], [b[0] + b[2], y]], st, ctx, "ln", true).svg, { len: b[2] })];
    recs.forEach((v, i) => out.push(el(`${c.id}[${i}]`, "shape", [X(v) - 9, y - 9, 18, 18], (st) => `<circle class="s${roleClass(st)}" cx="${r1(X(v))}" cy="${r1(y)}" r="7"/><text x="${r1(X(v))}" y="${r1(y + 20)}" text-anchor="middle" style="font-size:12px">${esc(v)}</text>`, { text: String(v) })));
    if (c.gaps) for (let i = 0; i <= recs.length; i++) {
      const a = i ? X(recs[i - 1]) + 9 : b[0] + 10, z = i < recs.length ? X(recs[i]) - 9 : b[0] + b[2] - 10;
      out.push(el(`${c.id}.gap${i}`, "shape", [a, y - 14, Math.max(2, z - a), 28], (st) => `<rect class="${roleClass(st).trim()}" x="${r1(a)}" y="${r1(y - 14)}" width="${r1(Math.max(2, z - a))}" height="28" rx="4" style="fill:var(--x);fill-opacity:${st.role ? 0.22 : 0};stroke:none"/>`));
    }
    return out;
  },
  bitmap(c, b, scope, ctx) {
    const rows = c.rows || [];
    const R = rows.length || 1, C = Math.max(1, ...rows.map((r) => r.length));
    const size = Math.min(b[2] / C, b[3] / R);
    const x0 = b[0] + (b[2] - size * C) / 2, y0 = b[1] + (b[3] - size * R) / 2;
    const cells = [];
    rows.forEach((row, r) => [...row].forEach((ch, q) => { if (ch !== "." && ch !== " ") cells.push([r, q]); }));
    return [el(c.id, "shape", [x0, y0, size * C, size * R], (st) => {
      const shown = Math.round(cells.length * st.grow);
      return cells.slice(0, shown).map(([r, q]) => `<rect x="${r1(x0 + q * size)}" y="${r1(y0 + r * size)}" width="${r1(size * 0.92)}" height="${r1(size * 0.92)}" style="fill:var(--${c.role || "fg"});opacity:.85"/>`).join("");
    }, { len: cells.length })];
  },
  svg(c, b, scope, ctx) {
    // Agent-made SVG (may carry its own SMIL animation). Elements with an id inside it become
    // addressable parts "<component>.<id>": steps can show / highlight / dim them, learners can
    // pick them to ask. `parts` may give their boxes in the SVG's own coordinates for marks and picking.
    const raw = sanitizeSvg(c.markup || "");
    const vb = ((raw.match(/viewBox\s*=\s*"([^"]+)"/i) || [])[1] || `0 0 ${b[2]} ${b[3]}`).trim().split(/[\s,]+/).map(Number);
    const ns = `${c.id}--`;
    let inner = raw.replace(/^[\s\S]*?<svg\b[^>]*>/i, "").replace(/<\/svg>\s*$/i, "");
    const innerIds = [...inner.matchAll(/\sid="([A-Za-z][\w-]{0,40})"/g)].map((m) => m[1]);
    for (const iid of innerIds) inner = inner.replaceAll(`id="${iid}"`, `id="${ns}${iid}"`).replaceAll(`"#${iid}"`, `"#${ns}${iid}"`).replaceAll(`url(#${iid})`, `url(#${ns}${iid})`);
    const fit = fitBox(b, vb[2] || b[2], vb[3] || b[3]);
    const map = (r) => [fit[0] + (r[0] - (vb[0] || 0)) * fit[4], fit[1] + (r[1] - (vb[1] || 0)) * fit[4], r[2] * fit[4], r[3] * fit[4]];
    const out = [el(c.id, "shape", [fit[0], fit[1], fit[2], fit[3]], () => {
      let markup = inner;
      for (const iid of innerIds) {
        const ps = ctx.partStates && ctx.partStates.get(`${c.id}.${iid}`);
        if (!ps) continue;
        const style = [ps.visible ? `opacity:${r1(ps.opacity * 100) / 100}` : "opacity:0", ps.role ? `filter:drop-shadow(0 0 3px var(--${ps.role})) drop-shadow(0 0 1px var(--${ps.role}))` : ""].filter(Boolean).join(";");
        markup = markup.replace(new RegExp(`(<[A-Za-z]+\\b[^>]*\\bid="${ns}${iid}")([^>]*?)(\\/?>)`), (m0, head, rest, end) => (/\sstyle="/.test(rest) ? `${head}${rest.replace(/\sstyle="/, ` style="${style};`)}${end}` : `${head}${rest} style="${style}"${end}`));
      }
      return `<svg x="${r1(fit[0])}" y="${r1(fit[1])}" width="${r1(fit[2])}" height="${r1(fit[3])}" viewBox="${vb.map((v) => r1(v || 0)).join(" ")}" preserveAspectRatio="xMidYMid meet">${markup}</svg>`;
    }, { len: 200 })];
    for (const iid of innerIds) {
      const box = c.parts && Array.isArray(c.parts[iid]) ? map(c.parts[iid]) : [fit[0], fit[1], fit[2], fit[3]];
      const sized = !!(c.parts && Array.isArray(c.parts[iid]));
      out.push(el(`${c.id}.${iid}`, "part", box, (st, e) => partSvg(e, st, ctx, sized), { owner: c.id, text: (c.labels || {})[iid] || iid, sized }));
    }
    return out;
  },
  image(c, b, scope, ctx) {
    // A generated or traced picture stored as an asset (host resolves asset:<id>). Without a src but
    // with a prompt it is a picture still to be generated (by an image model or the user's local agent).
    // `hotspots` (in image pixels, with image_size, or 0–1 fractions) become parts "<component>.<name>".
    const src = String(c.src || "");
    const ok = src.startsWith("asset:") || (ctx.allowData && /^data:image\/(png|webp|jpeg|gif);base64,/.test(src));
    const href = ok ? (ctx.resolve ? ctx.resolve(src) : src) : "";
    const alt = c.alt ? interpolate(c.alt, scope) : "";
    const [iw, ih] = Array.isArray(c.image_size) ? c.image_size : [1, 1];
    const fit = fitBox(b, iw, ih);
    const pending = !href && c.prompt;
    if (pending && ctx.generate) ctx.generate.push({ id: c.id, prompt: String(c.prompt), style: c.style || "", size: c.image_size || null });
    const out = [el(c.id, "shape", [fit[0], fit[1], fit[2], fit[3]], () => (href
      ? `<image href="${esc(href)}" x="${r1(fit[0])}" y="${r1(fit[1])}" width="${r1(fit[2])}" height="${r1(fit[3])}" preserveAspectRatio="xMidYMid meet"><title>${esc(alt)}</title></image>`
      : `<rect class="s" x="${r1(fit[0])}" y="${r1(fit[1])}" width="${r1(fit[2])}" height="${r1(fit[3])}" rx="8" style="stroke-dasharray:6 5"/>` +
        `<text x="${r1(fit[0] + fit[2] / 2)}" y="${r1(fit[1] + fit[3] / 2 - 9)}" text-anchor="middle" style="font-size:13px">${esc(pending ? "待生成的图片" : alt || "图片")}</text>` +
        (pending ? `<text x="${r1(fit[0] + fit[2] / 2)}" y="${r1(fit[1] + fit[3] / 2 + 11)}" text-anchor="middle" style="font-size:11px;fill:var(--mut)">${esc(String(c.prompt).slice(0, 34))}${String(c.prompt).length > 34 ? "…" : ""}</text>` : "")), { len: 0, text: alt })];
    for (const [name, r] of Object.entries(c.hotspots || {})) {
      if (!Array.isArray(r) || r.length !== 4) continue;
      const frac = r.every((v) => v <= 1);
      const k = frac ? [fit[2], fit[3]] : [fit[2] / iw, fit[3] / ih];
      const box = [fit[0] + r[0] * k[0], fit[1] + r[1] * k[1], r[2] * k[0], r[3] * k[1]];
      out.push(el(`${c.id}.${name}`, "part", box, (st, e) => partSvg(e, st, ctx, true), { owner: c.id, text: (c.labels || {})[name] || name, sized: true }));
    }
    return out;
  },
  arrow(c, b, scope, ctx, all) {
    // resolved after the others (needs their boxes); see render()
    return [el(c.id, "line", b, () => "", { pending: c })];
  },
};
export const COMPONENT_TYPES = Object.keys(COMPONENTS);

// ---------------------------------------------------------------- layout
const PAD = 20;
function layout(spec) {
  const boxes = {};
  const byId = Object.fromEntries((spec.components || []).map((c) => [c.id, c]));
  function place(node, box) {
    if (typeof node === "string") { boxes[node] = box; return; }
    const items = node.items || [];
    const gap = node.gap ?? 16;
    const n = items.length || 1;
    const [x, y, w, h] = box;
    const kind = node.type;
    if (kind === "row" || kind === "beside") {
      const ws = items.map((it) => (typeof it === "object" && it.weight) || (byId[it] && byId[it].weight) || 1);
      const sum = ws.reduce((a, v) => a + v, 0);
      let cx = x;
      items.forEach((it, i) => { const iw = (w - gap * (n - 1)) * ws[i] / sum; place(it, [cx, y, iw, h]); cx += iw + gap; });
    } else if (kind === "grid") {
      const cols = node.cols || Math.ceil(Math.sqrt(n));
      const rows = Math.ceil(n / cols);
      const cw = (w - gap * (cols - 1)) / cols, rh = (h - gap * (rows - 1)) / rows;
      items.forEach((it, i) => place(it, [x + (i % cols) * (cw + gap), y + Math.floor(i / cols) * (rh + gap), cw, rh]));
    } else { // column / above / stack
      const hs = items.map((it) => (typeof it === "object" && it.weight) || (byId[it] && byId[it].weight) || 1);
      const sum = hs.reduce((a, v) => a + v, 0);
      let cy = y;
      items.forEach((it, i) => { const ih = (h - gap * (n - 1)) * hs[i] / sum; place(it, [x, cy, w, ih]); cy += ih + gap; });
    }
  }
  const onBoard = theme(spec.skin || "paper", spec.theme).slots;
  const top = onBoard && spec.title && spec.board_title !== false ? 54 : PAD;
  const bottom = (spec.captions === false ? 0 : 28) + (onBoard && spec.formula ? 34 : 0) + (onBoard && spec.note ? 22 : 0);
  const area = [PAD, top, W - 2 * PAD, H - top - PAD - bottom];
  if (spec.layout) place(spec.layout, area);
  const free = (spec.components || []).filter((c) => !c.at && !boxes[c.id] && c.type !== "arrow").map((c) => c.id);
  if (!spec.layout && free.length) place({ type: "column", items: free }, area);
  for (const c of spec.components || []) {
    if (c.at) {
      const a = c.at;
      boxes[c.id] = a.length === 4 ? a : [a[0], a[1], Math.max(40, textWidth(c.text || "", c.size || 14)), c.size ? c.size + 4 : 22];
    }
  }
  return boxes;
}

// ---------------------------------------------------------------- id selection
function expand(sel, scope, known) {
  if (!sel) return [];
  const raw = interpolate(sel, scope);
  const m = raw.match(/^(.*)\[(\d+)\.\.(\d+)\](.*)$/);
  if (m) {
    const out = [];
    for (let i = Number(m[2]); i <= Number(m[3]); i++) out.push(`${m[1]}[${i}]${m[4]}`);
    return out;
  }
  if (raw.endsWith(".*")) return known.filter((id) => id.startsWith(raw.slice(0, -1)));
  return [raw];
}
function covers(sel, id, strict = false) {
  if (id === sel) return true;
  if (!(id.startsWith(sel + ".") || id.startsWith(sel + "["))) return false;
  // Emphasis (hi, o, x, dim, scan) does not spill onto connecting edges of a node; showing does.
  return !(strict && /\.(up|e\d+|chain)$/.test(id));
}

// ---------------------------------------------------------------- timeline
export function timeline(spec) {
  const starts = [];
  let t = 0;
  for (const s of spec.steps || []) { starts.push(t); t += STEP_S * (s.pause ? 2 : 1); }
  return { starts, duration: t };
}
function stepAt(spec, t, tl = null) {
  const { starts, duration } = tl || timeline(spec);
  if (!starts.length) return { step: 0, local: Infinity };
  if (t >= duration) return { step: starts.length - 1, local: Infinity };
  let k = 0;
  while (k + 1 < starts.length && t >= starts[k + 1]) k++;
  return { step: k, local: Math.max(0, t - starts[k]) };
}

export function scopeFor(spec, params = {}) {
  const vars = {};
  for (const p of spec.params || []) vars[p.id] = p.id in params ? params[p.id] : p.default;
  for (const [k, v] of Object.entries(params)) if (!(k in vars)) vars[k] = v;
  if (!("step" in vars)) vars.step = 1;
  const fns = { min: Math.min, max: Math.max, abs: Math.abs, floor: Math.floor, ceil: Math.ceil, round: Math.round };
  const leaves = [];
  for (const c of spec.components || []) if (c.type === "pagetree" && c.levels && c.levels.length) {
    const lv = c.levels;
    const L = lv.length;
    let keyIndex = 0;
    lv[L - 1].forEach((keys, p) => keys.forEach((k) => leaves.push({ k: Number(k), p, i: keyIndex++ })));
    fns.leaf = (v) => { let best = 0; for (const e of leaves) if (e.k <= v) best = e.p; return best; };
    fns.key = (v) => { let best = 0; for (const e of leaves) if (e.k <= v) best = e.i; return best; };
    fns.child = (v) => {
      if (L < 2) return 0;
      const leaf = fns.leaf(v);
      return Math.min(lv[1].length - 1, Math.floor(leaf * lv[1].length / lv[L - 1].length));
    };
  }
  return { vars, fns };
}

// ---------------------------------------------------------------- render
export function render(spec, opts = {}) {
  const warnings = [];
  const skin = opts.skin || spec.skin || "paper";
  const chalk = opts.chalk || spec.chalk || spec.hand || "tidy";
  const th = theme(skin, opts.skin ? null : spec.theme);
  SCOPE = "m" + Math.floor(hash(JSON.stringify([th, chalk])) * 1e9).toString(36);
  const ctx = { generate: [], skin: th.hand ? "hand" : "flat", style: th.name, chalk, ghost: th.ghost, gridMatrix: th.grid, resolve: opts.resolveAsset, allowData: !!opts.allowDataImages };
  const selected = new Set(opts.selected || []);
  const tips = spec.tips || {};
  const scope = scopeFor(spec, opts.params || {});
  const boxes = layout(spec);
  const reduced = !!opts.reduced;
  // a narrated timeline (voiceTimeline) replaces the silent one: steps last as long as their lines
  const tl = Array.isArray(opts.starts) ? { starts: opts.starts, duration: opts.duration ?? Infinity } : timeline(spec);
  let { step, local } = opts.step !== undefined ? { step: opts.step, local: Infinity } : stepAt(spec, opts.t ?? Infinity, tl);
  if (reduced) local = Infinity;
  // An in-figure question is open on this step: draw it fully but hold back its answer cues.
  const withhold = opts.withhold !== undefined && opts.withhold === step;
  if (withhold) local = Infinity;
  scope.vars.step = step + 1; // the current step (1-based) is available in {expressions}

  // build elements
  const elements = [];
  const pendingArrows = [];
  for (const c of spec.components || []) {
    const fn = COMPONENTS[c.type];
    if (!fn) { warnings.push(`unknown component ${c.type}`); continue; }
    const box = boxes[c.id] || [PAD, PAD, 100, 40];
    try {
      for (const e of fn(c, box, scope, ctx)) (e.pending ? pendingArrows : elements).push(e);
    } catch (err) { warnings.push(`${c.id}: ${err.message}`); }
  }
  const byId = new Map(elements.map((e) => [e.id, e]));
  const groupBox = (sel) => {
    const hit = elements.filter((e) => covers(sel, e.id));
    if (!hit.length) return null;
    const x0 = Math.min(...hit.map((e) => e.box[0])), y0 = Math.min(...hit.map((e) => e.box[1]));
    const x1 = Math.max(...hit.map((e) => e.box[0] + e.box[2])), y1 = Math.max(...hit.map((e) => e.box[1] + e.box[3]));
    return [x0, y0, x1 - x0, y1 - y0];
  };
  for (const a of pendingArrows) {
    const c = a.pending;
    const fb = typeof c.from === "string" ? groupBox(interpolate(c.from, scope)) : [c.from[0], c.from[1], 0, 0];
    const tb = typeof c.to === "string" ? groupBox(interpolate(c.to, scope)) : [c.to[0], c.to[1], 0, 0];
    if (!fb || !tb) { warnings.push(`${c.id}: arrow end not found`); continue; }
    const fc = [fb[0] + fb[2] / 2, fb[1] + fb[3] / 2], tc = [tb[0] + tb[2] / 2, tb[1] + tb[3] / 2];
    const p0 = edgePoint(fb, tc), p1 = edgePoint(tb, fc);
    const label = c.text ? interpolate(c.text, scope) : "";
    const e = el(c.id, "line", [Math.min(p0[0], p1[0]), Math.min(p0[1], p1[1]), Math.abs(p1[0] - p0[0]) || 2, Math.abs(p1[1] - p0[1]) || 2], (st) => lineSvg(c.id, [p0, p1], st, ctx, "ln", true).svg + (label ? (() => {
      const vertical = Math.abs(p1[1] - p0[1]) > Math.abs(p1[0] - p0[0]);
      const mx = (p0[0] + p1[0]) / 2, my = (p0[1] + p1[1]) / 2;
      return vertical
        ? `<text x="${r1(mx + 10)}" y="${r1(my)}" text-anchor="start" style="font-size:13px">${esc(label)}</text>`
        : `<text x="${r1(mx)}" y="${r1(my - 11)}" text-anchor="middle" style="font-size:13px">${esc(label)}</text>`;
    })() : ""), { len: Math.hypot(p1[0] - p0[0], p1[1] - p0[1]), text: label });
    elements.push(e);
    byId.set(e.id, e);
  }
  const ids = elements.map((e) => e.id);

  // when does each element first appear?
  const steps = spec.steps || [];
  // When does each element appear? The most specific selector that names it decides (so showing a
  // whole picture does not reveal parts that a later step shows on their own); ties go to the earliest.
  const firstShow = new Map();
  const spec_ = new Map();
  steps.forEach((s, k) => {
    for (const sel of [...(s.show || []), ...(s.cues || []).flatMap((c) => c.show || [])]) for (const one of expand(sel, scope, ids)) {
      for (const e of elements) if (covers(one, e.id)) {
        const prev = spec_.get(e.id);
        if (prev === undefined || one.length > prev || (one.length === prev && k < firstShow.get(e.id))) { spec_.set(e.id, one.length); firstShow.set(e.id, k); }
      }
    }
  });

  // parts named outside their owner's prefix (leaf keys) appear with their owner
  for (const e of elements) if (!firstShow.has(e.id) && e.owner && firstShow.has(e.owner)) firstShow.set(e.id, firstShow.get(e.owner));
  for (const e of elements) if (!firstShow.has(e.id) && e.owner) {
    const ownerShow = [...firstShow.entries()].find(([id]) => covers(id, e.owner));
    if (ownerShow) firstShow.set(e.id, ownerShow[1]);
  }

  // cues: a cue fires when the voice reaches its word (opts.cues = fired indices); without a voice
  // they fire spread across the step. Fired cues add their show / hi / o / x to the step.
  const fired = (k) => {
    const cs = (steps[k] && steps[k].cues) || [];
    const all = cs.map((_, i) => i);
    if (k < step) return all;
    if (k > step || (withhold && k === step)) return [];
    if (Array.isArray(opts.cues)) return opts.cues;
    if (local === Infinity) return all;
    const len = (tl.starts[k + 1] ?? tl.duration) - tl.starts[k];
    return all.filter((i) => local >= ((i + 1) / (cs.length + 1)) * len);
  };
  const eff = steps.map((s, k) => {
    const cs = s.cues || [];
    if (!cs.length) return s;
    const f = new Set(fired(k));
    const add = (key) => [...(s[key] || []), ...cs.filter((_, i) => f.has(i)).flatMap((c) => c[key] || [])];
    return { ...s, show: add("show"), o: add("o"), x: add("x"), hi: k === step ? add("hi") : s.hi || [] };
  });
  const pending = new Set();
  for (const [i, c] of ((steps[step] || {}).cues || []).entries()) {
    if (fired(step).includes(i)) continue;
    for (const sel of c.show || []) for (const one of expand(sel, scope, ids)) for (const e of elements) if (covers(one, e.id) && firstShow.get(e.id) === step) pending.add(e.id);
  }

  // state per element at (step, local)
  const roles = new Map(), dims = new Set(), grows = new Map();
  for (let k = 0; k <= step && k < steps.length; k++) {
    const s = eff[k];
    if (!(withhold && k === step)) for (const role of ["o", "x"]) for (const sel of s[role] || []) for (const one of expand(sel, scope, ids)) for (const e of elements) if (covers(one, e.id, true)) roles.set(e.id, role);
    for (const sel of s.dim || []) for (const one of expand(sel, scope, ids)) for (const e of elements) if (covers(one, e.id, true)) dims.add(e.id);
    for (const sel of s.show || []) for (const one of expand(sel, scope, ids)) for (const e of elements) if (covers(one, e.id)) dims.delete(e.id);
    for (const sel of s.grow || []) for (const one of expand(sel, scope, ids)) for (const e of elements) if (covers(one, e.id)) grows.set(e.id, k);
  }
  const cur = withhold ? { say: (steps[step] || {}).say, caption: (steps[step] || {}).caption } : eff[step] || {};
  const hiSet = new Set();
  for (const sel of cur.hi || []) for (const one of expand(sel, scope, ids)) for (const e of elements) if (covers(one, e.id, true)) hiSet.add(e.id);
  // Where a teacher's mark goes for a selector: the element itself, a component's grid frame,
  // or (for groups) its top-level shapes; never every cell inside.
  const markTargets = (sel) => {
    if (byId.has(sel) && byId.get(sel).kind !== "group") return [sel];
    if (byId.has(sel + ".grid")) return [sel + ".grid"];
    const hit = elements.filter((e) => covers(sel, e.id, true) && e.kind === "shape");
    return hit.filter((e) => !(e.owner && hit.some((o) => o.id === e.owner))).map((e) => e.id);
  };
  const markRole = new Map();
  for (let k = 0; k <= step && k < steps.length; k++) {
    if (withhold && k === step) continue;
    for (const role of ["o", "x"]) for (const sel of eff[k][role] || []) for (const one of expand(sel, scope, ids)) for (const id of markTargets(one)) markRole.set(id, role);
  }
  if (!withhold) for (const sel of (eff[step] || {}).hi || []) for (const one of expand(sel, scope, ids)) for (const id of markTargets(one)) markRole.set(id, "hi");
  const freshRole = new Set();
  for (const role of ["o", "x"]) for (const sel of cur[role] || []) for (const one of expand(sel, scope, ids)) for (const id of markTargets(one)) freshRole.add(id);
  const board = th.marks === "teacher";
  const scanSel = cur.scan ? interpolate(cur.scan, scope) : null;
  let scanOrder = [];
  if (scanSel) {
    const base = byId.get(scanSel);
    scanOrder = base && base.ordered ? base.ordered : ids.filter((id) => covers(scanSel, id) && id !== scanSel);
    if (!scanOrder.length) warnings.push(`scan ${scanSel} has no members`);
  }

  // free-form parts: their parent markup needs to know visibility and emphasis before it is drawn
  ctx.partStates = new Map();
  for (const e of elements) if (e.kind === "part") {
    const first = firstShow.has(e.id) ? firstShow.get(e.id) : -1;
    const fresh = first === step && local !== Infinity;
    let role = roles.get(e.id) || null;
    if (hiSet.has(e.id)) role = "hi";
    const dim = dims.has(e.id) && !hiSet.has(e.id);
    ctx.partStates.set(e.id, { visible: first <= step && !pending.has(e.id), opacity: dim ? 0.18 : fresh ? clamp(local / FADE_S) : 1, role: (th.marks === "teacher" || th.badge) && e.sized ? (["hi", "o", "x"].includes(role) ? null : role) : role });
  }

  const parts = [];
  for (const e of elements) {
    const first = firstShow.has(e.id) ? firstShow.get(e.id) : -1;
    if (first > step || pending.has(e.id)) continue;
    const fresh = first === step;
    const st = { draw: 1, role: null, grow: 1 };
    let opacity = 1, dy = 0;
    if (fresh && local !== Infinity) {
      st.draw = clamp(local / DRAW_S);
      opacity = clamp(local / FADE_S);
      dy = (1 - opacity) * 6;
    }
    if (grows.has(e.id)) st.grow = grows.get(e.id) === step && local !== Infinity ? clamp(local / 0.8) : 1;
    if (roles.has(e.id)) st.role = roles.get(e.id);
    if (hiSet.has(e.id)) st.role = "hi";
    if (scanOrder.length) {
      const idx = scanOrder.findIndex((sid) => covers(sid, e.id, true));
      if (idx >= 0) {
        const lit = local === Infinity ? true : local > idx * 0.35;
        if (lit) st.role = "hi";
      }
    }
    if (dims.has(e.id) && !hiSet.has(e.id)) opacity = Math.min(opacity, 0.15);
    let svg = e.draw(st, e);
    if (!svg) continue;
    const smudged = th.hand && dims.has(e.id) && !hiSet.has(e.id);
    if (opacity < 1 || dy || smudged) svg = `<g opacity="${r1((smudged ? 0.24 : opacity) * 100) / 100}" transform="translate(0 ${r1(dy)})"${smudged ? ' filter="url(#${fid("smudge")})"' : ""}>${svg}</g>`;
    const mr = (e.kind === "part" && !e.sized ? null : markRole.get(e.id)) || (scanOrder.length && st.role === "hi" && scanOrder.includes(e.id) ? "hi" : null);
    if (board && mr) {
      const p = local === Infinity ? 1 : mr === "hi" ? clamp(local / 0.7) : freshRole.has(e.id) || [...freshRole].some((f) => e.id === f + ".grid") ? clamp(local / 0.6) : 1;
      svg += teacherMark(e.id, e.box, mr, p, chalk);
    }
    const tip = tips[e.id] ? `<title>${esc(interpolate(tips[e.id], scope))}</title>` : "";
    parts.push(`<g data-id="${esc(e.id)}">${tip}${svg}</g>`);
    if (selected.has(e.id)) { const [x, y, w, h] = e.box; parts.push(`<rect class="selbox" x="${r1(x - 4)}" y="${r1(y - 4)}" width="${r1(w + 8)}" height="${r1(h + 8)}" rx="6"/>`); }
  }

  // path: flowing highlight + probe
  if (cur.path && cur.path.length) {
    const pts = [];
    for (const sel of cur.path) {
      if (sel === "…" || sel === "...") continue;
      for (const one of expand(sel, scope, ids)) {
        const b = byId.get(one) ? byId.get(one).box : groupBox(one);
        if (b) pts.push([b[0] + b[2] / 2, b[1] + b[3] / 2]);
        else warnings.push(`path ${one} not found`);
      }
    }
    if (pts.length > 1) {
      const u = local === Infinity ? 0 : local;
      const { svg, len } = lineSvg("path", pts, { draw: 1, role: null }, ctx, "flow");
      parts.push(svg.replace('class="flow"', `class="flow" stroke-dashoffset="${r1(-u * 40)}"`));
      if (!reduced && local !== Infinity) {
        let d = (u * 90) % len;
        for (let i = 1; i < pts.length; i++) {
          const seg = Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
          if (d <= seg) { const f = seg ? d / seg : 0; parts.push(`<circle class="probe" r="5" cx="${r1(pts[i - 1][0] + (pts[i][0] - pts[i - 1][0]) * f)}" cy="${r1(pts[i - 1][1] + (pts[i][1] - pts[i - 1][1]) * f)}"/>`); break; }
          d -= seg;
        }
      }
    }
  }

  // caption
  // studio: the card around the figure shows "2/4 caption" and a numbered badge marks the focus
  if (th.badge && !withhold && steps.length) {
    const focus = [...hiSet].map((id) => byId.get(id)).filter((e) => e && e.kind !== "line" && e.kind !== "group" && !(e.owner && hiSet.has(e.owner)));
    if (focus.length) {
      const x0 = Math.min(...focus.map((e) => e.box[0])), x1 = Math.max(...focus.map((e) => e.box[0] + e.box[2])), y0 = Math.min(...focus.map((e) => e.box[1]));
      const cx = (x0 + x1) / 2, cy = Math.max(12, y0 - 14);
      parts.push(`<g class="badge"><path d="M${r1(cx - 5)} ${r1(cy + 7)} L${r1(cx)} ${r1(cy + 14)} L${r1(cx + 5)} ${r1(cy + 7)}" style="fill:var(--hi)"/><circle cx="${r1(cx)}" cy="${r1(cy)}" r="10"/><text x="${r1(cx)}" y="${r1(cy + 0.5)}" text-anchor="middle">${step + 1}</text></g>`);
    }
  }
  const say = cur.say || cur.caption;
  if (say && spec.captions !== false && (th.captions || spec.captions === true)) parts.push(`<text class="cap" x="${W / 2}" y="${th.slots ? (spec.note ? H - 8 : H - 24) : H - 18}" text-anchor="middle">${esc(interpolate(say, scope))}</text>`);

  const back = background(spec, th);
  if (th.slots) {
    if (spec.title && spec.board_title !== false) parts.push(`<text class="title" x="26" y="30">${esc(interpolate(spec.title, scope))}</text>`);
    if (spec.formula) parts.push(`<text class="formula serif" x="26" y="${H - (spec.note ? 58 : 34)}">${esc(interpolate(spec.formula, scope))}</text>`);
    if (spec.note) parts.push(`<text class="foot" x="26" y="${H - 24}">${esc(interpolate(spec.note, scope))}</text>`);
  }
  const content = (th.grain ? `<g filter="url(#${fid("grain")})">${parts.join("")}</g>` : parts.join("")) + (spec.ledge ? boardLedge(spec) : "");
  const cls = ["mv", SCOPE, `theme-${th.base}`, board ? "teacher" : "", th.slots ? "slots" : "", th.hand ? "hand" : "", opts.interactive ? "pick" : ""].filter(Boolean).join(" ");
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" class="${cls}" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}">${styleBlock(th, chalk)}${back}${content}</svg>`;
  const { duration } = tl;
  const visible = [...parts.join("").matchAll(/data-id="([^"]+)"/g)].map((m) => m[1].replace(/&quot;/g, '"').replace(/&amp;/g, "&"));
  return { svg, ids, visible, generate: ctx.generate, boxes: Object.fromEntries(elements.map((e) => [e.id, e.box.map(r1)])), elements: elements.map((e) => ({ id: e.id, kind: e.kind, text: e.text })), warnings, steps: steps.length, duration, step };
}

// ---------------------------------------------------------------- Mantle 黑板: board and chalk ledge
function background(spec, th) {
  const c = th.colors;
  const bgc = (th.background && th.background.color) || c.bg;
  const kind = (th.background && th.background.kind) || th.bg;
  const rounded = kind === "plain" ? "" : ' rx="14"';
  const lines = (step, color, dx = true, dy = true) => {
    let d = "";
    if (dx) for (let x = step; x < W; x += step) d += `M${x} 0V${H}`;
    if (dy) for (let y = step; y < H; y += step) d += `M0 ${y}H${W}`;
    return `<path d="${d}" stroke="${color}" stroke-width="1"/>`;
  };
  switch (kind) {
    case "board": return boardBackground(spec, { bg: bgc });
    case "whiteboard":
      return `<defs><linearGradient id="${fid("wbg")}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#ffffff"/><stop offset=".55" stop-color="${bgc}"/><stop offset="1" stop-color="#eef1f3"/></linearGradient></defs><rect width="${W}" height="${H}"${rounded} fill="url(#${fid("wbg")})" stroke="#c9ced6" stroke-width="3"/>` +
        `<path d="M40 ${H - 30} q140 -18 300 -6" stroke="rgba(34,48,74,.05)" stroke-width="18" fill="none" stroke-linecap="round"/>`;
    case "ruled": {
      let d = "";
      for (let y = 46; y < H; y += 22) d += `M0 ${y}H${W}`;
      return `<rect width="${W}" height="${H}"${rounded} fill="${bgc}"/><path d="${d}" stroke="rgba(53,87,168,.16)" stroke-width="1"/><path d="M52 0V${H}" stroke="rgba(192,57,43,.35)" stroke-width="1.2"/>`;
    }
    case "rice":
      return `<rect width="${W}" height="${H}"${rounded} fill="${bgc}"/><rect width="${W}" height="${H}"${rounded} filter="url(#${fid("slate")})" opacity=".5"/>` +
        `<rect x="${W - 46}" y="16" width="26" height="26" rx="3" fill="none" stroke="${c.hi}" stroke-width="1.6" opacity=".75"/><text x="${W - 33}" y="30" text-anchor="middle" style="font-size:13px;fill:${c.hi}">墨</text>`;
    case "blueprint":
      return `<rect width="${W}" height="${H}"${rounded} fill="${bgc}"/>${lines(12, "rgba(234,243,255,.06)")}${lines(60, "rgba(234,243,255,.16)")}` +
        `<rect x="6" y="6" width="${W - 12}" height="${H - 12}" rx="10" fill="none" stroke="rgba(234,243,255,.35)" stroke-dasharray="2 4"/>`;
    case "grid": return `<rect width="${W}" height="${H}"${rounded} fill="${bgc}"/>${lines(24, "rgba(128,128,128,.12)")}`;
    case "dots": {
      let d = "";
      for (let x = 20; x < W; x += 20) for (let y = 20; y < H; y += 20) d += `M${x} ${y}h0.01`;
      return `<rect width="${W}" height="${H}"${rounded} fill="${bgc}"/><path d="${d}" stroke="rgba(128,128,128,.35)" stroke-width="2" stroke-linecap="round"/>`;
    }
    case "none": return "";
    default: return `<rect width="${W}" height="${H}" fill="${bgc}"/>`;
  }
}
function boardBackground(spec, sk) {
  // deep navy, a faint square grid like graph lines on the board, soft vignette; rounded like product panels
  const g = 24;
  let grid = "";
  for (let x = g; x < W; x += g) grid += `M${x} 0V${H}`;
  for (let y = g; y < H; y += g) grid += `M0 ${y}H${W}`;
  return `<defs><radialGradient id="${fid("bgv")}" cx="50%" cy="42%" r="75%"><stop offset="0" stop-color="#223058"/><stop offset="1" stop-color="${sk.bg}"/></radialGradient></defs>` +
    `<rect width="${W}" height="${H}" rx="14" fill="url(#${fid("bgv")})"/><path d="${grid}" stroke="rgba(238,241,246,.045)" stroke-width="1"/>` +
    `<rect width="${W}" height="${H}" rx="14" filter="url(#${fid("slate")})" opacity=".7"/>`;
}
const STICK = ["hi", "q", "o", "x", "k", "v", "teal"];
function boardLedge(spec) {
  // the chalk ledge along the bottom; its sticks are the figure's legend
  const used = new Set();
  for (const c of spec.components || []) if (c.role) used.add(c.role);
  for (const c of spec.components || []) for (const it of c.items || []) if (it && it.role) used.add(it.role);
  for (const st of spec.steps || []) { if ((st.hi || []).length || st.path || st.scan) used.add("hi"); if ((st.o || []).length) used.add("o"); if ((st.x || []).length) used.add("x"); }
  const names = Object.fromEntries((Array.isArray(spec.legend) ? spec.legend : []).filter((l) => Array.isArray(l)).map(([r, t]) => [r, t]));
  for (const r of Object.keys(names)) used.add(r);
  const roles = STICK.filter((r) => used.has(r)).slice(0, 5);
  let x = W - 18;
  const sticks = roles.map((r, i) => {
    const label = names[r] ? String(names[r]).slice(0, 8) : "";
    const lw = label ? Math.max(18, textWidth(label, 10)) + 6 : 0;
    x -= 26 + lw;
    const rot = r1((hash(r + i) - 0.5) * 8);
    return `<g transform="rotate(${rot} ${r1(x + 11)} ${H - 7})"><rect x="${r1(x)}" y="${H - 9.5}" width="22" height="5" rx="2.2" style="fill:var(--${r})" opacity=".92"/></g>` +
      (label ? `<text x="${r1(x + 26)}" y="${H - 6.5}">${esc(label)}</text>` : "");
  }).join("");
  return `<g class="ledge"><rect x="10" y="${H - 13}" width="${W - 20}" height="9" rx="3" fill="#16201b"/><rect x="10" y="${H - 13}" width="${W - 20}" height="1.2" fill="rgba(233,239,233,.08)"/>` +
    `<rect x="24" y="${H - 11}" width="30" height="6" rx="1.5" fill="#2b3a32"/><rect x="24" y="${H - 11}" width="30" height="2" rx="1" fill="#e9efe9" opacity=".18"/>${sticks}</g>`;
}

// ---------------------------------------------------------------- interaction helpers (0012 §4a)
// The smallest visible element under a point (viewBox coordinates).
export function hitTest(result, x, y) {
  let best = null, area = Infinity;
  for (const e of result.elements) {
    const b = result.boxes[e.id];
    if (!b || !result.visible.includes(e.id)) continue;
    const pad = e.kind === "line" ? 6 : 0;
    if (x >= b[0] - pad && x <= b[0] + b[2] + pad && y >= b[1] - pad && y <= b[1] + b[3] + pad) {
      const a = Math.max(1, b[2] * b[3]);
      if (a < area) { best = e.id; area = a; }
    }
  }
  return best;
}
// Visible elements fully inside a dragged rectangle [x, y, w, h].
export function selectBox(result, rect) {
  const [x, y, w, h] = rect;
  return result.elements.filter((e) => {
    const b = result.boxes[e.id];
    return b && result.visible.includes(e.id) && b[0] >= x && b[1] >= y && b[0] + b[2] <= x + w && b[1] + b[3] <= y + h;
  }).map((e) => e.id);
}
// What a question about the current selection carries: enough for a bot to answer in context.
export function askContext(spec, result, selection, explanation = null, params = {}) {
  const step = result.step;
  const s = (spec.steps || [])[step] || {};
  const comp = (id) => (spec.components || []).find((c) => id === c.id || id.startsWith(c.id + ".") || id.startsWith(c.id + "["));
  return {
    title: spec.title || "",
    step: step + 1,
    steps: (spec.steps || []).length,
    caption: s.say || s.caption || "",
    explain_step: explanation && Array.isArray(explanation.steps) ? explanation.steps[step] || "" : "",
    params,
    selection: selection.map((id) => {
      const e = result.elements.find((x) => x.id === id) || { id, kind: "unknown" };
      const c = comp(id);
      return { id, kind: e.kind, text: e.text || "", component: c ? c.type : null, tip: (spec.tips || {})[id] || "" };
    }),
    anchor: { kind: "visual", step, elements: selection },
  };
}

// Frames at the end of every step (what a contact sheet and reduced motion show).
export function finalFrames(spec, opts = {}) {
  return (spec.steps || []).map((_, k) => render(spec, { ...opts, step: k }));
}
