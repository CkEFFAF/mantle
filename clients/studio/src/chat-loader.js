/* Loads the group chat module when there is something for it: messages, a shared chat, an invitation, a click or typing. */
{ const code=/^#join=(.+)$/.exec(location.hash);
  if (code) { try { sessionStorage.setItem('mantle.join',decodeURIComponent(code[1])) } catch {} history.replaceState(null,'',location.pathname+location.search) } }
let chatLoading=null;
const chatView=()=>chatLoading ??= import('/studio/group-chat.js?v=__CHAT_TAG__').then(m=>{
  document.head.append(Object.assign(document.createElement('link'),{rel:'stylesheet',href:'/studio/group-chat.css?v=__CHAT_CSS__'}));
  LIVE.chat=m.mountChat({LIVE,S,WS,BOT,API,esc,ic,av,toast,vModal,uiState,hhmm,load,save,stepped,convId,lastLine,loadMessages,
    reloadWorkspaces,workspaceSave,fileMark,openDraft:(...a)=>openDraftWindow(...a),renderAsst:()=>renderAsst(),renderSide:()=>renderSide()});
  renderAsst();
  return LIVE.chat;
}).catch(err=>{chatLoading=null;throw err});
LIVE.quote=(block,note)=>chatView().then(v=>v.quote(block,note));
// Wake lines and private talk between bots (0015). On failure the chat shows without them and the next read tries again.
let actsLoading=null;
const actsView=()=>actsLoading ??= import('/studio/chat-activity.js?v=__ACTS_TAG__')
  .then(m=>LIVE.acts=m.mount({LIVE,S,API,BOT,av,esc,ic,hhmm,textOf,msgHtml,stepped})).catch(()=>{actsLoading=null});
// Until the module runs its own checks, look for an invitation now and then.
async function chatWatch() {
  if (LIVE.chat) return;
  let wanted=Object.keys(LIVE.rooms).length>0 || !!sessionStorage.getItem('mantle.join');
  if (!wanted && document.visibilityState==='visible') wanted=(await API.get('/v1/conversation-invitations').catch(()=>[])).length>0;
  if (wanted) return void chatView().catch(()=>{});
  setTimeout(chatWatch,60000);
}
document.getElementById('ask')?.addEventListener('focus',()=>{ if (LIVE.on) void chatView().catch(()=>{}) },{once:true});
document.addEventListener('click',e=>{
  const b=e.target.closest?.('[data-chat],#composer [data-icon=at],#composer [data-icon=clip]');
  if (!b || !LIVE.on) return;
  if (!b.dataset.chat) b.dataset.chat=b.dataset.icon==='at'?'at':'attach';
  chatView().then(v=>v.act(b)).catch(()=>toast('群聊功能加载失败，请重试'));
});
// A file dropped on the page would open in its place. Over the chat it is attached instead (group-chat.js), as is a pasted one.
for (const on of ['dragover','drop','paste']) document.addEventListener(on,e=>{
  const d=e.dataTransfer||e.clipboardData;
  if (e.defaultPrevented || e.target.type==='file' || !d?.types.includes('Files') || on==='paste' && (e.target.id!=='ask' || d.getData('text/plain'))) return;
  e.preventDefault();
  if (LIVE.chat) LIVE.chat.take(d,on,e.target);
  else { const kept={files:[...d.files],items:[]}; if (LIVE.on) void chatView().then(v=>v.take(kept,on,e.target)).catch(()=>{}) }
});
