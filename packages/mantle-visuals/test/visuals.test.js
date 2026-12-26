import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import { deflateSync } from "node:zlib";

import { check, checkStoryboard, summarize } from "../src/check.js";
import { RECIPES, fromRecipe } from "../src/recipes.js";
import { filmSvgs, playerHtml, sheetSvg } from "../src/sheet.js";
import { traceBitmap } from "../src/trace.js";
import { askContext, evaluate, finalFrames, hitTest, render, sanitizeSvg, selectBox, timeline } from "../src/visuals.js";

const load = (name) => JSON.parse(fs.readFileSync(new URL(`../examples/${name}.json`, import.meta.url), "utf8"));
const tree = load("bptree-lookup");

test("render is idempotent: the same moment always gives the same picture", () => {
  for (const t of [0, 0.3, 1.7, 3.3, 5.1, 99]) assert.equal(render(tree, { t }).svg, render(tree, { t }).svg);
  assert.equal(render(tree, { step: 3 }).svg, render(tree, { t: timeline(tree).duration }).svg);
});

test("elements appear in the step that shows them, with their owners", () => {
  const frames = finalFrames(tree);
  assert.ok(frames[0].visible.includes("tree.l0.p0"));
  assert.ok(!frames[0].visible.includes("tree.l1.p0"));
  assert.ok(!frames[0].visible.some((id) => id.startsWith("tree.keys")), "leaf keys wait for the leaf level");
  assert.ok(frames[2].visible.includes("tree.keys[7]"));
  assert.ok(!frames[2].visible.includes("tree.chain"));
  assert.ok(frames[3].visible.includes("tree.chain"));
});

test("parameters move the highlight (child / leaf / key functions)", () => {
  const at15 = render(tree, { step: 2, params: { lo: 15 } }).svg;
  const at28 = render(tree, { step: 2, params: { lo: 28 } }).svg;
  assert.notEqual(at15, at28);
  assert.match(render(tree, { step: 0, params: { lo: 28 } }).svg, /WHERE id = 28/);
});

test("reduced motion shows the final frame of the step, without the probe", () => {
  const r = render(tree, { t: 4.0, reduced: true });
  assert.ok(!r.svg.includes('class="probe"'));
  assert.equal(r.svg, render(tree, { step: r.step, reduced: true }).svg);
});

test("withhold hides a step's answer cues while an in-figure question is open", () => {
  const open = render(tree, { step: 1, withhold: 1 }).svg;
  const shown = render(tree, { step: 1 }).svg;
  const hi = /class="[^"]*\br-hi\b/;
  assert.ok(!open.includes('class="flow"') && shown.includes('class="flow"'));
  assert.ok(!hi.test(open) && hi.test(shown));
});

test("expressions are parsed, never evaluated as code", () => {
  const scope = { vars: { lo: 15 }, fns: { double: (x) => x * 2 } };
  assert.equal(evaluate("lo + 1", scope), 16);
  assert.equal(evaluate("lo > 10 ? double(lo) : 0", scope), 30);
  assert.throws(() => evaluate("constructor.constructor('x')()", scope));
  assert.throws(() => evaluate("process.exit(1)", scope));
  assert.throws(() => evaluate("lo; 1", scope));
});

test("sanitizeSvg keeps drawing and animation, drops scripts, events and external references", () => {
  const dirty = '<svg viewBox="0 0 10 10"><script>alert(1)</script><foreignObject><div/></foreignObject><circle onload="x()" r="2" style="fill:url(http://e/x)"><animate attributeName="r" values="1;3" dur="1s"/></circle><a href="https://e"><text>t</text></a><use href="#c"/><image href="asset:1"/><image href="javascript:alert(1)"/></svg>';
  const clean = sanitizeSvg(dirty);
  for (const bad of ["<script", "foreignObject", "onload", "https://e", "http://e", "javascript:"]) assert.ok(!clean.includes(bad), bad);
  for (const good of ["<animate", 'href="#c"', 'href="asset:1"', "<circle"]) assert.ok(clean.includes(good), good);
});

