
/* ---------- 小墨 ---------- */
P.pin='<path d="M12 17v5M9 3h6l-1 6 3 3v2H7v-2l3-3z"/>';
P.more='<circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/>';
P.pen='<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>';
P.chart='<path d="M3 3v18h18"/><path d="m7 15 4-4 3 3 5-6"/>';
S.xm=true; S.xmWin=null; S.pins=load('pins',{ds:false,oc:true,gpu:false}); S.xmQA=[];
const apprCount=()=>S.pending.filter(p=>p.kind!=='info').length;
const infoCount=()=>S.pending.filter(p=>p.kind==='info').length;
const BUBS=[['ask','问一句','chat'],['res','资源','gauge'],['focus','专注','focus'],['appr','审批','check'],['note','通知','bell'],['more','更多','plus']];
function renderXm(){
  const box=document.getElementById('xm'), win=document.getElementById('xmWin');
  document.documentElement.style.setProperty('--asst-w',(S.asst?384:56)+'px');
  const R=118, cx=38, cy=58, a0=95, step=19;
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
