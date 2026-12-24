// Live version of the CC settings avatar card. Read a fresh revision on every open.
// Form controls never become a generic serialization of the Bot or its grants.
const tabs = [['ov','概况'], ['cap','能力与权限'], ['mem','记忆'], ['run','运行']];
const states = { active:'已启用', paused:'已暂停', degraded:'运行受限' };
const errors = {
  401:'登录身份已变更，请重新登录。',
  403:'当前会话无权执行此操作，请重新打开卡片。',
  404:'无法访问这个 Bot，请刷新工作面。',
  409:'其他窗口已修改此 Bot。请复制草稿，重新打开后核对。',
  422:'请检查名称和角色说明的格式及长度。',
};
let closePrevious;

async function verifyOwner(owner, active) {
  const response = await fetch('/v1/auth/session', {
    credentials:'same-origin', mode:'same-origin', redirect:'error', cache:'no-store',
  });
  const session = response.ok && await response.json();
  if (!active() || !session || session.user_id !== owner || session.mfa_pending ||
      typeof session.csrf_token !== 'string' || !session.csrf_token)
    throw Object.assign(new Error(), {status:401});
  return session.csrf_token;
}

const uuid = value => typeof value === 'string' && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(value);
const validTools = names => Array.isArray(names) && names.length <= 200 &&
  names.every(name => typeof name === 'string' && /^[A-Za-z0-9_.-]{1,128}$/.test(name)) &&
  new Set(names).size === names.length;
const sameTools = (a,b) => a.length === b.length && a.every(name => b.includes(name));
const connectorActions = new Set(['read','record.write','external.send','files.write','spend','delete']);

function grantsByConnector(rows, botId) {
  const grants = new Map();
  if (!Array.isArray(rows)) throw Error();
  for (const row of rows) {
    if (row?.bot_id !== botId || !uuid(row.grant_id) || !uuid(row.connector_id) ||
        grants.has(row.connector_id) || !validTools(row.tools)) throw Error();
    grants.set(row.connector_id, row);
  }
  return grants;
}

function placedOn(bot, device) {
  const devices=bot.allowed_devices;
  return uuid(device) && Array.isArray(devices) &&
    (devices.length ? devices.includes(device) : bot.home_device===device);
}

function canBindTools(bot, target) {
  if (target && !placedOn(bot,target)) return false;
  const runtime = bot.runtime;
  if (runtime?.kind === 'native') return true;
  return ['acp','local_agent'].includes(runtime?.kind) && placedOn(bot,runtime.device_id);
}

function renderGrants(target, bot, spaces, catalog, rows) {
  const grants = grantsByConnector(rows, bot.id);
  const member = new Set(spaces.filter(w=>w.bot_ids.includes(bot.id)).map(w=>w.id));
  const supported = canBindTools(bot);
  const groups = [], seen = new Set(), content = document.createDocumentFragment();
  if (!Array.isArray(catalog?.items)) throw Error();
  for (const item of catalog.items) {
    if (!uuid(item?.id) || seen.has(item.id) || typeof item.name !== 'string' ||
        !Number.isSafeInteger(item.version) || item.version < 1 || !Array.isArray(item.workspaces) ||
        !item.workspaces.every(uuid) || !validTools(item.tools.map(t=>t.name))) throw Error();
    seen.add(item.id);
    const prior = grants.get(item.id);
    const local = item.transport==='device_stdio';
    const available = supported && item.status === 'ok' &&
      (item.transport==='http' || (local && placedOn(bot,item.device_id))) &&
      item.workspaces.some(id=>member.has(id));
    const names = available ? item.tools.map(t=>t.name).filter(name => {
      const p = Object.hasOwn(item.tool_policy, name) && item.tool_policy[name];
      return p?.enabled === true && connectorActions.has(p.action_class) && [null,'allow','ask'].includes(p.decision ?? null);
    }) : [];
    if (!prior && !names.length) continue;
    const block = document.createElement('div');
    block.className = 'v5tags';
    const caption = document.createElement('span');
    caption.className = 'small muted';
    caption.textContent = item.name + (local ? ' · 设备 stdio' : '');
    block.append(caption);
    function option(text, checked) {
      const label = document.createElement('label'), input = document.createElement('input');
      label.className = 'v5ck';
      input.type = 'checkbox';
      input.checked = checked;
      input.setAttribute('aria-label', item.name + ' · ' + text);
      label.append(input, text);
      block.append(label);
      return input;
    }
    // Preserve broad or inactive grants exactly until the owner explicitly clears them.
    const legacy = prior && (!prior.tools.length || prior.tools.some(name=>!names.includes(name)));
    const keep = legacy && option(prior.tools.length ? '保留原授权（含不可用工具）' : '全部（含后续启用）', true);
    const choices = names.map(name=>({name, input:option(name, !legacy && prior?.tools.includes(name))}));
    groups.push({
      lock(value) {
        if (keep) keep.disabled = value;
        for (const {input} of choices) input.disabled = value || !!keep?.checked;
      },
      change() {
        if (keep?.checked) return null;
        const tools = choices.filter(c=>c.input.checked).map(c=>c.name);
        if (!legacy && sameTools(prior?.tools || [],tools)) return null;
        return {id:item.id, version:item.version, previous:prior?.grant_id, tools, target:local?item.device_id:null};
      },
    });
    content.append(block);
  }
  if ([...grants.keys()].some(id=>!seen.has(id))) throw Error();
  target.replaceChildren(content);
  if (!groups.length) target.textContent = supported ? '暂无同一工作面内已启用的外部工具' : '运行它的设备还没有允许外部工具';
  return groups;
}

