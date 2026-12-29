/* Right-click menus. Drawn by side-tools.js, which loads this file.
 * Every entry does what a button somewhere already does; Shift + right click opens the browser's own menu. */
export function rightClick({ LIVE, S, WS, BOT, PN, API, esc, ic, toast, save, render, renderMgmt, openPanel, sideGo, deskAct, botsAct, drop, rowActs, devices, settings, until, chatView }) {
  const copy = (text, done = '已复制') => navigator.clipboard.writeText(text).then(() => toast(done), () => toast('浏览器不允许复制'));
  const item = (icon, name, run, off) => ({ icon, name: esc(name), run, off });
  const press = el => () => el.isConnected && el.click();
  const plain = b => (b.textContent.trim() || b.getAttribute('aria-label') || b.title || '').replace(/\s+/g, ' ').slice(0, 28);
  const ICON = [[/回复|对话|批注/, 'chat'], [/复制/, 'copy'], [/撤回|删除|移除|解除/, 'x'], [/设置|管理/, 'gear'], [/暂停/, 'pause'], [/恢复|继续|立即/, 'play'], [/下载/, 'download'], [/编辑|改/, 'pen'], [/刷新|重试|重连/, 'refresh'], [/文件/, 'folder'], [/关闭|取消|忽略/, 'x']];
  const icon = name => ICON.find(([word]) => word.test(name))?.[1] || 'right';
  // What the row itself offers, for lists without a menu of their own.
  const inside = box => [...box.querySelectorAll('button,a[href]')].filter(b => !b.disabled && b.getClientRects().length && plain(b) && !b.matches('[role=tab],[role=switch]'))
    .map(b => item(icon(plain(b)), b.getAttribute('aria-label') || plain(b), press(b)));

  // Work in the open chat happens on this device, in this folder.
  async function workHere(id, name, path) {
    sideGo(S.ws, S.conv[S.ws]);
    (await chatView()).work({ type: 'device', device_id: id, name, ...(path ? { path } : {}) });
  }
  async function manage(id) {
    settings('account');
    (await until(() => document.getElementById('manage-' + id)))?.click();
  }
  function device(id) {
    const d = devices().find(x => x.id === id), name = d?.name || document.querySelector(`#manage-${id}`)?.closest('.dvcard')?.querySelector('b')?.textContent || '设备', off = d?.health === 'offline' || !!document.querySelector(`#manage-${id}`)?.closest('.dvcard.off');
    return [item('folder', '浏览文件', () => { S.mg.s = null; renderMgmt(); void LIVE.files(id) }, off), ...(innerWidth > 760 ? LIVE.remoteKinds(d?.family || document.querySelector(`.dvacts [data-remote=desktop][data-device="${id}"]`) && 'windows').map(([kind, icon, label]) => item(icon, '打开' + label, () => LIVE.remote(kind, { id, name }), off)) : []), item('chat', '让当前对话在这里工作', () => { S.mg.s = null; renderMgmt(); void workHere(id, name) }, off),
      item('gear', '管理设备', () => manage(id)), item('copy', '复制设备名', () => copy(name))];
  }
  function file(id, path, dir, more = []) {
    const name = path.split(/[\\/]/).filter(Boolean).at(-1) || path, folder = dir ? path : path.slice(0, -name.length).replace(/(.)[\\/]$/, '$1');
    const host = devices().find(d => d.id === id)?.name || '设备';
    return [...more, !dir && item('eye', '预览与批注', () => LIVE.review('open', { device: id, path })), !dir && item('download', '下载', () => Object.assign(document.createElement('a'), { href: `/v1/devices/${id}/files/download?` + new URLSearchParams({ path }), download: name }).click()),
      item('chat', '让当前对话在这个文件夹工作', () => workHere(id, host, folder)), item('copy', '复制路径', () => copy(path, '已复制路径')), item('copy', '复制名称', () => copy(name))].filter(Boolean);
  }
  async function paper(id, run) {
    try { const now = (await API.get('/v1/papers')).find(p => p.id === id); if (now) await run(now) } catch (e) { return toast(e.status === 409 ? '论文刚刚变过，请再试一次' : '没有成功，请重试') }
    // The list reads itself again through its own action.
    const again = Object.assign(document.createElement('button'), { hidden: true }); again.dataset.pa = 'relist';
    document.querySelector('[data-papers=paper]>div')?.append(again); again.click(); again.remove();
  }
  const READ = { unread: '未读', reading: '在读', read: '已读' }, pins = { ag: 'Agent 额度', oc: 'OpenCode Go 额度', ds: 'DeepSeek 余额与时段', gpu: 'GPU 空闲' };
  const pinTo = k => { S.pins[k] = !S.pins[k]; save('pins', S.pins); render(); toast(S.pins[k] ? '已放到顶栏' : '已从顶栏取下') };
  const go = ws => () => document.querySelector(`#side [data-act=ws][data-ws="${ws}"]`)?.click();

  // First match wins, so the most specific come first.
  const MENUS = [
    ['.fwin', el => { const key = el.dataset.fwin; return [...(el.querySelector('[data-resource-refresh]') ? [item('refresh', '刷新', press(el.querySelector('[data-resource-refresh]')))] : []), item('square', '放回按钮下方', () => deskAct('windowAt', 'home', key)), ...(pins[key] ? [item('pin', '从顶栏取下', () => { pinTo(key); deskAct('windowAt', 'close', key) })] : []), item('x', '关闭', () => deskAct('windowAt', 'close', key))] }],
    ['#top .rpin', el => { const k = el.dataset.resourcePin; return [item('eye', '打开', press(el)), item('gear', k === 'gpu' ? '管理设备' : k === 'ag' ? '管理设备' : '管理模型账户', () => settings(k === 'gpu' || k === 'ag' ? 'account' : 'models')), item('pin', '从顶栏取下', () => pinTo(k))] }],
    ['#top', () => Object.entries(pins).map(([k, name]) => ({ icon: S.pins[k] ? 'check' : 'plus', name: `${esc(name)}<small>${S.pins[k] ? '已显示' : ''}</small>`, run: () => pinTo(k) }))],
    ['#xm', () => [item('chat', '问一句', () => deskAct('open', { dataset: { win: 'ask' } })), item('gauge', '资源', () => { S.xm = true; S.xmWin = 'res'; deskAct('pet') }), item('bell', '通知', () => { S.xm = true; S.xmWin = 'note'; deskAct('pet') }), item('right', '回到右下角', () => deskAct('act', { dataset: { desk: 'home' }, closest: () => null }))]],
    ['#side .siderow[data-pin]', el => rowActs(el.dataset.pin)],
    ['#side .sdl>li', el => device(el.querySelector('[data-id]').dataset.id)],
    ['.dvcard', el => { const id = el.querySelector('[data-manage-device]')?.dataset.manageDevice; return id ? device(id) : [] }],
    ['#side [data-act=ws]', el => { const ws = el.dataset.ws, row = LIVE.spaces?.[ws]; return [item('right', '打开', go(ws), S.ws === ws), ...(row?.id ? [item('sliders', '调整 Bot', () => botsAct('members', row)), item('gear', '工作面设置', () => settings('bots', ws)), item('plus', '新建面板', () => { go(ws)(); void deskAct('newPanel') })] : []), item('folder', '新建工作面', () => deskAct('newSpace'))] }],
    ['[data-chat=file]', el => file(el.dataset.device, el.dataset.path, false, [item('folder', '在文件面板中显示', () => LIVE.files(el.dataset.device, el.dataset.path))])],
    ['[data-plan]', el => LIVE.planMenu?.(el.dataset.plan) || []], ['.km2h', el => LIVE.spaceMenu?.(el.querySelector('[data-space]')?.dataset.space) || []], ['.tli[data-book]', el => LIVE.bookMenu?.(el.dataset.book) || []], ['.navbooks .nb[data-id]', el => LIVE.bookMenu?.(el.dataset.id) || []],
    ['.cvfc', el => { const b = el.querySelector('[data-chat=lib]'), a = el.querySelector('a[download]'); return !a ? [] : [item('eye', '预览', press(b)), item('download', '下载', press(a)), item('copy', '复制名称', () => copy(a.download))] }],
    ['.fprow', el => { const b = el.querySelector('[data-fp-open],[data-fp-go]'), id = el.closest('[data-files-panel]')?.querySelector('[data-fp-device]')?.value; return !b || !id ? [] : file(id, b.dataset.fpOpen || b.dataset.fpGo, !b.dataset.fpOpen, [item(b.dataset.fpOpen ? 'file' : 'folder', '打开', press(b))]) }],
    ['.fplist', el => { const b = el.closest('.fp')?.querySelector('[data-fp=folder]'); return b ? [item('plus', '新建文件夹', press(b)), item('refresh', '刷新', press(el.closest('.fp').querySelector('[data-fp=refresh]')))] : [] }],
    ['.prow[data-pa=open]', el => { const id = el.dataset.id, title = el.querySelector('b')?.textContent || '', arxiv = /arXiv:(\S+)/.exec(el.textContent)?.[1]; return [item('book', '阅读', press(el)),
      ...Object.entries(READ).map(([k, name]) => item('check', '标为' + name, () => paper(id, now => API.patch('/v1/papers/' + id, { version: now.version, reading_status: k })))),
      item('copy', '复制标题', () => copy(title)), ...(arxiv ? [item('link', '打开 arXiv 页面', () => open('https://arxiv.org/abs/' + encodeURIComponent(arxiv).replace('%2F', '/'), '_blank', 'noopener'))] : [])] }],
    ['.cvm[data-m],.cvo[data-m]', el => { const text = el.querySelector('.mine,.b')?.innerText; return [...el.querySelectorAll('.cvt button')].map(b => item(icon(plain(b)), plain(b), press(b))).concat(text && !el.querySelector('[data-chat=copy]') ? item('copy', '复制', () => copy(text)) : []) }],
    ['.xih,.xv,.xlr,.kbi[data-library-entry]', el => (LIVE.handMenu?.(el) || []).map(a => item(a.icon, a.name, a.run))],
    ['[data-live-queue] .qdrag', el => LIVE.queueMenu?.(el) || []],
    ['.botr,[data-job]', inside], ['.item,.main li,.main tr,#mgmt li,#mgmt .setrow,.kbcard', el => { const acts = inside(el); return acts.length > 1 ? acts : [] }],
  ];
  document.addEventListener('contextmenu', e => {
    // Text being edited or selected keeps the browser's menu, with paste, spelling and look-up.
    if (e.defaultPrevented || e.shiftKey || !LIVE.on || e.target.closest('input,textarea,select,[contenteditable=true],.gtab,#sidemenu') || !getSelection().isCollapsed) return;
    for (const [where, make] of MENUS) {
      const el = e.target.closest(where);
      if (!el) continue;
      const acts = make(el);
      if (!acts.length) continue;
      e.preventDefault();
      const r = e.target.getBoundingClientRect(), keyed = !e.clientX && !e.clientY;   // The menu key has no pointer.
      return drop(el, acts, keyed ? { left: r.left, bottom: r.bottom } : { left: e.clientX, bottom: e.clientY - 4 });
    }
  });
}
