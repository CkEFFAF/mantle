/* Phones (m35 §6.5): chat, review, watch and learn, one thing on the screen at a time. Arranging
   panels, code and record editing stay on the desktop; a panel opened here fills the page. */
const PHONE=matchMedia('(max-width:760px)');
const PHTABS=[['chat','对话','chat'],['review','审核','check2'],['watch','观察','chart'],['learn','学习','cap'],['more','更多','grid']];
const PHLEARN=['shelf','book','exam','kmap'];
Object.assign(S,{ph:'chat',phFrom:'more',phWs:S.ws});
const phNav=Object.assign(document.createElement('nav'),{id:'phnav'}), phPage=Object.assign(document.createElement('section'),{id:'phpage',className:'scroll'});
phNav.setAttribute('aria-label','手机导航');
document.getElementById('app').append(phPage,phNav);
const phHead=(title,tools='')=>`<header class="phhead"><h1>${title}</h1>${tools}</header>`;
const phRow=(attr,icon,name,note='')=>`<button ${attr}>${ic(icon,18)}<span><b>${name}</b>${note?`<small>${note}</small>`:''}</span>${ic('caret',14)}</button>`;
const phPanels=(ws,list)=>WS[ws]&&!WS[ws].hidden?`<h2>${esc(WS[ws].name)}</h2><div class="phrows">${list.map(([p,note])=>phRow(`data-ph-open="${ws}:${p}"`,PN[p][1],PN[p][0],note)).join('')}</div>`:'';
function phWatch(){
  const tasks=S.tasks.map(t=>`<div class="item"><div class="top2">${av(t.by,1)}<b data-work="${esc(t.title)}" data-by="${t.by}">${esc(t.title)}</b><span class="tag ${t.ws==='research'?'r':t.ws==='learning'?'l':'d'}">${esc(WS[t.ws]?.name||'工作面')}</span></div>
    <span class="small" style="color:var(${t.wait?'--warn':'--muted'})">${esc(t.st)}</span>${t.p?`<div class="bar"><i style="width:${t.p}%"></i></div>`:''}</div>`).join('');
  return phHead('观察',`<button class="iconbtn" data-resource-refresh aria-label="刷新" title="刷新">${ic('refresh',17)}</button>`)+
    `<h2>进行中${S.tasks.length?` <em>${S.tasks.length}</em>`:''}</h2>${tasks||`<p class="phnone">${ic('check',14,2)}现在没有任务在跑</p>`}
    <div data-side-devices>${LIVE.sideDevices||''}</div>
    <h2>额度</h2><div class="phquota" data-resource-list="acc">${resourceView?.accounts()||uiState('loading','正在读取…',{lines:2})}</div>`+
    phPanels('research',[['exp','指标和曲线'],['queue','排队和正在跑的实验'],['exprec','每次实验的结论'],['report','本周做了什么'],['gpu','显卡占用']]);
}
function phMore(){
  return phHead('更多',`<button class="iconbtn" data-act="palette" aria-label="搜索" title="搜索">${ic('search',17)}</button>`)+
    phPanels('daily',[['cal','日程安排'],['todo','要做的事'],['inbox','随手记下、等你确认'],['goals','进度和里程碑'],['routines','定时替你做的事']])+
    phPanels('research',[['paper','读论文、看翻译'],['notes','阅读时记下的'],['kb','想法和变体']])+
    `<h2>工具与设置</h2><div class="phrows">${phRow('data-win="ask"','chat','问一句','不离开当前页面')}${phRow('data-act="mOpen" data-s="library"','cloud','资料库')}${phRow('data-act="mOpen" data-s="memory"','brain','记忆')}${
      phRow('data-act="mOpen" data-s="account"','user','账号与设备',esc(LIVE.me?.username||''))}${phRow('data-act="cmdk"','gear','全部设置')}</div><p class="phnote">排布面板、写代码和编辑实验，请在电脑上打开。</p>`;
}
function phTop(){
  const top=document.getElementById('top'), act=phGroup()?.act, name=PN[act]?.[0]||WS[S.ws].name;
  const learn=S.ph==='learn', own=learn&&PHLEARN.includes(act);
  top.innerHTML=`${own?'':`<button class="iconbtn" data-ph-back aria-label="返回">${ic('caret',20)}</button>`}<h1>${own?'学习':esc(name)}</h1>${S.ws==='daily'&&LIVE.on&&DAILY.on&&!DAILY.real?'<span class="pill2" data-sample>示例内容</span>':''}<span class="phtools">${own?
    `<button class="btn sm2" data-act="lMobile">${ic('repeat',14)}今日复习</button><button class="iconbtn" data-act="lNew" aria-label="学一个新东西" title="学一个新东西">${ic('plus',18)}</button>`:
    `<button class="iconbtn" data-act="openChat" aria-label="对话" title="对话">${ic('chat',18)}</button>`}</span>
    ${own?`<div class="phseg" role="tablist">${PHLEARN.map(p=>`<button role="tab" data-ph-open="learning:${p}" aria-selected="${act===p}">${{shelf:'收纳',book:'正文',exam:'考核',kmap:'知识网'}[p]}</button>`).join('')}</div>`:''}`;
  const picker=LIVE.on&&researchPicker(); if(picker) top.querySelector('.phtools').prepend(picker);
}
const phGroup=()=>{const all=grps(S.lay[S.ws]);return all.find(g=>g.id===S.focusG)||all[0]};
// Everything else in the app says where to go with S.ws, S.asst and S.atab; this turns it into a page.
function phSettle(){
  if(!S.asst){ if(S.ph==='review'){S.asst=true;S.atab='pending'} }
  else if(S.atab==='pending') S.ph='review';
  else if(S.atab==='tasks'){S.asst=false;S.atab='chat';S.ph='watch'}
  if(S.ph==='learn'&&S.ws!=='learning') S.ph='panel';
  const over=S.asst&&S.ph!=='review'||S.asst&&S.atab!=='pending';
  document.body.dataset.ph=S.ph; document.body.classList.toggle('phover',over);
  const unread=Object.values(WS).some(w=>w.convs?.some(c=>c.unread)), n=pendCount();
  const html=PHTABS.map(([k,l,i])=>`<button data-ph-tab="${k}" ${S.ph===k||k===S.phFrom&&S.ph==='panel'?'aria-current="page"':''}><span class="ic">${ic(i,20)}${k==='review'&&n?`<span class="badge">${n}</span>`:k==='chat'&&unread?'<i class="newdot"></i>':''}</span>${l}</button>`).join('');
  if(phNav.innerHTML!==html) phNav.innerHTML=html;
}
function phDraw(){
  const html=S.ph==='watch'?phWatch():S.ph==='more'?phMore():'', same=phPage.dataset.page===S.ph, at=phPage.scrollTop;
  phPage.innerHTML=html; phPage.dataset.page=S.ph; phPage.scrollTop=same?at:0;
}
const phShows=()=>S.ph==='learn'||S.ph==='panel';
const _phTop=renderTop,_phSide=renderSide,_phMain=renderMain,_phAsst=renderAsst,_phOpen=openPanel;
renderTop=function(){ if(!PHONE.matches) return _phTop(); phSettle(); phTop(); phDraw(); desk?.windows.all() };
renderSide=function(){ if(!PHONE.matches) return _phSide(); const was=S.side; S.side=true; try{_phSide()}finally{S.side=was} phSettle() };
renderMain=function(){
  if(!PHONE.matches) return _phMain();
  if(!phShows()){document.getElementById('main').innerHTML='';return}
  const was=S.maxG; S.maxG=phGroup().id; try{_phMain()}finally{S.maxG=was}
  phTop();
};
renderAsst=function(){ if(PHONE.matches) phSettle(); _phAsst() };
openPanel=function(p){ _phOpen(p); if(!PHONE.matches) return;
  if(!phShows()) S.phFrom=PHTABS.some(([k])=>k===S.ph)?S.ph:'more';
  S.asst=false; S.ph=S.ws==='learning'?'learn':'panel' };