async function writeGrant(API, path, botId, change) {
  const {id, version, previous, tools} = change;
  const base = path + '/connectors', url = base + '/' + id;
  let saved;
  if (tools.length) {
    const result = await API.req('PUT', url, {connector_version:version, tools, if_grant_id:previous});
    saved = grantsByConnector([result],botId).get(id);
    if (!saved || saved.grant_id === previous || !sameTools(saved.tools,tools)) throw Error();
  } else {
    // An empty PUT means every present and future enabled tool. Always revoke by ID.
    if (!previous || await API.req('DELETE', url + '?if_grant_id=' + previous) !== null) throw Error();
  }
  const actual = grantsByConnector(await API.get(base),botId).get(id);
  if (actual?.grant_id !== saved?.grant_id || (actual && !sameTools(actual.tools,tools))) throw Error();
}

// Bot notify rules map event kind -> priority -> channel types. The card edits the common
// case, one set of channels for everything, and leaves hand-written rules alone.
const contactKinds = ['task.done','task.failed','task.waiting','message.question','approval.requested',
  'memory.question','workflow.notice','research.notice','learning.exam.due','review.done','review.redone','review.redo_failed','learning.plan.ready','trigger.disabled'];
const contactLevels = ['normal','high','urgent'];
const transportNames = {email:'电子邮件',web_push:'浏览器推送',telegram:'Telegram',qq:'QQ',webhook:'Webhook'};
function readContact(notify) {
  if (!notify || !Object.keys(notify).length) return null;
  if (Object.keys(notify).length !== contactKinds.length) return 'custom';
  const lists = contactKinds.flatMap(kind => contactLevels.map(level => notify[kind]?.[level]));
  if (!lists.every(list => Array.isArray(list) && list.includes('in_app') && list.includes('digest'))) return 'custom';
  const plain = lists.map(list => list.filter(c => Object.hasOwn(transportNames,c)).sort().join());
  return plain.every(value => value === plain[0]) ? plain[0].split(',').filter(Boolean) : 'custom';
}
const writeContact = chosen => !chosen ? {} : Object.fromEntries(contactKinds.map(kind =>
  [kind, Object.fromEntries(contactLevels.map(level => [level, ['in_app','digest',...chosen]]))]));
