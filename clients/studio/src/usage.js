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

// How far one task may go (0011 §4.7). The server gives each range; a value left at its default is not sent.
const runNames={steps:['内置 Bot 步数','步','一次任务里最多想多少轮。到了会先汇报做了什么、还剩什么'],
  tool_failures:['同一操作连续失败','次','同样的操作失败这么多次就停下，并汇报做到哪了。换着办法试时，放宽到 4 倍'],
  agent_minutes:['本地 Agent 单次时长','分钟','Codex、Claude Code 等一次任务最多运行多久。后台命令不受限制'],
  agent_requests:['本地 Agent 请求批准','次','一次任务里最多向你请求几次。已放权的操作不计'],
  handoffs:['Bot 之间转交','次','由你的一个请求引出的转交总数'],
  wakes:['自动叫醒','次 / 天','24 小时内最多几次。后台命令按每个 Bot 计，提醒按每个项目计']};
const runValid=d=>d && count(d.version) && d.limits && Object.values(d.limits).every(l=>[l.value,l.default,l.least,l.most].every(count));
// The ranges span up to four orders of magnitude, so the slider moves over round numbers.
function runStops({least,most,default:usual}) {
  const all=new Set([least,usual,most]);
  for (let p=1;p<=most;p*=10) for (const n of [1,1.5,2,3,4,5,6,8]) if (Number.isInteger(n*p) && n*p>least && n*p<most) all.add(n*p);
  return [...all].sort((a,b)=>a-b);
}
const runRead=text=>/^\d{1,9}$/.test(text=text.replace(/[\s,，]/g,'')) ? Number(text) : NaN;
function mountRuns(root,{API,esc,current}) {
  let data=null,draft={},stops={},busy=false;
  const keys=()=>Object.keys(runNames).filter(k=>data.limits[k]);
  const good=k=>draft[k]>=data.limits[k].least && draft[k]<=data.limits[k].most;
  const edited=()=>keys().filter(k=>draft[k]!==data.limits[k].value);
  const say=text=>{const at=root.querySelector('[role=status]');if(at)at.textContent=text};
  // Everything that depends on the numbers, without touching what is being typed or dragged.
  const show=(except)=>{
    for (const k of keys()) {
      const l=data.limits[k],row=root.querySelector(`[data-run="${k}"]`),range=row.querySelector('[type=range]'),field=row.querySelector('.rlnum input'),ok=good(k);
      const near=ok ? stops[k].reduce((best,n,i)=>Math.abs(n-draft[k])<Math.abs(stops[k][best]-draft[k])?i:best,0) : Number(range.value);
      if (range!==except) range.value=near;
      range.style.setProperty('--at',near/(stops[k].length-1)*100+'%');
      range.setAttribute('aria-valuetext',ok ? format(draft[k])+' '+runNames[k][1] : '超出范围');
      if (field!==except) field.value=Number.isNaN(draft[k]) ? field.value : format(draft[k]);
      row.classList.toggle('bad',!ok);
      field.setAttribute('aria-invalid',String(!ok));
      const usual=row.querySelector('[data-run-default]');
      usual.disabled=draft[k]===l.default;
      usual.textContent=usual.disabled ? '默认值' : '恢复默认 '+format(l.default);
    }
    const n=edited().length;
    root.querySelector('.rlact').hidden=!n && !busy;
    root.querySelector('[data-run-count]').textContent=`${n} 项改动还没保存`;
    root.querySelector('[data-run-save]').disabled=busy || !keys().every(good);
    root.querySelector('[data-run-undo]').disabled=busy;
    root.querySelector('[data-run-reset]').hidden=keys().every(k=>draft[k]===data.limits[k].default);
  };
  const fill=()=>{draft=Object.fromEntries(keys().map(k=>[k,data.limits[k].value]));stops=Object.fromEntries(keys().map(k=>[k,runStops(data.limits[k])]))};
  const paint=()=>{
    fill();
    root.innerHTML=`<div class="rlh"><div><h3 class="mg3">单次任务上限</h3><p class="small muted">防止任务停不下来，从下一次任务开始生效。花费另由限额控制。</p></div>
      <button type="button" class="link small" data-run-reset>全部恢复默认</button></div>
      <form class="sgbox runlim" novalidate>${keys().map(k=>{
        const l=data.limits[k],[name,unit,help]=runNames[k];
        return `<div class="rl" data-run="${k}"><div class="rlt"><b id="run-${k}">${name}</b><small>${help}</small></div>
          <div class="rls"><input type="range" min="0" max="${stops[k].length-1}" step="1" aria-labelledby="run-${k}"><span class="rle" id="run-${k}-range"><span>${format(l.least)}</span><span class="sr-only">到</span><span>${format(l.most)}</span></span></div>
          <div class="rlv"><label class="rlnum"><input name="${k}" type="text" inputmode="numeric" autocomplete="off" maxlength="11" aria-labelledby="run-${k}" aria-describedby="run-${k}-range"><em>${unit}</em></label>
          <button type="button" class="link" data-run-default></button></div></div>`;
      }).join('')}<div class="rlact" hidden><span class="small" data-run-count></span><button type="button" class="btn sm2" data-run-undo>放弃</button><button class="btn primary sm2" data-run-save>保存</button></div></form>
      <p class="small muted rlsay" role="status"></p>`;
    show();
  };
  const save=async()=>{
    // One left at its default follows the default if that changes later.
    const values=Object.fromEntries(keys().filter(k=>draft[k]!==data.limits[k].default).map(k=>[k,draft[k]]));
    busy=true;show();say('正在保存…');
    try {
      data=await API.req('PUT','/v1/run-limits',{version:data.version,values});
      busy=false;
      if (current()) {paint();say('已保存，下一次任务开始生效')}
    } catch (error) {
      busy=false;
      if (!current()) return;
      if (error.status===409) {await load();say('别处刚改过，已显示最新的值，请再改一次');return}
      show();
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
  const rowOf=el=>el.closest('[data-run]')?.dataset.run;
  root.addEventListener('input',e=>{
    const k=rowOf(e.target);
    if (!k) return;
    draft[k]=e.target.type==='range' ? stops[k][Number(e.target.value)] : runRead(e.target.value);
    say('');show(e.target);
  });
  // Leaving a field that holds no number puts the last saved one back.
  root.addEventListener('change',e=>{
    const k=rowOf(e.target);
    if (!k || e.target.type==='range') return;
    if (Number.isNaN(draft[k])) draft[k]=data.limits[k].value;
    show();
  });
  root.addEventListener('keydown',e=>{
    const k=e.target.closest?.('.rlnum') && rowOf(e.target),way={ArrowUp:1,ArrowDown:-1}[e.key];
    if (!k || !way || !good(k)) return;
    e.preventDefault();
    draft[k]=Math.max(data.limits[k].least,Math.min(data.limits[k].most,draft[k]+way));show();
  });
  root.addEventListener('submit',e=>{
    e.preventDefault();
    if (busy || !edited().length) return;
    const bad=keys().find(k=>!good(k));
    if (bad) {
      const l=data.limits[bad];
      say(`${runNames[bad][0]}要填 ${format(l.least)}–${format(l.most)} 的整数`);
      root.querySelector(`[name=${bad}]`).focus();return;
    }
    void save();
  });
  root.addEventListener('click',e=>{
    const b=e.target.closest('button');
    if (!b || busy || !data) return;
    if (b.matches('[data-run-default]')) {const k=rowOf(b);draft[k]=data.limits[k].default;show();root.querySelector(`[name=${k}]`).focus()}
    else if (b.matches('[data-run-reset]')) {for (const k of keys()) draft[k]=data.limits[k].default;show()}
    else if (b.matches('[data-run-undo]')) {fill();say('');show()}
  });
  return load();
}
const RUN_CSS=`.rlh{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;margin:8px 0 10px}.rlh p{margin:2px 0 0}.rlh .link{flex:none}
.rl{display:grid;grid-template-columns:minmax(0,1fr) minmax(140px,220px) 148px;align-items:center;gap:6px 28px;padding:14px 18px;border-top:1px solid var(--line2)}.rl:first-child{border-top:0}
.rlt b,.rlt small{display:block}.rlt b{font-size:14px;font-weight:600}.rlt small{margin-top:2px;font-size:12.5px;line-height:1.5;color:var(--muted)}
.rls{display:grid;gap:4px}.rle{display:flex;justify-content:space-between;font-size:11.5px;color:var(--muted);font-variant-numeric:tabular-nums}
.rls input{-webkit-appearance:none;appearance:none;width:100%;height:18px;margin:0;background:none;cursor:pointer}
.rls input::-webkit-slider-runnable-track{height:4px;border-radius:2px;background:linear-gradient(90deg,var(--accent) var(--at,0%),var(--line) var(--at,0%))}.rls input::-moz-range-track{height:4px;border-radius:2px;background:var(--line)}.rls input::-moz-range-progress{height:4px;border-radius:2px;background:var(--accent)}
.rls input::-webkit-slider-thumb{-webkit-appearance:none;width:16px;height:16px;margin-top:-6px;border:2px solid var(--accent);border-radius:50%;background:var(--surface);box-shadow:0 1px 3px var(--shadow)}.rls input::-moz-range-thumb{box-sizing:border-box;width:16px;height:16px;border:2px solid var(--accent);border-radius:50%;background:var(--surface)}
.rls input:focus-visible{outline:2px solid var(--accent);outline-offset:3px;border-radius:9px}
.rlv{display:grid;gap:3px}.rlnum{display:flex;align-items:center;gap:6px;height:34px;padding:0 12px;border:1px solid var(--line);border-radius:9px;background:var(--surface);cursor:text}.rlnum:focus-within{border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft)}
.rlnum input{flex:1;width:0;min-width:0;padding:0;border:0;outline:0;background:none;color:inherit;font:inherit;font-size:14px;font-weight:600;text-align:right;font-variant-numeric:tabular-nums}.rlnum em{flex:none;font-style:normal;font-size:12.5px;color:var(--muted)}
.rlv .link{justify-self:end;font-size:11.5px;line-height:16px}.rlv .link:disabled{color:var(--muted);opacity:1;cursor:default;text-decoration:none}
.rl.bad .rlnum{border-color:var(--rose)}.rl.bad .rle{color:var(--rose);font-weight:600}
.rlact{position:sticky;bottom:0;display:flex;align-items:center;justify-content:flex-end;gap:8px;padding:10px 18px;border-top:1px solid var(--line);background:var(--surface)}.rlact>span{margin-right:auto}.runlim.sgbox{overflow:clip}.rlsay{min-height:18px;margin:8px 0 0}
@media (max-width:900px){.rl{grid-template-columns:minmax(0,1fr) 148px;gap:10px 16px}.rlt{grid-column:1/-1}}`;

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
