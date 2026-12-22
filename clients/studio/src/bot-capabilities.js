// Loaded with the existing avatar editor. This projection cannot issue a grant.
const actionLabels={
  read:'读取资料','memory.write':'写记忆','record.write':'写记录','files.write':'写文件',
  'external.send':'发消息到外部','device.exec':'执行设备命令','job.launch':'启动作业',
  'job.move':'调整作业','trigger.create':'创建触发器','agent.elevate':'提升 Agent 权限',
  'share.outside_project':'跨项目共享',
  spend:'产生费用',delete:'删除','device.share':'共享设备',
  // Tools have a few classes of their own that no permission rule names.
  'task.write':'写任务',ask:'向你提问','files.read':'读文件',agent:'调用 Agent',network:'访问网络',
};
const skillSource={builtin:'内置',user:'个人',imported:'导入'};
const dutyLabels={
  'learning.extract':'材料提取','learning.outline':'大纲设计','learning.write':'教材编写',
  'learning.questions':'出题','learning.check':'审校','learning.rewrite':'改写',
  'learning.visual':'图解','learning.voice':'讲解','learning.feynman.check':'费曼反馈',
  'learning.grade':'批改','learning.interview':'面试','research.experimenter':'实验员',
};
const runLabels={queued:'排队中',running:'运行中',waiting:'等待',paused:'已暂停',
  done:'已完成',failed:'失败',cancelled:'已取消'};
const decisions={allow:'允许',ask:'询问',deny:'禁止',approved_once:'单次批准',approved_always:'长期批准'};
const labelOf=(map,key)=>Object.hasOwn(map,key)?map[key]:key;
const markTime=value=>new Date(value).toLocaleString('zh-CN',{
  month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false,
});

