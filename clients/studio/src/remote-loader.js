/* Terminal, browser and desktop of a device (0014 §3.5): the buttons are here, the windows load on first use. */
Object.assign(P,{rmterm:'<rect x="3" y="4" width="18" height="16" rx="2"/><path d="m7 9 3 3-3 3M13 15h4"/>',rmweb:'<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/>',
  rmback:'<path d="M19 12H5m6-6-6 6 6 6"/>',rmnext:'<path d="M5 12h14m-6-6 6 6-6 6"/>',rmwide:'<path d="M9 4H4v5M15 20h5v-5M20 9V4h-5M4 15v5h5"/>'});
let remoteWait=null;
LIVE.remote=(kind,device,options)=>(remoteWait??=import('/studio/remote.js?v=__REMOTE_TAG__').then(m=>{
  document.head.append(Object.assign(document.createElement('link'),{rel:'stylesheet',href:'/studio/remote.css?v=__REMOTE_CSS__'}));
  return m.mountRemote({API,LIVE,stepUp,esc,ic,toast});
}).catch(e=>{remoteWait=null;throw e})).then(v=>v.start(kind,device,options)).catch(()=>toast('没有加载出来，请重试'));
/* What a device can be opened with. The phone is for watching and reviewing, so it has none of these. */
LIVE.remoteKinds=family=>[['terminal','rmterm','终端'],['browser','rmweb','浏览器'],...(/^win/i.test(family||'')?[['desktop','monitor','桌面']]:[])];
LIVE.remoteButtons=(id,name,family,cls='btn sm2')=>LIVE.remoteKinds(family).map(([kind,icon,label])=>`<button type="button" class="${cls} rmgo" data-remote="${kind}" data-device="${esc(id)}" data-name="${esc(name)}">${cls?ic(icon,14):''}${label}</button>`).join('');
document.addEventListener('click',e=>{const b=e.target.closest?.('[data-remote]');if(b)void LIVE.remote(b.dataset.remote,{id:b.dataset.device,name:b.dataset.name})});
