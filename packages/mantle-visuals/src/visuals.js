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
export const ROLES = ["q", "k", "v", "o", "hi", "x", "mut", "fg", "surface", "line", "teal"];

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
    q: "#3b6fd8", k: "#d0882f", v: "#3c9a63", o: "#1f8f5f", hi: "#e3a21a", x: "#d1453b", teal: "#1f9e9a",
    font: "ui-sans-serif, system-ui, -apple-system, 'PingFang SC', 'Noto Sans CJK SC', sans-serif", stroke: 1.6,
  },
  chalk: {
    bg: "#12291d", fg: "#f5f4ef", surface: "rgba(245,244,239,.05)", line: "rgba(245,244,239,.55)", mut: "rgba(245,244,239,.35)",
    q: "#8fb8ff", k: "#ffc98a", v: "#9fe3b4", o: "#a6f0c6", hi: "#ffe27a", x: "#ff9a8f", teal: "#8de3df",
    font: "'LXGW WenKai', 'Kalam', 'Patrick Hand', 'Kaiti SC', 'STKaiti', cursive", stroke: 2.2,
  },
};
const CHALK = { tidy: { scale: 1.2, p: 0.35, tilt: 0.4 }, rough: { scale: 2.4, p: 0.65, tilt: 0.9 }, shaky: { scale: 3.6, p: 0.9, tilt: 1.4 } };

