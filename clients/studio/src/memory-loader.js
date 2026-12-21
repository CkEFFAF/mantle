// Use the existing settings shell. No owner data survives its DOM lifetime.
const prototypeMemory=SEC.memory;
SEC.memory=()=>{
  if (!LIVE.on) return prototypeMemory();
  const ws=S.mg.ws, uid=LIVE.uid;
  queueMicrotask(async()=>{
    const root=document.querySelector('#mgmt [data-memory-access]');
    if (!root || root.dataset.ready) return;
    root.dataset.ready='1';
    const active=()=>root.isConnected && LIVE.uid===uid && S.mg.s==='memory' && S.mg.ws===ws;
    try {
      const module=await import('/studio/memory-access.js?v=__MEMORY_TAG__');
      if (active()) module.mount(root,{ws,uid,active,API,bots:LIVE.bots,stepUp,esc,ic,mgH,MKIND,TIER});
    } catch {
      if (active()) root.textContent='记忆面板加载失败，请重新打开设置。';
    }
  });
  return '<div data-memory-access><p class="small muted" role="status">正在读取记忆…</p></div>';
};