function contactPicker(target, bot, reply, changed) {
  const saved = readContact(bot.notify);
  const verified = (Array.isArray(reply?.items) ? reply.items : []).filter(c => c.verified_at && Object.hasOwn(transportNames,c.kind));
  const kinds = [...new Set([...verified.map(c => c.kind), ...(Array.isArray(saved) ? saved : [])])];
  target.innerHTML = `<select class="field" name="contact" aria-label="能联系你的通道">
    <option value="all">沿用你的通道设置</option><option value="pick">只用选中的通道</option>
    ${saved === 'custom' ? '<option value="custom">保留现有的自定义规则</option>' : ''}</select>
    <div class="v5tags" data-contact-kinds>${kinds.map(kind => `<label class="v5ck"><input type="checkbox" value="${kind}">${transportNames[kind]}</label>`).join('')}</div>
    <small class="muted" data-contact-note></small>`;
  const mode = target.querySelector('select'), box = target.querySelector('[data-contact-kinds]');
  mode.value = saved === 'custom' ? 'custom' : saved ? 'pick' : 'all';
  for (const input of box.querySelectorAll('input')) input.checked = Array.isArray(saved) && saved.includes(input.value);
  const value = () => mode.value === 'custom' ? 'custom' : mode.value === 'all' ? null :
    [...box.querySelectorAll('input:checked')].map(i => i.value).sort();
  const paint = () => {
    box.hidden = mode.value !== 'pick';
    target.querySelector('[data-contact-note]').textContent = mode.value !== 'pick' ? '' :
      !kinds.length ? '还没有已验证的通道，可在「设置 › 通道」里添加。' :
      value().length ? '收件箱和摘要照常保留。' : '不选通道时，这个 Bot 的消息只留在收件箱。';
  };
  target.onchange = () => {paint();changed()};
  paint();
  return {
    lock(on) {for (const el of target.querySelectorAll('select,input')) el.disabled = on},
    change() {
      const next = value();
      return next === 'custom' || JSON.stringify(next) === JSON.stringify(saved) ? undefined : writeContact(next);
    },
  };
}

// Fields the server answers in another form than they were sent.
const kept = {
  executor:(bot, chosen) => ranAs(bot.runtime, chosen),
  placement:(bot, chosen) => (bot.home_device || null) === chosen.home_device && sameJson(bot.allowed_devices, chosen.allowed_devices),
  permission_mode:(bot, chosen) => bot.permission_mode?.preset === chosen.preset && bot.permission_mode.rules?.length === chosen.rules.length,
  tool_switches:(bot, chosen) => Array.isArray(bot.tools) && Object.entries(chosen).every(([name, on]) => !bot.tools.includes((on ? '-' : '') + name)),
};
const ranAs = (runtime, chosen) => chosen.kind === 'native' ? runtime?.kind === 'native' :
  ['device_id','agent','model','effort'].every(k => (runtime?.[k] || '') === (chosen[k] || '')) && runtime.kind === 'acp';

function fields(bot, esc) {
  const runtime = bot.runtime?.kind === 'acp' ? agentName(bot.runtime.agent || '') : '内置模型';
  const part = key => `<div data-preview="${key}" class="v5f small" style="overflow-wrap:anywhere">正在读取…</div>`;
  return `<div data-section="ov" role="tabpanel" class="v5pb">
    <label class="v5f"><span>名称</span><input class="field" name="name" required autocomplete="off"></label>
    <label class="v5f"><span>角色说明</span><textarea name="instructions" class="kta" rows="2"></textarea></label>
    <label class="v5f"><span>说话风格</span><input class="field" name="style" maxlength="500" placeholder="例如：先说结论，少用术语" autocomplete="off"></label>
    <label class="v5f"><span>执行方式</span><select class="field" data-execution disabled><option>${esc(runtime)}</option></select></label>
    ${executionFields}
    <div class="v5f" data-devices role="status"><span>设备</span><div class="small">正在读取…</div></div>
    <div class="v5f"><span>工作面</span>${part('memberships')}</div>
    <div class="v5f"><span>能联系你的通道</span><div data-channels class="small" role="status">正在读取…</div></div>
  </div>
  <div data-section="cap" role="tabpanel" class="v5pb" hidden>
    <div class="v5sec" data-policy></div>
    <div class="v5f"><span>内置工具</span><div class="v5sec" data-tools><div class="small" role="status">正在读取…</div></div><small class="muted" data-tools-note></small></div>
    <div class="v5f"><span>技能</span>${part('mounted')}</div>
    <div class="v5f"><span>外部工具</span><div data-grants class="small" role="status">正在读取…</div></div>
    <details class="v5f"><summary>外部工具范围预览</summary>${part('routes')}</details>
  </div>
  <div data-section="mem" role="tabpanel" class="v5pb" hidden>
    ${part('recall')}
  </div>
  <div data-section="run" role="tabpanel" class="v5pb" hidden>
    <div class="v5f"><span>运行状态</span>${states[bot.status] || '未知'}</div>
    ${part('run')}
  </div>`;
}

