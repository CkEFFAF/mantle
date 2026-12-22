/* W-01. The server owns the roster. Project membership is a separate check. */
P.folder='<path d="M3 5h7l2 2h9v12H3z"/>';
const workspaceIcons = {
  research:['book','科研'],learning:['cap','学习'],daily:['cal','个人日常'],
  folder:['folder','文件夹'],book:['book','书籍'],flask:['flask','实验'],
  calendar:['cal','日历'],code:['code','代码'],star:['star','星标'],briefcase:['briefcase','公文包'],grid:['grid','网格'],
};
const builtins = Object.keys(DOMAIN);
let workspaceRevision=0, workspaceRunning=new Map(), workspaceBusy=false;
function workspaceRoom(ws,cid) {
  const row=LIVE.spaces?.[ws];
  return [LIVE.uid,row?.id || ws,cid,cid==='g'?row?.group_id:''].join(':');
}
function workspaceUnavailable() {
  LIVE.spaces=null;
  LIVE.bots=[];
  for (const key of builtins) {
    WS[key].convs=[{id:'g',name:'群聊',st:'工作面加载失败，请刷新后重试',members:[]}];
    S.conv[key]='g'; S.msgs[key]={};
  }
  toast('工作面暂时无法加载，未启用群聊');
}
function prepareCustom(row) {
  const k=row.key;
  PRESETS[k]={'空白':()=>G()};
  const prior=load('lay13.'+row.id,null);
  S.lay[k]=prior?.root || G();
  S.layName[k]=prior?.name || '空白';
  SUGS[k]=[];
  CTX[k]='当前对话';
  DOMAIN[k]=[k,row.title];
}
function removeWorkspace(k) {
  for (const map of [WS,DOMAIN,WSB,SUGS,CTX,PRESETS,S.lay,S.layName,S.conv,S.msgs,LIVE.hub,LIVE.scope,LIVE.group]) delete map[k];
}
const workspaceRoster = () => Promise.all([API.get('/v1/bots'),API.get('/v1/conversations?limit=80').catch(()=>[])]).catch(()=>null);
async function installWorkspaces(spaces,tasks,early) {
  const rev=++workspaceRevision;
  if (!spaces) spaces=await API.get('/v1/workspaces');
  if (!Array.isArray(spaces) || builtins.some(key=>!spaces.some(w=>w.key===key))) throw Error();
  // Read alongside the bootstrap to save a round trip. A first visit creates bots and rooms meanwhile.
  let roster=await early;
  const complete=roster && spaces.every(w=>(!w.group_id || roster[1].some(c=>c.id===w.group_id)) &&
    w.bot_ids?.every(id=>roster[0].some(b=>b.id===id)));
  if (!complete) roster=await workspaceRoster();
  if (!roster) throw Error();
  const [allBots,chats]=roster;
  if (rev!==workspaceRevision) return;
  const bots=allBots.filter(b=>b.status!=='deleted');
  const byId=new Map(bots.map(b=>[b.id,b]));
  if (spaces.some(w=>!builtins.includes(w.key) && (!w.id || !/^c-[a-z0-9-]{0,23}[a-z0-9]$/.test(w.key)))) throw Error();
  const configured=spaces.some(w=>w.id);
  if (new Set(spaces.map(w=>w.key)).size!==spaces.length ||
      configured && new Set(spaces.map(w=>w.id)).size!==spaces.length) throw Error();
  if (spaces.some(w=>!Array.isArray(w.bot_ids) || configured && (
    !w.id || !Number.isInteger(w.idx) || typeof w.title!=='string' ||
    w.scope_id!=='user:'+LIVE.uid+'/domain:'+w.key || !Number.isInteger(w.version) ||
    !Array.isArray(w.bots) || w.bots.map(b=>b.bot_id).join()!==w.bot_ids.join() ||
    w.bot_ids.some(id=>!byId.has(id)) || !Object.hasOwn(workspaceIcons,w.icon)
  ))) throw Error();
  if (tasks) workspaceRunning=new Map(tasks.filter(t=>['running','queued','waiting','paused'].includes(t.status)).map(t=>[t.bot_id,t]));
  LIVE.bots=bots;
  LIVE.bots.forEach(botKey);
  for (const c of chats) {
    if (c.kind==='direct' && c.bot_ids?.length===1 && !c.archived_at && byId.has(c.bot_ids[0]))
      LIVE.direct[c.bot_ids[0]] ??= c.id;
  }
  const prior=LIVE.spaces;
  if (configured) resetRoutines();
  const ordered=[...spaces].sort((a,b)=>a.idx-b.idx);
  LIVE.spaces=Object.fromEntries(ordered.map(w=>[w.key,w]));
  for (const k of Object.keys(WS)) {
    if (!builtins.includes(k) && prior?.[k]?.id!==LIVE.spaces[k]?.id) removeWorkspace(k);
  }
  const entries={};
  for (const row of ordered) {
    const k=row.key;
    if (!WS[k]) prepareCustom(row);
    const v=WS[k] || {};
    if (row.id) {
      v.name=row.title;
      v.icon=workspaceIcons[row.icon][0];
      v.hidden=row.hidden;
      if (!builtins.includes(k)) { v.title=row.title; v.sub=row.bot_ids.length+' 个 Bot' }
      if (k==='learning' && !LEARN.on) v.title=row.title;
    }
    const members=row.bot_ids.map(id=>byId.get(id)).filter(Boolean);
    const group=chats.find(c=>c.id===row.group_id);
    LIVE.scope[k]=row.scope_id;
    LIVE.hub[k]=row.hub_id;
    LIVE.group[k]=row.group_id || null;
    const names=members.map(b=>b.name).join('、');
    WSB[k]=members.map(b=>LIVE.keyOf[b.id]);
    v.convs=[{id:'g',name:group?.title || v.name+'群聊',st:names || '还没有 Bot，点「+ 加 Bot」',members:WSB[k]}];
    for (const b of members) {
      const t=workspaceRunning.get(b.id), info=row.bots?.find(item=>item.bot_id===b.id);
      v.convs.push({id:LIVE.keyOf[b.id],name:b.name,st:t?.title ||
        (b.status==='paused'?'已暂停':info?.running?'运行中':'空闲'),run:info?.running>0 || t?.status==='running'});
    }
    if (!prior || prior[k]?.id!==row.id) S.msgs[k]={};
    if (prior?.[k]?.group_id!==row.group_id) delete S.msgs[k].g;
    for (const c of Object.keys(S.msgs[k])) if (!v.convs.some(x=>x.id===c)) delete S.msgs[k][c];
    if (!v.convs.some(c=>c.id===S.conv[k])) S.conv[k]='g';
    entries[k]=v;
  }
  for (const k of Object.keys(WS)) delete WS[k];
  Object.assign(WS,entries);
  const first=ordered.find(w=>!w.hidden) || ordered[0];
  const selected=!prior && first.id ? load('workspace.'+LIVE.uid,null) : null;
  const target=ordered.find(w=>!w.hidden && (selected ? w.id===selected : w.key===S.ws)) || first;
  if (S.ws!==target.key) {
    S.ws=target.key;
    S.fs=S.maxG=S.addMenu=S.focusG=null;
    S.atab='chat';
  }
  if (S.mg.ws!=='all' && !WS[S.mg.ws]) {
    S.mg.ws=S.ws; S.mg.bot=null;
    if (S.mg.s) S.mg.s='wsov';
  }
}
async function reloadWorkspaces() {
  await installWorkspaces();
  if (DAILY.on) void liveRoutines().then(render);
  render();
  if (S.mg.s) renderMgmt();
  void loadMessages(S.ws,S.conv[S.ws]);
}

