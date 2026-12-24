/* The workshop of one book (0009 §4, LS-4-1…8): what is being made right now, how far each step is,
 * what waits for the owner, and a record in plain words. It follows the work by itself. */
document.head.append(Object.assign(document.createElement('style'), { textContent: `
.ws2{gap:14px;font-size:14px;line-height:1.55}.ws2 p{margin:0}.ws2 button{min-height:30px}
.ws2 .fghead{flex-wrap:nowrap;align-items:flex-start;padding:14px 16px}.wshm{flex:1;min-width:0;display:grid;gap:7px}.wshm .fgt{display:block;overflow-wrap:anywhere;line-height:1.35}
.wsbar{display:flex;align-items:center;gap:10px}.wsbar .bar{flex:1;height:8px;border-radius:4px}.wsbar .bar>i{border-radius:4px;transition:width .4s}.wsbar b{font-variant-numeric:tabular-nums}
.wsnow{display:flex;align-items:baseline;gap:8px;overflow-wrap:anywhere}.wsnow .dotpulse{flex:none;align-self:center}.wsnow time,.wsn time{color:var(--muted);font-variant-numeric:tabular-nums;white-space:nowrap}
.wsact{display:flex;gap:8px;flex-wrap:wrap}
.wschs{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(min(250px,100%),1fr));gap:8px}
.wschs button,.wschs .wsch{box-sizing:border-box;width:100%;height:100%;display:grid;grid-template-columns:minmax(0,1fr) auto;gap:6px 8px;padding:9px 12px;border:1px solid var(--line);border-radius:10px;background:var(--surface);color:inherit;font:inherit;text-align:left}
.wschs button:hover{border-color:var(--accent-line)}.wschs .on{border-color:var(--accent)}.wschs span:first-child{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.wschs small{color:var(--muted);font-size:12.5px;white-space:nowrap}
.wsseg{grid-column:1/-1;display:flex;gap:3px}.wsseg i{flex:1;height:5px;border-radius:3px;background:var(--line)}.wsseg i.d{background:var(--accent)}.wsseg i.r{background:var(--accent);animation:pulse 1.2s ease-in-out infinite}
.ws2 .lane{padding-bottom:10px;align-items:start}.ws2 .lane::before{top:34px;bottom:-6px}.ws2 .lnum{margin-top:6px}.ws2 .lane.idle .lnum::after,.ws2 .lane.queued .lnum::after{content:'';width:8px;height:8px;border-radius:50%;border:2px solid var(--muted);opacity:.6}
.ws2 .lane.failed .lnum{background:var(--rose-soft);color:var(--rose)}.ws2 .lane.waiting .lnum{background:var(--amber-soft);color:var(--amber)}.ws2 .lane.running .lnum{background:var(--accent-soft)}.ws2 .lane.running .lmain{border-color:var(--accent-line)}
.ws2 .lmain .row{justify-content:flex-start}.ws2 .lmain{padding:9px 10px 9px 14px;display:grid;gap:4px}.ws2 .lmain .row b{font-size:14.5px}.wsn{display:flex;gap:8px;flex-wrap:wrap;overflow-wrap:anywhere}
.wsask{display:grid;gap:8px;margin-top:4px;padding-top:9px;border-top:1px solid var(--line2)}.wsask details{border:1px solid var(--line);border-radius:10px;padding:7px 12px}.wsask summary{cursor:pointer;overflow-wrap:anywhere}.wsask ol{margin:6px 0;padding-left:20px}
.wsis{display:grid;gap:9px;margin:8px 0;padding:0;list-style:none}.wsis li{display:grid;gap:2px;padding-left:10px;border-left:3px solid var(--rose);overflow-wrap:anywhere}.wsis q{color:var(--muted)}
.ws2 .fglog{gap:0}.ws2 .fglog li{display:block;border-top:1px solid var(--line2)}.ws2 .fglog li:first-child{border-top:0}
.wslg{display:grid;grid-template-columns:auto auto minmax(0,1fr) auto;gap:4px 10px;align-items:center;padding:7px 0;cursor:pointer;list-style:none}.wslg::-webkit-details-marker{display:none}.wslg>span:nth-child(3){overflow-wrap:anywhere}.wslg.bad>span:nth-child(3){color:var(--rose)}.wslg time{color:var(--muted);font-size:12.5px;font-variant-numeric:tabular-nums}
.wslg>i{width:7px;height:7px;border-right:1.5px solid var(--muted);border-bottom:1.5px solid var(--muted);transform:rotate(-45deg);margin-right:4px}details[open]>.wslg>i{transform:rotate(45deg)}
.wslx{display:flex;gap:6px;flex-wrap:wrap;padding:0 0 9px}
@container (max-width:620px){.ws2 .fghead{flex-wrap:wrap}.ws2 .fghead .cover{display:none}.wshm{flex-basis:100%}.ws2 .agsel{margin-left:0;flex-basis:100%}.ws2 .agsel select{max-width:none;width:100%;height:34px}.wslg{grid-template-columns:auto minmax(0,1fr) auto}.wslg>span:nth-child(3){grid-column:1/-1;grid-row:2}.ws2 .lane{grid-template-columns:24px minmax(0,1fr);gap:8px}.ws2 .lnum{width:24px;height:24px}.ws2 .lane::before{left:11px}}
@media (prefers-reduced-motion:reduce){.wsseg i.r{animation:none}.wsbar .bar>i{transition:none}}` }));
const SHOP_LANES = [...ROLES.map(([role, name, about]) => [role, name, about]), ['questions', '出题', '每章写完出一道自测题']];
const SHOP_VERB = { 'learning.plan': '找资料', 'learning.extract': '整理资料', 'learning.outline': '拟大纲', 'learning.write': '写',
  'learning.visual': '画图解', 'learning.voice': '写讲解稿', 'learning.check': '核对', 'learning.questions': '出题', 'learning.rewrite': '修改' };
