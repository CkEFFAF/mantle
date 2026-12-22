/* The file panel (m35 §4.5): browse a whole device, look at files in place and download them.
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

export function mountFiles({ LIVE, API, esc, ic, fileMark, uiState, toast, load, save, openPanel, render, renderMgmt, S }) {
  const store = 'files.' + LIVE.uid, kept = load(store, {}) || {};
  const root = Object.assign(document.createElement('div'), { className: 'fp' });
  let devices = null, cards = [], picking = false, device = kept.device || null, places = null, folder = null, entries = [], next = null, turn = 0, problem = null, busy = false;
  let order = kept.order || 'name', down = !!kept.down, dots = !!kept.dots, filter = '', found = null;
  let file = null, look = 0, office = null, typing = false;
  const remember = () => save(store, { device, folders: { ...(load(store, {})?.folders), ...(device && folder ? { [device]: folder } : {}) }, order, down, dots });
  const api = () => '/v1/devices/' + device + '/files';
  const address = (path, inline) => api() + '/download?' + new URLSearchParams({ path, ...(inline ? { inline: 'true' } : {}) });
  const date = at => { const d = new Date(at * 1000), now = new Date(); return d.toLocaleString('zh-CN', d.getFullYear() === now.getFullYear() ? { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' } : { year: 'numeric', month: 'numeric', day: 'numeric' }) };
  const why = e => e?.offline ? '网络断开了' : ({ 403: '没有权限访问', 404: '打不开：路径不存在、设备上没有读取权限，或不在允许的文件夹内', 409: '文件刚被修改，或设备客户端版本过旧', 422: '请填写完整路径', 429: '同时传输太多，请稍后再试', 503: '设备离线', 504: '设备没有及时回应' })[e?.status] || '没有读取成功';

  // Devices and folders -----------------------------------------------------------------------
  async function start(wanted, path) {
    const now = ++turn;
    problem = null; busy = true; paint();
    try {
      const reply = await API.get('/v1/devices/overview');
      if (now !== turn) return;
      devices = reply.items.map(c => c.device).filter(d => !d.shared_by && !d.revoked_at).sort((a, b) => (b.status === 'online') - (a.status === 'online') || a.name.localeCompare(b.name, 'zh-CN'));
      cards = reply.items;
      // Opened without saying which device: choose first, unless there is only one.
      const pick = wanted ? devices.find(d => d.id === wanted) : devices.length === 1 && devices[0];
      busy = false;
      if (!pick && devices.length) { leave(); picking = true; folder = null; places = null; return paint() }
      if (!pick) { device = null; return paint() }
      await enter(pick.id, path);
    } catch (e) { if (now === turn) { busy = false; problem = why(e); paint() } }
  }
  async function enter(id, path) {
    const now = ++turn, online = devices.find(d => d.id === id)?.status === 'online';
    leave(); picking = false; device = id; places = null; folder = null; entries = []; next = null; found = null; filter = ''; problem = online ? null : '设备离线，上线后点刷新。'; busy = online;
    paint();
    if (!online) return;
    try {
      const reply = await API.post('/v1/devices/' + id + '/invoke', { op: 'system.info', args: {}, timeout_s: 20 });
      if (now !== turn) return;
      const roots = reply.ok && Array.isArray(reply.data?.allowed) ? reply.data.allowed.filter(v => typeof v === 'string') : [];
      const home = typeof reply.data?.home === 'string' && roots.some(r => inside(reply.data.home, r)) ? reply.data.home : null;
      places = { roots, home }; busy = false;
      const last = load(store, {})?.folders?.[id];
      if (!roots.length) return paint();
      const start = path || (last && roots.some(r => inside(last, r)) ? last : home || roots[0]);
      if (!await go(start) && start !== (home || roots[0]) && !path) await go(home || roots[0]);
    } catch (e) { if (now === turn) { busy = false; problem = why(e); paint() } }
  }
  async function go(path, cursor) {
    const now = ++turn;
    busy = true; if (!cursor) problem = null; paint();
    try {
      const page = await API.get(api() + '?' + new URLSearchParams({ path, limit: '500', ...(cursor ? { cursor } : {}) }));
      if (now !== turn) return true;
      if (path !== folder) { leave(); filter = '' }
      entries = cursor ? [...entries, ...page.entries] : page.entries;
      folder = path; next = page.next_cursor; found = null; busy = false; typing = false;
      remember(); paint();
      if (!cursor) root.querySelector('.fplist')?.scrollTo(0, 0);
      return true;
    } catch (e) {
      if (now !== turn) return true;
      busy = false; problem = `「${path}」${why(e)}`; paint();
      return false;
    }
  }
  async function search(word) {
    const now = ++turn;
    busy = true; paint();
    try {
      const query = /[*?[]/.test(word) ? word : '*' + word + '*';
      const reply = await API.post(api() + '/search', { root: folder, query, mode: 'name', limit: 200 });
      if (now !== turn) return;
      found = { word, rows: reply.matches, more: reply.truncated };
    } catch (e) { if (now === turn) problem = '搜索没有完成：' + why(e) }
    if (now === turn) { busy = false; paint() }
  }
  const pathOf = e => e.target || e.path || join(folder, e.name);
  function rows() {
    const list = found ? found.rows : entries.filter(e => (dots || e.name[0] !== '.') && e.name.toLowerCase().includes(filter.toLowerCase()));
    const by = { name: (a, b) => a.name.localeCompare(b.name, 'zh-CN', { numeric: true }), size: (a, b) => a.size - b.size, mtime: (a, b) => a.mtime - b.mtime }[order];
    return [...list].sort((a, b) => (b.kind === 'dir') - (a.kind === 'dir') || (down ? -1 : 1) * by(a, b));
  }

  // Drawing -----------------------------------------------------------------------------------
  function crumbs() {
    if (typing) return `<form class="fppath" data-fp-goto><input class="field" name="path" aria-label="输入路径" value="${esc(folder || '')}" autocomplete="off" spellcheck="false"><button class="btn sm2">前往</button></form>`;
    const top = places.roots.filter(r => inside(folder, r)).sort((a, b) => a.length - b.length)[0] || folder;
    let at = top;
    const steps = [[top, top === '/' ? '/' : top.replace(/\\$/, '')], ...folder.slice(top.length).split(/[\\/]/).filter(Boolean).map(name => [at = join(at, name), name])];
    return `<nav class="fpcrumb" aria-label="当前位置">${steps.map(([path, name], i) => `<button type="button" data-fp-go="${esc(path)}"${i === steps.length - 1 ? ' aria-current="true"' : ''}>${esc(name)}</button>`).join('<i aria-hidden="true">›</i>')}<button type="button" class="iconbtn sm" data-fp="type" aria-label="输入路径" title="输入路径">${ic('pen', 13)}</button></nav>`;
  }
  const head = () => picking ? '' : `<div class="fptop">${devices?.length > 1 ? `<button type="button" class="iconbtn sm" data-fp="devices" aria-label="选择设备" title="选择设备">${ic('grid', 15)}</button>` : ''}<select class="field" data-fp-device aria-label="设备">${(devices || []).map(d => `<option value="${d.id}"${d.id === device ? ' selected' : ''}>${esc(d.name)}${d.status === 'online' ? '' : '（离线）'}</option>`).join('')}</select>${
    places?.home ? `<button type="button" class="btn sm2" data-fp-go="${esc(places.home)}">主目录</button>` : ''}${(places?.roots || []).slice(0, 8).map(r => `<button type="button" class="btn sm2" data-fp-go="${esc(r)}">${r === '/' ? '整个磁盘' : esc(windows(r) && r.length < 4 ? r.slice(0, 2) + ' 盘' : base(r))}</button>`).join('')}<span class="fpgap"></span>${
    folder ? `<button type="button" class="iconbtn sm" data-fp="dots" aria-pressed="${dots}" aria-label="显示隐藏文件" title="${dots ? '不显示' : '显示'}以点开头的隐藏文件">${ic('eye', 15)}</button>` : ''}<button type="button" class="iconbtn sm" data-fp="refresh" aria-label="刷新" title="刷新">${ic('refresh', 15)}</button></div>`;
  const icon = e => `<span class="fpi">${e.kind === 'dir' ? '<svg viewBox="0 0 28 24" width="28" height="24" class="fpdir"><path d="M2 5a3 3 0 0 1 3-3h5l3 3h10a3 3 0 0 1 3 3v11a3 3 0 0 1-3 3H5a3 3 0 0 1-3-3z"/><path class="f" d="M2 10h24v9a3 3 0 0 1-3 3H5a3 3 0 0 1-3-3z"/></svg>' : fileMark(e.name)}${e.target ? `<i title="指向 ${esc(e.target)}">${ic('link', 10, 2.4)}</i>` : ''}</span>`;
  function row(e) {
    const path = pathOf(e), on = file?.path === path;
    return `<li class="fprow${on ? ' on' : ''}"><button type="button" ${e.kind === 'dir' ? `data-fp-go="${esc(path)}"` : e.kind === 'file' ? `data-fp-open="${esc(path)}"` : 'disabled'}${on ? ' aria-current="true"' : ''} title="${esc(e.name)}">${icon(e)}<span class="fpn"><b>${esc(e.name)}</b>${
      found ? `<small>${esc(parent(path))}</small>` : ''}</span><span class="fps">${e.kind === 'file' ? volume(e.size) : e.kind === 'dir' ? '—' : '特殊文件'}</span><span class="fpt">${date(e.mtime)}</span></button>${
      e.kind === 'file' ? `<a class="iconbtn sm" href="${esc(address(path))}" download="${esc(e.name)}" aria-label="下载 ${esc(e.name)}" title="下载">${ic('download', 14)}</a>` : '<span class="fpnone"></span>'}</li>`;
  }
  function chooser() {
    return `<div class="fpdevs"><h3>选择设备</h3><p>浏览、预览和下载这台设备上的文件</p><ul>${devices.map(d => {
      const about = cards.find(c => c.device.id === d.id)?.inventory_summary, on = d.status === 'online', last = load(store, {})?.folders?.[d.id];
      const system = { linux: 'Linux', windows: 'Windows', macos: 'macOS', darwin: 'macOS' }[about?.family?.toLowerCase()] || about?.family;
      return `<li><button type="button" data-fp-enter="${d.id}"${on ? '' : ' disabled'}><span class="fpdi${on ? ' on' : ''}">${ic('monitor', 18)}</span><span><b>${esc(d.name)}</b><small>${[on ? '在线' : '离线', system && esc(system), last && on && '上次在 ' + esc(last)].filter(Boolean).join(' · ')}</small></span>${on ? '<i aria-hidden="true">›</i>' : ''}</button></li>`;
    }).join('')}</ul></div>`;
  }
  function list() {
    if (picking) return chooser();
    if (places && !places.roots.length) return uiState('empty', '这台设备没有开放文件夹', { icon: 'file', hint: '在设备上运行 mantle device allow /（Windows 用 C:\\），再点刷新。客户端 0.3.0 起默认开放整个文件系统。' });
    if (problem && !folder) return uiState('error', problem, { action: '<button type="button" class="btn sm2" data-fp="refresh">重试</button>' });
    if (!folder) return uiState('loading', '正在读取设备…', { lines: 5 });
    const shown = rows(), arrow = key => order === key ? (down ? ' ↓' : ' ↑') : '', hidden = found || dots ? 0 : entries.filter(e => e.name[0] === '.').length;
    const sort = (key, label) => `<button type="button" data-fp-sort="${key}" aria-pressed="${order === key}">${label}${arrow(key)}</button>`;
    return `${problem ? `<p class="fperr" role="alert">${esc(problem)}</p>` : ''}${found ? `<p class="fpnote">「${esc(found.word)}」找到 ${found.rows.length} 项${found.more ? '，范围太大，只搜了一部分，进入更小的文件夹再搜会更全' : ''} <button type="button" class="link" data-fp="clear">返回文件夹</button></p>` : ''}
      <div class="fphead">${sort('name', '名称')}${sort('size', '大小')}${sort('mtime', '修改时间')}</div>
      ${shown.length ? `<ul>${shown.map(row).join('')}</ul>` : `<p class="fpnote">${found ? '没有找到。' : filter ? '这个文件夹里没有匹配的项目，按回车搜索子文件夹。' : hidden ? `只有 ${hidden} 个隐藏文件。` : '这个文件夹是空的。'}</p>`}
      ${next && !found ? '<button type="button" class="btn sm2 fpmore" data-fp="more">显示更多</button>' : ''}`;
  }
  function paint() {
    const active = root.contains(document.activeElement) ? document.activeElement : null, at = active?.name === 'find' ? active.selectionStart : null;
    if (devices && !devices.length) return void (root.innerHTML = uiState('empty', '还没有连接设备', { icon: 'monitor', action: '<button type="button" class="btn sm2" data-act="mOpen" data-s="account">连接设备</button>' }));
    if (!root.querySelector('.fpsplit')) root.innerHTML = '<div data-fp-head></div><div class="fpsplit"><section class="fpleft" aria-label="文件列表"><div data-fp-nav></div><div class="fplist scroll" data-fp-list></div></section><section class="fpview" aria-label="文件内容" hidden></section></div>';
    root.querySelector('[data-fp-head]').innerHTML = head();
    root.querySelector('[data-fp-nav]').innerHTML = folder ? `<div class="fpnav"><button type="button" class="iconbtn sm" data-fp="up" aria-label="上一级" title="上一级"${places.roots.includes(folder) ? ' disabled' : ''}>${ic('up', 15)}</button>${crumbs()}</div>
      <form class="fpfind" data-fp-find><input class="field" name="find" type="search" aria-label="筛选或搜索" placeholder="筛选；回车搜索子文件夹" value="${esc(found?.word ?? filter)}" autocomplete="off"></form>` : '';
    root.querySelector('[data-fp-list]').innerHTML = list();
    root.setAttribute('aria-busy', String(busy));
    if (at !== null) { const input = root.querySelector('[name=find]'); input?.focus(); input?.setSelectionRange(at, at) }
    else if (typing) root.querySelector('[name=path]')?.focus();
  }

  // Looking at one file -----------------------------------------------------------------------
  const view = () => root.querySelector('.fpview');
  function leave() {
    look++; file = null; office?.close(); office = null;
    const v = view(); if (v) { v.hidden = true; v.innerHTML = '' }
    root.classList.remove('open');
  }
  const kindOf = name => { const x = ext(name); return OFFICE.has(x) ? 'office' : IMAGE.has(x) ? 'image' : VIDEO.has(x) ? 'video' : AUDIO.has(x) ? 'audio' : x === 'pdf' ? 'pdf' : BINARY.has(x) || OLD_OFFICE.has(x) ? 'binary' : 'text' };
  const both = f => f.kind === 'office' || f.kind === 'text' && RICH.has(f.ext);
  async function open(path) {
    const e = (found ? found.rows : entries).find(x => pathOf(x) === path);
    leave();
    // A link shows its own name but opens, and is judged by, the file behind it.
    const name = base(path);
    file = { path, name, ext: ext(name), size: e?.size ?? 0, mtime: e?.mtime, kind: kindOf(name), mode: 'preview' };
    root.classList.add('open');
    paint(); show(); await fill();
  }
  function show() {
    const v = view(), f = file;
    v.hidden = false;
    v.innerHTML = `<header><button type="button" class="iconbtn sm fpback" data-fp="close" aria-label="关闭预览" title="关闭">${ic('x', 15)}</button>${fileMark(f.name)}<div class="fpn"><b title="${esc(f.path)}">${esc(f.name)}</b><small>${volume(f.size)}${f.mtime ? ' · ' + date(f.mtime) : ''}</small></div>
      ${both(f) ? `<div class="seg2" role="group" aria-label="显示方式">${[['preview', '预览'], ['source', '源代码']].map(([k, l]) => `<button type="button" data-fp-mode="${k}" aria-pressed="${f.mode === k}">${l}</button>`).join('')}</div>` : ''}
      <button type="button" class="iconbtn sm" data-fp="copy" aria-label="复制路径" title="复制路径">${ic('copy', 15)}</button><a class="btn primary sm2" href="${esc(address(f.path))}" download="${esc(f.name)}">${ic('download', 14)} 下载</a></header><div class="fpbody scroll" tabindex="0"></div>`;
  }
  const failed = (text, retry = true) => uiState('error', text, { action: retry ? '<button type="button" class="btn sm2" data-fp="again">重试</button>' : '' });
  async function fill() {
    const now = ++look, f = file, body = view().querySelector('.fpbody'), source = f.mode === 'source';
    const put = html => { if (now === look && file === f && body.isConnected) { body.innerHTML = html; body.scrollTop = 0; return true } return false };
    const inline = esc(address(f.path, true));
    if (f.kind === 'image') return void put(`<div class="fpmedia"><img src="${inline}" alt="${esc(f.name)}" data-fp-zoom></div>`);
    if (f.kind === 'video') return void put(`<div class="fpmedia"><video src="${inline}" controls preload="metadata"></video></div>`);
    if (f.kind === 'audio') return void put(`<div class="fpmedia"><audio src="${inline}" controls preload="metadata"></audio></div>`);
    if (f.kind === 'pdf') return void put(`<iframe class="fpframe" src="${inline}" title="${esc(f.name)}"></iframe>`);
    if (f.kind === 'binary') return void put(uiState('empty', OLD_OFFICE.has(f.ext) ? '旧版 Office 格式不能在这里预览' : '这类文件不能预览', { icon: 'file', hint: OLD_OFFICE.has(f.ext) ? '请下载后打开，或另存为 docx / xlsx / pptx。' : '可以下载后查看。' }));
    put(uiState('loading', '正在读取文件…', { lines: 6 }));
    try { put(f.kind === 'office' ? await officeHtml(f, source, now) : await textHtml(f, source)) }
    catch (e) {
      const text = { damaged: '文件已损坏或加了密码，无法解析。', unknown: '不认识这个文件的内容。', large: '文件太大，请下载后查看。' }[e?.message];
      put(failed(text || (e?.message === 'load' ? '预览组件没有加载出来。' : why(e)), !text));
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
      const reply = await fetch(api() + '/content?' + new URLSearchParams({ path: f.path, length: String(TEXT_MAX) }), { credentials: 'same-origin' });
      if (!reply.ok) throw Object.assign(Error('read'), { status: reply.status });
      const bytes = new Uint8Array(await reply.arrayBuffer()), head = bytes.subarray(0, 8000);
      f.cut = +reply.headers.get('X-File-Size') > bytes.length;
      const wide = head[0] === 0xff && head[1] === 0xfe ? 'utf-16le' : head[0] === 0xfe && head[1] === 0xff ? 'utf-16be' : '';
      if (!wide && head.includes(0)) f.text = null;
      else {
        // A cut can fall inside the last character: that is no reason to doubt the encoding.
        const read = name => new TextDecoder(name, { fatal: true }).decode(bytes, { stream: f.cut });
        try { f.text = read(wide || 'utf-8') } catch { try { f.text = read('gb18030') } catch { f.text = new TextDecoder().decode(bytes) } }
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

  // Events ------------------------------------------------------------------------------------
  root.addEventListener('click', e => {
    const b = e.target.closest('button,[data-fp-zoom]');
    if (!b) return;
    const d = b.dataset;
    if ('fpZoom' in d) return void b.closest('.fpmedia').classList.toggle('full');
    if (d.fpEnter) return void enter(d.fpEnter);
    if (d.fpGo) return void go(d.fpGo);
    if (d.fpOpen) return void open(d.fpOpen);
    if (d.fpSort) { if (order === d.fpSort) down = !down; else { order = d.fpSort; down = order !== 'name' } remember(); return paint() }
    if (d.fpMode) { file.mode = d.fpMode; root.querySelectorAll('[data-fp-mode]').forEach(x => x.setAttribute('aria-pressed', String(x === b))); return void fill() }
    if (d.fpSheet) { const box = b.closest('.fpsheets'); box.querySelectorAll('[data-sheet]').forEach(x => { x.hidden = x.dataset.sheet !== d.fpSheet }); box.querySelectorAll('[data-fp-sheet]').forEach(x => x.setAttribute('aria-selected', String(x === b))); return }
    ({
      refresh: () => void (folder && places ? go(folder) : start(device)), devices: () => void start(), up: () => void go(parent(folder)), more: () => void go(folder, next),
      dots() { dots = !dots; remember(); paint() }, type() { typing = true; paint(); root.querySelector('[name=path]').select() }, clear() { found = null; filter = ''; paint() },
      close() { const path = file.path; leave(); paint(); [...root.querySelectorAll('[data-fp-open]')].find(x => x.dataset.fpOpen === path)?.focus() }, again: () => void fill(),
      copy: () => void navigator.clipboard.writeText(file.path).then(() => toast('已复制路径'), () => toast(file.path)),
    })[d.fp]?.();
  });
  root.addEventListener('input', e => { if (e.target.name === 'find') { filter = e.target.value.trim(); found = null; paint() } });
  root.addEventListener('change', e => {
    if (e.target.matches('[data-fp-device]')) void enter(e.target.value);
    if (e.target.matches('[data-fp-part]')) { file.part = e.target.value; void fill() }
  });
  root.addEventListener('submit', e => {
    e.preventDefault(); e.stopPropagation();
    if (e.target.matches('[data-fp-find]') && filter) void search(filter);
    if (e.target.matches('[data-fp-goto]')) { const path = e.target.elements.path.value.trim(); typing = false; if (path) void go(path); else paint() }
  });
  root.addEventListener('keydown', e => {
    if (e.key === 'Escape' && (typing || file)) { e.stopPropagation(); if (typing) { typing = false; paint() } else root.querySelector('[data-fp=close]').click() }
    // Arrow keys walk the list.
    if (['ArrowDown', 'ArrowUp'].includes(e.key) && e.target.closest('.fprow')) {
      const all = [...root.querySelectorAll('.fprow>button:not(:disabled)')], to = all[all.indexOf(e.target.closest('.fprow').firstElementChild) + (e.key === 'ArrowDown' ? 1 : -1)];
      if (to) { e.preventDefault(); to.focus() }
    }
  });
  // An image or player that cannot be read says so instead of showing a broken picture.
  root.addEventListener('error', e => { if (e.target.closest?.('.fpmedia')) view().querySelector('.fpbody').innerHTML = failed('浏览器打不开这个文件，请下载后查看。', false) }, true);

  void start();
  return {
    mount(slot) { if (root.parentNode !== slot) slot.replaceChildren(root) },
    show(id, path) { if (S.mg?.s) { S.mg.s = null; renderMgmt() } openPanel('files'); render(); if (!id) void start(); else if (picking || id !== device || path) void start(id, path) },
  };
}
