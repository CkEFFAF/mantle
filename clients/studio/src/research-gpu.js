/* m32 §§4.5–4.6. One read-only projection for the GPU tab, the assistant
 * and its pin. A worker reports at least once a minute; expire after two
 * heartbeats even if the next network read never completes. */
const gpuLifetime = 120000, gpuInterval = 30000;
let researchGpu = null;
const gpuVisible = () => document.visibilityState === 'visible' &&
  !!document.querySelector('[data-live-gpu],[data-resource-gpu],[data-account-gpu]');
const gpuCurrent = s => !!s && researchGpu===s && s.scope===liveResearchScope() && s.owner===LIVE.uid;
const gpuNumber = (v,max) => Number.isSafeInteger(v) && v>=0 && v<=max;
const gpuLabel = (name,fallback) => typeof name==='string' && /^[\p{L}\p{M}\p{N} ._()+®™-]{1,120}$/u.test(name)
  && name.trim() ? name.trim() : fallback;

// The GPU feed has no device status or display name. Only use the authenticated
// registry's online, non-revoked devices. The current feed is owner-only.
async function gpuDevices(s) {
  const devices = new Map(), visited = new Set();
  let cursor = null;
  do {
    const page = await API.get('/v1/devices?limit=100'+(cursor?'&cursor='+cursor:''));
    if (!gpuCurrent(s)) return;
    if (!Array.isArray(page.items) || page.items.length>100) throw new Error('devices');
    for (const d of page.items) {
      if (!researchId(d?.id) || d.status!=='online' || d.revoked_at!==null || 'shared_by' in d) continue;
      devices.set(d.id,gpuLabel(d.name,'设备 · '+d.id.slice(-8)));
    }
    cursor = page.next_cursor;
    if (cursor!==null && (!researchId(cursor) || visited.has(cursor) || !page.items.length)) throw new Error('cursor');
    visited.add(cursor);
  } while (cursor);
  return devices;
}
function gpuCards(s,devices,queue,samples) {
  if (queue?.scope_id!==s.scope || !Array.isArray(queue.allowed_devices) ||
      !queue.allowed_devices.every(researchId) || !Array.isArray(queue.running) ||
      !Array.isArray(samples) || samples.length>512) throw new Error('gpu');
  const allowed = new Set(queue.allowed_devices), assigned = new Set();
  for (const item of queue.running) {
    if (item?.scope_id!==s.scope || !['running','dispatching'].includes(item.state)) throw new Error('queue');
    if (!researchId(item.device_id) || !Array.isArray(item.resources?.assigned)) continue;
    for (const n of item.resources.assigned) if (gpuNumber(n,63)) assigned.add(item.device_id+'/'+n);
  }
  const now = s.clock.now(), cards = new Map();
  for (const g of samples) {
    if (!devices.has(g?.device_id) || (allowed.size && !allowed.has(g.device_id)) ||
        !gpuNumber(g.index,63)) continue;
    const key = g.device_id+'/'+g.index;
    if (cards.has(key)) { cards.set(key,null); continue }
    if (!gpuNumber(g.util_pct,100) || !gpuNumber(g.mem_total_mb,2147483647) || !g.mem_total_mb ||
        !gpuNumber(g.mem_used_mb,g.mem_total_mb) || typeof g.idle!=='boolean' ||
        typeof g.sampled_at!=='string' || !/T.*(?:Z|[+-]\d\d:\d\d)$/.test(g.sampled_at)) continue;
    const sample = Date.parse(g.sampled_at);
    if (!Number.isFinite(sample) || sample>now || now-sample>=gpuLifetime) continue;
    // Do not retain processes, OS users, GPU UUIDs or queue payloads.
    const state = assigned.has(key)?'me':g.idle?'free':'other';
    cards.set(key,{device:g.device_id, title:devices.get(g.device_id), index:g.index,
      model:gpuLabel(g.name,'GPU'), state, util:g.util_pct, used:g.mem_used_mb,
      total:g.mem_total_mb, expires:sample+gpuLifetime});
  }
  return [...cards.values()].filter(Boolean).sort((a,b)=>a.device.localeCompare(b.device)||a.index-b.index);
}

