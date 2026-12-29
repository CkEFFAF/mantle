// Choosing where a bot runs, which devices it may use, what it may do and with which tools.
// The build puts this text in the bot card and in the page that creates bots.
const agentNames = {claude:'Claude Code',codex:'Codex',gemini:'Gemini CLI',opencode:'OpenCode'};
const agentName = id => agentNames[id] || agentNames[id.split('-')[0]] || id;
const isPath = value => /^(?:\/|[a-z]:[\\/])/i.test(value) && value.length <= 1024 && !/\0/.test(value) && !value.split(/[\\/]/).includes('..');
const sameJson = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// The owner's own devices, and the coding agents found on the ones that are online.
async function ownHosts(API) {
  const overview = await API.get('/v1/devices/overview').catch(() => null);
  const hosts = (overview?.items || []).filter(i => i.device && !i.device.shared_by && !i.device.revoked_at)
    .map(i => ({id:i.device.id,name:i.device.name,online:i.device.status === 'online',admin:i.inventory_summary?.admin || null}))
    .sort((a, b) => b.online - a.online || a.name.localeCompare(b.name, 'zh'));
  const agents = (await Promise.all(hosts.filter(h => h.online).map(h => API.get('/v1/devices/' + h.id + '/agents').then(r => (r.items || [])
    .filter(a => a.tier === 'acp' && a.available && /^[a-z0-9][a-z0-9_-]{0,31}$/.test(a.adapter))
    .map(a => ({device:h.id,name:h.name,agent:a.adapter,ready:a.auth_status !== 'needs_login'})), () => [])))).flat();
  return {hosts,agents};
}

const modelWhy = {old_client:'设备客户端版本太旧，更新后才能选模型',unsupported:'这个 Agent 不支持选择模型',slow:'Agent 没有及时回应',failed:'没有读取到模型',unreachable:'设备离线，读不到模型列表'};
const effortNames = {default:'默认',none:'不思考',minimal:'极低',low:'低',medium:'中',high:'高',xhigh:'很高',max:'最高'};
const executionFields = `<div class="aqbox" data-quota-box hidden></div><div class="v5row2" data-models hidden><label class="v5f"><span>模型</span><select class="field" name="agentModel"></select></label><label class="v5f"><span>思考强度</span><select class="field" name="agentEffort"></select></label><small class="muted" data-model-note role="status"></small></div><div class="v5f" data-agent hidden><span>工作目录（在那台设备上）</span><input class="field" name="cwd" autocomplete="off" spellcheck="false" placeholder="/home/me/project 或 D:\\work">
  <label class="v5ck"><input type="checkbox" name="fallback">设备离线或额度用完时改用内置模型（计入模型用量）</label></div>`;
