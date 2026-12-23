const demoUsage=SEC.usage;
SEC.usage=()=>{
  if (!LIVE.on) return demoUsage();
  // CC Settings clears its optional filter on the same click that opens a section.
  const uid=LIVE.uid,ws=S.mg.ws,filter=ws==='all'?(S.mg.filter??null):ws;
  const workspace=filter?LIVE.spaces?.[filter]:null;
  queueMicrotask(async()=>{
    const root=document.querySelector('#mgmt [data-usage]');
    const active=()=>root?.isConnected && LIVE.on && LIVE.uid===uid && S.mg.s==='usage' &&
      S.mg.ws===ws && (ws!=='all' || (S.mg.filter??null)===filter);
    if (!active() || root.dataset.started) return;
    root.dataset.started='1';
    try {
      if (!uid || (filter && !workspace?.id)) throw Error();
      const {mount}=await import('/studio/usage.js?v=__USAGE_TAG__');
      if (active()) mount(root,{cache:settingsCache.section(uid,'usage',filter||'all'),active,uid,workspace,API,esc,mgH,spaces:Object.values(LIVE.spaces||{}),bots:LIVE.bots||[]});
    } catch {
      if (active()) root.innerHTML='<div class="mgerr" role="alert"><p>用量暂不可用，请重新打开。</p></div>';
    }
  });
  return '<div data-usage>'+waitPage('用量','模型调用、花费和上限。','chart','正在读取用量…')+'</div>';
};
