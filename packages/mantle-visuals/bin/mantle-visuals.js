#!/usr/bin/env node
// mantle-visuals — Mantle's chalkboarding toolkit (docs/specs/0012).
//
//   mantle-visuals ids <spec.json>                      list addressable element ids
//   mantle-visuals check <spec.json> [--explain e.json] structured problems (exit 1 on errors)
//   mantle-visuals storyboard <board.json>              check a storyboard before drawing
//   mantle-visuals render <spec.json> [--step N | --t S] [--skin chalk] [--chalk rough] [--out f.svg] [--png]
//   mantle-visuals sheet <spec.json> [--out sheet.svg] [--png]   contact sheet of every step
//   mantle-visuals film <spec.json> [--png]             every step mid-motion and at rest, phone size
//   mantle-visuals player <spec.json> [--explain e.json] [--out f.html] [--loop]
//   mantle-visuals recipe <name> <data.json> [--out spec.json]   expand a recipe into a spec
//   mantle-visuals trace <image.png> [--size 32] [--threshold 128] [--invert]   picture → bitmap rows
//   mantle-visuals frames <spec.json> --fps 12 --dir out/       SVG frames for video export (ffmpeg)
//   mantle-visuals catalog                              components and fields (for the skill)
//   mantle-visuals styles                               built-in styles (any spec may define its own theme)
//   mantle-visuals needs <spec.json>                    images still to be generated (prompt, style, size)
//   mantle-visuals narration <spec.json> [--explain e.json] [--voice name] [--rate 1]   lines to speak (+ cache keys) for TTS pre-generation
//
// --png needs a local Chrome/Chromium (headless screenshot); without one the SVG is still written.

import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { FIELDS, check, checkStoryboard, summarize } from "../src/check.js";
import { RECIPES, fromRecipe } from "../src/recipes.js";
import { filmSvgs, frameAt, playerHtml, sheetSvg } from "../src/sheet.js";
import { render, timeline } from "../src/visuals.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const args = process.argv.slice(2);
const cmd = args.shift();
const flag = (name, dflt) => { const i = args.indexOf(`--${name}`); if (i < 0) return dflt; const v = args[i + 1]; args.splice(i, 2); return v; };
const bool = (name) => { const i = args.indexOf(`--${name}`); if (i < 0) return false; args.splice(i, 1); return true; };
const readJson = (p) => JSON.parse(fs.readFileSync(p, "utf8"));
const write = (p, text) => { fs.mkdirSync(path.dirname(path.resolve(p)), { recursive: true }); fs.writeFileSync(p, text); console.log(p); };

function chrome() {
  for (const bin of ["google-chrome", "chromium", "chromium-browser", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]) {
    try { execFileSync(bin, ["--version"], { stdio: "ignore" }); return bin; } catch { /* try next */ }
  }
  return null;
}
function png(svgFile, w, h) {
  const bin = chrome();
  if (!bin) { console.error("mantle-visuals: no Chrome/Chromium found; wrote SVG only"); return; }
  const out = svgFile.replace(/\.svg$/, ".png");
  execFileSync(bin, ["--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars", `--window-size=${Math.ceil(w)},${Math.ceil(h)}`, `--screenshot=${path.resolve(out)}`, `file://${path.resolve(svgFile)}`], { stdio: "ignore", timeout: 60000 });
  console.log(out);
}
function printIssues(issues) {
  for (const i of issues) console.log(`${i.level === "error" ? "✗" : "!"} ${i.path || "(spec)"} [${i.code}] ${i.message}${i.hint ? `\n    → ${i.hint}` : ""}`);
  const s = summarize(issues);
  console.log(s.ok ? `通过（${s.warnings} 条建议）` : `${s.errors} 个错误，${s.warnings} 条建议`);
  return s.ok ? 0 : 1;
}

const usage = () => { console.log(fs.readFileSync(fileURLToPath(import.meta.url), "utf8").split("\n").filter((l) => l.startsWith("//")).map((l) => l.slice(3)).join("\n")); return 2; };

