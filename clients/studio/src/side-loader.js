/* Device status, the row menus, the command palette and "/" commands arrive after the first screen. */
let sideLoading=null;
const sideTools=()=>sideLoading ??= import('/studio/side-tools.js?v=__SIDE_TAG__').then(m=>{
  document.head.append(Object.assign(document.createElement('link'),{rel:'stylesheet',href:'/studio/side-tools.css?v=__SIDE_CSS__'}));
  return m.mountSide({LIVE,S,WS,BOT,PN,PANEL_EXTRA,GSEC2,adminGroups,FOLD,API,esc,ic,av,toast,save,render,renderMgmt,openPanel,convId,
    loadMessages,reloadWorkspaces,workspaceSave,sidePins,botsAct,chatView,sideGo,deskAct,renderSide:()=>renderSide(),renderAsst:()=>renderAsst()});
}).catch(err=>{sideLoading=null;throw err});
const sideTool=(name,...args)=>sideTools().then(t=>t[name](...args)).catch(()=>toast('没有加载出来，请重试'));
LIVE.drop=(...args)=>void sideTool('drop',...args);
function sideGo(ws,cid,tab='chat') {
  S.mg.s=null; renderMgmt();
  Object.assign(S,{ws,fs:null,maxG:null,asst:true,atab:tab});
  if (cid) S.conv[ws]=cid;
  render(); void loadMessages(ws,S.conv[ws]);
}
document.addEventListener('click',e=>{
  const b=e.target.closest?.('[data-side]');
  if (!b) return;
  if (b.dataset.side!=='fold') return void sideTool('act',b);
  FOLD[b.dataset.k]=!FOLD[b.dataset.k]; save('side.fold',FOLD);
  if (b.dataset.k==='dev') void sideTool('devices'); else renderSide();
  document.querySelector(`#side [data-side=fold][data-k=${b.dataset.k}]`)?.focus();
});
document.getElementById('ask')?.addEventListener('input',e=>{ if (LIVE.on && /^[/／]/.test(e.target.value)) void sideTool('slash') });