const SHOP_STATE = { done: ['完成', 'run'], running: ['进行中', 'queue'], approve: ['等你批准', 'f-open'], queued: ['排队', ''],
  waiting: ['等设备上线', 'f-open'], failed: ['没做成', 'bad2'], idle: ['还没开始', ''] };
const shopPath = id => '/v1/learning/books/' + encodeURIComponent(id) + '/workshop';
const shopOpen = new Set();
const shopOf = book => DUTY.shop?.book_id === book?.id ? DUTY.shop : null;
const shopTime = at => { const d = new Date(at), two = n => String(n).padStart(2, '0'); return `${d.getMonth() + 1}-${two(d.getDate())} ${two(d.getHours())}:${two(d.getMinutes())}` };
const shopSpan = since => { const s = Math.max(0, Math.round((Date.now() - new Date(since)) / 1000)), m = Math.floor(s / 60);
  return m >= 60 ? `${Math.floor(m / 60)} 小时 ${m % 60} 分` : m ? `${m} 分 ${s % 60} 秒` : s + ' 秒' };
const shopSince = at => at ? `<time data-since="${esc(at)}">已用 ${shopSpan(at)}</time>` : '';

async function loadShop(id) {
  if (!id) return;
  // A newer read always wins, so one that started before a change cannot bring the old state back.
  const owner = LIVE.uid, turn = DUTY.shopTurn = (DUTY.shopTurn || 0) + 1; DUTY.shopBusy = id;
  try {
    const shop = await API.get(shopPath(id));
    if (shop?.book_id !== id) throw Error();
    await learningOwner(owner);
    if (owner === LIVE.uid && S.bk.job === id && turn === DUTY.shopTurn) { DUTY.shop = shop; DUTY.shopFailed = null }
  } catch { if (turn === DUTY.shopTurn) DUTY.shopFailed = id }
  finally { if (turn === DUTY.shopTurn) { DUTY.shopBusy = null; DUTY.shopAt = Date.now() } }
}