function executionPicker(target, bot, {agents,hosts}, {API, esc, changed}) {
  const was = bot.runtime?.kind === 'acp' ? bot.runtime : null, mode = target.querySelector('[data-execution]'), more = target.querySelector('[data-agent]');
  const now = was ? was.device_id + '|' + was.agent : 'native';
  const hostName = id => hosts.find(h => h.id === id)?.name || '已移除的设备';
  const option = row => `<option value="${esc(row.device + '|' + row.agent)}"${row.ready ? '' : ' disabled'}>${esc(agentName(row.agent) + ' · ' + row.name + (row.ready ? '' : '（要先在设备上登录）'))}</option>`;
  mode.innerHTML = `<option value="native">内置模型</option>` +
    (was && !agents.some(a => a.device + '|' + a.agent === now) ? option({device:was.device_id,agent:was.agent,name:hostName(was.device_id) + (hosts.some(h => h.id === was.device_id && !h.online) ? '（离线）' : ''),ready:true}) : '') +
    agents.map(option).join('');
  mode.value = now;
  const cwd = more.querySelector('[name=cwd]'), fallback = more.querySelector('[name=fallback]');
  cwd.value = was?.cwd || '';
  fallback.checked = was ? was.fallback === 'native' : true; // New: the built-in model stands in.
  let typed = !!was, asked = '';
  // The plan usage of the chosen agent, so nobody picks one that has run out.
  const box = target.querySelector('[data-quota-box]');
  const meter = () => {
    if (!box.isConnected) return document.removeEventListener('mantle:quotas', meter);
    const [device, agent] = mode.value.split('|'), q = agent && quotaFind(API, device, agent);
    box.hidden = !agent;
    box.innerHTML = q ? '<span class="muted">额度</span>' + quotaRings(q, esc) + (q.windows.length || q.pending ? '' : `<small class="muted">${q.trouble ? quotaWhy[q.trouble] : '这个账号没有订阅额度'}</small>`) :
      `<small class="muted">${API.quotas?.at ? '设备离线，暂时没有额度' : '正在读取额度…'}</small>`;
  };
  document.addEventListener('mantle:quotas', meter);
  quotaTips(API, {esc,agentName});
  if (agents.length) void quotaRead(API);
  // What the agent itself lists. A saved choice stays selectable while the device is away.
  const models = target.querySelector('[data-models]'), pick = models.querySelector('[name=agentModel]'), think = models.querySelector('[name=agentEffort]'), say = models.querySelector('[data-model-note]');
  const lists = {}, wanted = {model:was?.model || '',effort:was?.effort || ''};
  let locked = false;
  const fill = (el, rows, value, first) => {
    if (value && !rows.some(r => r.id === value)) rows = [{id:value,name:effortNames[value] && el === think ? effortNames[value] : value}, ...rows];
    el.innerHTML = `<option value="">${esc(first)}</option>` + rows.map(r => `<option value="${esc(r.id)}"${r.about ? ` title="${esc(r.about)}"` : ''}>${esc(r.name)}</option>`).join('');
    el.value = value;
    el.disabled = locked || !rows.length;
  };
  const drawModels = () => {
    const list = lists[mode.value], rows = list?.models || [], own = rows.find(r => r.id === (wanted.model || list?.current));
    const plain = id => rows.find(r => r.id === id)?.name || id, levels = (own?.efforts || []).filter(e => e.id !== 'default');
    models.hidden = mode.value === 'native';
    fill(pick, rows.filter(r => r.id !== 'default').map(r => ({...r,name:r.name + (r.about && r.about !== r.name ? ' — ' + r.about : '')})), wanted.model, 'Agent 自己的设置' + (list?.current ? '（' + plain(list.current) + '）' : ''));
    fill(think, levels.map(e => ({...e,name:effortNames[e.id] || e.name})), own?.efforts?.length === 0 ? '' : wanted.effort, own?.efforts?.length === 0 ? '这个模型没有这一项' : '默认');
    say.textContent = !list ? '正在从设备读取可用模型…' : list.trouble && !rows.length ? modelWhy[list.trouble] || quotaWhy[list.trouble] || modelWhy.failed : '';
  };
  const readModels = async () => {
    const key = mode.value, [device, agent] = key.split('|');
    drawModels();
    if (!agent || lists[key]?.models.length) return;
    for (let i = 0; i < 6; i++) {
      const got = await API.get(`/v1/devices/${device}/agents/${agent}/models`).catch(() => ({models:[],trouble:'failed'}));
      if (!pick.isConnected) return;
      if (got.pending && !got.models?.length) { await new Promise(r => setTimeout(r, 1500)); continue }
      lists[key] = {...got,models:Array.isArray(got.models) ? got.models : []};
      if (mode.value === key) { drawModels(); changed() }
      return;
    }
    lists[key] = {models:[],trouble:'slow'};
    if (mode.value === key) drawModels();
  };
  pick.onchange = () => { wanted.model = pick.value; drawModels(); if (think.value !== wanted.effort) wanted.effort = think.value; changed() };
  think.onchange = () => { wanted.effort = think.value; changed() };
  const paint = async () => {
    const device = mode.value.split('|')[0];
    more.hidden = mode.value === 'native';
    meter();
    changed();
    if (more.hidden || typed || asked === device) return;
    asked = device;
    const reply = await API.post('/v1/devices/' + device + '/invoke', {op:'system.info',args:{},timeout_s:20}).catch(() => null);
    const start = reply?.data?.home || reply?.data?.allowed?.[0];
    if (!typed && mode.value.startsWith(device) && start) cwd.value = start;
    changed();
  };
  mode.onchange = () => { const same = was && mode.value === now; if (!same) typed = false; Object.assign(wanted, {model:same ? was.model || '' : '',effort:same ? was.effort || '' : ''}); void readModels(); void paint() };
  cwd.oninput = () => { typed = true; changed() };
  fallback.onchange = changed;
  more.hidden = !was;
  setTimeout(meter);
  if (was) void readModels();
  const value = () => {
    const [device_id, agent] = mode.value.split('|');
    return agent ? {kind:'local_agent',device_id,agent,cwd:cwd.value.trim(),fallback:fallback.checked ? 'native' : 'wait',...(wanted.model ? {model:wanted.model} : {}),...(wanted.effort ? {effort:wanted.effort} : {})} : {kind:'native',profile:'chat'};
  };
  return {
    lock(on) { locked = on; drawModels(); cwd.disabled = fallback.disabled = on; mode.disabled = on || mode.options.length < 2 },
    device: () => mode.value === 'native' ? null : mode.value.split('|')[0],
    bad: () => mode.value !== 'native' && !isPath(cwd.value.trim()) ? '请填写那台设备上的完整目录，例如 /home/me/project 或 D:\\work。' : '',
    change() {
      const next = value();
      if (mode.value === now && (!was || next.cwd === (was.cwd || '') && next.fallback === (was.fallback || 'wait') && (next.model || '') === (was.model || '') && (next.effort || '') === (was.effort || ''))) return;
      return next;
    },
  };
}

