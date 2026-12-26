/* Settings › Bot (m35 §4): every bot by workspace with what it is doing, its model and device.
 * Also creating bots, the workspace roster and the settings search. */
// Describing a new bot. The rest of this page is styled with the chat (group-chat.css).
const STYLE = `
[data-build]{display:flex;flex-direction:column;gap:10px}.bbideas,.bbgo{display:flex;flex-wrap:wrap;gap:6px;align-items:center}.bbgo{gap:14px}.bbgo .btn svg,.bbmore .btn svg{vertical-align:-2px}
.bbhead{display:flex;gap:10px;align-items:center;padding:10px 12px;border-radius:12px;background:var(--accent-soft)}.bbhead small{display:block}.bbrow{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.bbmore{padding:10px 12px;border:1px solid var(--line);border-radius:12px;font-size:13px}.bbmore ul{margin:4px 0 8px;padding-left:18px;color:var(--muted);line-height:1.6}.bbmore>div{display:flex;gap:6px}.bbmore .field{flex:1;min-width:0;height:32px}
.bbwait{display:flex;flex-direction:column;align-items:center;gap:6px;padding:32px 0}
@media (max-width:760px){.bbrow{grid-template-columns:1fr}}
[data-build] textarea.field{height:auto}.bbhead .av{background:var(--surface)}
`;
export function mountBots(host) {
  const sheet = new CSSStyleSheet();
  sheet.replaceSync(STYLE);
  document.adoptedStyleSheets.push(sheet);
  const { LIVE, S, WS, BOT, GSEC2, WSEC2, adminGroups, API, esc, ic, av, toast, vModal, mgH, sgroup, srow, automationSlot,
    workspaceSave, reloadWorkspaces, renderMgmt, busy, openChat, stepUp } = host;
  const view = { q: '', state: 'all' };
  let extra = null, extraFor = null;

  // The parts of a bot that are not on it: template names, device names and the default model.
  async function details(ready) {
    if (extraFor === LIVE.uid) return;
    extraFor = LIVE.uid;
    const [templates, devices, routes] = await Promise.all(['/v1/role-templates', '/v1/devices', '/v1/routing'].map(p => API.get(p).catch(() => [])));
    const list = value => Array.isArray(value) ? value : value?.items || [];
    extra = { roles: new Map(list(templates).map(t => [t.id, t.name])), devices: new Map(list(devices).map(d => [d.id, d])),
      chat: list(routes).find(r => r.profile === 'chat')?.bindings?.[0]?.model || '' };
    if (S.mg.s === 'bots') paint();
    ready?.();
  }
  const spacesOf = bot => Object.values(LIVE.spaces).filter(w => w.bots.some(b => b.bot_id === bot.id));
  const load = bot => { const all = spacesOf(bot).map(w => w.bots.find(b => b.bot_id === bot.id)); return { running: Math.max(0, ...all.map(b => b.running || 0)), pending: Math.max(0, ...all.map(b => b.pending || 0)) } };
  function state(bot) {
    const now = load(bot);
    if (bot.status === 'paused') return ['paused', '已暂停', 'done'];
    if (bot.status === 'degraded') return ['wait', '需要检查', 'bad2'];
    if (now.running) return ['running', '运行中 ' + now.running, 'run'];
    return ['idle', '空闲', 'done'];
  }
  const local = bot => bot.runtime?.kind && bot.runtime.kind !== 'native';
  function model(bot) {
    if (local(bot)) return agentName(bot.runtime.agent || 'Agent') + (bot.runtime.model ? ' · ' + bot.runtime.model : '');
    const own = Object.values(bot.model_profiles || {}).find(v => typeof v === 'string' || v?.model);
    return (typeof own === 'string' ? own : own?.model) || (extra?.chat ? extra.chat + '（默认）' : '默认模型');
  }
  function device(bot) {
    const name = id => extra?.devices.get(id)?.name || '已移除的设备';
    const tag = id => extra ? LIVE.dev(id, name(id), extra.devices.get(id)?.status !== 'online') : '…';
    const only = bot.runtime?.device_id || bot.home_device, some = only ? [only] : bot.allowed_devices || [];
    if (!some.length) return `<span title="设备">${ic('monitor', 12)} 我的全部设备</span>`;
    return `<span class="bott" title="${esc('设备：' + some.map(name).join('、'))}">${some.slice(0, 2).map(tag).join('')}${some.length > 2 ? `<small>+${some.length - 2}</small>` : ''}</span>`;
  }
  function row(bot, scope) {
    const key = LIVE.keyOf[bot.id], [code, label, tone] = state(bot), { pending } = load(bot), name = esc(bot.name);
    const primary = spacesOf(bot).find(w => w.bots.some(b => b.bot_id === bot.id && b.primary));
    const note = bot.instructions?.trim().split('\n')[0].slice(0, 60);
    const places = spacesOf(bot).filter(w => w.key !== (scope || primary?.key)).map(w => esc(w.title));
    return `<div class="botc botr" data-state="${code}">
      <button type="button" class="botn" data-studio-bot="${esc(key)}" aria-haspopup="dialog" aria-label="编辑 ${name}">${av(key)}<span><b>${name}</b><small class="muted">${esc(extra?.roles.get(bot.role) || note || '自定义角色')}</small></span></button>
      <span class="botw"><span class="pill2 ${tone}">${label}</span>${pending ? `<span class="pill2 f-open">等你 ${pending}</span>` : ''}${automationSlot(scope || 'all', 'bot', bot.id)}</span>
      <span class="botm small muted">${local(bot) ? `<span class="botx" title="由设备上的 ${esc(model(bot))} 回答">${LIVE.agent(bot.runtime.agent)}<b>${esc(model(bot))}</b><small>本地 Agent</small></span>` : `<span title="模型">${ic('chat', 12)} ${esc(model(bot))}</span>`}${device(bot)}${
        places.length ? `<span title="${'也在这些工作面'}">${ic('layers', 12)} ${places.join('、')}</span>` : ''}${scope && primary?.key === scope ? '<span>主工作面</span>' : ''}</span>
      <span class="bota">${spacesOf(bot).length ? `<button type="button" class="btn sm2" data-bot-chat="${esc(key)}" aria-label="和 ${name} 对话">对话</button>` : ''}<button type="button" class="btn sm2" data-studio-bot="${esc(key)}" aria-haspopup="dialog" aria-label="设置 ${name}">设置</button><button type="button" class="btn sm2" data-bot-toggle="${bot.id}" aria-label="${bot.status === 'paused' ? '恢复' : '暂停'} ${name}">${bot.status === 'paused' ? '恢复' : '暂停'}</button></span></div>`;
  }
  const shown = bot => (view.state === 'all' || view.state === state(bot)[0] || view.state === 'wait' && load(bot).pending > 0) &&
    (!view.q || [bot.name, bot.instructions, extra?.roles.get(bot.role)].some(t => t?.toLowerCase().includes(view.q)));
  function body() {
    const scope = S.mg.ws === 'all' ? null : LIVE.spaces[S.mg.ws];
    const rows = list => list.filter(shown).map(b => row(b, scope?.key)).join('');
    const byId = id => LIVE.bots.find(b => b.id === id);
    if (scope) return `<div class="botg botl">${rows(scope.bot_ids.map(byId).filter(Boolean)) || `<p class="small muted botnone">${scope.bot_ids.length ? '没有符合条件的 Bot' : '暂无成员。新建一个，或把已有的 Bot 加进来。'}</p>`}</div>`;
    const used = new Set(), parts = [];
    for (const w of Object.values(LIVE.spaces)) {
      const list = w.bots.filter(b => b.primary || !Object.values(LIVE.spaces).some(o => o.bots.some(x => x.bot_id === b.bot_id && x.primary))).map(b => byId(b.bot_id)).filter(b => b && !used.has(b.id));
      list.forEach(b => used.add(b.id)); parts.push([w.title, list]);
    }
    parts.push(['未加入工作面', LIVE.bots.filter(b => !used.has(b.id))]);
    return parts.map(([title, list]) => [title, rows(list), list.length]).filter(([, html]) => html).map(([title, html, n]) => `<section class="sgroup"><h3>${esc(title)} · ${n}</h3><div class="botg botl">${html}</div></section>`).join('') || '<p class="small muted botnone">没有符合条件的 Bot</p>';
  }
  function html() {
    void details();
    const scope = S.mg.ws === 'all' ? null : LIVE.spaces[S.mg.ws];
    const list = scope ? scope.bot_ids.map(id => LIVE.bots.find(b => b.id === id)).filter(Boolean) : LIVE.bots;
    const count = code => list.filter(b => code === 'wait' ? load(b).pending > 0 || state(b)[0] === 'wait' : state(b)[0] === code).length;
    const tabs = [['all', '全部', list.length], ['running', '运行中', count('running')], ['wait', '等你处理', count('wait')], ['paused', '已暂停', count('paused')]];
    return mgH('Bot', scope ? '这个工作面里的 Bot，也是工作面群聊的成员。' : '你的全部 Bot，按主工作面分组。点名字改模型、工具、设备和职能。',
      `<span class="wrap">${scope?.id ? '<button class="btn sm2" data-workspace-members>调整成员</button>' : ''}<button class="btn primary sm2" data-bot-new>${ic('plus', 14)}新建 Bot</button></span>`) +
      `<div class="botbar"><div class="segq" role="group" aria-label="按状态筛选">${tabs.map(([k, n, c]) => `<button type="button" data-bot-state="${k}" aria-pressed="${view.state === k}">${n} ${c}</button>`).join('')}</div>
        <label class="ksearch">${ic('searchS', 13)}<span class="sr-only">按名字或职责找 Bot</span><input data-bot-search placeholder="按名字或职责找" value="${esc(view.q)}"></label></div>
      <div data-bots-body>${body()}</div>` + (scope?.key === 'research' ? '<div data-project-bots></div>' : '');
  }
  const paint = () => { const el = document.querySelector('#mgmt [data-bots-body]'); if (el) el.innerHTML = body() };
  document.addEventListener('input', e => { if (e.target.matches?.('[data-bot-search]')) { view.q = e.target.value.trim().toLowerCase(); paint() } });
  document.addEventListener('click', async e => {
    const b = e.target.closest?.('#mgmt [data-bot-state],#mgmt [data-bot-chat],#mgmt [data-bot-toggle]');
    if (!b) return;
    if (b.dataset.botState) {
      view.state = b.dataset.botState;
      for (const x of b.parentElement.children) x.setAttribute('aria-pressed', String(x === b));
      return paint();
    }
    if (b.dataset.botChat) {
      const key = b.dataset.botChat, bot = LIVE.bots.find(x => LIVE.keyOf[x.id] === key), spaces = spacesOf(bot).filter(w => !w.hidden);
      const target = spaces.find(w => w.key === S.mg.ws) || spaces.find(w => w.bots.some(x => x.bot_id === bot.id && x.primary)) || spaces[0];
      return target ? openChat(key, target.key) : toast('先把它加入一个显示中的工作面');
    }
    const bot = LIVE.bots.find(x => x.id === b.dataset.botToggle), paused = bot.status === 'paused';
    b.disabled = true;
    try {
      const saved = await API.post(`/v1/bots/${bot.id}/${paused ? 'resume' : 'pause'}`);
      Object.assign(bot, { status: saved.status, version: saved.version });
      toast(paused ? bot.name + ' 已恢复' : bot.name + ' 已暂停，不会再开始新任务');
      await reloadWorkspaces();
    } catch { toast('没有成功，请重试') }
    b.disabled = false; paint();
  });

  // Settings search: pages by name or by what is on them, and bots.
  const WORDS = { account: '密码 通行密钥 会话 登录 设备 配对 导出 删除账号', channels: '通知 邮件 飞书 微信 推送 webhook 免打扰', models: '模型 供应商 API Key 密钥 路由 语音 接口', connectors: 'MCP 工具 GitHub 日历 邮箱',
    bots: '角色 助手 职能 权限 新建', auto: '定时 提醒 事件 触发 cron', memory: '记忆 共享空间 审计 偏好', library: '文件 资料 上传 附件', usage: '用量 费用 上限 预算 额度', admin: '用户 邀请 注册 实例', wsov: '名称 图标 排序 默认模型 记忆范围 免打扰 隐藏 删除工作面' };
  function search(input) {
    if (input.dataset.ready) return;
    input.dataset.ready = '1';
    const box = Object.assign(document.createElement('div'), { className: 'cvmenu mgfind', hidden: true });
    box.setAttribute('role', 'listbox'); box.setAttribute('aria-label', '搜索结果');
    input.closest('.mgsearch').append(box);
    let found = [];
    const run = () => {
      const q = input.value.trim().toLowerCase(), hit = (...t) => t.some(x => x?.toLowerCase().includes(q));
      const pages = (groups, ws, title) => groups.flatMap(g => g[1]).filter(([k, n]) => hit(n, WORDS[k])).map(([k, n, i]) => ({ icon: i, name: n, note: title, go() { S.mg.ws = ws; S.mg.s = k; S.mg.bot = null; renderMgmt() } }));
      found = !q ? [] : [...pages(adminGroups(GSEC2), 'all', '全局'), ...(S.mg.ws !== 'all' ? pages(WSEC2, S.mg.ws, WS[S.mg.ws].name) : Object.keys(WS).flatMap(w => hit(WS[w].name) ? pages([['', [['wsov', '概览与默认', 'grid']]]], w, WS[w].name).concat({ icon: WS[w].icon, name: WS[w].name, note: '工作面设置', go() { S.mg.ws = w; S.mg.s = 'wsov'; renderMgmt() } }) : [])),
        ...LIVE.bots.filter(b => hit(b.name)).map(b => ({ icon: 'user', name: b.name, note: 'Bot', go() { view.q = b.name.toLowerCase(); view.state = 'all'; S.mg.ws = 'all'; S.mg.s = 'bots'; S.mg.bot = null; renderMgmt() } }))].slice(0, 9);
      box.innerHTML = found.map((f, i) => `<button type="button" role="option" data-find="${i}">${ic(f.icon, 14)}<b>${esc(f.name)}</b><small class="muted">${esc(f.note)}</small></button>`).join('') || (q ? '<p class="small muted">没有找到相关设置</p>' : '');
      box.hidden = !q;
    };
    input.addEventListener('input', run);
    input.addEventListener('keydown', e => { if (e.key === 'Enter' && found[0]) { e.preventDefault(); found[0].go() } if (e.key === 'Escape' && input.value) { e.stopPropagation(); input.value = ''; run() } if (e.key === 'ArrowDown') { e.preventDefault(); box.querySelector('button')?.focus() } });
    box.addEventListener('click', e => { const b = e.target.closest('[data-find]'); if (b) { e.preventDefault(); found[+b.dataset.find].go() } });
    run();
  }

/* The roster of a workspace: rows to order and remove, tiles to add. Nothing is saved until 保存成员. */
function editWorkspaceMembers(row) {
  const members=row.bots.map(({bot_id,primary})=>({bot_id,primary}));
  const modal=vModal(row.title+' · 成员',
    `<p class="small muted mbhint">这里的 Bot 也是「${esc(row.title)}」群聊的成员，排在前面的先显示。增减成员不影响已有消息。</p>
     <div class="mbs" data-members-list></div>`,'保存成员', async form=>{
      if (LIVE.spaces[row.key]?.version!==row.version || LIVE.spaces[row.key]?.id!==row.id)
        throw Error('工作面已更新，请关闭后重新选择');
      const submit=form.querySelector('[type=submit]');
      submit.disabled=true;
      try { await workspaceSave('PUT','/'+row.id+'/bots',{if_version:row.version,bots:members}) }
      finally { submit.disabled=false }
    },'workspace-members');
  const list=modal.querySelector('[data-members-list]');
  const byId=id=>LIVE.bots.find(b=>b.id===id);
  // The picture only: here a click on it must not open the bot's own card.
  const face=bot=>LIVE.keyOf[bot.id]?av(LIVE.keyOf[bot.id],1).replace(/ data-studio-bot="[^"]*"/,''):'';
  const runs=bot=>local(bot)?`本地 Agent · ${esc(extra?.devices.get(bot.runtime.device_id)?.name||'自己的设备')}`:esc(model(bot));
  const member=({bot_id,primary},i)=>{
    const bot=byId(bot_id), name=esc(bot?.name||'已移除的 Bot');
    const tool=(op,label,icon,off=false)=>`<button type="button" class="iconbtn sm" data-member-action="${op}" data-member-index="${i}"
      aria-label="${label} ${name}" title="${label}" ${off?'disabled':''}>${ic(icon,14)}</button>`;
    return `<li class="mbr">${bot?face(bot):''}<span class="mbn"><b>${name}</b><small class="muted">${bot?runs(bot):''}</small></span>
      <button type="button" class="mbp" data-member-action="primary" data-member-index="${i}" aria-pressed="${primary}"
        aria-label="主工作面 ${name}" title="主工作面：全局列表里它归在这里，每个 Bot 只有一个">${primary?ic('check',12,2.5):''}主工作面</button>
      <span class="mbt">${tool('up','上移','up',i===0)}${tool('down','下移','up',i===members.length-1)}${tool('remove','移除','x')}</span></li>`;
  };
  const tile=bot=>{
    const home=spacesOf(bot).filter(w=>w.key!==row.key).map(w=>w.title).join('、');
    return `<button type="button" class="mbadd" data-member-action="add" data-bot="${esc(bot.id)}" aria-label="加入 ${esc(bot.name)}">${face(bot)}<span class="mbn"><b>${esc(bot.name)}</b><small class="muted">${
      local(bot)?runs(bot).replace('本地 Agent · ',''):esc(home||'未加入工作面')}</small></span>${ic('plus',14)}</button>`;
  };
  function paint(focus) {
    const rest=LIVE.bots.filter(b=>!members.some(m=>m.bot_id===b.id));
    const group=(title,bots)=>bots.length?`<section><h4>${title}</h4><div class="mbg">${bots.map(tile).join('')}</div></section>`:'';
    list.innerHTML=`<section><h4>成员 <em>${members.length}</em></h4>${members.length?`<ul class="mbl">${members.map(member).join('')}</ul>`
      :'<p class="small muted mbnone">还没有成员，从下面点一个加进来。</p>'}</section>
      ${group('添加本地 Agent',rest.filter(local))}${group(rest.some(local)?'添加其他 Bot':'添加 Bot',rest.filter(b=>!local(b)))}`;
    if (focus) (list.querySelector(focus) || list.querySelector('button:not(:disabled)'))?.focus({preventScroll:true});
  }
  paint();
  if (extraFor!==LIVE.uid || !extra) void details(()=>{ if (modal.isConnected) paint() });
  list.onclick=e=>{
    const btn=e.target.closest('[data-member-action]');
    if (!btn || busy()) return;
    const op=btn.dataset.memberAction, i=+btn.dataset.memberIndex;
    const at=(name,n)=>`[data-member-action="${name}"][data-member-index="${n}"]:not(:disabled)`;
    if (op==='add') { members.push({bot_id:btn.dataset.bot,primary:false}); return paint('.mbadd') }
    if (op==='primary') { members[i].primary=!members[i].primary; return paint(at(op,i)) }
    if (op==='remove') { members.splice(i,1); return paint(at(op,Math.min(i,members.length-1))) }
    const to=i+(op==='up'?-1:1);
    members.splice(to,0,members.splice(i,1)[0]);
    paint(`${at(op,to)},${at(op==='up'?'down':'up',to)}`);
  };
}

/* A new bot is described in plain words, drafted by the model, checked and changed by the owner, then
 * created. It starts as a member of the workspace's hub project, then joins its roster and group chat. */
const IDEAS=[['审稿人','投稿前帮我审论文：检查论证、实验和写作，按严重程度列出问题，拿不准的地方先问我。'],
  ['文献跟踪','每周跟踪我关注方向的新论文，挑最相关的五篇，各写三句话说明为什么值得读。'],
  ['实验值班','盯着正在跑的实验，出错或指标异常时告诉我原因和建议，重新启动之前先问我。'],
  ['复习教练','根据我最近学的内容每天出五道题，讲清楚错在哪里，记住我常错的点。']];
async function createBot(row,wish='') {
  const owner=LIVE.uid;
  let templates;
  try { templates=await API.get('/v1/role-templates') } catch { return toast('角色模板读取失败，请重试') }
  if (owner!==LIVE.uid || !templates.length) return;
  const spaces=Object.values(LIVE.spaces);
  let made=null, plan=null, round=0, runs=null, places=null, zone=null;
  const where=()=>{ const executor=runs?.change(), placement=places?.change(); return {...(executor?{executor}:{}),...(placement?{placement}:{})} };
  // Choosing devices needs a recent password; it is asked for once.
  const sure=async run=>{ try { return await run() } catch (err) {
    if (err.code!=='step_up_required') throw err;
    if (!await stepUp()) throw Object.assign(Error(),{cancelled:true});
    return run();
  } };
  const modal=vModal('新建 Bot','<div data-build></div>','创建',async form=>{
    const submit=form.querySelector('[type=submit]'), data=new FormData(form);
    if (submit.hidden) return void draft();
    const space=LIVE.spaces?.[data.get('space')];
    const wrong=runs?.change() && runs.bad() || places?.bad();
    if (wrong) throw Error(wrong);
    submit.disabled=true;
    try {
      // Joining may fail after the bot exists; a second try must not make another one.
      made ??= await sure(()=>API.post('/v1/bots',{template:data.get('template'),name:data.get('name').trim(),
        slug:'bot-'+crypto.randomUUID().slice(0,8),instructions:data.get('instructions').trim(),style:data.get('style').trim(),
        projects:space?.hub_id?[space.hub_id]:[],...where()}));
      if (owner!==LIVE.uid) return;
      if (!space) { await reloadWorkspaces(); toast('Bot 已创建'); return }
      await workspaceSave('PUT','/'+space.id+'/bots',{if_version:space.version,
        bots:[...space.bots.map(({bot_id,primary})=>({bot_id,primary})),{bot_id:made.id,primary:true}]});
      const key=LIVE.keyOf[made.id];
      if (plan?.starters.length) (LIVE.starters ??= {})[key]=plan.starters.slice(0,3);
      if (!S.mg.s) openChat(key,space.key);
      toast('Bot 已创建并加入'+space.title);
    } catch (err) {
      if (made) {
        await reloadWorkspaces().catch(()=>{});
        throw Error('Bot 已创建，但没能加入工作面。可以再试一次，或稍后用「调整成员」加入');
      }
      throw Error(err.cancelled?'没有创建：需要先确认密码':err.status===422?'请检查名称和说明':err.status===409?'创建冲突，请重试':'没有创建成功，请重试');
    } finally { submit.disabled=false }
  },'bot-new');
  const form=modal.querySelector('form'), box=form.querySelector('[data-build]'), submit=form.querySelector('[type=submit]'), wrong=form.querySelector('[data-verr]');
  const field=name=>box.querySelector(`[name=${name}]`);
  const fail=text=>{ wrong.hidden=!text; wrong.textContent=text };
  function describe() {
    submit.hidden=true; fail('');
    box.innerHTML=`<label>你想让它做什么？<textarea class="field kta" name="wish" rows="5" maxlength="4000" placeholder="用自己的话说：做什么、什么时候做、交出什么、哪些事要先问你。写一句也可以。">${esc(wish)}</textarea></label>
      <div class="bbideas">${IDEAS.map(([name],i)=>`<button type="button" class="btn sm2" data-idea="${i}">${name}</button>`).join('')}</div>
      <div class="bbgo"><button type="button" class="btn primary" data-draft>${ic('wand',15)} 帮我搭好</button>
        <button type="button" class="link small" data-manual>自己填写</button>${row?.id && LIVE.bots.some(b=>!row.bot_ids.includes(b.id))?'<button type="button" class="link small" data-existing>从已有的 Bot 里加</button>':''}</div>
      <small class="muted">AI 会起草名字、角色和工作说明。下一步可以修改，并选择用哪台设备、由谁执行。</small>`;
    field('wish').focus();
  }
  function waiting(text) {
    submit.hidden=true; fail('');
    const started=Date.now(), mine=round;
    box.innerHTML=`<div class="bbwait" role="status"><span class="cvdots"></span><b>${text}</b><small class="muted">一般十几秒 <span data-sec></span></small><button type="button" class="link small" data-back>取消</button></div>`;
    const clock=setInterval(()=>{ const el=box.querySelector('[data-sec]'); if (!el || mine!==round) return clearInterval(clock); el.textContent='· 已用 '+Math.round((Date.now()-started)/1000)+' 秒' },1000);
  }
  const WHY={usage_limit_reached:'今天的用量已经到上限，可以自己填写，或先调整上限',unusable:'AI 这次没给出可用的方案，请换个说法再试',unavailable:'现在没有可用的模型。可以自己填写，或到「设置 › 模型」检查账号'};
  async function draft(feedback='') {
    const before=plan && read();
    if (!before) wish=field('wish').value.trim();
    if (wish.length<2) return fail('先写一句你想让它做什么');
    const mine=++round, live=()=>mine===round && modal.isConnected && owner===LIVE.uid;
    waiting(before?'正在按你的意见修改…':'正在设计这个 Bot…');
    try {
      const reply=await API.post('/v1/bots/draft',{prompt:wish,...(before?{current:before,feedback}:{})});
      if (!live()) return;
      plan=reply; edit();
    } catch (err) {
      if (!live()) return;
      if (before) { plan=before; edit() } else describe();
      fail(WHY[err.code] || WHY[err.details?.reason] || (err.offline?'网络断开，请稍后再试':'没有成功，请重试'));
    }
  }
  const read=()=>({...plan,name:field('name').value.trim() || plan.name || '新 Bot',template:field('template').value,style:field('style').value.trim(),
    workspace:field('space').value || null,instructions:field('instructions').value.trim() || plan.instructions || '待补充'});
  function edit() {
    submit.hidden=false; fail('');
    const at=plan.workspace && LIVE.spaces[plan.workspace] ? plan.workspace : row?.key, drafted=!!plan.name;
    box.innerHTML=`${drafted?`<div class="bbhead"><span class="av accent">${esc([...plan.name][0])}</span><span><b>${esc(plan.name)}</b><small class="muted">${esc(plan.summary)}</small></span></div>`:''}
      <div class="bbrow"><label>名称<input class="field" name="name" required maxlength="80" placeholder="如 审稿人" value="${esc(plan.name)}"></label>
      <label>加入工作面<select class="field" name="space"><option value="">暂不加入</option>${spaces.map(w=>
        `<option value="${esc(w.key)}" ${w.key===at?'selected':''}>${esc(w.title)}</option>`).join('')}</select></label></div>
      <label>角色<select class="field" name="template">${templates.map(t=>`<option value="${esc(t.id)}" ${t.id===plan.template?'selected':''}>${esc(t.name)}</option>`).join('')}</select></label>
      <small class="muted" data-template-note></small>
      <label>工作说明<textarea class="field kta" name="instructions" rows="${drafted?5:4}" maxlength="20000" placeholder="它负责什么、按什么标准做、什么时候来问你。留空就只用角色自带的说明。">${esc(plan.instructions)}</textarea></label>
      <label>说话风格<input class="field" name="style" maxlength="500" placeholder="可以不填，如 简短直接" value="${esc(plan.style)}"></label>
      <section data-where></section>
      ${drafted?`<section class="bbmore">${plan.questions.length?`<b>你可能还想说明</b><ul>${plan.questions.map(q=>`<li>${esc(q)}</li>`).join('')}</ul>`:''}
        <div><input class="field" name="feedback" maxlength="2000" aria-label="哪里要改" placeholder="哪里要改？如：只看实验部分，语气温和些"><button type="button" class="btn sm2" data-redraft>${ic('wand',13)} 让 AI 改</button></div></section>`:''}
      <small class="muted">权限、工具和模型，创建后点它的头像设置。</small>`;
    // Asking the model for changes draws the form again; where the bot runs stays as chosen.
    if (!zone) {
      zone=Object.assign(document.createElement('section'),{innerHTML:`<label class="v5f"><span>执行方式</span><select class="field" data-execution disabled><option>内置模型</option></select></label>
        ${executionFields}<div data-devices><small class="muted">正在读取设备…</small></div>`});
      zone.dataset.where='';
      void ownHosts(API).then(found=>{
        if (!modal.isConnected) return;
        runs=executionPicker(zone,{},found,{API,esc,changed(){ places?.paint?.() }});
        places=devicePicker(zone.querySelector('[data-devices]'),{},found,{esc,changed(){},runsOn:()=>runs.device()});
        runs.lock(false);
      });
    }
    box.querySelector('[data-where]').replaceWith(zone);
    const note=()=>{
      const text=templates.find(t=>t.id===field('template').value).instructions.trim();
      box.querySelector('[data-template-note]').textContent=text.length>120?text.slice(0,120)+'…':text;
    };
    field('template').onchange=note; note();
    if (!drafted) field('name').focus();
  }
  box.addEventListener('click',e=>{
    const b=e.target.closest('button'), d=b?.dataset;
    if (!b) return;
    if (d.idea) { field('wish').value=IDEAS[d.idea][1]; field('wish').focus() }
    if ('draft' in d) void draft();
    if ('redraft' in d) { const text=field('feedback').value.trim(); if (!text) return fail('先写一句哪里要改'); void draft(text) }
    if ('manual' in d) { wish=field('wish').value; plan={name:'',summary:'',template:templates[0].id,instructions:wish.trim(),style:'',workspace:row?.key,starters:[],questions:[]}; edit() }
    if ('back' in d) { round++; plan?edit():describe() }
    if ('existing' in d) { modal.remove(); editWorkspaceMembers(row) }
  });
  // Enter asks for the draft or the change instead of creating.
  box.addEventListener('keydown',e=>{
    if (e.key!=='Enter' || e.isComposing) return;
    if (e.target.name==='feedback') { e.preventDefault(); box.querySelector('[data-redraft]').click() }
    if (e.target.name==='wish' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void draft() }
  });
  describe();
  if (wish) void draft();
}

  return { html, search, create: createBot, members: editWorkspaceMembers };
}
