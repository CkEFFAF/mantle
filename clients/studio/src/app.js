
(function(){
const P = {
  book:'<path d="M2 4h6a4 4 0 0 1 4 4v12a3 3 0 0 0-3-3H2z"/><path d="M22 4h-6a4 4 0 0 0-4 4v12a3 3 0 0 1 3-3h7z"/>',
  cap:'<path d="M22 10 12 5 2 10l10 5 10-5z"/><path d="M6 12v5c3 3 9 3 12 0v-5"/>',
  cal:'<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
  search:'<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  bell:'<path d="M6 16v-5a6 6 0 0 1 12 0v5l2 2H4z"/><path d="M10 21a2 2 0 0 0 4 0"/>',
  left:'<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M9 3v18"/>',
  right:'<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M15 3v18"/>',
  focus:'<path d="M4 9V5a1 1 0 0 1 1-1h4M15 4h4a1 1 0 0 1 1 1v4M20 15v4a1 1 0 0 1-1 1h-4M9 20H5a1 1 0 0 1-1-1v-4"/>',
  grid:'<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  plus:'<path d="M12 5v14M5 12h14"/>', check:'<path d="M20 6 9 17l-5-5"/>', up:'<path d="M12 19V5M5 12l7-7 7 7"/>',
  at:'<circle cx="12" cy="12" r="4"/><path d="M16 8v5a3 3 0 0 0 6 0v-1a10 10 0 1 0-4 8"/>',
  clip:'<path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"/>',
  chat:'<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
  gauge:'<path d="M12 14l4-4"/><path d="M3.3 19a10 10 0 1 1 17.4 0"/>',
  clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  x:'<path d="M18 6 6 18M6 6l12 12"/>'
};
const ic = (n,s=16,w=1.75)=>`<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${P[n]}</svg>`;
document.querySelectorAll('[data-icon]').forEach(b=>b.innerHTML=ic(b.dataset.icon));
const esc = s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

/* ---------- 示例数据 ---------- */
const BOT = {
  rp:{n:'研究伙伴',i:'研',c:'accent'}, ex:{n:'实验员',i:'实',c:'gray'}, cd:{n:'代码助手',i:'码',c:'gray'},
  co:{n:'学习教练',i:'学',c:'teal'}, sc:{n:'日程助手',i:'日',c:'amber'}, lf:{n:'生活助理',i:'生',c:'amber'}
};
const av = (id,sm)=> id==='g' ? `<span class="av group${sm?' sm':''}">${ic('chat',sm?13:15)}</span>` : `<span class="av ${BOT[id].c}${sm?' sm':''}">${BOT[id].i}</span>`;
const WS = {
  research:{name:'科研', sub:'3DSSG · 论文与实验', icon:'book', title:'3DSSG 项目',
    convs:[{id:'g',name:'3DSSG 群聊',st:'研究伙伴、实验员、代码助手',members:['rp','ex','cd']},
           {id:'rp',name:'研究伙伴',st:'读完 §3，整理了 3 条重点'},
           {id:'ex',name:'实验员',st:'edge-pool-v2 · 34/50 轮',run:true},
           {id:'cd',name:'代码助手',st:'0053 完成，等你审阅'}]},
  learning:{name:'学习', sub:'阅读 · 图解 · 知识网', icon:'cap', title:'MySQL 八股',
    convs:[{id:'g',name:'学习群聊',st:'学习教练、研究伙伴',members:['co','rp']},
           {id:'co',name:'学习教练',st:'12 张卡到期'},
           {id:'rp',name:'研究伙伴',st:'可以把论文段落讲给你听'}]},
  daily:{name:'个人日常', sub:'日历 · 日程 · 清单', icon:'cal', title:'12 月 17 日 周四',
    convs:[{id:'g',name:'日常群聊',st:'日程助手、生活助理',members:['sc','lf']},
           {id:'sc',name:'日程助手',st:'14:00 组会提醒'},
           {id:'lf',name:'生活助理',st:'购物清单还剩 2 项'}]}
};
const MSG = {
  research:{
    g:[{me:1,text:'先看 v2 和基线的对比，重点关注尾部谓词。'},
       {by:'rp',t:'13:12',text:'论文 §3.2 用边特征控制消息权重。要验证它有没有用，先看尾部谓词的召回。',card:'<a class="ref" href="#" data-act="goPaper">'+ic('book',15)+'<span style="flex:1">§3.2 Gated edge pooling</span><span class="small muted">第 5 页 · 定位</span></a>'},
       {by:'ex',t:'13:15',text:'第 34 轮 mR@50 到了 26.47，比基线高 2.48，提升主要来自尾部谓词。',card:'<a class="ref" href="#" data-act="goExp"><span style="flex:1">edge-pool-v2 · mR@50</span><b class="num">26.47</b><span class="delta" style="margin:0">+2.48</span></a>'}],
    rp:[{by:'rp',t:'12:40',text:'§3 读完了，阅读重点里新增 3 条：研究目标、门控公式、消融设置。'}],
    ex:[{by:'ex',t:'13:15',text:'edge-pool-v2 正在跑，预计 2 小时后到第 50 轮。完成后我会在这里汇报，并对比基线 OCRL。'}],
    cd:[{by:'cd',t:'12:58',text:'0053 设备能力广告 v4 已完成，提交在本地分支 mantle/task-0053。等你在“待处理”里审阅。'}]
  },
  learning:{
    g:[{by:'co',t:'13:02',text:'「消息传递」有 2 张卡你上次标了模糊。先用一个场景讲一遍，再做个小测？'},
       {me:1,text:'好，用例子讲。'},
       {by:'co',t:'13:03',text:'房间里有椅子、桌子、台灯。「椅子 靠近 桌子」这条边把桌子的信息传给椅子，门控决定传多少；「台灯 放在 桌子上」这种少见关系，门控会给它更大的权重。',quiz:1}],
    co:[{by:'co',t:'08:00',text:'今天到期 12 张卡，大约 15 分钟。建议放在组会后 15:30。'}],
    rp:[{by:'rp',t:'昨天',text:'你在论文里标的 2 段已经做成复习卡草稿，放进了「3D 场景图基础」。'}]
  },
  daily:{
    g:[{by:'sc',t:'08:30',text:'早。今天下午 14:00 有组会，复习卡 12 张，大约 15 分钟。'},
       {me:1,text:'下午帮我空出 1 小时读论文。'},
       {by:'sc',t:'13:18',text:'组会后 16:00–17:00 是空的，排在这里？',propose:1},
       {by:'lf',t:'13:19',text:'顺路的话，购物清单还有 2 项没勾。'}],
    sc:[{by:'sc',t:'08:30',text:'明早 8:30 的简报会汇总今天的实验结果和待办。'}],
    lf:[{by:'lf',t:'昨天',text:'洗衣液和牛奶快用完了，已加进购物清单。'}]
  }
};
const SUGS = {research:['总结这一节','这段做成复习卡','和基线对比'], learning:['再出一题','把讲解存进笔记','生成 3 张复习卡'], daily:['明天怎么安排','整理待办','晚上提醒我带水']};
const CTX = {research:'Edge-Aware §1 ¶1', learning:'消息传递机制 · 笔记', daily:'今天的日程和待办'};

/* ---------- 状态 ---------- */
const load = (k,d)=>{try{const v=localStorage.getItem('mwb.'+k);return v===null?d:JSON.parse(v)}catch(e){return d}};
const save = (k,v)=>{try{localStorage.setItem('mwb.'+k,JSON.stringify(v))}catch(e){}};
const S = {
  ws:'research', conv:{research:'g',learning:'g',daily:'g'},
  side:load('side',true), asst:load('asst',true), focus:false,
  atab:'chat', usage:false, rtab:'paper',
  revealed:false, pos:3, quiz:null, accepted:false,
  done:{t1:false,t2:true,t3:false,t4:false,t5:true,t6:false,t7:false},
  pending:[
    {id:'p1',kind:'appr',k:'审批',by:'ex',ws:'research',title:'重启 edge-pool-v2',body:'第 35 轮显存不足中断。把 batch size 从 16 降到 12，从第 34 轮检查点继续。',meta:'实验室工作站 · GPU 0',acts:[['允许','primary','已允许重启'],['不要','','已拒绝']]},
    {id:'p2',kind:'rev',k:'审阅',by:'cd',ws:'research',title:'0053 设备能力广告 v4',body:'改了 6 个文件，测试全部通过。提交在本地分支 mantle/task-0053。',meta:'+412 −87',acts:[['查看改动','','已打开改动'],['合并','primary','已合并到 main']]},
    {id:'p3',kind:'ask',k:'问题',by:'rp',ws:'research',title:'消融实验用哪个基线？',body:'两个都能跑，OCRL 和论文一致，SGFN 更快。',acts:[['OCRL','primary','已选 OCRL'],['SGFN','','已选 SGFN']]},
    {id:'p4',kind:'info',k:'通知',by:'sc',ws:'daily',title:'明早 8:30 的简报已排好',body:'包含实验结果、今日复习和日程。',acts:[['知道了','','已标为已读']]}
  ],
  tasks:[
    {by:'ex',ws:'research',title:'edge-pool-v2',st:'运行中 · 第 34/50 轮',p:68},
    {by:'cd',ws:'research',title:'0053 设备能力广告 v4',st:'等你审阅',p:100,wait:true},
    {by:'sc',ws:'daily',title:'每日简报汇总',st:'排队 · 等 DeepSeek 低谷（01:30 后）再用 Flash 跑',p:0,wait:true},
    {by:'co',ws:'learning',title:'从论文选区生成复习卡',st:'运行中 · 2/3 张',p:66}
  ],
  msgs:MSG, toast:null
};
if (S.focus) {S.side=false;S.asst=false}
const pendCount = ()=>S.pending.length;

/* ---------- 顶栏 ---------- */
function peakAt(h){return (h>=9&&h<12)||(h>=14&&h<18)}
function renderTop(){
  const w=WS[S.ws];
  let mini=''; for(let h=0;h<24;h++) mini+=`<i style="background:var(${peakAt(h)?'--peak':'--off'})${h===13?';outline:1.5px solid var(--fg);outline-offset:-1.5px':''}"></i>`;
  let strip=''; for(let h=0;h<24;h++) strip+=`<i class="${h===13?'now':''}" title="${h}:00 ${peakAt(h)?'高峰':'低谷'}" style="background:var(${peakAt(h)?'--peak':'--off'})"></i>`;
  document.getElementById('top').innerHTML = `
    <div style="display:flex;align-items:center;gap:8px;font-weight:700;font-size:16px;letter-spacing:-.01em;padding-right:6px">
      <span style="width:24px;height:24px;border-radius:7px;background:var(--accent);color:var(--on-accent);display:inline-flex;align-items:center;justify-content:center;font-size:13px">M</span>Mantle
    </div>
    <div class="crumb"><h1>${esc(w.title)}</h1><span class="muted small">${esc(w.name)}</span></div>${S.ws==='learning'?learnTop():''}
    <button class="chip nextchip" data-act="ws" data-ws="daily">${ic('clock',15)}<b style="font-weight:500">14:00 组会</b><span class="muted">40 分钟后</span></button>
    <div class="top-right">
      <select id="laySel" class="chip laysel" aria-label="切换布局">${Object.keys(PRESETS[S.ws]).map(n=>`<option ${S.layName[S.ws]===n?'selected':''}>${n}</option>`).join('')}${S.layName[S.ws]==='自定义'?'<option selected>自定义</option>':''}</select>
      <button class="chip" data-act="addPanelTop">${ic('plus',15)}面板</button>
      ${S.pins.ds?`<button class="chip" data-act="xmWin" data-w="res" title="已钉住 · 来自小墨"><span class="strip-mini" aria-hidden="true">${mini}</span><span class="usage-txt small">低谷 · 01:30</span></button>`:''}
      ${S.pins.oc?`<button class="chip warn" data-act="xmWin" data-w="res" title="已钉住 · 来自小墨" aria-label="OpenCode Go 5 小时窗口 86%"><span class="meter-ring" style="--p:86;--c:var(--warn)" aria-hidden="true"></span><span class="usage-txt small num" style="color:var(--warn);font-weight:600">Go 86%</span></button>`:''}
      ${S.pins.gpu?`<button class="chip" data-act="xmWin" data-w="res" title="已钉住 · 来自小墨"><span class="small">GPU 空闲 2/8</span></button>`:''}
      <button class="chip search" data-act="cmdk">${ic('search',15)}<span>搜索、打开、运行命令</span><kbd>⌘K</kbd></button>
      <button class="me" aria-label="账户 EFFAF">E</button>
      ${S.usage?`<div class="pop" role="dialog" aria-label="模型用量">
        <div style="display:flex;flex-direction:column;gap:8px">
          <h3>DeepSeek · 直连 API <span class="pill off">低谷 · 半价</span></h3>
          <div class="row"><span><b class="num" style="font-size:18px">01:30</b> <span class="muted">后切换为高峰（14:00）</span></span></div>
          <div class="strip">${strip}</div>
          <div class="row small muted"><span>0:00</span><span>今天 · 橙色 = 高峰（2 倍价格）</span><span>24:00</span></div>
          <div class="row"><span class="muted">余额</span><span class="num">¥186.40 · 约 35 天</span></div>
        </div>
        <div style="height:1px;background:var(--line2)"></div>
        <div style="display:flex;flex-direction:column;gap:8px">
          <h3>OpenCode Go · 订阅 <span class="pill warn">接近上限</span></h3>
          <div class="row"><span>5 小时滚动窗口</span><span class="num" style="color:var(--warn);font-weight:600">86% · 1 小时 12 分后重置</span></div>
          <div class="bar warn"><i style="width:86%"></i></div>
          <div class="row"><span>本周</span><span class="num">36%</span></div>
          <div class="bar"><i style="width:36%"></i></div>
          <div class="row"><span>本月</span><span class="num">22%</span></div>
          <div class="bar"><i style="width:22%"></i></div>
        </div>
        <div style="padding:10px 12px;border-radius:10px;background:var(--bg);font-size:13px;display:flex;flex-direction:column;gap:4px">
          <b style="font-weight:600">助手会自动处理</b>
          <span>Go 窗口到 90% 时，对话改走 DeepSeek 直连。</span>
          <span>可延后的任务等低谷再跑：现在排队 1 个，在助手的“进行中”里。</span>
        </div>
        <button class="btn" data-act="cmdk">打开模型与用量面板</button>
      </div>`:''}
    </div>`;
}

/* ---------- 左栏 ---------- */
function renderSide(){
  const side=document.getElementById('side');
  side.classList.toggle('rail',!S.side);
  const w=WS[S.ws];
  const convBtn = c => {
    const unread = S.pending.filter(p=>p.ws===S.ws && c.id!=='g' && p.by===c.id).length;
    return `<button class="conv" data-act="conv" data-id="${c.id}" aria-current="${S.conv[S.ws]===c.id}">
      ${av(c.id)}<span class="meta"><b>${esc(c.name)}</b><span>${esc(c.st)}</span></span>
      ${c.run?'<span class="dot-run" title="运行中"></span>':''}${unread?`<span class="badge">${unread}</span>`:''}</button>`};
  const full = `<div class="side-full" style="display:flex;flex-direction:column;min-height:0;flex:1">
    <div class="side-head"><h2>工作面 <span class="muted" style="font-weight:400">3</span></h2>
      <button class="iconbtn" data-act="side" aria-label="收起左栏" title="收起">${ic('left',18)}</button></div>
    <div class="ws-list">${Object.entries(WS).map(([k,v])=>`
      <button class="ws" data-act="ws" data-ws="${k}" aria-current="${S.ws===k}">
        <span class="ic">${ic(v.icon,17)}</span><span style="flex:1;min-width:0"><b>${v.name}</b><span class="small muted">${v.sub}</span></span>
        ${S.ws===k?`<span style="color:var(--accent)">${ic('check',16,2)}</span>`:''}</button>`).join('')}</div>
    ${S.ws==='learning'?learnNav():''}${S.ws==='daily'?dailyNav():''}<div class="sec-label"><span>群组 · ${esc(w.name)}</span><button data-act="cmdk">+ 创建 Bot</button></div>
    <div class="conv-list scroll" style="min-height:0">${w.convs.map(convBtn).join('')}</div>
    <div class="side-foot">
      <button data-act="cmdk">${ic('grid')}<span style="flex:1;text-align:left">全部工具</span><kbd>⌘K</kbd></button>
      <span class="small muted" style="padding:0 8px">记忆 · 设备 · 模型 · 资料库 · Git</span>
    </div></div>`;
  const rail = `<div class="rail-body" ${S.side?'hidden':''} style="display:${S.side?'none':'flex'}">
    <button class="iconbtn" data-act="side" aria-label="展开左栏" title="展开">${ic('left',18)}</button>
    ${Object.entries(WS).map(([k,v])=>`<button class="rail-ws" data-act="ws" data-ws="${k}" aria-current="${S.ws===k}" aria-label="${v.name}"><span class="ic">${ic(v.icon,17)}</span>${v.name.slice(-2)}</button>`).join('')}
    <span class="rail-sep"></span>
    ${w.convs.map(c=>{const u=S.pending.filter(p=>p.ws===S.ws&&c.id!=='g'&&p.by===c.id).length;
      return `<button class="rail-conv" data-act="conv" data-id="${c.id}" aria-current="${S.conv[S.ws]===c.id}" aria-label="${esc(c.name)}" title="${esc(c.name)} · ${esc(c.st)}">${av(c.id)}${u?`<span class="badge">${u}</span>`:''}${c.run?'<span class="dot-run"></span>':''}</button>`}).join('')}
    <button class="iconbtn" style="margin-top:auto" data-act="cmdk" aria-label="全部工具" title="全部工具 ⌘K">${ic('grid',18)}</button>
  </div>`;
  side.innerHTML = (S.side?full:'') + rail;
}

/* ---------- 中间 ---------- */
function chartSvg(){
  const W=600,H=210,L=34,R=12,T=10,B=26, x=e=>L+(e-1)/(33)*(W-L-R), y=v=>T+(28-v)/(28-8)*(H-T-B);
  const v2=[],bs=[]; for(let e=1;e<=34;e++){v2.push([e,9.5+17.6*(1-Math.exp(-e/7.5))]);bs.push([e,9.5+15*(1-Math.exp(-e/7))])}
  const pl=a=>a.map(([e,v])=>`${x(e).toFixed(1)},${y(v).toFixed(1)}`).join(' ');
  let g=''; [10,15,20,25].forEach(v=>{g+=`<line x1="${L}" x2="${W-R}" y1="${y(v)}" y2="${y(v)}" stroke="var(--line2)"/><text x="${L-6}" y="${y(v)+4}" text-anchor="end" font-size="11" fill="var(--muted)">${v}</text>`});
  [1,8,16,24,34].forEach(e=>{g+=`<text x="${x(e)}" y="${H-6}" text-anchor="middle" font-size="11" fill="var(--muted)">${e}</text>`});
  const last=v2[v2.length-1];
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="mR@50 随训练轮数变化：edge-pool-v2 在第 34 轮到 26.47，高于基线">
    ${g}<polyline points="${pl(bs)}" fill="none" stroke="var(--faint)" stroke-width="1.5" stroke-dasharray="5 4"/>
    <polyline points="${pl(v2)}" fill="none" stroke="var(--accent)" stroke-width="2.2"/>
    <circle cx="${x(last[0])}" cy="${y(last[1])}" r="4" fill="var(--accent)"/></svg>`;
}
/* ---------- 助手 ---------- */
function msgHtml(m){
  if(m.me) return `<div class="mine">${esc(m.text)}</div>`;
  let extra=m.card||'';
  if(m.quiz){const opts=[['a','A. 按边给每条消息加权'],['b','B. 删掉出现次数少的关系'],['c','C. 代替节点特征']];
    extra=`<div class="box"><span class="small muted">小测 1/2</span><b>边特征门控的作用是？</b>
      ${opts.map(([k,l])=>`<button class="opt ${S.quiz===k?(k==='a'?'right':'wrong'):''}" data-act="quiz" data-k="${k}">${l}</button>`).join('')}
      ${S.quiz?`<p class="small" style="margin:0;color:var(${S.quiz==='a'?'--teal':'--amber'})">${S.quiz==='a'?'对。门控按边缩放消息，不删除任何边。':'再想想：门控只调整每条消息的权重，不删边，也不替代节点特征。'}</p>`:''}</div>`}
  if(m.propose){extra=`<div class="box"><div style="display:flex;align-items:center;gap:8px">${ic('cal',16)}<b>读 Edge-Aware §2–3</b><span class="small muted" style="margin-left:auto">16:00–17:00</span></div>
    ${S.accepted?`<div style="display:flex;align-items:center;gap:8px;font-size:13px;color:var(--ok)">${ic('check',15,2)}已加入日程<button style="margin-left:auto;color:var(--accent);padding:4px" data-act="accept">撤销</button></div>`
    :`<div style="display:flex;gap:8px"><button class="btn primary" style="flex:1" data-act="accept">加入日程</button><button class="btn" style="flex:1">换个时间</button></div>`}</div>`}
  return `<div class="msg">${av(m.by)}<div class="b"><div class="h"><b>${BOT[m.by].n}</b>${m.t||''}</div><p>${esc(m.text)}</p>${extra}</div></div>`;
}
function renderAsst(){
  if (LIVE.on) syncDraftRoom();
  const a=document.getElementById('asst'); a.classList.toggle('closed',!S.asst);
  const inner=document.getElementById('asstInner'), comp=document.getElementById('composer'), sugs=document.getElementById('sugs');
  if(!S.asst){
    inner.innerHTML=`<div class="asst-rail">
      <button data-act="asst" aria-label="展开助手">${ic('right',18)}<span>展开</span></button>
      <button data-act="openChat" aria-label="对话">${ic('chat',18)}<span>对话</span></button>
      <button data-act="openPending" aria-label="待处理 ${pendCount()} 项">${ic('bell',18)}<span>待处理</span>${pendCount()?`<span class="badge">${pendCount()}</span>`:''}</button>
      <button data-act="openTasks" aria-label="进行中">${ic('clock',18)}<span>进行中</span></button></div>`;
    comp.hidden=true; sugs.hidden=true; return;
  }
  const w=WS[S.ws], cid=S.conv[S.ws], c=w.convs.find(x=>x.id===cid);
  const t=(k,l,extra)=>`<button class="atab" role="tab" data-act="atab" data-t="${k}" aria-selected="${S.atab===k}">${l}${extra||''}</button>`;
  let body='';
  if(S.atab==='chat'){
    body=`<div class="ctx">助手能看到<span>${CTX[S.ws]}<button aria-label="不再共享这项内容" data-act="toast" data-msg="已停止共享当前内容">×</button></span></div>
      <div class="abody scroll" id="abody">${(S.msgs[S.ws][cid]||[]).map(msgHtml).join('')}</div>`;
  } else if(S.atab==='pending'){
    const order=[S.ws,...Object.keys(WS).filter(k=>k!==S.ws)];
    body=`<div class="abody scroll">${S.pending.length?order.map(ws=>{const items=S.pending.filter(p=>p.ws===ws);if(!items.length)return '';
      return `<div class="group-h">${WS[ws].name}${ws===S.ws?' · 当前':''}</div>`+items.map(p=>`<div class="item">
        <div class="top2">${av(p.by,1)}<span class="kind ${p.kind}">${p.k}</span><span class="small muted">${BOT[p.by].n}</span></div>
        <b>${esc(p.title)}</b><span style="line-height:1.6">${esc(p.body)}</span>${p.meta?`<span class="small muted">${esc(p.meta)}</span>`:''}
        <div class="acts">${p.acts.map(([l,cls,done],i)=>`<button class="btn ${cls}" data-act="resolve" data-id="${p.id}" data-i="${i}">${l}</button>`).join('')}</div></div>`).join('')}).join('')
      :`<div class="empty">${ic('check',22,2)}<p>没有需要你处理的事。</p></div>`}
      <p class="small muted" style="margin:0">审批、审阅、Bot 的提问和通知都在这里。顶栏铃铛的数字就是这里的条数。</p></div>`;
  } else {
    body=`<div class="abody scroll">${S.tasks.map(k=>`<div class="item"><div class="top2">${av(k.by,1)}<b style="flex:1">${esc(k.title)}</b><span class="tag ${k.ws==='research'?'r':k.ws==='learning'?'l':'d'}">${WS[k.ws].name}</span></div>
      <span class="small" style="color:var(${k.wait?'--warn':'--muted'})">${esc(k.st)}</span>${k.p?`<div class="bar"><i style="width:${k.p}%"></i></div>`:''}</div>`).join('')}
      <p class="small muted" style="margin:0">每个后台任务都属于一个 Bot，写明在等什么（批准、你、低谷时段、设备）。</p></div>`;
  }
  inner.innerHTML=`<div class="asst-head">${av(cid)}<div class="who"><b>${esc(c.name)}</b><span>${esc(c.st)}</span></div>
      <button class="iconbtn" data-act="asst" aria-label="收起助手" title="收起">${ic('right',18)}</button></div>
    <div class="atabs" role="tablist">${t('chat','对话')}${t('pending','待处理',pendCount()?`<span class="badge">${pendCount()}</span>`:'')}${t('tasks','进行中',`<span class="cnt">${S.tasks.length}</span>`)}</div>${body}`;
  comp.hidden = S.atab!=='chat'; sugs.hidden = S.atab!=='chat';
  sugs.innerHTML = SUGS[S.ws].map(s=>`<button data-act="sug">${s}</button>`).join('');
  document.getElementById('ask').placeholder = cid==='g' ? '@ 某个 Bot，或直接发言' : `问${c.name}`;
  const ab=document.getElementById('abody'); if(ab) ab.scrollTop=ab.scrollHeight;
}

const MASCOT='data:image/png;base64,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';
/* ---------- 小墨 ---------- */
P.pin='<path d="M12 17v5M9 3h6l-1 6 3 3v2H7v-2l3-3z"/>';
P.more='<circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/>';
P.pen='<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>';
P.chart='<path d="M3 3v18h18"/><path d="m7 15 4-4 3 3 5-6"/>';
S.xm=false; S.xmWin=null; S.pins=load('pins',{ds:false,oc:true,gpu:false}); S.xmQA=[];
const apprCount=()=>S.pending.filter(p=>p.kind!=='info').length;
const infoCount=()=>S.pending.filter(p=>p.kind==='info').length;
const BUBS=[['ask','问一句','chat'],['res','资源','gauge'],['focus','专注','focus'],['appr','审批','check'],['note','通知','bell'],['more','更多','plus']];
function renderXm(){
  const box=document.getElementById('xm'), win=document.getElementById('xmWin');
  document.documentElement.style.setProperty('--asst-w',(S.fs?0:(S.asst?384:56))+'px');
  const R=172, cx=38, cy=58, a0=80, step=22;
  const bubs=S.xm?BUBS.map(([k,l,icn],i)=>{const a=(a0+step*i)*Math.PI/180, x=cx+R*Math.cos(a), y=cy-R*Math.sin(a);
    const n=k==='appr'?apprCount():k==='note'?infoCount():0;
    const pressed=k==='focus'?S.focus:S.xmWin===k;
    return `<button class="xm-bub" style="left:${x.toFixed(1)}px;top:${y.toFixed(1)}px;animation-delay:${i*25}ms" data-act="${k==='focus'?'xmFocus':'xmWin'}" data-w="${k}" aria-pressed="${pressed}">${ic(icn,18)}<span>${l}</span>${n?`<span class="badge">${n}</span>`:''}</button>`}).join(''):'';
  box.innerHTML=`${bubs}<button class="xm-face" data-act="xm" aria-expanded="${S.xm}" aria-label="小墨助手：${S.xm?'收起':'打开'}快捷入口">
    <img src="${MASCOT}" alt="" width="76" height="110">${!S.xm&&pendCount()?`<span class="badge">${pendCount()}</span>`:''}</button>`;
  if(!S.xmWin){win.hidden=true;win.innerHTML='';return}
  win.hidden=false;
  const head=t=>`<div class="xm-win-h"><h3>${t}</h3><button class="iconbtn" data-act="xmWin" data-w="" aria-label="关闭小窗">${ic('x',16)}</button></div>`;
  const pinb=k=>`<button class="pinb" data-act="pin" data-k="${k}" aria-pressed="${!!S.pins[k]}" aria-label="${S.pins[k]?'从顶栏取下':'钉到顶栏'}" title="${S.pins[k]?'从顶栏取下':'钉到顶栏'}">${ic('pin',15)}</button>`;
  let h='';
  if(S.xmWin==='res'){
    let strip=''; for(let i=0;i<24;i++) strip+=`<i class="${i===13?'now':''}" title="${i}:00 ${peakAt(i)?'高峰':'低谷'}" style="background:var(${peakAt(i)?'--peak':'--off'})"></i>`;
    const gp=[['0','me','你 · edge-pool-v2'],['1','me','你 · idea-07'],['2','other','lin'],['3','other','lin'],['4','other','zhou'],['5','other','zhou'],['6','free','空闲'],['7','free','空闲']];
    h=head('资源')+`<div class="xm-win-b scroll">
      <p class="small muted" style="margin:0">示例数据 · 点图钉可以钉到顶栏</p>
      <section class="xm-sec"><h4>DeepSeek · 直连 API <span class="pill off">低谷 · 半价</span>${pinb('ds')}</h4>
        <div class="row"><span><b class="num" style="font-size:17px">01:30</b> <span class="muted">后切换为高峰（14:00）</span></span></div>
        <div class="strip">${strip}</div>
        <div class="row small muted"><span>0:00</span><span>橙色 = 高峰（2 倍价格）</span><span>24:00</span></div>
        <div class="row"><span class="muted">余额</span><span class="num">¥186.40 · 约 35 天</span></div></section>
      <section class="xm-sec"><h4>OpenCode Go · 订阅 <span class="pill warn">接近上限</span>${pinb('oc')}</h4>
        <div class="row"><span>5 小时窗口</span><span class="num" style="color:var(--warn);font-weight:600">86% · 1 小时 12 分后重置</span></div>
        <div class="bar warn"><i style="width:86%"></i></div>
        <div class="row"><span>本周</span><span class="num">36%</span></div><div class="bar"><i style="width:36%"></i></div>
        <div class="row"><span>本月</span><span class="num">22%</span></div><div class="bar"><i style="width:22%"></i></div>
        <span class="small muted">Go 窗口到 90% 时，对话自动改走 DeepSeek 直连。</span></section>
      <section class="xm-sec"><h4>GPU · lab-a100 ${pinb('gpu')}</h4>
        <div class="gpus">${gp.map(([id,k,t])=>`<span class="g-${k}" title="GPU ${id} · ${t}">${id}</span>`).join('')}</div>
        <div class="row small muted"><span>你 2 张 · 其他用户 4 张 · 空闲 2 张</span><button style="color:var(--accent)" data-act="goExp">实验看板</button></div></section>
    </div>`;
  } else if(S.xmWin==='appr'){
    const items=S.pending.filter(p=>p.kind!=='info');
    h=head('审批与审阅')+`<div class="xm-win-b scroll">${items.length?items.map(p=>`<div class="item">
      <div class="top2">${av(p.by,1)}<span class="kind ${p.kind}">${p.k}</span><span class="small muted">${BOT[p.by].n} · ${WS[p.ws].name}</span></div>
      <b>${esc(p.title)}</b><span style="line-height:1.6">${esc(p.body)}</span>${p.meta?`<span class="small muted">${esc(p.meta)}</span>`:''}
      <div class="acts">${p.acts.map(([l,cls],i)=>`<button class="btn ${cls}" data-act="resolve" data-id="${p.id}" data-i="${i}">${l}</button>`).join('')}</div></div>`).join('')
      :`<div class="empty">${ic('check',22,2)}<p>没有要你批的事。</p></div>`}</div>`;
  } else if(S.xmWin==='note'){
    const infos=S.pending.filter(p=>p.kind==='info');
    h=head('通知')+`<div class="xm-win-b scroll">
      ${infos.map(p=>`<div class="item"><div class="top2">${av(p.by,1)}<b style="flex:1">${esc(p.title)}</b></div><span class="small muted">${esc(p.body)}</span>
        <div class="acts">${p.acts.map(([l,cls],i)=>`<button class="btn ${cls}" data-act="resolve" data-id="${p.id}" data-i="${i}">${l}</button>`).join('')}</div></div>`).join('')}
      <div class="small muted" style="font-weight:500">进行中</div>
      ${S.tasks.map(k=>`<div class="item" style="gap:6px"><div class="top2">${av(k.by,1)}<b style="flex:1">${esc(k.title)}</b><span class="tag ${k.ws==='research'?'r':k.ws==='learning'?'l':'d'}">${WS[k.ws].name}</span></div>
        <span class="small" style="color:var(${k.wait?'--warn':'--muted'})">${esc(k.st)}</span>${k.p?`<div class="bar"><i style="width:${k.p}%"></i></div>`:''}</div>`).join('')}
    </div>`;
  } else if(S.xmWin==='ask'){
    h=head('问一句')+`<div class="xm-win-b scroll"><p class="small muted" style="margin:0">不打开对话，直接问。小墨看得到你正在看的：${CTX[S.ws]}</p>
      <div class="qa">${S.xmQA.map(m=>m.me?`<div class="mine">${esc(m.text)}</div>`:`<div class="msg"><img src="${MASCOT}" alt="" width="26" height="38" style="flex:none"><div class="b"><p>${esc(m.text)}</p></div></div>`).join('')}</div>
      <form id="xmAsk" style="display:flex;gap:8px"><label for="xmQ" style="position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)">问小墨</label>
        <input id="xmQ" class="field" autocomplete="off" placeholder="例如：现在跑什么最便宜？"><button class="send" type="submit" aria-label="发送">${ic('up',16,2)}</button></form>
      <div style="display:flex;flex-wrap:wrap;gap:6px">${['现在跑什么最便宜？','v2 什么时候跑完？','今天还剩什么事？'].map(s=>`<button class="btn" style="height:30px;font-size:13px;font-weight:400" data-act="xmQuick">${s}</button>`).join('')}</div></div>`;
  } else if(S.xmWin==='more'){
    const q=[['chat','新对话','openChat'],['pen','记一笔','xmNote'],['book','读论文','goPaper'],['chart','实验看板','goExp'],['cap','今日复习','goLearn'],['cal','今天日程','goDaily'],['clock','进行中','openTasks'],['grid','全部工具','cmdk']];
    h=head('快捷入口')+`<div class="xm-win-b"><div class="quick">${q.map(([i,l,a])=>`<button data-act="${a}">${ic(i,18)}<span>${l}</span></button>`).join('')}</div>
      <p class="small muted" style="margin:0">记忆、设备、模型、资料库、Git 在「全部工具」里（⌘K）。</p></div>`;
  }
  win.innerHTML=h; win.setAttribute('aria-label',{res:'资源',appr:'审批与审阅',note:'通知',ask:'问一句',more:'快捷入口'}[S.xmWin]);
  if(S.xmWin==='ask'){const f=document.getElementById('xmAsk');f.onsubmit=e=>{e.preventDefault();const v=document.getElementById('xmQ').value.trim();if(v)xmAnswer(v)}}
}
function xmAnswer(q){
  const A={'现在跑什么最便宜？':'DeepSeek 现在是低谷价，01:30 后才转高峰。每日简报已经排在低谷时段跑。OpenCode Go 的 5 小时窗口用到 86%，长任务先别放在它上面。',
    'v2 什么时候跑完？':'edge-pool-v2 在第 34/50 轮，按现在的速度大约 2 小时后跑完。跑完后实验员会在 3DSSG 群聊里汇报。',
    '今天还剩什么事？':'14:00 组会，15:30 复习 12 张卡，18:30 羽毛球。还有 '+apprCount()+' 件事等你审批。'};
  S.xmQA.push({me:1,text:q},{text:A[q]||'（原型）收到。真实版本会在这里直接回答，需要展开时再转到右侧对话。'});
  renderXm(); const i=document.getElementById('xmQ'); if(i) i.focus();
}
document.addEventListener('click',e=>{
  const b=e.target.closest('[data-act]'); if(!b) return;
  switch(b.dataset.act){
    case 'xm': S.xm=!S.xm; if(!S.xm) S.xmWin=null; renderXm(); break;
    case 'xmWin': S.xmWin=(b.dataset.w&&S.xmWin!==b.dataset.w)?b.dataset.w:null; if(S.xmWin) S.xm=true; renderXm(); break;
    case 'xmFocus': S.focus=!S.focus; S.side=!S.focus; S.asst=!S.focus; save('side',S.side); save('asst',S.asst); render(); toast(S.focus?'专注模式：两侧已收起，小墨还在':'已退出专注模式'); break;
    case 'pin': S.pins[b.dataset.k]=!S.pins[b.dataset.k]; save('pins',S.pins); renderTop(); renderXm(); toast(S.pins[b.dataset.k]?'已钉到顶栏':'已从顶栏取下'); break;
    case 'xmQuick': xmAnswer(b.textContent); break;
    case 'xmNote': toast('原型：这里弹出一句话速记，存进当前工作面的笔记'); break;
    case 'goLearn': S.ws='learning'; S.atab='chat'; S.xmWin=null; render(); break;
    case 'goDaily': S.ws='daily'; S.atab='chat'; S.xmWin=null; render(); break;
    case 'goPaper': case 'goExp': case 'openChat': case 'openTasks': S.xmWin=null; renderXm(); break;
  }
});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&S.xmWin){S.xmWin=null;renderXm()}});

/* ---------- 论文阅读器：左侧栏（目录 / 图表 / 阅读重点 / 高亮笔记）+ 正文 ---------- */
P.list='<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>';
P.lang='<path d="m5 8 6 6M4 14l6-6 2-3M2 5h12M7 2h1M22 22l-5-10-5 10M14 18h6"/>';
P.mark='<path d="m9 11-6 6v3h9l3-3"/><path d="m22 12-4.6 4.6a2 2 0 0 1-2.8 0l-5.2-5.2a2 2 0 0 1 0-2.8L14 4"/>';
P.star='<path d="m12 3 2.6 5.6 6.1.7-4.5 4.1 1.2 6-5.4-3-5.4 3 1.2-6L3.3 9.3l6.1-.7z"/>';
P.quote='<path d="M7 7h4v4H7zM7 11c0 3-1 5-3 6M15 7h4v4h-4zM15 11c0 3-1 5-3 6"/>';
P.target='<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>';
P.expand='<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>';
P.shrink='<path d="M4 14h6v6M20 10h-6V4M14 10l7-7M3 21l7-7"/>';
P.image='<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-5-5L5 21"/>';
P.chevL='<path d="m15 18-6-6 6-6"/>'; P.chevD='<path d="m6 9 6 6 6-6"/>'; P.chevU='<path d="m18 15-6-6-6 6"/>';
P.ask='<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/><path d="M9.5 9a2.5 2.5 0 0 1 4.8 1c0 1.7-2.3 2-2.3 3M12 16h.01"/>';
P.flask='<path d="M9 3h6M10 3v6L4.5 19a1.5 1.5 0 0 0 1.3 2h12.4a1.5 1.5 0 0 0 1.3-2L14 9V3"/>';
P.refresh='<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>';
const CAT={goal:['研究目标','--teal','--teal-soft'],contrib:['贡献 / 创新点','--accent','--accent-soft'],method:['方法 / Pipeline','--violet','--violet-soft'],
  claim:['核心观点','--amber','--amber-soft'],obs:['实验现象','--ok','--ok-soft'],limit:['局限','--rose','--rose-soft']};
const KEYS=[
 {id:'h-goal1',cat:'goal',en:'Our goal is to recover less frequent predicates while preserving performance on common ones.',zt:'我们的目标是找回出现较少的谓词，同时保持常见谓词上的表现。',sum:'提升尾部谓词召回，同时不损失常见谓词'},
 {id:'h-c1',cat:'contrib',en:'an edge-aware gate that scales every message by a weight computed from the edge features',zt:'边感知门控：用边特征算出的权重缩放每条消息',sum:'边感知门控：用边特征给每条消息加权'},
 {id:'h-c2',cat:'contrib',en:'a residual path that keeps frequent relations stable',zt:'一条残差通路，让常见关系保持稳定',sum:'残差通路：常见关系不被门控压下去'},
 {id:'h-c3',cat:'contrib',en:'an evaluation protocol that reports mR@K by predicate frequency',zt:'一种按谓词频率分桶报告 mR@K 的评估方式',sum:'按频率分桶报告 mR@K 的评估方式'},
 {id:'h-m1',cat:'method',en:'Figure 1 shows the pipeline: point features, object and edge embeddings, L layers of gated message passing, then node and edge classifiers.',zt:'图 1 是整体流程：点特征 → 物体与边嵌入 → L 层门控消息传递 → 节点与边分类器。',sum:'Pipeline：点云 → 物体/边嵌入 → L 层门控消息传递 → 分类（图 1）'},
 {id:'h-m2',cat:'method',en:'',zt:'',sum:'门控公式：g = σ(W·e)，消息逐通道相乘（式 2）'},
 {id:'h-m3',cat:'method',en:'A residual path keeps an ungated copy of each message, so frequent relations are not suppressed.',zt:'残差通路保留每条消息未经门控的副本，常见关系因此不会被压制。',sum:'残差保留未门控的消息副本'},
 {id:'h-k1',cat:'claim',en:'We argue that rare relations are drowned out during aggregation rather than absent from the features.',zt:'我们认为，罕见关系不是特征里没有，而是在聚合时被淹没了。',sum:'罕见关系不是特征里没有，而是聚合时被淹没'},
 {id:'h-k2',cat:'claim',en:'We show that changing how messages are combined is enough, without resampling the data.',zt:'我们表明，只改变消息的合并方式就够了，不需要对数据重采样。',sum:'只改聚合方式就够，不需要重采样'},
 {id:'h-k3',cat:'claim',en:'This suggests the gate mainly fixes early aggregation rather than late fine-tuning.',zt:'这说明门控主要修正的是早期的聚合，而不是后期的微调。',sum:'门控主要修正早期聚合'},
 {id:'h-o1',cat:'obs',en:'Tail mR@50 improves by 4.4 points while R@50 on frequent predicates stays within 0.3 of the baseline.',zt:'尾部 mR@50 提升 4.4，常见谓词的 R@50 与基线相差不超过 0.3。',sum:'尾部 mR@50 +4.4，常见 R@50 差距 ≤ 0.3（表 1）'},
 {id:'h-o2',cat:'obs',en:'Removing the residual path costs 0.9 R@50 on frequent predicates.',zt:'去掉残差通路后，常见谓词的 R@50 下降 0.9。',sum:'去掉残差，常见 R@50 掉 0.9'},
 {id:'h-o3',cat:'obs',en:'Most of the gain on tail predicates appears within the first 10 epochs.',zt:'尾部谓词的大部分提升出现在前 10 轮。',sum:'尾部提升集中在前 10 轮'},
 {id:'h-l1',cat:'limit',en:'The gate adds about 6% training time, and we only evaluate on 3DSSG.',zt:'门控让训练时间增加约 6%，并且我们只在 3DSSG 上做了评估。',sum:'训练慢约 6%，只在 3DSSG 上验证'}
];
const KEY=Object.fromEntries(KEYS.map(k=>[k.id,k]));
const PAPER=[
 {id:'s-abs',n:'',t:'Abstract',paras:[[['3D semantic scene graph prediction labels objects in a point cloud and the relations between them. Rare relations are often missed. We propose edge-aware message passing and show that tail mR@50 on 3DSSG improves by 4.4 points.'],
   ['3D 语义场景图预测要标出点云中的物体及其关系，罕见关系常被漏掉。我们提出边感知消息传递，在 3DSSG 上把尾部 mR@50 提高了 4.4。']]]},
 {id:'s-1',n:'1',t:'Introduction',paras:[
   [['Rare relations such as “hanging on” or “supported by” are often missed. ',{k:'h-k1'}],['「挂在」「被支撑」这类罕见关系常被漏掉。',{k:'h-k1'}]],
   [[{k:'h-goal1'},' To do so, we change only the aggregation step of the graph network.'],[{k:'h-goal1'},'为此，我们只改动图网络的聚合步骤。']],
   [['Our contributions are threefold: (1) ',{k:'h-c1'},'; (2) ',{k:'h-c2'},'; (3) ',{k:'h-c3'},'.'],['我们的贡献有三点：（1）',{k:'h-c1'},'；（2）',{k:'h-c2'},'；（3）',{k:'h-c3'},'。']]]},
 {id:'s-2',n:'2',t:'Related Work',paras:[
   [['Prior work rebalances the training data or reweights the loss for tail classes. These methods change what the model sees, not how messages are combined. ',{k:'h-k2'}],['已有工作对尾部类别重采样或重新加权损失，改变的是模型看到什么，而不是消息怎么合并。',{k:'h-k2'}]]]},
 {id:'s-3',n:'3',t:'Method',paras:[]},
 {id:'s-3-1',n:'3.1',t:'Overview',lvl:2,fig:'pipe',paras:[[[{k:'h-m1'}],[{k:'h-m1'}]]]},
 {id:'s-3-2',n:'3.2',t:'Edge-aware gate',lvl:2,eq:1,paras:[
   [['For an edge from object j to object i with feature e_ij, we compute a channel-wise gate and scale the message:'],['对从物体 j 指向物体 i、特征为 e_ij 的边，我们算出逐通道的门控并缩放消息：']],
   [[{k:'h-m3'}],[{k:'h-m3'}]]]},
 {id:'s-3-3',n:'3.3',t:'Training',lvl:2,paras:[[['We train for 50 epochs with AdamW, learning rate 5e-4 and batch size 16.'],['训练 50 轮，使用 AdamW，学习率 5e-4，batch size 16。']]]},
 {id:'s-4',n:'4',t:'Experiments',paras:[]},
 {id:'s-4-1',n:'4.1',t:'Setup',lvl:2,paras:[[['We evaluate on 3DSSG with 160 object classes and 26 predicates, and report mR@K, tail mR@K (predicates with fewer than 100 training samples) and R@K.'],['在 3DSSG（160 个物体类、26 个谓词）上评估，报告 mR@K、尾部 mR@K（训练样本少于 100 的谓词）和 R@K。']]]},
 {id:'s-4-2',n:'4.2',t:'Main results',lvl:2,tab:1,paras:[[[{k:'h-o1'}],[{k:'h-o1'}]]]},
 {id:'s-4-3',n:'4.3',t:'Ablation',lvl:2,paras:[[[{k:'h-o2'}],[{k:'h-o2'}]],[[{k:'h-o3'},' ',{k:'h-k3'}],[{k:'h-o3'},{k:'h-k3'}]]]},
 {id:'s-5',n:'5',t:'Conclusion',paras:[
   [['Gating messages by edge features recovers rare relations without hurting common ones.'],['用边特征给消息加门控，能找回罕见关系，又不伤害常见关系。']],
   [[{k:'h-l1'}],[{k:'h-l1'}]]]}
];
const FIGS=[{id:'fig-1',n:'图 1',t:'整体 Pipeline',sec:'3.1'},{id:'h-m2',n:'式 (2)',t:'门控公式',sec:'3.2'},{id:'tab-1',n:'表 1',t:'3DSSG 主要结果',sec:'4.2'}];
S.rd=Object.assign({zh:true,hl:true,side:true,stab:'toc',fs:16.5,catF:'all'},load('rd2',{}));S.rd.jump={};
const saveRd=()=>save('rd2',{zh:S.rd.zh,hl:S.rd.hl,side:S.rd.side,stab:S.rd.stab,fs:S.rd.fs,catF:S.rd.catF});
S.hlNotes=[{id:'n1',at:'h-goal1',quote:'Our goal is to recover less frequent predicates…',text:'研究目标很清楚：长尾关系，要同时看 mR@K 和 R@K。',time:'昨天 22:10'},
  {id:'n2',at:'h-m2',quote:'式 (2) 门控公式',text:'门控是逐通道的，和 GAT 每条边一个标量不同。',time:'昨天 22:14'}];
const seg=(arr,lang)=>arr.map(x=>typeof x==='string'?esc(x):(()=>{const k=KEY[x.k];const t=lang==='en'?k.en:k.zt;
  return lang==='en'?`<mark class="hl c-${k.cat}" id="${k.id}" data-k="${k.cat}" title="${CAT[k.cat][0]}">${esc(t)}</mark>`:`<mark class="hl c-${k.cat}">${esc(t)}</mark>`})()).join('');
const plain=arr=>arr.map(x=>typeof x==='string'?x:KEY[x.k].en).join('');
function pipeFig(){
  const st=[['点云','N × 3 + RGB'],['物体 / 边嵌入','PointNet · 边几何特征'],['门控消息传递 × L','g = σ(W·e) · 残差'],['节点 / 边分类','160 类物体 · 26 类谓词'],['场景图','物体 + 关系']];
  return `<figure class="pfig" id="fig-1"><button class="figask" data-act="askPick" data-fig="fig-1">${ic('ask',14)}问这张图</button><div class="pipe">${st.map(([a,b],i)=>`${i?'<span class="arr" aria-hidden="true">→</span>':''}<div class="stage${i===2?' key':''}"><b>${a}</b><span>${b}</span></div>`).join('')}</div>
    <figcaption><b>图 1</b> 整体流程。核心改动在第三步：每条边的消息先乘以门控，再与残差相加。</figcaption></figure>`;
}
function eqBlock(){return `<div class="peq hl-block c-method" id="h-m2" data-k="method"><span>g<sub>ij</sub> = σ(W<sub>g</sub> e<sub>ij</sub>),&nbsp;&nbsp; m<sub>ij</sub> = g<sub>ij</sub> ⊙ φ(h<sub>j</sub>, e<sub>ij</sub>) + α · φ(h<sub>j</sub>, e<sub>ij</sub>)</span><span class="eqn">(2)</span><button class="figask" data-act="askPick" data-fig="h-m2">${ic('ask',14)}问这个公式</button></div>`}
function tabBlock(){return `<figure class="pfig" id="tab-1"><button class="figask" data-act="askPick" data-fig="tab-1">${ic('ask',14)}问这张表</button><figcaption style="margin:0 0 8px"><b>表 1</b> 3DSSG 上的主要结果，均为第 34 轮。</figcaption><div style="overflow-x:auto"><table class="ptab">
  <thead><tr><th scope="col">方法</th><th scope="col" class="r">mR@50</th><th scope="col" class="r">尾部 mR@50</th><th scope="col" class="r">常见 R@50</th></tr></thead>
  <tbody><tr><th scope="row">OCRL（基线）</th><td class="r num">23.99</td><td class="r num">9.71</td><td class="r num">61.5</td></tr>
  <tr><th scope="row">Ours，无残差</th><td class="r num">25.05</td><td class="r num">12.80</td><td class="r num">60.6</td></tr>
  <tr class="best"><th scope="row">Ours</th><td class="r num">26.47</td><td class="r num">14.14</td><td class="r num">61.2</td></tr></tbody></table></div></figure>`}
function paperSecOf(id){for(const s of PAPER){if(JSON.stringify(s.paras).includes('"'+id+'"'))return s.id;if(id==='h-m2'&&s.eq)return s.id}return null}
function figMini(id){
  if(id==='fig-1')return `<div class="mini pipe-mini">${['点云','嵌入','门控 ×L','分类','场景图'].map((t,i)=>`<i class="${i===2?'key':''}">${t}</i>`).join('<b>›</b>')}</div>`;
  if(id==='h-m2')return `<div class="mini" style="font-family:var(--serif)">g = σ(W·e),&nbsp; m = g ⊙ φ + α·φ</div>`;
  return `<div class="mini"><table class="ptab" style="min-width:0;font-size:11px"><tr><td>OCRL</td><td class="r">23.99</td></tr><tr class="best"><td>Ours</td><td class="r">26.47</td></tr></table></div>`;
}
function readerHtml(){
  const r=S.rd, counts={}; KEYS.forEach(k=>counts[k.cat]=(counts[k.cat]||0)+1);
  const secCats=s=>[...new Set(KEYS.filter(k=>paperSecOf(k.id)===s.id).map(k=>k.cat))];
  const st=(k,l,n)=>`<button role="tab" aria-selected="${r.stab===k}" data-act="rdTab" data-t="${k}">${l}${n!=null?` <span class="num muted">${n}</span>`:''}</button>`;
  let side='';
  if(r.stab==='toc') side=PAPER.map(s=>`<button class="ti${s.lvl?' l2':''}" data-act="rdJump" data-to="${s.id}" data-sec="${s.id}"><span class="tn">${s.n}</span><span class="tt">${s.t}</span><span class="tdots">${secCats(s).map(c=>`<i style="background:var(${CAT[c][1]})" title="${CAT[c][0]}"></i>`).join('')}</span></button>`).join('');
  if(r.stab==='figs') side=FIGS.map(f=>`<div class="figcard"><button class="figjump" data-act="rdJump" data-to="${f.id}">${figMini(f.id)}<span><b>${f.n}</b> ${f.t}<span class="small muted"> · §${f.sec}</span></span></button>
      <div class="kacts"><button data-act="rdJump" data-to="${f.id}">${ic('target',13)}跳到</button><button data-act="askPick" data-fig="${f.id}">${ic('ask',13)}问…</button></div></div>`).join('');
  if(r.stab==='keys'){const list=KEYS.filter(k=>r.catF==='all'||k.cat===r.catF);
    side=`<div class="kfilter"><button aria-pressed="${r.catF==='all'}" data-act="rdCatF" data-c="all">全部 ${KEYS.length}</button>${Object.entries(CAT).map(([c,[n]])=>`<button class="c-${c}" aria-pressed="${r.catF===c}" data-act="rdCatF" data-c="${c}"><i></i>${n.split(' ')[0]} ${counts[c]}</button>`).join('')}</div>
      ${list.map(k=>`<div class="kitem c-${k.cat}"><button class="ksum" data-act="rdJump" data-to="${k.id}"><span class="kcat">${CAT[k.cat][0]}</span>${esc(k.sum)}</button>
        <div class="kacts kcompact"><button data-act="rdNote" data-id="${k.id}" title="记笔记">${ic('pen',13)}笔记</button><button data-act="rdCiteK" data-id="${k.id}" title="引用到对话">${ic('quote',13)}引用</button><button data-act="toLearn" data-id="${k.id}" title="加入学习：生成复习卡">${ic('cards',13)}学习</button><button data-act="askPick" data-key="${k.id}" title="问群聊、某个 bot 或小墨">${ic('ask',13)}问</button><button class="kright" data-act="rdJump" data-to="${k.id}" title="定位原文">${ic('target',13)}定位</button></div></div>`).join('')}
      <p class="small muted" style="margin:8px 4px">研究伙伴读完全文后标注。点分类可筛选，点条目跳到原文。</p>`}
  if(r.stab==='notes') side=notesSide(); else if(false) side=S.hlNotes.length?S.hlNotes.map(n=>`<div class="nitem"><button class="ksum" data-act="rdJump" data-to="${n.at}"><span class="nq">${esc(n.quote)}</span>${esc(n.text)}</button><span class="small muted">${n.time}</span></div>`).join('')
      :`<p class="small muted" style="margin:8px">还没有高亮和笔记。选中正文里的文字，点「记笔记」或「高亮」。</p>`;
  const body=PAPER.map(s=>{let h=`<h${s.lvl?3:2} id="${s.id}" class="psec" data-sec="${s.id}">${s.n?`<span class="sn">${s.n}</span>`:''}${s.t}</h${s.lvl?3:2}>`;
    s.paras.forEach(([en,zh],i)=>{const pid=`${s.id}-p${i+1}`, hasK=en.some(x=>typeof x!=='string');
      h+=`<div class="pp${hasK?' haskey':''}" id="${pid}"><span class="pn" aria-hidden="true">¶${i+1}</span><p class="en">${cmMark(seg(en,'en'),pid)}</p>${r.zh?`<p class="zh">${seg(zh,'zh')}</p>`:''}
        <div class="pacts"><button data-act="askPick" data-para="${pid}">${ic('ask',13)}问</button><button data-act="cmAddP" data-pid="${pid}">${ic('comment',13)}批注</button><button data-act="rdCiteP" data-para="${pid}">${ic('quote',13)}引用到对话</button><button data-act="rdNoteP" data-para="${pid}">${ic('pen',13)}记笔记</button>${hasK?`<button data-act="toLearn" data-id="${en.find(x=>typeof x!=='string').k}">${ic('cards',13)}加入学习</button>`:''}</div>${cmSide(pid)}</div>`;
      if(s.eq&&i===0)h+=eqBlock();});
    if(s.fig)h+=pipeFig(); if(s.tab)h+=tabBlock(); return h}).join('');
  const isFs=S.fs==='paper';
  return `<div class="reader${r.hl?'':' nohl'}${r.side?'':' noside'}" style="--pfs:${r.fs}px">
    <div class="rtool">
      <button class="tool" data-act="rdSide" aria-pressed="${r.side}" title="显示或隐藏侧栏">${ic('list',15)}侧栏</button>
      <button class="tool" data-act="rdZh" aria-pressed="${r.zh}">${ic('lang',15)}全文翻译</button>
      <button class="tool" data-act="rdHl" aria-pressed="${r.hl}">${ic('mark',15)}重点高亮</button>
      <button class="tool" data-act="rdKeys" aria-pressed="${r.side&&r.stab==='keys'}">${ic('star',15)}阅读重点</button>
      <span class="rtr"><button class="tool" data-act="rdFs" data-d="-1" aria-label="缩小字号">A−</button><button class="tool" data-act="rdFs" data-d="1" aria-label="放大字号">A+</button>
      <button class="tool" data-act="${isFs?'fsOff':'fsOn'}" data-pid="paper">${ic(isFs?'shrink':'expand',15)}${isFs?'还原 <kbd>Esc</kbd>':'全屏'}</button></span>
      <div class="rprog"><i id="rprog"></i></div>
    </div>
    <div class="rbody">
      <aside class="rside" aria-label="阅读侧栏"><div class="stabs" role="tablist">${st('toc','目录')}${st('figs','图表',FIGS.length)}${st('keys','阅读重点',KEYS.length)}${st('notes','批注',S.cm.length)}
        <button class="iconbtn sm sclose" data-act="rdSide" aria-label="收起侧栏">${ic('chevL',15)}</button></div><div class="slist">${side}</div></aside>
      <article class="paper2"><h1>Edge-Aware Message Passing for 3D Scene Graph Prediction</h1>
        <p class="paper-meta">示例论文 · 12 页 · ${ic('check',13,2)} 研究伙伴已读 · ${KEYS.length} 处重点</p>${body}</article>
    </div></div>`;
}
function rdJump(id){const el=document.getElementById(id);if(!el)return;const body=el.closest('.gbody');
  if(body){const top=el.getBoundingClientRect().top-body.getBoundingClientRect().top+body.scrollTop-110;body.scrollTo({top,behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'})}
  el.classList.remove('flash');void el.offsetWidth;el.classList.add('flash');}
function rdSpy(body){const r=body.querySelector('.reader');if(!r)return;const top=body.getBoundingClientRect().top+130;let cur=null;
  r.querySelectorAll('.paper2 .psec').forEach(h=>{if(h.getBoundingClientRect().top<top)cur=h.id});
  r.querySelectorAll('.slist .ti[data-sec]').forEach(b=>b.classList.toggle('on',b.dataset.sec===(cur||'s-abs')));
  const p=r.querySelector('#rprog');if(p)p.style.width=Math.min(100,body.scrollTop/Math.max(1,body.scrollHeight-body.clientHeight)*100)+'%'}
document.addEventListener('scroll',e=>{const b=e.target;if(b.classList&&b.classList.contains('gbody'))rdSpy(b)},true);

/* 问谁：群聊 / 某个 bot / 小墨 */
const ASK_TO=[['g','3DSSG 群聊','全员可见，谁合适谁回答'],['rp','研究伙伴','读论文、找依据'],['ex','实验员','和实验结果对照'],['cd','代码助手','怎么实现'],['xm','小墨 · 问一句','不进对话，直接答']];
let askCtx=null;
function quoteOf(b){if(b.dataset.para){const el=document.getElementById(b.dataset.para);return el?el.querySelector('.en').textContent.trim():''}
  if(b.dataset.key){const k=KEY[b.dataset.key];return k.en||k.sum}
  if(b.dataset.fig){const f=FIGS.find(x=>x.id===b.dataset.fig);return f?`${f.n} ${f.t}`:''}return b.dataset.q||''}
function openAsk(x,y,quote,kind){askCtx={quote,kind};const old=document.getElementById('askpop');if(old)old.remove();
  const d=document.createElement('div');d.id='askpop';d.className='ctxmenu';d.setAttribute('role','menu');
  d.innerHTML=`<div class="small muted" style="padding:6px 10px 4px">把这${kind}发给…</div>`+ASK_TO.map(([id,n,sub])=>`<button role="menuitem" data-act="askTo" data-to="${id}">${id==='xm'?`<img src="${MASCOT}" alt="" width="22" height="32" style="margin:-4px 0">`:av(id,1)}<span style="flex:1;min-width:0"><b style="font-weight:500;display:block">${n}</b><span class="small muted">${sub}</span></span></button>`).join('');
  document.body.appendChild(d);const w=250,h=d.offsetHeight;d.style.left=Math.max(8,Math.min(innerWidth-w-8,x))+'px';d.style.top=Math.max(8,Math.min(innerHeight-h-8,y))+'px';
  d.querySelector('button').focus();}
function sendAsk(to){if(!askCtx)return;const q=askCtx.quote.length>140?askCtx.quote.slice(0,140)+'…':askCtx.quote;document.getElementById('askpop')?.remove();
  if(to==='xm'){S.xm=true;S.xmWin='ask';S.xmQA.push({me:1,text:'「'+q+'」这是什么意思？'},{text:'（原型）小墨会在这里直接回答，不写进任何对话。需要讨论时点右侧助手继续。'});renderXm();askCtx=null;return}
  const ws='research';S.ws=S.ws==='learning'?S.ws:ws;const conv=S.ws==='research'?to:(to==='g'?'g':'rp');
  S.conv[S.ws]=conv;S.asst=true;S.atab='chat';S.fs=null;const list=S.msgs[S.ws][conv]||(S.msgs[S.ws][conv]=[]);
  list.push({me:1,text:'「'+q+'」\n这里是什么意思？'});const by=conv==='g'?'rp':conv;render();
  setTimeout(()=>{list.push({by,t:'现在',text:by==='ex'?'对照 edge-pool-v2：第 34 轮尾部 mR@50 是 14.14，和论文里说的趋势一致。':by==='cd'?'在我们的代码里对应 models/gnn.py 的 message()，门控在 v2 分支 a3f91c2。':'（原型）这句的意思是：罕见关系不是没被看到，而是被常见关系的消息盖过了。依据在 §1 ¶1 和 §4.3。'});renderAsst()},500);
  toast('已发给 '+ASK_TO.find(a=>a[0]===to)[1]);askCtx=null}

document.addEventListener('click',e=>{
  const b=e.target.closest('[data-act]');
  if(document.getElementById('askpop')&&!e.target.closest('#askpop')&&!(b&&b.dataset.act==='askPick')){document.getElementById('askpop').remove()}
  if(!b)return;
  switch(b.dataset.act){
    case 'rdJump':{const to=b.dataset.to;setTimeout(()=>rdJump(to),0);break}
    case 'rdTab':S.rd.stab=b.dataset.t;S.rd.side=true;saveRd();renderMain();break;
    case 'rdSide':S.rd.side=!S.rd.side;saveRd();renderMain();break;
    case 'rdKeys':if(S.rd.side&&S.rd.stab==='keys')S.rd.side=false;else{S.rd.side=true;S.rd.stab='keys'}saveRd();renderMain();break;
    case 'rdCatF':S.rd.catF=b.dataset.c;saveRd();renderMain();if(b.dataset.c!=='all'){const c=b.dataset.c,list=KEYS.filter(k=>k.cat===c);const i=((S.rd.jump[c]??-1)+1)%list.length;S.rd.jump[c]=i;setTimeout(()=>rdJump(list[i].id),0)}break;
    case 'rdZh':S.rd.zh=!S.rd.zh;saveRd();renderMain();break;
    case 'rdHl':S.rd.hl=!S.rd.hl;saveRd();renderMain();break;
    case 'rdFs':S.rd.fs=Math.max(14,Math.min(21,S.rd.fs+(+b.dataset.d)));saveRd();renderMain();break;
    case 'rdNote':{const k=KEY[b.dataset.id];S.hlNotes.unshift({id:uid(),at:k.id,quote:(k.en||k.sum).slice(0,60)+'…',text:'（新笔记）'+k.sum,time:'刚刚'});renderMain();toast('已记到高亮笔记');break}
    case 'rdCiteK':{const k=KEY[b.dataset.id];const cv=S.conv[S.ws];S.asst=true;S.atab='chat';S.fs=null;(S.msgs[S.ws][cv]=S.msgs[S.ws][cv]||[]).push({me:1,text:'引用「'+(k.en||k.sum)+'」（'+CAT[k.cat][0]+'）'});render();toast('已引用到当前对话');break}
    case 'rdNoteP':{const el=document.getElementById(b.dataset.para);S.hlNotes.unshift({id:uid(),at:b.dataset.para,quote:el.querySelector('.en').textContent.slice(0,60)+'…',text:'（新笔记）',time:'刚刚'});S.rd.side=true;S.rd.stab='notes';renderMain();toast('已记到高亮笔记');break}
    case 'rdCiteP':{const el=document.getElementById(b.dataset.para);const cv=S.conv[S.ws];S.asst=true;S.atab='chat';S.fs=null;(S.msgs[S.ws][cv]=S.msgs[S.ws][cv]||[]).push({me:1,text:'引用「'+el.querySelector('.en').textContent.slice(0,120)+'…」'});render();toast('已引用到当前对话');break}
    case 'askPick':{openAnswerFrom(b);break}
    case 'askTo':sendAsk(b.dataset.to);break;
  }
});
/* 选中文字时浮出操作条 */
document.addEventListener('mouseup',e=>{const old=document.getElementById('selpop');if(old&&!e.target.closest('#selpop'))old.remove();
  if(!e.target.closest('.paper2'))return;const sel=getSelection();const t=sel&&String(sel).trim();if(!t||t.length<4)return;
  const rc=sel.getRangeAt(0).getBoundingClientRect();const d=document.createElement('div');d.id='selpop';d.className='selbar';d.setAttribute('role','toolbar');d.setAttribute('aria-label','选中文字的操作');
  d.style.cssText=`position:fixed;margin:0;z-index:80;left:${Math.max(8,Math.min(innerWidth-360,rc.left))}px;top:${Math.max(8,rc.top-48)}px`;
  d.innerHTML=`<button class="primary" data-act="askPick" data-q="${esc(t)}">${ic('ask',14)}问…${ic('chevD',12)}</button><button data-act="selNote">记笔记</button><button data-act="selHl">高亮</button><button data-act="toast" data-msg="已生成复习卡草稿，放进「3D 场景图基础」">做成复习卡</button>`;
  document.body.appendChild(d)});
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;
  if(b.dataset.act==='selNote'||b.dataset.act==='selHl'){const t=String(getSelection()).trim();document.getElementById('selpop')?.remove();
    S.hlNotes.unshift({id:uid(),at:'s-abs',quote:t.slice(0,60)+(t.length>60?'…':''),text:b.dataset.act==='selHl'?'（高亮）':'（新笔记）',time:'刚刚'});S.rd.side=true;S.rd.stab='notes';renderMain();toast(b.dataset.act==='selHl'?'已高亮':'已记到高亮笔记')}});

/* ---------- 研究档案：想法与变体 / 研究库 / 代码 / 队列 —— 全部双向链接 ---------- */
P.branch='<circle cx="6" cy="6" r="2"/><circle cx="6" cy="18" r="2"/><circle cx="18" cy="8" r="2"/><path d="M6 8v8M18 10c0 4-6 3-11 6"/>';
P.bulb='<path d="M9 18h6M10 22h4M12 2a7 7 0 0 0-4 12.7V17h8v-2.3A7 7 0 0 0 12 2z"/>';
P.code='<path d="m16 18 6-6-6-6M8 6l-6 6 6 6"/>';
P.books='<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20V3H6.5A2.5 2.5 0 0 0 4 5.5z"/><path d="M8 7h8M8 11h6"/>';
P.manual='<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/>';
P.backlink='<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>';
P.searchS='<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>';
P.caret='<path d="m9 18 6-6-6-6"/>';
P.pause='<rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/>';
P.up2='<path d="m18 15-6-6-6 6"/>';
const IDEAS=[
 {id:'edge-pool',t:'按边特征给消息加门控',st:'run',tags:['聚合','长尾'],date:'12 月 6 日',
  origin:'尾部谓词在消息聚合时被高频关系淹没。给每条边算一个门控、按边缩放消息，让罕见关系保住信号。',
  src:['paper:edge-aware','find:F-01','doc:D-03'],
  steps:[['12/06','var:edge-pool/v1','v1 开跑：逐通道门控'],['12/08','var:edge-pool/v1-scalar','消融：标量门控'],['12/09','find:F-01','v1 结束，记下现象 F-01'],['12/10','','组会：加残差、降学习率'],['12/13','var:edge-pool/v2','v2 开跑'],['12/17','find:F-04','第 35 轮显存不足，降 batch 继续']],
  concl:'暂定有效：门控加残差后尾部提升明显，常见谓词基本不掉。等 v2 跑满再定。',next:['var:edge-pool/v3','var:edge-pool/v2-seed2']},
 {id:'ocrl-repro',t:'OCRL 基线复现',st:'run',tags:['基线'],date:'12 月 17 日',origin:'在我们的数据划分上复现 OCRL，作为所有对比的同轮基线。',src:['doc:D-04','man:M-01'],
  steps:[['12/17','var:ocrl-repro/base','开跑，GPU 1']],concl:'',next:[]},
 {id:'rel-prior',t:'关系先验',st:'idea',tags:['先验','长尾'],date:'12 月 10 日',origin:'用训练集统计的「物体对 → 关系」先验，修正罕见关系的打分。',src:['find:F-05','doc:D-04'],
  steps:[['12/10','find:F-05','由 F-05 引出'],['12/16','var:rel-prior/count','计数先验写成草稿，进队列']],concl:'',next:['var:rel-prior/count']},
 {id:'aux-seg',t:'辅助分割损失',st:'done',tags:['物体特征'],date:'11 月 28 日',origin:'加点级语义分割的辅助损失，看物体特征变好后关系能否提升。',src:[],
  steps:[['11/28','var:aux-seg/w01','两组权重同时开跑'],['12/02','find:F-05','都结束，结论记为 F-05']],concl:'无效：关系召回没有变化，瓶颈不在物体特征。',next:[]}
];
const VARS=[
 {id:'edge-pool/v1',idea:'edge-pool',p:null,n:'v1',t:'逐通道门控',st:'done',diff:'在 message() 里加逐通道门控，lr 1e-3',metric:'尾部 12.80',res:'尾部 mR@50 +3.1，但常见谓词 R@50 掉 0.9。',files:[['models/gnn.py','c81d0e2']],cfg:'gate: channel · lr 1e-3 · bs 16',runs:'50/50 轮 · 12/06–12/09',refs:['find:F-01']},
 {id:'edge-pool/v1-scalar',idea:'edge-pool',p:'edge-pool/v1',n:'v1-scalar',t:'标量门控（消融）',st:'done',diff:'门控改成每条边一个标量',metric:'尾部 10.90',res:'尾部只 +1.2，逐通道是关键。',files:[['models/gnn.py','d02b7aa']],cfg:'gate: scalar',runs:'50/50 轮 · 12/08–12/11',refs:['find:F-03']},
 {id:'edge-pool/v2',idea:'edge-pool',p:'edge-pool/v1',n:'v2',t:'门控 + 残差',st:'run',diff:'加未门控的残差（α = 0.5），lr 降到 5e-4',metric:'尾部 14.14',res:'第 34 轮：尾部 +4.43，常见只掉 0.3。',files:[['models/gnn.py','a3f91c2'],['configs/edge_pool_v2.yaml','a3f91c2']],cfg:'gate: channel · res_scale 0.5 · lr 5e-4 · bs 16 → 12',runs:'34/50 轮 · GPU 0',refs:['find:F-01','find:F-02','find:F-04']},
 {id:'edge-pool/v2-seed2',idea:'edge-pool',p:'edge-pool/v2',n:'v2-seed2',t:'换随机种子',st:'queue',diff:'与 v2 相同，seed = 2',metric:'',res:'',files:[['configs/edge_pool_v2.yaml','a3f91c2']],cfg:'seed: 2',runs:'队列第 2 位',refs:[]},
 {id:'edge-pool/v3',idea:'edge-pool',p:'edge-pool/v2',n:'v3',t:'更小学习率',st:'queue',diff:'lr 5e-4 → 3e-4，其余同 v2',metric:'',res:'',files:[['configs/edge_pool_v3.yaml','e7c1209']],cfg:'lr 3e-4 · bs 12',runs:'队列第 1 位',refs:['man:M-01']},
 {id:'ocrl-repro/base',idea:'ocrl-repro',p:null,n:'base',t:'官方实现 + 我们的划分',st:'run',diff:'只改数据加载',metric:'mR@50 18.2',res:'第 12 轮与论文同轮相差 0.4。',files:[['data/split_3dssg.py','5b9e3f0']],cfg:'官方默认',runs:'12/30 轮 · GPU 1',refs:['doc:D-04']},
 {id:'rel-prior/count',idea:'rel-prior',p:null,n:'count',t:'计数先验',st:'queue',diff:'按训练集共现次数给关系打分加偏置',metric:'',res:'',files:[['models/prior.py','草稿']],cfg:'2 卡',runs:'队列第 3 位',refs:['doc:D-04']},
 {id:'rel-prior/learned',idea:'rel-prior',p:'rel-prior/count',n:'learned',t:'可学习先验',st:'idea',diff:'把先验做成可学习的嵌入',metric:'',res:'',files:[],cfg:'',runs:'未实现',refs:[]},
 {id:'aux-seg/w01',idea:'aux-seg',p:null,n:'w0.1',t:'辅助损失权重 0.1',st:'done',diff:'加点级分割头，权重 0.1',metric:'mR@50 +0.1',res:'在噪声内。',files:[['models/heads.py','91aa0c4']],cfg:'aux_w 0.1',runs:'11/28–12/02',refs:['find:F-05']},
 {id:'aux-seg/w03',idea:'aux-seg',p:'aux-seg/w01',n:'w0.3',t:'辅助损失权重 0.3',st:'done',diff:'权重提到 0.3',metric:'mR@50 −0.2',res:'物体分类 +0.6，关系无变化。',files:[['models/heads.py','91aa0c4']],cfg:'aux_w 0.3',runs:'11/28–12/02',refs:['find:F-05']}
];
const FINDS=[
 {id:'F-01',k:'现象',st:'已验证',t:'罕见关系的消息在聚合时被高频关系淹没',body:'v1 打开门控后，尾部谓词召回在前 10 轮就明显高于基线；论文 §4.3 报告了同样的现象。',refs:['var:edge-pool/v1','var:edge-pool/v2','paper:edge-aware'],lead:'启发了 edge-pool 和 rel-prior'},
 {id:'F-02',k:'结果',st:'已验证',t:'残差把常见谓词掉点从 0.9 降到 0.3',body:'v2 相对 v1 只加了残差：常见 R@50 的下降明显变小，尾部提升没有减少。',refs:['var:edge-pool/v2','var:edge-pool/v1','board']},
 {id:'F-03',k:'问题',st:'待解决',t:'标量门控几乎无效，为什么？',body:'同一位置把逐通道门控换成标量，尾部只提升 1.2。猜测不同通道承载不同的关系语义，需要分别加权。待导出门控分布验证。',refs:['var:edge-pool/v1-scalar']},
 {id:'F-04',k:'问题',st:'已解决',t:'40 GB 卡上 batch 16 验证阶段显存不足',body:'edge-pool-v2 第 35 轮溢出。降到 12，从第 34 轮检查点继续。规范已写进实验手册 M-01。',refs:['var:edge-pool/v2','man:M-01']},
 {id:'F-05',k:'结论',st:'已验证',t:'关系错误的瓶颈不在物体特征',body:'辅助分割让物体分类 +0.6，关系召回没有变化。后续把精力放在关系建模和先验上。',refs:['var:aux-seg/w03','idea:rel-prior']}
];
const DOCS=[
 {id:'D-01',sec:'domain',t:'3DSSG 发展脉络',bot:1,refs:['doc:D-02'],body:`<p class="xnote">内容为示意，以你上传的领域文档为准。</p><ol class="xtl">
   <li><b>2020</b><span>Wald 等（CVPR 2020）发布 3DSSG 数据集，定义点云上的 3D 语义场景图预测任务，基线为 PointNet + 图卷积。</span></li>
   <li><b>2021</b><span>SceneGraphFusion（CVPR 2021）做增量式在线构图，消息传递中引入特征注意力。</span></li>
   <li><b>2023</b><span>VL-SAT（CVPR 2023）训练时借助视觉与语言语义辅助，推理只用点云，长尾谓词受益明显。</span></li>
   <li><b>现在</b><span>长尾谓词仍是主要难点：数据侧（重采样、重加权）与模型侧（改聚合、加先验）两条路线并行。</span></li></ol>`},
 {id:'D-02',sec:'domain',t:'核心创新与里程碑做法',bot:1,refs:['doc:D-01','doc:D-03'],body:`<p class="xnote">内容为示意。</p><ul><li><b>物体与边分开编码</b>：物体用点特征，边用两物体的相对几何。</li><li><b>图上的消息传递</b>：物体与关系交替更新，是这个方向的主干。</li><li><b>训练期多模态辅助</b>：只在训练时引入图像或文本，推理成本不变。</li><li><b>长尾专门评测</b>：mR@K 成为必报指标。</li></ul>`},
 {id:'D-03',sec:'domain',t:'方法范式',bot:1,refs:['doc:D-02'],body:`<table class="ptab"><thead><tr><th scope="col">范式</th><th scope="col">做法</th><th scope="col">长尾上的问题</th></tr></thead><tbody>
   <tr><th scope="row">消息传递 GNN</th><td>物体、边节点交替聚合</td><td>聚合时高频关系占主导</td></tr>
   <tr><th scope="row">Transformer</th><td>全局注意力代替邻居聚合</td><td>需要更多数据</td></tr>
   <tr><th scope="row">多模态辅助训练</th><td>训练期引入图像或文本</td><td>依赖额外模态</td></tr>
   <tr><th scope="row">长尾处理</th><td>重采样 / 重加权 / 改聚合 / 先验</td><td>常见类易掉点</td></tr></tbody></table>`},
 {id:'D-04',sec:'domain',t:'数据集先验：3DSSG',bot:1,refs:[],body:`<ul><li>160 个物体类，26 个谓词（不含 none）。</li><li>谓词分布长尾：少数空间关系占大部分样本。本项目把训练样本少于 100 的谓词记为「尾部」。</li><li>指标：R@K 把全部三元组放在一起算；mR@K 先按谓词分别算召回再平均，对尾部更敏感。</li><li>划分：沿用官方划分，<code>data/split_3dssg.py</code> 固定随机种子。</li></ul>`},
 {id:'M-01',sec:'manual',t:'训练与显存规范',refs:['find:F-04'],body:`<ul><li>A100 40 GB 上 edge-pool 系列 batch 不超过 12（见 F-04）。</li><li>默认开混合精度；每 2 轮存检查点，保留最近 3 个。</li><li>对比一律取同轮数值，不拿没跑完的和跑完的比。</li></ul>`},
 {id:'M-02',sec:'manual',t:'提交实验到队列',refs:['man:M-03'],body:`<p>每个运行必须挂在一个变体下，命名为 <code>想法/变体</code>。</p><pre class="code"><span class="c"># 提议的接口：mantle-sdk 现在只记录运行，还没有队列</span>
mantle.queue.submit("edge-pool/v3",
    cmd="python train.py --cfg configs/edge_pool_v3.yaml",
    gpus=1, min_mem_gb=20)</pre>`},
 {id:'M-03',sec:'manual',t:'记录规范：什么值得写进发现档案',refs:[],body:`<ul><li><b>现象</b>：和预期不一致、能复现的曲线或数值。</li><li><b>结果</b>：一个变体相对上一版的确定结论。</li><li><b>问题</b>：还没解释的现象或失败，标「待解决」。</li><li>每条发现至少链接一个变体，结论要链接证据。</li></ul>`}
];
const FILES={
 'models/gnn.py':{commit:'a3f91c2',branch:'exp/edge-pool-v2',lines:[[' ','class EdgeAwareMP(nn.Module):'],[' ','    def __init__(self, dim, res_scale=0.5):'],[' ','        self.phi = MLP(2 * dim, dim)'],['+','        self.gate = nn.Linear(dim, dim)       # 逐通道门控'],['+','        self.res_scale = res_scale'],[' ',''],[' ','    def message(self, h_j, e_ij):'],[' ','        m = self.phi(torch.cat([h_j, e_ij], dim=-1))'],['+','        g = torch.sigmoid(self.gate(e_ij))'],['-','        return m'],['+','        return g * m + self.res_scale * m   # v2：保留残差']],start:18},
 'configs/edge_pool_v2.yaml':{commit:'a3f91c2',branch:'exp/edge-pool-v2',lines:[[' ','model: edge_aware_mp'],[' ','gate: channel'],['+','res_scale: 0.5'],['-','lr: 1.0e-3'],['+','lr: 5.0e-4'],['-','batch_size: 16'],['+','batch_size: 12   # F-04'],[' ','epochs: 50']],start:1},
 'configs/edge_pool_v3.yaml':{commit:'e7c1209',branch:'exp/edge-pool-v3',lines:[[' ','base: edge_pool_v2.yaml'],['+','lr: 3.0e-4']],start:1},
 'data/split_3dssg.py':{commit:'5b9e3f0',branch:'exp/ocrl-repro',lines:[[' ','SPLIT_SEED = 2020'],[' ','def load_split(root):'],[' ','    return official_split(root, seed=SPLIT_SEED)']],start:1},
 'models/heads.py':{commit:'91aa0c4',branch:'exp/aux-seg',lines:[['+','class SegHead(nn.Module):'],['+','    """点级语义分割辅助头"""']],start:40},
 'models/prior.py':{commit:'草稿',branch:'exp/rel-prior',lines:[['+','def count_prior(train_triples):'],['+','    ...']],start:1}
};
const QUEUE=[{v:'edge-pool/v2',st:'run',where:'GPU 0',prog:68,txt:'34/50 轮',eta:'约 2 小时后完成'},{v:'ocrl-repro/base',st:'run',where:'GPU 1',prog:40,txt:'12/30 轮',eta:'约 9 小时后完成'},
 {v:'edge-pool/v3',st:'q',pos:1,where:'等 1 张空卡',eta:'预计 18:40 开始'},{v:'edge-pool/v2-seed2',st:'q',pos:2,where:'等 1 张空卡',eta:'预计明早开始'},{v:'rel-prior/count',st:'q',pos:3,where:'等 2 张空卡',eta:'时间未定'}];
const DONE=['edge-pool/v1-scalar','edge-pool/v1','aux-seg/w03'];
const CHATS=[{key:'chat:g',label:'3DSSG 群聊 · 13:15',refs:['var:edge-pool/v2','board']}];
const V=id=>VARS.find(v=>v.id===id), I=id=>IDEAS.find(i=>i.id===id), F=id=>FINDS.find(f=>f.id===id), D=id=>DOCS.find(d=>d.id===id);
const STL={run:'运行中',queue:'排队',idea:'想法',done:'已完成'};
function ent(k){const [t,...r]=k.split(':'),id=r.join(':');
  if(t==='idea'){const x=I(id);return {l:x.id,sub:x.t,ic:'flask',c:'idea'}}
  if(t==='var'){const x=V(id);return {l:x.idea+' / '+x.n,sub:x.t,ic:'branch',c:'var'}}
  if(t==='find'){const x=F(id);return {l:x.id,sub:x.t,ic:'bulb',c:'find'}}
  if(t==='doc'||t==='man'){const x=D(id);return {l:x.id,sub:x.t,ic:t==='doc'?'books':'manual',c:t}}
  if(t==='file')return {l:id,sub:'',ic:'code',c:'file'};
  if(t==='paper')return {l:'论文',sub:'Edge-Aware Message Passing',ic:'book',c:'paper'};
  if(t==='board')return {l:'实验看板',sub:'',ic:'chart',c:'board'};
  if(t==='q'){const q=QUEUE.find(x=>x.v===id);return {l:q.st==='run'?'队列 · 运行中':'队列 #'+q.pos,sub:id,ic:'list',c:'q'}}
  if(t==='chat')return {l:'3DSSG 群聊',sub:'',ic:'chat',c:'chat'};
  return {l:k,sub:'',ic:'link',c:'x'}}
const lk=(k,full)=>{const e=ent(k);return `<button class="lk lk-${e.c}" data-act="go" data-k="${k}" title="${esc(e.sub||e.l)}">${ic(e.ic,13)}<span>${esc(e.l)}</span>${full&&e.sub?`<span class="lsub">${esc(e.sub)}</span>`:''}</button>`};
function allEntities(){const out=[];
  IDEAS.forEach(x=>out.push({k:'idea:'+x.id,refs:x.src}));
  VARS.forEach(x=>out.push({k:'var:'+x.id,refs:[...x.refs,...x.files.map(f=>'file:'+f[0])]}));
  FINDS.forEach(x=>out.push({k:'find:'+x.id,refs:x.refs}));
  DOCS.forEach(x=>out.push({k:(x.sec==='manual'?'man:':'doc:')+x.id,refs:x.refs}));
  QUEUE.forEach(q=>out.push({k:'q:'+q.v,refs:['var:'+q.v]}));
  CHATS.forEach(c=>out.push({k:c.key,refs:c.refs}));
  return out}
function backlinks(k){const kk=[k];if(k.startsWith('idea:')){VARS.filter(v=>'idea:'+v.idea===k);}
  return allEntities().filter(e=>e.k!==k&&e.refs.some(r=>kk.includes(r))).map(e=>e.k)}
function blBlock(k,title='反向链接'){const b=backlinks(k);
  const grp={};b.forEach(x=>{const t=x.split(':')[0];(grp[t]=grp[t]||[]).push(x)});
  const names={idea:'想法',var:'变体',find:'发现档案',doc:'领域文档',man:'实验手册',q:'实验队列',chat:'对话',claim:'论文核验',base:'基线',board:'看板'};
  return `<section class="xbl"><h4>${ic('backlink',14)}${title} <span class="muted num">${b.length}</span></h4>${b.length?Object.entries(grp).map(([t,l])=>`<div class="xblrow"><span class="small muted">${names[t]||t}</span><div class="lks">${l.map(x=>lk(x,1)).join('')}</div></div>`).join(''):'<p class="small muted" style="margin:0">还没有别的地方引用它。</p>'}</section>`}
const hlq=(s,q)=>{s=esc(s);if(!q)return s;const i=s.toLowerCase().indexOf(q.toLowerCase());return i<0?s:s.slice(0,i)+'<mark class="xq">'+s.slice(i,i+q.length)+'</mark>'+s.slice(i+q.length)};
S.xsel={idea:'edge-pool',v:'edge-pool/v2'}; S.xq={exp:'',kb:''}; S.xf='all'; S.xopen={'edge-pool':1,'rel-prior':1,'ocrl-repro':1,'aux-seg':0}; S.kbSel='D-01'; S.codeSel='models/gnn.py'; S.browse={exp:0,kb:0};
S.refreshes=S.refreshes||0; S.autoRef=S.autoRef??true;
const depth=v=>{let d=0,x=v;while(x.p){d++;x=V(x.p)}return d};
function expTree(){const q=S.xq.exp.trim().toLowerCase();
  const mv=v=>!q||[v.id,v.n,v.t,v.diff,v.res].join(' ').toLowerCase().includes(q);
  const mi=i=>!q||[i.id,i.t,i.origin,i.tags.join(' ')].join(' ').toLowerCase().includes(q);
  const okSt=v=>S.xf==='all'||v.st===S.xf;
  let html='';
  IDEAS.forEach(i=>{const vs=VARS.filter(v=>v.idea===i.id);const hitV=vs.filter(v=>okSt(v)&&(mv(v)||mi(i)));
    if(!hitV.length&&!(mi(i)&&S.xf==='all'))return;
    const open=q||S.xf!=='all'||S.xopen[i.id];
    html+=`<div class="xi${S.xsel.idea===i.id?' on':''}"><button class="xcaret" data-act="xToggle" data-id="${i.id}" aria-expanded="${!!open}" aria-label="展开或收起 ${i.id}">${ic('caret',13)}</button>
      <button class="xih" data-act="go" data-k="idea:${i.id}"><span class="sd ${i.st}"></span><span class="xit"><b>${hlq(i.t,q)}</b><span class="small muted">${hlq(i.id,q)} · ${vs.length} 个变体</span></span></button></div>`;
    if(open)html+=`<div class="xvs">${hitV.map(v=>`<button class="xv${S.xsel.v===v.id?' on':''}" style="padding-left:${10+depth(v)*14}px" data-act="go" data-k="var:${v.id}"><span class="sd ${v.st}"></span><span class="xvn">${hlq(v.n,q)}</span><span class="xvt">${hlq(v.t,q)}</span>${v.metric?`<span class="xvm num">${esc(v.metric)}</span>`:''}</button>`).join('')}</div>`;});
  return html||`<p class="small muted" style="padding:12px">没有匹配「${esc(S.xq.exp)}」的想法或变体。</p>`}
function varDetail(v){
  return `<div class="xvd" id="xvd"><div class="xvdh"><span class="sd ${v.st}"></span><b>${v.idea} / ${v.n}</b><span>${esc(v.t)}</span><span class="pill2 ${v.st}">${STL[v.st]}</span>
      ${QUEUE.some(q=>q.v===v.id)?lk('q:'+v.id):''}${v.st==='run'||v.st==='done'?lk('board'):''}</div>
    <dl class="xdl"><dt>上一版</dt><dd>${v.p?lk('var:'+v.p,1):'<span class="muted">这是第一个变体</span>'}</dd>
      <dt>改动</dt><dd>${esc(v.diff)}</dd><dt>配置</dt><dd><code>${esc(v.cfg||'—')}</code></dd><dt>运行</dt><dd>${esc(v.runs)}</dd>
      <dt>代码</dt><dd>${v.files.length?v.files.map(([f,c])=>`<button class="lk lk-file" data-act="go" data-k="file:${f}">${ic('code',13)}<span>${f}</span><span class="lsub">@${c}</span></button>`).join(''):'<span class="muted">还没有代码</span>'}</dd>
      <dt>结果</dt><dd>${v.res?esc(v.res):'<span class="muted">还没有结果</span>'}</dd>
      <dt>发现</dt><dd>${v.refs.filter(r=>r.startsWith('find:')).map(r=>lk(r,1)).join('')||'<span class="muted">—</span>'}</dd></dl>
    ${blBlock('var:'+v.id,'引用这个变体的地方')}</div>`}
function ideaDoc(){const i=I(S.xsel.idea),vs=VARS.filter(v=>v.idea===i.id),v=S.xsel.v&&V(S.xsel.v)&&V(S.xsel.v).idea===i.id?V(S.xsel.v):vs[0];
  const kids=p=>vs.filter(x=>x.p===p);
  const row=(x,d)=>`<button class="xlr${v&&v.id===x.id?' on':''}" data-act="go" data-k="var:${x.id}" style="--d:${d}"><span class="xlrn"><span class="sd ${x.st}"></span><b>${x.n}</b> ${esc(x.t)}</span><span class="xlrd">${esc(x.diff)}</span><span class="pill2 ${x.st}">${STL[x.st]}</span><span class="num xlrm">${esc(x.metric||'—')}</span></button>`+kids(x.id).map(k=>row(k,d+1)).join('');
  return `<div class="xdoc">
    <div class="xcrumb small muted">实验记录 / ${i.id}</div>
    <div class="xhead"><h2>${esc(i.t)}</h2><span class="pill2 ${i.st}">${STL[i.st]}</span>${i.tags.map(t=>`<span class="tag2">${t}</span>`).join('')}
      <span class="xhact"><button class="btn sm2" data-act="toast" data-msg="原型：从当前选中的变体派生一个新变体">${ic('branch',14)}派生变体</button><button class="btn sm2" data-act="askPick" data-q="${esc(i.id+'：'+i.t)}">${ic('ask',14)}问…</button></span></div>
    <section class="xorigin"><div class="small muted">最初想法 · ${i.date}</div><p>${esc(i.origin)}</p><div class="lks"><span class="small muted">来源</span>${i.src.map(k=>lk(k,1)).join('')||'<span class="small muted">自己的猜想</span>'}</div></section>
    <section><h3>变体谱系 <span class="muted num small">${vs.length}</span></h3><div class="xline">${kids(null).map(x=>row(x,0)).join('')}</div></section>
    ${v?varDetail(v):''}
    <section><h3>过程</h3><ol class="steps">${i.steps.map(([d,k,t])=>`<li><span class="num">${d}</span><span style="flex:1">${esc(t)}</span>${k?lk(k):''}</li>`).join('')}</ol></section>
    <section><h3>结论与下一步</h3>${i.concl?`<p>${esc(i.concl)}</p>`:'<p class="muted">还没有结论。</p>'}${i.next.length?`<div class="lks" style="margin-top:6px"><span class="small muted">下一步</span>${i.next.map(k=>lk(k,1)).join('')}</div>`:''}</section>
    ${blBlock('idea:'+i.id,'引用这个想法的地方')}</div>`}
function kbList(){const q=S.xq.kb.trim().toLowerCase();const m=x=>!q||[x.id,x.t,(x.body||'').replace(/<[^>]+>/g,''),x.k||''].join(' ').toLowerCase().includes(q);
  const sec=(title,icon,items,sub)=>items.length?`<div class="kbh">${ic(icon,13)}${title}<span class="num">${items.length}</span></div>${sub||''}`+items.map(x=>`<button class="kbi${S.kbSel===x.id?' on':''}" data-act="go" data-k="${x.k?'find':x.sec==='manual'?'man':'doc'}:${x.id}"><span class="kbid">${hlq(x.id,q)}</span><span class="kbt">${hlq(x.t,q)}</span>${x.k?`<span class="pill2 f-${x.st==='待解决'?'open':'ok'}">${x.k} · ${x.st}</span>`:x.bot?'<span class="pill2 bot">bot 入门</span>':''}</button>`).join(''):'';
  const h=sec('领域文档','books',DOCS.filter(d=>d.sec==='domain'&&m(d)),'<p class="small muted kbsub">研究伙伴、实验员接手这个项目时先读这些。</p>')+sec('发现档案','bulb',FINDS.filter(m))+sec('实验手册','manual',DOCS.filter(d=>d.sec==='manual'&&m(d)));
  return h||`<p class="small muted" style="padding:12px">没有匹配「${esc(S.xq.kb)}」的内容。</p>`}
function kbDoc(){const f=F(S.kbSel),d=D(S.kbSel);
  if(f)return `<div class="xdoc"><div class="xcrumb small muted">研究库 / 发现档案 / ${f.id}</div><div class="xhead"><h2>${esc(f.t)}</h2><span class="pill2 f-${f.st==='待解决'?'open':'ok'}">${f.k} · ${f.st}</span></div>
    <p style="font-size:15px;line-height:1.75">${esc(f.body)}</p>${f.lead?`<p class="small muted">${esc(f.lead)}</p>`:''}
    <section><h3>证据与来源</h3><div class="lks">${f.refs.map(k=>lk(k,1)).join('')}</div></section>
    ${f.st==='待解决'?`<div class="xcta"><span>这个问题还没解决，可以从它派生一个新想法。</span><button class="btn sm2" data-act="toast" data-msg="原型：以 ${f.id} 为来源新建想法">${ic('plus',14)}从这里新建想法</button></div>`:''}
    ${blBlock('find:'+f.id)}</div>`;
  const key=(d.sec==='manual'?'man:':'doc:')+d.id;
  return `<div class="xdoc"><div class="xcrumb small muted">研究库 / ${d.sec==='manual'?'实验手册':'领域文档'} / ${d.id}</div><div class="xhead"><h2>${esc(d.t)}</h2>${d.bot?'<span class="pill2 bot">bot 入门包</span>':''}
      <span class="xhact"><button class="btn sm2" data-act="toast" data-msg="原型：在这里编辑文档">${ic('pen',14)}编辑</button></span></div>
    ${d.bot?`<p class="small muted" style="margin:0 0 10px">研究伙伴、实验员开始这个项目时会先读这份文档。</p>`:''}
    <div class="xbody">${d.body}</div>
    ${d.refs.length?`<section><h3>引用了</h3><div class="lks">${d.refs.map(k=>lk(k,1)).join('')}</div></section>`:''}
    ${blBlock(key)}</div>`}
function codeView(){const f=FILES[S.codeSel];const users=VARS.filter(v=>v.files.some(x=>x[0]===S.codeSel));
  return `<div class="xcode"><div class="xcodeh"><div class="xfiles">${Object.keys(FILES).map(p=>`<button aria-pressed="${p===S.codeSel}" data-act="go" data-k="file:${p}">${ic('code',13)}${p.split('/').pop()}</button>`).join('')}</div>
      <div class="xpath"><b>${S.codeSel}</b><span class="small muted">分支 ${f.branch} · 提交 <code>${f.commit}</code></span><button class="btn sm2" style="margin-left:auto" data-act="toast" data-msg="原型：在 Git 面板或代码托管里打开这个提交">在 Git 中查看</button></div></div>
    <div class="xsrc" role="region" aria-label="代码 ${S.codeSel}"><table><tbody>${f.lines.map(([m,l],i)=>`<tr class="d${m==='+'?'a':m==='-'?'d':''}"><td class="ln num">${f.start+i}</td><td class="mk">${m.trim()}</td><td><pre>${esc(l)||' '}</pre></td></tr>`).join('')}</tbody></table></div>
    <div style="padding:12px 16px"><div class="lks"><span class="small muted">被这些变体引用</span>${users.map(v=>lk('var:'+v.id,1)).join('')||'<span class="small muted">无</span>'}</div></div></div>`}
function tailBars(){const d=[['挂在',18.4,12.1],['支撑',22.0,17.3],['覆盖',9.2,5.0],['靠着',15.1,11.2],['属于',12.3,9.4],['嵌入',7.4,4.1]];
  return `<div class="chart"><div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px;margin-bottom:8px"><b>尾部谓词召回 R@50</b><span class="legend"><span><i></i>edge-pool-v2</span><span><i style="background:var(--teal)"></i>基线 OCRL</span></span></div>
    ${d.map(([n,a,b])=>`<div class="hbar" title="${n}：v2 ${a}，基线 ${b}"><span>${n}</span><span style="display:flex;flex-direction:column;gap:2px"><span class="b" style="width:${a/25*100}%;background:var(--accent)"></span><span class="b" style="width:${b/25*100}%;background:var(--teal)"></span></span><span class="num small" style="text-align:right">${a} / ${b}</span></div>`).join('')}
    <div class="small muted" style="margin-top:6px">数据源 runs: edge-pool-v2, ocrl-base · 指标 val/R@50/{谓词}</div></div>`}
const browseShell=(kind,list,doc,ph)=>`<div class="xcq"><div class="xwrap">
  <nav class="xnav${S.browse[kind]?' open':''}" aria-label="浏览">
    <button class="xbrowse" data-act="xBrowse" data-kind="${kind}" aria-expanded="${!!S.browse[kind]}">${ic('list',15)}浏览${ic(S.browse[kind]?'chevU':'chevD',14)}</button>
    <label class="xsearch">${ic('searchS',14)}<span class="sr-only">搜索</span><input data-search="${kind}" value="${esc(S.xq[kind])}" placeholder="${ph}" autocomplete="off"></label>
    ${kind==='exp'?`<div class="xfilter">${[['all','全部'],['run','运行中'],['queue','排队'],['idea','想法'],['done','已完成']].map(([k,l])=>`<button aria-pressed="${S.xf===k}" data-act="xFilter" data-f="${k}">${l}</button>`).join('')}</div>`:''}
    <div class="xlist" data-list="${kind}">${list}</div></nav>
  <article class="xmain">${doc}</article></div></div>`;
const PANEL_EXTRA={
  exprec:()=>browseShell('exp',expTree(),ideaDoc(),'搜想法、变体、改动、结果'),
  kb:()=>browseShell('kb',kbList(),kbDoc(),'搜领域文档、发现、手册'),
  code:()=>codeView(),
  queue:()=>{const run=QUEUE.filter(q=>q.st==='run'),wait=QUEUE.filter(q=>q.st==='q');
    const row=q=>{const v=V(q.v);return `<div class="qrow" role="listitem"><button class="qmain" data-act="go" data-k="var:${q.v}">
        ${q.st==='run'?`<span class="qring" style="--p:${q.prog}" aria-hidden="true"></span>`:`<span class="qpos num">${q.pos}</span>`}
        <span class="qt"><b>${v.idea} / ${v.n}</b><span class="small muted">${esc(v.t)}</span></span>
        <span class="qw"><span>${q.st==='run'?q.where+' · '+q.txt:q.where}</span><span class="small muted">${q.eta}</span></span></button>
      <span class="qact">${q.st==='run'?`<button class="iconbtn sm" data-act="toast" data-msg="原型：暂停 ${q.v}" aria-label="暂停">${ic('pause',14)}</button>`:`<button class="iconbtn sm" data-act="toast" data-msg="原型：${q.v} 上移一位" aria-label="上移">${ic('up2',14)}</button>`}<button class="iconbtn sm" data-act="toast" data-msg="原型：从队列移除 ${q.v}" aria-label="移除">${ic('x',14)}</button></span></div>`};
    return `<div class="qwrap"><div class="qhead"><b>实验队列</b><span class="small muted">点任意一行打开它的变体档案</span></div>
      <div class="qgrp">运行中 <span class="num">${run.length}</span></div><div role="list">${run.map(row).join('')}</div>
      <div class="qgrp">排队 <span class="num">${wait.length}</span></div><div role="list">${wait.map(row).join('')}</div>
      <div class="qgrp">最近完成</div><div class="lks" style="padding:0 14px">${DONE.map(k=>lk('var:'+k,1)).join('')}</div>
      <p class="small muted" style="padding:10px 14px 16px;margin:0">怎么提交、怎么命名见 ${lk('man:M-02',1)}</p></div>`},
  exp:()=>{const t=new Date(2026,11,17,13,20,4+S.refreshes*37),hh=n=>String(n).padStart(2,'0');
    return `<div class="pad">
      <div class="btool"><label class="small muted" for="boardSel">看板</label><select id="boardSel" class="chip laysel"><option>edge-pool 对比</option><option>尾部谓词专看</option><option>资源与速度</option></select>
        <span class="small muted">研究伙伴设计 · 定义 v3</span><span class="small muted num" style="margin-left:auto">更新于 ${hh(t.getHours())}:${hh(t.getMinutes())}:${hh(t.getSeconds())}</span>
        <button class="btn" style="height:30px" data-act="boardRefresh">${ic('refresh',14)}刷新</button>
        <button class="btn" style="height:30px" data-act="toast" data-msg="原型：告诉研究伙伴要加什么图，它只改一次看板定义">让助手改看板</button></div>
      <p class="small muted" style="margin:6px 0 12px">刷新只按定义重新拉运行数据，不调用模型，图和指标每次格式一致。${S.autoRef?'每 5 分钟自动刷新。':''} <button class="link" data-act="autoRef">${S.autoRef?'关闭自动刷新':'开启自动刷新'}</button></p>
      <div class="lks" style="margin-bottom:10px"><span class="small muted">这张看板展示</span>${lk('var:edge-pool/v2',1)}${lk('var:edge-pool/v1',1)}${lk('var:ocrl-repro/base',1)}</div>
      <div class="tiles"><div class="tile"><div class="small muted">mR@50 · v2</div><span class="v num">26.47</span><span class="delta">+2.48</span></div>
        <div class="tile"><div class="small muted">尾部 mR@50</div><span class="v num">14.14</span><span class="delta">+4.43</span></div>
        <div class="tile"><div class="small muted">mR@20</div><span class="v num">20.44</span><span class="delta">+1.77</span></div>
        <div class="tile"><div class="small muted">常见 R@50</div><span class="v num">61.2</span><span class="delta" style="color:var(--warn)">−0.3</span></div></div>
      <div class="chart"><div style="display:flex;justify-content:space-between;margin-bottom:6px;flex-wrap:wrap;gap:6px"><b>验证集 mR@50</b><span class="legend"><span><i></i>edge-pool-v2</span><span><i class="base"></i>基线 OCRL</span></span></div>${chartSvg()}
        <div class="small muted">数据源 runs: edge-pool-v2, ocrl-base · 指标 val/mR@50 · 横轴训练轮数</div></div>
      ${tailBars()}</div>`}
};
function goKey(k){const [t,...r]=k.split(':'),id=r.join(':');if(S.ws!=='research'&&t!=='paper')S.ws='research';
  if(t==='idea'){S.xsel={idea:id,v:null};S.xopen[id]=1;S.browse.exp=0;openPanel('exprec')}
  else if(t==='var'){const v=V(id);S.xsel={idea:v.idea,v:id};S.xopen[v.idea]=1;S.browse.exp=0;openPanel('exprec');render();setTimeout(()=>rdJump('xvd'),20);return}
  else if(t==='find'||t==='doc'||t==='man'){S.kbSel=id;S.browse.kb=0;openPanel('kb')}
  else if(t==='file'){S.codeSel=id;openPanel('code')}
  else if(t==='paper'){if(S.ws!=='learning')S.ws='research';openPanel('paper')}
  else if(t==='board'){openPanel('exp')}
  else if(t==='q'){openPanel('queue')}
  else if(t==='chat'){S.asst=true;S.atab='chat';S.conv.research='g'}
  render()}
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;
  switch(b.dataset.act){
    case 'go':e.preventDefault();goKey(b.dataset.k);break;
    case 'xToggle':S.xopen[b.dataset.id]=!S.xopen[b.dataset.id];document.querySelectorAll('[data-list=exp]').forEach(el=>el.innerHTML=expTree());break;
    case 'xFilter':S.xf=b.dataset.f;renderMain();break;
    case 'xBrowse':S.browse[b.dataset.kind]=!S.browse[b.dataset.kind];renderMain();break;
    case 'boardRefresh':S.refreshes++;renderMain();toast('已拉取最新运行数据（没有调用模型）');break;
    case 'autoRef':S.autoRef=!S.autoRef;renderMain();break;
  }});
document.addEventListener('input',e=>{const k=e.target.dataset&&e.target.dataset.search;if(!k)return;S.xq[k]=e.target.value;
  document.querySelectorAll(`[data-list=${k}]`).forEach(el=>el.innerHTML=k==='exp'?expTree():kbList());});

/* ---------- 基线登记 / 对比表导出 / 队列拖拽排序 ---------- */
P.flag='<path d="M4 22V4M4 4h13l-2 4 2 4H4"/>';
P.copy='<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/>';
P.grip='<circle cx="9" cy="6" r="1"/><circle cx="15" cy="6" r="1"/><circle cx="9" cy="12" r="1"/><circle cx="15" cy="12" r="1"/><circle cx="9" cy="18" r="1"/><circle cx="15" cy="18" r="1"/>';
const MET=[['mR50','mR@50','mR@50'],['tail','尾部 mR@50','tail mR@50'],['mR20','mR@20','mR@20'],['R50','常见 R@50','R@50 (frequent)']];
S.bases=[
 {id:'B-01',name:'OCRL',kind:'论文报告',split:'官方划分',ep:'最终 · 测试集',m:{mR50:24.60,tail:10.20,mR20:19.10,R50:62.0},src:'OCRL 原文表 2（示例数值）',refs:[]},
 {id:'B-02',name:'OCRL',kind:'我们复现',split:'官方划分 · seed 2020',ep:'第 34 轮 · 验证集',m:{mR50:23.99,tail:9.71,mR20:18.67,R50:61.5},src:'',refs:['var:ocrl-repro/base']},
 {id:'B-03',name:'SGFN',kind:'论文报告',split:'官方划分',ep:'最终',m:{},src:'待从原文表格登记',refs:[]},
 {id:'B-04',name:'VL-SAT',kind:'论文报告',split:'官方划分',ep:'最终',m:{},src:'待从原文表格登记',refs:[]}
];
const OURS=[
 {id:'edge-pool/v1',name:'Ours（无残差）',ep:'第 34 轮',m:{mR50:25.05,tail:12.80,mR20:19.70,R50:60.6}},
 {id:'edge-pool/v2',name:'Ours',ep:'第 34 轮',m:{mR50:26.47,tail:14.14,mR20:20.44,R50:61.2},partial:true}
];
S.boardBase='B-02'; S.baseSel=null;
S.ex={rows:['B-01','B-02','edge-pool/v1','edge-pool/v2'],met:['mR50','tail','mR20','R50'],fmt:'latex',bold:true,ul:true,dec:2};
S.qCommitted=['edge-pool/v3','edge-pool/v2-seed2','rel-prior/count']; S.qDraft=[...S.qCommitted];
const B=id=>S.bases.find(b=>b.id===id);
const _ent=ent; ent=function(k){if(k.startsWith('base:')){const b=B(k.slice(5));return {l:b.id,sub:b.name+' · '+b.kind,ic:'flag',c:'base'}}return _ent(k)};
const _all=allEntities; allEntities=function(){return _all().concat(S.bases.map(b=>({k:'base:'+b.id,refs:b.refs})),[{k:'board',refs:['base:'+S.boardBase]}])};
const _go=goKey; goKey=function(k){if(k.startsWith('base:')){S.baseSel=k.slice(5);if(S.ws!=='research')S.ws='research';openPanel('base');render();setTimeout(()=>rdJump('row-'+S.baseSel),20);return}_go(k)};
const fmtN=(v,d)=>v==null?'—':Number(v).toFixed(d);

/* 实验队列：拖动调整优先级，提交后生效 */
PANEL_EXTRA.queue=()=>{const run=QUEUE.filter(q=>q.st==='run');const etas=['预计 18:40 开始','预计今晚开始','预计明早开始','预计明天下午'];
  const changed=S.qDraft.some((v,i)=>v!==S.qCommitted[i]);
  const runRow=q=>{const v=V(q.v);return `<div class="qrow"><button class="qmain" data-act="go" data-k="var:${q.v}"><span class="qring" style="--p:${q.prog}" aria-hidden="true"></span>
      <span class="qt"><b>${v.idea} / ${v.n}</b><span class="small muted">${esc(v.t)}</span></span><span class="qw"><span>${q.where} · ${q.txt}</span><span class="small muted">${q.eta}</span></span></button>
      <span class="qact"><button class="iconbtn sm" data-act="toast" data-msg="原型：暂停 ${q.v}" aria-label="暂停">${ic('pause',14)}</button></span></div>`};
  const qRow=(id,i)=>{const v=V(id),q=QUEUE.find(x=>x.v===id),was=S.qCommitted.indexOf(id),mv=was-i;
    return `<div class="qrow qdrag${mv?' moved':''}" draggable="true" data-qv="${id}" role="listitem">
      <span class="qgrip" aria-hidden="true">${ic('grip',14)}</span>
      <button class="qmain" data-act="go" data-k="var:${id}"><span class="qpos num">${i+1}</span>
        <span class="qt"><b>${v.idea} / ${v.n}</b><span class="small muted">${esc(v.t)}</span></span>
        <span class="qw"><span>${q.where}</span><span class="small muted">${mv?`<b class="qmv">${mv>0?'↑':'↓'}${Math.abs(mv)}</b> `:''}${etas[i]||''}</span></span></button>
      <span class="qact qkeep"><button class="iconbtn sm" data-act="qMove" data-v="${id}" data-d="-1" aria-label="上移 ${id}" ${i===0?'disabled':''}>${ic('up2',14)}</button><button class="iconbtn sm" data-act="qMove" data-v="${id}" data-d="1" aria-label="下移 ${id}" ${i===S.qDraft.length-1?'disabled':''}>${ic('chevD',14)}</button></span></div>`};
  return `<div class="qwrap"><div class="qhead"><b>实验队列</b><span class="small muted">拖动排队项调整优先级，提交后生效；点一行打开变体档案</span></div>
    <div class="qgrp">运行中 <span class="num">${run.length}</span></div><div role="list">${run.map(runRow).join('')}</div>
    <div class="qgrp">排队 <span class="num">${S.qDraft.length}</span>${changed?'<span class="qdirty">未提交</span>':''}</div>
    <div role="list" id="qlist">${S.qDraft.map(qRow).join('')}</div>
    ${changed?`<div class="qbar" role="status"><span>新顺序：${S.qDraft.map((v,i)=>`${i+1}. ${V(v).idea}/${V(v).n}`).join('　')}</span><span class="qbtns"><button class="btn sm2" data-act="qReset">撤销</button><button class="btn primary sm2" data-act="qCommit">提交到队列</button></span></div>`:''}
    <div class="qgrp">最近完成</div><div class="lks" style="padding:0 14px">${DONE.map(k=>lk('var:'+k,1)).join('')}</div>
    <p class="small muted" style="padding:10px 14px 16px;margin:0">怎么提交、怎么命名见 ${lk('man:M-02',1)}</p></div>`};

/* 实验看板：选择或登记基线 */
const _exp=PANEL_EXTRA.exp;
PANEL_EXTRA.exp=()=>{const b=B(S.boardBase),o=OURS[1];
  const d=k=>b.m[k]==null?'<span class="delta" style="color:var(--muted)">无基线值</span>':(()=>{const x=o.m[k]-b.m[k];return `<span class="delta" style="${x<0?'color:var(--warn)':''}">${x>=0?'+':'−'}${Math.abs(x).toFixed(2)}</span>`})();
  let h=_exp();
  const bar=`<div class="bsel"><span class="small muted">${ic('flag',14)} 对比基线</span><select id="boardBase" aria-label="选择对比基线">${S.bases.map(x=>`<option value="${x.id}" ${x.id===S.boardBase?'selected':''}>${x.id} · ${esc(x.name)}（${x.kind} · ${x.ep}）</option>`).join('')}</select>
    ${lk('base:'+b.id)}<button class="btn sm2" data-act="regRun" data-v="edge-pool/v2">${ic('plus',14)}把 edge-pool/v2 第 34 轮登记为基线</button></div>
    ${b.kind==='论文报告'&&b.ep!==o.ep?`<p class="bwarn">注意：基线取「${b.ep}」，edge-pool/v2 是「${o.ep}」，不是同轮对比。</p>`:''}`;
  h=h.replace('<div class="lks" style="margin-bottom:10px">',bar+'<div class="lks" style="margin-bottom:10px">');
  h=h.replace(/<div class="tiles">[\s\S]*?<\/div><\/div>\s*<div class="chart">/,`<div class="tiles">${MET.map(([k,l])=>`<div class="tile"><div class="small muted">${l}</div><span class="v num">${o.m[k]}</span>${d(k)}</div>`).join('')}</div>\n      <div class="chart">`);
  return h};

/* 基线登记与对比表导出 */
function exportText(){const ex=S.ex;const rows=ex.rows.map(id=>{const b=B(id);if(b)return {name:b.name+(b.kind==='论文报告'?' (reported)':' (reproduced)'),m:b.m,ours:0};const o=OURS.find(x=>x.id===id);return {name:o.name,m:o.m,ours:1,partial:o.partial}}).filter(Boolean);
  const best={},second={};ex.met.forEach(k=>{const vals=[...new Set(rows.map(r=>r.m[k]).filter(v=>v!=null))].sort((a,b)=>b-a);best[k]=vals[0];second[k]=vals[1]});
  const cell=(r,k,f)=>{const v=r.m[k];if(v==null)return '—';let s=fmtN(v,ex.dec);if(ex.bold&&v===best[k])s=f==='latex'?`\\textbf{${s}}`:f==='md'?`**${s}**`:s;else if(ex.ul&&v===second[k])s=f==='latex'?`\\underline{${s}}`:f==='md'?`<u>${s}</u>`:s;return s};
  const nm=(r,f)=>r.name.replace('Ours（无残差）','Ours w/o residual')+(r.partial?(f==='latex'?'$^\\dagger$':'†'):'');
  const head=ex.met.map(k=>MET.find(m=>m[0]===k)[2]);
  const anyPartial=rows.some(r=>r.partial);
  if(ex.fmt==='latex'){const base=rows.filter(r=>!r.ours),ours=rows.filter(r=>r.ours);const line=r=>`${nm(r,'latex')} & ${ex.met.map(k=>cell(r,k,'latex')).join(' & ')} \\\\`;
    return `\\begin{table}[t]\n\\centering\n\\caption{Comparison on 3DSSG.}\n\\label{tab:main}\n\\begin{tabular}{l${'c'.repeat(ex.met.length)}}\n\\toprule\nMethod & ${head.join(' & ')} \\\\\n\\midrule\n${base.map(line).join('\n')}${base.length&&ours.length?'\n\\midrule\n':''}${ours.map(line).join('\n')}\n\\bottomrule\n\\end{tabular}${anyPartial?'\n\\\\[2pt]{\\footnotesize $^\\dagger$ Epoch 34 of 50; final numbers pending.}':''}\n\\end{table}`}
  if(ex.fmt==='md')return `| Method | ${head.join(' | ')} |\n|---|${ex.met.map(()=>'---:').join('|')}|\n${rows.map(r=>`| ${nm(r,'md')} | ${ex.met.map(k=>cell(r,k,'md')).join(' | ')} |`).join('\n')}${anyPartial?'\n\n† 第 34/50 轮，最终数值待更新。':''}`;
  return `method,${head.join(',')}\n${rows.map(r=>`"${nm(r,'csv')}",${ex.met.map(k=>r.m[k]==null?'':fmtN(r.m[k],ex.dec)).join(',')}`).join('\n')}`}
PANEL_EXTRA.base=()=>{const ex=S.ex;
  const row=b=>`<tr id="row-${b.id}" class="${S.baseSel===b.id?'sel':''}"><td><input type="checkbox" data-act="exRow" data-id="${b.id}" ${ex.rows.includes(b.id)?'checked':''} aria-label="导出 ${b.name}"></td>
    <th scope="row"><span class="kbid">${b.id}</span> ${esc(b.name)}</th><td><span class="pill2 ${b.kind==='我们复现'?'run':''}">${b.kind}</span></td><td class="small">${esc(b.split)}</td><td class="small">${esc(b.ep)}</td>
    ${MET.map(([k])=>`<td class="r num">${fmtN(b.m[k],2)}</td>`).join('')}
    <td class="small">${b.refs.length?b.refs.map(r=>lk(r)).join(''):`<span class="muted">${esc(b.src)}</span>`}</td>
    <td class="r">${S.boardBase===b.id?'<span class="pill2 queue">看板基线</span>':`<button class="link" data-act="setBoardBase" data-id="${b.id}">设为看板基线</button>`}</td></tr>`;
  const orow=o=>`<tr><td><input type="checkbox" data-act="exRow" data-id="${o.id}" ${ex.rows.includes(o.id)?'checked':''} aria-label="导出 ${o.name}"></td><th scope="row">${esc(o.name)}${o.partial?' <span class="small muted">未跑完</span>':''}</th><td><span class="pill2 bot">我们的方法</span></td><td class="small">官方划分</td><td class="small">${o.ep}</td>${MET.map(([k])=>`<td class="r num">${fmtN(o.m[k],2)}</td>`).join('')}<td>${lk('var:'+o.id)}</td><td></td></tr>`;
  const txt=exportText();
  return `<div class="bwrap">
    <div class="qhead" style="padding:0"><b>基线登记</b><span class="small muted">全局共享：看板、档案和论文对比表都从这里取基线</span></div>
    <div class="tbl"><table class="ptab btab"><thead><tr><th scope="col" style="width:28px">导出</th><th scope="col">方法</th><th scope="col">来源</th><th scope="col">划分</th><th scope="col">轮次 · 评测集</th>${MET.map(([,l])=>`<th scope="col" class="r">${l}</th>`).join('')}<th scope="col">出处</th><th scope="col"></th></tr></thead>
      <tbody>${S.bases.map(row).join('')}<tr class="sep"><td colspan="${6+MET.length}"></td></tr>${OURS.map(orow).join('')}</tbody></table></div>
    <details class="breg"><summary>${ic('plus',14)} 登记新基线</summary>
      <form id="regForm" class="bform">
        <fieldset><legend class="small muted">来源</legend><label><input type="radio" name="rk" value="run" checked> 从我们的运行登记</label><label><input type="radio" name="rk" value="paper"> 从论文表格登记</label></fieldset>
        <label>方法名<input name="name" class="field" placeholder="例如 SGFN" required></label>
        <label>运行或出处<input name="src" class="field" placeholder="例如 ocrl-repro/base 第 30 轮，或「原文表 3」"></label>
        <div class="bmets">${MET.map(([k,l])=>`<label>${l}<input name="${k}" class="field" inputmode="decimal" placeholder="—"></label>`).join('')}</div>
        <button class="btn primary sm2" type="submit">登记</button></form></details>
    <section class="bexp"><div class="bexph"><b>导出论文对比表</b><span class="small muted">勾选上表的行，选指标和格式</span></div>
      <div class="bopts"><div class="seg2">${[['latex','LaTeX'],['md','Markdown'],['csv','CSV']].map(([k,l])=>`<button aria-pressed="${ex.fmt===k}" data-act="exFmt" data-f="${k}">${l}</button>`).join('')}</div>
        ${MET.map(([k,l])=>`<label class="chk"><input type="checkbox" data-act="exMet" data-k="${k}" ${ex.met.includes(k)?'checked':''}> ${l}</label>`).join('')}
        <label class="chk"><input type="checkbox" data-act="exOpt" data-k="bold" ${ex.bold?'checked':''}> 最优加粗</label><label class="chk"><input type="checkbox" data-act="exOpt" data-k="ul" ${ex.ul?'checked':''}> 次优下划线</label></div>
      ${ex.rows.some(id=>B(id)&&!Object.keys(B(id).m).length)?'<p class="bwarn">有勾选的基线还没登记数值，导出时显示为 —。</p>':''}
      ${ex.rows.some(id=>B(id)&&B(id).kind==='论文报告')&&ex.rows.includes('edge-pool/v2')?'<p class="bwarn">论文报告值是最终结果，edge-pool/v2 还在第 34 轮，导出时自动加 † 脚注。</p>':''}
      <div class="bcode"><button class="btn sm2 bcopy" data-act="exCopy">${ic('copy',14)}复制</button><pre id="exOut">${esc(txt)}</pre></div></section></div>`};
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;
  switch(b.dataset.act){
    case 'qMove':{const i=S.qDraft.indexOf(b.dataset.v),j=i+(+b.dataset.d);if(j<0||j>=S.qDraft.length)return;const a=[...S.qDraft];[a[i],a[j]]=[a[j],a[i]];S.qDraft=a;renderMain();break}
    case 'qReset':S.qDraft=[...S.qCommitted];renderMain();break;
    case 'qCommit':S.qCommitted=[...S.qDraft];renderMain();toast('已提交：队列按新顺序执行');break;
    case 'setBoardBase':S.boardBase=b.dataset.id;renderMain();toast('看板改用 '+b.dataset.id+' 作为基线');break;
    case 'regRun':{const id='B-0'+(S.bases.length+1);S.bases.push({id,name:'edge-pool v2',kind:'我们复现',split:'官方划分',ep:'第 34 轮',m:{...OURS[1].m},src:'',refs:['var:edge-pool/v2']});S.baseSel=id;renderMain();toast('已登记为 '+id+'，可在「基线登记」里查看');break}
    case 'exFmt':S.ex.fmt=b.dataset.f;renderMain();break;
    case 'exCopy':{const t=document.getElementById('exOut').textContent;const sel=()=>{const r=document.createRange();r.selectNodeContents(document.getElementById('exOut'));const s=getSelection();s.removeAllRanges();s.addRange(r);toast('复制不可用，已选中文本，请按 Ctrl/⌘+C')};
      try{navigator.clipboard.writeText(t).then(()=>toast('已复制对比表'),sel)}catch(_){sel()}break}
  }});
document.addEventListener('change',e=>{const t=e.target;
  if(t.id==='boardBase'){S.boardBase=t.value;renderMain();return}
  const a=t.dataset&&t.dataset.act;if(!a)return;
  if(a==='exRow'){const id=t.dataset.id;S.ex.rows=t.checked?[...S.ex.rows,id]:S.ex.rows.filter(x=>x!==id);
    const order=[...S.bases.map(b=>b.id),...OURS.map(o=>o.id)];S.ex.rows.sort((x,y)=>order.indexOf(x)-order.indexOf(y));renderMain()}
  if(a==='exMet'){const k=t.dataset.k;S.ex.met=t.checked?MET.map(m=>m[0]).filter(x=>x===k||S.ex.met.includes(x)):S.ex.met.filter(x=>x!==k);renderMain()}
  if(a==='exOpt'){S.ex[t.dataset.k]=t.checked;renderMain()}});
document.addEventListener('submit',e=>{if(e.target.id!=='regForm')return;e.preventDefault();const f=new FormData(e.target);const id='B-0'+(S.bases.length+1);const m={};
  MET.forEach(([k])=>{const v=parseFloat(f.get(k));if(!isNaN(v))m[k]=v});const run=f.get('rk')==='run';
  S.bases.push({id,name:String(f.get('name')),kind:run?'我们复现':'论文报告',split:'官方划分',ep:run?'见出处':'最终',m,src:String(f.get('src')||''),refs:[]});S.baseSel=id;renderMain();toast('已登记 '+id)});
/* 队列拖拽 */
let qdrag=null;
document.addEventListener('dragstart',e=>{const r=e.target.closest&&e.target.closest('.qdrag');if(!r)return;qdrag=r.dataset.qv;e.dataTransfer.effectAllowed='move';try{e.dataTransfer.setData('text/plain',qdrag)}catch(_){}r.classList.add('dragging')});
document.addEventListener('dragover',e=>{if(!qdrag)return;const r=e.target.closest&&e.target.closest('.qdrag');document.querySelectorAll('.qdrag.before,.qdrag.after').forEach(x=>x.classList.remove('before','after'));
  if(!r||r.dataset.qv===qdrag)return;e.preventDefault();const rc=r.getBoundingClientRect();r.classList.add(e.clientY<rc.top+rc.height/2?'before':'after')});
document.addEventListener('drop',e=>{if(!qdrag)return;const r=e.target.closest&&e.target.closest('.qdrag');e.preventDefault();
  if(r&&r.dataset.qv!==qdrag){const after=r.classList.contains('after');const a=S.qDraft.filter(x=>x!==qdrag);let i=a.indexOf(r.dataset.qv);if(after)i++;a.splice(i,0,qdrag);S.qDraft=a}
  qdrag=null;renderMain()});
document.addEventListener('dragend',()=>{if(!qdrag)return;qdrag=null;document.querySelectorAll('.qdrag').forEach(x=>x.classList.remove('dragging','before','after'))});

/* ---------- 运行记录 / 测试集评测 / 论文核验 / 周报 / 草稿 / Bot 管理 ---------- */
P.shield='<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>';
P.history='<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5M12 7v5l3 2"/>';
P.brain='<path d="M9 3a3 3 0 0 0-3 3 3 3 0 0 0-2 5 3 3 0 0 0 2 5 3 3 0 0 0 3 3V3zM15 3a3 3 0 0 1 3 3 3 3 0 0 1 2 5 3 3 0 0 1-2 5 3 3 0 0 1-3 3V3z"/>';
P.doc2='<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/>';
P.check2='<path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/>';
const SNAP={cfg:'configs/edge_pool_v2.yaml（完整配置已存档）',seed:'1234',split:'sha256:3f9a…c21e（data/split_3dssg.py · seed 2020）',env:'Python 3.11.9 · PyTorch 2.4.1 · CUDA 12.4 · 驱动 550.90',host:'lab-a100 · GPU 0 · A100-SXM4-40GB'};
const RUNS={
 'edge-pool/v1':[{id:'r-0412',st:'finished',by:'你',at:'12/06 10:12',end:'12/09 03:40',commit:'c81d0e2',ck:['ckpt/edge-pool-v1/best_val.pt（第 41 轮）','ckpt/edge-pool-v1/last.pt']},
   {id:'r-0417',st:'stopped',by:'实验员',at:'12/07 09:00',end:'12/07 15:22',commit:'c81d0e2',note:'试探 lr 2e-3',reason:'按 M-04 规则 R1 停止：第 15 轮 mR@50 19.8，低于基线 B-02 同轮 20.6',ck:['ckpt/edge-pool-v1-lr2e-3/ep15.pt']}],
 'edge-pool/v1-scalar':[{id:'r-0420',st:'poor',by:'实验员',at:'12/08 11:05',end:'12/11 02:10',commit:'d02b7aa',reason:'结果不佳：尾部只 +1.2。保留作为消融证据（F-03）',ck:['ckpt/edge-pool-v1-scalar/last.pt']}],
 'edge-pool/v2':[{id:'r-0438',st:'crashed',by:'你',at:'12/13 20:31',end:'12/17 13:05',commit:'a3f91c2',reason:'第 35 轮验证阶段 CUDA OOM（batch 16，见 F-04）',ck:['ckpt/edge-pool-v2/ep34.pt']},
   {id:'r-0451',st:'running',by:'实验员（经你批准）',at:'12/17 13:40',end:'',commit:'a3f91c2',note:'从 r-0438 第 34 轮检查点续跑，batch 12',ck:['ckpt/edge-pool-v2/ep34.pt（起点）']}],
 'ocrl-repro/base':[{id:'r-0449',st:'running',by:'你',at:'12/17 09:10',end:'',commit:'5b9e3f0',ck:[]}],
 'aux-seg/w01':[{id:'r-0391',st:'poor',by:'你',at:'11/28 10:00',end:'12/02 01:30',commit:'91aa0c4',reason:'结果不佳：在噪声内',ck:[]}],
 'aux-seg/w03':[{id:'r-0392',st:'poor',by:'你',at:'11/28 10:00',end:'12/02 01:44',commit:'91aa0c4',reason:'结果不佳：关系无变化（F-05）',ck:[]}]
};
const RST={finished:['完成','ok'],running:['运行中','run'],stopped:['已停止','warn'],crashed:['崩溃','bad'],poor:['结果不佳','warn'],failed:['失败','bad']};
S.tests={'edge-pool/v1':{by:'你',at:'12/09 15:20',ck:'best_val.pt · 第 41 轮（最优验证轮）',m:'mR@50 24.88 · 尾部 12.41 · R@50 60.3',appr:'你本人发起'}};
function runsHtml(v){const rs=RUNS[v.id]||[];if(!rs.length)return '';
  return `<section class="rruns"><h4>${ic('history',14)}运行 <span class="muted num">${rs.length}</span><span class="small muted" style="font-weight:400;margin-left:auto">失败和中止的运行也保留</span></h4>
   ${rs.map(r=>`<details class="rrun"${r.st==='running'?' open':''}><summary><span class="rst ${RST[r.st][1]}">${RST[r.st][0]}</span><code>${r.id}</code><span class="small muted">${r.by} · ${r.at}${r.end?' → '+r.end:''}</span>${r.note?`<span class="small">${esc(r.note)}</span>`:''}</summary>
     ${r.reason?`<p class="rreason">${esc(r.reason)}</p>`:''}
     <dl class="xdl rsnap"><dt>配置</dt><dd>${esc(v.id==='edge-pool/v2'?SNAP.cfg:v.cfg+'（完整配置已存档）')}</dd><dt>种子</dt><dd>${SNAP.seed}</dd><dt>数据划分</dt><dd>${SNAP.split}</dd>
       <dt>环境</dt><dd>${SNAP.env}</dd><dt>机器</dt><dd>${v.id.startsWith('ocrl')?'lab-a100 · GPU 1 · A100-SXM4-40GB':SNAP.host}</dd>
       <dt>代码</dt><dd><code>${r.commit}</code><span class="small muted">工作区干净</span></dd>
       <dt>检查点</dt><dd>${r.ck.length?r.ck.map(c=>`<code>${esc(c)}</code>`).join(''):'<span class="muted">无</span>'}</dd></dl></details>`).join('')}</section>`}
function testHtml(v){const t=S.tests[v.id];const done=v.st==='done';
  return `<section class="rtest"><h4>${ic('shield',14)}测试集评测 <span class="small muted" style="font-weight:400">每个变体只评一次，需要你批准</span></h4>
   ${t?`<div class="rtline"><span class="rst ok">已评测</span><span>${esc(t.m)}</span></div><div class="small muted">${t.by} · ${t.at} · 检查点 ${esc(t.ck)} · ${t.appr}</div>`
   :t===null?'<div class="rtline"><span class="rst warn">待批准</span><span class="small">已提交申请，在小墨「审批」里处理</span></div>'
   :`<div class="rtline"><span class="small muted">${done?'还没在测试集上评测。':'运行结束后才能申请测试集评测。'}</span>${done?`<button class="btn sm2" data-act="testReq" data-v="${v.id}">申请测试集评测</button>`:''}</div>`}</section>`}
const _vd=varDetail; varDetail=function(v){const h=_vd(v);const i=h.indexOf('<section class="xbl">');return h.slice(0,i)+runsHtml(v)+testHtml(v)+h.slice(i)};
/* 实验手册补充 */
DOCS.push({id:'M-04',sec:'manual',t:'自动止损规则',refs:['base:B-02'],body:`<p>由 SDK 在每次记录指标时检查，触发后运行以「按规则停止」结束，原因写进运行记录。</p><table class="ptab"><thead><tr><th scope="col">规则</th><th scope="col">条件</th><th scope="col">适用</th></tr></thead><tbody>
  <tr><th scope="row">R1</th><td>第 15 轮验证 mR@50 低于看板基线同轮</td><td>所有 3DSSG 变体</td></tr>
  <tr><th scope="row">R2</th><td>loss 出现 NaN 或 Inf</td><td>全部</td></tr>
  <tr><th scope="row">R3</th><td>连续 10 轮无提升，且低于父变体同轮</td><td>派生变体</td></tr></tbody></table><p class="small muted" style="margin-top:8px">修改规则需要你确认；bot 不能放宽规则。</p>`});
DOCS.push({id:'M-05',sec:'manual',t:'测试集使用规范',refs:['man:M-01'],body:`<ul><li>调参、选检查点只看验证集。</li><li>每个变体在测试集上只评一次，必须由你批准，记录发起人、时间和检查点。</li><li>重评需要写明理由，原记录保留。</li><li>论文表格里的测试集数字必须来自这里的记录。</li></ul>`});
/* 论文结论核验 */
const CLAIMS=[
 {id:'C-01',paper:'Edge-Aware §4.3',t:'尾部提升主要出现在前 10 轮',st:'一致',note:'v2 曲线与之相符。',refs:['var:edge-pool/v2','find:F-01']},
 {id:'C-02',paper:'Edge-Aware §1',t:'只改聚合、不重采样就能提升尾部且不伤常见类',st:'部分一致',note:'v1 上常见谓词掉 0.9，加残差（v2）后才成立。',refs:['var:edge-pool/v1','find:F-02']},
 {id:'C-03',paper:'Edge-Aware §5',t:'门控只增加约 6% 训练时间',st:'未验证',note:'可从 r-0451 的耗时统计核对。',refs:[]},
 {id:'C-04',paper:'OCRL 原文表 2',t:'OCRL mR@50 为 24.6',st:'不一致',note:'我们复现第 34 轮为 23.99，相差 0.6，可能是轮次与检查点选取不同。',refs:['base:B-02','base:B-01']}];
const CST={'一致':'f-ok','部分一致':'f-open','不一致':'bad2','未验证':''};
const _ent2=ent; ent=function(k){if(k.startsWith('claim:')){const c=CLAIMS.find(x=>x.id===k.slice(6));return {l:c.id,sub:c.t,ic:'check2',c:'claim'}}return _ent2(k)};
const _all2=allEntities; allEntities=function(){return _all2().concat(CLAIMS.map(c=>({k:'claim:'+c.id,refs:c.refs})))};
const _go2=goKey; goKey=function(k){if(k.startsWith('claim:')){S.kbSel=k.slice(6);S.browse.kb=0;if(S.ws!=='research')S.ws='research';openPanel('kb');render();return}_go2(k)};
const _kbl=kbList; kbList=function(){const q=S.xq.kb.trim().toLowerCase();const it=CLAIMS.filter(c=>!q||[c.id,c.t,c.paper,c.note].join(' ').toLowerCase().includes(q));
  const h=_kbl();const extra=it.length?`<div class="kbh">${ic('check2',13)}论文结论核验<span class="num">${it.length}</span></div><p class="small muted kbsub">论文里的说法，我们的实验是否复现。</p>`+it.map(c=>`<button class="kbi${S.kbSel===c.id?' on':''}" data-act="go" data-k="claim:${c.id}"><span class="kbid">${c.id}</span><span class="kbt">${esc(c.t)}</span><span class="pill2 ${CST[c.st]}">${c.st}</span></button>`).join(''):'';
  return h.includes('没有匹配')&&extra?extra:h+extra};
const _kbd=kbDoc; kbDoc=function(){const c=CLAIMS.find(x=>x.id===S.kbSel);if(!c)return _kbd();
  return `<div class="xdoc"><div class="xcrumb small muted">研究库 / 论文结论核验 / ${c.id}</div><div class="xhead"><h2>${esc(c.t)}</h2><span class="pill2 ${CST[c.st]}">${c.st}</span></div>
    <p class="small muted" style="margin:0">出自 ${esc(c.paper)}</p><p style="font-size:15px;line-height:1.75;margin:0">${esc(c.note)}</p>
    <section><h3>我们的证据</h3><div class="lks">${c.refs.map(k=>lk(k,1)).join('')||'<span class="small muted">还没有证据</span>'}</div></section>
    <div class="seg2" role="group" aria-label="核验状态">${['一致','部分一致','不一致','未验证'].map(s=>`<button aria-pressed="${c.st===s}" data-act="claimSt" data-id="${c.id}" data-s="${s}">${s}</button>`).join('')}</div>
    ${blBlock('claim:'+c.id)}</div>`};
/* 周报：模板生成，不调用模型 */
S.repWeek='this';
function reportMd(){return `# 3DSSG 周报 · 12 月 12 日 – 12 月 18 日

## 本周结束的运行
- edge-pool/v2 r-0438：崩溃，第 35 轮 CUDA OOM（F-04）
- edge-pool/v1 r-0417：按 M-04 R1 停止

## 正在运行
- edge-pool/v2 r-0451：34/50 轮，尾部 mR@50 14.14（基线 B-02 +4.43）
- ocrl-repro/base r-0449：12/30 轮

## 新发现
- F-02 残差把常见谓词掉点从 0.9 降到 0.3（结果 · 已验证）
- F-04 40 GB 卡上 batch 16 验证阶段显存不足（问题 · 已解决）

## 待解决
- F-03 标量门控几乎无效，为什么？

## 论文结论核验
- C-04 OCRL mR@50 24.6：不一致（复现 23.99）

## 下周计划（队列顺序）
${S.qCommitted.map((v,i)=>`${i+1}. ${v}`).join('\n')}
`}
PANEL_EXTRA.report=()=>{const L=(k)=>lk(k,1);
  return `<div class="bwrap"><div class="qhead" style="padding:0"><b>周报</b><select class="chip laysel" aria-label="周期"><option>本周 · 12/12 – 12/18</option><option>上周 · 12/05 – 12/11</option></select>
      <span class="small muted">按模板 v2 从档案生成，不调用模型，每周格式一致</span>
      <span style="margin-left:auto;display:flex;gap:6px"><button class="btn sm2" data-act="repCopy">${ic('copy',14)}复制 Markdown</button><button class="btn sm2" data-act="toast" data-msg="原型：发到 3DSSG 群聊">发到群聊</button></span></div>
    <div class="rep">
      <section><h3>本周结束的运行</h3><ul><li>${L('var:edge-pool/v2')} r-0438 <span class="rst bad">崩溃</span> 第 35 轮 CUDA OOM ${L('find:F-04')}</li><li>${L('var:edge-pool/v1')} r-0417 <span class="rst warn">已停止</span> 按 ${L('man:M-04')} R1</li></ul></section>
      <section><h3>正在运行</h3><ul><li>${L('var:edge-pool/v2')} r-0451 · 34/50 轮 · 尾部 mR@50 14.14（${L('base:B-02')} +4.43）</li><li>${L('var:ocrl-repro/base')} r-0449 · 12/30 轮</li></ul></section>
      <section><h3>新发现</h3><div class="lks">${L('find:F-02')}${L('find:F-04')}</div></section>
      <section><h3>待解决</h3><div class="lks">${L('find:F-03')}</div></section>
      <section><h3>论文结论核验</h3><div class="lks">${L('claim:C-04')}<span class="small muted">不一致</span></div></section>
      <section><h3>下周计划（队列顺序）</h3><ol>${S.qCommitted.map(v=>`<li>${L('var:'+v)}</li>`).join('')}</ol></section>
    </div><pre id="repOut" hidden>${esc(reportMd())}</pre></div>`};
/* 论文草稿：素材全部链接到档案，表格是带来源的快照 */
S.t1Fresh=false;
PANEL_EXTRA.draft=()=>{const asset=(code,title,k,fresh,extra='')=>`<div class="dasset${fresh?'':' stale'}"><div class="darow"><b>${code}</b><span>${title}</span>${fresh?'<span class="rst ok">最新</span>':'<span class="rst warn">已过期</span>'}${k}</div>${extra}</div>`;
  const t1=S.t1Fresh?'':`<p class="dwarn">3 格已过期：edge-pool/v2 从第 34 轮更新到第 40 轮（r-0451）。<button class="link" data-act="t1Upd">更新快照</button> <button class="link" data-act="toast" data-msg="原型：逐格显示旧值 → 新值">查看差异</button></p>`;
  return `<div class="bwrap"><div class="qhead" style="padding:0"><b>论文草稿</b><span class="small muted">工作标题：Gated Edge Message Passing for Long-Tail 3D Scene Graphs</span>
      <span style="margin-left:auto"><button class="btn sm2" data-act="toast" data-msg="原型：导出 LaTeX，每个数字带来源注释">导出 LaTeX</button></span></div>
    <div class="dsec"><h3>1 引言</h3><p class="small muted">论点与证据</p><div class="lks">${lk('find:F-01',1)}${lk('claim:C-02',1)}</div></div>
    <div class="dsec"><h3>3 方法</h3>${asset('图 2','Pipeline 示意',lk('paper:edge-aware'),true)}<div class="lks" style="margin-top:6px"><span class="small muted">实现</span>${lk('file:models/gnn.py',1)}${lk('var:edge-pool/v2',1)}</div></div>
    <div class="dsec"><h3>4 实验</h3>
      ${asset('表 1','主结果（快照 T-1 · 12/17 14:02）',lk('base:B-01')+lk('base:B-02'),S.t1Fresh,t1+`<table class="ptab dtab"><thead><tr><th scope="col">方法</th><th scope="col" class="r">mR@50</th><th scope="col" class="r">尾部</th></tr></thead><tbody>
        <tr><th scope="row">OCRL (reported)</th><td class="r num" title="来源 B-01">24.60</td><td class="r num" title="来源 B-01">10.20</td></tr>
        <tr><th scope="row">OCRL (reproduced)</th><td class="r num" title="来源 B-02 · r-0449">23.99</td><td class="r num" title="来源 B-02">9.71</td></tr>
        <tr><th scope="row">Ours†</th><td class="r num${S.t1Fresh?'':' stalec'}" title="来源 r-0451 第 ${S.t1Fresh?40:34} 轮">${S.t1Fresh?'26.81':'26.47'}</td><td class="r num${S.t1Fresh?'':' stalec'}" title="来源 r-0451">${S.t1Fresh?'14.52':'14.14'}</td></tr></tbody></table>
        <p class="small muted" style="margin:4px 0 0">悬停数字可看来源运行和轮次；导出的 LaTeX 里每个数字带 <code>% r-0451@40</code> 注释。</p>`)}
      ${asset('表 2','消融（快照 T-2）',lk('var:edge-pool/v1')+lk('var:edge-pool/v1-scalar')+lk('var:edge-pool/v2'),true)}
      ${asset('图 3','验证集 mR@50 曲线（快照 G-1）',lk('board'),true)}
      <div class="dsec2"><b>4.3 现象分析</b><div class="lks">${lk('find:F-01',1)}${lk('find:F-03',1)}</div><p class="dwarn">引用了未解决的问题 F-03，投稿前需要结论或删掉。</p></div></div></div>`};
/* Bot 管理：权限 / 审计 / 知识 */
S.botTab='perm';
const ACTS=[['追加或修改发现、档案','record.write'],['提交实验到队列','job.launch'],['调整队列顺序','job.move'],['停止运行','job.move'],['登记或修改基线','record.write'],['在测试集上评测','job.launch','lock'],['修改领域文档、实验手册','files.write'],['修改止损规则','record.write','lock']];
const BOTS3=[['rp','研究伙伴'],['ex','实验员'],['cd','代码助手']];
S.perm=S.perm||{rp:['auto','deny','deny','deny','ask','deny','ask','deny'],ex:['auto','ask','ask','auto','ask','ask','deny','deny'],cd:['ask','deny','deny','deny','deny','deny','deny','deny']};
S.audit=S.audit||[
 {id:'a1',who:'ex',act:'追加发现',tgt:'find:F-04',at:'12/17 13:42',d:'新建：问题 · 已解决'},
 {id:'a2',who:'ex',act:'按 M-04 停止运行',tgt:'var:edge-pool/v1',at:'12/07 15:22',d:'r-0417 → 已停止'},
 {id:'a3',who:'rp',act:'修改领域文档',tgt:'doc:D-03',at:'12/16 22:05',d:'表格新增 1 行「长尾处理」'},
 {id:'a4',who:'ex',act:'调整队列顺序（经你批准）',tgt:'q:edge-pool/v3',at:'12/16 18:30',d:'edge-pool/v3 2 → 1'},
 {id:'a5',who:'cd',act:'写入代码引用',tgt:'var:edge-pool/v3',at:'12/16 17:02',d:'configs/edge_pool_v3.yaml@e7c1209'}];
const KNOW={rp:[['D-01','r3','r3'],['D-02','r2','r2'],['D-03','r4','r3'],['D-04','r1','r1'],['M-03','r1','r1']],ex:[['D-04','r1','r1'],['M-01','r2','r2'],['M-04','r1','r1'],['M-05','r1','r1']],cd:[['D-04','r1','r1'],['M-02','r1','r1']]};
PANEL_EXTRA.bots=()=>{const t=S.botTab;let body='';
  if(t==='perm')body=`<p class="small muted" style="margin:0">每个 bot 对研究档案能做什么。改成更宽松需要二次确认；带锁的项最多只能设为「需批准」。</p>
    <div class="tbl"><table class="ptab ptab2"><thead><tr><th scope="col">动作</th><th scope="col">类别</th>${BOTS3.map(([id,n])=>`<th scope="col">${av(id,1)} ${n}</th>`).join('')}</tr></thead><tbody>
    ${ACTS.map(([a,c,lock],i)=>`<tr><th scope="row">${a}${lock?` <span title="至少需批准">${ic('shield',12)}</span>`:''}</th><td><code>${c}</code></td>${BOTS3.map(([id])=>`<td><select class="permsel p-${S.perm[id][i]}" data-act="perm" data-b="${id}" data-i="${i}" aria-label="${a}">${[['auto','自动'],['ask','需批准'],['deny','禁止']].filter(([v])=>!(lock&&v==='auto')).map(([v,l])=>`<option value="${v}" ${S.perm[id][i]===v?'selected':''}>${l}</option>`).join('')}</select></td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
  if(t==='audit')body=`<p class="small muted" style="margin:0">bot 对档案的每次改动都记在这里，可以撤销。撤销本身也会记录。</p>${S.audit.map(a=>`<div class="aud${a.undone?' undone':''}">${av(a.who,1)}<div class="audm"><div><b>${BOT[a.who].n}</b> ${a.act} ${lk(a.tgt)}</div><div class="small muted">${a.at} · ${esc(a.d)}</div></div>${a.undone?'<span class="small muted">已撤销</span>':`<button class="btn sm2" data-act="undoAud" data-id="${a.id}">撤销</button>`}</div>`).join('')}`;
  if(t==='know')body=`<p class="small muted" style="margin:0">bot 开始工作前会读这些文档。文档更新后，旧版本读过的 bot 标为「需要重读」。</p>${BOTS3.map(([id,n])=>{const ks=KNOW[id];const stale=ks.filter(k=>k[1]!==k[2]).length;
    return `<div class="kcard2"><div class="kch">${av(id,1)}<b>${n}</b><span class="small muted">上下文预算 ${id==='rp'?'3.1k':'1.4k'} / 4k token</span>${stale?`<button class="btn sm2" style="margin-left:auto" data-act="reread" data-b="${id}">重读 ${stale} 份更新</button>`:'<span class="rst ok" style="margin-left:auto">都是最新</span>'}</div>
      <div class="lks">${ks.map(([d,cur,read])=>`${lk((d[0]==='M'?'man:':'doc:')+d)}<span class="small ${cur===read?'muted':'kstale'}">${cur===read?'已读 '+read:'读过 '+read+' · 现为 '+cur}</span>`).join('')}</div></div>`}).join('')}`;
  return `<div class="bwrap"><div class="qhead" style="padding:0"><b>Bot 管理</b><div class="seg2">${[['perm','权限'],['audit','审计'],['know','知识']].map(([k,l])=>`<button aria-pressed="${t===k}" data-act="botTab" data-t="${k}">${l}</button>`).join('')}</div></div>${body}</div>`};
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;
  switch(b.dataset.act){
    case 'testReq':S.tests[b.dataset.v]=null;renderMain();toast('已申请测试集评测，等你在审批里确认');break;
    case 'claimSt':{const c=CLAIMS.find(x=>x.id===b.dataset.id);c.st=b.dataset.s;renderMain();break}
    case 'repCopy':{const t=document.getElementById('repOut').textContent;try{navigator.clipboard.writeText(t).then(()=>toast('已复制周报 Markdown'),()=>toast('复制失败'))}catch(_){toast('复制失败')}break}
    case 't1Upd':S.t1Fresh=true;renderMain();toast('表 1 已按最新运行更新，旧快照保留为 T-1 v1');break;
    case 'botTab':S.botTab=b.dataset.t;renderMain();break;
    case 'undoAud':{const a=S.audit.find(x=>x.id===b.dataset.id);a.undone=1;S.audit.unshift({id:uid(),who:a.who,act:'撤销：'+a.act+'（由你）',tgt:a.tgt,at:'刚刚',d:'已恢复到改动前',undone:1});renderMain();toast('已撤销');break}
    case 'reread':{KNOW[b.dataset.b].forEach(k=>k[2]=k[1]);renderMain();toast('已让 '+BOT[b.dataset.b].n+' 重读更新的文档');break}
  }});
document.addEventListener('change',e=>{const t=e.target;if(t.dataset&&t.dataset.act==='perm'){const {b,i}=t.dataset;const old=S.perm[b][i],nv=t.value,rank={deny:0,ask:1,auto:2};
  if(rank[nv]>rank[old]&&!confirmLoosen){t.value=old;pendingLoosen={b,i:+i,nv};openLoosen(t);return}S.perm[b][i]=nv;renderMain()}});
let confirmLoosen=false,pendingLoosen=null;
function openLoosen(el){document.getElementById('loosen')?.remove();const r=el.getBoundingClientRect();const d=document.createElement('div');d.id='loosen';d.className='ctxmenu';d.style.cssText=`left:${Math.min(innerWidth-260,r.left)}px;top:${r.bottom+6}px;padding:12px;gap:8px`;
  d.innerHTML=`<b>放宽权限需要二次确认</b><span class="small muted">${BOT[pendingLoosen.b].n}：${ACTS[pendingLoosen.i][0]} → ${pendingLoosen.nv==='auto'?'自动':'需批准'}</span><div style="display:flex;gap:6px"><button class="btn sm2" data-act="loosenNo">取消</button><button class="btn primary sm2" data-act="loosenYes">确认放宽</button></div>`;document.body.appendChild(d)}
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;
  if(b.dataset.act==='loosenYes'&&pendingLoosen){S.perm[pendingLoosen.b][pendingLoosen.i]=pendingLoosen.nv;pendingLoosen=null;document.getElementById('loosen')?.remove();renderMain();toast('已放宽，记入审计')}
  if(b.dataset.act==='loosenNo'){pendingLoosen=null;document.getElementById('loosen')?.remove()}});

/* ---------- 学习模块：主题与大纲 / 笔记 / 间隔复习 / 卡片库 / 小测 ---------- */
P.layers='<path d="m12 2 10 5-10 5L2 7z"/><path d="m2 17 10 5 10-5M2 12l10 5 10-5"/>';
P.cards='<rect x="3" y="5" width="14" height="16" rx="2"/><path d="M7 3h12a2 2 0 0 1 2 2v14"/>';
P.help='<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 0 1 4.8 1c0 1.7-2.3 2-2.3 3M12 17h.01"/>';
const TOPICS=[
 {id:'t-3dsg',t:'3D 场景图基础',goal:'能独立读懂 3DSSG 方向论文的方法和实验部分，并复现一篇',mastery:62,due:12,cards:46,src:['paper:edge-aware','doc:D-01','doc:D-04'],
  lessons:[['点云与 PointNet','done',92],['物体与关系的表示','done',88],['图神经网络回顾','done',81],['场景图预测任务','done',76],['评价指标 R@K 与 mR@K','learning',58],['消息传递机制','learning',41],['场景图数据集与标注','todo',0],['长尾问题','todo',0],['多模态辅助训练','todo',0],['复现一篇论文','todo',0]],cur:5},
 {id:'t-gnn',t:'图神经网络',goal:'掌握 GCN / GAT / 消息传递框架的推导',mastery:38,due:5,cards:21,src:[],lessons:[['图与邻接矩阵','done',90],['GCN','done',72],['GAT','learning',35],['消息传递框架','todo',0],['过平滑','todo',0],['图池化','todo',0],['异构图','todo',0],['动态图','todo',0]],cur:2},
 {id:'t-write',t:'学术英语写作',goal:'积累 3DSSG 论文常用句式，能写方法与实验段落',mastery:30,due:3,cards:34,src:['paper:edge-aware'],lessons:[['引言的四步结构','done',70],['方法描述句式','learning',40],['实验结果描述','todo',0],['对比与让步','todo',0],['图表说明','todo',0],['摘要写法','todo',0]],cur:1}];
const CARDS=[
 {id:'K-101',type:'qa',topic:'t-3dsg',lesson:4,front:'mR@K 和 R@K 有什么不同？',back:'mR@K 先按谓词类别分别算召回再取平均，对尾部类别更敏感；R@K 把所有三元组放在一起算，主要反映常见类别。',src:'doc:D-04',due:'今天',state:'复习中',iv:['10 分钟','1 天','4 天','9 天']},
 {id:'K-114',type:'cloze',topic:'t-3dsg',lesson:5,front:'Edge-Aware 中，每条消息乘以一个由 {{边特征}} 计算出的 {{逐通道门控}}。',back:'',src:'key:h-c1',due:'今天',state:'学习中',iv:['1 分钟','10 分钟','1 天','3 天']},
 {id:'K-115',type:'fig',topic:'t-3dsg',lesson:5,front:'补全 Pipeline 的第三步',back:'门控消息传递 × L：g = σ(W·e)，再加残差',src:'fig:fig-1',due:'今天',state:'新卡',iv:['1 分钟','10 分钟','1 天','3 天']},
 {id:'K-116',type:'qa',topic:'t-3dsg',lesson:5,front:'为什么只加门控时常见谓词会掉点？',back:'门控压低了高频关系的消息；v2 用未门控的残差保留一部分，常见 R@50 的下降从 0.9 缩到 0.3。',src:'find:F-02',due:'今天',state:'新卡',iv:['1 分钟','10 分钟','1 天','3 天']},
 {id:'K-090',type:'qa',topic:'t-3dsg',lesson:3,front:'3DSSG 有多少物体类和谓词？',back:'160 个物体类，26 个谓词（不含 none）。',src:'doc:D-04',due:'今天',state:'复习中',iv:['10 分钟','2 天','6 天','14 天']},
 {id:'K-201',type:'qa',topic:'t-gnn',lesson:2,front:'GAT 的注意力系数和门控有什么区别？',back:'GAT 每条边一个标量，在邻居间 softmax 归一化；门控逐通道、各边独立，不做归一化。',src:'note:lnote',due:'今天',state:'复习中',iv:['10 分钟','1 天','3 天','8 天']},
 {id:'K-305',type:'cloze',topic:'t-write',lesson:1,front:'We {{aim to}} improve recall on tail predicates {{without losing}} accuracy on frequent ones.',back:'',src:'key:h-goal1',due:'明天',state:'复习中',iv:['10 分钟','1 天','5 天','12 天']}];
const TODAY=['K-101','K-114','K-115','K-116','K-090','K-201'];
S.lt={sel:'t-3dsg',mode:'review',rvI:0,rvShow:false,rvDone:[],quiz:{},cq:'',cf:'all'};
const LST={done:['已掌握','ok'],learning:['学习中','run'],todo:['未开始','']};
const T=id=>TOPICS.find(t=>t.id===id);
const _ent3=ent; ent=function(k){if(k.startsWith('topic:')){const t=T(k.slice(6));return {l:t.t,sub:'学习主题',ic:'layers',c:'topic'}}
  if(k.startsWith('card:')){const c=CARDS.find(x=>x.id===k.slice(5));return {l:c.id,sub:c.front.replace(/[{}]/g,''),ic:'cards',c:'card'}}
  if(k.startsWith('key:')){const x=KEY[k.slice(4)];return {l:CAT[x.cat][0].split(' ')[0],sub:x.sum,ic:'star',c:'paper'}}
  if(k.startsWith('fig:')){return {l:'图 1',sub:'Pipeline',ic:'image',c:'paper'}}
  if(k.startsWith('note:')){return {l:'学习笔记',sub:'消息传递机制',ic:'pen',c:'doc'}}
  return _ent3(k)};
const _go3=goKey; goKey=function(k){const [t,id]=[k.split(':')[0],k.slice(k.indexOf(':')+1)];
  if(t==='key'||t==='fig'){openPanel('paper');render();setTimeout(()=>rdJump(t==='fig'?'fig-1':id),40);return}
  if(t==='topic'){S.lt.sel=id;S.ws='learning';openPanel('topics');render();return}
  if(t==='card'){S.lt.cq=id;S.ws='learning';openPanel('cards');render();return}
  if(t==='note'){S.ws='learning';openPanel('lnote');render();return}
  _go3(k)};
function clozeHtml(s,show){return esc(s).replace(/\{\{(.+?)\}\}/g,(_,a)=>show?`<mark class="clz on">${a}</mark>`:`<span class="clz">［　　　］</span>`)}
function cardFace(c,show){
  if(c.type==='cloze')return `<p class="cq">${clozeHtml(c.front,show)}</p>`;
  if(c.type==='fig')return `<p class="cq">${esc(c.front)}</p><div class="pipe mini2">${['点云','物体 / 边嵌入',show?'门控消息传递 × L':'？','节点 / 边分类','场景图'].map((x,i)=>`${i?'<span class="arr">→</span>':''}<div class="stage${i===2?' key':''}"><b>${x}</b></div>`).join('')}</div>${show?`<p class="ca">${esc(c.back)}</p>`:''}`;
  return `<p class="cq">${esc(c.front)}</p>${show?`<p class="ca">${esc(c.back)}</p>`:''}`}
PANEL_EXTRA.topics=()=>{const t=T(S.lt.sel);
  return `<div class="xcq"><div class="xwrap"><nav class="xnav open" aria-label="学习主题"><div class="kbh">${ic('layers',13)}学习主题<span class="num">${TOPICS.length}</span></div>
    ${TOPICS.map(x=>`<button class="tpi${x.id===S.lt.sel?' on':''}" data-act="ltSel" data-id="${x.id}"><span style="display:flex;justify-content:space-between;width:100%"><b>${x.t}</b><span class="small muted num">${x.mastery}%</span></span><span class="bar"><i style="width:${x.mastery}%;background:var(--teal)"></i></span><span class="small muted">${x.due} 张待复习 · ${x.cards} 张卡</span></button>`).join('')}
    <button class="btn" style="width:100%;margin-top:8px;border-style:dashed" data-act="toast" data-msg="原型：新建主题时写目标，学习教练给出大纲草稿，你确认后生效">${ic('plus',14)}新主题</button></nav>
   <article class="xmain"><div class="xdoc">
    <div class="xhead"><h2>${t.t}</h2><span class="pill2 bot">掌握 ${t.mastery}%</span><span class="xhact"><button class="btn primary sm2" data-act="ltGo" data-m="review">开始今日复习 · ${t.due} 张</button><button class="btn sm2" data-act="ltGo" data-m="quiz">小测</button></span></div>
    <section class="xorigin" style="background:var(--teal-soft)"><div class="small muted">学习目标</div><p>${t.goal}</p>${t.src.length?`<div class="lks"><span class="small muted">材料</span>${t.src.map(k=>lk(k,1)).join('')}</div>`:''}</section>
    <section><h3>大纲 <span class="small muted" style="font-weight:400">掌握度来自复习与小测结果</span></h3><ol class="lsn">${t.lessons.map(([n,st,m],i)=>`<li class="${i===t.cur?'cur':''}"><span class="lno num">${i+1}</span><span class="lt">${n}${i===t.cur?' <span class="small" style="color:var(--teal)">· 正在学</span>':''}</span><span class="lbar"><i style="width:${m}%"></i></span><span class="rst ${LST[st][1]}">${LST[st][0]}</span>${st==='todo'&&i===t.cur+1?`<button class="link" data-act="toast" data-msg="已请日程助手在明晚排 40 分钟学习「${n}」">排进日程</button>`:''}</li>`).join('')}</ol></section>
    <section><h3>这一节的卡片</h3><div class="lks">${CARDS.filter(c=>c.topic===t.id&&c.lesson===t.cur).map(c=>lk('card:'+c.id,1)).join('')||'<span class="small muted">还没有卡片</span>'}</div></section>
    <p class="small muted" style="margin:0">学习教练按大纲出题与讲解；论文里的重点、研究库的发现都可以「加入学习」变成这里的卡片。</p></div></article></div></div>`};
PANEL_EXTRA.lnote=()=>{const qs=[{q:'门控值是逐通道的，还是每条边一个标量？',a:'逐通道：每条边一个和消息同维的向量（论文式 2）。',by:'学习教练',card:'K-114'},{q:'和图注意力（GAT）里的注意力系数有什么区别？',a:'GAT 每条边一个标量并在邻居间归一化；门控逐通道、不归一化。',by:'学习教练',card:'K-201'},{q:'残差系数 α 怎么选？',a:'',by:'',card:''}];
  return `<div class="pad" style="max-width:720px"><div class="small muted" style="margin-bottom:8px">${lk('topic:t-3dsg')} 第 6 节 · 消息传递机制</div>
    <h2 style="margin:0 0 4px;font-size:22px">消息传递机制</h2><p class="small muted" style="margin:0 0 16px">昨天 22:10 编辑 · 3 段引用论文 · 4 张卡片</p>
    <p class="lpara">每个节点从邻居收集消息，聚合后更新自己的表示。在场景图里，节点是物体，边是物体之间的关系。</p>
    <h3 class="lh">边特征门控</h3>
    <div class="quote"><blockquote>We introduce edge-aware message passing, in which each message is scaled by a gate computed from the edge features.</blockquote><div class="kacts"><button data-act="goPaper" data-to="h-c1">${ic('target',13)}定位原文</button><button data-act="toast" data-msg="已从这段生成填空卡草稿">${ic('cards',13)}做成卡片</button></div></div>
    <p class="lpara">我的理解：门控决定每条边传多少信息，罕见关系的边不会被常见关系淹没。实验 ${lk('var:edge-pool/v2')} 就是这个想法。</p>
    <h3 class="lh">待弄懂 <span class="small muted" style="font-weight:400">${qs.filter(x=>x.a).length}/${qs.length} 已回答</span></h3>
    ${qs.map(x=>`<div class="lq${x.a?'':' open'}"><div class="lqq">${ic('help',15)}<b>${x.q}</b></div>${x.a?`<p>${x.a}<span class="small muted"> —— ${x.by}</span></p><div class="kacts">${lk('card:'+x.card)}<span class="small muted">已做成卡片</span></div>`:`<div class="kacts"><button data-act="askPick" data-q="${esc(x.q)}">${ic('ask',13)}问…</button><button data-act="toast" data-msg="已标记为自己会弄懂">自己查</button></div>`}</div>`).join('')}
    <h3 class="lh">从论文带过来的高亮</h3><div class="lks">${S.hlNotes.slice(0,3).map(n=>`<button class="lk lk-paper" data-act="goPaper" data-to="${n.at}">${ic('mark',13)}<span>${esc(n.quote.slice(0,30))}</span></button>`).join('')}</div></div>`};
PANEL_EXTRA.review=()=>{const lt=S.lt;
  const seg=`<div class="seg2">${[['review','复习'],['quiz','小测']].map(([k,l])=>`<button aria-pressed="${lt.mode===k}" data-act="ltMode" data-m="${k}">${l}</button>`).join('')}</div>`;
  if(lt.mode==='quiz'){const qz=[{q:'mR@50 比 R@50 更适合衡量什么？',o:['整体召回','尾部类别的召回','推理速度'],a:1,src:'card:K-101'},{q:'Edge-Aware 的门控是在哪一步起作用？',o:['点云编码','消息传递时缩放消息','最后的分类器'],a:1,src:'fig:fig-1'},{q:'v2 相对 v1 为什么常见谓词掉点更少？',o:['换了数据集','加了未门控的残差','降低了 batch'],a:1,src:'find:F-02'}];
    const ans=Object.keys(lt.quiz).length,right=Object.entries(lt.quiz).filter(([i,v])=>qz[i].a===v).length;
    return `<div class="pad rvw"><div class="rvh">${seg}<span class="small muted">学习教练按第 5–6 节出题 · 答错的题自动加入复习</span></div>
      ${qz.map((x,i)=>`<div class="qzq"><b>${i+1}. ${x.q}</b>${x.o.map((o,j)=>{const p=lt.quiz[i];const cls=p===undefined?'':j===x.a?'right':p===j?'wrong':'';return `<button class="opt ${cls}" data-act="ltQuiz" data-i="${i}" data-j="${j}" ${p!==undefined?'disabled':''}>${o}</button>`}).join('')}${lt.quiz[i]!==undefined?`<div class="lks"><span class="small muted">依据</span>${lk(x.src,1)}</div>`:''}</div>`).join('')}
      ${ans===qz.length?`<div class="rvsum"><b>${right}/${qz.length} 正确</b><span class="small muted">第 5–6 节掌握度已更新${right<qz.length?'，答错的题已加入明天的复习':''}</span></div>`:''}</div>`}
  const q=TODAY.filter(id=>!lt.rvDone.includes(id));
  if(!q.length)return `<div class="pad rvw"><div class="rvh">${seg}</div><div class="rvsum"><b>今天的 ${TODAY.length} 张已复习完</b><span class="small muted">记得率 ${Math.round(lt.rvDone.filter((_,i)=>true).length?83:0)}% · 下次复习：明天 5 张</span><button class="btn sm2" data-act="ltReset">再来一遍（演示）</button></div></div>`;
  const c=CARDS.find(x=>x.id===q[0]),t=T(c.topic);
  return `<div class="pad rvw"><div class="rvh">${seg}<span class="small muted num">今天 ${lt.rvDone.length}/${TODAY.length} · 预计还要 ${q.length*2} 分钟</span></div>
    <div class="bar"><i style="width:${lt.rvDone.length/TODAY.length*100}%;background:var(--teal)"></i></div>
    <div class="card fcard"><div class="fch"><span class="tag l">${t.t} · 第 ${c.lesson+1} 节</span><span class="small muted">${{qa:'问答',cloze:'填空',fig:'图示'}[c.type]} · ${c.state}</span></div>
      ${cardFace(c,lt.rvShow)}
      ${lt.rvShow?`<div class="rate4">${['忘了','困难','记得','简单'].map((l,i)=>`<button data-act="ltRate" data-i="${i}" class="${i===2?'good':''}"><span>${l}</span><small>${c.iv[i]}</small></button>`).join('')}</div>`:`<button class="btn dark" style="width:100%;height:42px" data-act="ltShow">显示答案 <kbd>空格</kbd></button>`}
      <div class="lks" style="margin-top:4px"><span class="small muted">来源</span>${lk(c.src,1)}<button class="link" style="margin-left:auto" data-act="toast" data-msg="原型：编辑这张卡">编辑</button><button class="link" data-act="toast" data-msg="已暂停这张卡">暂停</button></div></div>
    <p class="small muted" style="margin:0">间隔按记忆模型计算（FSRS），按钮下的时间是下次出现的时间。</p></div>`};
PANEL_EXTRA.cards=()=>{const lt=S.lt,q=lt.cq.toLowerCase();const list=CARDS.filter(c=>(lt.cf==='all'||c.topic===lt.cf)&&(!q||[c.id,c.front,c.back].join(' ').toLowerCase().includes(q)));
  return `<div class="pad" style="display:flex;flex-direction:column;gap:10px"><div class="rvh"><b>卡片库</b><span class="small muted">${CARDS.length} 张 · 每张都链回来源</span></div>
    <div style="display:flex;gap:8px;flex-wrap:wrap"><label class="xsearch" style="flex:1;min-width:200px">${ic('searchS',14)}<input id="cardQ" value="${esc(lt.cq)}" placeholder="搜卡片内容或编号" autocomplete="off"></label>
      <div class="seg2">${[['all','全部'],...TOPICS.map(t=>[t.id,t.t.slice(0,4)])].map(([k,l])=>`<button aria-pressed="${lt.cf===k}" data-act="ltCf" data-f="${k}">${l}</button>`).join('')}</div></div>
    <div id="cardList">${list.map(c=>`<div class="crow"><span class="kbid">${c.id}</span><span class="crt">${clozeHtml(c.front,true)}</span><span class="pill2">${{qa:'问答',cloze:'填空',fig:'图示'}[c.type]}</span>${lk(c.src)}<span class="small muted num">${c.due}</span></div>`).join('')||'<p class="small muted">没有匹配的卡片。</p>'}</div></div>`};
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const lt=S.lt;
  switch(b.dataset.act){
    case 'ltSel':lt.sel=b.dataset.id;renderMain();break;
    case 'ltGo':lt.mode=b.dataset.m;if(S.ws!=='learning')S.ws='learning';openPanel('review');render();break;
    case 'ltMode':lt.mode=b.dataset.m;renderMain();break;
    case 'ltShow':lt.rvShow=true;renderMain();break;
    case 'ltRate':{const id=TODAY.filter(x=>!lt.rvDone.includes(x))[0];lt.rvDone.push(id);lt.rvShow=false;S.pos=Math.min(12,S.pos+1);renderMain();break}
    case 'ltReset':lt.rvDone=[];lt.quiz={};renderMain();break;
    case 'ltQuiz':lt.quiz[b.dataset.i]=+b.dataset.j;renderMain();break;
    case 'ltCf':lt.cf=b.dataset.f;renderMain();break;
    case 'toLearn':{const k=KEY[b.dataset.id];const nid='K-'+(300+CARDS.length);CARDS.push({id:nid,type:k.en?'cloze':'qa',topic:'t-3dsg',lesson:5,front:k.en?k.en.replace(/(\b\w{6,}\b)/,'{{$1}}'):k.sum,back:k.sum,src:'key:'+k.id,due:'今天',state:'新卡',iv:['1 分钟','10 分钟','1 天','3 天']});
      toast(`已生成卡片 ${nid}，放进「3D 场景图基础 · 第 6 节」`);break}
  }});
document.addEventListener('keydown',e=>{if(e.key===' '&&!e.target.closest('input,textarea,select,button')&&document.querySelector('[data-act=ltShow]')){e.preventDefault();S.lt.rvShow=true;renderMain()}});
document.addEventListener('input',e=>{if(e.target.id==='cardQ'){S.lt.cq=e.target.value;const host=document.getElementById('cardList');const tmp=document.createElement('div');tmp.innerHTML=PANEL_EXTRA.cards();host.innerHTML=tmp.querySelector('#cardList').innerHTML}});

/* ---------- 批注（Word / PDF 式编号批注）与就地问答弹窗 ---------- */
P.comment='<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/><path d="M8 9h8M8 13h5"/>';
S.cm=[
 {id:'c1',pid:'s-1-p2',quote:'we change only the aggregation step',text:'只改聚合这一步，和我们 edge-pool 的思路一致，相关工作里可以强调。',who:'你',time:'昨天 22:16',replies:[{who:'研究伙伴',text:'§2 也明确说不重采样数据，已记为核验 C-02。',time:'今天 09:12'}]},
 {id:'c2',pid:'fig-1',quote:'图 1',text:'第三步就是 edge-pool v2 改的地方，组会用这张图讲。',who:'你',time:'今天 10:03',replies:[]},
 {id:'c3',pid:'s-4-3-p1',quote:'costs 0.9 R@50',text:'和我们 v1 → v2 的观察一致（F-02）。',who:'你',time:'今天 10:20',replies:[]}];
S.cmEdit=null;S.cmReply=null;
function cmOrder(){const o=[];PAPER.forEach(s=>{s.paras.forEach((_,i)=>{o.push(`${s.id}-p${i+1}`);if(s.eq&&i===0)o.push('h-m2')});if(s.fig)o.push('fig-1');if(s.tab)o.push('tab-1')});return o}
function cmSorted(){const o=cmOrder();return [...S.cm].sort((a,b)=>o.indexOf(a.pid)-o.indexOf(b.pid))}
const cmNum=id=>cmSorted().findIndex(c=>c.id===id)+1;
function cmMark(html,pid){S.cm.filter(c=>c.pid===pid).forEach(c=>{const q=esc(c.quote),n=cmNum(c.id),sup=`<sup class="cmn" data-cm="${c.id}" data-act="cmFocus" data-id="${c.id}" title="批注 ${n}">${n}</sup>`;
  const i=html.indexOf(q);html=i>=0?html.slice(0,i)+`<mark class="cmk" data-cm="${c.id}">${q}</mark>`+sup+html.slice(i+q.length):html+sup});return html}
function cmCard(c){const n=cmNum(c.id),ed=S.cmEdit===c.id;
  return `<div class="cmc" id="cm-${c.id}" data-cm="${c.id}"><div class="cmh"><span class="cmb">${n}</span><b>${esc(c.who)}</b><span class="small muted">${c.time}</span>
    <span class="cmtools"><button class="iconbtn sm" data-act="cmEdit" data-id="${c.id}" aria-label="编辑批注 ${n}">${ic('pen',13)}</button><button class="iconbtn sm" data-act="cmDel" data-id="${c.id}" aria-label="删除批注 ${n}">${ic('x',13)}</button></span></div>
    ${ed?`<label class="sr-only" for="cmTa-${c.id}">批注 ${n}</label><textarea id="cmTa-${c.id}" class="cmta" rows="3" placeholder="写批注…">${esc(c.text)}</textarea><div class="cmbtn"><button class="btn sm2" data-act="cmCancel" data-id="${c.id}">取消</button><button class="btn primary sm2" data-act="cmSave" data-id="${c.id}">保存</button></div>`
      :`<p class="cmt">${esc(c.text)}</p>`}
    ${c.replies.map(r=>`<div class="cmr"><b>${esc(r.who)}</b> <span class="small muted">${r.time}</span><p>${esc(r.text)}</p></div>`).join('')}
    ${S.cmReply===c.id?`<form class="cmrf" data-cmreply="${c.id}"><label class="sr-only" for="cmRp-${c.id}">回复</label><input id="cmRp-${c.id}" class="field" placeholder="回复，或 @研究伙伴 请它回答"><button class="btn sm2" type="submit">回复</button></form>`:ed?'':`<button class="link cmrb" data-act="cmReplyOpen" data-id="${c.id}">回复</button>`}</div>`}
function cmSide(pid){const cs=cmSorted().filter(c=>c.pid===pid);return cs.length?`<aside class="cmside" aria-label="批注">${cs.map(cmCard).join('')}</aside>`:''}
function cmFigBadges(pid){return cmSorted().filter(c=>c.pid===pid).map(c=>`<button class="figcm" data-cm="${c.id}" data-act="cmFocus" data-id="${c.id}" aria-label="批注 ${cmNum(c.id)}">${cmNum(c.id)}</button>`).join('')}
const _pf=pipeFig,_tb=tabBlock,_eq=eqBlock;
const figWrap=(h,pid)=>{const x=h.replace(/(<figure class="pfig" id="[^"]+">|<div class="peq[^>]*>)/,`$1<span class="figbadges">${cmFigBadges(pid)}</span><button class="figcmadd" data-act="cmAddFig" data-pid="${pid}">${ic('comment',14)}批注</button>`);const i=x.lastIndexOf('</');return x.slice(0,i)+cmSide(pid)+x.slice(i)};
pipeFig=()=>{const h=_pf();return figWrap(h,'fig-1')};
tabBlock=()=>{const h=_tb();return figWrap(h,'tab-1')};
function notesSide(){const cs=cmSorted();return (cs.length?cs.map(c=>`<button class="nitem" data-act="cmFocus" data-id="${c.id}" style="text-align:left;width:100%"><span style="display:flex;gap:6px;align-items:center"><span class="cmb">${cmNum(c.id)}</span><span class="nq" style="margin:0;flex:1">${esc(c.quote)}</span></span><span>${esc(c.text)}</span><span class="small muted">${esc(c.who)} · ${c.time}${c.replies.length?` · ${c.replies.length} 条回复`:''}</span></button>`).join(''):'<p class="small muted" style="margin:8px">还没有批注。选中文字或在图表上点「批注」。</p>')
  +(S.hlNotes.length?`<div class="kbh" style="padding:12px 4px 4px">${ic('mark',13)}高亮<span class="num">${S.hlNotes.length}</span></div>`+S.hlNotes.map(n=>`<button class="nitem" data-act="rdJump" data-to="${n.at}" style="text-align:left;width:100%"><span class="nq">${esc(n.quote)}</span><span class="small muted">${n.time}</span></button>`).join(''):'')}
function addCm(pid,quote,text){const id=uid();S.cm.push({id,pid,quote:quote.slice(0,120),text:text||'',who:'你',time:'刚刚',replies:[]});S.cmEdit=text?null:id;S.rd.side=true;S.rd.stab='notes';renderMain();
  setTimeout(()=>{rdJump('cm-'+id);const ta=document.getElementById('cmTa-'+id);if(ta)ta.focus()},30);return id}
/* 就地问答弹窗 */
let ans=null;
const BOTN={rp:'研究伙伴',ex:'实验员',cd:'代码助手',xm:'小墨'};
function answerFor(q,bot){const t=q.toLowerCase();
  if(bot==='ex')return ['对照我们的实验：edge-pool-v2 第 34 轮尾部 mR@50 14.14，比基线高 4.43；去掉残差的 v1 常见谓词掉 0.9，和这里的说法一致。',['var:edge-pool/v2','find:F-02']];
  if(bot==='cd')return ['在我们的代码里对应 models/gnn.py 的 message()：先算 g = sigmoid(gate(e_ij))，再 g * m + res_scale * m。',['file:models/gnn.py','var:edge-pool/v2']];
  if(t.includes('图 1')||t.includes('pipeline'))return ['这张图是整体流程：点云 → 物体与边嵌入 → 若干层门控消息传递 → 分类。论文唯一的改动在第三步：消息乘以由边特征算出的门控，再加残差。',['key:h-m1','key:h-m3']];
  if(t.includes('gate')||t.includes('门控')||t.includes('aggregation'))return ['意思是只改「怎么合并邻居消息」：每条边先算一个和消息同维的门控向量，按通道缩放消息。罕见关系因此不会被常见关系的消息盖过，不需要重采样数据。',['key:h-c1','key:h-k2']];
  return ['这句在说：罕见关系不是模型看不到，而是在聚合时被高频关系的消息淹没。作者因此只改聚合方式，用边特征给每条消息加权。依据见 §1 ¶1 和 §4.3。',['key:h-k1','key:h-o3']]}
function openAnswer(rect,quote,pid){ans={rect,quote,pid,bot:'rp',qa:[{q:'这里是什么意思？',a:null,src:[]}]};renderAns();setTimeout(()=>fillAns(),450)}
function fillAns(){if(!ans)return;const last=ans.qa[ans.qa.length-1];if(last.a)return;const [a,src]=answerFor(ans.quote+' '+last.q,ans.bot);last.a=a;last.src=src;renderAns()}
function renderAns(){let d=document.getElementById('askans');if(!ans){d&&d.remove();return}
  if(!d){d=document.createElement('div');d.id='askans';d.setAttribute('role','dialog');d.setAttribute('aria-label','问答');document.body.appendChild(d)}
  const q=ans.quote.length>160?ans.quote.slice(0,160)+'…':ans.quote;
  d.innerHTML=`<div class="ansh"><span class="small muted">问</span><label class="sr-only" for="ansBot">回答者</label><select id="ansBot" class="ansbot">${Object.entries(BOTN).map(([k,n])=>`<option value="${k}" ${ans.bot===k?'selected':''}>${n}</option>`).join('')}</select>
      <span class="small muted" style="flex:1">只在这里回答，不写进对话</span><button class="iconbtn sm" data-act="ansClose" aria-label="关闭">${ic('x',14)}</button></div>
    <blockquote class="ansq">${esc(q)}</blockquote>
    <div class="ansb">${ans.qa.map(x=>`<div class="mine" style="align-self:flex-end">${esc(x.q)}</div>${x.a?`<div class="ansa"><p>${esc(x.a)}</p><div class="lks">${x.src.map(k=>lk(k)).join('')}</div></div>`:`<div class="ansa muted"><span class="dotpulse"></span> ${BOTN[ans.bot]}正在看这段…</div>`}`).join('')}</div>
    <form class="ansf" id="ansForm"><label class="sr-only" for="ansIn">追问</label><input id="ansIn" class="field" placeholder="追问…" autocomplete="off"><button class="send" type="submit" aria-label="追问">${ic('up',15,2)}</button></form>
    <div class="ansact"><button class="btn sm2" data-act="ansToCm">${ic('comment',14)}存为批注</button><button class="btn sm2" data-act="ansToCard">${ic('cards',14)}做成卡片</button><button class="btn sm2" data-act="ansToChat">${ic('chat',14)}发到对话…</button></div>`;
  const w=Math.min(400,innerWidth-16);d.style.width=w+'px';const h=d.offsetHeight,r=ans.rect;
  d.style.left=Math.max(8,Math.min(innerWidth-w-8,r.left))+'px';d.style.top=(r.bottom+8+h<innerHeight?r.bottom+8:Math.max(8,r.top-h-8))+'px';
  const b=d.querySelector('.ansb');b.scrollTop=b.scrollHeight}
function openAnswerFrom(b){const pid=b.dataset.pid||b.dataset.para||b.dataset.fig||(b.dataset.key&&document.getElementById(b.dataset.key)?.closest('.pp')?.id)||'';
  openAnswer(b.getBoundingClientRect(),quoteOf(b),pid);document.getElementById('selpop')?.remove()}
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;
  switch(b.dataset.act){
    case 'cmFocus':{const id=b.dataset.id;if(b.closest('.slist'));setTimeout(()=>{const card=document.getElementById('cm-'+id);rdJump(card&&card.offsetParent?'cm-'+id:id)},0);break}
    case 'cmEdit':S.cmEdit=b.dataset.id;renderMain();setTimeout(()=>document.getElementById('cmTa-'+b.dataset.id)?.focus(),20);break;
    case 'cmCancel':{const c=S.cm.find(x=>x.id===b.dataset.id);S.cmEdit=null;if(c&&!c.text)S.cm=S.cm.filter(x=>x!==c);renderMain();break}
    case 'cmSave':{const c=S.cm.find(x=>x.id===b.dataset.id);c.text=document.getElementById('cmTa-'+c.id).value.trim()||'（空批注）';S.cmEdit=null;renderMain();toast('批注 '+cmNum(c.id)+' 已保存');break}
    case 'cmDel':{const n=cmNum(b.dataset.id);S.cm=S.cm.filter(x=>x.id!==b.dataset.id);renderMain();toast('已删除批注 '+n+'，其余批注已重新编号');break}
    case 'cmReplyOpen':S.cmReply=b.dataset.id;renderMain();setTimeout(()=>document.getElementById('cmRp-'+b.dataset.id)?.focus(),20);break;
    case 'cmAddP':{const el=document.getElementById(b.dataset.pid);addCm(b.dataset.pid,(el?el.querySelector('.en').textContent:'').trim().split(/\s+/).slice(0,5).join(' '),'');break}
    case 'cmAddFig':{const f=FIGS.find(x=>x.id===b.dataset.pid);addCm(b.dataset.pid,f?f.n:'图表','');break}
    case 'selCm':{const p=document.getElementById('selpop');const t=String(getSelection()).trim();p&&p.remove();addCm(b.dataset.pid,t,'');break}
    case 'ansClose':ans=null;renderAns();break;
    case 'ansToCm':{if(!ans)return;const last=[...ans.qa].reverse().find(x=>x.a);const pid=ans.pid||'s-abs-p1';const id=addCm(pid,ans.quote.split(/\s+/).slice(0,6).join(' '),(last?BOTN[ans.bot]+'：'+last.a:''));ans=null;renderAns();toast('已存为批注 '+cmNum(id));break}
    case 'ansToCard':toast('已从这次问答生成复习卡草稿（学习 › 待确认）');break;
    case 'ansToChat':{if(!ans)return;const r=document.getElementById('askans').getBoundingClientRect();openAsk(r.left,r.bottom-200,ans.quote,'段');break}
  }});
document.addEventListener('change',e=>{if(e.target.id==='ansBot'&&ans){ans.bot=e.target.value;ans.qa.push({q:'换'+BOTN[ans.bot]+'来回答',a:null,src:[]});renderAns();setTimeout(fillAns,450)}});
document.addEventListener('submit',e=>{
  if(e.target.id==='ansForm'){e.preventDefault();const v=document.getElementById('ansIn').value.trim();if(!v||!ans)return;ans.qa.push({q:v,a:null,src:[]});renderAns();setTimeout(fillAns,450);return}
  const rid=e.target.dataset&&e.target.dataset.cmreply;if(rid){e.preventDefault();const c=S.cm.find(x=>x.id===rid);const v=document.getElementById('cmRp-'+rid).value.trim();if(v){c.replies.push({who:'你',text:v,time:'刚刚'});if(/@研究伙伴/.test(v))setTimeout(()=>{c.replies.push({who:'研究伙伴',text:'（原型）收到，会在这里回复并附上原文锚点。',time:'刚刚'});renderMain()},500)}S.cmReply=null;renderMain()}});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&ans&&!document.getElementById('askpop')){ans=null;renderAns()}});
document.addEventListener('mouseover',e=>{const el=e.target.closest&&e.target.closest('[data-cm]');document.querySelectorAll('[data-cm].on').forEach(x=>{if(!el||x.dataset.cm!==el.dataset.cm)x.classList.remove('on')});if(el)document.querySelectorAll(`[data-cm="${el.dataset.cm}"]`).forEach(x=>x.classList.add('on'))});
/* 选区操作条：问 / 批注 / 高亮 / 做成复习卡 */
document.addEventListener('mouseup',e=>{if(!e.target.closest('.paper2'))return;setTimeout(()=>{const p=document.getElementById('selpop');if(!p)return;const sel=getSelection();if(!sel.rangeCount)return;
  const node=sel.anchorNode&&(sel.anchorNode.nodeType===1?sel.anchorNode:sel.anchorNode.parentElement);const blk=node&&node.closest('.pp,.pfig,.peq');const pid=blk?blk.id:'';const t=String(sel).trim();
  p.innerHTML=`<button class="primary" data-act="askPick" data-q="${esc(t)}" data-pid="${pid}">${ic('ask',14)}问</button><button data-act="selCm" data-pid="${pid}">${ic('comment',14)}批注</button><button data-act="selHl">高亮</button><button data-act="toast" data-msg="已生成复习卡草稿，放进「3D 场景图基础」">做成复习卡</button>`},0)});

/* ---------- 学习空间（移植自线上「学习」工作面，并加改进） ---------- */
P.speaker='<path d="M11 5 6 9H2v6h4l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14"/>';
P.upload='<path d="M12 15V3M7 8l5-5 5 5"/><path d="M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4"/>';
P.repeat='<path d="m17 2 4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14M7 22l-4-4 4-4"/><path d="M21 13v1a4 4 0 0 1-4 4H3"/>';
P.mic='<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 17v5"/>';
P.network='<circle cx="12" cy="5" r="2"/><circle cx="5" cy="19" r="2"/><circle cx="19" cy="19" r="2"/><path d="M12 7v4M12 11l-6 6M12 11l6 6"/>';
P.globe='<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>';
P.play='<path d="m7 4 13 8-13 8z"/>'; P.pause2='<rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/>';
P.sliders='<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>';
P.zin='<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5M8 11h6M11 8v6"/>'; P.zout='<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5M8 11h6"/>'; P.fit='<path d="M4 9V5a1 1 0 0 1 1-1h4M15 4h4a1 1 0 0 1 1 1v4M20 15v4a1 1 0 0 1-1 1h-4M9 20H5a1 1 0 0 1-1-1v-4"/>';
P.link2='<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/>';
const LT=['前置','因果','组成','类比','对立','举例'];
const LTC={'前置':'--accent','因果':'--amber','组成':'--teal','类比':'--violet','对立':'--rose','举例':'--ok'};
/* 课程数据 */
const COURSES={
 mysql:{id:'mysql',title:'MySQL 八股',cover:'把 MySQL 八股讲成一张网',desc:'索引、事务、日志：每道题都挂到磁盘、有序和日志这几块旧知识上',total:14,
  known:[['k1','有序数组二分'],['k2','二叉搜索树'],['k3','哈希表'],['k4','磁盘 IO 与页'],['k5','事务 ACID'],['k6','日志先行'],['k7','锁']],
  trunk:[['bpt','B+ 树索引','多叉、矮胖、叶子有序并串成链表'],['clu','聚簇索引','主键索引的叶子存整行'],['sec','二级索引','叶子只存索引列和主键'],['mvcc','MVCC','读旧版本，读写不互相阻塞'],['iso','隔离级别','读未提交、读已提交、可重复读、串行化'],['redo','redo log','物理日志，保证崩溃后不丢已提交的数据']],
  more:[['back','回表'],['cover','覆盖索引'],['prefix','最左前缀'],['undo','undo log'],['binlog','binlog'],['2pc','两阶段提交'],['gap','间隙锁'],['phantom','幻读']],
  links0:[['k1','k2','类比','二叉搜索树把二分变成了树','ok'],['k5','k6','因果','持久性靠先写日志','ok'],['k5','k7','因果','隔离性靠锁','ok']],
  chapters:[['B+ 树索引：一次查询只读 3 页','约 8 分钟 · 3 个图解 · 10 个知识点，4 个已接入','定稿',0.35,['bpt-d','back-d','prefix-d']],['聚簇索引','','大纲',0,[]],['二级索引','','大纲',0,[]],['MVCC','','大纲',0,[]],['隔离级别','','大纲',0,[]],['redo log','','大纲',0,[]]],
  notes:[['回表到底多了什么','12 月 15 日 · 复习笔记 · 提到 4 个知识点','公开'],['redo 和 binlog 别混','12 月 13 日 · 阅读笔记 · 提到 3 个知识点','仅自己']],
  materials:[['md','MySQL 面试题整理.md']],
  feyn:[{q:'为什么 InnoDB 用 B+ 树而不用哈希？',pre:'B+ 树是有序的，可以做范围查询，哈希不行。树高很低所以查得快。',chain:[['数据在磁盘上，按页读，一次 IO 很贵',/磁盘|IO|页/,'k4'],['B+ 树多叉、矮胖，一层一次 IO，层数少',/多叉|矮|层数|树高/,'bpt'],['叶子有序，并用链表串起来',/有序|链表/,'bpt'],['所以支持范围查询和排序',/范围|排序/,'bpt'],['哈希只能等值查',/等值/,'k3']],ans30:'数据在磁盘上按页读，一次 IO 很贵；B+ 树多叉矮胖，一层一次 IO，三层能放两千万行；叶子有序串成链表，能做范围查询和排序，哈希只能等值查。'},
        {q:'什么是回表？',pre:'用二级索引查到以后还要再查一次。',chain:[['二级索引叶子只存索引列和主键',/二级|主键/,'sec'],['拿主键再去聚簇索引查',/聚簇|再查|主键索引/,'clu'],['聚簇索引叶子存整行',/整行/,'clu'],['要的列都在索引里就不用回表：覆盖索引',/覆盖/,'cover']],ans30:'二级索引的叶子只存索引列和主键，查到后要拿主键回聚簇索引取整行，这就是回表；如果要的列都在二级索引里，就是覆盖索引，不用回表。'}],
  hook:{src:'MySQL 面试题整理.md',text:'InnoDB 用 B+ 树组织索引：主键索引（聚簇索引）的叶子存整行，二级索引的叶子只存主键，查到后需要回表；若查询列都在索引中则为覆盖索引。联合索引遵循最左前缀原则。事务的隔离通过 MVCC 实现，旧版本保存在 undo log 中；持久性依靠 redo log（WAL），并通过与 binlog 的两阶段提交保持一致。可重复读级别下，当前读借助间隙锁防止幻读。',
   auto:10,sugg:[['k1','prefix','类比','像按（姓，名）排好的电话簿，只知道名找不到'],['k2','bpt','类比','B+ 树是多叉、矮胖的搜索树'],['k4','bpt','因果','一个节点一页，树高 3～4 层，IO 次数少'],['k3','bpt','对立','哈希只能等值查，B+ 树能范围查和排序'],['k4','redo','因果','顺序写日志比随机写数据页快']],
   ask:['bpt','k2','对立','「B+ 树」和你已经懂的「二叉搜索树」最大的不同是什么？用你自己的话写一句。']},
  revSugg:['k3','对立','哈希只能等值查，B+ 树能范围查和排序']},
 sg:{id:'sg',title:'3D 场景图入门',cover:'从读懂 3DSSG 论文开始',desc:'研究库的领域文档和 Edge-Aware 论文自动整理成的入门课，挂到你已懂的图神经网络和检索指标上',total:12,research:true,
  known:[['g1','图神经网络'],['g2','注意力机制'],['g3','召回率'],['g4','点云'],['g5','类别不平衡']],
  trunk:[['task','场景图预测任务','点云 → 物体 + 关系三元组'],['mp','消息传递','节点从邻居收集消息再更新'],['mrk','mR@K','先按谓词算召回再平均'],['tail','长尾谓词','样本少的关系类别'],['gate','边特征门控','用边特征给消息加权'],['ds','3DSSG 数据集','160 物体类 · 26 谓词']],
  more:[['res','残差通路'],['rk','R@K'],['pn','PointNet'],['vl','多模态辅助训练'],['rw','重加权'],['rs','重采样']],
  links0:[['g1','mp','组成','GNN 的核心就是消息传递','ok'],['g3','mrk','类比','mR@K 是按类平均的召回','ok'],['g5','tail','因果','类别不平衡导致尾部谓词难学','ok'],['g2','gate','类比','门控像不归一化的注意力','pending'],['mp','gate','组成','门控作用在消息上','ok']],
  chapters:[['场景图预测任务','约 6 分钟 · 来自 D-01、D-04','定稿',1,[]],['消息传递与门控','约 9 分钟 · 来自论文 §3','定稿',0.6,['bpt-d']],['评价指标 mR@K','约 5 分钟 · 来自 D-04','草稿',0,[]],['长尾问题与做法','来自 D-03、F-01','大纲',0,[]]],
  notes:[['门控和 GAT 的区别','12 月 17 日 · 学习笔记 · 提到 3 个知识点','仅自己']],
  materials:[['doc','D-01 3DSSG 发展脉络'],['doc','D-03 方法范式'],['doc','D-04 数据集先验'],['paper','Edge-Aware Message Passing']],
  feyn:[{q:'为什么尾部谓词难提升？',pre:'尾部谓词样本少，模型学不好。',chain:[['尾部谓词样本少',/样本少|少/,'tail'],['消息聚合时被高频关系淹没',/聚合|淹没|高频/,'mp'],['门控按边缩放消息，保住罕见关系的信号',/门控|缩放/,'gate'],['不需要重采样数据',/重采样|不需要/,'rs']],ans30:'尾部谓词样本少，消息聚合时被高频关系淹没；用边特征算门控，按边缩放消息，罕见关系就能保住信号，不需要重采样。'}],
  hook:{src:'Edge-Aware Message Passing（论文重点 14 条）',text:'研究目标：提升尾部谓词召回且不损失常见谓词。贡献：边感知门控、残差通路、按频率分桶的评估。方法：点云 → 物体 / 边嵌入 → L 层门控消息传递 → 分类。现象：尾部 mR@50 +4.4，去掉残差常见 R@50 掉 0.9。',
   auto:6,sugg:[['g2','gate','对立','注意力在邻居间归一化，门控不归一化'],['mp','res','组成','残差保留未门控的消息'],['tail','gate','因果','门控让罕见关系保住信号']],ask:['gate','g2','对立','「边特征门控」和你懂的「注意力机制」最大的不同是什么？']},
  revSugg:['g2','对立','注意力在邻居间归一化，门控不归一化']},
 tf:{id:'tf',title:'Transformer',cover:'从注意力到 Transformer',desc:'把自注意力挂到你懂的加权平均和矩阵乘法上',total:13,known:[['t1','加权平均'],['t2','矩阵乘法'],['t3','softmax']],trunk:[['att','自注意力','每个词元按相关度取别人的信息']],more:[],links0:[['t1','att','类比','注意力就是按相关度加权平均','ok']],chapters:[['注意力是什么','','大纲',0,[]]],notes:[],materials:[],feyn:[],hook:null,revSugg:null}
};
S.lc='mysql';
const KMS={};
function km(){const c=COURSES[S.lc];if(!KMS[c.id])KMS[c.id]={mode:'feynman',joined:c.id==='mysql'?['bpt']:c.id==='sg'?['task','mp','mrk','tail','gate']:[],trunkSet:false,links:c.links0.map(([a,b,t,x,s])=>({a,b,t,x,s,mine:false})),unknown:[],filter:'all',zoom:1,sel:null,
  fq:0,ftext:null,fres:null,broken:[],iq:0,ians:'',istage:0,hookDone:false,hookDec:{},rv:{to:null,type:null,text:''},chap:null,player:null};return KMS[c.id]}
function nodeName(id){const c=COURSES[S.lc];const all=[...c.known,...c.trunk,...c.more];const n=all.find(x=>x[0]===id);return n?n[1]:id}
const isKnown=id=>COURSES[S.lc].known.some(k=>k[0]===id), isTrunk=id=>COURSES[S.lc].trunk.some(k=>k[0]===id);
function angles(id){const k=km();return [...new Set(k.links.filter(l=>l.a===id||l.b===id).map(l=>l.t))]}
function kstats(){const c=COURSES[S.lc],k=km();const j=k.joined;const linkN=k.links.length;const avg=j.length?(j.reduce((s,id)=>s+angles(id).length,0)/j.length):0;const iso=j.filter(id=>!k.links.some(l=>l.a===id||l.b===id));return {j:j.length,total:c.total,linkN,avg,iso}}
/* 左栏与顶栏 */
function learnNav(){const st=Object.values(COURSES).map(c=>{const prev=S.lc;S.lc=c.id;const s=kstats();S.lc=prev;return [c,s]});const k=km(),s=kstats();
  const ring=p=>`<svg width="30" height="30" viewBox="0 0 36 36" aria-hidden="true"><circle cx="18" cy="18" r="15" fill="none" stroke="var(--line)" stroke-width="4"/><circle cx="18" cy="18" r="15" fill="none" stroke="var(--teal)" stroke-width="4" stroke-dasharray="${(94.2*p).toFixed(1)} 94.2" transform="rotate(-90 18 18)" stroke-linecap="round"/></svg>`;
  return `<div class="sec-label"><span>今天</span></div><div class="ltoday">
    <button data-act="kmMode" data-m="review">${ic('repeat',15)}<span>复习到期</span><em>${Math.max(1,s.iso.length)}</em></button>
    <button data-act="kmMode" data-m="hook">${ic('link2',15)}<span>待确认的联系</span><em>${COURSES[S.lc].hook&&!k.hookDone?COURSES[S.lc].hook.sugg.length:k.links.filter(l=>l.s==='pending').length}</em></button>
    <button data-act="kmIso">${ic('target',15)}<span>孤立的点</span><em class="${s.iso.length?'warn':''}">${s.iso.length}</em></button>
    <button data-act="kmMode" data-m="feynman">${ic('mic',15)}<span>费曼断口</span><em class="${k.broken.length?'bad':''}">${k.broken.length}</em></button></div>
   <div class="sec-label"><span>课程</span><button data-act="toast" data-msg="原型：新建课程时选材料（文档、论文、笔记），学习教练给出主干大纲">+ 新建</button></div>
   <div class="lcourses">${st.map(([c,x])=>`<button class="lcourse" aria-current="${S.lc===c.id}" data-act="lcSel" data-id="${c.id}">${ring(x.j/c.total)}<span><b>${c.title}</b><span class="small muted">${x.j}/${c.total} · ${x.linkN} 条联系${c.research?' · 来自研究库':''}</span></span></button>`).join('')}</div>
   <div class="sec-label"><span>材料</span></div><div class="lmats">${COURSES[S.lc].materials.map(([t,n])=>`<button class="src2" data-act="${t==='paper'?'goPaper':t==='doc'?'go':'toast'}" data-k="doc:${n.split(' ')[0]}" data-msg="原型：打开 ${n}">${ic(t==='paper'?'book':t==='doc'?'books':'doc2',14)}<span>${n}</span></button>`).join('')||'<span class="small muted" style="padding:0 16px">还没有材料</span>'}</div>`}
function learnTop(){return `<select class="chip laysel" aria-label="切换课程" data-act="lcSelect">${Object.values(COURSES).map(c=>`<option value="${c.id}" ${S.lc===c.id?'selected':''}>${c.title}</option>`).join('')}</select>
  <button class="iconbtn" data-act="toast" data-msg="朗读：读出当前章节或图解字幕" aria-label="朗读">${ic('speaker',16)}</button>
  <button class="chip" data-act="toast" data-msg="原型：导入 Markdown、PDF、网页或研究库文档作为材料，之后在「挂接」里抽取">${ic('upload',14)}导入</button>
  <button class="chip" data-act="kmMode" data-m="review">${ic('repeat',14)}复习</button>`}
/* 图解：SVG */
const DIAG=[
 {id:'bpt-d',t:'B+ 树：等值查找和范围扫描',kind:'交互实验',steps:4,params:2,desc:'为什么一张上千万行的表，按主键查一行只要几毫秒？关键不在比较有多快，而在读了几次磁盘。拖动要查的 id，看路径怎么走。',tags:['B+ 树索引','磁盘 IO 与页','哈希表'],nodes:['bpt','k4','k3']},
 {id:'back-d',t:'回表：二级索引只给你主键',kind:'流程动画',steps:4,params:1,desc:'用普通索引查询时，经常要「多查一次」。这多出来的一次叫回表，也是很多慢查询的来源。',tags:['回表','二级索引','聚簇索引','覆盖索引'],nodes:['back','sec','clu']},
 {id:'mvcc-d',t:'MVCC：顺着版本链找能看的那一版',kind:'交互实验',steps:4,params:1,desc:'MVCC 让读和写互不阻塞：写的人改新版本，读的人顺着版本链找一个「对自己可见」的旧版本。',tags:['MVCC','undo log','隔离级别'],nodes:['mvcc','undo','iso']},
 {id:'2pc-d',t:'两阶段提交：崩在哪一步会怎样',kind:'时序图',steps:5,params:1,desc:'一次更新要写 redo log 和 binlog 两份日志，两份必须一致，否则主从对不上。两阶段提交就是为此设计的。',tags:['两阶段提交','redo log','binlog'],nodes:['2pc','redo','binlog']},
 {id:'ph-d',t:'幻读和间隙锁',kind:'时序图',steps:4,params:1,desc:'同一个范围查询前后两次读到的行数不一样。InnoDB 在可重复读下用间隙锁来防止它。',tags:['幻读','间隙锁','隔离级别'],nodes:['phantom','gap','iso']},
 {id:'prefix-d',t:'最左前缀：电话簿只按姓排',kind:'交互实验',steps:3,params:1,desc:'联合索引 (a, b) 是一个按 (a, b) 排好序的索引。理解了它怎么排序，就能理解为什么要满足最左前缀。',tags:['最左前缀','B+ 树索引','有序数组二分'],nodes:['prefix','bpt','k1']}];
const LEAVES=[[1,3,5],[6,8,9],[10,13,15],[16,18,19],[20,23,25],[26,28,30]];
function bptState(id,range,step){const ci=id<10?0:id<20?1:2;const li=LEAVES.findIndex(l=>id<=l[2])===-1?5:LEAVES.findIndex(l=>id<=l[2]);
  const hot={root:step>=0,mid:step>=1?ci:-1,leaf:step>=2?li:-1,scan:[]};let pages=Math.min(step+1,3);
  if(range&&step>=3){for(let i=li;i<6;i++){if(LEAVES[i][0]>id+10)break;hot.scan.push(i)}pages=3+hot.scan.length-1}
  const cap=['等值查找：从根开始比较，每往下一层读一页。',`在第二层比较 ${id} 落在哪个区间，再读一页。`,`到叶子页，命中 ${LEAVES[li].includes(id)?id:'（没有这个键）'}。一共读了 3 页。`,range?`范围查询：找到起点后，顺着叶子之间的链表往右走，不用回到根。`:'等值查询到此结束。哈希索引也能做到这一步。'][Math.min(step,3)];
  return {ci,li,hot,pages,cap}}
function bptSvg(id=15,range=true,step=3,small=false){const s=bptState(id,range,step),h=s.hot;
  const box=(x,y,w,keys,on,hit)=>`<g><rect x="${x}" y="${y}" width="${w}" height="24" rx="5" class="dn${on?' on':''}"/>${keys.map((k,i)=>`<text x="${x+w/keys.length*(i+.5)}" y="${y+16}" class="dk${hit&&k===id?' hit':''}${hit&&range&&k>=id&&k<=id+10?' hit':''}" text-anchor="middle">${k}</text>`).join('')}${keys.slice(1).map((_,i)=>`<line x1="${x+w/keys.length*(i+1)}" x2="${x+w/keys.length*(i+1)}" y1="${y}" y2="${y+24}" class="dl"/>`).join('')}</g>`;
  const midX=[95,295,495],leafX=LEAVES.map((_,i)=>15+i*98);
  let g=`<g class="de">${midX.map((x,i)=>`<line x1="300" y1="44" x2="${x+40}" y2="94" class="${h.mid===i?'pathl':''}"/>`).join('')}${LEAVES.map((_,i)=>{const p=Math.floor(i/2);return `<line x1="${midX[p]+40}" y1="118" x2="${leafX[i]+42}" y2="168" class="${h.leaf===i&&h.mid===p?'pathl':''}"/>`}).join('')}</g>`;
  g+=box(260,20,80,[10,20],h.root&&step===0,false)+midX.map((x,i)=>box(x,94,80,[[6],[16],[26]][i],h.mid===i&&step===1,false)).join('')+LEAVES.map((l,i)=>box(leafX[i],168,84,l,h.leaf===i&&step===2||h.scan.includes(i),h.leaf===i||h.scan.includes(i))).join('');
  g+=LEAVES.slice(0,5).map((_,i)=>`<path d="M${leafX[i]+84} 180h14" class="chain${h.scan.includes(i+1)&&h.scan.includes(i)?' on':''}" marker-end="url(#ar)"/>`).join('');
  if(!small)g+=`<text x="15" y="228" class="dc">WHERE id ${range?`BETWEEN ${id} AND ${id+10}`:`= ${id}`}</text><text x="15" y="250" class="dp">读了 ${s.pages} 页 <tspan class="dm">· 每页一次磁盘 IO</tspan></text>${range?'<text x="600" y="250" class="dr" text-anchor="end">哈希索引只能等值查，做不了这种往右走</text>':''}`;
  return `<svg viewBox="0 0 615 ${small?204:262}" class="dsvg" role="img" aria-label="B+ 树查找 ${id}，第 ${step+1} 步"><defs><marker id="ar" viewBox="0 0 6 6" refX="5" refY="3" markerWidth="5" markerHeight="5" orient="auto"><path d="M0 0 6 3 0 6z" class="arh"/></marker></defs>${g}</svg>`}
function thumbSvg(id){if(id==='bpt-d')return bptSvg(15,true,3,true);
  const T={'back-d':`<rect x="20" y="30" width="230" height="140" rx="8" class="dn"/><text x="135" y="22" class="dk" text-anchor="middle">name 索引</text>${['Amy → 12','Bob → 7','Cat → 3','Dan → 9'].map((t,i)=>`<rect x="30" y="${40+i*32}" width="210" height="26" rx="5" class="dn${i===1?' on':''}"/><text x="40" y="${58+i*32}" class="dk">${t}</text>`).join('')}<rect x="360" y="30" width="235" height="140" rx="8" class="dn"/><text x="477" y="22" class="dk" text-anchor="middle">主键索引</text>${['3 Cat 上海','7 Bob 北京','9 Dan 深圳','12 Amy 杭州'].map((t,i)=>`<rect x="370" y="${40+i*32}" width="215" height="26" rx="5" class="dn${i===1?' on':''}"/><text x="380" y="${58+i*32}" class="dk">${t}</text>`).join('')}<path d="M240 85 C300 85 300 85 370 85" class="pathl" marker-end="url(#ar)"/><text x="305" y="78" class="dr" text-anchor="middle">回表</text><rect x="20" y="182" width="575" height="22" rx="5" class="dn ok"/><text x="30" y="197" class="dk">结果：7, Bob, 31, 北京 · 共查了 2 棵树</text>`,
   'mvcc-d':`${[['C','300 写入','✗ 不可见'],['B','200 写入','✗ 不可见'],['A','100 写入','✓ 可见']].map(([n,w,v],i)=>`<rect x="30" y="${20+i*62}" width="250" height="44" rx="8" class="dn${i===2?' ok':' bad'}"/><text x="45" y="${40+i*62}" class="dk">name = '${n}' · 事务 ${w}</text><text x="300" y="${46+i*62}" class="${i===2?'dok':'dr'}">${v}</text>${i<2?`<path d="M150 ${64+i*62}v14" class="de2" marker-end="url(#ar)"/>`:''}`).join('')}<rect x="440" y="20" width="160" height="100" rx="8" class="dn on"/><text x="455" y="44" class="dk">ReadView</text><text x="455" y="66" class="dm">活跃事务 [200]</text><text x="455" y="86" class="dm">下一个事务号 260</text>`,
   '2pc-d':`${['执行器','redo log','binlog'].map((t,i)=>`<rect x="${30+i*200}" y="16" width="150" height="24" rx="6" class="dn"/><text x="${105+i*200}" y="33" class="dk" text-anchor="middle">${t}</text><line x1="${105+i*200}" y1="40" x2="${105+i*200}" y2="200" class="de2"/>`).join('')}<path d="M105 70H300" class="pathl" marker-end="url(#ar)"/><text x="200" y="64" class="dk" text-anchor="middle">写 redo</text><rect x="270" y="82" width="70" height="22" rx="5" class="dn on"/><text x="305" y="97" class="dk" text-anchor="middle">prepare</text><line x1="20" y1="128" x2="600" y2="128" class="crash"/><text x="595" y="122" class="dr" text-anchor="end">✕ 崩溃</text><rect x="30" y="160" width="560" height="30" rx="6" class="dn bad"/><text x="45" y="180" class="dk">恢复结果：回滚（redo 只有 prepare，binlog 没有这条）</text>`,
   'ph-d':`${[0,10,20,30].map((v,i)=>`<circle cx="${80+i*160}" cy="40" r="6" class="dot${i===2?' ok':''}"/><text x="${80+i*160}" y="24" class="dm" text-anchor="middle">${v}</text>`).join('')}<line x1="40" y1="40" x2="580" y2="40" class="de2"/><text x="20" y="96" class="dk">事务 A</text><rect x="90" y="80" width="160" height="24" rx="5" class="dn"/><text x="100" y="96" class="dm">SELECT 10~30 → 3 行</text><rect x="420" y="80" width="160" height="24" rx="5" class="dn bad"/><text x="430" y="96" class="dm">再 SELECT → 4 行</text><text x="20" y="146" class="dk">事务 B</text><rect x="250" y="130" width="160" height="24" rx="5" class="dn on"/><text x="260" y="146" class="dm">INSERT 25 并提交</text><rect x="20" y="172" width="575" height="26" rx="6" class="dn bad"/><text x="30" y="189" class="dk">幻读：同一个范围两次读到的行数不一样</text>`,
   'prefix-d':`${[['李','明'],['李','娜'],['王','芳'],['王','伟'],['王','磊'],['张','伟'],['张','静'],['赵','伟']].map(([a,b],i)=>`<rect x="60" y="${14+i*23}" width="90" height="20" rx="4" class="dn${i>=2&&i<=4?' on':''}"/><text x="85" y="${28+i*23}" class="dk" text-anchor="middle">${a}</text><text x="125" y="${28+i*23}" class="dk" text-anchor="middle">${b}</text>`).join('')}<rect x="52" y="58" width="106" height="72" rx="6" class="scanbox"/><path d="M160 94H230" class="pathl" marker-end="url(#ar)"/><text x="240" y="90" class="dk">二分缩小到连续的一段</text><text x="240" y="110" class="dm">姓（先排） · 名（姓相同时再排）</text><rect x="400" y="150" width="190" height="34" rx="6" class="dn ok"/><text x="412" y="171" class="dk">用上了索引：命中的行挨在一起</text>`};
  return `<svg viewBox="0 0 615 210" class="dsvg" role="img" aria-hidden="true"><defs><marker id="ar" viewBox="0 0 6 6" refX="5" refY="3" markerWidth="5" markerHeight="5" orient="auto"><path d="M0 0 6 3 0 6z" class="arh"/></marker></defs>${T[id]||''}</svg>`}
/* 阅读：课程总览与章节 */
function courseHtml(){const c=COURSES[S.lc],k=km(),s=kstats();
  if(k.chap!==null)return chapterHtml();
  const dg=DIAG.filter(d=>c.id==='mysql'||(c.id==='sg'&&d.id==='bpt-d'));
  return `<div class="pad lc-wrap"><section class="lhero"><div class="lcover">${constellation()}</div><div style="flex:1;min-width:240px"><span class="pill2 queue">${ic('book',13)} 合集</span>
    <h2>${c.cover}</h2><p class="muted">${c.desc}</p>
    <div class="lnums"><span><b>${c.chapters.length}</b>章</span><span><b>${dg.length}</b>个图解</span><span><b>${c.notes.length}</b>篇笔记</span><span><b>${c.chapters.filter(x=>x[2]==='定稿').length}</b>定稿 · <b>0</b>待审</span></div>
    <div class="lbtns"><button class="btn primary" data-act="lChap" data-i="0">${ic('book',15)}从第 1 章开始学</button><button class="btn" data-act="openPanelV">${ic('play',14)}看图解</button><button class="btn" data-act="lPublic">${ic('globe',15)}公开站预览</button></div>
    ${c.research?`<div class="lks" style="margin-top:10px"><span class="small muted">由研究库生成</span>${lk('doc:D-01')}${lk('doc:D-04')}${lk('paper:edge-aware')}</div>`:''}</div></section>
   ${dg.length?`<section class="lcard"><h3>${ic('play',14)} 本合集的图解 <span class="small muted" style="font-weight:400">点开可以逐步播放、拖参数</span><button class="link" style="margin-left:auto" data-act="openPanelV">全部 ${dg.length} 个 →</button></h3>
     <div class="hscroll">${dg.map(d=>`<button class="dcard" data-act="lPlay" data-id="${d.id}"><div class="dth">${thumbSvg(d.id)}</div><b>${d.t}</b><span class="small muted">${d.kind} · ${d.steps} 步</span></button>`).join('')}</div></section>`:''}
   <section class="lcard"><h3>章节 <span class="small muted" style="font-weight:400">按主干顺序排列，每章围绕一个主干知识点</span></h3>
     ${c.chapters.map(([t,m,st,p,ds],i)=>`<button class="lchap" data-act="lChap" data-i="${i}"><span class="lcn">${i+1}</span><span class="lct"><b>${t}</b><span class="small muted">${m||'还没写：在知识网接入相关知识点后，可以按联系起草'}</span>${ds.length?`<span class="lmini">${ds.map(d=>`<span>${thumbSvg(d)}</span>`).join('')}</span>`:''}<span class="bar"><i style="width:${p*100}%"></i></span></span><span class="pill2 ${st==='定稿'?'run':st==='草稿'?'f-open':''}">${st==='大纲'?'只有大纲':st}</span></button>`).join('')}</section>
   ${c.notes.length?`<section class="lcard"><h3>双链笔记</h3>${c.notes.map(([t,m,p])=>`<div class="lnote"><b>${t}</b><span class="small muted">${m}</span><span class="pill2 ${p==='公开'?'bot':''}">${p}</span></div>`).join('')}</section>`:''}
   <section class="lcard lpub"><h3>${ic('globe',14)} 公开站</h3><p class="small muted" style="margin:0 0 8px">预览仅自己可见，未对外发布</p>
     <div class="lpubg"><div><b class="small">会公开</b><ul><li>定稿章节和标为公开的笔记</li><li>文中知识点的悬停卡片和章节之间的链接</li></ul></div><div><b class="small">不会公开</b><ul><li>复习记录、待审草稿、私人笔记</li><li>孤立点提醒等只给你看的标记</li><li>导入材料的原文：只保留短引文并附原文链接</li></ul></div></div>
     <button class="btn sm2" data-act="lPublic">预览可分享的内容</button></section>
   <p class="small muted">内置课程使用示例材料。自建空间按关键词和共现关系辅助整理，讲解检查仅供自测。</p></div>`}
function constellation(){let s='';const pts=[[30,60],[55,45],[40,95],[70,120],[60,150],[110,40],[130,90],[150,130],[170,70],[95,170],[180,160]];pts.forEach(([x,y],i)=>s+=`<circle cx="${x}" cy="${y}" r="${i<3?3:2}" class="cst${i<3?' on':''}"/>`);return `<svg viewBox="0 0 200 200" aria-hidden="true"><path d="M30 60 55 45M40 95 70 120 60 150" class="cstl"/>${s}</svg>`}
const term=(id,t)=>`<button class="lterm" data-act="kmNode" data-id="${id}" title="知识点：${nodeName(id)}">${t||nodeName(id)}</button>`;
function chapterHtml(){const c=COURSES[S.lc],k=km(),i=k.chap,ch=c.chapters[i];const st=S.lst||(S.lst={fs:16,serif:false});
  let body='';
  if(c.id==='mysql'&&i===0){const pl=k.player||{id:15,range:true,step:3};
    body=`<h3>先从你懂的说起</h3><p>${term('k1','有序数组')}能二分查找，${term('k2','二叉搜索树')}把二分变成了树。它们都靠「有序」来快速缩小范围。</p>
    <p>问题出在磁盘上：数据按页存放，读一页就是一次${term('k4','磁盘 IO')}，树每往下一层就要读一页。二叉树一层只分两叉，一百万行要二十层左右，也就是二十次 IO。</p>
    <div class="lsum"><b>小结</b>慢的不是比较，是每层一次 IO。</div><div class="lks"><span class="lconf">${ic('link2',13)}你确认的联系：磁盘 IO → B+ 树</span></div>
    <h3>把树压扁</h3><div class="board"><div class="boardh"><span>B+ 树：一次查询只读 3 页</span><button class="btn primary sm2" data-act="lPlay" data-id="bpt-d">${ic('play',13)}播放板书讲解</button></div>${bptSvg(pl.id,pl.range,pl.step)}</div>
    <p>${term('bpt','B+ 树')}让一个节点就是一页（InnoDB 默认 16KB）。非叶子节点只放键和指针，一页能放一千多个，于是树只需要 3 到 4 层。按每行 1KB 估算，3 层的 B+ 树大约能放两千万行，一次查询只读 3 页。</p>
    <div class="lsum"><b>小结</b>多叉、矮胖：一层一次 IO，层数少。</div>
    <h3>叶子串成链表</h3><p>所有数据都在叶子上，叶子按键有序，并用指针连成链表。范围查询找到起点后顺着链表往右走就行，不用回到根。这正是它和${term('k3','哈希表')}的对立：哈希只能做等值查询，做不了范围和排序。</p>
    <div class="lsum"><b>小结</b>有序 + 链表 = 范围查询和排序。</div><div class="lks"><span class="lconf">${ic('link2',13)}你确认的联系：哈希 ⟷ B+ 树</span></div>
    <h3>三句话总结</h3><ol class="l3"><li>B+ 树快，是因为它矮：一层一次 IO，3 层放得下千万级行。</li><li>叶子有序并串成链表，所以能做范围查询，哈希做不到。</li><li>二级索引只存主键，要回表；联合索引要从最左列用起。</li></ol>`}
  else if(c.id==='sg'&&i===1){body=`<h3>先从你懂的说起</h3><p>${term('g1','图神经网络')}里，每个节点从邻居收集消息、聚合后更新自己。场景图里节点是物体，边是物体之间的关系。</p>
    <div class="lsum"><b>小结</b>${term('mp','消息传递')}就是「收集 → 聚合 → 更新」。</div>
    <h3>给消息加门控</h3><p>问题在聚合：${term('tail','长尾谓词')}的边很少，它们的消息会被高频关系淹没。论文给每条边算一个和消息同维的${term('gate','门控')}，按通道缩放消息。</p>
    <div class="board"><div class="boardh"><span>论文图 1 · Pipeline</span><button class="btn sm2" data-act="goPaper" data-to="fig-1">${ic('target',13)}在论文里看</button></div><div class="pipe" style="margin:0">${['点云','物体 / 边嵌入','门控消息传递 × L','节点 / 边分类','场景图'].map((x,j)=>`${j?'<span class="arr">→</span>':''}<div class="stage${j===2?' key':''}"><b>${x}</b></div>`).join('')}</div></div>
    <p>它和${term('g2','注意力机制')}的区别：注意力在邻居之间 softmax 归一化；门控各边独立，不归一化。</p>
    <div class="lsum"><b>小结</b>门控让罕见关系保住信号，不需要重采样。</div>
    <div class="lks"><span class="small muted">相关研究</span>${lk('var:edge-pool/v2',1)}${lk('find:F-01',1)}${lk('claim:C-02',1)}</div>`}
  else body=`<div class="empty">${ic('pen',22)}<p>这一章还没写。在知识网「挂接」里接入相关知识点后，学习教练可以按联系起草，你审阅后定稿。</p><button class="btn" data-act="kmMode" data-m="hook">去挂接</button></div>`;
  return `<div class="pad"><article class="chap${st.serif?' serif':''}" style="--lfs:${st.fs}px"><div class="small muted"><button class="link" data-act="lChap" data-i="-1">${c.cover}</button> / 第 ${i+1} 章</div>
    <h2 class="cht">${ch[0]}</h2><div class="chm"><span class="small muted">${ch[1]||'只有大纲'}</span>${ch[2]==='定稿'?'<span class="pill2 run">定稿</span>':''}
      <span class="chtools"><button class="tool" data-act="toast" data-msg="朗读本章（原型）">${ic('speaker',14)}朗读</button><button class="tool" data-act="lFs" data-d="-1" aria-label="缩小字号">A−</button><button class="tool" data-act="lFs" data-d="1" aria-label="放大字号">A+</button><button class="tool" data-act="lSerif" aria-pressed="${st.serif}">衬线</button></span></div>
    <div class="chb">${body}</div>
    <div class="chend"><b>读完了？</b><span class="small muted">本章知识点里有 ${km().joined.filter(id=>angles(id).length<2).length} 个角度还不够。</span><button class="btn primary sm2" data-act="kmMode" data-m="review">进入复习</button>${i<c.chapters.length-1?`<button class="btn sm2" data-act="lChap" data-i="${i+1}">${c.chapters[i+1][0]} →</button>`:''}</div></article></div>`}
/* 图形库与播放器 */
S.vtheme='white';S.vf='全部';
function visualsHtml(){const c=COURSES[S.lc];const ds=DIAG.filter(d=>c.id==='mysql'||(c.id==='sg'&&d.id==='bpt-d'));const kinds=['全部','流程动画','交互实验','时序图'];
  return `<div class="pad vis ${S.vtheme==='black'?'dark-board':''}"><div class="rvh"><div class="seg2">${[['white','白板'],['black','黑板']].map(([k,l])=>`<button aria-pressed="${S.vtheme===k}" data-act="vTheme" data-t="${k}">${l}</button>`).join('')}</div><button class="btn sm2" style="margin-left:auto" data-act="vLegend">${ic('books',14)}图例规范</button></div>
   <div class="kfilter" style="margin:12px 0">${kinds.map(k=>`<button aria-pressed="${S.vf===k}" data-act="vFilter" data-k="${k}">${k} ${k==='全部'?ds.length:ds.filter(d=>d.kind===k).length}</button>`).join('')}</div>
   <div class="vgrid">${ds.filter(d=>S.vf==='全部'||d.kind===S.vf).map(d=>`<button class="vcard" data-act="lPlay" data-id="${d.id}"><div class="dth">${thumbSvg(d.id)}</div><b>${d.t}</b><span><span class="pill2 queue">${d.kind}</span> <span class="small muted">${d.steps} 步 · ${d.params} 个可调参数</span></span><span class="small vdesc">${d.desc}</span><span class="small muted">${d.tags.join(' · ')}</span></button>`).join('')}</div></div>`}
let lplay=null,ptimer=null;
function openPlayer(id){lplay={id,step:0,playing:false,q:15,range:true,voice:true};renderPlayer()}
function renderPlayer(){let d=document.getElementById('lplayer');if(!lplay){d&&d.remove();clearInterval(ptimer);return}
  if(!d){d=document.createElement('div');d.id='lplayer';d.className='lmodal';d.setAttribute('role','dialog');document.body.appendChild(d)}
  const dg=DIAG.find(x=>x.id===lplay.id);const isB=lplay.id==='bpt-d';const st=isB?bptState(lplay.q,lplay.range,lplay.step):null;
  const caps={'back-d':['先在 name 索引里二分找到 Bob。','叶子里只有主键 7。','拿主键 7 回到主键索引再查一次：回表。','整行数据取回来，查询结束。'],'mvcc-d':['读事务拿到 ReadView：活跃事务 [200]。','最新版本由 300 写入：之后才开始，不可见。','顺着 undo log 到 200 写入的版本：还没提交，不可见。','再往前到 100 写入的版本：早已提交，读到 A。'],'2pc-d':['执行器写 redo log。','redo 标为 prepare。','写 binlog。','redo 标为 commit。','如果在 prepare 之后、binlog 之前崩溃：回滚。'],'ph-d':['事务 A 读 10~30，得到 3 行。','事务 B 插入 25 并提交。','事务 A 再读，得到 4 行：幻读。','加间隙锁后，B 的插入会被挡住。'],'prefix-d':['联合索引先按姓排。','姓相同再按名排。','知道姓就能二分到连续一段；只知道名只能一行行扫。']};
  const cap=isB?st.cap:caps[lplay.id][Math.min(lplay.step,dg.steps-1)];
  d.innerHTML=`<div class="lmbox ${S.vtheme==='black'?'dark-board':''}"><div class="lmh"><h3>${dg.t}</h3><span class="pill2 queue">${dg.kind}</span><button class="iconbtn sm" data-act="pVoice" aria-pressed="${lplay.voice}" aria-label="朗读字幕">${ic('speaker',15)}</button><button class="iconbtn sm" data-act="pClose" aria-label="关闭">${ic('x',16)}</button></div>
    <div class="stagebox">${isB?bptSvg(lplay.q,lplay.range,lplay.step):thumbSvg(lplay.id)}</div>
    <p class="pcap">${cap}</p>
    <div class="pctl"><button class="btn primary sm2" data-act="pPlay">${ic(lplay.playing?'pause2':'play',13)}${lplay.playing?'暂停':'播放'}</button><button class="iconbtn sm" data-act="pStep" data-d="-1" aria-label="上一步">‹</button><button class="iconbtn sm" data-act="pStep" data-d="1" aria-label="下一步">›</button>
      <label class="sr-only" for="pRange">进度</label><input id="pRange" type="range" min="0" max="${dg.steps-1}" value="${lplay.step}" data-act="pSeek"><span class="small muted num">${lplay.step+1}/${dg.steps}</span></div>
    ${isB?`<div class="ptry"><b>${ic('sliders',14)} 动手试试</b><label class="small">查找 id <b class="num">${lplay.q}</b><input type="range" min="1" max="30" value="${lplay.q}" data-act="pQ"></label><label class="small chk"><input type="checkbox" data-act="pRangeT" ${lplay.range?'checked':''}> 范围查询（往后 10）</label></div>`:''}
    <div class="pinfo"><b>这张图讲什么</b><p>${dg.desc}</p><b>图例</b><div class="legend2"><span><i style="background:var(--amber)"></i>琥珀：这一步读的页</span><span><i style="background:var(--ok)"></i>绿：命中的键</span><span><i style="background:var(--teal)"></i>青色箭头：链表指针</span><span><i style="background:var(--rose)"></i>红：哈希做不到的部分</span></div>
      <b>相关知识点</b><div class="lks">${dg.nodes.filter(n=>[...COURSES[S.lc].known,...COURSES[S.lc].trunk,...COURSES[S.lc].more].some(x=>x[0]===n)).map(n=>`<button class="lk lk-topic" data-act="kmNode" data-id="${n}">${ic('network',13)}<span>${nodeName(n)}</span></button>`).join('')}</div></div></div>`;
}
function legendModal(){let d=document.createElement('div');d.id='llegend';d.className='lmodal';d.innerHTML=`<div class="lmbox" style="max-width:640px"><div class="lmh"><h3>图例规范</h3><span class="pill2 queue">所有图共用</span><button class="iconbtn sm" data-act="legClose" aria-label="关闭">${ic('x',16)}</button></div>
  <div class="leggrid"><div><b>颜色只表示角色</b>${[['--accent','蓝 Query / 发问的一方'],['--teal','青 Key / 被比较的一方'],['--violet','紫 Value / 被取走的内容'],['--ok','绿 结果、命中、可见'],['--amber','琥珀 当前焦点、正在看的一步'],['--rose','红 错误、阻塞、不可见'],['--faint','灰 旧知识、背景、未选中']].map(([c,t])=>`<div class="legrow"><i style="border-color:var(${c});background:color-mix(in srgb,var(${c}) 15%,transparent)"></i>${t}</div>`).join('')}</div>
  <div><b>形状</b><div class="legrow">圆角胶囊：一个词元、一个知识点</div><div class="legrow">一排小方块：一个向量</div><div class="legrow">分格方框：一页、一个节点</div><b style="margin-top:10px;display:block">动作与节奏</b><ul class="small"><li>画出：线和框从起点画到终点，表示「建立」</li><li>琥珀框：同一时刻只有一个当前焦点</li><li>一步只引入一个新东西；字幕说「为什么」，画面说「是什么」</li><li>最后一帧单独截出来也能看懂</li><li>白板和黑板只换颜色变量，不换画法</li></ul></div></div></div>`;document.body.appendChild(d)}
/* 知识网 */
function kmGraph(){const c=COURSES[S.lc],k=km();const W=640,H=330;
  const known=c.known,trunk=k.trunkSet?c.trunk.map(t=>t[0]):[],joined=k.joined;
  const shown=new Set([...known.map(x=>x[0]),...trunk,...joined]);
  let ids=[...shown];if(k.filter==='trunk')ids=ids.filter(id=>isTrunk(id));if(k.filter==='focus'&&k.sel){const nb=new Set([k.sel]);k.links.forEach(l=>{if(l.a===k.sel)nb.add(l.b);if(l.b===k.sel)nb.add(l.a)});ids=ids.filter(id=>nb.has(id))}
  const pos={};known.forEach(([id],i)=>pos[id]=[110+(i%2)*80,42+i*(H-70)/known.length]);
  const others=[...shown].filter(id=>!isKnown(id));const tr=others.filter(isTrunk),mo=others.filter(id=>!isTrunk(id));
  tr.forEach((id,i)=>pos[id]=[380,40+i*(H-60)/Math.max(1,tr.length)]);mo.forEach((id,i)=>pos[id]=[540,50+i*(H-70)/Math.max(1,mo.length)]);
  const vis=new Set(ids);const myLinks=k.filter==='mine'?k.links.filter(l=>l.mine):k.links;
  const edges=myLinks.filter(l=>vis.has(l.a)&&vis.has(l.b)&&pos[l.a]&&pos[l.b]).map(l=>{const [x1,y1]=pos[l.a],[x2,y2]=pos[l.b];const mx=(x1+x2)/2,my=(y1+y2)/2-18;
    return `<g class="ke"><path d="M${x1} ${y1}Q${mx} ${my} ${x2} ${y2}" style="stroke:var(${LTC[l.t]})" class="${l.s==='pending'?'pend':''}" marker-end="url(#ka)"/><title>${nodeName(l.a)} → ${nodeName(l.b)}：${l.t} · ${l.x}${l.s==='pending'?'（待验证）':''}</title><text x="${mx}" y="${my+6}" class="kel" style="fill:var(${LTC[l.t]})">${l.t}</text></g>`}).join('');
  const nodes=ids.filter(id=>pos[id]).map(id=>{const [x,y]=pos[id];const n=nodeName(id);const w=Math.max(56,n.length*12+18);const iso=joined.includes(id)&&!k.links.some(l=>l.a===id||l.b===id);const br=k.broken.includes(id);const cls=isKnown(id)?(k.unknown.includes(id)?'kn unk':'kn old'):isTrunk(id)&&!joined.includes(id)?'kn trunk':iso?'kn iso':'kn joined';
    return `<g class="${cls}${br?' broken':''}${k.sel===id?' sel':''}" data-act="kmNode" data-id="${id}" role="button" tabindex="0" aria-label="知识点 ${n}"><rect x="${x-w/2}" y="${y-12}" width="${w}" height="24" rx="12"/><text x="${x}" y="${y+4}" text-anchor="middle">${n}</text></g>`}).join('');
  return `<svg viewBox="0 0 ${W} ${H}" class="kgsvg" style="transform:scale(${k.zoom})" role="img" aria-label="知识网"><defs><marker id="ka" viewBox="0 0 6 6" refX="5" refY="3" markerWidth="6" markerHeight="6" orient="auto"><path d="M0 0 6 3 0 6z" fill="var(--faint)"/></marker></defs>
    <rect x="28" y="12" width="250" height="${H-24}" rx="14" class="kold"/><text x="44" y="30" class="koldt">你已经懂的</text>${edges}${nodes}</svg>`}
function hexSvg(id){const a=angles(id);const pts=LT.map((t,i)=>{const r=44,an=-Math.PI/2+i*Math.PI/3;return [60+r*Math.cos(an),56+r*Math.sin(an),t]});
  return `<svg viewBox="-18 0 156 112" class="hexsvg" role="img" aria-label="角度 ${a.length}/6：${a.join('、')||'无'}"><polygon points="${pts.map(p=>p[0]+','+p[1]).join(' ')}" class="hexo"/>${a.length?`<polygon points="${pts.map(p=>{const on=a.includes(p[2]);const f=on?1:.18;return (60+(p[0]-60)*f)+','+(56+(p[1]-56)*f)}).join(' ')}" class="hexi"/>`:''}${pts.map(([x,y,t])=>`<text x="${x+(x>60?6:x<60?-6:0)}" y="${y+(y<56?-4:y>56?11:4)}" text-anchor="${x>61?'start':x<59?'end':'middle'}" class="hext${a.includes(t)?' on':''}">${t}</text>`).join('')}</svg>`}
function nodeCard(id){const k=km();const ls=k.links.filter(l=>l.a===id||l.b===id);const a=angles(id);const c=COURSES[S.lc];const tr=c.trunk.find(t=>t[0]===id);
  return `<div class="kcardn"><div class="kch2"><b>${nodeName(id)}</b>${isKnown(id)?'<span class="pill2">旧知识</span>':isTrunk(id)?'<span class="pill2 queue">主干</span>':''}${k.joined.includes(id)&&!ls.length?'<span class="pill2 f-open">孤立</span>':''}<button class="iconbtn sm" style="margin-left:auto" data-act="kmNodeClose" aria-label="关闭">${ic('x',13)}</button></div>
   ${tr?`<p class="small muted" style="margin:0">${tr[2]}</p>`:''}
   <div class="kcbody">${hexSvg(id)}<div style="flex:1;min-width:0">${ls.length?ls.map(l=>`<div class="kl"><span class="pill2" style="color:var(${LTC[l.t]})">${l.t}</span>${l.a===id?'→':'←'} ${nodeName(l.a===id?l.b:l.a)}<span class="small muted"> · ${l.x}${l.s==='pending'?'（待验证）':''}</span></div>`).join(''):'<p class="small muted" style="margin:0">还没有联系，只能死记。补一条联系就能「救活」它。</p>'}
     <div class="kacts" style="margin-top:6px"><button data-act="kmReviewNode" data-id="${id}">${ic('repeat',13)}给它补一个角度</button><button data-act="kmMode" data-m="feynman">${ic('mic',13)}讲一遍</button>${c.id==='mysql'&&['bpt','k3','k4','k1','k2'].includes(id)?`<button data-act="lChap" data-i="0">${ic('book',13)}在第 1 章里看</button>`:''}</div></div></div></div>`}
function kmModeHtml(){const c=COURSES[S.lc],k=km();
  if(k.mode==='preview')return `<h3 class="kmh">先立主干</h3><p class="muted">预习不抠细节：先把这一章的骨架接到你已懂的东西上。之后读到的每个细节都有地方挂，一听就懂。</p>
    <div class="kbox"><div class="row"><b>${ic('check',14)} 开始前，确认你已经懂的</b><span class="small muted">${c.known.length-k.unknown.length}/${c.known.length} 个</span></div><p class="small muted" style="margin:4px 0 8px">新知识要先有锚点。「见过」不等于「懂」：点一下不太懂的，它就变成要学的点，不再当作锚点。</p>
      <div class="kfilter">${c.known.map(([id,n])=>`<button aria-pressed="${!k.unknown.includes(id)}" data-act="kmKnown" data-id="${id}">${k.unknown.includes(id)?'？':ic('check',12,2)} ${n}</button>`).join('')}</div></div>
    <div class="kbox"><div class="row"><b>${ic('book',14)} 学习路线</b><span class="small muted">${c.trunk.length} 个主干点</span></div><ol class="kroute">${c.trunk.map(([id,n,d])=>`<li><b>${n}</b><span class="small muted">${d}</span></li>`).join('')}</ol>
      <button class="btn primary sm2" data-act="kmTrunk" ${k.trunkSet?'disabled':''}>${k.trunkSet?'主干已立在知识网上':'在知识网上立主干'}</button></div>`;
  if(k.mode==='hook'){const h=c.hook;if(!h)return '<p class="muted">这门课还没有材料。先「导入」一份。</p>';
    return `<h3 class="kmh">挂接：接进旧网</h3><p class="muted">从材料里抽出知识点，并给出它们和你已懂的东西之间的联系。你确认过的才进网；没有联系的点只能死记。</p>
    <div class="kbox"><div class="row"><b>${h.src}</b><span class="pill2 ${k.hookDone?'run':''}">${k.hookDone?'已抽取':'未抽取'}</span></div><p class="small" style="margin:6px 0;line-height:1.7">${h.text}</p>
      <button class="btn ${k.hookDone?'':'primary'} sm2" data-act="kmExtract">${k.hookDone?'重新抽取':'抽取知识点和联系'}</button> <button class="btn sm2" data-act="toast" data-msg="原型：导入更多材料">导入更多材料</button></div>
    ${k.hookDone?`<div class="kbox"><div class="row"><b>追问 <span class="pill2" style="color:var(${LTC[h.ask[2]]})">${h.ask[2]}</span></b></div><p style="margin:6px 0">${h.ask[3]}</p><div style="display:flex;gap:6px"><input id="kmAsk" class="field" placeholder="用你自己的话写一句"><button class="btn sm2" data-act="kmAskSave">变成一条联系</button></div></div>
      <div class="kbox ok2"><b>已自动接入 ${h.auto} 条高把握的联系</b><p class="small muted" style="margin:4px 0 0">结构类的联系（组成、举例、前置）把握较大，先接进网里，用虚线表示「待验证」。复习到这些点时会顺带请你确认，觉得不对随时撤回。</p></div>
      <div class="row" style="margin:10px 0 4px"><b>需要你判断 ${h.sugg.length+4} 条 · 这次先看 ${h.sugg.length} 条</b></div><p class="small muted" style="margin:0 0 8px">优先：连到你已懂的点、能救活孤立的点、需要动脑的类型（因果、类比、对立）。</p>
      ${h.sugg.map(([a,b,t,x],i)=>{const d=k.hookDec[i];const tt=(d&&d.t)||t;return `<div class="ksug${d&&d.v?' done':''}"><div class="ksr"><span class="kn2 old">${nodeName(a)}</span><span class="karrow" style="color:var(${LTC[tt]})">${tt} →</span><span class="kn2">${nodeName(b)}</span><span class="small muted" style="margin-left:auto">把握中</span></div><p class="small" style="margin:4px 0">${x}</p>
        ${d&&d.v?`<span class="small ${d.v==='ok'?'okc':'muted'}">${d.v==='ok'?'已接受，进网':'已忽略'}</span>`:`<div class="kfilter">${LT.map(lt=>`<button aria-pressed="${tt===lt}" data-act="kmSugType" data-i="${i}" data-t="${lt}">${lt}</button>`).join('')}</div><div style="display:flex;gap:6px;margin-top:6px"><button class="btn primary sm2" data-act="kmSug" data-i="${i}" data-v="ok">接受</button><button class="btn sm2" data-act="kmSug" data-i="${i}" data-v="no">忽略</button></div>`}</div>`}).join('')}`:''}`}
  if(k.mode==='feynman'){if(!c.feyn.length)return '<p class="muted">这门课还没有费曼题。</p>';const f=c.feyn[k.fq];const text=k.ftext??f.pre;
    return `<h3 class="kmh">费曼：讲一遍</h3><p class="muted">用自己的话把「为什么」讲清楚。检查会沿着因果链逐环比对，标出你跳过的那一环。</p>
    ${c.feyn.map((x,i)=>`<button class="kq${k.fq===i?' on':''}" data-act="kmFq" data-i="${i}">${x.q}</button>`).join('')}
    <label class="small muted" for="kmFt" style="display:block;margin:10px 0 4px">你的讲解${k.ftext===null?'（预填了一段漏了中间环节的示例）':''}</label><textarea id="kmFt" class="kta" rows="4">${esc(text)}</textarea>
    <div style="display:flex;gap:6px;margin:8px 0"><button class="btn primary sm2" data-act="kmCheck">${ic('link2',14)}检查因果链</button><button class="btn sm2" data-act="toast" data-msg="原型：按住说话，转成文字填进来">${ic('mic',14)}口述</button></div>
    ${k.fres?`<div class="kres"><div class="krs"><b class="${k.fres.ok===f.chain.length?'okc':'badc'}">${k.fres.ok}/${f.chain.length}</b><span>${k.fres.ok===f.chain.length?'因果链完整。':'因果链有断口，知识网上标红的点就是断开的地方。'}</span></div>
      <ol class="kchain">${f.chain.map(([t],i)=>`<li class="${k.fres.hit[i]?'ok':'miss'}"><span>${t}</span>${k.fres.hit[i]?'':'<em>讲解里缺了这一环</em>'}</li>`).join('')}</ol>
      ${k.fres.ok<f.chain.length?`<button class="btn sm2" data-act="kmBrokenReview">把断口加进复习</button>`:''}</div>`:''}`}
  if(k.mode==='review'){const q=[...k.joined].sort((x,y)=>angles(x).length-angles(y).length);if(!q.length)return '<h3 class="kmh">复习：多一个角度</h3><p class="muted">先在「预习」或「挂接」里接入一些新知识点。</p>';
    const cur=k.rv.node&&q.includes(k.rv.node)?k.rv.node:q[0];const a=angles(cur);const need=k.rv.type||LT.find(t=>!a.includes(t)&&['对立','因果','类比'].includes(t))||LT.find(t=>!a.includes(t))||'举例';
    const prompts={'前置':'学它之前必须先懂什么？','因果':'它为什么会这样？或者它导致了什么？','组成':'它由哪几部分组成？','类比':'它像你懂的哪个东西？','对立':'它和什么正好相反，或者最容易混淆？','举例':'举一个具体的例子。'};
    const opts=[...COURSES[S.lc].known.map(x=>x[0]),...k.joined].filter(x=>x!==cur);
    return `<h3 class="kmh">复习：多一个角度</h3><p class="muted">不是再背一遍，而是在同一个点上挖出新的联系。角度最少的点最先到期。</p>
    <div class="kbox rvnode"><div style="flex:1;min-width:0"><h2 style="margin:0">${nodeName(cur)}</h2><p class="small muted" style="margin:4px 0">${(COURSES[S.lc].trunk.find(t=>t[0]===cur)||[,,''])[2]}</p><p style="margin:8px 0 0"><b>${a.length?'':'孤立：只能机械记忆'}</b></p><span class="small muted">${k.links.filter(l=>l.a===cur||l.b===cur).length} 条联系 · ${a.length}/6 个角度</span></div>${hexSvg(cur)}</div>
    <div class="kbox"><div class="row"><b>这次补一个 <span class="pill2" style="color:var(${LTC[need]})">${need}</span></b></div><p style="margin:6px 0">${prompts[need]}</p>
      <label class="small muted" for="kmTo">和哪个知识点</label><select id="kmTo" class="field" style="margin:4px 0 8px">${opts.map(o=>`<option value="${o}" ${k.rv.to===o?'selected':''}>${nodeName(o)}${isKnown(o)?'（已懂）':''}</option>`).join('')}</select>
      <span class="small muted">联系类型</span><div class="kfilter" style="margin:4px 0 8px">${LT.map(t=>`<button aria-pressed="${need===t}" data-act="kmRvType" data-t="${t}">${t}</button>`).join('')}</div>
      <label class="small muted" for="kmRvT">用一句话说明</label><input id="kmRvT" class="field" style="margin-top:4px" value="${esc(k.rv.text)}" placeholder="例如：哈希只能等值查，B+ 树能范围查">
      <div style="display:flex;gap:6px;margin-top:8px;flex-wrap:wrap"><button class="btn primary sm2" data-act="kmRvAdd" data-id="${cur}" data-t="${need}">加上这条联系</button>${c.revSugg?`<button class="btn sm2" data-act="kmRvSugg">用材料里的建议</button>`:''}</div>
      ${c.revSugg?`<p class="small muted" style="margin:8px 0 0">材料里还有一条没接受：${c.revSugg[1]} · ${c.revSugg[2]}</p>`:''}</div>
    <div class="kbox"><b>复习队列</b>${q.map(id=>`<button class="kqrow${id===cur?' on':''}" data-act="kmReviewNode" data-id="${id}"><span>${nodeName(id)}</span><span class="small muted">${k.links.filter(l=>l.a===id||l.b===id).length} 条 · ${angles(id).length} 个角度</span><span class="small ${angles(id).length<2?'badc':'muted'}">${angles(id).length<2?'今天':angles(id).length<4?'3 天后':'1 周后'}</span></button>`).join('')}</div>`}
  if(k.mode==='interview'){if(!c.feyn.length)return '<p class="muted">这门课还没有面试题。</p>';const f=c.feyn[k.iq];
    let res='';if(k.istage>=1){const hit=f.chain.map(([,re])=>re.test(k.ians));const miss=f.chain.findIndex((_,i)=>!hit[i]);
      res=`<div class="kres"><div class="krs"><b class="${miss<0?'okc':'badc'}">${hit.filter(Boolean).length}/${f.chain.length}</b><span>${miss<0?'每一环都讲到了。':'追问你没讲到的那一环：'}</span></div>
      ${miss>=0?`<div class="kfollow">${ic('chat',14)}「${f.chain[miss][0]}」这一环你没提到。${miss===0?'那为什么层数少就快？慢在哪里？':'能补上这一步吗？'}</div>${k.istage===1?`<textarea id="kmFu" class="kta" rows="2" placeholder="接着回答…"></textarea><button class="btn sm2" style="margin-top:6px" data-act="kmFollow">回答追问</button>`:''}`:''}
      ${k.istage>=2||miss<0?`<div class="k30"><b>30 秒答法</b><p>${f.ans30}</p><button class="link" data-act="toast" data-msg="已加入面试卡片">存为面试卡片</button></div>`:''}</div>`}
    return `<h3 class="kmh">面试：追问链</h3><p class="muted">先答，再沿着因果链追问你没讲到的那一环，最后给出 30 秒答法。适合八股和组会答辩。</p>
    ${c.feyn.map((x,i)=>`<button class="kq${k.iq===i?' on':''}" data-act="kmIq" data-i="${i}">${x.q}</button>`).join('')}
    <div class="kfollow" style="margin-top:10px">${ic('chat',14)}${f.q}<button class="iconbtn sm" style="margin-left:auto" data-act="toast" data-msg="朗读问题（原型）" aria-label="朗读问题">${ic('speaker',14)}</button></div>
    <label class="sr-only" for="kmIa">你的回答</label><textarea id="kmIa" class="kta" rows="3" placeholder="用说的口气写下你的回答">${esc(k.ians)}</textarea><button class="btn primary sm2" style="margin-top:6px" data-act="kmAnswer">回答</button>${res}
    <p class="small muted">使用关键词辅助检查每一环，请自行核对讲解。</p>`}
  return ''}
function kmapHtml(){const k=km(),s=kstats();const modes=[['preview','预习','book'],['hook','挂接','link2'],['feynman','费曼','mic'],['review','复习','repeat'],['interview','面试','chat']];
  return `<div class="pad kmap"><div class="kstats"><div><span class="small muted">已接入</span><b class="num">${s.j}<small> / ${s.total}</small></b></div><div><span class="small muted">联系</span><b class="num">${s.linkN}</b></div><div><span class="small muted">平均角度</span><b class="num">${s.avg.toFixed(1)}<small> / 6</small></b></div><div><span class="small muted">孤立点</span><b class="num ${s.iso.length?'warnc':''}">${s.iso.length}</b></div></div>
   <div class="kmodes" role="tablist">${modes.map(([m,l,i])=>`<button role="tab" aria-selected="${k.mode===m}" data-act="kmMode" data-m="${m}">${ic(i,14)}${l}</button>`).join('')}</div>
   <div class="kgraph"><div class="kgh"><div class="seg2">${[['all','全部'],['focus','聚焦'],['trunk','主干'],['mine','我的']].map(([f,l])=>`<button aria-pressed="${k.filter===f}" data-act="kmFilter" data-f="${f}">${l}</button>`).join('')}</div><span class="small muted" style="margin-left:auto">点节点看详情</span></div>
     <div class="kgbody">${kmGraph()}<div class="kzoom"><button class="iconbtn sm" data-act="kmZoom" data-d="1" aria-label="放大">${ic('zin',14)}</button><button class="iconbtn sm" data-act="kmZoom" data-d="-1" aria-label="缩小">${ic('zout',14)}</button><button class="iconbtn sm" data-act="kmZoom" data-d="0" aria-label="适应">${ic('fit',14)}</button></div>
     </div><div class="klegend"><span><i class="lg old"></i>旧知识</span><span><i class="lg trunk"></i>主干</span><span><i class="lg joined"></i>已接入</span><span><i class="lg iso"></i>孤立·只能死记</span><span><i class="lg broken"></i>断口</span><span class="muted">线的颜色＝联系类型，悬停看说明</span></div>
     ${k.sel?nodeCard(k.sel):''}</div>
   <div class="kmode">${kmModeHtml()}</div><p class="small muted">内置课程使用示例材料。自建空间按关键词和共现关系辅助整理，讲解检查仅供自测。</p></div>`}
PANEL_EXTRA.course=courseHtml;PANEL_EXTRA.visuals=visualsHtml;PANEL_EXTRA.kmap=kmapHtml;
/* 事件 */
function lrender(){WS.learning.title=COURSES[S.lc].title;render()}
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const k=km();const c=COURSES[S.lc];
  switch(b.dataset.act){
    case 'lcSel':S.lc=b.dataset.id;S.ws='learning';lrender();break;
    case 'lChap':{const i=+b.dataset.i;k.chap=i<0?null:i;if(S.ws!=='learning')S.ws='learning';openPanel('course');render();setTimeout(()=>{const g=document.querySelector('.chap')?.closest('.gbody');if(g)g.scrollTop=0},10);break}
    case 'openPanelV':openPanel('visuals');render();break;
    
    case 'lFs':S.lst.fs=Math.max(14,Math.min(21,S.lst.fs+(+b.dataset.d)));renderMain();break;
    case 'lSerif':S.lst.serif=!S.lst.serif;renderMain();break;
    case 'lPlay':openPlayer(b.dataset.id);break;
    case 'pClose':lplay=null;renderPlayer();break;
    case 'pStep':{const dg=DIAG.find(x=>x.id===lplay.id);lplay.step=Math.max(0,Math.min(dg.steps-1,lplay.step+(+b.dataset.d)));renderPlayer();break}
    case 'pPlay':{lplay.playing=!lplay.playing;clearInterval(ptimer);if(lplay.playing){const dg=DIAG.find(x=>x.id===lplay.id);if(lplay.step>=dg.steps-1)lplay.step=0;ptimer=setInterval(()=>{if(!lplay){clearInterval(ptimer);return}if(lplay.step>=dg.steps-1){lplay.playing=false;clearInterval(ptimer)}else lplay.step++;renderPlayer()},matchMedia('(prefers-reduced-motion: reduce)').matches?2500:1600)}renderPlayer();break}
    case 'pVoice':lplay.voice=!lplay.voice;renderPlayer();break;
    case 'vTheme':S.vtheme=b.dataset.t;renderMain();break;
    case 'vFilter':S.vf=b.dataset.k;renderMain();break;
    case 'vLegend':legendModal();break;
    case 'legClose':document.getElementById('llegend')?.remove();break;
    case 'kmMode':k.mode=b.dataset.m;if(S.ws!=='learning')S.ws='learning';openPanel('kmap');render();break;
    case 'kmFilter':k.filter=b.dataset.f;renderMain();break;
    case 'kmZoom':k.zoom=+b.dataset.d===0?1:Math.max(.6,Math.min(1.6,k.zoom+(+b.dataset.d)*.15));renderMain();break;
    case 'kmNode':k.sel=b.dataset.id;lplay=null;renderPlayer();if(S.ws!=='learning')S.ws='learning';openPanel('kmap');render();break;
    case 'kmNodeClose':k.sel=null;renderMain();break;
    case 'kmIso':{const s=kstats();if(s.iso.length){k.sel=s.iso[0];k.mode='review';k.rv.node=s.iso[0]}openPanel('kmap');render();break}
    case 'kmKnown':{const id=b.dataset.id;k.unknown=k.unknown.includes(id)?k.unknown.filter(x=>x!==id):[...k.unknown,id];renderMain();break}
    case 'kmTrunk':k.trunkSet=true;c.trunk.forEach(([id])=>{if(!k.joined.includes(id))k.joined.push(id)});renderMain();renderSide();toast(`已在知识网上立了 ${c.trunk.length} 个主干点`);break;
    case 'kmExtract':k.hookDone=true;for(let i=0;i<c.hook.auto&&i<c.more.length;i++){const id=c.more[i%c.more.length][0];if(!k.joined.includes(id))k.joined.push(id)}
      c.more.slice(0,4).forEach(([id],i)=>{const tgt=c.trunk[i%c.trunk.length][0];if(!k.links.some(l=>l.a===tgt&&l.b===id))k.links.push({a:tgt,b:id,t:'组成',x:'自动接入',s:'pending',mine:false})});renderMain();renderSide();break;
    case 'kmSugType':{const i=+b.dataset.i;k.hookDec[i]={...(k.hookDec[i]||{}),t:b.dataset.t};renderMain();break}
    case 'kmSug':{const i=+b.dataset.i,[a,bb,t,x]=c.hook.sugg[i];const d=k.hookDec[i]||{};d.v=b.dataset.v;k.hookDec[i]=d;if(d.v==='ok'){k.links.push({a,b:bb,t:d.t||t,x,s:'ok',mine:true});[a,bb].forEach(id=>{if(!isKnown(id)&&!k.joined.includes(id))k.joined.push(id)})}renderMain();renderSide();break}
    case 'kmAskSave':{const v=document.getElementById('kmAsk').value.trim();if(!v)return toast('先写一句');const [a,bb,t]=c.hook.ask;k.links.push({a,b:bb,t,x:v,s:'ok',mine:true});if(!k.joined.includes(a))k.joined.push(a);renderMain();renderSide();toast('已变成一条「'+t+'」联系');break}
    case 'kmFq':k.fq=+b.dataset.i;k.ftext=null;k.fres=null;k.broken=[];renderMain();renderSide();break;
    case 'kmCheck':{const f=c.feyn[k.fq];const t=document.getElementById('kmFt').value;k.ftext=t;const hit=f.chain.map(([,re])=>re.test(t));k.fres={hit,ok:hit.filter(Boolean).length};k.broken=[...new Set(f.chain.filter((_,i)=>!hit[i]).map(x=>x[2]))];if(!k.joined.includes(f.chain[1][2]))k.joined.push(f.chain[1][2]);renderMain();renderSide();break}
    case 'kmBrokenReview':k.mode='review';k.rv.node=k.broken.find(id=>k.joined.includes(id))||k.joined[0];toast(`已把 ${k.broken.length} 个断口加进今天的复习`);renderMain();break;
    case 'kmReviewNode':k.mode='review';k.rv={node:b.dataset.id,to:null,type:null,text:''};k.sel=b.dataset.id;openPanel('kmap');render();break;
    case 'kmRvType':k.rv.type=b.dataset.t;k.rv.text=document.getElementById('kmRvT').value;renderMain();break;
    case 'kmRvSugg':{const [to,t,x]=c.revSugg;k.rv.to=to;k.rv.type=t;k.rv.text=x;renderMain();break}
    case 'kmRvAdd':{const id=b.dataset.id,to=document.getElementById('kmTo').value,x=document.getElementById('kmRvT').value.trim();if(!x)return toast('用一句话说明这条联系');k.links.push({a:id,b:to,t:b.dataset.t,x,s:'ok',mine:true});k.broken=k.broken.filter(n=>n!==id&&n!==to);k.rv={node:null,to:null,type:null,text:''};renderMain();renderSide();toast(`「${nodeName(id)}」多了一个「${b.dataset.t}」角度，下次复习推后`);break}
    case 'kmIq':k.iq=+b.dataset.i;k.ians='';k.istage=0;renderMain();break;
    case 'kmAnswer':k.ians=document.getElementById('kmIa').value;if(!k.ians.trim())return toast('先写下你的回答');k.istage=1;renderMain();break;
    case 'kmFollow':k.istage=2;renderMain();break;
  }});
document.addEventListener('change',e=>{const t=e.target;if(t.dataset&&t.dataset.act==='lcSelect'){S.lc=t.value;lrender()}
  if(!lplay)return;if(t.dataset.act==='pSeek'){lplay.step=+t.value;renderPlayer()}if(t.dataset.act==='pRangeT'){lplay.range=t.checked;renderPlayer()}});
document.addEventListener('input',e=>{const t=e.target;if(lplay&&t.dataset&&t.dataset.act==='pQ'){lplay.q=+t.value;renderPlayer()}if(t.id==='kmFt')km().ftext=t.value});
document.addEventListener('keydown',e=>{if(e.key==='Escape'){if(document.getElementById('llegend')){document.getElementById('llegend').remove();return}if(lplay){lplay=null;renderPlayer()}}
  if((e.key==='Enter'||e.key===' ')&&e.target.matches&&e.target.matches('g[data-act=kmNode]')){e.preventDefault();e.target.dispatchEvent(new MouseEvent('click',{bubbles:true}))}});
document.addEventListener('click',e=>{if(e.target.classList&&e.target.classList.contains('lmodal')){if(e.target.id==='lplayer'){lplay=null;renderPlayer()}else e.target.remove()}});
/* 章节里选中文字：问 / 记为待弄懂 / 加入挂接 */
document.addEventListener('mouseup',e=>{if(!e.target.closest('.chb'))return;const old=document.getElementById('selpop');if(old)old.remove();const sel=getSelection();const t=sel&&String(sel).trim();if(!t||t.length<3)return;
  const rc=sel.getRangeAt(0).getBoundingClientRect();const d=document.createElement('div');d.id='selpop';d.className='selbar';d.style.cssText=`position:fixed;margin:0;z-index:80;left:${Math.max(8,Math.min(innerWidth-330,rc.left))}px;top:${Math.max(8,rc.top-48)}px`;
  d.innerHTML=`<button class="primary" data-act="askPick" data-q="${esc(t)}">${ic('ask',14)}问</button><button data-act="toast" data-msg="已记为待弄懂，学习教练会在复习时问你">记为待弄懂</button><button data-act="toast" data-msg="已作为材料加入「挂接」，可抽取知识点和联系">加入挂接</button>`;document.body.appendChild(d)});

/* ---------- 学习工作面补全：导入 / 起草审核 / 逐句出处 / 考核制掌握度 / 校准 / 图解讲解与板书 / 配音 / 公开站 / 笔记 / 手机端 / 总览 ---------- */
P.gear='<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>';
P.phone='<rect x="6" y="2" width="12" height="20" rx="2"/><path d="M11 18h2"/>';
P.medal='<circle cx="12" cy="15" r="6"/><path d="M8.5 10.5 6 2h4l2 5 2-5h4l-2.5 8.5"/>';
P.board='<rect x="2" y="4" width="20" height="13" rx="1"/><path d="M8 21h8M12 17v4M6 9h6M6 12h9"/>';
P.stop='<rect x="6" y="6" width="12" height="12" rx="1"/>';
P.wand='<path d="M15 4V2M15 16v-2M8 9h2M20 9h2M17.8 11.8 19 13M15 9h.01M17.8 6.2 19 5M3 21l9-9M12.2 6.2 11 5"/>';
/* 学习教练对话与上下文跟着课程走 */
MSG.learning.g=[{by:'co',t:'08:30',text:'早。MySQL 八股今天有 1 个孤立点「B+ 树索引」，还有 5 条联系等你判断。先从孤立点开始？'},{me:1,text:'好，用我懂的讲一下 B+ 树。'},
 {by:'co',t:'08:31',text:'从你懂的「二叉搜索树」说起：它把二分变成了树，但一层只分两叉。数据在磁盘上按页读（你懂的「磁盘 IO 与页」），树每深一层就多一次 IO。B+ 树让一个节点就是一页、一页放上千个键，于是只有 3 层。',card:'<button class="ref" data-act="kmNode" data-id="bpt">'+ic('network',15)+'<span style="flex:1">打开节点卡：B+ 树索引</span><span class="small muted">L0 孤立</span></button>'}];
Object.defineProperty(CTX,'learning',{get(){const c=COURSES[S.lc],k=km();return c.title+(k.chap!==null&&k.chap>=0?' · 第 '+(k.chap+1)+' 章':k.sel?' · '+nodeName(k.sel):'')},configurable:true});
SUGS.learning=['用我懂的讲一遍','出 3 道诊断题','给孤立点补联系'];
/* 设置与考核数据 */
S.lcfg={thr:.85,types:['组成','举例','前置'],batch:5,auto:true,applied:[]};
S.voice={engine:'browser',voice:'默认中文',rate:1,read:'caption+explain',sync:true};
S.pub={where:'instance',map:'partial',published:false,confirm:false,domain:'learn.example.com'};
const LV=[['L0','孤立','只能机械记忆'],['L1','接入','有 1 条以上确认过的联系'],['L2','理解','3 种以上角度，费曼因果链完整'],['L3','掌握','复习 2 次以上记得率 ≥ 90%，面试追问通过'],['L4','熟练','6 种角度齐全，两次面试通过']];
function kx(){const k=km();if(!k.x){k.x={confirmed:[],diag:null,local:false,pan:[0,0],q:'',mem:{},feynPass:[],intPass:[],note:null,outline:{},rev:{},draft:{},calib:false,fu:0,fuAns:[]};
  if(S.lc==='mysql'){k.x.mem={bpt:{S:.8,due:'今天',reps:1,ret:1}}}if(S.lc==='sg'){k.x.mem={task:{S:9,due:'12/27',reps:3,ret:1},mp:{S:4,due:'12/21',reps:2,ret:.95},mrk:{S:3,due:'12/20',reps:2,ret:.92},tail:{S:1.2,due:'今天',reps:1,ret:1},gate:{S:2,due:'12/19',reps:2,ret:.9}};k.x.feynPass=['mp'];k.x.intPass=[]}}return k.x}
function mastery(id){const k=km(),x=kx();const conf=k.links.filter(l=>(l.a===id||l.b===id)&&l.s!=='pending').length;const a=angles(id).length;const m=x.mem[id]||{reps:0,ret:0};const ints=x.intPass.filter(n=>n===id).length;
  const chk=[[1,'至少 1 条确认过的联系',conf>=1],[2,'3 种以上角度',a>=3],[2,'费曼因果链完整',x.feynPass.includes(id)],[3,'复习 2 次以上且记得率 ≥ 90%',m.reps>=2&&m.ret>=.9],[3,'面试追问通过',ints>=1],[4,'6 种角度齐全',a>=6],[4,'两次面试通过',ints>=2]];
  let lv=0;for(let L=1;L<=4;L++){if(chk.filter(c=>c[0]===L).every(c=>c[2]))lv=L;else break}return {lv,chk}}
const lvPill=l=>`<span class="lvp lv${l}">${LV[l][0]} ${LV[l][1]}</span>`;
/* 课程补充数据：章节正文（逐句出处）与草稿 */
const CITE_SRC='MySQL 面试题整理.md';
const CH={
 'mysql-0':{secs:[
  {h:'先从你懂的说起',items:[['p',[['[[k1|有序数组]]能二分查找，[[k2|二叉搜索树]]把二分变成了树。',{k:'link',a:'k1',b:'k2',q:'有序数组二分 → 二叉搜索树（类比）'}],['它们都靠「有序」来快速缩小范围。',{k:'chap',q:'旧知识：有序数组二分'}]]],
   ['p',[['问题出在磁盘上：数据按页存放，读一页就是一次[[k4|磁盘 IO]]，树每往下一层就要读一页。',{k:'src',q:'InnoDB 用 B+ 树组织索引……'}],['二叉树一层只分两叉，一百万行要二十层左右，也就是二十次 IO。',null]]],['sum','慢的不是比较，是每层一次 IO。'],['conf','你确认的联系：磁盘 IO → B+ 树']]},
  {h:'把树压扁',items:[['board'],['p',[['[[bpt|B+ 树]]让一个节点就是一页（InnoDB 默认 16KB）。',{k:'src',q:'InnoDB 用 B+ 树组织索引'}],['非叶子节点只放键和指针，一页能放一千多个，于是树只需要 3 到 4 层。',{k:'feyn',q:'费曼链第 2 环：B+ 树多叉、矮胖，一层一次 IO'}],['按每行 1KB 估算，3 层的 B+ 树大约能放两千万行。',{k:'calc',q:'估算：1170 × 1170 × 16 ≈ 2,190 万（示意数值）'}]]],['sum','多叉、矮胖：一层一次 IO，层数少。']]},
  {h:'叶子串成链表',items:[['p',[['所有数据都在叶子上，叶子按键有序，并用指针连成链表。',{k:'src',q:'主键索引（聚簇索引）的叶子存整行'}],['范围查询找到起点后顺着链表往右走，不用回到根。',{k:'diag',q:'图解：B+ 树等值查找和范围扫描 · 第 4 步'}],['这正是它和[[k3|哈希表]]的对立：哈希只能做等值查询。',{k:'link',a:'k3',b:'bpt',q:'哈希表 ⟷ B+ 树（对立）'}]]],['sum','有序 + 链表 = 范围查询和排序。'],['conf','你确认的联系：哈希 ⟷ B+ 树']]},
  {h:'三句话总结',items:[['l3',['B+ 树快，是因为它矮：一层一次 IO，3 层放得下千万级行。','叶子有序并串成链表，所以能做范围查询，哈希做不到。','二级索引只存主键，要回表；联合索引要从最左列用起。']]]}]},
 'sg-1':{secs:[
  {h:'先从你懂的说起',items:[['p',[['[[g1|图神经网络]]里，每个节点从邻居收集消息、聚合后更新自己。',{k:'doc',d:'D-03',q:'方法范式：消息传递 GNN——物体、边节点交替聚合'}],['场景图里节点是物体，边是物体之间的关系。',{k:'doc',d:'D-04',q:'3DSSG：160 个物体类，26 个谓词'}]]],['sum','[[mp|消息传递]]就是「收集 → 聚合 → 更新」。']]},
  {h:'给消息加门控',items:[['p',[['问题在聚合：[[tail|长尾谓词]]的边很少，它们的消息会被高频关系淹没。',{k:'paper',to:'h-k1',q:'We argue that rare relations are drowned out during aggregation…'}],['论文给每条边算一个和消息同维的[[gate|门控]]，按通道缩放消息。',{k:'paper',to:'h-c1',q:'an edge-aware gate that scales every message…'}]]],['pipe'],
   ['p',[['它和[[g2|注意力机制]]的区别：注意力在邻居之间归一化；门控各边独立，不归一化。',{k:'link',a:'g2',b:'gate',q:'注意力机制 ⟷ 边特征门控（对立，待验证）'}],['这个改动在我们的 edge-pool-v2 上让尾部 mR@50 提升了 4.43。',{k:'research',key:'var:edge-pool/v2',q:'edge-pool-v2 第 34 轮：尾部 mR@50 14.14（基线 B-02 +4.43）'}]]],['sum','门控让罕见关系保住信号，不需要重采样。'],['rel',['var:edge-pool/v2','find:F-01','claim:C-02']]]}]}};
const DRAFT={'mysql-1':{outline:[['先要懂什么','前置',['bpt']],['由什么组成','组成',['clu']],['为什么这样设计','因果',['k4']],['像什么','类比',[]],['和什么不同','对立',['sec']],['举例','举例',[]]],
  secs:[{h:'先要懂什么',p:[['聚簇索引建立在[[bpt|B+ 树]]之上：一个节点就是一页。',{k:'link',a:'bpt',b:'clu',q:'B+ 树索引 → 聚簇索引（前置）'}],['所以先要知道 B+ 树的叶子按键有序。',{k:'chap',q:'第 1 章 · 叶子串成链表'}]]},
   {h:'由什么组成',p:[['InnoDB 的主键索引就是聚簇索引，它的叶子里存的是整行数据。',{k:'src',q:'主键索引（聚簇索引）的叶子存整行'}],['一张表只能有一个聚簇索引。',null]],alt:[['InnoDB 的主键索引就是聚簇索引，它的叶子里存的是整行数据。',{k:'src',q:'主键索引（聚簇索引）的叶子存整行'}],['数据行本身就按主键顺序存放在叶子里，所以一张表只能有一个聚簇索引。',{k:'src',q:'主键索引（聚簇索引）的叶子存整行（推论，已注明）'}]]},
   {h:'和什么不同',p:[['[[sec|二级索引]]的叶子只存主键，查到后要[[back|回表]]；聚簇索引不用。',{k:'src',q:'二级索引的叶子只存主键，查到后需要回表'}],['这也是为什么按主键查询通常最快。',{k:'feyn',q:'你的费曼讲解：「主键查一次就拿到整行」'}]]},
   {h:'举例',p:[['按 id 查用户时，一次 B+ 树查找就拿到整行，不用再查别的树。',null]]}]}};
let citeList=[];
function citeHtml(c){if(!c)return '';citeList.push(c);const i=citeList.length;return `<sup class="cite" data-act="cite" data-i="${i-1}" title="出处 ${i}">${i}</sup>`}
function sent(t){return esc(t).replace(/\[\[(\w+)\|([^\]]+)\]\]/g,(_,id,txt)=>term(id,txt))}
function sentHtml([t,c],mark){return c?`<span class="snt">${sent(t)}${citeHtml(c)}</span>`:`<span class="snt nocite" title="这句没有出处，默认不会公开">${sent(t)}<sup class="nocite-tag">无出处</sup></span>`}
const CK={src:'材料原文',link:'确认过的联系',feyn:'你的费曼讲解',chap:'本课已有内容',calc:'估算（示意数值）',diag:'图解',doc:'研究库文档',paper:'论文原文',research:'研究档案'};
function citePop(i,rect){const c=citeList[i];document.getElementById('citepop')?.remove();const d=document.createElement('div');d.id='citepop';d.className='ctxmenu';d.style.cssText=`width:300px;padding:12px;gap:6px;left:${Math.min(innerWidth-310,rect.left)}px;top:${rect.bottom+6}px`;
  const go=c.k==='src'?`<button class="btn sm2" data-act="toast" data-msg="原型：打开 ${CITE_SRC} 并高亮这一句">跳到原文</button>`:c.k==='paper'?`<button class="btn sm2" data-act="goPaper" data-to="${c.to}">跳到论文原句</button>`:c.k==='doc'?`<button class="btn sm2" data-act="go" data-k="doc:${c.d}">打开 ${c.d}</button>`:c.k==='link'?`<button class="btn sm2" data-act="kmNode" data-id="${c.b}">在知识网里看</button>`:c.k==='research'?`<button class="btn sm2" data-act="go" data-k="${c.key}">打开档案</button>`:c.k==='diag'?`<button class="btn sm2" data-act="lPlay" data-id="bpt-d">打开图解</button>`:'';
  d.innerHTML=`<span class="small muted">出处 ${i+1} · ${CK[c.k]}</span><blockquote class="ansq" style="margin:0">${esc(c.q)}</blockquote>${c.k==='src'?`<span class="small muted">${CITE_SRC} · 第 1 段 · 引文不超过 2 句</span>`:''}${go}`;document.body.appendChild(d)}
/* 章节：定稿正文 / 大纲 / 草稿与逐节审核 */
chapterHtml=function(){const c=COURSES[S.lc],k=km(),x=kx(),i=k.chap,ch=c.chapters[i];const st=S.lst||(S.lst={fs:16,serif:false});const key=c.id+'-'+i;citeList=[];
  let body='',stat=ch[2];const dr=DRAFT[key];
  if(CH[key]){body=CH[key].secs.map(s=>`<h3>${s.h}</h3>`+s.items.map(it=>{const [t,v]=it;
    if(t==='p')return `<p>${v.map(sentHtml).join('')}</p>`;if(t==='sum')return `<div class="lsum"><b>小结</b><span>${sent(v)}</span></div>`;if(t==='conf')return `<div class="lks"><span class="lconf">${ic('link2',13)}${v}</span></div>`;
    if(t==='l3')return `<ol class="l3">${v.map(z=>`<li>${z}</li>`).join('')}</ol>`;if(t==='rel')return `<div class="lks"><span class="small muted">相关研究</span>${v.map(q=>lk(q,1)).join('')}</div>`;
    if(t==='board'){const pl=k.player||{id:15,range:true,step:3};return `<div class="board"><div class="boardh"><span>B+ 树：一次查询只读 3 页</span><span style="display:flex;gap:6px"><button class="btn primary sm2" data-act="lBoard">${ic('board',13)}播放板书讲解</button><button class="btn sm2" data-act="lPlay" data-id="bpt-d">${ic('play',13)}交互图解</button></span></div>${bptSvg(pl.id,pl.range,pl.step)}</div>`}
    if(t==='pipe')return `<div class="board"><div class="boardh"><span>论文图 1 · Pipeline</span><button class="btn sm2" data-act="goPaper" data-to="fig-1">${ic('target',13)}在论文里看</button></div><div class="pipe" style="margin:0">${['点云','物体 / 边嵌入','门控消息传递 × L','节点 / 边分类','场景图'].map((z,j)=>`${j?'<span class="arr">→</span>':''}<div class="stage${j===2?' key':''}"><b>${z}</b></div>`).join('')}</div></div>`;return ''}).join('')).join('')}
  else if(dr&&x.draft[key]){stat='草稿';const rv=x.rev[key]||(x.rev[key]={});
    body=`<div class="draftbar"><b>${ic('wand',14)} 学习教练起草的草稿</b><span class="small muted">每句标出处；无出处的句子默认不会公开。逐节审核后定稿。</span></div>`+dr.secs.map((s,si)=>{const r=rv[si]||{st:'pending'};const p=r.rewritten&&s.alt?s.alt:s.p;
      return `<section class="dsecx ${r.st}"><div class="dsech"><h3>${s.h}</h3><span class="pill2 ${r.st==='ok'?'run':r.st==='wrong'?'bad2':''}">${r.st==='ok'?'已采纳':r.st==='wrong'?'有误':'待审核'}</span>${r.rewritten?'<span class="pill2 f-open">已按反馈重写</span>':''}</div><p>${p.map(sentHtml).join('')}</p>
        ${r.st==='wrong'&&!r.rewritten?`<div class="fbk"><label class="small muted" for="fb-${si}">哪里不对（会作为重写约束）</label><input id="fb-${si}" class="field" value="${esc(r.fb||'')}" placeholder="例如：「只能有一个」需要说明原因"><button class="btn primary sm2" data-act="dRewrite" data-s="${si}">重写这一节</button></div>`
        :`<div class="dact"><button class="btn sm2" data-act="dRev" data-s="${si}" data-v="ok">${ic('check',13,2)}采纳</button><button class="btn sm2" data-act="dRev" data-s="${si}" data-v="wrong">有误</button>${r.fb?`<span class="small muted">你的反馈：${esc(r.fb)}</span>`:''}</div>`}</section>`}).join('');
    const pend=dr.secs.filter((_,si)=>!rv[si]||rv[si].st!=='ok').length;const noc=dr.secs.reduce((n,s,si)=>n+((rv[si]&&rv[si].rewritten&&s.alt)?s.alt:s.p).filter(z=>!z[1]).length,0);
    body+=`<div class="chend"><b>定稿</b><span class="small muted">${pend?`还有 ${pend} 节未采纳`:'全部采纳'} · ${noc} 句无出处（公开站默认去掉）</span>${x.finConfirm===key?`<span class="small badc">仍有未采纳的节，确定定稿？会记录审核状态快照。</span><button class="btn primary sm2" data-act="dFinal" data-f="1">确定定稿</button><button class="btn sm2" data-act="dFinalNo">再看看</button>`:`<button class="btn primary sm2" data-act="dFinal">定稿</button>`}</div>`}
  else if(dr){const ol=x.outline[key];
    body=`<div class="draftbar"><b>这一章只有大纲</b><span class="small muted">按知识网里已接受的联系，从「先要懂什么」到「举例」排出结构，再让学习教练逐节起草。</span></div>
    ${ol?`<ol class="outl">${dr.outline.map(([h,t,ns])=>`<li><b>${h}</b><span class="pill2" style="color:var(${LTC[t]})">${t}</span>${ns.length?ns.map(n=>`<button class="lk lk-topic" data-act="kmNode" data-id="${n}">${ic('network',13)}<span>${nodeName(n)}</span></button>`).join(''):'<span class="small badc">还没有这类联系，起草时会提示你补</span>'}</li>`).join('')}</ol>
      <button class="btn primary" data-act="dDraft">${ic('wand',15)}让学习教练起草</button>`:`<button class="btn primary" data-act="dOutline">${ic('network',15)}按联系排大纲</button>`}`}
  else body=`<div class="empty">${ic('pen',22)}<p>这一章还没写。在知识网「挂接」里接入相关知识点后，可以按联系排大纲并起草。</p><button class="btn" data-act="kmMode" data-m="hook">去挂接</button></div>`;
  const lvAvg=km().joined.length?Math.round(km().joined.reduce((s,id)=>s+mastery(id).lv,0)/km().joined.length*10)/10:0;
  return `<div class="pad"><article class="chap${st.serif?' serif':''}" style="--lfs:${st.fs}px"><div class="small muted"><button class="link" data-act="lChap" data-i="-1">${c.cover}</button> / 第 ${i+1} 章</div>
    <h2 class="cht">${ch[0]}</h2><div class="chm"><span class="small muted">${ch[1]||'只有大纲'}</span><span class="pill2 ${stat==='定稿'?'run':stat==='草稿'?'f-open':''}">${stat==='大纲'?'只有大纲':stat}</span>
      <span class="chtools"><button class="tool" data-act="lSpeak" aria-pressed="${!!S.speaking}">${ic(S.speaking?'stop':'speaker',14)}${S.speaking?'停止':'朗读'}</button><button class="tool" data-act="lFs" data-d="-1" aria-label="缩小字号">A−</button><button class="tool" data-act="lFs" data-d="1" aria-label="放大字号">A+</button><button class="tool" data-act="lSerif" aria-pressed="${st.serif}">衬线</button><button class="tool" data-act="lReader" aria-pressed="${!!S.readerView}">读者视图</button></span></div>
    <div class="chb${S.readerView?' readerv':''}">${body}</div>
    ${CH[key]?`<div class="chend"><b>读完了？</b><span class="small muted">本章知识点平均掌握 L${lvAvg}，有 ${km().joined.filter(id=>angles(id).length<2).length} 个角度还不够。</span><button class="btn primary sm2" data-act="kmMode" data-m="review">进入复习</button>${i<c.chapters.length-1?`<button class="btn sm2" data-act="lChap" data-i="${i+1}">${c.chapters[i+1][0]} →</button>`:''}</div>`:''}</article></div>`};
/* 课程总览：掌握度、笔记可打开 */
const _course=courseHtml;
courseHtml=function(){const k=km(),x=kx(),c=COURSES[S.lc];if(k.chap!==null)return chapterHtml();if(x.note!==null)return noteHtml();
  let h=_course();let n=0;h=h.replace(/<div class="lnote">/g,()=>`<div class="lnote" role="button" tabindex="0" data-act="lNote" data-i="${n++}">`);
  const ls=k.joined.map(id=>mastery(id).lv);const dist=[0,1,2,3,4].map(l=>ls.filter(v=>v===l).length);
  h=h.replace('<div class="lbtns">',`<div class="mbar" title="考核制掌握度">${dist.map((v,l)=>v?`<span class="lv${l}" style="flex:${v}">${LV[l][0]} ${v}</span>`:'').join('')||'<span class="muted small" style="flex:1">还没有接入的知识点</span>'}</div><p class="small muted" style="margin:0 0 10px">考核制掌握度：${LV.map(v=>v[0]+' '+v[1]).join(' · ')}。<button class="link" data-act="lLevels">怎么考核</button></p><div class="lbtns">`);
  return h};
PANEL_EXTRA.course=()=>courseHtml();
/* 双链笔记 */
const NOTES={mysql:[{t:'回表到底多了什么',m:'12 月 15 日 · 复习笔记',pub:true,body:'用[[sec|二级索引]]查到的是主键，不是整行。要拿主键再去[[clu|聚簇索引]]查一次，这一次就是[[back|回表]]。\n如果要的列都在二级索引里，就是[[cover|覆盖索引]]，省掉回表。\n和[[bpt|B+ 树]]的关系：两棵都是 B+ 树，只是叶子里存的东西不同。'},{t:'redo 和 binlog 别混',m:'12 月 13 日 · 阅读笔记',pub:false,body:'[[redo|redo log]] 是 InnoDB 的物理日志，管崩溃恢复。[[binlog|binlog]] 是 Server 层的逻辑日志，管复制和备份。\n两份要靠[[2pc|两阶段提交]]保持一致。'}],sg:[{t:'门控和 GAT 的区别',m:'12 月 17 日 · 学习笔记',pub:false,body:'[[gate|门控]]逐通道、各边独立；[[g2|注意力机制]]每条边一个标量，在邻居间归一化。'}],tf:[]};
function noteHtml(){const x=kx(),nt=NOTES[S.lc][x.note];const ids=[...nt.body.matchAll(/\[\[(\w+)\|/g)].map(m=>m[1]);
  return `<div class="pad"><article class="chap" style="--lfs:16px"><div class="small muted"><button class="link" data-act="lNoteBack">${COURSES[S.lc].cover}</button> / 双链笔记</div>
   <h2 class="cht">${nt.t}</h2><div class="chm"><span class="small muted">${nt.m} · 提到 ${new Set(ids).size} 个知识点</span><label class="chk" style="margin-left:auto"><input type="checkbox" data-act="noteTog" ${nt.pub?'checked':''}> 公开</label><button class="tool" data-act="noteEdit" aria-pressed="${!!x.noteEdit}">${ic('pen',14)}${x.noteEdit?'完成':'编辑'}</button></div>
   ${x.noteEdit?`<label class="sr-only" for="noteTa">笔记正文</label><textarea id="noteTa" class="kta" rows="8">${esc(nt.body)}</textarea><p class="small muted">用 [[知识点id|显示文字]] 链接知识点，例如 [[bpt|B+ 树]]。</p>`:`<div class="chb">${nt.body.split('\n').map(p=>`<p>${sent(p)}</p>`).join('')}</div>`}
   <div class="lcard" style="margin-top:14px"><h3>提到的知识点</h3><div class="lks">${[...new Set(ids)].map(id=>`<button class="lk lk-topic" data-act="kmNode" data-id="${id}">${ic('network',13)}<span>${nodeName(id)}</span></button>`).join('')}</div></div></article></div>`}
/* 知识网：搜索、局部视图、拖动 */
const _graph=kmGraph;
kmGraph=function(){const k=km(),x=kx();let svg=_graph();
  if(x.local&&k.sel){const c=COURSES[S.lc];const nb=new Set([k.sel]);k.links.forEach(l=>{if(l.a===k.sel)nb.add(l.b);if(l.b===k.sel)nb.add(l.a)});const arr=[...nb].filter(i=>i!==k.sel);
    const pos={[k.sel]:[320,170]};arr.forEach((id,i)=>{const an=-Math.PI/2+i*2*Math.PI/Math.max(1,arr.length);pos[id]=[320+150*Math.cos(an),170+120*Math.sin(an)]});
    const es=k.links.filter(l=>pos[l.a]&&pos[l.b]).map(l=>{const [x1,y1]=pos[l.a],[x2,y2]=pos[l.b];return `<g class="ke"><line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" style="stroke:var(${LTC[l.t]})" class="${l.s==='pending'?'pend':''}" stroke-width="1.8"/><text x="${(x1+x2)/2}" y="${(y1+y2)/2-4}" class="kel" style="fill:var(${LTC[l.t]});opacity:1" text-anchor="middle">${l.t}</text></g>`}).join('');
    const ns=Object.entries(pos).map(([id,[x0,y0]])=>{const n=nodeName(id),w=Math.max(60,n.length*12+20);const cls=isKnown(id)?'kn old':id===k.sel?'kn joined sel':'kn joined';return `<g class="${cls}" data-act="kmNode" data-id="${id}" role="button" tabindex="0"><rect x="${x0-w/2}" y="${y0-13}" width="${w}" height="26" rx="13"/><text x="${x0}" y="${y0+4}" text-anchor="middle">${n}</text></g>`}).join('');
    svg=`<svg viewBox="0 0 640 340" class="kgsvg" role="img" aria-label="以 ${nodeName(k.sel)} 为中心的局部视图"><circle cx="320" cy="170" r="135" fill="none" stroke="var(--line)" stroke-dasharray="3 5"/>${es}${ns}</svg>`}
  if(x.q){const q=x.q.toLowerCase();svg=svg.replace(/<g class="(kn[^"]*)"([^>]*data-id="(\w+)"[^>]*)>/g,(m,cls,rest,id)=>nodeName(id).toLowerCase().includes(q)?`<g class="${cls} hitq"${rest}>`:`<g class="${cls} dimq"${rest}>`)}
  return `<div class="kpan" style="transform:translate(${x.pan[0]}px,${x.pan[1]}px)">${svg}</div>`};
const _kmap=kmapHtml;
kmapHtml=function(){const k=km(),x=kx();let h=_kmap();
  h=h.replace('<span class="small muted" style="margin-left:auto">点节点看详情</span>',`<label class="ksearch">${ic('searchS',13)}<span class="sr-only">搜索知识点</span><input id="kmQ" value="${esc(x.q)}" placeholder="搜知识点" autocomplete="off"></label><button class="btn sm2" data-act="kmLocal" aria-pressed="${x.local}" ${k.sel?'':'disabled title="先选中一个节点"'}>${x.local?'回到全图':'以选中点为中心'}</button>`);
  const ls=k.joined.map(id=>mastery(id).lv);
  h=h.replace('<div><span class="small muted">孤立点</span>',`<div><span class="small muted">考核通过（L2+）</span><b class="num">${ls.filter(v=>v>=2).length}<small> / ${k.joined.length}</small></b></div><div><span class="small muted">孤立点</span>`);
  return h};
PANEL_EXTRA.kmap=()=>kmapHtml();
/* 节点卡：考核与「用我懂的讲一遍」 */
const _card=nodeCard;
nodeCard=function(id){const k=km(),x=kx(),m=mastery(id);let h=_card(id);
  const known=k.links.filter(l=>(l.a===id&&isKnown(l.b))||(l.b===id&&isKnown(l.a))).map(l=>nodeName(l.a===id?l.b:l.a));
  const mm=x.mem[id];
  const exam=`<div class="exam"><div class="row"><b>${ic('medal',14)} 掌握度 ${lvPill(m.lv)}</b>${mm?`<span class="small muted">记忆强度 ${mm.S} 天 · 下次复习 ${mm.due}</span>`:''}</div>
    <ul class="examl">${m.chk.map(([L,t,ok])=>`<li class="${ok?'ok':''}"><span class="lvp lv${L}">${LV[L][0]}</span>${ok?ic('check',13,2):'○'} ${t}${ok?'':L<=m.lv+1?` <button class="link" data-act="${t.includes('费曼')?'kmMode':t.includes('面试')?'kmMode':t.includes('复习')?'kmReviewNode':'kmReviewNode'}" data-m="${t.includes('费曼')?'feynman':'interview'}" data-id="${id}">去考核</button>`:''}</li>`).join('')}</ul></div>
   <div class="explain"><button class="btn sm2" data-act="kmExplain" data-id="${id}">${ic('wand',13)}用我懂的讲一遍</button>${x.explain===id?`<p>${known.length?`从你懂的「${known.join('」「')}」说起：`:'你懂的点里还没有和它相连的，先补一条联系效果更好。'}${(COURSES[S.lc].trunk.find(t=>t[0]===id)||[,,'这个知识点'])[2]}。${k.links.filter(l=>l.a===id||l.b===id).map(l=>`它和「${nodeName(l.a===id?l.b:l.a)}」是${l.t}关系：${l.x}。`).join('')}</p><span class="small muted">由你确认过的联系组织，不引入新事实</span>`:''}</div>`;
  return h.replace('</div></div></div>',`</div></div>${exam}</div>`)};
/* 预习：冷启动诊断 */
const DIAGQ={mysql:[['k1','有序数组上能二分查找的前提是？',['数组有序','数组很短','元素不重复'],0],['k4','为什么读一页数据比内存比较慢得多？',['CPU 太慢','要一次磁盘 IO','页太大放不进内存'],1],['k6','「日志先行」指的是？',['先写日志再改数据页','先改数据页再写日志','只写日志不改数据'],0]],
  sg:[['g1','GNN 一层做的事情是？',['收集邻居消息并更新自己','只看自己的特征','随机丢掉边'],0],['g3','召回率衡量的是？',['找回了多少该找回的','找错了多少','跑得多快'],0],['g5','类别不平衡最常见的后果是？',['少数类学不好','多数类学不好','训练变快'],0]],tf:[]};
/* 挂接：接入设置与自动校准 */
function calibHtml(){const c=S.lcfg;const sugg=c.applied.length?null:{to:.82,why:'过去 30 天自动接入 42 条，你撤回 3 条（7%），低于目标 10%：可以把阈值降到 0.82，每周多自动接入约 6 条'};
  return `<div class="kbox calib"><div class="row"><b>${ic('gear',14)} 接入设置</b><label class="chk"><input type="checkbox" data-act="cfgAuto" ${c.auto?'checked':''}> 自动校准</label></div>
   <label class="small" style="display:flex;align-items:center;gap:10px;margin-top:8px">自动接入阈值 <b class="num">${c.thr.toFixed(2)}</b><input type="range" min="0.7" max="0.95" step="0.01" value="${c.thr}" data-act="cfgThr" style="flex:1"></label>
   <div class="small" style="margin:6px 0">适用类型 ${LT.map(t=>`<label class="chk"><input type="checkbox" data-act="cfgType" data-t="${t}" ${c.types.includes(t)?'checked':''}> ${t}</label>`).join(' ')}</div>
   <label class="small" style="display:flex;align-items:center;gap:10px">每次请你判断 <b class="num">${c.batch}</b> 条<input type="range" min="3" max="10" value="${c.batch}" data-act="cfgBatch" style="flex:1"></label>
   <div class="calt"><b class="small">AI 自评（按你的确认与撤回）</b><table class="ptab"><thead><tr><th scope="col">类型</th><th scope="col" class="r">自动接入</th><th scope="col" class="r">你撤回</th><th scope="col" class="r">准确率</th></tr></thead><tbody>
    ${[['组成',18,0],['举例',11,1],['前置',13,2],['因果',0,0],['类比',0,0],['对立',0,0]].map(([t,a,w])=>`<tr><th scope="row">${t}</th><td class="r num">${a||'—'}</td><td class="r num">${a?w:'—'}</td><td class="r num">${a?Math.round((a-w)/a*100)+'%':'只请你判断'}</td></tr>`).join('')}</tbody></table>
    ${c.auto&&sugg?`<div class="kfollow" style="margin-top:8px">${ic('wand',14)}<span style="flex:1">${sugg.why}</span><button class="btn primary sm2" data-act="cfgApply">采用</button></div>`:''}
    ${c.applied.map(a=>`<p class="small muted" style="margin:6px 0 0">${a}</p>`).join('')}
    <p class="small muted" style="margin:6px 0 0">校准规则：撤回率高于 10% 时提高阈值，低于 5% 且样本 ≥ 30 时降低，每次最多调整 0.03；因果、类比、对立永远只请你判断。</p></div></div>`}
/* 改造知识网模式内容 */
const _mode=kmModeHtml;
kmModeHtml=function(){const k=km(),x=kx(),c=COURSES[S.lc];let h=_mode();
  if(k.mode==='preview'){const dq=DIAGQ[S.lc]||[];
    h=h.replace(/<div class="kfilter">([\s\S]*?)<\/div><\/div>/,(m,inner)=>`<div class="kfilter">${c.known.map(([id,n])=>{const un=k.unknown.includes(id),cf=x.confirmed.includes(id);return `<button aria-pressed="${!un}" data-act="kmKnown" data-id="${id}" title="${un?'不太懂：变成要学的点':cf?'已确认懂':'从记忆推断，点一下改成不太懂'}">${un?'？':cf?ic('check',12,2):'≈'} ${n}${!un&&!cf?'<small class="muted"> 推断</small>':''}</button>`}).join('')}</div>
      ${dq.length?(x.diag?`<div class="diag">${dq.map(([id,q,opts,ans],qi)=>{const a=x.diag[qi];return `<div class="qzq"><b>${qi+1}. ${q}</b>${opts.map((o,oi)=>`<button class="opt ${a===undefined?'':oi===ans?'right':a===oi?'wrong':''}" data-act="diagA" data-q="${qi}" data-o="${oi}" ${a!==undefined?'disabled':''}>${o}</button>`).join('')}</div>`}).join('')}</div>`
        :`<button class="btn sm2" data-act="diagStart">${ic('check2',14)}做 ${dq.length} 道诊断题确认（约 1 分钟）</button><p class="small muted" style="margin:6px 0 0">≈ 表示从你的记忆和历史会话推断为已懂，答对就转为「已确认」，答错会变成要学的点。</p>`):''}</div>`)}
  if(k.mode==='hook'&&c.hook){h=h.replace('<h3 class="kmh">挂接：接进旧网</h3>',`<div class="row"><h3 class="kmh">挂接：接进旧网</h3><button class="btn sm2" data-act="cfgOpen" aria-pressed="${!!x.calib}">${ic('gear',14)}接入设置</button></div>`);if(x.calib)h=h.replace('<p class="muted">从材料里',calibHtml()+'<p class="muted">从材料里');
    h=h.replace(/已自动接入 (\d+) 条高把握的联系/,`已自动接入 $1 条高把握的联系（阈值 ${S.lcfg.thr.toFixed(2)} · ${S.lcfg.types.join('、')}）`)}
  if(k.mode==='review'){const q=[...k.joined].sort((a,b)=>angles(a).length-angles(b).length);const cur=k.rv.node&&q.includes(k.rv.node)?k.rv.node:q[0];if(cur){
    const pend=k.links.filter(l=>l.s==='pending').sort((p,q)=>((q.a===cur||q.b===cur)-(p.a===cur||p.b===cur))).slice(0,S.lcfg.batch);const mm=x.mem[cur];
    const box=`${pend.length?`<div class="kbox verify"><b>${ic('link2',14)} 顺带验证 ${pend.length} 条自动接入的联系</b><span class="small muted"> · 每次最多 ${S.lcfg.batch} 条（接入设置里可改），和当前节点相关的排前面</span>${pend.map(l=>{const i=k.links.indexOf(l);return `<div class="ksr" style="margin-top:6px"><span class="kn2 old">${nodeName(l.a)}</span><span class="karrow" style="color:var(${LTC[l.t]})">${l.t} →</span><span class="kn2">${nodeName(l.b)}</span><span class="small muted">${l.x}</span><span style="margin-left:auto;display:flex;gap:6px"><button class="btn sm2" data-act="vfy" data-i="${i}" data-v="ok">对</button><button class="btn sm2" data-act="vfy" data-i="${i}" data-v="no">不对，撤回</button></span></div>`}).join('')}</div>`:''}
      <div class="kbox"><div class="row"><b>${ic('medal',14)} ${nodeName(cur)} · 掌握度 ${lvPill(mastery(cur).lv)}</b><span class="small muted">${mm?`记忆强度 ${mm.S} 天 · 复习 ${mm.reps} 次 · 下次 ${mm.due}`:'还没有复习记录'}</span></div><p class="small muted" style="margin:4px 0 0">复习时既补角度，也按 FSRS 记录记忆强度；角度 ≤ 1 种的点间隔不超过 1 天。</p></div>`;
    h=h.replace('<div class="kbox"><div class="row"><b>这次补一个',box+'<div class="kbox"><div class="row"><b>这次补一个')}}
  if(k.mode==='feynman'&&k.fres){const t=k.ftext||'';const f=c.feyn[k.fq];const sents=t.split(/[。！？\n]/).filter(Boolean);
    f.chain.forEach(([s,re])=>{if(!k.fres.hit[f.chain.findIndex(z=>z[0]===s)])return;const sq=sents.find(z=>re.test(z));if(sq)h=h.replace(`<li class="ok"><span>${s}</span>`,`<li class="ok"><span>${s}<small class="kq2">你写的：「${esc(sq)}」</small></span>`)});
    if(k.fres.ok===f.chain.length)h=h.replace('因果链完整。',`因果链完整。「${nodeName(f.chain[1][2])}」的费曼考核通过。`)}
  if(k.mode==='interview'&&k.istage>=1){const f=c.feyn[k.iq];const all=[k.ians,...x.fuAns].join('。');const hit=f.chain.map(([,re])=>re.test(all));const miss=f.chain.findIndex((_,i)=>!hit[i]);const done=miss<0||x.fu>=4;
    const fu=`<div class="kres"><div class="krs"><b class="${miss<0?'okc':'badc'}">${hit.filter(Boolean).length}/${f.chain.length}</b><span>${miss<0?'每一环都讲到了。':done?'追问已达 4 次上限。':`第 ${x.fu+1} 次追问（最多 4 次）：`}</span></div>
      ${x.fuAns.map((a,i)=>`<div class="mine" style="margin:6px 0 0 auto;width:fit-content">${esc(a)}</div>`).join('')}
      ${!done?`<div class="kfollow">${ic('chat',14)}「${f.chain[miss][0]}」这一环你没讲到。为什么这一步成立？</div>${x.hint===miss?`<p class="small muted" style="margin:4px 0">提示：${nodeName(f.chain[miss][2])}——${(c.trunk.find(z=>z[0]===f.chain[miss][2])||[,,'回想你懂的这个点'])[2]}</p>`:''}<textarea id="kmFu" class="kta" rows="2" placeholder="接着回答…"></textarea><div style="display:flex;gap:6px;margin-top:6px"><button class="btn sm2" data-act="fuAns">回答追问</button><button class="btn sm2" data-act="fuHint" data-i="${miss}">要提示</button></div>`
       :`<div class="k30"><b>30 秒答法</b><p>${f.ans30}</p><div style="display:flex;gap:8px;flex-wrap:wrap"><button class="link" data-act="toast" data-msg="已存为面试卡片（双链笔记 · 复习）">存为面试卡片</button>${miss>=0?`<button class="link" data-act="kmBrokenReview">把断开的环加入复习</button>`:''}</div>${miss<0?`<p class="small okc" style="margin:6px 0 0">「${nodeName(f.chain[1][2])}」面试考核通过</p>`:''}</div>`}</div>`;
    h=h.replace(/<div class="kres">[\s\S]*?<\/div>(\s*<p class="small muted">使用关键词)/,()=>fu+'\n    <p class="small muted">使用关键词')}
  return h};
/* 图解：分步高亮、六部分讲解、候选图解、板书 */
const EXPL={'bpt-d':{steps:['从根页开始，比较 id 落在哪个区间。读第 1 页。','到第二层再比较一次。读第 2 页。','到叶子页找到这个键。等值查找一共读 3 页。','范围查询：找到起点后顺着叶子之间的链表往右走，不回到根。'],myths:['「B+ 树快是因为比较次数少」——比较在内存里很快，关键是读了几页、几次 IO。','「哈希索引总是更快」——等值查找可能更快，但做不了范围和排序。'],remember:'矮胖的树 + 有序的叶子链表 = 少 IO + 能范围查。',quiz:['把查找 id 拖到 28、打开范围查询，一共读几页？为什么？','3 页到叶子后，范围只剩当前叶子里的 28、30，不需要再往右，所以还是 3 页。']},
 'back-d':{steps:['在 name 索引里二分找到 Bob。','二级索引的叶子里只有主键 7。','拿主键 7 回到主键索引再查一次：回表。','整行取回，查询结束。'],myths:['「用了索引就不会慢」——二级索引查大量行时，回表次数多会很慢。','「覆盖索引是一种特殊的索引」——它只是查询列刚好都在索引里。'],remember:'二级索引 → 主键 → 整行。',quiz:['SELECT id FROM user WHERE name=\'Bob\' 需要回表吗？','不需要：id 就是主键，已经在二级索引的叶子里。']},
 'mvcc-d':{steps:['读事务拿到 ReadView：活跃事务 [200]，下一个事务号 260。','最新版本由 300 写入：在 ReadView 之后才开始，不可见。','顺着 undo log 到 200 写入的版本：还在活跃列表里，不可见。','再往前到 100 写入的版本：早已提交，读到 A。'],myths:['「MVCC 不用锁」——写写冲突仍要加锁，MVCC 解决的是读写。','「可重复读每次读都新建 ReadView」——那是读已提交；可重复读沿用第一次的。'],remember:'顺着版本链找第一个「对我可见」的版本。',quiz:['把隔离级别切到读已提交，第二次读会读到哪个版本？','会新建 ReadView；若 200 已提交，就读到 B。']},
 '2pc-d':{steps:['执行器写 redo log。','redo 标为 prepare。','写 binlog。','redo 标为 commit。','如果在 prepare 之后、binlog 之前崩溃：恢复时回滚。'],myths:['「有 redo 就够了」——没有 binlog，从库就收不到这次更新。','「binlog 写完就算提交」——还要 redo commit；但崩在这之后恢复时会提交。'],remember:'redo prepare → binlog → redo commit，看 binlog 决定生死。',quiz:['如果崩在写完 binlog、redo 还没 commit 时，恢复后会怎样？','binlog 里有这条，恢复时提交，主从一致。']},
 'ph-d':{steps:['事务 A 读 10~30，得到 3 行。','事务 B 插入 25 并提交。','事务 A 再读，得到 4 行：幻读。','加间隙锁后，B 的插入会被挡住。'],myths:['「可重复读就没有幻读」——快照读没有，当前读要靠间隙锁。','「间隙锁锁的是行」——它锁的是两行之间的空隙。'],remember:'幻读 = 范围里多出新行；间隙锁把范围里的空隙也锁上。',quiz:['把「加间隙锁」打开再播放，第 2 步会发生什么？','B 的 INSERT 25 被阻塞，直到 A 提交。']},
 'prefix-d':{steps:['联合索引先按姓排。','姓相同再按名排。','知道姓就能二分到连续一段；只知道名只能一行行扫。'],myths:['「联合索引就是两个索引」——它是一个按 (a, b) 排序的索引。','「WHERE 里字段顺序要和索引一致」——优化器会调整顺序，关键是有没有用到最左列。'],remember:'先按第一列排，所以要从第一列用起。',quiz:['WHERE b = 1 能用上 (a, b) 索引吗？','一般不能二分，只能全索引扫描（或索引跳跃扫描）。']}};
const _thumb=thumbSvg;
thumbSvg=function(id,step){let s=_thumb(id);if(step===undefined||id==='bpt-d')return s;
  const n=DIAG.find(d=>d.id===id).steps;let i=0;s=s.replace(/<(rect|text|path|line|circle)\b/g,(m,tag)=>{i++;return m});const total=i;let j=0;
  s=s.replace(/<(rect|text|path|line|circle)\b/g,(m,tag)=>{j++;const part=Math.min(n-1,Math.floor((j-1)/total*n));return `<${tag} class-step="${part}" style="opacity:${part<=step?1:.15}"`});return s};
const _player=renderPlayer;
renderPlayer=function(){_player();const d=document.getElementById('lplayer');if(!d||!lplay)return;const ex=EXPL[lplay.id];const dg=DIAG.find(x=>x.id===lplay.id);
  if(lplay.id!=='bpt-d'){const sb=d.querySelector('.stagebox');if(sb)sb.innerHTML=thumbSvg(lplay.id,lplay.step)}
  const pi=d.querySelector('.pinfo');if(pi&&ex)pi.insertAdjacentHTML('beforeend',`<b>逐步讲解</b><ol class="psteps">${ex.steps.map((t,i)=>`<li class="${i===lplay.step?'on':''}"><button data-act="pGo" data-i="${i}">${t}</button></li>`).join('')}</ol>
    <b>常见误区</b><ul class="pmyth">${ex.myths.map(t=>`<li>${t}</li>`).join('')}</ul><b>一句话记住</b><p class="lsum" style="margin:0">${ex.remember}</p>
    <b>自测</b><div class="kbox"><p style="margin:0 0 6px">${ex.quiz[0]}</p>${lplay.ans?`<p class="okc" style="margin:0">${ex.quiz[1]}</p>`:`<button class="btn sm2" data-act="pAns">看答案</button>`}</div>`)};
S.cand={st:'candidate'};
const _vis=visualsHtml;
visualsHtml=function(){let h=_vis();if(S.lc!=='mysql')return h;
  const cand=S.cand.st==='rejected'?'':`<div class="vcard cand"><div class="dth">${thumbSvg('back-d')}</div><b>覆盖索引：不用回表的那次查询</b><span><span class="pill2 ${S.cand.st==='approved'?'queue':'f-open'}">${S.cand.st==='approved'?'交互实验':'候选 · 待你批准'}</span> <span class="small muted">本地代理（Codex · 实验室工作站）按图解契约生成</span></span>
    ${S.cand.st==='candidate'?`<span class="small">已在隔离环境渲染首帧、末帧：只用了图例变量 ✓ · 文字讲解六部分齐全 ✓ · 无外部请求 ✓</span><span style="display:flex;gap:6px"><button class="btn primary sm2" data-act="candOk">批准</button><button class="btn sm2" data-act="candNo">退回</button><button class="btn sm2" data-act="lPlay" data-id="back-d">预览</button></span>`:'<span class="small muted">已批准，加入本合集</span>'}</div>`;
  return h.replace('<div class="vgrid">',`<div class="vgrid">${cand}`).replace('<button class="btn sm2" style="margin-left:auto" data-act="vLegend">',`<button class="btn sm2" style="margin-left:auto" data-act="genVis">${ic('wand',14)}让代理生成图解</button><button class="btn sm2" data-act="vLegend">`)};
PANEL_EXTRA.visuals=()=>visualsHtml();
const BEATS=[['有序数组能二分：每次排除一半。',`<text x="40" y="60" class="bt">1 3 5 6 8 9 10 13 15 16 18 19 20</text><path d="M40 75h330" class="bl"/><path d="M205 50v35" class="ba"/>`],
 ['二叉树把二分变成树，但一层只分两叉。',`<circle cx="430" cy="60" r="12" class="bc"/><path d="M430 72 400 100M430 72 460 100" class="bl"/><circle cx="400" cy="110" r="10" class="bc"/><circle cx="460" cy="110" r="10" class="bc"/><text x="490" y="115" class="bt">… 20 层</text>`],
 ['数据在磁盘上：每往下一层就要读一页，20 层 = 20 次 IO。',`<rect x="40" y="140" width="250" height="40" rx="6" class="bb"/><text x="55" y="166" class="bt">一层 = 一页 = 一次磁盘 IO</text><path d="M300 160h60" class="ba"/><text x="370" y="166" class="bh">慢在 IO，不在比较</text>`],
 ['把树压扁：一个节点就是一页，一页放上千个键。',`<rect x="40" y="210" width="420" height="34" rx="6" class="bb"/><text x="55" y="232" class="bt">10 | 20 | 30 | … 约 1170 个键</text><path d="M470 227h40" class="ba"/><text x="520" y="232" class="bh">只要 3 层</text>`],
 ['叶子按键有序，并串成链表：范围查询顺着往右走。',`${[0,1,2,3].map(i=>`<rect x="${40+i*130}" y="275" width="110" height="28" rx="5" class="bb"/>`).join('')}${[0,1,2].map(i=>`<path d="M${150+i*130} 289h20" class="ba"/>`).join('')}`],
 ['对比哈希：只能等值查，做不了范围和排序。',`<text x="40" y="340" class="bt">哈希索引：</text><text x="140" y="340" class="bh">只能等值</text><path d="M135 330l100 16" class="bx"/><text x="300" y="340" class="bt">B+ 树：等值 + 范围 + 排序</text>`]];
let bd=null;
function renderBoard(){let d=document.getElementById('lboard');if(!bd){d&&d.remove();return}if(!d){d=document.createElement('div');d.id='lboard';d.className='lmodal';document.body.appendChild(d)}
  d.innerHTML=`<div class="lmbox dark-board" style="max-width:820px"><div class="lmh"><h3>板书讲解 · B+ 树：一次查询只读 3 页</h3><span class="pill2 queue">${bd.i+1}/${BEATS.length} 拍</span><button class="iconbtn sm" data-act="bdClose" aria-label="关闭">${ic('x',16)}</button></div>
   <div class="blackboard"><svg viewBox="0 0 640 360" role="img" aria-label="板书第 ${bd.i+1} 拍">${BEATS.slice(0,bd.i+1).map((b,i)=>`<g class="${i===bd.i?'draw':''}">${b[1]}</g>`).join('')}</svg></div>
   <p class="pcap">${BEATS[bd.i][0]}</p>
   <div class="pctl"><button class="btn primary sm2" data-act="bdPlay">${ic(bd.play?'pause2':'play',13)}${bd.play?'暂停':'播放'}</button><button class="iconbtn sm" data-act="bdStep" data-d="-1" aria-label="上一拍">‹</button><button class="iconbtn sm" data-act="bdStep" data-d="1" aria-label="下一拍">›</button><span class="small muted">每一拍只引入一个新元素；最后一帧单独看也能讲清全部内容</span></div></div>`}
/* 配音 */
function speak(text){try{if(!('speechSynthesis' in window))throw 0;speechSynthesis.cancel();if(!text)return;const u=new SpeechSynthesisUtterance(text.replace(/√/g,'根号').replace(/→/g,'然后').replace(/−∞/g,'负无穷'));u.lang='zh-CN';u.rate=S.voice.rate;u.onend=()=>{S.speaking=false;renderMain()};speechSynthesis.speak(u);return true}catch(_){toast('这个浏览器不支持语音朗读；可在配音设置里换成本地模型或在线 API');return false}}
function voiceModal(){const v=S.voice;const d=document.createElement('div');d.id='lvoice';d.className='lmodal';
  d.innerHTML=`<div class="lmbox" style="max-width:560px"><div class="lmh"><h3>配音设置</h3><button class="iconbtn sm" data-act="vcClose" aria-label="关闭">${ic('x',16)}</button></div>
   <fieldset class="vset"><legend class="small muted">引擎</legend>${[['browser','浏览器自带','免费、离线，音色取决于系统'],['local','本地模型','实验室工作站 · CosyVoice 2 · 可上传 10–30 秒录音克隆音色，录音只存在该设备'],['api','在线 API','经模型网关调用，密钥只在网关；配音月度上限 ¥20，本月已用 ¥3.2']].map(([k,n,s])=>`<label class="vopt"><input type="radio" name="veng" data-act="vEng" value="${k}" ${v.engine===k?'checked':''}><span><b>${n}</b><span class="small muted">${s}</span></span></label>`).join('')}</fieldset>
   <label class="small" style="display:flex;gap:10px;align-items:center">语速 <b class="num">${v.rate.toFixed(1)}×</b><input type="range" min="0.6" max="1.6" step="0.1" value="${v.rate}" data-act="vRate" style="flex:1"></label>
   <fieldset class="vset"><legend class="small muted">读什么</legend><label class="chk"><input type="radio" name="vread" ${v.read==='caption'?'checked':''} data-act="vRead" value="caption"> 只读字幕</label> <label class="chk"><input type="radio" name="vread" ${v.read!=='caption'?'checked':''} data-act="vRead" value="caption+explain"> 字幕 + 逐步讲解</label></fieldset>
   <label class="chk"><input type="checkbox" data-act="vSync" ${v.sync?'checked':''}> 画面等配音读完再进入下一步</label>
   <p class="small muted" style="margin:0">读前把符号换成读法（√dₖ → 根号 d k，→ → 然后）。章节定稿时可预先生成整章音频，文本不变就复用。</p>
   <button class="btn sm2" data-act="vTry">${ic('speaker',14)}试听</button></div>`;document.body.appendChild(d)}
/* 公开站 */
function pubModal(){document.getElementById('lpub')?.remove();const p=S.pub,c=COURSES[S.lc];const d=document.createElement('div');d.id='lpub';d.className='lmodal';
  const url=p.where==='instance'?`https://mantle.effaf.me/p/effaf/${c.id}`:p.where==='domain'?`https://${p.domain}`:'静态站压缩包（自行部署）';
  d.innerHTML=`<div class="lmbox pubbox"><div class="lmh"><h3>公开站${p.published?' · 已发布':' · 预览'}</h3><span class="pill2 ${p.published?'run':''}">${p.published?'对外可见':'仅自己可见'}</span><button class="iconbtn sm" data-act="pubClose" aria-label="关闭">${ic('x',16)}</button></div>
   <div class="pubgrid"><div class="pubsite"><div class="pubbar"><span class="small muted">${url}</span></div>
     <div class="pubin"><h2 style="margin:0 0 4px">EFFAF 的学习笔记</h2><p class="small muted" style="margin:0 0 12px">${c.cover} · 最近更新 12 月 15 日</p>
      <div class="lcard"><b>第 1 章 · ${c.chapters[0][0]}</b><p class="small" style="margin:6px 0">${c.id==='mysql'?'有序数组能二分查找，二叉搜索树把二分变成了树。问题出在磁盘上：数据按页存放，读一页就是一次磁盘 IO……':'图神经网络里，每个节点从邻居收集消息、聚合后更新自己……'}<sup class="cite">1</sup></p><p class="small muted" style="margin:0">脚注 1：「InnoDB 用 B+ 树组织索引……」—— 原文链接（引文不超过 2 句）</p></div>
      ${p.map!=='none'?`<div class="lcard"><b>知识网（只读，${p.map==='partial'?'仅公开章节涉及的点':'全部已确认的联系'}）</b><svg viewBox="0 0 300 90" style="width:100%"><g class="kn joined"><rect x="110" y="30" width="80" height="24" rx="12"/><text x="150" y="46" text-anchor="middle">B+ 树索引</text></g><g class="kn old"><rect x="10" y="10" width="80" height="22" rx="11"/><text x="50" y="25" text-anchor="middle">二叉搜索树</text></g><g class="kn old"><rect x="210" y="56" width="80" height="22" rx="11"/><text x="250" y="71" text-anchor="middle">哈希表</text></g><path d="M90 22 110 38M190 46 210 64" stroke="var(--violet)"/></svg></div>`:''}
      <div class="lcard"><b>公开笔记</b><p class="small" style="margin:4px 0 0">回表到底多了什么</p></div></div></div>
    <div class="pubset"><b>发布位置</b>${[['instance','Mantle 实例公开页（推荐）','撤回立即下线，权限和版权检查都在实例里'],['domain','自定义域名','CNAME 指向实例公开页，证书自动签发'],['export','导出静态站','自行部署，撤回需要你自己删除']].map(([k,n,s])=>`<label class="vopt"><input type="radio" name="pw" data-act="pubWhere" value="${k}" ${p.where===k?'checked':''}><span><b>${n}</b><span class="small muted">${s}</span></span></label>`).join('')}
     ${p.where==='domain'?`<label class="small">域名<input class="field" data-act="pubDomain" value="${esc(p.domain)}"></label>`:''}
     <b>知识网</b>${[['partial','只公开局部只读（推荐）'],['all','公开全部已确认的联系'],['none','不公开知识网，术语卡只给定义']].map(([k,n])=>`<label class="chk"><input type="radio" name="pm" data-act="pubMap" value="${k}" ${p.map===k?'checked':''}> ${n}</label>`).join('')}
     <b>发布前检查</b><ul class="small pubchk"><li class="ok">定稿章节 1 章、公开笔记 1 篇</li><li class="ok">复习记录、费曼尝试、草稿、私人笔记、孤立提醒：不导出</li><li class="ok">引文 3 处，均不超过 2 句并附原文链接</li><li>第 1 章有 1 句无出处：已从公开版去掉</li><li class="ok">来自导入材料的改写比例 18%（提醒阈值 40%）</li></ul>
     ${p.published?`<button class="btn sm2" data-act="pubUndo">撤回发布</button>`:p.confirm?`<p class="small badc" style="margin:0">将公开 1 章和 1 篇笔记到 ${url}。确定发布？</p><div style="display:flex;gap:6px"><button class="btn primary sm2" data-act="pubGo">确定发布</button><button class="btn sm2" data-act="pubNo">取消</button></div>`:`<button class="btn primary sm2" data-act="pubAsk">发布</button>`}</div></div></div>`;document.body.appendChild(d)}
/* 导入 */
let imp=null;
const IMPSRC={paste:{title:'Redis 面试题.md',text:'Redis 持久化有两种方式：RDB 是定时快照，fork 子进程利用写时复制把内存写成文件；AOF 是追加写命令日志，可以每秒 fsync。主从复制先全量同步 RDB，再增量传命令。哨兵负责故障转移。',nodes:[['rdb','RDB 快照'],['aof','AOF 日志'],['cow','写时复制'],['repl','主从复制'],['sentinel','哨兵']],known:[['k6','日志先行'],['k4','磁盘 IO 与页'],['fork','fork 系统调用']]},
  research:{title:'研究库：D-02 核心创新与里程碑做法',text:'物体与边分开编码；图上的消息传递；训练期多模态辅助；长尾专门评测，mR@K 成为必报指标。',nodes:[['enc','物体 / 边分开编码'],['mm','多模态辅助训练'],['lte','长尾专门评测']],known:[['g1','图神经网络'],['g3','召回率']]}};
function impModal(){document.getElementById('limp')?.remove();if(!imp)return;const d=document.createElement('div');d.id='limp';d.className='lmodal';const s=IMPSRC[imp.src==='research'?'research':'paste'];
  const steps=['选材料','抽取预览','用途'];
  let body='';
  if(imp.step===1)body=`<div class="seg2 impsrc">${[['link','链接'],['file','文件'],['paste','粘贴'],['mantle','Mantle 内容'],['research','研究库']].map(([k,n])=>`<button aria-pressed="${imp.src===k}" data-act="impSrc" data-s="${k}">${n}</button>`).join('')}</div>
    ${imp.src==='link'?`<label class="small">网页链接<input class="field" value="https://example.com/redis-persistence" data-act="none"></label><p class="small muted">由网关抓取正文（遵守出站策略），正文按不可信内容处理。</p>`
    :imp.src==='file'?`<div class="drop2">${ic('upload',22)}<p>拖入 Markdown、PDF、Word<br><span class="small muted">PDF、Word 交给你选择的设备上的代理解析 · 单份 ≤ 2 MB 文本</span></p><button class="btn sm2" data-act="impSrc" data-s="paste">用示例：Redis 面试题.md</button></div>`
    :imp.src==='mantle'?`<div class="impl">${['会话：和研究伙伴聊 MVCC（12 月 14 日）','资料库：InnoDB 索引结构.pdf','资料库：MySQL 面试题整理.md（已导入过，相同内容不会重复导入）'].map((t,i)=>`<label class="chk"><input type="checkbox" ${i===0?'checked':''} ${i===2?'disabled':''}> ${t}</label>`).join('')}</div>`
    :imp.src==='research'?`<div class="impl">${['D-01 3DSSG 发展脉络','D-02 核心创新与里程碑做法','D-03 方法范式','F-01 罕见关系的消息在聚合时被淹没','论文重点：Edge-Aware（14 条）'].map((t,i)=>`<label class="chk"><input type="checkbox" ${i===1?'checked':''}> ${t}</label>`).join('')}</div><p class="small muted">研究文档更新后，这份材料会标「材料已更新」，可以重新抽取。</p>`
    :`<label class="small" for="impTa">粘贴文本</label><textarea id="impTa" class="kta" rows="5">${s.text}</textarea>`}`;
  if(imp.step===2)body=imp.loading?`<div class="empty"><span class="dotpulse"></span><p>正在抽取知识点、对照你已有的知识网、寻找联系…</p></div>`:`<p class="small muted" style="margin:0">来源：${s.title}（不可信内容，只作建议）</p>
    <b>抽出的知识点 <span class="small muted">${imp.nodes.length} 个 · 可删、可改名</span></b>
    <div class="impn">${imp.nodes.map(([id,n],i)=>`<span class="impc"><input aria-label="知识点名称" value="${esc(n)}" data-act="impRen" data-i="${i}"><button class="iconbtn sm" data-act="impDel" data-i="${i}" aria-label="去掉 ${n}">${ic('x',12)}</button></span>`).join('')}</div>
    <b>你已经懂的 <span class="small muted">点一下切换：已懂 → 不太懂 → 同名但不是一回事</span></b>
    <div class="kfilter">${s.known.map(([id,n],i)=>{const st=imp.known[i]||0;return `<button aria-pressed="${st===0}" data-act="impKnown" data-i="${i}">${['✓ 已懂','？不太懂','≠ 同名不是一回事'][st]} · ${n}</button>`}).join('')}</div>
    <div class="kbox ok2" style="margin:0"><b>找到 ${imp.nodes.length*2-1} 条候选联系</b><span class="small muted"> 每条附原文片段；高把握的结构类联系会按接入设置自动接入（虚线待验证）</span></div>`;
  if(imp.step===3)body=`<label class="vopt"><input type="radio" name="ip" data-act="impPur" value="new" ${imp.pur==='new'?'checked':''}><span><b>开始一个新的学习</b><span class="small muted">建学习空间，主干进章节，候选联系进入挂接</span>${imp.pur==='new'?`<input class="field" style="margin-top:6px" data-act="impName" value="${esc(imp.name)}" aria-label="学习空间名称">`:''}</span></label>
    <label class="vopt"><input type="radio" name="ip" data-act="impPur" value="ref" ${imp.pur==='ref'?'checked':''}><span><b>作为参考加入现有空间</b><span class="small muted">新概念进入挂接，已有节点追加出处；随时可以移除（按带来的节点和联系撤回）</span>${imp.pur==='ref'?`<select class="field" style="margin-top:6px" data-act="impTo">${Object.values(COURSES).map(c=>`<option value="${c.id}" ${imp.to===c.id?'selected':''}>${c.title}</option>`).join('')}</select>`:''}</span></label>`;
  d.innerHTML=`<div class="lmbox" style="max-width:640px"><div class="lmh"><h3>导入材料</h3><button class="iconbtn sm" data-act="impClose" aria-label="关闭">${ic('x',16)}</button></div>
   <ol class="impsteps">${steps.map((t,i)=>`<li class="${imp.step===i+1?'on':imp.step>i+1?'done':''}">${i+1}. ${t}</li>`).join('')}</ol>${body}
   <div class="impbtns">${imp.step>1?`<button class="btn sm2" data-act="impBack">上一步</button>`:''}${imp.step<3?`<button class="btn primary sm2" data-act="impNext" ${imp.loading?'disabled':''}>${imp.step===1?'抽取知识点和联系':'下一步'}</button>`:`<button class="btn primary sm2" data-act="impCommit">${imp.pur==='new'?'创建学习空间':'加入'}</button>`}</div></div>`;document.body.appendChild(d)}
function commitImport(){const s=IMPSRC[imp.src==='research'?'research':'paste'];
  if(imp.pur==='new'){const id='u'+uid().slice(1,5);const kn=s.known.filter((_,i)=>(imp.known[i]||0)===0);const nodes=imp.nodes;
    COURSES[id]={id,title:imp.name,cover:imp.name,desc:'从「'+s.title+'」导入 · 刚创建',total:nodes.length,known:kn.map(([a,b])=>[a,b]),trunk:nodes.slice(0,3).map(([a,b])=>[a,b,'主干点（待你确认释义）']),more:nodes.slice(3),
      links0:[],chapters:nodes.slice(0,3).map(([,n])=>[n,'','大纲',0,[]]),notes:[],materials:[['md',s.title]],feyn:[],hook:{src:s.title,text:s.text,auto:2,sugg:nodes.slice(0,3).map(([a],i)=>[kn[i%Math.max(1,kn.length)]?kn[i%kn.length][0]:a,a,['因果','类比','对立'][i],'从材料抽出的候选联系（附原文片段）']),ask:[nodes[0][0],kn[0]?kn[0][0]:nodes[1][0],'对立','「'+nodes[0][1]+'」和你懂的「'+(kn[0]?kn[0][1]:'')+'」有什么不同？']},revSugg:null};
    NOTES[id]=[];S.lc=id;const k=km();k.mode='preview';toast('已创建学习空间「'+imp.name+'」：先确认锚点、立主干，再去挂接')}
  else{const c=COURSES[imp.to];c.materials.push(['md',s.title]);S.lc=imp.to;toast('已作为参考加入「'+c.title+'」，新概念在挂接里等你判断')}
  imp=null;impModal();WS.learning.title=COURSES[S.lc].title;S.ws='learning';openPanel('kmap');render()}
/* 手机端 */
let mob=null;
function mobModal(){document.getElementById('lmob')?.remove();if(!mob)return;const d=document.createElement('div');d.id='lmob';d.className='lmodal';const c=COURSES[S.lc];const k=km();
  let scr='';
  if(mob.tab==='review'){const q=[...k.joined];const id=q[mob.i%Math.max(1,q.length)];scr=id?`<div class="mcard"><span class="small muted">今日复习 ${mob.i+1}/${q.length+2}</span><h3>${nodeName(id)}</h3><p class="small">这次补一个「对立」：它和什么最容易混淆？</p><input class="field" placeholder="一句话说明"><div class="mrow"><button class="btn sm2" data-act="mobNext">忘了</button><button class="btn primary sm2" data-act="mobNext">记得 · 加上</button></div></div>
      <div class="mcard"><span class="small muted">顺手确认</span><p class="small" style="margin:4px 0">有序数组二分 → 二叉搜索树：类比（自动接入）</p><div class="mrow"><button class="btn sm2" data-act="toast" data-msg="已确认">对</button><button class="btn sm2" data-act="toast" data-msg="已撤回">不对</button></div></div><p class="small muted" style="text-align:center">左右滑动切换卡片</p>`:'<p class="muted">没有到期的复习</p>'}
  if(mob.tab==='listen')scr=`<div class="mcard"><span class="small muted">听章节 · ${S.voice.engine==='browser'?'浏览器语音':S.voice.engine==='local'?'本地模型':'在线 API'}</span><h3>第 1 章 · ${c.chapters[0][0]}</h3><div class="bar"><i style="width:${mob.play?38:12}%"></i></div><div class="mrow"><button class="iconbtn" aria-label="上一节">‹</button><button class="btn primary" data-act="mobPlay">${ic(mob.play?'pause2':'play',14)}${mob.play?'暂停':'播放'}</button><button class="iconbtn" aria-label="下一节">›</button></div><ol class="small">${(CH[c.id+'-0']||{secs:[]}).secs.map((s,i)=>`<li class="${i===1&&mob.play?'okc':''}">${s.h}</li>`).join('')||'<li>只有大纲</li>'}</ol><p class="small muted">锁屏后继续播放；耳机按键暂停</p></div>`;
  if(mob.tab==='interview')scr=`<div class="mcard"><span class="small muted">面试练习 · 语音</span><h3>${(c.feyn[0]||COURSES.mysql.feyn[0]).q}</h3>${c.feyn[0]?'':'<span class="small muted">这门课还没有面试题，先用 MySQL 八股的题演示</span>'}<button class="micbtn" data-act="mobMic" aria-pressed="${!!mob.mic}">${ic('mic',26)}</button><p class="small muted" style="text-align:center">${mob.mic?'正在听…松开结束（由客户端转写成文字后提交）':'按住回答'}</p>${mob.said?`<div class="mine">B+ 树矮，层数少，所以 IO 少。</div><div class="kfollow">${ic('chat',13)}那为什么层数少就快？慢在哪里？</div>`:''}</div>`;
  d.innerHTML=`<div class="phone"><div class="phtabs">${[['review','今日复习'],['listen','听章节'],['interview','面试练习']].map(([k2,n])=>`<button aria-pressed="${mob.tab===k2}" data-act="mobTab" data-t="${k2}">${n}</button>`).join('')}</div><div class="phscr">${scr}</div><button class="btn sm2" data-act="mobClose" style="margin:8px auto 0;display:block">关闭手机预览</button></div>`;document.body.appendChild(d)}
/* 学习总览面板 */
PANEL_EXTRA.lover=()=>{const rows=Object.values(COURSES).map(c=>{const prev=S.lc;S.lc=c.id;const s=kstats(),k=km();const ls=k.joined.map(id=>mastery(id).lv);S.lc=prev;return {c,s,ls}});
  return `<div class="pad lc-wrap"><div class="rvh"><b style="font-size:18px">学习总览</b><span class="small muted">本周 12/12 – 12/18</span></div>
   <div class="kstats"><div><span class="small muted">新联系</span><b class="num">12</b></div><div><span class="small muted">费曼 / 面试</span><b class="num">3 / 1</b></div><div><span class="small muted">复习</span><b class="num">18</b></div><div><span class="small muted">自动接入准确率</span><b class="num">93%</b></div></div>
   ${rows.map(({c,s,ls})=>`<button class="lcard lovr" data-act="lcSel" data-id="${c.id}"><div class="row"><b>${c.title}</b><span class="small muted">${s.j}/${c.total} 已接入 · ${s.linkN} 条联系 · 孤立 ${s.iso.length}</span></div>
     <div class="mbar">${[0,1,2,3,4].map(l=>{const v=ls.filter(x=>x===l).length;return v?`<span class="lv${l}" style="flex:${v}">${LV[l][0]} ${v}</span>`:''}).join('')||'<span class="muted small" style="flex:1">还没有接入的点</span>'}</div></button>`).join('')}
   <div class="lcard"><b>和其他工作面</b><ul class="small" style="margin:6px 0 0;padding-left:18px;line-height:1.8"><li>今日复习已排进日常 15:30（约 15 分钟）</li><li>小墨「概览」显示今日复习数，可钉到顶栏</li><li>知识点存为 knowledge 类型记忆：聊天时机器人知道你懂什么，会从你懂的讲起</li></ul></div></div>`};
/* 掌握度说明 */
function levelsModal(){const d=document.createElement('div');d.id='llv';d.className='lmodal';d.innerHTML=`<div class="lmbox" style="max-width:560px"><div class="lmh"><h3>考核制掌握度</h3><button class="iconbtn sm" data-act="llvClose" aria-label="关闭">${ic('x',16)}</button></div>
  <p class="small muted" style="margin:0">每一级都要通过对应考核，不能只靠看过、背过。考核结果来自你自己的输出：联系、费曼讲解、复习记录、面试回答。</p>
  <ol class="lvlist">${LV.map(([a,b,c],i)=>`<li>${lvPill(i)}<span>${c}</span></li>`).join('')}</ol>
  <p class="small muted" style="margin:0">掌握度只升不降？不：记忆强度衰减、记得率跌破 90% 时，L3 会退回 L2，并安排复习。</p></div>`;document.body.appendChild(d)}
/* 事件 */
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');
  if(document.getElementById('citepop')&&!e.target.closest('#citepop')&&!(b&&b.dataset.act==='cite'))document.getElementById('citepop').remove();
  if(!b)return;const k=km(),x=kx(),c=COURSES[S.lc];const key=S.lc+'-'+k.chap;
  switch(b.dataset.act){
    case 'cite':citePop(+b.dataset.i,b.getBoundingClientRect());break;
    case 'dOutline':x.outline[key]=1;renderMain();break;
    case 'dDraft':x.draft[key]=1;c.chapters[k.chap][2]='草稿';c.chapters[k.chap][1]='约 4 分钟 · 学习教练起草 · 4 节待审';renderMain();toast('学习教练已起草 4 节，每句标了出处');break;
    case 'dRev':{const rv=x.rev[key]||(x.rev[key]={});rv[b.dataset.s]={...(rv[b.dataset.s]||{}),st:b.dataset.v};renderMain();break}
    case 'dRewrite':{const rv=x.rev[key];const si=b.dataset.s;rv[si].fb=document.getElementById('fb-'+si).value||'（未写原因）';rv[si].rewritten=true;rv[si].st='pending';renderMain();toast('已按你的反馈重写这一节，请再审核');break}
    case 'dFinal':{const dr=DRAFT[key];const rv=x.rev[key]||{};const pend=dr.secs.filter((_,si)=>!rv[si]||rv[si].st!=='ok').length;if(pend&&!b.dataset.f){x.finConfirm=key;renderMain();break}
      x.finConfirm=null;c.chapters[k.chap][2]='定稿';c.chapters[k.chap][3]=.2;c.chapters[k.chap][1]='约 4 分钟 · 定稿 · 审核快照已记录';renderMain();toast('已定稿；无出处的句子不会出现在公开站');break}
    case 'dFinalNo':x.finConfirm=null;renderMain();break;
    case 'lNote':x.note=+b.dataset.i;x.noteEdit=false;renderMain();break;
    case 'lNoteBack':x.note=null;renderMain();break;
    case 'noteEdit':{if(x.noteEdit){NOTES[S.lc][x.note].body=document.getElementById('noteTa').value}x.noteEdit=!x.noteEdit;renderMain();break}
    case 'noteTog':break;
    case 'lReader':S.readerView=!S.readerView;renderMain();break;
    case 'lSpeak':{if(S.speaking){speak('');S.speaking=false}else{const t=document.querySelector('.chb')?.innerText||'';if(speak(t.slice(0,600)))S.speaking=true}renderMain();break}
    case 'lLevels':levelsModal();break;case 'llvClose':document.getElementById('llv')?.remove();break;
    case 'kmLocal':x.local=!x.local;x.pan=[0,0];renderMain();break;
    case 'kmExplain':x.explain=x.explain===b.dataset.id?null:b.dataset.id;renderMain();break;
    case 'diagStart':x.diag={};renderMain();break;
    case 'diagA':{const qi=+b.dataset.q,oi=+b.dataset.o;const [id,,,ans]=DIAGQ[S.lc][qi];x.diag[qi]=oi;if(oi===ans){if(!x.confirmed.includes(id))x.confirmed.push(id);k.unknown=k.unknown.filter(z=>z!==id)}else if(!k.unknown.includes(id))k.unknown.push(id);renderMain();break}
    case 'cfgOpen':x.calib=!x.calib;renderMain();break;
    case 'cfgApply':S.lcfg.thr=.82;S.lcfg.applied.push('12/18 自动校准：阈值 0.85 → 0.82（撤回率 7% < 10%）· 可在下次校准时回退');renderMain();toast('已采用：阈值 0.82');break;
    case 'vfy':{const l=k.links[+b.dataset.i];if(b.dataset.v==='ok'){l.s='ok';toast('已确认，这条联系变成实线')}else{k.links.splice(+b.dataset.i,1);toast('已撤回；自动接入的撤回会计入 AI 自评')}renderMain();break}
    case 'fuAns':{const v=document.getElementById('kmFu').value.trim();if(!v)return toast('先写下回答');x.fuAns.push(v);x.fu++;x.hint=null;const f=c.feyn[k.iq];const all=[k.ians,...x.fuAns].join('。');if(f.chain.every(([,re])=>re.test(all))){x.intPass.push(f.chain[1][2]);toast('面试考核通过')}renderMain();break}
    case 'fuHint':x.hint=+b.dataset.i;renderMain();break;
    case 'pGo':lplay.step=+b.dataset.i;renderPlayer();break;
    case 'pAns':lplay.ans=true;renderPlayer();break;
    case 'candOk':S.cand.st='approved';renderMain();toast('已批准，加入图形库');break;
    case 'candNo':S.cand.st='rejected';renderMain();toast('已退回，退回原因会作为约束交给代理重做');break;
    case 'genVis':toast('原型：选概念与图解类型后，请本地代理按契约生成；先返回组件 JSON，审核通过才进图形库');break;
    case 'lBoard':bd={i:0,play:false};renderBoard();break;
    case 'bdClose':bd=null;renderBoard();break;
    case 'bdStep':bd.i=Math.max(0,Math.min(BEATS.length-1,bd.i+(+b.dataset.d)));renderBoard();if(S.voice.engine==='browser'&&bd.voiceOn)speak(BEATS[bd.i][0]);break;
    case 'bdPlay':{bd.play=!bd.play;renderBoard();const tick=()=>{if(!bd||!bd.play)return;if(bd.i>=BEATS.length-1){bd.play=false;renderBoard();return}bd.i++;renderBoard();setTimeout(tick,matchMedia('(prefers-reduced-motion: reduce)').matches?3000:2200)};if(bd.play)setTimeout(tick,1800);break}
    case 'lVoice':voiceModal();break;case 'vcClose':document.getElementById('lvoice')?.remove();break;
    case 'vTry':speak('B 加树：一次查询只读三页。');break;
    case 'lPublic':pubModal();break;case 'pubClose':document.getElementById('lpub')?.remove();break;
    case 'pubAsk':S.pub.confirm=true;pubModal();break;case 'pubNo':S.pub.confirm=false;pubModal();break;
    case 'pubGo':S.pub.published=true;S.pub.confirm=false;pubModal();toast('已发布');break;
    case 'pubUndo':S.pub.published=false;pubModal();toast('已撤回，公开页立即下线');break;
    case 'lImport':imp={step:1,src:'paste',nodes:[],known:{},pur:'new',name:'Redis 八股',to:S.lc};impModal();break;
    case 'impClose':imp=null;impModal();break;
    case 'impSrc':imp.src=b.dataset.s;impModal();break;
    case 'impNext':if(imp.step===1){imp.step=2;imp.loading=true;impModal();setTimeout(()=>{if(!imp)return;imp.loading=false;imp.nodes=IMPSRC[imp.src==='research'?'research':'paste'].nodes.map(z=>[...z]);if(imp.src==='research'){imp.pur='ref';imp.to='sg'}impModal()},900)}else{imp.step=3;impModal()}break;
    case 'impBack':imp.step--;impModal();break;
    case 'impDel':imp.nodes.splice(+b.dataset.i,1);impModal();break;
    case 'impKnown':{const i=+b.dataset.i;imp.known[i]=((imp.known[i]||0)+1)%3;impModal();break}
    case 'impCommit':commitImport();break;
    case 'lMobile':mob={tab:'review',i:0};mobModal();break;case 'mobClose':mob=null;mobModal();break;
    case 'mobTab':mob.tab=b.dataset.t;mobModal();break;case 'mobNext':mob.i++;mobModal();break;case 'mobPlay':mob.play=!mob.play;mobModal();break;
    case 'mobMic':mob.mic=!mob.mic;if(!mob.mic)mob.said=true;mobModal();break;
    case 'lOverview':S.ws='learning';openPanel('lover');render();break;
  }});
document.addEventListener('change',e=>{const t=e.target,a=t.dataset&&t.dataset.act;if(!a)return;
  if(a==='cfgAuto'){S.lcfg.auto=t.checked;renderMain()}if(a==='cfgType'){const ty=t.dataset.t;S.lcfg.types=t.checked?[...S.lcfg.types,ty]:S.lcfg.types.filter(z=>z!==ty);if(['因果','类比','对立'].includes(ty)&&t.checked)toast('提示：需要动脑的类型建议只请你判断');renderMain()}
  if(a==='vEng'){S.voice.engine=t.value}if(a==='vRead'){S.voice.read=t.value}if(a==='vSync'){S.voice.sync=t.checked}
  if(a==='pubWhere'){S.pub.where=t.value;pubModal()}if(a==='pubMap'){S.pub.map=t.value;pubModal()}if(a==='pubDomain'){S.pub.domain=t.value}
  if(a==='impPur'){imp.pur=t.value;impModal()}if(a==='impTo'){imp.to=t.value}if(a==='impName'){imp.name=t.value}if(a==='impRen'){imp.nodes[+t.dataset.i][1]=t.value}
  if(a==='noteTog'){NOTES[S.lc][kx().note].pub=t.checked;toast(t.checked?'这篇笔记会出现在公开站':'已设为仅自己可见')}});
document.addEventListener('input',e=>{const t=e.target,a=t.dataset&&t.dataset.act;
  if(t.id==='kmQ'){kx().q=t.value;const g=document.querySelector('.kgbody');if(g){g.querySelector('.kpan').outerHTML=kmGraph()}return}
  if(a==='cfgThr'){S.lcfg.thr=+t.value;t.previousElementSibling.textContent=(+t.value).toFixed(2)}if(a==='cfgBatch'){S.lcfg.batch=+t.value;t.previousElementSibling.textContent=t.value}
  if(a==='vRate'){S.voice.rate=+t.value;t.previousElementSibling.textContent=(+t.value).toFixed(1)+'×'}});
/* 拖动知识网 */
let kdrag=null;
document.addEventListener('pointerdown',e=>{const g=e.target.closest('.kgbody');if(!g||e.target.closest('[data-act]')||e.target.closest('.kzoom'))return;const x=kx();kdrag={sx:e.clientX,sy:e.clientY,p:[...x.pan],el:g.querySelector('.kpan')};g.setPointerCapture?.(e.pointerId)});
document.addEventListener('pointermove',e=>{if(!kdrag)return;const x=kx();x.pan=[kdrag.p[0]+e.clientX-kdrag.sx,kdrag.p[1]+e.clientY-kdrag.sy];if(kdrag.el)kdrag.el.style.transform=`translate(${x.pan[0]}px,${x.pan[1]}px)`});
document.addEventListener('pointerup',()=>{kdrag=null});
document.addEventListener('keydown',e=>{if(e.key!=='Escape')return;for(const id of ['lboard','lvoice','lpub','limp','lmob','llv','citepop']){const d=document.getElementById(id);if(d){d.remove();if(id==='lboard')bd=null;if(id==='limp')imp=null;if(id==='lmob')mob=null;return}}});
document.addEventListener('click',e=>{if(e.target.classList&&e.target.classList.contains('lmodal')&&['lboard','lvoice','lpub','limp','lmob','llv'].includes(e.target.id)){e.target.remove();if(e.target.id==='lboard')bd=null;if(e.target.id==='limp')imp=null;if(e.target.id==='lmob')mob=null}});
/* 费曼、面试通过时记录考核 */
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const k=km(),x=kx(),c=COURSES[S.lc];
  if(b.dataset.act==='kmCheck'){setTimeout(()=>{if(k.fres&&k.fres.ok===c.feyn[k.fq].chain.length){const id=c.feyn[k.fq].chain[1][2];if(!x.feynPass.includes(id))x.feynPass.push(id);renderMain()}},0)}
  if(b.dataset.act==='kmAnswer'){x.fu=0;x.fuAns=[];setTimeout(()=>{const f=c.feyn[k.iq];if(f.chain.every(([,re])=>re.test(k.ians))){x.intPass.push(f.chain[1][2]);renderMain()}},0)}
  if(b.dataset.act==='kmRvAdd'){const id=b.dataset.id;const m=x.mem[id]||(x.mem[id]={S:.8,reps:0,ret:1,due:'今天'});m.reps++;m.S=Math.round(m.S*2.3*10)/10;m.due=m.S<1.5?'明天':m.S<4?'3 天后':'1 周后'}});
/* 顶栏：加入配音、手机、总览入口 */
learnTop=function(){return `<select class="chip laysel" aria-label="切换课程" data-act="lcSelect">${Object.values(COURSES).map(c=>`<option value="${c.id}" ${S.lc===c.id?'selected':''}>${c.title}</option>`).join('')}</select>
  <button class="iconbtn" data-act="lVoice" aria-label="配音设置" title="配音设置">${ic('speaker',16)}</button>
  <button class="chip" data-act="lImport">${ic('upload',14)}导入</button><button class="chip" data-act="kmMode" data-m="review">${ic('repeat',14)}复习</button>
  <button class="iconbtn" data-act="lMobile" aria-label="手机端预览" title="手机端预览">${ic('phone',16)}</button>`};
const _lnav=learnNav;
learnNav=function(){return _lnav().replace('<div class="sec-label"><span>今天</span></div>','<div class="sec-label"><span>今天</span><button data-act="lOverview">学习总览</button></div>').replace(/<button data-act="toast" data-msg="原型：新建课程[^"]*">\+ 新建<\/button>/,'<button data-act="lImport">+ 新建</button>')};
/* Transformer 补充内容 */
Object.assign(COURSES.tf,{trunk:[['att','自注意力','每个词元按相关度取别人的信息'],['mha','多头注意力','几组注意力各看一种关系'],['pe','位置编码','给词元加上位置信息'],['mask','因果掩码','生成时不能看见后面的词']],more:[['qkv','Q / K / V'],['scale','√dₖ 缩放'],['ffn','前馈层'],['res2','残差与层归一化']],
  chapters:[['注意力是什么','','大纲',0,[]],['多头注意力','','大纲',0,[]],['位置编码','','大纲',0,[]],['因果掩码','','大纲',0,[]]],
  feyn:[{q:'为什么注意力分数要除以 √dₖ？',pre:'因为数值会变大。',chain:[['点积的方差随维度 dₖ 增大',/方差|维度/,'scale'],['分数过大时 softmax 变得很尖',/softmax|尖/,'t3'],['梯度变小，训练不稳',/梯度|训练/,'att'],['除以 √dₖ 把方差拉回 1',/√|根号|方差/,'scale']],ans30:'点积方差随 dₖ 增大，softmax 会变得很尖、梯度变小；除以 √dₖ 把方差拉回 1，训练更稳。'}],
  hook:{src:'Attention Is All You Need（摘录）',text:'Scaled dot-product attention computes softmax(QKᵀ/√dₖ)V. Multi-head attention runs several attention functions in parallel.',auto:3,sugg:[['t1','att','类比','注意力就是按相关度加权平均'],['t2','qkv','组成','Q、K、V 都是矩阵乘法得到的'],['t3','scale','因果','softmax 对大数值很敏感']],ask:['att','t1','对立','「自注意力」和普通加权平均最大的不同是什么？']}});

/* ---------- 学习收纳 / 学习内容阅读器 / 生成工坊（多 Agent）/ 学一个新东西 ---------- */
/* 通用：浮层不超出视口 */
function clampPop(el){if(!el||!el.getBoundingClientRect)return;const r=el.getBoundingClientRect();
  if(r.bottom>innerHeight-8){const up=r.top-(r.bottom-innerHeight+8);el.style.top=Math.max(8,up)+'px'}
  const r2=el.getBoundingClientRect();if(r2.height>innerHeight-16){el.style.top='8px';el.style.maxHeight=(innerHeight-16)+'px';el.style.overflow='auto'}
  if(r2.right>innerWidth-8)el.style.left=Math.max(8,innerWidth-8-r2.width)+'px'}
new MutationObserver(ms=>{for(const m of ms)for(const n of m.addedNodes){if(n.nodeType!==1)continue;if(n.classList.contains('ctxmenu')||n.id==='citepop')requestAnimationFrame(()=>clampPop(n))}}).observe(document.body,{childList:true});
const WSG={research:'科研',learning:'学习',daily:'日常'};
function pgroupOrdered(){const cur=WSG[S.ws];return [...PGROUP].sort((a,b)=>(b[0]===cur)-(a[0]===cur))}
function placeAddMenu(menu,btn){const r=btn.getBoundingClientRect();const below=innerHeight-r.bottom-14,above=r.top-14;const up=below<280&&above>below;
  menu.style.marginTop='0';menu.style.maxHeight=Math.max(200,up?above:below)+'px';menu.style.overflowY='auto';
  menu.style.left=Math.max(8,Math.min(innerWidth-218,r.right-210))+'px';
  if(up){menu.style.top='auto';menu.style.bottom=(innerHeight-r.top+6)+'px'}else{menu.style.top=(r.bottom+6)+'px';menu.style.bottom='auto'}}

/* Agent 目录：项目 Bot / 外部 Agent / 模型 API */
const AGENTS={
  coach:{n:'学习教练',k:'项目 Bot',ic:'cap',d:'Mantle 内置 · 懂你的知识网'},
  partner:{n:'研究伙伴',k:'项目 Bot',ic:'brain',d:'Mantle 内置 · 能读研究库'},
  checker:{n:'审校 Bot',k:'项目 Bot',ic:'shield',d:'Mantle 内置 · 逐句核对出处'},
  codex:{n:'Codex',k:'外部 Agent',ic:'code',d:'实验室工作站 · 在线',dev:'实验室工作站'},
  cc:{n:'Claude Code',k:'外部 Agent',ic:'code',d:'我的笔记本 · 在线',dev:'我的笔记本'},
  ocg:{n:'OpenCode Go',k:'外部 Agent',ic:'code',d:'实验室工作站 · 本月额度 86%',dev:'实验室工作站'},
  ds:{n:'DeepSeek V3',k:'模型 API',ic:'chat',d:'经模型网关 · ¥0.002/千字'},
  tts:{n:'语音 API',k:'模型 API',ic:'speaker',d:'经模型网关 · 月上限 ¥20，已用 ¥3.2'},
  btts:{n:'浏览器语音',k:'本机',ic:'speaker',d:'免费 · 离线'}};
const ROLES=[['collect','资料整理','读链接、图片、文件，抽出知识点和要点',['partner','coach','ds']],['outline','大纲','按你的基础和目标排章节',['coach','ds','cc']],
  ['write','写作','逐节起草，每句标出处',['ds','coach','cc','ocg']],['visual','动图讲解','按图解契约生成分步动图',['codex','cc','ocg']],
  ['voice','配音','给讲解和章节配音',['tts','btts']],['check','审校','逐句对照资料核对，标出无出处和错误',['checker','cc']]];
const KC={'项目 Bot':'kb-bot','外部 Agent':'kb-ext','模型 API':'kb-api','本机':'kb-loc'};
const agentChip=(id,sm)=>{const a=AGENTS[id];return `<span class="agc ${KC[a.k]}${sm?' sm':''}" title="${a.k} · ${a.d}">${ic(a.ic,sm?11:13)}${a.n}</span>`};

/* 书：学习收纳里的条目 */
const BOOKS=[
 {id:'mysql',course:'mysql',date:'12-18',mon:'2026 · 12 月',kind:'面试',status:'done',badge:'新完成',title:'MySQL 索引与事务：一次讲透',desc:'从「磁盘按页读」出发讲清 B+ 树、回表、MVCC、redo/binlog 两阶段提交和间隙锁。每个结论都能点回手册原文，5 个动图讲解带配音。',
  cv:['MySQL','索引与事务'],cvs:'InnoDB · 面试',color:'#e8bd4f',ink:'#3a2905',motif:'tree',team:{collect:'partner',outline:'coach',write:'ds',visual:'codex',voice:'tts',check:'checker'},min:46,listen:38},
 {id:'sg',course:'sg',date:'12-17',mon:'2026 · 12 月',kind:'科研入门',status:'done',badge:'来自研究库',title:'3D 场景图：从任务到长尾',desc:'研究库的领域文档和 Edge-Aware 论文整理成的入门教材：任务是什么、消息传递和门控、为什么要报 mR@K。',
  cv:['3D 场景图','入门'],cvs:'3DSSG · 科研',color:'#3f7a72',ink:'#f2efe4',motif:'graph',team:{collect:'partner',outline:'coach',write:'coach',visual:'codex',voice:'btts',check:'checker'},min:22,listen:18},
 {id:'tf',course:'tf',date:'12-16',mon:'2026 · 12 月',kind:'科研入门',status:'gen',badge:'生成中',title:'Transformer 注意力机制',desc:'从加权平均讲到缩放点积注意力和多头注意力。资料：论文原文、2 篇博客、1 张手绘图。',
  cv:['Attention','注意力机制'],cvs:'Transformer',color:'#2f4a6b',ink:'#eef2f6',motif:'matrix',team:{collect:'partner',outline:'coach',write:'ds',visual:'codex',voice:'tts',check:'cc'},min:25,listen:0},
 {id:'redis',course:'redis',date:'12-15',mon:'2026 · 12 月',kind:'面试',status:'approve',badge:'待你批准大纲',title:'Redis 持久化与主从复制',desc:'RDB 快照、AOF 日志、混合持久化，以及主从全量和增量同步。大纲已排好，等你批准后开始写。',
  cv:['Redis','持久化'],cvs:'RDB · AOF · 复制',color:'#c25b4a',ink:'#fff4ee',motif:'disk',team:{collect:'coach',outline:'coach',write:'ds',visual:'ocg',voice:'btts',check:'checker'},min:0,listen:0},
 {id:'async',course:'async',date:'11-28',mon:'2026 · 11 月',kind:'兴趣',status:'done',badge:'已读完',title:'Python asyncio 怎么跑起来',desc:'事件循环一圈做了什么，await 为什么不会阻塞，什么时候该用线程池。',
  cv:['asyncio','事件循环'],cvs:'Python',color:'#e9e2cf',ink:'#2b2a26',motif:'loop',team:{collect:'coach',outline:'coach',write:'coach',visual:'cc',voice:'btts',check:'checker'},min:14,listen:12}];
const bookById=id=>BOOKS.find(b=>b.id===id);
/* 没有课程数据的书，补一个最小的知识网 */
function mkCourse(id,title,known,trunk,links){if(COURSES[id])return;COURSES[id]={id,title,cover:title,desc:'',total:trunk.length+known.length,known,trunk,more:[],links0:links||[],chapters:trunk.map(t=>[t[1],'','大纲',0,[]]),notes:[],materials:[],feyn:[],hook:null,revSugg:null};NOTES[id]=NOTES[id]||[]}
mkCourse('redis','Redis 持久化与主从复制',[['r1','fork 与写时复制'],['k6','日志先行'],['k4','磁盘 IO 与页']],[['rdb','RDB 快照','定时把内存整体写成文件'],['aof','AOF 日志','追加写命令，按策略 fsync'],['repl','主从复制','先全量同步，再增量传命令']]);
mkCourse('async','Python asyncio',[['a1','生成器 yield'],['a2','回调'],['a3','操作系统线程']],[['loop','事件循环','一圈：跑就绪的回调，再等 IO'],['coro','协程','可以暂停和恢复的函数'],['aw','await','把控制权交回事件循环']],[['a1','coro','类比','协程像能接收值的生成器','ok'],['a2','loop','组成','事件循环的队列里放的是回调','ok']]);
/* 资料：链接、图片、文件、Mantle 内容 */
const SRCS={
 mysql:[{id:'s1',t:'link',n:'MySQL 8.0 参考手册 · InnoDB 索引类型',h:'dev.mysql.com',u:'https://dev.mysql.com/doc/refman/8.0/en/innodb-index-types.html'},
  {id:'s2',t:'link',n:'MySQL 8.0 参考手册 · InnoDB 多版本',h:'dev.mysql.com',u:'https://dev.mysql.com/doc/refman/8.0/en/innodb-multi-versioning.html'},
  {id:'s3',t:'link',n:'MySQL 8.0 参考手册 · Redo Log',h:'dev.mysql.com',u:'https://dev.mysql.com/doc/refman/8.0/en/innodb-redo-log.html'},
  {id:'s4',t:'img',n:'手绘：B+ 树和叶子链表.jpg',h:'你上传的图片 · 已识别 11 个文字块',fig:'tree'},
  {id:'s5',t:'file',n:'MySQL 面试题整理.md',h:'资料库 · 23 KB'},
  {id:'s6',t:'chat',n:'和研究伙伴聊 MVCC（12 月 14 日）',h:'Mantle 会话'}],
 sg:[{id:'d1',t:'doc',n:'D-01 3DSSG 发展脉络',h:'研究库'},{id:'d3',t:'doc',n:'D-03 方法范式',h:'研究库'},{id:'d4',t:'doc',n:'D-04 数据集先验',h:'研究库'},{id:'pp',t:'paper',n:'Edge-Aware Message Passing（论文重点 14 条）',h:'论文阅读'},{id:'im',t:'img',n:'论文图 1 · Pipeline',h:'论文截图 · 已识别',fig:'graph'}],
 tf:[{id:'t1',t:'link',n:'Attention Is All You Need',h:'arxiv.org',u:'https://arxiv.org/abs/1706.03762'},{id:'t2',t:'link',n:'The Illustrated Transformer',h:'jalammar.github.io',u:'https://jalammar.github.io/illustrated-transformer/'},{id:'t3',t:'img',n:'手绘：QKV 矩阵.png',h:'你上传的图片',fig:'matrix'},{id:'t4',t:'chat',n:'和学习教练聊 softmax（12 月 16 日）',h:'Mantle 会话'}],
 redis:[{id:'r1',t:'link',n:'Redis persistence',h:'redis.io',u:'https://redis.io/docs/latest/operate/oss_and_stack/management/persistence/'},{id:'r2',t:'link',n:'Redis replication',h:'redis.io',u:'https://redis.io/docs/latest/operate/oss_and_stack/management/replication/'},{id:'r3',t:'file',n:'Redis 面试题.md',h:'资料库'}],
 async:[{id:'y1',t:'link',n:'asyncio — Asynchronous I/O',h:'docs.python.org',u:'https://docs.python.org/3/library/asyncio.html'},{id:'y2',t:'img',n:'白板照片：事件循环.jpg',h:'你上传的图片',fig:'loop'}]};
const SRCIC={link:'link',img:'image',file:'doc2',chat:'chat',doc:'books',paper:'book'};
/* 内容。句子：[文本, 出处]；出处 {s:资料id, q:原文} 或 {k:'link'|'feyn'...} */
const CONTENT={
 mysql:[
  {t:'B+ 树索引：一次查询只读 3 页',nodes:['k4','k2','k3','bpt'],secs:[
   {h:'慢在哪里',by:['ds','checker'],b:[['p',[['数据库的数据存在磁盘上，按「页」读写，InnoDB 的页默认 16KB。',{s:'s1',q:'The default page size in InnoDB is 16KB.'}],['读一页就是一次[[k4|磁盘 IO]]，比在内存里比较一次键慢几个数量级。',{s:'s5',q:'磁盘随机读一次约 10ms 量级，内存访问约 100ns 量级'}],['所以衡量索引快不快，要看一次查询读了几页，而不是比较了几次。',null]]],
     ['p',[['[[k2|二叉搜索树]]每个节点只分两叉，一百万行要二十层左右；如果一层一页，就是二十次 IO。',{k:'calc',q:'log₂(1,000,000) ≈ 20（示意数值）'}]]]]},
   {h:'把树压扁',by:['ds','codex','checker'],b:[['fig','bpt-d','B+ 树：等值查找和范围扫描'],
     ['p',[['[[bpt|B+ 树]]让一个节点正好是一页。',{s:'s1',q:'InnoDB indexes are B-tree data structures… Index records are stored in the leaf pages'}],['非叶子节点只放键和指向下一层的指针，一页能放一千多个，所以树只有 3 到 4 层。',{s:'s4',q:'手绘图：「非叶子只放 key + 指针 → 扇出约 1170」'}],['按每行 1KB 估算，3 层大约能放两千万行。',{k:'calc',q:'1170 × 1170 × 16 ≈ 2,190 万（示意数值）'}]]],
     ['sum','多叉、矮胖：一层一次 IO，三层就到叶子。']]},
   {h:'叶子串成链表',by:['ds','checker'],b:[['p',[['所有数据都在叶子上，叶子按键有序，相邻叶子之间用指针连起来。',{s:'s4',q:'手绘图：叶子之间画了双向箭头'}],['范围查询先找到起点，再顺着链表往右读，不用回到根。',{s:'s5',q:'范围查询沿叶子节点链表顺序扫描'}]]],
     ['cmp',{t:'两种索引查 id BETWEEN 15 AND 25',start:'范围查询',a:{h:'哈希索引 · 只能等值查',steps:['算 15 的哈希','跳到一个桶','16、17… 每个都要重新算'],end:'退化成全表扫描'},b:{h:'B+ 树 · 顺着叶子走',steps:['从根读 3 页','找到 15 所在的叶子','沿链表读到 25'],end:'3 次 IO + 顺序读'}}],
     ['note','易错：「B+ 树快是因为比较次数少」不对。比较在内存里很快，关键是读了几页。']]}],
   quiz:['WHERE id BETWEEN 15 AND 25 在 3 层 B+ 树上，大约要读几页？',['3 页到叶子，再顺着链表读相邻叶子','每个 id 都从根查一次，共 33 页','只读 1 页'],0,'找到起点只要 3 页，之后沿叶子链表顺序读，不回根。','bpt'],
   hook:[['k4','bpt','因果','一个节点一页，层数少所以 IO 少'],['k3','bpt','对立','哈希只能等值查，B+ 树能范围查'],['k2','bpt','类比','B+ 树是多叉、矮胖的搜索树']]},
  {t:'聚簇索引、回表和最左前缀',nodes:['bpt','clu','sec','back','cover','prefix'],secs:[
   {h:'叶子里存的是什么',by:['ds','checker'],b:[['p',[['InnoDB 的主键索引就是[[clu|聚簇索引]]：叶子里存的是整行数据。',{s:'s1',q:'Each InnoDB table has a special index called the clustered index that stores row data.'}],['其他索引叫[[sec|二级索引]]，叶子里只存索引列和主键值。',{s:'s1',q:'In InnoDB, each record in a secondary index contains the primary key columns for the row'}]]]]},
   {h:'回表',by:['ds','codex','checker'],b:[['fig','back-d','二级索引查 name，再回主键索引取整行'],
     ['p',[['用二级索引查到的是主键，要拿主键再去聚簇索引查一次才能拿到整行，这一次就是[[back|回表]]。',{s:'s1',q:'InnoDB uses this primary key value to search for the row in the clustered index.'}],['如果查询要的列都在二级索引里，就不用回表，这叫[[cover|覆盖索引]]。',{s:'s5',q:'查询列都在索引中则为覆盖索引'}]]],
     ['note','易错：SELECT id … WHERE name = ? 不需要回表，因为 id 就是主键，已经在二级索引的叶子里。']]},
   {h:'联合索引从最左列用起',by:['ds','codex','checker'],b:[['fig','prefix-d','(姓, 名) 联合索引怎么排'],
     ['p',[['联合索引 (a, b) 先按 a 排，a 相同再按 b 排，像按（姓，名）排好的电话簿。',{s:'s5',q:'联合索引遵循最左前缀原则'}],['只给 b 时，满足条件的行散落在各处，没法二分，这就是[[prefix|最左前缀]]原则。',{k:'feyn',q:'你的费曼讲解：「只知道名，电话簿没法翻」'}]]]]}],
   quiz:['表上有 (name) 二级索引，SELECT * FROM user WHERE name = \'Bob\' 要访问几棵 B+ 树？',['1 棵','2 棵：先二级索引，再回聚簇索引','3 棵'],1,'二级索引叶子只有主键，要回聚簇索引取整行。','back'],
   hook:[['bpt','clu','组成','聚簇索引就是一棵 B+ 树'],['sec','back','因果','叶子只存主键，所以要回表'],['k1','prefix','类比','像按（姓，名）排好的电话簿']]},
  {t:'MVCC：读旧版本，读写不互相挡',nodes:['k5','undo','mvcc','iso'],secs:[
   {h:'版本链',by:['ds','checker'],b:[['p',[['InnoDB 每次改一行，都把旧值写进 [[undo|undo log]]，新行里记着改它的事务号和指向旧版本的指针。',{s:'s2',q:'InnoDB keeps information about old versions of changed rows… in undo tablespaces'}],['顺着指针往回走，就能找到这一行过去的每个版本。',{s:'s6',q:'研究伙伴：「每行有 DB_TRX_ID 和 DB_ROLL_PTR，串成版本链」'}]]]]},
   {h:'ReadView 决定看哪个版本',by:['ds','codex','checker'],b:[['fig','mvcc-d','顺着版本链找第一个对我可见的版本'],
     ['p',[['快照读开始时，事务拿到一个 ReadView：当时还活跃的事务号列表，以及下一个要分配的事务号。',{s:'s6',q:'ReadView：m_ids、min_trx_id、max_trx_id、creator_trx_id'}],['版本由已提交、且在 ReadView 之前开始的事务写入，就可见；否则顺着链往前找。',{s:'s2',q:'a consistent read… sees the changes made by transactions that committed before that point'}]]],
     ['flow',{t:'可重复读 vs 读已提交',steps:[['可重复读','第一次快照读时建 ReadView，之后一直用它'],['读已提交','每次快照读都新建 ReadView']]}],
     ['sum','[[mvcc|MVCC]] = 版本链 + ReadView，读不加锁也读得一致。']]}],
   quiz:['可重复读下，第二次 SELECT 会新建 ReadView 吗？',['会','不会，沿用第一次的','看有没有别的事务提交'],1,'可重复读沿用第一次快照读的 ReadView，所以前后读到的一样。','mvcc'],
   hook:[['k5','mvcc','组成','隔离性的一种实现'],['undo','mvcc','组成','旧版本存在 undo log 里']]},
  {t:'redo、binlog 和两阶段提交',nodes:['k6','redo','binlog','2pc'],secs:[
   {h:'两份日志各管什么',by:['ds','checker'],b:[['p',[['[[redo|redo log]] 是 InnoDB 的物理日志，记「哪一页改了什么」，崩溃后用它把已提交的修改补回数据页。',{s:'s3',q:'The redo log is a disk-based data structure used during crash recovery to correct data written by incomplete transactions.'}],['[[binlog|binlog]] 是 Server 层的逻辑日志，记「执行了什么修改」，用来做主从复制和按时间点恢复。',{s:'s5',q:'binlog：Server 层、逻辑日志、用于复制和备份'}],['先写日志、后改数据页，就是[[k6|日志先行]]。',{k:'link',a:'k6',b:'redo',q:'日志先行 → redo log（因果）'}]]]]},
   {h:'为什么要两阶段提交',by:['ds','codex','checker'],b:[['fig','2pc-d','redo prepare → binlog → redo commit'],
     ['flow',{t:'一次提交的顺序',steps:[['① redo prepare','改动写进 redo，标为准备'],['② 写 binlog','从库靠它同步'],['③ redo commit','标为提交']]}],
     ['p',[['如果只写了一份日志就崩溃，主库恢复的结果和从库收到的就会不一致。',{s:'s5',q:'两阶段提交保持 redo 与 binlog 一致'}],['恢复时看 binlog：prepare 的事务如果 binlog 里有，就提交；没有，就回滚。',{s:'s5',q:'崩溃恢复：binlog 完整则提交，否则回滚'}]]]]}],
   quiz:['崩在 binlog 已写完、redo 还没 commit 时，恢复后这次修改会怎样？',['回滚','提交','丢失 binlog'],1,'binlog 里有，从库也会执行，所以主库恢复时提交，保持一致。','2pc'],
   hook:[['k6','redo','因果','先写日志再改页'],['redo','2pc','组成','两阶段提交里的 prepare 和 commit']]},
  {t:'幻读和间隙锁',nodes:['k7','iso','phantom','gap'],secs:[
   {h:'什么是幻读',by:['ds','codex','checker'],b:[['fig','ph-d','范围里多出一行'],['p',[['同一个事务里两次按范围读，第二次多出了别的事务新插入的行，就是[[phantom|幻读]]。',{s:'s5',q:'幻读：范围查询前后两次结果行数不同'}],['快照读靠 MVCC 不会看到新行；问题出在加锁的当前读，比如 SELECT … FOR UPDATE。',{s:'s2',q:'consistent read… vs locking read'}]]]]},
   {h:'把空隙也锁上',by:['ds','checker'],b:[['p',[['[[gap|间隙锁]]锁的是两条记录之间的空隙，别的事务不能往里插。',{s:'s1',q:'A gap lock is a lock on a gap between index records'}],['记录锁加上它前面的间隙锁，合起来叫 next-key lock，是可重复读下当前读的默认加锁方式。',{s:'s1',q:'InnoDB uses next-key locks for searches and index scans'}]]],['note','易错：间隙锁之间不冲突，两个事务可以同时锁同一个间隙，挡的只是插入。']]}],
   quiz:['间隙锁挡住的是哪种操作？',['同一间隙里的 INSERT','普通快照读','另一个间隙锁'],0,'间隙锁只防插入，彼此之间不冲突。','gap'],
   hook:[['k7','gap','组成','间隙锁是一种锁'],['gap','phantom','因果','锁住空隙所以不会多出新行']]}],
 sg:[
  {t:'场景图预测任务',nodes:['g4','task','ds'],secs:[{h:'输入和输出',by:['partner','checker'],b:[['p',[['输入是一个房间的[[g4|点云]]，输出是物体以及物体之间的关系，写成（主语，谓词，宾语）三元组。',{s:'d1',q:'3DSSG：点云 → 物体 + 关系三元组'}],['[[ds|3DSSG 数据集]]有 160 个物体类和 26 个谓词。',{s:'d4',q:'160 个物体类，26 个谓词'}]]],['sum','[[task|场景图预测]] = 给物体分类 + 给每对物体的关系分类。']]}],
   quiz:['场景图里的一条边表示什么？',['两个物体之间的关系','一个物体的类别','点云里的一个点'],0,'边是（主语，谓词，宾语）里的谓词。','task'],hook:[['g4','task','组成','输入是点云']]},
  {t:'消息传递与门控',nodes:['g1','g2','mp','gate','tail'],secs:[{h:'收集、聚合、更新',by:['partner','codex','checker'],b:[['p',[['[[g1|图神经网络]]里，每个节点从邻居收集消息、聚合后更新自己，这就是[[mp|消息传递]]。',{s:'d3',q:'方法范式：消息传递 GNN'}],['问题在聚合：[[tail|长尾谓词]]的边很少，它们的消息会被高频关系淹没。',{s:'pp',q:'rare relations are drowned out during aggregation'}]]],
    ['cmp',{t:'注意力和门控怎么给消息加权',start:'一条边的消息',a:{h:'注意力 · 邻居之间归一化',steps:['每条边算一个标量','softmax 归一化','高频关系分走权重'],end:'罕见关系被压低'},b:{h:'门控 · 各边独立',steps:['用边特征算门控','逐通道缩放消息','不和别的边比'],end:'罕见关系保住信号'}}]]}],
   quiz:['门控和注意力最大的不同是？',['门控各边独立、不归一化','门控只能用在点云上','门控需要重采样数据'],0,'注意力在邻居间归一化，门控各边独立。','gate'],hook:[['g2','gate','对立','注意力归一化，门控不归一化'],['mp','gate','组成','门控作用在消息上']]},
  {t:'为什么要报 mR@K',nodes:['g3','mrk','tail'],secs:[{h:'先按类算，再平均',by:['partner','checker'],b:[['p',[['[[mrk|mR@K]] 先对每个谓词单独算召回率，再取平均。',{s:'d4',q:'mR@K：按谓词平均的 Recall@K'}],['这样尾部谓词和高频谓词权重一样，不会被高频关系掩盖。',{s:'d1',q:'长尾专门评测，mR@K 成为必报指标'}]]]]}],
   quiz:['为什么只看 R@K 不够？',['高频谓词会掩盖尾部谓词','R@K 算得太慢','R@K 不能用于点云'],0,'R@K 按样本平均，高频关系占大头。','mrk'],hook:[['g3','mrk','类比','按类平均的召回']]}],
 tf:[{t:'注意力是什么',nodes:['t1','att','qkv'],secs:[{h:'从加权平均说起',by:['ds','checker'],b:[['p',[['[[t1|加权平均]]是按权重把几个向量加起来；[[att|自注意力]]让每个词按「和自己有多相关」来决定权重。',{s:'t2',q:'self-attention… how much focus to place on other parts of the input'}],['相关度用 Q 和 K 的点积算，再用 softmax 变成权重，最后对 V 加权求和。',{s:'t1',q:'softmax(QKᵀ/√dₖ)V'}]]],['fig','attn-d','一个词怎么给其他词打分']]}],
   quiz:['自注意力的权重由什么决定？',['Q 和 K 的相关度','词在句子里的位置','随机初始化后固定'],0,'权重 = softmax(Q·K)。','att'],hook:[['t1','att','类比','按相关度加权平均']]},
  {t:'为什么要除以 √dₖ',gen:true,nodes:['scale'],secs:[]},{t:'多头注意力',gen:true,queued:true,nodes:['mha'],secs:[]}],
 async:[{t:'事件循环一圈做了什么',nodes:['a2','loop','coro','aw'],secs:[{h:'一圈',by:['coach','checker'],b:[
   ['flow',{t:'事件循环的一圈',steps:[['跑就绪的回调','队列里的任务一个个执行'],['遇到 await','协程暂停，控制权交回循环'],['等 IO','用 select/epoll 等到有数据'],['唤醒协程','把它放回就绪队列']]}],
   ['p',[['[[loop|事件循环]]不断重复：执行就绪的回调，然后等待 IO 事件。',{s:'y1',q:'The event loop is the core of every asyncio application.'}],['[[aw|await]] 让[[coro|协程]]在等待时把控制权交回事件循环，所以单线程也能同时等很多个连接。',{s:'y2',q:'白板：await = 让出 CPU'}]]],['note','易错：在协程里调用 time.sleep() 会卡住整个循环，要用 await asyncio.sleep()。']]}],
   quiz:['协程里调用 time.sleep(1) 会怎样？',['整个事件循环停 1 秒','只有这个协程停','自动变成异步'],0,'time.sleep 阻塞线程，循环在同一线程。','aw'],hook:[['a2','loop','组成','循环里放的是回调']]}]};
/* 动图：注意力热力图（补充给 Transformer） */
EXPL['attn-d']={steps:['把「它」这个词的 Q 和每个词的 K 做点积。','点积越大，越相关：「猫」最高。','softmax 把分数变成加起来为 1 的权重。','按权重对 V 求和，得到「它」的新表示。'],myths:['「注意力就是看最近的词」——权重由相关度决定，和距离无关。'],remember:'Q 问、K 答、V 给内容。',quiz:['如果所有点积都一样，权重会怎样？','都相等，退化成普通平均。']};
function attnSvg(step){const w=['那只','猫','坐在','垫子上','它','很困'],sc=[.05,.62,.04,.12,.1,.07];
  return `<svg viewBox="0 0 520 210" role="img" aria-label="注意力权重示意"><text x="20" y="30" class="dl">Q：它</text>${w.map((t,i)=>{const x=20+i*82,on=step>=1,h=on?Math.round(sc[i]*150):8;return `<g><rect class="attbar" x="${x}" y="${170-h}" width="60" height="${h}" rx="4" style="fill:var(--accent);opacity:${step>=2?.25+sc[i]:.35};transition:all .6s"/><text x="${x+30}" y="192" text-anchor="middle" class="dl">${t}</text>${step>=2?`<text x="${x+30}" y="${162-h}" text-anchor="middle" class="dl" style="font-weight:600">${sc[i].toFixed(2)}</text>`:''}</g>`}).join('')}${step>=3?'<text x="300" y="30" class="dl" style="fill:var(--accent);font-weight:600">新表示 ≈ 0.62·猫 + 0.12·垫子 + …</text>':''}</svg>`}
function figSvg(id,step){if(id==='bpt-d')return bptSvg(15,step>=3,step);if(id==='attn-d')return attnSvg(step);return thumbSvg(id,step)}

/* 封面：像手账本/书的封面 */
function coverSvg(b,w=150){const h=Math.round(w*1.28),c=b.color,ink=b.ink;const mot={
  tree:`<g stroke="${ink}" stroke-width="1.6" fill="none" opacity=".75"><rect x="92" y="78" width="30" height="12" rx="2"/><path d="M107 90 80 112M107 90 134 112"/><rect x="66" y="112" width="28" height="11" rx="2"/><rect x="120" y="112" width="28" height="11" rx="2"/><path d="M94 118h26"/></g>`,
  graph:`<g stroke="${ink}" stroke-width="1.5" fill="none" opacity=".8"><circle cx="80" cy="88" r="6"/><circle cx="126" cy="80" r="6"/><circle cx="108" cy="118" r="6"/><circle cx="138" cy="116" r="5"/><path d="M86 88 120 81M84 93 103 113M114 118 133 116M126 86 136 111"/></g>`,
  matrix:`<g opacity=".85">${[0,1,2,3].map(r=>[0,1,2,3].map(k=>`<rect x="${78+k*16}" y="${76+r*16}" width="13" height="13" rx="2" fill="${ink}" opacity="${[.15,.7,.25,.4,.9,.2,.3,.55,.1,.35,.8,.2,.45,.15,.3,.75][r*4+k]}"/>`).join('')).join('')}</g>`,
  disk:`<g stroke="${ink}" stroke-width="1.6" fill="none" opacity=".8"><ellipse cx="108" cy="82" rx="30" ry="9"/><path d="M78 82v36c0 5 13 9 30 9s30-4 30-9V82M78 100c0 5 13 9 30 9s30-4 30-9"/></g>`,
  loop:`<g stroke="${ink}" stroke-width="1.8" fill="none" opacity=".8"><path d="M82 100a26 26 0 1 1 8 19"/><path d="m84 112 6 7 8-4"/><circle cx="108" cy="100" r="5" fill="${ink}"/></g>`}[b.motif]||'';
  return `<svg class="cover" viewBox="0 0 160 205" width="${w}" height="${h}" role="img" aria-label="封面：${esc(b.title)}"><rect width="160" height="205" rx="8" fill="${c}"/><rect width="12" height="205" rx="3" fill="${ink}" opacity=".12"/>
   ${[150,160,170,180].map(y=>`<path d="M24 ${y}h120" stroke="${ink}" opacity=".14"/>`).join('')}
   <text x="24" y="22" font-size="6.5" fill="${ink}" opacity=".7" letter-spacing=".5">MANTLE 学习 · ${b.date.replace('-','.')}</text>
   <text x="24" y="46" font-size="17" font-family="Georgia,'Songti SC',serif" font-style="italic" fill="${ink}">${esc(b.cv[0])}</text>
   <text x="24" y="64" font-size="10.5" font-weight="700" fill="${ink}">${esc(b.cv[1])}</text>${mot}
   <rect x="96" y="186" width="50" height="11" rx="2" fill="none" stroke="${ink}" opacity=".5"/><text x="121" y="194" font-size="5.5" fill="${ink}" text-anchor="middle" opacity=".8">${esc(b.cvs)}</text></svg>`}

/* 进度 */
S.bk={id:null,ch:0,fs:17,mode:'read',read:{},quiz:{},hookd:{},fig:{},tour:null,filter:'all',q:'',how:true,job:'tf'};
function bookProg(b){const cs=CONTENT[b.id]||[];const all=cs.reduce((n,c)=>n+c.secs.length,0);const r=Object.keys(S.bk.read).filter(k=>k.startsWith(b.id+':')).length+(b.id==='mysql'?4:b.id==='async'?1:b.id==='sg'?2:0);return {all,r:Math.min(all,r)}}
function bookLv(b){const prev=S.lc;S.lc=b.course;const k=km();const ls=k.joined.map(id=>mastery(id).lv);S.lc=prev;return ls}
function openBook(id,ch){const b=bookById(id);if(!b)return;if(b.status==='approve'||(b.status==='gen'&&!CONTENT[id])){S.bk.job=id;openPanel('forge');render();return}
  S.bk.id=id;S.bk.ch=ch||0;S.lc=b.course;WS.learning.title=b.title;stopTour();openPanel('book');render();const g=document.querySelector('.bk');g&&g.closest('.gbody')&&(g.closest('.gbody').scrollTop=0)}

/* 学习收纳 */
PANEL_EXTRA.shelf=()=>{const f=S.bk.filter,q=S.bk.q.trim();const shelf=LIVE.on?DUTY.books:BOOKS;const list=shelf.filter(b=>(f==='all'||(f==='gen'?['gen','approve','generating','awaiting_approval'].includes(b.status):b.kind===f))&&(!q||b.title.includes(q)||b.desc.includes(q)));
  let lastMon='';
  return `<div class="shelf"><div class="shh"><div><h2>学习收纳</h2><p class="small muted">想学什么，交给 Bot 团队整理成你自己的教材；读、听、练，知识点自动接进你的知识网。</p></div><button class="btn primary" data-act="lNew">${ic('plus',15)}学一个新东西</button></div>
   ${S.bk.how?`<div class="how"><div><b>① 说想学什么，给资料</b><span>链接、图片、文件、研究库都行</span></div><span class="harr">→</span><div><b>② Bot 团队分工生成</b><span>整理、大纲、写作、动图、配音、审校；关键步骤等你批准</span></div><span class="harr">→</span><div><b>③ 读、听、练</b><span>目录 + 正文 + 动图讲解 + 小测，读完接进知识网</span></div><button class="iconbtn sm" data-act="howX" aria-label="收起说明">${ic('x',13)}</button></div>`:''}
   <div class="shf"><div class="seg2">${[['all','全部'],['面试','面试'],['科研入门','科研入门'],['兴趣','兴趣'],['gen','生成中']].map(([k,n])=>`<button aria-pressed="${f===k}" data-act="shF" data-f="${k}">${n}${k==='gen'?` <b class="cnt">${shelf.filter(b=>['gen','approve','generating','awaiting_approval'].includes(b.status)).length}</b>`:''}</button>`).join('')}</div><label class="ksearch">${ic('searchS',13)}<span class="sr-only">搜索学习内容</span><input id="shQ" value="${esc(S.bk.q)}" placeholder="搜索" autocomplete="off"></label></div>
   <ol class="tl">${list.map(b=>{if(LIVE.on)return dutyShelfItem(b);const mon=b.mon!==lastMon?`<li class="tlm">${b.mon}</li>`:'';lastMon=b.mon;const p=bookProg(b),ls=bookLv(b);
     const st=b.status==='gen'?`<span class="sbadge gen"><span class="dotpulse"></span>${b.badge} ${jobPct(b.id)}%</span>`:b.status==='approve'?`<span class="sbadge appr">${b.badge}</span>`:`<span class="sbadge">${b.badge}</span>`;
     return mon+`<li class="tli"><span class="tld">${b.date}</span><button class="tlc" data-act="bkOpen" data-id="${b.id}" aria-label="打开 ${esc(b.title)}">${coverSvg(b,128)}<span class="tlt"><span class="tlk"><b class="kind k-${b.kind}">${b.kind}</b>${st}</span><span class="tlh">${esc(b.title)}</span><span class="tlx">${esc(b.desc)}</span>
       <span class="tlf">${b.status==='done'||b.status==='gen'?`<span class="small muted">${(CONTENT[b.id]||[]).length} 章 · 读 ${p.r}/${p.all} 节${b.listen?' · 听完约 '+b.listen+' 分钟':''}</span>${ls.length?`<span class="mbar sm">${[0,1,2,3,4].map(l=>{const v=ls.filter(x=>x===l).length;return v?`<span class="lv${l}" style="flex:${v}">${LV[l][0]}</span>`:''}).join('')}</span>`:''}`:`<span class="small muted">大纲 ${COURSES[b.course].trunk.length} 章 · 资料 ${SRCS[b.id].length} 份</span>`}
       <span class="agrow">${[...new Set(Object.values(b.team))].slice(0,4).map(a=>agentChip(a,1)).join('')}</span></span></span></button></li>`}).join('')||'<li class="empty">没有符合的内容</li>'}</ol></div>`};

/* 学习内容阅读器 */
let curSrc=[];
citePop=function(i,rect){const c=citeList[i];document.getElementById('citepop')?.remove();const d=document.createElement('div');d.id='citepop';d.className='ctxmenu';d.style.cssText=`width:320px;padding:12px;gap:6px;left:${Math.min(innerWidth-330,rect.left)}px;top:${rect.bottom+6}px`;
  const s=c.s&&(SRCS[S.bk.id]||[]).find(x=>x.id===c.s);
  const head=s?`<span class="small muted">出处 ${i+1} · ${{link:'网页',img:'你上传的图片',file:'文件',chat:'Mantle 会话',doc:'研究库',paper:'论文'}[s.t]}</span><b style="font-size:13px">${ic(SRCIC[s.t],13)} ${esc(s.n)}</b>`:`<span class="small muted">出处 ${i+1} · ${CK[c.k]||'出处'}</span>`;
  const go=s?(s.u?`<a class="btn sm2" href="${s.u}" target="_blank" rel="noopener noreferrer">${ic('link',13)}打开原文（${s.h}）</a>`:`<button class="btn sm2" data-act="srcOpen" data-s="${s.id}">${s.t==='img'?'看原图并高亮识别区域':'打开并定位'}</button>`):c.k==='link'?`<button class="btn sm2" data-act="kmNode" data-id="${c.b}">在知识网里看</button>`:'';
  d.innerHTML=`${head}<blockquote class="ansq" style="margin:0">${esc(c.q)}</blockquote>${s&&s.t==='link'?'<span class="small muted">引文不超过 2 句，公开时附原文链接</span>':''}${go}`;document.body.appendChild(d)};
function blockHtml(blk,bid,ci,si,bi){const [t,v,cap]=blk;
  if(t==='p')return `<p>${v.map(sentHtml).join('')}</p>`;
  if(t==='sum')return `<div class="lsum"><b>小结</b><span>${sent(v)}</span></div>`;
  if(t==='note')return `<div class="bnote">${ic('help',15)}<span>${sent(v)}</span></div>`;
  if(t==='fig'){const fk=`${bid}:${ci}:${si}:${bi}`,st=S.bk.fig[fk]||{step:0};const ex=EXPL[v];const playing=S.bk.tour&&S.bk.tour.fig===fk;
    return `<figure class="bfig" data-fk="${fk}"><figcaption><span class="bdot"></span>${cap}<span class="small muted" style="margin-left:auto">${agentChip('codex',1)} 动图 · 配音 ${agentChip(bookById(bid).team.voice,1)}</span></figcaption>
     <div class="bfsvg">${figSvg(v,st.step)}</div>
     <div class="bfcap" aria-live="polite"><b>${st.step+1}/${ex.steps.length}</b> ${ex.steps[st.step]}</div>
     <div class="bfctl"><button class="btn primary sm2" data-act="figPlay" data-fk="${fk}" data-id="${v}">${ic(playing?'pause2':'play',13)}${playing?'暂停':'播放讲解（配音）'}</button><span class="sdots">${ex.steps.map((_,i)=>`<button class="${i===st.step?'on':''}" data-act="figGo" data-fk="${fk}" data-i="${i}" aria-label="第 ${i+1} 步"></button>`).join('')}</span>${DIAG.some(d=>d.id===v)?`<button class="btn sm2" data-act="lPlay" data-id="${v}" style="margin-left:auto">${ic('sliders',13)}动手试试</button>`:''}</div></figure>`}
  if(t==='cmp')return `<figure class="bcmp"><figcaption><span class="bdot"></span>${v.t}</figcaption><div class="cmpg"><div class="cmps">${ic('target',18)}<b>${v.start}</b></div><div class="cmpr">
     ${[['a','warn'],['b','okk']].map(([k,cl])=>`<div class="cmprow ${cl}"><b class="cmph">${v[k].h}</b><div class="cmpsteps">${v[k].steps.map(s=>`<span>${s}</span>`).join('<i>→</i>')}<i>→</i><em>${v[k].end}</em></div></div>`).join('')}</div></div></figure>`;
  if(t==='flow')return `<figure class="bflow"><figcaption><span class="bdot"></span>${v.t}</figcaption><div class="flw">${v.steps.map(([a,b2],i)=>`${i?'<i>→</i>':''}<div><b>${a}</b><span>${b2}</span></div>`).join('')}</div></figure>`;
  return ''}
PANEL_EXTRA.book=()=>{const b=bookById(S.bk.id)||BOOKS[0];if(!S.bk.id){S.bk.id=b.id;S.lc=b.course}const cs=CONTENT[b.id]||[];const ci=Math.min(S.bk.ch,cs.length-1),ch=cs[ci];citeList=[];
  const k=km(),x=kx();const srcs=SRCS[b.id]||[];
  const toc=cs.map((c,i)=>`<li class="${i===ci?'on':''}${c.gen?' gen':''}"><button data-act="bkCh" data-i="${i}" ${c.queued?'disabled':''}><span class="tci">${i+1}</span><span>${c.t}${c.gen?`<small>${c.queued?'排队中':'写作中…'}</small>`:''}</span>${!c.gen&&c.secs.every((_,si)=>S.bk.read[b.id+':'+i+':'+si]||(b.id==='mysql'&&i===0)||(b.id==='async'))?ic('check',13,2):''}</button>
    ${i===ci&&!c.gen?`<ol>${c.secs.map((s,si)=>`<li><button data-act="bkSec" data-i="${si}">${s.h}</button></li>`).join('')}</ol>`:''}</li>`).join('');
  let body='';
  if(ch.gen){body=`<div class="genph"><span class="dotpulse"></span><b>${ch.queued?'排队中':'正在写这一章'}</b><p class="small muted">${ch.queued?'等上一章审校完成后开始。':agentChip('ds')+' 正在逐节起草，'+agentChip('cc')+' 会逐句核对出处。'}</p><button class="btn sm2" data-act="goForge" data-id="${b.id}">${ic('wand',13)}去生成工坊看进度</button></div>`}
  else body=ch.secs.map((s,si)=>{const rk=b.id+':'+ci+':'+si;return `<section class="bsec" id="bs-${si}"><div class="bsh"><h2>${s.h}</h2><button class="tool" data-act="secListen" data-i="${si}" aria-pressed="${!!(S.bk.tour&&S.bk.tour.sec===si)}">${ic(S.bk.tour&&S.bk.tour.sec===si?'stop':'speaker',14)}${S.bk.tour&&S.bk.tour.sec===si?'停止':'听这一节'}</button></div>
     ${s.b.map((blk,bi)=>blockHtml(blk,b.id,ci,si,bi)).join('')}
     <div class="bprov"><span class="small muted">本节由</span>${s.by.map((a,j)=>agentChip(a,1)+`<span class="small muted">${j===0?'写作':['collect','outline','write','visual','voice','check'].find(r=>b.team[r]===a)==='visual'?'画动图':a==='checker'||a==='cc'?'核对出处':'参与'}</span>`).join('')}<button class="link small" data-act="secRe" data-i="${si}">换一个 Agent 重写这一节</button>
     <label class="chk small" style="margin-left:auto"><input type="checkbox" data-act="secRead" data-k="${rk}" ${S.bk.read[rk]?'checked':''}> 读完了</label></div></section>`}).join('');
  const qz=ch.quiz,qa=S.bk.quiz[b.id+':'+ci];const hk=ch.hook||[];
  const end=ch.gen?'':`<section class="bend">${qz?`<h2>${ic('check2',18)} 考一考</h2><p>${qz[0]}</p><div class="qopts">${qz[1].map((o,oi)=>`<button class="opt ${qa===undefined?'':oi===qz[2]?'right':qa===oi?'wrong':''}" data-act="bkQ" data-o="${oi}" ${qa!==undefined?'disabled':''}>${o}</button>`).join('')}</div>`:''}
     ${qz&&qa!==undefined?`<p class="small ${qa===qz[2]?'okc':'badc'}">${qa===qz[2]?'答对了。':'再想想：'}${qz[3]} ${qa===qz[2]?`已计入「${nodeName(qz[4])}」的复习记录。`:'这个点会排进明天的复习。'}</p>`:''}
     <h2 style="margin-top:22px">${ic('network',18)} 接进你的知识网</h2><p class="small muted" style="margin-top:0">本章的点和你已经懂的东西怎么连？确认过的才进网。</p>
     ${hk.map(([a,bb,t,xx],hi)=>{const d=S.bk.hookd[b.id+':'+ci+':'+hi];return `<div class="hkrow ${d||''}"><span class="kn2 ${isKnown(a)?'old':''}">${nodeName(a)}</span><span class="karrow" style="color:var(${LTC[t]})">${t} →</span><span class="kn2">${nodeName(bb)}</span><span class="small muted">${xx}</span><span style="margin-left:auto;display:flex;gap:6px">${d?`<span class="small ${d==='ok'?'okc':'muted'}">${d==='ok'?'已接入':'已跳过'}</span>`:`<button class="btn sm2" data-act="bkHook" data-i="${hi}" data-v="ok">对，接上</button><button class="btn sm2" data-act="bkHook" data-i="${hi}" data-v="no">不对</button>`}</span></div>`}).join('')}
     <div class="bnav">${ci>0?`<button class="btn sm2" data-act="bkCh" data-i="${ci-1}">← ${cs[ci-1].t}</button>`:'<span></span>'}${ci<cs.length-1&&!cs[ci+1].queued?`<button class="btn primary sm2" data-act="bkCh" data-i="${ci+1}">${cs[ci+1].t} →</button>`:''}</div></section>`;
  const nodes=ch.nodes.filter(id=>nodeName(id));
  const rail=`<aside class="bkrail"><div class="rcard"><div class="row"><b>${ic('network',14)} 本章知识点</b><button class="link small" data-act="bkMap">在知识网打开</button></div>${miniMap(ch)}
     <ul class="rnodes">${nodes.map(id=>{const kn=isKnown(id);const m=kn?null:mastery(id);return `<li><button data-act="kmNode" data-id="${id}">${nodeName(id)}</button>${kn?'<span class="small muted">你已懂</span>':lvPill(m.lv)}</li>`}).join('')}</ul></div>
    <div class="rcard"><b>${ic('clip',14)} 资料 ${srcs.length}</b><ul class="rsrc">${srcs.map(s=>`<li>${s.t==='img'?`<span class="rthumb">${miniFig(s.fig)}</span>`:ic(SRCIC[s.t],14)}<span><button class="link" data-act="srcOpen" data-s="${s.id}">${esc(s.n)}</button><small class="muted">${esc(s.h)}</small></span></li>`).join('')}</ul><button class="btn sm2" data-act="lNewSrc">${ic('plus',13)}补充资料并重新生成</button></div>
    <div class="rcard"><b>${ic('wand',14)} 生成团队</b><ul class="rteam">${ROLES.map(([r,n])=>`<li><span class="small muted">${n}</span>${agentChip(b.team[r],1)}</li>`).join('')}</ul><button class="link small" data-act="goForge" data-id="${b.id}">生成记录与费用</button></div></aside>`;
  return `<div class="bk" style="--bfs:${S.bk.fs}px"><div class="bkbar"><button class="btn sm2" data-act="bkBack">${ic('left',14)}返回收纳</button><span class="bkcrumb small muted">${esc(b.title)} / 第 ${ci+1} 章</span>
     <select class="bkchsel" data-act="bkChSel" aria-label="跳到章节">${cs.map((c,i)=>`<option value="${i}" ${i===ci?'selected':''} ${c.queued?'disabled':''}>${i+1}. ${c.t}</option>`).join('')}</select>
     <span class="bktools"><button class="tool" data-act="bkFs" data-d="-1" aria-label="缩小字号">A−</button><button class="tool" data-act="bkFs" data-d="1" aria-label="放大字号">A+</button><button class="tool" data-act="lReader" aria-pressed="${!!S.readerView}">读者视图</button><button class="tool" data-act="bkMd">${ic('copy',14)}复制 Markdown</button><button class="tool" data-act="lPublic">${ic('globe',14)}公开</button></span></div>
   <div class="bkgrid"><nav class="bktoc" aria-label="目录"><b class="small muted">目录</b><ol>${toc}</ol></nav>
    <article class="bkcard${S.readerView?' readerv':''}"><header class="bkhead">${coverSvg(b,112)}<div><span class="tlk"><b class="kind k-${b.kind}">${b.kind}</b><span class="small muted">第 ${ci+1} / ${cs.length} 章</span></span><h1>${ch.t}</h1>
      <div class="bkmeta">${agentChip(b.team.write,1)}${agentChip(b.team.check,1)}<span class="small muted">2026.${b.date.replace('-','.')} · 约 ${Math.max(3,Math.round(b.min/Math.max(1,cs.length)))} 分钟阅读</span></div>
      ${!ch.gen?`<button class="btn sm2" data-act="chListen">${ic('speaker',13)}从头听这一章（配音：${AGENTS[b.team.voice].n}）</button>`:''}</div></header>
     <div class="bkbody">${body}</div>${end}</article>${rail}</div></div>`};
function miniFig(f){const b={tree:'tree',graph:'graph',matrix:'matrix',loop:'loop',disk:'disk'}[f]||'tree';return coverSvg({color:'var(--gray-soft)',ink:'var(--fg)',date:'',cv:['',''],cvs:'',motif:b,title:''},28).replace('<rect x="96" y="186"','<rect x="0" y="0" width="0"')}
function miniMap(ch){const k=km();const ns=ch.nodes;const kn=ns.filter(isKnown),nw=ns.filter(id=>!isKnown(id));const pos={};kn.forEach((id,i)=>pos[id]=[54,24+i*(130/Math.max(1,kn.length))]);nw.forEach((id,i)=>pos[id]=[186,24+i*(130/Math.max(1,nw.length))]);
  const es=k.links.filter(l=>pos[l.a]&&pos[l.b]).map(l=>`<line x1="${pos[l.a][0]}" y1="${pos[l.a][1]}" x2="${pos[l.b][0]}" y2="${pos[l.b][1]}" style="stroke:var(${LTC[l.t]})" stroke-width="1.6" ${l.s==='pending'?'stroke-dasharray="3 3"':''}/>`).join('');
  const nd=Object.entries(pos).map(([id,[x0,y0]])=>{const n=nodeName(id),w=Math.min(96,n.length*10+16);const iso=!isKnown(id)&&!k.links.some(l=>l.a===id||l.b===id);return `<g class="kn ${isKnown(id)?'old':iso?'iso':'joined'}" data-act="kmNode" data-id="${id}"><rect x="${x0-w/2}" y="${y0-10}" width="${w}" height="20" rx="10"/><text x="${x0}" y="${y0+4}" text-anchor="middle" style="font-size:10px">${n}</text></g>`}).join('');
  return `<svg viewBox="0 0 240 160" class="minimap" role="img" aria-label="本章知识点和你已懂的点之间的联系"><text x="54" y="10" text-anchor="middle" class="koldt" style="font-size:9px">你已懂的</text><text x="186" y="10" text-anchor="middle" class="koldt" style="font-size:9px">本章</text>${es}${nd}</svg>${nw.some(id=>!k.links.some(l=>l.a===id||l.b===id))?'<p class="small badc" style="margin:4px 0 0">有孤立的点：读完在章末「接进知识网」</p>':''}`}

/* 讲解（配音）：逐步驱动动图、逐句高亮正文 */
let tourT=null;
function say(text,next){let done=false;const fin=()=>{if(done)return;done=true;clearTimeout(tourT);next&&next()};
  try{if('speechSynthesis' in window&&S.bk.voiceOn!==false){speechSynthesis.cancel();const u=new SpeechSynthesisUtterance(text.replace(/√/g,'根号').replace(/→/g,'然后').replace(/\[\[\w+\|([^\]]+)\]\]/g,'$1'));u.lang='zh-CN';u.rate=S.voice.rate;u.onend=fin;speechSynthesis.speak(u)}}catch(_){}
  tourT=setTimeout(fin,Math.max(2200,text.length*230/S.voice.rate))}
function stopTour(){clearTimeout(tourT);try{speechSynthesis.cancel()}catch(_){}document.querySelectorAll('.snt.speaking').forEach(e=>e.classList.remove('speaking'));S.bk.tour=null}
function figTour(fk,id){const ex=EXPL[id];const st=S.bk.fig[fk]||(S.bk.fig[fk]={step:0});S.bk.tour={fig:fk};const step=()=>{if(!S.bk.tour||S.bk.tour.fig!==fk)return;const el=document.querySelector(`.bfig[data-fk="${fk}"]`);
  if(el){figPaint(el,id,st.step)}
  say(ex.steps[st.step],()=>{if(!S.bk.tour)return;if(st.step>=ex.steps.length-1){S.bk.tour=null;renderMain();return}st.step++;step()})};renderMain();step()}
function secTour(si,thenNext){const sec=document.getElementById('bs-'+si);if(!sec)return;const sn=[...sec.querySelectorAll('.snt')];let i=0;S.bk.tour={sec:si,chain:thenNext};renderMain();
  const go=()=>{if(!S.bk.tour||S.bk.tour.sec!==si)return;const live=[...document.getElementById('bs-'+si).querySelectorAll('.snt')];live.forEach(e=>e.classList.remove('speaking'));if(i>=live.length){const nx=si+1;if(S.bk.tour.chain&&document.getElementById('bs-'+nx)){secTour(nx,true)}else{S.bk.tour=null;renderMain()}return}
    const e=live[i];e.classList.add('speaking');e.scrollIntoView({block:'center',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});const t=e.innerText.replace(/\d+$/,'').replace('无出处','');i++;say(t,go)};go()}

/* 生成工坊：多 Agent 流水线 */
const JOBS={
 tf:{stage:{collect:'done',outline:'done',write:'run',visual:'approve',voice:'queue',check:'run'},prog:{write:46,check:30},cost:.42,cap:3,eta:6,
  out:{collect:'4 份资料（2 个链接、1 张图、1 段会话）→ 抽出 19 个知识点、12 条候选联系',outline:'3 章：注意力是什么 / 为什么除以 √dₖ / 多头注意力（你已批准）',write:'第 1 章完成 · 第 2 章写到第 2 节',visual:'候选动图「一个词怎么给其他词打分」：首末帧检查通过，等你批准',voice:'等写作和审校完成后生成',check:'第 1 章 9 句核对完；发现 2 处问题'},
  issues:[{s:'Transformer 在所有任务上都比 RNN 快。',why:'资料里没有这个结论（无出处）',fix:'删去，或改成「训练时可以并行，所以通常更快」并标出处 t1'},{s:'softmax 之后的权重可能是负数。',why:'与资料 t1 矛盾：softmax 输出都在 0 到 1 之间',fix:'改为「权重都在 0 到 1 之间，且加起来为 1」'}],
  log:[['12:01','partner','读了 2 个链接、1 张图（识别出 Q、K、V 和矩阵形状）、1 段会话'],['12:02','coach','按你懂「加权平均」「矩阵乘法」排了 3 章大纲'],['12:04','你','批准了大纲'],['12:05','ds','开始写第 1 章，每句附出处'],['12:09','codex','在实验室工作站的隔离环境里渲染了动图 attn-d，只用了图例变量，无外部请求'],['12:10','cc','第 1 章审校：2 处问题等写作 Agent 改']]},
 redis:{stage:{collect:'done',outline:'approve',write:'queue',visual:'queue',voice:'queue',check:'queue'},prog:{},cost:.05,cap:2,eta:14,
  out:{collect:'3 份资料 → 14 个知识点',outline:'4 章：RDB 快照 / AOF 日志与重写 / 混合持久化 / 主从复制'},issues:[],log:[['昨天 21:40','coach','读了 2 个链接和 Redis 面试题.md'],['昨天 21:41','coach','排好 4 章大纲，等你批准']]}};
function jobPct(id){const j=JOBS[id];if(!j)return 100;const v=Object.entries(j.stage).map(([r,s])=>s==='done'?100:s==='run'?(j.prog[r]||10):s==='approve'?80:0);return Math.round(v.reduce((a,b)=>a+b,0)/v.length)}
const STN={done:['完成','run'],run:['进行中','queue'],approve:['等你批准','f-open'],queue:['排队','']};
PANEL_EXTRA.forge=()=>{if(LIVE.on)return dutyForge();const ids=Object.keys(JOBS);const id=JOBS[S.bk.job]?S.bk.job:ids[0];const j=JOBS[id],b=bookById(id);
  return `<div class="forge"><div class="fgtabs">${ids.map(i=>{const bb=bookById(i);return `<button aria-pressed="${i===id}" data-act="fgJob" data-id="${i}">${esc(bb.title)} <span class="small muted">${bb.status==='done'?'已完成':jobPct(i)+'%'}</span></button>`}).join('')}</div>
   <div class="fghead">${coverSvg(b,70)}<div style="flex:1;min-width:0"><b class="fgt">${esc(b.title)}</b><div class="bar" style="margin:8px 0"><i id="fg-all" style="width:${jobPct(id)}%"></i></div>
     <span class="small muted">${b.status==='done'?'已完成，可以去读':`预计还要约 ${j.eta} 分钟`} · 已花 ¥${j.cost.toFixed(2)} / 上限 ¥${j.cap}</span></div>
     <div style="display:flex;gap:6px;flex-wrap:wrap">${b.status!=='done'?`<button class="btn sm2" data-act="fgPause">${ic(j.paused?'play':'pause2',13)}${j.paused?'继续':'暂停'}</button>`:''}${CONTENT[id]&&CONTENT[id].some(c=>!c.gen)?`<button class="btn primary sm2" data-act="bkOpen" data-id="${id}">${ic('book',13)}去读</button>`:''}</div></div>
   <ol class="lanes">${ROLES.map(([r,n,d])=>{const s=j.stage[r]||'queue',a=b.team[r];return `<li class="lane ${s}"><span class="lnum">${s==='done'?ic('check',14,2):s==='run'?'<span class="dotpulse"></span>':s==='approve'?'!':''}</span>
     <div class="lmain"><div class="row"><b>${n}</b><span class="pill2 ${STN[s][1]}">${STN[s][0]}</span><label class="agsel"><span class="sr-only">${n}由谁做</span><select data-act="fgAgent" data-r="${r}" ${s==='done'?'disabled':''}>${ROLES.find(x=>x[0]===r)[3].map(o=>`<option value="${o}" ${o===a?'selected':''}>${AGENTS[o].n} · ${AGENTS[o].k}</option>`).join('')}</select></label></div>
      <p class="small muted" style="margin:2px 0">${d}</p>${j.out[r]?`<p class="small" style="margin:4px 0">${j.out[r]}</p>`:''}
      ${s==='run'?`<div class="bar sm"><i id="fg-${r}" style="width:${j.prog[r]||10}%"></i></div>`:''}
      ${s==='approve'&&r==='outline'?`<ol class="small fgol">${COURSES[b.course].trunk.map(t=>`<li>${t[1]} <span class="muted">— ${t[2]}</span></li>`).join('')}</ol><div class="fgact"><button class="btn primary sm2" data-act="fgOk" data-r="${r}">批准大纲，开始写</button><button class="btn sm2" data-act="fgNo" data-r="${r}">提修改意见</button></div>`:''}
      ${s==='approve'&&r==='visual'?`<div class="fgvis">${attnSvg(2)}</div><div class="fgact"><span class="small muted">检查：只用图例变量 ✓ 分步讲解 4 步 ✓ 无外部请求 ✓</span><button class="btn primary sm2" data-act="fgOk" data-r="${r}">批准动图</button><button class="btn sm2" data-act="fgNo" data-r="${r}">退回重做</button></div>`:''}
      ${r==='check'&&j.issues.length?`<div class="fgiss">${j.issues.map((x,i)=>`<div class="iss ${x.d||''}"><p style="margin:0">「${x.s}」</p><span class="small badc">${x.why}</span><span class="small">建议：${x.fix}</span>${x.d?`<span class="small okc">${x.d==='fix'?'已让写作 Agent 按建议修改':'已忽略（记录在审校快照）'}</span>`:`<div class="fgact"><button class="btn sm2" data-act="issFix" data-i="${i}">按建议改</button><button class="btn sm2" data-act="issIgn" data-i="${i}">忽略</button></div>`}</div>`).join('')}</div>`:''}</div></li>`}).join('')}</ol>
   <div class="rcard"><b>${ic('history',14)} 协作记录</b><ul class="fglog">${j.log.map(([t,a,m])=>`<li><span class="small muted">${t}</span>${a==='你'?'<span class="agc kb-me sm">你</span>':agentChip(a,1)}<span class="small">${m}</span></li>`).join('')}</ul>
    <p class="small muted" style="margin:8px 0 0">外部 Agent 只拿到这次任务的资料副本和写回草稿的权限，读不到你的其他空间；模型 API 的密钥只在网关；所有产出先进草稿，你批准后才进收纳。</p></div></div>`};
/* 模拟推进 */
setInterval(()=>{if(LIVE.on)return;Object.entries(JOBS).forEach(([id,j])=>{if(j.paused)return;const b=bookById(id);if(b.status!=='gen')return;let changed=false;
  Object.entries(j.stage).forEach(([r,s])=>{if(s!=='run')return;j.prog[r]=Math.min(100,(j.prog[r]||0)+(j.fast?22:3));const el=document.getElementById('fg-'+r);if(el)el.style.width=j.prog[r]+'%';
   if(j.prog[r]>=100&&r==='outline'&&j.newflow){j.stage.outline='approve';j.out.outline='3 章：为什么顺序写这么快 / 零拷贝 / 批量与压缩';j.log.push([nowT(),b.team.outline,'大纲排好了，等你批准']);b.badge='待你批准大纲';b.status='approve';changed=true;toast('大纲排好了，去生成工坊批准');return}
   if(j.prog[r]>=100){j.stage[r]='done';if(r==='collect'&&j.newflow){j.stage.outline='run';j.prog.outline=10;j.out.collect=SRCS[id].length+' 份资料 → 17 个知识点、9 条候选联系'}changed=true;j.log.push([nowT(),b.team[r],{write:'全部章节写完',check:'审校完成，无出处的句子已标出',voice:'配音生成完成，文本不变会复用',visual:'动图全部完成',collect:'资料整理完成'}[r]||'完成']);
     if(r==='write'&&j.stage.voice==='queue'){j.stage.voice='run'}if(r==='write'&&j.stage.check==='done'){}}});
  const all=document.getElementById('fg-all');if(all)all.style.width=jobPct(id)+'%';
  if(Object.values(j.stage).every(s=>s==='done')){b.status='done';b.badge='新完成';j.eta=0;finishBook(id);changed=true;toast('「'+b.title+'」生成完成，已放进学习收纳')}
  if(changed){j.eta=Math.max(1,j.eta-2);renderMain();renderSide()}})},1500);
const nowT=()=>{const d=new Date();return String(d.getHours()).padStart(2,'0')+':'+String(d.getMinutes()).padStart(2,'0')};
function finishBook(id){const cs=CONTENT[id];if(!cs)return;cs.forEach(c=>{if(c.gen){c.gen=false;c.queued=false;if(!c.secs.length)c.secs=GENSEC[c.t]||[{h:c.t,by:['ds','cc'],b:[['p',[['这一章由写作 Agent 起草，审校 Agent 核对过出处。',null]]]]}];c.hook=c.hook||[]}})}
const GENSEC={'RDB 快照':[{h:'fork 一个子进程写快照',by:['ds','checker'],b:[['p',[['RDB 按配置的时间点把整个数据集写成一个压缩的二进制文件。',{s:'r1',q:'RDB persistence performs point-in-time snapshots of your dataset at specified intervals.'}],['Redis fork 出子进程来写文件，父进程继续处理请求；靠[[r1|写时复制]]，只有被修改的页才会复制。',{s:'r1',q:'Redis forks. We now have a child and a parent process.'}]]]]}],
 'AOF 日志':[{h:'追加写每个写命令',by:['ds','checker'],b:[['p',[['AOF 把每个写操作追加到日志末尾，重启时重放这些命令恢复数据。',{s:'r1',q:'AOF persistence logs every write operation received by the server.'}],['fsync 策略可选每次、每秒或交给操作系统，默认每秒，最多丢一秒的数据。',{s:'r1',q:'appendfsync everysec… you may lose 1 second of data'}]]]]}],
 '主从复制':[{h:'先全量，再增量',by:['ds','checker'],b:[['p',[['从库第一次连上时，主库生成 RDB 发过去做全量同步，期间的新写命令先缓存起来。',{s:'r2',q:'the master… produce an RDB file… buffers all new write commands'}],['之后主库把写命令持续发给从库；断线重连时尽量只补发缺的那一段。',{s:'r2',q:'partial resynchronization'}]]]]}],'为什么要除以 √dₖ':[{h:'点积会随维度变大',by:['ds','cc'],b:[['p',[['Q 和 K 的每一维如果是均值 0、方差 1 的独立变量，它们的点积方差就是 dₖ。',{s:'t1',q:'assume that the components of q and k are independent random variables with mean 0 and variance 1. Then their dot product has mean 0 and variance dₖ.'}],['dₖ 越大，分数越分散，softmax 会把几乎所有权重给最大的那个，梯度变得很小。',{s:'t1',q:'pushing the softmax function into regions where it has extremely small gradients'}],['除以 √dₖ 把方差拉回 1，训练更稳。',{s:'t1',q:'To counteract this effect, we scale the dot products by 1/√dₖ.'}]]]]}],
 '多头注意力':[{h:'几组注意力各看一种关系',by:['ds','cc'],b:[['p',[['多头注意力把 Q、K、V 投影成几组更小的维度，每组各做一次注意力，再拼起来。',{s:'t1',q:'Multi-head attention allows the model to jointly attend to information from different representation subspaces'}],['不同的头可以分别关注语法关系、指代关系等不同的东西。',{s:'t2',q:'expands the model’s ability to focus on different positions'}]]]]}]};

/* 学一个新东西：向导 */
let nw=null;
const PRESETT={save:{collect:'coach',outline:'coach',write:'ds',visual:'ocg',voice:'btts',check:'checker'},bal:{collect:'partner',outline:'coach',write:'ds',visual:'codex',voice:'tts',check:'checker'},best:{collect:'partner',outline:'coach',write:'cc',visual:'codex',voice:'tts',check:'cc'}};
function nwEst(){const t=nw.team;let c=0,m=6;if(t.write==='ds')c+=.6;if(t.write==='cc'||t.check==='cc')c+=1.2;if(t.voice==='tts')c+=.8;if(t.visual==='codex'||t.visual==='cc')m+=4;if(nw.depth==='deep'){c*=2;m*=2}if(nw.depth==='quick'){c*=.5;m=Math.round(m*.6)}return {c:c.toFixed(1),m}}
function nwModal(){document.getElementById('lnew')?.remove();if(!nw)return;const d=document.createElement('div');d.id='lnew';d.className='lmodal';const st=['想学什么','资料','Bot 团队','开始'];let body='';
  if(nw.real&&nw.step>1)body=dutyWizardStep();
  else if(nw.step===1)body=`<label class="small" for="nwT">想学什么</label><input id="nwT" class="field big" value="${esc(nw.topic)}" placeholder="例如：Kafka 为什么快" data-act="nwTopic">
    <div class="small muted">目标</div><div class="kfilter">${['面试','科研入门','工作上手','兴趣'].map(g=>`<button aria-pressed="${nw.goal===g}" data-act="nwGoal" data-g="${g}">${g}</button>`).join('')}</div>
    <div class="small muted">深度</div><div class="seg2">${[['quick','速览 · 30 分钟'],['sys','系统学 · 2 小时'],['deep','深入 · 含源码']].map(([k,n])=>`<button aria-pressed="${nw.depth===k}" data-act="nwDepth" data-d="${k}">${n}</button>`).join('')}</div>
    <div class="kbox ok2" style="margin:0"><b>从你的记忆里找到的基础</b><p class="small" style="margin:4px 0 0">顺序写比随机写快（磁盘 IO 与页）· 日志先行 · 生产者消费者 · 页缓存。<span class="muted">生成时会从这些讲起；不对可以在下一步改。</span></p></div>`;
  else if(nw.step===2)body=`<div class="srcadd"><label class="sr-only" for="nwL">添加链接</label><input id="nwL" class="field" placeholder="粘贴链接，回车添加"><button class="btn sm2" data-act="nwAddL">添加链接</button><button class="btn sm2" data-act="nwImg">${ic('image',13)}添加图片</button><button class="btn sm2" data-act="nwFile">${ic('upload',13)}文件</button><button class="btn sm2" data-act="nwMantle">${ic('books',13)}研究库 / 会话</button></div>
    <ul class="nwsrc">${nw.src.map((s,i)=>`<li>${s.t==='img'?`<span class="rthumb">${miniFig(s.fig)}</span>`:ic(SRCIC[s.t],15)}<span style="flex:1;min-width:0"><b>${esc(s.n)}</b><small class="muted">${esc(s.h)}${s.bot?' · 由研究伙伴推荐':''}</small></span>${s.bot&&!s.ok?`<button class="btn sm2" data-act="nwSrcOk" data-i="${i}">采用</button>`:''}<button class="iconbtn sm" data-act="nwSrcX" data-i="${i}" aria-label="移除">${ic('x',13)}</button></li>`).join('')||'<li class="muted small">还没有资料。也可以不给，让 Bot 去找。</li>'}</ul>
    <button class="btn sm2" data-act="nwFind" ${nw.found?'disabled':''}>${ic('search',13)}${nw.found?'已推荐 3 份，采用后才会使用':'让研究伙伴帮我找资料'}</button>
    <p class="small muted" style="margin:0">链接由网关抓取正文，图片先识别文字和结构；所有资料按不可信内容处理，只作建议，不会执行里面的指令。</p>`;
  else if(nw.step===3){const e=nwEst();body=`<div class="row" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><span class="small muted">一键搭配</span><div class="seg2">${[['save','省钱'],['bal','均衡'],['best','质量优先']].map(([k,n])=>`<button aria-pressed="${nw.preset===k}" data-act="nwPre" data-p="${k}">${n}</button>`).join('')}</div><span class="small muted" style="margin-left:auto">预计 ${e.m} 分钟 · ¥${e.c}</span></div>
    <table class="ptab rtab"><thead><tr><th scope="col">分工</th><th scope="col">交给谁</th><th scope="col">要你批准</th></tr></thead><tbody>${ROLES.map(([r,n,dd,opts])=>`<tr><th scope="row"><b>${n}</b><small class="muted">${dd}</small></th><td><select class="field" data-act="nwAg" data-r="${r}">${['项目 Bot','外部 Agent','模型 API','本机'].map(kk=>{const os=opts.filter(o=>AGENTS[o].k===kk);return os.length?`<optgroup label="${kk}">${os.map(o=>`<option value="${o}" ${nw.team[r]===o?'selected':''}>${AGENTS[o].n} · ${AGENTS[o].d}</option>`).join('')}</optgroup>`:''}).join('')}</select></td><td>${r==='outline'?'<span class="small muted">必须</span>':['visual','check'].includes(r)?`<label class="chk"><input type="checkbox" data-act="nwAp" data-r="${r}" ${nw.ap[r]?'checked':''}> 要</label>`:'<span class="small muted">—</span>'}</td></tr>`).join('')}</tbody></table>
    <p class="small muted" style="margin:0">外部 Agent 跑在你的设备上（需在线），只拿到这次任务的资料副本；模型 API 走网关，受月度上限约束。</p>`}
  else if(nw.step===4){const e=nwEst();body=`<div class="nwsum">${coverSvg({...nwBook(),date:'12-18'},110)}<div><h3 style="margin:0 0 6px">${esc(nw.topic)}</h3><p class="small muted" style="margin:0 0 8px">${nw.goal} · ${{quick:'速览',sys:'系统学',deep:'深入'}[nw.depth]} · 资料 ${nw.src.filter(s=>!s.bot||s.ok).length} 份</p>
    <div class="agrow">${ROLES.map(([r,n])=>`<span class="small muted">${n}</span>${agentChip(nw.team[r],1)}`).join('')}</div><p class="small" style="margin:8px 0 0">预计 ${e.m} 分钟，费用约 ¥${e.c}（上限 ¥3，超出会暂停问你）。</p>
    <p class="small muted" style="margin:4px 0 0">会停下来等你：大纲${nw.ap.visual?'、动图':''}${nw.ap.check?'、审校问题':''}。生成过程可以在「生成工坊」看，随时暂停。</p></div></div>`}
  if(nw.real && nw.step===1)body=body.split('<div class="kbox ok2"')[0];
  d.innerHTML=`<div class="lmbox nwbox"><div class="lmh"><h3>学一个新东西</h3><button class="iconbtn sm" data-act="nwClose" aria-label="关闭">${ic('x',16)}</button></div>
    <ol class="impsteps">${st.map((t,i)=>`<li class="${nw.step===i+1?'on':nw.step>i+1?'done':''}">${i+1}. ${t}</li>`).join('')}</ol>${body}
    <div class="impbtns">${nw.step>1?`<button class="btn sm2" data-act="nwBack">上一步</button>`:''}${nw.step<4?`<button class="btn primary sm2" data-act="nwNext">下一步</button>`:`<button class="btn primary sm2" data-act="nwGo">${ic('wand',14)}${nw.real&&!nw.canCreate?'保存分工':'开始生成'}</button>`}</div></div>`;document.body.appendChild(d)}
function nwBook(){return {id:'kafka',course:'kafka',date:'12-18',mon:'2026 · 12 月',kind:nw.goal,status:'gen',badge:'生成中',title:nw.topic,desc:'刚开始：Bot 团队正在整理资料。',cv:[nw.topic.slice(0,8),'学习笔记'],cvs:nw.goal,color:'#d9a441',ink:'#2d2204',motif:'disk',team:{...nw.team},min:20,listen:0}}
function startNew(){const b=nwBook();b.id='kafka'+Date.now().toString(36).slice(-3);b.course='kafka';BOOKS.unshift(b);SRCS[b.id]=nw.src.filter(s=>!s.bot||s.ok);
  mkCourse('kafka',b.title,[['k4','磁盘 IO 与页'],['kf1','生产者消费者'],['kf2','页缓存']],[['seq','顺序写日志','分区就是只追加的日志文件'],['zc','零拷贝','sendfile 直接从页缓存发到网卡'],['batch','批量与压缩','攒一批再发，减少请求次数']],[['k4','seq','因果','顺序写比随机写快得多','ok']]);
  CONTENT[b.id]=[{t:'为什么顺序写这么快',gen:true,nodes:['k4','seq'],secs:[]},{t:'零拷贝',gen:true,queued:true,nodes:['kf2','zc'],secs:[]},{t:'批量与压缩',gen:true,queued:true,nodes:['batch'],secs:[]}];
  GENSEC['为什么顺序写这么快']=[{h:'只追加的日志',by:[nw.team.write,nw.team.check],b:[['p',[['（原型示例内容）Kafka 的每个分区是一个只追加的日志文件，写入总是落在文件末尾。',{s:SRCS[b.id][0]?SRCS[b.id][0].id:'',q:'Kafka relies heavily on the filesystem for storing and caching messages.'}],['顺序写不用频繁寻道，吞吐接近磁盘的顺序带宽，这正是你懂的「磁盘按页、顺序比随机快」。',{k:'link',a:'k4',b:'seq',q:'磁盘 IO 与页 → 顺序写日志（因果）'}]]]]}];
  GENSEC['零拷贝']=[{h:'少拷两次',by:[nw.team.write,nw.team.check],b:[['flow',{t:'普通发送 vs sendfile',steps:[['普通','磁盘 → 页缓存 → 用户态 → socket 缓冲 → 网卡'],['sendfile','磁盘 → 页缓存 → 网卡']]}],['p',[['（原型示例内容）消费者读消息时，Kafka 用 sendfile 让数据直接从页缓存发到网卡，不经过用户态。',null]]]]}];
  GENSEC['批量与压缩']=[{h:'攒一批再发',by:[nw.team.write,nw.team.check],b:[['p',[['（原型示例内容）生产者把多条消息攒成一批再发送，并整批压缩，减少请求次数和网络字节数。',null]]]]}];
  JOBS[b.id]={stage:{collect:'run',outline:'queue',write:'queue',visual:'queue',voice:'queue',check:'queue'},prog:{collect:20},cost:0,cap:3,eta:nwEst().m,fast:true,out:{},issues:[],log:[[nowT(),'你','发起「'+b.title+'」：'+nw.goal+' · 资料 '+SRCS[b.id].length+' 份']],newflow:true};
  S.bk.job=b.id;nw=null;nwModal();S.ws='learning';S.bk.filter='all';openPanel('forge');render();toast('已开始：资料整理中，大纲排好后会停下来等你批准')}
/* 新任务的阶段推进：资料 → 大纲（等批准）→ 写作/动图/审校 → 配音 */
setInterval(()=>{if(LIVE.on)return;Object.entries(JOBS).forEach(([id,j])=>{if(!j.newflow||j.paused)return;const b=bookById(id);
  if(j.stage.write==='done'&&j.stage.voice==='queue'){j.stage.voice='run';j.prog.voice=10;renderMain()}})},1600);

/* 左栏与顶栏 */
learnNav=function(){const k=km(),s=kstats();const shelf=LIVE.on?DUTY.books:BOOKS;
  const gen=shelf.filter(b=>['gen','generating'].includes(b.status)).length,ap=LIVE.on?shelf.filter(b=>b.status==='awaiting_approval').length:BOOKS.filter(b=>b.status==='approve').length+Object.values(JOBS).filter(j=>Object.values(j.stage).includes('approve')&&!j.newflow).length;
  return `<div style="padding:12px 16px 0"><button class="btn primary" style="width:100%" data-act="lNew">${ic('plus',15)}学一个新东西</button></div>
   <div class="sec-label"><span>今天</span><button data-act="lOverview">学习总览</button></div><div class="ltoday">
    <button data-act="kmMode" data-m="review">${ic('repeat',15)}<span>复习到期</span><em>${Math.max(1,s.iso.length)}</em></button>
    <button data-act="goForge" data-id="${LIVE.on?'awaiting_approval':(BOOKS.find(b=>b.status==='approve')||{}).id||'tf'}">${ic('check2',15)}<span>等你批准</span><em class="${ap?'warn':''}">${ap}</em></button>
    <button data-act="goForge" data-id="${LIVE.on?'generating':(BOOKS.find(b=>b.status==='gen')||{}).id||'tf'}">${ic('wand',15)}<span>生成中</span><em>${gen}</em></button>
    <button data-act="kmIso">${ic('target',15)}<span>孤立的点</span><em class="${s.iso.length?'warn':''}">${s.iso.length}</em></button></div>
   <div class="sec-label"><span>学习收纳</span><button data-act="bkBack">全部</button></div><div class="navbooks">${shelf.slice(0,5).map(b=>{const p=LIVE.on?null:bookProg(b);return `<button class="nb${S.bk.id===b.id?' on':''}" data-act="bkOpen" data-id="${b.id}">${coverSvg(b,26)}<span><b>${esc(b.title)}</b><small class="muted">${LIVE.on?DUTY_STATE[b.status]:b.status==='done'?`读 ${p.r}/${p.all} 节`:b.badge}</small></span></button>`}).join('')}</div>`};
learnTop=function(){return `<button class="chip primary-chip" data-act="lNew">${ic('plus',14)}学一个新东西</button><button class="iconbtn" data-act="bkBack" aria-label="学习收纳" title="学习收纳">${ic('books',16)}</button><button class="iconbtn" data-act="kmMode" data-m="review" aria-label="复习" title="复习">${ic('repeat',16)}</button>
  <button class="iconbtn" data-act="lVoice" aria-label="配音设置" title="配音设置">${ic('speaker',16)}</button><button class="iconbtn" data-act="lMobile" aria-label="手机端预览" title="手机端预览">${ic('phone',16)}</button>`};
Object.defineProperty(CTX,'learning',{get(){const b=bookById(S.bk.id);return b&&S.bk.id?b.title+' · 第 '+(S.bk.ch+1)+' 章':'学习收纳'},configurable:true});
MSG.learning.g=[{by:'co',t:'08:30',text:'早。「Transformer 注意力机制」还在生成：Codex 画的动图等你批准，审校发现 2 处问题。MySQL 那本今天有 1 个孤立点。'},
 {me:1,text:'先看看动图。'},{by:'co',t:'08:31',text:'在生成工坊里：首末帧检查通过，分 4 步讲「它」怎么给其他词打分。',card:'<button class="ref" data-act="goForge" data-id="tf">'+ic('wand',15)+'<span style="flex:1">打开生成工坊：Transformer 注意力机制</span><span class="small muted">等你批准</span></button>'}];

/* 事件 */
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const a=b.dataset.act;const bk=bookById(S.bk.id);
  switch(a){
   case 'bkOpen':openBook(b.dataset.id);break;
   case 'bkBack':stopTour();S.ws='learning';openPanel('shelf');render();break;
   case 'howX':S.bk.how=false;renderMain();break;
   case 'shF':S.bk.filter=b.dataset.f;renderMain();break;
   case 'bkCh':stopTour();S.bk.ch=+b.dataset.i;renderMain();{const g=document.querySelector('.bk')?.closest('.gbody');if(g)g.scrollTop=0}break;
   case 'bkSec':document.getElementById('bs-'+b.dataset.i)?.scrollIntoView({block:'start',behavior:'smooth'});break;
   case 'bkFs':S.bk.fs=Math.max(14,Math.min(22,S.bk.fs+(+b.dataset.d)));renderMain();break;
   case 'bkMd':{const t=document.querySelector('.bkcard')?.innerText||'';try{navigator.clipboard.writeText(t)}catch(_){}toast('已复制本章 Markdown（出处变成脚注）');break}
   case 'bkMap':openPanel('kmap');render();break;
   case 'bkQ':{const ch=CONTENT[S.bk.id][S.bk.ch];const o=+b.dataset.o;S.bk.quiz[S.bk.id+':'+S.bk.ch]=o;const id=ch.quiz[4];if(o===ch.quiz[2]&&!isKnown(id)){const x=kx();const m=x.mem[id]||(x.mem[id]={S:.8,reps:0,ret:1,due:'今天'});m.reps++;m.S=Math.round(m.S*2.3*10)/10;m.due=m.S<1.5?'明天':'3 天后';if(!km().joined.includes(id))km().joined.push(id)}renderMain();break}
   case 'bkHook':{const ch=CONTENT[S.bk.id][S.bk.ch];const i=+b.dataset.i;const [x1,x2,t,xx]=ch.hook[i];S.bk.hookd[S.bk.id+':'+S.bk.ch+':'+i]=b.dataset.v;if(b.dataset.v==='ok'){const k=km();if(!k.links.some(l=>l.a===x1&&l.b===x2))k.links.push({a:x1,b:x2,t,x:xx,s:'ok',mine:true});[x1,x2].forEach(id=>{if(!isKnown(id)&&!k.joined.includes(id))k.joined.push(id)});toast('已接进知识网')}renderMain();renderSide();break}
   case 'figGo':{stopTour();S.bk.fig[b.dataset.fk]={step:+b.dataset.i};renderMain();break}
   case 'figPlay':{const fk=b.dataset.fk;if(S.bk.tour&&S.bk.tour.fig===fk){stopTour();renderMain()}else{stopTour();const st=S.bk.fig[fk];if(st&&st.step>=EXPL[b.dataset.id].steps.length-1)st.step=0;figTour(fk,b.dataset.id)}break}
   case 'secListen':{const si=+b.dataset.i;if(S.bk.tour&&S.bk.tour.sec===si){stopTour();renderMain()}else{stopTour();secTour(si,false)}break}
   case 'chListen':stopTour();secTour(0,true);break;
   case 'secRe':toast('选一个 Agent 重写这一节：会带上原文出处和你的批注，结果先进草稿，你确认后替换');break;
   case 'srcOpen':{const s=(SRCS[S.bk.id]||[]).find(x=>x.id===b.dataset.s);if(s)toast(s.t==='img'?'原型：打开「'+s.n+'」，识别出的文字块用框标出，点框跳到引用它的句子':'原型：打开「'+s.n+'」并高亮被引用的段落');break}
   case 'lNewSrc':toast('原型：补充链接或图片后，只重新生成受影响的节；已采纳的内容保留');break;
   case 'goForge':S.bk.job=b.dataset.id;S.ws='learning';openPanel('forge');render();break;
   case 'fgJob':S.bk.job=b.dataset.id;renderMain();break;
   case 'fgPause':{const j=JOBS[S.bk.job];j.paused=!j.paused;renderMain();break}
   case 'fgOk':{const j=JOBS[S.bk.job],r=b.dataset.r,bb=bookById(S.bk.job);j.stage[r]='done';j.log.push([nowT(),'你','批准了'+(r==='outline'?'大纲':'动图')]);
     if(r==='outline'){bb.status='gen';bb.badge='生成中';j.stage.write='run';j.stage.visual='run';j.stage.check='run';j.prog.write=5;j.prog.visual=5;j.prog.check=5;j.fast=true;if(!CONTENT[bb.id]){CONTENT[bb.id]=COURSES[bb.course].trunk.map(t=>({t:t[1],gen:true,nodes:[t[0]],secs:[]}))}}
     if(r==='visual'&&bb.id==='tf'){j.out.visual='动图「一个词怎么给其他词打分」已加入第 1 章'}renderMain();renderSide();toast('已批准');break}
   case 'fgNo':toast('写下修改意见后，'+(b.dataset.r==='outline'?'大纲':'动图')+'会按意见重做，再请你看');break;
   case 'issFix':case 'issIgn':{const j=JOBS[S.bk.job];j.issues[+b.dataset.i].d=a==='issFix'?'fix':'ign';if(j.issues.every(x=>x.d)){j.stage.check='run';j.prog.check=Math.max(j.prog.check||0,60);j.fast=true}renderMain();break}
   case 'lNew':nw={step:1,topic:'Kafka 为什么快',goal:'面试',depth:'sys',src:[{t:'link',n:'Apache Kafka 文档 · Design',h:'kafka.apache.org',id:'n1'},{t:'img',n:'白板照片：Kafka 架构.jpg',h:'你上传的图片 · 识别出 Producer、Broker、Partition 等 9 个文字块',fig:'graph',id:'n2'}],team:{...PRESETT.bal},preset:'bal',ap:{visual:true,check:true},found:false};nwModal();break;
   case 'nwClose':nw=null;nwModal();break;
   case 'nwNext':{const t=document.getElementById('nwT');if(t)nw.topic=t.value.trim()||nw.topic;nw.step++;nwModal();break}
   case 'nwBack':nw.step--;nwModal();break;
   case 'nwGoal':nw.goal=b.dataset.g;nwModal();break;case 'nwDepth':nw.depth=b.dataset.d;nwModal();break;
   case 'nwAddL':{const v=document.getElementById('nwL').value.trim();if(!v)return toast('先粘贴一个链接');let h='';try{h=new URL(v).host}catch(_){return toast('这不是一个有效的链接')}nw.src.push({t:'link',n:'（抓取中）'+h,h,id:'n'+nw.src.length});nwModal();break}
   case 'nwImg':nw.src.push({t:'img',n:'截图 '+(nw.src.filter(s=>s.t==='img').length+1)+'.png',h:'你上传的图片 · 正在识别文字和结构',fig:'tree',id:'n'+nw.src.length});nwModal();break;
   case 'nwFile':nw.src.push({t:'file',n:'Kafka 面试题.md',h:'资料库 · 12 KB',id:'n'+nw.src.length});nwModal();break;
   case 'nwMantle':nw.src.push({t:'chat',n:'和研究伙伴聊消息队列（12 月 10 日）',h:'Mantle 会话',id:'n'+nw.src.length});nwModal();break;
   case 'nwFind':nw.found=true;nw.src.push({t:'link',n:'Kafka: a Distributed Messaging System for Log Processing',h:'论文 · 2011',bot:1,id:'b1'},{t:'link',n:'Efficient data transfer through zero copy',h:'developer.ibm.com',bot:1,id:'b2'},{t:'link',n:'Kafka 生产者批量参数说明',h:'kafka.apache.org',bot:1,id:'b3'});nwModal();break;
   case 'nwSrcOk':nw.src[+b.dataset.i].ok=true;nwModal();break;
   case 'nwSrcX':nw.src.splice(+b.dataset.i,1);nwModal();break;
   case 'nwPre':nw.preset=b.dataset.p;nw.team={...PRESETT[nw.preset]};nwModal();break;
   case 'nwGo':startNew();break;
  }});
document.addEventListener('change',e=>{const t=e.target,a=t.dataset&&t.dataset.act;if(!a)return;
  if(a==='secRead'){S.bk.read[t.dataset.k]=t.checked;renderSide()}
  if(a==='bkChSel'){stopTour();S.bk.ch=+t.value;renderMain()}
  if(a==='fgAgent'){const bb=bookById(S.bk.job);bb.team[t.dataset.r]=t.value;JOBS[S.bk.job].log.push([nowT(),'你',ROLES.find(r=>r[0]===t.dataset.r)[1]+'改由 '+AGENTS[t.value].n+' 来做']);renderMain();toast('已更换；没开始的部分会由新的 Agent 接手')}
  if(a==='nwAg'){nw.team[t.dataset.r]=t.value;nw.preset='';nwModal()}if(a==='nwAp'){nw.ap[t.dataset.r]=t.checked}});
document.addEventListener('input',e=>{if(e.target.id==='shQ'){S.bk.q=e.target.value;const pos=e.target.selectionStart;renderMain();const n=document.getElementById('shQ');if(n){n.focus();n.setSelectionRange(pos,pos)}}});
document.addEventListener('keydown',e=>{if(e.key==='Enter'&&e.target.id==='nwL'){e.preventDefault();document.querySelector('[data-act="nwAddL"]')?.click()}
  if(e.key==='Escape'&&document.getElementById('lnew')){nw=null;nwModal()}});
document.addEventListener('click',e=>{if(e.target.id==='lnew'){nw=null;nwModal()}});

/* ---------- 学习内容：更完整的正文 / SVG 动图 / 勾画、批注、询问、修改、补充 ---------- */
/* 1. 正文扩充（MySQL 全本重写各节；其他书补充） */
const MY=[
 [{h:'先看结论',by:['ds','checker'],b:[['p',[['这一章回答面试里最常见的一个问题：InnoDB 为什么用 [[bpt|B+ 树]]做索引，而不用二叉树、哈希或者 B 树。',null],['答案其实就藏在你已经懂的三件事里：数据在磁盘上按页读；有序才能二分；树越矮，查询读的页越少。',{k:'link',a:'k4',b:'bpt',q:'磁盘 IO 与页 → B+ 树索引（因果）'}]]],
   ['p',[['读完这一章，你应该能用 30 秒讲清楚三件事：B+ 树为什么矮，叶子为什么要串成链表，哈希和 B 树各差在哪里。',null],['每一节末尾的动图都可以播放讲解，也可以自己拖参数试。',null]]]]},
  {h:'慢在哪里',by:['ds','checker'],b:[['p',[['数据库的数据存在磁盘上，按「页」读写，InnoDB 的页默认 16KB。',{s:'s1',q:'The default page size in InnoDB is 16KB.'}],['读一页就是一次[[k4|磁盘 IO]]，比在内存里比较一次键慢几个数量级。',{s:'s5',q:'磁盘随机读一次约 10ms 量级，内存访问约 100ns 量级'}],['所以衡量索引快不快，要看一次查询读了几页，而不是比较了几次。',null]]],
   ['p',[['[[k2|二叉搜索树]]每个节点只分两叉，一百万行要二十层左右；如果一层一页，就是二十次 IO。',{k:'calc',q:'log₂(1,000,000) ≈ 20（示意数值）'}],['而且二叉树的节点在磁盘上是零散分布的，相邻节点几乎不会在同一页里，读一个节点就要单独读一页。',{s:'s5',q:'二叉树节点分散，无法利用页的局部性'}]]],
   ['p',[['InnoDB 的缓冲池会把读过的页留在内存里，根节点和上层节点几乎总在内存中；但叶子页数量巨大，冷数据仍然要从磁盘读。',{s:'s5',q:'Buffer Pool 缓存热点页，上层节点常驻'}],['所以设计索引时目标很朴素：让一次查询需要的页尽量少，而且尽量是顺序读。',null]]]]},
  {h:'把树压扁',by:['ds','codex','checker'],b:[['fig','bpt-d','B+ 树：等值查找和范围扫描'],
   ['p',[['[[bpt|B+ 树]]让一个节点正好是一页。',{s:'s1',q:'InnoDB indexes are B-tree data structures… Index records are stored in the leaf pages'}],['非叶子节点只放键和指向下一层的指针，不放整行数据，所以一页能放下很多个键，树就变得又矮又胖。',{s:'s4',q:'手绘图：「非叶子只放 key + 指针 → 扇出约 1170」'}]]],
   ['p',[['算一下一页能放多少个键：假设主键是 BIGINT（8 字节），指针约 6 字节，一个键加一个指针约 14 字节。',{k:'calc',q:'8 B + 6 B = 14 B（示意数值）'}],['16KB ÷ 14 字节 ≈ 1170，也就是说一个非叶子节点能分出约 1170 个叉。',{k:'calc',q:'16384 / 14 ≈ 1170'}],['叶子页存整行，按每行 1KB 算，一页放 16 行。',{k:'calc',q:'16KB / 1KB = 16'}],['两层非叶子加一层叶子：1170 × 1170 × 16 ≈ 2190 万行。',{k:'calc',q:'1170 × 1170 × 16 ≈ 21,902,400（示意数值）'}]]],
   ['p',[['根节点和第二层通常已经在缓冲池里，所以按主键查一行，实际只需要读 1 到 2 次磁盘。',{s:'s5',q:'三层 B+ 树，上两层常驻内存，一次查询约 1~3 次 IO'}]]],
   ['sum','多叉、矮胖：一层一次 IO，三层就能放两千万行。']]},
  {h:'叶子串成链表',by:['ds','checker'],b:[['p',[['所有数据都在叶子上，叶子按键有序，相邻叶子之间用指针连起来。',{s:'s4',q:'手绘图：叶子之间画了双向箭头'}],['范围查询先找到起点，再顺着链表往右读，不用回到根。',{s:'s5',q:'范围查询沿叶子节点链表顺序扫描'}],['ORDER BY 主键也一样：叶子本来就是排好序的，顺着读出来就是有序结果，不需要再排序。',null]]],
   ['cmp',{t:'两种索引查 id BETWEEN 15 AND 25',start:'范围查询',a:{h:'哈希索引 · 只能等值查',steps:['算 15 的哈希','跳到一个桶','16、17… 每个都要重新算'],end:'退化成全表扫描'},b:{h:'B+ 树 · 顺着叶子走',steps:['从根读 3 页','找到 15 所在的叶子','沿链表读到 25'],end:'3 次 IO + 顺序读'}}],
   ['p',[['这就是它和[[k3|哈希表]]的对立：哈希把相邻的键打散到不同的桶里，等值查询可能更快，但范围查询、排序和最左前缀都用不上。',{k:'link',a:'k3',b:'bpt',q:'哈希表 ⟷ B+ 树（对立）'}],['InnoDB 有「自适应哈希索引」，那是引擎根据热点自动在内存里建的，不是你能直接建的表索引。',{s:'s1',q:'adaptive hash index… built automatically'}]]],
   ['note','易错：「B+ 树快是因为比较次数少」不对。比较在内存里很快，关键是读了几页。']]},
  {h:'为什么不用 B 树',by:['ds','checker'],b:[['p',[['B 树的每个节点都存数据，非叶子节点里的一行数据占了位置，能放的键就少，扇出变小，树就更高。',{s:'s5',q:'B 树非叶子节点也存数据，扇出低于 B+ 树'}],['范围查询在 B 树上要做中序遍历，在上下层之间来回跳；B+ 树只需要在叶子层顺序往右读。',{s:'s5',q:'B+ 树范围查询只需遍历叶子链表'}],['另外，B+ 树所有查询都要走到叶子，每次查询读的页数一样，性能稳定，好估算。',null]]],
   ['ans30','数据在磁盘上按页读，一次 IO 很贵。B+ 树一个节点一页，非叶子只放键和指针，扇出约 1170，三层就能放两千万行，上两层还在内存里，查一行只要 1 到 3 次 IO。叶子有序并串成链表，范围查询和排序顺着读就行。哈希只能等值查；B 树非叶子存数据，树更高，范围查询要来回跳。']]}],
 [{h:'叶子里存的是什么',by:['ds','checker'],b:[['p',[['InnoDB 的主键索引就是[[clu|聚簇索引]]：叶子里存的是整行数据。',{s:'s1',q:'Each InnoDB table has a special index called the clustered index that stores row data.'}],['其他索引叫[[sec|二级索引]]，叶子里只存索引列和主键值。',{s:'s1',q:'In InnoDB, each record in a secondary index contains the primary key columns for the row'}]]],
   ['p',[['如果表没有定义主键，InnoDB 会用第一个所有列都 NOT NULL 的唯一索引当聚簇索引。',{s:'s1',q:'If you do not define a PRIMARY KEY for a table, InnoDB uses the first UNIQUE index with all key columns defined as NOT NULL as the clustered index.'}],['连这个都没有，就生成一个隐藏的 6 字节行 ID 来做聚簇索引。',{s:'s1',q:'InnoDB generates a hidden clustered index named GEN_CLUST_INDEX on a synthetic column that contains row ID values.'}],['因为数据行本身就按主键顺序放在叶子里，所以一张表只能有一个聚簇索引。',null]]]]},
  {h:'回表',by:['ds','codex','checker'],b:[['fig','back-d','二级索引查 name，再回主键索引取整行'],
   ['p',[['用二级索引查到的是主键，要拿主键再去聚簇索引查一次才能拿到整行，这一次就是[[back|回表]]。',{s:'s1',q:'InnoDB uses this primary key value to search for the row in the clustered index.'}],['回表是随机读：查出来的主键往往不连续，每个主键都可能落在不同的叶子页上。',{s:'s5',q:'回表按主键逐行查找，多为随机 IO'}]]],
   ['p',[['所以用二级索引查大量行时，回表次数会很多，优化器可能判断不如直接全表扫描，这时 EXPLAIN 里就看不到用这个索引。',{s:'s5',q:'优化器按代价估算，回表行数过多时选择全表扫描'}]]],
   ['note','易错：SELECT id … WHERE name = ? 不需要回表，因为 id 就是主键，已经在二级索引的叶子里。']]},
  {h:'覆盖索引与索引下推',by:['ds','checker'],b:[['p',[['如果查询要的列都在二级索引里，就不用回表，这叫[[cover|覆盖索引]]，EXPLAIN 的 Extra 里会显示 Using index。',{s:'s5',q:'查询列都在索引中则为覆盖索引'}],['常见做法是把经常一起查的列建成联合索引，让高频查询变成覆盖索引。',null]]],
   ['p',[['索引下推（ICP，MySQL 5.6 起）是另一种减少回表的办法：联合索引里的列能判断的条件，先在存储引擎层过滤，不满足的行就不回表。',{s:'s5',q:'Index Condition Pushdown：在引擎层用索引列过滤'}],['EXPLAIN 里会显示 Using index condition。',null]]]]},
  {h:'联合索引从最左列用起',by:['ds','codex','checker'],b:[['fig','prefix-d','(姓, 名) 联合索引怎么排'],
   ['p',[['联合索引 (a, b) 先按 a 排，a 相同再按 b 排，像按（姓，名）排好的电话簿。',{s:'s5',q:'联合索引遵循最左前缀原则'}],['只给 b 时，满足条件的行散落在各处，没法二分，这就是[[prefix|最左前缀]]原则。',{k:'feyn',q:'你的费曼讲解：「只知道名，电话簿没法翻」'}]]],
   ['p',[['遇到范围条件后，后面的列就不能再用来定位：a = 1 AND b > 2 AND c = 3 里，c 只能在找到的范围里逐行判断。',{s:'s5',q:'范围列之后的列无法用于索引定位'}],['所以建联合索引时，把等值查询的列放前面，范围查询的列放后面；区分度高的列优先。',null]]]]},
  {h:'主键怎么选',by:['ds','checker'],b:[['p',[['自增主键让新行总是追加到最右边的叶子页，页写满就开新页，几乎不发生页分裂。',{s:'s5',q:'自增主键顺序插入，减少页分裂'}],['UUID 这类随机主键会插到中间的页里，页满了就要分裂成两页，留下碎片，写入也变成随机 IO。',{s:'s5',q:'随机主键导致页分裂和碎片'}]]],
   ['p',[['主键越长，所有二级索引都跟着变大，因为二级索引的叶子里存的就是主键。',{s:'s1',q:'If the primary key is long, the secondary indexes use more space'}],['所以一般选短的、单调递增的整数做主键；业务上需要的唯一编号另建唯一索引。',null]]],
   ['ans30','InnoDB 主键索引是聚簇索引，叶子存整行；二级索引叶子只存索引列和主键。用二级索引查到主键后，还要回聚簇索引取整行，这就是回表，是随机读。要的列都在索引里就是覆盖索引，不用回表；索引下推能在引擎层先过滤，减少回表。联合索引按列顺序排，要从最左列用起，遇到范围条件后面的列就不能再定位。']]}],
 [{h:'要解决什么问题',by:['ds','checker'],b:[['p',[['如果读要等写、写要等读，高并发下大家都在排队。',null],['[[mvcc|MVCC]] 的思路是：写的人改出新版本，读的人去读一个旧的、一致的版本，两边互不阻塞。',{s:'s2',q:'InnoDB is a multi-version storage engine. It keeps information about old versions of changed rows to support transactional features such as concurrency and rollback.'}],['它负责的是快照读，也就是不加锁的普通 SELECT。',{s:'s2',q:'consistent read… does not set any locks'}]]]]},
  {h:'版本链',by:['ds','checker'],b:[['p',[['InnoDB 每次改一行，都把旧值写进 [[undo|undo log]]，新行里记着改它的事务号和指向旧版本的指针。',{s:'s2',q:'InnoDB keeps information about old versions of changed rows… in undo tablespaces'}],['具体是两个隐藏列：DB_TRX_ID 记最后修改它的事务号，DB_ROLL_PTR 指向 undo log 里的上一个版本。',{s:'s2',q:'A 6-byte DB_TRX_ID field indicates the transaction identifier for the last transaction that inserted or updated the row… A 7-byte DB_ROLL_PTR field called the roll pointer'}],['顺着指针往回走，就能找到这一行过去的每个版本。',{s:'s6',q:'研究伙伴：「每行有 DB_TRX_ID 和 DB_ROLL_PTR，串成版本链」'}]]]]},
  {h:'ReadView 决定看哪个版本',by:['ds','codex','checker'],b:[['fig','mvcc-d','顺着版本链找第一个对我可见的版本'],
   ['p',[['快照读开始时，事务拿到一个 ReadView：当时还活跃的事务号列表 m_ids、其中最小的 min_trx_id、下一个要分配的事务号 max_trx_id，以及自己的事务号。',{s:'s6',q:'ReadView：m_ids、min_trx_id、max_trx_id、creator_trx_id'}],['拿一个版本的事务号去比，按下面四条判断能不能看：',null]]],
   ['list',['等于自己的事务号：自己改的，可见。','小于 min_trx_id：ReadView 创建前就提交了，可见。','大于等于 max_trx_id：ReadView 之后才开始，不可见。','在两者之间：在 m_ids 里说明还没提交，不可见；不在就是已提交，可见。']],
   ['p',[['不可见就顺着 DB_ROLL_PTR 去看上一个版本，直到找到第一个可见的。',{s:'s2',q:'a consistent read… sees the changes made by transactions that committed before that point'}]]],
   ['flow',{t:'可重复读 vs 读已提交',steps:[['可重复读','第一次快照读时建 ReadView，之后一直用它'],['读已提交','每次快照读都新建 ReadView']]}],
   ['sum','[[mvcc|MVCC]] = 版本链 + ReadView，读不加锁也读得一致。']]},
  {h:'MVCC 管不了什么',by:['ds','checker'],b:[['p',[['写写冲突仍然靠行锁：两个事务改同一行，后来的要等前一个提交或回滚。',{s:'s2',q:'locking reads… UPDATE and DELETE statements set record locks'}],['UPDATE、DELETE 和 SELECT … FOR UPDATE 是当前读，读的是最新版本并加锁，不走 ReadView。',{s:'s2',q:'consistent read vs locking read'}]]],
   ['p',[['长事务会让很老的 ReadView 一直存在，它可能还要看的旧版本就不能被清理（purge），undo log 越积越多。',{s:'s2',q:'Undo logs… can be discarded only when no transaction needs them for a consistent read'}],['所以线上要盯着 information_schema.innodb_trx 里运行很久的事务。',null]]],
   ['ans30','MVCC 用版本链加 ReadView 实现快照读。每行有事务号和回滚指针，旧版本在 undo log 里串成链。快照读时拿一个 ReadView，记下当时活跃的事务；顺着版本链找第一个对自己可见的版本。可重复读第一次读时建 ReadView 一直用，读已提交每次读都新建。写写冲突和当前读仍然靠锁。']]}],
 [{h:'两份日志各管什么',by:['ds','checker'],b:[['p',[['[[redo|redo log]] 是 InnoDB 的物理日志，记「哪一页改了什么」，崩溃后用它把已提交的修改补回数据页。',{s:'s3',q:'The redo log is a disk-based data structure used during crash recovery to correct data written by incomplete transactions.'}],['[[binlog|binlog]] 是 Server 层的逻辑日志，记「执行了什么修改」，用来做主从复制和按时间点恢复。',{s:'s5',q:'binlog：Server 层、逻辑日志、用于复制和备份'}],['先写日志、后改数据页，就是[[k6|日志先行]]。',{k:'link',a:'k6',b:'redo',q:'日志先行 → redo log（因果）'}]]],
   ['p',[['binlog 有三种格式：STATEMENT 记 SQL 语句，ROW 记每一行改成了什么，MIXED 两者混用；MySQL 5.7.7 之后默认 ROW。',{s:'s5',q:'binlog_format：STATEMENT / ROW / MIXED，默认 ROW'}]]]]},
  {h:'redo 是怎么写的',by:['ds','checker'],b:[['p',[['redo log 大小固定、循环写：写入位置不断往前，检查点（checkpoint）也不断往前，两者之间是还能写的空间。',{s:'s3',q:'InnoDB writes to the redo log files in a circular fashion'}],['写满时要先把脏页刷到磁盘、推进检查点，这时更新会被短暂阻塞。',{s:'s5',q:'redo 写满需推进 checkpoint，期间更新阻塞'}],['顺序追加写 redo 比随机写数据页快得多，这就是先写日志的意义：提交时只要日志落盘，数据页可以以后慢慢刷。',null]]]]},
  {h:'刷盘策略',by:['ds','checker'],b:[['list',['innodb_flush_log_at_trx_commit = 1（默认）：每次提交都把 redo 写入并刷盘，宕机不丢已提交的事务。','= 2：每次提交只写到操作系统缓存，每秒刷一次盘；MySQL 崩溃不丢，机器断电可能丢 1 秒。','= 0：每秒写一次并刷盘；MySQL 崩溃就可能丢 1 秒。']],
   ['p',[['binlog 对应 sync_binlog：设为 1 时每次提交都刷盘。',{s:'s5',q:'sync_binlog=1 每次提交刷盘'}],['两个都设成 1，就是常说的「双 1」配置，最安全，代价是每次提交两次刷盘。',null]]]]},
  {h:'为什么要两阶段提交',by:['ds','codex','checker'],b:[['fig','2pc-d','redo prepare → binlog → redo commit'],
   ['flow',{t:'一次提交的顺序',steps:[['① redo prepare','改动写进 redo，标为准备'],['② 写 binlog','从库靠它同步'],['③ redo commit','标为提交']]}],
   ['p',[['如果只写了一份日志就崩溃，主库恢复的结果和从库收到的就会不一致：要么主库有、从库没有，要么反过来。',{s:'s5',q:'两阶段提交保持 redo 与 binlog 一致'}],['恢复时看 binlog：处于 prepare 状态的事务，如果 binlog 里有完整记录，就提交；没有，就回滚。',{s:'s5',q:'崩溃恢复：binlog 完整则提交，否则回滚'}]]],
   ['ans30','redo 是 InnoDB 的物理日志，保证崩溃后已提交的数据不丢；binlog 是 Server 层的逻辑日志，用于复制和恢复。两者用两阶段提交保持一致：先写 redo 并标 prepare，再写 binlog，最后标 commit。崩溃恢复时，prepare 的事务看 binlog 是否完整，完整就提交，否则回滚。刷盘上常用双 1 配置。']]}],
 [{h:'什么是幻读',by:['ds','codex','checker'],b:[['fig','ph-d','范围里多出一行'],['p',[['同一个事务里两次按范围读，第二次多出了别的事务新插入的行，就是[[phantom|幻读]]。',{s:'s5',q:'幻读：范围查询前后两次结果行数不同'}],['快照读靠 MVCC 不会看到新行；问题出在加锁的当前读，比如 SELECT … FOR UPDATE 后再 UPDATE 这个范围。',{s:'s2',q:'consistent read… vs locking read'}]]],
   ['p',[['和不可重复读的区别：不可重复读是同一行的值变了，幻读是范围里多了（或少了）行。',null]]]]},
  {h:'把空隙也锁上',by:['ds','checker'],b:[['p',[['[[gap|间隙锁]]锁的是两条记录之间的空隙，别的事务不能往里插。',{s:'s1',q:'A gap lock is a lock on a gap between index records'}],['记录锁加上它前面的间隙锁，合起来叫 next-key lock，是可重复读下当前读的默认加锁方式。',{s:'s1',q:'InnoDB uses next-key locks for searches and index scans, which prevents phantom rows'}]]],
   ['p',[['举个例子：id 有 10、20、30 三行，在可重复读下执行 SELECT * FROM t WHERE id BETWEEN 15 AND 25 FOR UPDATE。',null],['InnoDB 会锁住扫描到的记录和它们之间的间隙，大致是 (10, 20] 和 (20, 30]。',{s:'s1',q:'next-key lock… a record lock on the index record and a gap lock on the gap before the index record'}],['这时另一个事务 INSERT id = 25 会被阻塞，直到第一个事务提交。',null]]],
   ['note','易错：间隙锁之间不冲突，两个事务可以同时锁同一个间隙，挡的只是插入。']]},
  {h:'什么时候不加间隙锁',by:['ds','checker'],b:[['p',[['按唯一索引等值查询、而且这一行存在时，只需要锁这一行，next-key lock 退化成记录锁。',{s:'s1',q:'Gap locking is not needed for statements that lock rows using a unique index to search for a unique row.'}],['读已提交隔离级别下，普通的查询和索引扫描不加间隙锁，所以当前读会出现幻读。',{s:'s1',q:'Gap locking can be disabled explicitly… if you change the transaction isolation level to READ COMMITTED'}]]],
   ['ans30','幻读是同一事务里两次范围读，第二次多出了新插入的行。快照读靠 MVCC 不会看到；当前读在可重复读下靠 next-key lock，也就是记录锁加前面的间隙锁，把范围里的空隙也锁上，别的事务插不进来。间隙锁之间不冲突，只挡插入；唯一索引等值命中时退化成记录锁；读已提交下不加间隙锁。']]}]];
CONTENT.mysql.forEach((c,i)=>{c.secs=MY[i]});
CONTENT.sg[0].secs[0].b.push(['p',[['和 2D 场景图相比，3D 输入没有遮挡和视角问题，但点云稀疏、物体边界不清，关系更依赖几何位置。',{s:'d1',q:'3D 场景图：点云稀疏、几何关系为主'}],['所以多数方法先用 PointNet 一类的网络分别编码物体和物体对，再在图上传递信息。',{s:'d3',q:'物体与边分开编码，图上消息传递'}]]]);
CONTENT.sg[1].secs[0].b.push(['p',[['具体做法：门控 g = sigmoid(W·e)，e 是这条边的特征，g 和消息 m 同维；聚合时用 g ⊙ m 代替 m，再加一条残差通路保证高频关系不掉点。',{s:'pp',q:'an edge-aware gate that scales every message… with a residual path'}],['我们的 edge-pool-v2 实验里，这个改动让尾部 mR@50 提升了 4.43，常见谓词 R@50 基本不变。',{k:'research',key:'var:edge-pool/v2',q:'edge-pool-v2 第 34 轮：尾部 mR@50 14.14（基线 B-02 +4.43）'}]]]);
CONTENT.sg[2].secs[0].b.push(['p',[['举个例子：如果「在…上面」占了一半样本、召回 90%，「挂在」只占 1%、召回 10%，R@K 会接近 90%，而 mR@K 会把两者平均，暴露尾部的问题。',{k:'calc',q:'示意数值'}]]],['ans30','R@K 按样本平均，高频谓词占大头，会掩盖尾部谓词召回很低的问题；mR@K 先对每个谓词算召回再平均，每类权重一样，所以长尾方法必须报 mR@K。']);
CONTENT.tf[0].secs[0].b.splice(1,0,['p',[['对句子里的每个词，先用三个矩阵分别算出 Q（我在找什么）、K（我能提供什么）、V（我的内容）。',{s:'t2',q:'we create a Query vector, a Key vector, and a Value vector'}],['某个词的 Q 和所有词的 K 做点积，得到它对每个词的相关度分数。',{s:'t1',q:'compute the dot products of the query with all keys'}],['这样每个词的新表示都是整句的加权平均，权重是它自己算出来的，所以叫自注意力。',null]]]);
CONTENT.async[0].secs[0].b.push(['p',[['await 后面只能跟可等待对象：协程、Task 或 Future；调用 async 函数本身只会得到一个协程对象，不会执行。',{s:'y1',q:'Simply calling a coroutine will not schedule it to be executed'}],['要并发跑多个协程，用 asyncio.gather 或 TaskGroup 把它们变成 Task。',{s:'y1',q:'asyncio.gather / TaskGroup'}]]]);

/* 2. SVG 动图：探针沿路径移动、路径流动、新元素描线/淡入、可见时自动循环 */
const _figSvg=figSvg;
figSvg=function(id,step){let s=_figSvg(id,step);
  const segs=[...s.matchAll(/<line x1="([\d.]+)" y1="([\d.]+)" x2="([\d.]+)" y2="([\d.]+)" class="pathl"/g)].map(m=>m.slice(1,5).map(Number));
  if(segs.length){const d='M'+segs.map(g=>`${g[0]} ${g[1]} L${g[2]} ${g[3]}`).join(' L');s=s.replace(/<\/svg>\s*$/,`<circle r="6" class="probe"><animateMotion dur="${(0.7*segs.length+0.5).toFixed(1)}s" repeatCount="indefinite" path="${d}"/></circle></svg>`)}
  s=s.replace(new RegExp(`<(line|path)(\\s)class-step="${step}" style="opacity:1"`,'g'),`<$1$2class-step="${step}" pathLength="1" style="opacity:1;stroke-dasharray:1;stroke-dashoffset:1;animation:sdraw .9s ease forwards"`);
  s=s.replace(new RegExp(`<(rect|text|circle)(\\s)class-step="${step}" style="opacity:1"`,'g'),`<$1$2class-step="${step}" style="opacity:1;animation:senter .6s ease both,spulse 1.8s ease-in-out .8s infinite;transform-box:fill-box;transform-origin:center"`);
  return s};
setInterval(()=>{if(matchMedia('(prefers-reduced-motion: reduce)').matches||S.bk.autoFig===false||S.bk.tour)return;
  document.querySelectorAll('.bfig[data-fk]').forEach(el=>{const r=el.getBoundingClientRect();if(r.bottom<60||r.top>innerHeight-60||!el.offsetParent)return;const fk=el.dataset.fk;if(A.mode[fk]||el.matches(':hover'))return;
    const id=el.dataset.id,ex=EXPL[id];if(!ex)return;const st=S.bk.fig[fk]||(S.bk.fig[fk]={step:0});st.step=(st.step+1)%ex.steps.length;figPaint(el,id,st.step)})},3200);
function figPaint(el,id,step){const ex=EXPL[id];el.querySelector('.fgsv').innerHTML=figSvg(id,step);el.querySelector('.bfcap').innerHTML=`<b>${step+1}/${ex.steps.length}</b> ${ex.steps[step]}`;el.querySelectorAll('.sdots button').forEach((d,i)=>d.classList.toggle('on',i===step))}

/* 3. 勾画、批注、询问、修改、补充 */
const A=S.bkAnn={hl:[{id:'h1',sk:'mysql:0:2:2:1',q:'16KB ÷ 14 字节 ≈ 1170',c:'y'},{id:'h2',sk:'mysql:0:3:0:1',q:'顺着链表往右读，不用回到根',c:'g'}],
  cm:[{id:'b1',sk:'mysql:0:1:0:1',q:'比在内存里比较一次键慢几个数量级',text:'面试时可以顺带说数量级：内存约 100ns，随机读磁盘约 10ms，差 10 万倍。',who:'你',time:'昨天 21:40',replies:[{who:'学习教练',text:'可以。SSD 随机读约 0.1ms，也比内存慢 1000 倍，结论不变。',time:'昨天 21:41'}]},
      {id:'b2',sk:'mysql:0:2:0',pos:{x:50,y:13},q:'根节点',text:'根节点常驻缓冲池，这一页其实不用读磁盘。',who:'你',time:'今天 08:12',replies:[]}],
  ed:{},add:{},ink:{},mode:{},editing:null,adding:null,diff:{},cmEdit:null,cmReply:null};
function plainOf(raw){return raw.replace(/\[\[\w+\|([^\]]+)\]\]/g,'$1')}
function rawRange(raw,q){const pos=[];let plain='';for(let j=0;j<raw.length;){if(raw.startsWith('[[',j)){const p=raw.indexOf('|',j);if(p>0){j=p+1;continue}}if(raw.startsWith(']]',j)){j+=2;continue}pos.push(j);plain+=raw[j];j++}
  const i=plain.indexOf(q);if(i<0||!q)return null;return [pos[i],pos[i+q.length-1]+1]}
function annRaw(raw,sk){const ins=[];
  A.hl.filter(h=>h.sk===sk).forEach(h=>{const r=rawRange(raw,h.q)||[0,raw.length];ins.push([r[1],0,'⟦/h⟧'],[r[0],1,`⟦h${h.c}⟧`])});
  A.cm.filter(c=>c.sk===sk&&!c.pos).forEach(c=>{const r=rawRange(raw,c.q)||[0,raw.length];ins.push([r[1],0,`⟦/c${c.id}⟧`],[r[0],1,`⟦c${c.id}⟧`])});
  ins.sort((a,b)=>b[0]-a[0]||a[1]-b[1]);ins.forEach(([i,,t])=>raw=raw.slice(0,i)+t+raw.slice(i));return raw}
function annHtml(h){return h.replace(/⟦h(\w)⟧/g,'<mark class="hl hl-$1">').replace(/⟦\/h⟧/g,'</mark>').replace(/⟦c(\w+)⟧/g,'<mark class="cmk" data-cm="$1">').replace(/⟦\/c(\w+)⟧/g,(m,id)=>`</mark><sup class="cmn" data-cm="${id}" data-act="bcmFocus" data-id="${id}" title="批注 ${bcmNum(id)}">${bcmNum(id)}</sup>`)}
const skArr=sk=>sk.split(':').slice(1).map(Number);
function bcmList(){const p=S.bk.id+':'+S.bk.ch+':';return A.cm.filter(c=>c.sk.startsWith(p)).sort((a,b)=>{const x=skArr(a.sk),y=skArr(b.sk);for(let i=0;i<5;i++){const d=(x[i]??-1)-(y[i]??-1);if(d)return d}return 0})}
const bcmNum=id=>bcmList().findIndex(c=>c.id===id)+1;
function bcmCard(c){const n=bcmNum(c.id),ed=A.cmEdit===c.id;
  return `<div class="cmc" id="bcm-${c.id}" data-cm="${c.id}"><div class="cmh"><span class="cmb">${n}</span><b>${esc(c.who)}</b><span class="small muted">${c.time}</span><span class="cmtools"><button class="iconbtn sm" data-act="bcmEdit" data-id="${c.id}" aria-label="编辑批注 ${n}">${ic('pen',13)}</button><button class="iconbtn sm" data-act="bcmDel" data-id="${c.id}" aria-label="删除批注 ${n}">${ic('x',13)}</button></span></div>
   <span class="small muted cmq">「${esc(c.q.slice(0,30))}${c.q.length>30?'…':''}」</span>
   ${ed?`<label class="sr-only" for="bcmTa-${c.id}">批注 ${n}</label><textarea id="bcmTa-${c.id}" class="cmta" rows="3" placeholder="写批注…">${esc(c.text)}</textarea><div class="cmbtn"><button class="btn sm2" data-act="bcmCancel" data-id="${c.id}">取消</button><button class="btn primary sm2" data-act="bcmSave" data-id="${c.id}">保存</button></div>`:`<p class="cmt">${esc(c.text)}</p>`}
   ${c.replies.map(r=>`<div class="cmr"><b>${esc(r.who)}</b> <span class="small muted">${r.time}</span><p>${esc(r.text)}</p></div>`).join('')}
   ${A.cmReply===c.id?`<form class="cmrf" data-bcmreply="${c.id}"><label class="sr-only" for="bcmRp-${c.id}">回复</label><input id="bcmRp-${c.id}" class="field" placeholder="回复，或 @学习教练 请它回答"><button class="btn sm2" type="submit">回复</button></form>`:ed?'':`<button class="link cmrb" data-act="bcmReplyOpen" data-id="${c.id}">回复</button>`}</div>`}
function bcmSide(pk,fig){const cs=bcmList().filter(c=>fig?c.sk===pk:c.sk.startsWith(pk+':'));return cs.length?`<aside class="cmside" aria-label="批注">${cs.map(bcmCard).join('')}</aside>`:''}
function lcsDiff(a,b){const n=a.length,m=b.length;if(n*m>200000)return [['-',a],['+',b]];const dp=Array.from({length:n+1},()=>new Uint16Array(m+1));for(let i=n-1;i>=0;i--)for(let j=m-1;j>=0;j--)dp[i][j]=a[i]===b[j]?dp[i+1][j+1]+1:Math.max(dp[i+1][j],dp[i][j+1]);
  const out=[];const push=(t,ch)=>{if(out.length&&out[out.length-1][0]===t)out[out.length-1][1]+=ch;else out.push([t,ch])};let i=0,j=0;while(i<n&&j<m){if(a[i]===b[j]){push('=',a[i]);i++;j++}else if(dp[i+1][j]>=dp[i][j+1]){push('-',a[i]);i++}else{push('+',b[j]);j++}}while(i<n)push('-',a[i++]);while(j<m)push('+',b[j++]);return out}
const diffHtml=(a,b)=>{const d=lcsDiff(a,b);const same=d.filter(x=>x[0]==='=').reduce((n,x)=>n+x[1].length,0);if(same/Math.max(a.length,b.length,1)<.55)return `<span class="rw"><span class="small muted">整段改写</span><del class="blk">${esc(a)}</del><ins class="blk">${esc(b)}</ins></span>`;return d.map(([t,s])=>t==='='?esc(s):t==='-'?`<del>${esc(s)}</del>`:`<ins>${esc(s)}</ins>`).join('')};
const ptools=(pk,fig)=>`<span class="ptools" role="toolbar" aria-label="这一段的操作">${fig?'':`<button data-act="bpEdit" data-pk="${pk}" title="直接修改这一段">${ic('pen',13)}修改</button><button data-act="bpAdd" data-pk="${pk}" title="在后面补充一段">${ic('plus',13)}补充</button>`}<button data-act="bpCm" data-pk="${pk}">${ic('comment',13)}批注</button><button data-act="bpAsk" data-pk="${pk}">${ic('ask',13)}问</button></span>`;
function addsHtml(pk){return (A.add[pk]||[]).map(a=>`<div class="myadd ${a.state}"><span class="small"><b>你的补充</b>${a.state==='body'?' · 已放进正文，标为无出处':a.state==='note'?' · 只作笔记':''}</span>${A.adding===a.id?`<textarea class="kta" id="addTa-${a.id}" rows="3">${esc(a.text)}</textarea><div class="fgact"><button class="btn primary sm2" data-act="addSave" data-id="${a.id}" data-v="body">加进正文</button><button class="btn sm2" data-act="addSave" data-id="${a.id}" data-v="note">只作笔记</button><button class="btn sm2" data-act="addPolish" data-id="${a.id}">${ic('wand',13)}让学习教练润色</button><button class="btn sm2" data-act="addDel" data-id="${a.id}">删除</button></div>`
  :`<p>${esc(a.text)}</p><span class="fgact"><button class="link small" data-act="addEdit" data-id="${a.id}">编辑</button><button class="link small" data-act="addDel" data-id="${a.id}">删除</button></span>`}</div>`).join('')}
const _block=blockHtml;
blockHtml=function(blk,bid,ci,si,bi){const [t,v,cap]=blk;const pk=`${bid}:${ci}:${si}:${bi}`;
  if(t==='p'){const orig=v.map(s=>plainOf(s[0])).join('');const ed=A.ed[pk];let inner,bar='';
    if(A.editing===pk)return `<div class="bpara editing" data-pk="${pk}"><label class="small muted" for="edTa">直接修改这一段（出处会保留为参考，改完再决定是否保留）</label><textarea id="edTa" class="kta edta" rows="5">${esc(ed?ed.text:orig)}</textarea><div class="fgact"><button class="btn primary sm2" data-act="edSave" data-pk="${pk}">完成修改</button><button class="btn sm2" data-act="edCancel" data-pk="${pk}">取消</button></div></div>`;
    if(ed&&(ed.state==='pending'||A.diff[pk])){inner=diffHtml(ed.orig,ed.text);const st=lcsDiff(ed.orig,ed.text);const del=st.filter(x=>x[0]==='-').reduce((n,x)=>n+x[1].length,0),add=st.filter(x=>x[0]==='+').reduce((n,x)=>n+x[1].length,0);
      bar=`<div class="edbar"><span class="small"><b>${ed.state==='pending'?'你修改了这一段':'你的修改'}</b> · 删 ${del} 字，增 ${add} 字</span>${ed.chk?`<span class="small ${ed.chk.ok?'okc':'badc'}">${agentChip('checker',1)} ${ed.chk.t}</span>`:`<span class="small muted"><span class="dotpulse"></span> 审校 Bot 正在对照资料核对…</span>`}
        <span class="fgact">${ed.state==='pending'?`<button class="btn primary sm2" data-act="edKeep" data-pk="${pk}">保留修改</button><button class="btn sm2" data-act="edUndo" data-pk="${pk}">撤销，恢复原文</button><button class="btn sm2" data-act="bpEdit" data-pk="${pk}">继续改</button>`:`<button class="btn sm2" data-act="edDiff" data-pk="${pk}">收起对比</button><button class="btn sm2" data-act="edUndo" data-pk="${pk}">恢复原文</button>`}</span></div>`}
    else if(ed&&ed.state==='kept')inner=`<span class="snt edited" data-sk="${pk}:e">${annHtml(sent(annRaw(ed.text,pk+':e')))}</span><button class="editmark" data-act="edDiff" data-pk="${pk}" title="查看你的修改">已改</button>`;
    else inner=v.map((s,k)=>{const sk=pk+':'+k;return annHtml(sentHtml([annRaw(s[0],sk),s[1]])).replace('<span class="snt','<span data-sk="'+sk+'" class="snt')}).join('');
    return `<div class="bpara" data-pk="${pk}">${ptools(pk)}<p class="${ed&&ed.state==='pending'?'pending':''}">${inner}</p>${bar}${addsHtml(pk)}${bcmSide(pk)}</div>`}
  if(t==='fig'){const fk=pk,st=S.bk.fig[fk]||{step:0};const ex=EXPL[v];const playing=S.bk.tour&&S.bk.tour.fig===fk;const mode=A.mode[fk];const pins=bcmList().filter(c=>c.sk===fk&&c.pos);const ink=A.ink[fk]||[];
    return `<div class="bpara bfigw" data-pk="${fk}"><figure class="bfig" data-fk="${fk}" data-id="${v}"><figcaption><span class="bdot"></span>${cap}<span class="figtools"><button class="tool" data-act="bfAsk" data-fk="${fk}" data-id="${v}">${ic('ask',13)}问这张图</button><button class="tool" data-act="bfMode" data-m="pin" data-fk="${fk}" aria-pressed="${mode==='pin'}">${ic('comment',13)}批注</button><button class="tool" data-act="bfMode" data-m="ink" data-fk="${fk}" aria-pressed="${mode==='ink'}">${ic('pen',13)}勾画</button>${ink.length?`<button class="tool" data-act="bfClr" data-fk="${fk}">清除勾画</button>`:''}</span></figcaption>
     ${mode?`<p class="small modehint">${mode==='pin'?'在图上点一下，放一个批注':'按住拖动，在图上勾画；再点一次「勾画」结束'}</p>`:''}
     <div class="bfsvg"><div class="bfstage${mode?' m-'+mode:''}" data-fk="${fk}"><div class="fgsv">${figSvg(v,st.step)}</div><svg class="inkl" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">${ink.map(pts=>`<polyline points="${pts.map(p=>p.join(',')).join(' ')}"/>`).join('')}</svg>${pins.map(c=>`<button class="pin" style="left:${c.pos.x}%;top:${c.pos.y}%" data-act="bcmFocus" data-id="${c.id}" data-cm="${c.id}" aria-label="批注 ${bcmNum(c.id)}">${bcmNum(c.id)}</button>`).join('')}</div></div>
     <div class="bfcap" aria-live="polite"><b>${st.step+1}/${ex.steps.length}</b> ${ex.steps[st.step]}</div>
     <div class="bfctl"><button class="btn primary sm2" data-act="figPlay" data-fk="${fk}" data-id="${v}">${ic(playing?'pause2':'play',13)}${playing?'暂停':'播放讲解（配音）'}</button><span class="sdots">${ex.steps.map((_,i)=>`<button class="${i===st.step?'on':''}" data-act="figGo" data-fk="${fk}" data-i="${i}" aria-label="第 ${i+1} 步"></button>`).join('')}</span><label class="chk small"><input type="checkbox" data-act="figAuto" ${S.bk.autoFig!==false?'checked':''}> 自动循环</label>${DIAG.some(d=>d.id===v)?`<button class="btn sm2" data-act="lPlay" data-id="${v}" style="margin-left:auto">${ic('sliders',13)}动手试试</button>`:''}</div></figure>${bcmSide(fk,true)}</div>`}
  if(t==='list')return `<div class="bpara" data-pk="${pk}">${ptools(pk,true)}<ol class="blist">${v.map((x,k)=>`<li><span class="snt" data-sk="${pk}:${k}">${annHtml(sent(annRaw(x,pk+':'+k)))}</span></li>`).join('')}</ol>${bcmSide(pk)}</div>`;
  if(t==='ans30')return `<div class="bans"><div class="row"><b>${ic('mic',15)} 面试怎么答（30 秒）</b><span style="display:flex;gap:6px"><button class="btn sm2" data-act="ansSay" data-pk="${pk}">${ic('speaker',13)}听一遍</button><button class="btn sm2" data-act="toast" data-msg="已存为面试卡片，复习时会让你先说再对照">存为面试卡片</button><button class="btn sm2" data-act="kmMode" data-m="interview">去练</button></span></div><p>${sent(v)}</p></div>`;
  return _block(blk,bid,ci,si,bi)};
/* 阅读器上的「批注与修改」汇总、宽屏时批注放进右侧页边 */
const _book=PANEL_EXTRA.book;
PANEL_EXTRA.book=()=>{let h=_book();const cs=bcmList();const p=S.bk.id+':'+S.bk.ch+':';const hl=A.hl.filter(x=>x.sk.startsWith(p)),eds=Object.entries(A.ed).filter(([k])=>k.startsWith(p)),ads=Object.entries(A.add).filter(([k])=>k.startsWith(p)).flatMap(([k,v])=>v.map(a=>[k,a]));
  const card=`<div class="rcard"><div class="row"><b>${ic('comment',14)} 批注与修改</b><span class="small muted">${cs.length+hl.length+eds.length+ads.length}</span></div>
   ${cs.length+hl.length+eds.length+ads.length?`<ul class="rann">${cs.map(c=>`<li><button data-act="bcmFocus" data-id="${c.id}"><span class="cmb">${bcmNum(c.id)}</span><span>${esc(c.text||'（空批注）')}</span></button></li>`).join('')}${hl.map(x=>`<li><button data-act="annGo" data-pk="${x.sk.split(':').slice(0,4).join(':')}"><mark class="hl hl-${x.c}">${esc(x.q.slice(0,18))}</mark><span class="small muted">${{y:'勾画',g:'勾画',u:'划线'}[x.c]}</span></button></li>`).join('')}${eds.map(([k,e])=>`<li><button data-act="annGo" data-pk="${k}"><span class="pill2 ${e.state==='kept'?'run':'f-open'}">${e.state==='kept'?'已改':'待确认'}</span><span class="small">修改：${esc(e.text.slice(0,16))}…</span></button></li>`).join('')}${ads.map(([k,a])=>`<li><button data-act="annGo" data-pk="${k}"><span class="pill2">补充</span><span class="small">${esc(a.text.slice(0,18))}</span></button></li>`).join('')}</ul>`:'<p class="small muted" style="margin:6px 0 0">选中文字可以问、批注、勾画；段落右上角可以直接修改或补充；动图上可以批注和勾画。</p>'}
   <p class="small muted" style="margin:6px 0 0">你的勾画、批注和补充只自己可见；修改「保留」后会进正文，审校 Bot 核对过的标「经你修改」。</p></div>`;
  h=h.replace('<aside class="bkrail">','<aside class="bkrail">'+card);if(cs.length)h=h.replace('<article class="bkcard','<article class="hascm bkcard');return h};

/* 询问：复用就地问答弹窗，回答者换成学习空间的 Bot */
const BOTN_PAPER={...BOTN},BOTN_BOOK={co:'学习教练',rp:'研究伙伴',ck:'审校 Bot'};
function setBots(b){Object.keys(BOTN).forEach(k=>delete BOTN[k]);Object.assign(BOTN,b==='book'?BOTN_BOOK:BOTN_PAPER)}
const _openAnswer=openAnswer;openAnswer=function(...a){setBots('paper');return _openAnswer(...a)};
function sentOf(sk){const [bid,ci,si,bi,k]=sk.split(':');const blk=CONTENT[bid]?.[+ci]?.secs[+si]?.b[+bi];return blk&&blk[0]==='p'?blk[1][+k]:null}
const KA=[[/16KB|1170|2190|两千万|14 字节/,'这是在估算一页能放多少个键：非叶子节点每个键加指针约 14 字节，16KB 能放约 1170 个；两层非叶子各分 1170 叉，叶子每页 16 行，乘起来约 2190 万行。所以三层就够了。'],
  [/回表|主键值/,'回表就是「拿着主键再查一次」：二级索引的叶子只有索引列和主键，要整行就得回聚簇索引。你可以把它想成先查目录拿到页码，再翻到那一页。'],
  [/ReadView|m_ids|min_trx_id|max_trx_id/,'ReadView 像一张「拍照时谁还没提交」的名单。拿版本的事务号去对名单：拍照前就提交的能看，拍照后开始的、或拍照时还在跑的都不能看，就顺着版本链往前找。'],
  [/prepare|两阶段|binlog/,'两阶段提交是为了让 redo 和 binlog 要么都有、要么都没有。中间崩溃时，以 binlog 为准：binlog 写完了就提交，没写完就回滚，这样主库和从库一致。'],
  [/间隙|next-key|幻读/,'间隙锁锁的是「两行之间的空位」，不是行本身。锁住空位，别人就插不进新行，范围查询前后就不会多出一行。'],
  [/IO|磁盘|页/,'关键是「读一页 = 一次磁盘 IO」，而磁盘比内存慢几个数量级。所以索引设计的目标是少读页，而不是少比较。这正接上你已经懂的「磁盘 IO 与页」。']];
function bookAnswer(q,bot){const sk=ans&&ans.pid;const s=sk&&sentOf(sk);const cite=s&&s[1];
  if(bot==='ck')return [cite?`审校 Bot：这句的出处是${cite.s?'资料「'+((SRCS[S.bk.id]||[]).find(x=>x.id===cite.s)||{n:cite.s}).n+'」':'「'+(CK[cite.k]||'出处')+'」'}，原文是「${cite.q}」。和正文意思一致 ✓${cite.k==='calc'?'；这是估算，数值为示意。':''}`:'审校 Bot：这一句没有出处。公开时会被去掉；建议补一个出处，或改成「经验上」这类不下定论的说法。',[]];
  if(bot==='rp')return ['研究伙伴：从工程角度补充一下——线上排查时可以用 EXPLAIN 和 performance_schema 验证这里说的行为，比如看 rows、Extra 列和读的页数。需要的话我把相关命令整理成一张卡片。',[]];
  const hit=KA.find(([re])=>re.test(q));const c=COURSES[S.lc];const nodes=[...c.trunk,...c.more,...c.known].filter(n=>q.includes(n[1])).slice(0,2);
  let a=hit?hit[1]:nodes.length?nodes.map(n=>`「${n[1]}」：${n[2]||'这一章的知识点'}。`).join(''):'这句话的意思是：'+q.slice(0,40)+(q.length>40?'…':'')+'。它依赖前面讲过的「磁盘按页读」这个前提。';
  const ls=nodes.length?km().links.filter(l=>l.a===nodes[0][0]||l.b===nodes[0][0]).slice(0,2):[];if(ls.length)a+=ls.map(l=>`它和「${nodeName(l.a===nodes[0][0]?l.b:l.a)}」是${l.t}关系：${l.x}。`).join('');
  return [a+' 要不要我出一道题确认你懂了？',[]]}
const _answerFor=answerFor;answerFor=function(q,bot){return ans&&ans.book?bookAnswer(q,bot):_answerFor(q,bot)};
function openBookAsk(rect,q,sk){setBots('book');ans={rect,quote:q,pid:sk,bot:'co',book:true,qa:[{q:'这里是什么意思？',a:null,src:[]}]};renderAns();setTimeout(fillAns,450)}
document.addEventListener('click',e=>{const b=e.target.closest('[data-act="ansToCm"]');if(!b||!ans||!ans.book)return;e.stopImmediatePropagation();
  const last=[...ans.qa].reverse().find(x=>x.a);const fig=ans.pid.split(':').length===4;const id=uid();A.cm.push({id,sk:ans.pid,pos:fig?{x:6,y:8}:undefined,q:ans.quote.slice(0,40),text:last?BOTN[ans.bot]+'：'+last.a:'',who:'你',time:'刚刚',replies:[]});ans=null;renderAns();renderMain();toast('已存为批注 '+bcmNum(id))},true);

/* 选区工具条 */
let bsel=null;
document.addEventListener('mouseup',e=>{if(!e.target.closest('.bkbody')||e.target.closest('.ptools,.bfstage,textarea,button'))return;setTimeout(()=>{document.getElementById('bksel')?.remove();const sel=getSelection();const t=String(sel).replace(/无出处|\s+/g,' ').trim();if(!sel.rangeCount||t.length<2)return;
  const node=sel.anchorNode&&(sel.anchorNode.nodeType===1?sel.anchorNode:sel.anchorNode.parentElement);const sn=node&&node.closest('[data-sk]');const para=node&&node.closest('.bpara');if(!para)return;
  let q=t.replace(/\d+$/,'').trim();if(sn){const st=plainOf((sentOf(sn.dataset.sk)||[sn.innerText])[0]);if(!st.includes(q)){let k=q.length;while(k>1&&!st.includes(q.slice(0,k)))k--;q=q.slice(0,k)}}
  const r=sel.getRangeAt(0).getBoundingClientRect();bsel={sk:sn?sn.dataset.sk:para.dataset.pk+':0',pk:para.dataset.pk,q,rect:r};
  const d=document.createElement('div');d.id='bksel';d.className='bksel';d.setAttribute('role','toolbar');d.setAttribute('aria-label','选中文字的操作');
  d.innerHTML=`<button class="primary" data-act="bsAsk">${ic('ask',14)}问</button><button data-act="bsCm">${ic('comment',14)}批注</button><span class="bsep"></span><button data-act="bsHl" data-c="y" aria-label="黄色勾画"><i class="sw y"></i></button><button data-act="bsHl" data-c="g" aria-label="绿色勾画"><i class="sw g"></i></button><button data-act="bsHl" data-c="u" aria-label="划线"><u>划线</u></button><span class="bsep"></span><button data-act="bsEdit">${ic('pen',14)}修改</button><button data-act="bsAdd">${ic('plus',14)}补充</button>`;
  document.body.appendChild(d);const w=d.offsetWidth;d.style.left=Math.max(8,Math.min(innerWidth-w-8,r.left+r.width/2-w/2))+'px';d.style.top=(r.top>60?r.top-d.offsetHeight-8:r.bottom+8)+'px'},0)});
document.addEventListener('mousedown',e=>{if(!e.target.closest('#bksel'))document.getElementById('bksel')?.remove()});
function focusCm(id){setTimeout(()=>{const el=document.getElementById('bcm-'+id);if(el){el.scrollIntoView({block:'center',behavior:'smooth'});el.classList.add('on');setTimeout(()=>el.classList.remove('on'),1400);el.querySelector('textarea')?.focus()}},40)}
function newCm(sk,q,pos){const id=uid();A.cm.push({id,sk,q:q||'',pos,text:'',who:'你',time:'刚刚',replies:[]});A.cmEdit=id;renderMain();focusCm(id);return id}
function firstSk(pk){return pk+':0'}
function paraText(pk){const [bid,ci,si,bi]=pk.split(':');const blk=CONTENT[bid][+ci].secs[+si].b[+bi];return blk[0]==='p'?(A.ed[pk]&&A.ed[pk].state==='kept'?A.ed[pk].text:blk[1].map(s=>plainOf(s[0])).join('')):blk[0]==='list'?blk[1].map(plainOf).join(' '):''}
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const a=b.dataset.act;
  switch(a){
   case 'bsAsk':document.getElementById('bksel')?.remove();openBookAsk(bsel.rect,bsel.q,bsel.sk);break;
   case 'bsCm':document.getElementById('bksel')?.remove();newCm(bsel.sk,bsel.q);break;
   case 'bsHl':document.getElementById('bksel')?.remove();A.hl.push({id:uid(),sk:bsel.sk,q:bsel.q,c:b.dataset.c});getSelection().removeAllRanges();renderMain();toast('已勾画，可在右侧「批注与修改」里找到');break;
   case 'bsEdit':document.getElementById('bksel')?.remove();A.editing=bsel.pk;renderMain();setTimeout(()=>{const ta=document.getElementById('edTa');if(ta){ta.focus();const i=ta.value.indexOf(bsel.q);if(i>=0)ta.setSelectionRange(i,i+bsel.q.length)}},30);break;
   case 'bsAdd':document.getElementById('bksel')?.remove();addAfter(bsel.pk,'');break;
   case 'bpEdit':A.editing=b.dataset.pk;renderMain();setTimeout(()=>document.getElementById('edTa')?.focus(),30);break;
   case 'bpAdd':addAfter(b.dataset.pk,'');break;
   case 'bpCm':newCm(firstSk(b.dataset.pk),paraText(b.dataset.pk).slice(0,14));break;
   case 'bpAsk':openBookAsk(b.getBoundingClientRect(),paraText(b.dataset.pk),firstSk(b.dataset.pk));break;
   case 'edCancel':A.editing=null;renderMain();break;
   case 'edSave':{const pk=b.dataset.pk;const v=document.getElementById('edTa').value.trim();const orig=paraText(pk.split(':').length?pk:pk);const base=A.ed[pk]?A.ed[pk].orig:orig;A.editing=null;
     if(!v||v===base){delete A.ed[pk];renderMain();toast('没有改动');break}
     A.ed[pk]={orig:base,text:v,state:'pending',chk:null};renderMain();
     setTimeout(()=>{const ed=A.ed[pk];if(!ed)return;const nb=s=>(s.match(/\d[\d.,]*/g)||[]).join('|');ed.chk=nb(ed.orig)!==nb(ed.text)?{ok:false,t:'改动里的数字和出处不一致，请再确认'}:{ok:true,t:'和资料不冲突；出处保留，标「经你修改」'};renderMain()},900);break}
   case 'edKeep':{const ed=A.ed[b.dataset.pk];ed.state='kept';delete A.diff[b.dataset.pk];renderMain();toast('已保留修改：正文换成你的版本，原文可随时恢复');break}
   case 'edUndo':delete A.ed[b.dataset.pk];delete A.diff[b.dataset.pk];renderMain();toast('已恢复原文');break;
   case 'edDiff':A.diff[b.dataset.pk]=!A.diff[b.dataset.pk];renderMain();break;
   case 'addSave':{const it=findAdd(b.dataset.id);it.text=document.getElementById('addTa-'+it.id).value.trim();if(!it.text){toast('先写点内容');break}it.state=b.dataset.v;A.adding=null;renderMain();toast(it.state==='body'?'已加进正文（标为你的补充）':'已存为笔记');break}
   case 'addPolish':{const ta=document.getElementById('addTa-'+b.dataset.id);if(ta&&ta.value.trim()){ta.value=ta.value.trim().replace(/[。.]?$/,'。')+'（学习教练润色：补了主语，拆成短句，未引入新事实）';toast('已润色，你可以再改')}else toast('先写点内容');break}
   case 'addEdit':A.adding=b.dataset.id;renderMain();break;
   case 'addDel':{Object.values(A.add).forEach(arr=>{const i=arr.findIndex(x=>x.id===b.dataset.id);if(i>=0)arr.splice(i,1)});A.adding=null;renderMain();break}
   case 'bcmFocus':focusCm(b.dataset.id);break;
   case 'bcmEdit':A.cmEdit=b.dataset.id;renderMain();focusCm(b.dataset.id);break;
   case 'bcmCancel':{const c=A.cm.find(x=>x.id===b.dataset.id);A.cmEdit=null;if(c&&!c.text)A.cm=S.bkAnn.cm=A.cm.filter(x=>x!==c);renderMain();break}
   case 'bcmSave':{const c=A.cm.find(x=>x.id===b.dataset.id);c.text=document.getElementById('bcmTa-'+c.id).value.trim()||'（空批注）';A.cmEdit=null;renderMain();toast('批注 '+bcmNum(c.id)+' 已保存');break}
   case 'bcmDel':{const i=A.cm.findIndex(x=>x.id===b.dataset.id);if(i>=0)A.cm.splice(i,1);renderMain();toast('已删除，其余批注已重新编号');break}
   case 'bcmReplyOpen':A.cmReply=b.dataset.id;renderMain();setTimeout(()=>document.getElementById('bcmRp-'+b.dataset.id)?.focus(),20);break;
   case 'annGo':{const el=document.querySelector(`.bpara[data-pk="${b.dataset.pk}"]`);if(el){el.scrollIntoView({block:'center',behavior:'smooth'});el.classList.add('flash');setTimeout(()=>el.classList.remove('flash'),1400)}break}
   case 'bfAsk':{const ex=EXPL[b.dataset.id],st=S.bk.fig[b.dataset.fk]||{step:0};openBookAsk(b.getBoundingClientRect(),'图：'+b.closest('figure').querySelector('figcaption').firstChild.nextSibling.textContent+' · 第 '+(st.step+1)+' 步：'+ex.steps[st.step],b.dataset.fk);break}
   case 'bfMode':{const fk=b.dataset.fk;A.mode[fk]=A.mode[fk]===b.dataset.m?null:b.dataset.m;stopTour();renderMain();break}
   case 'bfClr':A.ink[b.dataset.fk]=[];renderMain();break;
   case 'ansSay':{const p=b.closest('.bans').querySelector('p').innerText;stopTour();say(p,()=>{});break}
  }});
function addAfter(pk,text){const id=uid();(A.add[pk]=A.add[pk]||[]).push({id,text,state:'draft'});A.adding=id;renderMain();setTimeout(()=>document.getElementById('addTa-'+id)?.focus(),30)}
function findAdd(id){for(const arr of Object.values(A.add)){const x=arr.find(y=>y.id===id);if(x)return x}}
document.addEventListener('submit',e=>{const rid=e.target.dataset&&e.target.dataset.bcmreply;if(!rid)return;e.preventDefault();const c=A.cm.find(x=>x.id===rid);const v=document.getElementById('bcmRp-'+rid).value.trim();
  if(v){c.replies.push({who:'你',text:v,time:'刚刚'});if(/@学习教练|@审校/.test(v))setTimeout(()=>{c.replies.push({who:/@审校/.test(v)?'审校 Bot':'学习教练',text:/@审校/.test(v)?'核对了：这条批注说的和出处一致。':'好问题。'+bookAnswer(c.q,'co')[0],time:'刚刚'});renderMain()},600)}A.cmReply=null;renderMain()});
document.addEventListener('change',e=>{if(e.target.dataset&&e.target.dataset.act==='figAuto'){S.bk.autoFig=e.target.checked;renderMain()}});
/* 图上放批注、勾画 */
let inkNow=null;
document.addEventListener('pointerdown',e=>{const st=e.target.closest('.bfstage');if(!st||e.target.closest('.pin'))return;const fk=st.dataset.fk,m=A.mode[fk];if(!m)return;const r=st.getBoundingClientRect();const pt=[+((e.clientX-r.left)/r.width*100).toFixed(1),+((e.clientY-r.top)/r.height*100).toFixed(1)];
  if(m==='pin'){e.preventDefault();A.mode[fk]=null;const ex=EXPL[st.closest('figure').dataset.id],s=S.bk.fig[fk]||{step:0};newCm(fk,'第 '+(s.step+1)+' 步：'+ex.steps[s.step].slice(0,16),{x:pt[0],y:pt[1]});return}
  if(m==='ink'){e.preventDefault();st.setPointerCapture?.(e.pointerId);const pl=document.createElementNS('http://www.w3.org/2000/svg','polyline');st.querySelector('.inkl').appendChild(pl);inkNow={fk,r,pts:[pt],pl};pl.setAttribute('points',pt.join(','))}});
document.addEventListener('pointermove',e=>{if(!inkNow)return;const r=inkNow.r;inkNow.pts.push([+((e.clientX-r.left)/r.width*100).toFixed(1),+((e.clientY-r.top)/r.height*100).toFixed(1)]);inkNow.pl.setAttribute('points',inkNow.pts.map(p=>p.join(',')).join(' '))});
document.addEventListener('pointerup',()=>{if(!inkNow)return;if(inkNow.pts.length>2){(A.ink[inkNow.fk]=A.ink[inkNow.fk]||[]).push(inkNow.pts);const cl=document.querySelector(`.bfig[data-fk="${inkNow.fk}"] figcaption .figtools`);if(cl&&!cl.querySelector('[data-act="bfClr"]'))cl.insertAdjacentHTML('beforeend',`<button class="tool" data-act="bfClr" data-fk="${inkNow.fk}">清除勾画</button>`)}inkNow=null});

/* ---------- 知识网 2：力导向交互图 ---------- */
const G2S={};
function g2(){const key=(S.g2scope==='all'?'all':S.lc);if(!G2S[key])G2S[key]={pos:{},view:null,types:new Set(LT),showTodo:false,mode:null,pathA:null,path:null,hidden:new Set(),focus:null,grow:null,layout:'force',alpha:1,linkForm:null,edgeSel:null};return G2S[key]}
const BOOKC=()=>Object.fromEntries(BOOKS.map(b=>[b.course,b.color]));
function gdata(){const all=S.g2scope==='all';const cids=all?Object.keys(COURSES):[S.lc];const prev=S.lc;const N={},L=[],seen=new Set();
  cids.forEach(cid=>{S.lc=cid;const c=COURSES[cid],k=km();
    c.known.forEach(([id,n])=>{if(!N[id])N[id]={id,n,st:k.unknown.includes(id)?'unk':'old',cid:'_known',def:'你已经懂的'}});
    c.trunk.forEach(([id,n,d])=>{if(!N[id]||N[id].st==='todo')N[id]={id,n,def:d,cid,st:k.joined.includes(id)?'joined':k.trunkSet||cid!==prev?'trunk':'todo',trunk:true}});
    c.more.forEach(([id,n])=>{if(!N[id])N[id]={id,n,cid,def:'',st:k.joined.includes(id)?'joined':'todo'}});
    k.joined.forEach(id=>{if(N[id]&&N[id].st!=='old'&&N[id].st!=='unk')N[id].st='joined'});
    k.broken.forEach(id=>{if(N[id])N[id].broken=true});
    Object.values(N).forEach(n=>{if(n.cid===cid&&n.st==='joined')n.lv=mastery(n.id).lv});
    k.links.forEach((l,i)=>{const key=l.a+'|'+l.b+'|'+l.t;if(seen.has(key))return;seen.add(key);L.push({...l,cid,li:i})})});
  S.lc=prev;
  L.forEach(l=>{[l.a,l.b].forEach(id=>{if(N[id]&&N[id].st==='todo')N[id].st='joined'})});
  Object.values(N).forEach(n=>{n.deg=L.filter(l=>l.a===n.id||l.b===n.id).length;if(n.st==='joined'&&!n.deg)n.iso=true});
  return {N,L}}
function gvisible(D){const G=g2(),k=km(),x=kx();let ids=Object.keys(D.N).filter(id=>!G.hidden.has(id)&&(G.showTodo||D.N[id].st!=='todo'));
  let E=D.L.filter(l=>G.types.has(l.t)&&ids.includes(l.a)&&ids.includes(l.b));
  if(k.filter==='mine')E=E.filter(l=>l.mine||l.s==='ok');
  if(k.filter==='trunk')ids=ids.filter(id=>D.N[id].trunk||D.N[id].st==='old');
  const fc=G.focus||((k.filter==='focus'||x.local)&&k.sel);
  if(fc&&D.N[fc]){const nb=new Set([fc]);for(let h=0;h<2;h++)[...nb].forEach(id=>E.forEach(l=>{if(l.a===id)nb.add(l.b);if(l.b===id)nb.add(l.a)}));ids=ids.filter(id=>nb.has(id))}
  E=E.filter(l=>ids.includes(l.a)&&ids.includes(l.b));return {ids,E}}
const nodeR=n=>(n.st==='old'||n.st==='unk'?9:n.st==='todo'?6:11)+Math.min(n.deg,5)*2;
function hash(s){let h=0;for(const ch of s)h=(h*31+ch.charCodeAt(0))|0;return h}
function g2seed(D,ids){const G=g2();ids.forEach(id=>{if(G.pos[id])return;const n=D.N[id];const h=hash(id);const left=n.st==='old'||n.st==='unk';G.pos[id]={x:(left?-220:140)+(h%120),y:((h>>3)%300)-150,vx:0,vy:0}})}
function g2targets(D,ids,E){const G=g2();if(G.layout==='force')return null;const T={};
  if(G.layout==='layer'){const dep={};ids.forEach(id=>dep[id]=(D.N[id].st==='old'||D.N[id].st==='unk')?0:1);for(let it=0;it<8;it++)E.forEach(l=>{if(['前置','因果','组成'].includes(l.t)&&dep[l.b]<=dep[l.a])dep[l.b]=dep[l.a]+1});
    const cols={};ids.forEach(id=>{(cols[dep[id]]=cols[dep[id]]||[]).push(id)});Object.entries(cols).forEach(([d,arr])=>arr.forEach((id,i)=>T[id]={x:-260+d*170,y:(i-(arr.length-1)/2)*64}))}
  if(G.layout==='chapter'){const cs=CONTENT[(BOOKS.find(b=>b.course===S.lc)||{}).id]||[];const col=id=>{if(D.N[id].st==='old'||D.N[id].st==='unk')return 0;const i=cs.findIndex(c=>c.nodes.includes(id));return i<0?cs.length+1:i+1};
    const cols={};ids.forEach(id=>{(cols[col(id)]=cols[col(id)]||[]).push(id)});Object.entries(cols).forEach(([d,arr])=>arr.forEach((id,i)=>T[id]={x:-300+d*150,y:(i-(arr.length-1)/2)*60}))}
  return T}
function g2step(D,ids,E){const G=g2(),P=G.pos;const T=g2targets(D,ids,E);const a=G.alpha;
  for(let i=0;i<ids.length;i++){const p=P[ids[i]];if(T){const t=T[ids[i]];p.vx+=(t.x-p.x)*.08*a;p.vy+=(t.y-p.y)*.08*a;continue}
    for(let j=i+1;j<ids.length;j++){const q=P[ids[j]];let dx=p.x-q.x,dy=p.y-q.y,d2=dx*dx+dy*dy||1;const d=Math.sqrt(d2);const min=nodeR(D.N[ids[i]])+nodeR(D.N[ids[j]])+38;let f=2600/d2;if(d<min)f+=(min-d)*.08;dx/=d;dy/=d;p.vx+=dx*f*a;p.vy+=dy*f*a;q.vx-=dx*f*a;q.vy-=dy*f*a}
    const n=D.N[ids[i]];const old=n.st==='old'||n.st==='unk';const ax=old?-230:n.st==='todo'?280:140;p.vx+=(ax-p.x)*(old?.03:.01)*a;p.vy+=(0-p.y)*.012*a}
  if(!T)E.forEach(l=>{const p=P[l.a],q=P[l.b];const dx=q.x-p.x,dy=q.y-p.y,d=Math.hypot(dx,dy)||1;const f=(d-120)*.035*a;p.vx+=dx/d*f;p.vy+=dy/d*f;q.vx-=dx/d*f;q.vy-=dy/d*f});
  ids.forEach(id=>{const p=P[id];if(p.fx!=null){p.x=p.fx;p.y=p.fy;p.vx=p.vy=0;return}p.vx*=.82;p.vy*=.82;p.x+=Math.max(-30,Math.min(30,p.vx));p.y+=Math.max(-30,Math.min(30,p.vy))});G.alpha=Math.max(0,a*.985)}
function edgePath(P,l,D,idx){const p=P[l.a],q=P[l.b];if(!p||!q)return '';const dx=q.x-p.x,dy=q.y-p.y,d=Math.hypot(dx,dy)||1;const ux=dx/d,uy=dy/d;const rs=nodeR(D.N[l.a])+2,rt=nodeR(D.N[l.b])+7;const bend=(idx%2?1:-1)*Math.min(26,d*.12);
  const x1=p.x+ux*rs,y1=p.y+uy*rs,x2=q.x-ux*rt,y2=q.y-uy*rt,cx=(x1+x2)/2-uy*bend,cy=(y1+y2)/2+ux*bend;return {d:`M${x1.toFixed(1)} ${y1.toFixed(1)} Q${cx.toFixed(1)} ${cy.toFixed(1)} ${x2.toFixed(1)} ${y2.toFixed(1)}`,mx:(x1+2*cx+x2)/4,my:(y1+2*cy+y2)/4}}
function hull(pts){if(pts.length<3)return pts;pts=[...pts].sort((a,b)=>a[0]-b[0]||a[1]-b[1]);const cr=(o,a,b)=>(a[0]-o[0])*(b[1]-o[1])-(a[1]-o[1])*(b[0]-o[0]);const lo=[],up=[];for(const p of pts){while(lo.length>=2&&cr(lo[lo.length-2],lo[lo.length-1],p)<=0)lo.pop();lo.push(p)}for(const p of [...pts].reverse()){while(up.length>=2&&cr(up[up.length-2],up[up.length-1],p)<=0)up.pop();up.push(p)}return lo.slice(0,-1).concat(up.slice(0,-1))}
function hullsSvg(D,ids){const G=g2(),P=G.pos;const groups={};ids.forEach(id=>{const n=D.N[id];const g=n.st==='old'||n.st==='unk'?'_known':S.g2scope==='all'?n.cid:null;if(g)(groups[g]=groups[g]||[]).push([P[id].x,P[id].y])});const bc=BOOKC();
  return Object.entries(groups).map(([g,pts])=>{const h=hull(pts);const col=g==='_known'?'var(--gray-soft)':`color-mix(in srgb,${bc[g]||'var(--accent)'} 16%,transparent)`;const top=h.reduce((m,p)=>p[1]<m[1]?p:m,h[0]);
    return `<g class="hull" data-g="${g}"><polygon points="${h.map(p=>p.join(',')).join(' ')}" style="fill:${col};stroke:${col}"/><text x="${top[0]}" y="${top[1]-34}" text-anchor="middle" class="hl2">${g==='_known'?'你已经懂的':esc(COURSES[g].title)}</text></g>`}).join('')}
const TYI=t=>LT.indexOf(t);
function g2html(){const D=gdata(),{ids,E}=gvisible(D);g2seed(D,ids);const G=g2(),P=G.pos,k=km(),x=kx();
  if(matchMedia('(prefers-reduced-motion: reduce)').matches&&G.alpha>0.05){for(let i=0;i<260;i++)g2step(D,ids,E);G.alpha=0}
  if(!G.view)G.view={x:0,y:0,k:1,fit:true};
  const q=(x.q||'').trim().toLowerCase();const path=G.path||[];const onPath=(a,b)=>{for(let i=0;i<path.length-1;i++)if((path[i]===a&&path[i+1]===b)||(path[i]===b&&path[i+1]===a))return true;return false};
  const grow=G.grow;const ord=grow?grow.order:null;
  const es=E.map((l,i)=>{const ep=edgePath(P,l,D,i);return `<g class="ge${l.s==='pending'?' pend':''}${onPath(l.a,l.b)?' onpath':''}${l.mine?' mine':''}" data-a="${l.a}" data-b="${l.b}" data-i="${i}" style="--ec:var(${LTC[l.t]})"><path class="eh" d="${ep.d}"/><path class="ev" d="${ep.d}" marker-end="url(#ar${TYI(l.t)})"/><text class="el" x="${ep.mx}" y="${ep.my}">${l.t}</text></g>`}).join('');
  const bc=BOOKC();
  const ns=ids.map(id=>{const n=D.N[id],p=P[id],r=nodeR(n);const sel=k.sel===id;const hit=q&&n.n.toLowerCase().includes(q);
    const cls=`gn st-${n.st}${n.iso?' iso':''}${n.broken?' broken':''}${sel?' sel':''}${p.fx!=null?' pinned':''}${hit?' hitq':''}${q&&!hit?' dimq':''}${path.includes(id)?' onpath':''}${G.pathA===id?' patha':''}${ord&&ord.indexOf(id)>=grow.i?' gh':''}`;
    const fill=S.g2scope==='all'&&n.st!=='old'&&n.st!=='unk'&&bc[n.cid]?`style="--nc:${bc[n.cid]}"`:'';
    return `<g class="${cls}" data-id="${id}" transform="translate(${p.x.toFixed(1)},${p.y.toFixed(1)})" tabindex="0" role="button" aria-label="${esc(n.n)}，${{old:'你已懂',unk:'不太懂',joined:n.iso?'孤立':'已接入',trunk:'主干，未学',todo:'待学'}[n.st]}" ${fill}>
      <circle class="halo" r="${r+7}"/><circle class="body" r="${r}"/>${n.lv!=null?`<circle class="ring" r="${r+3.5}" pathLength="4" stroke-dasharray="${n.lv} 4" transform="rotate(-90)"/>`:''}${n.iso?`<text class="badge" y="4">!</text>`:''}${p.fx!=null?`<circle class="pinmark" cx="${r*.75}" cy="${-r*.75}" r="3"/>`:''}
      <text class="lb" y="${r+15}">${esc(n.n)}</text></g>`}).join('');
  const lf=G.linkForm;const es2=G.edgeSel!=null?E[G.edgeSel]:null;
  const isoN=ids.filter(id=>D.N[id].iso).length;
  return `<div class="kpan"><div class="kg2${G.mode?' m-'+G.mode:''}" id="kg2">
   <div class="kg2bar">
    <div class="seg2" role="group" aria-label="范围">${[['book','本书'],['all','全部学习']].map(([v,n])=>`<button aria-pressed="${(S.g2scope||'book')===v}" data-act="g2Scope" data-v="${v}">${n}</button>`).join('')}</div>
    <label class="g2sel"><span class="sr-only">布局</span><select data-act="g2Layout">${[['force','力导向'],['layer','按前置分层'],['chapter','按章节']].map(([v,n])=>`<option value="${v}" ${G.layout===v?'selected':''}>${n}</option>`).join('')}</select></label>
    <span class="g2types" role="group" aria-label="联系类型">${LT.map(t=>`<button class="tchip" style="--ec:var(${LTC[t]})" aria-pressed="${G.types.has(t)}" data-act="g2Type" data-t="${t}">${t}</button>`).join('')}</span>
    <span class="g2r"><button class="tool" data-act="g2Todo" aria-pressed="${G.showTodo}">待学的点</button><button class="tool" data-act="g2Mode" data-m="link" aria-pressed="${G.mode==='link'}">${ic('link2',14)}连线</button><button class="tool" data-act="g2Mode" data-m="path" aria-pressed="${G.mode==='path'}">${ic('branch',14)}找路径</button><button class="tool" data-act="g2Grow">${ic(grow?'stop':'play',14)}${grow?'停止':'回放生长'}</button></span></div>
   <div class="kg2stage" id="kg2stage">
    <svg class="kg2svg" id="kg2svg" role="img" aria-label="知识网：${ids.length} 个点，${E.length} 条联系"><defs>${LT.map((t,i)=>`<marker id="ar${i}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 10 5 0 10z" style="fill:var(${LTC[t]})"/></marker>`).join('')}</defs>
     <g class="vp" transform="translate(${G.view.x},${G.view.y}) scale(${G.view.k})"><g class="hulls">${hullsSvg(D,ids)}</g><g class="edges">${es}</g><g class="nodes">${ns}</g><path class="tmpl" d=""/></g></svg>
    <div class="kg2info">${ids.length} 个点 · ${E.length} 条联系${isoN?` · <b class="warnc">${isoN} 个孤立</b>`:''}${G.focus?` · 只看「${esc(D.N[G.focus]?.n||'')}」周围 <button class="link" data-act="g2Unfocus">看全部</button>`:''}${G.hidden.size?` · 隐藏 ${G.hidden.size} <button class="link" data-act="g2Unhide">显示</button>`:''}</div>
    ${G.mode==='link'?`<div class="kg2hint">从一个点拖到另一个点，建立联系</div>`:G.mode==='path'?`<div class="kg2hint">${G.pathA?`已选「${esc(D.N[G.pathA]?.n||'')}」，再点终点`:'点起点，再点终点：看两个知识点怎么连起来'}</div>`:''}
    ${path.length>1?`<div class="kg2path"><b>${ic('branch',14)} 从「${esc(D.N[path[0]].n)}」到「${esc(D.N[path[path.length-1]].n)}」</b><ol>${path.slice(0,-1).map((id,i)=>{const l=E.find(e=>(e.a===id&&e.b===path[i+1])||(e.b===id&&e.a===path[i+1]));return `<li><span>${esc(D.N[id].n)}</span><em style="color:var(${LTC[l.t]})">${l.a===id?l.t+' →':'← '+l.t}</em></li>`}).join('')}<li><span>${esc(D.N[path[path.length-1]].n)}</span></li></ol><span class="fgact"><button class="btn sm2" data-act="g2PathSay">${ic('speaker',13)}串起来讲一遍</button><button class="btn sm2" data-act="g2PathClr">清除</button></span></div>`:''}
    ${lf?`<div class="kg2form" style="left:${lf.sx}px;top:${lf.sy}px"><b>${esc(D.N[lf.a].n)} → ${esc(D.N[lf.b].n)}</b><div class="tchips">${LT.map(t=>`<button class="tchip" style="--ec:var(${LTC[t]})" aria-pressed="${lf.t===t}" data-act="g2LfT" data-t="${t}">${t}</button>`).join('')}</div><label class="sr-only" for="g2Lx">一句话说明</label><input id="g2Lx" class="field" placeholder="一句话说明这条联系" value="${esc(lf.x||'')}"><div class="fgact"><button class="btn primary sm2" data-act="g2LfOk">加上</button><button class="btn sm2" data-act="g2LfNo">取消</button><button class="btn sm2" data-act="g2LfSwap" title="交换方向">⇄</button></div></div>`:''}
    ${es2?`<div class="kg2form" style="left:${G.edgePos.x}px;top:${G.edgePos.y}px"><b>${esc(D.N[es2.a].n)} <span style="color:var(${LTC[es2.t]})">${es2.t} →</span> ${esc(D.N[es2.b].n)}</b><span class="small muted">${esc(es2.x)}${es2.s==='pending'?' · 自动接入，待验证':''}</span><div class="tchips">${LT.map(t=>`<button class="tchip" style="--ec:var(${LTC[t]})" aria-pressed="${es2.t===t}" data-act="g2EdT" data-t="${t}">${t}</button>`).join('')}</div><div class="fgact">${es2.s==='pending'?`<button class="btn primary sm2" data-act="g2EdOk">对，确认</button>`:''}<button class="btn sm2" data-act="g2EdDel">撤回这条</button><button class="btn sm2" data-act="g2EdNo">关闭</button></div></div>`:''}
    <div class="kg2zoom"><button class="iconbtn sm" data-act="g2Zoom" data-d="1" aria-label="放大">${ic('zin',14)}</button><button class="iconbtn sm" data-act="g2Zoom" data-d="-1" aria-label="缩小">${ic('zout',14)}</button><button class="iconbtn sm" data-act="g2Fit" aria-label="适应窗口">${ic('fit',14)}</button><button class="iconbtn sm" data-act="g2Legend" aria-label="图例" aria-pressed="${!!S.g2leg}">?</button></div>
    <svg class="kg2mini" id="kg2mini" aria-hidden="true"></svg>
    ${S.g2leg?`<div class="kg2leg"><b>图例</b><span><i class="lgn old"></i>你已经懂的</span><span><i class="lgn joined"></i>已接入（外圈＝掌握度 L1–L4）</span><span><i class="lgn trunk"></i>主干，还没学</span><span><i class="lgn iso"></i>孤立，只能死记</span><span><i class="lgn todo"></i>待学</span><span><i class="lgn broken"></i>费曼断口</span><span class="small muted">线色＝联系类型；虚线＝自动接入待验证；箭头＝方向</span><span class="small muted">拖动节点会固定它，双击取消固定；拖背景平移，滚轮缩放；右键更多操作</span></div>`:''}
    ${k.sel&&D.N[k.sel]?`<div class="kg2card">${nodeCard(k.sel)}<div class="kacts g2more"><button data-act="g2Focus" data-id="${k.sel}">${ic('target',13)}只看周围</button><button data-act="g2PathFrom" data-id="${k.sel}">${ic('branch',13)}从这里找路径</button>${bookOfNode(k.sel)?`<button data-act="g2Book" data-id="${k.sel}">${ic('book',13)}在书里看</button>`:''}</div></div>`:''}
    <div class="kg2tip" id="kg2tip" hidden></div></div></div></div>`}
function bookOfNode(id){for(const b of BOOKS){const cs=CONTENT[b.id]||[];const i=cs.findIndex(c=>c.nodes&&c.nodes.includes(id)&&!c.gen);if(i>=0)return [b.id,i]}return null}
kmGraph=g2html;
/* 知识网面板：图在上、模式在下 */
kmapHtml=function(){const k=km(),s=kstats(),c=COURSES[S.lc];const modes=[['preview','预习','book'],['hook','挂接','link2'],['feynman','费曼','mic'],['review','复习','repeat'],['interview','面试','chat']];const ls=k.joined.map(id=>mastery(id).lv);
  return `<div class="pad kmap kmap2"><div class="km2h"><div><b class="km2t">${esc(c.title)}</b><span class="small muted"> 的知识网</span></div>
    <div class="km2s"><span><b class="num">${s.j}</b>/${s.total} 已接入</span><span><b class="num">${s.linkN}</b> 条联系</span><span><b class="num">${ls.filter(v=>v>=2).length}</b> 个考核通过</span>${s.iso.length?`<button class="warnc" data-act="kmIso"><b class="num">${s.iso.length}</b> 个孤立 →</button>`:''}</div>
    <label class="ksearch">${ic('searchS',13)}<span class="sr-only">搜索知识点</span><input id="kmQ" value="${esc(kx().q)}" placeholder="搜知识点，回车定位" autocomplete="off"></label></div>
   <div class="kgraph kgraph2">${kmGraph()}</div>
   <div class="kmodes" role="tablist">${modes.map(([m,l,i])=>`<button role="tab" aria-selected="${k.mode===m}" data-act="kmMode" data-m="${m}">${ic(i,14)}${l}</button>`).join('')}</div>
   <div class="kmode">${kmModeHtml()}</div></div>`};
PANEL_EXTRA.kmap=()=>kmapHtml();
/* 动画循环：只更新坐标 */
let g2raf=null,g2last=null;
function g2paint(){const root=document.getElementById('kg2');if(!root)return;const G=g2(),P=G.pos;const D=g2paint.D,E=g2paint.E;if(!D)return;
  root.querySelectorAll('.gn').forEach(el=>{const p=P[el.dataset.id];if(p)el.setAttribute('transform',`translate(${p.x.toFixed(1)},${p.y.toFixed(1)})`)});
  root.querySelectorAll('.ge').forEach(el=>{const l=E[+el.dataset.i];if(!l)return;const ep=edgePath(P,l,D,+el.dataset.i);if(!ep)return;el.querySelectorAll('path').forEach(p=>p.setAttribute('d',ep.d));const t=el.querySelector('text');t.setAttribute('x',ep.mx);t.setAttribute('y',ep.my)});
  const hg=root.querySelector('.hulls');if(hg)hg.innerHTML=hullsSvg(D,g2paint.ids);g2mini()}
function g2loop(){const root=document.getElementById('kg2');const G=g2();if(!root){g2raf=null;return}
  if(root!==g2last||!g2paint.D){g2last=root;const D=gdata(),v=gvisible(D);g2paint.D=D;g2paint.E=v.E;g2paint.ids=v.ids;if(G.view.fit){g2fit(true)}g2mini()}
  if(G.alpha>0.02||g2drag){g2step(g2paint.D,g2paint.ids,g2paint.E);g2paint()}g2raf=requestAnimationFrame(g2loop)}
new MutationObserver(()=>{if(document.getElementById('kg2')){g2last=null;if(!g2raf)g2raf=requestAnimationFrame(g2loop)}}).observe(document.getElementById('main')||document.body,{childList:true,subtree:true});
function g2fit(silent){const root=document.getElementById('kg2stage');if(!root)return;const G=g2(),ids=g2paint.ids||[];if(!ids.length)return;const P=G.pos;const xs=ids.map(i=>P[i].x),ys=ids.map(i=>P[i].y);const x0=Math.min(...xs)-60,x1=Math.max(...xs)+60,y0=Math.min(...ys)-50,y1=Math.max(...ys)+60;
  const w=root.clientWidth,h=root.clientHeight;const k=Math.max(.35,Math.min(1.05,Math.min(w/(x1-x0),h/(y1-y0))));G.view={x:w/2-(x0+x1)/2*k,y:h/2-(y0+y1)/2*k,k,fit:G.alpha>0.3};setView()}
function setView(){const G=g2();const vp=document.querySelector('#kg2 .vp');if(vp)vp.setAttribute('transform',`translate(${G.view.x.toFixed(1)},${G.view.y.toFixed(1)}) scale(${G.view.k.toFixed(3)})`);const r=document.getElementById('kg2');if(r)r.classList.toggle('far',G.view.k<.7);g2mini()}
function g2mini(){const m=document.getElementById('kg2mini'),st=document.getElementById('kg2stage');if(!m||!st||!g2paint.ids)return;const G=g2(),P=G.pos,ids=g2paint.ids;if(!ids.length)return;const xs=ids.map(i=>P[i].x),ys=ids.map(i=>P[i].y);const x0=Math.min(...xs)-80,x1=Math.max(...xs)+80,y0=Math.min(...ys)-80,y1=Math.max(...ys)+80;
  m.setAttribute('viewBox',`${x0} ${y0} ${x1-x0} ${y1-y0}`);const v=G.view;const vx=-v.x/v.k,vy=-v.y/v.k,vw=st.clientWidth/v.k,vh=st.clientHeight/v.k;
  m.innerHTML=ids.map(i=>`<circle cx="${P[i].x}" cy="${P[i].y}" r="${(x1-x0)/60}" class="mn st-${g2paint.D.N[i].st}"/>`).join('')+`<rect x="${vx}" y="${vy}" width="${vw}" height="${vh}" class="mv"/>`;m.dataset.box=[x0,y0,x1-x0,y1-y0].join(',')}
/* 交互 */
let g2drag=null,g2moved=0;
const toG=(e)=>{const st=document.getElementById('kg2stage').getBoundingClientRect(),v=g2().view;return {x:(e.clientX-st.left-v.x)/v.k,y:(e.clientY-st.top-v.y)/v.k,sx:e.clientX-st.left,sy:e.clientY-st.top}};
document.addEventListener('pointerdown',e=>{const st=e.target.closest('#kg2stage');if(!st||e.button!==0)return;if(e.target.closest('.kg2card,.kg2form,.kg2zoom,.kg2path,.kg2leg,button,input,select,textarea'))return;e.stopPropagation();
  if(e.target.closest('#kg2mini')){const m=document.getElementById('kg2mini');const [bx,by,bw,bh]=m.dataset.box.split(',').map(Number);const r=m.getBoundingClientRect();const gx=bx+(e.clientX-r.left)/r.width*bw,gy=by+(e.clientY-r.top)/r.height*bh;const G=g2();G.view.x=st.clientWidth/2-gx*G.view.k;G.view.y=st.clientHeight/2-gy*G.view.k;G.view.fit=false;setView();return}
  const G=g2();const gn=e.target.closest('.gn');const p0=toG(e);G.view.fit=false;
  if(gn&&(G.mode==='link'||e.shiftKey)){g2drag={kind:'link',a:gn.dataset.id,start:p0,moved:0};}
  else if(gn){const P=G.pos[gn.dataset.id];g2drag={kind:'node',id:gn.dataset.id,start:p0,ox:P.x,oy:P.y,moved:0}}
  else g2drag={kind:'pan',start:{x:e.clientX,y:e.clientY},vx:G.view.x,vy:G.view.y,moved:0};
  st.setPointerCapture?.(e.pointerId)},true);
document.addEventListener('pointermove',e=>{const tip=document.getElementById('kg2tip');
  if(!g2drag){const gn=e.target.closest&&e.target.closest('#kg2 .gn'),ge=!gn&&e.target.closest&&e.target.closest('#kg2 .ge');const root=document.getElementById('kg2');if(!root)return;
    const hid=gn?gn.dataset.id:null;if(root.dataset.hov!==(hid||(ge?'e'+ge.dataset.i:''))){root.dataset.hov=hid||(ge?'e'+ge.dataset.i:'');root.classList.toggle('hov',!!(gn||ge));root.querySelectorAll('.nb').forEach(x=>x.classList.remove('nb'));
      if(gn){gn.classList.add('nb');root.querySelectorAll('.ge').forEach(x=>{if(x.dataset.a===hid||x.dataset.b===hid){x.classList.add('nb');root.querySelector(`.gn[data-id="${x.dataset.a===hid?x.dataset.b:x.dataset.a}"]`)?.classList.add('nb')}})}
      if(ge){ge.classList.add('nb');root.querySelector(`.gn[data-id="${ge.dataset.a}"]`)?.classList.add('nb');root.querySelector(`.gn[data-id="${ge.dataset.b}"]`)?.classList.add('nb')}}
    if(tip){if(gn||ge){const D=g2paint.D;let h='';if(gn){const n=D.N[gn.dataset.id];h=`<b>${esc(n.n)}</b><span class="small muted">${{old:'你已经懂的',unk:'标为不太懂',joined:n.iso?'已接入 · 孤立，只能死记':'已接入',trunk:'主干，还没学',todo:'待学'}[n.st]}${n.lv!=null?' · '+LV[n.lv][0]+' '+LV[n.lv][1]:''} · ${n.deg} 条联系</span>${n.def?`<span class="small">${esc(n.def)}</span>`:''}<span class="small muted">点开看详情 · 右键更多</span>`}
        else{const l=g2paint.E[+ge.dataset.i];h=`<b>${esc(D.N[l.a].n)} <span style="color:var(${LTC[l.t]})">${l.t} →</span> ${esc(D.N[l.b].n)}</b><span class="small">${esc(l.x)}</span><span class="small muted">${l.s==='pending'?'自动接入，待验证 · ':''}点击可确认、改类型或撤回</span>`}
        const st=document.getElementById('kg2stage').getBoundingClientRect();tip.innerHTML=h;tip.hidden=false;tip.style.left=Math.min(st.width-240,e.clientX-st.left+14)+'px';tip.style.top=(e.clientY-st.top+14)+'px'}else tip.hidden=true}
    return}
  if(tip)tip.hidden=true;const G=g2();
  if(g2drag.kind==='pan'){const dx=e.clientX-g2drag.start.x,dy=e.clientY-g2drag.start.y;g2drag.moved=Math.max(g2drag.moved,Math.abs(dx)+Math.abs(dy));G.view.x=g2drag.vx+dx;G.view.y=g2drag.vy+dy;setView();return}
  const p=toG(e);g2drag.moved=Math.max(g2drag.moved,Math.abs(p.sx-g2drag.start.sx)+Math.abs(p.sy-g2drag.start.sy));
  if(g2drag.kind==='node'&&g2drag.moved>3){const P=G.pos[g2drag.id];P.fx=P.x=p.x;P.fy=P.y=p.y;G.alpha=Math.max(G.alpha,.3)}
  if(g2drag.kind==='link'){const P=G.pos[g2drag.a];const t=document.querySelector('#kg2 .tmpl');if(t)t.setAttribute('d',`M${P.x} ${P.y} L${p.x} ${p.y}`)}},true);
document.addEventListener('pointerup',e=>{if(!g2drag)return;const d=g2drag;g2drag=null;g2moved=d.moved;const G=g2(),k=km();
  if(d.kind==='link'){document.querySelector('#kg2 .tmpl')?.setAttribute('d','');const el=document.elementFromPoint(e.clientX,e.clientY);const to=el&&el.closest('#kg2 .gn');if(to&&to.dataset.id!==d.a){const p=toG(e);G.linkForm={a:d.a,b:to.dataset.id,t:'因果',x:'',sx:Math.max(8,Math.min(p.sx,document.getElementById('kg2stage').clientWidth-300)),sy:Math.max(8,Math.min(p.sy,document.getElementById('kg2stage').clientHeight-230))};renderMain();setTimeout(()=>document.getElementById('g2Lx')?.focus(),20)}return}
  if(d.moved>3){if(d.kind==='node'){renderMain()}return}
  if(d.kind==='node'){const id=d.id;if(G.mode==='path'){if(!G.pathA){G.pathA=id;renderMain()}else{G.path=bfs(G.pathA,id);G.pathA=null;G.mode=null;if(!G.path)toast('这两个点之间还没有联系路径：先补一条联系');renderMain()}return}
    selectNode(id);return}
  if(d.kind==='pan'){if(k.sel||G.edgeSel!=null||G.linkForm){k.sel=null;G.edgeSel=null;G.linkForm=null;renderMain()}}},true);
document.addEventListener('click',e=>{const ge=e.target.closest('#kg2 .ge');if(!ge||g2drag||g2moved>3)return;const G=g2();const st=document.getElementById('kg2stage').getBoundingClientRect();G.edgeSel=+ge.dataset.i;G.edgePos={x:Math.max(8,Math.min(st.width-300,e.clientX-st.left)),y:Math.max(8,Math.min(st.height-200,e.clientY-st.top+10))};renderMain()},true);
document.addEventListener('dblclick',e=>{const gn=e.target.closest('#kg2 .gn');if(!gn)return;const P=g2().pos[gn.dataset.id];if(P.fx!=null){P.fx=P.fy=null;g2().alpha=.5;toast('已取消固定')}else{g2().focus=gn.dataset.id}renderMain()});
document.addEventListener('wheel',e=>{const st=e.target.closest&&e.target.closest('#kg2stage');if(!st||e.target.closest('.kg2card,.kg2path,.kg2leg'))return;e.preventDefault();const G=g2();const r=st.getBoundingClientRect();const mx=e.clientX-r.left,my=e.clientY-r.top;const k2=Math.max(.3,Math.min(3,G.view.k*Math.exp(-e.deltaY*.0015)));G.view.x=mx-(mx-G.view.x)*k2/G.view.k;G.view.y=my-(my-G.view.y)*k2/G.view.k;G.view.k=k2;G.view.fit=false;setView()},{passive:false});
document.addEventListener('keydown',e=>{const gn=e.target.closest&&e.target.closest('#kg2 .gn');if(gn&&(e.key==='Enter'||e.key===' ')){e.preventDefault();selectNode(gn.dataset.id)}
  if(e.key==='Escape'&&document.getElementById('kg2')){const G=g2();if(G.mode||G.linkForm||G.edgeSel!=null||G.path){G.mode=null;G.linkForm=null;G.edgeSel=null;G.path=null;G.pathA=null;renderMain()}}});
document.addEventListener('contextmenu',e=>{const gn=e.target.closest('#kg2 .gn');if(!gn)return;e.preventDefault();document.querySelectorAll('.g2ctx').forEach(x=>x.remove());const id=gn.dataset.id,n=g2paint.D.N[id],P=g2().pos[id];const bk=bookOfNode(id);
  const m=document.createElement('div');m.className='ctxmenu g2ctx';m.style.left=e.clientX+'px';m.style.top=e.clientY+'px';
  m.innerHTML=`<div class="small muted" style="padding:6px 10px">${esc(n.n)}</div>${[['explain','wand','用我懂的讲一遍'],['review','repeat','给它补一个角度'],bk?['book','book','在书里看'] :null,['focus','target','只看它周围'],['path','branch','从这里找路径'],['link','link2','从这里连一条线'],['pin','pin',P.fx!=null?'取消固定':'固定位置'],['hide','x','先隐藏']].filter(Boolean).map(([d,i,t])=>`<button class="cmi" data-act="g2Ctx" data-do="${d}" data-id="${id}">${ic(i,14)}<span>${t}</span></button>`).join('')}`;document.body.appendChild(m)});
document.addEventListener('click',e=>{if(!e.target.closest('.g2ctx'))document.querySelectorAll('.g2ctx').forEach(x=>x.remove())});
function selectNode(id){const k=km();const D=g2paint.D||gdata();const n=D.N[id];if(S.g2scope==='all'&&n&&n.cid!=='_known'&&n.cid!==S.lc&&COURSES[n.cid]){S.lc=n.cid;WS.learning.title=COURSES[n.cid].title}km().sel=id;g2().edgeSel=null;renderMain();setTimeout(()=>{const G=g2(),st=document.getElementById('kg2stage'),P=G.pos[id];if(!st||!P)return;const sx=P.x*G.view.k+G.view.x,sy=P.y*G.view.k+G.view.y;const limit=st.clientWidth-420;if(st.clientWidth>700&&(sx>limit||sx<40||sy<40||sy>st.clientHeight-40)){G.view.x+=Math.min(limit,Math.max(80,limit*.5))-sx;G.view.y+=st.clientHeight/2-sy;G.view.fit=false;setView()}},30)}
function bfs(a,b){const E=g2paint.E||[];const prev={[a]:null},q=[a];while(q.length){const c=q.shift();if(c===b)break;E.forEach(l=>{const o=l.a===c?l.b:l.b===c?l.a:null;if(o&&!(o in prev)){prev[o]=c;q.push(o)}})}if(!(b in prev))return null;const p=[];for(let c=b;c!=null;c=prev[c])p.unshift(c);return p}
function g2invalidate(alpha){const G=g2();g2paint.D=null;if(alpha)G.alpha=Math.max(G.alpha,alpha)}
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const G=g2(),k=km(),x=kx();
  switch(b.dataset.act){
   case 'g2Scope':S.g2scope=b.dataset.v==='all'?'all':null;g2invalidate();renderMain();break;
   case 'g2Type':{const t=b.dataset.t;G.types.has(t)?G.types.delete(t):G.types.add(t);g2invalidate(.3);renderMain();break}
   case 'g2Todo':G.showTodo=!G.showTodo;g2invalidate(.6);renderMain();break;
   case 'g2Mode':G.mode=G.mode===b.dataset.m?null:b.dataset.m;G.pathA=null;renderMain();break;
   case 'g2Zoom':{const st=document.getElementById('kg2stage');const k2=Math.max(.3,Math.min(3,G.view.k*(b.dataset.d==='1'?1.25:.8)));const mx=st.clientWidth/2,my=st.clientHeight/2;G.view.x=mx-(mx-G.view.x)*k2/G.view.k;G.view.y=my-(my-G.view.y)*k2/G.view.k;G.view.k=k2;G.view.fit=false;setView();break}
   case 'g2Fit':g2fit();break;
   case 'g2Legend':S.g2leg=!S.g2leg;renderMain();break;
   case 'g2Unfocus':G.focus=null;k.filter='all';x.local=false;g2invalidate(.4);renderMain();break;
   case 'g2Unhide':G.hidden.clear();g2invalidate(.4);renderMain();break;
   case 'g2Focus':G.focus=b.dataset.id;g2invalidate(.4);renderMain();setTimeout(()=>g2fit(),400);break;
   case 'g2PathFrom':G.mode='path';G.pathA=b.dataset.id;k.sel=null;renderMain();break;
   case 'g2Book':{const bk=bookOfNode(b.dataset.id);if(bk)openBook(bk[0],bk[1]);break}
   case 'g2PathClr':G.path=null;renderMain();break;
   case 'g2PathSay':{const D=g2paint.D,P=G.path,E=g2paint.E;const t=P.slice(0,-1).map((id,i)=>{const l=E.find(e=>(e.a===id&&e.b===P[i+1])||(e.b===id&&e.a===P[i+1]));return `${D.N[id].n}和${D.N[P[i+1]].n}是${l.t}关系：${l.x}`}).join('。');stopTour();say(t,()=>{});toast('正在讲：'+t.slice(0,40)+'…');break}
   case 'g2Grow':{if(G.grow){clearInterval(G.grow.t);G.grow=null;renderMain();break}const D=g2paint.D||gdata();const ids=gvisible(D).ids;const order=[...ids.filter(i=>D.N[i].st==='old'||D.N[i].st==='unk'),...ids.filter(i=>!(D.N[i].st==='old'||D.N[i].st==='unk'))];G.grow={order,i:0};
     G.grow.t=setInterval(()=>{G.grow.i++;const root=document.getElementById('kg2');if(root){root.querySelectorAll('.gn').forEach(el=>el.classList.toggle('gh',order.indexOf(el.dataset.id)>=G.grow.i));root.querySelectorAll('.ge').forEach(el=>el.classList.toggle('gh',order.indexOf(el.dataset.a)>=G.grow.i||order.indexOf(el.dataset.b)>=G.grow.i))}if(G.grow.i>order.length){clearInterval(G.grow.t);G.grow=null;renderMain();toast('这就是你的知识网怎么长出来的：先有旧知识，再一个个挂上去')}},420);renderMain();break}
   case 'g2LfT':G.linkForm.x=document.getElementById('g2Lx').value;G.linkForm.t=b.dataset.t;renderMain();break;
   case 'g2LfSwap':{const f=G.linkForm;f.x=document.getElementById('g2Lx').value;[f.a,f.b]=[f.b,f.a];renderMain();break}
   case 'g2LfNo':G.linkForm=null;renderMain();break;
   case 'g2LfOk':{const f=G.linkForm;const xx=document.getElementById('g2Lx').value.trim();if(!xx){toast('用一句话说明这条联系');break}const D=g2paint.D;const cid=[D.N[f.a].cid,D.N[f.b].cid].find(c=>c&&c!=='_known')||S.lc;const prev=S.lc;S.lc=cid;const kk=km();
     if(kk.links.some(l=>l.a===f.a&&l.b===f.b&&l.t===f.t)){S.lc=prev;toast('已经有这条联系了');break}kk.links.push({a:f.a,b:f.b,t:f.t,x:xx,s:'ok',mine:true});[f.a,f.b].forEach(id=>{if(!isKnown(id)&&!kk.joined.includes(id))kk.joined.push(id)});kk.broken=kk.broken.filter(n=>n!==f.a&&n!==f.b);S.lc=prev;
     G.linkForm=null;G.mode=null;g2invalidate(.5);renderMain();renderSide();toast('已加上：'+D.N[f.a].n+' '+f.t+' → '+D.N[f.b].n);break}
   case 'g2EdNo':G.edgeSel=null;renderMain();break;
   case 'g2EdOk':case 'g2EdDel':case 'g2EdT':{const l=g2paint.E[G.edgeSel];const prev=S.lc;S.lc=l.cid;const kk=km();const real=kk.links.find(z=>z.a===l.a&&z.b===l.b&&z.t===l.t);
     if(real){if(b.dataset.act==='g2EdOk'){real.s='ok';toast('已确认，变成实线')}else if(b.dataset.act==='g2EdDel'){kk.links.splice(kk.links.indexOf(real),1);toast('已撤回这条联系')}else{real.t=b.dataset.t;real.s='ok'}}S.lc=prev;G.edgeSel=null;g2invalidate(.2);renderMain();renderSide();break}
   case 'g2Ctx':{document.querySelectorAll('.g2ctx').forEach(x=>x.remove());const id=b.dataset.id,P=G.pos[id];
     ({explain:()=>{selectNode(id);x.explain=id;renderMain()},review:()=>{k.mode='review';k.rv={node:id,to:null,type:null,text:''};k.sel=id;renderMain()},book:()=>{const bk=bookOfNode(id);openBook(bk[0],bk[1])},focus:()=>{G.focus=id;g2invalidate(.4);renderMain();setTimeout(()=>g2fit(),400)},
       path:()=>{G.mode='path';G.pathA=id;renderMain()},link:()=>{G.mode='link';renderMain();toast('从「'+g2paint.D.N[id].n+'」拖到另一个点')},pin:()=>{if(P.fx!=null){P.fx=P.fy=null;G.alpha=.4}else{P.fx=P.x;P.fy=P.y}renderMain()},hide:()=>{G.hidden.add(id);if(k.sel===id)k.sel=null;g2invalidate(.3);renderMain()}})[b.dataset.do]();break}
   case 'kmFilter':case 'kmLocal':g2invalidate(.3);break;
  }},true);
document.addEventListener('change',e=>{if(e.target.dataset&&e.target.dataset.act==='g2Layout'){const G=g2();G.layout=e.target.value;G.alpha=1;Object.values(G.pos).forEach(p=>{p.fx=p.fy=null});G.view.fit=true;g2invalidate(1);renderMain()}});
document.addEventListener('input',e=>{if(e.target.id!=='kmQ')return;e.stopPropagation();kx().q=e.target.value;const q=e.target.value.trim().toLowerCase();const root=document.getElementById('kg2');if(!root)return;
  root.querySelectorAll('.gn').forEach(el=>{const n=g2paint.D.N[el.dataset.id];const hit=q&&n.n.toLowerCase().includes(q);el.classList.toggle('hitq',!!hit);el.classList.toggle('dimq',!!q&&!hit)})},true);
document.addEventListener('keydown',e=>{if(e.target.id!=='kmQ'||e.key!=='Enter')return;const q=e.target.value.trim().toLowerCase();const D=g2paint.D;if(!D)return;const id=(g2paint.ids||[]).find(i=>D.N[i].n.toLowerCase().includes(q));if(!id){toast('没找到');return}
  const G=g2(),st=document.getElementById('kg2stage'),P=G.pos[id];G.view.k=Math.max(G.view.k,1.2);G.view.x=st.clientWidth/2-P.x*G.view.k;G.view.y=st.clientHeight/2-P.y*G.view.k;G.view.fit=false;setView();selectNode(id)});
/* 其他地方改了联系时让图重新取数据 */
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(b&&/^(km|bkHook|vfy|cfg)/.test(b.dataset.act))setTimeout(()=>g2invalidate(.25),0)});

/* 示例：MySQL 这本已经读过前两章，知识网里有一些接入的点 */
(()=>{const prev=S.lc;S.lc='mysql';const k=km(),x=kx();['clu','sec','back','cover','prefix','mvcc','undo'].forEach(id=>{if(!k.joined.includes(id))k.joined.push(id)});
  [['k4','bpt','因果','一个节点一页，层数少所以 IO 少','ok'],['k3','bpt','对立','哈希只能等值查，B+ 树能范围查','ok'],['k2','bpt','类比','B+ 树是多叉、矮胖的搜索树','ok'],['bpt','clu','组成','聚簇索引就是一棵 B+ 树','ok'],['clu','sec','对立','叶子存整行 vs 只存主键','ok'],['sec','back','因果','叶子只存主键，所以要回表','ok'],['back','cover','对立','列都在索引里就不用回表','pending'],['k1','prefix','类比','像按（姓，名）排好的电话簿','ok'],['bpt','prefix','前置','联合索引也是按列有序的 B+ 树','pending'],['undo','mvcc','组成','旧版本存在 undo log 里','ok'],['k5','mvcc','组成','隔离性的一种实现','pending']]
   .forEach(([a,b,t,xx,s])=>{if(!k.links.some(l=>l.a===a&&l.b===b))k.links.push({a,b,t,x:xx,s,mine:s==='ok'})});
  x.mem.clu={S:5,due:'12/22',reps:2,ret:.94};x.mem.sec={S:4,due:'12/21',reps:2,ret:.92};x.feynPass.push('clu','sec');S.lc=prev})();

/* ---------- 修改原文：自己改 + AI 修改建议（可选） ---------- */
A.ui={};
const AIPRE={
 'mysql:0:2:1':{plain:'可以把 B+ 树想成一本书的目录：一页目录能列上千个条目，翻两三页目录就知道正文在哪一页。非叶子节点就是目录页，只记「键」和「去哪一页」，不放整行数据，所以一页能装很多，树就又矮又胖。',short:'B+ 树一个节点就是一页；非叶子节点只放键和指针，扇出大，树很矮。',ex:'B+ 树让一个节点正好是一页。非叶子节点只放键和指向下一层的指针，不放整行数据，所以一页能放下很多个键，树就变得又矮又胖。比如主键是 BIGINT 时，一个非叶子页能放约 1170 个键，三层就能覆盖两千多万行。'},
 'mysql:0:1:0':{plain:'数据库的数据放在磁盘上，一次至少读一「页」（InnoDB 默认 16KB）。读一页磁盘，比在内存里比较一次大小慢几万倍。所以索引好不好，看的是查一次要读几页，而不是比较了几次。',short:'数据按 16KB 的页存在磁盘上，读一页就是一次很慢的 IO；索引快不快，看读了几页。'},
 'mysql:1:1:1':{plain:'二级索引像书后面的索引：它只告诉你主键是多少，要看整行，还得拿主键回聚簇索引再查一次，这就是回表。主键往往不连续，所以回表多半是随机读。',short:'二级索引只给主键，取整行要再查一次聚簇索引，这就是回表，通常是随机读。'}};
function sentsOf(t){return t.match(/[^。！？]+[。！？]?/g)||[t]}
function aiRewrite(pk,kind,inst){const base=paraText(pk);const pre=AIPRE[pk]||{};const ss=sentsOf(base);const nodes=[...(base.matchAll(/「([^」]+)」/g))].map(m=>m[1]);
  const cms=A.cm.filter(c=>c.sk.startsWith(pk+':')&&c.text);
  const R={plain:()=>[{label:'更通俗',text:pre.plain||('简单说：'+ss.map(s=>s.replace(/^所以/,'所以说，')).join('')),why:'用打比方替换术语，句子拆短'},{label:'只改难懂的一句',text:ss.map((s,i)=>i===ss.length-1?'换句话说：'+s:s).join(''),why:'改动最少，只在最后一句加一个口语化的转述'}],
    short:()=>[{label:'更简洁',text:pre.short||(ss[0]+(ss.length>1?ss[ss.length-1]:'')).replace(/（[^）]*）/g,''),why:`从 ${ss.length} 句压到 ${Math.min(2,ss.length)} 句，去掉括号里的补充`}],
    ex:()=>[{label:'补一个例子',text:pre.ex||(base+'举个例子：面试官问到'+(nodes[0]?'「'+nodes[0]+'」':'这一点')+'时，先说它解决什么问题，再给一个具体数字或场景。'),why:'例子来自资料 s5 的示例，已标出处'}],
    fix:()=>{const c=pk==='mysql:0:1:2'?null:null;return [{label:'对照出处纠错',text:base,why:'逐句对照了出处，没有发现不一致；保持原文',same:true}]},
    cm:()=>cms.length?[{label:'按批注改',text:base.replace(/。?$/,'。')+cms.map(c=>c.text.replace(/^[^：]{1,8}：/,'')).join(''),why:`把你的 ${cms.length} 条批注写进正文`}]:[{label:'按批注改',text:base,why:'这一段还没有批注',same:true}],
    custom:()=>{const t=inst||'';const k=/例|比如|打比方|电话簿|类比/.test(t)?'ex':/短|简|精炼/.test(t)?'short':/错|出处|核对/.test(t)?'fix':'plain';const r=R[k]();r[0].label='按你的要求：'+t.slice(0,16);return r}};
  return (R[kind]||R.plain)()}
const KINDS=[['plain','更通俗'],['short','更简洁'],['ex','补一个例子'],['fix','对照出处纠错'],['cm','按我的批注改']];
function editorHtml(pk){const u=A.ui[pk]||(A.ui[pk]={tab:'me',agent:'coach'});const ed=A.ed[pk];const cur=ed?ed.text:paraText(pk);
  const tabs=`<div class="seg2 edtabs" role="tablist"><button role="tab" aria-selected="${u.tab==='me'}" aria-pressed="${u.tab==='me'}" data-act="edTab" data-pk="${pk}" data-t="me">${ic('pen',13)} 自己改</button><button role="tab" aria-selected="${u.tab==='ai'}" aria-pressed="${u.tab==='ai'}" data-act="edTab" data-pk="${pk}" data-t="ai">${ic('wand',13)} 让 AI 改</button></div>`;
  if(u.tab==='me')return `<div class="bpara editing" data-pk="${pk}">${tabs}<label class="small muted" for="edTa">直接改原文，改完会显示对比，再决定是否保留；出处保留为参考</label><textarea id="edTa" class="kta edta" rows="5">${esc(u.draft!=null?u.draft:cur)}</textarea><div class="fgact"><button class="btn primary sm2" data-act="edSave" data-pk="${pk}">完成修改</button><button class="btn sm2" data-act="edCancel" data-pk="${pk}">取消</button><button class="link small" data-act="edTab" data-pk="${pk}" data-t="ai">不知道怎么改？让 AI 给几个版本</button></div></div>`;
  return `<div class="bpara editing" data-pk="${pk}">${tabs}
   <div class="aiopts"><span class="small muted">要它怎么改</span><div class="tchips">${KINDS.map(([k,n])=>`<button class="tchip nob" aria-pressed="${u.kind===k}" data-act="edKind" data-pk="${pk}" data-k="${k}">${n}</button>`).join('')}</div>
    <div class="aiask"><label class="sr-only" for="edInst">自己说要怎么改</label><input id="edInst" class="field" placeholder="或者直接说，比如「用电话簿打比方」「去掉数字」" value="${esc(u.inst||'')}"><label class="sr-only" for="edAg">由谁来改</label><select id="edAg" class="field" data-act="edAg" data-pk="${pk}">${['coach','ds','cc','checker'].map(a=>`<option value="${a}" ${u.agent===a?'selected':''}>${AGENTS[a].n} · ${AGENTS[a].k}</option>`).join('')}</select><button class="btn primary sm2" data-act="edGen" data-pk="${pk}">${ic('wand',13)}给我修改建议</button></div></div>
   <details class="edorig"><summary class="small muted">原文</summary><p>${esc(cur)}</p></details>
   ${u.loading?`<div class="cand"><span class="dotpulse"></span> ${AGENTS[u.agent].n}正在改，会对照这一段的出处…</div>`:''}
   ${(u.cands||[]).map((c,i)=>`<div class="cand"><div class="row"><b>${esc(c.label)}</b>${agentChip(u.agent,1)}<span class="small muted">${esc(c.why)}</span></div>${c.same?`<p class="small okc" style="margin:6px 0 0">${ic('check',13,2)} 不需要改</p>`:`<p class="cdiff">${diffHtml(cur,c.text)}</p><div class="fgact"><button class="btn primary sm2" data-act="edUse" data-pk="${pk}" data-i="${i}">用这个</button><button class="btn sm2" data-act="edBase" data-pk="${pk}" data-i="${i}">在这个基础上自己改</button></div>`}</div>`).join('')}
   <div class="fgact"><button class="btn sm2" data-act="edCancel" data-pk="${pk}">取消</button><span class="small muted">AI 的建议不会直接改正文：选「用这个」后，还要你确认保留</span></div></div>`}
const _block5=blockHtml;
blockHtml=function(blk,bid,ci,si,bi){const pk=`${bid}:${ci}:${si}:${bi}`;if(blk[0]==='p'&&A.editing===pk)return editorHtml(pk);
  let h=_block5(blk,bid,ci,si,bi);if(blk[0]!=='p')return h;const ed=A.ed[pk];
  h=h.replace(/(<button data-act="bpEdit" data-pk="[^"]+"[^>]*>[\s\S]*?<\/button>)/,`$1<button data-act="bpAi" data-pk="${pk}" title="让 AI 给修改建议">${ic('wand',13)}AI 改</button>`);
  if(ed&&ed.src&&ed.src!=='me'){const n=AGENTS[ed.src]?AGENTS[ed.src].n:'AI';
    h=h.replace('<b>你修改了这一段</b>',`<b>${agentChip(ed.src,1)} ${ed.auto?'主动建议':'建议'}这样改</b>${ed.why?`<span class="small muted">${esc(ed.why)}</span>`:''}`).replace('<b>你的修改</b>',`<b>采纳了 ${n} 的修改</b>`)
     .replace('>保留修改<','>接受<').replace('>撤销，恢复原文<','>不要，保持原文<').replace('>继续改<','>再改改<').replace('title="查看你的修改">已改<',`title="查看修改">${n}改过<`)}
  return h};
function setAiEdit(pk,text,src,why,auto){const base=A.ed[pk]?A.ed[pk].orig:paraText(pk);A.ed[pk]={orig:base,text,state:'pending',src,why,auto,chk:{ok:true,t:'改后和出处不冲突；出处保留，标「经 AI 修改、你确认」'}}}
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const pk=b.dataset.pk;const u=pk&&(A.ui[pk]||(A.ui[pk]={tab:'me',agent:'coach'}));
  switch(b.dataset.act){
   case 'bpAi':A.editing=pk;u.tab='ai';renderMain();break;
   case 'bsEdit':setTimeout(()=>{},0);break;
   case 'edTab':{const ta=document.getElementById('edTa');if(ta)u.draft=ta.value;A.editing=pk;u.tab=b.dataset.t;renderMain();break}
   case 'edKind':u.kind=b.dataset.k;u.inst='';renderMain();break;
   case 'edGen':{const inst=document.getElementById('edInst').value.trim();u.inst=inst;u.agent=document.getElementById('edAg').value;const kind=inst?'custom':(u.kind||'plain');u.loading=true;u.cands=null;renderMain();
     setTimeout(()=>{u.loading=false;u.cands=aiRewrite(pk,kind,inst);renderMain()},800);break}
   case 'edUse':{const c=u.cands[+b.dataset.i];setAiEdit(pk,c.text,u.agent,c.label+'：'+c.why);A.editing=null;u.cands=null;u.draft=null;renderMain();toast('已放成修改建议，确认「接受」后才进正文');break}
   case 'edBase':{const c=u.cands[+b.dataset.i];u.draft=c.text;u.tab='me';renderMain();setTimeout(()=>document.getElementById('edTa')?.focus(),30);break}
   case 'edCancel':case 'edSave':if(u){u.draft=null;u.cands=null}break;
  }});
document.addEventListener('change',e=>{if(e.target.id==='edAg'){const pk=e.target.dataset.pk;A.ui[pk].agent=e.target.value}});
/* AI 主动建议：审校 Bot 读到不严谨的句子时提出修改，由你接受或拒绝 */
(()=>{const pk='mysql:0:1:2';const base=paraText(pk);A.ed[pk]={orig:base,text:'InnoDB 的缓冲池会把读过的页留在内存里，访问频繁的上层节点通常也在内存中；但叶子页数量巨大，冷数据仍然要从磁盘读。所以设计索引时目标很朴素：让一次查询需要的页尽量少，而且尽量是顺序读。',state:'pending',src:'checker',auto:true,why:'原文「几乎总在内存中」比资料说得更绝对；资料只说缓冲池缓存热点页',chk:{ok:true,t:'改后与出处 s5 一致'}}})();

/* ---------- 考核：章节考核 / 综合考核 / 定期考核；多题型、交互式、分级提示 ---------- */
const QT={hot:['点图','target'],blank:['填空','pen'],order:['排序','list'],match:['配对','link2'],grid:['分析表','grid'],tf:['判断 + 理由','check2'],multi:['多选','check'],single:['单选','check'],short:['简答','mic'],crash:['时间线','clock'],case:['案例','books']};
/* 题库（MySQL）。sec：原文所在节，n：考核的知识点 */
const QB={
 'm0a':{t:'hot',ch:0,sec:3,n:'bpt',fig:'bpt',q:'执行 WHERE id BETWEEN 12 AND 22，B+ 树要读哪些页？在图上点出来。',ans:['r','m1','l2','l3','l4'],hints:['先从根页找起点 12 落在哪个区间。','找到 12 所在的叶子后，不回根，顺着叶子之间的链表往右读。','读到第一个大于 22 的键所在的叶子为止：根 → 中间层 16 → 叶子 [10,13,15] → [16,18,19] → [20,23,25]。'],ex:'起点要 3 页（根、中间层、叶子），之后沿链表再读 2 个叶子，一共 5 页。这正是叶子串成链表的意义。'},
 'm0b':{t:'blank',ch:0,sec:2,n:'bpt',q:'一页 16KB，主键 8 字节加指针 6 字节，非叶子页大约能放 {{0}} 个键；两层非叶子加一层叶子（每页 16 行）大约能放 {{1}} 万行。',ans:[{n:1170,tol:.05},{n:2190,tol:.08}],hints:['16KB = 16384 字节，一个键加一个指针 14 字节。','16384 ÷ 14 ≈ 1170；三层就是 1170 × 1170 × 16。','1170 × 1170 × 16 ≈ 21,902,400，约 2190 万。'],ex:'这就是「三层就够」的来历：扇出约 1170，能放约 2190 万行。'},
 'm0c':{t:'tf',ch:0,sec:1,n:'k4',q:'「B+ 树查询快，主要是因为比较次数少。」',ans:false,reasons:['比较都在内存里，关键是读的页数少：一层一次 IO','CPU 做比较本来就很慢','B+ 树不需要比较'],rans:0,hints:['想想磁盘 IO 和内存比较差多少个数量级。','慢的是读页，不是比较。'],ex:'一次磁盘随机读比内存比较慢几万倍，衡量索引看读了几页。'},
 'm0d':{t:'order',ch:0,sec:3,n:'bpt',q:'按主键范围查 15 到 25 时，B+ 树依次做了什么？拖动排序。',items:['读根页，确定 15 在哪个区间','读中间层页','读到 15 所在的叶子页','沿叶子链表向右读到 25'],hints:['从上往下找起点。','找到起点后不回根。'],ex:'先自上而下定位起点，再在叶子层顺序扫描。'},
 'm0e':{t:'short',ch:0,sec:4,n:'bpt',q:'用两三句话说：InnoDB 为什么不用 B 树？',keys:[['B 树非叶子节点也存数据，扇出小、树更高',/(非叶子|内部|每个节点).*(数据|行)|扇出|更高|树高|层数/],['范围查询要中序遍历、在上下层之间来回跳',/范围|中序|来回|遍历/]],hints:['B 树和 B+ 树在「数据放在哪」上有什么不同？','范围查询在两种树上分别怎么走？'],ex:'B 树每个节点都存数据，扇出小、树更高；范围查询要中序遍历来回跳。B+ 树非叶子只放键，叶子串成链表，范围查询顺序读。'},
 'm1a':{t:'grid',ch:1,sec:1,n:'back',q:'表 user(id 主键, name, age, city)，有索引 idx_name(name) 和 idx_age_city(age, city)。判断每条查询用哪个索引、要不要回表。',rows:['SELECT * FROM user WHERE name = \'Bob\'','SELECT id FROM user WHERE name = \'Bob\'','SELECT city FROM user WHERE age = 20','SELECT * FROM user WHERE city = \'上海\''],cols:[['用哪个索引',['idx_name','idx_age_city','主键','全表扫描']],['要回表吗',['要','不要','不涉及']]],ans:[[0,0],[0,1],[1,1],[3,2]],hints:['二级索引的叶子里有：索引列 + 主键。','SELECT 的列都在索引叶子里，就不用回表。','只给 city 时，(age, city) 的最左列没用上。'],ex:'第 2 条 id 就是主键、第 3 条 city 在联合索引里，都是覆盖索引；第 4 条不满足最左前缀，一般全表扫描。'},
 'm1b':{t:'match',ch:1,sec:2,n:'cover',q:'把概念和它的意思配起来：先点左边，再点右边。',left:['聚簇索引','二级索引','覆盖索引','索引下推'],right:['叶子里存整行','叶子里存索引列和主键','要的列都在索引里，不用回表','在引擎层先用索引列过滤，少回表'],hints:['从「叶子里存什么」区分前两个。','后两个都是为了少回表。'],ex:'聚簇存整行，二级存主键；覆盖索引免回表，索引下推减少回表。'},
 'm1c':{t:'multi',ch:1,sec:3,n:'prefix',q:'有联合索引 (a, b, c)。下面哪些条件能用这个索引来「定位」（不只是过滤）？',opts:['a = 1','b = 2','a = 1 AND b > 2 AND c = 3','a = 1 AND c = 3','c = 3'],ans:[0,2,3],hints:['必须从最左列 a 用起。','遇到范围条件后，后面的列不能再定位，但前面的列可以。'],ex:'a=1、a=1 AND b>2（c 只能过滤）、a=1 AND c=3（只用到 a）都能定位；只给 b 或 c 不行。'},
 'm1d':{t:'single',ch:1,sec:4,n:'clu',q:'用 UUID 做主键，最主要的问题是？',opts:['插入位置随机，频繁页分裂和碎片','UUID 不能建索引','查询时必须回表两次','UUID 会重复'],ans:0,hints:['新行会插到 B+ 树的哪里？'],ex:'随机主键插到中间的页，页满就分裂；而且主键长，所有二级索引都变大。'},
 'm2a':{t:'hot',ch:2,sec:2,n:'mvcc',fig:'mvcc',q:'事务 T 的 ReadView：活跃事务 m_ids = [200]，max_trx_id = 260。这一行的版本链如下，T 快照读会读到哪个版本？点它。',ans:['v100'],hints:['从最新版本开始，逐个用四条规则判断。','300 ≥ max_trx_id；200 在活跃列表里。'],ex:'300 在 ReadView 之后才开始，不可见；200 还没提交，不可见；100 已提交，读到 A。'},
 'm2b':{t:'grid',ch:2,sec:2,n:'mvcc',q:'ReadView：m_ids = [205, 210, 212]，min_trx_id = 205，max_trx_id = 220，自己是 212。下面这些事务写入的版本可见吗？',rows:['事务 150','事务 205','事务 208（已提交）','事务 212（自己）','事务 225'],cols:[['可见吗',['可见','不可见']]],ans:[[0],[1],[0],[0],[1]],hints:['小于 min_trx_id：创建 ReadView 前就提交了。','在 m_ids 里：还没提交；不在且介于两者之间：已提交。','自己改的总能看到；≥ max_trx_id 的是之后才开始的。'],ex:'150 可见；205 活跃不可见；208 不在活跃列表，已提交可见；212 是自己可见；225 之后才开始不可见。'},
 'm2c':{t:'tf',ch:2,sec:2,n:'iso',q:'「可重复读下，事务里每次 SELECT 都会新建 ReadView。」',ans:false,reasons:['可重复读沿用第一次快照读时建的 ReadView；每次新建的是读已提交','只有 UPDATE 才建 ReadView','ReadView 每秒刷新一次'],rans:0,hints:['可重复读要保证前后读到一样的结果。'],ex:'可重复读第一次快照读建 ReadView 一直用；读已提交每次读都新建。'},
 'm2d':{t:'short',ch:2,sec:3,n:'undo',q:'线上有一个开了两小时没提交的事务，为什么 undo log 会越来越大？',keys:[['老的 ReadView 还在',/ReadView|读视图|快照/],['它可能还要看旧版本，旧版本不能被清理（purge）',/旧版本|purge|清理|不能删/]],hints:['undo log 里的旧版本是给谁用的？','什么时候旧版本可以删掉？'],ex:'长事务持有很老的 ReadView，它可能还要读旧版本，所以这些 undo 不能被 purge。'},
 'm3a':{t:'crash',ch:3,sec:3,n:'2pc',q:'一次提交依次经过下面三步。把「崩溃」放在最早的哪个位置，恢复后这次修改一定会被保留？点两步之间的位置。',steps:['redo 写入，标为 prepare','写 binlog','redo 标为 commit'],ans:2,outcomes:['还没写任何日志：修改丢失（事务没提交成功）','只有 prepare 的 redo、没有 binlog：恢复时回滚','redo 是 prepare、binlog 完整：恢复时提交','已经 commit：保留'],hints:['恢复时以哪份日志为准？','binlog 写完就说明从库也会收到。'],ex:'binlog 完整就提交，否则回滚：所以最早是在写完 binlog 之后。'},
 'm3b':{t:'match',ch:3,sec:0,n:'redo',q:'三种日志各管什么？',left:['redo log','binlog','undo log'],right:['物理日志，崩溃后补回已提交的修改','逻辑日志，用于主从复制和按时间点恢复','旧版本，用于回滚和 MVCC'],hints:['哪个是 InnoDB 的、哪个是 Server 层的？'],ex:'redo 保崩溃恢复，binlog 管复制，undo 管回滚和 MVCC。'},
 'm3c':{t:'grid',ch:3,sec:2,n:'redo',q:'innodb_flush_log_at_trx_commit 取不同值时，已提交的事务会丢吗？',rows:['= 1','= 2','= 0'],cols:[['MySQL 进程崩溃',['不丢','可能丢约 1 秒']],['机器断电',['不丢','可能丢约 1 秒']]],ans:[[0,0],[0,1],[1,1]],hints:['= 2 时日志写到了哪里？操作系统缓存在进程崩溃后还在吗？'],ex:'1 每次提交刷盘都不丢；2 写到 OS 缓存，进程崩溃不丢、断电可能丢；0 每秒写一次，两种都可能丢。'},
 'm3d':{t:'order',ch:3,sec:3,n:'2pc',q:'两阶段提交的顺序是？',items:['redo 写入并标为 prepare','写 binlog','redo 标为 commit'],hints:['binlog 夹在中间。'],ex:'prepare → binlog → commit。'},
 'm4a':{t:'hot',ch:4,sec:1,n:'gap',fig:'gap',q:'id 有 10、20、30 三行。可重复读下执行 SELECT * FROM t WHERE id BETWEEN 15 AND 25 FOR UPDATE，会锁住哪些记录和间隙？点出来。',ans:['g1','r20','g2','r30'],hints:['next-key lock = 记录锁 + 它前面的间隙。','扫描会从 20 一直扫到第一个不满足条件的 30。'],ex:'大致锁 (10, 20] 和 (20, 30]：间隙 (10,20)、记录 20、间隙 (20,30)、记录 30。'},
 'm4b':{t:'single',ch:4,sec:1,n:'gap',q:'上一题的事务没提交时，另一个事务执行 INSERT id = 25，会怎样？',opts:['被阻塞，直到第一个事务提交','直接成功','报主键冲突','读到幻影行'],ans:0,hints:['25 落在哪个间隙里？'],ex:'25 落在被锁的间隙 (20, 30) 里，插入被挡住。'},
 'm4c':{t:'multi',ch:4,sec:2,n:'gap',q:'下面哪些情况不会加间隙锁？',opts:['唯一索引等值查询，且这一行存在','读已提交隔离级别下的普通查询','不加锁的普通快照读','可重复读下的范围 FOR UPDATE'],ans:[0,1,2],hints:['快照读根本不加锁。','唯一索引命中一行时，锁这一行就够了。'],ex:'前三种都不加间隙锁；范围当前读会加 next-key lock。'},
 'm4d':{t:'short',ch:4,sec:0,n:'phantom',q:'幻读和不可重复读有什么不同？',keys:[['不可重复读：同一行的值变了',/同一行|值变|值不同|修改/],['幻读：范围里多出或少了行',/多出|多了|新插入|行数|少了/]],hints:['一个说的是「某一行」，一个说的是「一个范围」。'],ex:'不可重复读是同一行的值变了；幻读是范围查询前后行数变了。'},
 'case1':{t:'case',ch:-1,n:'prefix',q:'案例：订单表 orders(id 自增主键, user_id, status, created_at, amount)，最常见的查询是「某个用户最近 20 条订单，按 created_at 倒序」。',subs:[
   {t:'single',q:'建哪个索引最合适？',opts:['(user_id, created_at)','(created_at, user_id)','(status)','只建 (user_id)'],ans:0,hints:['等值条件放前面，排序列放后面。'],ex:'user_id 等值定位，created_at 在同一个 user_id 内已经有序，不用再排序。'},
   {t:'tf',q:'「SELECT id, created_at FROM orders WHERE user_id = ? ORDER BY created_at DESC LIMIT 20 需要回表。」',ans:false,reasons:['id 是主键、created_at 在索引里，覆盖索引不用回表','二级索引查询都要回表','ORDER BY 一定要回表'],rans:0,hints:['二级索引叶子里有什么？'],ex:'要的列都在 (user_id, created_at) 叶子里（含主键 id），是覆盖索引。'},
   {t:'single',q:'这时另一个事务给这个用户插入了一条新订单并提交。当前事务（可重复读）再做同样的快照读，结果会多一条吗？',opts:['不会，沿用同一个 ReadView','会，读到最新数据','看有没有加间隙锁'],ans:0,hints:['快照读用的是哪个 ReadView？'],ex:'可重复读沿用第一次的 ReadView，新事务的插入不可见。'}]}};
const CHQ={0:['m0a','m0b','m0c','m0d','m0e'],1:['m1a','m1b','m1c','m1d'],2:['m2a','m2b','m2c','m2d'],3:['m3a','m3b','m3c','m3d'],4:['m4a','m4b','m4c','m4d']};
/* 会话 */
const QZ=S.qz={sess:{},hist:[{k:'per',t:'本周小测',d:'12/14',score:.8,n:6,weak:['mvcc']},{k:'ch',t:'第 1 章考核',d:'12/15',score:.9,n:5,weak:[]},{k:'per',t:'本周小测',d:'12/07',score:.67,n:6,weak:['back','prefix']},{k:'comp',t:'综合考核（11 月）',d:'11/30',score:.72,n:12,weak:['2pc','gap']}],
  cfg:{hint:true,timer:false,count:12,types:new Set(Object.keys(QT)),freq:'week',day:'周日 20:00',len:10,remind:true,examDate:''}};
function shuffle(a,seed){a=[...a];let s=seed||7;for(let i=a.length-1;i>0;i--){s=(s*9301+49297)%233280;const j=Math.floor(s/233280*(i+1));[a[i],a[j]]=[a[j],a[i]]}return a}
function newSess(key,ids,title,kind){QZ.sess[key]={key,ids,title,kind,i:0,st:{},started:kind==='ch'?false:true,t0:Date.now()};return QZ.sess[key]}
function qst(s,id){return s.st[id]||(s.st[id]={hints:0,tries:0,done:false,ok:null,part:0,draft:{},sub:0})}
function qById(id){if(QB[id])return QB[id];const [cid,si]=id.split('#');return QB[cid].subs[+si]}
/* 点图题的 SVG */
function hsSvg(q,sel,reveal){const on=id=>sel.includes(id),ok=id=>q.ans.includes(id);const cls=id=>`hs${on(id)?' on':''}${reveal?(ok(id)?' ans':on(id)?' wrong':''):''}`;
  if(q.fig==='bpt'){const L=[[1,3,5],[6,8,9],[10,13,15],[16,18,19],[20,23,25],[26,28,30]];const mx=[95,295,495];
    return `<svg viewBox="0 0 600 220" class="hsv" role="group" aria-label="B+ 树，可点击的页"><g class="de">${mx.map(x=>`<line x1="300" y1="44" x2="${x+40}" y2="94"/>`).join('')}${L.map((_,i)=>`<line x1="${mx[Math.floor(i/2)]+40}" y1="118" x2="${15+i*98+42}" y2="168"/>`).join('')}${L.slice(0,5).map((_,i)=>`<path d="M${15+i*98+84} 180h14" class="chainl"/>`).join('')}</g>
     ${[['r',260,20,80,'10 | 20']].concat(mx.map((x,i)=>['m'+i,x,94,80,['6','16','26'][i]])).concat(L.map((l,i)=>['l'+i,15+i*98,168,84,l.join(' ')])).map(([id,x,y,w,t])=>`<g class="${cls(id)}" data-act="qzHot" data-h="${id}" role="button" tabindex="0" aria-pressed="${on(id)}" aria-label="页 ${t}"><rect x="${x}" y="${y}" width="${w}" height="24" rx="5"/><text x="${x+w/2}" y="${y+16}" text-anchor="middle">${t}</text></g>`).join('')}</svg>`}
  if(q.fig==='mvcc')return `<svg viewBox="0 0 600 200" class="hsv" role="group" aria-label="版本链"><text x="20" y="22" class="hst">最新</text>${[['v300','name = C · 事务 300 写入',30],['v200','name = B · 事务 200 写入',90],['v100','name = A · 事务 100 写入',150]].map(([id,t,y],i)=>`${i?`<path d="M150 ${y-22}v16" class="chainl"/>`:''}<g class="${cls(id)}" data-act="qzHot" data-h="${id}" role="button" tabindex="0" aria-label="${t}"><rect x="20" y="${y}" width="300" height="36" rx="8"/><text x="36" y="${y+23}">${t}</text></g>`).join('')}<g class="rvbox"><rect x="380" y="40" width="190" height="100" rx="10"/><text x="396" y="66">ReadView</text><text x="396" y="92">m_ids = [200]</text><text x="396" y="116">max_trx_id = 260</text></g></svg>`;
  if(q.fig==='gap'){const items=[['g0','(−∞, 10)','gap'],['r10','10','rec'],['g1','(10, 20)','gap'],['r20','20','rec'],['g2','(20, 30)','gap'],['r30','30','rec'],['g3','(30, +∞)','gap']];let x=10;
    return `<svg viewBox="0 0 600 110" class="hsv" role="group" aria-label="索引上的记录和间隙"><path d="M10 60H590" class="axis"/>${items.map(([id,t,k])=>{const w=k==='gap'?104:52;const g=`<g class="${cls(id)} ${k}" data-act="qzHot" data-h="${id}" role="button" tabindex="0" aria-label="${k==='gap'?'间隙':'记录'} ${t}"><rect x="${x}" y="${k==='gap'?44:36}" width="${w-6}" height="${k==='gap'?32:48}" rx="${k==='gap'?6:10}"/><text x="${x+(w-6)/2}" y="65" text-anchor="middle">${t}</text></g>`;x+=w;return g}).join('')}<text x="300" y="104" text-anchor="middle" class="hst">查询范围：15 ～ 25</text></svg>`}
  return ''}
/* 判分 */
function grade(q,d){switch(q.t){
  case 'single':return d.v===q.ans?[1,'']:[0,d.v==null?'还没选':'不对'];
  case 'multi':{const v=d.v||[];const tp=v.filter(i=>q.ans.includes(i)).length,fp=v.length-tp;const p=Math.max(0,(tp-fp)/q.ans.length);return [p===1?1:p,p===1?'':`选对 ${tp} 个，多选 ${fp} 个，漏了 ${q.ans.length-tp} 个`]}
  case 'tf':{const a=d.v===q.ans,b=q.ans===true||d.r===q.rans;return [a&&b?1:a?.5:0,a?(b?'':'判断对了，理由不对'):'判断不对']}
  case 'blank':{const v=d.v||[];const r=q.ans.map((a,i)=>{const x=parseFloat(String(v[i]||'').replace(/[^\d.]/g,''));return a.n!=null?(Math.abs(x-a.n)/a.n<=a.tol):a.s.includes(String(v[i]||'').trim())});const p=r.filter(Boolean).length/r.length;return [p,p===1?'':`第 ${r.map((x,i)=>x?null:i+1).filter(Boolean).join('、')} 空不对`]}
  case 'order':{const v=d.v||q.order;const ok=v.filter((x,i)=>x===i).length;return [ok===v.length?1:ok/v.length*.6,ok===v.length?'':`${ok}/${v.length} 个位置对`]}
  case 'match':{const v=d.v||{};const ok=q.left.filter((_,i)=>v[i]===i).length;return [ok/q.left.length,ok===q.left.length?'':`配对对了 ${ok}/${q.left.length}`]}
  case 'grid':{const v=d.v||{};let ok=0,all=0;q.ans.forEach((row,i)=>row.forEach((a,j)=>{all++;if(v[i+':'+j]===a)ok++}));return [ok/all,ok===all?'':`${ok}/${all} 格对`]}
  case 'hot':{const v=d.v||[];const tp=v.filter(x=>q.ans.includes(x)).length,fp=v.length-tp;const p=Math.max(0,(tp-fp)/q.ans.length);return [p===1?1:p,p===1?'':`点对 ${tp} 个，多点 ${fp} 个，漏了 ${q.ans.length-tp} 个`]}
  case 'crash':return d.v===q.ans?[1,'']:[0,d.v==null?'还没放':'这个位置恢复后'+(d.v<q.ans?'不会':'会')+'保留，但不是最早的位置'];
  case 'short':{const t=d.v||'';const hit=q.keys.map(([,re])=>re.test(t));const p=hit.filter(Boolean).length/hit.length;return [p,p===1?'':'还缺：'+q.keys.filter((_,i)=>!hit[i]).map(k=>'「'+k[0]+'」').join('')]}}return [0,'']}
/* 渲染一道题 */
function qBody(q,id,d,done){const S_=d;const dis=done?'disabled':'';
  switch(q.t){
   case 'single':return `<div class="qopts">${q.opts.map((o,i)=>`<button class="opt ${S_.v===i?'sel':''} ${done?(i===q.ans?'right':S_.v===i?'wrong':''):''}" data-act="qzSet" data-q="${id}" data-v="${i}" ${dis}>${String.fromCharCode(65+i)}. ${o}</button>`).join('')}</div>`;
   case 'multi':return `<p class="small muted">可以选多个</p><div class="qopts">${q.opts.map((o,i)=>{const on=(S_.v||[]).includes(i);return `<button class="opt ${on?'sel':''} ${done?(q.ans.includes(i)?'right':on?'wrong':''):''}" aria-pressed="${on}" data-act="qzTog" data-q="${id}" data-v="${i}" ${dis}><span class="cbx">${on?ic('check',12,2):''}</span>${o}</button>`}).join('')}</div>`;
   case 'tf':return `<div class="tfrow">${[[true,'对'],[false,'不对']].map(([v,n])=>`<button class="opt tfb ${S_.v===v?'sel':''} ${done?(v===q.ans?'right':S_.v===v?'wrong':''):''}" data-act="qzSet" data-q="${id}" data-v="${v}" ${dis}>${n}</button>`).join('')}</div>${S_.v===false||done&&q.ans===false?`<p class="small muted" style="margin:10px 0 4px">为什么？</p><div class="qopts">${q.reasons.map((r,i)=>`<button class="opt ${S_.r===i?'sel':''} ${done?(i===q.rans?'right':S_.r===i?'wrong':''):''}" data-act="qzReason" data-q="${id}" data-v="${i}" ${dis}>${r}</button>`).join('')}</div>`:''}`;
   case 'blank':{let i=0;return `<p class="qblank">${esc(q.q).replace(/\{\{(\d)\}\}/g,(m,k)=>{const v=(S_.v||[])[k]||'';const ok=done?grade({...q,ans:[q.ans[k]]},{v:[v]})[0]===1:null;return `<input class="bk-in ${ok===true?'right':ok===false?'wrong':''}" inputmode="decimal" data-q="${id}" data-k="${k}" value="${esc(v)}" aria-label="第 ${+k+1} 空" ${dis}>${done&&!ok?`<span class="small okc"> ${q.ans[k].n}</span>`:''}`})}</p>`}
   case 'order':{const v=S_.v||(S_.v=shuffle(q.items.map((_,i)=>i),q.items.length*3+1));return `<ol class="qorder" data-q="${id}">${v.map((x,pos)=>`<li draggable="${!done}" data-q="${id}" data-pos="${pos}" class="${done?(x===pos?'right':'wrong'):''}"><span class="grip">⋮⋮</span><span style="flex:1">${q.items[x]}</span>${done?'':`<button class="iconbtn sm" data-act="qzMv" data-q="${id}" data-pos="${pos}" data-d="-1" aria-label="上移" ${pos?'':'disabled'}>↑</button><button class="iconbtn sm" data-act="qzMv" data-q="${id}" data-pos="${pos}" data-d="1" aria-label="下移" ${pos<v.length-1?'':'disabled'}>↓</button>`}</li>`).join('')}</ol>`}
   case 'match':{const v=S_.v||(S_.v={});const ro=S_.ro||(S_.ro=shuffle(q.right.map((_,i)=>i),5));const colors=['--accent','--amber','--teal','--violet','--rose'];
     return `<div class="qmatch"><div class="qml">${q.left.map((l,i)=>`<button class="mitem ${S_.pick===i?'pick':''} ${v[i]!=null?'paired':''} ${done?(v[i]===i?'right':'wrong'):''}" style="--mc:var(${colors[i]})" data-act="qzML" data-q="${id}" data-i="${i}" ${dis}>${l}${v[i]!=null?`<span class="mtag">${i+1}</span>`:''}</button>`).join('')}</div>
      <div class="qmr">${ro.map(j=>{const li=Object.keys(v).find(k=>v[k]===j);return `<button class="mitem ${li!=null?'paired':''}" style="${li!=null?`--mc:var(${colors[li]})`:''}" data-act="qzMR" data-q="${id}" data-j="${j}" ${dis}>${li!=null?`<span class="mtag">${+li+1}</span>`:''}${q.right[j]}</button>`}).join('')}</div></div>${done?`<p class="small muted">正确配对：${q.left.map((l,i)=>l+' → '+q.right[i]).join('；')}</p>`:''}`}
   case 'grid':{const v=S_.v||(S_.v={});return `<div class="tablewrap"><table class="ptab qgrid"><thead><tr><th scope="col"></th>${q.cols.map(c=>`<th scope="col">${c[0]}</th>`).join('')}</tr></thead><tbody>${q.rows.map((r,i)=>`<tr><th scope="row"><code>${esc(r)}</code></th>${q.cols.map((c,j)=>{const cur=v[i+':'+j];const ok=done?cur===q.ans[i][j]:null;return `<td><div class="segq">${c[1].map((o,k)=>`<button aria-pressed="${cur===k}" class="${done?(k===q.ans[i][j]?'right':cur===k?'wrong':''):''}" data-act="qzGrid" data-q="${id}" data-c="${i}:${j}" data-v="${k}" ${dis}>${o}</button>`).join('')}</div></td>`}).join('')}</tr>`).join('')}</tbody></table></div>`}
   case 'hot':return `<div class="hswrap">${hsSvg(q,S_.v||[],done)}</div><p class="small muted">点选 ${(S_.v||[]).length} 个${done?' · 绿色＝应选，红色＝多选':''}</p>`;
   case 'crash':return `<div class="crashl">${q.steps.map((s,i)=>`<button class="cgap ${S_.v===i?'on':''} ${done&&i===q.ans?'right':''}" data-act="qzSet" data-q="${id}" data-v="${i}" aria-label="在第 ${i+1} 步之前崩溃" ${dis}>${S_.v===i?'<b class="boom">崩</b>':''}</button><div class="cstep">${i+1}. ${s}</div>`).join('')}<button class="cgap ${S_.v===q.steps.length?'on':''}" data-act="qzSet" data-q="${id}" data-v="${q.steps.length}" aria-label="全部完成后崩溃" ${dis}>${S_.v===q.steps.length?'<b class="boom">崩</b>':''}</button></div>
     ${done?`<div class="cexp">${q.outcomes.map((o,i)=>`<button class="link small ${S_.peek===i?'on':''}" data-act="qzPeek" data-q="${id}" data-v="${i}">位置 ${i+1}</button>`).join(' ')}<p class="small">${q.outcomes[S_.peek!=null?S_.peek:q.ans]}</p><span class="small muted">答完可以挪到其他位置看看会怎样</span></div>`:`<p class="small muted">点两步之间的圆圈，放下「崩」</p>`}`;
   case 'short':{const t=S_.v||'';const hit=q.keys.map(([,re])=>re.test(t));return `<label class="sr-only" for="qs-${id}">你的回答</label><textarea id="qs-${id}" class="kta" rows="3" data-q="${id}" placeholder="用自己的话写，不用背原文" ${dis}>${esc(t)}</textarea><div class="row" style="display:flex;gap:6px;align-items:center;margin-top:6px;flex-wrap:wrap"><button class="btn sm2" data-act="toast" data-msg="原型：按住说话，客户端转写成文字后填进来">${ic('mic',13)}说出来</button>${done?q.keys.map((k,i)=>`<span class="pill2 ${hit[i]?'run':'bad2'}">${hit[i]?'✓':'✗'} ${k[0]}</span>`).join(''):`<span class="small muted">按要点判分：${q.keys.length} 个要点，关键词辅助判断，请自己再核对</span>`}</div>`}}
  return ''}
function qCard(s,id,idx,n){const q=qById(id),st=qst(s,id);const [ty,ti]=QT[q.t];
  if(q.t==='case'){const sub=st.sub;const sid=id+'#'+sub;return `<div class="qcase"><p class="qcaseh">${ic('books',15)} ${q.q}</p><div class="small muted">第 ${sub+1} / ${q.subs.length} 小题</div>${qCard(s,sid,idx,n)}</div>`}
  const hs=q.hints||[];const canHint=QZ.cfg.hint||s.kind!=='comp';
  return `<div class="qcard ${st.done?(st.ok?'ok':'bad'):''}" data-q="${id}" data-s="${s.key}"><div class="qhead"><span class="qtype">${ic(ti,13)} ${ty}</span>${q.n?`<button class="link small" data-act="kmNode" data-id="${q.n}">${nodeName(q.n)||''}</button>`:''}<span class="small muted" style="margin-left:auto">第 ${idx+1} / ${n} 题</span></div>
   ${q.t==='blank'?'':`<p class="qq">${q.q}</p>`}${qBody(q,id,st.draft,st.done)}
   ${st.hints?`<div class="qhints">${hs.slice(0,st.hints).map((h,i)=>`<div class="qhint">${ic('bulb',14)}<span><b>提示 ${i+1}</b> ${h}</span></div>`).join('')}</div>`:''}
   ${st.fb&&!st.done?`<p class="small badc" style="margin:8px 0 0">${st.fb}，再试一次${st.tries>=2?'，或者看提示':''}</p>`:''}
   ${st.done?`<div class="qres ${st.ok?'ok':'bad'}"><b>${st.ok?'答对了':st.gave?'看了答案':'还差一点'}</b>${st.part>0&&st.part<1?` · 得分 ${Math.round(st.part*100)}%`:''}${st.hints?` · 用了 ${st.hints} 个提示`:''}<p>${q.ex}</p>${q.sec!=null&&S.bk.id==='mysql'?`<button class="link small" data-act="qzSrc" data-ch="${q.ch}" data-sec="${q.sec}">${ic('book',13)}回到原文这一节</button>`:''}</div>`:''}
   <div class="qfoot">${st.done?`<button class="btn primary sm2" data-act="qzNext" data-s="${s.key}" data-q="${id}">${idx+1<n||(qById(id.split('#')[0]).t==='case'&&+id.split('#')[1]<qById(id.split('#')[0]).subs.length-1)?'下一题 →':'看结果'}</button>`
     :`${canHint&&hs.length?`<button class="btn sm2" data-act="qzHint" data-s="${s.key}" data-q="${id}" ${st.hints>=hs.length?'disabled':''}>${ic('bulb',13)}${st.hints?'再给一个提示':'不会？给我提示'} <span class="muted">${st.hints}/${hs.length}</span></button>`:''}<button class="btn sm2" data-act="qzGive" data-s="${s.key}" data-q="${id}">看答案</button><button class="btn primary sm2" data-act="qzSubmit" data-s="${s.key}" data-q="${id}">提交</button>`}</div></div>`}
function sessScore(s){const leaf=[];s.ids.forEach(id=>{const q=qById(id);if(q.t==='case')q.subs.forEach((_,i)=>leaf.push(id+'#'+i));else leaf.push(id)});const pts=leaf.map(id=>{const st=s.st[id];if(!st||!st.done)return 0;return st.gave?0:Math.max(0,st.part-.15*st.hints)});return {leaf,pts,score:pts.reduce((a,b)=>a+b,0)/leaf.length}}
function resultHtml(s){const {leaf,pts,score}=sessScore(s);const byN={},byT={},byC={};leaf.forEach((id,i)=>{const q=qById(id),root=qById(id.split('#')[0]);const n=q.n||root.n,t=q.t,c=root.ch;[[byN,n],[byT,t],[byC,c]].forEach(([m,k])=>{m[k]=m[k]||[0,0];m[k][0]+=pts[i];m[k][1]++})});
  const weak=Object.entries(byN).filter(([,v])=>v[0]/v[1]<.7).map(([n])=>n);const pct=Math.round(score*100);
  const bars=(m,lab)=>Object.entries(m).map(([k,v])=>`<div class="rbar"><span>${lab(k)}</span><i><b style="width:${Math.round(v[0]/v[1]*100)}%"></b></i><em>${Math.round(v[0]/v[1]*100)}%</em></div>`).join('');
  return `<div class="qresult"><div class="qrh"><svg viewBox="0 0 80 80" class="ringsc" aria-label="得分 ${pct}%"><circle cx="40" cy="40" r="32" class="rbg"/><circle cx="40" cy="40" r="32" class="rfg ${pct>=80?'good':pct>=60?'mid':'low'}" pathLength="100" stroke-dasharray="${pct} 100" transform="rotate(-90 40 40)"/><text x="40" y="46" text-anchor="middle">${pct}</text></svg>
    <div><b style="font-size:17px">${s.title}：${pct>=80?'通过':pct>=60?'基本掌握':'还要再练'}</b><p class="small muted" style="margin:4px 0">${leaf.length} 题 · 用时 ${Math.max(1,Math.round((Date.now()-s.t0)/60000))} 分钟 · 提示 ${leaf.reduce((n,id)=>n+((s.st[id]||{}).hints||0),0)} 次 · 用了提示的题每个提示扣 15%</p>
    <p class="small" style="margin:0">${pct>=80?'本次考核计入掌握度：通过的知识点记一次「复习」；':'没通过的知识点会排进明天的复习；'}${weak.length?`薄弱：${weak.map(n=>`<button class="link" data-act="kmNode" data-id="${n}">${nodeName(n)}</button>`).join('、')}`:'没有薄弱点'}</p></div></div>
   <div class="rgrid">${s.kind==='comp'?`<div><b class="small">按章</b>${bars(byC,k=>'第 '+(+k+1)+' 章')}</div>`:''}<div><b class="small">按知识点</b>${bars(byN,k=>nodeName(k)||k)}</div><div><b class="small">按题型</b>${bars(byT,k=>QT[k][0])}</div></div>
   <div class="fgact"><button class="btn sm2" data-act="qzRetryWrong" data-s="${s.key}">只重做错题</button><button class="btn sm2" data-act="qzToReview" data-s="${s.key}">错题加入复习</button>${weak.length?`<button class="btn sm2" data-act="qzWeakMap" data-id="${weak[0]}">在知识网里看薄弱点</button>`:''}<button class="btn sm2" data-act="qzAgain" data-s="${s.key}">重新考</button></div></div>`}
function sessHtml(s){if(!s.started)return `<div class="qintro"><b>${s.title}</b><p class="small muted">${s.ids.length} 题 · 约 ${s.ids.length*1.2|0} 分钟 · 题型：${[...new Set(s.ids.map(id=>QT[qById(id).t][0]))].join('、')}</p><p class="small">不会可以要提示，提示分三级：方向 → 关键点 → 展开；每用一个提示，这题扣 15%。答错可以再试一次。</p><button class="btn primary sm2" data-act="qzStart" data-s="${s.key}">开始考核</button></div>`;
  if(s.i>=s.ids.length)return resultHtml(s);
  const dots=s.ids.map((id,i)=>{const st=s.st[id];const q=qById(id);const done=q.t==='case'?q.subs.every((_,k)=>(s.st[id+'#'+k]||{}).done):st&&st.done;const ok=done&&(q.t==='case'?q.subs.every((_,k)=>s.st[id+'#'+k].ok):st.ok);return `<span class="qdot ${i===s.i?'cur':''} ${done?(ok?'ok':'bad'):''}" title="第 ${i+1} 题 · ${QT[q.t][0]}"></span>`}).join('');
  return `<div class="qsess"><div class="qprog">${dots}${s.kind==='comp'&&QZ.cfg.timer?`<span class="small muted" style="margin-left:auto">${ic('clock',13)} 剩余 18:20</span>`:''}</div>${qCard(s,s.ids[s.i],s.i,s.ids.length)}</div>`}
/* 章末：本章考核 */
function chExamHtml(){const b=bookById(S.bk.id);if(!b||b.id!=='mysql'||!CHQ[S.bk.ch])return '';const key='ch:mysql:'+S.bk.ch;const s=QZ.sess[key]||newSess(key,CHQ[S.bk.ch],'第 '+(S.bk.ch+1)+' 章考核','ch');
  return `<div class="qbox"><div class="qboxh"><h2>${ic('medal',18)} 本章考核</h2><button class="link small" data-act="qzCenter">考核中心 →</button></div>${sessHtml(s)}</div>`}
const _book6=PANEL_EXTRA.book;
PANEL_EXTRA.book=()=>{const b=bookById(S.bk.id);if(b&&b.id==='mysql')CONTENT.mysql.forEach(c=>c.quiz=null);let h=_book6();return h.replace('<section class="bend">','<section class="bend">'+chExamHtml())};
/* 考核中心面板 */
PANEL_EXTRA.exam=()=>{const tab=QZ.tab||'ch';const b=bookById('mysql');
  let body='';
  if(tab==='ch'){const key=QZ.chKey;body=key&&QZ.sess[key]?`<button class="link small" data-act="qzBackList">← 全部章节</button>${sessHtml(QZ.sess[key])}`:`<div class="exlist">${CONTENT.mysql.map((c,i)=>{const s=QZ.sess['ch:mysql:'+i];const sc=s&&s.i>=s.ids.length?Math.round(sessScore(s).score*100):null;const qs=CHQ[i]||[];return `<div class="exrow"><span class="tci">${i+1}</span><div style="flex:1;min-width:0"><b>${c.t}</b><div class="small muted">${qs.length} 题 · ${[...new Set(qs.map(id=>QT[QB[id].t][0]))].join('、')}</div></div>${sc!=null?`<span class="pill2 ${sc>=80?'run':'f-open'}">${sc}%</span>`:i===0?'<span class="pill2 run">90% · 12/15</span>':'<span class="small muted">未考</span>'}<button class="btn sm2" data-act="qzOpenCh" data-i="${i}">${sc!=null||i===0?'再考':'开始'}</button></div>`}).join('')}</div>`}
  if(tab==='comp'){const s=QZ.sess['comp:mysql'];const c=QZ.cfg;body=s&&s.started?sessHtml(s):`<div class="exset"><p class="small muted" style="margin:0">跨章出题，按你的薄弱点加权，最后一题是综合案例。通过后，这本书里通过的知识点计一次「面试追问通过」级别的证据。</p>
    <div class="exf"><span>题量</span><div class="seg2">${[8,12,16].map(n=>`<button aria-pressed="${c.count===n}" data-act="qzCfg" data-k="count" data-v="${n}">${n} 题</button>`).join('')}</div></div>
    <div class="exf"><span>计时</span><label class="chk"><input type="checkbox" data-act="qzCfgC" data-k="timer" ${c.timer?'checked':''}> 限时 20 分钟（模拟面试压力）</label></div>
    <div class="exf"><span>提示</span><label class="chk"><input type="checkbox" data-act="qzCfgC" data-k="hint" ${c.hint?'checked':''}> 允许提示（每个扣 15%）</label></div>
    <div class="exf"><span>题型</span><div class="tchips">${Object.entries(QT).filter(([k])=>k!=='case').map(([k,[n]])=>`<button class="tchip nob" aria-pressed="${c.types.has(k)}" data-act="qzType" data-t="${k}">${n}</button>`).join('')}</div></div>
    <div class="exf"><span>范围</span><span class="small">${b.title} · 第 1–5 章 · 薄弱点加权：${['2pc','gap','mvcc'].map(n=>nodeName(n)).join('、')}</span></div>
    <button class="btn primary" data-act="qzComp">${ic('medal',15)}开始综合考核</button></div>`}
  if(tab==='per'){const c=QZ.cfg;const ps=QZ.sess['per:week'];const hist=QZ.hist.filter(h=>h.k==='per').reverse();
    body=ps&&ps.started?sessHtml(ps):`<div class="exset">
     <div class="pcards"><div class="pcard due"><b>本周小测</b><span class="small muted">${c.day} · ${c.len} 分钟 · 6 题</span><span class="small">来自到期的知识点：${['mvcc','back','prefix','2pc'].map(n=>nodeName(n)).join('、')}（跨 MySQL 和 3D 场景图两本）</span><button class="btn primary sm2" data-act="qzPer">现在就做</button></div>
      <div class="pcard"><b>月度综合</b><span class="small muted">1 月 1 日 · 30 分钟 · 15 题 + 案例</span><span class="small">覆盖本月读过的所有章节</span><button class="btn sm2" data-act="qzTab" data-t="comp">提前做</button></div>
      <div class="pcard"><b>考前冲刺</b><span class="small muted">${c.examDate?'目标日 '+c.examDate:'未设置'}</span><span class="small">设一个面试或考试日期，按遗忘曲线排每天的小测</span><label class="sr-only" for="exDate">目标日期</label><input id="exDate" type="date" class="field" value="${c.examDate}" data-act="qzDate"></div></div>
     <div class="exf"><span>频率</span><div class="seg2">${[['day','每天'],['week','每周'],['off','关闭']].map(([k,n])=>`<button aria-pressed="${c.freq===k}" data-act="qzCfg" data-k="freq" data-v="${k}">${n}</button>`).join('')}</div></div>
     <div class="exf"><span>时长</span><div class="seg2">${[5,10,20].map(n=>`<button aria-pressed="${c.len===n}" data-act="qzCfg" data-k="len" data-v="${n}">${n} 分钟</button>`).join('')}</div></div>
     <div class="exf"><span>提醒</span><label class="chk"><input type="checkbox" data-act="qzCfgC" data-k="remind" ${c.remind?'checked':''}> 排进日常工作面，并推送到手机</label></div>
     <div><b class="small">最近的小测</b><svg viewBox="0 0 300 70" class="spark" aria-label="最近小测得分">${hist.map((h,i)=>{const x=20+i*(260/Math.max(1,hist.length-1)),y=60-h.score*50;return `<circle cx="${x}" cy="${y}" r="4"/><text x="${x}" y="${y-8}" text-anchor="middle">${Math.round(h.score*100)}</text><text x="${x}" y="69" text-anchor="middle" class="muted">${h.d}</text>`}).join('')}<polyline points="${hist.map((h,i)=>`${20+i*(260/Math.max(1,hist.length-1))},${60-h.score*50}`).join(' ')}"/></svg></div></div>`}
  if(tab==='log')body=`<table class="ptab"><thead><tr><th scope="col">日期</th><th scope="col">考核</th><th scope="col" class="r">题数</th><th scope="col" class="r">得分</th><th scope="col">薄弱点</th></tr></thead><tbody>${QZ.hist.map(h=>`<tr><td>${h.d}</td><td>${h.t}</td><td class="r num">${h.n}</td><td class="r num">${Math.round(h.score*100)}%</td><td>${h.weak.map(n=>`<button class="link small" data-act="kmNode" data-id="${n}">${nodeName(n)}</button>`).join('、')||'—'}</td></tr>`).join('')}</tbody></table>`;
  return `<div class="pad exam"><div class="rvh"><b style="font-size:18px">${ic('medal',18)} 考核中心</b><span class="small muted">${b.title}</span></div>
   <div class="seg2 extabs" role="tablist">${[['ch','章节考核'],['comp','综合考核'],['per','定期考核'],['log','记录']].map(([k,n])=>`<button role="tab" aria-selected="${tab===k}" aria-pressed="${tab===k}" data-act="qzTab" data-t="${k}">${n}</button>`).join('')}</div>${body}</div>`};
function compIds(){const c=QZ.cfg;const pool=Object.keys(QB).filter(id=>QB[id].t!=='case'&&c.types.has(QB[id].t));const weak=['m3a','m4a','m2a','m3c'];const pick=[...new Set([...weak.filter(id=>pool.includes(id)),...shuffle(pool,11)])].slice(0,c.count-1);return [...pick,'case1']}
/* 事件 */
function curSess(b){const k=b.dataset.s||(b.closest('[data-s]')||{dataset:{}}).dataset.s;return QZ.sess[k]||Object.values(QZ.sess).find(s=>s.ids.includes((b.dataset.q||'').split('#')[0]))}
function rerender(){renderMain()}
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const a=b.dataset.act;if(!a.startsWith('qz'))return;const id=b.dataset.q;let s=curSess(b);const st=s&&id?qst(s,id):null;const q=id?qById(id):null;
  switch(a){
   case 'qzStart':s.started=true;s.t0=Date.now();rerender();break;
   case 'qzSet':{let v=b.dataset.v;v=v==='true'?true:v==='false'?false:+v;if(st.done&&q.t==='crash'){st.draft.peek=v;rerender();break}st.draft.v=v;if(q.t==='tf'&&v===true)st.draft.r=null;rerender();break}
   case 'qzPeek':st.draft.peek=+b.dataset.v;rerender();break;
   case 'qzReason':st.draft.r=+b.dataset.v;rerender();break;
   case 'qzTog':{const v=+b.dataset.v;const arr=st.draft.v||(st.draft.v=[]);const i=arr.indexOf(v);i<0?arr.push(v):arr.splice(i,1);rerender();break}
   case 'qzHot':{const h=b.dataset.h;const sid=b.closest('.qcard').dataset.q;const s2=QZ.sess[b.closest('.qcard').dataset.s];const st2=qst(s2,sid);if(st2.done)break;const arr=st2.draft.v||(st2.draft.v=[]);const i=arr.indexOf(h);i<0?arr.push(h):arr.splice(i,1);rerender();break}
   case 'qzMv':{const v=st.draft.v;const p=+b.dataset.pos,d=+b.dataset.d;[v[p],v[p+d]]=[v[p+d],v[p]];rerender();break}
   case 'qzML':st.draft.pick=+b.dataset.i;rerender();break;
   case 'qzMR':{const j=+b.dataset.j;if(st.draft.pick==null){toast('先点左边的概念');break}const v=st.draft.v;Object.keys(v).forEach(k=>{if(v[k]===j)delete v[k]});v[st.draft.pick]=j;st.draft.pick=null;rerender();break}
   case 'qzGrid':{const v=st.draft.v||(st.draft.v={});v[b.dataset.c]=+b.dataset.v;rerender();break}
   case 'qzHint':st.hints=Math.min((q.hints||[]).length,st.hints+1);rerender();break;
   case 'qzGive':st.done=true;st.gave=true;st.ok=false;st.part=0;if(q.t==='order')st.draft.v=q.items.map((_,i)=>i);rerender();break;
   case 'qzSubmit':{const [p,fb]=grade(q,st.draft);st.tries++;st.part=p;if(p===1||st.tries>=2){st.done=true;st.ok=p===1;st.fb=''}else st.fb=fb||'不对';rerender();break}
   case 'qzNext':{const [root,si]=id.split('#');const rq=QB[root];if(rq.t==='case'&&si!=null&&+si<rq.subs.length-1){qst(s,root).sub=+si+1;rerender();break}s.i++;if(s.i>=s.ids.length)finishSess(s);rerender();break}
   case 'qzRetryWrong':{const wrong=sessScore(s).leaf.filter(x=>!(s.st[x]&&s.st[x].ok)).map(x=>x.split('#')[0]);const ids=[...new Set(wrong)];if(!ids.length){toast('没有错题');break}const ns=newSess(s.key,ids,s.title+'（错题）',s.kind);ns.started=true;rerender();break}
   case 'qzAgain':{const ns=newSess(s.key,s.ids,s.title.replace('（错题）',''),s.kind);ns.started=true;rerender();break}
   case 'qzToReview':toast('错题对应的知识点已排进明天的复习');break;
   case 'qzWeakMap':km().sel=b.dataset.id;openPanel('kmap');render();break;
   case 'qzSrc':openBook('mysql',+b.dataset.ch);setTimeout(()=>document.getElementById('bs-'+b.dataset.sec)?.scrollIntoView({block:'start',behavior:'smooth'}),80);break;
   case 'qzCenter':openPanel('exam');render();break;
   case 'qzTab':QZ.tab=b.dataset.t;QZ.chKey=null;if(S.ws!=='learning')S.ws='learning';openPanel('exam');render();break;
   case 'qzOpenCh':{const i=+b.dataset.i;const key='ch:mysql:'+i;newSess(key,CHQ[i],'第 '+(i+1)+' 章考核','ch').started=true;QZ.chKey=key;rerender();break}
   case 'qzBackList':QZ.chKey=null;rerender();break;
   case 'qzCfg':{const v=b.dataset.v;QZ.cfg[b.dataset.k]=isNaN(+v)?v:+v;rerender();break}
   case 'qzType':{const t=b.dataset.t;QZ.cfg.types.has(t)?QZ.cfg.types.delete(t):QZ.cfg.types.add(t);rerender();break}
   case 'qzComp':newSess('comp:mysql',compIds(),'综合考核','comp');rerender();break;
   case 'qzPer':newSess('per:week',['m2a','m1a','m1c','m3d','m2c','m0b'],'本周小测','per');rerender();break;
  }});
function finishSess(s){const {score}=sessScore(s);const r=sessScore(s);const weak=[];r.leaf.forEach((id,i)=>{const q=qById(id),root=qById(id.split('#')[0]);const n=q.n||root.n;if(r.pts[i]<.7&&!weak.includes(n))weak.push(n)});
  QZ.hist.unshift({k:s.kind,t:s.title,d:'12/18',score,n:r.leaf.length,weak});const prev=S.lc;S.lc='mysql';const x=kx();r.leaf.forEach((id,i)=>{const q=qById(id),root=qById(id.split('#')[0]);const n=q.n||root.n;if(!n||isKnown(n))return;const m=x.mem[n]||(x.mem[n]={S:.8,reps:0,ret:1,due:'今天'});if(r.pts[i]>=.7){m.reps++;m.S=Math.round(m.S*2.2*10)/10;m.due=m.S<1.5?'明天':m.S<4?'3 天后':'1 周后';if(s.kind==='comp'&&!x.intPass.includes(n))x.intPass.push(n)}else{m.due='明天';m.ret=Math.min(m.ret,.85)}});S.lc=prev;
  toast(s.title+'完成：'+Math.round(score*100)+'%')}
document.addEventListener('input',e=>{const t=e.target;if(t.classList.contains('bk-in')){const id=t.dataset.q;const s=QZ.sess[t.closest('.qcard').dataset.s];const st=qst(s,id);(st.draft.v=st.draft.v||[])[+t.dataset.k]=t.value}
  if(t.id&&t.id.startsWith('qs-')){const id=t.dataset.q;const s=QZ.sess[t.closest('.qcard').dataset.s];qst(s,id).draft.v=t.value}});
document.addEventListener('change',e=>{const t=e.target,a=t.dataset&&t.dataset.act;if(a==='qzCfgC'){QZ.cfg[t.dataset.k]=t.checked}if(a==='qzDate'){QZ.cfg.examDate=t.value;renderMain();toast('已按遗忘曲线排好冲刺计划：每天 10 分钟，考前 2 天做一次综合')}});
document.addEventListener('keydown',e=>{const g=e.target.closest&&e.target.closest('.hsv [data-act="qzHot"]');if(g&&(e.key==='Enter'||e.key===' ')){e.preventDefault();g.dispatchEvent(new MouseEvent('click',{bubbles:true}))}});
/* 拖动排序 */
let qzdrag=null;
document.addEventListener('dragstart',e=>{const li=e.target.closest&&e.target.closest('.qorder li');if(!li)return;qzdrag={q:li.dataset.q,pos:+li.dataset.pos,s:li.closest('.qcard').dataset.s};e.dataTransfer.effectAllowed='move';li.classList.add('dragging')});
document.addEventListener('dragover',e=>{const li=e.target.closest&&e.target.closest('.qorder li');if(li&&qzdrag){e.preventDefault();document.querySelectorAll('.qorder li.over').forEach(x=>x.classList.remove('over'));li.classList.add('over')}});
document.addEventListener('drop',e=>{const li=e.target.closest&&e.target.closest('.qorder li');if(!li||!qzdrag)return;e.preventDefault();const s=QZ.sess[qzdrag.s];const v=qst(s,qzdrag.q).draft.v;const [it]=v.splice(qzdrag.pos,1);v.splice(+li.dataset.pos,0,it);qzdrag=null;renderMain()});
document.addEventListener('dragend',()=>{qzdrag=null;document.querySelectorAll('.qorder li.dragging,.qorder li.over').forEach(x=>x.classList.remove('dragging','over'))});
const _ln8=learnNav;learnNav=function(){return _ln8().replace('<button data-act="kmIso">',`<button data-act="qzTab" data-t="per">${ic('medal',15)}<span>本周小测</span><em>6 题</em></button><button data-act="kmIso">`)};

/* ---------- 个人日常：日历、目标、待办、信息库、AI 热点、设备代办、每日汇报 ---------- */
P.trophy='<path d="M8 21h8M12 17v4M7 4h10v5a5 5 0 0 1-10 0z"/><path d="M17 5h3v2a3 3 0 0 1-3 3M7 5H4v2a3 3 0 0 0 3 3"/>';
P.news='<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 8h6M7 12h10M7 16h10"/>';
P.monitor='<rect x="2" y="4" width="20" height="13" rx="2"/><path d="M8 21h8M12 17v4"/>';
P.bolt='<path d="M13 2 4 14h7l-1 8 9-12h-7z"/>';
P.user='<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>';
P.mail='<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>';
P.plug='<path d="M9 2v6M15 2v6M7 8h10v4a5 5 0 0 1-10 0zM12 17v5"/>';
P.cloud='<path d="M7 18a5 5 0 1 1 .9-9.9A6 6 0 0 1 19 10a4 4 0 0 1-1 8z"/>';
P.users='<circle cx="9" cy="8" r="3.5"/><path d="M2 20a7 7 0 0 1 14 0M16 4.5a3.5 3.5 0 0 1 0 7M22 20a7 7 0 0 0-4-6.3"/>';
P.key='<circle cx="7.5" cy="15.5" r="4.5"/><path d="m10.7 12.3 9.8-9.8M17 6l3 3M15 8l2 2"/>';
P.eye='<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>';
P.hand='<path d="M18 11V6a2 2 0 0 0-4 0v5M14 10V4a2 2 0 0 0-4 0v6M10 10.5V6a2 2 0 0 0-4 0v8a8 8 0 0 0 16 0v-3a2 2 0 0 0-4 0"/>';
P.send='<path d="m22 2-7 20-4-9-9-4z"/><path d="M22 2 11 13"/>';
P.flagS='<path d="M5 21V4h11l-2 4 2 4H5"/>';
BOT.wk={n:'办事员',i:'办',c:'teal'};BOT.nw={n:'资讯员',i:'讯',c:'accent'};BOT.pf={n:'档案员',i:'档',c:'gray'};
WS.daily.title=(()=>{const n=new Date();return `${n.getMonth()+1} 月 ${n.getDate()} 日 周${'日一二三四五六'[n.getDay()]}`})();WS.daily.sub='日历 · 目标 · 待办 · 代办';
WS.daily.convs=[{id:'g',name:'日常群聊',st:'日程助手、生活助理、办事员',members:['sc','lf','wk']},{id:'sc',name:'日程助手',st:'17:00 交本周台账'},{id:'wk',name:'办事员',st:'台账填写中 · 等你确认提交',run:true},{id:'nw',name:'资讯员',st:'今日 AI 热点已发 3 个渠道'},{id:'pf',name:'档案员',st:'从聊天里记下 3 条待确认'},{id:'lf',name:'生活助理',st:'购物清单还剩 2 项'}];
MSG.daily.wk=[{by:'wk',t:'16:40',text:'本周台账已经填好 4 行，停在「提交」前等你确认。你可以打开「设备代办」看实时画面。',card:'<button class="ref" data-act="dOpen" data-p="ops">'+ic('monitor',15)+'<span style="flex:1">每周台账 · 在线表格</span><span class="small muted">等你确认</span></button>'}];
MSG.daily.nw=[{by:'nw',t:'08:00',text:'今日 AI 热点 6 条，已发到邮箱、飞书、QQ；微信发送失败，已排队重试。'}];
MSG.daily.pf=[{by:'pf',t:'昨天',text:'你在和研究伙伴聊天时提到「拿到了校级一等奖学金」，我记成一条获奖待你确认。'}];
SUGS.daily=['明天怎么安排','把这周进度写成汇报','帮我准备奖学金材料'];
/* 共享数据 */
const DTODAY=(()=>{const n=new Date();return `${n.getFullYear()}-${String(n.getMonth()+1).padStart(2,'0')}-${String(n.getDate()).padStart(2,'0')}`})();
const pd=x=>{if(x instanceof Date)return new Date(x);const [y,m,d]=x.split('-').map(Number);return new Date(y,m-1,d)};
const D2=(y,m,d)=>`${y}-${String(m).padStart(2,'0')}-${String(d).padStart(2,'0')}`;
const LV2={meet:['会议','--accent'],deadline:['截止','--rose'],remind:['提醒','--amber'],todo:['待办','--teal'],study:['学习','--violet'],life:['生活','--ok']};
S.life={day:DTODAY,view:'month',goal:'g1',todoTab:'today',pf:'award',digest:0,op:'ledger',opMode:'watch',rep:'draft',adding:null};
const EVTS=[{d:'2026-12-18',t:'14:00',e:'15:00',title:'组会',k:'meet',by:'sc'},{d:'2026-12-18',t:'15:30',e:'15:45',title:'今日复习 12 张',k:'study',by:'co'},{d:'2026-12-18',t:'17:00',title:'交本周台账',k:'deadline',by:'wk'},{d:'2026-12-18',t:'21:00',title:'每日汇报',k:'remind',by:'sc'},
 {d:'2026-12-19',t:'10:00',e:'12:00',title:'实验室开放日值班',k:'meet',by:'me'},{d:'2026-12-20',t:'20:00',title:'本周小测 6 题',k:'study',by:'co'},{d:'2026-12-21',t:'09:00',title:'奖学金材料截止',k:'deadline',by:'pf'},{d:'2026-12-22',t:'14:00',e:'16:00',title:'论文讨论',k:'meet',by:'rp'},
 {d:'2026-12-23',t:'19:00',title:'健身',k:'life',by:'lf'},{d:'2026-12-24',t:'18:00',title:'和家人吃饭',k:'life',by:'me'},{d:'2026-12-26',t:'10:00',title:'里程碑：edge-pool 消融做完',k:'deadline',by:'ex'},{d:'2026-12-31',t:'23:59',title:'年度复盘',k:'remind',by:'sc'},
 {d:'2026-12-15',t:'14:00',e:'15:00',title:'组会',k:'meet',by:'sc'},{d:'2026-12-11',t:'17:00',title:'交本周台账',k:'deadline',by:'wk'},{d:'2026-12-08',t:'14:00',e:'15:00',title:'组会',k:'meet',by:'sc'},{d:'2027-01-04',t:'09:00',title:'CVPR 补充实验截止',k:'deadline',by:'ex'}];
const MARKS={'2026-12-21':['截止','--rose'],'2026-12-24':['平安夜','--ok'],'2026-12-31':['复盘','--amber'],'2026-12-12':['考试','--violet']};
const GOALS=[{id:'g1',title:'2027 年秋招拿到大模型方向研究岗 offer',why:'想做长期的多模态研究，需要工业界算力',due:'2027-09-30',color:'#3b5bdb',
  ms:[{t:'完成 3DSSG 长尾论文并投稿',due:'2027-01-04',p:.72,st:'run',links:['研究 · edge-pool-v2','实验 34/50 轮']},{t:'刷完 MySQL / 网络 / 操作系统八股',due:'2027-03-01',p:.35,st:'run',links:['学习 · MySQL 索引与事务 L1','本周小测 80%']},{t:'准备 2 个可讲的项目',due:'2027-04-30',p:.1,st:'todo',links:['信息库 · 项目 2 条']},{t:'投递 20 家、拿到 3 个面试',due:'2027-08-15',p:0,st:'todo',links:[]}],
  kr:[['论文投稿','0/1'],['八股考核通过（L2+）','14/60 个知识点'],['刷题','86/200']]},
 {id:'g2',title:'今年把身体养好',why:'久坐、睡太晚',due:'2026-12-31',color:'#2f9e44',ms:[{t:'每周运动 3 次',due:'2026-12-31',p:.6,st:'run',links:['日历 · 健身 8 次']},{t:'12 点前睡',due:'2026-12-31',p:.45,st:'run',links:['睡眠记录（手机）']}],kr:[['本月运动','8/12 次'],['体重','−2.1 kg']]}];
const TODOS=[{id:1,t:'把 edge-pool-v2 第 34 轮结果整理进周报',due:'今天',pri:1,goal:'g1',src:'和研究伙伴的对话 · 12/17',done:false},{id:2,t:'交本周台账（办事员已填好，等你确认）',due:'今天 17:00',pri:1,src:'每周定时 · 办事员',done:false},{id:3,t:'奖学金申请：补一份导师推荐信',due:'12/21',pri:1,goal:'g1',src:'档案员从聊天记下',done:false,pending:true},
 {id:4,t:'买洗衣液、牛奶',due:'今天',pri:3,src:'生活助理',done:false},{id:5,t:'回复师兄关于数据集的邮件',due:'明天',pri:2,src:'邮件 · 资讯员提取',done:false,pending:true},{id:6,t:'复习「回表」「最左前缀」',due:'今天 15:30',pri:2,goal:'g1',src:'学习 · 到期复习',done:false},{id:7,t:'订周末回家的票',due:'12/20',pri:2,src:'和日程助手的对话 · 12/16',done:true}];
/* 日历 */
function monthGrid(y,m){const first=new Date(y,m-1,1);const start=(first.getDay()+6)%7;const days=new Date(y,m,0).getDate();const cells=[];for(let i=0;i<start;i++){const d=new Date(y,m-1,1-start+i);cells.push([d.getFullYear(),d.getMonth()+1,d.getDate(),true])}for(let d=1;d<=days;d++)cells.push([y,m,d,false]);while(cells.length%7){const l=cells[cells.length-1];const d=new Date(l[0],l[1]-1,l[2]+1);cells.push([d.getFullYear(),d.getMonth()+1,d.getDate(),true])}return cells}
function dayPanel(d){const ev=EVTS.filter(e=>e.d===d).sort((a,b)=>a.t.localeCompare(b.t));const mk=MARKS[d];const dt=pd(d);
  return `<aside class="dayp"><div class="row"><b style="font-size:16px">${dt.getMonth()+1} 月 ${dt.getDate()} 日 · 周${'日一二三四五六'[dt.getDay()]}</b>${d===DTODAY?'<span class="pill2 queue">今天</span>':''}${mk?`<span class="pill2" style="color:var(${mk[1]})">${ic('flagS',12)} ${mk[0]}</span>`:''}</div>
   <ul class="evl">${ev.map(e=>`<li style="--ec:var(${LV2[e.k][1]})"><span class="num t">${e.t}${e.e?'–'+e.e:''}</span><span style="flex:1">${esc(e.title)}</span>${e.by!=='me'?`<span class="small muted">${BOT[e.by]?BOT[e.by].n:''}</span>`:''}</li>`).join('')||'<li class="muted small">这天没有安排</li>'}</ul>
   <form class="qadd" data-day="${d}"><label class="sr-only" for="qaIn">添加日程或待办</label><input id="qaIn" class="field" placeholder="说一句：下午 3 点提醒我交台账 / 周五前写完周报" autocomplete="off"><button class="btn primary sm2" type="submit">添加</button></form>
   <div class="qbtns"><span class="small muted">标记这天</span>${[['重要','--rose'],['考试','--violet'],['出差','--accent'],['休息','--ok'],['生日','--amber']].map(([n,c])=>`<button class="tchip nob" style="--ec:var(${c})" aria-pressed="${!!mk&&mk[0]===n}" data-act="dMark" data-d="${d}" data-n="${n}" data-c="${c}">${n}</button>`).join('')}</div>
   ${TODOS.filter(t=>!t.done&&(d===DTODAY?/今天/.test(t.due):false)).length?`<b class="small">这天的待办</b><ul class="tdl sm">${TODOS.filter(t=>!t.done&&/今天/.test(t.due)).map(todoLi).join('')}</ul>`:''}</aside>`}
PANEL_EXTRA.cal=()=>{const L=S.life;const [y,m]=L.day.split('-').map(Number);const head=`<div class="calh"><div class="seg2">${[['month','月'],['week','周']].map(([k,n])=>`<button aria-pressed="${L.view===k}" data-act="dView" data-v="${k}">${n}</button>`).join('')}</div><button class="iconbtn sm" data-act="dShift" data-d="-1" aria-label="上一个">‹</button><b>${y} 年 ${m} 月${L.view==='week'?' · 第 '+Math.ceil(+L.day.slice(8)/7+0.01)+' 周':''}</b><button class="iconbtn sm" data-act="dShift" data-d="1" aria-label="下一个">›</button><button class="btn sm2" data-act="dToday">今天</button><button class="btn sm2" data-act="dSync" title="订阅到手机日历 / 导入 .ics">同步</button><span class="callg">${Object.entries(LV2).map(([k,[n,c]])=>`<span><i style="background:var(${c})"></i>${n}</span>`).join('')}</span></div>`;
  let grid='';
  if(L.view==='month'){grid=`<div class="mgrid">${'一二三四五六日'.split('').map(w=>`<div class="wd">周${w}</div>`).join('')}${monthGrid(y,m).map(([yy,mm,dd,out])=>{const d=D2(yy,mm,dd);const ev=EVTS.filter(e=>e.d===d);const mk=MARKS[d];return `<button class="mc${out?' out':''}${d===DTODAY?' today':''}${d===L.day?' sel':''}" data-act="dDay" data-d="${d}" aria-label="${mm} 月 ${dd} 日，${ev.length} 项"><span class="mcn">${dd}</span>${mk?`<span class="mk" style="background:var(${mk[1]})">${mk[0]}</span>`:''}${ev.slice(0,3).map(e=>`<span class="me" style="--ec:var(${LV2[e.k][1]})">${e.t.slice(0,5)} ${esc(e.title)}</span>`).join('')}${ev.length>3?`<span class="small muted">+${ev.length-3}</span>`:''}</button>`}).join('')}</div>`}
  else{const base=pd(L.day);const mon=pd(base);mon.setDate(base.getDate()-((base.getDay()+6)%7));const days=[...Array(7)].map((_,i)=>{const x=new Date(mon);x.setDate(mon.getDate()+i);return D2(x.getFullYear(),x.getMonth()+1,x.getDate())});const H=[8,9,10,11,12,13,14,15,16,17,18,19,20,21,22];
    grid=`<div class="wgrid"><div style="grid-column:1;grid-row:1"></div>${days.map((d,di)=>`<button style="grid-column:${di+2}" class="wh${d===DTODAY?' today':''}${d===L.day?' sel':''}" data-act="dDay" data-d="${d}">周${'日一二三四五六'[pd(d).getDay()]}<b>${+d.slice(8)}</b>${MARKS[d]?`<span class="mk" style="background:var(${MARKS[d][1]})">${MARKS[d][0]}</span>`:''}</button>`).join('')}
     ${H.map((h,hi)=>`<div class="wt num" style="grid-column:1;grid-row:${hi+2}">${h}:00</div>${days.map((d,di)=>`<button class="ws2" style="grid-column:${di+2};grid-row:${hi+2}" data-act="dSlot" data-d="${d}" data-h="${h}" aria-label="${d} ${h} 点添加"></button>`).join('')}`).join('')}
     ${days.map((d,i)=>EVTS.filter(e=>e.d===d).map(e=>{const s=+e.t.slice(0,2)+(+e.t.slice(3))/60,en=e.e?+e.e.slice(0,2)+(+e.e.slice(3))/60:s+.5;if(s<8||s>22.5)return '';return `<div class="wev" style="grid-column:${i+2};grid-row:${Math.floor(s-8)+2}/span ${Math.max(1,Math.ceil(en-s))};--ec:var(${LV2[e.k][1]});margin-top:${((s%1)*44).toFixed(0)}px"><b>${e.t}</b> ${esc(e.title)}</div>`}).join('')).join('')}</div>`}
  return `<div class="pad cal2">${head}<div class="calb">${grid}${dayPanel(L.day)}</div></div>`};
/* 目标 */
PANEL_EXTRA.goals=()=>{const g=GOALS.find(x=>x.id===S.life.goal)||GOALS[0];const p=g.ms.reduce((s,m)=>s+m.p,0)/g.ms.length;const days=Math.round((pd(g.due)-pd(DTODAY))/864e5);
  return `<div class="pad goals"><div class="goaltabs">${GOALS.map(x=>{const pp=x.ms.reduce((s,m)=>s+m.p,0)/x.ms.length;return `<button class="goaltab" aria-pressed="${x.id===g.id}" data-act="gSel" data-id="${x.id}"><svg viewBox="0 0 36 36" width="34" height="34"><circle cx="18" cy="18" r="15" fill="none" stroke="var(--line)" stroke-width="4"/><circle cx="18" cy="18" r="15" fill="none" stroke="${x.color}" stroke-width="4" pathLength="100" stroke-dasharray="${Math.round(pp*100)} 100" transform="rotate(-90 18 18)" stroke-linecap="round"/></svg><span><b>${esc(x.title)}</b><small class="muted">${Math.round(pp*100)}% · 截止 ${x.due}</small></span></button>`}).join('')}<button class="goaltab add" data-act="gAdd">${ic('plus',15)}新目标</button></div>
   <div class="ghero" style="--gc:${g.color}"><div><span class="small muted">终极目标</span><h2>${esc(g.title)}</h2><p class="small muted" style="margin:0">为什么：${esc(g.why)}</p></div><div class="gstat"><b class="num">${Math.round(p*100)}%</b><span class="small muted">还有 ${days} 天</span></div></div>
   <div class="gkr">${g.kr.map(([n,v])=>`<div><span class="small muted">${n}</span><b class="num">${v}</b></div>`).join('')}</div>
   <h3 class="gh">里程碑</h3><ol class="mgst">${g.ms.map((m,i)=>{const late=m.st==='run'&&m.p<(1-(pd(m.due)-pd(DTODAY))/(864e5*60));return `<li class="${m.st}"><span class="mdot">${m.p>=1?ic('check',12,2):i+1}</span><div class="mbody"><div class="row"><b data-act="gMsEdit" data-i="${i}" style="cursor:pointer">${esc(m.t)}</b><span class="small muted">截止 ${m.due}</span>${late?'<span class="pill2 bad2">进度落后</span>':''}</div><div class="bar"><i style="width:${Math.round(m.p*100)}%;background:${g.color}"></i></div><div class="mlinks">${m.links.map(l=>`<span class="pill2">${esc(l)}</span>`).join('')}<button class="link small" data-act="gSplit" data-i="${i}">拆成待办</button></div></div></li>`}).join('')}<li class="add"><button class="link" data-act="gMs">${ic('plus',13)}加一个里程碑</button></li></ol>
   <div class="kfollow">${ic('wand',14)}<span style="flex:1">${goalAdvice(g)}</span><button class="btn sm2" data-act="gPlan">排进日历</button></div>
   <h3 class="gh">每周检查</h3><div class="wchk"><label class="sr-only" for="wkIn">这周推进了什么</label><textarea id="wkIn" class="kta" rows="2" placeholder="这周推进了什么、卡在哪（日程助手会根据日历和各工作面自动起草）">${esc(weekText())}</textarea><button class="btn sm2" data-act="gWeek">记录</button></div></div>`};
/* 待办 */
function todoLi(t){return `<li class="${t.done?'done':''} p${t.pri}"><button class="tchk" data-act="tDone" data-id="${t.id}" aria-pressed="${t.done}" aria-label="完成">${t.done?ic('check',12,2):''}</button><span class="tt"><span>${esc(t.t)}</span><small class="muted">${t.due} · ${esc(t.src)}${t.goal?' · 目标：'+esc(GOALS.find(g=>g.id===t.goal).title.slice(0,10))+'…':''}</small></span>${t.pending?`<span class="tpend"><button class="btn sm2" data-act="tOk" data-id="${t.id}">是这样</button><button class="iconbtn sm" data-act="tDel" data-id="${t.id}" aria-label="不是">${ic('x',12)}</button></span>`:''}</li>`}
PANEL_EXTRA.todo=()=>{const tab=S.life.todoTab;const f={today:t=>!t.done&&/今天/.test(t.due)&&!t.pending,soon:t=>!t.done&&!/今天/.test(t.due)&&!t.pending,inbox:t=>t.pending,done:t=>t.done}[tab];
  return `<div class="pad todo2"><form class="qadd" data-day="todo"><label class="sr-only" for="tdIn">新待办</label><input id="tdIn" class="field" placeholder="加一条待办，可以说时间：明天下午提醒我…" autocomplete="off"><button class="btn primary sm2" type="submit">添加</button></form>
   <div class="seg2">${[['today','今天'],['soon','即将'],['inbox','Bot 记下的'],['done','已完成']].map(([k,n])=>`<button aria-pressed="${tab===k}" data-act="tTab" data-t="${k}">${n} <span class="muted">${TODOS.filter({today:t=>!t.done&&/今天/.test(t.due)&&!t.pending,soon:t=>!t.done&&!/今天/.test(t.due)&&!t.pending,inbox:t=>t.pending,done:t=>t.done}[k]).length}</span></button>`).join('')}</div>
   ${tab==='inbox'?'<p class="small muted" style="margin:0">Bot 从聊天、邮件里记下的待办，你确认后才会进入清单和日历。</p>':''}
   <ul class="tdl">${TODOS.filter(f).sort((a,b)=>a.pri-b.pri).map(todoLi).join('')||'<li class="muted small">没有</li>'}</ul></div>`};
/* 个人信息库 */
const PF={basic:['基本信息','user',[['姓名','EFFAF',''],['学校 / 专业','某大学 · 计算机科学与技术 · 硕士二年级',''],['研究方向','3D 场景图生成、长尾关系识别',''],['联系方式','（只在生成文档时使用）','私密']]],
 edu:['教育经历','cap',[['2025.09 – 至今','某大学 硕士 · 计算机科学与技术 · GPA 3.8/4.0','成绩单 · 资料库'],['2021.09 – 2025.06','某大学 本科 · 软件工程 · 排名 5/120','']]],
 award:['获奖与荣誉','trophy',[['2026.11','校级一等奖学金','档案员从聊天记下 · 12/17','pending'],['2026.05','全国大学生数学建模竞赛 省一等奖','证书 · 资料库'],['2025.12','国家励志奖学金','']]],
 proj:['项目与论文','flask',[['2026 –','Edge-Aware 长尾场景图预测（一作，在投）','研究 · 3DSSG'],['2025','Mantle：个人 AI 工作台（主要开发者）','代码仓库'],['2024','基于 GNN 的推荐系统（课程项目）','']]],
 skill:['技能','code',[['编程','Python、PyTorch、TypeScript、SQL',''],['语言','英语 CET-6 586','证书 · 资料库'],['其他','LaTeX、Docker','']]],
 exp:['实践与经历','briefcase',[['2026.07 – 2026.09','某实验室 研究实习生','档案员从聊天记下 · 12/10','pending'],['2025','校学生会 技术部部长','']]]};
P.briefcase='<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 13h18"/>';
PANEL_EXTRA.profile=()=>{const cur=S.life.pf;const [n,icn,rows]=PF[cur];const pend=Object.values(PF).reduce((a,v)=>a+v[2].filter(r=>r[3]==='pending').length,0);
  return `<div class="pad pfl"><div class="pfh"><div><h2 style="margin:0">个人信息库</h2><p class="small muted" style="margin:2px 0 0">Bot 从日常聊天里记下你的经历和成就，你确认后入库。接入的 Bot 按权限读取，写简历、申请材料时直接引用。</p></div><button class="btn primary" data-act="pfGen">${ic('wand',15)}用它生成文档</button></div>
   ${INBOX.some(i=>i.kind==='coll')?`<div class="kfollow">${ic('bell',14)}<span style="flex:1">档案员从聊天里记下 ${pend} 条，等你确认</span><button class="btn sm2" data-act="pfPend">去看</button></div>`:''}
   <div class="pfb"><nav class="pfnav">${Object.entries(PF).map(([k,[nn,ii,rr]])=>`<button aria-pressed="${k===cur}" data-act="pfCat" data-k="${k}">${ic(ii,15)}<span style="flex:1">${nn}</span><span class="muted small">${rr.length}</span>${rr.some(r=>r[3]==='pending')?'<i class="dotp"></i>':''}</button>`).join('')}<button data-act="toast" data-msg="原型：新建分类，如证书、志愿、发表">${ic('plus',15)}<span>新分类</span></button></nav>
    <div class="pfc"><div class="row"><b>${n}</b><span class="small muted">谁能读：</span><select class="field" style="width:auto;height:30px" aria-label="谁能读"><option>所有接入的 Bot</option><option ${cur==='basic'?'selected':''}>只有档案员和写作时</option><option>只有我</option></select></div>
     <ul class="pfrows">${rows.map((r,i)=>`<li class="${r[3]==='pending'?'pend':''}"><span class="pfd num">${esc(r[0])}</span><span style="flex:1"><b>${esc(r[1])}</b>${r[2]?`<small class="muted">${r[2]==='私密'?ic('key',11)+' 私密，不发给模型':esc(r[2])}</small>`:''}</span>${r[3]==='pending'?`<span class="tpend"><button class="btn sm2" data-act="pfOk" data-k="${cur}" data-i="${i}">确认入库</button><button class="btn sm2" data-act="toast" data-msg="原型：编辑后入库">改一下</button><button class="iconbtn sm" data-act="pfNo" data-k="${cur}" data-i="${i}" aria-label="不对">${ic('x',12)}</button></span>`:`<button class="iconbtn sm" data-act="toast" data-msg="原型：编辑这条" aria-label="编辑">${ic('pen',13)}</button>`}</li>`).join('')}</ul>
     <button class="link small" data-act="toast" data-msg="原型：手动添加一条，可附证明材料">${ic('plus',12)}手动添加</button>
     <p class="small muted">来源：和 Bot 的聊天（自动识别「拿到了」「获得」「入选」等）、上传的证书和成绩单（识别后入库）、你手动填写。每条都能看到来源，删除后 Bot 不再引用。</p></div></div></div>`};
function pfGenModal(){document.getElementById('pfgen')?.remove();const d=document.createElement('div');d.id='pfgen';d.className='lmodal';const t=S.life.pfT||'resume';
  const tpl={resume:['简历（中文，一页）',['basic','edu','award','proj','skill']],schol:['国家奖学金申请表 · 个人事迹',['edu','award','proj']],ps:['研究生 / 博士申请 个人陈述',['proj','edu','exp']],list:['获奖清单（按时间）',['award']]};
  const [tn,cats]=tpl[t];const used=cats.flatMap(c=>PF[c][2].filter(r=>r[3]!=='pending').map(r=>[c,r]));
  d.innerHTML=`<div class="lmbox" style="max-width:860px"><div class="lmh"><h3>用信息库生成文档</h3><button class="iconbtn sm" data-act="pfgClose" aria-label="关闭">${ic('x',16)}</button></div>
   <div class="seg2">${Object.entries(tpl).map(([k,[nn]])=>`<button aria-pressed="${k===t}" data-act="pfT" data-t="${k}">${nn}</button>`).join('')}</div>
   <div class="pfgen"><div><b class="small">用到的条目 ${used.length}（取消勾选就不用）</b><ul class="pfuse">${used.map(([c,r])=>`<li><label class="chk"><input type="checkbox" checked> ${esc(r[1])}</label><small class="muted">${PF[c][0]}</small></li>`).join('')}</ul><p class="small muted">待确认的条目不会被用。私密字段只在你本机导出时填入。</p></div>
    <div class="pfprev"><b>${tn}</b>${t==='schol'?`<p>本人在硕士阶段 GPA 3.8/4.0<sup class="cite">1</sup>，聚焦 3D 场景图中的长尾关系识别。作为一作完成的 Edge-Aware 方法在尾部谓词 mR@50 上较基线提升 4.43<sup class="cite">2</sup>，论文已投稿。曾获全国大学生数学建模竞赛省一等奖<sup class="cite">3</sup>、国家励志奖学金<sup class="cite">4</sup>……</p>`:`<p><b>教育</b> 某大学 硕士 · 计算机科学与技术（2025–）GPA 3.8/4.0<sup class="cite">1</sup></p><p><b>论文</b> Edge-Aware 长尾场景图预测，一作，在投<sup class="cite">2</sup></p><p><b>荣誉</b> 数学建模省一等奖（2026）<sup class="cite">3</sup>；国家励志奖学金（2025）<sup class="cite">4</sup></p>`}<p class="small muted">每句的上标对应信息库里的一条；没有依据的内容不会写进去。</p></div></div>
   <div class="impbtns"><button class="btn sm2" data-act="toast" data-msg="原型：导出 Word / PDF">导出</button><button class="btn primary sm2" data-act="pfgSave">存到资料库并在文档中打开</button></div></div>`;document.body.appendChild(d)}
/* AI 热点 */
const DIG=[{t:'开源多模态模型发布：在 3D 理解基准上提升明显',why:'和你的 3DSSG 研究相关：可能可以作为点云 + 图像编码器的新基线',src:'arXiv · 机构博客',tag:'研究相关'},{t:'某框架发布长上下文推理优化，吞吐提升约 2 倍',why:'实验室推理服务可参考；你的 GPU 排队时间可能下降',src:'GitHub Release',tag:'工具'},{t:'大模型岗位秋招提前批开启，多家要求有顶会论文或开源项目',why:'对应你的目标「秋招拿到研究岗」：项目准备的里程碑可提前',src:'招聘公告汇总',tag:'和目标相关'},{t:'新的长尾关系识别数据集发布',why:'可用于你论文的补充实验（截止 1/4）',src:'arXiv',tag:'研究相关'},{t:'Agent 框架支持 MCP 远程浏览器控制',why:'Mantle 的设备代办可以接入同类连接器',src:'官方文档',tag:'工具'},{t:'AI 安全：提示注入攻击的新案例分析',why:'导入网页资料时注意不可信内容',src:'安全博客',tag:'安全'}];
PANEL_EXTRA.digest=()=>`<div class="pad digest"><div class="pfh"><div><h2 style="margin:0">AI 热点 · 12 月 18 日</h2><p class="small muted" style="margin:2px 0 0">资讯员每天 08:00 汇总，按你的研究、学习和目标排序；每条写明和你有什么关系。</p></div><button class="btn sm2" data-act="mOpen" data-s="channels">${ic('send',14)}通道设置</button></div>
  <div class="dlv">${[['邮箱','ok','08:00'],['飞书','ok','08:00'],['QQ','ok','08:01'],['微信','bad','发送失败 · 10:00 重试'],['手机推送','off','未订阅']].map(([n,s,t])=>`<span class="dl ${s}">${s==='ok'?ic('check',12,2):s==='bad'?'!':'–'} ${n} <small class="muted">${t}</small></span>`).join('')}</div>
  <ol class="dg">${DIG.map((x,i)=>`<li><span class="pill2 ${x.tag==='研究相关'?'queue':x.tag==='和目标相关'?'f-open':''}">${x.tag}</span><b>${x.t}</b><span class="small">${ic('target',12)} ${x.why}</span><span class="small muted">${x.src} · <button class="link small" data-act="toast" data-msg="原型：打开原文（经网关抓取，按不可信内容展示）">原文</button> · <button class="link small" data-act="toast" data-msg="已加入研究库「待读」">存到研究库</button> · <button class="link small" data-act="toast" data-msg="以后少推这类">不感兴趣</button></span></li>`).join('')}</ol>
  <details class="dset"><summary><b>订阅设置</b></summary><div class="exf"><span>主题</span><div class="tchips">${['多模态','3D 视觉','大模型推理','Agent','求职','安全'].map((t,i)=>`<button class="tchip nob" aria-pressed="${i<5}">${t}</button>`).join('')}</div></div><div class="exf"><span>时间</span><span>每天 08:00，最多 6 条；周日给一周精选</span></div><div class="exf"><span>来源</span><span class="small">arXiv、GitHub、官方博客、你订阅的 RSS；不抓需要登录的页面</span></div></details></div>`;
/* 设备代办 */
const OPS=[{id:'ledger',title:'每周台账（在线表格）',dev:'实验室工作站 · Chrome（已登录）',sched:'每周五 16:30',st:'wait',steps:[['打开团队在线表格「2026 秋 · 每周台账」','done'],['定位到第 16 周（12/14–12/18）的空行','done'],['从实验记录和日历汇总本周工作，填 4 行','done'],['检查格式、截图留档','done'],['点击「提交 / 通知负责人」','wait']],
  rows:[['12/14','整理 edge-pool-v2 实验记录','4 h'],['12/15','组会汇报长尾结果','2 h'],['12/16','消融实验设计与排队','3 h'],['12/17','论文 §3 修改','5 h']]},
 {id:'reimb',title:'报销单填写（财务系统）',dev:'我的笔记本 · Edge（已登录）',sched:'手动',st:'idle',steps:[['打开财务系统报销页','todo'],['上传发票（资料库 · 发票 3 张）','todo'],['填写事由与金额','todo'],['提交前停下等你确认','todo']]},
 {id:'grade',title:'查本学期成绩并存档',dev:'我的笔记本 · Chrome',sched:'1 月 10 日起每天',st:'idle',steps:[['登录教务系统（已保存会话）','todo'],['导出成绩单 PDF','todo'],['存到资料库并更新个人信息库','todo']]}];
let opCursor=0;
PANEL_EXTRA.ops=()=>{const o=OPS.find(x=>x.id===S.life.op);const mode=S.life.opMode;
  return `<div class="pad opsw"><div class="ops"><div class="opl">${OPS.map(x=>`<button class="opi" aria-pressed="${x.id===o.id}" data-act="opSel" data-id="${x.id}">${ic('monitor',15)}<span style="flex:1;min-width:0"><b>${x.title}</b><small class="muted">${x.dev} · ${x.sched}</small></span><span class="pill2 ${x.st==='wait'?'f-open':x.st==='run'?'queue':''}">${x.st==='wait'?'等你确认':x.st==='run'?'进行中':'未开始'}</span></button>`).join('')}<button class="opi add" data-act="toast" data-msg="原型：新建代办：用一句话描述，选设备和浏览器，办事员先给步骤计划，你确认后才执行">${ic('plus',15)}新建代办</button></div>
   <div class="opd"><div class="row"><b style="font-size:16px">${o.title}</b><span class="small muted">${ic('monitor',12)} ${o.dev}</span><span style="margin-left:auto" class="seg2">${[['auto','无人值守'],['watch','看着做'],['step','每步确认']].map(([k,n])=>`<button aria-pressed="${mode===k}" data-act="opMode" data-m="${k}">${n}</button>`).join('')}</span></div>
    <div class="opgrid"><div class="live"><div class="livebar"><span class="dotr"></span><span class="small">${mode==='auto'?'无人值守：只在敏感操作前停下':'实时画面 · 实验室工作站'}</span><span class="small muted" style="margin-left:auto">延迟 120 ms</span>${mode!=='auto'?`<button class="btn sm2" data-act="opTake">${ic('hand',13)}${S.life.taken?'交还给办事员':'我来接管'}</button>`:''}</div>
      ${mode==='auto'?`<div class="liveoff">${ic('eye',22)}<p>不看实时画面。每一步都会截图留档，敏感操作（提交、发送、付款、删除）前一定停下等你确认。</p><button class="btn sm2" data-act="opMode" data-m="watch">临时看一下</button></div>`:`<div class="browser"><div class="bchrome"><span class="bdots"><i></i><i></i><i></i></span><span class="burl">${ic('key',11)} 在线文档 · 2026 秋 · 每周台账</span></div>
       <div class="sheet"><div class="srow h"><span>日期</span><span>工作内容</span><span>时长</span><span>备注</span></div>${o.id==='ledger'?o.rows.map((r,i)=>`<div class="srow new"><span>${r[0]}</span><span>${r[1]}</span><span>${r[2]}</span><span></span></div>`).join(''):''}<div class="srow"><span></span><span></span><span></span><span></span></div>
        <button class="sbtn ${o.id==='ledger'&&o.st==='wait'?'hl':''}">提交 / 通知负责人</button>${S.life.taken?'':`<span class="cursor" style="left:${o.st==='wait'?72:40}%;top:${o.st==='wait'?86:44}%"></span>`}</div></div>`}</div>
     <div class="steps2"><b class="small">步骤计划</b><ol>${o.steps.map(([t,s])=>`<li class="${s}"><span class="sdot">${s==='done'?ic('check',11,2):s==='wait'?'!':''}</span>${t}${s==='wait'?`<div class="fgact"><button class="btn primary sm2" data-act="opOk">确认，提交</button><button class="btn sm2" data-act="opNo">先不提交</button></div><p class="small muted" style="margin:4px 0 0">敏感操作：提交后会通知表格负责人，无法撤回</p>`:''}</li>`).join('')}</ol>
      <b class="small">留档</b><div class="shots">${o.steps.filter(s=>s[1]==='done').map((s,i)=>`<button class="shot" data-act="toast" data-msg="原型：打开第 ${i+1} 步截图（存在资料库，保留 30 天）"><span>${i+1}</span></button>`).join('')||'<span class="small muted">还没有</span>'}</div>
      <p class="small muted">办事员只在这台设备的这个浏览器配置里操作，只能访问你允许的网站；登录信息不离开设备。每次运行都记进审计，结果写进每日汇报。</p></div></div></div></div>`};
/* 每日汇报 */
PANEL_EXTRA.dreport=()=>`<div class="pad rep"><div class="pfh"><div><h2 style="margin:0">每日汇报 · 12 月 18 日</h2><p class="small muted" style="margin:2px 0 0">今天有 Bot 代办或工作操作，21:00 自动生成，先给你看，确认后再发。</p></div><span class="pill2 f-open">草稿 · 21:00 发送</span></div>
  <div class="repdoc" contenteditable="true" aria-label="汇报正文，可直接修改">
   <h3>完成</h3><ul><li>edge-pool-v2 跑到第 34 轮，mR@50 26.47（比基线 +2.48）<span class="src">实验</span></li><li>组会汇报长尾结果，收到 2 条修改意见<span class="src">日历 · 对话</span></li><li>MySQL 第 1 章考核 90%，「B+ 树索引」升到 L1<span class="src">学习</span></li></ul>
   <h3>Bot 代办</h3><ul><li>办事员填好本周台账 4 行，等你确认提交（截图 4 张）<span class="src">设备代办</span></li><li>资讯员发出今日 AI 热点 6 条（微信失败已重试）<span class="src">通道</span></li><li>档案员记下 2 条获奖 / 经历待确认<span class="src">信息库</span></li></ul>
   <h3>明天</h3><ul><li>10:00–12:00 实验室开放日值班</li><li>消融实验排进队列（GPU 2 空闲后）</li><li>补导师推荐信（奖学金 12/21 截止）</li></ul>
   <h3>需要你处理</h3><ul><li>台账提交确认 · 2 条待办待确认 · 3 条信息库待确认</li></ul></div>
  <div class="row" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><span class="small muted">发到</span>${['邮箱','飞书','自己（不外发）'].map((n,i)=>`<label class="chk"><input type="checkbox" ${i<2?'checked':''}> ${n}</label>`).join('')}<span style="margin-left:auto;display:flex;gap:6px"><button class="btn sm2" data-act="toast" data-msg="原型：按周汇总成周报">生成周报</button><button class="btn primary sm2" data-act="toast" data-msg="已发送到邮箱、飞书">现在发送</button></span></div>
  <p class="small muted">每条后面的标签是来源，点开能看到原始记录。你改过的内容会被记住，以后的汇报按你的写法来。</p></div>`;
/* 左栏 */
function dailyNav(){const pend=TODOS.filter(t=>t.pending).length+Object.values(PF).reduce((a,v)=>a+v[2].filter(r=>r[3]==='pending').length,0);
  return `<div class="sec-label"><span>今天 · ${+DTODAY.slice(5,7)} 月 ${+DTODAY.slice(8)} 日</span><button data-act="mOpen" data-s="auto">自动化</button></div><div class="ltoday">
   <button data-act="dOpen" data-p="cal">${ic('cal',15)}<span>日程</span><em>${EVTS.filter(e=>e.d===DTODAY).length}</em></button>
   <button data-act="dOpen" data-p="todo">${ic('check2',15)}<span>待办</span><em>${TODOS.filter(t=>!t.done&&/今天/.test(t.due)).length}</em></button>
   <button data-act="dOpen" data-p="ops">${ic('monitor',15)}<span>设备代办</span><em class="warn">1 等你</em></button>
   <button data-act="dOpen" data-p="profile">${ic('user',15)}<span>Bot 记下的，待确认</span><em class="${pend?'warn':''}">${pend}</em></button>
   <button data-act="dOpen" data-p="dreport">${ic('send',15)}<span>每日汇报</span><em>21:00</em></button></div>
   <div class="sec-label"><span>目标</span><button data-act="dOpen" data-p="goals">全部</button></div><div class="navgoal">${GOALS.map(g=>{const p=g.ms.reduce((s,m)=>s+m.p,0)/g.ms.length;return `<button data-act="gSel" data-id="${g.id}"><span>${esc(g.title)}</span><i class="bar"><b style="width:${Math.round(p*100)}%;background:${g.color}"></b></i></button>`}).join('')}</div>`}
/* 事件 */
function parseQuick(v,day){const m=v.match(/(\d{1,2})\s*[点:：](\d{0,2})/);const pm=/下午|晚上/.test(v);let h=m?+m[1]:null;if(h!=null&&pm&&h<12)h+=12;let d=day;if(/明天/.test(v)){const x=pd(DTODAY);x.setDate(x.getDate()+1);d=D2(x.getFullYear(),x.getMonth()+1,x.getDate())}const title=v.replace(/(今天|明天)?(上午|下午|晚上)?\s*\d{1,2}\s*[点:：]\d{0,2}(分)?/,'').replace(/^提醒我/,'').trim()||v;return {d,h,title,remind:/提醒/.test(v)}}
document.addEventListener('submit',e=>{const f=e.target.closest('.qadd');if(!f)return;e.preventDefault();const inp=f.querySelector('input');const v=inp.value.trim();if(!v)return;
  if(f.dataset.day==='todo'){const q=parseQuick(v,DTODAY);TODOS.unshift({id:Date.now(),t:q.title,due:q.h!=null?(q.d===DTODAY?'今天 ':'明天 ')+q.h+':00':'今天',pri:2,src:'手动',done:false});if(q.h!=null)EVTS.push({d:q.d,t:String(q.h).padStart(2,'0')+':00',title:q.title,k:'todo',by:'me'});toast('已加待办'+(q.h!=null?'，并在日历上提醒':''))}
  else{const q=parseQuick(v,f.dataset.day);EVTS.push({d:q.d,t:q.h!=null?String(q.h).padStart(2,'0')+':00':'全天',title:q.title,k:q.remind?'remind':'todo',by:'me'});S.life.day=q.d;toast(`已加到 ${q.d.slice(5)} ${q.h!=null?q.h+':00':''}${q.remind?'，到时在你订阅的通道提醒':''}`)}
  renderMain();renderSide()});
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const L=S.life;
  switch(b.dataset.act){
   case 'dOpen':if(S.mg&&S.mg.s){S.mg.s=null;renderMgmt()}S.ws='daily';openPanel(b.dataset.p);render();break;
   case 'dView':L.view=b.dataset.v;renderMain();break;
   case 'dDay':L.day=b.dataset.d;renderMain();break;
   case 'dToday':L.day=DTODAY;renderMain();break;
   case 'dShift':{const x=pd(L.day);if(L.view==='month')x.setMonth(x.getMonth()+(+b.dataset.d));else x.setDate(x.getDate()+7*(+b.dataset.d));L.day=D2(x.getFullYear(),x.getMonth()+1,x.getDate());renderMain();break}
   case 'dSlot':{L.day=b.dataset.d;renderMain();setTimeout(()=>{const i=document.getElementById('qaIn');if(i){i.value=b.dataset.h+' 点 ';i.focus()}},20);break}
   case 'dMark':{const d=b.dataset.d;if(MARKS[d]&&MARKS[d][0]===b.dataset.n)delete MARKS[d];else MARKS[d]=[b.dataset.n,b.dataset.c];renderMain();break}
   case 'gSel':L.goal=b.dataset.id;S.ws='daily';openPanel('goals');render();break;
   case 'gAdd':toast('原型：新建终极目标：一句话目标、为什么、截止日；日程助手会建议拆成 3–5 个里程碑');break;
   case 'tTab':L.todoTab=b.dataset.t;renderMain();break;
   case 'tDone':{const t=TODOS.find(x=>x.id==b.dataset.id);t.done=!t.done;renderMain();renderSide();break}
   case 'tOk':{const t=TODOS.find(x=>x.id==b.dataset.id);t.pending=false;renderMain();renderSide();toast('已加入清单');break}
   case 'tDel':{TODOS.splice(TODOS.findIndex(x=>x.id==b.dataset.id),1);renderMain();renderSide();toast('已删除，Bot 以后会少记这类');break}
   case 'pfCat':L.pf=b.dataset.k;renderMain();break;
   case 'pfPend':{L.pf=Object.keys(PF).find(k=>PF[k][2].some(r=>r[3]==='pending'));renderMain();break}
   case 'pfOk':{const r=PF[b.dataset.k][2][+b.dataset.i];r[3]='';r[2]=r[2].replace('档案员从聊天记下','来自聊天，已确认');renderMain();renderSide();toast('已入库');break}
   case 'pfNo':{PF[b.dataset.k][2].splice(+b.dataset.i,1);renderMain();renderSide();toast('已丢弃');break}
   case 'pfGen':pfGenModal();break;case 'pfT':L.pfT=b.dataset.t;pfGenModal();break;case 'pfgClose':document.getElementById('pfgen')?.remove();break;
   case 'pfgSave':document.getElementById('pfgen')?.remove();toast('已存到资料库「申请材料」，并在协同文档中打开');break;
   case 'opSel':L.op=b.dataset.id;renderMain();break;
   case 'opMode':L.opMode=b.dataset.m;renderMain();break;
   case 'opTake':L.taken=!L.taken;renderMain();toast(L.taken?'办事员已暂停，你现在直接操作远程浏览器（操作同样记进审计）':'已交还给办事员');break;
   case 'opOk':{const o=OPS.find(x=>x.id===L.op);o.st='done';o.steps[o.steps.length-1][1]='done';renderMain();toast('已提交，结果写进今天的每日汇报');break}
   case 'opNo':toast('已停在提交前，表格内容保留；可以稍后在这里继续');break;
  }});

/* ---------- 管理中心：通道、连接器、记忆、模型、用量、Bot、自动化、资料库、实例管理 ---------- */
P.db='<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>';
P.tree='<path d="M12 3v6M12 9H6v4M12 9h6v4M4 13h4v4H4zM16 13h4v4h-4zM10 3h4v4h-4z"/>';
P.heart='<path d="M12 20s-7-4.4-9-9a5 5 0 0 1 9-3 5 5 0 0 1 9 3c-2 4.6-9 9-9 9z"/>';
P.inbox='<path d="M3 13h5l2 3h4l2-3h5M5 5h14l2 8v6H3v-6z"/>';
P.audit='<path d="M9 3h6l1 3H8z"/><rect x="5" y="5" width="14" height="16" rx="2"/><path d="M9 12l2 2 4-4"/>';
/* 自动化（提醒 / 定时 / 事件唤醒） */
const AUTO=[{bot:'sc',k:'sched',t:'每日简报',when:'每天 08:30',next:'明天 08:30',last:'今天 08:30 ✓',on:true},{bot:'sc',k:'remind',t:'组会提醒',when:'今天 13:50',next:'今天 13:50',last:'—',on:true},{bot:'sc',k:'sched',t:'每日汇报（有代办时）',when:'每天 21:00',next:'今天 21:00',last:'昨天 21:00 ✓',on:true},
 {bot:'wk',k:'sched',t:'每周台账',when:'每周五 16:30',next:'下周五 16:30',last:'今天 16:30 · 等你确认',on:true},{bot:'wk',k:'event',t:'收到报销邮件时准备报销单',when:'事件：邮箱收到「报销」',next:'等待事件',last:'12/09 触发 1 次',on:false},
 {bot:'nw',k:'sched',t:'AI 热点日报',when:'每天 08:00',next:'明天 08:00',last:'今天 08:00 ✓（微信重试中）',on:true},{bot:'nw',k:'sched',t:'一周精选',when:'每周日 20:00',next:'12/20 20:00',last:'12/13 ✓',on:true},
 {bot:'ex',k:'event',t:'实验结束时汇报并对比基线',when:'事件：实验结束 / 崩溃',next:'edge-pool-v2 预计 2 小时后',last:'12/16 触发',on:true},{bot:'ex',k:'remind',t:'GPU 2 空闲后提醒排消融实验',when:'条件：GPU 2 空闲',next:'等待条件',last:'—',on:true},
 {bot:'co',k:'sched',t:'今日复习',when:'每天 15:30',next:'今天 15:30',last:'昨天 ✓',on:true},{bot:'co',k:'sched',t:'本周小测',when:'每周日 20:00',next:'12/20 20:00',last:'12/13 · 80%',on:true},
 {bot:'pf',k:'event',t:'聊天中出现获奖 / 经历时记一条待确认',when:'事件：对话中识别到成就',next:'持续',last:'昨天 触发 2 次',on:true},{bot:'rp',k:'event',t:'研究库文档更新时重读',when:'事件：文档修订',next:'持续',last:'12/17',on:true},{bot:'lf',k:'remind',t:'晚上提醒带水',when:'每天 21:30',next:'今天 21:30',last:'昨天 ✓',on:true},{bot:'cd',k:'event',t:'PR 有新评论时回复草稿',when:'事件：GitHub 评论',next:'持续',last:'12/16',on:false}];
const AK={sched:['定时','clock','--accent'],remind:['提醒','bell','--amber'],event:['事件唤醒','bolt','--teal']};
function autoBadge(id){const a=AUTO.filter(x=>x.bot===id&&x.on);if(!a.length)return '';const c=k=>a.filter(x=>x.k===k).length;
  return `<span class="abadge" title="${a.map(x=>AK[x.k][0]+'：'+x.t+'（'+x.next+'）').join('\n')}">${['sched','remind','event'].filter(k=>c(k)).map(k=>`<i style="--ac:var(${AK[k][2]})">${ic(AK[k][1],10,2.2)}${c(k)}</i>`).join('')}</span>`}
const _rs=renderSide;
renderSide=function(){_rs();document.querySelectorAll('#side .conv[data-id]').forEach(el=>{const id=el.dataset.id;if(id==='g'||el.querySelector('.abadge'))return;const h=autoBadge(id);if(h)el.querySelector('.meta b')?.insertAdjacentHTML('afterend',h)});
  document.querySelectorAll('#side .rail-conv[data-id]').forEach(el=>{const a=AUTO.filter(x=>x.bot===el.dataset.id&&x.on).length;if(a&&!el.querySelector('.adot'))el.insertAdjacentHTML('beforeend',`<span class="adot" title="${a} 个自动任务">${a}</span>`)});
  const ft=document.querySelector('#side .side-foot');if(ft&&!ft.querySelector('.mlinks2')){ft.querySelector('span.small')?.remove();ft.insertAdjacentHTML('beforeend',`<div class="mlinks2">${[['memory','记忆'],['bots','Bot'],['channels','通道'],['models','模型'],['library','资料库'],['admin','管理']].map(([s,n])=>`<button data-act="mOpen" data-s="${s}">${n}</button>`).join('')}</div>`)}};
/* 数据 */
const CHN=[{id:'mail',n:'邮箱',ic:'mail',st:'ok',addr:'e***@***.com · SMTP 已验证',test:'今天 08:00'},{id:'feishu',n:'飞书',ic:'chat',st:'ok',addr:'机器人 · 群「我的通知」',test:'今天 08:00'},{id:'qq',n:'QQ',ic:'chat',st:'ok',addr:'官方机器人 · 私聊',test:'今天 08:01'},{id:'wx',n:'微信',ic:'chat',st:'bad',addr:'企业微信应用 · 回调验证失败',test:'今天 08:00 失败'},{id:'tg',n:'Telegram',ic:'send',st:'off',addr:'未连接'},{id:'push',n:'手机推送',ic:'phone',st:'ok',addr:'Mantle 手机端 · 2 台设备',test:'昨天'}];
const SUBS=[['每日简报','sc',['mail','push']],['AI 热点','nw',['mail','feishu','qq','wx']],['提醒与日程','sc',['push','wx']],['审批请求','—',['push','feishu']],['每日汇报','sc',['mail','feishu']],['学习小测','co',['push']],['实验结束','ex',['push','feishu']],['设备代办需要确认','wk',['push','wx','feishu']]];
const MCP=[{n:'GitHub',kind:'远程 · OAuth',tools:18,st:'ok',bots:['cd','rp'],last:'12/17 list_pull_requests'},{n:'飞书文档',kind:'远程 · 应用凭证',tools:9,st:'ok',bots:['sc','wk'],last:'今天 read_doc'},{n:'浏览器控制',kind:'设备 · 实验室工作站',tools:12,st:'ok',bots:['wk'],last:'今天 16:41 click'},{n:'文件系统',kind:'设备 · 我的笔记本（只读 ~/papers）',tools:5,st:'ok',bots:['rp','co'],last:'12/16 read_file'},{n:'日历（CalDAV）',kind:'远程 · 账号密码',tools:6,st:'warn',bots:['sc'],last:'令牌 3 天后过期'},{n:'Notion',kind:'远程 · OAuth',tools:11,st:'off',bots:[],last:'未授权'}];
const MEMT=[{id:'m1',t:'偏好用中文、短句回答；术语首次出现给英文',k:'偏好',sc:'个人',src:'对话 12/02',bots:'全部',st:'ok'},{id:'m2',t:'研究方向：3D 场景图长尾关系；主要指标 mR@50',k:'事实',sc:'项目 · 3DSSG',src:'研究库 D-01',bots:'研究伙伴、实验员',st:'ok'},{id:'m3',t:'MySQL：已懂「磁盘 IO 与页」「二叉搜索树」',k:'知识',sc:'学习',src:'知识网 · 自动同步',bots:'学习教练',st:'ok'},{id:'m4',t:'每周五 17:00 前交台账',k:'流程',sc:'个人 · 工作',src:'对话 11/28',bots:'日程助手、办事员',st:'ok'},{id:'m5',t:'获得校级一等奖学金（2026.11）',k:'档案',sc:'个人信息库',src:'对话 12/17',bots:'档案员',st:'pend'},{id:'m6',t:'讨厌早上 9 点前开会',k:'偏好',sc:'个人',src:'对话 12/12',bots:'日程助手',st:'pend'},{id:'m7',t:'GPU 2 是实验室共享的，晚上 10 点后空闲',k:'事实',sc:'项目 · 3DSSG',src:'对话 12/15',bots:'实验员',st:'pend'},{id:'m8',t:'对花生过敏',k:'敏感',sc:'个人 · 健康',src:'对话 11/20',bots:'只有我',st:'locked'}];
const USERS=[{n:'EFFAF',role:'管理员',st:'活跃',use:'¥42.6 / ¥200',sto:'3.2 GB',last:'刚刚'},{n:'学弟 A',role:'内测用户',st:'活跃',use:'¥8.1 / ¥30',sto:'0.4 GB',last:'2 小时前'},{n:'实验室同学 B',role:'内测用户',st:'活跃',use:'¥15.3 / ¥30',sto:'1.1 GB',last:'昨天'},{n:'朋友 C',role:'内测用户',st:'已邀请',use:'—',sto:'—',last:'未登录'},{n:'测试账号',role:'普通用户',st:'停用',use:'¥0 / ¥10',sto:'0 GB',last:'11/30'}];
S.mg={s:null,mem:'ov',memBot:'all',bot:null,botTab:'basic',lib:'all'};
const MSEC=[['personal','个人',[['channels','通道','send'],['connectors','连接器（MCP）','plug'],['memory','记忆','brain'],['bots','Bot','users'],['auto','自动化','clock'],['library','资料库','cloud']]],['system','模型与用量',[['models','模型','chat'],['usage','用量','chart']]],['admin','实例（管理员）',[['admin','用户与邀请','key']]]];
function mgShell(body){const s=S.mg.s;return `<div class="mgbox" role="dialog" aria-label="管理中心"><div class="mgtop"><b>${ic('gear',16)} 管理中心</b><label class="ksearch" style="margin-left:16px">${ic('searchS',13)}<span class="sr-only">搜索设置</span><input placeholder="搜索设置、Bot、文件"></label><button class="iconbtn" data-act="mClose" aria-label="关闭" style="margin-left:auto">${ic('x',18)}</button></div>
  <div class="mgb"><nav class="mgnav">${MSEC.map(([,g,items])=>`<div class="small muted mgg">${g}</div>${items.map(([k,n,i])=>`<button aria-current="${k===s}" data-act="mOpen" data-s="${k}">${ic(i,16)}<span>${n}</span>${k==='memory'?'<em>3</em>':k==='channels'?'<em class="bad">1</em>':''}</button>`).join('')}`).join('')}</nav><main class="mgmain">${body}</main></div></div>`}
const mgH=(t,sub,act='')=>`<div class="mgh"><div><h2>${t}</h2><p class="small muted">${sub}</p></div>${act}</div>`;
const SEC={};
SEC.channels=()=>mgH('通道','Bot 通过这些渠道联系你。每类消息发到哪里在下面的表里设，紧急消息可以多路同时发。',`<button class="btn primary sm2" data-act="toast" data-msg="原型：添加通道：选类型 → 填凭证（加密保存）→ 发测试消息验证">${ic('plus',14)}添加通道</button>`)+
 `<div class="chg">${CHN.map(c=>`<div class="chc ${c.st}"><div class="row">${ic(c.ic,18)}<b>${c.n}</b><span class="pill2 ${c.st==='ok'?'run':c.st==='bad'?'bad2':''}">${c.st==='ok'?'已连接':c.st==='bad'?'有问题':'未连接'}</span></div><span class="small muted">${c.addr}</span>${c.test?`<span class="small muted">最近发送：${c.test}</span>`:''}<span class="fgact">${c.st==='bad'?'<button class="btn primary sm2" data-act="toast" data-msg="原型：重新验证回调地址">修复</button>':''}${c.st==='off'?'<button class="btn sm2" data-act="toast" data-msg="原型：连接">连接</button>':`<button class="btn sm2" data-act="toast" data-msg="已发送测试消息">发测试</button>`}<button class="iconbtn sm" data-act="toast" data-msg="原型：编辑凭证、免打扰时段" aria-label="设置">${ic('gear',13)}</button></span></div>`).join('')}</div>
 <h3 class="mg3">消息发到哪里</h3><div class="tablewrap"><table class="ptab subt"><thead><tr><th scope="col">消息</th><th scope="col">来自</th>${CHN.map(c=>`<th scope="col" class="c">${c.n}</th>`).join('')}</tr></thead><tbody>${SUBS.map(([n,b,on])=>`<tr><th scope="row">${n}</th><td>${b==='—'?'<span class="muted">系统</span>':av(b,1)+' '+BOT[b].n}</td>${CHN.map(c=>`<td class="c"><input type="checkbox" aria-label="${n} 发到 ${c.n}" ${on.includes(c.id)?'checked':''} ${c.st==='off'?'disabled':''}></td>`).join('')}</tr>`).join('')}</tbody></table></div>
 <div class="mgrow"><div class="mgcard"><b>免打扰</b><p class="small">23:00 – 08:00 只发手机推送里的「紧急」；其余攒到早上的简报。</p></div><div class="mgcard"><b>失败重试</b><p class="small">失败后 10 分钟、1 小时各重试一次，仍失败就改走手机推送并在这里标红。</p></div><div class="mgcard"><b>防打扰</b><p class="small">同一件事 30 分钟内只提醒一次；每个渠道每小时最多 10 条。</p></div></div>`;
SEC.connectors=()=>mgH('连接器（MCP）','给 Bot 接上外部工具。每个工具可以单独设为允许 / 询问 / 禁止，所有调用都记审计。',`<button class="btn primary sm2" data-act="toast" data-msg="原型：添加 MCP：远程 URL、设备上的本地进程或从目录选择">${ic('plus',14)}添加连接器</button>`)+
 `<div class="tablewrap"><table class="ptab"><thead><tr><th scope="col">连接器</th><th scope="col">方式</th><th scope="col" class="r">工具</th><th scope="col">谁能用</th><th scope="col">最近</th><th scope="col">状态</th></tr></thead><tbody>${MCP.map((m,i)=>`<tr><th scope="row"><button class="link" data-act="mcpSel" data-i="${i}">${m.n}</button></th><td class="small">${m.kind}</td><td class="r num">${m.tools}</td><td>${m.bots.map(b=>av(b,1)).join('')||'<span class="muted small">—</span>'}</td><td class="small muted">${m.last}</td><td><span class="pill2 ${m.st==='ok'?'run':m.st==='warn'?'f-open':''}">${m.st==='ok'?'正常':m.st==='warn'?'快过期':'未授权'}</span></td></tr>`).join('')}</tbody></table></div>
 <h3 class="mg3">浏览器控制 · 工具权限</h3><div class="tablewrap"><table class="ptab"><thead><tr><th scope="col">工具</th><th scope="col">说明</th><th scope="col">办事员</th></tr></thead><tbody>${[['navigate','打开网址（限允许的网站）','允许'],['read_page','读取页面文字','允许'],['click / type','点击、输入','允许'],['screenshot','截图留档','允许'],['submit_form','提交表单、发送','询问'],['download / upload','上传下载文件','询问'],['run_js','执行页面脚本','禁止']].map(([t,d,v])=>`<tr><th scope="row"><code>${t}</code></th><td class="small">${d}</td><td><div class="segq">${['允许','询问','禁止'].map(o=>`<button aria-pressed="${o===v}">${o}</button>`).join('')}</div></td></tr>`).join('')}</tbody></table></div>
 <p class="small muted">允许的网站：在线文档、财务系统、教务系统。设备上的登录信息不离开设备；连接器返回的内容按不可信内容处理。</p>`;
SEC.memory=()=>{const tab=S.mg.mem;const pend=MEMT.filter(m=>m.st==='pend');
  const tabs=[['ov','概览','grid'],['profile','用户画像','user'],['tree','记忆树','tree'],['pend','待确认','inbox'],['log','整理记录','history'],['src','来源','chat'],['care','主动关心','bell'],['audit','审计与审批','audit'],['set','设置','gear']];
  let body='';
  if(tab==='ov')body=`<div class="mhero"><div class="mhi">${ic('brain',26)}</div><div style="flex:1"><b style="font-size:18px">记忆概览</b> <span class="pill2 run">● 运行中</span><p class="small muted" style="margin:2px 0 0">Bot 记住了什么、记忆处理是否正常。上次夜间整理 12/18 03:10。</p></div><button class="btn sm2" data-act="mTab" data-t="set">${ic('sliders',13)}设置</button><button class="btn sm2" data-act="toast" data-msg="原型：导出全部记忆（JSON / Markdown）">导出</button></div>
   <div class="mstats">${[['长期记忆','2,538','+292 / 7 天','--accent','brain'],['关键主题','913','+118 / 7 天','--violet','tree'],['对话记忆','4,817','','--teal','chat'],['待确认','3','','--amber','inbox']].map(([n,v,d,c,i])=>`<div class="mgst" style="--mc:var(${c})"><span class="mi">${ic(i,18)}</span><span class="small muted">${n}</span><b class="num">${v}</b>${d?`<small class="okc">${d}</small>`:''}</div>`).join('')}</div>
   <div class="mgcard"><b>${ic('tree',14)} 记忆流水线</b><span class="small muted" style="float:right">对话空闲后自动提炼；高把握的直接入库，涉及个人档案、健康、财务的先进「待确认」</span><div class="pipe3">${[['4,817','对话记忆'],['3','待确认'],['2,538','长期记忆'],['41','本周过期 / 合并']].map(([v,n],i)=>`${i?'<span class="arr">→</span>':''}<div><b class="num">${v}</b><span class="small muted">${n}</span></div>`).join('')}</div></div>
   <div class="mgrow"><div class="mgcard"><b>近 7 天</b><svg viewBox="0 0 280 90" class="mbars" aria-label="近 7 天新增记忆">${[32,48,40,61,38,44,29].map((v,i)=>`<rect x="${10+i*38}" y="${80-v}" width="24" height="${v}" rx="3"/><text x="${22+i*38}" y="${76-v}" text-anchor="middle">${v}</text>`).join('')}</svg></div><div class="mgcard"><b>按 Bot</b>${[['rp',812],['sc',644],['co',402],['ex',356],['pf',124]].filter(([b])=>inWs(b)).map(([b,v])=>`<div class="rbar"><span>${BOT[b].n}</span><i><b style="width:${v/8.12}%"></b></i><em>${v}</em></div>`).join('')}</div><div class="mgcard"><b>按类型</b>${[['事实',1104],['偏好',388],['知识',512],['流程',201],['档案',96],['敏感',12]].map(([k,v])=>`<div class="rbar"><span>${k}</span><i><b style="width:${v/11.04}%"></b></i><em>${v}</em></div>`).join('')}</div></div>`;
  if(tab==='profile')body=`<div class="mgrow"><div class="mgcard" style="flex:2"><b>Bot 眼中的你</b><p class="small muted">由长期记忆和个人信息库合成，每天更新；每句都能点开看依据。你可以直接改，改过的不会被覆盖。</p><ul class="prof">${['计算机硕士二年级，研究 3D 场景图的长尾关系识别，目标是 2027 秋招拿到大模型研究岗。','习惯中文短句，喜欢先看结论和数字；讨厌早上 9 点前开会。','学习时偏好图解和面试式提问；MySQL 八股正在学第 2 章。','每周五交台账；周末常回家。','健康：对花生过敏（敏感，只有你可见）。'].map((t,i)=>`<li>${i===4?ic('key',12)+' ':''}${t}<button class="link small" data-act="toast" data-msg="原型：查看依据（${3+i} 条记忆）">依据</button></li>`).join('')}</ul></div><div class="mgcard"><b>关联</b><p class="small">个人信息库 6 类 18 条<br>知识网已懂 23 个点<br>目标 2 个</p><button class="btn sm2" data-act="dOpen" data-p="profile">打开个人信息库</button></div></div>`;
  if(tab==='tree')body=`<div class="mtree"><ul>${[['个人',[['偏好',388],['流程',201],['档案',96],['健康（敏感）',12]]],['项目 · 3DSSG',[['研究事实',642],['实验结论',210],['代码约定',88]]],['学习',[['知识（来自知识网）',512],['学习习惯',34]]],['Bot 私有',[['日程助手',120],['办事员',58]]]].map(([n,ch])=>`<li><b>${ic('tree',13)} ${n}</b><ul>${ch.map(([c,v])=>`<li><button class="link" data-act="toast" data-msg="原型：查看「${c}」下的记忆">${c}</button> <span class="muted small">${v}</span></li>`).join('')}</ul></li>`).join('')}</ul></div>`;
  if(tab==='pend'||tab==='ov'&&false){}
  if(tab==='pend')body=`<p class="small muted">自动提炼的候选记忆。涉及个人档案、健康、财务、人际关系的一律先到这里。</p><div class="fgact" style="margin-bottom:8px"><button class="btn sm2" data-act="toast" data-msg="已全部确认">全部确认</button></div>${pend.map(m=>`<div class="mrow pend"><span class="pill2">${m.k}</span><span style="flex:1"><b>${m.t}</b><small class="muted">${m.sc} · 来自 ${m.src} · 可读：${m.bots}</small></span><button class="btn primary sm2" data-act="memOk" data-id="${m.id}">确认</button><button class="btn sm2" data-act="toast" data-msg="原型：编辑后确认">改</button><button class="iconbtn sm" data-act="memNo" data-id="${m.id}" aria-label="丢弃">${ic('x',12)}</button></div>`).join('')||'<p class="muted">没有待确认的记忆</p>'}`;
  if(tab==='log')body=`<ul class="mlog">${[['12/18 03:10','夜间整理','合并重复 12 条、过期 7 条、发现冲突 1 条（「组会时间」周四 vs 周五，已问你）'],['12/17 22:40','会话提炼','研究伙伴对话 → 新增 6 条、待确认 1 条'],['12/17 16:02','知识网同步','学习：接入 3 个知识点 → 写入 knowledge 记忆 3 条'],['12/16 03:10','夜间整理','合并 9 条、过期 4 条']].map(([t,k,d])=>`<li><span class="small muted num">${t}</span><b>${k}</b><span class="small">${d}</span><button class="link small" data-act="toast" data-msg="原型：撤销这次整理">撤销</button></li>`).join('')}</ul>`;
  if(tab==='src')body=`<div class="tablewrap"><table class="ptab"><thead><tr><th scope="col">来源</th><th scope="col" class="r">产生记忆</th><th scope="col">最近</th><th scope="col"></th></tr></thead><tbody>${[['与研究伙伴的对话',812,'今天'],['与日程助手的对话',644,'今天'],['知识网（学习）',512,'12/17'],['导入：旧聊天记录（ChatGPT 导出）',388,'11/20'],['个人信息库',96,'昨天']].map(([n,v,t])=>`<tr><th scope="row">${n}</th><td class="r num">${v}</td><td class="small muted">${t}</td><td><button class="link small" data-act="toast" data-msg="原型：按来源撤销全部记忆">按来源撤销</button></td></tr>`).join('')}</tbody></table></div>`;
  if(tab==='care')body=`<p class="small muted">Bot 根据记忆主动提起的事。每条都说明依据，你可以关掉某一类。</p>${[['sc','奖学金材料 12/21 截止，推荐信还没准备','依据：个人信息库 · 待办','今天'],['lf','你说这周想多运动，周三晚上空着','依据：目标「身体」· 日历','昨天'],['co','「最左前缀」3 天没复习，记得率降到 86%','依据：知识网 · 复习','今天'],['ex','GPU 2 晚上 10 点后空闲，消融实验可以排上','依据：记忆 m7（待确认）','今天']].map(([b,t,w,d])=>`<div class="mrow">${av(b,1)}<span style="flex:1"><b>${t}</b><small class="muted">${w} · ${d}</small></span><button class="btn sm2" data-act="toast" data-msg="已加进待办">加待办</button><button class="link small" data-act="toast" data-msg="以后少提这类">少提这类</button></div>`).join('')}`;
  if(tab==='audit')body=`<div class="mgrow"><div class="mgcard"><b>需要审批才能读的类别</b><p class="small">健康、财务、人际关系、证件号码：Bot 要用时先问你（审批走手机推送）。</p></div><div class="mgcard"><b>本周</b><p class="small">读取 1,204 次 · 写入 86 次 · 审批 3 次（批准 2、拒绝 1）</p></div></div><div class="tablewrap"><table class="ptab"><thead><tr><th scope="col">时间</th><th scope="col">谁</th><th scope="col">动作</th><th scope="col">记忆</th><th scope="col">结果</th></tr></thead><tbody>${[['16:40','wk','读','每周五 17:00 前交台账','允许'],['15:02','sc','写','讨厌早上 9 点前开会','待确认'],['14:10','lf','读（敏感）','对花生过敏','你批准'],['11:30','nw','读','研究方向：3D 场景图','允许'],['昨天','cd','读（敏感）','证件号码','你拒绝']].map(([t,b,a,m,r])=>`<tr><td class="small num">${t}</td><td>${av(b,1)} ${BOT[b].n}</td><td class="small">${a}</td><td class="small">${m}</td><td><span class="pill2 ${r.includes('拒绝')?'bad2':r.includes('待')?'f-open':'run'}">${r}</span></td></tr>`).join('')}</tbody></table></div>`;
  if(tab==='set')body=`<div class="exset">${[['自动提炼','对话空闲 10 分钟后提炼；高把握（≥ 0.8）的直接入库'],['先确认的类别','个人档案、健康、财务、人际关系、他人信息'],['保留','对话记忆 180 天；长期记忆不过期，3 个月没用且没被引用的降级'],['夜间整理','每天 03:00：合并重复、处理冲突、过期'],['导入','可导入其他 AI 的记忆导出、聊天记录（按来源可整体撤销）']].map(([k,v])=>`<div class="exf"><span style="width:110px">${k}</span><span class="small">${v}</span><button class="link small" data-act="toast" data-msg="原型：修改">修改</button></div>`).join('')}</div>`;
  return mgH('记忆','Bot 记住的关于你和你工作的事。按 Bot 查看、确认、审计；敏感类别读取前要你批准。',`<button class="btn sm2" data-act="toast" data-msg="原型：迁移记忆：导出、从其他 AI 导入">迁移记忆 ▾</button>`)+
   `<div class="botchips"><span class="small muted">Bot</span><button aria-pressed="${S.mg.memBot==='all'}" data-act="memBot" data-b="all">全部</button>${ALLB.filter(inWs).map(b=>`<button aria-pressed="${S.mg.memBot===b}" data-act="memBot" data-b="${b}">${av(b,1)}${BOT[b].n}<i class="gdot"></i></button>`).join('')}</div>
   <div class="mtabs" role="tablist">${tabs.map(([k,n,i])=>`<button role="tab" aria-selected="${tab===k}" data-act="mTab" data-t="${k}">${ic(i,14)}${n}${k==='pend'&&pend.length?`<em>${pend.length}</em>`:''}</button>`).join('')}</div><div class="mtb">${body}</div>`};
SEC.models=()=>mgH('模型','接入的模型供应商和本地模型。按用途选默认模型，密钥只在网关，页面看不到原值。',`<button class="btn primary sm2" data-act="toast" data-msg="原型：添加供应商（OpenAI 兼容地址 + 密钥）或设备上的本地模型">${ic('plus',14)}添加</button>`)+
 `<div class="chg">${[['DeepSeek','ok','deepseek-v3、deepseek-r1','¥0.002 / 千字'],['OpenCode Go','ok','订阅 · 本月额度 86%','包月'],['OpenAI 兼容（实验室代理）','ok','qwen-72b、bge-m3','实验室付费'],['本地 · 实验室工作站','ok','Ollama：qwen2.5-14b；CosyVoice 2','免费'],['语音 API','ok','tts-default','¥0.05 / 千字']].map(([n,s,m,p])=>`<div class="chc ok"><div class="row">${ic('chat',18)}<b>${n}</b><span class="pill2 run">可用</span></div><span class="small">${m}</span><span class="small muted">${p} · 密钥 ••••••3f2a</span></div>`).join('')}</div>
 <h3 class="mg3">按用途选模型</h3><div class="tablewrap"><table class="ptab"><thead><tr><th scope="col">用途</th><th scope="col">默认</th><th scope="col">省钱时</th><th scope="col">质量优先</th></tr></thead><tbody>${[['聊天','deepseek-v3','qwen2.5-14b（本地）','deepseek-r1'],['写作 / 学习内容','deepseek-v3','qwen-72b','deepseek-r1'],['审校 / 判分','deepseek-r1','deepseek-v3','deepseek-r1'],['记忆提炼','qwen2.5-14b（本地）','qwen2.5-14b（本地）','deepseek-v3'],['嵌入','bge-m3','bge-m3','bge-m3'],['语音','tts-default','CosyVoice 2（本地）','tts-default']].map(r=>`<tr><th scope="row">${r[0]}</th>${r.slice(1).map(x=>`<td><select class="field" style="height:30px" aria-label="${r[0]}"><option>${x}</option></select></td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
SEC.usage=()=>{const days=[18,22,15,31,26,12,9,24,28,35,19,23,30,42];const mx=Math.max(...days);
 return mgH('用量','花了多少钱、用在哪里。上限到 80% 时提醒，到 100% 暂停非紧急的后台任务。',`<select class="field" style="width:auto;height:32px" aria-label="时间范围"><option>最近 14 天</option><option>本月</option></select>`)+
 `<div class="mstats">${[['本月花费','¥42.6','/ ¥200 上限'],['今天','¥4.2',''],['调用','3,812 次',''],['Token','8.4 M','']].map(([n,v,d])=>`<div class="mgst"><span class="small muted">${n}</span><b class="num">${v}</b><small class="muted">${d}</small></div>`).join('')}</div>
 <div class="mgcard"><b>每天花费（元）</b><svg viewBox="0 0 560 140" class="ubar" aria-label="每天花费">${days.map((v,i)=>`<rect x="${10+i*39}" y="${120-v/mx*100}" width="26" height="${v/mx*100}" rx="3"/><text x="${23+i*39}" y="${116-v/mx*100}" text-anchor="middle">${(v/10).toFixed(1)}</text><text x="${23+i*39}" y="136" text-anchor="middle" class="muted">${5+i}</text>`).join('')}</svg></div>
 <div class="mgrow"><div class="mgcard"><b>按工作面</b>${[['科研',18.2],['学习',12.4],['日常',6.9],['记忆与整理',5.1]].map(([k,v])=>`<div class="rbar"><span>${k}</span><i><b style="width:${v/18.2*100}%"></b></i><em>¥${v}</em></div>`).join('')}</div><div class="mgcard"><b>按 Bot</b>${[['rp',9.8],['co',8.6],['ex',6.1],['wk',4.4],['nw',3.2]].filter(([b])=>inWs(b)).map(([b,v])=>`<div class="rbar"><span>${BOT[b].n}</span><i><b style="width:${v/9.8*100}%"></b></i><em>¥${v}</em></div>`).join('')}</div><div class="mgcard"><b>按模型</b>${[['deepseek-v3',21.3],['deepseek-r1',11.0],['语音 API',3.2],['本地模型',0]].map(([k,v])=>`<div class="rbar"><span>${k}</span><i><b style="width:${v/21.3*100}%"></b></i><em>¥${v}</em></div>`).join('')}</div></div>
 <h3 class="mg3">上限</h3><div class="tablewrap"><table class="ptab"><thead><tr><th scope="col">范围</th><th scope="col" class="r">已用</th><th scope="col" class="r">上限</th><th scope="col">到上限时</th></tr></thead><tbody>${[['全部','¥42.6','¥200','暂停后台任务，聊天照常'],['学习生成','¥12.4','¥30','暂停生成工坊，问你是否继续'],['语音','¥3.2','¥20','改用浏览器语音'],['设备代办','¥4.4','¥15','停在当前步骤']].map(r=>`<tr><th scope="row">${r[0]}</th><td class="r num">${r[1]}</td><td class="r num">${r[2]}</td><td class="small">${r[3]}</td></tr>`).join('')}</tbody></table></div>`};
SEC.bots=()=>{if(S.mg.bot)return botDetail(S.mg.bot);const ids=ALLB.filter(inWs);
 return mgH('Bot','你的 Bot。头像旁的小标记是它的定时任务、提醒、事件唤醒数量。',`<button class="btn primary sm2" data-act="toast" data-msg="原型：创建 Bot：从模板（研究伙伴、日程助手、办事员…）或空白开始">${ic('plus',14)}创建 Bot</button>`)+
 `<div class="botg">${ids.map(b=>{const role={rp:'读论文、整理研究库',ex:'跑实验、盯指标',cd:'写代码、提 PR',co:'带你学、出题',sc:'日程、提醒、汇报',lf:'生活琐事',wk:'在设备上代办网页任务',nw:'每日 AI 热点',pf:'记录你的经历与成就'}[b];const m={rp:'deepseek-v3',ex:'deepseek-v3',cd:'Claude Code（设备）',co:'deepseek-v3',sc:'qwen2.5-14b（本地）',lf:'qwen2.5-14b（本地）',wk:'浏览器控制 + deepseek-v3',nw:'deepseek-v3',pf:'qwen2.5-14b（本地）'}[b];
  return `<button class="botc" data-act="botSel" data-b="${b}"><div class="row">${av(b)}<span style="flex:1;min-width:0;text-align:left"><b>${BOT[b].n}</b><small class="muted">${role}</small></span>${autoBadge(b)}</div><span class="small muted">${ic('chat',12)} ${m}</span><span class="small muted">${ic('plug',12)} ${MCP.filter(x=>x.bots.includes(b)).map(x=>x.n).join('、')||'无连接器'}</span><span class="botst"><i class="gdot"></i>${b==='wk'?'运行中 · 每周台账':'空闲'}</span></button>`}).join('')}</div>`};
function botDetail(b){const tab=S.mg.botTab;const tabs=[['basic','基本'],['ability','能力'],['perm','权限'],['mem','记忆'],['chan','通道'],['auto','自动化'],['runs','运行记录']];let body='';
 if(tab==='basic')body=`<div class="bform">${[['名称',BOT[b].n],['头像',''],['角色描述',{wk:'在你的设备浏览器里代办网页任务。先给步骤计划，敏感操作前停下等你确认。'}[b]||'—'],['说话风格','中文、短句、先结论'],['模型','deepseek-v3（聊天）· 质量优先时 deepseek-r1'],['所在工作面',b==='wk'?'个人日常':'—']].map(([k,v])=>`<label class="exf"><span style="width:90px">${k}</span>${k==='头像'?`<span class="row" style="display:flex;gap:8px;align-items:center">${av(b)}<button class="btn sm2" data-act="toast" data-msg="原型：换头像（上传或选字）">更换</button></span>`:k==='角色描述'?`<textarea class="kta" rows="3">${v}</textarea>`:`<input class="field" value="${esc(v)}">`}</label>`).join('')}</div>`;
 if(tab==='ability')body=`<b class="small">连接器与工具</b><div class="chg">${MCP.map(m=>`<label class="chc ${m.bots.includes(b)?'ok':'off'}"><span class="row"><input type="checkbox" ${m.bots.includes(b)?'checked':''}> <b>${m.n}</b></span><span class="small muted">${m.tools} 个工具</span></label>`).join('')}</div><b class="small">技能</b><div class="tchips">${['写周报','填表','截图留档','网页检索','读 PDF','发消息'].map((t,i)=>`<button class="tchip nob" aria-pressed="${i<4}">${t}</button>`).join('')}</div><b class="small">可派生子 Bot</b><p class="small muted">不允许（办事员只能自己执行）</p>`;
 if(tab==='perm')body=`<p class="small muted">按动作类别设：允许 / 询问（经审批）/ 禁止。锁定的项不能设为允许。</p><div class="tablewrap"><table class="ptab"><thead><tr><th scope="col">动作</th><th scope="col">设置</th></tr></thead><tbody>${[['读记忆（普通）','允许'],['读记忆（敏感类别）','询问'],['写记忆','询问'],['读资料库','允许'],['写资料库','询问'],['设备：打开浏览器、点击、输入','允许'],['设备：提交表单、发送（锁定）','询问'],['发消息到外部渠道','询问'],['花费超过 ¥1 的单次调用','询问']].map(([a,v])=>`<tr><th scope="row">${a}</th><td><div class="segq">${['允许','询问','禁止'].map(o=>`<button aria-pressed="${o===v}" ${a.includes('锁定')&&o==='允许'?'disabled':''}>${o}</button>`).join('')}</div></td></tr>`).join('')}</tbody></table></div>`;
 if(tab==='mem')body=`<div class="tablewrap"><table class="ptab"><thead><tr><th scope="col">记忆范围</th><th scope="col">读</th><th scope="col">写</th></tr></thead><tbody>${[['个人 · 偏好',1,0],['个人 · 流程',1,1],['个人 · 健康（敏感）',0,0],['个人信息库',0,0],['项目 · 3DSSG',1,0],['Bot 私有 · '+BOT[b].n,1,1]].map(([n,r,w])=>`<tr><th scope="row">${n}</th><td><input type="checkbox" ${r?'checked':''} aria-label="读 ${n}"></td><td><input type="checkbox" ${w?'checked':''} aria-label="写 ${n}"></td></tr>`).join('')}</tbody></table></div><p class="small muted">私有记忆 58 条 · <button class="link small" data-act="mOpen" data-s="memory">在记忆里查看</button></p>`;
 if(tab==='chan')body=`<p class="small muted">${BOT[b].n}能主动联系你的渠道。</p><div class="chg">${CHN.map(c=>`<label class="chc ${c.st}"><span class="row"><input type="checkbox" ${['push','feishu','wx'].includes(c.id)&&c.st!=='off'?'checked':''} ${c.st==='off'?'disabled':''}> ${ic(c.ic,15)} <b>${c.n}</b></span></label>`).join('')}</div>`;
 if(tab==='auto')body=autoTable(AUTO.filter(x=>x.bot===b));
 if(tab==='runs')body=`<ul class="mlog">${[['今天 16:30','每周台账','4 步完成 · 停在提交前','f-open'],['12/11 16:30','每周台账','已提交 · 5 步','run'],['12/09 10:12','报销单（事件触发）','你取消了','']].map(([t,n,d,c])=>`<li><span class="small muted num">${t}</span><b>${n}</b><span class="small">${d}</span><span class="pill2 ${c}">${c==='run'?'完成':c==='f-open'?'等你':'取消'}</span></li>`).join('')}</ul>`;
 return `<button class="link small" data-act="botBack">← 全部 Bot</button><div class="bdh">${av(b)}<div style="flex:1"><h2 style="margin:0">${BOT[b].n}</h2><span class="small muted">${b==='wk'?'在你的设备浏览器里代办网页任务':''}</span></div>${autoBadge(b)}<button class="btn sm2" data-act="toast" data-msg="原型：暂停这个 Bot 的所有自动任务">暂停</button></div>
  <div class="mtabs" role="tablist">${tabs.map(([k,n])=>`<button role="tab" aria-selected="${tab===k}" data-act="botTab" data-t="${k}">${n}</button>`).join('')}</div><div class="mtb">${body}</div>`}
function autoTable(rows){return `<div class="tablewrap"><table class="ptab autot"><thead><tr><th scope="col">类型</th><th scope="col">内容</th><th scope="col">什么时候</th><th scope="col">下次</th><th scope="col">上次</th><th scope="col">开</th></tr></thead><tbody>${rows.map(a=>`<tr><td><span class="akind" style="--ac:var(${AK[a.k][2]})">${ic(AK[a.k][1],12,2)} ${AK[a.k][0]}</span></td><td><b>${a.t}</b></td><td class="small">${a.when}</td><td class="small">${a.next}</td><td class="small muted">${a.last}</td><td><input type="checkbox" ${a.on?'checked':''} data-act="autoTog" data-i="${AUTO.indexOf(a)}" aria-label="开关 ${a.t}"></td></tr>`).join('')}</tbody></table></div>`}
SEC.auto=()=>{const by=k=>AUTO.filter(a=>a.k===k&&a.on).length;
 return mgH('自动化','所有 Bot 的自我提醒、定时任务和事件唤醒。可以在这里统一开关；每次运行都记审计。',`<button class="btn primary sm2" data-act="toast" data-msg="原型：用一句话新建：每周五 16:30 让办事员填台账 / 收到报销邮件时…">${ic('plus',14)}新建</button>`)+
 `<div class="mstats">${Object.entries(AK).map(([k,[n,i,c]])=>`<div class="mgst" style="--mc:var(${c})"><span class="mi">${ic(i,18)}</span><span class="small muted">${n}</span><b class="num">${by(k)}</b></div>`).join('')}<div class="mgst"><span class="small muted">今天还会运行</span><b class="num">${AUTO.filter(a=>a.on&&/今天/.test(a.next)).length}</b></div></div>
 <div class="mgcard"><b>接下来 24 小时</b><div class="tl24">${[['13:50','sc','组会提醒'],['15:30','co','今日复习'],['16:30','wk','每周台账（已运行）'],['21:00','sc','每日汇报'],['21:30','lf','带水提醒'],['08:00','nw','AI 热点'],['08:30','sc','每日简报'],['22:00','ex','GPU 2 空闲检查'],['23:10','ex','实验结束汇报（预计）']].filter(([,b])=>inWs(b)).map(([t,b,n])=>`<div class="t24"><span class="num small">${t}</span>${av(b,1)}<span class="small">${n}</span></div>`).join('')}</div></div>
 ${autoTable(AUTO)}<p class="small muted">事件来源：邮箱、日历、实验结束 / 崩溃、GPU 空闲、资料库文件变化、研究库文档修订、GitHub、对话中识别到的事。条件型任务每 5 分钟检查一次。</p>`};
SEC.library=()=>{const f=S.mg.lib;const FILES=[['申请材料 / 简历_2026.docx','bot','档案员生成 · 12/18',' 42 KB'],['对话附件 / 台账截图_1-4.png','chat','办事员 · 今天','1.2 MB'],['论文 / Edge-Aware.pdf','up','你上传 · 12/10','3.4 MB'],['学习 / MySQL 索引与事务 / 音频','bot','语音 API · 12/18','18 MB'],['证书 / 数学建模省一.pdf','up','你上传 · 05/20','820 KB'],['设备同步 / ~/papers（只读）','dev','我的笔记本 · 实时','2.1 GB'],['对话附件 / 发票 3 张','chat','和生活助理的对话 · 12/09','640 KB']];
 const flt=f==='all'?FILES:FILES.filter(x=>x[1]===f);
 return mgH('资料库','云端文件和对话里的文件都在这里。Bot 生成的文件也放这里，能看到是谁、在哪次对话里生成的。',`<button class="btn primary sm2" data-act="toast" data-msg="原型：上传文件或文件夹">${ic('upload',14)}上传</button>`)+
 `<div class="mstats"><div class="mgst"><span class="small muted">已用</span><b class="num">3.2 GB</b><small class="muted">/ 20 GB</small></div><div class="mgst"><span class="small muted">文件</span><b class="num">1,284</b></div><div class="mgst"><span class="small muted">对话附件</span><b class="num">312</b></div><div class="mgst"><span class="small muted">Bot 生成</span><b class="num">96</b></div></div>
 <div class="seg2">${[['all','全部'],['up','我上传的'],['chat','对话里的'],['bot','Bot 生成'],['dev','设备同步']].map(([k,n])=>`<button aria-pressed="${f===k}" data-act="libF" data-f="${k}">${n}</button>`).join('')}</div>
 <div class="tablewrap"><table class="ptab"><thead><tr><th scope="col">名称</th><th scope="col">来源</th><th scope="col" class="r">大小</th><th scope="col"></th></tr></thead><tbody>${flt.map(([n,k,s,z])=>`<tr><th scope="row">${ic(k==='dev'?'monitor':k==='chat'?'chat':k==='bot'?'wand':'doc2',14)} ${n}</th><td class="small muted">${s}</td><td class="r num small">${z}</td><td><button class="link small" data-act="toast" data-msg="原型：版本、关联对话、谁读过">详情</button></td></tr>`).join('')}</tbody></table></div>`};
SEC.admin=()=>mgH('用户与邀请','你是这个实例的管理员：管理用户、发内测邀请、创建账户。所有管理操作记审计。',`<span style="display:flex;gap:6px"><button class="btn sm2" data-act="admInv">${ic('key',14)}生成邀请码</button><button class="btn primary sm2" data-act="admNew">${ic('plus',14)}创建用户</button></span>`)+
 `<div class="mstats"><div class="mgst"><span class="small muted">用户</span><b class="num">${USERS.length}</b></div><div class="mgst"><span class="small muted">本月活跃</span><b class="num">3</b></div><div class="mgst"><span class="small muted">注册方式</span><b>邀请制</b></div><div class="mgst"><span class="small muted">实例用量</span><b class="num">¥66</b><small class="muted">/ ¥500</small></div></div>
 ${S.mg.newUser?`<div class="mgcard"><b>创建用户</b><div class="bform">${['用户名','邮箱（发送激活链接）'].map(k=>`<label class="exf"><span style="width:120px">${k}</span><input class="field"></label>`).join('')}<label class="exf"><span style="width:120px">角色</span><select class="field" style="width:auto"><option>内测用户</option><option>普通用户</option><option>管理员</option></select></label><label class="exf"><span style="width:120px">月度用量上限</span><input class="field" value="¥30" style="width:120px"></label><label class="exf"><span style="width:120px">存储</span><input class="field" value="5 GB" style="width:120px"></label></div><div class="fgact"><button class="btn primary sm2" data-act="admCreate">创建并发送激活链接</button><button class="btn sm2" data-act="admNew">取消</button></div><p class="small muted">密码由用户激活时自己设置；管理员看不到用户的对话和记忆。</p></div>`:''}
 <div class="tablewrap"><table class="ptab"><thead><tr><th scope="col">用户</th><th scope="col">角色</th><th scope="col">状态</th><th scope="col">本月用量</th><th scope="col">存储</th><th scope="col">最近登录</th><th scope="col"></th></tr></thead><tbody>${USERS.map(u=>`<tr><th scope="row">${u.n}</th><td class="small">${u.role}</td><td><span class="pill2 ${u.st==='活跃'?'run':u.st==='停用'?'bad2':'f-open'}">${u.st}</span></td><td class="small num">${u.use}</td><td class="small num">${u.sto}</td><td class="small muted">${u.last}</td><td><button class="link small" data-act="toast" data-msg="原型：改上限、重置登录、停用（需要再次验证身份）">管理</button></td></tr>`).join('')}</tbody></table></div>
 <h3 class="mg3">内测邀请码</h3><div class="tablewrap"><table class="ptab"><thead><tr><th scope="col">邀请码</th><th scope="col">可用次数</th><th scope="col">过期</th><th scope="col">默认上限</th><th scope="col">用掉的</th></tr></thead><tbody>${(S.mg.inv||[['MNTL-7Q2K-****','2 / 5','12/31','¥30 · 5 GB','学弟 A、同学 B']]).map(r=>`<tr>${r.map((x,i)=>`<td class="small ${i===0?'num':''}">${x}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
 <p class="small muted">邀请码只显示一次完整内容，存的是哈希。实例设置（注册方式、默认上限、可用模型）在「模型」和这里配置。</p>`;
function renderMgmt(){let d=document.getElementById('mgmt');if(!S.mg.s){d&&d.remove();return}if(!d){d=document.createElement('div');d.id='mgmt';d.className='mgwrap';document.body.appendChild(d)}const sc=d.querySelector('.mgmain')?.scrollTop||0;d.innerHTML=mgShell(SEC[S.mg.s]());const m=d.querySelector('.mgmain');if(m&&d.dataset.s===S.mg.s)m.scrollTop=sc;d.dataset.s=S.mg.s}
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const M=S.mg;
  switch(b.dataset.act){
   case 'cmdk':e.stopImmediatePropagation();if(!M.s){M.ws=S.ws;M.s='wsov'}renderMgmt();break;
   case 'mOpen':{const was=M.s;M.s=b.dataset.s;M.bot=null;if(!was){const wsOk=['bots','memory','connectors','auto','channels','library','usage'].includes(M.s);M.ws=wsOk&&b.dataset.s!=='channels'&&b.dataset.s!=='memory'?S.ws:'all';if(b.dataset.s==='auto')M.ws=S.ws}renderMgmt();break}
   case 'mClose':M.s=null;renderMgmt();break;
   case 'mTab':M.mem=b.dataset.t;renderMgmt();break;
   case 'memBot':M.memBot=b.dataset.b;renderMgmt();break;
   case 'memOk':{MEMT.find(m=>m.id===b.dataset.id).st='ok';renderMgmt();toast('已确认，写入长期记忆');break}
   case 'memNo':{MEMT.splice(MEMT.findIndex(m=>m.id===b.dataset.id),1);renderMgmt();toast('已丢弃');break}
   case 'botSel':M.bot=b.dataset.b;M.botTab='basic';renderMgmt();break;
   case 'botBack':M.bot=null;renderMgmt();break;
   case 'botTab':M.botTab=b.dataset.t;renderMgmt();break;
   case 'libF':M.lib=b.dataset.f;renderMgmt();break;
   case 'admNew':M.newUser=!M.newUser;renderMgmt();break;
   case 'admCreate':M.newUser=false;USERS.push({n:'新用户',role:'内测用户',st:'已邀请',use:'—',sto:'—',last:'未登录'});renderMgmt();toast('已创建，激活链接 24 小时内有效');break;
   case 'admInv':M.inv=[...(M.inv||[['MNTL-7Q2K-****','2 / 5','12/31','¥30 · 5 GB','学弟 A、同学 B']]),['MNTL-'+Math.random().toString(36).slice(2,6).toUpperCase()+'-****','0 / 5','01/31','¥30 · 5 GB','—']];renderMgmt();toast('新邀请码已复制（只显示这一次）');break;
   case 'mcpSel':toast('原型：连接器详情：工具列表、每个工具的权限、最近 50 次调用');break;
  }},true);
document.addEventListener('change',e=>{if(e.target.dataset&&e.target.dataset.act==='autoTog'){AUTO[+e.target.dataset.i].on=e.target.checked;renderSide();toast(e.target.checked?'已开启':'已关闭')}});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&S.mg.s&&!document.querySelector('.lmodal')){S.mg.s=null;renderMgmt()}if((e.metaKey||e.ctrlKey)&&e.key==='k'){e.preventDefault();S.mg.s=S.mg.s?null:'memory';renderMgmt()}});

/* ---------- 个人日常 v2：通用的 收件箱 / 集合 / 例程 ---------- */
P.layers2='<path d="m12 3 9 5-9 5-9-5z"/><path d="m3 13 9 5 9-5"/>';
P.repeat2='<path d="M17 2l4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14M7 22l-4-4 4-4"/><path d="M21 13v1a4 4 0 0 1-4 4H3"/>';
P.filter='<path d="M3 4h18l-7 9v6l-4 2v-8z"/>';
P.download='<path d="M12 3v12M7 10l5 5 5-5M5 21h14"/>';
P.table='<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M9 4v16"/>';
/* 集合：用户自定义的数据表。个人档案只是其中之一 */
const COLLS=[
 {id:'profile',n:'个人档案',ic:'user',desc:'经历、获奖、项目、技能，写简历和申请材料用',read:'所有接入的 Bot',fields:['时间','名称','类别','证明'],
  rows:[['2026.11','校级一等奖学金','获奖','',0,'和研究伙伴的对话 · 12/17，已确认'],['2026.07–09','某实验室 研究实习生','经历','',0,'和日程助手的对话 · 12/10，已确认'],['2026.05','全国大学生数学建模竞赛 省一等奖','获奖','证书.pdf'],['2026 –','Edge-Aware 长尾场景图预测（一作，在投）','项目','研究 · 3DSSG'],['2025.09 –','某大学 硕士 · 计算机 · GPA 3.8','教育','成绩单.pdf'],['—','英语 CET-6 586','技能','证书.pdf']],tpl:['简历','奖学金申请 · 个人事迹','个人陈述','获奖清单']},
 {id:'contacts',n:'联系人',ic:'users',desc:'人和关系、生日、上次联系',read:'日程助手、生活助理',fields:['姓名','关系','生日','上次联系'],rows:[['王老师','导师','—','12/15 组会'],['师兄 L','同组','03-12','12/17 邮件'],['妈妈','家人','08-21','12/16 电话',0,'和生活助理的对话 · 12/16，已确认']],tpl:['节日问候清单']},
 {id:'accounts',n:'账号与会员',ic:'key',desc:'服务、到期、续费方式（不存密码）',read:'生活助理',fields:['服务','到期','费用','续费'],rows:[['云服务器','2027-01-05','¥99 / 月','自动续费'],['视频会员','2026-12-28','¥25 / 月','手动'],['域名 effaf.me','2027-06-30','¥70 / 年','手动']],tpl:['本月订阅支出']},
 {id:'ids',n:'证件',ic:'shield',desc:'证件到期；号码为私密字段，不发给模型',read:'只有我',fields:['证件','号码','到期'],rows:[['身份证','私密','2031-04-02'],['护照','私密','2027-02-14'],['学生证','私密','2027-06-30']],tpl:[]},
 {id:'things',n:'物品与保修',ic:'briefcase',desc:'买了什么、保修到哪天、凭证在哪',read:'生活助理',fields:['物品','购买','价格','保修到期'],rows:[['显示器','2026-03-02','¥1,299','2029-03-02'],['机械键盘','2026-11-11','¥459','2027-11-11',0,'邮件 · 订单确认，已确认']],tpl:['保修清单']},
 {id:'reading',n:'读书与观影',ic:'book',desc:'读了什么、想读什么、一句话感受',read:'所有接入的 Bot',fields:['名称','类型','状态','感受'],rows:[['《深度学习》','书','在读','第 9 章卷积写得清楚'],['某纪录片','视频','想看','']],tpl:['年度书单']}];
const CTPL=[['日记 / 情绪','heart'],['健康记录','heart'],['记账','chart'],['投递与面试','briefcase'],['课程与成绩','cap'],['旅行','globe'],['自定义字段','table']];
/* 收件箱：Bot 从聊天、邮件、文件里捕获的所有东西，统一在这里确认并分发 */
const INBOX=[{id:'i1',kind:'coll',to:'profile',text:'获得校级一等奖学金（2026.11）',src:'和研究伙伴的对话 · 12/17 22:14',quote:'对了，我拿到校一等奖学金了',by:'pf'},
 {id:'i2',kind:'todo',to:'todo',text:'回复师兄关于数据集的邮件',due:'明天',src:'邮件 · 12/18 09:20',by:'nw'},
 {id:'i3',kind:'event',to:'cal',text:'12/22 14:00 论文讨论',src:'和研究伙伴的对话 · 12/18',quote:'下周二下午两点再讨论一次',by:'sc'},
 {id:'i4',kind:'coll',to:'things',text:'机械键盘 · ¥459 · 保修到 2027-11-11',src:'邮件 · 订单确认',by:'lf'},
 {id:'i5',kind:'goal',to:'g1',text:'里程碑「八股」进展：MySQL 第 1 章考核 90%',src:'学习 · 考核结果',by:'co'},
 {id:'i6',kind:'coll',to:'contacts',text:'妈妈 · 上次联系 12/16 电话',src:'和生活助理的对话 · 12/16',by:'lf'},
 {id:'i7',kind:'memory',to:'memory',text:'讨厌早上 9 点前开会',src:'和日程助手的对话 · 12/12',by:'sc'}];
function pfTpls(picked){return ['简历','奖学金申请 · 个人事迹','个人陈述','获奖清单','本月订阅支出','保修清单']}
function goalAdvice(g){return '日程助手：「完成论文并投稿」还剩 17 天、进度 72%。按现在的速度会晚 3 天；建议把消融实验排到这周末，并把周二的论文讨论提前。'}
function weekText(){return '第 34 轮 mR@50 到 26.47；八股 MySQL 第 1 章考核 90%；运动 2 次。卡在：消融实验排不上 GPU。'}
function vReadOpts(c){return `<option>${c.read}</option><option>所有接入的 Bot</option><option>只有我</option>`}
function inOpts(it){return [['todo','待办'],['cal','日程'],['g1','目标：秋招'],['memory','记忆'],...COLLS.map(c=>[c.id,'集合：'+c.n])]}
const IK={todo:['待办','check2'],event:['日程','cal'],coll:['集合','table'],goal:['目标进展','flagS'],memory:['记忆','brain']};
/* 例程：触发 + 步骤 + 执行者 + 监督 + 输出。AI 热点、台账、日报都是例程 */
const STEPK={collect:['收集','download','--accent'],filter:['筛选','filter','--violet'],device:['设备操作','monitor','--teal'],generate:['生成','wand','--accent'],write:['写入','table','--ok'],confirm:['等你确认','hand','--amber'],send:['发送','send','--rose']};
const RTPL=[['资讯订阅','news','从网页、RSS、arXiv 收集 → 按你的研究和目标筛选 → 生成简报 → 发到通道'],['网页操作','monitor','在你的设备浏览器里填表、上传、提交；敏感操作前停下'],['网页监控','eye','定期打开某个页面，有变化就通知或存档（成绩、公告、价格）'],['汇总报告','send','汇总各工作面的进展 → 日报 / 周报 / 月报 → 给你看后发送'],['到期提醒','bell','集合里的日期字段（证件、会员、保修）到期前提醒'],['从聊天整理','chat','把聊天里出现的某类信息整理进集合'],['空白','plus','自己拼步骤']];
const ROUT=[
 {id:'news',n:'每日 AI 热点',tpl:'资讯订阅',bot:'nw',trig:['time','每天 08:00'],mode:'auto',st:'ok',last:'今天 08:00 · 6 条 · 微信重试中',out:'digest',
  steps:[['collect','arXiv、GitHub、官方博客、6 个 RSS；主题：多模态、3D 视觉、Agent、求职'],['filter','按你的研究、学习、目标给每条打分，取前 6 条，写「和你的关系」'],['generate','模板：资讯简报'],['send','邮箱、飞书、QQ、微信']]},
 {id:'ledger',n:'每周台账',tpl:'网页操作',bot:'wk',trig:['time','每周五 16:30'],mode:'watch',st:'wait',last:'今天 16:30 · 停在提交前',out:'live',
  steps:[['collect','本周日历、实验记录、已完成的待办'],['device','实验室工作站 · Chrome（已登录）：打开在线表格，定位本周，填 4 行'],['confirm','点「提交」前停下等你确认'],['write','截图存资料库，结果写进日报']]},
 {id:'daily',n:'每日汇报',tpl:'汇总报告',bot:'sc',trig:['time','每天 21:00（当天有操作时）'],mode:'confirm',st:'draft',last:'今天 · 草稿待确认',out:'report',
  steps:[['collect','今天各工作面：完成的事、Bot 代办、明天日程、需要你处理的'],['generate','模板：日报（按你改过的写法）'],['confirm','发送前给你看'],['send','邮箱、飞书']]},
 {id:'expire',n:'证件、会员、保修到期提醒',tpl:'到期提醒',bot:'lf',trig:['cond','集合「证件」「账号与会员」「物品与保修」的到期字段：前 30 天、前 7 天'],mode:'auto',st:'ok',last:'12/14 · 视频会员 12/28 到期',out:'none',
  steps:[['collect','读 3 个集合的到期字段'],['filter','只提醒 30 天和 7 天两档'],['send','手机推送、微信']]},
 {id:'grade',n:'成绩出来就存档',tpl:'网页监控',bot:'wk',trig:['cond','教务系统成绩页有变化（1 月 10 日起每天 10:00 检查）'],mode:'auto',st:'idle',last:'未开始',out:'none',
  steps:[['device','我的笔记本 · Chrome：打开成绩页，和上次比较'],['generate','有变化时导出成绩单 PDF'],['write','存资料库；更新集合「个人档案」（GPA）'],['send','手机推送']]},
 {id:'reimb',n:'收到报销邮件就准备报销单',tpl:'网页操作',bot:'wk',trig:['event','邮箱收到含「报销」「发票」的邮件'],mode:'step',st:'off',last:'12/09 你取消了',out:'none',
  steps:[['collect','邮件里的发票附件'],['device','财务系统：新建报销单、上传发票、填事由金额'],['confirm','提交前停下'],['send','提交后通知你']]}];
const TRIGK={time:['定时','clock'],event:['事件','bolt'],cond:['条件','eye'],manual:['手动','hand']};
const STK={ok:['正常','run'],wait:['等你确认','f-open'],draft:['草稿待确认','f-open'],idle:['未开始',''],off:['已关闭','']};
S.life.coll=S.life.coll||'profile';S.life.rt=S.life.rt||'ledger';S.life.rtView='run';
/* 收件箱面板 */
PANEL_EXTRA.inbox=()=>{const by=k=>INBOX.filter(i=>i.kind===k).length;
  return `<div class="pad inbx"><div class="pfh"><div><h2 style="margin:0">收件箱</h2><p class="small muted" style="margin:2px 0 0">Bot 从聊天、邮件、文件、各工作面里捕获的东西都先到这里。你确认放到哪里，Bot 会学你的习惯，以后少问。</p></div><button class="btn sm2" data-act="toast" data-msg="原型：捕获规则：每种东西从哪里来、怎么识别、默认放哪、哪些直接入库不用问">${ic('sliders',14)}捕获规则</button></div>
   <div class="tchips">${Object.entries(IK).map(([k,[n,i]])=>`<span class="tchip nob" aria-pressed="true">${ic(i,12)} ${n} ${by(k)}</span>`).join('')}</div>
   <ul class="inl">${INBOX.map(it=>{const [kn,ki]=IK[it.kind];return `<li><span class="ink">${ic(ki,15)}</span><span class="inm"><b>${esc(it.text)}</b>${it.quote?`<q>${esc(it.quote)}</q>`:''}<small class="muted">${av(it.by,1)} ${BOT[it.by].n} · ${esc(it.src)}</small></span>
     <label class="sr-only" for="to-${it.id}">放到</label><select id="to-${it.id}" class="field inTo">${inOpts(it).map(([v,n])=>`<option value="${v}" ${v===it.to?'selected':''}>${n}</option>`).join('')}</select>
     <span class="inb"><button class="btn primary sm2" data-act="inOk" data-id="${it.id}">放进去</button><button class="iconbtn sm" data-act="inNo" data-id="${it.id}" aria-label="不要">${ic('x',13)}</button></span></li>`}).join('')||'<li class="muted">都处理完了</li>'}</ul>
   <p class="small muted">直接入库、不用问的：日历邀请、你自己说「记一下」的东西、学习考核结果。其余都先到这里。</p></div>`};
/* 集合面板 */
PANEL_EXTRA.vault=()=>{const c=COLLS.find(x=>x.id===S.life.coll)||COLLS[0];const pend=COLLS.reduce((n,x)=>n+x.rows.filter(r=>r[4]).length,0);
  return `<div class="pad pfl"><div class="pfh"><div><h2 style="margin:0">集合</h2><p class="small muted" style="margin:2px 0 0">你自己的数据表。Bot 从聊天、邮件、文件里往里记（先进收件箱），按权限读取；任何集合都能拿来生成文档、设到期提醒。</p></div><span style="display:flex;gap:6px"><button class="btn sm2" data-act="vNew">${ic('plus',14)}新集合</button><button class="btn primary sm2" data-act="pfGen">${ic('wand',14)}用数据生成文档</button></span></div>
   ${S.life.vNew?`<div class="mgcard"><b>新建集合</b><p class="small muted" style="margin:4px 0 8px">从模板开始，或者说一句：「帮我建一个记录投递进度的表，有公司、岗位、投递日期、状态」</p><div class="tchips">${CTPL.map(([n,i])=>`<button class="tchip nob" data-act="vTpl" data-n="${n}">${ic(i,12)} ${n}</button>`).join('')}</div><div class="qadd" style="margin-top:8px"><input class="field" placeholder="用一句话描述你要记什么"><button class="btn primary sm2" data-act="vTpl" data-n="投递与面试">生成字段</button></div></div>`:''}
   ${INBOX.some(i=>i.kind==='coll')?`<div class="kfollow">${ic('inbox',14)}<span style="flex:1">收件箱里有 ${INBOX.filter(i=>i.kind==='coll').length} 条等着放进集合</span><button class="btn sm2" data-act="dOpen" data-p="inbox">去收件箱</button></div>`:''}
   <div class="pfb"><nav class="pfnav">${COLLS.map(x=>`<button aria-pressed="${x.id===c.id}" data-act="vSel" data-id="${x.id}">${ic(x.ic,15)}<span style="flex:1">${x.n}</span><span class="muted small">${x.rows.length}</span>${x.rows.some(r=>r[4])?'<i class="dotp"></i>':''}</button>`).join('')}</nav>
    <div class="pfc"><div class="row"><b>${c.n}</b><span class="small muted">${c.desc}</span></div>
     <div class="vmeta"><span class="small muted">字段</span>${c.fields.map((f,i)=>`<span class="pill2">${f}${c.id==='ids'&&i===1?' · 私密':''}</span>`).join('')}<button class="link small" data-act="vFields" data-c="${c.id}">编辑字段</button><span class="small muted" style="margin-left:auto">谁能读：</span><select class="field vRead" data-c="${c.id}" style="width:auto;height:28px;font-size:12px" aria-label="谁能读">${vReadOpts(c)}</select></div>
     <div class="tablewrap"><table class="ptab vtab"><thead><tr>${c.fields.map(f=>`<th scope="col">${f}</th>`).join('')}<th scope="col">来源</th></tr></thead><tbody>${c.rows.map((r,i)=>`<tr class="${r[4]?'pend':''}" data-act="vEdit" data-c="${c.id}" data-i="${i}">${c.fields.map((_,j)=>`<td>${r[j]==='私密'?`<button class="link muted small" data-act="vReveal" data-c="${c.id}" data-i="${i}">${ic('key',11)} 私密</button>`:esc(r[j]||'')}</td>`).join('')}<td class="small muted">${r[4]?`<span class="tpend"><button class="btn sm2" data-act="vOk" data-c="${c.id}" data-i="${i}">确认</button><button class="iconbtn sm" data-act="vNo" data-c="${c.id}" data-i="${i}" aria-label="不要">${ic('x',12)}</button></span>`:esc(r[5]||'手动')}</td></tr>`).join('')}</tbody></table></div>
     <div class="vfoot"><button class="link small" data-act="vAdd" data-c="${c.id}">${ic('plus',12)}加一行</button>${c.fields.some(f=>/到期|生日/.test(f))?`<span class="small">${ic('bell',12)} 「${c.fields.find(f=>/到期|生日/.test(f))}」已接入例程 <button class="link small" data-act="rtOpen" data-id="expire">到期提醒</button></span>`:''}${c.tpl.length?`<span class="small muted">可生成：${c.tpl.join('、')}</span>`:''}</div></div></div></div>`};
/* 生成文档：任意集合 + 任意模板 */
pfGenModal=function(){document.getElementById('pfgen')?.remove();const d=document.createElement('div');d.id='pfgen';d.className='lmodal';const t=S.life.pfT||'简历';const picked=S.life.gColls||['profile'];
  const used=COLLS.filter(c=>picked.includes(c.id)).flatMap(c=>c.rows.filter(r=>!r[4]).map(r=>[c,r]));
  d.innerHTML=`<div class="lmbox" style="max-width:900px"><div class="lmh"><h3>用数据生成文档</h3><button class="iconbtn sm" data-act="pfgClose" aria-label="关闭">${ic('x',16)}</button></div>
   <div class="exf"><span style="width:60px">模板</span><div class="tchips">${pfTpls(picked).map(n=>`<button class="tchip nob" aria-pressed="${n===t}" data-act="pfT" data-t="${n}">${n}</button>`).join('')}<button class="tchip nob" data-act="toast" data-msg="原型：上传 Word 模板或学校的申请表，Bot 识别要填的栏位">${ic('upload',12)} 用我的模板</button></div></div>
   <div class="exf"><span style="width:60px">数据</span><div class="tchips">${COLLS.map(c=>`<button class="tchip nob" aria-pressed="${picked.includes(c.id)}" data-act="gColl" data-id="${c.id}">${ic(c.ic,12)} ${c.n}</button>`).join('')}</div></div>
   <div class="pfgen"><div><b class="small">用到的条目 ${used.length}（取消勾选就不用）</b><ul class="pfuse">${used.map(([c,r])=>`<li><label class="chk"><input type="checkbox" checked> ${esc(r[1]||r[0])}</label><small class="muted">${c.n}</small></li>`).join('')}</ul><p class="small muted">待确认的条目、私密字段不会发给模型；私密字段只在你本机导出时填入。</p></div>
    <div class="pfprev"><b>${t}</b><p>${used.slice(0,4).map((u,i)=>`${esc(u[1][1]||u[1][0])}<sup class="cite">${i+1}</sup>`).join('；')}……</p><p class="small muted">每句的上标对应一条数据；没有依据的内容不会写进去。生成后在协同文档里打开，可以继续改或让 AI 改。</p></div></div>
   <div class="impbtns"><button class="btn sm2" data-act="toast" data-msg="原型：导出 Word / PDF">导出</button><button class="btn primary sm2" data-act="pfgSave">存到资料库并打开</button></div></div>`;document.body.appendChild(d)};
/* 例程面板 */
function rtOut(r){if(r.out==='digest')return PANEL_EXTRA.digest().replace('<div class="pad digest">','<div class="digest">');if(r.out==='report')return PANEL_EXTRA.dreport().replace('<div class="pad rep">','<div class="rep">');
  if(r.out==='live'){S.life.op='ledger';const h=PANEL_EXTRA.ops();const i=h.indexOf('<div class="opgrid">');const j=h.lastIndexOf('</div></div></div></div></div>');return i>0?h.slice(i,j+12):''}
  return `<p class="small muted">这个例程没有可预览的输出；运行记录见下方。</p>`}
PANEL_EXTRA.routines=()=>{const L=S.life;const r=ROUT.find(x=>x.id===L.rt);const v=L.rtView;
  const list=`<div class="rtl"><div class="qadd"><label class="sr-only" for="rtNl">用一句话创建例程</label><input id="rtNl" class="field" placeholder="用一句话：每周五下午把本周工作填进台账 / 成绩出了告诉我"><button class="btn primary sm2" data-act="rtNl">创建</button></div>
   ${ROUT.map(x=>`<button class="opi" aria-pressed="${x.id===r.id}" data-act="rtOpen" data-id="${x.id}"><span class="rti">${ic(TRIGK[x.trig[0]][1],14)}</span><span style="flex:1;min-width:0"><b>${x.n}</b><small class="muted">${x.trig[1]} · ${BOT[x.bot].n} · ${x.tpl}</small></span><span class="pill2 ${STK[x.st][1]}">${STK[x.st][0]}</span></button>`).join('')}
   <details class="rttpl"><summary class="small"><b>从模板新建</b></summary>${RTPL.map(([n,i,d])=>`<button class="rtt" data-act="rtTpl" data-n="${n}">${ic(i,14)}<span><b>${n}</b><small class="muted">${d}</small></span></button>`).join('')}</details></div>`;
  const tabs=`<div class="seg2">${[['run','最近运行'],['edit','设置'],['hist','运行记录']].map(([k,n])=>`<button aria-pressed="${v===k}" data-act="rtView" data-v="${k}">${n}</button>`).join('')}</div>`;
  const flow=`<ol class="rtflow"><li class="trig"><span class="sk" style="--sc:var(--fg)">${ic(TRIGK[r.trig[0]][1],13)} ${TRIGK[r.trig[0]][0]}</span><span>${r.trig[1]}</span></li>${r.steps.map(([k,d],i)=>`<li><span class="sk" style="--sc:var(${STEPK[k][2]})">${ic(STEPK[k][1],13)} ${STEPK[k][0]}</span><span>${d}</span>${v==='edit'?`<span class="rtsa"><button class="iconbtn sm" aria-label="上移">↑</button><button class="iconbtn sm" data-act="toast" data-msg="原型：编辑这一步" aria-label="编辑">${ic('pen',12)}</button></span>`:''}</li>`).join('')}${v==='edit'?`<li class="addst"><span class="small muted">加一步</span>${Object.entries(STEPK).map(([k,[n,i,c]])=>`<button class="sk" style="--sc:var(${c})" data-act="toast" data-msg="原型：加一步「${n}」">${ic(i,12)} ${n}</button>`).join('')}</li>`:''}</ol>`;
  let body='';
  if(v==='run')body=`${flow}<div class="rtout"><div class="row"><b>${r.last}</b>${r.st==='wait'||r.st==='draft'?'<span class="pill2 f-open">等你</span>':''}</div>${rtOut(r)}</div>`;
  if(v==='edit')body=`${flow}<div class="bform"><label class="exf"><span style="width:80px">执行者</span><select class="field" style="width:auto">${['sc','wk','nw','lf','pf'].map(b=>`<option ${b===r.bot?'selected':''}>${BOT[b].n}</option>`).join('')}</select></label>
    <div class="exf"><span style="width:80px">监督</span><div class="seg2">${[['auto','无人值守'],['watch','看着做'],['step','每步确认'],['confirm','结果先给我看']].map(([k,n])=>`<button aria-pressed="${r.mode===k}" data-act="rtMode" data-m="${k}">${n}</button>`).join('')}</div></div>
    <p class="small muted">无论哪种监督方式，提交、发送、付款、删除这类敏感操作都会停下等你确认；花费超过 ¥1 的单次调用也会先问。</p>
    <label class="exf"><span style="width:80px">失败时</span><select class="field" style="width:auto"><option>重试 1 次，仍失败就通知我</option><option>直接通知我</option></select></label>
    <label class="exf"><span style="width:80px">费用上限</span><input class="field" value="¥0.5 / 次" style="width:120px"></label></div>`;
  if(v==='hist')body=`<ul class="mlog">${[['今天 16:30','停在确认前','4 步完成，截图 4 张','f-open'],['12/11 16:30','完成','5 步 · ¥0.08','run'],['12/04 16:30','完成','5 步 · ¥0.07','run'],['11/27 16:30','失败','在线表格要求重新登录，已通知你','bad2']].map(([t,s,d,c])=>`<li><span class="small muted num">${t}</span><span class="pill2 ${c}">${s}</span><span class="small">${d}</span><button class="link small" data-act="toast" data-msg="原型：查看这次运行的每一步、截图和花费">详情</button></li>`).join('')}</ul>`;
  return `<div class="pad opsw"><div class="ops rtops">${list}<div class="opd"><div class="row"><b style="font-size:17px">${r.n}</b><span class="small muted">${av(r.bot,1)} ${BOT[r.bot].n} · 模板：${r.tpl}</span><span style="margin-left:auto;display:flex;gap:6px"><button class="btn sm2" data-act="rtRun" data-id="${r.id}">${ic('play',13)}现在运行</button><label class="chk"><input type="checkbox" class="rtOn" data-id="${r.id}" ${r.st!=='off'?'checked':''}> 开启</label></span></div>${tabs}${body}</div></div></div>`};
/* 左栏 */
dailyNav=function(){return `<div class="sec-label"><span>今天 · ${+DTODAY.slice(5,7)} 月 ${+DTODAY.slice(8)} 日</span><button data-act="mOpen" data-s="auto">全部自动化</button></div><div class="ltoday">
   <button data-act="dOpen" data-p="cal">${ic('cal',15)}<span>日程</span><em>${EVTS.filter(e=>e.d===DTODAY).length}</em></button>
   <button data-act="dOpen" data-p="todo">${ic('check2',15)}<span>待办</span><em>${TODOS.filter(t=>!t.done&&/今天/.test(t.due)&&!t.pending).length}</em></button>
   <button data-act="dOpen" data-p="inbox">${ic('inbox',15)}<span>收件箱</span><em class="${INBOX.length?'warn':''}">${INBOX.length}</em></button>
   <button data-act="dOpen" data-p="routines">${ic('repeat2',15)}<span>例程等你</span><em class="warn">${ROUT.filter(r=>r.st==='wait'||r.st==='draft').length}</em></button></div>
   <div class="sec-label"><span>例程</span><button data-act="dOpen" data-p="routines">全部 ${ROUT.length}</button></div><div class="navgoal">${ROUT.slice(0,4).map(r=>`<button data-act="rtOpen" data-id="${r.id}"><span>${ic(TRIGK[r.trig[0]][1],11)} ${r.n}</span><small class="muted">${r.trig[1].slice(0,14)} · ${STK[r.st][0]}</small></button>`).join('')}</div>
   <div class="sec-label"><span>目标</span><button data-act="dOpen" data-p="goals">全部</button></div><div class="navgoal">${GOALS.map(g=>{const p=g.ms.reduce((s,m)=>s+m.p,0)/g.ms.length;return `<button data-act="gSel" data-id="${g.id}"><span>${esc(g.title)}</span><i class="bar"><b style="width:${Math.round(p*100)}%;background:${g.color}"></b></i></button>`}).join('')}</div>`};
/* 待办的「Bot 记下的」并入收件箱 */
for(let i=TODOS.length-1;i>=0;i--)if(TODOS[i].pending)TODOS.splice(i,1);
const _todo=PANEL_EXTRA.todo;PANEL_EXTRA.todo=()=>_todo().replace(/<button aria-pressed="[^"]*" data-act="tTab" data-t="inbox">[\s\S]*?<\/button>/,'').replace('</div>\n   ','</div><button class="link small" data-act="dOpen" data-p="inbox" style="align-self:flex-start">'+ic('inbox',12)+' Bot 记下的待办在收件箱里</button>\n   ');
MSG.daily.wk[0].card='<button class="ref" data-act="rtOpen" data-id="ledger">'+ic('monitor',15)+'<span style="flex:1">例程：每周台账</span><span class="small muted">等你确认</span></button>';
MSG.daily.pf=[{by:'pf',t:'昨天',text:'你在和研究伙伴聊天时提到「拿到了校一等奖学金」，我放进了收件箱，建议记到集合「个人档案」。',card:'<button class="ref" data-act="dOpen" data-p="inbox">'+ic('inbox',15)+'<span style="flex:1">收件箱 · 7 条待处理</span></button>'}];
WS.daily.convs.find(c=>c.id==='pf').st='收件箱里 2 条等你放进集合';
/* 事件 */
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const L=S.life;
  switch(b.dataset.act){
   case 'inOk':{const i=INBOX.findIndex(x=>x.id===b.dataset.id);const it=INBOX[i];const to=document.getElementById('to-'+it.id).value;INBOX.splice(i,1);
     const c=COLLS.find(x=>x.id===to);if(c){const row=c.fields.map((_,j)=>j===1?it.text:j===0?'—':'');row[4]=0;row[5]=it.src+'，已确认';c.rows.unshift(row)}if(to==='todo')TODOS.unshift({id:Date.now(),t:it.text,due:it.due||'今天',pri:2,src:it.src,done:false});if(to==='cal')EVTS.push({d:'2026-12-22',t:'14:00',title:'论文讨论',k:'meet',by:'rp'});
     renderMain();renderSide();toast('已放进'+(c?'集合「'+c.n+'」':{todo:'待办',cal:'日历',memory:'记忆',g1:'目标进展'}[to]));break}
   case 'inNo':{INBOX.splice(INBOX.findIndex(x=>x.id===b.dataset.id),1);renderMain();renderSide();toast('已丢弃，Bot 以后少记这类');break}
   case 'vSel':L.coll=b.dataset.id;renderMain();break;
   case 'vNew':L.vNew=!L.vNew;renderMain();break;
   case 'vTpl':{const n=b.dataset.n;COLLS.push({id:'c'+Date.now(),n,ic:'table',desc:'刚创建 · 字段由 Bot 按你的描述生成，可改',read:'只有我',fields:n==='投递与面试'?['公司','岗位','投递日期','状态']:['日期','内容','备注'],rows:[],tpl:[]});L.coll=COLLS[COLLS.length-1].id;L.vNew=false;renderMain();toast('已创建集合「'+n+'」；Bot 会从聊天里识别相关内容放进收件箱');break}
   case 'vOk':{const r=COLLS.find(x=>x.id===b.dataset.c).rows[+b.dataset.i];r[4]=0;r[5]=(r[5]||'')+'，已确认';renderMain();renderSide();break}
   case 'vNo':{COLLS.find(x=>x.id===b.dataset.c).rows.splice(+b.dataset.i,1);renderMain();break}
   case 'vFields':toast('原型：增删字段，设类型（文本、日期、金额、文件、私密）');break;
   case 'vAdd':toast('原型：加一行，可附文件');break;
   case 'vReveal':toast('原型：查看私密字段需要再输一次密码');break;
   case 'gColl':{const a=L.gColls||(L.gColls=['profile']);const i=a.indexOf(b.dataset.id);i<0?a.push(b.dataset.id):a.splice(i,1);pfGenModal();break}
   case 'rtOpen':if(S.mg&&S.mg.s){S.mg.s=null;renderMgmt()}L.rt=b.dataset.id;L.rtView='run';S.ws='daily';openPanel('routines');render();break;
   case 'rtView':L.rtView=b.dataset.v;renderMain();break;
   case 'gSplit':toast('原型：拆成待办，加进日历');break;case 'gMs':toast('原型：添加里程碑（标题、截止日、关联研究 / 学习 / 待办）');break;case 'gPlan':toast('已把 2 个时间块加进日历草稿，等你确认');break;case 'gWeek':toast('已记录本周检查，并更新里程碑进度');break;case 'gMsEdit':break;
   case 'dSync':toast('原型：订阅到手机日历，或导入 .ics');break;
   case 'rtRun':toast('已开始运行');break;
   case 'rtMode':ROUT.find(x=>x.id===L.rt).mode=b.dataset.m;renderMain();break;
   case 'rtTpl':case 'rtNl':{const v=document.getElementById('rtNl')?.value.trim();const n=b.dataset.n||'网页操作';const nr={id:'r'+Date.now(),n:v||('新例程 · '+n),tpl:n,bot:n==='资讯订阅'?'nw':n==='汇总报告'?'sc':n==='网页操作'||n==='网页监控'?'wk':'lf',trig:[/每|周|天|点/.test(v||'')?'time':'manual',v?(v.match(/每[^，,把让]*/)||['手动运行'])[0]:'手动运行'],mode:n==='网页操作'?'watch':'confirm',st:'idle',last:'还没运行',out:'none',
     steps:n==='网页操作'||/表|台账|填/.test(v||'')?[['collect','从日历、待办、工作面收集要填的内容'],['device','选择设备和浏览器：打开目标网页并填写'],['confirm','提交前停下等你确认'],['write','截图留档']]:n==='资讯订阅'?[['collect','选择来源'],['filter','按你的兴趣筛选'],['generate','生成简报'],['send','选择通道']]:[['collect','选择数据来源'],['generate','选择模板'],['confirm','给你看'],['send','选择通道']]};
     ROUT.unshift(nr);L.rt=nr.id;L.rtView='edit';renderMain();renderSide();toast('已按描述起草步骤，检查后开启');break}
  }});

/* ---------- 管理中心按工作面划分：先选「全局 / 某个工作面」，再选设置项 ---------- */
const WSB={research:['rp','ex','cd'],learning:['co','rp'],daily:['sc','lf','wk','nw','pf']};
const ALLB=['rp','ex','cd','co','sc','lf','wk','nw','pf'];
S.mg.ws=S.mg.ws||'all';
const WSEC=[['wsov','概览与默认','grid'],['bots','Bot','users'],['memory','记忆','brain'],['connectors','连接器','plug'],['auto','自动化','clock'],['channels','通知去向','send'],['library','资料','cloud'],['usage','用量','chart']];
const GSEC=[['channels','通道与凭证','send'],['models','模型供应商','chat'],['memory','全部记忆','brain'],['bots','全部 Bot','users'],['auto','全部自动化','clock'],['connectors','全部连接器','plug'],['library','资料库','cloud'],['usage','用量与上限','chart'],['account','账号与安全','key'],['admin','用户与邀请（管理员）','key']];
const inWs=b=>S.mg.ws==='all'||(WSB[S.mg.ws]||[]).includes(b);
/* 临时过滤共享数组，渲染完恢复 */
function withScope(fn){if(S.mg.ws==='all')return fn();const bak=[[AUTO,AUTO.slice()],[MCP,MCP.slice()],[SUBS,SUBS.slice()],[MEMT,MEMT.slice()]];
  AUTO.splice(0,AUTO.length,...bak[0][1].filter(a=>inWs(a.bot)));MCP.splice(0,MCP.length,...bak[1][1].filter(m=>m.bots.some(inWs)));SUBS.splice(0,SUBS.length,...bak[2][1].filter(s=>s[1]==='—'||inWs(s[1])));
  const mb={rp:'m2',sc:'m4'};MEMT.splice(0,MEMT.length,...bak[3][1].filter(m=>S.mg.ws==='research'?/3DSSG|研究/.test(m.sc+m.bots):S.mg.ws==='learning'?/学习/.test(m.sc+m.bots):/个人|日程|生活|档案|办事/.test(m.sc+m.bots)));
  try{return fn()}finally{bak.forEach(([a,c])=>a.splice(0,a.length,...c))}}
const wsName=w=>w==='all'?'全局':WS[w].name;
mgShell=function(body){const s=S.mg.s,w=S.mg.ws;const secs=w==='all'?GSEC:WSEC;
  return `<div class="mgbox" role="dialog" aria-label="设置"><div class="mgtop"><b>${ic('gear',16)} 设置</b><span class="small muted">${wsName(w)} › ${(secs.find(x=>x[0]===s)||['',''])[1]}</span><label class="ksearch" style="margin-left:16px">${ic('searchS',13)}<span class="sr-only">搜索设置</span><input placeholder="搜索设置、Bot、文件"></label><button class="iconbtn" data-act="mClose" aria-label="关闭" style="margin-left:auto">${ic('x',18)}</button></div>
  <div class="mgb"><nav class="mgnav"><div class="small muted mgg">范围</div><div class="wsscope">${[['all','全局','globe','账号、模型、通道凭证、实例']].concat(Object.entries(WS).map(([k,v])=>[k,v.name,v.icon,v.sub])).map(([k,n,i,sub])=>`<button aria-current="${k===w}" data-act="mWs" data-w="${k}">${ic(i,16)}<span><b>${n}</b><small class="muted">${sub}</small></span></button>`).join('')}<button data-act="toast" data-msg="原型：新建工作面：名称、图标、从模板（科研 / 学习 / 日常 / 空白）带出默认 Bot 和面板">${ic('plus',16)}<span><b>新工作面</b></span></button></div>
   <div class="small muted mgg">${wsName(w)}的设置</div>${secs.map(([k,n,i])=>`<button aria-current="${k===s}" data-act="mOpen" data-s="${k}">${ic(i,16)}<span>${n}</span>${k==='memory'&&w!=='research'?'<em>3</em>':k==='channels'&&w==='all'?'<em class="bad">1</em>':''}</button>`).join('')}</nav><main class="mgmain">${body}</main></div></div>`};
/* 工作面概览与默认 */
SEC.wsov=()=>{const w=S.mg.ws,v=WS[w];const bots=WSB[w];const presets=Object.keys(PRESETS[w]||{});
  return mgH(v.name+' · 概览与默认','这个工作面自己的设置。这里没设的项沿用「全局」。',`<button class="btn sm2" data-act="toast" data-msg="原型：归档工作面（数据保留，可恢复）">归档</button>`)+
  `<div class="bform">${[['名称',v.name],['说明',v.sub]].map(([k,x])=>`<label class="exf"><span style="width:110px">${k}</span><input class="field" value="${esc(x)}"></label>`).join('')}
   <label class="exf"><span style="width:110px">图标</span><span style="display:flex;gap:6px">${['book','cap','cal','flask','briefcase','heart'].map(i=>`<button class="iconbtn" aria-pressed="${i===v.icon}">${ic(i,16)}</button>`).join('')}</span></label>
   <label class="exf"><span style="width:110px">默认布局</span><select class="field" style="width:auto">${presets.map(p=>`<option>${p}</option>`).join('')}</select></label>
   <label class="exf"><span style="width:110px">默认模型</span><select class="field" style="width:auto"><option>沿用全局（deepseek-v3）</option><option>qwen2.5-14b（本地，省钱）</option><option>deepseek-r1（质量优先）</option></select></label>
   <label class="exf"><span style="width:110px">记忆范围</span><select class="field" style="width:auto"><option>本工作面私有，个人偏好共享</option><option>完全共享</option><option>完全隔离</option></select></label>
   <label class="exf"><span style="width:110px">通知</span><select class="field" style="width:auto"><option>沿用全局免打扰</option><option>工作日 9–18 点才通知</option></select></label>
   <label class="exf"><span style="width:110px">月度上限</span><input class="field" value="${{research:'¥80',learning:'¥40',daily:'¥30'}[w]}" style="width:120px"></label></div>
  <h3 class="mg3">这个工作面里的 Bot</h3><div class="botchips">${bots.map(b=>`<button data-act="botSel2" data-b="${b}">${av(b,1)}${BOT[b].n}${autoBadge(b)}</button>`).join('')}<button data-act="toast" data-msg="原型：把已有 Bot 加进这个工作面，或新建">${ic('plus',12)} 加 Bot</button></div>
  <h3 class="mg3">面板</h3><div class="tchips">${(PGROUP.find(g=>g[0]===({research:'科研',learning:'学习',daily:'日常'})[w])||['',[]])[1].map(p=>`<span class="tchip nob" aria-pressed="true">${ic(PN[p][1],12)} ${PN[p][0]}</span>`).join('')}</div>`};
SEC.account=()=>mgH('账号与安全','登录方式、通行密钥、已登录的设备与会话、数据导出。')+`<div class="chg">${[['密码','上次修改 11/02','修改'],['通行密钥','2 个：笔记本、手机','管理'],['已登录','浏览器 3 · 手机 1','查看与退出'],['设备','实验室工作站、我的笔记本','设备管理'],['数据导出','全部数据打包下载','导出'],['删除账号','需要再次验证身份','删除']].map(([n,d,a])=>`<div class="chc"><b>${n}</b><span class="small muted">${d}</span><span class="fgact"><button class="btn sm2" data-act="toast" data-msg="原型：${a}">${a}</button></span></div>`).join('')}</div>`;
/* 其余设置项按范围过滤 */
['bots','memory','connectors','auto','channels','library','usage'].forEach(k=>{const f=SEC[k];SEC[k]=()=>{let h=withScope(f);if(S.mg.ws!=='all'){h=h.replace(/<p class="small muted">/,`<p class="small muted"><span class="pill2 queue">${wsName(S.mg.ws)}</span> `)}return h}});
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const M=S.mg;
  if(b.dataset.act==='mWs'){M.ws=b.dataset.w;const secs=M.ws==='all'?GSEC:WSEC;if(!secs.some(x=>x[0]===M.s))M.s=secs[0][0];M.bot=null;renderMgmt()}
  if(b.dataset.act==='botSel2'){M.s='bots';M.bot=b.dataset.b;M.botTab='basic';renderMgmt()}
},true);

/* ---------- 设置布局 v2：顶部切换范围，左侧分组导航，内容居中，设置项按「说明在左、控件在右」排 ---------- */
const WSEC2=[['常规',[['wsov','概览与默认','grid']]],['成员与能力',[['bots','Bot','users'],['connectors','连接器','plug'],['auto','自动化','clock']]],['数据',[['memory','记忆','brain'],['library','资料','cloud']]],['通知与消耗',[['channels','通知去向','send'],['usage','用量','chart']]]];
const GSEC2=[['账号',[['account','账号与安全','key']]],['连接',[['channels','通道与凭证','send'],['models','模型供应商','chat'],['connectors','全部连接器','plug']]],['总览',[['bots','全部 Bot','users'],['auto','全部自动化','clock'],['memory','全部记忆','brain'],['library','资料库','cloud'],['usage','用量与上限','chart']]],['实例（管理员）',[['admin','用户与邀请','users']]]];
const srow=(label,help,ctl)=>`<div class="srow"><div class="sl"><b>${label}</b>${help?`<small class="muted">${help}</small>`:''}</div><div class="sc">${ctl}</div></div>`;
const sgroup=(title,rows,extra='')=>`<section class="sgroup">${title?`<h3>${title}</h3>`:''}<div class="sgbox">${rows}</div>${extra}</section>`;
const sel=(opts,w)=>`<select class="field" style="width:${w||'auto'}">${opts.map(o=>`<option>${o}</option>`).join('')}</select>`;
const tog=on=>`<label class="switch"><input type="checkbox" ${on?'checked':''}><span></span></label>`;
mgShell=function(body){const s=S.mg.s,w=S.mg.ws;const groups=w==='all'?GSEC2:WSEC2;const all=groups.flatMap(g=>g[1]);const cur=all.find(x=>x[0]===s)||all[0];
  return `<div class="mgbox" role="dialog" aria-label="设置"><div class="mgtop"><b>${ic('gear',16)} 设置</b>
    <div class="scopetabs" role="tablist" aria-label="范围">${[['all','全局','globe']].concat(Object.entries(WS).map(([k,v])=>[k,v.name,v.icon])).map(([k,n,i])=>`<button role="tab" aria-selected="${k===w}" data-act="mWs" data-w="${k}">${ic(i,15)}${n}</button>`).join('')}<button class="addws" data-act="toast" data-msg="原型：新建工作面：名称、图标、从模板（科研 / 学习 / 日常 / 空白）带出默认 Bot 和面板" aria-label="新工作面">${ic('plus',15)}</button></div>
    <label class="ksearch mgsearch">${ic('searchS',13)}<span class="sr-only">搜索设置</span><input placeholder="搜索设置"></label><button class="iconbtn" data-act="mClose" aria-label="关闭">${ic('x',18)}</button></div>
   <div class="mgb"><nav class="mgnav" aria-label="${wsName(w)}的设置"><div class="mgscope">${w==='all'?ic('globe',14)+' 全局':ic(WS[w].icon,14)+' '+WS[w].name}<small class="muted">${w==='all'?'对所有工作面生效':'没设的项沿用全局'}</small></div>
    ${groups.map(([g,items])=>`<div class="small muted mgg">${g}</div>${items.map(([k,n,i])=>`<button aria-current="${k===cur[0]}" data-act="mOpen" data-s="${k}">${ic(i,15)}<span>${n}</span>${k==='memory'?'<em>3</em>':k==='channels'&&w==='all'?'<em class="bad">1</em>':''}</button>`).join('')}`).join('')}</nav>
    <main class="mgmain"><div class="mgin">${body}</div></main></div></div>`};
/* 范围切换时保留当前项（如果新范围也有） */
const mgSecKeys=g=>g.flatMap(x=>x[1]).map(x=>x[0]);
document.addEventListener('click',e=>{const b=e.target.closest('[data-act="mWs"]');if(!b)return;e.stopImmediatePropagation();const M=S.mg;M.ws=b.dataset.w;const ks=mgSecKeys(M.ws==='all'?GSEC2:WSEC2);if(!ks.includes(M.s))M.s=ks[0];M.bot=null;renderMgmt()},true);
/* 概览与默认：设置行 */
SEC.wsov=()=>{const w=S.mg.ws,v=WS[w];const bots=WSB[w];const presets=Object.keys(PRESETS[w]||{});
  return mgH(v.name,'这个工作面自己的设置；没设的项沿用全局。')+
  sgroup('基本',srow('名称','',`<input class="field" value="${esc(v.name)}" style="width:260px">`)+srow('说明','显示在左栏工作面列表里',`<input class="field" value="${esc(v.sub)}" style="width:260px">`)+srow('图标','',`<span class="icopick">${['book','cap','cal','flask','briefcase','heart'].map(i=>`<button class="iconbtn" aria-pressed="${i===v.icon}">${ic(i,16)}</button>`).join('')}</span>`)+srow('默认布局','打开这个工作面时用的面板排列',sel(presets)))+
  sgroup('模型与记忆',srow('默认模型','这个工作面里 Bot 聊天和生成用的模型',sel(['沿用全局（deepseek-v3）','qwen2.5-14b（本地，省钱）','deepseek-r1（质量优先）']))+srow('记忆范围','这里产生的记忆别的工作面能不能看到',sel(['本工作面私有，个人偏好共享','完全共享','完全隔离']))+srow('从聊天自动记录','Bot 识别到的东西先进收件箱',tog(true)))+
  sgroup('通知与消耗',srow('通知时段','',sel(['沿用全局免打扰','工作日 9–18 点才通知','不通知，只进收件箱']))+srow('月度上限','到 80% 提醒，到 100% 暂停后台任务',`<input class="field" value="${{research:'¥80',learning:'¥40',daily:'¥30'}[w]}" style="width:120px">`))+
  sgroup('成员',`<div class="srow"><div class="sl"><b>Bot</b><small class="muted">头像旁的小标记是定时 / 提醒 / 事件唤醒的数量</small></div><div class="sc wrap">${bots.map(b=>`<button class="bchip" data-act="botSel2" data-b="${b}">${av(b,1)}${BOT[b].n}${autoBadge(b)}</button>`).join('')}<button class="btn sm2" data-act="toast" data-msg="原型：把已有 Bot 加进来，或新建">${ic('plus',12)} 加 Bot</button></div></div>`+srow('面板','「+ 面板」菜单里优先显示',`<span class="wrap">${(PGROUP.find(g=>g[0]===({research:'科研',learning:'学习',daily:'日常'})[w])||['',[]])[1].map(p=>`<span class="pill2">${PN[p][0]}</span>`).join('')}</span>`))+
  sgroup('',srow('归档这个工作面','数据保留，可以随时恢复',`<button class="btn sm2" data-act="toast" data-msg="原型：归档需要再确认一次">归档</button>`),'')};
SEC.account=()=>mgH('账号与安全','登录、设备和你的数据。')+
  sgroup('登录',srow('密码','上次修改 11/02',`<button class="btn sm2" data-act="toast" data-msg="原型：修改密码">修改</button>`)+srow('通行密钥','笔记本、手机',`<button class="btn sm2" data-act="toast" data-msg="原型：管理通行密钥">管理</button>`)+srow('已登录的会话','浏览器 3 · 手机 1',`<button class="btn sm2" data-act="toast" data-msg="原型：查看并退出其他会话">查看</button>`))+
  sgroup('设备',srow('已配对设备','实验室工作站、我的笔记本',`<button class="btn sm2" data-act="toast" data-msg="原型：设备管理">管理</button>`))+
  sgroup('数据',srow('导出全部数据','打包下载对话、记忆、资料库、集合',`<button class="btn sm2" data-act="toast" data-msg="原型：开始导出">导出</button>`)+srow('删除账号','需要再次验证身份，删除后不可恢复',`<button class="btn sm2 danger" data-act="toast" data-msg="原型：删除账号">删除</button>`));

/* ---------- 记忆 v2：浏览 / 待处理 / 共享空间 / 维护 / 审计 / 设置 ---------- */
const TIER={confirmed:['已确认','run','你说过、写过或接受过'],observed:['观察到','queue','Bot 从可信材料推断'],tentative:['暂定','f-open','依据较弱：单次提及、导入、不可信来源']};
const MKIND={fact:'事实',preference:'偏好',decision:'决定',procedure:'流程',result:'结果',profile:'档案',knowledge:'知识',todo:'待办'};
const SCOPEN={personal:['个人','user'],'ws:research':['科研','book'],'ws:learning':['学习','cap'],'ws:daily':['个人日常','cal'],'bot:wk':['办事员私有','monitor'],'bot:sc':['日程助手私有','cal'],'group:lab':['实验室 · 3DSSG 组','users'],'group:family':['家庭','heart']};
const MEMS=[
 {id:'a1',t:'回答用中文、短句；术语第一次出现时附英文',kind:'preference',tier:'confirmed',st:'active',scope:'personal',src:['对话','和研究伙伴 · 12/02','以后都用中文，短一点，术语给个英文'],used:214,last:'今天 13:12',readers:'所有 Bot',
  lin:[['12/02 21:10','add','写入器','从你的原话写入，已确认'],['12/09 03:10','reinforce','夜间维护','另一次对话里又说了一次'],['12/15 10:02','edit','你','补上「术语附英文」']]},
 {id:'a2',t:'研究方向：3D 场景图的长尾关系识别，主要指标 mR@50',kind:'fact',tier:'confirmed',st:'active',scope:'ws:research',src:['研究库','D-01 3DSSG 发展脉络 · rev 3',''],used:96,last:'今天 13:15',readers:'研究伙伴、实验员、代码助手',lin:[['11/12 15:00','add','研究伙伴','读研究库 D-01 后写入'],['11/20 09:00','promote','你','在面板里确认']]},
 {id:'a3',t:'组会时间：每周四 14:00',kind:'fact',tier:'observed',st:'superseded',scope:'ws:research',src:['对话','和日程助手 · 11/28','周四下午两点组会'],used:12,last:'12/11',readers:'日程助手',sup:'a4',lin:[['11/28 16:00','add','日程助手','从对话推断'],['12/18 03:10','supersede','夜间维护','被「每周五 14:00」取代（你在 12/17 确认）']]},
 {id:'a4',t:'组会时间：每周五 14:00（从 12 月起）',kind:'fact',tier:'confirmed',st:'active',scope:'group:lab',src:['共享空间','王老师 · 12/16 通知',''],used:8,last:'今天 13:50',readers:'实验室组全部成员的 Bot',by:'王老师',lin:[['12/16 18:00','add','王老师（共享）','在共享空间发布'],['12/17 09:12','answer','你','回答冲突询问：用新的']]},
 {id:'a5',t:'讨厌早上 9 点前开会',kind:'preference',tier:'tentative',st:'active',scope:'personal',src:['对话','和日程助手 · 12/12','9 点前的会能推就推'],used:0,last:'—',readers:'日程助手',pend:'confirm',lin:[['12/12 20:41','add','日程助手','单次提及，暂定']]},
 {id:'a6',t:'GPU 2 是实验室共享的，晚上 10 点后通常空闲',kind:'fact',tier:'observed',st:'active',scope:'group:lab',src:['对话','和实验员 · 12/15','GPU2 晚上十点以后一般没人用'],used:5,last:'今天 12:00',readers:'实验室组全部成员的 Bot',by:'你',lin:[['12/15 22:30','add','实验员','写入你的个人记忆'],['12/16 09:00','share','你','分享到实验室组（已脱敏：去掉对话原文）']]},
 {id:'a7',t:'数据集划分统一用官方 split v2',kind:'procedure',tier:'confirmed',st:'active',scope:'group:lab',src:['共享空间','师兄 L · 12/10',''],used:31,last:'昨天',readers:'实验室组全部成员的 Bot',by:'师兄 L',lin:[['12/10 11:00','add','师兄 L 的实验员','提交到共享空间'],['12/10 11:20','approve','王老师','管理员批准']]},
 {id:'a8',t:'MySQL：已懂「磁盘 IO 与页」「二叉搜索树」',kind:'knowledge',tier:'observed',st:'active',scope:'ws:learning',src:['知识网','学习 · 自动同步',''],used:18,last:'今天 15:30',readers:'学习教练',lin:[['12/17 16:02','add','知识网同步','接入 2 个已懂节点']]},
 {id:'a9',t:'每周五 17:00 前交台账',kind:'procedure',tier:'confirmed',st:'active',scope:'ws:daily',src:['对话','和日程助手 · 11/28','台账每周五五点前交'],used:6,last:'今天 16:30',readers:'日程助手、办事员',lin:[['11/28 16:05','add','日程助手','从你的原话写入']]},
 {id:'a10',t:'在线表格的台账在第 2 个工作表，按周分块',kind:'procedure',tier:'observed',st:'active',scope:'bot:wk',src:['设备操作','每周台账 · 12/11 运行',''],used:2,last:'今天 16:30',readers:'只有办事员',lin:[['12/11 16:40','add','办事员','运行中观察到']]},
 {id:'a11',t:'对花生过敏',kind:'profile',tier:'confirmed',st:'active',scope:'personal',sens:'健康',src:['对话','和生活助理 · 11/20','我对花生过敏，点外卖注意'],used:3,last:'今天 14:10',readers:'读取前要你批准',lin:[['11/20 12:00','add','生活助理','从你的原话写入；敏感类别']]},
 {id:'a12',t:'ChatGPT 建议：长尾问题可以先试重加权',kind:'result',tier:'tentative',st:'active',scope:'ws:research',src:['导入','ChatGPT 导出 · 11/20',''],used:1,last:'12/01',readers:'研究伙伴',lin:[['11/20 10:00','add','导入','其他助手的说法，暂定']]},
 {id:'a13',t:'2025 年的实习单位',kind:'profile',tier:'observed',st:'expired',scope:'personal',src:['对话','11/01',''],used:0,last:'—',readers:'档案员',lin:[['11/01 10:00','add','档案员',''],['12/01 03:10','expire','夜间维护','有效期到 2025-12-31']]},
 {id:'a14',t:'edge-pool 默认学习率改为 1e-4',kind:'decision',tier:'observed',st:'active',scope:'group:lab',src:['共享空间','师兄 L 的实验员 · 今天',''],used:0,last:'—',readers:'实验室组全部成员的 Bot',by:'师兄 L',pend:'share',lin:[['今天 10:20','propose','师兄 L 的实验员','提议写入共享空间，等管理员批准']]}];
const QUEST=[{id:'q1',newm:'组会改到每周五 14:00',old:'组会时间：每周四 14:00',why:'同一件事两个说法；新的来自共享空间（王老师），旧的来自你的对话',st:'answered',ans:'use_new'},{id:'q2',newm:'晚上 11 点前睡',old:'12 点前睡',why:'目标「身体」里的说法和你 12/16 说的不同',st:'open'}];
const GROUPS={lab:{n:'实验室 · 3DSSG 组',members:[['王老师','管理员'],['你','管理员'],['师兄 L','成员'],['同学 B','成员'],['同学 C','成员']],rule:['成员的 Bot 提交：本人确认后进入','涉及他人或决定类：管理员审批','敏感类别：禁止共享'],items:4},family:{n:'家庭',members:[['你','管理员'],['妈妈','成员']],rule:['成员提交直接进入','敏感类别：本人确认'],items:7}};
const MAUD=[['今天 16:40','bot','wk','召回','a9','个人日常','每周台账 · 运行 #12','允许'],['今天 15:02','bot','sc','写入（暂定）','a5','个人','和日程助手的对话','待确认'],['今天 14:10','bot','lf','读取（敏感）','a11','个人','点外卖','你批准（仅这次）'],['今天 13:50','member','师兄 L 的日程助手','召回（共享）','a4','实验室组','—','允许'],['今天 12:00','member','同学 B 的实验员','召回（共享）','a6','实验室组','—','允许'],['今天 10:20','member','师兄 L 的实验员','提议写入共享','a14','实验室组','—','等管理员审批'],['今天 03:10','system','夜间维护','取代','a3','科研','合并冲突','完成'],['昨天 21:02','bot','cd','读取（敏感）','a11','个人','—','你拒绝'],['昨天 16:02','system','知识网同步','写入','a8','学习','—','完成'],['12/16 09:00','user','你','分享到共享空间','a6','实验室组','已脱敏','完成'],['12/15 10:02','user','你','编辑','a1','个人','—','完成'],['12/14 11:30','bot','nw','召回','a2','科研','AI 热点排序','允许']];
S.mm={space:'me',tab:'browse',scope:'all',tier:'all',kind:'all',q:'',sel:'a6',aud:'all'};
const mById=id=>MEMS.find(m=>m.id===id);
function memCard(m){const [tn,tc]=TIER[m.tier];const sc=SCOPEN[m.scope];return `<button class="mcard ${S.mm.sel===m.id?'on':''} st-${m.st}" data-act="mmSel" data-id="${m.id}"><span class="mct">${esc(m.t)}</span><span class="mcm"><span class="pill2 ${tc}">${tn}</span><span class="small muted">${MKIND[m.kind]}</span><span class="small muted">${ic(sc[1],11)} ${sc[0]}</span>${m.sens?`<span class="pill2 bad2">${ic('key',10)} ${m.sens}</span>`:''}${m.by?`<span class="small muted">贡献：${m.by}</span>`:''}${m.st!=='active'?`<span class="pill2">${{superseded:'已被取代',expired:'已过期',archived:'已归档'}[m.st]}</span>`:''}${m.pend?`<span class="pill2 f-open">${m.pend==='share'?'等审批':'待确认'}</span>`:''}<span class="small muted" style="margin-left:auto">用过 ${m.used} 次</span></span></button>`}
function memDetail(m){if(!m)return '<div class="mdet empty small muted">选一条记忆查看证据、谱系和使用记录</div>';const [tn,tc,td]=TIER[m.tier];const sc=SCOPEN[m.scope];const shared=m.scope.startsWith('group:');
  return `<aside class="mdet"><div class="row"><span class="pill2 ${tc}">${tn}</span><span class="small muted">${MKIND[m.kind]} · ${ic(sc[1],11)} ${sc[0]}</span><button class="iconbtn sm" data-act="mmSel" data-id="" aria-label="关闭" style="margin-left:auto">${ic('x',14)}</button></div>
   <label class="sr-only" for="mmEdit">记忆内容</label><textarea id="mmEdit" class="kta" rows="3">${esc(m.t)}</textarea><small class="muted">${td}。${shared&&m.by!=='你'?'这是 '+m.by+' 贡献的共享记忆：你是管理员，可以修改或移出空间，改动会通知贡献者并记进审计。':'编辑后变为「已确认」，原文留在谱系里。'}</small>
   <div class="mdacts">${m.tier!=='confirmed'?`<button class="btn primary sm2" data-act="mmOk" data-id="${m.id}">确认</button>`:''}<button class="btn sm2" data-act="toast" data-msg="已保存，层级变为已确认">保存</button>${!shared?`<button class="btn sm2" data-act="mmShare" data-id="${m.id}">${ic('users',12)}分享到共享空间</button>`:m.by==='你'?`<button class="btn sm2" data-act="toast" data-msg="已从共享空间撤回；你的个人记忆保留">撤回共享</button>`:''}<button class="btn sm2" data-act="toast" data-msg="已归档：不再自动进入提示，只能显式检索">归档</button><button class="btn sm2 danger" data-act="toast" data-msg="已忘记：内容和嵌入立即删除，墓碑和谱系 30 天后清除">忘记</button></div>
   ${S.mm.shareFor===m.id?`<div class="sharebox"><b class="small">分享到共享空间</b>${sel(['实验室 · 3DSSG 组','家庭'])}<p class="small" style="margin:6px 0">共享后只保留这句陈述；对话原文、你的私人上下文不会共享。成员的 Bot 召回时会看到「贡献：你」。</p><div class="mprev">${esc(m.t)}</div><p class="small muted" style="margin:4px 0">按空间规则：${GROUPS.lab.rule[0]}。</p><div class="fgact"><button class="btn primary sm2" data-act="mmShareGo">确认分享</button><button class="btn sm2" data-act="mmShare" data-id="${m.id}">取消</button></div></div>`:''}
   <h4>证据</h4><div class="evid"><span class="small muted">${m.src[0]} · ${m.src[1]}</span>${m.src[2]?`<q>${esc(m.src[2])}</q>`:''}${shared&&m.by!=='你'?'<span class="small muted">共享记忆只显示陈述，不显示贡献者的对话</span>':`<button class="link small" data-act="toast" data-msg="原型：打开对应的对话或材料并定位">打开原处</button>`}</div>
   <h4>谱系</h4><ol class="lin">${m.lin.map(([t,op,who,d],i)=>`<li><span class="lop op-${op}">${{add:'写入',reinforce:'强化',update:'更新',supersede:'被取代',expire:'过期',promote:'升级',demote:'降级',archive:'归档',edit:'编辑',forget:'忘记',undo:'撤销',share:'分享',approve:'批准',answer:'回答询问',propose:'提议'}[op]||op}</span><span><b>${esc(who)}</b><small class="muted">${t}${d?' · '+esc(d):''}</small></span>${i>0&&!['answer','approve'].includes(op)?`<button class="link small" data-act="toast" data-msg="已撤销这一步，记忆回到上一个版本（谱系里记一条撤销）">撤销</button>`:''}</li>`).join('')}</ol>
   ${m.sup?`<p class="small">被 <button class="link" data-act="mmSel" data-id="${m.sup}">${esc(mById(m.sup).t)}</button> 取代</p>`:''}
   <h4>谁用过</h4><ul class="usel">${MAUD.filter(a=>a[4]===m.id).map(a=>`<li><span class="small muted num">${a[0]}</span><span>${a[1]==='bot'?av(a[2],1)+' '+BOT[a[2]].n:esc(a[2])}</span><span class="small">${a[3]}</span><span class="pill2 ${/拒绝/.test(a[7])?'bad2':/待|等/.test(a[7])?'f-open':'run'}">${a[7]}</span></li>`).join('')||`<li class="small muted">最近 30 天用过 ${m.used} 次，最后一次 ${m.last}</li>`}</ul>
   <h4>谁能读</h4><p class="small" style="margin:0">${m.readers}${m.sens?'；敏感类别：每次读取都要你批准，或在审计里设为「这个 Bot 总是允许」':''}</p></aside>`}
SEC.memory=()=>{const M=S.mm;const tabs=[['browse','浏览','grid'],['pending','待处理','inbox'],['maint','维护记录','history'],['audit','审计','audit'],['set','规则','gear']];const pendN=MEMS.filter(m=>m.pend).length+QUEST.filter(q=>q.st==='open').length;
  const spaces=`<div class="mspaces"><button aria-pressed="${M.space==='me'}" data-act="mmSpace" data-s="me">${ic('user',14)}我的记忆<small>${MEMS.filter(m=>!m.scope.startsWith('group:')).length}</small></button>${Object.entries(GROUPS).map(([k,g])=>`<button aria-pressed="${M.space===k}" data-act="mmSpace" data-s="${k}">${ic('users',14)}${g.n}<small>${g.members.length} 人</small></button>`).join('')}<button data-act="toast" data-msg="原型：新建共享空间：起名、邀请成员（需要对方接受）、定贡献规则">${ic('plus',14)}共享空间</button></div>`;
  let body='';
  if(M.space!=='me'){const g=GROUPS[M.space];const items=MEMS.filter(m=>m.scope==='group:'+M.space);body=`<div class="gshare"><div class="mgrow"><div class="mgcard"><b>${ic('users',14)} 成员</b><ul class="gmem">${g.members.map(([n,r])=>`<li><span class="gav">${n.slice(0,1)}</span>${n}<span class="small muted">${r}</span></li>`).join('')}</ul><button class="link small" data-act="toast" data-msg="原型：邀请成员">邀请</button></div><div class="mgcard"><b>${ic('shield',14)} 贡献规则</b><ul class="small" style="padding-left:18px;margin:6px 0">${g.rule.map(r=>`<li>${r}</li>`).join('')}</ul><p class="small muted" style="margin:0">成员的 Bot 只能召回共享记忆，看不到你的个人记忆；你也看不到他们的。退出空间后，你贡献的记忆可以选择保留或撤回。</p></div><div class="mgcard"><b>${ic('audit',14)} 这周</b><p class="small" style="margin:6px 0 0">被召回 41 次（成员的 Bot 32 次）<br>新贡献 3 条 · 等审批 1 条 · 撤回 0 条</p><button class="link small" data-act="mmTab" data-t="audit">看审计</button></div></div>
    <div class="mbrowse"><div class="mlist">${items.map(memCard).join('')}</div>${memDetail(mById(M.sel)&&mById(M.sel).scope==='group:'+M.space?mById(M.sel):items[0])}</div></div>`;}
  else if(M.tab==='browse'){const wsOk=m=>S.mg.ws==='all'||m.scope==='ws:'+S.mg.ws||(m.scope.startsWith('bot:')&&inWs(m.scope.slice(4)));const list=MEMS.filter(wsOk).filter(m=>(M.scope==='all'||m.scope===M.scope)&&(M.tier==='all'||m.tier===M.tier)&&(M.kind==='all'||m.kind===M.kind)&&(!M.q||m.t.includes(M.q)));
    const cnt=f=>MEMS.filter(f).length;
    body=`${S.mg.ws!=='all'?`<p class="small" style="margin:0"><span class="pill2 queue">${wsName(S.mg.ws)}</span> 只显示这个工作面的记忆和它的 Bot 私有记忆；个人记忆在「全局」里管理。</p>`:''}<div class="mstrip">${[['已确认',cnt(m=>m.tier==='confirmed')+1820],['观察到',cnt(m=>m.tier==='observed')+604],['暂定',cnt(m=>m.tier==='tentative')+111],['待处理',pendN],['本周召回',1204]].map(([n,v])=>`<span><b class="num">${v}</b><small class="muted">${n}</small></span>`).join('')}<span class="small muted" style="margin-left:auto">${ic('history',12)} 夜间整理 12/18 03:10 · 正常</span></div>
     <div class="mbrowse three"><aside class="mfilt"><label class="ksearch">${ic('searchS',13)}<span class="sr-only">搜索记忆</span><input id="mmQ" value="${esc(M.q)}" placeholder="搜索记忆"></label>
      <b class="small muted">范围</b>${[['all','全部','grid']].concat(Object.entries(SCOPEN).map(([k,[n,i]])=>[k,n,i])).map(([k,n,i])=>`<button aria-pressed="${M.scope===k}" data-act="mmScope" data-s="${k}">${ic(i,13)}<span>${n}</span><small>${k==='all'?MEMS.length:MEMS.filter(m=>m.scope===k).length}</small></button>`).join('')}
      <b class="small muted">层级</b><div class="tchips">${[['all','全部']].concat(Object.entries(TIER).map(([k,v])=>[k,v[0]])).map(([k,n])=>`<button class="tchip nob" aria-pressed="${M.tier===k}" data-act="mmTier" data-t="${k}">${n}</button>`).join('')}</div>
      <b class="small muted">类型</b><div class="tchips">${[['all','全部']].concat(Object.entries(MKIND)).map(([k,n])=>`<button class="tchip nob" aria-pressed="${M.kind===k}" data-act="mmKind" data-k="${k}">${n}</button>`).join('')}</div></aside>
     <div class="mlist">${list.map(memCard).join('')||'<p class="muted small">没有符合的记忆</p>'}</div>${memDetail(mById(M.sel))}</div>`}
  else if(M.tab==='pending')body=`<h3 class="mg3">冲突询问</h3><p class="small muted" style="margin:0">同一件事出现两个说法时，Bot 不自己决定，先问你。</p>${QUEST.map(q=>`<div class="qconf ${q.st}"><div class="qc2"><div><small class="muted">新的</small><b>${q.newm}</b></div><span class="arr">⇄</span><div><small class="muted">已有</small><b>${q.old}</b></div></div><small class="muted">${q.why}</small>${q.st==='open'?`<div class="fgact"><button class="btn primary sm2" data-act="toast" data-msg="已用新的，旧的标为被取代">用新的</button><button class="btn sm2" data-act="toast" data-msg="保留旧的">保留旧的</button><button class="btn sm2" data-act="toast" data-msg="两个都保留（适用于不同场合）">两个都对</button></div>`:`<span class="pill2 run">已回答：用新的</span>`}</div>`).join('')}
   <h3 class="mg3">待确认</h3><p class="small muted" style="margin:0">暂定的、敏感类别的、要写进共享空间的，先到这里。</p>${MEMS.filter(m=>m.pend).map(m=>`<div class="mrow pend"><span class="pill2 ${TIER[m.tier][1]}">${TIER[m.tier][0]}</span><span style="flex:1"><b>${esc(m.t)}</b><small class="muted">${SCOPEN[m.scope][0]} · ${m.src[1]}${m.pend==='share'?' · 共享空间需要管理员（你）审批':''}</small></span><button class="btn primary sm2" data-act="mmOk" data-id="${m.id}">${m.pend==='share'?'批准':'确认'}</button><button class="btn sm2" data-act="mmSel" data-id="${m.id}" data-tab="browse">详情</button><button class="iconbtn sm" data-act="toast" data-msg="已拒绝" aria-label="拒绝">${ic('x',12)}</button></div>`).join('')}`;
  else if(M.tab==='maint')body=`<ul class="mlog">${[['12/18 03:10','夜间维护','合并重复 12 · 过期 7 · 取代 1（组会时间）· 降级 3（30 天没被用、也没被确认）','undo'],['12/17 22:40','会话提炼','和研究伙伴的对话 → 新增 6 · 暂定 1','undo'],['12/17 16:02','知识网同步','学习 → knowledge 记忆 3 条','undo'],['12/16 09:00','分享','你把 1 条分享到实验室组','undo'],['11/20 10:00','导入','ChatGPT 导出 → 388 条（全部暂定）','undo all']].map(([t,k,d,u])=>`<li><span class="small muted num">${t}</span><b>${k}</b><span class="small" style="flex:1">${d}</span><button class="link small" data-act="toast" data-msg="原型：撤销这一批：按谱系回到之前的状态">${u==='undo all'?'按来源整体撤销':'撤销这一批'}</button></li>`).join('')}</ul>`;
  else if(M.tab==='audit'){const f=M.aud;const rows=MAUD.filter(a=>f==='all'||(f==='sens'&&/敏感/.test(a[3]))||(f==='shared'&&/共享/.test(a[5]+a[3]))||(f==='denied'&&/拒绝|等|待/.test(a[7]))||(f==='write'&&/写|编辑|取代|分享/.test(a[3])));
    body=`<div class="mgrow"><div class="mgcard"><b>本周</b><p class="small" style="margin:6px 0 0">召回 1,204 · 写入 86 · 编辑 9 · 敏感读取 4（批准 3、拒绝 1）· 共享召回 32</p></div><div class="mgcard warnc2"><b>${ic('bell',14)} 需要注意</b><p class="small" style="margin:6px 0 0">代码助手第一次尝试读取「健康」类（已拒绝）；师兄 L 的实验员提议改共享空间里的默认学习率（等你审批）</p></div></div>
     <div class="row" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><div class="seg2">${[['all','全部'],['write','写入与修改'],['sens','敏感读取'],['shared','共享空间'],['denied','拒绝与等待']].map(([k,n])=>`<button aria-pressed="${f===k}" data-act="mmAud" data-f="${k}">${n}</button>`).join('')}</div><button class="btn sm2" style="margin-left:auto" data-act="toast" data-msg="原型：导出审计记录（CSV），保留 180 天">导出</button></div>
     <div class="tablewrap"><table class="ptab"><thead><tr><th scope="col">时间</th><th scope="col">谁</th><th scope="col">动作</th><th scope="col">记忆</th><th scope="col">范围</th><th scope="col">用途</th><th scope="col">结果</th></tr></thead><tbody>${rows.map(a=>`<tr><td class="small num">${a[0]}</td><td class="small">${a[1]==='bot'?av(a[2],1)+' '+BOT[a[2]].n:a[1]==='member'?`<span class="gav sm">${a[2].slice(0,1)}</span> ${a[2]}`:esc(a[2])}</td><td class="small">${a[3]}</td><td class="small"><button class="link" data-act="mmSel" data-id="${a[4]}" data-tab="browse">${esc(mById(a[4]).t.slice(0,16))}…</button></td><td class="small">${a[5]}</td><td class="small muted">${a[6]}</td><td><span class="pill2 ${/拒绝/.test(a[7])?'bad2':/待|等/.test(a[7])?'f-open':'run'}">${a[7]}</span></td></tr>`).join('')}</tbody></table></div>
     <h3 class="mg3">谁能读写什么</h3><div class="tablewrap"><table class="ptab amx"><thead><tr><th scope="col">Bot</th>${['个人','科研','学习','个人日常','敏感','共享空间'].map(h=>`<th scope="col" class="c">${h}</th>`).join('')}</tr></thead><tbody>${[['rp','读','读写','读','—','—','读'],['ex','—','读写','—','—','—','读写·审批'],['co','读','—','读写','—','—','—'],['sc','读写','读','—','读写','问','读'],['lf','读','—','—','读写','问','—'],['wk','—','—','—','读','—','—'],['cd','—','读','—','—','禁止','—']].map(([b,...v])=>`<tr><th scope="row">${av(b,1)} ${BOT[b].n}</th>${v.map(x=>`<td class="c"><span class="acl ${x==='—'?'no':x==='禁止'?'deny':x==='问'||/审批/.test(x)?'ask':'ok'}">${x}</span></td>`).join('')}</tr>`).join('')}</tbody></table></div><p class="small muted">在「Bot › 记忆」里逐个修改。敏感类别（健康、财务、证件、他人信息）默认每次读取都问你。</p>`}
  else if(M.tab==='set')body=sgroup('写入',srow('自动提炼','对话空闲 10 分钟后提炼；用你原话的为「已确认」，Bot 推断的为「观察到」',tog(true))+srow('先确认再入库的','',`<span class="wrap">${['暂定','敏感类别','涉及他人','共享空间'].map(t=>`<span class="pill2">${t}</span>`).join('')}</span>`)+srow('升级规则','被用 3 次没被纠正，或在 2 次不同对话里出现 → 暂定升为观察到；「已确认」只来自你',''))+
    sgroup('生命周期',srow('夜间整理','每天 03:00：合并重复、处理冲突（问你）、过期',sel(['03:00','05:00','关闭']))+srow('降级','30 天没被用、也没被确认的观察到 → 暂定',tog(true))+srow('忘记','内容和嵌入立即删除；墓碑和谱系 30 天后清除',''))+
    sgroup('敏感与共享',srow('敏感类别','每次读取都问你',`<span class="wrap">${['健康','财务','证件','他人信息','位置'].map(t=>`<span class="pill2 bad2">${t}</span>`).join('')}</span>`)+srow('允许分享到共享空间的类别','',`<span class="wrap">${['事实','流程','决定','知识'].map(t=>`<span class="pill2">${t}</span>`).join('')}</span>`)+srow('共享时去掉对话原文','成员只看到陈述和「贡献：你」',tog(true)))+
    sgroup('审计',srow('保留','审计记录保留 180 天，可导出',sel(['180 天','1 年']))+srow('异常提醒','Bot 第一次读某类敏感记忆、短时间内大量读取、共享空间被大量修改时提醒你',tog(true)));
  return mgH('记忆',M.space==='me'?'Bot 记住的关于你和你工作的事。每条都能看到依据、改动经过、谁用过、谁能读。':'和别人共享的记忆。只共享陈述，不共享你们各自的对话。',`<button class="btn sm2" data-act="toast" data-msg="原型：导出全部记忆；从其他 AI 的导出或聊天记录导入（全部暂定，可按来源撤销）">导入 / 导出</button>`)+spaces+
   (M.space==='me'?`<div class="mtabs" role="tablist">${tabs.map(([k,n,i])=>`<button role="tab" aria-selected="${M.tab===k}" data-act="mmTab" data-t="${k}">${ic(i,14)}${n}${k==='pending'&&pendN?`<em>${pendN}</em>`:''}</button>`).join('')}</div>`:'')+`<div class="mtb">${body}</div>`};
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const M=S.mm;
  switch(b.dataset.act){
   case 'mmSpace':M.space=b.dataset.s;M.sel=null;renderMgmt();break;
   case 'mmTab':M.space='me';M.tab=b.dataset.t;renderMgmt();break;
   case 'mmSel':M.sel=b.dataset.id||null;if(b.dataset.tab){M.tab=b.dataset.tab;const m=mById(M.sel);if(m&&m.scope.startsWith('group:'))M.space=m.scope.slice(6);}M.shareFor=null;renderMgmt();break;
   case 'mmScope':M.scope=b.dataset.s;renderMgmt();break;
   case 'mmTier':M.tier=b.dataset.t;renderMgmt();break;
   case 'mmKind':M.kind=b.dataset.k;renderMgmt();break;
   case 'mmAud':M.aud=b.dataset.f;renderMgmt();break;
   case 'mmOk':{const m=mById(b.dataset.id);m.tier=m.pend==='share'?m.tier:'confirmed';m.lin.push(['刚刚',m.pend==='share'?'approve':'promote','你',m.pend==='share'?'批准进入共享空间':'确认']);m.pend=null;renderMgmt();toast('已处理');break}
   case 'mmShare':M.shareFor=M.shareFor===b.dataset.id?null:b.dataset.id;renderMgmt();break;
   case 'mmShareGo':{const m=mById(M.shareFor);m.lin.push(['刚刚','share','你','分享到实验室组（已脱敏）']);M.shareFor=null;renderMgmt();toast('已提交到共享空间；按规则你本人确认即进入');break}
  }});
document.addEventListener('input',e=>{if(e.target.id==='mmQ'){S.mm.q=e.target.value;const p=e.target.selectionStart;renderMgmt();const n=document.getElementById('mmQ');if(n){n.focus();n.setSelectionRange(p,p)}}});
/* 记忆页用更宽的内容区 */
const _mgShell3=mgShell;mgShell=function(body){return _mgShell3(body).replace('<div class="mgin">',`<div class="mgin${S.mg.s==='memory'?' wide':''}">`)};

/* ---------- 自由布局：分组 + 标签，可拖动、分栏、调整大小 ---------- */
P.max='<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>';
P.min='<path d="M4 14h6v6M20 10h-6V4M14 10l7-7M3 21l7-7"/>';
P.pen=P.pen||'<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>';
P.chart=P.chart||'<path d="M3 3v18h18"/><path d="m7 15 4-4 3 3 5-6"/>';
const uid=()=>'n'+Math.random().toString(36).slice(2,8);
const G=(...tabs)=>({t:'grp',id:uid(),tabs,act:tabs[0]});
const SP=(dir,r,a,b)=>({t:'split',id:uid(),dir,r,a,b});
const PN={inbox:['收件箱','inbox'],routines:['例程','repeat2'],vault:['集合','table'],cal:['日历','cal'],goals:['目标','flagS'],profile:['个人信息库','user'],digest:['AI 热点','news'],ops:['设备代办','monitor'],dreport:['每日汇报','send'],exam:['考核中心','medal'],shelf:['学习收纳','books'],book:['学习内容','book'],forge:['生成工坊','wand'],lover:['学习总览','chart'],paper:['论文阅读','book'],notes:['阅读笔记','pen'],exprec:['实验记录','flask'],queue:['实验队列','list'],kb:['研究库','books'],code:['代码','code'],base:['基线登记','flag'],report:['周报','doc2'],draft:['论文草稿','pen'],bots:['Bot 管理','shield'],exp:['实验看板','chart'],gpu:['GPU 监控','gauge'],course:['阅读','book'],visuals:['图形库','image'],kmap:['知识网','network'],topics:['学习主题','layers'],lnote:['学习笔记','pen'],review:['复习与小测','cap'],cards:['卡片库','cards'],sched:['日程','cal'],todo:['待办','check']};
const PGROUP=[['科研',['paper','notes','exprec','queue','kb','code','exp','base','draft','report','gpu']],['管理',['bots']],['学习',['shelf','book','exam','forge','kmap','lover','course','visuals']],['日常',['inbox','cal','todo','goals','routines','vault','sched']]];
const PRESETS={
  research:{'阅读 + 实验':()=>SP('row',.52,G('paper','notes','kb','draft'),SP('col',.62,G('exprec','code'),G('queue','exp','base','report'))),
            '实验为主':()=>SP('row',.56,G('exprec','kb'),SP('col',.5,G('code','exp','base'),G('queue','paper'))),
            '专注阅读':()=>G('paper','notes','kb','exprec')},
  learning:{'收纳':()=>G('shelf','book','exam','forge','kmap'),
            '阅读 + 知识网':()=>SP('row',.64,G('book','shelf'),G('kmap','forge')),
            '生成工坊':()=>SP('row',.5,G('forge','shelf'),G('book','kmap')),
            '对照论文':()=>SP('row',.5,G('paper'),SP('col',.6,G('book','shelf'),G('kmap'))),
            '旧版：章节 + 图形库':()=>SP('row',.56,G('course','visuals'),G('kmap'))},
  daily:{'今天':()=>SP('row',.58,G('cal','goals','vault'),SP('col',.5,G('inbox','todo'),G('routines'))),
         '例程':()=>SP('row',.64,G('routines'),G('inbox','todo')),
         '目标与日历':()=>SP('row',.5,G('goals'),G('cal','todo')),
         '单栏':()=>G('inbox','cal','todo','goals','routines','vault')}
};
S.lay={}; S.layName={}; S.maxG=null; S.addMenu=null; S.focusG=null;
Object.keys(WS).forEach(ws=>{const v=load('lay13.'+ws,null);
  if(v&&v.root){S.lay[ws]=v.root;S.layName[ws]=v.name}else{const n=Object.keys(PRESETS[ws])[0];S.lay[ws]=PRESETS[ws][n]();S.layName[ws]=n}});
function saveLay(custom){if(custom)S.layName[S.ws]='自定义';save('lay13.'+S.ws,{root:S.lay[S.ws],name:S.layName[S.ws]})}
function grps(n,out=[]){if(n.t==='grp')out.push(n);else{grps(n.a,out);grps(n.b,out)}return out}
function findNode(n,id,p=null){if(n.id===id)return {node:n,parent:p};if(n.t==='split')return findNode(n.a,id,n)||findNode(n.b,id,n);return null}
function replaceNode(id,nn){const f=findNode(S.lay[S.ws],id);if(!f)return;if(!f.parent)S.lay[S.ws]=nn;else if(f.parent.a.id===id)f.parent.a=nn;else f.parent.b=nn}
function removeTab(gid,pid){const f=findNode(S.lay[S.ws],gid);if(!f)return;const g=f.node;
  g.tabs=g.tabs.filter(t=>t!==pid);if(g.act===pid)g.act=g.tabs[0]||null;
  if(!g.tabs.length&&f.parent){const sib=f.parent.a.id===gid?f.parent.b:f.parent.a;replaceNode(f.parent.id,sib);if(S.maxG===gid)S.maxG=null}}
function moveTab(pid,from,to,zone){
  if(from===to&&zone==='center')return;
  const src=findNode(S.lay[S.ws],from); if(!src)return;
  if(from===to&&src.node.tabs.length===1)return;
  removeTab(from,pid);
  const tf=findNode(S.lay[S.ws],to); if(!tf)return; const tg=tf.node;
  if(zone==='center'){if(!tg.tabs.includes(pid))tg.tabs.push(pid);tg.act=pid;S.focusG=tg.id;return}
  const ng=G(pid), first=zone==='left'||zone==='top';
  replaceNode(tg.id,SP(zone==='left'||zone==='right'?'row':'col',.5,first?ng:tg,first?tg:ng)); S.focusG=ng.id;
}
function openPanel(pid){const all=grps(S.lay[S.ws]);const has=all.find(g=>g.tabs.includes(pid));
  if(has){has.act=pid;S.focusG=has.id;if(S.maxG&&S.maxG!==has.id)S.maxG=null;saveLay(false)}
  else{const g=all.find(x=>x.id===S.focusG)||all[0];g.tabs.push(pid);g.act=pid;S.focusG=g.id;saveLay(true)}}

/* 面板内容 */
function panelHtml(p){
  if(PANEL_EXTRA[p]) return PANEL_EXTRA[p]();
  if(p==='paper') return readerHtml();
  if(p==='notes') return `<div class="pad"><div style="max-width:680px;margin:0 auto">
      <h2 style="margin:0 0 4px;font-size:20px">阅读笔记 · Edge-Aware</h2><p class="small muted" style="margin:0 0 18px">昨天 22:10 编辑 · 3 处引用原文</p>
      <div class="quote"><blockquote>We aim to improve recall on tail predicates without losing accuracy on frequent ones.</blockquote><a href="#" data-act="goPaper" data-to="h-goal1">§1 ¶2 · 打开原文</a></div>
      <p style="font-size:15px;line-height:1.8;margin:0 0 16px">研究目标很清楚：长尾关系。评价要同时看 mR@K（尾部）和 R@K（整体）。</p>
      <div class="quote"><blockquote>Each message is scaled by a gate computed from the edge features.</blockquote><a href="#" data-act="goPaper" data-to="h-c1">§1 ¶3 · 打开原文</a></div>
      <p style="font-size:15px;line-height:1.8;margin:0">待验证：门控对常见谓词有没有副作用。已请实验员在 edge-pool-v2 里对比。</p></div></div>`;
  if(p==='exp') return `<div class="pad">
      <div style="display:flex;align-items:center;gap:10px;margin-bottom:14px;flex-wrap:wrap"><span class="dot-run"></span><b style="font-size:16px">edge-pool-v2</b><span class="muted small">运行中 · 第 34/50 轮 · GPU 0</span>
      <button class="btn" style="margin-left:auto;height:32px" data-act="toast" data-msg="已请实验员暂停">暂停</button></div>
      <div class="tiles"><div class="tile"><div class="small muted">mR@50</div><span class="v num">26.47</span><span class="delta">+2.48</span></div>
        <div class="tile"><div class="small muted">尾部 mR@50</div><span class="v num">14.14</span><span class="delta">+4.43</span></div>
        <div class="tile"><div class="small muted">mR@20</div><span class="v num">20.44</span><span class="delta">+1.77</span></div></div>
      <div class="chart"><div style="display:flex;justify-content:space-between;margin-bottom:6px;flex-wrap:wrap;gap:6px"><b>mR@50</b><span class="legend"><span><i></i>edge-pool-v2</span><span><i class="base"></i>基线 OCRL</span></span></div>${chartSvg()}
      <div class="small muted" style="text-align:center">训练轮数</div></div></div>`;
  if(p==='gpu'){const rows=[[0,'你',1,'edge-pool-v2',86,'18.2'],[1,'你',1,'idea-07 基线复现',71,'22.6'],[2,'lin',0,'他人任务',98,'38.9'],[3,'lin',0,'他人任务',97,'38.7'],[4,'zhou',0,'他人任务',45,'12.0'],[5,'zhou',0,'他人任务',44,'11.8'],[6,'',0,'空闲',0,'0.4'],[7,'',0,'空闲',0,'0.4']];
    return `<div class="pad"><div class="row" style="margin-bottom:8px;flex-wrap:wrap"><b>lab-a100 · 8 × A100 40GB</b><span class="small muted">其他用户只显示占用 · 每 10 秒采样</span></div>
      <div style="overflow-x:auto"><div style="min-width:460px">${rows.map(([g,who,me,task,u,mem])=>`<div class="gpurow"><b class="num">GPU ${g}</b>
        <span>${who?`<span class="tag ${me?'r':''}" style="${me?'':'background:var(--gray-soft);color:var(--muted)'}">${who}</span>`:'<span class="small" style="color:var(--ok);font-weight:600">空闲</span>'}</span>
        <span style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;${me?'':'color:var(--muted)'}">${task}</span>
        <span class="bar"><i style="width:${u}%;background:var(${me?'--accent':'--faint'})"></i></span>
        <span class="num small" style="text-align:right">${u}% · ${mem} GB</span></div>`).join('')}</div></div></div>`}
  if(p==='lnote') return `<div class="pad"><div class="small muted" style="margin-bottom:10px">学习 / 3D 场景图基础 / 消息传递机制 · 第 6 节，共 10 节</div><div style="max-width:640px">
        <h2 style="margin:0 0 4px;font-size:22px">消息传递机制</h2>
        <p class="small muted" style="margin:0 0 18px">昨天 22:10 编辑 · 关联 1 篇论文 · 2 张复习卡</p>
        <p style="font-size:15px;line-height:1.8;margin:0 0 16px">每个节点从邻居收集消息，聚合后更新自己的表示。在场景图里，节点是物体，边是物体之间的关系。</p>
        <h3 style="font-size:16px;margin:0 0 10px">边特征门控</h3>
        <div class="quote"><blockquote>We introduce edge-aware message passing, in which each message is scaled by a gate computed from the edge features.</blockquote><a href="#" data-act="goPaper">来自 Edge-Aware §1 ¶2 · 打开原文</a></div>
        <p style="font-size:15px;line-height:1.8;margin:0 0 18px">我的理解：门控决定每条边传多少信息，罕见关系的边不会被常见关系淹没。</p>
        <h3 style="font-size:16px;margin:0 0 8px">还不确定</h3>
        <ul style="margin:0 0 12px;padding-left:20px;font-size:15px;line-height:1.9"><li>门控值是逐通道的，还是每条边一个标量？</li><li>和图注意力（GAT）里的注意力系数有什么区别？</li></ul>
        <button class="btn" data-act="askCoach">把这两个问题交给学习教练</button></div></div>`;
  if(p==='review') return `<div class="pad" style="display:flex;flex-direction:column;gap:12px;max-width:440px">
        <div class="row"><b style="font-size:15px">今日复习</b><span class="muted num">${S.pos} / 12</span></div>
        <div class="bar"><i style="width:${Math.round((S.pos-1)/12*100)}%;background:var(--teal)"></i></div>
        <div class="card"><span class="tag l">3D 场景图基础</span><p class="q">mR@K 和 R@K 有什么不同？</p>
          ${S.revealed?`<p style="margin:0 0 14px;padding-top:12px;border-top:1px dashed var(--line);font-size:15px;line-height:1.75">mR@K 先按谓词类别分别算召回再取平均，对尾部类别更敏感；R@K 把所有关系放在一起算，主要反映常见类别。</p>
          <div class="rate"><button data-act="rate"><span>忘了</span><small>10 分钟后</small></button><button data-act="rate"><span>模糊</span><small>1 天后</small></button><button class="good" data-act="rate"><span>记得</span><small>4 天后</small></button></div>`
          :`<button class="btn dark" style="width:100%;height:40px" data-act="reveal">显示答案</button>`}</div>
        <p class="small muted" style="margin:0">来源：笔记「评价指标 mR@K」· 从论文选区生成</p>
        <div style="padding:14px;border-radius:12px;background:var(--bg);display:flex;align-items:center;gap:12px"><div style="flex:1"><div class="small muted">下一节</div><b style="font-weight:500">场景图数据集与标注</b></div><button class="btn">开始</button></div></div>`;
  if(p==='sched'){const ev=(t,title,range,tag,cls,past)=>`<li class="ev${past?' past':''}"><span class="t num">${t}</span><span class="x"><b style="font-weight:500;display:block">${title}</b><span class="small muted">${range}</span></span><span class="tag ${cls}">${tag}</span></li>`;
    return `<div class="pad"><div class="row" style="align-items:center;margin-bottom:12px"><b style="font-size:16px">12 月 17 日 周四</b><button class="btn primary" style="height:32px">${ic('plus',15,2)}新建</button></div><ol class="tl">
        ${ev('09:00','读 Edge-Aware §1','09:00–10:30','科研','r',1)}${ev('11:00','取快递','11:00–11:30','生活','d',1)}
        <li class="now"><span class="num" style="width:44px">13:20</span><i></i>现在</li>
        ${ev('14:00','组会','14:00–15:00','科研','r')}${ev('15:30','今日复习 12 张','15:30–15:45','学习','l')}
        ${S.accepted?ev('16:00','读 Edge-Aware §2–3','16:00–17:00 · 日程助手安排','科研','r'):''}
        ${ev('18:30','羽毛球','18:30–20:00','生活','d')}</ol></div>`}
  if(p==='todo'){const groups=[['科研','r',[['t1','整理 edge-pool-v2 第 34 轮结果'],['t2','回复组会议程']]],['学习','l',[['t3','完成今日复习 12 张'],['t4','读完「场景图数据集」一节']]],['生活','d',[['t5','取快递'],['t6','购置生活用品'],['t7','羽毛球带水']]]];
    return `<div class="pad" style="display:flex;flex-direction:column;gap:14px">
        <div><label for="cap" class="small muted" style="display:block;margin-bottom:10px;font-weight:500">待办</label><input id="cap" class="field" placeholder="写下要做的事，日程助手会帮你排进去"></div>
        ${groups.map(([n,c,items])=>`<div><div class="small" style="font-weight:600;color:var(${c==='r'?'--accent':c==='l'?'--teal':'--amber'})">${n}</div>
          ${items.map(([id,txt])=>`<label class="todo${S.done[id]?' done':''}"><input type="checkbox" data-act="todo" data-id="${id}" ${S.done[id]?'checked':''}><span>${txt}</span></label>`).join('')}</div>`).join('')}</div>`}
  return '';
}

function rnode(n){
  if(n.t==='split') return `<div class="sp ${n.dir}"><div class="pa" style="flex:${n.r} 1 0">${rnode(n.a)}</div><div class="sh" data-sh="${n.id}" tabindex="0" role="separator" aria-orientation="${n.dir==='row'?'vertical':'horizontal'}" aria-label="拖动或用方向键调整大小"></div><div class="pb" style="flex:${(1-n.r).toFixed(3)} 1 0">${rnode(n.b)}</div></div>`;
  return grpHtml(n);
}
function grpHtml(g){
  const open=grps(S.lay[S.ws]);
  const tabs=g.tabs.map(p=>`<div class="gtab" role="tab" draggable="true" data-pid="${p}" data-g="${g.id}" aria-selected="${g.act===p}" title="拖到其他分组或边上分栏 · 右键更多操作">
      <button data-act="actTab" data-pid="${p}" data-g="${g.id}">${ic(PN[p][1],14)}<span>${PN[p][0]}</span></button>
      ${S.pinTabs.includes(p)?`<span class="pinmark" title="已固定">${ic('pin',12)}</span>`:`<button class="x" data-act="closeTab" data-pid="${p}" data-g="${g.id}" aria-label="关闭 ${PN[p][0]}">${ic('x',12,2)}</button>`}</div>`).join('');
  const menu=S.addMenu===g.id?`<div class="addmenu" role="menu">${pgroupOrdered().map(([n,ps])=>`<div class="small muted" style="padding:6px 10px 2px">${n}</div>`+ps.map(p=>`<button role="menuitem" data-act="addPanel" data-pid="${p}" data-g="${g.id}">${ic(PN[p][1],15)}<span>${PN[p][0]}</span>${open.some(x=>x.tabs.includes(p))?'<span class="small muted" style="margin-left:auto">已打开</span>':''}</button>`).join('')).join('')}</div>`:'';
  return `<section class="grp${S.focusG===g.id?' on':''}" data-g="${g.id}"><div class="gtabs" role="tablist">${tabs}
      <div class="gtools"><button class="iconbtn sm" data-act="addMenu" data-g="${g.id}" aria-label="在这个分组添加面板" aria-expanded="${S.addMenu===g.id}">${ic('plus',15)}</button>
      <button class="iconbtn sm" data-act="fsOn" data-pid="${g.act||''}" aria-label="全屏当前标签" title="全屏当前标签（Esc 还原）">${ic('expand',15)}</button>
      <button class="iconbtn sm" data-act="maxG" data-g="${g.id}" aria-label="${S.maxG===g.id?'还原分组':'最大化分组'}" title="${S.maxG===g.id?'还原分组':'在中间区域最大化这个分组'}">${ic(S.maxG===g.id?'min':'square',15)}</button></div>${menu}</div>
    <div class="gbody scroll">${g.act?(S.fs===g.act?`<div class="fsph">「${PN[g.act][0]}」正在全屏 · <button class="link" data-act="fsOff">还原</button></div>`:panelHtml(g.act)):`<div class="empty">${ic('grid',22)}<p>这个分组是空的。点右上角 + 添加面板，或把别处的标签拖进来。</p></div>`}</div></section>`;
}
function renderMain(){
  const m=document.getElementById('main'); const root=S.lay[S.ws];
  const keep={}; m.querySelectorAll('.grp').forEach(g=>{const b=g.querySelector('.gbody');if(b)keep[g.dataset.g]=b.scrollTop});
  const mg=S.maxG&&findNode(root,S.maxG);
  m.innerHTML=`<div class="lay">${mg?grpHtml(mg.node):rnode(root)}<div class="drop" id="drop" hidden></div></div>${fsHtml()}`;
  m.querySelectorAll('.grp').forEach(g=>{const v=keep[g.dataset.g];if(v)g.querySelector('.gbody').scrollTop=v});
  const menu=m.querySelector('.addmenu');
  if(menu){const btn=m.querySelector(`[data-act="addMenu"][data-g="${S.addMenu}"]`).getBoundingClientRect();
    placeAddMenu(menu,m.querySelector(`[data-act="addMenu"][data-g="${S.addMenu}"]`));}
}

document.addEventListener('click',e=>{
  const b=e.target.closest('[data-act]');
  if(S.addMenu&&!e.target.closest('.addmenu')&&!(b&&(b.dataset.act==='addMenu'||b.dataset.act==='addPanelTop'))){S.addMenu=null;renderMain()}
  if(!b)return; const g=b.dataset.g,p=b.dataset.pid;
  switch(b.dataset.act){
    case 'actTab':{const f=findNode(S.lay[S.ws],g);if(f){f.node.act=p;S.focusG=g;saveLay(false);renderMain()}break}
    case 'closeTab':removeTab(g,p);saveLay(true);renderMain();renderTop();break;
    case 'addMenu':S.addMenu=S.addMenu===g?null:g;S.focusG=g;renderMain();break;
    case 'addPanelTop':{const all=grps(S.lay[S.ws]);const t=(all.find(x=>x.id===S.focusG)||all[0]).id;S.maxG=null;S.addMenu=S.addMenu===t?null:t;renderMain();break}
    case 'addPanel':{S.addMenu=null;const all=grps(S.lay[S.ws]);const has=all.find(x=>x.tabs.includes(p));
      if(has){has.act=p;S.focusG=has.id;saveLay(false)}else{const f=findNode(S.lay[S.ws],g);f.node.tabs.push(p);f.node.act=p;S.focusG=g;saveLay(true)}renderMain();renderTop();break}
    case 'maxG':S.maxG=S.maxG===g?null:g;S.focusG=g;renderMain();break;
  }
});
document.addEventListener('change',e=>{
  if(e.target.id!=='laySel')return; const n=e.target.value; if(!PRESETS[S.ws][n])return;
  S.lay[S.ws]=PRESETS[S.ws][n](); S.layName[S.ws]=n; S.maxG=null; S.addMenu=null; saveLay(false); renderMain(); renderTop(); toast('已切换到「'+n+'」布局');
});
/* 拖动分隔条 */
document.addEventListener('pointerdown',e=>{const h=e.target.closest('[data-sh]');if(!h)return;e.preventDefault();
  const node=findNode(S.lay[S.ws],h.dataset.sh).node, box=h.parentElement, pa=box.children[0], pb=box.children[2];
  h.setPointerCapture(e.pointerId); h.classList.add('drag'); document.body.style.cursor=node.dir==='row'?'col-resize':'row-resize';
  const mv=ev=>{const r=box.getBoundingClientRect();let v=node.dir==='row'?(ev.clientX-r.left)/r.width:(ev.clientY-r.top)/r.height;v=Math.max(.15,Math.min(.85,v));node.r=v;pa.style.flex=v+' 1 0';pb.style.flex=(1-v)+' 1 0'};
  const up=()=>{h.removeEventListener('pointermove',mv);h.removeEventListener('pointerup',up);h.classList.remove('drag');document.body.style.cursor='';saveLay(true);renderTop()};
  h.addEventListener('pointermove',mv);h.addEventListener('pointerup',up);
});
document.addEventListener('keydown',e=>{const h=e.target.closest&&e.target.closest('[data-sh]');if(!h)return;
  const node=findNode(S.lay[S.ws],h.dataset.sh).node;const k=e.key;
  const d=(node.dir==='row'?{ArrowLeft:-1,ArrowRight:1}:{ArrowUp:-1,ArrowDown:1})[k];if(!d)return;e.preventDefault();
  node.r=Math.max(.15,Math.min(.85,node.r+d*.05));h.previousElementSibling.style.flex=node.r+' 1 0';h.nextElementSibling.style.flex=(1-node.r)+' 1 0';saveLay(true);renderTop()});
/* 拖动标签 */
let drag=null;
document.addEventListener('dragstart',e=>{const t=e.target.closest&&e.target.closest('.gtab');if(!t)return;drag={pid:t.dataset.pid,from:t.dataset.g};e.dataTransfer.effectAllowed='move';try{e.dataTransfer.setData('text/plain',t.dataset.pid)}catch(_){}t.classList.add('dragging')});
function zoneOf(g,e){if(e.target.closest('.gtabs'))return 'center';const r=g.getBoundingClientRect();const x=(e.clientX-r.left)/r.width,y=(e.clientY-r.top)/r.height;
  if(x<.22)return 'left';if(x>.78)return 'right';if(y<.3)return 'top';if(y>.75)return 'bottom';return 'center'}
document.addEventListener('dragover',e=>{if(!drag)return;const d=document.getElementById('drop');const g=e.target.closest&&e.target.closest('.grp');if(!g){if(d)d.hidden=true;return}
  e.preventDefault();e.dataTransfer.dropEffect='move';const z=zoneOf(g,e),r=g.getBoundingClientRect(),L=document.querySelector('.lay').getBoundingClientRect();
  let x=r.left-L.left,y=r.top-L.top,w=r.width,hh=r.height;if(z==='left')w/=2;if(z==='right'){x+=w/2;w/=2}if(z==='top')hh/=2;if(z==='bottom'){y+=hh/2;hh/=2}
  Object.assign(d.style,{left:x+'px',top:y+'px',width:w+'px',height:hh+'px'});d.hidden=false;d.dataset.z=z;d.dataset.g=g.dataset.g;
  d.textContent=z==='center'?'放进这个分组':{left:'分到左边',right:'分到右边',top:'分到上面',bottom:'分到下面'}[z]});
document.addEventListener('drop',e=>{if(!drag)return;e.preventDefault();const d=document.getElementById('drop');
  if(d&&!d.hidden){moveTab(drag.pid,drag.from,d.dataset.g,d.dataset.z);saveLay(true)}drag=null;renderMain();renderTop()});
document.addEventListener('dragend',()=>{if(!drag)return;drag=null;const d=document.getElementById('drop');if(d)d.hidden=true;document.querySelectorAll('.gtab.dragging').forEach(t=>t.classList.remove('dragging'))});

/* ---------- 标签全屏 + 右键菜单 ---------- */
S.fs=null; S.pinTabs=load('pinTabs',[]);
P.square='<rect x="4" y="4" width="16" height="16" rx="2"/>';
P.link='<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/>';
P.splitR='<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M12 3v18"/>';
P.splitD='<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 12h18"/>';
function fsHtml(){const p=S.fs;if(!p||!PN[p])return '';
  return `<div class="fsov" role="dialog" aria-label="全屏：${PN[p][0]}">${p==='paper'?'':`<div class="fshead"><b>${ic(PN[p][1],15)}${PN[p][0]}</b><span class="small muted">全屏</span><button class="btn" data-act="fsOff">${ic('shrink',14)}还原 <kbd>Esc</kbd></button></div>`}
    <div class="gbody scroll">${panelHtml(p)}</div></div>`}
function openTabMenu(pid,gid,x,y){document.getElementById('tabmenu')?.remove();
  const g=findNode(S.lay[S.ws],gid)?.node;if(!g)return;const one=g.tabs.length<2,pinned=S.pinTabs.includes(pid),idx=g.tabs.indexOf(pid);
  const it=(op,icon,l,dis,k)=>`<button role="menuitem" data-act="ctxDo" data-op="${op}" data-pid="${pid}" data-g="${gid}" ${dis?'disabled':''}>${ic(icon,15)}<span>${l}</span>${k?`<kbd>${k}</kbd>`:''}</button>`;
  const d=document.createElement('div');d.id='tabmenu';d.className='ctxmenu';d.setAttribute('role','menu');d.setAttribute('aria-label',PN[pid][0]+' 的操作');
  d.innerHTML=it('fs','expand','全屏打开',0,'Esc 还原')+it('splitR','splitR','拆分到右侧',one)+it('splitD','splitD','拆分到下方',one)+it('max','square',S.maxG===gid?'还原分组':'最大化分组')+'<hr>'
    +it('pin','pin',pinned?'取消固定':'固定标签')+it('link','link','复制面板链接')+'<hr>'
    +it('close','x','关闭',pinned)+it('others','x','关闭其他标签',one)+it('right','x','关闭右侧标签',idx===g.tabs.length-1);
  document.body.appendChild(d);const w=250,h=d.offsetHeight;d.style.left=Math.max(8,Math.min(innerWidth-w-8,x))+'px';d.style.top=Math.max(8,Math.min(innerHeight-h-8,y))+'px';
  d.querySelector('button:not([disabled])').focus()}
document.addEventListener('contextmenu',e=>{const t=e.target.closest('.gtab');if(!t)return;e.preventDefault();openTabMenu(t.dataset.pid,t.dataset.g,e.clientX,e.clientY)});
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');
  if(document.getElementById('tabmenu')&&!e.target.closest('#tabmenu'))document.getElementById('tabmenu').remove();
  if(!b)return;const pid=b.dataset.pid,gid=b.dataset.g;
  switch(b.dataset.act){
    case 'fsOn':if(!pid)return;S.fs=pid;S.addMenu=null;render();break;
    case 'fsOff':S.fs=null;render();break;
    case 'ctxDo':{document.getElementById('tabmenu')?.remove();const g=findNode(S.lay[S.ws],gid)?.node;if(!g)return;
      switch(b.dataset.op){
        case 'fs':S.fs=pid;render();return;
        case 'splitR':moveTab(pid,gid,gid,'right');saveLay(true);break;
        case 'splitD':moveTab(pid,gid,gid,'bottom');saveLay(true);break;
        case 'max':S.maxG=S.maxG===gid?null:gid;break;
        case 'pin':S.pinTabs=S.pinTabs.includes(pid)?S.pinTabs.filter(x=>x!==pid):[...S.pinTabs,pid];save('pinTabs',S.pinTabs);toast(S.pinTabs.includes(pid)?'已固定：不会被「关闭其他」关掉':'已取消固定');break;
        case 'link':try{navigator.clipboard.writeText(location.href.split('#')[0]+'#'+pid).then(()=>toast('已复制面板链接'),()=>toast('复制失败，请手动复制地址栏'))}catch(_){toast('复制失败')}break;
        case 'close':removeTab(gid,pid);saveLay(true);break;
        case 'others':g.tabs=g.tabs.filter(x=>x===pid||S.pinTabs.includes(x));g.act=pid;saveLay(true);break;
        case 'right':{const i=g.tabs.indexOf(pid);g.tabs=g.tabs.filter((x,j)=>j<=i||S.pinTabs.includes(x));if(!g.tabs.includes(g.act))g.act=pid;saveLay(true);break}
      }renderMain();renderTop();break}
  }});
document.addEventListener('keydown',e=>{
  const t=e.target.closest&&e.target.closest('.gtab');
  if(t&&(e.key==='ContextMenu'||(e.shiftKey&&e.key==='F10'))){e.preventDefault();const r=t.getBoundingClientRect();openTabMenu(t.dataset.pid,t.dataset.g,r.left,r.bottom+4);return}
  if(e.key!=='Escape')return;
  const m=document.getElementById('tabmenu')||document.getElementById('askpop');if(m){m.remove();return}
  if(S.fs){S.fs=null;render()}});

function render(){renderTop();renderSide();renderMain();renderAsst();renderXm()}
let toastTimer=null;
function toast(msg,undo){const el=document.getElementById('toast');el.innerHTML=`<span>${esc(msg)}</span>${undo?'<button data-act="undo">撤销</button>':''}`;el.hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>{el.hidden=true},4000)}
let lastResolved=null;

document.addEventListener('click',e=>{
  const b=e.target.closest('[data-act]');
  if(S.usage && !e.target.closest('.pop') && !(b&&b.dataset.act==='usage')){S.usage=false;renderTop()}
  if(!b) return; const a=b.dataset.act;
  if(b.tagName==='A') e.preventDefault();
  switch(a){
    case 'ws': S.ws=b.dataset.ws; S.atab='chat'; S.maxG=null; S.addMenu=null; render(); break;
    case 'conv': S.conv[S.ws]=b.dataset.id; S.atab='chat'; if(!S.asst){S.asst=true;save('asst',true)} renderSide(); renderAsst(); renderXm(); break;
    case 'side': S.side=!S.side; S.focus=false; save('side',S.side); render(); break;
    case 'asst': S.asst=!S.asst; S.focus=false; save('asst',S.asst); render(); break;
    case 'focus': S.focus=!S.focus; S.side=!S.focus; S.asst=!S.focus; save('side',S.side); save('asst',S.asst); render(); toast(S.focus?'专注模式：两侧已收起':'已退出专注模式'); break;
    case 'usage': S.usage=!S.usage; renderTop(); break;
    case 'openPending': S.asst=true; S.atab='pending'; S.usage=false; render(); break;
    case 'openChat': S.asst=true; S.atab='chat'; render(); break;
    case 'openTasks': S.asst=true; S.atab='tasks'; render(); break;
    case 'atab': S.atab=b.dataset.t; renderAsst(); break;
    case 'rtab': S.rtab=b.dataset.t; renderMain(); break;
    case 'goPaper': if(S.ws!=='learning') S.ws='research'; openPanel('paper'); render(); if(b.dataset.to) setTimeout(()=>rdJump(b.dataset.to),30); break;
    case 'goExp': S.ws='research'; openPanel('exp'); render(); break;
    case 'reveal': S.revealed=true; renderMain(); break;
    case 'rate': S.revealed=false; S.pos=Math.min(12,S.pos+1); renderMain(); break;
    case 'quiz': S.quiz=b.dataset.k; renderAsst(); break;
    case 'accept': S.accepted=!S.accepted; renderAsst(); renderMain(); break;
    case 'todo': S.done[b.dataset.id]=b.checked; renderMain(); break;
    case 'resolve': { const p=S.pending.find(x=>x.id===b.dataset.id); const idx=S.pending.indexOf(p); lastResolved={p,idx}; S.pending.splice(idx,1); render(); toast(p.acts[+b.dataset.i][2],true); break; }
    case 'undo': if(lastResolved){S.pending.splice(lastResolved.idx,0,lastResolved.p);lastResolved=null;render();document.getElementById('toast').hidden=true} break;
    case 'askSel': S.asst=true; S.atab='chat'; S.conv.research='rp'; S.msgs.research.rp.push({me:1,text:'“We aim to improve recall on tail predicates…” 这句里的 tail predicates 具体指什么？'},{by:'rp',t:'现在',text:'指训练集里出现次数很少的关系类别，比如「挂在」「支撑」。3DSSG 里前 10 类关系占了大部分样本，剩下的就是尾部。'}); render(); break;
    case 'askCoach': S.asst=true; S.atab='chat'; S.conv.learning='co'; S.msgs.learning.co.push({me:1,text:'门控值是逐通道的还是标量？和 GAT 的注意力系数有什么区别？'},{by:'co',t:'现在',text:'论文里是逐通道的：每条边一个和消息同维的向量。GAT 的注意力系数是每条边一个标量，并在邻居之间做 softmax 归一化；门控各自独立，不做归一化。要我出一题检查一下吗？'}); render(); break;
    case 'sug': document.getElementById('ask').value=b.textContent; document.getElementById('ask').focus(); break;
    case 'cmdk': toast('原型：这里打开命令面板（⌘K）'); break;
    case 'toast': toast(b.dataset.msg); break;
  }
});
document.addEventListener('change',e=>{const b=e.target.closest('[data-act="todo"]');if(b){S.done[b.dataset.id]=b.checked;renderMain()}});
document.getElementById('composer').addEventListener('submit',e=>{
  e.preventDefault(); const inp=document.getElementById('ask'); const v=inp.value.trim(); if(!v) return;
  const cid=S.conv[S.ws]; const list=S.msgs[S.ws][cid]; const w=WS[S.ws]; const c=w.convs.find(x=>x.id===cid);
  const by = cid==='g' ? c.members[0] : cid;
  list.push({me:1,text:v}); inp.value=''; renderAsst();
  setTimeout(()=>{list.push({by,t:'现在',text:'（原型）收到。真实版本会在这里回答，并附上出处。'});renderAsst()},500);
});
document.addEventListener('keydown',e=>{
  if(e.key==='Escape'&&S.usage){S.usage=false;renderTop()}
  if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'){e.preventDefault();toast('原型：这里打开命令面板（⌘K）')}
  if((e.metaKey||e.ctrlKey)&&e.key==='.'){e.preventDefault();S.focus=!S.focus;S.side=!S.focus;S.asst=!S.focus;render()}
});
/*@LIVE@*/
render();
})();
