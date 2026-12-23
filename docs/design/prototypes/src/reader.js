/* ---------- 论文阅读器：目录 / 重点分类 / 快速跳转 / 对照翻译 ---------- */
P.list='<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>';
P.lang='<path d="m5 8 6 6M4 14l6-6 2-3M2 5h12M7 2h1M22 22l-5-10-5 10M14 18h6"/>';
P.mark='<path d="m9 11-6 6v3h9l3-3"/><path d="m22 12-4.6 4.6a2 2 0 0 1-2.8 0l-5.2-5.2a2 2 0 0 1 0-2.8L14 4"/>';
P.star='<path d="m12 3 2.6 5.6 6.1.7-4.5 4.1 1.2 6-5.4-3-5.4 3 1.2-6L3.3 9.3l6.1-.7z"/>';
P.quote='<path d="M7 7h4v4H7zM7 11c0 3-1 5-3 6M15 7h4v4h-4zM15 11c0 3-1 5-3 6"/>';
P.target='<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>';
P.expand='<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>';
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
const FIGS=[['fig-1','图 1','Pipeline'],['h-m2','式 (2)','门控公式'],['tab-1','表 1','主要结果']];
S.rd=Object.assign({zh:true,hl:true,key:true,toc:true,tocPop:false,cat:'goal',fs:16.5,jump:{}},load('rd',{}));S.rd.tocPop=false;S.rd.jump={};
const saveRd=()=>save('rd',{zh:S.rd.zh,hl:S.rd.hl,key:S.rd.key,toc:S.rd.toc,cat:S.rd.cat,fs:S.rd.fs});
const seg=(arr,lang)=>arr.map(x=>typeof x==='string'?esc(x):(()=>{const k=KEY[x.k];const t=lang==='en'?k.en:k.zt;
  return lang==='en'?`<mark class="hl c-${k.cat}" id="${k.id}" data-k="${k.cat}" title="${CAT[k.cat][0]}">${esc(t)}</mark>`:`<mark class="hl c-${k.cat}">${esc(t)}</mark>`})()).join('');
function pipeFig(){
  const st=[['点云','N × 3 + RGB'],['物体 / 边嵌入','PointNet · 边几何特征'],['门控消息传递 × L','g = σ(W·e) · 残差'],['节点 / 边分类','160 类物体 · 26 类谓词'],['场景图','物体 + 关系']];
  return `<figure class="pfig" id="fig-1"><div class="pipe">${st.map(([a,b],i)=>`${i?'<span class="arr" aria-hidden="true">→</span>':''}<div class="stage${i===2?' key':''}"><b>${a}</b><span>${b}</span></div>`).join('')}</div>
    <figcaption><b>图 1</b> 整体流程。核心改动在第三步：每条边的消息先乘以门控，再与残差相加。</figcaption></figure>`;
}
function eqBlock(){return `<div class="peq hl-block c-method" id="h-m2" data-k="method"><span>g<sub>ij</sub> = σ(W<sub>g</sub> e<sub>ij</sub>),&nbsp;&nbsp; m<sub>ij</sub> = g<sub>ij</sub> ⊙ φ(h<sub>j</sub>, e<sub>ij</sub>) + α · φ(h<sub>j</sub>, e<sub>ij</sub>)</span><span class="eqn">(2)</span></div>`}
function tabBlock(){return `<figure class="pfig" id="tab-1"><figcaption style="margin:0 0 8px"><b>表 1</b> 3DSSG 上的主要结果，均为第 34 轮。</figcaption><div style="overflow-x:auto"><table class="ptab">
  <thead><tr><th scope="col">方法</th><th scope="col" class="r">mR@50</th><th scope="col" class="r">尾部 mR@50</th><th scope="col" class="r">常见 R@50</th></tr></thead>
  <tbody><tr><th scope="row">OCRL（基线）</th><td class="r num">23.99</td><td class="r num">9.71</td><td class="r num">61.5</td></tr>
  <tr><th scope="row">Ours，无残差</th><td class="r num">25.05</td><td class="r num">12.80</td><td class="r num">60.6</td></tr>
  <tr class="best"><th scope="row">Ours</th><td class="r num">26.47</td><td class="r num">14.14</td><td class="r num">61.2</td></tr></tbody></table></div></figure>`}