function workspaceError(err) {
  if (err.code==='quota_exceeded') return '最多可创建 8 个自定义工作面';
  if (err.status===409) return '设置已变化或标识重复，请刷新并确认后重试';
  if (err.status===422) return '请检查工作面名称、标识、排序或成员';
  if (err.status===404) return '工作面或成员已不可用，请刷新';
  if (err.status===403) return '操作被拒绝，请刷新并检查登录状态';
  return '暂时无法确认结果，请刷新后检查';
}
async function workspaceSave(method,path,body) {
  if (workspaceBusy) throw Error('正在保存，请稍候');
  workspaceBusy=true;
  try {
    const reply=await API.req(method,'/v1/workspaces'+path,body);
    await reloadWorkspaces();
    toast('工作面已更新');
    return reply;
  } catch (err) {
    if (err.status===409 || err.status===404) await reloadWorkspaces().catch(()=>{});
    throw Error(workspaceError(err));
  } finally { workspaceBusy=false }
}

const originalSpaceOverview=SEC.wsov, originalBots=SEC.bots;
const manageMembers='<button class="btn sm2" data-workspace-members>调整成员</button>';
function workspaceMembers(w) {
  const chips=w.bots.map(b=>{
    const id=LIVE.keyOf[b.bot_id];
    return `<span class="bchip">${av(id,1)}${esc(BOT[id].n)}${b.primary?' · 主':''}${automationSlot(w.key,'bot',b.bot_id)}</span>`;
  }).join('');
  return '<div data-workspace-roster>'+sgroup('成员',srow('工作面 Bot','群聊成员和显示顺序，项目权限保持不变',`<div class="wrap">${chips || '暂无成员'}${manageMembers}</div>`)+
    (w.key==='research'?srow('项目 Bot','当前科研项目成员','<span class="sc wrap" data-project-bots></span>'):''))+'</div>';
}
SEC.wsov=()=>{
  const row=LIVE.spaces?.[S.mg.ws];
  if (!row?.id) return LIVE.on && !LIVE.spaces ? mgH('工作面','加载失败，请刷新页面后重试。') : originalSpaceOverview();
  queueMicrotask(()=>loadWorkspaceDefaults(row));
  const icon=Object.entries(workspaceIcons).map(([key,[glyph,label]])=>
    `<button type="button" class="iconbtn" data-workspace-icon="${key}" title="${label}" aria-label="${label}" aria-pressed="${row.icon===key}">${ic(glyph,16)}</button>`).join('');
  const refresh='<button data-workspace-refresh class="btn sm2">刷新</button>';
  return mgH(esc(row.title),'工作面只调整默认选项和分组。隐藏后可在设置中重新显示。',refresh)+
    `<form data-workspace-config>
      ${sgroup('基本',
        srow('名称','',`<input class="field" name="title" aria-label="名称" maxlength="20" required value="${esc(row.title)}">`)+
        srow('图标','',`<span class="icopick wrap">${icon}</span>`)+
        srow('排序','数字越小，位置越靠前',`<input class="field" type="number" min="0" max="10000" name="idx" aria-label="排序" value="${row.idx}" required>`)+
        srow('显示在左栏','至少保留一个可见工作面',`<label class="switch"><input type="checkbox" name="visible" aria-label="显示在左栏"
        ${row.hidden?'':'checked'} ${!row.hidden && Object.values(WS).filter(v=>!v.hidden).length===1?'disabled':''}><span></span></label>`)+
        srow('','',`<button class="btn primary sm2" type="submit">保存设置</button>`))}
    </form><div data-workspace-defaults="${row.id}"></div>`+workspaceMembers(row)+
    (builtins.includes(row.key)?'':sgroup('',srow('删除工作面','保留 Bot 和项目资料','<button class="btn danger sm2" data-workspace-delete>删除</button>')));
};
SEC.bots=()=>{
  const row=LIVE.spaces?.[S.mg.ws];
  if (!LIVE.spaces?.research?.id) return LIVE.on && !LIVE.spaces ? mgH('Bot','加载失败，请刷新页面后重试。') : originalBots();
  const cards=(row ? row.bot_ids.map(id=>LIVE.bots.find(b=>b.id===id)) : LIVE.bots).map(b=>{
    const member=row?.bots.find(x=>x.bot_id===b.id);
    const primary=Object.values(LIVE.spaces).find(w=>w.bots.some(x=>x.bot_id===b.id && x.primary));
    return `<div class="botc"><div class="row"><button type="button" class="row" data-studio-bot="${esc(LIVE.keyOf[b.id])}" aria-haspopup="dialog" aria-label="编辑 ${esc(b.name)}">${av(LIVE.keyOf[b.id])}<b>${esc(b.name)}</b></button>${automationSlot(S.mg.ws,'bot',b.id)}</div>
      <span class="small muted">${primary?'主工作面 · '+esc(primary.title):'未设置主工作面'}</span>
      ${member?`<span class="small muted">待处理 ${member.pending} · 运行中 ${member.running}</span>`:''}</div>`;
  }).join('');
  if (row?.key==='research' && S.mg.bot) return originalBots();
  return mgH('Bot',row?'调整当前工作面中的成员和顺序。':'在对应工作面的设置中调整成员和主工作面。',
    `<span class="wrap">${row?manageMembers:''}<button class="btn primary sm2" data-bot-new>${ic('plus',14)}新建 Bot</button></span>`)+
    `<div class="botg">${cards || '暂无成员'}</div>`+
    (row?.key==='research'?'<div data-project-bots></div>':'');
};