// The preferred device, and all devices or only some. A bot answered by an agent stays on that agent's device.
function devicePicker(target, bot, {hosts}, {esc, changed, runsOn}) {
  if (!hosts.length) {
    target.innerHTML = '<div class="small muted">还没有配对设备。可在「设置 › 账号与设备」里添加。</div>';
    return {lock() {},bad:() => '',change() {},allowed:() => []};
  }
  const known = id => hosts.some(h => h.id === id), first = (bot.allowed_devices || []).filter(known);
  target.innerHTML = `<div class="v5row2"><label class="v5f"><span>能用哪些设备</span><select class="field" name="devices"><option value="all">我的全部设备</option><option value="pick">只用选中的</option></select></label>
    <label class="v5f"><span>首选设备</span><select class="field" name="home"></select></label></div>
    <div class="v5tags" data-hosts>${hosts.map(h => `<label class="v5ck"><input type="checkbox" value="${esc(h.id)}">${esc(h.name)}${h.online ? '' : '<span class="muted">（离线）</span>'}</label>`).join('')}</div>
    <small class="muted" data-note></small>`;
  const scope = target.querySelector('[name=devices]'), home = target.querySelector('[name=home]'), box = target.querySelector('[data-hosts]'), checks = [...box.querySelectorAll('input')];
  scope.value = first.length ? 'pick' : 'all';
  for (const c of checks) c.checked = first.includes(c.value);
  let wanted = known(bot.home_device) ? bot.home_device : '', locked = false;
  const allowed = () => scope.value === 'all' ? [] : checks.filter(c => c.checked).map(c => c.value);
  function paint() {
    const agent = runsOn(), picked = scope.value === 'pick';
    box.hidden = !picked;
    for (const c of checks) { if (picked && c.value === agent) c.checked = true; c.disabled = locked || c.value === agent }
    const open = hosts.filter(h => !picked || checks.some(c => c.checked && c.value === h.id));
    home.innerHTML = '<option value="">不指定</option>' + open.map(h => `<option value="${esc(h.id)}">${esc(h.name)}</option>`).join('');
    const fixed = agent && !picked && known(agent);
    home.value = fixed ? agent : open.some(h => h.id === wanted) ? wanted : '';
    home.disabled = locked || !!fixed;
    scope.disabled = locked;
    target.querySelector('[data-note]').textContent = agent ? '它在「' + (hosts.find(h => h.id === agent)?.name || '已移除的设备') + '」上运行，这台始终可用。' :
      '读写文件和运行命令仍按「能力与权限」询问。';
  }
  const value = () => ({home_device:home.value || null,allowed_devices:allowed()});
  scope.onchange = box.onchange = () => { paint(); changed() };
  home.onchange = () => { wanted = home.value; changed() };
  paint();
  const saved = value();
  return {
    paint,
    lock(on) { locked = on; paint() },
    allowed: () => allowed().length ? allowed() : hosts.map(h => h.id),
    bad: () => scope.value === 'pick' && !allowed().length ? '至少选一台设备，或改成「我的全部设备」。' : '',
    change() { const next = value(); return sameJson(next, saved) && !(scope.value === 'pick' && !next.allowed_devices.length) ? undefined : next },
  };
}