async function main() {
  switch (cmd) {
    case "ids": {
      const r = render(readJson(args[0]), { step: Math.max(0, (readJson(args[0]).steps || []).length - 1) });
      for (const e of r.elements) console.log(`${e.id}\t${e.kind}${e.text ? `\t${e.text}` : ""}`);
      return 0;
    }
    case "check": {
      const exp = flag("explain");
      return printIssues(check(readJson(args[0]), exp ? readJson(exp) : null));
    }
    case "storyboard": return printIssues(checkStoryboard(readJson(args[0])));
    case "render": {
      const step = flag("step"), t = flag("t"), skin = flag("skin"), chalkLevel = flag("chalk"), out = flag("out"), wantPng = bool("png");
      const spec = readJson(args[0]);
      const r = render(spec, { step: step !== undefined ? Number(step) : undefined, t: t !== undefined ? Number(t) : undefined, skin, chalk: chalkLevel });
      r.warnings.forEach((w) => console.error(`! ${w}`));
      const file = out || args[0].replace(/\.json$/, `.step${r.step}.svg`);
      write(file, r.svg);
      if (wantPng) png(file, 640, 360);
      return 0;
    }
    case "sheet": {
      const out = flag("out"), wantPng = bool("png"), skin = flag("skin");
      const spec = readJson(args[0]);
      const svg = sheetSvg(spec, { skin });
      const file = out || args[0].replace(/\.json$/, ".sheet.svg");
      write(file, svg);
      if (wantPng) { const m = svg.match(/width="(\d+(?:\.\d+)?)" height="(\d+(?:\.\d+)?)"/); png(file, Number(m[1]), Number(m[2])); }
      return 0;
    }
    case "film": {
      const wantPng = bool("png");
      filmSvgs(readJson(args[0])).forEach((svg, i) => {
        const file = args[0].replace(/\.json$/, `.film${i + 1}.svg`), m = svg.match(/width="(\d+)" height="(\d+)"/);
        write(file, svg);
        if (wantPng) png(file, Number(m[1]), Number(m[2]));
      });
      return 0;
    }
    case "player": {
      const exp = flag("explain"), out = flag("out"), loop = bool("loop");
      const spec = readJson(args[0]);
      const source = fs.readFileSync(path.join(here, "../src/visuals.js"), "utf8");
      const voiceSource = fs.readFileSync(path.join(here, "../src/voice.js"), "utf8");
      write(out || args[0].replace(/\.json$/, ".html"), playerHtml(spec, source, { explanation: exp ? readJson(exp) : null, loop, voiceSource }));
      return 0;
    }
    case "recipe": {
      const name = args[0];
      if (!name || !RECIPES[name]) { console.log(`配方：${Object.keys(RECIPES).join("、")}`); return name ? 1 : 0; }
      const out = flag("out");
      const spec = fromRecipe(name, readJson(args[1]));
      const text = JSON.stringify(spec, null, 2);
      if (out) write(out, text); else console.log(text);
      return 0;
    }
    case "trace": {
      const { traceBitmap } = await import("../src/trace.js");
      const rows = traceBitmap(fs.readFileSync(args[0]), { size: Number(flag("size", 32)), threshold: Number(flag("threshold", 128)), invert: bool("invert") });
      console.log(JSON.stringify(rows, null, 1));
      return 0;
    }
    case "frames": {
      const fps = Number(flag("fps", 12)), dir = flag("dir", "frames");
      const spec = readJson(args[0]);
      const { duration } = timeline(spec);
      fs.mkdirSync(dir, { recursive: true });
      const n = Math.ceil(duration * fps) + 1;
      for (let i = 0; i < n; i++) fs.writeFileSync(path.join(dir, `f${String(i).padStart(5, "0")}.svg`), frameAt(spec, Math.min(duration, i / fps)));
      console.log(`${n} frames in ${dir}/ (convert each to PNG, then: ffmpeg -framerate ${fps} -i f%05d.png out.mp4)`);
      return 0;
    }
    case "narration": {
      const { narration, voiceTimeline } = await import("../src/voice.js");
      const exp = flag("explain"), voice = flag("voice", ""), rate = Number(flag("rate", 1));
      const spec = readJson(args[0]);
      const lines = narration(spec, { explanation: exp ? readJson(exp) : null, fromExplanation: !!spec.narrate_from_explanation, voice, rate });
      const tl = voiceTimeline(spec, lines);
      console.log(JSON.stringify({ voice, rate, duration: Math.round(tl.duration * 10) / 10, lines: lines.map((l, k) => ({ ...l, start: Math.round(tl.starts[k] * 10) / 10, speed: tl.rates[k] })) }, null, 2));
      return 0;
    }
    case "styles": {
      const { STYLES } = await import("../src/visuals.js");
      console.log(STYLES.join("\n"));
      return 0;
    }
    case "needs": {
      const spec = readJson(args[0]);
      const want = render(spec, { step: Math.max(0, (spec.steps || []).length - 1) }).generate;
      console.log(JSON.stringify(want, null, 2));
      return 0;
    }
    case "catalog": {
      for (const [type, f] of Object.entries(FIELDS)) console.log(`${type}\t必填: ${f.required.join(", ") || "-"}\t可选: ${f.optional.join(", ")}\t${f.note}`);
      return 0;
    }
    default: return usage();
  }
}

main().then((code) => process.exit(code)).catch((err) => { console.error(`mantle-visuals: ${err.message}`); process.exit(1); });
