import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import { deflateSync } from "node:zlib";

import { check, checkStoryboard, summarize } from "../src/check.js";
import { RECIPES, fromRecipe } from "../src/recipes.js";
import { playerHtml, sheetSvg } from "../src/sheet.js";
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
  };
  for (const name of Object.keys(RECIPES)) {
    const issues = check(fromRecipe(name, data[name]));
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
  assert.equal((sheet.match(/<svg class="mv"/g) || []).length, 4);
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