export function openBotEditor(ctx) {
  const {anchor, key, id, owner, LIVE, API, ic, av, esc, available, canChat} = ctx;
  closePrevious?.();
  document.getElementById('botpop')?.remove();
  const root = document.createElement('div');
  root.id = 'botpop';
  root.setAttribute('role', 'dialog');
  root.setAttribute('aria-label', 'Bot 详情');
  root.innerHTML = `<div class="v5ph">${av(key)}<div class="v5name"><b>Bot 详情</b><span class="small muted"></span></div>
    <span data-activity-badge></span>
    <button class="iconbtn sm" type="button" aria-label="关闭" data-close>${ic('x',15)}</button></div>
    <div data-body></div><div class="small" data-message role="status">正在读取…</div>`;
  document.body.append(root);
  const q = selector => root.querySelector(selector);
  const active = () => root.isConnected && available();
  const bounds = anchor.getBoundingClientRect();
  function place() {
    const w = Math.min(420, innerWidth - 16);
    root.style.width = w + 'px';
    root.style.left = Math.max(8, bounds.right + 8 + w <= innerWidth - 8 ?
      bounds.right + 8 : Math.min(innerWidth - w - 8, bounds.left - w - 8)) + 'px';
    root.style.top = Math.max(8, Math.min(bounds.top, innerHeight - root.offsetHeight - 8)) + 'px';
  }
  function close() {
    root.remove();
    window.removeEventListener('keydown', escape, true);
    window.removeEventListener('click', outside, true);
    window.removeEventListener('resize', place);
    window.removeEventListener('pagehide', close);
    document.removeEventListener('visibilitychange', visibility);
    if (closePrevious === close) closePrevious = null;
  }
  function dismiss() {
    close();
    anchor.closest('button')?.focus({preventScroll:true});
  }
  let asking = false;
  function escape(event) {
    if (asking) return;
    if (event.key !== 'Escape' || event.isComposing) return;
    event.stopImmediatePropagation();
    event.preventDefault();
    dismiss();
  }
  function outside(event) { if (!asking && !root.contains(event.target)) close() }
  async function visibility() {
    if (document.hidden) {root.style.display='none';return}
    try {
      await verifyOwner(owner,active);
      if (active() && !document.hidden) {root.style.display='';place()}
    } catch {close()}
  }
  document.addEventListener('visibilitychange',visibility);
  closePrevious = close;
  window.addEventListener('keydown', escape, true);
  window.addEventListener('click', outside, true);
  window.addEventListener('resize', place);
  window.addEventListener('pagehide', close);
  q('[data-close]').onclick = dismiss;
  place();
  q('[data-close]').focus({preventScroll:true});
  const message = text => { q('[data-message]').textContent = text; place() };
  // A change that needs a recent password asks for it once; the card stays open behind the question.
  async function withPassword(run) {
    try { return await run() } catch (err) {
      if (err.code !== 'step_up_required') throw err;
      asking = true;
      // The question sits under this card in the page's layers.
      root.style.visibility = 'hidden';
      try { if (!await ctx.stepUp()) throw Object.assign(new Error(), {cancelled:true}) }
      finally { root.style.visibility = ''; setTimeout(() => { asking = false }) }
      LIVE.csrf = await verifyOwner(owner, active);
      return run();
    }
  }
  const path = '/v1/bots/' + id;
  const valid = b => b?.id === id && Number.isSafeInteger(b.version) && b.version >= 1 &&
    typeof b.name === 'string' && typeof b.instructions === 'string';

  async function read() {
    try {
      await verifyOwner(owner, active);
      if (!active()) return close();
      const bot = await API.get(path);
      await verifyOwner(owner,active);
      if (!active()) return close();
      if (!valid(bot)) throw Error();
      show(bot);
    } catch (err) {
      if (root.isConnected) message(errors[err.status] || '读取失败，请重新打开卡片。');
    }
  }

  function show(bot) {
    q('.v5name b').textContent = bot.name;
    q('.v5name .small').textContent = states[bot.status] || '未知';
    root.setAttribute('aria-label', bot.name + ' 详情');
    const paused = bot.status === 'paused';
    q('[data-body]').innerHTML = `<div class="mtabs v5tabs" role="tablist">
      ${tabs.map(([t,label]) => `<button role="tab" aria-selected="${t === 'ov'}" data-tab="${t}">${label}</button>`).join('')}
      </div>${fields(bot, esc)}`;
    root.insertAdjacentHTML('beforeend', `<div class="v5pf">
      <button class="btn sm2" data-status>${paused ? '恢复' : '暂停'}</button>
      <button class="btn sm2" data-chat>${ic('chat',13)} 对话</button>
      <button class="btn primary sm2" data-save disabled>保存</button></div>`);
    const name = q('[name=name]'), instructions = q('[name=instructions]'), style = q('[name=style]');
    const save = q('[data-save]'), status = q('[data-status]'), chat = q('[data-chat]');
    name.value = bot.name;
    instructions.value = bot.instructions;
    // The DOM normalizes CRLF and strips line breaks from single-line controls.
    style.value = bot.style || '';
    const original = {name:name.value, instructions:instructions.value, style:style.value};
    let busy = false, locked = false, requested = false, groups = [];
    const grantBox = q('[data-grants]');
    const pendingGrants = () => groups.map(group=>group.change()).filter(Boolean);
    let scopes;
    async function loadPreview() {
      try {
        const report=await API.get(path+'/capabilities');
        await verifyOwner(owner,active);
        if (!active()) return;
        const view=capabilitySections(report,bot,owner,esc);
        scopes=report.workspaces.map(w=>({id:w.id,bot_ids:[bot.id]}));
        if (report.automation_count>0)
          q('[data-activity-badge]').innerHTML=`<span class="abadge" title="已启用触发器与自提醒"><i>${ic('grid',10)}${report.automation_count}</i></span>`;
        if (!runs) q('[data-execution]').options[0].textContent=q('[data-execution]').title=view.execution;
        if (report.switches?.length) tools=toolPicker(q('[data-tools]'),report.switches,{esc,changed:edited});
        else q('[data-tools]').textContent='工具暂时读取不到，请重新打开卡片。';
        if (report.executor.kind==='local_agent') q('[data-tools-note]').textContent='它由设备上的 Agent 运行，在那台设备上用自带的工具。下面的工具和内置 Bot 相同：在其他设备上写文件、运行命令前会先问你，不想给的可以关掉。';
        for (const node of root.querySelectorAll('[data-preview]')) node.innerHTML=view[node.dataset.preview];
        const memory=q('[data-private-memory]');
        if (memory) memory.onclick=async()=>{
          if (memory.disabled || busy || !active()) return;
          try {
            await verifyOwner(owner,active);
            if (!active() || busy || memory.disabled) return;
            close();
            ctx.openMemory(bot);
          } catch {close();ctx.toast(errors[401])}
        };
      } catch (err) {
        if (!active()) return;
        if (err.status===401) {close();ctx.toast(errors[401]);return}
        if ([403,404,409].includes(err.status)) locked=true;
        const seen=new Set();
        for (const node of root.querySelectorAll('[data-preview]')) {
          const panel=node.closest('[data-section]');
          node.textContent=seen.has(panel)?'':errors[err.status] || '详情暂不可用，请重新打开。';
          seen.add(panel);
        }
      }
      controls();
      place();
    }
    let runs=null, hosts=null, tools=null;
    const edited=()=>{if(active()){controls();place()}};
    const policy=policyPicker(q('[data-policy]'),bot,{labels:actionLabels,esc,changed:edited,
      allowed:()=>hosts?.allowed() || bot.permission_mode?.limits?.allowed_devices || []});
    async function loadHosts() {
      const found=await ownHosts(API);
      if (!active() || !q('[data-execution]')) return;
      runs=executionPicker(q('[data-section=ov]'),bot,found,{API,esc,changed(){hosts?.paint?.();edited()}});
      policy.hosts(found.hosts);
      hosts=devicePicker(q('[data-devices]'),bot,found,{esc,changed:edited,runsOn:()=>runs.device()});
      controls();
      place();
    }
    const preview=loadPreview();
    void preview.then(()=>{if (active() && !locked) void loadHosts()});
    let contact=null;
    void (async()=>{
      let reply=null;
      try {reply=await API.get('/v1/notification-channels')} catch {}
      const target=q('[data-channels]');
      if (!active() || !target) return;
      if (!reply) {target.textContent='通道暂时读取不到，请重新打开卡片。';return}
      contact=contactPicker(target,bot,reply,()=>{controls();place()});
      controls();
      place();
    })();
    let activityRequested=false;
    async function loadActivity() {
      activityRequested=true;
      await preview;
      const area=q('[data-activity]');
      if (!area || !active() || locked) return;
      try {
        await verifyOwner(owner,active);
        if (!active()) return;
        const response=await API.get('/v1/automation/overview');
        await verifyOwner(owner,active);
        if (!active() || locked) return;
        const {badge,items}=ctx.automation(response);
        area.innerHTML=scheduledRows(items,esc);
        q('[data-activity-badge]').innerHTML=badge;
      } catch (err) {
        if (!active()) return;
        if (err.status===401) {close();ctx.toast(errors[401]);return}
        const label=document.createElement('div');
        label.className='small muted';
        label.textContent='自动化明细暂不可用。';
        area.append(label);
      }
      place();
    }
    async function loadGrants() {
      requested = true;
      try {
        await verifyOwner(owner,active);
        if (!active()) return;
        const [catalog, rows] = await Promise.all([API.get('/v1/connectors'), API.get(path + '/connectors'),preview]);
        await verifyOwner(owner,active);
        if (!active()) return;
        // A failed preview still permits revocation, never additions from cached memberships.
        groups = renderGrants(grantBox, bot, scopes ?? [], catalog, rows);
        if (!scopes && !groups.length) grantBox.textContent='工作面范围无法确认，暂不能新增授权。';
        controls();
      } catch (err) {
        if (!active()) return;
        if (err.status === 401) { close(); ctx.toast(errors[401]); return }
        grantBox.textContent = '无法读取授权，请重新打开卡片。';
      }
      place();
    }
    grantBox.onchange = () => { controls(); place() };
    function changes() {
      const patch = {version:bot.version};
      if (name.value !== original.name && name.value.trim() !== bot.name) patch.name = name.value.trim();
      if (instructions.value !== original.instructions) patch.instructions = instructions.value;
      if (style.value.trim() !== original.style) patch.style = style.value.trim();
      const notify = contact?.change();
      if (notify) patch.notify = notify;
      const executor = runs?.change();
      if (executor) patch.executor = executor;
      const placement = hosts?.change(), mode = policy?.change(!!placement), switches = tools?.change();
      if (placement) patch.placement = placement;
      if (mode) patch.permission_mode = mode;
      if (switches) patch.tool_switches = switches;
      return patch;
    }
    function controls() {
      const dirty = Object.keys(changes()).length > 1 || pendingGrants().length > 0;
      for (const group of groups) group.lock(busy || locked);
      save.disabled = busy || locked || !dirty;
      status.disabled = busy || locked || dirty || !['active','paused'].includes(bot.status);
      const memory=q('[data-private-memory]');
      if (memory) {
        memory.disabled=busy || locked || dirty;
        memory.title=dirty?'请先保存改动':'查看这个 Bot 的私有记忆';
      }
      chat.disabled = busy || locked || !canChat();
      name.readOnly = instructions.readOnly = style.readOnly = busy || locked;
      contact?.lock(busy || locked);
      for (const part of [runs,hosts,policy,tools]) part?.lock(busy || locked);
    }
    function select(tab) {
      if (tab === 'cap' && !requested) void loadGrants();
      if (tab === 'run' && !activityRequested) void loadActivity();
      for (const button of root.querySelectorAll('[data-tab]'))
        button.setAttribute('aria-selected', String(button.dataset.tab === tab));
      for (const panel of root.querySelectorAll('[data-section]')) panel.hidden = panel.dataset.section !== tab;
      place();
    }
    for (const button of root.querySelectorAll('[data-tab]')) button.onclick = () => select(button.dataset.tab);
    chat.onclick = () => {
      if (!active() || !canChat()) return;
      close();
      ctx.chat();
    };
    name.oninput = instructions.oninput = style.oninput = () => {
      if (!locked && !busy) message('');
      controls();
    };
    save.onclick = () => submit('edit');
    status.onclick = () => submit(paused ? 'resume' : 'pause');
    controls();
    message('');

    async function submit(action) {
      const edit = action === 'edit';
      if (busy || locked || (edit ? save : status).disabled) return;
      if (!active()) return close();
      const patch = changes();
      const profile = edit && Object.keys(patch).length > 1;
      const updates = edit ? pendingGrants().sort((a,b)=>a.tools.length-b.tools.length) : [];
      if (profile && (!name.value.trim() || [...name.value.trim()].length > 80 || [...instructions.value].length > 20000)) {
        select('ov');
        return message('名称需为 1 至 80 个字符，角色说明最多 20000 个字符。');
      }
      const wrong = patch.executor && runs.bad() || patch.placement && hosts.bad();
      if (wrong) { select('ov'); return message(wrong) }
      if (patch.permission_mode && policy.bad()) { select('cap'); return message(policy.bad()) }
      busy = true;
      controls();
      message('正在保存…');
      let confirmed = 0;
      try {
        for (const change of updates) {
          // A new selection must not silently follow an edit to a different role or executor.
          // Revocations remain available even when the old role has changed.
          if (change.tools.length) {
            await verifyOwner(owner, active);
            const latest = await API.get(path);
            if (!valid(latest) || latest.version !== bot.version || !canBindTools(latest,change.target))
              throw Object.assign(new Error(), {status:409});
          }
          LIVE.csrf = await verifyOwner(owner, active);
          if (!active()) return close();
          await writeGrant(API, path, id, change);
          confirmed++;
        }
        if (profile || !edit) {
          LIVE.csrf = await verifyOwner(owner, active);
          if (!active()) return close();
          const result = edit ? await withPassword(() => API.patch(path, patch)) : await API.post(path + '/' + action);
          if (!valid(result) || result.version <= bot.version ||
              (edit && Object.keys(patch).some(k => k !== 'version' && (k === 'notify' ?
                JSON.stringify(readContact(result.notify)) !== JSON.stringify(readContact(patch.notify)) :
                kept[k] ? !kept[k](result, patch[k]) : result[k] !== patch[k]))) ||
              (!edit && result.status !== (paused ? 'active' : 'paused'))) throw Error();
        }
      } catch (err) {
        if (!root.isConnected) return;
        if (err.cancelled || err.offline) {
          busy = false;
          controls();
          return message(err.cancelled ? '没有保存：需要先确认密码。' : '网络不通，请重试。');
        }
        if (!active() || err.status === 401) {
          close();
          ctx.toast(errors[401]);
          return;
        }
        busy = false;
        locked = updates.length > 0 || [403,404,409].includes(err.status);
        controls();
        if (updates.length) {
          const prefix = confirmed ? '已核对 ' + confirmed + ' 项授权。' : '';
          const reason = err.status === 409 ? 'Bot 或授权已变更' : '未能确认全部更改';
          message(prefix + reason + '，请复制草稿，重新打开卡片核对。');
          return;
        }
        message(errors[err.status] || '无法确认保存结果，请重新打开核对。');
        return;
      }
      if (root.isConnected) close();
      if (LIVE.uid !== owner || !LIVE.on) return;
      try {
        await ctx.reloadWorkspaces();
        if (LIVE.uid === owner) ctx.toast(edit ? '已保存' : paused ? '已恢复' : '已暂停');
      } catch {
        if (LIVE.uid === owner) ctx.toast('已保存，工作面刷新失败，请刷新页面。');
      }
    }
  }
  void read();
}