test("free-form material renders inside steps", () => {
  const spec = load("freeform-svg");
  assert.equal(summarize(check(spec)).ok, true);
  assert.match(render(spec, { step: 0 }).svg, /animateMotion/);
  const img = { components: [{ id: "pic", type: "image", src: "asset:42", alt: "袋鼠" }], steps: [{ say: "图", show: ["pic"] }] };
  assert.match(render(img, { step: 0, resolveAsset: (s) => `/files/${s.slice(6)}` }).svg, /href="\/files\/42"/);
  assert.equal(check({ ...img, components: [{ id: "pic", type: "image", src: "https://x/y.png" }] }).find((i) => i.code === "image_src").level, "error");
});

test("check: examples pass; mistakes come with a path and a hint", () => {
  for (const name of ["bptree-lookup", "rejection-sampling", "attention-scaling", "freeform-svg"]) {
    const exp = fs.existsSync(new URL(`../examples/${name}.explain.json`, import.meta.url)) ? load(`${name}.explain`) : null;
    assert.equal(summarize(check(load(name), exp)).ok, true, name);
  }
  const bad = structuredClone(tree);
  bad.steps[1].hi = ["tree.l9.p0"];
  bad.components.push({ id: "z", type: "label", text: "这是一段写满结论的很长很长的板上解释" });
  const issues = check(bad, { what: "x", steps: ["a"] });
  const missing = issues.find((i) => i.code === "missing_id");
  assert.equal(missing.path, "steps[1].hi[0]");
  assert.match(missing.hint, /tree\./);
  assert.ok(issues.some((i) => i.code === "board_prose" && i.level === "warn"));
  assert.ok(issues.some((i) => i.code === "steps_mismatch"));
  assert.ok(issues.some((i) => i.code === "explanation"));
});

test("check: in-figure questions must name existing answers", () => {
  const bad = structuredClone(tree);
  bad.steps[1].ask = { q: "哪一页？", answer: ["tree.nope"] };
  const issues = check(bad);
  assert.ok(issues.some((i) => i.path === "steps[1].ask.answer[0]" && i.level === "error"));
  assert.ok(issues.some((i) => i.code === "ask_explain"));
});

test("check: references are verified at parameter extremes too", () => {
  const spec = structuredClone(tree);
  spec.steps[2].o = ["tree.keys[{lo}]"]; // index = the value itself: out of range at max
  assert.ok(check(spec).some((i) => i.code === "missing_id" && i.message.includes("30")));
});

test("storyboard: structure is checked before drawing", () => {
  assert.equal(summarize(checkStoryboard({ idea: "B+ 树为什么快", story: "查字典", recipe: "treeLookup", steps: [{ say: "a", show: ["x"] }, { say: "b", show: ["y"] }] })).ok, true);
  const s = checkStoryboard({ steps: [{ say: "only one" }] });
  assert.ok(s.some((i) => i.code === "idea") && s.some((i) => i.code === "steps") && s.some((i) => i.code === "story"));
});

test("every recipe expands to a spec that passes the checks", () => {
  const data = {
    compare: { title: "两种做法", left: { title: "逐个", items: ["a", "b"], value: 10, metric: "耗时" }, right: { title: "并行", items: ["a", "b"], value: 3, metric: "耗时" }, verdict: "并行快 3 倍" },
    pipeline: { items: ["读", "算", "写"], result: "完成" },
    treeLookup: { levels: tree.components[0].levels },
    checkEach: { items: ["猫", "狗"], probs: [0.4, 0.6], keep: [false, true] },
    overwrite: { start: 10, writes: [9, 9], want: 8 },
    states: { items: ["就绪", "运行", "等待"], moves: [{ to: 0, label: "P1", say: "进程先排队。" }, { to: 1, say: "轮到它，开始运行。" }, { to: 2, say: "它要读磁盘，让出 CPU。" }] },
    transfer: { places: [{ name: "磁盘", value: "余额 100" }, { name: "内存" }, { name: "日志" }], hops: [{ from: 0, to: 1, text: "余额 100", say: "先读进内存。" }, { from: 1, to: 2, text: "100 → 80", say: "修改写进日志。" }, { from: 2, to: 0, text: "余额 80", say: "照日志写回磁盘。" }] },
    substitute: { terms: [{ text: "(" }, { text: "Q·K", value: 6 }, { text: ")" }, { text: "÷" }, { text: "√d", value: 2 }], result: { text: "= 3" } },
    curve: { expr: "(x - 3) * (x - 3) + 1", x: [0, 6], y: [0, 10], label: "损失", stops: [{ x: 0.4, say: "从左边出发。", label: "起点" }, { x: 1.6, say: "往低处走一步。", label: "第 1 步" }, { x: 2.8, say: "接近谷底。", label: "第 2 步" }] },
    zoom: { parts: ["页头", "行数据", "页目录"], focus: 1, inside: ["隐藏列", "主键 15", "余额 80"] },
    swap: { items: [5, 2, 8], swaps: [{ a: 0, b: 1, say: "5 比 2 大，交换。" }], done: "排好了。" },
    accumulate: { items: [{ label: "读", value: 3 }, { label: "算", value: 5 }, { label: "写", value: 2 }], unit: "ms" },
  };
  for (const name of Object.keys(RECIPES)) {
    const spec = fromRecipe(name, data[name]);
    const issues = check(spec);
    if (process.env.RECIPES_OUT) fs.writeFileSync(`${process.env.RECIPES_OUT}/${name}.json`, JSON.stringify(spec));
    if (!["compare", "pipeline", "treeLookup", "checkEach"].includes(name)) assert.deepEqual(issues, [], name);
    assert.equal(summarize(issues).ok, true, `${name}: ${JSON.stringify(issues.filter((i) => i.level === "error"))}`);
  }
});

