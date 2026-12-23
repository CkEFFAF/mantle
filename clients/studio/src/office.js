/* Reads Word, Excel and PowerPoint files (OOXML: XML inside a ZIP) in the browser, without a server.
 * Every string from the file is escaped before it becomes markup; pictures become blob: addresses. */
const LIMIT = 80 * 2 ** 20;   // Unpacked size of one part: a small archive can hold a huge one.
const ROWS = 1000, COLS = 100;
const REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
const PICTURES = { png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', gif: 'image/gif', webp: 'image/webp', bmp: 'image/bmp' };

export async function openOffice(buffer, esc) {
  const zip = unzip(buffer), pictures = [];
  const doc = async name => {
    const xml = new DOMParser().parseFromString(await zip.text(name), 'application/xml');
    if (xml.getElementsByTagName('parsererror').length) throw Error('damaged');
    return xml;
  };
  const rels = async name => {
    const at = name.lastIndexOf('/'), file = name.slice(0, at + 1) + '_rels/' + name.slice(at + 1) + '.rels', found = new Map();
    if (zip.has(file)) for (const r of all(await doc(file), 'Relationship')) if (r.getAttribute('TargetMode') !== 'External')
      found.set(r.getAttribute('Id'), resolve(name.slice(0, at + 1), r.getAttribute('Target') || ''));
    return found;
  };
  const picture = async name => {
    const type = PICTURES[(name || '').split('.').pop().toLowerCase()];
    if (!type || !zip.has(name)) return '<span class="fpnote">［图片］</span>';
    const url = URL.createObjectURL(new Blob([await zip.bytes(name)], { type }));
    pictures.push(url);
    return `<img src="${url}" alt="文档中的图片">`;
  };
  const box = { doc, rels, picture, esc, zip };
  const kind = zip.has('word/document.xml') ? 'word' : zip.has('xl/workbook.xml') ? 'sheet' : zip.has('ppt/presentation.xml') ? 'slides' : null;
  if (!kind) throw Error('unknown');
  const parts = zip.names.filter(n => /\.(xml|rels)$/.test(n)).sort((a, b) => rank(a) - rank(b) || a.localeCompare(b, 'en', { numeric: true }));
  return {
    kind, parts,
    source: async name => indent(await zip.text(name)),
    render: () => ({ word, sheet, slides })[kind](box),
    close: () => pictures.splice(0).forEach(url => URL.revokeObjectURL(url)),
  };
}
const rank = name => name === 'word/document.xml' ? 0 : /^xl\/worksheets\/sheet/.test(name) || /^ppt\/slides\/slide/.test(name) ? 1 : /sharedStrings|workbook\.xml$/.test(name) ? 2 : /_rels|theme|\[Content/.test(name) ? 9 : 5;
const all = (node, name) => [...node.getElementsByTagNameNS('*', name)];
const one = (node, name) => node?.getElementsByTagNameNS('*', name)[0] || null;
const kids = (node, name) => node ? [...node.children].filter(c => !name || c.localName === name) : [];
const kid = (node, name) => kids(node, name)[0] || null;
const attr = (node, name) => node?.getAttribute('w:' + name) ?? node?.getAttribute(name) ?? null;
const rid = (node, name = 'id') => node?.getAttributeNS(REL, name) || node?.getAttribute('r:' + name);
function resolve(folder, target) {
  const out = [];
  for (const step of (target[0] === '/' ? target.slice(1) : folder + target).split('/')) if (step === '..') out.pop(); else if (step && step !== '.') out.push(step);
  return out.join('/');
}
// One element per line, so that the XML can be read.
function indent(xml) {
  let depth = 0;
  return xml.replace(/>\s*</g, '>\n<').split('\n').map(line => {
    if (/^<\//.test(line)) depth = Math.max(0, depth - 1);
    const text = '  '.repeat(Math.min(depth, 40)) + line;
    if (/^<[^?!/]/.test(line) && !/\/>$/.test(line) && !/<\/[^>]+>$/.test(line)) depth++;
    return text;
  }).join('\n');
}

function unzip(buffer) {
  const view = new DataView(buffer), bytes = new Uint8Array(buffer), files = new Map();
  let end = bytes.length - 22;
  while (end >= 0 && view.getUint32(end, true) !== 0x06054b50) end--;
  if (end < 0) throw Error('damaged');
  let at = view.getUint32(end + 16, true);
  for (let n = view.getUint16(end + 10, true); n > 0 && view.getUint32(at, true) === 0x02014b50; n--) {
    const name = new TextDecoder().decode(bytes.subarray(at + 46, at + 46 + view.getUint16(at + 28, true)));
    files.set(name, { method: view.getUint16(at + 10, true), size: view.getUint32(at + 20, true), at: view.getUint32(at + 42, true) });
    at += 46 + view.getUint16(at + 28, true) + view.getUint16(at + 30, true) + view.getUint16(at + 32, true);
  }
  async function read(name) {
    const f = files.get(name);
    if (!f) throw Error('missing');
    const from = f.at + 30 + view.getUint16(f.at + 26, true) + view.getUint16(f.at + 28, true), data = bytes.subarray(from, from + f.size);
    if (f.method === 0) return data;
    if (f.method !== 8) throw Error('damaged');
    const reader = new Blob([data]).stream().pipeThrough(new DecompressionStream('deflate-raw')).getReader(), out = [];
    let size = 0;
    for (let part; !(part = await reader.read()).done;) {
      size += part.value.length;
      if (size > LIMIT) { void reader.cancel(); throw Error('large') }
      out.push(part.value);
    }
    return new Uint8Array(await new Blob(out).arrayBuffer());
  }
  return { names: [...files.keys()], has: name => files.has(name), bytes: read, text: async name => new TextDecoder().decode(await read(name)) };
}

/* Word: headings, lists, tables, character styles, links and pictures. Page layout is left out. */
async function word({ doc, rels, picture, esc, zip }) {
  const body = one(await doc('word/document.xml'), 'body'), links = await rels('word/document.xml'), heads = new Map(), listed = new Map(), ordered = new Set();
  if (zip.has('word/styles.xml')) for (const s of all(await doc('word/styles.xml'), 'style')) {
    const name = attr(kid(s, 'name'), 'val') || '', outline = attr(one(s, 'outlineLvl'), 'val'),
      level = /^heading (\d)/i.exec(name)?.[1] || (/^title$/i.test(name) ? 1 : outline === null || +outline > 8 ? 0 : +outline + 1);
    if (level) heads.set(attr(s, 'styleId'), Math.min(6, +level));
    const num = kid(kid(s, 'pPr'), 'numPr');
    if (num) listed.set(attr(s, 'styleId'), num);
  }
  if (zip.has('word/numbering.xml')) {
    const xml = await doc('word/numbering.xml'), kinds = new Map();
    for (const a of all(xml, 'abstractNum')) for (const l of kids(a, 'lvl')) kinds.set(attr(a, 'abstractNumId') + ':' + attr(l, 'ilvl'), attr(kid(l, 'numFmt'), 'val'));
    for (const n of kids(xml.documentElement, 'num')) for (let l = 0; l < 9; l++)
      if (!['bullet', 'none', undefined].includes(kinds.get(attr(kid(n, 'abstractNumId'), 'val') + ':' + l))) ordered.add(attr(n, 'numId') + ':' + l);
  }
  const on = (p, name) => { const v = kid(p, name); return !!v && !['0', 'false', 'none'].includes(attr(v, 'val')) };
  async function run(r) {
    let out = '';
    for (const c of kids(r)) {
      if (c.localName === 't') out += esc(c.textContent);
      else if (c.localName === 'tab') out += '&emsp;';
      else if (c.localName === 'br' || c.localName === 'cr') out += '<br>';
      else if (['drawing', 'pict', 'AlternateContent'].includes(c.localName)) {
        const seen = new Set(all(c, 'blip').map(b => rid(b, 'embed')).concat(all(c, 'imagedata').map(b => rid(b))));
        for (const id of seen) if (links.has(id)) out += await picture(links.get(id));
        if (!seen.size) out += esc(all(c, 't').map(t => t.textContent).join(''));
      }
    }
    const p = kid(r, 'rPr'), v = attr(kid(p, 'vertAlign'), 'val');
    if (!out || !p) return out;
    for (const [name, tag] of [['b', 'b'], ['i', 'i'], ['u', 'u'], ['strike', 's']]) if (on(p, name)) out = `<${tag}>${out}</${tag}>`;
    return v === 'superscript' ? `<sup>${out}</sup>` : v === 'subscript' ? `<sub>${out}</sub>` : out;
  }
  async function runs(node) {
    let out = '';
    for (const c of kids(node)) {
      if (c.localName === 'r') out += await run(c);
      else if (c.localName === 'oMath' || c.localName === 'oMathPara') out += `<code>${esc(all(c, 't').map(t => t.textContent).join(''))}</code>`;
      else if (['hyperlink', 'ins', 'smartTag', 'sdt', 'sdtContent', 'fldSimple'].includes(c.localName)) out += await runs(c);
    }
    return out;
  }
  async function blocks(node) {
    const out = [], open = [];
    const lists = to => { while (open.length > to) out.push(`</li></${open.pop()}>`) };
    for (const c of kids(node)) {
      if (c.localName === 'p') {
        const p = kid(c, 'pPr'), style = attr(kid(p, 'pStyle'), 'val'), head = heads.get(style), own = kid(p, 'numPr'), num = attr(kid(own, 'numId'), 'val') ? own : listed.get(style), html = await runs(c);
        const id = attr(kid(num, 'numId'), 'val');
        if (head) { lists(0); if (html) out.push(`<h${head}>${html}</h${head}>`) }
        else if (id && id !== '0') {
          const level = Math.min(8, +attr(kid(num, 'ilvl'), 'val') || 0), tag = ordered.has(id + ':' + level) ? 'ol' : 'ul';
          lists(level + 1);
          if (open.length === level + 1 && open.at(-1) === tag) out.push('</li><li>');
          else { lists(level); while (open.length <= level) { open.push(tag); out.push(`<${tag}><li>`) } }
          out.push(html);
        } else { lists(0); const align = attr(kid(p, 'jc'), 'val'); out.push(`<p${['center', 'right'].includes(align) ? ` style="text-align:${align}"` : ''}>${html || '&nbsp;'}</p>`) }
      } else if (c.localName === 'tbl') {
        lists(0);
        const rows = [];
        for (const tr of kids(c, 'tr')) {
          const cells = [];
          for (const tc of kids(tr, 'tc')) {
            const p = kid(tc, 'tcPr'), span = Math.min(COLS, +attr(kid(p, 'gridSpan'), 'val') || 1), merge = kid(p, 'vMerge');
            cells.push(`<td${span > 1 ? ` colspan="${span}"` : ''}>${merge && attr(merge, 'val') !== 'restart' ? '' : await blocks(tc)}</td>`);
          }
          rows.push(`<tr>${cells.join('')}</tr>`);
        }
        out.push(`<div class="fpscroll"><table>${rows.join('')}</table></div>`);
      } else if (c.localName === 'sdt') { lists(0); out.push(await blocks(kid(c, 'sdtContent'))) }
    }
    lists(0);
    return out.join('');
  }
  return `<article class="fpdoc">${await blocks(body)}</article>`;
}

/* Excel: one table for each sheet, with merged cells, dates and percentages shown as written. */
const column = ref => [...ref.replace(/[^A-Z]/g, '')].reduce((n, c) => n * 26 + c.charCodeAt(0) - 64, 0) - 1;
const letter = n => (n >= 26 ? letter(Math.floor(n / 26) - 1) : '') + String.fromCharCode(65 + n % 26);
async function sheet({ doc, rels, esc, zip }) {
  const book = await doc('xl/workbook.xml'), links = await rels('xl/workbook.xml'), epoch = attr(one(book, 'workbookPr'), 'date1904');
  const strings = zip.has('xl/sharedStrings.xml') ? kids((await doc('xl/sharedStrings.xml')).documentElement, 'si').map(si =>
    [...kids(si, 't'), ...kids(si, 'r').flatMap(r => kids(r, 't'))].map(t => t.textContent).join('')) : [];
  const formats = [];
  if (zip.has('xl/styles.xml')) {
    const xml = await doc('xl/styles.xml'), own = new Map(all(xml, 'numFmt').map(f => [f.getAttribute('numFmtId'), f.getAttribute('formatCode') || '']));
    for (const x of kids(one(xml, 'cellXfs'), 'xf')) {
      const id = +x.getAttribute('numFmtId'), code = (own.get(String(id)) || '').replace(/"[^"]*"|\[[^\]]*\]|\\./g, '');
      formats.push(id === 14 || id === 15 || id === 16 || id === 17 ? 'date' : id === 22 ? 'both' : id >= 18 && id <= 21 || id >= 45 && id <= 47 ? 'time' : id === 9 || id === 10 || /%/.test(code) ? 'percent' :
        /[yd]/i.test(code) ? /h/i.test(code) ? 'both' : 'date' : /h|s/i.test(code) ? 'time' : '');
    }
  }
  function number(raw, how) {
    const n = Number(raw);
    if (!Number.isFinite(n)) return raw;
    if (how === 'percent') return +(n * 100).toFixed(4) + '%';
    if (!how) return String(+n.toPrecision(15));
    const iso = new Date(Math.round((n + (epoch === '1' || epoch === 'true' ? 1462 : 0) - 25569) * 86400) * 1000);
    if (Number.isNaN(+iso)) return raw;
    const [day, time] = iso.toISOString().slice(0, 19).split('T');
    return how === 'date' ? day : how === 'time' ? time : day + ' ' + time;
  }
  function value(c) {
    const type = c.getAttribute('t'), v = kid(c, 'v')?.textContent ?? '';
    if (type === 's') return strings[+v] ?? '';
    if (type === 'inlineStr') return all(c, 't').map(t => t.textContent).join('');
    if (type === 'b') return v === '1' ? 'TRUE' : 'FALSE';
    return v === '' || type === 'str' || type === 'e' || type === 'd' ? v : number(v, formats[+c.getAttribute('s')]);
  }
  const out = [];
  for (const s of all(book, 'sheet')) {
    const file = links.get(rid(s));
    if (!file || !zip.has(file) || !/worksheets\//.test(file)) continue;
    const xml = await doc(file), rows = [], spans = new Map(), hidden = new Set();
    let width = 0, more = false, next = 0;
    for (const row of kids(one(xml, 'sheetData'), 'row')) {
      const y = +row.getAttribute('r') - 1 >= 0 ? +row.getAttribute('r') - 1 : next;
      next = y + 1;
      if (y >= ROWS) { more = true; break }
      const line = rows[y] = [];
      let x = 0;
      for (const c of kids(row, 'c')) {
        const ref = c.getAttribute('r'); if (ref) x = column(ref);
        if (x >= COLS) { more = true; break }
        const text = value(c), formula = kid(c, 'f')?.textContent;
        if (text !== '') { line[x] = { text, formula, right: !c.getAttribute('t') }; width = Math.max(width, x + 1) }
        x++;
      }
    }
    while (rows.length && !rows.at(-1)?.some(Boolean)) rows.pop();
    for (const m of all(xml, 'mergeCell')) {
      const [a, b = a] = (m.getAttribute('ref') || '').split(':'), x = column(a), y = +a.replace(/\D/g, '') - 1, x2 = Math.min(column(b), width - 1), y2 = Math.min(+b.replace(/\D/g, '') - 1, rows.length - 1);
      if (!(x2 >= x && y2 >= y)) continue;
      spans.set(y + ':' + x, [y2 - y + 1, x2 - x + 1]);
      for (let i = y; i <= y2; i++) for (let j = x; j <= x2; j++) if (i !== y || j !== x) hidden.add(i + ':' + j);
    }
    // A cell's place in the row is its column, unless a merge hides some before it: then it says so.
    const html = Array.from({ length: rows.length }, (_, y) => { let gone = 0; return `<tr><th scope="row">${y + 1}</th>${Array.from({ length: width }, (_, x) => {
      if (hidden.has(y + ':' + x)) { gone++; return '' }
      const c = rows[y]?.[x], [h, w] = spans.get(y + ':' + x) || [1, 1];
      return `<td${gone ? ` data-x="${x + 1}"` : ''}${h > 1 ? ` rowspan="${h}"` : ''}${w > 1 ? ` colspan="${w}"` : ''}${c?.right ? ' class="n"' : ''}${c?.formula ? ` title="=${esc(c.formula)}"` : ''}>${esc(c?.text ?? '')}</td>`;
    }).join('')}</tr>` }).join('');
    out.push({ name: s.getAttribute('name') || '工作表', html: rows.length ? `<table class="fpgrid"><thead><tr><th></th>${Array.from({ length: width }, (_, x) => `<th scope="col">${letter(x)}</th>`).join('')}</tr></thead><tbody>${html}</tbody></table>${
      more ? `<p class="fpnote">只显示前 ${ROWS} 行、${COLS} 列，完整内容请下载。</p>` : ''}` : '<p class="fpnote">这张工作表是空的。</p>' });
  }
  if (!out.length) return '<p class="fpnote">没有可以显示的工作表。</p>';
  return `<div class="fpsheets"><div class="fptabs" role="tablist">${out.map((s, i) => `<button type="button" role="tab" data-fp-sheet="${i}" aria-selected="${!i}">${esc(s.name)}</button>`).join('')}</div>${
    out.map((s, i) => `<div class="fpscroll" data-sheet="${i}"${i ? ' hidden' : ''}>${s.html}</div>`).join('')}</div>`;
}

/* PowerPoint: the words, tables and pictures of each slide in order. Positions and animations are left out. */
async function slides({ doc, rels, picture, esc, zip }) {
  const links = await rels('ppt/presentation.xml'), out = [];
  const lines = body => kids(body, 'p').map(p => ({ level: Math.min(4, +kid(p, 'pPr')?.getAttribute('lvl') || 0), text: [...p.children].map(r => r.localName === 'br' ? '\n' : all(r, 't').map(t => t.textContent).join('')).join('') })).filter(l => l.text.trim());
  async function shapes(tree, map) {
    let html = '';
    for (const c of kids(tree)) {
      if (c.localName === 'grpSp') html += await shapes(c, map);
      else if (c.localName === 'pic') html += await picture(map.get(rid(one(c, 'blip'), 'embed')));
      else if (c.localName === 'graphicFrame') {
        const t = one(c, 'tbl');
        html += t ? `<div class="fpscroll"><table>${kids(t, 'tr').map(r => `<tr>${kids(r, 'tc').map(d => `<td>${lines(kid(d, 'txBody')).map(l => esc(l.text)).join('<br>')}</td>`).join('')}</tr>`).join('')}</table></div>` : '<p class="fpnote">［图表］</p>';
      } else if (c.localName === 'sp') {
        const kind = one(kid(c, 'nvSpPr'), 'ph')?.getAttribute('type'), text = lines(kid(c, 'txBody'));
        if (['sldNum', 'dt', 'ftr'].includes(kind) || !text.length) continue;
        html += /title/i.test(kind || '') ? `<h3>${text.map(l => esc(l.text)).join('<br>')}</h3>` : text.map(l => `<p style="margin-left:${l.level * 1.4}em">${esc(l.text).replaceAll('\n', '<br>')}</p>`).join('');
      }
    }
    return html;
  }
  for (const s of all(await doc('ppt/presentation.xml'), 'sldId')) {
    const file = links.get(rid(s));
    if (!file || !zip.has(file)) continue;
    out.push(`<section class="fpslide"><small>${out.length + 1}</small>${await shapes(one(await doc(file), 'spTree'), await rels(file)) || '<p class="fpnote">这一页没有文字</p>'}</section>`);
  }
  return `<div class="fpslides">${out.join('')}<p class="fpnote">按顺序显示每页的文字、表格和图片，不含排版和动画。</p></div>`;
}
