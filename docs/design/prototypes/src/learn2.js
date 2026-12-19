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
  return `<svg viewBox="0 0 120 112" class="hexsvg" role="img" aria-label="角度 ${a.length}/6：${a.join('、')||'无'}"><polygon points="${pts.map(p=>p[0]+','+p[1]).join(' ')}" class="hexo"/>${a.length?`<polygon points="${pts.map(p=>{const on=a.includes(p[2]);const f=on?1:.18;return (60+(p[0]-60)*f)+','+(56+(p[1]-56)*f)}).join(' ')}" class="hexi"/>`:''}${pts.map(([x,y,t])=>`<text x="${x+(x>60?6:x<60?-6:0)}" y="${y+(y<56?-4:y>56?11:4)}" text-anchor="${x>61?'start':x<59?'end':'middle'}" class="hext${a.includes(t)?' on':''}">${t}</text>`).join('')}</svg>`}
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
     <div class="klegend"><span><i class="lg old"></i>旧知识</span><span><i class="lg trunk"></i>主干</span><span><i class="lg joined"></i>已接入</span><span><i class="lg iso"></i>孤立·只能死记</span><span><i class="lg broken"></i>断口</span></div></div>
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
