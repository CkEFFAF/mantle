/* One icon per kind of work, and bots shown with their face wherever one is chosen (0015 §5.4).
 * Loaded after the first screen. Templates only name the thing: data-work="title or duty" (data-by="bot key"), data-does="a request in words".
 * Buttons that start work get the same icons from their label; save, cancel, close and the like stay plain.
 * A drop-down of bots stays a native <select>: its value, events and keyboard are the same, only the closed look and the open list are drawn here. */
const CSS = `
.wki{display:inline-grid;place-items:center;flex:none;width:18px;height:18px;margin-right:6px;border-radius:5px;vertical-align:-3px;background:var(--gray-soft);color:var(--fg)}
.wki.accent{background:var(--accent-soft);color:var(--accent)} .wki.teal{background:var(--teal-soft);color:var(--teal)} .wki.amber{background:var(--amber-soft);color:var(--amber)} .wki.violet{background:var(--violet-soft);color:var(--violet)} .wki.rose{background:var(--rose-soft);color:var(--rose)}
.wki.bare{width:auto;height:auto;margin-right:4px;background:none;color:inherit;vertical-align:-2px}
.idn{display:inline-flex;align-items:center;gap:4px;max-width:100%;padding:0 6px 0 3px;border-radius:6px;background:var(--gray-soft);font-size:.93em;font-weight:500;line-height:1.55;vertical-align:-3px;overflow-wrap:anywhere}
.idn>svg{flex:none;color:var(--muted)} .idn>.av.av{width:18px;height:18px;border-radius:5px;outline:0;box-shadow:none;flex:none} .idn>.av svg{width:13px;height:13px} .idn[data-studio-bot]{cursor:pointer}
.atn>.av.av{width:16px;height:16px;margin-right:3px;border-radius:5px;vertical-align:-3px;outline:0;box-shadow:none} .atn>.av svg{width:12px;height:12px} .atn .agm{display:none}
.btn>svg.wkb{flex:none;opacity:.85}
select.fsel.fsel{padding-left:34px!important;background-image:var(--face),linear-gradient(45deg,transparent 50%,var(--muted) 50%),linear-gradient(-45deg,transparent 50%,var(--muted) 50%)!important;background-size:20px 20px,5px 5px,5px 5px!important;background-position:left 8px center,right 14px center,right 9px center!important}
#botpick{position:fixed;z-index:400;margin:0;padding:6px;overflow:auto;border:1px solid var(--line);border-radius:12px;background:var(--surface);color:var(--fg);box-shadow:0 14px 44px var(--shadow);outline:0;font-size:14px}
#botpick h6{margin:0;padding:8px 8px 4px;font-size:12px;font-weight:500;color:var(--muted)}
#botpick [role=option]{display:flex;align-items:center;gap:10px;min-height:38px;padding:5px 8px;border-radius:8px;cursor:pointer}
#botpick [role=option].at{background:var(--gray-soft)} #botpick [aria-disabled=true]{opacity:.5;cursor:default}
#botpick .bpn{flex:1;min-width:0;display:grid;line-height:1.35} #botpick b{font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap} #botpick small{font-size:12px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#botpick [role=option]>svg{flex:none;color:var(--accent)} #botpick .av.none{background:var(--gray-soft);color:var(--muted)}
@media (pointer:coarse){#botpick [role=option]{min-height:46px}}
`;
// Icons the page did not have yet.
const DRAWN = {
  draft: '<path d="M13 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h5"/><path d="M13 3v5h5M18 8v2"/><path d="M8.500 12.500h4M14 20.500l.7-2.700 4.600-4.600a1.400 1.400 0 0 1 2 2l-4.600 4.600z"/>',
  exam: '<rect x="4" y="4" width="16" height="17" rx="2"/><path d="M9 2.500h6v3H9zM8 11.500l1.300 1.300 2.200-2.500M14 12h2.500M8 16.500l1.300 1.300 2.200-2.500M14 17h2.500"/>',
  report: '<path d="M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z"/><path d="M14 3v5h5M8.500 17.500v-3M12 17.500v-6M15.500 17.500v-2"/>',
  review: '<path d="M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h5M14 3v5h5M19 8v2"/><circle cx="15.500" cy="15.500" r="3.500"/><path d="m18.200 18.200 2.800 2.800"/>',
  outline: '<path d="M4 5h9M8 10h12M8 14.500h9M12 19h8"/>',
  redo: '<path d="M9 14 4 9l5-5"/><path d="M4 9h10.500a5.500 5.500 0 0 1 0 11H11"/>',
  formula: '<path d="M18 5H7l6 7-6 7h11"/>',
  trash: '<path d="M4 7h16M9 7V4h6v3M6.500 7l1 13h9l1-13"/>',
};
// [icon, tone, name, duties, bots, words]. The first line whose words are in the title wins; without one, the bot's own trade decides.
const WORK = [
  ['exam', 'violet', '出题考核', 'questions grade', '', /考核|出题|小测|考题|测验/],
  ['cards', 'teal', '复习', '', '', /复习|卡片/],
  ['image', 'violet', '图解', 'visual', 'visual-maker', /图解|动图|画图|绘图|板书|配图|插图/],
  ['speaker', 'teal', '配音', 'voice', '', /配音|朗读|音频/],
  ['outline', 'accent', '大纲', 'outline', '', /大纲|提纲/],
  ['wand', 'violet', '改写', 'rewrite', '', /改写|重写|润色/],
  ['lang', 'teal', '翻译', '', '', /翻译/],
  ['review', 'amber', '审校', 'check', 'reviewer', /审校|审阅|检查|核对|校对/],
  ['draft', 'accent', '写作', 'write', 'textbook-writer', /草稿|写作|起草|撰写|章节|初稿/],
  ['chart', 'accent', '分析结果', '', '', /结果|分析|对比|指标|曲线/],
  ['report', 'accent', '汇总', '', '', /周报|日报|晨报|简报|汇总|总结|报告/],
  ['flask', 'accent', '实验', '', 'lab-runner', /实验|训练|复现|消融|跑|\bseed\b|\bepoch\b/i],
  ['book', 'teal', '阅读', '', 'paper-reader', /^读|论文|文献|阅读|精读|解析/],
  ['code', 'gray', '代码', '', 'code-helper', /代码|脚本|部署|修复|重构|\bbug\b/i],
  ['layers', 'teal', '整理资料', 'extract', 'archivist', /资料|整理|抽取|归档/],
  ['cap', 'teal', '讲解', 'feynman.check interview', 'study-coach', /讲解|费曼|面试|答疑/],
  ['news', 'amber', '资讯', '', 'news-scout', /资讯|热点|新闻/],
  ['table', 'gray', '表格', '', 'clerk', /表格|台账|填表/],
  ['cal', 'amber', '日程', '', 'scheduler', /日程|日历|安排|提醒|待办|计划/],
  ['search', 'accent', '研究', '', 'research-partner', /查找|搜索|检索|调研|研究/],
  ['check2', 'amber', '日常事务', '', 'life-assistant', /购物|清单|开销/],
];
const DOES = [
  ['term', '执行命令', /执行命令|运行命令/], ['draft', '提交草稿', /草稿/], ['play', '启动 Agent', /启动/], ['trash', '删除', /删除/], ['copy', '复制文件', /复制/], ['brain', '记忆', /记住|记忆/], ['users', '管理 Bot', /(新建|修改) ?(Bot|群聊)/],
  ['send', '发送', /发送|分享/], ['pen', '写入', /写入|写一条|写设备|修改|更新/], ['eye', '读取', /读取|查看/],
];
// A button that starts something, by its label. Order matters: the more particular first.
const PRESS = [
  ['redo', /^(确认)?退回|^提修改意见$/], ['cards', /复习/], ['exam', /考核|小测|^再考$|重新考$|错题|^去练$/], ['wand', /重写|改写|AI 改|^让改$|按建议改|^生成建议$|助手改/],
  ['formula', /公式/], ['draft', /草稿/], ['report', /周报/], ['board', /生成板书/], ['image', /动图|图解/], ['outline', /大纲/],
  ['flask', /提交到队列|^试运行$|测试集评测/], ['play', /^采纳并执行$|^现在就做$|^播放$/], ['flag', /基线/], ['chart', /看板|对比/], ['stop', /止损/],
  ['review', /核验|重新检查|核对/], ['comment', /批注/], ['pen', /笔记/], ['network', /知识网|挂接|主干|联系/], ['layers', /抽取/], ['cap', /加入学习|学习教练/],
  ['cal', /排进/], ['ask', /^请 Bot 回答$|^解释$|^再问一次$/], ['book', /阅读|^去读$/], ['download', /^导出|^下载/], ['upload', /^导入|^上传/],
  ['send', /^发送|^发到|^现在发送$/], ['db', /存到|存进|入库/], ['refresh', /^刷新|^重新(生成|查询|抽取|加载|读取)$/], ['pause', /^暂停$/], ['trash', /^删除/], ['check', /^(批准|采纳|采用|同意|定稿|只采纳)/],
];
/*@TOOLS@*/
const TOOL_ICON = ['chat', 'brain', 'monitor', 'flask', 'users', 'book', 'cap', 'cal'];
const TOOL = new Map(toolGroups.flatMap(([, names], i) => Object.entries(names).map(([key, name]) => [key, [name, TOOL_ICON[i]]])));
// Ids are read only where people read what bots say, never in commands, code, links or fields.
const TALK = '#abody,#askTray,#mdet,.fwin,#xmWin', RAW = 'pre,a,textarea,input,select,svg,.idn,.dvt,.cvat,.atn,[contenteditable],[data-chat=file]';
const UUID = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}';
const CODE = new RegExp(`user:${UUID}/domain:[\\w-]+(?:/project:[\\w-]+)?|(?:(?:device|bot|user|conversation|chat):)?${UUID}|\\b[a-z]+(?:\\.[a-z_]+)+\\b|\\bask_user\\b`, 'g');
export function mountMarks({ LIVE, WS, BOT, API, P, ic, esc, av }) {
  for (const [name, d] of Object.entries(DRAWN)) P[name] ||= d;
  const sheet = new CSSStyleSheet();
  sheet.replaceSync(CSS);
  document.adoptedStyleSheets.push(sheet);
  const slugOf = key => LIVE.bots.find(b => b.id === LIVE.idOf[key])?.slug || '';
  function workOf(text, key) {
    const duty = /^learning\.([a-z.]+)$/.exec(text)?.[1], has = (list, one) => list.split(' ').includes(one);
    if (duty) return WORK.find(w => has(w[3], duty)) || null;
    const slug = slugOf(key);
    return WORK.find(w => w[5].test(text)) || (slug && WORK.find(w => w[4] === slug)) || null;
  }
  function mark(el, icon, tone, name, bare) {
    if (!P[icon]) return;
    const i = document.createElement('i');
    i.className = 'wki ' + (bare ? 'bare' : tone); i.title = name; i.dataset.kind = icon;
    i.innerHTML = ic(icon, 12, 2);
    el.prepend(i);
  }
  function press(b) {
    const text = b.textContent.trim();
    if (!text || text.length > 16 || /[？?]$/.test(text) || b.querySelector('svg,img')) return;
    const icon = PRESS.find(p => p[1].test(text))?.[0];
    if (icon && P[icon]) { b.insertAdjacentHTML('afterbegin', ic(icon, 14)); b.firstElementChild.classList.add('wkb') }
  }

  /* ---- ids and code names as what they stand for ---- */
  const tag = (icon, name, raw) => `<span class="idn" title="${esc(raw)}">${icon}${esc(name)}</span>`;
  function chatName(match) {
    const room = Object.keys(LIVE.rooms || {}).find(cid => match(LIVE.rooms[cid]));
    return room && (BOT[room]?.n || LIVE.rooms[room].title) || '';
  }
  function named(raw, plain) {
    const tool = TOOL.get(raw);
    if (tool) return tag(ic(tool[1], 12, 2), tool[0], raw);
    const scope = /^user:[^/]+\/domain:([\w-]+)(?:\/project:([\w-]+))?$/.exec(raw);
    if (scope) {
      const ws = Object.keys(WS).find(k => LIVE.scope?.[k] === raw.split('/project:')[0]);
      if (!ws) return '';
      const chat = scope[2] && scope[2] !== 'hub' && chatName(r => r.scope_id === raw);
      return !scope[2] || scope[2] === 'hub' ? tag(ic('grid', 12, 2), WS[ws].name, raw) : chat ? tag(ic('chat', 12, 2), chat, raw) : '';
    }
    const id = raw.replace(/^[a-z]+:/, ''), key = LIVE.keyOf[id] || (plain ? '' : LIVE.keyOf[LIVE.bots.find(b => b.slug === raw)?.id]);
    if (key && BOT[key]) return tag(av(key, 1), BOT[key].n, raw);
    if (LIVE.hosts?.[id]) return LIVE.dev(id, LIVE.hosts[id]).replace('<span ', `<span title="${esc(raw)}" `);
    if (id === LIVE.uid) return tag(ic('users', 12, 2), '你', raw);
    const ws = Object.keys(LIVE.group || {}).find(k => LIVE.group[k] === id), chat = ws ? (WS[ws]?.name || '') + '群聊' : chatName(r => r.id === id);
    if (chat) return tag(ic('chat', 12, 2), chat, raw);
    const direct = Object.keys(LIVE.direct || {}).find(b => LIVE.direct[b] === id), one = direct && LIVE.keyOf[direct];
    return one ? tag(av(one, 1), '与 ' + BOT[one].n + ' 的单聊', raw) : '';
  }
  // Devices are read once, when an id is not something else.
  let hosts = null;
  function askHosts() {
    if (hosts || LIVE.hosts) return;
    hosts = API.get('/v1/devices').then(list => { LIVE.hosts ||= Object.fromEntries((list?.items || []).map(d => [d.id, d.name])); document.querySelectorAll(TALK).forEach(names) }).catch(() => { setTimeout(() => { hosts = null }, 60000) });
  }
  const BEFORE = /(?:\b[iI][dD]|编号|代号)\s*[:：=]?\s*$/;
  function chipOf(raw, plain, el) {
    const html = named(raw, plain);
    if (!html) { if (new RegExp(UUID).test(raw)) askHosts(); return null }
    const box = document.createElement('template');
    box.innerHTML = html;
    // The whole chip opens the bot's card, except on something that is a button already.
    const chip = box.content.firstChild, face = chip.querySelector('[data-studio-bot]');
    if (face && !el.closest('button')) chip.dataset.studioBot = face.dataset.studioBot;
    face?.removeAttribute('data-studio-bot');
    return chip;
  }
  function names(root) {
    const texts = [], walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walk.nextNode()) { const n = walk.currentNode; if (n.data.length > 2 && !n.parentElement.closest(RAW)) texts.push(n) }
    for (const n of texts) {
      const code = n.parentElement.closest('code');
      if (code) {
        // In code only a whole name counts: part of a command stays as it was written.
        const chip = code.childNodes.length === 1 && chipOf(n.data.trim(), false, code), last = code.previousSibling;
        if (!chip) continue;
        if (last?.nodeType === 3 && !TOOL.has(n.data.trim())) last.data = last.data.replace(BEFORE, '');
        code.replaceWith(chip);
        continue;
      }
      const parts = []; let at = 0;
      for (const m of n.data.matchAll(CODE)) {
        const chip = chipOf(m[0], true, n.parentElement);
        if (!chip) continue;
        const before = n.data.slice(at, m.index);
        parts.push(TOOL.has(m[0]) ? before : before.replace(BEFORE, ''), chip);
        at = m.index + m[0].length;
      }
      if (parts.length) n.replaceWith(...parts, n.data.slice(at));
    }
  }

  /* ---- @name with the face of the bot, in titles and wherever bots talk ---- */
  let atWords = null, atFor = '';
  function mentions(root) {
    if (!/[@＠]/.test(root.textContent)) return;
    const list = LIVE.bots.map(b => b.name).filter(Boolean).sort((a, b) => b.length - a.length), key = list.join('\n');
    if (!list.length) return;
    // Not inside an e-mail address, and not the start of a longer word.
    if (key !== atFor) { atFor = key; atWords = new RegExp(`(?<![A-Za-z0-9._%+@＠-])[@＠](${list.map(n => n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})(?![\\w/])`, 'gi') }
    const texts = [], walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walk.nextNode()) { const n = walk.currentNode; if (/[@＠]/.test(n.data) && !n.parentElement.closest(RAW + ',code')) texts.push(n) }
    for (const n of texts) {
      const parts = []; let at = 0;
      for (const m of n.data.matchAll(atWords)) {
        const bot = LIVE.keyOf[LIVE.bots.find(b => b.name.toLowerCase() === m[1].toLowerCase())?.id];
        if (!bot || !BOT[bot]) continue;
        const span = document.createElement('span');
        span.className = 'atn'; span.innerHTML = av(bot, 1); span.append(m[0]);
        if (n.parentElement.closest('button')) span.firstChild.removeAttribute('data-studio-bot');
        parts.push(n.data.slice(at, m.index), span); at = m.index + m[0].length;
      }
      if (parts.length) n.replaceWith(...parts, n.data.slice(at));
    }
  }

  /* ---- drop-downs of bots ---- */
  const keyIn = value => LIVE.keyOf[value] || (/^b[0-9a-f]{32}$/.test(value) && BOT[value] ? value : '');
  // At least one bot, and at most one choice that is something else ("everyone", "add…").
  const ofBots = s => { const all = [...s.options].filter(o => o.value), bots = all.filter(o => keyIn(o.value)); return bots.length > 0 && all.length - bots.length <= 1 };
  const faces = new Map();
  function faceUrl(key) {
    if (!faces.has(key)) {
      const probe = document.createElement('span');
      probe.className = key ? 'av ' + BOT[key].c : 'av gray';
      document.body.append(probe);
      const { backgroundColor: back, color } = getComputedStyle(probe);
      probe.remove();
      const drawing = (key && BOT[key].f || LIVE.face()).replace(/^<svg[^>]*>|<\/svg>$/g, '').replaceAll('class="ey"', 'stroke-width="3"');
      faces.set(key, `url("data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><rect width="24" height="24" rx="7" fill="${back}"/><g transform="translate(4 4) scale(.667)" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${drawing}</g></svg>`)}")`);
    }
    return faces.get(key);
  }
  function dress(s) {
    const bots = !s.multiple && ofBots(s), key = bots && keyIn(s.value);
    s.classList.toggle('fsel', !!key);
    if (key) s.style.setProperty('--face', faceUrl(key)); else s.style.removeProperty('--face');
  }
  let open = null;
  function close(back) {
    if (!open) return;
    const { box, select } = open; open = null;
    box.remove(); select.removeAttribute('aria-expanded');
    if (back && select.isConnected) select.focus();
  }
  function choose(row) {
    if (!row || row.getAttribute('aria-disabled') === 'true') return;
    const { select } = open, value = select.options[row.dataset.i];
    close(true);
    if (value.selected) return;
    value.selected = true;
    for (const kind of ['input', 'change']) select.dispatchEvent(new Event(kind, { bubbles: true }));
  }
  function at(row, scroll = true) {
    if (!row) return;
    open.box.querySelector('.at')?.classList.remove('at');
    row.classList.add('at'); open.box.setAttribute('aria-activedescendant', row.id);
    if (scroll) row.scrollIntoView({ block: 'nearest' });
  }
  function show(select) {
    close();
    const box = document.createElement('div'), all = [...select.options];
    box.id = 'botpick'; box.tabIndex = -1; box.setAttribute('role', 'listbox');
    box.setAttribute('aria-label', select.getAttribute('aria-label') || select.labels?.[0]?.innerText.trim().split('\n')[0] || '选择 Bot');
    let group = null;
    box.innerHTML = all.map((o, i) => {
      if (o.hidden) return '';
      const key = keyIn(o.value), title = o.parentElement.localName === 'optgroup' ? o.parentElement.label : '', head = title && title !== group ? `<h6>${esc(title)}</h6>` : '';
      group = title;
      const text = o.text.trim(), name = key && text.startsWith(BOT[key].n) ? BOT[key].n : text, rest = text.slice(name.length).replace(/^\s*·\s*/, '');
      const face = key ? av(key, 1).replace(/ data-studio-bot="[^"]*"/, '') : `<span class="av sm none">${ic(/^[＋+]/.test(text) ? 'plus' : 'users', 13)}</span>`;
      return `${head}<div role="option" id="botpick-${i}" data-i="${i}" aria-selected="${o.selected}" ${o.disabled || o.parentElement.disabled ? 'aria-disabled="true"' : ''}>${face}<span class="bpn"><b>${esc(name.replace(/^[＋+]\s*/, ''))}</b>${rest ? `<small>${esc(rest)}</small>` : ''}</span>${o.selected ? ic('check', 14, 2) : ''}</div>`;
    }).join('');
    // Inside a dialog, or the page behind it would be asked to take the focus.
    (select.closest('dialog,[role=dialog]') ? select.closest('dialog') || document.body : document.body).append(box);
    const r = select.getBoundingClientRect(), below = innerHeight - r.bottom - 12, above = r.top - 12, up = below < Math.min(box.scrollHeight, 240) && above > below;
    box.style.minWidth = Math.max(r.width, 200) + 'px'; box.style.maxWidth = Math.min(360, innerWidth - 16) + 'px';
    box.style.maxHeight = Math.min(360, up ? above : below) + 'px';
    box.style.left = Math.max(8, Math.min(r.left, innerWidth - box.offsetWidth - 8)) + 'px';
    box.style.top = (up ? r.top - box.offsetHeight - 4 : r.bottom + 4) + 'px';
    open = { box, select, typed: '', when: 0 };
    select.setAttribute('aria-expanded', 'true');
    at(box.querySelector('[aria-selected=true]') || box.querySelector('[role=option]'));
    box.focus({ preventScroll: true });
    // Its own clicks are not clicks outside of the window it was opened from.
    for (const kind of ['pointerdown', 'mousedown', 'click', 'touchend']) box.addEventListener(kind, e => { e.stopPropagation(); if (kind === 'click') choose(e.target.closest('[role=option]')) });
    box.addEventListener('mousemove', e => at(e.target.closest('[role=option]'), false));
    box.addEventListener('focusout', () => setTimeout(() => { if (open?.box === box && !box.contains(document.activeElement)) close() }, 0));
    box.addEventListener('keydown', e => {
      e.stopPropagation();
      const rows = [...box.querySelectorAll('[role=option]:not([aria-disabled=true])')], i = rows.indexOf(box.querySelector('.at'));
      const to = { ArrowDown: Math.min(i + 1, rows.length - 1), ArrowUp: Math.max(i - 1, 0), Home: 0, End: rows.length - 1 }[e.key];
      if (to !== undefined) at(rows[to]);
      else if (e.key === 'Enter' || (e.key === ' ' && !open.typed)) choose(rows[i]);
      else if (e.key === 'Escape' || e.key === 'Tab') close(true);
      else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey) {
        open.typed = (Date.now() - open.when < 800 ? open.typed : '') + e.key.toLowerCase(); open.when = Date.now();
        at(rows.find(x => x.querySelector('b').textContent.toLowerCase().startsWith(open.typed)));
      } else return;
      e.preventDefault();
    });
  }
  const target = e => { const s = e.target.closest?.('select'); return s && !s.disabled && !s.multiple && ofBots(s) ? s : null };
  let touch = null;
  document.addEventListener('mousedown', e => {
    const s = e.button === 0 && target(e);
    if (!s) return;
    e.preventDefault();
    if (open?.select === s) close(true); else show(s);
  }, true);
  document.addEventListener('touchstart', e => { touch = target(e) && [e.touches[0].clientX, e.touches[0].clientY] }, { capture: true, passive: true });
  document.addEventListener('touchend', e => {
    const s = touch && target(e), p = e.changedTouches[0];
    if (!s || Math.hypot(p.clientX - touch[0], p.clientY - touch[1]) > 10) return;
    e.preventDefault(); show(s);
  }, { capture: true, passive: false });
  document.addEventListener('keydown', e => {
    const s = e.target.localName === 'select' && target(e);
    if (!s || !(e.key === 'Enter' || e.key === ' ' || (e.altKey && /^Arrow(Up|Down)$/.test(e.key)))) return;
    e.preventDefault(); e.stopPropagation(); show(s);
  }, true);
  document.addEventListener('pointerdown', e => { if (open && !open.box.contains(e.target) && target(e) !== open.select) close() }, true);
  document.addEventListener('scroll', e => { if (open && !open.box.contains(e.target)) close() }, true);
  addEventListener('resize', () => close());

  /* ---- everything on the page, and what is added later, before it is painted ---- */
  function each(root, css, f) { if (root.matches?.(css)) f(root); root.querySelectorAll?.(css).forEach(f) }
  function look(root) {
    each(root, '[data-work]', el => {
      if (el.querySelector(':scope>.wki')) return;
      const w = workOf(el.dataset.work, el.dataset.by);
      if (w) mark(el, w[0], w[1], w[2], 'bare' in el.dataset);
    });
    each(root, '[data-does]', el => {
      const d = !el.querySelector(':scope>.wki') && DOES.find(x => x[2].test(el.dataset.does));
      if (d) mark(el, d[0], 'gray', d[1]);
    });
    each(root, 'button.btn,a.btn', press);
    const read = el => { names(el); mentions(el) };
    if (root.closest(TALK)) read(root); else root.querySelectorAll(TALK).forEach(read);
    each(root, '[data-work]', mentions);
  }
  new MutationObserver(all => {
    const seen = new Set();
    let lists = false;
    for (const m of all) {
      if (open?.box.contains(m.target)) continue;
      const b = m.target.closest?.('button.btn,a.btn'); if (b) seen.add(b);
      if (m.target.closest?.('select')) lists = true;
      if (m.target.nodeType === 1 && m.target.closest(TALK) && [...m.addedNodes].some(n => n.nodeType === 3)) seen.add(m.target);
      for (const n of m.addedNodes) if (n.nodeType === 1 && n.id !== 'botpick') { seen.add(n); lists ||= n.localName === 'select' || !!n.querySelector('select') }
    }
    for (const n of seen) if (n.isConnected) look(n);
    if (lists) document.querySelectorAll('select').forEach(dress);
    if (open && !open.select.isConnected) close();
  }).observe(document.body, { childList: true, subtree: true });
  document.addEventListener('change', e => { if (e.target.localName === 'select') setTimeout(() => { if (e.target.isConnected) dress(e.target) }, 0) }, true);
  matchMedia('(prefers-color-scheme:dark)').addEventListener('change', () => { faces.clear(); document.querySelectorAll('select').forEach(dress) });
  new MutationObserver(() => { faces.clear(); document.querySelectorAll('select').forEach(dress) }).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'class'] });
  look(document.body);
  document.querySelectorAll('select').forEach(dress);
}
