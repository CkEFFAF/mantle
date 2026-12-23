/* ---------- 自由布局：分组 + 标签，可拖动、分栏、调整大小 ---------- */
P.max='<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>';
P.min='<path d="M4 14h6v6M20 10h-6V4M14 10l7-7M3 21l7-7"/>';
P.pen=P.pen||'<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>';
P.chart=P.chart||'<path d="M3 3v18h18"/><path d="m7 15 4-4 3 3 5-6"/>';
const uid=()=>'n'+Math.random().toString(36).slice(2,8);
const G=(...tabs)=>({t:'grp',id:uid(),tabs,act:tabs[0]});
const SP=(dir,r,a,b)=>({t:'split',id:uid(),dir,r,a,b});
const PN={paper:['论文阅读','book'],notes:['阅读笔记','pen'],exp:['实验看板','chart'],gpu:['GPU 监控','gauge'],lnote:['学习笔记','pen'],review:['今日复习','cap'],sched:['日程','cal'],todo:['待办','check']};
const PGROUP=[['科研',['paper','notes','exp','gpu']],['学习',['lnote','review']],['日常',['sched','todo']]];
const PRESETS={
  research:{'阅读 + 实验':()=>SP('row',.56,G('paper','notes'),SP('col',.56,G('exp'),G('gpu'))),
            '专注阅读':()=>G('paper','notes','exp','gpu'),
            '实验为主':()=>SP('row',.62,G('exp','gpu'),G('paper','notes'))},
  learning:{'笔记 + 复习':()=>SP('row',.6,G('lnote'),G('review')),
            '对照论文':()=>SP('row',.5,G('paper'),SP('col',.55,G('lnote'),G('review'))),
            '单栏':()=>G('lnote','review')},
  daily:{'日程 + 待办':()=>SP('row',.5,G('sched'),G('todo')),
         '单栏':()=>G('sched','todo')}
};
S.lay={}; S.layName={}; S.maxG=null; S.addMenu=null; S.focusG=null;
Object.keys(WS).forEach(ws=>{const v=load('lay.'+ws,null);
  if(v&&v.root){S.lay[ws]=v.root;S.layName[ws]=v.name}else{const n=Object.keys(PRESETS[ws])[0];S.lay[ws]=PRESETS[ws][n]();S.layName[ws]=n}});
