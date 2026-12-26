/* Shows one file of a device in place: pictures, media, PDF, Office, tables, Markdown, notebooks, code.
 * Files come from other machines: text is escaped, HTML and SVG never run in this page. */
const OFFICE = new Set(['docx', 'docm', 'xlsx', 'xlsm', 'pptx', 'pptm']);
const OLD_OFFICE = new Set(['doc', 'xls', 'ppt', 'rtf', 'odt', 'ods', 'odp']);
const IMAGE = new Set(['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'ico', 'avif']);
const VIDEO = new Set(['mp4', 'webm', 'mov', 'm4v']), AUDIO = new Set(['mp3', 'wav', 'ogg', 'm4a', 'flac']);
const BINARY = new Set('zip tar gz tgz 7z rar xz bz2 whl jar exe msi dll so o a bin pt pth ckpt safetensors onnx h5 hdf5 npy npz pkl pickle parquet arrow feather db sqlite sqlite3 pyc woff woff2 ttf tif tiff heic mkv avi iso img dmg deb rpm class'.split(' '));
const RICH = new Set(['md', 'markdown', 'csv', 'tsv', 'json', 'ipynb', 'html', 'htm', 'svg']);
const TEXT_MAX = 2 ** 20, OFFICE_MAX = 30 * 2 ** 20;
const windows = path => /^[A-Za-z]:/.test(path);
const slash = path => windows(path) ? '\\' : '/';
const join = (folder, name) => folder.replace(/[\\/]+$/, '') + slash(folder) + name;
const base = path => path.split(/[\\/]/).filter(Boolean).pop() || path;
const parent = path => { const cut = path.replace(/[\\/]+$/, '').replace(/[^\\/]+$/, ''); return cut.length > 1 && !/^[A-Za-z]:\\$/.test(cut) ? cut.replace(/[\\/]+$/, '') : cut };
const ext = name => /\.([a-z0-9]{1,12})$/i.exec(name)?.[1].toLowerCase() || '';
const inside = (path, root) => path === root || path.startsWith(root.replace(/[\\/]+$/, '') + slash(root));
const volume = n => { const units = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0; while (n >= 1024 && i < 4) { n /= 1024; i++ } return (i && n < 10 ? n.toFixed(1) : Math.round(n)) + ' ' + units[i] };

const filesApi = id => '/v1/devices/' + id + '/files';
const fileAddress = (id, path, inline) => filesApi(id) + '/download?' + new URLSearchParams({ path, ...(inline ? { inline: 'true' } : {}) });
const day = at => { const d = new Date(at * 1000), now = new Date(); return d.toLocaleString('zh-CN', d.getFullYear() === now.getFullYear() ? { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' } : { year: 'numeric', month: 'numeric', day: 'numeric' }) };
const FILE_WHY = { missing: '这个路径不存在', outside: '不在这台设备允许的文件夹内（在设备上运行 mantle device allow --all 可开放全部）', denied: '运行设备客户端的系统账户没有读取权限',
  in_use: '这个文件夹正被另一个程序占用', link: '路径经过一个链接，请从实际位置打开', unreadable: '设备上的系统拒绝读取这个位置' };
const fileProblem = e => e?.offline ? '网络断开了' : FILE_WHY[e?.details?.reason] || ({ 403: '没有权限访问', 404: '打不开：路径不存在、设备上没有读取权限，或不在允许的文件夹内', 409: '文件刚被修改，或设备客户端版本过旧', 422: '请填写完整路径', 429: '同时传输太多，请稍后再试', 503: '设备离线', 504: '设备没有及时回应' })[e?.status] || '没有读取成功';

// Resolves to the path of the new folder, or throws a sentence to show.
async function makeFolder(API, device, folder, typed) {
  const name = typed.trim(), path = join(folder, name);
  if (!name) throw '请填写文件夹名称';
  if (/^\.+$/.test(name) || (windows(folder) ? /[\\/:*?"<>|]|\.$/ : /[\\/]/).test(name)) throw '名称里有不能用的字符';
  try { await API.post(filesApi(device) + '/folder', { path, confirm: true }) }
  catch (e) {
    throw e?.code === 'already_exists' ? '已经有同名的文件或文件夹' : e?.details?.reason === 'files.mkdir.v1' ? '这台设备的客户端版本过旧，更新后才能新建文件夹'
      : e?.details?.reason === 'denied' ? '运行设备客户端的系统账户不能在这里新建' : e?.status === 422 ? '这个名称不能用' : '没有建成：' + fileProblem(e);
  }
  return path;
}

/* view(): the element to fill. tools(file): more buttons for its header. painted(file, body): after every drawing. */
function fileViewer({ API, esc, ic, fileMark, uiState }, { view, device, close = '关闭', tools = () => '', painted = () => {}, pdf = null, source: from = null }) {
  let file = null, look = 0, office = null;
  const api = () => filesApi(device()), address = from?.address || ((path, inline) => fileAddress(device(), path, inline));
  function leave() {
    look++; file = null; office?.close(); office = null;
    const v = view(); if (v) { v.hidden = true; v.innerHTML = '' }
  }
  const kindOf = name => { const x = ext(name); return OFFICE.has(x) ? 'office' : IMAGE.has(x) ? 'image' : VIDEO.has(x) ? 'video' : AUDIO.has(x) ? 'audio' : x === 'pdf' ? 'pdf' : BINARY.has(x) || OLD_OFFICE.has(x) ? 'binary' : 'text' };
  const both = f => f.kind === 'office' || f.kind === 'text' && RICH.has(f.ext);
  async function open({ path, name = base(path), size = 0, mtime, mode = 'preview' }) {
    leave();
    // A link shows its own name but opens, and is judged by, the file behind it.
    file = { path, name, ext: ext(name), size, mtime, kind: kindOf(name), mode };
    show(); await fill();
  }
  function show() {
    const v = view(), f = file;
    v.hidden = false;
    v.innerHTML = `<header><button type="button" class="iconbtn sm fpback" data-fp="close" aria-label="${close}" title="关闭">${ic('x', 15)}</button>${fileMark(f.name)}<div class="fpn"><b title="${esc(f.path)}">${esc(f.name)}</b><small>${volume(f.size)}${f.mtime ? ' · ' + day(f.mtime) : ''}</small></div>
      ${both(f) ? `<div class="seg2" role="group" aria-label="显示方式">${[['preview', '预览'], ['source', '源代码']].map(([k, l]) => `<button type="button" data-fp-mode="${k}" aria-pressed="${f.mode === k}">${l}</button>`).join('')}</div>` : ''}
      ${tools(f)}${from ? '' : `<button type="button" class="iconbtn sm" data-fp="copy" aria-label="复制路径" title="复制路径">${ic('copy', 15)}</button>`}<a class="btn primary sm2" href="${esc(address(f.path))}" download="${esc(f.name)}">${ic('download', 14)} 下载</a></header><div class="fpbody scroll" tabindex="0"></div>`;
  }
  const failed = (text, retry = true) => uiState('error', text, { action: retry ? '<button type="button" class="btn sm2" data-fp="again">重试</button>' : '' });
  async function fill() {
    const now = ++look, f = file, body = view().querySelector('.fpbody'), source = f.mode === 'source';
    const put = html => { if (now === look && file === f && body.isConnected) { body.innerHTML = html; body.scrollTop = 0; painted(f, body); return true } return false };
    const inline = esc(address(f.path, true));
    if (f.kind === 'image') return void put(`<div class="fpmedia"><img src="${inline}" alt="${esc(f.name)}" data-fp-zoom></div>`);
    if (f.kind === 'video') return void put(`<div class="fpmedia"><video src="${inline}" controls preload="metadata"></video></div>`);
    if (f.kind === 'audio') return void put(`<div class="fpmedia"><audio src="${inline}" controls preload="metadata"></audio></div>`);
    if (f.kind === 'pdf' && pdf && await pdf(f, body, () => now === look && body.isConnected)) return;
    if (f.kind === 'pdf') return void put(`<iframe class="fpframe" src="${inline}" title="${esc(f.name)}"></iframe>`);
    if (f.kind === 'binary') return void put(uiState('empty', OLD_OFFICE.has(f.ext) ? '旧版 Office 格式不能在这里预览' : '这类文件不能预览', { icon: 'file', hint: OLD_OFFICE.has(f.ext) ? '请下载后打开，或另存为 docx / xlsx / pptx。' : '可以下载后查看。' }));
    put(uiState('loading', '正在读取文件…', { lines: 6 }));
    try { put(f.kind === 'office' ? await officeHtml(f, source, now) : await textHtml(f, source)) }
    catch (e) {
      const text = { damaged: '文件已损坏或加了密码，无法解析。', unknown: '不认识这个文件的内容。', large: '文件太大，请下载后查看。' }[e?.message];
      put(failed(text || (e?.message === 'load' ? '预览组件没有加载出来。' : fileProblem(e)), !text));
    }
  }
  async function officeHtml(f, source, now) {
    if (f.size > OFFICE_MAX) throw Error('large');
    if (!office) {
      const [reader, reply] = await Promise.all([import('/studio/office.js?v=__OFFICE_TAG__').catch(() => { throw Error('load') }), fetch(address(f.path), { credentials: 'same-origin' })]);
      if (!reply.ok) throw Object.assign(Error('read'), { status: reply.status });
      const made = await reader.openOffice(await reply.arrayBuffer(), esc);
      if (now !== look) { made.close(); return '' }
      office = made;
    }
    if (!source) return f.html ??= await office.render();
    f.part = office.parts.includes(f.part) ? f.part : office.parts[0];
    return `<div class="fpparts"><label>文件内部的 XML<select class="field" data-fp-part>${office.parts.map(p => `<option${p === f.part ? ' selected' : ''}>${esc(p)}</option>`).join('')}</select></label></div>` + code(await office.source(f.part), 'xml');
  }
  async function textHtml(f, source) {
    if (f.text === undefined) {
      const reply = await (from ? from.text(TEXT_MAX) : fetch(api() + '/content?' + new URLSearchParams({ path: f.path, length: String(TEXT_MAX) }), { credentials: 'same-origin' }));
      if (!reply.ok) throw Object.assign(Error('read'), { status: reply.status });
      const bytes = new Uint8Array(await reply.arrayBuffer()), head = bytes.subarray(0, 8000);
      f.cut = +(reply.headers.get('X-File-Size') || f.size) > bytes.length;
      const wide = head[0] === 0xff && head[1] === 0xfe ? 'utf-16le' : head[0] === 0xfe && head[1] === 0xff ? 'utf-16be' : '';
      if (!wide && head.includes(0)) f.text = null;
      else {
        // A cut can fall inside the last character: that is no reason to doubt the encoding.
        const read = name => new TextDecoder(name, { fatal: true }).decode(bytes, { stream: f.cut });
        f.enc = wide || 'utf-8'; f.bom = head[0] === 0xef && head[1] === 0xbb && head[2] === 0xbf;
        try { f.text = read(f.enc) } catch { f.enc = ''; try { f.text = read('gb18030') } catch { f.text = new TextDecoder().decode(bytes) } }
      }
    }
    if (f.text === null) return uiState('empty', '这是二进制文件，不能预览', { icon: 'file', hint: '可以下载后查看。' });
    const note = f.cut ? `<p class="fpnote">文件较大，只显示开头 1 MB，完整内容请下载。</p>` : '';
    if (!f.text.trim()) return '<p class="fpnote">这是空文件。</p>';
    return note + (source || !RICH.has(f.ext) ? code(f.text, f.ext) : rich(f));
  }
  function rich(f) {
    const t = f.text;
    if (f.ext === 'md' || f.ext === 'markdown') return `<article class="fpdoc fpmd">${markdown(t.replace(/^\uFEFF?---\n[\s\S]*?\n---\n/, ''), new Map())}</article>`;
    if (f.ext === 'csv' || f.ext === 'tsv') return table(t, f.ext === 'tsv' ? '\t' : null);
    if (f.ext === 'svg') return `<div class="fpmedia"><img src="${esc(address(f.path, true))}" alt="${esc(f.name)}" data-fp-zoom></div>`;
    // No scripts, forms, links out or access to this page. Outside pictures stay blocked by the page policy.
    if (f.ext === 'html' || f.ext === 'htm') return `<iframe class="fpframe" sandbox="" referrerpolicy="no-referrer" title="${esc(f.name)}" srcdoc="${esc(t)}"></iframe>`;
    try {
      const value = JSON.parse(t);
      if (f.ext === 'ipynb' && Array.isArray(value?.cells)) return notebook(value);
      return `<div class="fptree">${tree(value, 0)}</div>`;
    } catch { return `<p class="fpnote">${f.cut ? '文件不完整，按源代码显示。' : '不是有效的 JSON，按源代码显示。'}</p>` + code(t, 'json') }
  }
  function tree(v, depth, key) {
    const name = key === undefined ? '' : `<b>${esc(String(key))}</b>: `;
    if (v === null || typeof v !== 'object') return `<div>${name}<span class="${typeof v === 'string' ? 's' : 'n'}">${esc(JSON.stringify(v).slice(0, 5000))}</span></div>`;
    const list = Object.entries(v), [a, b] = Array.isArray(v) ? '[]' : '{}';
    if (!list.length) return `<div>${name}${a}${b}</div>`;
    if (depth > 30) return `<div>${name}…</div>`;
    return `<details${depth < 2 && list.length <= 200 ? ' open' : ''}><summary>${name}${a} <small>${list.length} 项</small> ${b}</summary>${list.slice(0, 1000).map(([k, x]) => tree(x, depth + 1, k)).join('')}${list.length > 1000 ? `<div class="fpnote">还有 ${list.length - 1000} 项，请看源代码。</div>` : ''}</details>`;
  }
  function table(text, sep) {
    const first = text.slice(0, text.indexOf('\n') >>> 0);
    sep ??= [',', ';', '\t'].map(s => [s, first.split(s).length]).sort((a, b) => b[1] - a[1])[0][0];
    const out = [[]]; let cell = '', quoted = false, more = false;
    for (let i = text[0] === '\uFEFF' ? 1 : 0; i < text.length; i++) {
      const c = text[i];
      if (quoted) { if (c !== '"') cell += c; else if (text[i + 1] === '"') { cell += c; i++ } else quoted = false }
      else if (c === '"' && !cell) quoted = true;
      else if (c === sep) { out.at(-1).push(cell); cell = '' }
      else if (c === '\n') { out.at(-1).push(cell.replace(/\r$/, '')); cell = ''; if (out.length > 1000) { more = true; break } out.push([]) }
      else cell += c;
    }
    if (cell || out.at(-1).length) out.at(-1).push(cell); else if (!more) out.pop();
    const width = Math.min(100, out.reduce((n, r) => Math.max(n, r.length), 0)), [top = [], ...rest] = out;
    const cells = (r, tag) => Array.from({ length: width }, (_, i) => `<${tag}${tag === 'td' && r[i] && Number.isFinite(+r[i]) ? ' class="n"' : ''}>${esc(r[i] ?? '')}</${tag}>`).join('');
    return `<div class="fpscroll"><table class="fpgrid"><thead><tr><th></th>${cells(top, 'th')}</tr></thead><tbody>${rest.map((r, i) => `<tr><th scope="row">${i + 1}</th>${cells(r, 'td')}</tr>`).join('')}</tbody></table></div>${more ? '<p class="fpnote">只显示前 1000 行，完整内容请下载。</p>' : ''}`;
  }
  function notebook(book) {
    const text = v => Array.isArray(v) ? v.join('') : String(v ?? ''), plain = v => esc(text(v).replace(/\u001b\[[0-9;]*m/g, ''));
    const lang = book.metadata?.language_info?.name === 'python' || !book.metadata?.language_info ? 'py' : '';
    return `<div class="fpnb">${book.cells.map(c => c.cell_type === 'markdown' ? `<article class="fpdoc fpmd">${markdown(text(c.source), new Map())}</article>` : `<div class="fpcell"><small>[${c.execution_count ?? ' '}]</small>${code(text(c.source), lang, true)}${(c.outputs || []).map(o => {
      const d = o.data || {}, image = ['image/png', 'image/jpeg'].find(k => d[k]);
      if (image) return `<img src="data:${image};base64,${esc(text(d[image]).replace(/\s/g, ''))}" alt="输出图像">`;
      const out = o.output_type === 'error' ? text(o.traceback?.join?.('\n') || o.evalue) : text(o.text ?? d['text/plain']);
      return out ? `<pre class="fpout${o.output_type === 'error' ? ' bad' : ''}">${plain(out)}</pre>` : '';
    }).join('')}</div>`).join('')}</div>`;
  }
  // Colours for comments, strings, numbers and common keywords: enough to read by, in any language.
  const WORDS = new Set('and as assert async await break case catch class const continue def default del do elif else enum except export extends false False finally fn for from func function global if impl import in interface is lambda let match mod mut new nil None nonlocal not null or package pass private protected pub public raise return self static struct super switch this throw true True try type typeof use var void while with yield then fi done esac echo local'.split(' '));
  const HASH = new Set(['py', 'sh', 'bash', 'zsh', 'yaml', 'yml', 'toml', 'rb', 'r', 'conf', 'cfg', 'ini', 'dockerfile', 'makefile', 'mk', 'ps1', 'jl', 'pl', 'env']);
  const PLAIN = new Set(['', 'txt', 'log', 'md', 'markdown', 'csv', 'tsv', 'bib', 'out', 'err']);
  function colour(text, lang) {
    if (PLAIN.has(lang) || text.length > 300000) return esc(text);
    if (['xml', 'html', 'htm', 'svg', 'vue'].includes(lang)) return esc(text).replace(/(&lt;\/?)([\w:.-]+)/g, '$1<b>$2</b>').replace(/([\w:.-]+)=(&quot;.*?&quot;)/g, '<u>$1</u>=<s>$2</s>');
    const comment = HASH.has(lang) ? '#[^\\n]*' : lang === 'tex' ? '%[^\\n]*' : lang === 'sql' || lang === 'lua' ? '--[^\\n]*' : '\\/\\/[^\\n]*|\\/\\*[\\s\\S]*?\\*\\/';
    const token = new RegExp(`(${comment})|("""[\\s\\S]*?"""|'''[\\s\\S]*?'''|"(?:\\\\.|[^"\\\\\\n])*"|'(?:\\\\.|[^'\\\\\\n])*'|\`(?:\\\\.|[^\`\\\\])*\`)|\\b(\\d[\\w.]*)|([A-Za-z_]\\w*)`, 'g');
    let out = '', at = 0;
    for (const m of text.matchAll(token)) {
      const tag = m[1] ? 'i' : m[2] ? 's' : m[3] ? 'u' : WORDS.has(m[4]) ? 'b' : '';
      if (!tag) continue;
      out += esc(text.slice(at, m.index)) + `<${tag}>${esc(m[0])}</${tag}>`; at = m.index + m[0].length;
    }
    return out + esc(text.slice(at));
  }
  function code(text, lang, bare) {
    const clean = text.replace(/\r\n?/g, '\n').replace(/\n$/, ''), html = colour(clean, lang);
    return `<div class="fpcode${bare ? ' bare' : ''}">${bare ? '' : `<pre class="fpln" aria-hidden="true">${Array.from({ length: clean.split('\n').length }, (_, i) => i + 1).join('\n')}</pre>`}<pre><code>${html}</code></pre></div>`;
  }
  const chip = v => esc(String(v)), mathReady = () => { if (file && ['md', 'markdown', 'ipynb'].includes(file.ext) && file.mode === 'preview') void fill() };
  /*@MARKDOWN@*/
  function click(b) {
    const d = b.dataset;
    if ('fpZoom' in d) { b.closest('.fpmedia').classList.toggle('full'); return true }
    if (d.fpMode) { file.mode = d.fpMode; view().querySelectorAll('[data-fp-mode]').forEach(x => x.setAttribute('aria-pressed', String(x === b))); void fill(); return true }
    if (d.fpSheet) { const box = b.closest('.fpsheets'); box.querySelectorAll('[data-sheet]').forEach(x => { x.hidden = x.dataset.sheet !== d.fpSheet }); box.querySelectorAll('[data-fp-sheet]').forEach(x => x.setAttribute('aria-selected', String(x === b))); return true }
    if (d.fp === 'again') { void fill(); return true }
    return false;
  }
  function change(field) { if (field.matches('[data-fp-part]')) { file.part = field.value; void fill() } }
  // An image or player that cannot be read says so instead of showing a broken picture.
  document.addEventListener('error', e => { const box = view(); if (box && e.target.closest?.('.fpmedia') && box.contains(e.target)) box.querySelector('.fpbody').innerHTML = failed('浏览器打不开这个文件，请下载后查看。', false) }, true);
  return { open, leave, fill, click, change, code, get file() { return file } };
}