function capabilitySections(report, bot, owner, esc) {
  if (report?.bot_id!==bot.id || report.version!==bot.version || report.status!==bot.status)
    throw Object.assign(new Error(),{status:409});
  const {executor,devices,memory,workspaces,tools,skills,permissions,connectors,duties,recent_tasks}=report;
  const count=n=>Number.isSafeInteger(n) && n>=0;
  const validText=s=>typeof s==='string' && s.length>0;
  const checkDate=t=>typeof t==='string' && Number.isFinite(Date.parse(t));
  const check=(value,test)=>{if (!Array.isArray(value) || !value.every(test)) throw Error()};
  check(workspaces,w=>uuid(w.id) && validText(w.title) && typeof w.primary==='boolean');
  const names=new Map(workspaces.map(w=>[w.id,w.title]));
  check(devices,d=>uuid(d.id) && validText(d.name) &&
    [d.preferred,d.allowed,d.online].every(b=>typeof b==='boolean'));
  check(tools,t=>validText(t.name) && validText(t.action_class) &&
    ['explicit','workspace','default'].includes(t.source));
  check(skills,s=>validText(s.name) && validText(s.source) && typeof s.pinned==='boolean');
  check(duties,validText);
  check(recent_tasks,t=>checkDate(t.created_at) && validText(t.status));
  if (connectors!==null) check(connectors,c=>names.has(c.workspace_id) && uuid(c.connector_id) &&
    validText(c.tool) && validText(c.name) && validText(c.action_class) &&
    [null,'allow','ask'].includes(c.decision));
  if (!permissions || Array.isArray(permissions) || typeof permissions!=='object' ||
      !Object.values(permissions).every(v=>['allow','ask','deny'].includes(v)) ||
      ![report.pending,report.running,report.automation_count].every(n=>n===null || count(n))) throw Error();

  const note=s=>`<div class="small muted">${esc(s)}</div>`;
  const row=(k,v)=>`<div class="v5perm small"><span>${esc(k)}</span><span class="muted">${esc(v)}</span></div>`;
  const tags=(list,empty)=>list.length?`<div class="v5tags">${list.map(s=>`<span class="pill2">${esc(s)}</span>`).join('')}</div>`:note(empty);
  const group=(name,body)=>`<div class="v5f"><span>${esc(name)}</span>${body}</div>`;
  const local=executor.kind==='local_agent';
  if (local ? !uuid(executor.device_id) || !validText(executor.agent) || !['native','wait'].includes(executor.fallback)
            : executor.kind!=='native' || !validText(executor.profile)) throw Error();
  const machine=devices.find(d=>d.id===executor.device_id);
  const execution=local?executor.agent+' · '+(machine?.name||'设备不可用'):'内置模型 · '+executor.profile;
  const hosts=devices.map(d=>row(d.name,[d.preferred?'首选':'',d.allowed?'允许':'未在允许范围',d.online?'在线':'离线']
    .filter(Boolean).join(' · '))).join('');
  const placement=group('设备与执行', (hosts || note('没有已绑定的可用设备'))+
    (local?note(executor.fallback==='native'?'已配置回退到内置模型，可能产生费用。':'本地 Agent 不可用时等待，不自动切换模型。'):''));
  const memberships=tags(workspaces.map(w=>w.title+(w.primary?' · 主工作面':'')),'未加入工作面');
  const sourceLabels={explicit:'已配置',workspace:'工作面补充',default:'默认'};
  const bySource=Object.entries(sourceLabels).map(([key,label])=>{
    const list=tools.filter(t=>t.source===key).map(t=>{
      const hint=labelOf(actionLabels,t.action_class);
      return `<span class="pill2" title="${esc(hint)}" aria-label="${esc(t.name+' · '+hint)}">${esc(t.name)}</span>`;
    });
    return list.length?group(label,`<div class="v5tags">${list.join('')}</div>`):'';
  }).join('');
  const configured=(bot.tools||[]).filter(name=>!tools.some(t=>t.name===name));
  const catalog=(bySource||note('暂无可预览的内置工具'))+
    (configured.length?group('已配置，未在常规目录提供',tags(configured,'')):'')+
    note(local?'以上为基础目录。Agent 实际可用工具由设备和当前任务决定。':'具体调用仍需核对任务范围和权限。');
  const mounted=tags(skills.map(s=>[s.name,labelOf(skillSource,s.source),s.pinned?'置顶':''].filter(Boolean).join(' · ')),'未挂载技能');
  const routes=connectors===null?note('当前无法预览外部工具策略。'):
    connectors.map(c=>row(c.name+' · '+c.tool,names.get(c.workspace_id)+' · '+labelOf(actionLabels,c.action_class)+
      (c.decision==='ask'?' · 需询问':''))).join('') ||
    note('当前没有符合条件的工具。');
  const rules=Object.entries(permissions).map(([key,v])=>row(labelOf(actionLabels,key),decisions[v])).join('');
  const policy=rules ? note('按 Bot 私有范围预览。设备、金额和任务条件可能收紧判定。')+rules : note('权限预览未启用。');
  const personal='user:'+owner;
  const scopeLabel=s=>s===personal?'个人 · 仅本层':s===bot.scope_id?'Bot 私有':s.slice(personal.length+1)
    .replace(/^domain:/,'工作面 · ').replace(/(^|\/)project:/g,' / 项目 · ').replace(/^ \/ /,'');
  let recall=note('记忆信息暂不可用。');
  if (memory) {
    if (!count(memory.private_count) || !validText(bot.slug) || bot.scope_id!==personal+'/agent:'+bot.slug)
      throw Object.assign(new Error(),{status:409});
    check(memory.scopes,s=>(s.workspace_id===null || names.has(s.workspace_id)) &&
      Array.isArray(s.roots) && s.roots.every(r=>r===personal || (validText(r) && r.startsWith(personal+'/'))));
    check(memory.recent,r=>checkDate(r.at) && validText(r.decision) && count(r.hits));
    const roots=memory.scopes.map(s=>group(s.workspace_id?names.get(s.workspace_id):'默认范围',
      tags(s.roots.map(scopeLabel),'当前没有可直接读取的范围'))).join('');
    recall=group('自己的记忆',row('有效记录',memory.private_count+' 条')+
      '<button type="button" class="link small" data-private-memory>在记忆里查看 →</button>')+
      group('能读的记忆',(roots||note('权限预览未启用。'))+note('每条记忆还受读者限制与敏感审批约束。'))+
      group('最近召回',memory.recent.map(r=>row(markTime(r.at),labelOf(decisions,r.decision)+' · '+r.hits+' 条')).join('')||note('暂无召回记录'));
  }
  const run=group('职能',tags(duties.map(d=>labelOf(dutyLabels,d)),'未分配职能'))+
    '<div data-activity>'+(report.automation_count!==null?row('已启用触发器与自提醒',String(report.automation_count)):'')+'</div>'+
    (report.pending!==null && report.running!==null?row('任务','待处理 '+report.pending+' · 运行中 '+report.running):'')+
    group('最近任务',recent_tasks.map(t=>row(markTime(t.created_at),labelOf(runLabels,t.status))).join('')||note('暂无任务记录'));
  return {execution,memberships,placement,catalog,mounted,routes,policy,recall,run};
}

function scheduledRows(items,esc) {
  const next=r=>r.next_fire_at?Date.parse(r.next_fire_at):Infinity;
  const rows=items.slice().sort((a,b)=>next(a)-next(b)).slice(0,3).map(r=>{
    const time=r.next_fire_at?markTime(r.next_fire_at):
      ['event','webhook'].includes(r.kind)?'等待事件':'等待条件';
    const state=r.failure_streak?' · 连续失败 '+r.failure_streak+' 次':'';
    const kind=r.kind==='remind'?'自提醒':r.kind==='schedule'?'定时':'事件';
    return `<div class="v5perm small"><span>${kind} · ${esc(r.name)}</span><span class="muted">${esc(time+state)}</span></div>`;
  }).join('');
  return `<div class="v5f"><span>已启用的自动化 · ${items.length}</span>${rows}</div>`;
}
