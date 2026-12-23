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
        <div class="kacts"><button data-act="rdJump" data-to="${k.id}">${ic('target',13)}定位原文</button><button data-act="askPick" data-key="${k.id}">${ic('ask',13)}问…</button><button data-act="rdNote" data-id="${k.id}">${ic('pen',13)}记笔记</button></div></div>`).join('')}
      <p class="small muted" style="margin:8px 4px">研究伙伴读完全文后标注。点分类可筛选，点条目跳到原文。</p>`}
  if(r.stab==='notes') side=S.hlNotes.length?S.hlNotes.map(n=>`<div class="nitem"><button class="ksum" data-act="rdJump" data-to="${n.at}"><span class="nq">${esc(n.quote)}</span>${esc(n.text)}</button><span class="small muted">${n.time}</span></div>`).join('')
      :`<p class="small muted" style="margin:8px">还没有高亮和笔记。选中正文里的文字，点「记笔记」或「高亮」。</p>`;
  const body=PAPER.map(s=>{let h=`<h${s.lvl?3:2} id="${s.id}" class="psec" data-sec="${s.id}">${s.n?`<span class="sn">${s.n}</span>`:''}${s.t}</h${s.lvl?3:2}>`;
    s.paras.forEach(([en,zh],i)=>{const pid=`${s.id}-p${i+1}`, hasK=en.some(x=>typeof x!=='string');
      h+=`<div class="pp${hasK?' haskey':''}" id="${pid}"><span class="pn" aria-hidden="true">¶${i+1}</span><p class="en">${seg(en,'en')}</p>${r.zh?`<p class="zh">${seg(zh,'zh')}</p>`:''}
        <div class="pacts"><button data-act="askPick" data-para="${pid}">${ic('ask',13)}问…</button><button data-act="rdCiteP" data-para="${pid}">${ic('quote',13)}引用到对话</button><button data-act="rdNoteP" data-para="${pid}">${ic('pen',13)}记笔记</button></div></div>`;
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
      <aside class="rside" aria-label="阅读侧栏"><div class="stabs" role="tablist">${st('toc','目录')}${st('figs','图表',FIGS.length)}${st('keys','阅读重点',KEYS.length)}${st('notes','高亮笔记',S.hlNotes.length)}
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
    case 'rdNoteP':{const el=document.getElementById(b.dataset.para);S.hlNotes.unshift({id:uid(),at:b.dataset.para,quote:el.querySelector('.en').textContent.slice(0,60)+'…',text:'（新笔记）',time:'刚刚'});S.rd.side=true;S.rd.stab='notes';renderMain();toast('已记到高亮笔记');break}
    case 'rdCiteP':{const el=document.getElementById(b.dataset.para);const cv=S.conv[S.ws];S.asst=true;S.atab='chat';S.fs=null;(S.msgs[S.ws][cv]=S.msgs[S.ws][cv]||[]).push({me:1,text:'引用「'+el.querySelector('.en').textContent.slice(0,120)+'…」'});render();toast('已引用到当前对话');break}
    case 'askPick':{const r=b.getBoundingClientRect();openAsk(r.left,r.bottom+6,quoteOf(b),b.dataset.fig?'张图':b.dataset.para?'段':'条');break}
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
