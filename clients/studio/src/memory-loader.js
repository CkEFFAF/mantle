// Use the existing settings shell. No owner data survives its DOM lifetime.
const prototypeMemory=SEC.memory;
let openingBotMemory=null, memoryRender=0;
function openPrivateMemory(owner,bot) {
  if (!LIVE.on || owner!==LIVE.uid || !bot.scope_id?.startsWith('user:'+owner+'/agent:')) return;
  openingBotMemory={id:bot.id,scope:bot.scope_id,name:bot.name};
  S.mg.s='memory';
  S.mg.ws='all';
  S.mg.bot=null;
  try {renderMgmt()} finally {openingBotMemory=null}
}
SEC.memory=()=>{
  if (!LIVE.on) return prototypeMemory();
  const ws=S.mg.ws, uid=LIVE.uid, privateBot=openingBotMemory, revision=++memoryRender;
  queueMicrotask(async()=>{
    if (revision!==memoryRender) return;
    const root=document.querySelector('#mgmt [data-memory-access]');
    if (!root || root.dataset.ready) return;
    root.dataset.ready='1';
    const active=()=>root.isConnected && LIVE.on && LIVE.uid===uid && S.mg.s==='memory' && S.mg.ws===ws;
    try {
      const module=await import('/studio/memory-access.js?v=__MEMORY_TAG__');
      if (active()) module.mount(root,{cache:settingsCache.section(uid,'memory',ws+(privateBot?'/'+privateBot.id:'')),ws,uid,privateBot,active,API,bots:LIVE.bots,stepUp,esc,ic,mgH,MKIND,TIER});
    } catch {
      if (active()) root.innerHTML='<div class="mgerr" role="alert"><p>记忆面板加载失败，请重新打开设置。</p></div>';
    }
  });
  return '<div data-memory-access>'+waitPage('记忆','Bot 记住的内容，以及谁能读取。','memory','正在读取记忆…')+'</div>';
};
