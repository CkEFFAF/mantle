// The "文件" tab of a device: browse the folders it offers, download, and copy files to another device.
const ACTIVE = new Set(['running', 'verifying']);
const ROUTES = { direct_lan: '局域网直传', direct_overlay: 'ZeroTier 直传', via_server: '经云端中转' };
const STATES = { running: '传输中', verifying: '校验中', paused: '已暂停', done: '完成', failed: '失败', cancelled: '已取消' };
const ERRORS = {
  direct_required: '超过 1 GB 的文件只能直传，但两台设备连不上对方。让它们进入同一个局域网或 ZeroTier 后再继续。',
  already_exists: '目标位置已有同名文件。', source_changed: '传输途中源文件被修改了，请重新发送。', device_offline: '有设备离线，上线后可以继续。',
  interrupted: '传输中断，可以继续。', forbidden: '目标目录没有开放。在目标设备上运行 mantle device allow 目录。', not_found: '源文件已不存在。',
  too_large: '文件超过上限。直传最大 64 GB，经云端最大 1 GB。', corrupt: '校验没有通过，请重新发送。', commit_uncertain: '没有收到写入确认，请到目标设备上核对文件。',
  unsupported: '设备客户端版本过旧，请更新。',
};
const PART = 4 * 2 ** 20, DOWNLOAD_MAX = 512 * 2 ** 20;
const windows = path => /^[A-Za-z]:/.test(path);
const slash = path => windows(path) ? '\\' : '/';
export const join = (folder, name) => folder.replace(/[\\/]+$/, '') + slash(folder) + name;
const base = path => path.split(/[\\/]/).filter(Boolean).pop() || path;
const inside = (path, root) => path === root || path.startsWith(root.replace(/[\\/]+$/, '') + slash(root));