function styleBlock(skinName, chalk) {
  const s = SKINS[skinName] || SKINS.paper;
  const vars = ROLES.map((r) => `--${r}:${s[r] || s.fg}`).join(";");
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
    `.mv.pick [data-id]{cursor:pointer}.mv.pick [data-id]:hover>*{opacity:.85}</style>` +
    (skinName === "chalk" ? chalkDefs(chalk) : "");
}
function chalkDefs(level) {
  const c = CHALK[level] || CHALK.tidy;
  return `<defs>${[1, 2, 3].map((n) => `<filter id="slip${n}" filterUnits="userSpaceOnUse" x="0" y="0" width="${W}" height="${H}"><feTurbulence type="fractalNoise" baseFrequency="${0.02 * n}" numOctaves="2" seed="${n * 7}"/><feDisplacementMap in="SourceGraphic" scale="${r1(c.scale * n * 0.7)}"/></filter>`).join("")}</defs>`;
}
function chalkAttr(id, length, skin, level) {
  if (skin !== "chalk") return "";
  const c = CHALK[level] || CHALK.tidy;
  const h = hash(id);
  const p = clamp(c.p * (0.4 + Math.min(length, 400) / 400));
  const filt = h < p ? ` filter="url(#slip${1 + Math.floor(hash(id + "f") * 3)})"` : "";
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
function boxSvg(e, st, text, ctx, opts = {}) {
  const [x, y, w, h] = e.box;
  const rx = opts.rx ?? 6;
  const fillRole = opts.fill ? ` style="fill:var(--${opts.fill});fill-opacity:${opts.fillOpacity ?? 0.18}"` : "";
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
  if (arrow && pts.length > 1 && st.draw > 0.85) {
    const [a, b] = [pts[pts.length - 2], pts[pts.length - 1]];
    const ang = Math.atan2(b[1] - a[1], b[0] - a[0]);
    const p1 = [b[0] - 9 * Math.cos(ang - 0.45), b[1] - 9 * Math.sin(ang - 0.45)];
    const p2 = [b[0] - 9 * Math.cos(ang + 0.45), b[1] - 9 * Math.sin(ang + 0.45)];
    s += `<path class="${cls}${roleClass(st)}" d="M${r1(p1[0])} ${r1(p1[1])} L${r1(b[0])} ${r1(b[1])} L${r1(p2[0])} ${r1(p2[1])}"/>`;
  }
  return { svg: s, len };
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

// ---------------------------------------------------------------- components
const COMPONENTS = {
  label(c, b, scope) {
    const text = interpolate(c.text ?? "", scope);
    const size = c.size || 14;
    const anchor = c.align === "center" ? "middle" : c.align === "right" ? "end" : "start";
    const x = c.align === "center" ? b[0] + b[2] / 2 : c.align === "right" ? b[0] + b[2] : b[0];
    const w = textWidth(text, size);
    const box = [anchor === "middle" ? x - w / 2 : anchor === "end" ? x - w : x, b[1] + b[3] / 2 - size / 2, w, size];
    return [el(c.id, "text", box, (st) => `<text class="${roleClass(st).trim()}${c.caption ? " cap" : ""}" x="${r1(x)}" y="${r1(b[1] + b[3] / 2)}" text-anchor="${anchor}" style="font-size:${size}px">${esc(text)}</text>`, { len: w, text })];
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
    return [el(c.id, "shape", b, (st) => `<g transform="translate(${r1(ox)} ${r1(oy)}) scale(${r1(s * 100) / 100})"><path class="ln${roleClass(st)}" d="${d || ""}" style="stroke:var(--fg);stroke-width:${r1(3 / Math.max(s, 0.3))}"${dash(st, 300)}${chalkAttr(c.id, 300, ctx.skin, ctx.chalk)}/></g>` + (label ? `<text x="${r1(b[0] + b[2] / 2)}" y="${r1(b[1] + b[3] - 4)}" text-anchor="middle" style="font-size:14px">${esc(label)}</text>` : ""), { len: 300 })];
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
    const lw = c.row_labels ? 40 : 0, th = c.col_labels ? 18 : 0;
    const size = Math.min((b[2] - lw) / cols, (b[3] - th) / rows);
    const x0 = b[0] + lw + (b[2] - lw - size * cols) / 2, y0 = b[1] + th + (b[3] - th - size * rows) / 2;
    const flat = vals.flat().map((v) => Number(v) || 0);
    const max = c.max || Math.max(1e-9, ...flat.map(Math.abs)); // share `max` across panels to keep one scale
    const out = [];
    for (let r = 0; r < rows; r++) for (let q = 0; q < cols; q++) {
      const v = vals[r] ? vals[r][q] : "";
      out.push(el(`${c.id}.r${r}c${q}`, "shape", [x0 + q * size, y0 + r * size, size, size], (st, e) => boxSvg(e, st, heat || c.show_values === false ? "" : String(v ?? ""), ctx, { rx: 2, fill: c.role || "q", fillOpacity: heat ? (0.08 + 0.8 * Math.abs(Number(v) || 0) / max) * st.grow : 0.06 }), { text: String(v ?? "") }));
    }
    (c.row_labels || []).forEach((t, r) => out.push(el(`${c.id}.row${r}`, "text", [b[0], y0 + r * size, lw - 4, size], (st) => `<text class="${roleClass(st).trim()}" x="${r1(b[0] + lw - 6)}" y="${r1(y0 + r * size + size / 2)}" text-anchor="end" style="font-size:12px">${esc(t)}</text>`, { text: t })));
    (c.col_labels || []).forEach((t, q) => out.push(el(`${c.id}.col${q}`, "text", [x0 + q * size, b[1], size, th], (st) => `<text class="${roleClass(st).trim()}" x="${r1(x0 + q * size + size / 2)}" y="${r1(y0 - 9)}" text-anchor="middle" style="font-size:12px">${esc(t)}</text>`, { text: t })));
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
    let keyIndex = 0;
    levels.forEach((pages, l) => {
      const n = pages.length;
      const pw = Math.min(110, (b[2] - (n - 1) * 8) / n);
      const total = pw * n + 8 * (n - 1);
      const ph = Math.min(30, rowH - 18);
      const y = b[1] + l * rowH + (rowH - ph) / 2;
      centers[l] = [];
      out.push(el(`${c.id}.l${l}`, "group", [b[0] + (b[2] - total) / 2, y, total, ph], () => ""));
      pages.forEach((keys, p) => {
        const x = b[0] + (b[2] - total) / 2 + p * (pw + 8);
        centers[l][p] = [x + pw / 2, y, y + ph];
        const id = `${c.id}.l${l}.p${p}`;
        out.push(el(id, "shape", [x, y, pw, ph], (st, e) => boxSvg(e, st, "", ctx, { rx: 3 }), {}));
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
      const leaves = centers[L - 1];
      const y = leaves[0][2] + 10;
      const pts = leaves.map((p) => [p[0], y]);
      out.push(el(`${c.id}.chain`, "line", [pts[0][0], y - 2, pts[pts.length - 1][0] - pts[0][0] || 2, 4], (st) => lineSvg(`${c.id}.chain`, pts, st, ctx, "ln", true).svg, { len: pts[pts.length - 1][0] - pts[0][0], ordered: leaves.map((_, p) => `${c.id}.l${L - 1}.p${p}`) }));
    }
    return out;
  },
  lanes(c, b, scope, ctx) {
    const lanes = c.lanes || [];
    const n = lanes.length || 1;
    const lh = b[3] / n;
    const tmax = Math.max(1, ...(c.events || []).map((e) => Number(e.t) || 0));
    const out = [];
    lanes.forEach((name, i) => {
      const y = b[1] + i * lh + lh / 2;
      out.push(el(`${c.id}.${name}`, "line", [b[0] + 70, y - 1, b[2] - 70, 2], (st) => `<text x="${r1(b[0])}" y="${r1(y)}" style="font-size:13px">${esc(name)}</text>` + lineSvg(`${c.id}.${name}`, [[b[0] + 70, y], [b[0] + b[2], y]], st, ctx).svg, { len: b[2] - 70, text: name }));
    });
    (c.events || []).forEach((ev, j) => {
      const i = Math.max(0, lanes.indexOf(ev.lane));
      const x = b[0] + 70 + (b[2] - 90) * (Number(ev.t) || 0) / tmax;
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
    // Agent-made SVG (may contain its own <animate>/<animateTransform>/CSS-free SMIL animation).
    // Drawn into the component box, scaled to fit its own viewBox.
    const raw = sanitizeSvg(c.markup || "");
    const vb = (raw.match(/viewBox\s*=\s*"([^"]+)"/i) || [])[1] || `0 0 ${b[2]} ${b[3]}`;
    const inner = raw.replace(/^[\s\S]*?<svg\b[^>]*>/i, "").replace(/<\/svg>\s*$/i, "");
    return [el(c.id, "shape", b, () => `<svg x="${r1(b[0])}" y="${r1(b[1])}" width="${r1(b[2])}" height="${r1(b[3])}" viewBox="${esc(vb)}" preserveAspectRatio="xMidYMid meet">${inner}</svg>`, { len: 200 })];
  },
  image(c, b, scope, ctx) {
    // A generated or traced picture stored as an asset; the host resolves asset:<id> to a URL.
    const src = String(c.src || "");
    const ok = src.startsWith("asset:") || (ctx.allowData && /^data:image\/(png|webp|jpeg|gif);base64,/.test(src));
    const href = ok ? (ctx.resolve ? ctx.resolve(src) : src) : "";
    const alt = c.alt ? interpolate(c.alt, scope) : "";
    return [el(c.id, "shape", b, () => (href ? `<image href="${esc(href)}" x="${r1(b[0])}" y="${r1(b[1])}" width="${r1(b[2])}" height="${r1(b[3])}" preserveAspectRatio="xMidYMid meet"><title>${esc(alt)}</title></image>` : `<rect class="s" x="${r1(b[0])}" y="${r1(b[1])}" width="${r1(b[2])}" height="${r1(b[3])}" rx="6"/><text x="${r1(b[0] + b[2] / 2)}" y="${r1(b[1] + b[3] / 2)}" text-anchor="middle">${esc(alt || "图片")}</text>`), { len: 0, text: alt })];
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
  const area = [PAD, PAD, W - 2 * PAD, H - 2 * PAD - (spec.captions === false ? 0 : 28)];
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
function stepAt(spec, t) {
  const { starts, duration } = timeline(spec);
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
  const chalk = opts.chalk || spec.chalk || "tidy";
  const ctx = { skin, chalk, resolve: opts.resolveAsset, allowData: !!opts.allowDataImages };
  const selected = new Set(opts.selected || []);
  const tips = spec.tips || {};
  const scope = scopeFor(spec, opts.params || {});
  const boxes = layout(spec);
  const reduced = !!opts.reduced;
  let { step, local } = opts.step !== undefined ? { step: opts.step, local: Infinity } : stepAt(spec, opts.t ?? Infinity);
  if (reduced) local = Infinity;
  // An in-figure question is open on this step: draw it fully but hold back its answer cues.
  const withhold = opts.withhold !== undefined && opts.withhold === step;
  if (withhold) local = Infinity;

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
    const e = el(c.id, "line", [Math.min(p0[0], p1[0]), Math.min(p0[1], p1[1]), Math.abs(p1[0] - p0[0]) || 2, Math.abs(p1[1] - p0[1]) || 2], (st) => lineSvg(c.id, [p0, p1], st, ctx, "ln", true).svg + (label ? `<text x="${r1((p0[0] + p1[0]) / 2)}" y="${r1((p0[1] + p1[1]) / 2 - 10)}" text-anchor="middle" style="font-size:12px">${esc(label)}</text>` : ""), { len: Math.hypot(p1[0] - p0[0], p1[1] - p0[1]), text: label });
    elements.push(e);
    byId.set(e.id, e);
  }
  const ids = elements.map((e) => e.id);

  // when does each element first appear?
  const steps = spec.steps || [];
  const firstShow = new Map();
  steps.forEach((s, k) => {
    for (const sel of s.show || []) for (const one of expand(sel, scope, ids)) {
      for (const e of elements) if (covers(one, e.id) && !firstShow.has(e.id)) firstShow.set(e.id, k);
    }
  });

  // parts named outside their owner's prefix (leaf keys) appear with their owner
  for (const e of elements) if (!firstShow.has(e.id) && e.owner && firstShow.has(e.owner)) firstShow.set(e.id, firstShow.get(e.owner));
  for (const e of elements) if (!firstShow.has(e.id) && e.owner) {
    const ownerShow = [...firstShow.entries()].find(([id]) => covers(id, e.owner));
    if (ownerShow) firstShow.set(e.id, ownerShow[1]);
  }

  // state per element at (step, local)
  const roles = new Map(), dims = new Set(), grows = new Map();
  for (let k = 0; k <= step && k < steps.length; k++) {
    const s = steps[k];
    if (!(withhold && k === step)) for (const role of ["o", "x"]) for (const sel of s[role] || []) for (const one of expand(sel, scope, ids)) for (const e of elements) if (covers(one, e.id, true)) roles.set(e.id, role);
    for (const sel of s.dim || []) for (const one of expand(sel, scope, ids)) for (const e of elements) if (covers(one, e.id, true)) dims.add(e.id);
    for (const sel of s.show || []) for (const one of expand(sel, scope, ids)) for (const e of elements) if (covers(one, e.id)) dims.delete(e.id);
    for (const sel of s.grow || []) for (const one of expand(sel, scope, ids)) for (const e of elements) if (covers(one, e.id)) grows.set(e.id, k);
  }
  const cur = withhold ? { say: (steps[step] || {}).say, caption: (steps[step] || {}).caption } : steps[step] || {};
  const hiSet = new Set();
  for (const sel of cur.hi || []) for (const one of expand(sel, scope, ids)) for (const e of elements) if (covers(one, e.id, true)) hiSet.add(e.id);
  const scanSel = cur.scan ? interpolate(cur.scan, scope) : null;
  let scanOrder = [];
  if (scanSel) {
    const base = byId.get(scanSel);
    scanOrder = base && base.ordered ? base.ordered : ids.filter((id) => covers(scanSel, id) && id !== scanSel);
    if (!scanOrder.length) warnings.push(`scan ${scanSel} has no members`);
  }

  const parts = [];
  for (const e of elements) {
    const first = firstShow.has(e.id) ? firstShow.get(e.id) : -1;
    if (first > step) continue;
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
    if (opacity < 1 || dy) svg = `<g opacity="${r1(opacity * 100) / 100}" transform="translate(0 ${r1(dy)})">${svg}</g>`;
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
  const say = cur.say || cur.caption;
  if (say && spec.captions !== false) parts.push(`<text class="cap" x="${W / 2}" y="${H - 18}" text-anchor="middle">${esc(interpolate(say, scope))}</text>`);

  const sk = SKINS[skin] || SKINS.paper;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" class="mv${opts.interactive ? " pick" : ""}" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}">${styleBlock(skin, chalk)}<rect width="${W}" height="${H}" fill="${sk.bg}"/>${parts.join("")}</svg>`;
  const { duration } = timeline(spec);
  const visible = [...parts.join("").matchAll(/data-id="([^"]+)"/g)].map((m) => m[1].replace(/&quot;/g, '"').replace(/&amp;/g, "&"));
  return { svg, ids, visible, boxes: Object.fromEntries(elements.map((e) => [e.id, e.box.map(r1)])), elements: elements.map((e) => ({ id: e.id, kind: e.kind, text: e.text })), warnings, steps: steps.length, duration, step };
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