function editWorkspaceMembers(row) {
  const members=row.bots.map(({bot_id,primary})=>({bot_id,primary}));
  const modal=vModal(row.title+' · 工作面 Bot',
    `<p class="small muted">调整成员会切换到对应群聊，旧群里的消息和草稿不会带入新群。选择主工作面会替换该 Bot 原来的主工作面。</p>
     <div data-members-list></div>`,'保存成员', async form=>{
      if (LIVE.spaces[row.key]?.version!==row.version || LIVE.spaces[row.key]?.id!==row.id)
        throw Error('工作面已更新，请关闭后重新选择');
      const submit=form.querySelector('[type=submit]');
      submit.disabled=true;
      try { await workspaceSave('PUT','/'+row.id+'/bots',{if_version:row.version,bots:members}) }
      finally { submit.disabled=false }
    },'workspace-members');
  const list=modal.querySelector('[data-members-list]');
  function paint() {
    const available=LIVE.bots.filter(b=>!members.some(m=>m.bot_id===b.id));
    list.innerHTML=sgroup('成员顺序',members.map((m,i)=>{
      const key=LIVE.keyOf[m.bot_id], name=esc(BOT[key].n);
      const action=(label,op,disabled=false)=>`<button class="btn sm2" type="button" data-member-action="${op}" data-member-index="${i}"
        aria-label="${label} ${name}" ${disabled?'disabled':''}>${label}</button>`;
      return srow(`${av(key,1)} ${name}`,'',`<label class="small"><input type="checkbox" data-primary="${i}" aria-label="设为主工作面 ${name}" ${m.primary?'checked':''}>主工作面</label>
        ${action('上移','up',i===0)}${action('下移','down',i===members.length-1)}${action('移除','remove')}`);
    }).join('')+(available.length?srow('添加 Bot','',`<select class="field" aria-label="选择 Bot">${available.map(b=>
      `<option value="${esc(b.id)}">${esc(b.name)}</option>`).join('')}</select>
      <button type="button" class="btn sm2" data-member-action="add">加入</button>`):members.length?'':srow('暂无 Bot','','')));
  }
  paint();
  list.onchange=e=>{
    if (e.target.matches('[data-primary]')) members[+e.target.dataset.primary].primary=e.target.checked;
  };
  list.onclick=e=>{
    const btn=e.target.closest('[data-member-action]');
    if (!btn || workspaceBusy) return;
    const op=btn.dataset.memberAction, i=+btn.dataset.memberIndex;
    if (op==='add') members.push({bot_id:list.querySelector('select').value,primary:false});
    else if (op==='remove') members.splice(i,1);
    else members.splice(i+(op==='up'?-1:1),0,members.splice(i,1)[0]);
    paint();
  };
}

