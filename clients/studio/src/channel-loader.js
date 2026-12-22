const originalChannels=SEC.channels;
SEC.channels=()=>{
  if (!LIVE.on) return originalChannels();
  const ws=S.mg.ws,uid=LIVE.uid,workspace=ws==='all'?null:LIVE.spaces?.[ws];
  queueMicrotask(async()=>{
    const root=document.querySelector('#mgmt [data-notification-channels]');
    if (!root || root.dataset.ready) return;
    root.dataset.ready='1';
    const active=()=>root.isConnected && LIVE.uid===uid && S.mg.s==='channels' && S.mg.ws===ws;
    try {
      if (ws!=='all' && !workspace?.id) throw Error();
      const [{mount}]=await Promise.all([import('/studio/channels.js?v=__CHANNEL_TAG__'),settingsCss()]);
      if (active()) mount(root,{cache:settingsCache.section(uid,'channels',ws),active,uid,workspace,API,esc,ic,mgH,stepUp,reloadWorkspaces});
    } catch {
      if (active()) root.innerHTML='<div class="mgerr" role="alert"><p>通道设置暂不可用，请重新打开。</p></div>';
    }
  });
  return '<div data-notification-channels>'+waitPage('通道','Bot 通过哪些渠道联系你。','rows','正在读取通道…')+'</div>';
};
