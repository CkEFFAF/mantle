/* ---------- 标签全屏 + 右键菜单 ---------- */
S.fs=null; S.pinTabs=load('pinTabs',[]);
P.square='<rect x="4" y="4" width="16" height="16" rx="2"/>';
P.link='<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/>';
P.splitR='<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M12 3v18"/>';
P.splitD='<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 12h18"/>';
function fsHtml(){const p=S.fs;if(!p||!PN[p])return '';
  return `<div class="fsov" role="dialog" aria-label="全屏：${PN[p][0]}">${p==='paper'?'':`<div class="fshead"><b>${ic(PN[p][1],15)}${PN[p][0]}</b><span class="small muted">全屏</span><button class="btn" data-act="fsOff">${ic('shrink',14)}还原 <kbd>Esc</kbd></button></div>`}
    <div class="gbody scroll">${panelHtml(p)}</div></div>`}
function openTabMenu(pid,gid,x,y){document.getElementById('tabmenu')?.remove();
  const g=findNode(S.lay[S.ws],gid)?.node;if(!g)return;const one=g.tabs.length<2,pinned=S.pinTabs.includes(pid),idx=g.tabs.indexOf(pid);
  const it=(op,icon,l,dis,k)=>`<button role="menuitem" data-act="ctxDo" data-op="${op}" data-pid="${pid}" data-g="${gid}" ${dis?'disabled':''}>${ic(icon,15)}<span>${l}</span>${k?`<kbd>${k}</kbd>`:''}</button>`;
  const d=document.createElement('div');d.id='tabmenu';d.className='ctxmenu';d.setAttribute('role','menu');d.setAttribute('aria-label',PN[pid][0]+' 的操作');
  d.innerHTML=it('fs','expand','全屏打开',0,'F')+it('splitR','splitR','拆分到右侧',one)+it('splitD','splitD','拆分到下方',one)+it('max','square',S.maxG===gid?'还原分组':'最大化分组')+'<hr>'
    +it('pin','pin',pinned?'取消固定':'固定标签')+it('link','link','复制面板链接')+'<hr>'
    +it('close','x','关闭',pinned)+it('others','x','关闭其他标签',one)+it('right','x','关闭右侧标签',idx===g.tabs.length-1);
  document.body.appendChild(d);const w=250,h=d.offsetHeight;d.style.left=Math.max(8,Math.min(innerWidth-w-8,x))+'px';d.style.top=Math.max(8,Math.min(innerHeight-h-8,y))+'px';
  d.querySelector('button:not([disabled])').focus()}
document.addEventListener('contextmenu',e=>{const t=e.target.closest('.gtab');if(!t)return;e.preventDefault();openTabMenu(t.dataset.pid,t.dataset.g,e.clientX,e.clientY)});
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');
  if(document.getElementById('tabmenu')&&!e.target.closest('#tabmenu'))document.getElementById('tabmenu').remove();
  if(!b)return;const pid=b.dataset.pid,gid=b.dataset.g;
  switch(b.dataset.act){
    case 'fsOn':if(!pid)return;S.fs=pid;S.addMenu=null;renderMain();break;
    case 'fsOff':S.fs=null;renderMain();break;
    case 'ctxDo':{document.getElementById('tabmenu')?.remove();const g=findNode(S.lay[S.ws],gid)?.node;if(!g)return;
      switch(b.dataset.op){
        case 'fs':S.fs=pid;break;
        case 'splitR':moveTab(pid,gid,gid,'right');saveLay(true);break;
        case 'splitD':moveTab(pid,gid,gid,'bottom');saveLay(true);break;
        case 'max':S.maxG=S.maxG===gid?null:gid;break;
        case 'pin':S.pinTabs=S.pinTabs.includes(pid)?S.pinTabs.filter(x=>x!==pid):[...S.pinTabs,pid];save('pinTabs',S.pinTabs);toast(S.pinTabs.includes(pid)?'已固定：不会被「关闭其他」关掉':'已取消固定');break;
        case 'link':try{navigator.clipboard.writeText(location.href.split('#')[0]+'#'+pid).then(()=>toast('已复制面板链接'),()=>toast('复制失败，请手动复制地址栏'))}catch(_){toast('复制失败')}break;
        case 'close':removeTab(gid,pid);saveLay(true);break;
        case 'others':g.tabs=g.tabs.filter(x=>x===pid||S.pinTabs.includes(x));g.act=pid;saveLay(true);break;
        case 'right':{const i=g.tabs.indexOf(pid);g.tabs=g.tabs.filter((x,j)=>j<=i||S.pinTabs.includes(x));if(!g.tabs.includes(g.act))g.act=pid;saveLay(true);break}
      }renderMain();renderTop();break}
  }});
document.addEventListener('keydown',e=>{
  const t=e.target.closest&&e.target.closest('.gtab');
  if(t&&(e.key==='ContextMenu'||(e.shiftKey&&e.key==='F10'))){e.preventDefault();const r=t.getBoundingClientRect();openTabMenu(t.dataset.pid,t.dataset.g,r.left,r.bottom+4);return}
  if(e.key!=='Escape')return;
  const m=document.getElementById('tabmenu')||document.getElementById('askpop');if(m){m.remove();return}
  if(S.fs){S.fs=null;renderMain()}});
