// Contact sheet and standalone player (docs/specs/0012 §5, §8a).

import { H, W, finalFrames, render, timeline } from "./visuals.js";

const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

function fit(text, px) {
  let w = 0, out = "";
  for (const ch of String(text)) { w += /[\u2e80-\uffff]/.test(ch) ? 12 : 7; if (w > px) return out + "…"; out += ch; }
  return out;
}

// A frame inside a larger drawing. Its class names carry its style: without them everything turns black.
function nested(svg, x, y, w, h) {
  return svg.replace(/^<svg[^>]*>/, (tag) => `<svg class="${(tag.match(/class="([^"]*)"/) || [])[1] || "mv"}" x="${x}" y="${y}" width="${w}" height="${h}" viewBox="0 0 ${W} ${H}">`);
}

// What its author looks at before handing it in: each step while it moves and when it has settled,
// at the size it has on a phone. Pages of six cells, so a model still sees the detail.
export function filmSvgs(spec, opts = {}) {
  const fw = 460, fh = Math.round(fw * H / W), gap = 14, cap = 26, { starts } = timeline(spec);
  const cells = (spec.steps || []).flatMap((s, k) => {
    const { svg: end, half } = render(spec, { ...opts, step: k }), mid = render(spec, { ...opts, t: starts[k] + half }).svg;
    const busy = ["send", "move", "morph", "camera", "grow", "hide"].some((key) => s[key]);
    return [...(busy ? [[mid, `第 ${k + 1} 步 · 过程中`]] : []), [end, `第 ${k + 1} 步 · ${s.say || s.caption || ""}`]];
  });
  const pages = [];
  for (let i = 0; i < cells.length; i += 6) {
    const part = cells.slice(i, i + 6), width = 2 * fw + 3 * gap, height = Math.ceil(part.length / 2) * (fh + cap + gap) + gap;
    pages.push(`<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}"><rect width="100%" height="100%" fill="#fff"/>${part.map(([svg, text], n) => {
      const x = gap + (n % 2) * (fw + gap), y = gap + Math.floor(n / 2) * (fh + cap + gap);
      return `${nested(svg, x, y, fw, fh)}<rect x="${x}" y="${y}" width="${fw}" height="${fh}" fill="none" stroke="#c9ccd1"/><text x="${x}" y="${y + fh + 17}" font-size="13" font-family="system-ui, sans-serif" fill="#333">${esc(fit(text, fw - 20))}</text>`;
    }).join("")}</svg>`);
  }
  return pages;
}

// Every step's final frame in reading order with its caption: what an author (or a multimodal
// model) looks at to self-check, and what the approval card shows.
export function sheetSvg(spec, opts = {}) {
  const frames = finalFrames(spec, opts);
  const cols = opts.cols || 2;
  const scale = opts.scale || 0.5;
  const fw = W * scale, fh = H * scale, gap = 16, cap = 34;
  const rows = Math.ceil(frames.length / cols) || 1;
  const width = cols * fw + (cols + 1) * gap;
  const height = rows * (fh + cap) + (rows + 1) * gap + 28;
  const parts = frames.map((f, k) => {
    const x = gap + (k % cols) * (fw + gap);
    const y = 36 + gap + Math.floor(k / cols) * (fh + cap + gap);
    const say = (spec.steps[k] && (spec.steps[k].say || spec.steps[k].caption)) || "";
    return nested(f.svg, x, y, fw, fh) +
      `<rect x="${x}" y="${y}" width="${fw}" height="${fh}" fill="none" stroke="#c9ccd1"/>` +
      `<text x="${x}" y="${y + fh + 16}" font-size="12" font-family="system-ui, sans-serif" fill="#333">${k + 1}. ${esc(fit(say, fw - 20))}</text>`;
  });
  const title = spec.title ? esc(spec.title) : "联系表";
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}"><rect width="100%" height="100%" fill="#fff"/><text x="${gap}" y="26" font-size="15" font-family="system-ui, sans-serif" fill="#111">${title} · ${frames.length} 步</text>${parts.join("")}</svg>`;
}

