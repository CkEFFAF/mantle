/* Settings → Research → Bot. Use the selected project's actual roster and the
 * existing automation tab. Neither a UI badge nor a saved grant schedules a job. */
const reminderLabels = {pending:'待确认',scheduled:'已安排',cancelled:'已取消',dispatched:'已派发',
  budget_exceeded:'唤醒预算不足',failed:'唤醒失败'};
const reminderPath = '/v1/research/reminders';
const reminderRefresh = '<button class="btn sm2" data-reminder-refresh>刷新</button>';
const reminderNative = b => b.executor?.kind==='native' && (!b.runtime || b.runtime.kind==='native');
const projectBotAvatar = (b,sm=false) =>
  `<span class="av accent${sm?' sm':''}">${esc([...b.name.trim()][0]||'B')}</span>`;
const projectBotMode = b => reminderNative(b)?'内置模型 · '+esc(b.model_profiles?.chat?.[0]?.model || '默认'):
  ['local_agent','acp'].includes(b.executor?.kind)?'本地代理':'执行方式未知';
const projectBotStatus = b => ({active:'可用',paused:'已暂停',degraded:'受限'})[b.status];

function projectBotDetail(b,tab,project) {
  const tabs = [['basic','基本'],['ability','能力'],['perm','权限'],['mem','记忆'],['chan','通道'],['auto','自动化'],['runs','运行记录']];
  const heading = `<button class="link small" data-act="botBack">← 全部 Bot</button>
    <div class="bdh">${projectBotAvatar(b)}<div style="flex:1"><h2 style="margin:0">${esc(b.name)}</h2>
    <span class="small muted">${project} · ${projectBotStatus(b)}</span></div>${automationSlot('research','bot',b.id)}${reminderRefresh}</div>
    <div class="mtabs" role="tablist">${tabs.map(([k,label])=>`<button role="tab" aria-selected="${tab===k}"
      data-act="botTab" data-t="${k}" ${['mem','chan'].includes(k)?'disabled title="尚未接入"':''}>${label}</button>`).join('')}</div>`;
  let body;
  if (tab==='basic') {
    body = `<div class="bform">${srow('角色','',esc(b.role || '—'))}${srow('执行方式','',projectBotMode(b))}
      ${srow('所在项目','',project)}</div>`;
  } else if (tab==='ability') {
    const skills = (b.skills||[]).map(s=>s.builtin || s.skill_id);
    body = srow('工具','',esc(b.tools.join('、') || '—'))+srow('技能','',esc(skills.join('、') || '—'));
  } else if (tab==='perm') {
    const labels = b.tools.map(t=>researchProposals.get(t)?.label).filter(Boolean);
    body = srow('科研提案','实际调用还需通过权限检查。可在 Bot 管理中调整。',esc(labels.join('、') || '无'));
  } else if (reminderNative(b)) {
    body = '<div data-live-reminders>正在读取自提醒…</div>';
  } else body = '<p class="muted">仅内置模型 Bot 支持科研自提醒。</p>';
  return heading+`<div class="mtb" style="overflow-wrap:anywhere">${body}</div>`;
}

function reminderRows(rows,scope,bot) {
  if (!Array.isArray(rows) || rows.length>100) throw new Error();
  const items = new Map();
  for (const r of rows) {
    if (!researchId(r?.id) || items.has(r.id) || r.scope_id!==scope || r.bot_id!==bot ||
        !researchId(r.run_id) || !Number.isSafeInteger(r.version) || r.version<1 ||
        typeof r.status!=='string' || !Object.hasOwn(reminderLabels,r.status) ||
        typeof r.due_at!=='string' || !Number.isFinite(Date.parse(r.due_at)) ||
        typeof r.note!=='string' || !r.note.trim() || !Array.isArray(r.context_refs) ||
        !r.context_refs.every(researchId) || (r.advice!==null && typeof r.advice!=='string') ||
        (r.status==='dispatched' ? !researchId(r.task_id) ||
          (r.task_status!==null && !['queued','running','waiting','failed','cancelled','done'].includes(r.task_status)) :
          r.task_id!==null || r.task_status!==null) ||
        (r.advice!==null && r.task_status!=='done')) throw new Error();
    items.set(r.id,r);
  }
  return items;
}
function reminderBody(items,bot,history) {
  const rows = [...items.values()].filter(r=>!history || r.status==='dispatched');
  const allow = bot.status==='active' && bot.tools.includes('bot.remind');
  const title = history?'自提醒 · 运行记录':'自提醒';
  const help = history?'':allow?'确认后，到点唤醒一次，只提供建议。':'当前无法安排提醒，请检查 Bot 状态和自提醒权限。';
  return `<b>${title}</b><span class="small muted">${help}</span>`+
    (rows.length?`<ul class="mlog">${rows.map(r=>{
      const pending = r.status==='pending', expired = pending && Date.parse(r.due_at)<=Date.now();
      const label = expired?'已过期':r.task_status?DUTY_STATE[r.task_status]:reminderLabels[r.status];
      const buttons = (allow && pending && !expired?`<button class="btn primary sm2" data-reminder-choice="confirm">确认</button>`:'')+
        (pending || r.status==='scheduled'?`<button class="btn sm2" data-reminder-choice="cancel">取消</button>`:'');
      return `<li data-reminder-id="${r.id}"><span class="small muted num">${new Date(r.due_at).toLocaleString('zh-CN',{hour12:false})}</span>
        <span class="pill2">${label}</span><div style="flex:1;min-width:170px">
        <div style="white-space:pre-wrap">${esc(r.note)}</div>
        ${r.context_refs.length?`<small class="muted">引用运行 · ${r.context_refs.join('、')}</small>`:''}
        ${r.advice?`<p class="small" style="white-space:pre-wrap">建议（待核验） · ${esc(r.advice)}</p>`:''}</div>${buttons}</li>`;
    }).join('')}</ul>`:'<p class="small muted">暂无记录</p>');
}

