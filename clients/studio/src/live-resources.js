/* The header pins and the assistant consume the same account snapshots.
 * Updating a snapshot must never re-render the composer or the workspace. */
let liveResources=null;
const priceNames=new Map([['peak','高峰'],['off_peak','低谷'],['standard','标准']]);
const goWindows=[['rolling_5h','5 小时窗口'],['weekly','本周'],['monthly','本月']];
const currentResources=()=>liveResources?.owner===LIVE.uid ? liveResources : null;
function resourceZone() {
  const tz=LIVE.me?.time_zone || Intl.DateTimeFormat().resolvedOptions().timeZone;
  try { return new Intl.DateTimeFormat('zh-CN',{timeZone:tz}).resolvedOptions().timeZone }
  catch { return 'UTC' }
}
function resourceTime(value,opts={month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}) {
  return Number.isFinite(Date.parse(value)) ?
    new Intl.DateTimeFormat('zh-CN',{...opts,timeZone:resourceZone()}).format(new Date(value)) : '—';
}
function resourceHour() {
  return Number(new Intl.DateTimeFormat('en-GB',{hour:'2-digit',hourCycle:'h23',timeZone:resourceZone()}).format(new Date()));
}
function usageWindows(windows) {
  if (!Array.isArray(windows)) return [];
  return goWindows.map(([key,label])=>{
    const items=windows.filter(w=>w?.kind===key);
    const w=items.length===1?items[0]:null;
    const reset=w?.resets_at, observed=w?.observed_at;
    if (!w || !Number.isFinite(Date.parse(observed)) ||
        typeof w.percent_used!=='string' || Number(w.percent_used)>100 || !/^\d{1,5}(\.\d+)?$/.test(w.percent_used))
      return {label};
    return {label,reset,observed,percent:Number(w.percent_used),warn:['near','limited'].includes(w.status)};
  });
}
function resourceCards(rows) {
  if (!Array.isArray(rows)) throw new Error();
  const ds=[],oc=[],seen=new Set();
  for (const row of rows) {
    if (!['opencode_go','deepseek'].includes(row?.kind)) continue;
    if (!researchId(row.account_id) || seen.has(row.account_id) || typeof row.label!=='string') throw new Error();
    seen.add(row.account_id);
    const label=row.label;
    if (row.kind==='opencode_go') {
      oc.push({label,windows:usageWindows(row.windows)});
      continue;
    }
    const hours=Array.isArray(row.hours) && row.hours.length===24 && row.hours.every(h=>priceNames.has(h))? row.hours : [];
    const balances=[];
    for (const b of row.balances||[]) {
      if (typeof b?.currency==='string' && /^[a-z]{3}$/i.test(b.currency) &&
          typeof b.total==='string' && /^-?\d{1,18}(\.\d+)?$/.test(b.total))
        balances.push({currency:b.currency.toUpperCase(),total:b.total,at:resourceTime(b.observed_at)});
    }
    ds.push({label,hours,balances,period:row.period,next:row.next_switch_at});
  }
  return {ds,oc};
}
const resourceExpired=value=>value!==null && !(Date.parse(value)>Date.now());
function pricePeriod(card) {
  return card && !resourceExpired(card.next) && priceNames.get(card.period) || '未更新';
}
function priceStrip(card,mini=false) {
  if (!card?.hours.length || resourceExpired(card.next)) return '';
  const now=resourceHour();
  return `<span class="${mini?'strip-mini':'strip'}">${card.hours.map((band,h)=>{
    const color=band==='peak'?'--peak':band==='off_peak'?'--off':'--faint';
    return `<i class="${now===h?'now':''}" style="background:var(${color})" title="${h}:00 · ${priceNames.get(band)}"></i>`;
  }).join('')}</span>`;
}
function priceCard(card) {
  const next=pricePeriod(card)==='未更新'||!card.next?'':resourceTime(card.next,{hour:'2-digit',minute:'2-digit'})+' 切换';
  return `<section class="xm-sec" data-resource-card="ds"><h4>${esc(card.label)} <span class="pill ${card.period==='peak'?'warn':'off'}">${pricePeriod(card)}</span></h4>
    ${priceStrip(card)}<div class="row small muted"><span>${esc(resourceZone())} · 按配置时段</span><span>${esc(next)}</span></div>
    ${card.balances.map(b=>`<div class="row"><span class="muted">余额 · ${esc(b.at)}</span><span class="num">${b.currency} ${b.total}</span></div>`).join('')||'<span class="small muted">暂无余额数据</span>'}</section>`;
}
function goCard(card) {
  return `<section class="xm-sec" data-resource-card="oc"><h4>${esc(card.label)}</h4>${card.windows.map(w=>{
    if (w.percent==null || resourceExpired(w.reset)) return `<div class="row"><span>${w.label}</span><span class="small muted">${w.percent==null?'暂无数据':'已重置，待刷新'}</span></div>`;
    const reset=w.reset?' · '+resourceTime(w.reset)+' 重置':'';
    return `<div class="row" title="更新于 ${esc(resourceTime(w.observed))}"><span>${w.label}</span>
      <span class="num">${w.percent}%${esc(reset)}</span></div><div class="bar ${w.warn?'warn':''}"><i style="width:${Math.min(100,w.percent)}%"></i></div>`;
  }).join('')||'<span class="small muted">暂无窗口数据</span>'}</section>`;
}
function resourcePin(key) {
  const data=currentResources();
  let label,content;
  if (key==='ds') {
    const card=data?.ds.find(c=>!resourceExpired(c.next)), period=pricePeriod(card);
    label='DeepSeek · '+(card?.label||'')+' · '+period;
    content=priceStrip(card,true)+`<span class="small">${period}</span>`;
  } else if (key==='oc') {
    // With several subscriptions surface the most used fresh rolling window.
    const fresh=data?.oc.filter(c=>c.windows[0]?.percent!=null && !resourceExpired(c.windows[0].reset))
      .sort((a,b)=>b.windows[0].percent-a.windows[0].percent)[0];
    const w=fresh?.windows[0], pct=w?w.percent+'%':'—';
    label='OpenCode Go · '+(fresh?.label||'')+' · 5 小时窗口 '+pct;
    content=`<span class="meter-ring" style="--p:${Math.min(100,w?.percent||0)};--c:var(${w?.warn?'--warn':'--accent'})"></span><span class="small num">${pct}</span>`;
  } else {
    label=liveGpuSummary();
    content=`<span class="small">${esc(label)}</span>`;
  }
  return `<button class="chip" data-act="xmWin" data-w="res" data-resource-pin="${key}" ${key==='gpu'?'data-resource-gpu':''}
    title="${esc(label)}" aria-label="${esc(label)}">${content}</button>`;
}
function liveResourcePins() {
  return ['ds','oc','gpu'].filter(key=>S.pins[key]).map(resourcePin).join('');
}
function resourceCardsBody(key) {
  const s=currentResources(), cards=s?.[key];
  if (cards?.length) return cards.map(key==='ds'?priceCard:goCard).join('');
  return uiAuto(s?.failed?'读取失败':s?.loading?'正在读取…':'暂无账户数据',{compact:true,icon:'chart'});
}
function liveResourceBody(pin) {
  return `<div class="xm-win-b scroll">
    <div class="row small muted"><span>模型账户 · 上次同步的用量</span><button class="btn sm2" data-resource-refresh>刷新</button></div>
    <section class="xm-sec"><h4>DeepSeek ${pin('ds')}</h4><div data-resource-list="ds">${resourceCardsBody('ds')}</div></section>
    <section class="xm-sec"><h4>OpenCode Go ${pin('oc')}</h4><div data-resource-list="oc">${resourceCardsBody('oc')}</div></section>
    <section class="xm-sec"><h4>GPU ${pin('gpu')}</h4><div data-resource-gpu data-resource-devices>${liveGpuMini()}</div></section></div>`;
}
function liveResourcePaint(usage=false) {
  for (const pin of document.querySelectorAll('#top [data-resource-pin]')) {
    const key=pin.dataset.resourcePin;
    if (!usage && key!=='gpu') continue;
    const focused=document.activeElement===pin;
    pin.outerHTML=resourcePin(key);
    if (focused) document.querySelector('[data-resource-pin="'+key+'"]')?.focus({preventScroll:true});
  }
  const devices=document.querySelector('#xmWin [data-resource-devices]');
  if (devices) devices.innerHTML=liveGpuMini();
  if (!usage) return;
  for (const panel of document.querySelectorAll('#xmWin [data-resource-list]'))
    panel.innerHTML=resourceCardsBody(panel.dataset.resourceList);
  const button=document.querySelector('#xmWin [data-resource-refresh]');
  if (button) button.disabled=!!currentResources()?.loading;
}
function liveResourceBind(force=false) {
  if (!LIVE.on || document.visibilityState!=='visible' || !document.querySelector('[data-resource-list],[data-resource-pin=ds],[data-resource-pin=oc]')) return;
  let s=currentResources();
  if (!s) s=liveResources={owner:LIVE.uid,ds:[],oc:[],due:0};
  if (s.loading || !force && Date.now()<s.due) return;
  s.loading=true;
  clearTimeout(s.timer);
  void API.get('/v1/usage/cards?'+new URLSearchParams({tz:resourceZone()})).then(rows=>{
    if (s!==currentResources()) return;
    Object.assign(s,resourceCards(rows),{failed:false});
  }).catch(()=>{ s.ds=[]; s.oc=[]; s.failed=true }).finally(()=>{
    if (s!==currentResources()) return;
    s.loading=false;
    liveResourcePaint(true);
    const now=Date.now();
    const deadlines=[...s.ds.map(c=>c.next),...s.oc.flatMap(c=>c.windows.map(w=>w.reset))]
      .map(x=>Date.parse(x)).filter(t=>t>now);
    s.due=Math.min(now+60000,...deadlines);
    s.timer=setTimeout(()=>{ liveResourcePaint(true); liveResourceBind() },Math.max(100,s.due-now));
  });
}
function resourcePriceAnswer() {
  const rows=currentResources()?.ds || [];
  const summary=rows.map(card=>card.label+' · '+pricePeriod(card)).join('，');
  return (summary?summary+'。':'')+'缺少同一任务的完整报价，无法判断哪项最便宜。';
}
document.addEventListener('visibilitychange',()=>liveResourceBind(true));
document.addEventListener('click',e=>{
  if (e.target.closest('[data-resource-refresh]')) liveResourceBind(true);
});

resourceView = {
  pins:liveResourcePins,body:liveResourceBody,price:resourcePriceAnswer,
  bind() { liveResourceBind(); liveGpuBind() }
};