const modeNames = {ask_every_time:'每一步都先问我',ask_for_risky:'有风险的先问我',autopilot_within_limits:'限额内自动做，不问',full_trust:'操作放权：做事不再问我'};
const modeNotes = {ask_every_time:'没有单独设成「允许」的动作都会先问你。',ask_for_risky:'读取、上网搜索和做记录直接进行；写文件、运行命令、对外发送、花钱、删除先问你。',
  autopilot_within_limits:'每天的花费和 GPU 时间到上限就停；安静时段不对外发送。',
  full_trust:'写文件、运行命令、对外发送、花钱、删除都不再问你，没有额度上限。下面单独设成「先问我」或「禁止」的动作仍然有效。内容审核是另一回事：草稿、提案、图解和题目照旧由你审。'};
// The classes the server asks about in the middle mode.
const riskyClasses = new Set(['files.write','device.exec','trigger.create','agent.elevate','external.send','spend','delete','share.outside_project']);
const policyClasses = ['read','web.read','memory.write','record.write','files.write','device.exec','agent.elevate','job.launch','job.move','trigger.create','external.send','share.outside_project','spend','delete'];
const flipHour = (time, sign) => { // The server keeps quiet hours in UTC.
  const [h, m] = time.split(':').map(Number), at = (h * 60 + m + sign * new Date().getTimezoneOffset() + 2880) % 1440;
  return String(Math.floor(at / 60)).padStart(2,'0') + ':' + String(at % 60).padStart(2,'0');
};
// Administrator rights: the owner is asked where they are needed, unless a rule for that device decides.
const adminNames = {'':'需要时问我',allow:'以后都允许',deny:'不允许'};
const adminWhy = {root:'客户端本身就以 root 运行，Bot 在这台上的命令都是管理员权限，这里关不掉',none:'这台设备的账号还不能免密提权，到「账号与设备」打开这台设备的「管理员」页看怎么开通',unsupported:'这种系统暂不支持',null:'客户端更新后才能使用'};
const isAdminRule = r => r.class === 'device.admin' && r.device && r.scope == null;

