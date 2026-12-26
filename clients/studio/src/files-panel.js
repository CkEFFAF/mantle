/* The file panel (m35 §4.5): browse a whole device, look at files in place and download them. */
export function mountFiles({ LIVE, API, esc, ic, fileMark, uiState, toast, load, save, openPanel, render, renderMgmt, S }) {
  const store = 'files.' + LIVE.uid, kept = load(store, {}) || {};
  const root = Object.assign(document.createElement('div'), { className: 'fp' });
  let devices = null, cards = [], picking = false, device = kept.device || null, places = null, folder = null, entries = [], next = null, turn = 0, problem = null, busy = false;
  let order = kept.order || 'name', down = !!kept.down, dots = !!kept.dots, filter = '', found = null;
  let typing = false, naming = null;   // naming: the new folder's name being typed, and what went wrong with it.
  const api = () => filesApi(device), address = (path, inline) => fileAddress(device, path, inline);
  const remember = () => save(store, { device, folders: { ...(load(store, {})?.folders), ...(device && folder ? { [device]: folder } : {}) }, order, down, dots });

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
    } catch (e) { if (now === turn) { busy = false; problem = fileProblem(e); paint() } }
  }
  async function enter(id, path) {
    const now = ++turn, online = devices.find(d => d.id === id)?.status === 'online';
    leave(); picking = false; naming = null; device = id; places = null; folder = null; entries = []; next = null; found = null; filter = ''; problem = online ? null : '设备离线，上线后会自动打开。'; busy = online;
    paint();
    if (!online) return void back(id, path, now);
    try {
      const reply = await API.post('/v1/devices/' + id + '/invoke', { op: 'system.info', args: {}, timeout_s: 20 });
      if (now !== turn) return;
      const roots = reply.ok && Array.isArray(reply.data?.allowed) ? reply.data.allowed.filter(v => typeof v === 'string') : [];
      const home = typeof reply.data?.home === 'string' && roots.some(r => inside(reply.data.home, r)) ? reply.data.home : null;
      places = { roots, home }; busy = false;
      const last = load(store, {})?.folders?.[id];
      if (!roots.length) return paint();
      const start = path || (last && roots.some(r => inside(last, r)) ? last : home || roots[0]);
      // One folder that cannot be read must not close the whole device: try the next place.
      const first = [];
      for (const place of path ? [start] : [...new Set([start, home, ...roots].filter(Boolean))]) {
        const at = turn;
        const done = await go(place);
        if (done === null) return back(id, path, turn);
        if (done) { if (first[0] && folder === place) { problem = first[0] + ' 已改为打开这里。'; paint() } return }
        if (turn !== at + 1) return;
        first.push(problem);
      }
      problem = first[0]; paint();
    } catch (e) { if (now === turn) { busy = false; problem = fileProblem(e); paint(); if (e?.status === 503) back(id, path, now) } }
  }
  // A device is away for some seconds whenever it reconnects. Open it once it is there again.
  function back(id, path, asked) {
    setTimeout(async () => {
      if (asked !== turn || !LIVE.on) return;
      if (!root.isConnected || document.hidden) return back(id, path, asked);
      const reply = await API.get('/v1/devices/overview').catch(() => null);
      if (asked !== turn) return;
      if (reply?.items.find(c => c.device.id === id)?.device.status !== 'online') return back(id, path, asked);
      void start(id, path);
    }, 5000);
  }
  async function go(path, cursor) {
    const now = ++turn;
    busy = true; if (!cursor) problem = null; paint();
    try {
      const page = await API.get(api() + '?' + new URLSearchParams({ path, limit: '500', ...(cursor ? { cursor } : {}) }));
      if (now !== turn) return true;
      if (path !== folder) { leave(); filter = ''; naming = null }
      entries = cursor ? [...entries, ...page.entries] : page.entries;
      folder = path; next = page.next_cursor; found = null; busy = false; typing = false;
      remember(); paint();
      if (!cursor) root.querySelector('.fplist')?.scrollTo(0, 0);
      return true;
    } catch (e) {
      if (now !== turn) return true;
      busy = false; problem = `「${path}」${fileProblem(e)}`; paint();
      return e?.status === 503 ? null : false;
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
    } catch (e) { if (now === turn) problem = '搜索没有完成：' + fileProblem(e) }
    if (now === turn) { busy = false; paint() }
  }
  async function makeHere() {
    if (naming.busy) return;
    const now = naming, at = folder;
    now.busy = true; now.why = ''; paint();
    try {
      const made = await makeFolder(API, device, at, now.name);
      if (naming !== now) return;
      naming = null; filter = ''; toast('已新建文件夹');
      if (await go(at)) { const b = [...root.querySelectorAll('[data-fp-go]')].find(x => x.closest('.fprow') && x.dataset.fpGo === made); b?.scrollIntoView({ block: 'nearest' }); b?.focus() }
    } catch (why) { if (naming === now) { now.busy = false; now.why = String(why); paint() } }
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
    folder ? `<button type="button" class="btn sm2" data-fp="folder">${ic('plus', 13)} 新建文件夹</button><button type="button" class="iconbtn sm" data-fp="dots" aria-pressed="${dots}" aria-label="显示隐藏文件" title="${dots ? '不显示' : '显示'}以点开头的隐藏文件">${ic('eye', 15)}</button>` : ''}<button type="button" class="iconbtn sm" data-fp="refresh" aria-label="刷新" title="刷新">${ic('refresh', 15)}</button></div>`;
  const icon = e => `<span class="fpi">${e.kind === 'dir' ? '<svg viewBox="0 0 28 24" width="28" height="24" class="fpdir"><path d="M2 5a3 3 0 0 1 3-3h5l3 3h10a3 3 0 0 1 3 3v11a3 3 0 0 1-3 3H5a3 3 0 0 1-3-3z"/><path class="f" d="M2 10h24v9a3 3 0 0 1-3 3H5a3 3 0 0 1-3-3z"/></svg>' : fileMark(e.name)}${e.target ? `<i title="指向 ${esc(e.target)}">${ic('link', 10, 2.4)}</i>` : ''}</span>`;
  function row(e) {
    const path = pathOf(e), on = viewer.file?.path === path;
    return `<li class="fprow${on ? ' on' : ''}"><button type="button" ${e.kind === 'dir' ? `data-fp-go="${esc(path)}"` : e.kind === 'file' ? `data-fp-open="${esc(path)}"` : 'disabled'}${on ? ' aria-current="true"' : ''} title="${esc(e.name)}">${icon(e)}<span class="fpn"><b>${esc(e.name)}</b>${
      found ? `<small>${esc(parent(path))}</small>` : ''}</span><span class="fps">${e.kind === 'file' ? volume(e.size) : e.kind === 'dir' ? '—' : '特殊文件'}</span><span class="fpt">${day(e.mtime)}</span></button>${
      e.kind === 'file' ? `<a class="iconbtn sm" href="${esc(address(path))}" download="${esc(e.name)}" aria-label="下载 ${esc(e.name)}" title="下载">${ic('download', 14)}</a>` : '<span class="fpnone"></span>'}</li>`;
  }
  function chooser() {
    return `<div class="fpdevs"><h3>选择设备</h3><p>浏览、预览和下载这台设备上的文件</p><ul>${devices.map(d => {
      const about = cards.find(c => c.device.id === d.id)?.inventory_summary, on = d.status === 'online', last = load(store, {})?.folders?.[d.id];
      const system = { linux: 'Linux', windows: 'Windows', macos: 'macOS', darwin: 'macOS' }[about?.family?.toLowerCase()] || about?.family;
      return `<li><button type="button" data-fp-enter="${d.id}"${on ? '' : ' disabled'}><span class="fpdi dvh${on ? '' : ' off'}" style="--h:${LIVE.hue(d.id)}">${ic('monitor', 18)}</span><span><b>${esc(d.name)}</b><small>${[on ? '在线' : '离线', system && esc(system), last && on && '上次在 ' + esc(last)].filter(Boolean).join(' · ')}</small></span>${on ? '<i aria-hidden="true">›</i>' : ''}</button></li>`;
    }).join('')}</ul></div>`;
  }
  function list() {
    if (picking) return chooser();
    if (places && !places.roots.length) return uiState('empty', '这台设备没有开放文件夹', { icon: 'file', hint: '在设备上运行 mantle device allow --all 开放整个文件系统，再点刷新。' });
    if (problem && !folder) return uiState('error', problem, { action: '<button type="button" class="btn sm2" data-fp="refresh">重试</button>' });
    if (!folder) return uiState('loading', '正在读取设备…', { lines: 5 });
    const shown = rows(), arrow = key => order === key ? (down ? ' ↓' : ' ↑') : '', hidden = found || dots ? 0 : entries.filter(e => e.name[0] === '.').length;
    const sort = (key, label) => `<button type="button" data-fp-sort="${key}" aria-pressed="${order === key}">${label}${arrow(key)}</button>`;
    return `${problem ? `<p class="fperr" role="alert">${esc(problem)}</p>` : ''}${found ? `<p class="fpnote">「${esc(found.word)}」找到 ${found.rows.length} 项${found.more ? '，范围太大，只搜了一部分，进入更小的文件夹再搜会更全' : ''} <button type="button" class="link" data-fp="clear">返回文件夹</button></p>` : ''}
      ${naming ? `<form class="fpnew" data-fp-new><div class="fppath"><input class="field" name="folder" aria-label="新文件夹的名称" placeholder="新文件夹的名称" maxlength="200" value="${esc(naming.name)}" autocomplete="off" spellcheck="false"${naming.busy ? ' disabled' : ''}><button class="btn primary sm2"${naming.busy ? ' disabled' : ''}>${naming.busy ? '正在新建…' : '新建'}</button><button type="button" class="btn sm2" data-fp="unname">取消</button></div>${naming.why ? `<p role="alert">${esc(naming.why)}</p>` : ''}</form>` : ''}
      <div class="fphead">${sort('name', '名称')}${sort('size', '大小')}${sort('mtime', '修改时间')}</div>
      ${shown.length ? `<ul>${shown.map(row).join('')}</ul>` : `<p class="fpnote">${found ? '没有找到。' : filter ? '这个文件夹里没有匹配的项目，按回车搜索子文件夹。' : hidden ? `只有 ${hidden} 个隐藏文件。` : '这个文件夹是空的。'}</p>`}
      ${next && !found ? '<button type="button" class="btn sm2 fpmore" data-fp="more">显示更多</button>' : ''}`;
  }
  function paint() {
    const active = root.contains(document.activeElement) ? document.activeElement : null, at = active?.name === 'find' ? active.selectionStart : null, named = active?.name === 'folder';
    if (devices && !devices.length) return void (root.innerHTML = uiState('empty', '还没有连接设备', { icon: 'monitor', action: '<button type="button" class="btn sm2" data-act="mOpen" data-s="account">连接设备</button>' }));
    if (!root.querySelector('.fpsplit')) root.innerHTML = '<div data-fp-head></div><div class="fpsplit"><section class="fpleft" aria-label="文件列表"><div data-fp-nav></div><div class="fplist scroll" data-fp-list></div></section><section class="fpview" aria-label="文件内容" hidden></section></div>';
    root.querySelector('[data-fp-head]').innerHTML = head();
    root.querySelector('[data-fp-nav]').innerHTML = folder ? `<div class="fpnav"><button type="button" class="iconbtn sm" data-fp="up" aria-label="上一级" title="上一级"${places.roots.includes(folder) ? ' disabled' : ''}>${ic('up', 15)}</button>${crumbs()}</div>
      <form class="fpfind" data-fp-find><input class="field" name="find" type="search" aria-label="筛选或搜索" placeholder="筛选；回车搜索子文件夹" value="${esc(found?.word ?? filter)}" autocomplete="off"></form>` : '';
    root.querySelector('[data-fp-list]').innerHTML = list();
    root.setAttribute('aria-busy', String(busy));
    if (at !== null) { const input = root.querySelector('[name=find]'); input?.focus(); input?.setSelectionRange(at, at) }
    else if (naming && (named || naming.fresh || naming.why)) { naming.fresh = false; root.querySelector('[name=folder]')?.focus() }
    else if (typing) root.querySelector('[name=path]')?.focus();
  }

  const view = () => root.querySelector('.fpview');
  const viewer = fileViewer({ API, esc, ic, fileMark, uiState }, {
    view, device: () => device, close: '关闭预览',
    tools: () => `<button type="button" class="btn sm2" data-fp="review">${ic('chat', 14)} 批注</button>`,
  });
  function leave() { viewer.leave(); root.classList.remove('open') }
  async function open(path) {
    const e = (found ? found.rows : entries).find(x => pathOf(x) === path);
    leave(); root.classList.add('open');
    const reading = viewer.open({ path, size: e?.size, mtime: e?.mtime });
    paint(); await reading;
  }

  // Events ------------------------------------------------------------------------------------
  root.addEventListener('click', e => {
    const b = e.target.closest('button,[data-fp-zoom]');
    if (!b) return;
    const d = b.dataset;
    if (viewer.click(b)) return;
    if (d.fpEnter) return void enter(d.fpEnter);
    if (d.fpGo) return void go(d.fpGo);
    if (d.fpOpen) return void open(d.fpOpen);
    if (d.fpSort) { if (order === d.fpSort) down = !down; else { order = d.fpSort; down = order !== 'name' } remember(); return paint() }
    ({
      refresh: () => void (folder && places ? go(folder) : start(device)), devices: () => void start(), up: () => void go(parent(folder)), more: () => void go(folder, next),
      folder() { found = null; naming = { name: '', fresh: true }; paint(); root.querySelector('.fplist').scrollTop = 0 }, unname() { naming = null; paint() },
      dots() { dots = !dots; remember(); paint() }, type() { typing = true; paint(); root.querySelector('[name=path]').select() }, clear() { found = null; filter = ''; paint() },
      close() { const path = viewer.file.path; leave(); paint(); [...root.querySelectorAll('[data-fp-open]')].find(x => x.dataset.fpOpen === path)?.focus() }, review: () => LIVE.review('open', { device, path: viewer.file.path }),
      copy: () => void navigator.clipboard.writeText(viewer.file.path).then(() => toast('已复制路径'), () => toast(viewer.file.path)),
    })[d.fp]?.();
  });
  root.addEventListener('input', e => { if (e.target.name === 'folder') naming.name = e.target.value; if (e.target.name === 'find') { filter = e.target.value.trim(); found = null; paint() } });
  root.addEventListener('change', e => {
    if (e.target.matches('[data-fp-device]')) void enter(e.target.value);
    viewer.change(e.target);
  });
  root.addEventListener('submit', e => {
    e.preventDefault(); e.stopPropagation();
    if (e.target.matches('[data-fp-find]') && filter) void search(filter);
    if (e.target.matches('[data-fp-new]')) void makeHere();
    if (e.target.matches('[data-fp-goto]')) { const path = e.target.elements.path.value.trim(); typing = false; if (path) void go(path); else paint() }
  });
  root.addEventListener('keydown', e => {
    if (e.key === 'Escape' && e.target.name === 'folder') { e.stopPropagation(); naming = null; return paint() }
    if (e.key === 'Escape' && (typing || viewer.file)) { e.stopPropagation(); if (typing) { typing = false; paint() } else root.querySelector('[data-fp=close]').click() }
    // Arrow keys walk the list.
    if (['ArrowDown', 'ArrowUp'].includes(e.key) && e.target.closest('.fprow')) {
      const all = [...root.querySelectorAll('.fprow>button:not(:disabled)')], to = all[all.indexOf(e.target.closest('.fprow').firstElementChild) + (e.key === 'ArrowDown' ? 1 : -1)];
      if (to) { e.preventDefault(); to.focus() }
    }
  });

  void start();
  return {
    mount(slot) { if (root.parentNode !== slot) slot.replaceChildren(root) },
    show(id, path) { if (S.mg?.s) { S.mg.s = null; renderMgmt() } openPanel('files'); render(); if (!id) void start(); else if (picking || problem || id !== device || path) void start(id, path) },
  };
}
