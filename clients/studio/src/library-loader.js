const demoLibrary=SEC.library;
SEC.library=()=>{
  if (!LIVE.on) return demoLibrary();
  const uid=LIVE.uid,ws=S.mg.ws;
  const scope=()=>S.mg.ws==='all'?(S.mg.filter??null):S.mg.ws;
  const filter=scope(),workspace=filter?LIVE.spaces?.[filter]:null;
  queueMicrotask(async()=>{
    const root=document.querySelector('#mgmt [data-library-settings]');
    const active=()=>root?.isConnected && LIVE.on && uid===LIVE.uid && S.mg.s==='library' &&
      S.mg.ws===ws && scope()===filter;
    if (!active() || root.dataset.started) return;
    root.dataset.started='1';
    try {
      if (!uid || (filter && (!workspace?.id || workspace.scope_id!=='user:'+uid+'/domain:'+filter))) throw Error();
      const [{mount}]=await Promise.all([import('/studio/library-settings.js?v=__LIBRARY_TAG__'),settingsCss()]);
      if (active()) mount(root,{cache:settingsCache.section(uid,'library',filter||'all'),active,uid,workspace,API,esc,mgH,ic,fileMark,LIVE,uiState});
    } catch {
      if (active()) root.innerHTML='<div class="mgerr" role="alert"><p>资料库暂不可用，请重新打开。</p></div>';
    }
  });
  return '<div class="mgcol" data-library-settings>'+waitPage('资料库','个人文件与工作面文件。','files','正在读取资料库…')+'</div>';
};