function gpuPaint() {
  for (const panel of document.querySelectorAll('[data-account-gpu]')) {
    panel.dispatchEvent(new Event('mantle-gpu'));
  }
  gpuPanels();
  resourceView?.paint();
}
function gpuPanels() { for (const panel of document.querySelectorAll('[data-live-gpu]')) panel.outerHTML = liveGpuPanel() }
function liveGpuReset() {
  if (!researchGpu) return;
  clearTimeout(researchGpu.timer);
  clearTimeout(researchGpu.expiry);
  researchGpu = null;
  gpuPaint();
}
function gpuExpire(s) {
  if (!gpuCurrent(s)) return;
  clearTimeout(s.expiry);
  const now = s.clock.now();
  s.cards = s.cards.filter(c=>c.expires>now);
  if (s.cards.length) {
    const next = Math.min(...s.cards.map(c=>c.expires));
    s.expiry = setTimeout(()=>gpuExpire(s),next-now);
  }
  gpuPaint();
}
async function gpuLoad(s) {
  if (!gpuCurrent(s) || s.loading) return;
  if (!gpuVisible()) { liveGpuReset(); return }
  clearTimeout(s.timer);
  s.loading = true;
  const query = '?scope='+encodeURIComponent(s.scope);
  try {
    const [devices,queue,rows] = await Promise.all([gpuDevices(s),
      API.get('/v1/research/queue'+query), API.get('/v1/research/gpus'+query)]);
    if (!gpuCurrent(s)) return;
    s.cards = gpuCards(s,devices,queue,rows);
    s.failed = false;
  } catch {
    s.cards = [];
    s.failed = true;
  } finally {
    s.loading = false;
    if (gpuCurrent(s)) {
      if (!gpuVisible()) liveGpuReset();
      else {
        s.timer = setTimeout(()=>gpuLoad(s),gpuInterval);
        gpuExpire(s);
      }
    }
  }
}
function liveGpuBind(clock=Date) {
  const scope = liveResearchScope();
  // What the devices measured comes with the resource view.
  if (LIVE.on && !resourceView && gpuVisible()) void deskView().catch(()=>{});
  if (!LIVE.on || !scope || !scope.startsWith('user:'+LIVE.uid+'/domain:research/project:') ||
      !researchProjects.has(scope) || !gpuVisible()) { liveGpuReset(); return }
  if (gpuCurrent(researchGpu)) return;
  liveGpuReset();
  researchGpu = {scope,owner:LIVE.uid,cards:[],clock};
  void gpuLoad(researchGpu);
}
document.addEventListener('visibilitychange',()=>liveGpuBind());
document.addEventListener('click',e=>{
  if (e.target.closest('[data-live-gpu] [data-gpu-refresh],[data-resource-refresh]')) {
    if (gpuCurrent(researchGpu)) void gpuLoad(researchGpu);
    if (e.target.closest('[data-gpu-refresh]')) resourceView?.read(true);
  }
  if (!e.target.closest('[data-gpu-open]')) return;
  const changed = S.ws!=='research';
  S.ws = 'research';
  S.xm = false;
  S.fs = S.addMenu = S.maxG = S.xmWin = null;
  desk?.windows.close('gpu');
  openPanel('gpu');
  render();
  if (changed) void loadMessages(S.ws,S.conv[S.ws]);
});

