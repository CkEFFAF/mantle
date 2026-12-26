/* The sidebar's device status and row menus, the command palette (⌘K) and "/" commands (m35 §4). */
export function mountSide(host) {
  const { LIVE, S, WS, BOT, PN, PANEL_EXTRA, GSEC2, adminGroups, FOLD, API, esc, ic, av, toast, render, renderMgmt, openPanel, convId,
    reloadWorkspaces, workspaceSave, sidePins, botsAct, chatView, sideGo, deskAct, renderSide, renderAsst } = host;
  const input = document.getElementById('ask'), form = document.getElementById('composer');
  const isGroup = cid => cid === 'g' || !!LIVE.rooms[cid];
  const space = () => LIVE.spaces?.[S.ws];

  // Devices -----------------------------------------------------------------------------------
  let items = null, failed = false, timer = null;
  const open = new Set();
  const percent = value => typeof value === 'number' ? Math.max(0, Math.min(100, Math.round(value))) : null;
  const share = (used, total) => used != null && total > 0 ? percent(used / total * 100) : null;
  const size = bytes => bytes >= 1e12 ? (bytes / 1e12).toFixed(1) + ' TB' : Math.round(bytes / 1e9) + ' GB';
  const meter = (label, value) => value === null ? '' : `<span class="sdm${value >= 90 ? ' hot' : ''}" style="--v:${value}%"><span>${label} <b>${value}%</b></span></span>`;
  const bar = (label, value, text) => value === null ? '' : `<li><span>${esc(label)}</span><i class="${value >= 90 ? 'hot' : ''}" style="--v:${value}%"></i><em>${esc(text)}</em></li>`;
  // The busiest card speaks for the machine; opening the row lists them all.
  const gpuLoad = load => load.gpus.length ? percent(Math.max(...load.gpus.map(g => g.util_pct ?? 0))) : null;
  const STATE = { online: '在线', unstable: '连接不稳', offline: '离线' };
  function detail(d) {
    const l = d.load, lines = l ? l.gpus.map(g => bar('GPU ' + g.index, percent(g.util_pct), [`${percent(g.util_pct)}%`,
      g.mem_total_mb && `${Math.round((g.mem_used_mb || 0) / 1024)}/${Math.round(g.mem_total_mb / 1024)} GB`, g.temp_c != null && g.temp_c + '°C'].filter(Boolean).join(' · '))).join('') +
      bar('CPU', percent(l.cpu_pct), percent(l.cpu_pct) + '%') +
      bar('内存', share(l.mem_used_bytes, l.mem_total_bytes), l.mem_total_bytes ? `${size(l.mem_used_bytes)} / ${size(l.mem_total_bytes)}` : '') +
      bar('磁盘', share(l.disk_used_bytes, l.disk_total_bytes), l.disk_total_bytes ? `${size(l.disk_used_bytes)} / ${size(l.disk_total_bytes)}` : '') : '';
    const note = d.health === 'offline' ? '设备没有连上来，可能关机、断网，或客户端没有运行。' : lines ? '' : d.measured ? '暂时没有读到占用，稍后会自动重试。' : '更新这台设备的客户端后，这里会显示 GPU、CPU、内存和磁盘占用。';
    return `<div class="sdd">${d.job ? `<p>${ic('play', 12)} ${esc(d.job)}</p>` : ''}${lines ? `<ul>${lines}</ul>` : ''}${note ? `<p>${note}</p>` : ''}${
      d.gpu_models?.length ? `<p>${esc([...new Set(d.gpu_models)].map(m => { const n = d.gpu_models.filter(x => x === m).length; return (n > 1 ? n + ' × ' : '') + m.replace(/^NVIDIA (GeForce )?/, '') }).join('、'))}</p>` : ''}<span class="sdacts">${d.health === 'offline' ? '' : `<button data-files-open="${d.id}">文件</button>${LIVE.remoteButtons(d.id, d.name, d.family, '')}`}<button data-act="mOpen" data-s="account">管理</button></span></div>`;
  }
  function deviceRow(d) {
    const l = d.load, is = open.has(d.id);
    const right = l ? meter('GPU', gpuLoad(l)) + meter('CPU', percent(l.cpu_pct)) : `<span class="sdt">${d.job ? '运行任务中' : STATE[d.health]}</span>`;
    return `<li><button class="sdr" data-side="device" data-id="${d.id}" aria-expanded="${is}" title="${esc(d.name)} · ${STATE[d.health]}"><i class="sdi dvh${d.health === 'offline' ? ' off' : ''}" style="--h:${LIVE.hue(d.id)}">${ic('monitor', 12)}<i class="sdot ${d.health}"></i></i><span class="sdn">${esc(d.name)}</span>${right}</button>${is ? detail(d) : ''}</li>`;
  }
  function deviceHtml() {
    const on = items?.filter(d => d.health !== 'offline').length, active = S.tasks.filter(k => !k.you).length;
    const list = !items ? `<p class="sdnote">${failed ? '设备状态没有读到，稍后自动重试' : '正在读取设备…'}</p>`
      : items.length ? `<ul class="sdl">${items.map(deviceRow).join('')}</ul>`
        : `<button class="sdr" data-act="mOpen" data-s="account">${ic('plus', 14)}<span class="sdn">连接电脑或服务器</span></button>`;
    return `<div class="sec-label"><button data-side="fold" data-k="dev" aria-expanded="${!FOLD.dev}"><i>${ic('caret', 12, 2)}</i>设备 ${items?.length ? `<em>${on}/${items.length} 在线</em>` : ''}</button>${
      active ? `<button data-win="tasks" title="查看进行中的任务">${active} 项进行中</button>` : ''}</div>${FOLD.dev ? '' : list}`;
  }
  const RANK = { online: 0, unstable: 1, offline: 2 };
  function paintDevices() {
    const html = deviceHtml();
    for (const box of document.querySelectorAll('[data-side-devices]')) {
      if (LIVE.sideDevices === html && box.childElementCount) continue;
      const had = box.contains(document.activeElement) ? document.activeElement.dataset : null;
      box.innerHTML = html;
      if (had) box.querySelector(had.id ? `[data-id="${had.id}"]` : had.k ? `[data-k="${had.k}"]` : 'button')?.focus();
    }
    LIVE.sideDevices = html;
  }
  const watching = () => LIVE.on && document.visibilityState === 'visible' && (S.side && innerWidth > 960 || S.ph === 'watch' && innerWidth <= 760);
  async function readDevices() {
    clearTimeout(timer);
    if (watching()) {
      try {
        const reply = await API.get('/v1/devices/pulse');
        if (!Array.isArray(reply?.items)) throw Error();
        items = reply.items.sort((a, b) => RANK[a.health] - RANK[b.health] || a.name.localeCompare(b.name)); failed = false;
      } catch { failed = true }
      paintDevices();
    }
    clearTimeout(timer); timer = setTimeout(readDevices, FOLD.dev ? 60000 : 15000);
  }
  document.addEventListener('visibilitychange', () => { if (watching()) void readDevices() });

  // Row menus and pins ------------------------------------------------------------------------
  const pinKey = (ws, cid) => cid === 'g' ? LIVE.group[ws] && 'chat:' + LIVE.group[ws] : LIVE.rooms[cid] ? 'chat:' + LIVE.rooms[cid].id : 'bot:' + LIVE.idOf[cid];
  let pinning = false;
  // `change` gets the pinned keys in order and returns the wanted ones; keys that no longer lead anywhere are dropped.
  async function setPins(change, done) {
    const ws = S.ws;
    if (pinning) return;
    pinning = true;
    try {
      const next = row => { const shown = sidePins(row); return change((row.settings?.['ui.pins'] || []).filter((k, i) => WS[ws].convs.some(c => c.id === shown[i]))) };
      if (next(LIVE.spaces[ws]).length > 20) return toast('最多置顶 20 个');
      const put = () => { const row = LIVE.spaces[ws]; return API.patch('/v1/workspaces/' + row.id, { if_version: row.version, settings: { 'ui.pins': next(row) } }) };
      const saved = await put().catch(async error => { if (error.status !== 409) throw error; await reloadWorkspaces(); return put() });
      Object.assign(LIVE.spaces[ws], { version: saved.version, settings: saved.settings });
      WS[ws].pins = sidePins(LIVE.spaces[ws]);
      renderSide();
      if (done) toast(done);
    } catch { toast('没有保存，请重试') }
    finally { pinning = false }
  }
  function pin(cid) {
    const key = pinKey(S.ws, cid), adding = !WS[S.ws].pins.includes(cid);
    if (key) return setPins(kept => adding ? [...kept.filter(k => k !== key), key] : kept.filter(k => k !== key), adding ? '已置顶' : '已取消置顶');
  }
  // Put it before another pinned one, or at the end.
  function pinAt(cid, before) {
    const key = pinKey(S.ws, cid), stop = before && pinKey(S.ws, before);
    if (!key) return toast('先说一句话，再置顶这个对话');
    if (key === stop) return;
    return setPins(kept => { const rest = kept.filter(k => k !== key), i = stop ? rest.indexOf(stop) : -1; rest.splice(i < 0 ? rest.length : i, 0, key); return rest });
  }
  // Rows drag into the pinned tiles, tiles drag into another order, and a tile dropped on the lists is unpinned.
  const side = document.getElementById('side');
  let dragged = null;
  const spot = event => {
    const zone = event.target.closest?.('.ptiles,.pindrop'); if (!zone) return null;
    const tiles = [...zone.querySelectorAll('.ptile')].filter(t => t.dataset.pin !== dragged);
    return { zone, before: tiles.find(t => { const r = t.getBoundingClientRect(); return event.clientY < r.top || event.clientY < r.bottom && event.clientX < r.left + r.width / 2 }) };
  };
  const unmark = () => side.querySelectorAll('.pinhere,.pinon').forEach(el => el.classList.remove('pinhere', 'pinon'));
  side.addEventListener('dragstart', event => {
    const row = event.target.closest?.('[data-pin]'); if (!row) return;
    dragged = row.dataset.pin; event.dataTransfer.effectAllowed = 'move'; event.dataTransfer.setData('text/plain', BOT[dragged]?.n || '群聊');
    side.classList.add('pinning');
  });
  side.addEventListener('dragover', event => {
    if (!dragged) return;
    unmark();
    const at = spot(event), away = !at && WS[S.ws].pins.includes(dragged) && event.target.closest('.conv-list');
    if (!at && !away) return;
    event.preventDefault();
    if (at) { at.zone.classList.add('pinon'); at.before?.classList.add('pinhere') }
  });
  side.addEventListener('drop', event => {
    if (!dragged) return;
    event.preventDefault();
    const at = spot(event), cid = dragged;
    if (at) void pinAt(cid, at.before?.dataset.pin); else if (WS[S.ws].pins.includes(cid)) void pin(cid);
  });
  side.addEventListener('dragend', () => { dragged = null; unmark(); side.classList.remove('pinning') });
  const botOf = cid => LIVE.bots.find(b => b.id === LIVE.idOf[cid]);
  async function pause(cid) {
    const bot = botOf(cid), paused = bot.status === 'paused';
    try { await API.post(`/v1/bots/${bot.id}/${paused ? 'resume' : 'pause'}`); await reloadWorkspaces(); toast(bot.name + (paused ? ' 已恢复' : ' 已暂停，不会再开始新任务')) }
    catch { toast('没有成功，请重试') }
  }
  async function leave(cid) {
    const row = space(), bot = botOf(cid);
    if (!await uiAsk(`把「${bot.name}」移出「${row.title}」？Bot 和对话都会保留。`, '移出')) return;
    try { await workspaceSave('PUT', '/' + row.id + '/bots', { if_version: row.version, bots: row.bots.filter(b => b.bot_id !== bot.id).map(({ bot_id, primary }) => ({ bot_id, primary })) }) }
    catch (error) { toast(error.message) }
  }
  const editBot = cid => document.querySelector(`#side .siderow [data-studio-bot="${cid}"]`)?.click();
  const inChat = (name, cid) => chatView().then(chat => chat[name](S.ws, cid)).catch(() => toast('群聊功能加载失败，请重试'));
  function rowActs(cid) {
    const pinned = WS[S.ws].pins.includes(cid), acts = [];
    const add = (icon, name, run) => acts.push({ icon, name, run });
    if (pinKey(S.ws, cid)) add('pin', pinned ? '取消置顶' : '置顶', () => pin(cid));
    if (pinned && WS[S.ws].pins[0] !== cid) add('left', '移到最前', () => pinAt(cid, WS[S.ws].pins[0]));
    if (isGroup(cid)) {
      add('users', '成员与邀请', () => sideGo(S.ws, cid, 'people'));
      if (convId(S.ws, cid)) add('pen', '改群名', () => inChat('rename', cid));
      if (cid === 'g') add('sliders', '调整 Bot', () => botsAct('members', space()));
      else add('x', '退出或关闭群聊', () => inChat('leave', cid));
    } else {
      add('gear', '设置', () => editBot(cid));
      add(botOf(cid)?.status === 'paused' ? 'play' : 'pause', botOf(cid)?.status === 'paused' ? '恢复' : '暂停', () => pause(cid));
      add('x', '移出工作面', () => leave(cid));
    }
    return acts;
  }
  const menu = button => drop(button, rowActs(button.dataset.id));
  // Files start with the question which device.
  async function filesMenu(button) {
    if (!items) items = await API.get('/v1/devices/pulse').then(r => r.items, () => null);
    if (!items?.length) return LIVE.files();
    drop(button, items.map(d => ({ icon: 'monitor', name: esc(d.name) + (d.health === 'offline' ? '<small>离线</small>' : ''), off: d.health === 'offline', run: () => LIVE.files(d.id) })));
  }
  function drop(button, acts, at = button.getBoundingClientRect()) {
    document.getElementById('sidemenu')?.remove();
    const had = button.hasAttribute('aria-expanded'), box = document.createElement('div');
    box.id = 'sidemenu'; box.className = 'sdmenu'; box.setAttribute('role', 'menu'); box.setAttribute('aria-label', button.getAttribute('aria-label') || '操作');
    box.innerHTML = acts.map((a, i) => `<button role="menuitem" data-i="${i}"${a.off ? ' disabled' : ''}>${ic(a.icon, 15)}${a.name}</button>`).join('');
    document.body.appendChild(box);
    const place = () => {
      box.style.left = Math.max(8, Math.min(at.left, innerWidth - box.offsetWidth - 8)) + 'px';
      box.style.top = Math.max(8, Math.min(at.bottom + 4, innerHeight - box.offsetHeight - 8)) + 'px';
    };
    place();
    // The first menu can come before its own styles, when its size is not known yet.
    if (getComputedStyle(box).position !== 'fixed') document.querySelector('link[href*="/side-tools.css"]')?.addEventListener('load', place, { once: true });
    if (had) button.setAttribute('aria-expanded', 'true');
    const close = () => { box.remove(); if (had) button.setAttribute('aria-expanded', 'false'); removeEventListener('pointerdown', away, true) };
    const away = event => { if (!box.contains(event.target)) close() };
    addEventListener('pointerdown', away, true);
    box.addEventListener('click', event => { const b = event.target.closest('[data-i]'); if (b) { close(); acts[+b.dataset.i].run() } });
    box.addEventListener('keydown', event => {
      const list = [...box.querySelectorAll(':enabled')], i = list.indexOf(document.activeElement);
      if (event.key === 'Escape') { event.stopPropagation(); close(); button.focus() }
      else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); list.at((i + (event.key === 'ArrowDown' ? 1 : -1)) % list.length).focus() }
      else if (event.key === 'Tab') close();
    });
    box.querySelector(':enabled')?.focus();
  }

  // Commands ----------------------------------------------------------------------------------
  const current = () => S.conv[S.ws];
  const settings = (s, ws = 'all') => { Object.assign(S.mg, { s, ws, bot: null }); renderMgmt() };
  const say = text => { sideGo(S.ws, current()); input.value = text; form.requestSubmit() };
  async function invite(name) {
    if (!isGroup(current())) return toast('先打开一个群聊，再邀请别人');
    sideGo(S.ws, current(), 'people');
    const chat = await chatView();
    await chat.invite(name);
  }
  async function until(find, tries = 40) { for (let i = 0; i < tries; i++) { const el = find(); if (el) return el; await new Promise(r => setTimeout(r, 100)) } }
  function showDevices() {
    if (innerWidth <= 960) return settings('account');
    S.side = true; FOLD.dev = false; items?.forEach(d => open.add(d.id)); render(); void readDevices();
  }
  // Each has a short name to type after "/"; `arg` says what may follow it.
  function commands() {
    const cid = current(), group = isGroup(cid), pinned = WS[S.ws].pins?.includes(cid), live = !!space()?.id;
    return [
      { cmd: '新群', en: 'new', name: '新建群聊', icon: 'users', arg: '群名', run: a => chatView().then(c => c.create(a)) },
      { cmd: '新Bot', en: 'bot', name: '新建 Bot', note: '用一段话说明，AI 帮你搭好', icon: 'wand', arg: '它要做什么', run: a => botsAct('create', space(), a) },
      live && { cmd: '新面板', en: 'panel', name: '新建自己的面板', note: '笔记、清单、链接', icon: 'grid', run: () => deskAct('newPanel') },
      live && { cmd: '新工作面', en: 'space', name: '新建工作面', icon: 'folder', run: () => deskAct('newSpace') },
      { cmd: '设备', en: 'devices', name: '查看设备占用', icon: 'monitor', run: showDevices },
      group && { cmd: '邀请', en: 'invite', name: '邀请别人进群', icon: 'plus', arg: '用户名', run: invite },
      group && { cmd: '成员', en: 'members', name: '群成员', icon: 'users', run: () => sideGo(S.ws, cid, 'people') },
      group && convId(S.ws, cid) && { cmd: '改名', en: 'rename', name: '改群名', icon: 'pen', run: () => inChat('rename', cid) },
      group && live && { cmd: '调整Bot', en: 'bots', name: '调整群里的 Bot', icon: 'sliders', run: () => cid === 'g' ? botsAct('members', space()) : sideGo(S.ws, cid, 'people') },
      { cmd: '总结', en: 'summary', name: '总结这段对话', icon: 'list', chat: 1, run: () => say('总结一下我们到现在为止的讨论：结论、待办、还没定下来的事。') },
      { cmd: '待办', en: 'todo', name: '列出接下来要做的事', icon: 'check2', chat: 1, run: () => say('根据我们到现在为止的讨论，列出接下来要做的事，写明谁来做、先后顺序。') },
      { cmd: '任务', en: 'tasks', name: '进行中的任务', icon: 'clock', run: () => sideGo(S.ws, cid, 'tasks') },
      { cmd: '待处理', en: 'pending', name: '等我处理的事', icon: 'bell', run: () => sideGo(S.ws, cid, 'pending') },
      live && pinKey(S.ws, cid) && { cmd: pinned ? '取消置顶' : '置顶', en: 'pin', name: pinned ? '取消置顶这个对话' : '置顶这个对话', icon: 'pin', run: () => pin(cid) },
      { cmd: '论文', en: 'paper', name: '导入论文', icon: 'book', run: async () => { if (S.ws === 'daily') sideGo('research'); openPanel('paper'); render(); (await until(() => document.querySelector('[data-pa=import]')))?.click() } },
      !group && LIVE.idOf[cid] && { cmd: '设置', en: 'config', name: `设置「${BOT[cid].n}」`, icon: 'gear', run: () => { S.side = true; FOLD.bot = false; render(); editBot(cid) } },
      { cmd: '例程', en: 'auto', name: '自动化和提醒', icon: 'clock', run: () => settings('auto') },
      { cmd: '模型', en: 'model', name: '模型设置', icon: 'chat', run: () => settings('models') },
      { cmd: '用量', en: 'usage', name: '用量与上限', icon: 'chart', run: () => settings('usage') },
    ].filter(Boolean);
  }
  const has = (query, ...texts) => { const q = query.toLowerCase().split(/\s+/).filter(Boolean), all = texts.filter(Boolean).join(' ').toLowerCase(); return q.every(part => all.includes(part)) };

  // "/" in the composer
  const popup = Object.assign(document.createElement('div'), { id: 'askSlash', className: 'sdmenu sdslash', hidden: true });
  popup.setAttribute('role', 'listbox'); popup.setAttribute('aria-label', '快捷命令'); form.appendChild(popup);
  let options = [], chosen = 0;
  function slash() {
    const typed = /^[/／](\S*)(\s+(.*))?$/.exec(input.value), word = typed?.[1].toLowerCase() ?? '';
    const all = typed && document.activeElement === input ? commands() : [];
    const exact = all.filter(c => c.cmd.toLowerCase() === word || c.en === word);
    options = typed?.[2] !== undefined ? exact : all.filter(c => c.cmd.toLowerCase().includes(word) || c.en.startsWith(word) || c.name.toLowerCase().includes(word));
    chosen = Math.max(0, options.indexOf(exact[0])); paintSlash();
  }
  function paintSlash() {
    popup.hidden = !options.length;
    popup.innerHTML = options.map((c, i) => `<button type="button" role="option" id="askSlash${i}" aria-selected="${i === chosen}" data-i="${i}">${ic(c.icon, 15)}<b>/${esc(c.cmd)}</b>${c.arg ? `<i>${esc(c.arg)}</i>` : ''}<small>${esc(c.name)}</small></button>`).join('');
    popup.children[chosen]?.scrollIntoView({ block: 'nearest' });
    if (options.length) input.setAttribute('aria-activedescendant', 'askSlash' + chosen); else input.removeAttribute('aria-activedescendant');
  }
  function use(command) {
    const arg = (/^[/／]\S*\s+(.*)$/.exec(input.value)?.[1] || '').trim();
    input.value = ''; options = []; paintSlash();
    void Promise.resolve(command.run(arg)).catch(() => toast('没有成功，请重试'));
  }
  input.addEventListener('blur', () => setTimeout(() => { if (document.activeElement !== input) { options = []; paintSlash() } }, 150));
  input.addEventListener('input', () => { if (!/^[/／]/.test(input.value) && options.length) { options = []; paintSlash() } });
  input.addEventListener('keydown', event => {
    if (!options.length || event.isComposing) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') chosen = (chosen + (event.key === 'ArrowDown' ? 1 : options.length - 1)) % options.length;
    else if (event.key === 'Tab') { input.value = '/' + options[chosen].cmd + ' '; event.preventDefault(); return slash() }
    else if (event.key === 'Enter') { event.preventDefault(); event.stopImmediatePropagation(); return use(options[chosen]) }
    else if (event.key === 'Escape') options = [];
    else return;
    event.preventDefault(); paintSlash();
  }, true);
  popup.addEventListener('pointerdown', event => { const b = event.target.closest('[data-i]'); if (b) { event.preventDefault(); use(options[+b.dataset.i]) } });

  // ⌘K: the same commands plus everywhere there is to go
  function palette() {
    const was = document.getElementById('palette');
    if (was) return was.remove();
    const from = document.activeElement, box = Object.assign(document.createElement('div'), { id: 'palette' });
    box.innerHTML = `<div class="pal" role="dialog" aria-modal="true" aria-label="命令面板"><label>${ic('search', 17)}<input role="combobox" aria-expanded="true" aria-controls="palList" aria-label="搜索、打开、运行命令" placeholder="搜索对话、Bot、面板、设置，或运行命令" autocomplete="off"></label><div id="palList" role="listbox"></div><footer>↑↓ 选择 · Enter 打开 · Esc 关闭 · 在聊天框里输入 / 也能用这些命令</footer></div>`;
    document.body.appendChild(box);
    const field = box.querySelector('input'), list = box.querySelector('#palList'), many = Object.keys(WS).length > 1;
    const spaces = Object.entries(WS).filter(([, v]) => !v.hidden);
    const all = [
      ...commands().map(c => ({ group: '命令', icon: c.icon, name: c.name, note: '/' + c.cmd, find: c.en, run: () => c.run('') })),
      ...spaces.flatMap(([k, v]) => v.convs.map(c => ({ group: '对话', cid: c.id, name: c.name, note: many ? v.name : '', find: c.note, run: () => sideGo(k, c.id) }))),
      ...spaces.map(([k, v]) => ({ group: '工作面', icon: v.icon, name: v.name, find: v.title, run: () => { S.ws = k; S.fs = S.maxG = null; S.atab = 'chat'; render(); void host.loadMessages(k, S.conv[k]) } })),
      ...Object.keys(PANEL_EXTRA).filter(p => PN[p]).map(p => ({ group: '面板', icon: PN[p][1], name: PN[p][0], note: '放进当前工作面', run: () => { openPanel(p); render() } })),
      ...adminGroups(GSEC2).flatMap(g => g[1]).map(([s, name, icon]) => ({ group: '设置', icon, name, run: () => settings(s) })),
      ...(items || []).map(d => ({ group: '设备', icon: 'monitor', name: d.name, note: STATE[d.health], run: () => { open.add(d.id); showDevices() } })),
    ];
    let shown = [], at = 0;
    const paint = () => {
      const q = field.value.trim().replace(/^[/／]/, '');
      shown = q ? all.filter(x => has(q, x.name, x.note, x.find, x.group)).slice(0, 40) : all.filter(x => x.group === '命令' || x.group === '对话' || x.group === '工作面');
      at = Math.min(at, Math.max(0, shown.length - 1));
      list.innerHTML = shown.map((x, i) => (x.group !== shown[i - 1]?.group ? `<h4>${x.group}</h4>` : '') + `<button type="button" role="option" tabindex="-1" id="pal${i}" data-i="${i}" aria-selected="${i === at}">${x.cid ? av(x.cid, 1).replace(/ data-studio-bot="[^"]*"/, '') : `<span class="pali">${ic(x.icon, 15)}</span>`}<b>${esc(x.name)}</b><small>${esc(x.note || '')}</small></button>`).join('') || '<p>没有找到。换个词试试。</p>';
      list.querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'nearest' });
      field.setAttribute('aria-activedescendant', 'pal' + at);
    };
    const close = () => { box.remove(); if (from?.isConnected) from.focus() };
    const go = i => { const x = shown[i]; if (!x) return; box.remove(); void Promise.resolve(x.run()).catch(() => toast('没有成功，请重试')) };
    field.addEventListener('input', () => { at = 0; paint() });
    box.addEventListener('keydown', event => {
      if (event.isComposing) return;
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close() }
      else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); at = (at + (event.key === 'ArrowDown' ? 1 : shown.length - 1)) % (shown.length || 1); paint() }
      else if (event.key === 'Enter') { event.preventDefault(); go(at) }
      else if (event.key === 'Tab') event.preventDefault();
    });
    box.addEventListener('click', event => { if (event.target === box) return close(); const b = event.target.closest('[data-i]'); if (b) go(+b.dataset.i) });
    paint(); field.focus();
  }

  function act(button) {
    const what = button.dataset.side;
    if (what === 'menu') return menu(button);
    if (what === 'files') return void filesMenu(button);
    if (what === 'device') { const id = button.dataset.id; if (!open.delete(id)) open.add(id); paintDevices() }
  }
  void import('/studio/right-click.js?v=__RIGHT_TAG__').then(m => m.rightClick({ ...host, drop, rowActs, devices: () => items || [], settings, until }), () => {});
  paintDevices(); void readDevices();
  return { act, slash, palette, drop, devices: () => { paintDevices(); if (!FOLD.dev) void readDevices() } };
}