function shopLine(b, shop) {
  const running = shop.steps.filter(s => s.state === 'running' && s.now.length);
  if (running.length) return running.map(s => `<p class="wsnow"><span class="dotpulse"></span><span>${s.now.length > 2 ? `正在${SHOP_VERB[DUTY_ROLES[s.role]]} ${s.now.length} 处` : `正在${SHOP_VERB[DUTY_ROLES[s.role]]}${esc(s.now.join('；'))}`}</span>${shopSince(s.since)}</p>`).join('');
  const has = state => shop.steps.some(s => s.state === state);
  const text = has('waiting') ? '在等设备上线，上线后自动接着做' : shop.working ? '在排队，轮到就开始'
    : shop.steps.find(s => s.role === 'outline')?.state === 'approve' ? '大纲拟好了，等你批准后开始写'
    : has('failed') && shop.can_continue ? '有一步没做成，点「继续」再试一次' : shop.percent === 100 ? '全部做完了'
    : shop.can_continue ? (shop.percent > 10 ? '停在这里，点「继续」接着做' : '可以开始写了，点「继续」') : '下面有步骤还没安排 Bot，安排后就能接着做';
  return `<p class="wsnow muted">${text}</p>`;
}
function shopHead(b, shop) {
  const read = !shop || shop.chapters.some(c => c.sections.length);
  return `<div class="fghead">${coverSvg(b, 70)}<div class="wshm"><b class="fgt">${esc(b.title)}</b>
    ${shop ? `<div class="wsbar"><div class="bar" role="progressbar" aria-label="总进度" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${shop.percent}"><i style="width:${shop.percent}%"></i></div><b>${shop.percent}%</b></div>${shopLine(b, shop)}
    ` : ''}<div class="wsact">${!shop ? '' : shop.working ? `<button class="btn sm2" data-act="wsPause">${ic('pause2', 13)}暂停</button>` : shop.can_continue ? `<button class="btn primary sm2" data-act="wsGo">${ic('play', 13)}继续</button>` : ''}
      ${read ? `<button class="btn ${shop && (shop.working || !shop.can_continue) ? 'primary ' : ''}sm2" data-act="bkOpen" data-id="${esc(b.id)}" data-read>${ic('book', 13)}去读</button>` : ''}<button class="iconbtn sm" data-act="shMore" data-book="${esc(b.id)}" aria-haspopup="menu" aria-expanded="false" aria-label="更多操作" title="更多操作">⋯</button></div></div></div>`;
}
function shopChapters(shop) {
  const writing = new Set(shop.log.filter(t => t.status === 'running' && t.duty === 'learning.write').map(t => t.chapter_idx));
  return `<ol class="wschs" aria-label="各章进度">${shop.chapters.map(c => {
    const on = writing.has(c.idx), made = c.sections.length, name = `${c.idx + 1}. ${c.title}`;
    const inside = `<span title="${esc(name)}">${esc(name)}</span><small>${c.status === 'outline' ? (c.parts.length ? '等你批准' : '拟大纲') : c.status === 'final' ? '已定稿' : `${made}/${c.planned} 节`}</small>
      <span class="wsseg" aria-hidden="true">${Array.from({ length: c.planned }, (_, i) => `<i class="${i < made ? 'd' : on && i === made ? 'r' : ''}"></i>`).join('')}</span>`;
    return `<li>${made ? `<button class="${on ? 'on' : ''}" data-act="wsRead" data-id="${esc(c.sections[0].id)}" data-i="${c.idx}" title="去读这一章">${inside}</button>` : `<div class="wsch${on ? ' on' : ''}">${inside}</div>`}</li>`;
  }).join('')}</ol>`;
}
function shopOutlines(shop) {
  const ready = shop.chapters.filter(c => c.status === 'outline' && c.parts.length);
  if (!ready.length) return '';
  const writer = DUTY.assigned['learning.write'];
  return `<div class="wsask">${ready.map(c => `<details data-k="o${esc(c.id)}" ${shopOpen.has('o' + c.id) || ready.length === 1 ? 'open' : ''}><summary>${c.idx + 1}. ${esc(c.title)} · ${c.parts.length} 节</summary>
    <ol>${c.parts.map(p => `<li>${esc(p.heading)} <span class="muted">${esc((p.labels || []).join('、'))}</span></li>`).join('')}</ol>
    ${c.missing.length ? `<p class="small muted">还缺资料：${esc(c.missing.join('、'))}</p>` : ''}
    <div class="wsact"><button class="btn ${ready.length === 1 ? 'primary ' : ''}sm2" data-act="dutyApprove" data-id="${esc(c.id)}" data-version="${c.version}">${writer ? '批准，开始写' : '批准大纲'}</button><button class="btn sm2" data-act="wsNote" data-id="${esc(c.id)}">提修改意见</button></div></details>`).join('')}
    ${ready.length > 1 ? `<div class="wsact"><button class="btn primary sm2" data-act="wsApproveAll">${writer ? `批准全部 ${ready.length} 章，开始写` : `批准全部 ${ready.length} 章`}</button></div>` : ''}</div>`;
}
function shopChecks(shop) {
  const open = shop.checks.filter(c => !c.decision);
  if (!open.length) return '';
  const total = open.reduce((n, c) => n + c.issues.length, 0);
  return `<div class="wsask"><p>有 ${total} 处等你看：</p>${open.map(c => `<details data-k="c${esc(c.task_id)}" ${shopOpen.has('c' + c.task_id) || open.length === 1 ? 'open' : ''}><summary>第 ${c.chapter_idx + 1} 章第 ${c.section_idx + 1} 节「${esc(c.title)}」· ${c.issues.length} 处</summary>
    <ul class="wsis">${c.issues.map(i => `<li><q>${esc(i.quote)}</q><span>${esc(i.why)}</span>${i.suggestion ? `<span>建议：${esc(i.suggestion)}</span>` : ''}</li>`).join('')}</ul>
    <div class="wsact"><button class="btn primary sm2" data-act="wsFix" data-id="${esc(c.task_id)}">按建议改</button><button class="btn sm2" data-act="wsLeave" data-id="${esc(c.task_id)}">忽略</button><button class="btn sm2" data-act="wsRead" data-id="${esc(c.section_id)}" data-i="${c.chapter_idx}">看原文</button></div></details>`).join('')}</div>`;
}
function shopLane(shop, [role, name, about]) {
  const s = shop.steps.find(x => x.role === role), duty = DUTY_ROLES[role], who = DUTY.assigned[duty] || '';
  const voice = role === 'voice' && s.state === 'idle';
  const none = !who && s.state === 'idle' && !voice;
  const [label, tone] = none ? ['还没安排', 'f-open'] : voice ? ['按需', ''] : s.state === 'idle' && s.done ? ['做了一部分', ''] : SHOP_STATE[s.state];
  const count = { collect: s.total ? `${s.done} 份资料` : '还没有资料', outline: `${s.done}/${s.total} 章已批准`, write: `${s.done}/${s.total} 节写好`, visual: `${s.done}/${s.total} 张图解画好`,
    voice: s.done ? `${s.done} 节有讲解，其余在阅读时点「讲解」生成` : '在阅读时点「讲解」就会生成', check: `${s.done}/${s.total} 节核对过`, questions: `${s.done}/${s.total} 章出了题` }[role];
  const plain = role === 'write' ? shop.chapters.filter(c => c.status !== 'final').flatMap(c => c.sections.filter(x => !x.rich)) : [];
  const again = new Set(shop.log.filter(t => t.duty === 'learning.write' && ['queued', 'running', 'waiting'].includes(t.status)).map(t => t.section_id));
  const flat = plain.filter(x => !again.has(x.id));
  return `<li class="lane ${s.state}"><span class="lnum" aria-hidden="true">${{ done: ic('check', 14), running: '<span class="dotpulse"></span>', approve: '!', failed: '!', waiting: ic('clock', 14) }[s.state] || ''}</span>
    <div class="lmain"><div class="row"><b data-work="${duty}" title="${esc(about)}">${name}</b><span class="pill2 ${tone}">${label}</span><span class="small muted">${count}</span>
      <label class="agsel"><span class="sr-only">${name}由谁做</span><select data-act="fgAgent" data-r="${role}">${dutyOptions(who)}</select></label></div>
      ${s.now.map(line => `<p class="wsn small">${esc(line)}</p>`).slice(0, 3).join('')}
      ${s.state === 'running' && s.total > 1 ? `<div class="bar sm"><i style="width:${Math.round(100 * s.done / s.total)}%"></i></div>` : ''}
      ${role === 'outline' ? shopOutlines(shop) : ''}
      ${role === 'write' && flat.length && who ? `<div class="wsask"><p class="small">有 ${flat.length} 节是旧写法：没有一步一步推着讲，也没有配图。</p><div class="wsact"><button class="btn sm2" data-act="wsRich">重写成分步讲解</button></div></div>` : ''}
      ${role === 'visual' && shop.visuals.length ? `<div class="wsask">${shop.visuals.map(v => `<div class="wsact" style="align-items:center"><span style="flex:1;min-width:150px;overflow-wrap:anywhere">「${esc(v.title)}」画好了</span><button class="btn primary sm2" data-act="wsSeen" data-id="${esc(v.id)}">看图并决定</button></div>`).join('')}</div>` : ''}
      ${role === 'check' && who && who === DUTY.assigned['learning.write'] && s.state !== 'done' ? '<p class="wsn small muted">和写作是同一个 Bot。换一个来审，更容易发现它自己看不出的错。</p>' : ''}
      ${role === 'check' ? shopChecks(shop) : ''}</div></li>`;
}
function shopEntry(t) {
  const verb = SHOP_VERB[t.duty] || '处理';
  const text = t.status === 'done' ? (t.section_id && t.chapter_idx !== null && t.duty !== 'learning.write' ? `第 ${t.chapter_idx + 1} 章：` : '') + t.text
    : `${{ running: '正在', queued: '排队：', waiting: '等设备上线：', failed: '没做成：', cancelled: '停下了：' }[t.status] || ''}${verb}${t.text ? ' ' + t.text : ''}`;
  const member = t.status === 'done' && dutyMember(t.bot_id), judge = t.status === 'done' && !t.decision && t.duty !== 'learning.check';
  const said = { adopt: '已采纳', modify: '已提修改意见', reject: t.duty === 'learning.check' ? '已忽略' : '已驳回' }[t.decision];
  const more = `${t.section_id ? `<button class="btn sm2" data-act="wsRead" data-id="${esc(t.section_id)}" data-i="${t.chapter_idx}">去看这一节</button>` : ''}
    ${member ? `<button class="btn sm2" data-act="dutyReference" data-id="${esc(t.id)}" title="只填进输入框，由你发送">引用到私聊</button>` : ''}
    ${judge ? [['adopt', '采纳'], ['modify', '提修改意见'], ['reject', '驳回']].map(([d, n]) => `<button class="btn sm2" data-act="dutyFeedback" data-id="${esc(t.id)}" data-decision="${d}">${n}</button>`).join('') : ''}
    ${said ? `<span class="small muted" style="align-self:center">${said}</span>` : ''}`.trim();
  const row = `<time>${shopTime(t.changed_at || t.created_at)}</time><span class="agc kb-bot sm" title="${esc(dutyLabel(t.bot_id))}">${dutyFace(t.bot_id)}${esc(dutyBot(t.bot_id)?.name || 'Bot 已不可用')}</span><span>${esc(text)}</span>`;
  return `<li>${more ? `<details data-k="t${esc(t.id)}" ${shopOpen.has('t' + t.id) ? 'open' : ''}><summary class="wslg">${row}<i aria-hidden="true"></i></summary><div class="wslx">${more}</div></details>` : `<div class="wslg${t.status === 'failed' ? ' bad' : ''}" style="cursor:default">${row}</div>`}</li>`;
}
function dutyForge() {
  if (!DUTY.assigned || DUTY.failed) return DUTY.failed ? uiState('error', '加载分工失败，请重新打开') : uiState('loading', '正在加载分工', { lines: 5 });
  const b = DUTY.books.find(book => book.id === S.bk.job), shop = shopOf(b);
  if (b && !shop && DUTY.shopFailed !== b.id && DUTY.shopBusy !== b.id) void loadShop(b.id).then(paintForge);
  const tabs = DUTY.books.length > 1 ? `<div class="fgtabs">${DUTY.books.map(book => `<button aria-pressed="${book.id === b?.id}" data-act="fgJob" data-id="${esc(book.id)}">${esc(book.title)} <span class="small muted">${DUTY_STATE[book.status] || ''}</span></button>`).join('')}</div>` : '';
  if (!b) return `<div class="forge ws2">${uiState('empty', '还没有在生成的内容', { icon: 'wand', hint: '给一个主题，Bot 会找资料、拟大纲，你批准后逐节写好。', action: '<button class="btn primary sm2" data-act="lNew">新建学习内容</button>' })}</div>`;
  if (!shop) return `<div class="forge ws2">${tabs}${shopHead(b)}${DUTY.shopFailed === b.id ? uiState('error', '进度没有读到', { action: '<button class="btn sm2" data-act="wsRetry">重试</button>' }) : uiState('loading', '正在读取进度', { lines: 5 })}</div>`;
  const first = shop.log.slice(0, 12), rest = shop.log.slice(12);
  return `<div class="forge ws2">${tabs}${shopHead(b, shop)}${shopChapters(shop)}
    <p class="small muted" style="margin:0">每一节、每一次审校都是全新的会话，只带这一步要用的大纲、资料和前面各节的小结。同一个 Bot 做几个角色也不会串。</p>
    <ol class="lanes">${SHOP_LANES.map(lane => shopLane(shop, lane)).join('')}</ol>
    <div class="rcard"><b>${ic('history', 14)} 协作记录</b><ul class="fglog">${first.map(shopEntry).join('') || '<li class="small muted">还没有记录</li>'}</ul>
    ${rest.length ? `<details data-k="more" ${shopOpen.has('more') ? 'open' : ''}><summary class="small" style="cursor:pointer;padding:8px 0">更早的 ${rest.length} 条</summary><ul class="fglog">${rest.map(shopEntry).join('')}</ul></details>` : ''}</div></div>`;
}
// The page keeps its place: only the workshop is drawn again, and what is open or focused stays so.
function paintForge() {
  for (const old of document.querySelectorAll('.forge')) {
    const at = old.contains(document.activeElement) ? document.activeElement : null;
    if (at?.matches('select')) continue;
    const box = document.createElement('template'); box.innerHTML = dutyForge().trim();
    const next = box.content.firstElementChild;
    if (!next || next.outerHTML === old.outerHTML) continue;
    const key = at && ['act', 'id', 'decision', 'k'].map(k => (at.dataset[k] ?? at.parentElement?.dataset[k] ?? '')).join();
    old.replaceChildren(...next.childNodes);
    if (key) [...old.querySelectorAll('button,summary')].find(x => ['act', 'id', 'decision', 'k'].map(k => (x.dataset[k] ?? x.parentElement?.dataset[k] ?? '')).join() === key)?.focus({ preventScroll: true });
  }
}
document.addEventListener('toggle', e => {
  const key = e.target.closest?.('.forge') && e.target.dataset?.k;
  if (key) e.target.open ? shopOpen.add(key) : shopOpen.delete(key);
}, true);
setInterval(() => {
  if (!LIVE.on || document.visibilityState !== 'visible' || !document.querySelector('.forge')) return;
  for (const t of document.querySelectorAll('.forge [data-since]')) t.textContent = '已用 ' + shopSpan(t.dataset.since);
  const id = S.bk.job, wait = DUTY.shop?.working ? 4000 : 20000;
  if (!DUTY.busy && !DUTY.shopBusy && id && DUTY.shop && Date.now() - DUTY.shopAt >= wait) void loadShop(id).then(paintForge);
}, 1000);

