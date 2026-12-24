/* The file panel and its viewers load when the panel is first shown (m35 §4.5). */
PN.files=['文件','folder']; P.folder??='<path d="M3 6a2 2 0 0 1 2-2h4l2 3h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>';
PGROUP.unshift(['常用',['files']]);
let filesWait=null, filesRuntime=null, filesCode=null, fileWindow=null, folderPick=null;
const filesModule=()=>filesCode ??= import('/studio/files-panel.js?v=__FILES_PANEL_TAG__').then(m=>new Promise(done=>{
  const styled=()=>done(m);
  document.head.append(Object.assign(document.createElement('link'),{rel:'stylesheet',href:'/studio/files-panel.css?v=__FILES_PANEL_CSS__',onload:styled,onerror:styled}));
})).catch(e=>{filesCode=null;throw e});
const filesView=()=>filesWait ??= filesModule().then(m=>filesRuntime=m.mountFiles({LIVE,S,API,esc,ic,fileMark,uiState,toast,load,save,openPanel,render,renderMgmt})).catch(e=>{filesWait=null;throw e});
const filesMissing=()=>toast('没有加载出来，请重试');
LIVE.review=(what,given)=>filesModule().then(m=>(fileWindow??=m.mountReview({LIVE,S,WS,BOT,API,esc,ic,fileMark,uiState,toast,convId}))[what](given)).catch(filesMissing);
LIVE.showFile=given=>Promise.all([filesModule(),import('/studio/desk-windows.js?v=__WINDOWS_TAG__')]).then(([m,w])=>m.mountLibraryFile({API,esc,ic,fileMark,uiState,movable:w.movable},given)).catch(filesMissing);
LIVE.pick=given=>filesModule().then(m=>(folderPick??=m.mountPicker({API,esc,ic,uiState}))(given)).catch(()=>{filesMissing();return null});
PANEL_EXTRA.files=()=>`<div class="fpslot" data-files-panel>${LIVE.on?uiState('loading','正在打开文件…',{lines:5}):uiState('empty','登录后可以浏览设备上的文件',{icon:'folder'})}</div>`;
function bindFiles() {
  const slot=[...document.querySelectorAll('[data-files-panel]')].at(-1);
  if (!LIVE.on || !slot) return;
  if (filesRuntime) return filesRuntime.mount(slot);
  void filesView().then(bindFiles,()=>{slot.innerHTML=uiState('error','文件面板没有加载出来',{action:'<button class="btn sm2" data-files-open>重试</button>'})});
}
const filesMainBase=renderMain;
renderMain=function () { filesMainBase(); bindFiles() };
LIVE.files=(id,path)=>filesView().then(v=>v.show(id || null,path)).catch(filesMissing);
document.addEventListener('click',e=>{const b=e.target.closest?.('[data-files-open]');if(b)void LIVE.files(b.dataset.filesOpen)});
