/* Markdown for the library, the file panel and the chat. The build puts this text inside each module, which
 * provides `esc`, `chip` (a reference such as [[F-12]]) and `mathReady` (redraw once KaTeX is here). `codes` maps
 * references to entries; the chat's also turns code and links into files (`open`) and marks names (`names`). */
let math = window.katex || null, mathWait = null;
function needMath() {
  mathWait ??= new Promise((ok,no) => {
    const root = '/studio/katex-__KATEX__/';
    document.head.append(Object.assign(document.createElement('link'),{rel:'stylesheet',href:root + 'katex.min.css'}),
      Object.assign(document.createElement('script'),{src:root + 'katex.min.js',onload:ok,onerror:no}));
  }).then(() => { math = window.katex; mathReady() },() => {});
}
function tex(source,display) {
  if (!math) { needMath(); return `<code>${esc(source)}</code>` }
  try { return math.renderToString(source,{displayMode:display,throwOnError:true,strict:'ignore',trust:false,maxExpand:1000,maxSize:30}) }
  catch { return `<code>${esc(source)}</code>` }
}
// Code, formulas, links and references are set aside first, so emphasis never reaches into them.
function inline(text,codes) {
  const kept = [], keep = html => `\u0001${kept.push(html) - 1}\u0002`;
  const out = esc(text.replace(/[\u0001\u0002]/g,'')
    .replace(/`([^`]+)`/g,(_,t) => keep(codes.open?.(t,t) || `<code>${esc(t)}</code>`))
    .replace(/(?<![\\$])\$(?!\s)((?:[^$\\\n]|\\.)+?)(?<!\s)\$(?!\d)/g,(_,t) => keep(tex(t,false)))
    .replace(/\[\[\s*([DFMC]-\d{1,4})\s*\]\]/g,(all,code) => codes.has(code) ? keep(chip(codes.get(code))) : all)
    .replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g,(_,name,url) => keep(`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer nofollow">${esc(name)}</a>`))
    .replace(/\[([^\]\n]+)\]\(([^)\n]+)\)/g,(all,name,to) => { const html = codes.open?.(to,name); return html ? keep(html) : all }))
    .replace(/\*\*([^*]+)\*\*/g,'<b>$1</b>').replace(/(?<!\*)\*([^*\s][^*]*)\*(?!\*)/g,'<i>$1</i>').replace(/~~([^~]+)~~/g,'<s>$1</s>');
  // A link's name may hold code that was set aside before it.
  const back = html => html.replace(/\u0001(\d+)\u0002/g,(_,n) => back(kept[n]));
  return back(codes.names ? codes.names(out) : out);
}
const cells = line => line.trim().replace(/^\||\|$/g,'').split(/(?<!\\)\|/).map(cell => cell.trim().replace(/\\\|/g,'|'));
// How wide a column wants to be, from its longest cell: a year or a yes stays on one line, prose gets room to read.
const seen = cell => cell.replace(/\[\[[^\]]*\]\]/g,'引用引用引用').replace(/\[\^[^\]]*\]/g,'').replace(/\[([^\]]+)\]\([^)]*\)/g,'$1').replace(/[*`~]/g,'').replace(/[^\x00-\xff]/g,'xx').length;
const room = longest => longest <= 14 ? ' class="c1"' : longest > 48 ? ' class="c3"' : ' class="c2"';
function markdown(text,codes) {
  const lines = text.replace(/\r\n/g,'\n').split('\n'), out = [], open = [];
  let para = [], quote = [];
  const lists = to => { while (open.length > to) out.push(`</li></${open.pop().kind}>`) };
  const flush = () => {
    if (para.length) out.push(`<p>${para.map(line => inline(line,codes)).join('<br>')}</p>`);
    if (quote.length) out.push(`<blockquote>${markdown(quote.join('\n'),codes)}</blockquote>`);
    para = []; quote = [];
  };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i], item = /^(\s*)(?:[-*+]|(\d+)[.)])\s+(.*)$/.exec(line), head = /^(#{1,6})\s+(.*?)\s*#*$/.exec(line);
    const fence = /^\s*(```|~~~)/.exec(line);
    if (quote.length && line[0]!=='>') flush();
    if (fence) {
      flush(); const code = [];
      while (++i < lines.length && !lines[i].trim().startsWith(fence[1])) code.push(lines[i]);
      out.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`);
    } else if (/^\s*\$\$/.test(line)) {
      flush(); let body = line.trim().slice(2);
      while (!body.trimEnd().endsWith('$$') && i + 1 < lines.length) body += '\n' + lines[++i];
      out.push(`<div class="kbtw">${tex(body.trimEnd().replace(/\$\$$/,''),true)}</div>`);
    } else if (!line.trim()) { flush(); if (!/^\s*(?:[-*+]|\d+[.)])\s/.test(lines[i + 1] || '')) lists(0) }
    else if (/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) { flush(); lists(0); out.push('<hr>') }
    else if (head) { flush(); lists(0); const n = Math.min(5,head[1].length + 2); out.push(`<h${n}>${inline(head[2],codes)}</h${n}>`) }
    else if (line[0]==='>') { if (para.length) flush(); lists(0); quote.push(line.replace(/^>\s?/,'')) }
    else if (item) {
      flush(); const deep = item[1].replace(/\t/g,'    ').length, kind = item[2] ? 'ol' : 'ul';
      while (open.length && open.at(-1).deep > deep) lists(open.length - 1);
      if (open.length && open.at(-1).deep===deep && open.at(-1).kind===kind) out.push('</li><li>');
      else { if (open.at(-1)?.deep===deep) lists(open.length - 1); open.push({deep,kind}); out.push(`<${kind}${kind==='ol' && item[2]!=='1'?` start="${+item[2]}"`:''}><li>`) }
      out.push(inline(item[3].replace(/^\[( |x|X)\]\s/,(_,x) => x===' '?'☐ ':'☑ '),codes));
    } else if (/\|/.test(line) && /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(lines[i + 1] || '')) {
      flush(); lists(0); const top = cells(line), rows = []; i++;
      while (i + 1 < lines.length && lines[i + 1].includes('|')) rows.push(cells(lines[++i]));
      const wide = top.map((c,n) => room(Math.max(seen(c),...rows.map(r => seen(r[n] || '')))));
      out.push(`<div class="kbtw" tabindex="0"><table><thead><tr>${top.map((c,n) => `<th${wide[n]}>${inline(c,codes)}</th>`).join('')}</tr></thead><tbody>${rows.map(r =>
        `<tr>${top.map((_,n) => `<td${wide[n]}>${inline(r[n] || '',codes)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`);
    } else if (open.length && /^\s/.test(line)) out.push('<br>' + inline(line.trim(),codes));
    else { lists(0); para.push(line) }
  }
  flush(); lists(0);
  return out.join('');
}