const shopSteps = {
  async wsGo(b) { const { tasks } = await API.post(shopPath(b.id) + '/continue', {}); toast(tasks ? `接着做，安排了 ${tasks} 项` : '没有能接着做的，先给还没安排的步骤选 Bot') },
  async wsPause(b) { await API.post(shopPath(b.id) + '/pause', {}); toast('已暂停，写好的都保留') },
  async wsFix(b, id) { await API.post(shopPath(b.id) + '/checks/' + id, { accept: true }); toast('已交给写作 Bot，改好后在阅读里逐条确认') },
  async wsLeave(b, id) { await API.post(shopPath(b.id) + '/checks/' + id, { accept: false }) },
  async wsApproveAll(b) {
    const writer = DUTY.assigned['learning.write'] || null;
    for (const c of shopOf(b).chapters.filter(c => c.status === 'outline' && c.parts.length))
      await API.post('/v1/learning/chapters/' + c.id + '/outline/approve', { version: c.version, writer });
    toast(writer ? '已批准，开始写' : '已批准，给写作选好 Bot 后点「继续」');
  },
  async wsRetry() { DUTY.shopFailed = null },
};
document.addEventListener('click', e => {
  const at = LIVE.on && e.target.closest('.forge [data-act^="ws"]');
  if (!at) return;
  e.stopImmediatePropagation();
  const { act, id, i } = at.dataset, b = DUTY.books.find(x => x.id === S.bk.job), shop = shopOf(b);
  if (!b) return;
  if (act === 'wsRead') return void LIVE.readSection({ book_id: b.id, space_id: b.space_id, chapter: +i }, id);
  if (act === 'wsSeen') {
    if (COURSES[b.space_id]?._real) S.lc = b.space_id;
    openPanel('visuals'); render();
    return void loadLearningVisuals(b.space_id, true).then(() => { const list = visualLists.get(b.space_id); if (list) { list.preview = id; repaintVisuals(list) } }, () => {});
  }
  if (act === 'wsNote') return void vModal('大纲怎么改？', '<textarea class="field kta" name="note" rows="4" maxlength="500" required aria-label="修改意见" placeholder="比如：先讲为什么需要，再讲怎么做"></textarea>', '交给 Bot 改', async form => {
    try { await API.post('/v1/duties/tasks', { duty: 'learning.outline', target_id: id, instruction: form.note.value.trim() }) }
    catch (x) { throw Error(x.status === 404 ? '还没有给「大纲」安排 Bot' : '没有交出去，请重试') }
    void loadShop(b.id).then(paintForge);
  }, 'shop-note');
  if (act === 'wsRich') {
    const flat = shop.chapters.filter(c => c.status !== 'final').flatMap(c => c.sections.filter(s => !s.rich)).map(s => s.id).slice(0, 20);
    return void vModal(`把 ${flat.length} 节重写成分步讲解？`, '<p style="margin:0">写作 Bot 会重新写这些节：从一个具体问题讲起，一步推出下一步，需要的地方配图。现在的文字会留在每一节的历史版本里。</p>', '重写', async () => {
      try { await API.post(shopPath(b.id) + '/rewrite', { section_ids: flat }) } catch { throw Error('没有开始，请刷新后重试') }
      toast('已交给写作 Bot'); void loadShop(b.id).then(paintForge);
    }, 'shop-rich');
  }
  if (shopSteps[act]) dutyAction(() => shopSteps[act](b, id));
}, true);
