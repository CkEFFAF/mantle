// Model gateway estimates are not provider invoices. Never convert or add currencies.
const currencies={usd:'$',cny:'¥'};
const periods={day:'日',week:'周',month:'月',task:'单任务'};
const actions={warn:'提醒',ask:'询问',pause:'暂停',switch:'切换档案'};
const count=n=>Number.isSafeInteger(n) && n>=0;
const amount=v=>typeof v==='string' && /^\d+(?:\.\d+)?$/.test(v) && Number.isFinite(Number(v));
const decimal=v=>v.includes('.')?v.replace(/0+$/,'').replace(/\.$/,''):v;
const units=(unit,v)=>v==null?'—':Object.hasOwn(currencies,unit)?currencies[unit]+decimal(v):
  decimal(v)+(unit==='tokens'?' Token':' 次');
const valid=r=>r && count(r.tokens) && count(r.requests) && count(r.unpriced) && r.unpriced<=r.requests &&
  r.cost && typeof r.cost==='object' && !Array.isArray(r.cost) &&
  Object.entries(r.cost).every(([unit,v])=>Object.hasOwn(currencies,unit) && amount(v)) &&
  (r.unpriced===r.requests || Object.keys(r.cost).length>0);
const limitValid=l=>l && typeof l.label==='string' && Object.hasOwn(periods,l.period) &&
  Object.hasOwn(actions,l.action) && ['usd','cny','tokens','requests'].includes(l.unit) &&
  amount(l.amount) && (l.spent===null || amount(l.spent));
const cost=r=>Object.keys(currencies).filter(k=>k in r.cost).map(k=>units(k,r.cost[k])).join(' · ') ||
  (r.requests?'未计价':'—');
const unknown=r=>r.unpriced?`${r.unpriced} 次未计价`:'';
const format=n=>n.toLocaleString('zh-CN');

function validOverview(data,period,workspace) {
  return data?.period===period && data.workspace_id===(workspace?.id??null) &&
    valid(data.month) && valid(data.total) && Array.isArray(data.days) &&
    (period==='14d'?data.days.length===14:data.days.length>0 && data.days.length<=31) &&
    data.days.every(r=>valid(r) && /^\d{4}-\d\d-\d\d$/.test(r.key)) &&
    ['workspaces','bots','models'].every(k=>Array.isArray(data[k]) && data[k].every(r=>
      valid(r) && (r.key===null || typeof r.key==='string'))) &&
    (!workspace || data.workspaces.every(r=>r.key===workspace.id));
}

function summary(data,compact) {
  const {month,total}=data,today=data.days.at(-1);
  const stats=[['本月花费',cost(month),unknown(month)],['今天',cost(today),unknown(today)],
    ['调用',format(total.requests)+' 次',unknown(total)],['Token',format(total.tokens),'']];
  return `<div class="${compact?'v7sum':'mstats'}">${stats.map(([label,value,detail])=>
    `<div class="${compact?'v7s':'mgst'}"><span class="small muted">${label}</span>
      <b class="num" style="overflow-wrap:anywhere">${value}</b>${detail?`<small class="muted">${detail}</small>`:''}</div>`
  ).join('')}</div>`;
}

function chart(rows,unit) {
  const label=unit==='usd'?'美元':'人民币';
  const max=Math.max(...rows.map(r=>Number(r.cost[unit]??0)));
  const step=540/rows.length;
  return `<div class="mgcard"><b>每天花费（${label}）</b>
    <svg class="ubar" role="img" viewBox="0 0 560 140" aria-label="每天花费（${label}）"><path d="M10 120.5H550"/>${rows.map((r,i)=>{
      const v=r.cost[unit],x=10+(i+0.5)*step,h=max && v?Number(v)/max*100:0;
      const exact=v==null?(r.unpriced?'未计价':'—'):decimal(v);
      const top=v==null?'':exact.length<7?exact:Number(v).toPrecision(2);
      return `<g><title>${r.key} · ${exact} ${label} ${unknown(r)}</title>
        <rect x="${x-Math.min(step/3,12)}" y="${120-h}" width="${Math.min(step*2/3,24)}" height="${h}" rx="3"/>
        ${rows.length<=16 && top.length<=6?`<text${max && Number(v)===max?' class="pk"':''} x="${x}" y="${116-h}" text-anchor="middle">${top}</text>`:''}
        <text x="${x}" y="136" text-anchor="middle" class="muted${i%3?' od':''}">${r.key.slice(-2)}</text></g>`;
    }).join('')}</svg></div>`;
}

