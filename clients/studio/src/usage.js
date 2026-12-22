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
    '<div data-figures></div>';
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