function phGo(tab){
  if(S.ph==='chat') S.phWs=S.ws;
  Object.assign(S,{ph:tab,fs:null,maxG:null,addMenu:null,xm:false,xmWin:null,asst:tab==='review',atab:tab==='review'?'pending':'chat'});
  if(tab==='learn'&&WS.learning){S.ws='learning'; if(!PHLEARN.includes(phGroup()?.act)) _phOpen('shelf')}
  else if(tab==='chat'&&WS[S.phWs]) S.ws=S.phWs;
  render();
  if(tab==='watch'){void sideTool('devices'); void deskView().then(d=>d.resources.usage(),()=>{})}
}
document.addEventListener('click',e=>{
  if(!PHONE.matches) return;
  const b=e.target.closest('[data-ph-tab],[data-ph-open],[data-ph-back],[data-act=goDaily],[data-act=goLearn]');
  if(!b) return;
  if(b.dataset.phTab) return phGo(b.dataset.phTab);
  if('phBack' in b.dataset) return phGo(S.ph==='learn'?'learn':S.phFrom);
  if(b.dataset.act==='goLearn') return phGo('learn');
  const [ws,p]=b.dataset.phOpen?.split(':')||['daily','cal'];
  if(!WS[ws]) return;
  if(S.ph==='chat') S.phWs=S.ws;
  S.ws=ws; S.fs=null; openPanel(p); render();
});
// Turning a tablet or narrowing the window keeps what was on the screen.
PHONE.addEventListener('change',()=>{
  if(PHONE.matches){S.ph=S.ws==='learning'?'learn':'panel'} else {delete document.body.dataset.ph;document.body.classList.remove('phover');if(S.atab==='pending'&&S.ph==='review')S.asst=true}
  render();
});
