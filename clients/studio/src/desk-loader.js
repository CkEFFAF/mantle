/* 小墨's windows, the resource panel, new workspaces and the user's own panels arrive after the first screen. */
let deskLoading=null;
const deskView=()=>deskLoading ??= import('/studio/desk.js?v=__DESK_TAG__').then(m=>{
  // A window is placed by its size, so the first one waits for the styles.
  const css=Object.assign(document.createElement('link'),{rel:'stylesheet',href:'/studio/desk.css?v=__DESK_CSS__'}), styled=new Promise(done=>{css.onload=css.onerror=done});
  document.head.append(css);
  desk=m.mountDesk({LIVE,S,WS,BOT,PN,PGROUP,PRESETS,MASCOT,API,G,SP,grps,ic,esc,av,uiState,uiAuto,vModal,toast,load,save,render,renderTop:()=>renderTop(),
    renderMain:()=>renderMain(),renderMgmt,openPanel,saveLay,apprCount,infoCount,pendCount,researchId,loadMessages,reloadWorkspaces,workspaceSave,workspaceIcons,syncPanels,send,asks,chatView,
    gpu:{mini:()=>liveGpuMini(),summary:()=>liveGpuSummary(),ready:()=>[...gpuDisplay().groups.values()].some(c=>!c[0].live),bind:()=>liveGpuBind(),repaint:()=>gpuPanels()}});
  resourceView=desk.resources;
  renderXm(); if (LIVE.on) { renderTop(); desk.panels(); resourceView.usage() }
  return styled.then(()=>desk);
}).catch(err=>{deskLoading=null;throw err});
const deskAct=(name,...args)=>deskView().then(d=>d[name](...args)).catch(()=>toast('没有加载出来，请重试'));
document.addEventListener('click',e=>{
  const b=e.target.closest?.('[data-desk],[data-win]');
  if (b) void deskAct(b.dataset.win?'open':'act',b);
  else if (!desk && e.target.closest?.('.xm-face')) void deskView().catch(()=>toast('没有加载出来，请重试'));
});