function policyPicker(target, bot, {labels, esc, changed, allowed}) {
  const mode = bot.permission_mode || {}, plain = r => r.class && r.scope == null && r.device == null && r.action == null && r.limit == null;
  const rules = mode.rules || [], special = rules.filter(r => !plain(r) && !isAdminRule(r)), admin = Object.fromEntries(rules.filter(isAdminRule).filter(r => adminNames[r.decision]).map(r => [r.device,r.decision])), general = {};
  const strict = ['allow','ask','deny'];
  for (const r of rules.filter(plain)) if (strict.indexOf(r.decision) > strict.indexOf(general[r.class])) general[r.class] = r.decision;
  const limits = mode.limits || {usd_per_day:5,gpu_hours_per_day:8,quiet_hours:null};
  const [from, to] = limits.quiet_hours ? limits.quiet_hours.map(t => flipHour(t,-1)) : ['23:00','07:00'];
  target.innerHTML = `<label class="v5f"><span>权限模式</span><select class="field" name="mode">${Object.entries(modeNames).map(([k, n]) => `<option value="${k}">${n}</option>`).join('')}</select><small class="muted" data-mode-note></small></label>
    <div class="v5row2" data-limits><label class="v5f"><span>每天最多花费（美元）</span><input class="field" name="usd" type="number" min="0" step="any" value="${esc(String(limits.usd_per_day))}"></label>
      <label class="v5f"><span>每天最多 GPU 小时</span><input class="field" name="gpu" type="number" min="0" step="any" value="${esc(String(limits.gpu_hours_per_day))}"></label>
      <label class="v5f"><span>安静时段从</span><input class="field" name="from" type="time" value="${from}"></label><label class="v5f"><span>到</span><input class="field" name="to" type="time" value="${to}"></label></div>
    <div class="v5f" data-admin hidden><span>管理员权限</span><div data-admin-rows></div><small class="muted">选「需要时问我」，它用到时会弹出请求。允许后，它能在那台设备上以 root 身份运行命令，包括删除系统文件和重启服务。操作放权不包含这一项。</small></div>
    <details class="v5f" data-classes><summary>逐项设置</summary>${policyClasses.map(k => `<label class="v5perm small"><span>${esc(labels[k] || k)}</span><select class="field" data-class="${k}"><option value=""></option><option value="allow">允许</option><option value="ask">先问我</option><option value="deny">禁止</option></select></label>`).join('')}
      ${special.length ? `<small class="muted">另有 ${special.length} 条针对项目、设备或科研动作的规则，照常保留。</small>` : ''}</details>`;
  const q = s => target.querySelector(s), select = q('[name=mode]'), rows = [...target.querySelectorAll('[data-class]')];
  select.value = Object.hasOwn(modeNames, mode.preset) ? mode.preset : 'ask_for_risky';
  for (const row of rows) row.value = general[row.dataset.class] || '';
  q('[data-classes]').open = Object.keys(general).length > 0;
  const paint = () => {
    q('[data-mode-note]').textContent = modeNotes[select.value];
    q('[data-limits]').hidden = select.value !== 'autopilot_within_limits';
    for (const row of rows) row.options[0].textContent = '按模式：' + (select.value === 'ask_every_time' || select.value === 'ask_for_risky' && riskyClasses.has(row.dataset.class) ? '先问我' : '允许');
  };
  const admins = () => Object.entries(admin).filter(([, decision]) => decision).sort().map(([device, decision]) => ({class:'device.admin',device,decision}));
  const value = () => {
    const chosen = rows.filter(r => r.value).map(r => ({class:r.dataset.class,decision:r.value}));
    return {preset:select.value,rules:[...special,...admins(),...chosen],
      ...(select.value === 'autopilot_within_limits' ? {limits:{usd_per_day:Number(q('[name=usd]').value),gpu_hours_per_day:Number(q('[name=gpu]').value),
        allowed_devices:allowed(),quiet_hours:[flipHour(q('[name=from]').value || '23:00',1),flipHour(q('[name=to]').value || '07:00',1)]}} : {})};
  };
  target.oninput = target.onchange = () => { paint(); changed() };
  paint();
  const saved = value();
  let locked = false;
  return {
    lock(on) { locked = on; for (const el of target.querySelectorAll('select,input')) el.disabled = on || 'fixed' in el.dataset },
    // The devices are read after the card is drawn.
    hosts(list) {
      const box = q('[data-admin]'), shown = list.filter(h => h.admin !== 'unsupported' || admin[h.id]);
      box.hidden = !shown.length;
      q('[data-admin-rows]').innerHTML = shown.map(h => { const fixed = h.admin === 'root'; return `<label class="v5perm small"><span>${esc(h.name)}${adminWhy[h.admin] ? `<small class="muted" style="display:block">${adminWhy[h.admin]}</small>` : ''}</span><select class="field" data-admin-of="${esc(h.id)}" ${fixed ? 'data-fixed disabled' : ''}>${fixed ? '<option>一直有</option>' : Object.entries(adminNames).map(([k, n]) => `<option value="${k}" ${k === (admin[h.id] || '') ? 'selected' : ''}>${n}</option>`).join('')}</select></label>` }).join('');
      if (locked) this.lock(true);
      box.onchange = e => { const id = e.target.dataset.adminOf; if (id) admin[id] = e.target.value };
    },
    bad() {
      if (select.value !== 'autopilot_within_limits') return '';
      if (['usd','gpu'].some(n => q(`[name=${n}]`).value === '' || !(Number(q(`[name=${n}]`).value) >= 0))) return '请填写每天的花费和 GPU 上限，可以是 0。';
      return q('[name=from]').value === q('[name=to]').value ? '安静时段的开始和结束不能相同。' : '';
    },
    // The limits name the devices too, so they follow a change of devices.
    change(moved) {
      const next = value(), rest = v => ({...v,limits:v.limits && {...v.limits,allowed_devices:null}});
      return sameJson(rest(next), rest(saved)) && !(moved && next.limits) ? undefined : next;
    },
  };
}

