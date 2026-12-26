// Which lines were taken out and put in. Shared by the library's drafts and by what a Bot proposes (built into both).
function lineDiff(before,after) {
  const a = before.replace(/\r\n/g,'\n').split('\n'), b = after.replace(/\r\n/g,'\n').split('\n');
  let from = 0, end = 0;
  while (from<a.length && from<b.length && a[from]===b[from]) from++;
  while (end<a.length - from && end<b.length - from && a.at(-1 - end)===b.at(-1 - end)) end++;
  const x = a.slice(from,a.length - end), y = b.slice(from,b.length - end), same = l => ['=',l], out = [];
  if (x.length * y.length>4e6) out.push(...x.map(l => ['-',l]),...y.map(l => ['+',l]));
  else {
    const w = y.length + 1, t = new Uint16Array((x.length + 1) * w);
    for (let i = x.length - 1; i>=0; i--) for (let j = y.length - 1; j>=0; j--) t[i * w + j] = x[i]===y[j] ? t[(i + 1) * w + j + 1] + 1 : Math.max(t[(i + 1) * w + j],t[i * w + j + 1]);
    let i = 0, j = 0;
    while (i<x.length || j<y.length) {
      if (i<x.length && j<y.length && x[i]===y[j]) { out.push(same(x[i++])); j++ }
      else if (j>=y.length || i<x.length && t[(i + 1) * w + j]>=t[i * w + j + 1]) out.push(['-',x[i++]]);
      else out.push(['+',y[j++]]);
    }
  }
  return [...a.slice(0,from).map(same),...out,...a.slice(a.length - end).map(same)];
}
// With a little of what stays around them.
function diffHtml(rows) {
  const near = rows.map((r,i) => r[0]!=='=' || rows.slice(Math.max(0,i - 2),i + 3).some(x => x[0]!=='='));
  const count = k => rows.filter(r => r[0]===k && r[1].trim()).length;
  let html = '';
  for (let i = 0; i<rows.length; i++) {
    if (!near[i]) { let n = i; while (n<rows.length && !near[n]) n++; html += `<i>${n - i} 行没有变</i>`; i = n - 1; continue }
    const [k,line] = rows[i];
    html += k==='=' ? `<p>${esc(line) || '&nbsp;'}</p>` : k==='-' ? `<del>${esc(line) || '&nbsp;'}</del>` : `<ins>${esc(line) || '&nbsp;'}</ins>`;
  }
  return {html,more:count('+'),less:count('-')};
}
