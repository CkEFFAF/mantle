// Contact sheet and standalone player (docs/specs/0012 §5, §8a).

import { H, W, finalFrames, render } from "./visuals.js";

const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

function fit(text, px) {
  let w = 0, out = "";
  for (const ch of String(text)) { w += /[\u2e80-\uffff]/.test(ch) ? 12 : 7; if (w > px) return out + "…"; out += ch; }
  return out;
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
    const inner = f.svg.replace(/^<svg[^>]*>/, "").replace(/<\/svg>$/, "");
    const say = (spec.steps[k] && (spec.steps[k].say || spec.steps[k].caption)) || "";
    return `<svg class="mv" x="${x}" y="${y}" width="${fw}" height="${fh}" viewBox="0 0 ${W} ${H}">${inner}</svg>` +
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
body{margin:0;font-family:system-ui,sans-serif;background:#f3f2ee;color:#222}main{max-width:900px;margin:20px auto;padding:0 16px}
#wrap{position:relative;user-select:none}#stage svg{width:100%;height:auto;border-radius:10px;box-shadow:0 1px 4px rgba(0,0,0,.12);display:block}
#band{position:absolute;border:1.5px dashed #3b6fd8;background:rgba(59,111,216,.08);pointer-events:none;display:none}
.bar{display:flex;gap:8px;align-items:center;margin:10px 0;flex-wrap:wrap}button{border:1px solid #bbb;background:#fff;border-radius:8px;padding:5px 10px;cursor:pointer;font:inherit}
button.on{background:#24272b;color:#fff;border-color:#24272b}.dot{width:12px;height:12px;border-radius:50%;padding:0;border:1px solid #888}.dot.on{background:#e3a21a;border-color:#e3a21a}.dot.q{border-color:#3b6fd8;border-width:2px}
#sel{position:absolute;display:none;background:#fff;border-radius:10px;box-shadow:0 4px 16px rgba(0,0,0,.18);padding:6px;gap:4px;z-index:5;flex-wrap:wrap;max-width:420px}
#sel .who{font-size:12px;color:#666;padding:2px 6px;width:100%}
.panel{background:#fff;border-radius:10px;padding:10px 14px;margin:10px 0;font-size:14px;line-height:1.7;display:none}
.panel textarea{width:100%;box-sizing:border-box;min-height:60px;font:inherit;border:1px solid #ccc;border-radius:8px;padding:6px}.chips button{font-size:12px;padding:3px 8px;margin:2px}
#quiz{border-left:4px solid #3b6fd8}#quiz.ok{border-color:#1f8f5f}#quiz.no{border-color:#d1453b}pre{white-space:pre-wrap;font-size:12px;background:#f6f6f3;padding:8px;border-radius:8px}
#notes li{margin:4px 0}#exp h3{margin:.4em 0;font-size:15px}
</style></head><body><main>
<div id="wrap"><div id="stage"></div><div id="band"></div><div id="sel"></div></div>
<div class="bar"><button id="replay" title="擦掉重来">⟲ 重来</button><button id="pause">暂停</button><span id="dots"></span><span id="controls"></span>
<button id="voice" title="配音讲解：画面等语音读完再进下一步">🔊 讲解</button><select id="vrate" title="语速"><option value="0.8">0.8×</option><option value="1" selected>1×</option><option value="1.2">1.2×</option><option value="1.4">1.4×</option></select>
<label><input type="checkbox" id="chalk"> 黑板</label><span style="font-size:12px;color:#888">点选 / 拖框选中图中元素可以提问</span></div>
<div id="quiz" class="panel"></div><div id="ask" class="panel"></div><div id="note" class="panel"></div>
<div class="panel" id="notesbox"><b>我的批注</b><ul id="notes"></ul></div><div id="exp" class="panel"></div>
</main><script>
${lib}
const SPEC = ${data}; const EXP = ${exp}; const LOOP = ${opts.loop ? "true" : "false"};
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
let prevT = 0, t0 = performance.now(), paused = false, at = 0, raf = null, params = {}, skin = SPEC.skin || 'paper', selected = [], last = null, quizDone = new Set(), notes = [];
for (const p of SPEC.params || []) params[p.id] = p.default;

function paint(t) {
  at = t;
  last = render(SPEC, { t, params, skin, reduced, interactive: true, selected, starts: V.on ? starts : undefined, duration: V.on ? DURATION : undefined, cues: firedCues(), withhold: $('quiz').dataset.step !== undefined ? Number($('quiz').dataset.step) : undefined });
  $('stage').innerHTML = last.svg;
  document.querySelectorAll('.dot').forEach((d, i) => d.classList.toggle('on', i === last.step));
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
$('voice').onclick = () => setVoice(!V.on);
$('vrate').onchange = (e) => { V.rate = Number(e.target.value); if (V.on) setVoice(true); };
if (!HAS_VOICE) { $('voice').style.display = 'none'; $('vrate').style.display = 'none'; }
$('pause').onclick = () => (paused ? play(at) : stop());

// step dots
starts.forEach((s, i) => { const b = document.createElement('button'); b.className = 'dot' + (SPEC.steps[i].ask ? ' q' : ''); b.title = '第 ' + (i + 1) + ' 步' + (SPEC.steps[i].ask ? '（有提问）' : ''); b.onclick = () => { stop(); hush(); V.cur = -1; paint((starts[i + 1] ?? DURATION) - 0.01); }; $('dots').appendChild(b); });

// controls from params
for (const p of SPEC.params || []) {
  const box = document.createElement('span');
  if (p.kind === 'bool') { box.innerHTML = '<label><input type="checkbox"' + (p.default ? ' checked' : '') + '> ' + escH(p.label) + '</label>'; box.querySelector('input').onchange = (e) => { params[p.id] = e.target.checked; still(); }; }
  else if (p.kind === 'choice') { box.innerHTML = escH(p.label) + ' ' + p.options.map((o, i) => '<button data-v="' + i + '">' + escH(o.label ?? o) + '</button>').join(''); box.querySelectorAll('button').forEach((b) => { b.classList.toggle('on', Number(b.dataset.v) === (p.default ?? 0)); b.onclick = () => { params[p.id] = Number(b.dataset.v); box.querySelectorAll('button').forEach((x) => x.classList.toggle('on', x === b)); still(); }; }); }
  else { box.innerHTML = '<label>' + escH(p.label) + ' <input type="range" min="' + p.min + '" max="' + p.max + '" step="' + (p.step || 1) + '" value="' + p.default + '"> <b>' + p.default + '</b></label>'; const inp = box.querySelector('input'); inp.oninput = () => { params[p.id] = Number(inp.value); box.querySelector('b').textContent = inp.value; still(); }; }
  $('controls').appendChild(box);
}
$('chalk').checked = skin === 'chalk';
$('chalk').onchange = (e) => { skin = e.target.checked ? 'chalk' : 'paper'; still(); };

// selection: click, shift-click, drag a box
function toView(ev) { const svg = $('stage').querySelector('svg'); const r = svg.getBoundingClientRect(); return [(ev.clientX - r.left) / r.width * 640, (ev.clientY - r.top) / r.height * 360, r]; }
let drag = null;
$('stage').addEventListener('pointerdown', (ev) => { const [x, y] = toView(ev); drag = { x, y, cx: ev.clientX, cy: ev.clientY, moved: false }; });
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
function act(a) {
  const ctx = askContext(SPEC, last, selected, EXP, params);
  if (a === 'ask') {
    const p = $('ask'); p.style.display = 'block';
    p.innerHTML = '<b>问关于「' + escH(selected.map(label).join('、')) + '」</b><div class="chips">' + ['这是什么？', '为什么在这里？', '换个例子讲讲', '和上一步有什么关系？', '如果参数变了会怎样？'].map((q) => '<button>' + q + '</button>').join('') + '</div><textarea placeholder="想问什么…"></textarea><button id="send">发送</button><div id="askout"></div>';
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
    p.innerHTML = '<b>给「' + escH(selected.map(label).join('、')) + '」加批注</b><textarea></textarea><button id="save">保存</button>';
    p.querySelector('#save').onclick = () => { const text = p.querySelector('textarea').value.trim(); if (!text) return; const n = { text, anchor: ctx.anchor, labels: selected.map(label) }; notes.push(n); post('mantle.visual.note', n); p.style.display = 'none'; drawNotes(); };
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