test("interaction helpers: hit test, box select, ask context", () => {
  const r = render(tree, { step: 2 });
  const b = r.boxes["tree.keys[7]"];
  assert.equal(hitTest(r, b[0] + b[2] / 2, b[1] + b[3] / 2), "tree.keys[7]");
  assert.equal(hitTest(r, 5, 5), null);
  assert.ok(selectBox(r, [b[0] - 60, b[1] - 10, 200, 60]).includes("tree.keys[7]"));
  const ctx = askContext(tree, r, ["tree.keys[7]"], null, { lo: 15 });
  assert.equal(ctx.step, 3);
  assert.equal(ctx.selection[0].text, "13");
  assert.deepEqual(ctx.anchor, { kind: "visual", step: 2, elements: ["tree.keys[7]"] });
  const hidden = render(tree, { step: 0 });
  assert.equal(hitTest(hidden, b[0] + b[2] / 2, b[1] + b[3] / 2), null, "elements not shown yet cannot be picked");
});

test("contact sheet and player are self-contained", () => {
  const sheet = sheetSvg(tree);
  const frames = [...sheet.matchAll(/<svg class="mv (m[a-z0-9]+)[^"]*"/g)].map((m) => m[1]);
  assert.equal(frames.length, 4);
  // The style of a frame only reaches it through its scope. Without it every shape is black.
  for (const scope of frames) assert.ok(sheet.includes(`.mv.${scope} .s{`), "each frame carries the class its style asks for");
  const html = playerHtml(tree, fs.readFileSync(new URL("../src/visuals.js", import.meta.url), "utf8"));
  assert.match(html, /Content-Security-Policy/);
  assert.ok(!/<script[^>]+src=/.test(html), "no external scripts");
  assert.ok(!/^export /m.test(html.split("<script>")[1]), "library inlined without module syntax");
});

test("trace turns a picture into bitmap rows", () => {
  // 8x8 RGBA PNG: opaque square in the middle on transparency
  const w = 8, h = 8, rows = [];
  for (let y = 0; y < h; y++) { const line = [0]; for (let x = 0; x < w; x++) { const ink = x >= 2 && x < 6 && y >= 2 && y < 6; line.push(0, 0, 0, ink ? 255 : 0); } rows.push(Buffer.from(line)); }
  const chunk = (type, data) => { const len = Buffer.alloc(4); len.writeUInt32BE(data.length); return Buffer.concat([len, Buffer.from(type), data, Buffer.alloc(4)]); };
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 6;
  const png = Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk("IHDR", ihdr), chunk("IDAT", deflateSync(Buffer.concat(rows))), chunk("IEND", Buffer.alloc(0))]);
  assert.deepEqual(traceBitmap(png, { size: 8 }), ["........", "........", "..XXXX..", "..XXXX..", "..XXXX..", "..XXXX..", "........", "........"]);
});

import { STYLES, theme } from "../src/visuals.js";

