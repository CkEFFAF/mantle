// Live version of the CC settings avatar card. Read a fresh revision on every open.
// Form controls never become a generic serialization of the Bot or its grants.
const tabs = [['ov','概况'], ['cap','能力与权限'], ['mem','记忆'], ['run','运行']];
const states = { active:'已启用', paused:'已暂停', degraded:'运行受限' };
const policies = {
  ask_every_time:'每次询问', ask_for_risky:'高风险操作询问',
  autopilot_within_limits:'限额内自动执行', custom:'自定义',
};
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

function fields(bot, spaces, esc) {
  const runtime = bot.runtime?.kind === 'acp' ? '本机 Agent · ' + bot.runtime.agent : '内置模型';
  const members = spaces.filter(w => w.bot_ids.includes(bot.id));
  const counts = members.flatMap(w => (w.bots || []).filter(b => b.bot_id === bot.id)
    .map(b => ({title:w.title || w.key, pending:b.pending, running:b.running})));
  const tags = (items, empty) => items.map(item => `<span class="pill2">${esc(item)}</span>`).join('') ||
    `<span class="small muted">${empty}</span>`;
  return `<div data-section="ov" role="tabpanel" class="v5pb">
    <label class="v5f"><span>名称</span><input class="field" name="name" required autocomplete="off"></label>
    <label class="v5f"><span>角色说明</span><textarea name="instructions" class="kta" rows="2"></textarea></label>
    <div class="v5row2">
      <label class="v5f"><span>执行方式</span><input class="field" disabled value="${esc(runtime)}"></label>
      <label class="v5f"><span>说话风格</span><input class="field" disabled placeholder="待定"></label>
    </div>
    <div class="v5f"><span>工作面</span><div class="v5tags">${tags(members.map(w => w.title || w.key), '未加入工作面')}</div></div>
    <div class="v5f"><span>能联系你的通道</span><div class="small muted">单独通道设置待定</div></div>
  </div>
  <div data-section="cap" role="tabpanel" class="v5pb" hidden>
    <div class="v5f"><span>工具</span><div class="v5tags">${tags(bot.tools || [], '未配置工具')}</div></div>
    <div class="v5f"><span>技能</span><div class="v5tags">${tags((bot.skills || []).map(s => s.builtin || '个人技能'), '未挂载技能')}</div></div>
    <div class="v5f"><span>权限模式</span>${policies[bot.permission_mode?.preset] || '待确认'}</div>
  </div>
  <div data-section="mem" role="tabpanel" class="v5pb" hidden>
    <div class="v5f"><span>能读的记忆</span>请在「记忆」中查看每条记忆的可读范围和审批状态。</div>
  </div>
  <div data-section="run" role="tabpanel" class="v5pb" hidden>
    <div class="v5f"><span>运行状态</span>${states[bot.status] || '未知'}</div>
    ${counts.map(b => `<div class="v5perm small"><span>${esc(b.title)}</span>
      <span>待处理 ${esc(b.pending)} · 运行中 ${esc(b.running)}</span></div>`).join('')}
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
    if (closePrevious === close) closePrevious = null;
  }
  function dismiss() {
    close();
    anchor.closest('button')?.focus({preventScroll:true});
  }
  function escape(event) {
    if (event.key !== 'Escape' || event.isComposing) return;
    event.stopImmediatePropagation();
    event.preventDefault();
    dismiss();
  }
  function outside(event) { if (!root.contains(event.target)) close() }
  closePrevious = close;
  window.addEventListener('keydown', escape, true);
  window.addEventListener('click', outside, true);
  window.addEventListener('resize', place);
  window.addEventListener('pagehide', close);
  q('[data-close]').onclick = dismiss;
  place();
  q('[data-close]').focus({preventScroll:true});
  const message = text => { q('[data-message]').textContent = text; place() };
  const path = '/v1/bots/' + id;
  const valid = b => b?.id === id && Number.isSafeInteger(b.version) && b.version >= 1 &&
    typeof b.name === 'string' && typeof b.instructions === 'string';

  async function read() {
    try {
      await verifyOwner(owner, active);
      if (!active()) return close();
      const bot = await API.get(path);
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
      </div>${fields(bot, Object.values(LIVE.spaces || {}), esc)}`;
    root.insertAdjacentHTML('beforeend', `<div class="v5pf">
      <button class="btn sm2" data-status>${paused ? '恢复' : '暂停'}</button>
      <button class="btn sm2" data-chat>${ic('chat',13)} 对话</button>
      <button class="btn primary sm2" data-save disabled>保存</button></div>`);
    const name = q('[name=name]'), instructions = q('[name=instructions]');
    const save = q('[data-save]'), status = q('[data-status]'), chat = q('[data-chat]');
    name.value = bot.name;
    instructions.value = bot.instructions;
    // The DOM normalizes CRLF and strips line breaks from single-line controls.
    const original = {name:name.value, instructions:instructions.value};
    let busy = false, locked = false;
    function changes() {
      const patch = {version:bot.version};
      if (name.value !== original.name && name.value.trim() !== bot.name) patch.name = name.value.trim();
      if (instructions.value !== original.instructions) patch.instructions = instructions.value;
      return patch;
    }
    function controls() {
      const dirty = Object.keys(changes()).length > 1;
      save.disabled = busy || locked || !dirty;
      status.disabled = busy || locked || dirty || !['active','paused'].includes(bot.status);
      chat.disabled = busy || locked || !canChat();
      name.readOnly = instructions.readOnly = busy || locked;
    }
    function select(tab) {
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
    name.oninput = instructions.oninput = () => {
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
      if (edit && (!name.value.trim() || [...name.value.trim()].length > 80 || [...instructions.value].length > 20000)) {
        select('ov');
        return message('名称需为 1 至 80 个字符，角色说明最多 20000 个字符。');
      }
      busy = true;
      controls();
      message('正在保存…');
      try {
        const token = await verifyOwner(owner, active);
        if (!active()) return close();
        LIVE.csrf = token;
        const result = edit ? await API.patch(path, patch) : await API.post(path + '/' + action);
        if (!valid(result) || result.version <= bot.version ||
            (edit && Object.keys(patch).some(k => k !== 'version' && result[k] !== patch[k])) ||
            (!edit && result.status !== (paused ? 'active' : 'paused'))) throw Error();
      } catch (err) {
        if (!root.isConnected) return;
        if (!active() || err.status === 401) {
          close();
          ctx.toast(errors[401]);
          return;
        }
        busy = false;
        locked = [403,404,409].includes(err.status);
        controls();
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
