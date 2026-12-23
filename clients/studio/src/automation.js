/* W-03. Render the same authenticated projection in badges and in settings.
 * The overview has no rule versions or mutation authority. Changes stay in the
 * existing routine, project reminder and research rule editors. */
const automationStates=new Map();
const automationKinds=['schedule','remind','event'];
const automationKind=k=>AK[k==='schedule'?'sched':k];
const automationOrigins={trigger:'触发器',routine:'日常例程',reminder:'自提醒',research_rule:'科研规则'};
const automationResults={
  queued:'已排队',done:'已完成',failed:'失败',cancelled:'已取消',skipped:'已跳过',
  needs_approval:'待审批',skipped_cooldown:'冷却中，已跳过',skipped_limit:'达到上限，已跳过',
  dispatched:'已派发',running:'运行中',waiting:'等待中',paused:'已暂停',budget_exceeded:'超出预算',
};
const automationTime=stamp=>stamp?new Date(stamp).toLocaleString('zh-CN',{
  year:'numeric',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false,
}):'';
function automationLast(record,aggregate=false) {
  const result=record.last_result;
  return [automationTime(record.last_fired_at),result && (Object.hasOwn(automationResults,result)?automationResults[result]:'未知结果'),
    record.failure_streak?(aggregate?'单项最多':'')+'连续失败 '+record.failure_streak+' 次':''].filter(Boolean).join(' · ') || '—';
}
function automationCheck(response,scope,spaces) {
  const global=scope==='all', row=spaces[scope];
  const ids=new Set(global?LIVE.bots.map(b=>b.id):row.bot_ids);
  const count=n=>Number.isSafeInteger(n) && n>=0;
  const valid=entry=>entry && count(entry.failure_streak) &&
    [entry.next_fire_at,entry.last_fired_at].every(t=>t===null || typeof t==='string' && Number.isFinite(Date.parse(t))) &&
    (entry.last_result===null || typeof entry.last_result==='string');
  const summary=s=>valid(s) && automationKinds.every(k=>count(s[k]));
  if (response?.workspace!==(global?null:row.id) || response.key!==(global?null:scope) ||
      !summary(response.summary) || !Array.isArray(response.items) || !Array.isArray(response.bots) ||
      !response.bots.every(b=>summary(b) && ids.has(b.bot_id)) ||
      new Set(response.bots.map(b=>b.bot_id)).size!==response.bots.length ||
      !response.items.every(r=>valid(r) && researchId(r.id) && typeof r.name==='string' &&
        typeof r.enabled==='boolean' && Object.hasOwn(automationOrigins,r.source) &&
        ['schedule','absence','webhook','event','remind'].includes(r.kind) &&
        (r.source==='research_rule'?r.bot_id===null:ids.has(r.bot_id)))) throw Error();
  return response;
}
function automationStatus(row) {
  if (row.source!=='reminder') return row.enabled?'已启用':'未启用';
  if (row.enabled) return '已安排';
  return ['dispatched','queued','running','waiting','paused'].includes(row.last_result)?'已派发':'已结束';
}
function automationBotKey(id) {
  const key=LIVE.keyOf[id];
  return key && LIVE.idOf[key]===id && BOT[key]?key:null;
}
function automationOverview(data) {
  const now=Date.now(), tomorrow=new Date(now);
  tomorrow.setHours(24,0,0,0);
  const upcoming=data.items.filter(i=>i.enabled && i.next_fire_at && Date.parse(i.next_fire_at)>=now &&
    Date.parse(i.next_fire_at)<now+86400000).sort((a,b)=>Date.parse(a.next_fire_at)-Date.parse(b.next_fire_at));
  const paused=LIVE.spaces?.[data.key]?.settings?.['automation.paused']===true;
  const stats=automationKinds.map(k=>{
    const [label,icon,color]=automationKind(k);
    return `<div class="mgst" style="--mc:var(${color})"><span class="mi">${ic(icon,18)}</span><span class="small muted">${label}</span><b class="num">${data.summary[k]}</b></div>`;
  }).join('');
  const timeline=upcoming.map(r=>`<div class="t24" title="${esc(automationTime(r.next_fire_at))}">
    <span class="num small">${Date.parse(r.next_fire_at)>=+tomorrow?'明天 ':''}${hm(new Date(r.next_fire_at))}</span>
    ${automationBotKey(r.bot_id)?av(automationBotKey(r.bot_id),1):ic(r.bot_id?'users':'flask',15)}<span class="small">${esc(r.name)}</span></div>`).join('');
  const rows=data.items.map(r=>{
    const [label,icon,color]=automationKind(['schedule','remind'].includes(r.kind)?r.kind:'event');
    const origin=automationOrigins[r.source]+(r.kind==='absence'?' · 缺席':r.kind==='webhook'?' · Webhook':'');
    const name=r.bot_id?(BOT[automationBotKey(r.bot_id)]?.n || 'Bot'):'工作面';
    const next=r.enabled ? automationTime(r.next_fire_at) || (r.kind==='event'||r.kind==='webhook'?'等待事件':'—') : '—';
    return `<tr><td><span class="akind" style="--ac:var(${color})">${ic(icon,12,2)} ${label}</span></td>
      <td><b>${esc(r.name)}</b><div class="small muted">${esc(name)}</div></td><td class="small" data-l="来源">${origin}</td>
      <td class="small" data-l="下次">${next}</td><td class="small muted" data-l="最近结果">${automationLast(r)}</td>
      <td data-l="状态">${automationStatus(r)}</td></tr>`;
  }).join('');
  const last=automationLast(data.summary,true);
  const next=data.summary.next_fire_at;
  const detail=[next && '下次 '+automationTime(next),last!=='—' && '最近 '+last].filter(Boolean).join(' · ');
  return `<div class="mstats">${stats}<div class="mgst"><span class="small muted">今日余下计划</span>
    <b class="num">${upcoming.filter(i=>Date.parse(i.next_fire_at)<+tomorrow).length}</b></div></div>
    ${paused?'<p class="small muted">本工作面已暂停自动触发，计划时间仍会显示。科研自提醒与服务器规则不受影响。</p>':''}
    <div class="mgcard"><b>接下来 24 小时</b> <span class="small muted">${esc(detail)}</span><div class="tl24">${timeline || '<span class="small muted">暂无已排定的运行</span>'}</div></div>`+
    (rows?`<div class="tablewrap sgbox"><table class="ptab stab autot"><thead><tr>${['类型','内容 · Bot','来源','下次','最近结果','状态'].map(h=>'<th scope="col">'+h+'</th>').join('')}</tr></thead><tbody>${rows}</tbody></table></div>`:
    uiState('empty','此范围暂无自动化记录。',{icon:'clock',hint:'Bot 的定时任务、提醒和事件唤醒会列在这里。'}));
}
function automationContent(scope,part,id,state) {
  const data=state?.data;
  if (part==='overview') return data?automationOverview(data):state?.failed?
    uiState('error','自动化数据暂不可用，请刷新重试。'):uiState('loading','正在读取自动化…',{lines:4});
  const record=id ? data?.bots.find(b=>b.bot_id===id) : data?.summary;
  if (!record) {
    // Older servers can still supply a verified aggregate on the workspace roster.
    const n=state?.failed && id && LIVE.spaces?.[scope]?.bots?.find(b=>b.bot_id===id)?.automations;
    if (!Number.isSafeInteger(n) || n<=0) return '';
    return part==='rail'?`<span class="adot" title="${n} 个自动任务">${n}</span>`:
      `<span class="abadge" title="${n} 个自动任务"><i style="--ac:var(--accent)">${ic('grid',10,2.2)}${n}</i></span>`;
  }
  const total=automationKinds.reduce((n,k)=>n+record[k],0);
  if (!total && !record.failure_streak) return '';
  const active=automationKinds.filter(k=>record[k]>0);
  const detail=active.map(k=>automationKind(k)[0]+' '+record[k]).join(' · ');
  const last=automationLast(record,true);
  const hint=esc([detail,record.next_fire_at && '下次 '+automationTime(record.next_fire_at),
    last!=='—' && '最近 '+last].filter(Boolean).join(' · '));
  if (part==='rail') return `<span class="adot" title="${hint}">${total || '!'}</span>`;
  const counts=active.map(k=>{
    const [,icon,color]=automationKind(k);
    return `<i style="--ac:var(${color})">${ic(icon,10,2.2)}${record[k]}</i>`;
  }).join('') || '<i style="--ac:var(--rose)">!</i>';
  const badge=`<span class="abadge" title="${hint}" aria-label="${hint}">${counts}</span>`;
  return part==='top'?`<button data-act="mOpen" data-s="auto" aria-label="自动化 · ${hint}">${badge}</button>`:badge;
}
function automationPaint(scope,state) {
  for (const slot of document.querySelectorAll('[data-auto-scope]')) {
    const a=slot.dataset;
    if (a.autoScope===scope) slot.innerHTML=automationContent(scope,a.autoPart,a.autoBot,state);
  }
}
function automationLoad(scope,refresh=false) {
  const spaces=LIVE.spaces, owner=LIVE.uid;
  if (!LIVE.on || !spaces?.research?.id || scope!=='all' && !spaces[scope]?.id) return;
  const previous=automationStates.get(scope);
  if (previous?.spaces===spaces && previous.owner===owner && !refresh) return previous;
  const state={spaces,owner};
  automationStates.set(scope,state);
  const current=()=>spaces===LIVE.spaces && owner===LIVE.uid && LIVE.on && automationStates.get(scope)===state;
  const query=scope==='all'?'':'?workspace='+encodeURIComponent(scope);
  state.ready=API.get('/v1/automation/overview'+query).then(response=>{
    if (current()) state.data=automationCheck(response,scope,spaces);
  }).catch(()=>{state.failed=true}).finally(()=>{if(current()) automationPaint(scope,state)});
  return state;
}
function automationMemberBadge(key,part) {
  if (key==='g') return automationSlot(S.ws,part);
  return LIVE.idOf[key]?automationSlot(S.ws,part,LIVE.idOf[key]):'';
}
function automationSlot(scope,part,id='') {
  const state=automationLoad(scope);
  const tag=part==='overview'?'div':'span';
  return `<${tag} data-auto-scope="${esc(scope)}" data-auto-part="${part}" data-auto-bot="${esc(id)}">${automationContent(scope,part,id,state || {failed:true})}</${tag}>`;
}
function automationRefresh() {
  if (!LIVE.on) return;
  automationStates.clear();
  const visible=new Set(Array.from(document.querySelectorAll('[data-auto-scope]'),e=>e.dataset.autoScope));
  for (const scope of visible) automationLoad(scope);
}
const sampleAutomation=SEC.auto;
SEC.auto=()=>{
  if (!LIVE.on) return sampleAutomation();
  const scope=S.mg.ws;
  return mgH(scope==='all'?'全部自动化':'自动化',(scope==='all'?'全局去重，含未分配 Bot。':'')+
    '这里只看不改，修改请到日常例程、科研规则或对应的 Bot。暂停或预算不足时会跳过。',
    '<button class="btn sm2" data-automation-refresh>刷新</button>')+automationSlot(scope,'overview');
};
document.addEventListener('click',e=>{
  if (!e.target.closest('[data-automation-refresh]') || S.mg.s!=='auto' || !LIVE.on) return;
  const scope=S.mg.ws;
  const state=automationLoad(scope,true);
  if (state) automationPaint(scope,state);
});
setInterval(()=>{if(document.visibilityState==='visible') automationRefresh()},60000);