test("styles: six built-ins render differently, custom themes override, each figure scopes its CSS", () => {
  const spec = load("attention-board");
  const svgs = STYLES.map((s) => render({ ...spec, skin: s }, { step: 4 }).svg);
  assert.equal(new Set(svgs).size, STYLES.length);
  const scopes = svgs.map((s) => s.match(/class="mv (m[a-z0-9]+)/)[1]);
  assert.equal(new Set(scopes).size, STYLES.length, "each style gets its own scope");
  for (const s of svgs) {
    const scope = s.match(/class="mv (m[a-z0-9]+)/)[1];
    const css = s.match(/<style>([\s\S]*?)<\/style>/)[1];
    assert.ok(!/(^|\})\.mv[\s{]/.test(css.replace(new RegExp(`\\.mv\\.${scope}`, "g"), "")), "no unscoped selectors");
    for (const m of s.matchAll(/url\(#([\w-]+)\)/g)) assert.ok(m[1].endsWith(scope) || m[1].includes("--"), `filter id ${m[1]} is scoped`);
  }
  const custom = render({ ...spec, theme: { base: "notebook", colors: { hi: "#ff00aa" }, background: { kind: "dots" } } }, { step: 1 }).svg;
  assert.match(custom, /--hi:#ff00aa/);
  assert.equal(theme("ink").marks, "teacher");
  assert.equal(theme("nope").base, "paper");
  assert.equal(theme("x", { base: "chalk", colors: { hi: "red;}</style><script>" } }).colors.hi, theme("chalk").colors.hi, "unsafe colours are ignored");
});

test("agent SVG parts take part in steps, marks and picking", () => {
  const spec = load("freeform-parts");
  const first = render(spec, { step: 0 });
  assert.ok(first.ids.includes("cell.nucleus"));
  assert.match(first.svg, /id="cell--nucleus"[^>]*style="opacity:0"/, "not shown yet");
  const second = render(spec, { step: 1 });
  assert.ok(second.visible.includes("cell.nucleus"));
  assert.match(second.svg, /class="mark" style="stroke:var\(--hi\)"/, "teacher circle on a sized part");
  const flat = render({ ...spec, skin: "paper" }, { step: 1 });
  assert.match(flat.svg, /fill-opacity:\.12;stroke:var\(--hi\)/, "flat styles outline the part");
  const b = second.boxes["cell.nucleus"];
  assert.equal(hitTest(second, b[0] + b[2] / 2, b[1] + b[3] / 2), "cell.nucleus");
  assert.equal(summarize(check(spec)).ok, true);
});

test("generated images: prompts are listed for generation; hotspots join steps", () => {
  const spec = load("generated-image");
  const r = render(spec, { step: 3 });
  assert.equal(r.generate[0].id, "scene");
  assert.match(r.generate[0].prompt, /路由器/);
  assert.ok(r.ids.includes("scene.dc"));
  assert.ok(check(spec).some((i) => i.code === "needs_generation" && i.level === "warn"));
  assert.ok(check({ components: [{ id: "a", type: "image" }], steps: [{ say: "x", show: ["a"] }] }).some((i) => i.code === "image_empty" && i.level === "error"));
  const done = { ...spec, components: [{ ...spec.components[0], src: "asset:7" }] };
  assert.equal(render(done, { step: 0, resolveAsset: (s) => "/f/" + s.slice(6) }).generate.length, 0);
});

import { activeCues, audioKey, estimate, narration, speakable, voiceTimeline } from "../src/voice.js";

test("narration: text made speakable, timeline waits for the voice, cache keys are stable", () => {
  assert.equal(speakable("QKᵀ / √dₖ → softmax"), "QK 转置 / 根号 d k ，然后， softmax");
  assert.equal(speakable("[[tree.keys[7]|13]] × 2"), "13 乘 2");
  const spec = load("attention-board");
  const lines = narration(spec);
  assert.equal(lines.length, spec.steps.length);
  assert.equal(lines[2].cues[0].word, "除以");
  assert.ok(lines[2].cues[0].char > 0);
  const tl = voiceTimeline(spec, lines);
  assert.ok(tl.duration > timeline(spec).duration, "narrated figures run longer than silent ones");
  tl.lengths.forEach((len, k) => assert.ok(len >= lines[k].seconds / tl.rates[k], "a step lasts at least as long as its line"));
  tl.rates.forEach((r) => assert.ok(r >= 1 && r <= 1.12));
  assert.equal(audioKey("同一句话", "v", 1), audioKey("同一句话", "v", 1));
  assert.notEqual(audioKey("同一句话", "v", 1), audioKey("同一句话", "v", 1.2));
  assert.ok(estimate("一二三四五六七八九十") > 1.5);
  assert.deepEqual(activeCues(lines[2], 0).length, 0);
  assert.equal(activeCues(lines[2], 999).length, 1);
});

test("cues: things appear and get circled only when the voice reaches the word", () => {
  const spec = load("attention-board");
  const lines = narration(spec);
  const tl = voiceTimeline(spec, lines);
  const at = tl.starts[4] + 0.5;
  const before = render(spec, { t: at, starts: tl.starts, duration: tl.duration, cues: [] });
  const after = render(spec, { t: at, starts: tl.starts, duration: tl.duration, cues: [0] });
  const teal = /class="mark" style="stroke:var\(--o\)"/;
  assert.ok(!teal.test(before.svg) && teal.test(after.svg), "output framed when 输出 is spoken");
  const silentEnd = render(spec, { step: 4 });
  assert.ok(teal.test(silentEnd.svg), "without a voice, cues have all fired by the end of the step");
  const bad = structuredClone(spec);
  bad.steps[2].cues = [{ word: "不存在的词", hi: ["scale"] }];
  assert.ok(check(bad).some((i) => i.code === "cue_word"));
});

const two = (step, more = {}) => ({
  components: [
    { id: "a", type: "box", text: "甲", at: [40, 40, 80, 40] },
    { id: "b", type: "box", text: "{step < 2 ? 10 : 9}", at: [440, 240, 80, 40] },
    { id: "n", type: "box", text: "{step < 2 ? 0 : 100}", at: [240, 40, 80, 40] },
    { id: "link", type: "arrow", from: "a", to: "b" },
  ],
  steps: [{ say: "先看。" }, { say: "再看。", ...step }, { say: "最后。" }], ...more,
});
const START = timeline(two({})).starts[1];
const textOf = (r, id) => r.svg.match(new RegExp(`data-id="${id}"[\\s\\S]*?>([^<>]+)</text>`))[1];

test("move: glides, stays there, takes its arrows along", () => {
  const spec = two({ move: [{ id: "a", to: [320, 180] }] });
  const x = (o) => render(spec, o).boxes.a[0];
  assert.equal(x({ step: 0 }), 40);
  const mid = x({ t: START + 0.45 });
  assert.ok(mid > 60 && mid < 260, `half way: ${mid}`);
  assert.equal(x({ step: 1 }), 280);
  assert.equal(x({ step: 2 }), 280, "a later step does not put it back");
  assert.notDeepEqual(render(spec, { step: 0 }).boxes.link, render(spec, { step: 1 }).boxes.link);
  assert.equal(render(spec, { step: 1, reduced: true }).boxes.a[0], 280);
  const picked = render(spec, { step: 1 });
  assert.equal(hitTest(picked, 320, 180), "a");
});

test("send: the value travels, and what it changes changes on arrival", () => {
  const spec = two({ send: [{ from: "a", to: "b", text: "9" }], x: ["b"] });
  const at = (dt) => render(spec, { t: START + dt });
  assert.match(at(0.7).svg, /class="sent"/);
  assert.equal(textOf(at(0.7), "b"), "10", "still the old value under way");
  assert.ok(!/data-id="b">[^]*?r-x/.test(at(0.7).svg.split('data-id="n"')[0].split('data-id="b"')[1] || ""));
  assert.equal(textOf(at(2.5), "b"), "9");
  const still = render(spec, { step: 1 }).svg;
  assert.ok(still.includes('class="trail"') && !still.includes('class="sent"'), "a still picture keeps the trail only");
  const asked = render(spec, { step: 1, withhold: 1 }).svg;
  assert.ok(!asked.includes('class="trail"'), "an open question does not give it away");
});

test("values: a long way is counted through, a small step turns over", () => {
  const spec = two({});
  const n = Number(textOf(render(spec, { t: START + 0.6 }), "n"));
  assert.ok(n > 0 && n < 100, String(n));
  assert.equal(textOf(render(spec, { step: 1 }), "n"), "100");
  assert.equal(evaluate("step < 2 ? '空' : 'v2'", { vars: { step: 1 } }), "空");
  assert.throws(() => evaluate("'<b>'", { vars: {} }));
});

test("hide and morph take things away until they are shown again", () => {
  const spec = two({ hide: ["a"] });
  spec.steps[2].show = ["a"];
  assert.ok(!render(spec, { step: 1 }).visible.includes("a"));
  assert.ok(render(spec, { t: START + 0.1 }).visible.includes("a"), "it fades, it does not vanish");
  spec.steps[2].show = ["a"]; spec.steps[0].show = ["a"];
  assert.ok(render(spec, { step: 2 }).visible.includes("a"));
  const turn = two({ morph: [{ from: "a", to: "n" }] });
  assert.ok(!render(turn, { step: 0 }).visible.includes("n"));
  const both = render(turn, { t: START + 0.45 }).visible;
  assert.ok(both.includes("a") && both.includes("n"));
  assert.ok(!render(turn, { step: 1 }).visible.includes("a"));
});

test("camera: boxes follow, so picking still works; titles stay put", () => {
  const spec = two({ camera: "b" });
  const r = render(spec, { step: 1 }), b = r.boxes.b;
  assert.ok(b[2] > 100);
  assert.equal(hitTest(r, b[0] + b[2] / 2, b[1] + b[3] / 2), "b");
  assert.equal(render(spec, { step: 1, camera: false }).boxes.b[2], 80);
  assert.ok(check(spec).some((i) => i.code === "final_camera"));
  spec.steps[2].camera = "all";
  assert.equal(render(spec, { step: 2 }).boxes.b[2], 80);
});

test("plot: curves follow parameters, points glide, expressions stay data", () => {
  const spec = { params: [{ id: "a", min: 1, max: 3, default: 1 }], components: [{ id: "p", type: "plot", x: [0, 4], y: [0, 16], curves: [{ expr: "a * x", role: "\"><script>" }], points: [{ x: "{step < 2 ? 1 : 3}" }] }], steps: [{ say: "起点" }, { say: "右移" }] };
  const mid = render(spec, { t: timeline(spec).starts[1] + 0.6 }).boxes["p.p0"][0];
  const [x0, x1] = [0, 1].map((step) => render(spec, { step }).boxes["p.p0"][0]);
  assert.ok(x0 < mid && mid < x1);
  assert.notDeepEqual(render(spec, { step: 0 }).boxes["p.c0"], render(spec, { step: 0, params: { a: 3 } }).boxes["p.c0"]);
  assert.ok(!render(spec, { step: 0 }).svg.includes("<script"));
  spec.components[0].curves[0].expr = "alert(1)";
  assert.ok(check(spec).some((i) => i.level === "error"));
});

test("check: motion needs both ends, and the picture has to do what the caption says", () => {
  const codes = (step, more) => check(two(step, more)).map((i) => `${i.code}:${i.path}`);
  assert.ok(codes({ send: [{ from: "a", to: "zz" }] }).includes("missing_id:steps[1].send[0].to"));
  assert.ok(codes({ move: [["a", "b"]] }).includes("motion:steps[1].move[0]"));
  assert.ok(codes({ camera: 3 }).includes("motion:steps[1].camera"));
  const flat = two({ say: "A 把 9 写回表里。", hi: ["a"] });
  flat.components = [flat.components[0]];
  assert.ok(check(flat).some((i) => i.code === "told_not_shown" && i.path === "steps[1]"));
  assert.ok(check(flat).some((i) => i.code === "no_change" && i.path === "steps[2]"));
  const slides = { components: [0, 1, 2, 3].map((i) => ({ id: `b${i}`, type: "box", text: "x", at: [20 + 100 * i, 40, 80, 40] })), steps: [0, 1, 2, 3].map((i) => ({ say: "看", show: [`b${i}`] })) };
  assert.ok(check(slides).some((i) => i.code === "slideshow"));
  const stacked = two({ move: [{ id: "a", to: "n" }] });
  assert.ok(check(stacked).some((i) => i.code === "overlap" && i.level === "warn"));
  const wide = { components: [{ id: "t", type: "tokens", items: ["{step < 2 ? 1 : 1000000000}", "尾"] }], steps: [{ say: "一" }, { say: "二" }] };
  assert.ok(check(wide).some((i) => i.code === "jump"));
});

test("check: a figure starts from a storyboard with one beat for each step", () => {
  const about = { what: "a", legend: [["q", "a"]], steps: ["1", "2", "3"], myths: ["a", "b"], remember: "a", quiz: { q: "a", a: "b" } };
  const beat = { who: "甲", does: "走", change: "位置" };
  const of = (story) => check(two({}, { story }), about).filter((i) => i.code.startsWith("story")).map((i) => i.code);
  assert.deepEqual(of(undefined), ["story"]);
  assert.deepEqual(of({ idea: "a", example: "b", beats: [beat] }), ["story_steps"]);
  assert.deepEqual(of({ idea: "a", example: "b", beats: [beat, beat, beat] }), []);
  assert.ok(check(two({}), about).every((i) => i.code !== "story" || i.level === "warn"));
});

test("film: every step settled, and the moment it moves", () => {
  const pages = filmSvgs(two({ move: [{ id: "a", to: [320, 180] }] }));
  assert.equal(pages.length, 1);
  assert.equal((pages[0].match(/<svg class="mv /g) || []).length, 4);
  assert.match(pages[0], /第 2 步 · 过程中/);
});

test("the player is one script: its names and the renderer's do not collide", () => {
  const src = (n) => fs.readFileSync(new URL(`../src/${n}.js`, import.meta.url), "utf8");
  const html = playerHtml(tree, src("visuals"), { voiceSource: src("voice") });
  assert.doesNotThrow(() => new Function(html.split("<script>")[1].split("</script>")[0]));
});

test("the step number stands at something, never in the empty space between two", () => {
  const box = (id, at) => ({ id, type: "box", text: id, at });
  const far = { skin: "studio", components: [box("a", [40, 60, 100, 40]), box("b", [480, 260, 100, 40])], steps: [{ say: "甲", hi: ["a", "b"] }] };
  const [, x, y] = render(far, { step: 0 }).svg.match(/class="badge">.*?<circle cx="([\d.]+)" cy="([\d.]+)"/);
  assert.ok(Math.abs(x - 90) < 70 && Math.abs(y - 60) < 30, `${x},${y}`);
});

test("a point that travels leaves its way behind, and a route does not cross out the words it links", () => {
  const plot = { skin: "studio", components: [{ id: "p", type: "plot", x: [0, 4], y: [0, 16], curves: [{ expr: "x*x" }], points: [{ x: "{step}" }] }], steps: [{ say: "甲" }, { say: "乙" }, { say: "丙" }] };
  const dots = (step, spec = plot) => (render(spec, { step }).svg.match(/r="3.5"/g) || []).length;
  assert.deepEqual([dots(0), dots(1), dots(2)], [0, 1, 2]);
  const bare = structuredClone(plot); bare.components[0].points[0].trail = false;
  assert.equal(dots(2, bare), 0);
  const box = (id, x) => ({ id, type: "box", text: id, at: [x, 100, 100, 40] });
  const linked = render({ skin: "studio", components: [box("a", 40), box("b", 300)], steps: [{ say: "甲", path: ["a", "b"] }] }, { step: 0 }).svg;
  const route = linked.match(/<path class="flow"[^>]*>/)[0].match(/M([\d.]+) [\d.]+ L([\d.]+)/);
  assert.ok(Number(route[1]) >= 138 && Number(route[2]) <= 302, String(route));
});

test("a drawing written with single quotes has its parts, frame and text like any other", () => {
  const drawn = (q) => ({ skin: "studio", components: [{ id: "pic", type: "svg", at: [20, 20, 600, 320], parts: { page: [10, 10, 80, 40] }, markup: `<svg viewBox="0 0 600 320"><g id="page"><rect x="10" y="10" width="80" height="40"/><text x="590" y="30" font-size="14">it's a long way</text></g></svg>`.replace(/="([^"]*)"/g, `=${q}$1${q}`) }], steps: [{ say: "甲", show: ["pic"] }, { say: "乙", show: ["pic.page"] }] });
  const one = drawn("'"), two = drawn('"');
  assert.ok(one.components[0].markup.includes("id='page'"));
  for (const step of [0, 1]) assert.equal(render(one, { step }).svg, render(two, { step }).svg);
  assert.notEqual(render(one, { step: 0 }).svg, render(one, { step: 1 }).svg);
  const codes = (spec) => check(spec).map((i) => i.code);
  assert.deepEqual(codes(one), codes(two));
  assert.ok(codes(one).includes("svg_text_out") && !codes(one).includes("missing_id"));
});