// Keep the form tied to its original workspace and revision, including on slow responses.
async function loadWorkspaceDefaults(row) {
  const box=document.querySelector('#mgmt [data-workspace-defaults]');
  if (!box || box.dataset.workspaceDefaults!==row.id) return;
  const current=()=>box.isConnected && S.mg.ws===row.key && LIVE.spaces?.[row.key]===row;
  try {
    const [result,routes,channels]=await Promise.all([
      API.get('/v1/settings/effective?workspace='+row.id),
      API.get('/v1/routing').catch(()=>[]),
      API.get('/v1/notification-channels').catch(()=>null),
    ]);
    if (!current()) return;
    if (result.workspace!==row.id || result.version!==row.version || !result.settings) throw Error();
    const records=result.settings, data=row.settings, readers='memory.read_scopes', writer='memory.write_scope',
      pause='automation.paused', daily='budget.daily_cents', profile='routing.profile',
      notify='notify.channels', quiet='notify.quiet_hours';
    const form=document.createElement('form');
    const field=(k,label,control,help='')=>{
      const r=records[k];
      const from=!r.available?'原设置已失效，请重新选择':
        ({instance:'实例默认',user:'沿用个人设置',workspace:'本工作面覆盖'})[r.source];
      return srow(label,from+(help?' · '+help:''),control);
    };
    const select=(k,label,options,value,desc='')=>{
      if (!options.some(([v])=>v===value)) options.push([value,'保留原设置']);
      return field(k,label,'<select class="field" name="'+k+'" aria-label="'+label+'">'+options.map(([v,t])=>
        '<option value="'+esc(v)+'" '+(value===v?'selected':'')+'>'+esc(t)+'</option>').join('')+'</select>',desc);
    };
    const inherit=['','沿用全局'];
    const profiles=[...new Set(['chat','fast','reasoning','vision','long-context',...routes.map(r=>r.profile)])];
    const names=new Map([['chat','通用聊天'],['fast','快速'],['reasoning','推理'],['vision','视觉'],['long-context','长上下文']]);
    const known=channels?.items?.filter(c=>c.enabled && c.verified_at) || [];
    const q=records[quiet].value || {start:'22:00',end:'08:00',tz:'UTC'};
    const selected=(k,v)=>Object.hasOwn(data,k)?v:'';
    const memory=selected(readers,!data[readers]?.length?'root':
      data[readers]?.length===1 && data[readers][0]===row.scope_id?'here':'other');
    const time=(name,label)=>'<input class="field" aria-label="'+label+'" name="'+name+'" type="time" required value="'+esc(q[name])+'">';
    form.innerHTML=sgroup('模型与记忆',
      select(profile,'默认模型档案',[inherit,...profiles.map(p=>[p,names.get(p)||p])],data[profile]||'','Bot 单独指定的档案优先')+
      select(readers,'默认召回范围',[inherit,['here','本工作面和个人偏好'],['root','仅个人偏好']],memory,'仅限 Bot 已有权限')+
      select(writer,'默认记忆写入',[['','Bot 自己'],[row.hub_id,'工作面群聊项目']],data[writer]||'','写入项目仍需权限'))+
      sgroup('通知与消耗',
      select(notify,'外发通知',[inherit,['none','仅收件箱'],...(known.length?[['pick','指定通道']]:[])],
        selected(notify,data[notify]?.length?(data[notify].every(id=>known.some(c=>id===c.id))?'pick':'other'):'none'))+
      '<div class="wrap" data-channel-list>'+known.map(c=>'<label><input type="checkbox" name="targets" value="'+esc(c.id)+'" '+
        (data[notify]?.includes(c.id)?'checked':'')+'>'+esc(c.name)+'</label>').join('')+'</div>'+
      select(quiet,'免打扰',[inherit,['set','单独设置']],selected(quiet,'set'),'紧急消息除外')+
      '<div class="wrap" data-quiet-hours>'+time('start','开始时间')+' 至 '+time('end','结束时间')+
      '<input class="field" aria-label="时区" name="tz" value="'+esc(q.tz)+'" required maxlength="80"></div>'+
      select(pause,'自动触发',[inherit,['pause','暂停'],['run','启用']],selected(pause,data[pause]?'pause':'run'),'不影响手动运行')+
      field(daily,'每日预算（美分）','<input class="field" name="'+daily+'" aria-label="每日预算（美分）" type="number" min="0" max="2147483647" step="1" placeholder="沿用全局" value="'+(data[daily]??'')+'">','按 UTC 统计，超限暂停后台触发')+
      srow('','', '<button class="btn primary sm2" disabled type="submit">保存默认值</button>'));
    const btn=form.querySelector('button[type=submit]');
    const item=k=>form.elements.namedItem(k).value;
    let initial;
    function changed() {
      form.querySelector('[data-channel-list]').hidden=item(notify)!=='pick';
      const hours=form.querySelector('[data-quiet-hours]');
      hours.hidden=item(quiet)!=='set';
      for (const input of hours.querySelectorAll('input')) input.disabled=hours.hidden;
      const updated={
        [profile]:item(profile)||null,
        [readers]:({'':null,here:[row.scope_id],root:[],other:data[readers]})[item(readers)],
        [writer]:item(writer)||null,
        [notify]:({'':null,none:[],pick:new FormData(form).getAll('targets'),other:data[notify]})[item(notify)],
        [quiet]:item(quiet)?{start:item('start'),end:item('end'),tz:item('tz').trim()}:null,
        [pause]:item(pause)?item(pause)==='pause':null,
        [daily]:item(daily)===''?null:Number(item(daily)),
      };
      initial ??= updated;
      const diff={};
      for (const key of Object.keys(updated)) {
        if (JSON.stringify(updated[key])!==JSON.stringify(initial[key])) diff[key]=updated[key];
      }
      btn.disabled=!Object.keys(diff).length || (item(notify)==='pick' && !updated[notify].length);
      return diff;
    }
    form.oninput=changed;
    form.onchange=changed;
    form.onsubmit=async e=>{
      e.preventDefault();
      if (!current() || workspaceBusy) return;
      const settings=changed();
      if (btn.disabled) return;
      btn.disabled=true;
      try { await workspaceSave('PATCH','/'+row.id,{if_version:row.version,settings}) }
      catch(err) { if (current()) changed(); toast(err.message) }
    };
    box.replaceChildren(form);
    changed();
  } catch {
    if (current()) box.textContent='默认设置暂不可用，请刷新后重试。';
  }
}