function bars(rows,labels,title,unit,esc) {
  const value=r=>unit?Number(r.cost[unit]??0):r.requests;
  const items=rows.filter(r=>!unit || Object.hasOwn(r.cost,unit));
  items.sort((a,b)=>value(b)-value(a) || String(a.key).localeCompare(String(b.key)));
  const peak=items.length?value(items[0]):0;
  return `<div class="mgcard"><b>${title}</b>${items.map(r=>{
    const label=esc(labels?.get(r.key) ?? (labels?'已移除':r.key));
    return `<div class="rbar" style="grid-template-columns:minmax(0,1fr) minmax(20px,1fr) auto">
      <span title="${label}">${label}</span><i><b style="width:${peak?value(r)/peak*100:0}%"></b></i>
      <em>${unit?units(unit,r.cost[unit]):format(r.requests)+' 次'}</em></div>`;
  }).join('')}</div>`;
}

function breakdown(data,spaces,bots,esc) {
  if (!data.total.requests) return '<p class="small muted">此范围内暂无用量。</p>';
  const workspaces=new Map(spaces.map(w=>[w.id,w.title])).set(null,'未分配');
  const names=new Map(bots.map(b=>[b.id,b.name])).set(null,'非 Bot');
  const known=Object.keys(currencies).filter(k=>Object.hasOwn(data.total.cost,k));
  return `<p class="small muted">${data.days[0].key} 至 ${data.days.at(-1).key} · ${cost(data.total)}
    ${data.total.unpriced?' · 未计价调用不计入花费':''}</p>`+
    (known.length?known:[null]).map(unit=>
    (unit?chart(data.days,unit):'')+`<div class="mgrow">
      ${bars(data.workspaces,workspaces,'按工作面',unit,esc)}
      ${bars(data.bots,names,'按 Bot',unit,esc)}
      ${bars(data.models,null,'按模型',unit,esc)}</div>`).join('')+
    (data.workspaces.reduce((sum,r)=>sum+r.requests,0)>data.total.requests?
      '<p class="small muted">同一调用可属于多个工作面，总计只算一次。</p>':'');
}

function limitTable(limits,esc) {
  const head='<h3 class="mg3">上限</h3>';
  if (!Array.isArray(limits) || !limits.every(limitValid)) return head+'<p role="status">暂时无法读取限额。</p>';
  if (!limits.length) return head+'<p class="small muted">尚未配置限额。</p>';
  return head+`<div class="tablewrap sgbox"><table class="ptab stab"><thead><tr><th scope="col">范围</th>
    <th scope="col" class="r">已用</th><th scope="col" class="r">上限</th><th scope="col">到上限时</th>
    </tr></thead><tbody>${limits.map(l=>`<tr><th scope="row">${esc(l.label)} · ${periods[l.period]}</th>
      <td class="r num" data-l="已用">${units(l.unit,l.spent)}</td><td class="r num" data-l="上限">${units(l.unit,l.amount)}</td>
      <td class="small" data-l="到上限时">${actions[l.action]}</td></tr>`).join('')}</tbody></table></div>`;
}

// How far one task may go (0011 §4.7). The server gives each range; an empty field is the default.
const runNames={steps:['内置 Bot 步数','步','一次任务里最多想多少轮。到了会先汇报做了什么、还剩什么'],
  tool_failures:['同一工具连续失败','次','连续失败这么多次就停下，不再重试'],
  agent_minutes:['本地 Agent 单次时长','分钟','Codex、Claude Code 等一次任务最多运行多久。后台命令不受限制'],
  agent_requests:['本地 Agent 请求批准','次','一次任务里最多向你请求几次。已放权的操作不计'],
  handoffs:['Bot 之间转交','次','由你的一个请求引出的转交总数'],
  wakes:['自动叫醒','次 / 24 小时','后台命令按每个 Bot 计，提醒按每个项目计']};