const toolGroups = [
  ['提问与任务',{ask_user:'向你提问','tasks.update':'更新任务进度'}],
  ['记忆与记录',{'memory.recall':'查记忆','memory.remember':'记住新内容','records.query':'查记录','records.get':'读记录','records.put':'写记录','refs.open':'打开引用'}],
  ['设备',{'devices.list':'查看设备','device.ls':'看目录','device.read':'读文件','device.write':'写文件','device.run':'运行命令','device.agent':'调用设备上的 Agent','device.copy':'设备之间复制文件','device.notes':'读设备档案','device.note':'写设备档案'}],
  ['实验',{'experiments.list':'列出实验','experiments.get':'看实验详情','experiments.compare':'对比实验','experiments.best':'找最好结果','experiments.curve':'看曲线'}],
  ['Bot 与群聊',{'bots.list':'查看 Bot','bots.create':'新建 Bot','bots.update':'修改 Bot','bots.handoff':'交接给其他 Bot','handoff.read':'读取交接附件','chats.list':'查看群聊','chats.create':'新建群聊','chats.update':'修改群聊'}],
  ['论文',{'paper.search':'找论文','paper.read':'读论文','paper.key_points':'读重点和批注','paper.mark':'标重点','paper.translate':'存译文'}],
  ['研究库',{'research.ideas':'列出想法','research.idea':'看想法','research.variant':'看变体','research.search':'搜研究库','research.read':'通读条目','research.backlinks':'查谁引用了它','research.codebase':'看代码库卡片','research.cite':'核对原句并引用','research.doc.draft':'起草文档','research.idea.create':'提议新想法','research.idea.update':'提议修改想法','research.variant.derive':'提议新变体','research.variant.update':'提议修改变体','research.finding.add':'提议新发现','research.finding.update':'提议修改发现','research.claim.update':'提议更新核验','research.queue':'看队列和余量','research.queue.plan':'规划实验资源','research.weekly':'看周报素材','research.weekly.write':'写周报','research.queue.submit':'提议排队','research.queue.reorder':'提议调整队列','research.run.stop':'提议停止运行','research.baseline.register':'提议登记基线','research.test_eval.request':'申请测试集评测','research.board.design':'提议看板设计','research.snapshot.create':'提议图表快照','bot.remind':'给自己设提醒'}],
  ['学习',{'learning.graph':'看知识图谱','learning.suggest':'提图谱建议','learning.chapter':'读章节','learning.section.write':'写小节','learning.question.write':'出题','learning.edit.suggest':'提修改建议','learning.visual.write':'做图解','learning.explain_from_known':'从已知讲解'}],
  ['日常',{'daily.capture':'记到收件箱','daily.inbox.list':'看收件箱','daily.calendar.list':'看日历','daily.todos.list':'看待办','daily.collection.query':'查表格'}],
];
function toolPicker(target, switches, {esc, changed}) {
  const known = new Set(toolGroups.flatMap(([, names]) => Object.keys(names)));
  const groups = [...toolGroups,['其他',Object.fromEntries(switches.filter(s => !known.has(s.name)).map(s => [s.name,s.name]))]]
    .map(([title, names]) => [title,Object.keys(names).map(n => switches.find(s => s.name === n)).filter(Boolean).map(s => ({...s,label:names[s.name]}))]).filter(([, list]) => list.length);
  target.innerHTML = groups.map(([title, list]) => `<fieldset class="v5tools"><legend>${title}<button type="button" class="link small" data-all></button></legend>${list.map(s =>
    `<label class="v5ck" title="${esc(s.name)}"><input type="checkbox" value="${esc(s.name)}" ${s.enabled ? 'checked' : ''}>${esc(s.label)}</label>`).join('')}</fieldset>`).join('');
  const checks = [...target.querySelectorAll('input')];
  const paint = () => { for (const f of target.querySelectorAll('fieldset')) f.querySelector('[data-all]').textContent = [...f.querySelectorAll('input')].every(i => i.checked) ? '全关' : '全开' };
  target.onclick = e => {
    const b = e.target.closest('[data-all]');
    if (!b || b.disabled) return;
    const list = [...b.closest('fieldset').querySelectorAll('input')], on = !list.every(i => i.checked);
    for (const i of list) i.checked = on;
    paint(); changed();
  };
  target.onchange = () => { paint(); changed() };
  paint();
  return {
    lock(on) { for (const el of target.querySelectorAll('input,button')) el.disabled = on },
    change() {
      const next = checks.filter(c => c.checked !== switches.find(s => s.name === c.value).enabled).map(c => [c.value,c.checked]);
      return next.length ? Object.fromEntries(next) : undefined;
    },
  };
}