function createWorkspace() {
  vModal('新工作面',`<label>名称<input class="field" name="title" required maxlength="20"></label>
    <label>标识<input class="field" name="slug" required pattern="[a-z0-9\\-]{0,23}[a-z0-9]" placeholder="如 team-1" maxlength="24"></label>
    <small class="muted">使用小写字母、数字或中划线，以字母或数字结尾。新工作面从空白布局开始。</small>`,'创建工作面',async form=>{
    const data=new FormData(form);
    const reply=await workspaceSave('POST','',{title:data.get('title').trim(),key:'c-'+data.get('slug'),icon:'folder'});
    if (S.mg.s && LIVE.spaces[reply.key]?.id===reply.id) {
      S.mg.ws=reply.key; S.mg.s='wsov'; S.mg.bot=null;
      renderMgmt();
    }
  },'workspace-new');
}

/* A new bot starts as a member of the workspace's hub project, then joins its roster and group chat. */
async function createBot(row) {
  const owner=LIVE.uid;
  let templates;
  try { templates=await API.get('/v1/role-templates') } catch { return toast('角色模板读取失败，请重试') }
  if (owner!==LIVE.uid || !templates.length) return;
  const spaces=Object.values(LIVE.spaces);
  let made=null;
  const modal=vModal('新建 Bot',`<label>名称<input class="field" name="name" required maxlength="80" placeholder="如 审稿人"></label>
    <label>角色<select class="field" name="template">${templates.map(t=>`<option value="${esc(t.id)}">${esc(t.name)}</option>`).join('')}</select></label>
    <small class="muted" data-template-note></small>
    <label>职责说明<textarea class="field kta" name="instructions" rows="4" maxlength="20000" placeholder="它负责什么、按什么标准做、什么时候来问你。留空就只用角色自带的说明。"></textarea></label>
    <label>加入工作面<select class="field" name="space"><option value="">暂不加入</option>${spaces.map(w=>
      `<option value="${esc(w.key)}" ${w.key===row?.key?'selected':''}>${esc(w.title)}</option>`).join('')}</select></label>
    <small class="muted">模型、工具、设备和职能，创建后点它的头像设置。</small>`,'创建',async form=>{
    const submit=form.querySelector('[type=submit]'), data=new FormData(form);
    const space=LIVE.spaces?.[data.get('space')];
    submit.disabled=true;
    try {
      // Joining may fail after the bot exists; a second try must not make another one.
      made ??= await API.post('/v1/bots',{template:data.get('template'),name:data.get('name').trim(),
        slug:'bot-'+crypto.randomUUID().slice(0,8),instructions:data.get('instructions').trim(),
        projects:space?.hub_id?[space.hub_id]:[]});
      if (owner!==LIVE.uid) return;
      if (!space) { await reloadWorkspaces(); toast('Bot 已创建'); return }
      await workspaceSave('PUT','/'+space.id+'/bots',{if_version:space.version,
        bots:[...space.bots.map(({bot_id,primary})=>({bot_id,primary})),{bot_id:made.id,primary:true}]});
      toast('Bot 已创建并加入'+space.title);
    } catch (err) {
      if (made) {
        await reloadWorkspaces().catch(()=>{});
        throw Error('Bot 已创建，但没能加入工作面。可以再试一次，或稍后用「调整成员」加入');
      }
      throw Error(err.status===422?'请检查名称和说明':err.status===409?'创建冲突，请重试':'没有创建成功，请重试');
    } finally { submit.disabled=false }
  },'bot-new');
  const note=()=>{
    const t=templates.find(t=>t.id===modal.querySelector('[name=template]').value);
    const text=t.instructions.trim();
    modal.querySelector('[data-template-note]').textContent=text.length>120?text.slice(0,120)+'…':text;
  };
  modal.querySelector('[name=template]').onchange=note;
  note();
}

