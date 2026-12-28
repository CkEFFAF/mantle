/* 分析的样子（0025 §5.1）：优点、缺点一条一张卡，来源和依据分行，把握用标签；其余各段并列。
 * 并进 board-view.js 和 research-record.js。没有分段的旧文字照原样显示，但先收起。 */
const whyParts = text => { const cut = String(text || '').split(/^[ \t]*【([^】\n]{1,20})】/m), out = { '': cut[0].trim() }; for (let i = 1; i < cut.length; i += 2) out[cut[i]] = cut[i + 1].trim(); return out };
const whyLines = text => text.split('\n').map(l => l.trim()).filter(Boolean).map(l => ({ point: /^- /.test(l), text: l.replace(/^- /, '') }));
function whyPoint(line, tone, esc) {
  const m = /^(.*?)来源（(已验证|有迹象|推测)）：(.*?)(?:依据：(.*))?$/.exec(line.text);
  if (!m) return `<li><p>${esc(line.text)}</p></li>`;
  return `<li><p><b>${esc(m[1].trim())}</b></p><dl><dt>来源</dt><dd>${esc(m[3].trim())} <span class="whysure" data-sure="${m[2]}">${m[2]}</span></dd>${m[4] ? `<dt>依据</dt><dd>${esc(m[4].trim())}</dd>` : ''}</dl></li>`;
}
function whyView(text, esc, gaps = []) {
  const parts = whyParts(text), names = Object.keys(parts).filter(k => k && parts[k]);
  if (!names.length) return parts[''] ? `<details class="whyold"><summary>以前的分析（没有按来源整理）</summary><p>${esc(parts[''])}</p></details>` : '';
  const side = (name, tone) => parts[name] ? `<section class="whyside ${tone}"><h4>${name}</h4><ul>${whyLines(parts[name]).map(l => whyPoint(l, tone, esc)).join('')}</ul></section>` : '';
  const block = name => { const lines = whyLines(parts[name]); return `<section><h4>${esc(name)}</h4>${lines.some(l => l.point) ? `<ul>${lines.map(l => `<li>${esc(l.text)}</li>`).join('')}</ul>` : lines.map(l => `<p>${esc(l.text)}</p>`).join('')}</section>` };
  const rest = names.filter(k => k !== '优点' && k !== '缺点' && k !== '设计');
  return `<div class="why">${parts['设计'] ? block('设计') : ''}<div class="whyduo">${side('优点', 'good')}${side('缺点', 'bad')}</div>${rest.length ? `<div class="whyrest">${rest.map(block).join('')}</div>` : ''}${gaps.length ? `<p class="small muted">分析还缺：${gaps.map(esc).join('；')}</p>` : ''}</div>`;
}