function readerHtml(){
  const r=S.rd, counts={}; KEYS.forEach(k=>counts[k.cat]=(counts[k.cat]||0)+1);
  const secKeys=s=>[...new Set(KEYS.filter(k=>paperSecOf(k.id)===s.id).map(k=>k.cat))];
  const toc=`<nav class="rtoc${r.toc?'':' hide'}${r.tocPop?' pop':''}" aria-label="目录">
    <div class="rh">目录</div>${PAPER.map(s=>`<button class="ti${s.lvl?' l2':''}" data-act="rdJump" data-to="${s.id}" data-sec="${s.id}"><span class="tn">${s.n}</span><span class="tt">${s.t}</span><span class="tdots">${secKeys(s).map(c=>`<i style="background:var(${CAT[c][1]})" title="${CAT[c][0]}"></i>`).join('')}</span></button>`).join('')}
    <div class="rh" style="margin-top:14px">图表与公式</div>${FIGS.map(([id,a,b])=>`<button class="ti" data-act="rdJump" data-to="${id}"><span class="tn">${a}</span><span class="tt">${b}</span></button>`).join('')}</nav>`;
  const keyItem=k=>`<div class="kitem c-${k.cat}"><button class="ksum" data-act="rdJump" data-to="${k.id}">${esc(k.sum)}</button>
      <div class="kacts"><button data-act="rdNote" data-id="${k.id}">${ic('pen',13)}记笔记</button><button data-act="rdCite" data-id="${k.id}">${ic('quote',13)}引用到对话</button><button data-act="rdJump" data-to="${k.id}">${ic('target',13)}定位原文</button></div></div>`;
  const rail=`<aside class="rkey${r.key?'':' hide'}" aria-label="阅读重点"><div class="rh">阅读重点 <span class="muted" style="font-weight:400">研究伙伴整理</span></div>
    ${Object.entries(CAT).map(([c,[n]])=>`<section class="kgrp"><h4><i style="background:var(${CAT[c][1]})"></i>${n}<span class="muted num">${counts[c]||0}</span></h4>${KEYS.filter(k=>k.cat===c).map(keyItem).join('')}</section>`).join('')}</aside>`;
  const drawer=`<div class="rdraw${r.key?'':' hide'}"><div class="dtabs" role="tablist">${Object.entries(CAT).map(([c,[n]])=>`<button role="tab" aria-selected="${r.cat===c}" data-act="rdCat" data-c="${c}">${n.split(' ')[0]} <span class="muted num">${counts[c]}</span></button>`).join('')}
      <button class="iconbtn sm" style="margin-left:auto" data-act="rdKey" aria-label="收起阅读重点">${ic('x',14)}</button></div>
    <div class="dlist">${KEYS.filter(k=>k.cat===r.cat).map(k=>`<div class="kcard c-${k.cat}"><p>${esc(k.en||k.sum)}</p>${k.en?`<p class="muted">${esc(k.zt)}</p>`:''}<div class="kacts"><button data-act="rdNote" data-id="${k.id}">${ic('pen',13)}记笔记</button><button data-act="rdCite" data-id="${k.id}">${ic('quote',13)}引用到对话</button><button style="margin-left:auto" data-act="rdJump" data-to="${k.id}">${ic('target',13)}定位原文</button></div></div>`).join('')}</div></div>`;
  const chips=[...Object.entries(CAT).map(([c,[n]])=>`<button class="jchip c-${c}" data-act="rdNext" data-c="${c}" title="依次跳到每一处${n}"><i></i>${n.split(' ')[0]} <span class="num">${counts[c]}</span></button>`),
    `<button class="jchip" data-act="rdJump" data-to="fig-1">Pipeline 图</button>`,`<button class="jchip" data-act="rdJump" data-to="tab-1">结果表</button>`].join('');
  const body=PAPER.map(s=>{let h=`<h${s.lvl?3:2} id="${s.id}" class="psec" data-sec="${s.id}">${s.n?`<span class="sn">${s.n}</span>`:''}${s.t}</h${s.lvl?3:2}>`;
    s.paras.forEach(([en,zh],i)=>{h+=`<div class="pp" id="${s.id}-p${i+1}"><span class="pn" aria-hidden="true">¶${i+1}</span><p class="en">${seg(en,'en')}</p>${r.zh?`<p class="zh">${seg(zh,'zh')}</p>`:''}</div>`;
      if(s.eq&&i===0)h+=eqBlock();});
    if(s.fig)h+=pipeFig(); if(s.tab)h+=tabBlock(); return h}).join('');
  return `<div class="reader${r.hl?'':' nohl'}" style="--pfs:${r.fs}px">
    <div class="rtool"><div class="rtrow">
      <button class="tool" data-act="rdToc" aria-pressed="${r.toc}">${ic('list',15)}目录</button>
      <button class="tool" data-act="rdZh" aria-pressed="${r.zh}">${ic('lang',15)}全文翻译</button>
      <button class="tool" data-act="rdHl" aria-pressed="${r.hl}">${ic('mark',15)}重点高亮</button>
      <button class="tool" data-act="rdKey" aria-pressed="${r.key}">${ic('star',15)}阅读重点</button>
      <span style="margin-left:auto;display:flex;gap:2px"><button class="tool" data-act="rdFs" data-d="-1" aria-label="缩小字号">A−</button><button class="tool" data-act="rdFs" data-d="1" aria-label="放大字号">A+</button>
      <button class="tool" data-act="rdFocus" aria-pressed="${S.focus&&!!S.maxG}" title="全屏专注：收起两侧并最大化">${ic('expand',15)}专注</button></span></div>
      <div class="jstrip" aria-label="快速跳转"><span class="small muted">跳到</span>${chips}</div>
      <div class="rprog"><i id="rprog"></i></div>${toc.replace('class="rtoc','class="rtoc tocpop-src')}
    </div>
    ${drawer}
    <div class="rgrid">${toc}<article class="paper2"><h1>Edge-Aware Message Passing for 3D Scene Graph Prediction</h1>
      <p class="paper-meta">示例论文 · 12 页 · 研究伙伴已读过全文 · 共 ${KEYS.length} 处重点</p>${body}</article>${rail}</div>
  </div>`;
}
function paperSecOf(id){for(const s of PAPER){const flat=JSON.stringify(s.paras);if(flat.includes('"'+id+'"'))return s.id;if(id==='h-m2'&&s.eq)return s.id}return null}
function rdJump(id){const el=document.getElementById(id);if(!el)return;const body=el.closest('.gbody');
  if(body){const top=el.getBoundingClientRect().top-body.getBoundingClientRect().top+body.scrollTop-150;body.scrollTo({top,behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'})}
  el.classList.remove('flash');void el.offsetWidth;el.classList.add('flash');}
function rdSpy(body){const r=body.querySelector('.reader');if(!r)return;const top=body.getBoundingClientRect().top+170;let cur=null;
  r.querySelectorAll('.paper2 .psec').forEach(h=>{if(h.getBoundingClientRect().top<top)cur=h.id});
  r.querySelectorAll('.rtoc .ti[data-sec]').forEach(b=>b.classList.toggle('on',b.dataset.sec===(cur||'s-abs')));
  const p=document.getElementById('rprog');if(p)p.style.width=Math.min(100,body.scrollTop/Math.max(1,body.scrollHeight-body.clientHeight)*100)+'%'}
document.addEventListener('scroll',e=>{const b=e.target;if(b.classList&&b.classList.contains('gbody'))rdSpy(b)},true);
document.addEventListener('click',e=>{
  const b=e.target.closest('[data-act]');
  if(S.rd.tocPop&&!e.target.closest('.rtoc')&&!(b&&b.dataset.act==='rdToc')){S.rd.tocPop=false;renderMain()}
  if(!b)return;const a=b.dataset.act;
  const wide=()=>{const r=document.querySelector('.reader');return r&&r.clientWidth>=760};
  switch(a){
    case 'rdJump':{const to=b.dataset.to;if(S.rd.tocPop){S.rd.tocPop=false;renderMain()}setTimeout(()=>rdJump(to),0);break}
    case 'rdNext':{const c=b.dataset.c;const list=KEYS.filter(k=>k.cat===c);const i=((S.rd.jump[c]??-1)+1)%list.length;S.rd.jump[c]=i;rdJump(list[i].id);toast(`${CAT[c][0]} ${i+1}/${list.length}：${list[i].sum}`);break}
    case 'rdCat':S.rd.cat=b.dataset.c;saveRd();renderMain();break;
    case 'rdToc':if(wide()){S.rd.toc=!S.rd.toc;saveRd()}else S.rd.tocPop=!S.rd.tocPop;renderMain();break;
    case 'rdZh':S.rd.zh=!S.rd.zh;saveRd();renderMain();break;
    case 'rdHl':S.rd.hl=!S.rd.hl;saveRd();renderMain();break;
    case 'rdKey':S.rd.key=!S.rd.key;saveRd();renderMain();break;
    case 'rdFs':S.rd.fs=Math.max(14,Math.min(21,S.rd.fs+(+b.dataset.d)));saveRd();renderMain();break;
    case 'rdFocus':{const g=b.closest('.grp');const on=!(S.focus&&S.maxG);S.focus=on;S.side=!on;S.asst=!on;S.maxG=on&&g?g.dataset.g:null;render();toast(on?'专注阅读：两侧已收起，目录和重点在两边':'已退出专注');break}
    case 'rdNote':{const k=KEY[b.dataset.id];toast('已记到阅读笔记：'+k.sum);break}
    case 'rdCite':{const k=KEY[b.dataset.id];S.asst=true;S.atab='chat';S.msgs.research.g.push({me:1,text:'引用「'+(k.en||k.sum)+'」——'+CAT[k.cat][0]});render();toast('已引用到 3DSSG 群聊');break}
  }
});
/* 选中文字时浮出操作条 */
document.addEventListener('mouseup',e=>{const old=document.getElementById('selpop');if(old&&!e.target.closest('#selpop'))old.remove();
  if(!e.target.closest('.paper2'))return;const sel=getSelection();const t=sel&&String(sel).trim();if(!t||t.length<4)return;
  const rc=sel.getRangeAt(0).getBoundingClientRect();const d=document.createElement('div');d.id='selpop';d.className='selbar';d.setAttribute('role','toolbar');d.setAttribute('aria-label','选中文字的操作');
  d.style.cssText=`position:fixed;margin:0;z-index:60;left:${Math.max(8,Math.min(innerWidth-330,rc.left))}px;top:${Math.max(8,rc.top-48)}px`;
  d.innerHTML=`<button class="primary" data-act="askSel">问助手</button><button data-act="toast" data-msg="已记到阅读笔记">记笔记</button><button data-act="toast" data-msg="已标为核心观点">标为重点</button><button data-act="toast" data-msg="已生成复习卡草稿">做成复习卡</button>`;
  document.body.appendChild(d)});