document.addEventListener('submit',async e=>{
  const form=e.target;
  if (!form.matches('[data-workspace-config]')) return;
  e.preventDefault();
  const row=LIVE.spaces[S.mg.ws], fields=form.elements;
  const button=form.querySelector('[type=submit]');
  button.disabled=true;
  try {
    await workspaceSave('PATCH','/'+row.id,{
      if_version:row.version,title:fields.namedItem('title').value.trim(),idx:+fields.idx.value,
      hidden:!fields.visible.checked,icon:form.querySelector('[aria-pressed=true]').dataset.workspaceIcon,
    });
  } catch(err) { toast(err.message) }
  finally { button.disabled=false }
});
document.addEventListener('click',async e=>{
  const button=e.target.closest('button');
  if (!button || !LIVE.on) return;
  if (button.dataset.act==='ws') {
    const w=LIVE.spaces?.[button.dataset.ws];
    if (w?.id && !w.hidden) save('workspace.'+LIVE.uid,w.id);
    return;
  }
  const k=button.closest('#side')?S.ws:S.mg.ws;
  const w=LIVE.spaces?.[k];
  if (button.matches('[data-workspace-add]')) return createWorkspace();
  if (button.matches('[data-bot-new]')) return createBot(S.mg.ws==='all'?null:w);
  if (!w?.id) return;
  if (button.matches('[data-workspace-members]')) return editWorkspaceMembers(w);
  if (button.matches('[data-workspace-icon]')) {
    for (const icon of button.parentElement.children) icon.setAttribute('aria-pressed',icon===button);
  }
  if (button.matches('[data-workspace-refresh]')) {
    button.disabled=true;
    try { await reloadWorkspaces() }
    catch { toast('刷新失败，请稍后重试') }
    finally { button.disabled=false }
  }
  if (button.matches('[data-workspace-delete]') && !builtins.includes(k) && confirm('删除工作面「'+w.title+'」？将保留原来的 Bot 和项目资料。')) {
    try { await workspaceSave('DELETE','/'+w.id+'?if_version='+w.version) }
    catch(err) { toast(err.message) }
  }
});