export function fileTab({ API, esc, volume, time, toast, row, ui }) {
  const root = '/v1/devices/' + row.id;
  let roots = null, folder = null, entries = [], next = null, picked = null, targets = [], timer = 0;
  const note = text => `<p class="small muted" style="margin:0">${text}</p>`;
  const folders = async id => {
    const reply = await API.post('/v1/devices/' + id + '/invoke', { op: 'system.info', args: {}, timeout_s: 20 });
    return reply.ok && Array.isArray(reply.data?.allowed) ? reply.data.allowed.filter(v => typeof v === 'string') : [];
  };
  async function enter(path, cursor) {
    const query = new URLSearchParams({ path, limit: '200', ...(cursor ? { cursor } : {}) });
    const page = await API.get(root + '/files?' + query);
    entries = cursor ? [...entries, ...page.entries] : page.entries;
    folder = path; next = page.next_cursor; picked = null;
  }
  function crumbs() {
    const top = roots.filter(r => inside(folder, r)).sort((a, b) => b.length - a.length)[0] || folder;
    let at = top;
    const steps = [[top, top], ...folder.slice(top.length).split(/[\\/]/).filter(Boolean).map(name => [at = join(at, name), name])];
    return `<nav class="amcrumb" aria-label="当前目录">${roots.length > 1 ? '<button type="button" data-roots>全部目录</button>' : ''}${steps.map(([path, name], i) =>
      `<button type="button" data-enter="${esc(path)}"${i === steps.length - 1 ? ' aria-current="true"' : ''}>${esc(name)}</button>`).join('<span aria-hidden="true">›</span>')}</nav>`;
  }
  const line = e => {
    const path = join(folder, e.name), dir = e.kind === 'dir', open = picked?.path === path;
    return `<li${open ? ' class="on"' : ''}><div>${dir ? '📁 ' : ''}${esc(e.name)}<small>${dir ? '文件夹' : e.kind === 'file' ? volume(e.size) : '不支持的类型'} · ${time(new Date(e.mtime * 1000).toISOString())}</small></div>
      ${dir ? `<button type="button" class="btn sm2" data-enter="${esc(path)}" aria-label="打开 ${esc(e.name)}">打开</button>`
        : e.kind === 'file' ? `<button type="button" class="btn sm2" data-pick="${esc(e.name)}" aria-label="选择 ${esc(e.name)}" aria-expanded="${open}">${open ? '收起' : '操作'}</button>` : ''}</li>${open ? sender() : ''}`;
  };
  const sender = () => `<li class="amsend"><form data-send>
      ${picked.size > DOWNLOAD_MAX ? note('超过 512 MB，不能在浏览器里下载，请发送到设备。') : '<div><button type="button" class="btn sm2" data-download>下载到浏览器</button></div>'}
      ${targets.length ? `<div class="amrow"><label class="amf">发送到<select class="field" name="device">${targets.map(d => `<option value="${esc(d.id)}">${esc(d.name)}</option>`).join('')}</select></label>
        <label class="amf">同名文件<select class="field" name="conflict"><option value="rename">自动改名</option><option value="fail">不覆盖，停止</option><option value="overwrite">覆盖</option></select></label></div>
        <label class="amf">放到哪个目录<input class="field" name="folder" required maxlength="900" value="${esc(picked.folder || '')}" placeholder="正在读取…"></label>
        <div><button class="btn primary sm2">发送</button></div>`
      : note('没有其他在线设备可以接收。')}</form></li>`;
  const bar = t => {
    const share = t.size ? Math.floor(t.bytes_done * 100 / t.size) : t.status === 'done' ? 100 : 0, moving = ACTIVE.has(t.status);
    const from = t.source_device === row.id, acts = [];
    if (t.status === 'running' && !t.stale) acts.push(['pause', '暂停']);
    if (t.stale || t.status === 'paused' || t.status === 'failed' && !['commit_uncertain', 'source_changed'].includes(t.error_code)) acts.push(['resume', '继续']);
    if (['running', 'paused', 'failed'].includes(t.status)) acts.push(['cancel', '取消']);
    const route = moving && !t.bytes_done ? '正在选择路线' : ROUTES[t.route] || '';
    return `<li class="amxfer"><div>${from ? '发出' : '收到'} ${esc(base(t.source_path))}<small>${esc(from ? t.dest_path : t.source_path)}</small>
        ${moving || t.status === 'paused' ? `<progress max="100" value="${share}" aria-label="${esc(base(t.source_path))} 的进度"></progress>` : ''}
        <small>${t.size ? (t.status === 'done' ? volume(t.size) : volume(t.bytes_done) + ' / ' + volume(t.size)) + ' · ' : ''}${route} · ${time(t.updated_at)}</small>
        ${t.error_code ? `<small class="bad">${esc(ERRORS[t.error_code] || '传输没有完成。')}</small>` : ''}</div>
      <span class="amst ${t.status === 'verifying' ? 'running' : t.status}">${STATES[t.status]}</span>
      ${acts.map(([act, name]) => `<button type="button" class="btn sm2" data-transfer="${esc(t.id)}" data-library="${t.source_device ? '' : '1'}" data-act="${act}">${name}</button>`).join('')}</li>`;
  };
  async function transfers() {
    clearTimeout(timer);
    const box = ui.body.querySelector('[data-transfers]');
    if (!box) return;
    let rows;
    try { rows = (await API.get('/v1/transfers/queue/recent')).items.filter(t => t.source_device === row.id || t.dest_device === row.id).slice(0, 20) }
    catch { rows = null }
    if (!ui.alive() || !box.isConnected) return;
    if (rows) box.innerHTML = rows.length ? `<ul>${rows.map(bar).join('')}</ul>` : note('还没有传输记录。');
    else if (!box.childElementCount) box.innerHTML = note('传输记录读取失败。');
    timer = setTimeout(transfers, rows?.some(t => ACTIVE.has(t.status)) ? 1500 : 20000);
  }
  const listing = () => folder === null
    ? roots.length ? `<ul>${roots.map(r => `<li><div>${esc(r)}</div><button type="button" class="btn sm2" data-enter="${esc(r)}" aria-label="打开 ${esc(r)}">打开</button></li>`).join('')}</ul>`
      : note('这台设备没有开放任何目录。在设备上运行 <code>mantle device allow /</code> 开放整个文件系统（或只开放某个目录），再回来刷新。')
    : crumbs() + (entries.length ? `<ul>${[...entries].sort((a, b) => (b.kind === 'dir') - (a.kind === 'dir') || a.name.localeCompare(b.name, 'zh-CN', { numeric: true })).map(line).join('')}</ul>` : note('这个目录是空的。')) +
      (next ? '<div><button type="button" class="btn sm2" data-more>显示更多</button></div>' : '');
  const paint = () => { const box = ui.body.querySelector('[data-listing]'); if (box) box.innerHTML = listing() };
  async function prefill() {
    const form = ui.body.querySelector('[data-send]'), id = form?.elements.device?.value, field = form?.elements.folder;
    if (!id) return;
    field.value = '';
    const found = await folders(id).catch(() => []);
    if (!field.isConnected || form.elements.device.value !== id || field.value) return;
    field.value = found[0] || '';
    field.placeholder = found.length ? '' : '目标设备没有开放目录';
  }
  async function download() {
    const { path, size } = picked, parts = [];
    let version = null;
    for (let at = 0; at < size || !at && !size; at += PART) {
      const query = new URLSearchParams({ path, offset: String(at), length: String(PART), ...(version ? { version } : {}) });
      const reply = await fetch(root + '/files/content?' + query, { credentials: 'same-origin' });
      if (!reply.ok) throw Object.assign(new Error('read'), { status: reply.status });
      version ??= reply.headers.get('X-File-Version');
      parts.push(await reply.blob());
      if (!size) break;
    }
    const link = Object.assign(document.createElement('a'), { href: URL.createObjectURL(new Blob(parts)), download: base(path) });
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    return true;
  }
  return {
    async view() {
      if (row.status && row.status !== 'online') { roots = []; folder = null }
      else {
        const [found, overview] = await Promise.all([folders(row.id), API.get('/v1/devices/overview')]);
        roots = found;
        targets = overview.items.map(c => c.device).filter(d => d.id !== row.id && d.status === 'online' && !d.shared_by);
        if (folder === null && roots.length === 1) await enter(roots[0]);
      }
      queueMicrotask(() => setTimeout(transfers));
      return `${row.status && row.status !== 'online' || row.shared_by ? '' : `<div><button type="button" class="btn primary sm2" data-files-open="${esc(row.id)}">在文件面板中打开（可预览）</button></div>`}<div class="amstack" data-listing>${row.status && row.status !== 'online' ? note('设备离线，上线后才能浏览文件。') : listing()}</div><h4>传输</h4><div data-transfers></div>`;
    },
    async change(e) { if (e.target.name === 'device') await prefill() },
    async submit(form) {
      if (!form.matches('[data-send]')) return false;
      const data = new FormData(form), name = base(picked.path);
      const made = await ui.act(() => API.post('/v1/transfers', { from_device: row.id, from_path: picked.path, to_device: data.get('device'),
        to_path: join(String(data.get('folder')).trim(), name), on_conflict: data.get('conflict') }),
      { 409: '其中一台设备的客户端版本过旧，请更新后再试。', 422: '请填写目标目录的完整路径。', 429: '这台设备已经有 3 个传输在进行，请等一个完成。', 503: '有设备离线。' });
      if (made && ui.alive()) { picked = null; paint(); toast('已开始发送'); await transfers() }
      return true;
    },
    async click(b) {
      const d = b.dataset;
      if ('roots' in d) { folder = null; paint() }
      else if (d.enter !== undefined) { if (await ui.act(async () => { await enter(d.enter); return true }, { 403: '这个目录不能访问。' })) paint() }
      else if ('more' in d) { if (await ui.act(async () => { await enter(folder, next); return true })) paint() }
      else if (d.pick !== undefined) {
        const entry = entries.find(e => e.name === d.pick), path = join(folder, d.pick);
        picked = picked?.path === path ? null : { path, size: entry.size };
        paint();
        await prefill();
      } else if ('download' in d) { if (await ui.act(download, { 409: '文件刚刚被修改，请重试。' })) toast('已下载') }
      else if (d.transfer) {
        await ui.act(() => API.post('/v1/transfers/' + (d.library ? 'from-library/' : '') + d.transfer + '/' + d.act), { 409: '状态已经变化，已刷新。', 503: '有设备离线，上线后再继续。' });
        await transfers();
      } else return false;
      return true;
    },
  };
}
