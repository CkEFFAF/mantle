// W-09. Load the connector settings only when its existing panel is open.
SEC.connectors=()=>{
  const waiting='<p class="small muted ldg" role="status">正在读取连接器…</p>';
  if (!LIVE.on) return mgH('连接器（MCP）','')+waiting;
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
      if (active()) root.textContent='连接器面板加载失败，请重新打开设置。';
    }
  });
  return '<div data-connectors>'+waiting+'</div>';
};