// Devices without samples from an experiment show what they themselves reported.
function gpuFromDevices(groups) {
  for (const d of resourceView?.cards() || []) if (!groups.has(d.id)) groups.set(d.id, d.load.gpus.map(g => {
    const used = g.mem_used_mb || 0, util = g.util_pct ?? 0;
    return {device:d.id,title:gpuLabel(d.name,'设备'),index:g.index,model:gpuLabel(g.name,'GPU'),state:util>=10||used>1500?'other':'free',util,used,total:g.mem_total_mb||0,live:true,at:d.load_at};
  }));
  return groups;
}
function gpuDisplay() {
  const s = researchGpu, groups = new Map();
  if (!gpuCurrent(s)) return {groups:gpuFromDevices(groups),message:liveResearchScope()?'正在读取 GPU 状态…':'请选择科研项目'};
  const now = s.clock.now();
  for (const c of s.cards) {
    if (c.expires<=now) continue;
    if (!groups.has(c.device)) groups.set(c.device,[]);
    groups.get(c.device).push(c);
  }
  gpuFromDevices(groups);
  const message = s.loading?'正在读取 GPU 状态…':s.failed?'GPU 状态不可用':'暂无在线设备的有效 GPU 采样';
  return {groups,message};
}
const gpuTime = at => new Date(at).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'});
const gpuState = {me:'项目占用',free:'空闲',other:'占用'};
const gpuCount = cards => '空闲 '+cards.filter(c=>c.state==='free').length+'/'+cards.length;
const gpuMemory = c => (c.used/1024).toFixed(1)+' / '+(c.total/1024).toFixed(1)+' GiB';
function liveGpuSummary() {
  const {groups} = gpuDisplay();
  return groups.size ? 'GPU '+gpuCount([...groups.values()].flat()) : 'GPU 不可用';
}
function liveGpuMini() {
  const {groups,message} = gpuDisplay();
  const detail = '<div class="row"><button class="link" data-gpu-open>GPU 详情</button></div>';
  if (!groups.size) return `<div class="small muted" role="status">${message}</div>`+detail;
  return [...groups.values()].map(cards=>`<div class="row small"><b style="overflow-wrap:anywhere">${esc(cards[0].title)}</b>
    <span class="muted num">${gpuCount(cards)}</span></div>
    <div class="gpus">${cards.map(c=>{
      const label = `GPU ${c.index} · ${gpuState[c.state]} · ${c.util}% · ${gpuMemory(c)}`;
      return `<span class="g-${c.state}" title="${label}" aria-label="${label}">${c.index}</span>`;
    }).join('')}</div>`).join('')+detail;
}
function liveGpuPanel() {
  const {groups,message} = gpuDisplay();
  const body = [...groups.values()].map(cards=>`<section>
    <div class="row" style="flex-wrap:wrap"><b style="overflow-wrap:anywhere">${esc(cards[0].title)}</b>
      <span class="small muted num">${gpuCount(cards)}${cards[0].at?' · '+gpuTime(cards[0].at)+' 更新':''}</span></div>
    <div style="overflow-x:auto"><div style="min-width:400px">${cards.map(c=>`<div class="gpurow">
      <b class="num">GPU ${c.index}</b>
      <span class="small" style="color:var(${c.state==='free'?'--ok':c.state==='me'?'--accent':'--muted'})">${gpuState[c.state]}</span>
      <span title="${esc(c.model)}" style="overflow:hidden;white-space:nowrap;text-overflow:ellipsis">${esc(c.model)}</span>
      <span class="bar"><i style="width:${c.util}%;background:var(${c.state==='me'?'--accent':'--faint'})"></i></span>
      <span class="small num" style="text-align:right">${c.util}% · ${gpuMemory(c)}</span></div>`).join('')}</div></div>
  </section>`).join('');
  const notes = resourceView?.notes() || '', busy = !!researchGpu?.loading || !!resourceView?.busy();
  return `<div class="pad" data-live-gpu style="display:grid;grid-template-columns:minmax(0,1fr);gap:12px">
    <div class="row" style="flex-wrap:wrap"><b>${liveGpuSummary()}</b>
      <button class="btn sm2" data-gpu-refresh ${busy?'disabled':''}>${ic('refresh',14)}${busy?'读取中':'刷新'}</button>
    </div>${body||notes?body+notes:gpuEmpty(message)}</div>`;
}
function gpuEmpty(message) {
  if (message.startsWith('正在读取')) return uiState('loading',message,{lines:3});
  if (message === '请选择科研项目') return uiState('pick',message,{icon:'flask'});
  if (message === 'GPU 状态不可用') return uiState('error',message);
  return uiState('empty',message,{icon:'monitor',hint:'设备客户端在线并上报 GPU 采样后，这里显示每张卡的占用与显存。'});
}
