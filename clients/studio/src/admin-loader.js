// Settings v2 may replace SEC.admin after startup. Never render its sample users in Studio.
const adminSettings={};
const studioAdmin=()=>LIVE.on && !!LIVE.uid && LIVE.me?.user_id===LIVE.uid && LIVE.me.is_admin===true;
function adminGroups(groups) {
  return studioAdmin()?groups:groups.map(([title,rows])=>[title,rows.filter(([key])=>key!=='admin')])
    .filter(([,rows])=>rows.length);
}
function liveAdminSection() {
  if (!studioAdmin() || S.mg.ws!=='all') return '<p role="status">实例管理仅对管理员开放。</p>';
  const uid=LIVE.uid;
  queueMicrotask(async()=>{
    const root=document.querySelector('#mgmt [data-admin-settings]');
    const active=()=>root?.isConnected && studioAdmin() && LIVE.uid===uid && S.mg.s==='admin' && S.mg.ws==='all';
    if (!active() || root.dataset.started) return;
    root.dataset.started='1';
    try {
      const {mount}=await import('/studio/admin-settings.js?v=__ADMIN_TAG__');
      if (!active()) return;
      const denied=()=>{
        if (!active()) return;
        LIVE.me={...LIVE.me,is_admin:false};
        settingsCache.drop(uid+':admin:');
        renderMgmt();
      };
      const dispose=mount(root,{cache:settingsCache.section(uid,'admin','all'),active,uid,API,stepUp,esc,ic,mgH,srow,sgroup,denied});
      adminSettings.detach=()=>{adminSettings.detach=null;dispose()};
    } catch {
      if (active()) root.innerHTML='<div class="mgerr" role="alert"><p>实例管理暂不可用，请重新打开。</p></div>';
    }
  });
  return '<div data-admin-settings>'+waitPage('用户与邀请','谁能使用这个实例。','rows','正在核验管理员身份…')+'</div>';
}
window.addEventListener('pagehide',()=>adminSettings.detach?.());
