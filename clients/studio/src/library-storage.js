/* Where the library is kept (m24 §9): the devices with their limits, the server's cache, and the form that
 * chooses them. Drawn inside the library page. */
const GB=1024**3;
const HOST_TROUBLE={folder:'这个文件夹写不进去，点「调整」换一个',outside:'这台设备没有允许 Mantle 用这个文件夹。换一个，或在那台电脑运行 mantle device allow --all 开放整台电脑',denied:'Mantle 没有权限写这个文件夹，点「调整」换一个',full:'已到上限或磁盘满了',refused:'设备拒绝写入',old_client:'客户端太旧，更新后才能存放'};
const size=n=>{const e=n?Math.min(Math.floor(Math.log(n)/Math.log(1024)),4):0;return Number((n/1024**e).toFixed(e>1&&n/1024**e<100?1:0))+' '+['B','KB','MB','GB','TB'][e]};
const whole=n=>Number.isSafeInteger(n) && n>=0;
const goodStorage=s=>typeof s?.supported==='boolean' && [1,2,3].includes(s.copies) && Array.isArray(s.hosts) &&
  ['cache_bytes','cached_bytes','files','bytes','waiting_files','waiting_bytes','lost_files','leaving_files'].every(k=>whole(s[k])) &&
  s.hosts.every(h=>typeof h?.device_id==='string' && typeof h.folder==='string' && whole(h.max_bytes) && whole(h.used_bytes));