// A single HTML file that plays the visual and lets the learner interact (0012 §4a):
//  - replay (eraser), pause, step dots, keyboard (← → space Esc), reduced motion = final frame;
//  - controls from params: slider (number), toggle (bool), choice buttons (kind: "choice");
//  - click / shift-click / drag-box to select elements → 问这个 · 加批注 · 跳到它出现的那一步 · 复制引用;
//  - in-figure questions (step.ask): playback pauses, the learner clicks the answer, gets hint / explanation;
//  - hover tips (spec.tips) as native tooltips.
// Inside Mantle the host listens for postMessage {type: "mantle.visual.ask" | "mantle.visual.note" | "mantle.visual.answer"}.
// `source` is visuals.js's text.
export function playerHtml(spec, source, opts = {}) {
  const strip = (code) => code.replace(/^export\s+(?=(const|function|let|class|async))/gm, "");
  const lib = strip(source) + (opts.voiceSource ? "\n" + strip(opts.voiceSource) : "");
  const data = JSON.stringify(spec).replace(/</g, "\\u003c");
  const exp = opts.explanation ? JSON.stringify(opts.explanation).replace(/</g, "\\u003c") : "null";
  return `<!doctype html><html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data: blob:; media-src blob: data: https:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>${esc(spec.title || "图解")}</title>
<style>
:root{--bg:#F5F5F1;--surface:#FFFFFF;--line:#E6E5DF;--fg:#1E2227;--muted:#5E6369;--accent:#3B57C4;--on-accent:#fff;--amber:#7A4E00;--amber-soft:#FBEFD8;--ok:#1E7F4F;--rose:#B42318;--teal:#11695A;
  --dbg:#FBFCFF;--dln:#C8D0E6;--dtx:#26304A;--dmut:#6B7590;--dnode:#FFFFFF;--sans:Inter,"Noto Sans SC",system-ui,sans-serif}
@media (prefers-color-scheme: dark){:root{--bg:#131416;--surface:#1E2023;--line:#2E3035;--fg:#E8E9EB;--muted:#A3A8AE;--accent:#8EA2F0;--on-accent:#0F1530;--amber:#E8C27A;--amber-soft:#33291A;--ok:#5CC08C;--rose:#F49A8F;--teal:#6CC9B4;
  --dbg:#1A1F2E;--dln:#3A4560;--dtx:#E2E7F5;--dmut:#9AA4BE;--dnode:#222A3D}}
body{margin:0;font-family:var(--sans);font-size:14px;background:var(--bg);color:var(--fg)}main{max-width:820px;margin:24px auto;padding:0 16px}
/* the prototype's figure card (app.css .bfig / .bfsvg / .bfcap / .bfctl) */
.bfig{margin:0;padding:14px;border-radius:16px;background:var(--amber-soft);border:1px solid color-mix(in srgb,var(--amber) 25%,transparent)}
.bfig figcaption{display:flex;align-items:center;gap:8px;font-weight:700;font-size:1.05em;margin-bottom:10px;flex-wrap:wrap}.bdot{width:9px;height:9px;border-radius:50%;background:var(--accent);flex:none}
.figtools{margin-left:auto;display:flex;gap:6px}.tool{border:0;background:none;color:var(--muted);font:inherit;font-weight:400;font-size:13px;cursor:pointer;padding:3px 6px;border-radius:6px}.tool:hover,.tool[aria-pressed="true"]{background:color-mix(in srgb,var(--amber) 14%,transparent);color:var(--fg)}
.bfsvg{background:var(--surface);border-radius:12px;padding:10px;overflow-x:auto}
#wrap{position:relative;user-select:none;min-width:420px}#stage svg{width:100%;height:auto;display:block}
#wrap.m-pin,#wrap.m-ink{cursor:crosshair;touch-action:none}
#ink{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}#ink polyline{fill:none;stroke:var(--rose);stroke-width:3;stroke-linecap:round;stroke-linejoin:round;vector-effect:non-scaling-stroke;opacity:.85}
.pin{position:absolute;transform:translate(-50%,-100%);width:22px;height:22px;border-radius:50% 50% 50% 0;rotate:-45deg;background:var(--accent);color:#fff;border:0;font-size:11px;cursor:pointer}.pin span{display:inline-block;rotate:45deg}
.bfcap{margin:10px 2px;font-size:.92em;line-height:1.6;min-height:3em}.bfcap b{color:var(--accent);margin-right:4px}
.bfctl{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.sdots{display:flex;gap:6px}.sdots button{width:9px;height:9px;border-radius:50%;background:var(--line);padding:0;border:0;cursor:pointer}.sdots button.on{background:var(--accent);transform:scale(1.25)}.sdots button.q{box-shadow:0 0 0 2px var(--accent) inset}
.btn{border:1px solid var(--line);background:var(--surface);color:var(--fg);border-radius:10px;padding:7px 14px;font:inherit;cursor:pointer}.btn.primary{background:var(--accent);border-color:var(--accent);color:var(--on-accent)}
.chk{display:inline-flex;gap:6px;align-items:center;font-size:13px}.chk input{accent-color:var(--accent)}
#tryit{margin-left:auto}.trypanel{display:none;gap:12px;align-items:center;flex-wrap:wrap;margin-top:10px;padding:10px 12px;border-radius:12px;background:var(--surface);font-size:13px}
.trypanel.on{display:flex}.trypanel select{font:inherit}
#band{position:absolute;border:1.5px dashed var(--accent);background:color-mix(in srgb,var(--accent) 8%,transparent);pointer-events:none;display:none}
#sel{position:absolute;display:none;background:var(--surface);border-radius:10px;box-shadow:0 4px 16px rgba(0,0,0,.18);padding:6px;gap:4px;z-index:5;flex-wrap:wrap;max-width:420px}
#sel .who{font-size:12px;color:var(--muted);padding:2px 6px;width:100%}#sel button{border:1px solid var(--line);background:var(--surface);color:var(--fg);border-radius:8px;padding:4px 9px;font:inherit;font-size:13px;cursor:pointer}
.panel{background:var(--surface);border-radius:12px;padding:10px 14px;margin:10px 0;font-size:14px;line-height:1.7;display:none;border:1px solid var(--line)}
.panel textarea{width:100%;box-sizing:border-box;min-height:60px;font:inherit;border:1px solid var(--line);border-radius:8px;padding:6px;background:var(--surface);color:var(--fg)}.panel button,.chips button{border:1px solid var(--line);background:var(--surface);color:var(--fg);border-radius:8px;padding:4px 9px;font:inherit;font-size:13px;cursor:pointer;margin:2px}
#quiz{border-left:4px solid var(--accent)}#quiz.ok{border-left-color:var(--ok)}#quiz.no{border-left-color:var(--rose)}pre{white-space:pre-wrap;font-size:12px;background:var(--bg);padding:8px;border-radius:8px}
#notes li{margin:4px 0}#exp h3{margin:.4em 0;font-size:15px}.hint{font-size:12px;color:var(--muted)}
</style></head><body><main>
<figure class="bfig"><figcaption><span class="bdot"></span>${esc(spec.title || "图解")}<span class="figtools"><button class="tool" id="askfig">问这张图</button><button class="tool" id="pinm" aria-pressed="false">批注</button><button class="tool" id="inkm" aria-pressed="false">勾画</button><button class="tool" id="inkclr" style="display:none">清除勾画</button></span></figcaption>
<p class="hint" id="modehint" style="display:none;margin:-4px 2px 8px"></p>
<div class="bfsvg"><div id="wrap"><div id="stage"></div><svg id="ink" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"></svg><div id="pins"></div><div id="band"></div><div id="sel"></div></div></div>
<div class="bfcap" aria-live="polite"><b id="capn"></b><span id="capt"></span></div>
<div class="bfctl"><button class="btn primary" id="voice">▷ 播放讲解（配音）</button><span class="sdots" id="dots"></span><label class="chk"><input type="checkbox" id="loop" checked> 自动循环</label><button class="btn" id="tryit">⚙ 动手试试</button></div>
<div class="trypanel" id="trypanel"><span id="controls"></span><label>风格 <select id="skinsel"></select></label><label>语速 <select id="vrate"><option value="0.8">0.8×</option><option value="1" selected>1×</option><option value="1.2">1.2×</option><option value="1.4">1.4×</option></select></label><button class="btn" id="replay">⟲ 重来</button><button class="btn" id="pause">暂停</button><span class="hint">点选 / 拖框选中图中元素可以提问</span></div>
</figure>
<div id="quiz" class="panel"></div><div id="ask" class="panel"></div><div id="note" class="panel"></div>
<div class="panel" id="notesbox"><b>我的批注</b><ul id="notes"></ul></div><div id="exp" class="panel"></div>
</main><script>
${lib}
const SPEC = ${data}; const EXP = ${exp}; let LOOP = ${opts.loop === false ? "false" : "true"};
const BASE = timeline(SPEC);
let starts = BASE.starts, DURATION = BASE.duration;
// ---- narration: browser speech by default; the Mantle host may answer mantle.visual.tts with API audio
const HAS_VOICE = typeof narration === 'function';
const LINES = HAS_VOICE ? narration(SPEC, { explanation: EXP, fromExplanation: !!SPEC.narrate_from_explanation }) : [];
const V = { on: false, rate: 1, cur: -1, done: {}, char: 0, t0: 0, est: 0, utter: null, audio: null, host: false, key: null, asked: {} };
let VT = HAS_VOICE ? voiceTimeline(SPEC, LINES) : BASE;
window.addEventListener('message', (ev) => {
  const d = ev.data || {};
  if (d.type === 'mantle.visual.tts.ready') V.host = true;
  if (d.type === 'mantle.visual.tts.result' && d.payload && d.payload.key === V.key && V.on) playAudio(d.payload);
});
function hush() { try { window.speechSynthesis && speechSynthesis.cancel(); } catch (e) {} if (V.audio) { V.audio.pause(); V.audio = null; } V.utter = null; }
function speakText(text, rate, k, onend) {
  V.char = 0; V.t0 = performance.now(); V.est = estimate(text, rate);
  if (V.host) {
    V.key = audioKey(text, SPEC.voice && SPEC.voice.name || '', rate);
    post('mantle.visual.tts', { key: V.key, text, rate, step: k, lang: (SPEC.voice && SPEC.voice.lang) || 'zh-CN' });
    V.pending = { onend, text, rate, k, timer: setTimeout(() => { if (V.pending) { const p = V.pending; V.pending = null; V.host = false; speakText(p.text, p.rate, p.k, p.onend); } }, 2500) };
    return;
  }
  if (window.speechSynthesis && window.SpeechSynthesisUtterance) {
    const u = new SpeechSynthesisUtterance(text);
    u.lang = (SPEC.voice && SPEC.voice.lang) || 'zh-CN'; u.rate = rate;
    const want = SPEC.voice && SPEC.voice.name; const vs = speechSynthesis.getVoices();
    const pick = vs.find((v) => want && v.name === want) || vs.find((v) => v.lang && v.lang.toLowerCase().startsWith(u.lang.slice(0, 2).toLowerCase()));
    if (pick) u.voice = pick;
    let started = false, finished = false;
    const finish = () => { if (finished) return; finished = true; if (V.utter === u) V.utter = null; onend(); };
    u.onstart = () => { started = true; };
    u.onboundary = (e) => { if (typeof e.charIndex === 'number') V.char = Math.max(V.char, e.charIndex); };
    u.onend = u.onerror = () => { if (V.utter === u) finish(); };
    V.utter = u; speechSynthesis.speak(u);
    // safety nets: an engine that never starts (no voices, headless) falls back to timing; one that never ends is cut off
    setTimeout(() => { if (!started && V.utter === u) { try { speechSynthesis.cancel(); } catch (e) {} V.utter = null; setTimeout(finish, Math.max(0, V.est * 1000 - 1500)); } }, 1500);
    setTimeout(() => { if (V.utter === u) { try { speechSynthesis.cancel(); } catch (e) {} finish(); } }, V.est * 2000 + 3000);
    return;
  }
  setTimeout(onend, V.est * 1000); // no speech engine: keep the timing anyway
}
function playAudio(r) {
  const p = V.pending; if (!p) return; clearTimeout(p.timer); V.pending = null;
  const a = new Audio(r.url); a.playbackRate = r.applied_rate ? 1 : p.rate; V.audio = a;
  a.ontimeupdate = () => { if (a.duration) V.char = r.marks ? (r.marks.filter((m) => m.t <= a.currentTime).pop() || { char: 0 }).char : Math.floor(a.currentTime / a.duration * p.text.length); };
  a.onended = a.onerror = () => { if (V.audio === a) { V.audio = null; p.onend(); } };
  a.play().catch(() => { V.host = false; speakText(p.text, p.rate, p.k, p.onend); });
}
function speakStep(k) {
  hush(); V.cur = k; V.done[k] = false;
  const line = LINES[k];
  if (!line || !line.text) { V.done[k] = true; return; }
  speakText(line.text, V.rate * (VT.rates[k] || 1), k, () => { V.done[k] = true; });
}
function firedCues() {
  if (!V.on || V.cur < 0) return undefined;
  const line = LINES[V.cur]; if (!line) return [];
  const est = Math.floor(((performance.now() - V.t0) / 1000) / Math.max(0.3, V.est) * line.text.length);
  const ch = V.utter && V.char > 0 ? V.char : Math.max(V.char, V.audio ? 0 : est);
  return activeCues(line, ch).map((c) => c.index);
}
function setVoice(on) {
  if (!HAS_VOICE) return;
  V.on = on; hush(); V.cur = -1; V.done = {}; V.asked = {};
  $('voice').classList.toggle('on', on);
  VT = voiceTimeline(SPEC, LINES.map((l) => ({ ...l, seconds: l.seconds / V.rate })));
  ({ starts, duration: DURATION } = on ? VT : BASE);
  quizDone.clear(); $('quiz').style.display = 'none'; play(0);
}
const reduced = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
const $ = (id) => document.getElementById(id);
const escH = (s) => String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;');
const post = (type, payload) => { try { window.parent && window.parent !== window && window.parent.postMessage({ type, payload }, '*'); } catch (e) {} document.dispatchEvent(new CustomEvent(type, { detail: payload })); };
let prevT = 0, t0 = performance.now(), paused = false, at = 0, raf = null, params = {}, skin = SPEC.skin || 'studio', mode = null, inks = [], selected = [], last = null, quizDone = new Set(), notes = [];
for (const p of SPEC.params || []) params[p.id] = p.default;

function paint(t) {
  at = t;
  last = render(SPEC, { t, params, skin, reduced, interactive: true, selected, starts: V.on ? starts : undefined, duration: V.on ? DURATION : undefined, cues: firedCues(), withhold: $('quiz').dataset.step !== undefined ? Number($('quiz').dataset.step) : undefined });
  $('stage').innerHTML = last.svg;
  document.querySelectorAll('.sdots button').forEach((d, i) => d.classList.toggle('on', i === last.step));
  const st = SPEC.steps[last.step] || {};
  $('capn').textContent = (last.step + 1) + '/' + SPEC.steps.length; $('capt').textContent = ' ' + (st.say || st.caption || '');
  voiceLabel();
  placeSel();
}
function tick() {
  let t = (performance.now() - t0) / 1000;
  if (V.on) {
    const k = Math.max(0, starts.findIndex((s0, i) => t >= s0 && (i + 1 >= starts.length || t < starts[i + 1])));
    if (k !== V.cur && !paused) speakStep(k);
    const end = (starts[k + 1] ?? DURATION) - 0.02;
    if (!V.done[k] && t >= end) { t = end; t0 = performance.now() - t * 1000; } // hold until the line is spoken
    if (V.done[k] && SPEC.steps[k].ask && !quizDone.has(k)) {
      if (!V.asked[k]) { V.asked[k] = true; V.done[k] = false; stop(); showQuiz(k); paint(starts[k] + 0.1); const q = LINES[k] && LINES[k].question; if (q) speakText(q, V.rate, k, () => {}); return; }
    }
    if (t >= DURATION && !V.done[k]) t = DURATION - 0.02;
    prevT = t;
    if (t >= DURATION) { paint(DURATION); raf = null; return; }
    paint(t); raf = requestAnimationFrame(tick); return;
  }
  // pause at any question step reached since the previous frame (frames can skip ahead)
  const k = starts.findIndex((s, i) => SPEC.steps[i].ask && !quizDone.has(i) && s + 0.1 <= t && s + 0.1 > prevT - 0.0001);
  prevT = t;
  if (k >= 0) { stop(); showQuiz(k); paint(starts[k] + 0.1); return; }
  if (t >= DURATION) { if (LOOP) { quizDone.clear(); t0 = performance.now(); t = 0; prevT = 0; } else { paint(DURATION); raf = null; return; } }
  paint(t); raf = requestAnimationFrame(tick);
}
function stop() { if (raf) cancelAnimationFrame(raf); raf = null; paused = true; $('pause').textContent = '继续'; try { window.speechSynthesis && speechSynthesis.pause(); } catch (e) {} if (V.audio) V.audio.pause(); }
function play(from = 0) { if (raf) cancelAnimationFrame(raf); const resuming = paused && V.on && V.cur >= 0 && Math.abs(from - at) < 0.05; if (V.on && !resuming) { hush(); V.cur = -1; } if (resuming) { try { speechSynthesis.resume(); } catch (e) {} if (V.audio) V.audio.play(); } paused = false; $('pause').textContent = '暂停'; if (reduced) { paint(DURATION); return; } t0 = performance.now() - from * 1000; prevT = from; raf = requestAnimationFrame(tick); }
function still() { if (!raf) paint(paused ? at : Math.min(at, DURATION)); }
$('replay').onclick = () => { quizDone.clear(); V.asked = {}; $('quiz').style.display = 'none'; play(0); };
function voiceLabel() { const b = $('voice'); if (!b) return; b.textContent = V.on && !paused && raf ? '❚❚ 暂停' : '▷ 播放讲解（配音）'; }
$('voice').onclick = () => { if (!V.on) setVoice(true); else if (paused || !raf) play(at); else stop(); voiceLabel(); };
$('vrate').onchange = (e) => { V.rate = Number(e.target.value); if (V.on) setVoice(true); };
if (!HAS_VOICE) { $('voice').onclick = () => (paused || !raf ? play(at) : stop()); }
$('pause').onclick = () => (paused ? play(at) : stop());

// step dots
starts.forEach((s, i) => { const b = document.createElement('button'); b.className = SPEC.steps[i].ask ? 'q' : ''; b.title = '第 ' + (i + 1) + ' 步' + (SPEC.steps[i].ask ? '（有提问）' : ''); b.onclick = () => { stop(); hush(); V.cur = -1; paint((starts[i + 1] ?? DURATION) - 0.01); }; $('dots').appendChild(b); });

// controls from params
for (const p of SPEC.params || []) {
  const box = document.createElement('span');
  if (p.kind === 'bool') { box.innerHTML = '<label><input type="checkbox"' + (p.default ? ' checked' : '') + '> ' + escH(p.label) + '</label>'; box.querySelector('input').onchange = (e) => { params[p.id] = e.target.checked; still(); }; }
  else if (p.kind === 'choice') { box.innerHTML = escH(p.label) + ' ' + p.options.map((o, i) => '<button data-v="' + i + '">' + escH(o.label ?? o) + '</button>').join(''); box.querySelectorAll('button').forEach((b) => { b.classList.toggle('on', Number(b.dataset.v) === (p.default ?? 0)); b.onclick = () => { params[p.id] = Number(b.dataset.v); box.querySelectorAll('button').forEach((x) => x.classList.toggle('on', x === b)); still(); }; }); }
  else { box.innerHTML = '<label>' + escH(p.label) + ' <input type="range" min="' + p.min + '" max="' + p.max + '" step="' + (p.step || 1) + '" value="' + p.default + '"> <b>' + p.default + '</b></label>'; const inp = box.querySelector('input'); inp.oninput = () => { params[p.id] = Number(inp.value); box.querySelector('b').textContent = inp.value; still(); }; }
  $('controls').appendChild(box);
}
$('skinsel').innerHTML = STYLES.map((n) => '<option value="' + n + '"' + (n === skin ? ' selected' : '') + '>' + ({ studio: '原型', paper: '纸面', chalk: '黑板', whiteboard: '白板', notebook: '笔记本', ink: '水墨', blueprint: '蓝图' }[n] || n) + '</option>').join('');
$('skinsel').onchange = (e) => { skin = e.target.value; still(); };
$('loop').onchange = (e) => { LOOP = e.target.checked; };
$('tryit').onclick = () => $('trypanel').classList.toggle('on');
function setMode(m) {
  mode = mode === m ? null : m;
  $('pinm').setAttribute('aria-pressed', mode === 'pin'); $('inkm').setAttribute('aria-pressed', mode === 'ink');
  $('wrap').className = mode ? 'm-' + mode : '';
  $('modehint').style.display = mode ? 'block' : 'none';
  $('modehint').textContent = mode === 'pin' ? '在图上点一下，放一个批注' : mode === 'ink' ? '按住拖动，在图上勾画；再点一次「勾画」结束' : '';
  if (mode) stop();
}
$('pinm').onclick = () => setMode('pin');
$('inkm').onclick = () => setMode('ink');
$('inkclr').onclick = () => { inks = []; drawInk(); };
$('askfig').onclick = () => { stop(); selected = []; act('ask'); };
function drawInk() { $('ink').innerHTML = inks.map((pts) => '<polyline points="' + pts.map((p) => p.join(',')).join(' ') + '"/>').join(''); $('inkclr').style.display = inks.length ? '' : 'none'; }
function drawPins() { $('pins').innerHTML = notes.filter((n) => n.pos).map((n, i) => '<button class="pin" style="left:' + n.pos.x + '%;top:' + n.pos.y + '%" title="' + escH(n.text) + '"><span>' + (i + 1) + '</span></button>').join(''); }

// selection: click, shift-click, drag a box
function toView(ev) { const svg = $('stage').querySelector('svg'); const r = svg.getBoundingClientRect(); return [(ev.clientX - r.left) / r.width * 640, (ev.clientY - r.top) / r.height * 360, r]; }
let drag = null;
const pct = (ev) => { const r = $('wrap').getBoundingClientRect(); return [Math.round((ev.clientX - r.left) / r.width * 1000) / 10, Math.round((ev.clientY - r.top) / r.height * 1000) / 10]; };
let inking = null;
$('wrap').addEventListener('pointerdown', (ev) => {
  if (mode === 'ink') { inking = [pct(ev)]; inks.push(inking); drawInk(); return; }
  if (mode === 'pin') { const [px, py] = pct(ev); selected = []; act('note', { x: px, y: py }); setMode('pin'); return; }
  const [x, y] = toView(ev); drag = { x, y, cx: ev.clientX, cy: ev.clientY, moved: false };
});
window.addEventListener('pointermove', (ev) => { if (inking) { inking.push(pct(ev)); drawInk(); } });
window.addEventListener('pointerup', () => { if (inking) { post('mantle.visual.ink', { points: inking, step: last.step }); inking = null; } });
window.addEventListener('pointermove', (ev) => {
  if (!drag) return;
  if (Math.abs(ev.clientX - drag.cx) + Math.abs(ev.clientY - drag.cy) > 6) drag.moved = true;
  if (!drag.moved) return;
  const w = $('wrap').getBoundingClientRect(), b = $('band');
  b.style.display = 'block'; b.style.left = Math.min(drag.cx, ev.clientX) - w.left + 'px'; b.style.top = Math.min(drag.cy, ev.clientY) - w.top + 'px';
  b.style.width = Math.abs(ev.clientX - drag.cx) + 'px'; b.style.height = Math.abs(ev.clientY - drag.cy) + 'px';
});
window.addEventListener('pointerup', (ev) => {
  if (!drag) return;
  const [x, y] = toView(ev); $('band').style.display = 'none';
  if (drag.moved) { stop(); selected = selectBox(last, [Math.min(x, drag.x), Math.min(y, drag.y), Math.abs(x - drag.x), Math.abs(y - drag.y)]); }
  else {
    const hit = hitTest(last, x, y);
    if ($('quiz').dataset.step && hit) { answerQuiz(hit); drag = null; return; }
    if (!hit) selected = [];
    else { stop(); selected = ev.shiftKey || ev.metaKey || ev.ctrlKey ? (selected.includes(hit) ? selected.filter((s) => s !== hit) : [...selected, hit]) : [hit]; }
  }
  drag = null; paint(at); post('mantle.visual.select', { elements: selected, step: last.step });
});
function label(id) { const e = last.elements.find((x) => x.id === id); return e && e.text ? e.text : id; }
function placeSel() {
  const box = $('sel');
  if (!selected.length || !last) { box.style.display = 'none'; return; }
  const svg = $('stage').querySelector('svg'); const r = svg.getBoundingClientRect(), w = $('wrap').getBoundingClientRect();
  const bs = selected.map((id) => last.boxes[id]).filter(Boolean);
  if (!bs.length) { box.style.display = 'none'; return; }
  const x1 = Math.max(...bs.map((b) => b[0] + b[2])), y0 = Math.min(...bs.map((b) => b[1]));
  box.innerHTML = '<div class="who">已选：' + selected.slice(0, 4).map((s) => escH(label(s))).join('、') + (selected.length > 4 ? ' 等 ' + selected.length + ' 个' : '') + '</div>' +
    '<button data-a="ask">问这个</button><button data-a="note">加批注</button><button data-a="first">看它在哪一步出现</button><button data-a="copy">复制引用</button>';
  box.style.display = 'flex';
  box.style.left = Math.min(w.width - 300, (x1 / 640) * r.width + 8) + 'px';
  box.style.top = Math.max(0, (y0 / 360) * r.height - 8) + 'px';
  box.querySelectorAll('button').forEach((b) => (b.onclick = () => act(b.dataset.a)));
}
function firstStep(id) { for (let k = 0; k < SPEC.steps.length; k++) if (render(SPEC, { step: k, params }).visible.includes(id)) return k; return 0; }
function act(a, pos) {
  const ctx = askContext(SPEC, last, selected, EXP, params);
  if (pos) ctx.anchor.pos = pos;
  const what = selected.length ? selected.map(label).join('、') : '这张图（第 ' + (last.step + 1) + ' 步）';
  if (a === 'ask') {
    const p = $('ask'); p.style.display = 'block';
    p.innerHTML = '<b>问关于「' + escH(what) + '」</b><div class="chips">' + ['这是什么？', '为什么在这里？', '换个例子讲讲', '和上一步有什么关系？', '如果参数变了会怎样？'].map((q) => '<button>' + q + '</button>').join('') + '</div><textarea placeholder="想问什么…"></textarea><button id="send">发送</button><div id="askout"></div>';
    p.querySelectorAll('.chips button').forEach((b) => (b.onclick = () => { p.querySelector('textarea').value = b.textContent; }));
    p.querySelector('#send').onclick = () => {
      const question = p.querySelector('textarea').value.trim(); if (!question) return;
      const payload = { question, context: ctx };
      post('mantle.visual.ask', payload);
      p.querySelector('#askout').innerHTML = window.parent !== window ? '已发给学习教练，回答会出现在旁边。' : '<p>独立预览：在 Mantle 里这会交给学习教练回答。会带上的上下文：</p><pre>' + escH(JSON.stringify(payload, null, 2)) + '</pre>';
    };
    p.querySelector('textarea').focus();
  } else if (a === 'note') {
    const p = $('note'); p.style.display = 'block';
    p.innerHTML = '<b>给「' + escH(pos ? '图上这一点' : what) + '」加批注</b><textarea></textarea><button id="save">保存</button>';
    p.querySelector('#save').onclick = () => { const text = p.querySelector('textarea').value.trim(); if (!text) return; const n = { text, anchor: ctx.anchor, labels: pos ? ['图上一点'] : selected.length ? selected.map(label) : ['整张图'], pos: pos || null }; notes.push(n); post('mantle.visual.note', n); p.style.display = 'none'; drawNotes(); drawPins(); };
    p.querySelector('textarea').focus();
  } else if (a === 'first') { const k = Math.min(...selected.map(firstStep)); stop(); paint((starts[k + 1] ?? DURATION) - 0.01); }
  else if (a === 'copy') { const ref = '[[visual:' + (SPEC.id || SPEC.title || '') + '#' + (last.step + 1) + ':' + selected.join(',') + '|' + selected.map(label).join('、') + ']]'; navigator.clipboard && navigator.clipboard.writeText(ref); post('mantle.visual.copy', { ref }); }
}
function drawNotes() { $('notesbox').style.display = notes.length ? 'block' : 'none'; $('notes').innerHTML = notes.map((n) => '<li>第 ' + (n.anchor.step + 1) + ' 步 · ' + escH(n.labels.join('、')) + '：' + escH(n.text) + '</li>').join(''); }

// in-figure questions
function showQuiz(k) {
  const q = SPEC.steps[k].ask, p = $('quiz');
  p.className = 'panel'; p.style.display = 'block'; p.dataset.step = k; p.dataset.tries = 0;
  p.innerHTML = '<b>想一想：</b>' + escH(q.q) + '<br><small>在图里点你认为的答案。</small> <button id="giveup">看答案</button>';
  $('giveup').onclick = () => finishQuiz(k, false, true);
}
function answerQuiz(id) {
  const k = Number($('quiz').dataset.step), q = SPEC.steps[k].ask;
  const ok = (q.answer || []).some((a) => id === a || id.startsWith(a + '.') || id.startsWith(a + '['));
  post('mantle.visual.answer', { step: k, element: id, correct: ok });
  if (ok) return finishQuiz(k, true);
  const p = $('quiz'); p.dataset.tries = Number(p.dataset.tries) + 1; p.className = 'panel no';
  p.innerHTML = '<b>不是「' + escH(label(id)) + '」。</b>' + escH(q.hint || '再看看这一步的字幕。') + ' <button id="giveup">看答案</button>';
  $('giveup').onclick = () => finishQuiz(k, false, true);
}
function finishQuiz(k, ok, gave) {
  const q = SPEC.steps[k].ask, p = $('quiz');
  quizDone.add(k); delete p.dataset.step;
  selected = q.answer || []; p.className = 'panel ' + (ok ? 'ok' : 'no');
  p.innerHTML = (ok ? '<b>对了。</b>' : gave ? '<b>答案已标出。</b>' : '') + escH(q.explain || '') + ' <button id="cont">继续</button>';
  $('cont').onclick = () => { p.style.display = 'none'; selected = []; play(V.on ? Math.min(DURATION - 0.02, starts[k + 1] ?? DURATION - 0.02) : starts[k] + 0.2); };
  paint(at);
}

// keyboard
window.addEventListener('keydown', (e) => {
  if (e.target.tagName === 'TEXTAREA' || e.target.tagName === 'INPUT') return;
  if (e.key === 'Escape') { selected = []; $('ask').style.display = 'none'; $('note').style.display = 'none'; paint(at); }
  else if (e.key === ' ') { e.preventDefault(); paused ? play(at) : stop(); }
  else if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') { stop(); const k = Math.max(0, Math.min(starts.length - 1, last.step + (e.key === 'ArrowRight' ? 1 : -1))); paint((starts[k + 1] ?? DURATION) - 0.01); }
});
window.addEventListener('beforeprint', () => paint(DURATION));
window.addEventListener('resize', placeSel);
if (EXP) { const x = $('exp'); x.style.display = 'block'; x.innerHTML = '<h3>' + escH(EXP.what || '') + '</h3>' + (EXP.steps ? '<ol>' + EXP.steps.map((s) => '<li>' + escH(s) + '</li>').join('') + '</ol>' : '') + (EXP.remember ? '<p><b>一句话记住：</b>' + escH(EXP.remember) + '</p>' : ''); }
play(0);
</script></body></html>`;
}

// Frame at time t (for video export by a device or browser; the server never runs a headless browser).
export function frameAt(spec, t, opts = {}) { return render(spec, { ...opts, t }).svg; }
