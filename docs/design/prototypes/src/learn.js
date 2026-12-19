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