const runValid=d=>d && count(d.version) && d.limits && Object.values(d.limits).every(l=>[l.value,l.default,l.least,l.most].every(count));
function mountRuns(root,{API,esc,current}) {
  let data=null;
  const say=text=>{const at=root.querySelector('[role=status]');if(at)at.textContent=text};
  const paint=()=>{
    root.innerHTML=`<h3 class="mg3">单次任务上限</h3><p class="small muted">防止任务停不下来。改动从下一次任务开始生效，花费另由限额控制。</p>
      <form class="sgbox runlim" novalidate>${Object.keys(runNames).filter(k=>data.limits[k]).map(k=>{
        const l=data.limits[k],[name,unit,help]=runNames[k];
        return `<label class="srow"><span><b>${name}</b><small class="muted">${help}</small></span>
          <span class="runin"><input class="field num" type="number" inputmode="numeric" step="1" name="${k}" min="${l.least}" max="${l.most}" value="${l.value}" aria-describedby="run-${k}"><em>${unit}</em>
          <small class="muted" id="run-${k}">${format(l.least)}–${format(l.most)}，默认 ${format(l.default)}</small></span></label>`;
      }).join('')}<div class="runact"><span class="small muted" role="status"></span><button type="button" class="btn sm2" data-run-reset>恢复默认</button><button class="btn primary sm2" data-run-save>保存</button></div></form>`;
  };
  const save=async values=>{
    const buttons=root.querySelectorAll('.runact button');
    buttons.forEach(b=>{b.disabled=true});
    say('正在保存…');
    try {
      data=await API.req('PUT','/v1/run-limits',{version:data.version,values});
      if (current()) {paint();say('已保存')}
    } catch (error) {
      if (!current()) return;
      if (error.status===409) {await load();say('别处刚改过，已显示最新的值，请再改一次');return}
      buttons.forEach(b=>{b.disabled=false});
      say(error.status===422?'有数值超出范围':'没有保存，请重试');
    }
  };
  const load=async()=>{
    try {
      const found=await API.get('/v1/run-limits');
      if (!runValid(found)) throw Error();
      data=found;
      if (current()) paint();
    } catch {
      if (current()) {root.innerHTML='<h3 class="mg3">单次任务上限</h3><p role="alert">没有读到。<button type="button" class="btn sm2">重试</button></p>';root.querySelector('button').onclick=load}
    }
  };
  root.addEventListener('submit',e=>{
    e.preventDefault();
    const fields=[...e.target.querySelectorAll('input')],bad=fields.find(f=>!f.checkValidity());
    if (bad) {
      const l=data.limits[bad.name];
      say(`${runNames[bad.name][0]}要填 ${format(l.least)}–${format(l.most)} 的整数`);
      bad.focus();return;
    }
    void save(Object.fromEntries(fields.filter(f=>f.value!=='').map(f=>[f.name,Number(f.value)])));
  });
  root.addEventListener('click',e=>{if(e.target.closest('[data-run-reset]')) void save({})});
  return load();
}
const RUN_CSS=`.runlim .srow{display:flex;align-items:center;justify-content:space-between;gap:12px 20px;padding:12px 16px;border-top:1px solid var(--line2)}.runlim .srow:first-child{border-top:0}
.runlim .srow>span:first-child{flex:1;min-width:0}.runlim .srow b,.runlim .srow small{display:block}.runlim .srow b{font-weight:600;font-size:13.5px}.runlim .srow small{font-size:12px;line-height:1.5}
.runin{flex:none;display:grid;grid-template-columns:110px 90px;align-items:center;gap:2px 8px}.runin .field{width:110px;height:34px;text-align:right}.runin em{font-style:normal;font-size:12.5px;color:var(--muted)}.runin small{grid-column:1/-1}
.runact{display:flex;align-items:center;justify-content:flex-end;gap:8px;padding:12px 16px;border-top:1px solid var(--line2)}.runact [role=status]{margin-right:auto}
@media (max-width:760px){.runlim .srow{flex-direction:column;align-items:stretch}.runin{grid-template-columns:110px 1fr}}`;

export function mount(root,{cache,active,uid,workspace,API,esc,mgH,spaces,bots}) {
  let serial=0,expired=false;
  const current=()=>!expired && active() && root.isConnected;
  const session=settingsSession(API,uid,current,()=>{
    expired=true;
    root.textContent='账号状态已变化，请重新打开设置。';
  });
  const compact=Array.from(document.head.querySelectorAll('style')).some(s=>s.textContent.includes('.v7sum{'));
  const waiting=root.querySelector('.mgsk')?.outerHTML||'<p class="small muted ldg" role="status">正在读取用量…</p>';
  root.innerHTML=mgH('用量',(workspace?esc(workspace.title)+' · ':'')+'模型网关估算 · 按 UTC 自然日统计',
    `<select class="field" style="width:auto;height:32px" aria-label="时间范围">
      <option value="14d">最近 14 天</option><option value="month">本月</option></select>`)+
    '<div data-figures></div>'+(workspace?'':`<style>${RUN_CSS}</style><div data-runs></div>`);
  if (!workspace) void mountRuns(root.querySelector('[data-runs]'),{API,esc,current});
  const select=root.querySelector('select'),panel=root.querySelector('[data-figures]');
  async function read(force=false) {
    const seq=++serial,period=select.value;
    const path='/v1/usage/overview?period='+period+(workspace?'&workspace_id='+encodeURIComponent(workspace.id):'');
    try {
      if (!cache.has(path)) panel.innerHTML=waiting;
      await cache.swr(path,()=>session.read([path],workspace?[]:['/v1/usage/limits']),([data,limits])=>{
        if (!current() || seq!==serial) return;
        if (!validOverview(data,period,workspace)) throw Error();
        panel.innerHTML=summary(data,compact)+breakdown(data,spaces,bots,esc)+(workspace?'':limitTable(limits,esc));
      },{force,root:panel,active:()=>current() && seq===serial,verify:session.verify});
    } catch {
      if (current() && seq===serial) {
        panel.innerHTML='<div class="mgerr" role="alert"><p>暂时无法读取用量。</p><button class="btn sm2" type="button">重试</button></div>';
        panel.querySelector('button').onclick=()=>read(true);
      }
    }
  }
  select.onchange=()=>read();
  return read();
}
