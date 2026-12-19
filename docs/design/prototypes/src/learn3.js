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