async function liveProjectBots(message='') {
  const panel = document.querySelector('#mgmt [data-project-bots]');
  if (!panel) return;
  const owner = LIVE.uid, scope = liveResearchScope(), bot = S.mg.bot, tab = S.mg.botTab;
  const current = () => panel.isConnected && LIVE.on && owner===LIVE.uid && scope===liveResearchScope() &&
    S.mg.ws==='research' && bot===S.mg.bot && tab===S.mg.botTab;
  const refresh = () => { if (current()) void liveProjectBots() };
  panel.onclick = null;
  if (!current() || !researchProjects.has(scope) || !scope.startsWith('user:'+owner+'/domain:research/project:')) {
    panel.textContent='请先选择科研项目。'; return;
  }
  panel.textContent='正在读取项目 Bot…';
  const project = esc(researchProjects.get(scope));
  let target = panel;
  try {
    const bots = (await API.get('/v1/bots')).filter(b=>grantBot(b,scope));
    if (!current()) return;
    if (new Set(bots.map(b=>b.id)).size!==bots.length) throw new Error();
    if (S.mg.s==='wsov') {
      panel.innerHTML = bots.map(b=>`<button class="bchip" data-act="botSel2" data-b="${b.id}">${projectBotAvatar(b,true)}${esc(b.name)}${automationSlot('research','bot',b.id)}</button>`).join('') || '暂无项目成员';
      return;
    }
    const selected = bots.find(b=>b.id===bot);
    if (!selected) {
      panel.innerHTML = mgH('Bot',project,reminderRefresh)+
        (bots.length?`<div class="botg">${bots.map(b=>`<button class="botc" data-act="botSel" data-b="${b.id}">
          <div class="row">${projectBotAvatar(b)}<b>${esc(b.name)}</b>${automationSlot('research','bot',b.id)}</div>
          <span class="small muted">${projectBotMode(b)}</span><span class="botst">${projectBotStatus(b)}</span></button>`).join('')}</div>`:
          '<p class="muted">暂无项目成员</p>');
      panel.querySelector('[data-reminder-refresh]').onclick=refresh;
      return;
    }
    panel.innerHTML = projectBotDetail(selected,tab,project);
    const button = panel.querySelector('[data-reminder-refresh]');
    button.onclick=refresh;
    const section = panel.querySelector('[data-live-reminders]');
    if (!section) return;
    button.disabled=true;
    target=section;
    const data = await API.get(reminderPath+'?'+new URLSearchParams({scope,bot_id:bot}));
    if (!current()) return;
    const items=reminderRows(data,scope,bot);
    section.innerHTML = (message?`<p role="status" class="small">${esc(message)}</p>`:'')+
      reminderBody(items,selected,tab==='runs');
    button.disabled=false;
    section.onclick=async e=>{
      const action=e.target.closest('[data-reminder-choice]');
      if (!action || button.disabled || !current()) return;
      const row=items.get(action.closest('[data-reminder-id]').dataset.reminderId);
      const decision=action.dataset.reminderChoice;
      if (!row || !['confirm','cancel'].includes(decision)) return;
      if (decision==='confirm' && !confirm('确认在当前项目唤醒此 Bot 一次？计入本项目唤醒预算，最多 5,000 token。Bot 只提供建议。')) return;
      if (!current()) return;
      for (const b of panel.querySelectorAll('[data-reminder-refresh],[data-reminder-choice]')) b.disabled=true;
      let notice='';
      try {
        const saved=await API.post(reminderPath+'/'+row.id+'/decision',{scope,decision,version:row.version});
        if (saved.id!==row.id || saved.scope_id!==scope || saved.bot_id!==bot ||
            saved.version!==row.version+1 || saved.status!==(decision==='confirm'?'scheduled':'cancelled')) throw new Error();
      } catch (err) {
        notice=err.status===409?'提醒已变化或过期，请核对最新状态。':'未能确认操作结果，请核对最新状态。';
      }
      automationRefresh();
      if (current()) void liveProjectBots(notice);
    };
  } catch {
    if (!current()) return;
    target.innerHTML = '<p role="alert" class="small">暂时无法读取数据。</p>'+(target===panel?reminderRefresh:'');
    const button=panel.querySelector('[data-reminder-refresh]');
    button.disabled=false;
    button.onclick=refresh;
  }
}
