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
// Pins are kept as bot:<id> or chat:<id>; the sidebar knows them by its own keys.
const sidePins = row => (row.settings?.['ui.pins'] || []).map(pin=>{
  const [kind,id]=pin.split(':');
  return kind==='bot'?LIVE.keyOf[id]:id===row.group_id?'g':'r'+id.replaceAll('-','');
});
// Panels people made themselves are tabs called u-<id>; a tab whose panel is gone leaves the layout.
const PANEL_ICON={note:'pen',list:'check2',links:'link2'};
const ownPanels=(ws=S.ws)=>(LIVE.spaces?.[ws]?.settings?.['ui.panels'] || []).map(p=>'u-'+p.id);
function syncPanels(ws) {
  for (const p of LIVE.spaces[ws].settings?.['ui.panels'] || []) {
    PN['u-'+p.id]=[esc(p.title),PANEL_ICON[p.kind]];
    PANEL_EXTRA['u-'+p.id]=()=>`<div data-upanel="${p.id}"></div>`;
  }
  const own=ownPanels(ws);
  for (const g of grps(S.lay[ws])) {
    g.tabs=g.tabs.filter(t=>!t.startsWith('u-') || own.includes(t));
    if (!g.tabs.includes(g.act)) g.act=g.tabs[0] || null;
  }
}
const lastLine=text=>(text || '').replace(/[*_`#>~|]+/g,'').replace(/\s+/g,' ').trim().slice(0,60);
const workspaceRoster = () => Promise.all([API.get('/v1/bots'),API.get('/v1/conversations?limit=200').catch(()=>[])]).catch(()=>null);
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
  if (bots.some(b=>b.runtime?.device_id && !LIVE.hosts?.[b.runtime.device_id])) void API.get('/v1/devices').then(list=>{
    if (list?.items) { LIVE.hosts=Object.fromEntries(list.items.map(d=>[d.id,d.name])); render() }
  },()=>{});
  for (const c of chats) {
    if (c.kind==='direct' && c.bot_ids?.length===1 && !c.archived_at && byId.has(c.bot_ids[0]))
      LIVE.direct[c.bot_ids[0]] ??= c.id;
  }
  LIVE.rooms={};
  for (const c of chats) if (c.kind==='group' && !c.archived_at) {
    const cid='r'+c.id.replaceAll('-','');
    LIVE.rooms[cid]=c;
    BOT[cid]={n:c.title || '群聊',i:[...(c.title || '群')][0],c:'gray'};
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
    WSB[k]=members.map(b=>LIVE.keyOf[b.id]);
    const people=(n,bots)=>(n>1?n+' 人 · ':'')+bots+' 个 Bot', crowd=n=>n>1?n+' 人':'';
    v.convs=[{id:'g',name:group?.title || v.name+'群聊',st:members.length?people(group?.people,members.length):'还没有 Bot',note:crowd(group?.people),members:WSB[k]}];
    for (const [cid,c] of Object.entries(LIVE.rooms)) if (c.scope_id===row.hub_id || !c.scope_id.includes('/domain:'))
      v.convs.push({id:cid,name:BOT[cid].n,st:people(c.people,c.bot_ids.length),note:crowd(c.people),members:c.bot_ids.map(b=>LIVE.keyOf[b]).filter(Boolean)});
    for (const b of members) {
      const t=workspaceRunning.get(b.id), info=row.bots?.find(item=>item.bot_id===b.id);
      const note=t?.title || (b.status==='paused'?'已暂停':info?.running?'运行中':'');
      v.convs.push({id:LIVE.keyOf[b.id],name:b.name,st:note || '空闲',note,run:info?.running>0 || t?.status==='running'});
    }
    const latest=id=>lastLine(chats.find(c=>c.id===id)?.latest);
    for (const c of v.convs) c.last=latest(c.id==='g'?row.group_id:LIVE.rooms[c.id]?.id || LIVE.direct[LIVE.idOf[c.id]]);
    v.pins=sidePins(row);
    if (row.id) syncPanels(k);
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
// An agent is always named with the device it runs on.
const agentOf = r => ({ claude: 'Claude Code', codex: 'Codex', gemini: 'Gemini CLI', opencode: 'OpenCode' })[r.agent?.split('-')[0]] || r.agent || 'Agent';
const agentAt = r => agentOf(r) + (LIVE.hosts?.[r.device_id] ? ' · ' + LIVE.hosts[r.device_id] : '');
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
  const icon=Object.entries(workspaceIcons).filter(([key,[glyph]],i,all)=>key===row.icon || glyph!==workspaceIcons[row.icon]?.[0] && all.findIndex(x=>x[1][0]===glyph)===i).map(([key,[glyph,label]])=>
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
const botsPage=()=>(void chatView().catch(()=>{}),import('/studio/bots-page.js?v=__BOTS_TAG__').then(m=>LIVE.botsPage ??= m.mountBots({LIVE,S,WS,BOT,SEC,GSEC2,WSEC2,adminGroups,API,
  esc,ic,av,toast,vModal,mgH,sgroup,srow,uiState,automationSlot,workspaceSave,reloadWorkspaces,renderMgmt,settingsCache,
  stepUp,busy:()=>workspaceBusy,openChat(key,ws){S.mg.s=null;renderMgmt();if(ws)S.ws=ws;S.conv[S.ws]=key;S.asst=true;S.atab='chat';S.fs=null;render();void loadMessages(S.ws,key)}})));
const botsAct=(name,...args)=>botsPage().then(p=>p[name](...args)).catch(()=>toast('页面加载失败，请重试'));
SEC.bots=()=>{
  const row=LIVE.spaces?.[S.mg.ws];
  if (!LIVE.spaces?.research?.id) return LIVE.on && !LIVE.spaces ? mgH('Bot','加载失败，请刷新页面后重试。') : originalBots();
  if (row?.key==='research' && S.mg.bot) return originalBots();
  if (LIVE.botsPage) return LIVE.botsPage.html();
  void botsPage().then(()=>{ if (S.mg.s==='bots') renderMgmt() }).catch(()=>{ const el=document.querySelector('[data-bots-wait]'); if (el) el.innerHTML=uiState('error','Bot 页没有加载出来，请刷新后重试') });
  return mgH('Bot','')+`<div data-bots-wait>${uiState('loading','正在读取 Bot…',{lines:4})}</div>`;
};
document.addEventListener('focusin',e=>{ if (LIVE.on && e.target.matches('.mgsearch input')) botsAct('search',e.target) });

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
    if (current()) box.innerHTML='<div class="mgerr" role="alert"><p>默认设置暂不可用，请刷新后重试。</p></div>';
  }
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
  if (button.matches('[data-workspace-add]')) return void deskAct('newSpace');
  if (button.matches('[data-bot-new]')) return botsAct('create',S.mg.s && S.mg.ws==='all'?null:w);
  if (!w?.id) return;
  if (button.matches('[data-workspace-members]')) return botsAct('members',w);
  if (button.matches('[data-workspace-icon]')) {
    for (const icon of button.parentElement.children) icon.setAttribute('aria-pressed',icon===button);
  }
  if (button.matches('[data-workspace-refresh]')) {
    button.disabled=true;
    try { await reloadWorkspaces() }
    catch { toast('刷新失败，请稍后重试') }
    finally { button.disabled=false }
  }
  if (button.matches('[data-workspace-delete]') && !builtins.includes(k) && await uiAsk('删除工作面「'+w.title+'」？将保留原来的 Bot 和项目资料。', '删除', true)) {
    try { await workspaceSave('DELETE','/'+w.id+'?if_version='+w.version) }
    catch(err) { toast(err.message) }
  }
});
