  /* ---- hand it to a Bot (0023 §5) ----
   * A view writes a button with data-hand="kind:id", an empty element with data-asks-of="kind:id" for what Bots
   * suggest about that object, or a text with data-md. The request is a real message with @ in the project's group
   * chat; a suggestion changes nothing until it is accepted here. Built into research-refs.js. */
  function mountHand() {
/*@DIFF@*/
  const HCSS = `
.handw{width:min(480px,calc(100vw - 32px))}.handb{display:flex;flex-direction:column;gap:12px}.handb p{margin:0}
.handt{display:flex;gap:8px;align-items:baseline;font-size:13px;line-height:1.5}.handt b{flex:none;font-weight:600}.handt span{min-width:0;overflow:hidden;text-overflow:ellipsis;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;color:var(--muted)}
.handto,.handq{display:flex;flex-wrap:wrap;gap:6px}.handto button{display:inline-flex;align-items:center;gap:6px;min-height:34px;padding:3px 12px 3px 5px;border:1px solid var(--line);border-radius:18px;background:none;font-size:13px}.handto button .av{width:24px;height:24px;font-size:11px}
.handto button[aria-checked=true]{border-color:var(--accent);background:var(--accent-soft);color:var(--accent-ink)}.handq button{min-height:30px;padding:3px 10px;border-radius:8px;background:var(--gray-soft);font-size:12.5px;text-align:left}.handq button:hover{background:var(--accent-soft)}
.handb textarea{width:100%;min-height:92px;resize:vertical}.handb .bad{color:var(--rose);font-size:13px}.handok{display:flex;align-items:flex-start;gap:8px;line-height:1.6}.handok svg{flex:none;margin-top:4px;color:var(--ok)}
.askrow{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;padding:8px 10px 8px 12px;border:1px solid color-mix(in srgb,var(--warn) 45%,var(--line));border-radius:10px;font-size:13px}.askrow+.askrow{margin-top:6px}.askrow>span{flex:1;min-width:160px}.askrow small{color:var(--muted);font-size:12px}[data-asks-of]:empty{display:none}
.askw{width:min(720px,calc(100vw - 32px));max-height:min(760px,calc(100dvh - 90px))}.askf h5{margin:0 0 6px;font-size:12.5px;color:var(--muted);font-weight:500;display:flex;align-items:center;gap:8px}.askf h5 button{margin-left:auto}
.askd{display:flex;flex-direction:column;border:1px solid var(--line);border-radius:10px;overflow:hidden;font-size:13px;line-height:1.65;overflow-wrap:anywhere}.askd>*{margin:0;padding:1px 12px;white-space:pre-wrap;text-decoration:none}.askd del{background:color-mix(in srgb,var(--rose) 11%,transparent);color:var(--muted);text-decoration:line-through}.askd ins{background:color-mix(in srgb,var(--ok) 13%,transparent)}.askd i{padding:4px 12px;font-style:normal;font-size:12px;color:var(--muted);background:var(--gray-soft)}
.refwf .sp{flex:1}
@media (max-width:760px){.handto button,.handq button{min-height:40px}}`;
  const look1 = new CSSStyleSheet(); look1.replaceSync(HCSS); document.adoptedStyleSheets.push(look1);
  const NAME = { doc: '文档', finding: '发现', claim: '论文核验', idea: '想法', variant: '变体', board: '看板', job: '实验记录' };
  const ASK = {
    'doc': ['重写得更清楚，合并重复的内容', '对照最新的实验和代码更新', '逐条核对出处，补上引用'],
    'doc:new': ['说明数据集、划分和评测口径', '梳理这个方向的主要方法和分歧', '说明代码库的结构和关键入口'],
    'manual:new': ['写清怎么训练、评测和提交到队列', '写清实验命名和记录的约定', '写清止损和复现的步骤'],
    'finding': ['写清现象、证据和下一步怎么验证', '用已有实验核对，更新状态', '补上依据的实验和出处'],
    'finding:new': ['从最近的实验里整理出值得记的现象', '把目前卡住的问题写成一条'],
    'claim': ['读原文核对，写明我们的结果和依据', '说明口径差异会不会影响结论'],
    'claim:new': ['挑出和我们最相关的论文结论来核对'],
    'idea': ['改短：只留一两句来由，其余换成对发现、文档的引用；还没有记下来的长内容先写成文档', '根据已有结果写结论和下一步', '补上来源：哪条发现、文档或论文'],
    'variant': ['补全记录：一句话写改动，代码和来源用引用，写上关键结果', '读日志，写出结果和分析', '提议下一个该试的变体'],
    'board': ['加上最新的变体和指标', '加上训练曲线', '和基线比较，标出提升和下降'],
    'board:new': ['对比所有变体的主要指标', '画正在跑的实验的训练曲线', '和基线比较，标出提升和下降'],
    'job': ['写清属于哪个想法和变体、一句话写为什么做，来自哪条发现或文档、用了哪些代码都用引用；日志写到哪个文件、共几轮也写上，好显示进度'],
  };
  const LAB = ['board', 'variant', 'job'];

  // The chat this project talks in, and who is in it.
  function room() {
    const scope = h.scope(), convs = h.WS.research?.convs || [];
    const own = LIVE.spaces?.research?.hub_id === scope ? 'g' : convs.find(c => LIVE.rooms?.[c.id]?.scope_id === scope)?.id;
    const ids = own === 'g' ? LIVE.spaces.research.bot_ids : own ? LIVE.rooms[own].bot_ids || [] : [];
    return { cid: own, bots: (LIVE.bots || []).filter(b => ids.includes(b.id) && b.status === 'active' && LIVE.keyOf[b.id]) };
  }
  // What a button stands for: how to name it in the message and on screen.
  function subject(key) {
    const [kind, id] = key.split(':'), state = h.research(), made = id === 'new';
    if (made) return { kind, key, title: kind === 'board' ? '新看板' : `新的${kind === 'manual' ? '实验手册' : kind === 'doc' ? '领域文档' : NAME[kind]}`, say: { board: '请在实验看板里做一个新看板', doc: '请写一份领域文档，放进研究库', manual: '请写一份实验手册，放进研究库', finding: '请在研究库登记发现', claim: '请在研究库核对论文结论' }[kind] };
    if (kind === 'idea') { const i = state?.ideas.get(id); return i && { kind, key, ref: i.slug, title: i.title } }
    if (kind === 'variant') { const v = state?.variants.get(id), i = state?.ideas.get(v?.idea_id); return i && { kind, key, ref: `${i.slug}/${v.slug}`, title: v.title } }
    if (kind === 'board') return { kind, key, ref: 'board:' + id, title: document.querySelector('[data-board-select] option:checked')?.textContent || '当前看板' };
    if (kind === 'job') { const j = h.job(id); return j && { kind, key, bot: j.bot_id, title: j.label, say: `后台在跑的「${j.label}」（${j.id}）还没有实验记录，请补登记` } }
    const row = h.library()?.rows.get(key);
    return row && { kind, key, ref: row.code, title: row.title.replace(/\.md$/i, '') };
  }
  const saved = () => { try { return JSON.parse(localStorage.getItem('mantle.hand') || '{}') } catch { return {} } };
  let win = null;
  function shut() { const from = win?.from; win?.el.remove(); win = null; if (from?.isConnected) from.focus({ preventScroll: true }) }
  async function frame(cls, title, from) {
    movable ??= (await import('/studio/desk-windows.js?v=__WINDOWS_TAG__')).movable;
    const el = document.createElement('section');
    el.className = 'refw ' + cls; el.tabIndex = -1; el.setAttribute('role', 'dialog'); el.setAttribute('aria-label', title); el.dataset.refScope = h.scope();
    el.innerHTML = `<div class="refwh" tabindex="0" title="按住拖动">${ic('chat', 16)}<b>${esc(title)}</b><button type="button" class="iconbtn sm" data-hw="close" aria-label="关闭">${ic('x', 15)}</button></div><div class="refwb handb"></div><div class="refwf"></div>`;
    (from?.closest?.('dialog[open]') || document.body).append(el);
    const put = movable(el, '.refwh', () => {});
    el.addEventListener('keydown', e => { if (e.key === 'Escape') { e.stopPropagation(); shut() } });
    // What is drawn later can make it taller; its buttons stay on the screen.
    new ResizeObserver(() => { const r = el.getBoundingClientRect(); if (r.height && r.bottom > innerHeight - 8) put(r.left, Math.max(8, innerHeight - 8 - r.height)) }).observe(el);
    return { el, from, body: el.querySelector('.refwb'), foot: el.querySelector('.refwf'), place() {
      const r = from?.getBoundingClientRect?.() || { left: innerWidth / 3, bottom: 90, top: 90 }, high = el.offsetHeight;
      put(r.left, r.bottom + 8 + high < innerHeight ? r.bottom + 8 : Math.max(60, r.top - high - 8));
    } };
  }
  async function hand(key, from, text = '') {
    const what = subject(key);
    if (!what) return toast('这个条目已经不在了，请刷新');
    const { cid, bots } = room();
    shut();
    const w = win = await frame('handw', '叫 Bot 做', from), last = saved()[what.kind];
    const lab = bots.find(b => b.slug === 'lab-runner'), partner = bots.find(b => /research|partner/.test(b.slug || ''));
    w.what = what; w.cid = cid;
    w.to = (bots.find(b => b.id === what.bot) || bots.find(b => b.id === last) || (LAB.includes(what.kind) ? lab : partner) || bots[0])?.id;
    if (!bots.length) w.body.innerHTML = uiState('empty', cid ? '这个项目的对话里还没有 Bot' : '这个项目还没有自己的对话', { icon: 'chat', hint: cid ? '先把 Bot 加进科研工作面。' : '先为它建一个群聊，再把 Bot 加进来。' });
    else {
      const tips = ASK[what.key.endsWith(':new') ? what.key : what.kind] || ASK[what.kind] || [];
      w.body.innerHTML = `<div class="handt">${what.ref ? `<b>${esc(what.ref.startsWith('board:') ? '看板' : what.ref)}</b>` : ''}<span>${esc(what.title)}</span></div>
        <div class="handto" role="radiogroup" aria-label="交给哪个 Bot">${bots.map(b => `<button type="button" role="radio" data-hw-to="${b.id}" aria-checked="${b.id === w.to}">${h.av(LIVE.keyOf[b.id], 1).replace(/ data-studio-bot="[^"]*"/, '')}@${esc(b.name)}</button>`).join('')}</div>
        <label class="sr-only" for="handQ">要它做什么</label><textarea id="handQ" class="field" maxlength="3000" placeholder="要它做什么？可以直接写，也可以点下面的">${esc(text)}</textarea>
        <div class="handq">${tips.map(t => `<button type="button" data-hw-tip>${esc(t)}</button>`).join('')}</div><p class="bad" role="alert" hidden></p>`;
      w.foot.innerHTML = `<span class="small muted sp">${what.kind === 'job' ? '发在项目群聊里。' : '改动会先给你看，采纳后才保存。'}</span><button type="button" class="btn sm2 primary" data-hw="send">交给它</button>`;
    }
    w.place(); (w.body.querySelector('textarea') || w.el).focus({ preventScroll: true });
  }
  async function give(w) {
    const area = w.body.querySelector('textarea'), bad = w.body.querySelector('.bad'), words = area.value.trim(), bot = LIVE.bots.find(b => b.id === w.to), button = w.foot.querySelector('[data-hw=send]');
    const fail = say => { bad.hidden = false; bad.textContent = say };
    if (!words) { area.focus(); return fail('先写一句要它做什么') }
    if (!bot || w.busy) return;
    w.busy = button.disabled = true; button.textContent = '正在发送…'; bad.hidden = true;
    const { what } = w, head = what.say || `请处理 [[${what.ref}]]「${what.title}」`;
    try {
      await h.send('research', w.cid, `@${bot.name} ${head}：\n${words}`, []);
      try { localStorage.setItem('mantle.hand', JSON.stringify({ ...saved(), [what.kind]: bot.id })) } catch { /* Private mode. */ }
      void LIVE.reload?.();
      if (win !== w) return;
      w.body.innerHTML = `<div class="handok" role="status">${ic('check', 17)}<p>已交给 <b>${esc(bot.name)}</b>。${what.kind === 'job' ? '登记好后，这一行会显示对应的实验。' : '改好后会出现在这一页，等你采纳。'}</p></div>`;
      w.foot.innerHTML = '<span class="sp"></span><button type="button" class="btn sm2" data-hw="chat">看对话</button><button type="button" class="btn sm2 primary" data-hw="close">好</button>';
      w.foot.querySelector('[data-hw=close]').focus();
    } catch (error) {
      w.busy = button.disabled = false; button.textContent = '交给它';
      fail(error.code === 'workspace_changed' ? '工作面成员刚刚变过，请再发一次' : '没有发出去，请重试');
    }
  }

  /* what Bots suggest, next to the thing itself */
  let asks = { scope: '', at: 0, rows: [], wait: null };
  const TITLES = { 'research.idea.create': '新想法', 'research.idea.update': '修改想法', 'research.variant.derive': '新变体', 'research.variant.update': '修改变体', 'research.finding.add': '新发现', 'research.finding.update': '修改发现', 'research.claim.update': '更新核验', 'research.board.design': '看板', 'research.doc.draft': '新版本' };
  const FIELD = { title: '标题', name: '名称', slug: '编号', origin: '最初想法', conclusion: '结论与下一步', tags: '标签', status: '状态', change_summary: '改动', result_summary: '结果', analysis: '分析', decision: '去留决定', body: '描述', note: '说明', kind: '类型', definition: '图表', evidence: '依据' };
  const WORD = { idea: '想法', active: '推进中', concluded: '已结论', abandoned: '已放弃', ready: '已就绪', done: '已完成', open: '待解决', verified: '已验证', resolved: '已解决', rejected: '已驳回', consistent: '一致', partial: '部分一致', inconsistent: '不一致', unverified: '未验证', phenomenon: '现象', result: '结果', problem: '问题', conclusion: '结论' };
  const VIEW = { table: '表格', line: '曲线', bar: '柱状图', bars: '柱状图', scatter: '散点图', heatmap: '热力图', tile: '指标卡', text: '文字' };
  const LONG = ['origin', 'conclusion', 'change_summary', 'result_summary', 'analysis', 'body', 'note'];
  const nameOf = c => LIVE.bots?.find(b => b.id === c.bot_id)?.name || 'Bot';
  async function fetchAsks(fresh) {
    const scope = h.scope();
    if (!scope || !LIVE.on) return;
    if (asks.scope !== scope) asks = { scope, at: 0, rows: [], wait: null };
    const mine = asks;
    if (!fresh && Date.now() - mine.at < 15000) return;
    mine.wait ??= API.get(`/v1/research/candidates?scope=${encodeURIComponent(scope)}&status=pending`).then(rows => { mine.rows = Array.isArray(rows) ? rows.filter(c => c.scope_id === scope && TITLES[c.tool]) : []; mine.at = Date.now() }, () => { mine.at = Date.now() }).finally(() => { mine.wait = null });
    await mine.wait;
    if (asks === mine) document.querySelectorAll('[data-asks-of]').forEach(paintAsks);
  }
  function paintAsks(el) {
    const wanted = el.dataset.asksOf.split(' '), rows = asks.scope === h.scope() ? asks.rows.filter(c => wanted.includes(c.target)) : [];
    const html = rows.map(c => `<div class="askrow"><span><b>${esc(nameOf(c))}</b> 提议${esc(TITLES[c.tool])} <small>${new Date(c.created_at).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })}</small></span><button type="button" class="btn sm2 primary" data-ask-see="${c.id}">看改动</button><button type="button" class="btn sm2" data-ask-no="${c.id}">不要</button></div>`).join('');
    if (el.asksHtml !== html) { el.asksHtml = html; el.innerHTML = html }
  }
  async function current(c, p) {
    const [kind, id] = c.target.split(':');
    if (id === 'new' || c.tool === 'research.variant.derive' || !['idea', 'variant', 'finding', 'claim', 'board'].includes(kind)) return null;
    if (kind === 'claim') return h.library()?.rows.get(c.target) ? { note: h.library().rows.get(c.target).text, status: h.library().rows.get(c.target).status, version: h.library().rows.get(c.target).version } : null;
    const row = await API.get(`/v1/research/${{ idea: 'ideas', variant: 'variants', finding: 'findings', board: 'boards' }[kind]}/${id}`);
    return { ...row, stale: row.version !== p.version };
  }
  const shown = (key, value) => key === 'decision' ? value ? [{ keep: '保留', drop: '放弃', retest: '补实验再定', combine: '与别的合并' }[value.do], value.why].filter(Boolean).join('：') : '' : key === 'tags' ? (value || []).join('、') : key === 'evidence' ? `${value.length} 个实验` : WORD[value] && ['status', 'kind'].includes(key) ? WORD[value] : String(value ?? '');
  const widgets = def => `<ul>${(def?.widgets || []).map(x => `<li>${esc(x.title || x.metric || x.metric_prefix || '图表')} <small class="muted">${VIEW[x.view || x.type] || ''} ${esc((x.metrics || x.keys || []).slice(0, 6).join('、'))}</small></li>`).join('')}</ul>`;
  function fieldHtml(w, key) {
    const now = w.p[key], old = w.old?.[key];
    if (key === 'definition') return `<div class="askf"><h5>${FIELD[key]}</h5>${widgets(now)}</div>`;
    if (!LONG.includes(key)) return `<div class="askf"><h5>${FIELD[key]}</h5>${old != null && shown(key, old) && shown(key, old) !== shown(key, now) ? `<del class="muted">${esc(shown(key, old))}</del> → ` : ''}<b>${esc(shown(key, now))}</b></div>`;
    const both = !!old?.trim?.(), diff = both && w.diff.has(key);
    return `<div class="askf"><h5>${FIELD[key]}${both ? `<button type="button" class="link small" data-hw-diff="${key}">${diff ? '看新内容' : '对照原文'}</button>` : ''}</h5>${diff ? `<div class="askd">${diffHtml(lineDiff(old, now)).html}</div>` : `<div class="refmd kbmd">${markdown(now, new Map())}</div>`}</div>`;
  }
  function drawAsk(w) {
    const at = w.body.scrollTop;
    w.body.innerHTML = w.failed ? uiState('error', '提议没有读到，可能已经处理过了') : !w.p ? uiState('loading', '正在读取改动…', { lines: 4 }) :
      (w.old?.stale ? '<p class="bad" role="alert">它提议之后这条又改过了，不能直接采纳。请让它按最新内容再改一次。</p>' : '') + Object.keys(FIELD).filter(k => k in w.p && (!w.old || k === 'definition' || shown(k, w.p[k]) !== shown(k, w.old[k]))).map(k => fieldHtml(w, k)).join('') + `<p class="bad" role="alert" ${w.note ? '' : 'hidden'}>${esc(w.note || '')}</p>`;
    w.foot.innerHTML = w.p ? `<button type="button" class="btn sm2" data-hw="again">让它再改</button><span class="sp"></span><button type="button" class="btn sm2" data-hw="no">不要</button><button type="button" class="btn sm2 primary" data-hw="yes" ${w.busy || w.old?.stale ? 'disabled' : ''}>${w.busy ? '正在保存…' : '采纳'}</button>` : '';
    w.body.scrollTop = at;
  }
  async function see(id, from) {
    const c = asks.rows.find(x => x.id === id);
    if (!c) return;
    // A draft of a document has a reader of its own, with versions.
    if (c.tool === 'research.doc.draft') return h.openDraft(c.scope_id, id);
    shut();
    const w = win = await frame('askw', `${nameOf(c)} 提议${TITLES[c.tool]}`, from);
    Object.assign(w, { c, diff: new Set() }); drawAsk(w); w.place(); w.el.focus({ preventScroll: true });
    try {
      const d = await API.get(`/v1/research/candidates/${id}?scope=${encodeURIComponent(c.scope_id)}`);
      if (d.status !== 'pending') throw Error();
      w.old = await current(c, d.proposal).catch(() => null); w.version = d.version; w.p = d.proposal;
    } catch { w.failed = true }
    if (win === w) { drawAsk(w); w.place() }
  }
  async function decide(c, version, yes) {
    const at = `/v1/research/candidates/${c.id}`, body = { scope: c.scope_id, version };
    const run = () => yes ? API.post(at + '/apply', body) : API.post(at + '/decide', { ...body, status: 'rejected' });
    try { await run() } catch (error) { if (error.code !== 'step_up_required') throw error; if (!await h.stepUp()) return false; await run() }
    toast(yes ? '已采纳' : '已去掉这条提议');
    asks.rows = asks.rows.filter(x => x.id !== c.id); document.querySelectorAll('[data-asks-of]').forEach(paintAsks);
    if (yes) { LIVE.refsChanged?.(); void h.reload(c.target.split(':')[0]) }
    return true;
  }
  async function settle(w, yes) {
    if (w.busy) return;
    w.busy = true; w.note = ''; drawAsk(w);
    try { if (await decide(w.c, w.version, yes)) { if (win === w) shut(); return } }
    catch (error) { w.note = error.status === 422 && error.details?.reason || (error.status === 409 ? '这条提议刚刚变过，请关掉后重新打开' : '没有保存，请重试') }
    w.busy = false; if (win === w) drawAsk(w);
  }

  /* delete: only the owner */
  const GONE = { idea: ['ideas', '它的变体和分析会一起删除，已经跑过的运行保留。'], variant: ['variants', '已经跑过的运行保留。'], finding: ['findings', '别处对它的引用会失效。'], claim: ['claims', '别处对它的引用会失效。'] };
  async function remove(key) {
    const what = subject(key), [kind, id] = key.split(':');
    if (!what || !await uiAsk(`删除「${what.title}」？${GONE[kind]?.[1] || '文档会进资料库的回收站，可以恢复。'}`, '删除', true)) return;
    try {
      if (kind === 'doc') { const at = '/v1/library/' + h.library().rows.get(key).entry; await API.req('DELETE', `${at}?version=${(await API.get(at)).version}`) }
      else { const at = `/v1/research/${GONE[kind][0]}/${id}`, row = kind === 'claim' ? h.library().rows.get(key) : await API.get(at); await API.req('DELETE', `${at}?version=${row.version}`) }
      toast('已删除'); LIVE.refsChanged?.(); void h.reload(kind);
    } catch (error) {
      toast(error.details?.reason === 'test_eval' ? '它有测试集评测，不能删除，可以改成「已放弃」' : ['running', 'queued'].includes(error.details?.reason) ? '它还在排队或运行，先停下再删' : error.status === 409 ? '它刚刚变过，请刷新后再试' : '没有删掉，请重试');
    }
  }
  const text = el => { if (el.dataset.md === 'done') return; const raw = el.textContent; el.dataset.md = 'done'; el.innerHTML = markdown(raw, new Map()); el.classList.add('refmd', 'kbmd') };

  document.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b || b.disabled) return;
    const { hand: key, del, askSee, askNo, hw, hwTo, hwDiff } = b.dataset;
    if (key) return void hand(key, b).catch(() => toast('没有打开，请重试'));
    if (del) return void remove(del);
    if (askSee) return void see(askSee, b).catch(() => toast('没有打开，请重试'));
    if (askNo) { const c = asks.rows.find(x => x.id === askNo); if (c) void uiAsk('不要这条提议？', '不要', true).then(yes => { if (!yes) return; b.disabled = true; void decide(c, c.version, false).catch(() => { b.disabled = false; toast('没有成功，请重试') }) }); return }
    if (!win?.el.contains(b)) return;
    if (hwTo) { win.to = hwTo; for (const x of win.el.querySelectorAll('[data-hw-to]')) x.setAttribute('aria-checked', String(x === b)) }
    if ('hwTip' in b.dataset) { const area = win.body.querySelector('textarea'), old = area.value.trim(); area.value = old && !old.includes(b.textContent) ? `${old}\n${b.textContent}` : b.textContent; win.body.querySelector('.bad').hidden = true; area.focus() }
    if (hwDiff) { if (!win.diff.delete(hwDiff)) win.diff.add(hwDiff); drawAsk(win) }
    if (hw === 'close') shut();
    if (hw === 'send') void give(win);
    if (hw === 'chat') { const { cid } = win; shut(); h.sideGo('research', cid) }
    if (hw === 'yes') void settle(win, true);
    if (hw === 'no') void settle(win, false);
    if (hw === 'again') { const { c, from } = win; if (c.target.endsWith(':new')) return toast('不要这条后，重新交代一次即可'); void hand(c.target, from, '') }
  });
  setInterval(() => { if (document.visibilityState === 'visible' && document.querySelector('[data-asks-of]')) void fetchAsks() }, 20000);
  // Offered on a right click too.
  LIVE.handMenu = el => {
    const { researchIdea, researchVariant, libraryEntry } = el.dataset, key = researchIdea ? 'idea:' + researchIdea : researchVariant ? 'variant:' + researchVariant : libraryEntry;
    return !key || !subject(key) ? [] : [{ icon: 'chat', name: '叫 Bot 做…', run: () => void hand(key, el) }, { icon: 'copy', name: '复制引用', run: () => void copy(subject(key).ref) }, { icon: 'x', name: '删除', run: () => void remove(key) }];
  };
  LIVE.hand = hand;
  return {
    redraw() { if (win?.c) drawAsk(win) },
    look(root) {
      if (root.matches('[data-md]')) text(root);
      root.querySelectorAll('[data-md]').forEach(text);
      const hosts = [...(root.matches('[data-asks-of]') ? [root] : []), ...root.querySelectorAll('[data-asks-of]')];
      if (hosts.length) { hosts.forEach(paintAsks); void fetchAsks() }
    },
  };
  }
