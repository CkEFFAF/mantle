// Contact sheet and standalone player (docs/specs/0012 §5, §8a).

import { H, W, finalFrames, render, timeline } from "./visuals.js";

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

// A single HTML file that plays the visual: replay (eraser), step dots, pause, slider for the first
// numeric parameter, skin switch, reduced motion = final frame. `source` is visuals.js's text.
export function playerHtml(spec, source, opts = {}) {
  const lib = source.replace(/^export\s+(?=(const|function|let|class|async))/gm, "");
  const data = JSON.stringify(spec).replace(/</g, "\\u003c");
  const exp = opts.explanation ? JSON.stringify(opts.explanation).replace(/</g, "\\u003c") : "null";
  const { duration } = timeline(spec);
  return `<!doctype html><html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data: blob:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>${esc(spec.title || "图解")}</title>
<style>body{margin:0;font-family:system-ui,sans-serif;background:#f3f2ee;color:#222}main{max-width:900px;margin:20px auto;padding:0 16px}
#stage svg{width:100%;height:auto;border-radius:10px;box-shadow:0 1px 4px rgba(0,0,0,.12)}.bar{display:flex;gap:8px;align-items:center;margin:10px 0;flex-wrap:wrap}
button{border:1px solid #bbb;background:#fff;border-radius:8px;padding:5px 10px;cursor:pointer}.dot{width:12px;height:12px;border-radius:50%;padding:0;border:1px solid #888}
.dot.on{background:#e3a21a;border-color:#e3a21a}#exp{font-size:14px;line-height:1.7;background:#fff;border-radius:10px;padding:12px 16px}#exp h3{margin:.4em 0;font-size:15px}</style></head>
<body><main><div id="stage"></div><div class="bar"><button id="replay" title="擦掉重来">⟲ 重来</button><button id="pause">暂停</button><span id="dots"></span>
<span id="param"></span><label><input type="checkbox" id="chalk"> 黑板</label></div><div id="exp"></div></main>
<script>
${lib}
const SPEC = ${data}; const EXP = ${exp}; const DURATION = ${duration}; const LOOP = ${opts.loop ? "true" : "false"};
const reduced = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
let t0 = performance.now(), paused = false, pausedAt = 0, raf = null, params = {}, skin = SPEC.skin || 'paper';
const stage = document.getElementById('stage');
const { starts } = timeline(SPEC);
function paint(t){ const r = render(SPEC, {t, params, skin, reduced}); stage.innerHTML = r.svg;
  document.querySelectorAll('.dot').forEach((d,i)=>d.classList.toggle('on', i===r.step)); }
function tick(){ let t = (performance.now()-t0)/1000;
  if (t >= DURATION){ if (LOOP){ t0 = performance.now(); t = 0; } else { paint(DURATION); raf = null; return; } }
  paint(t); raf = requestAnimationFrame(tick); }
function play(from=0){ if (raf) cancelAnimationFrame(raf); paused=false; document.getElementById('pause').textContent='暂停';
  if (reduced){ paint(DURATION); return; } t0 = performance.now() - from*1000; raf = requestAnimationFrame(tick); }
document.getElementById('replay').onclick = () => play(0);
document.getElementById('pause').onclick = (e) => { if (!paused){ paused=true; pausedAt=(performance.now()-t0)/1000; if(raf) cancelAnimationFrame(raf); raf=null; e.target.textContent='继续'; } else play(pausedAt); };
const dots = document.getElementById('dots');
starts.forEach((s,i)=>{ const b=document.createElement('button'); b.className='dot'; b.title='第 '+(i+1)+' 步'; b.onclick=()=>play(s); dots.appendChild(b); });
const p = (SPEC.params||[]).find(x=>x.kind!=='bool');
if (p){ const span=document.getElementById('param'); span.innerHTML='<label>'+p.label+' <input type="range" min="'+p.min+'" max="'+p.max+'" value="'+p.default+'"> <b>'+p.default+'</b></label>';
  const input=span.querySelector('input'); input.oninput=()=>{ params[p.id]=Number(input.value); span.querySelector('b').textContent=input.value; if(!raf) paint(paused?pausedAt:DURATION); }; }
document.getElementById('chalk').checked = skin==='chalk';
document.getElementById('chalk').onchange = (e)=>{ skin = e.target.checked?'chalk':'paper'; if(!raf) paint(paused?pausedAt:DURATION); };
window.addEventListener('beforeprint', ()=>paint(DURATION));
if (EXP){ const x=document.getElementById('exp'); const li=(a)=>'<ol>'+a.map(s=>'<li>'+String(s).replace(/</g,'&lt;')+'</li>').join('')+'</ol>';
  x.innerHTML='<h3>'+String(EXP.what||'').replace(/</g,'&lt;')+'</h3>'+(EXP.steps?li(EXP.steps):'')+(EXP.remember?'<p><b>一句话记住：</b>'+String(EXP.remember).replace(/</g,'&lt;')+'</p>':''); }
play(0);
</script></body></html>`;
}

// Frame at time t (for video export by a device or browser; the server never runs a headless browser).
export function frameAt(spec, t, opts = {}) { return render(spec, { ...opts, t }).svg; }
