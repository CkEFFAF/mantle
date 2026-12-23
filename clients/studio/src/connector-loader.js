// W-09. Load the connector settings only when its existing panel is open.
SEC.connectors=()=>{
  const waiting=waitPage('连接器（MCP）','Bot 可以使用的外部工具。','rows','正在读取连接器…');
  if (!LIVE.on) return waiting;
  const ws=S.mg.ws, uid=LIVE.uid;
  queueMicrotask(async()=>{
    const root=document.querySelector('#mgmt [data-connectors]');
    if (!root || root.dataset.loading) return;
    root.dataset.loading='1';
    const active=()=>root.isConnected && LIVE.uid===uid && S.mg.s==='connectors' && S.mg.ws===ws;
    try {
      const {mount}=await import('/studio/connectors.js?v=__CONNECTOR_TAG__');
      if (active()) mount(root,{cache:settingsCache.section(uid,'connectors',ws),ws,active,API,spaces:LIVE.spaces,esc,ic,mgH,sgroup,srow});
    } catch {
      if (active()) root.innerHTML='<div class="mgerr" role="alert"><p>连接器面板加载失败，请重新打开设置。</p></div>';
    }
  });
  return '<div data-connectors>'+waiting+'</div>';
};