function storageView({LIVE,esc,ic,session,active,moved,settled}) {
  // What the list shows about places is out of date once files have been copied or moved.
  const sign=s=>[s.waiting_files,s.leaving_files,s.cached_bytes,...s.hosts.flatMap(h=>[h.device_id,h.files])].join();
  const take=next=>{const old=data&&sign(data);data=next;if (old!==null&&old!==sign(next)) queueMicrotask(settled)};
  let data=null,devices=[],form=null,busy=false,note='';
  const path='/v1/library/storage';
  const known=id=>devices.find(d=>d.id===id);
  const name=id=>known(id)?.name||'已移除的设备';
  const online=id=>data?.hosts.find(h=>h.device_id===id)?.online ?? (known(id) && known(id).health!=='offline');
  const free=id=>{const l=known(id)?.load;return l?.disk_total_bytes?l.disk_total_bytes-l.disk_used_bytes:null};
  const bar=(used,most)=>`<i class="stbar${used/most>.9?' full':''}"><b style="width:${Math.max(used?2:0,Math.min(100,used/most*100)).toFixed(1)}%"></b></i>`;
  const cell=(head,used,most,sub,cls='')=>`<div class="stc ${cls}"><span class="sth">${head}</span><span class="num"><b>${size(used)}</b><small class="muted"> / ${size(most)}</small></span>${bar(used,most)}<small class="${cls==='bad'?'bad':'muted'}">${sub}</small></div>`;
  const duty=h=>h.role==='main'?'主存':'备份';
  function summary() {
    if (!data?.supported) return '';
    const spread=data.hosts.length,need=Math.min(data.copies,spread);
    if (!spread) return `<section class="stbox stone"><span class="stic">${ic('monitor',18)}</span><div><b>原件现在都放在云服务器</b><small class="muted">已用 ${size(data.cached_bytes)}${data.server_free_bytes!==null?`，服务器还能放 ${size(data.server_free_bytes)}`:''}。改放到你自己的设备后，云端只留最近用过的文件。</small></div>
      ${devices.length?'<button type="button" class="btn primary sm2" data-st="open">选择设备</button>':'<small class="muted">先在「账号与设备」里添加设备</small>'}</section>`;
    const hosts=data.hosts.map(h=>{
      const bad=h.error&&HOST_TROUBLE[h.error]||'';
      return cell(LIVE.dev(h.device_id,name(h.device_id),!h.online)+`<small class="muted">${duty(h)}</small>`,h.used_bytes,h.max_bytes,bad||`${h.files} 个文件${h.online?'':h.role==='main'?' · 离线，新文件先留在云端':' · 离线，上线后自动补齐'}`,bad?'bad':'');
    }).join('');
    const say=[data.lost_files&&`<span class="bad">${data.lost_files} 个文件在哪里都找不到了</span>`,
      data.waiting_files?`${data.waiting_files} 个文件（${size(data.waiting_bytes)}）还没存满 ${need} 份，设备在线时自动补齐`:data.files?`${data.files} 个文件都已存好`:'',
      data.leaving_files&&`正在从停用的设备上搬走 ${data.leaving_files} 个文件`].filter(Boolean).join(' · ');
    return `<section class="stbox"><div class="stgrid">${hosts}${cell(`<span class="dvt stcloud">${ic('globe',12)}云端缓存</span>`,data.cached_bytes,data.cache_bytes,'小文件和最近用过的，不算份数')}</div>
      <div class="stfoot"><small class="muted">每个文件存 ${need} 份${say?' · '+say:''}</small><button type="button" class="btn sm2" data-st="open">${ic('sliders',14)}调整</button></div></section>`;
  }
  // First time: the two online devices with the most free space, half of it each. GPU servers are for training.
  function start() {
    const held=new Map(data.hosts.map(h=>[h.device_id,h]));
    const best=held.size?[]:devices.filter(d=>d.health!=='offline'&&!d.gpu_models?.length&&free(d.id)>20*GB).sort((a,b)=>free(b.id)-free(a.id)).slice(0,2).map(d=>d.id);
    form={copies:held.size?data.copies:Math.max(1,Math.min(2,best.length||1)),cache:Math.max(1,Math.round(data.cache_bytes/GB)),
      rows:devices.map(d=>{const h=held.get(d.id),room=free(d.id);
        return {id:d.id,on:!!h||best.includes(d.id),main:h?h.role==='main':d.id===best[0],folder:h?.folder||'',gb:Math.max(1,Math.round((h?h.max_bytes:Math.min(500*GB,(room??100*GB)/2))/GB))}})};
    note='';
    for (const r of form.rows) if (r.on && !r.folder) void suggest(r);
  }
  async function suggest(row) {
    const reply=await session.invoke(row.id).catch(()=>null),data=reply?.data,allowed=Array.isArray(data?.allowed)?data.allowed:[],inside=p=>!allowed.length||allowed.some(a=>p.toLowerCase().startsWith(a.toLowerCase()));
    // Outside the folders the device allows, nothing could be written there.
    const home=typeof data?.home==='string'&&inside(data.home)?data.home:allowed[0];
    if (!form||row.folder||typeof home!=='string') return;
    row.near=home;
    row.folder=home.replace(/[\\/]+$/,'')+(/^[A-Za-z]:/.test(home)?'\\':'/')+'Mantle';
    moved();
  }
  function settings() {
    if (!form) return '';
    const chosen=form.rows.filter(r=>r.on).length;
    return `<form class="stbox stform" data-st-form><div class="stfh"><b>资料放在哪里</b><button type="button" class="iconbtn sm" data-st="close" aria-label="关闭">${ic('x',15)}</button></div>
      <ul>${form.rows.map((r,i)=>{const room=free(r.id),off=known(r.id)?.health==='offline';
        return `<li class="${r.on?'on':''}"><label class="stck"><input type="checkbox" data-st-on="${i}"${r.on?' checked':''}>${LIVE.dev(r.id,name(r.id),off)}<small class="muted">${off?'离线':room===null?'':'剩余 '+size(room)}</small></label>
        ${r.on?`<button type="button" class="stdir" data-st="folder" data-i="${i}" title="${esc(r.folder)}"${off?' disabled':''}>${ic('folder',14)}<span><bdi dir="ltr">${esc(r.folder||'选择文件夹')}</bdi></span></button><div class="seg2" role="group" aria-label="职责">${[[1,'主存'],[0,'备份']].map(([v,t])=>`<button type="button" data-st-main="${i}" data-v="${v}" aria-pressed="${!!r.main===!!v}">${t}</button>`).join('')}</div><label class="stmax">最多 <input class="field num" type="number" min="1" max="1000000" required value="${r.gb}" data-st-gb="${i}"> GB</label>`:''}</li>`}).join('')}</ul>
      <div class="strow"><span>每个文件存</span><div class="seg2" role="group" aria-label="份数">${[1,2,3].map(n=>`<button type="button" data-st-copies="${n}" aria-pressed="${form.copies===n}"${n>Math.max(1,chosen)?' disabled':''}>${n} 份</button>`).join('')}</div>
        <label>云端缓存 <input class="field num" type="number" min="1" max="1000000" required value="${form.cache}" data-st-cache> GB</label></div>
      <p class="small muted">${!chosen?'不选设备时，所有文件会先搬回云服务器，再从设备上移走。':form.copies===1||chosen===1?'只存一份：那台设备坏了，文件就找不回来。':'主存放全部文件，选一直开着的那台；备份上线时自动补齐。20 MB 以内的文件常驻云端，设备都关机也能打开；更大的 30 天没用，且主存和备份都核对无误后，才从云端清掉。'}</p>
      <div class="stact"><span role="status" class="small bad">${esc(note)}</span><button type="button" class="btn sm2" data-st="close">取消</button><button class="btn primary sm2"${busy?' disabled':''}>${busy?'正在保存…':'保存'}</button></div></form>`;
  }
  async function save() {
    const rows=form.rows.filter(r=>r.on);
    if (rows.some(r=>!r.folder)) {note='还有设备没有选文件夹。';return moved()}
    busy=true;note='';moved();
    try {
      const next=await session.write('PUT',path,{copies:Math.min(form.copies,Math.max(1,rows.length)),cache_bytes:form.cache*GB,
        hosts:rows.map(r=>({device_id:r.id,role:r.main?'main':'backup',folder:r.folder,max_bytes:r.gb*GB}))},active);
      if (!goodStorage(next)) throw Error();
      form=null;take(next);
    } catch(e) {note={404:'有设备已经不可用，请重新打开。',409:'这台服务器的文件放在对象存储里，不需要设备。',422:'请检查文件夹和数字。'}[e?.status]||'没有保存成功，请重试。'}
    busy=false;
    if (active()) moved();
  }
  return {
    get open() {return !!form}, get spread() {return !!data?.hosts.length}, name, online,
    html:()=>form?settings():summary(),
    async load() {
      const [storage,pulse]=await Promise.all([session.get(path),session.get('/v1/devices/pulse')]);
      if (!goodStorage(storage) || !Array.isArray(pulse?.items)) throw Error();
      if (!active()) return;
      devices=pulse.items;take(storage);
      moved();
    },
    click(b) {
      const d=b.dataset;
      if (d.stCopies) {form.copies=+d.stCopies;moved();return true}
      if (d.stMain) {const row=form.rows[+d.stMain],main=d.v==='1';if (main) for (const r of form.rows) r.main=false;row.main=main;moved();return true}
      if (!d.st) return false;
      if (d.st==='open') start(); else if (d.st==='close') form=null;
      else if (d.st==='folder') {
        const row=form.rows[+d.i];
        void LIVE.pick({device:row.id,name:name(row.id),start:row.near||row.folder,fresh:true,title:'把资料放在「'+name(row.id)+'」的哪里'}).then(p=>{if (p&&form) {row.folder=p;row.near=null;moved()}});
        return true;
      }
      moved();
      return true;
    },
    change(el) {
      const d=el.dataset;
      if (!form) return false;
      if (d.stOn) {
        const row=form.rows[+d.stOn];row.on=el.checked;
        const n=form.rows.filter(r=>r.on).length;
        form.copies=Math.max(1,Math.min(form.copies,n));
        if (row.on&&n===2&&form.copies===1) form.copies=2;
        if (!row.on) row.main=false;
        const kept=form.rows.filter(r=>r.on);
        if (kept.length&&!kept.some(r=>r.main)) kept[0].main=true;
        if (row.on&&!row.folder) void suggest(row);
        moved();
      } else if (d.stGb) form.rows[+d.stGb].gb=Math.max(1,Math.round(+el.value)||1);
      else if ('stCache' in d) form.cache=Math.max(1,Math.round(+el.value)||1);
      else return false;
      return true;
    },
    submit() {if (form&&!busy) void save()},
  };
}

// The viewer comes with the file panel, the dragging with the small windows. Both load on the first preview.
async function openLibraryFile({API,esc,ic,fileMark,uiState,row,name}) {
  const [files,windows]=await Promise.all([import('/studio/files-panel.js?v=__FILES_PANEL_TAG__'),import('/studio/desk-windows.js?v=__WINDOWS_TAG__')]);
  const href='/studio/files-panel.css?v=__FILES_PANEL_CSS__';
  if (!document.querySelector(`link[href="${href}"]`)) await new Promise(done=>{
    document.head.append(Object.assign(document.createElement('link'),{rel:'stylesheet',href,onload:done,onerror:done}));
  });
  files.mountLibraryFile({API,esc,ic,fileMark,uiState,movable:windows.movable},{row,name});
}