function saveLay(custom){if(custom)S.layName[S.ws]='自定义';save('lay.'+S.ws,{root:S.lay[S.ws],name:S.layName[S.ws]})}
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
  if(p==='paper') return `<div class="ptool"><button class="tool">目录</button><button class="tool">重点 3</button><button class="tool" aria-pressed="true">中英对照</button><button class="tool" aria-label="缩小字号">A−</button><button class="tool" aria-label="放大字号">A+</button></div>
    <div class="paper">
      <h1>Edge-Aware Message Passing for 3D Scene Graph Prediction</h1>
      <p class="paper-meta">示例论文 · 12 页 · 研究伙伴已读过全文</p>
      <h2>1&nbsp;&nbsp;Introduction</h2>
      <p class="en">3D semantic scene graph prediction labels objects in a point cloud and the relations between them. Rare relations are often missed. <mark>We aim to improve recall on tail predicates without losing accuracy on frequent ones.</mark></p>
      <p class="zh">3D 语义场景图预测要标出点云里的物体和它们之间的关系，罕见关系常被漏掉。我们希望在不降低常见谓词准确率的前提下，提高尾部谓词的召回率。</p>
      <div class="selbar" role="toolbar" aria-label="选中文字的操作">
        <button class="primary" data-act="askSel">问助手</button><button data-act="toast" data-msg="已记到阅读笔记">记笔记</button>
        <button data-act="toast" data-msg="已生成复习卡草稿，放进「3D 场景图基础」">做成复习卡</button><button>高亮</button></div>
      <div class="mynote"><b>我的笔记</b>尾部谓词＝出现次数很少的关系类别，例如「挂在」「支撑」。本文要解决的核心问题。</div>
      <p class="en">We introduce edge-aware message passing, in which each message is scaled by a gate computed from the edge features. The gate lets informative but infrequent relations keep their signal during aggregation.</p>
      <p class="zh">我们提出边感知消息传递：每条消息乘以一个由边特征算出的门控值，让有信息量但出现少的关系在聚合时保住信号。</p>
      <p class="en">On 3DSSG, the method improves mR@50 while keeping R@50 on frequent predicates within noise of the baseline.</p>
      <p class="zh">在 3DSSG 上，方法提高了 mR@50，常见谓词上的 R@50 与基线相差在噪声范围内。</p>
    </div>`;
  if(p==='notes') return `<div class="pad"><div style="max-width:680px;margin:0 auto">
      <h2 style="margin:0 0 4px;font-size:20px">阅读笔记 · Edge-Aware</h2><p class="small muted" style="margin:0 0 18px">昨天 22:10 编辑 · 3 处引用原文</p>
      <div class="quote"><blockquote>We aim to improve recall on tail predicates without losing accuracy on frequent ones.</blockquote><a href="#" data-act="goPaper">§1 ¶1 · 打开原文</a></div>
      <p style="font-size:15px;line-height:1.8;margin:0 0 16px">研究目标很清楚：长尾关系。评价要同时看 mR@K（尾部）和 R@K（整体）。</p>
      <div class="quote"><blockquote>Each message is scaled by a gate computed from the edge features.</blockquote><a href="#" data-act="goPaper">§1 ¶2 · 打开原文</a></div>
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
  const tabs=g.tabs.map(p=>`<div class="gtab" role="tab" draggable="true" data-pid="${p}" data-g="${g.id}" aria-selected="${g.act===p}" title="拖到其他分组，或拖到边上分出新的一栏">
      <button data-act="actTab" data-pid="${p}" data-g="${g.id}">${ic(PN[p][1],14)}<span>${PN[p][0]}</span></button>
      <button class="x" data-act="closeTab" data-pid="${p}" data-g="${g.id}" aria-label="关闭 ${PN[p][0]}">${ic('x',12,2)}</button></div>`).join('');
  const menu=S.addMenu===g.id?`<div class="addmenu" role="menu">${PGROUP.map(([n,ps])=>`<div class="small muted" style="padding:6px 10px 2px">${n}</div>`+ps.map(p=>`<button role="menuitem" data-act="addPanel" data-pid="${p}" data-g="${g.id}">${ic(PN[p][1],15)}<span>${PN[p][0]}</span>${open.some(x=>x.tabs.includes(p))?'<span class="small muted" style="margin-left:auto">已打开</span>':''}</button>`).join('')).join('')}</div>`:'';
  return `<section class="grp${S.focusG===g.id?' on':''}" data-g="${g.id}"><div class="gtabs" role="tablist">${tabs}
      <div class="gtools"><button class="iconbtn sm" data-act="addMenu" data-g="${g.id}" aria-label="在这个分组添加面板" aria-expanded="${S.addMenu===g.id}">${ic('plus',15)}</button>
      <button class="iconbtn sm" data-act="maxG" data-g="${g.id}" aria-label="${S.maxG===g.id?'还原分组':'最大化分组'}">${ic(S.maxG===g.id?'min':'max',15)}</button></div>${menu}</div>
    <div class="gbody scroll">${g.act?panelHtml(g.act):`<div class="empty">${ic('grid',22)}<p>这个分组是空的。点右上角 + 添加面板，或把别处的标签拖进来。</p></div>`}</div></section>`;
}
function renderMain(){
  const m=document.getElementById('main'); const root=S.lay[S.ws];
  const keep={}; m.querySelectorAll('.grp').forEach(g=>{const b=g.querySelector('.gbody');if(b)keep[g.dataset.g]=b.scrollTop});
  const mg=S.maxG&&findNode(root,S.maxG);
  m.innerHTML=`<div class="lay">${mg?grpHtml(mg.node):rnode(root)}<div class="drop" id="drop" hidden></div></div>`;
  m.querySelectorAll('.grp').forEach(g=>{const v=keep[g.dataset.g];if(v)g.querySelector('.gbody').scrollTop=v});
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
