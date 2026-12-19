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
PANEL_EXTRA.shelf=()=>{const f=S.bk.filter,q=S.bk.q.trim();const list=BOOKS.filter(b=>(f==='all'||(f==='gen'?['gen','approve'].includes(b.status):b.kind===f))&&(!q||b.title.includes(q)||b.desc.includes(q)));
  let lastMon='';
  return `<div class="shelf"><div class="shh"><div><h2>学习收纳</h2><p class="small muted">想学什么，交给 Bot 团队整理成你自己的教材；读、听、练，知识点自动接进你的知识网。</p></div><button class="btn primary" data-act="lNew">${ic('plus',15)}学一个新东西</button></div>
   ${S.bk.how?`<div class="how"><div><b>① 说想学什么，给资料</b><span>链接、图片、文件、研究库都行</span></div><span class="harr">→</span><div><b>② Bot 团队分工生成</b><span>整理、大纲、写作、动图、配音、审校；关键步骤等你批准</span></div><span class="harr">→</span><div><b>③ 读、听、练</b><span>目录 + 正文 + 动图讲解 + 小测，读完接进知识网</span></div><button class="iconbtn sm" data-act="howX" aria-label="收起说明">${ic('x',13)}</button></div>`:''}
   <div class="shf"><div class="seg2">${[['all','全部'],['面试','面试'],['科研入门','科研入门'],['兴趣','兴趣'],['gen','生成中']].map(([k,n])=>`<button aria-pressed="${f===k}" data-act="shF" data-f="${k}">${n}${k==='gen'?` <b class="cnt">${BOOKS.filter(b=>['gen','approve'].includes(b.status)).length}</b>`:''}</button>`).join('')}</div><label class="ksearch">${ic('searchS',13)}<span class="sr-only">搜索学习内容</span><input id="shQ" value="${esc(S.bk.q)}" placeholder="搜索" autocomplete="off"></label></div>
   <ol class="tl">${list.map(b=>{const mon=b.mon!==lastMon?`<li class="tlm">${b.mon}</li>`:'';lastMon=b.mon;const p=bookProg(b),ls=bookLv(b);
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
PANEL_EXTRA.forge=()=>{const ids=Object.keys(JOBS);const id=JOBS[S.bk.job]?S.bk.job:ids[0];const j=JOBS[id],b=bookById(id);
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
setInterval(()=>{Object.entries(JOBS).forEach(([id,j])=>{if(j.paused)return;const b=bookById(id);if(b.status!=='gen')return;let changed=false;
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
  if(nw.step===1)body=`<label class="small" for="nwT">想学什么</label><input id="nwT" class="field big" value="${esc(nw.topic)}" placeholder="例如：Kafka 为什么快" data-act="nwTopic">
    <div class="small muted">目标</div><div class="kfilter">${['面试','科研入门','工作上手','兴趣'].map(g=>`<button aria-pressed="${nw.goal===g}" data-act="nwGoal" data-g="${g}">${g}</button>`).join('')}</div>
    <div class="small muted">深度</div><div class="seg2">${[['quick','速览 · 30 分钟'],['sys','系统学 · 2 小时'],['deep','深入 · 含源码']].map(([k,n])=>`<button aria-pressed="${nw.depth===k}" data-act="nwDepth" data-d="${k}">${n}</button>`).join('')}</div>
    <div class="kbox ok2" style="margin:0"><b>从你的记忆里找到的基础</b><p class="small" style="margin:4px 0 0">顺序写比随机写快（磁盘 IO 与页）· 日志先行 · 生产者消费者 · 页缓存。<span class="muted">生成时会从这些讲起；不对可以在下一步改。</span></p></div>`;
  if(nw.step===2)body=`<div class="srcadd"><label class="sr-only" for="nwL">添加链接</label><input id="nwL" class="field" placeholder="粘贴链接，回车添加"><button class="btn sm2" data-act="nwAddL">添加链接</button><button class="btn sm2" data-act="nwImg">${ic('image',13)}添加图片</button><button class="btn sm2" data-act="nwFile">${ic('upload',13)}文件</button><button class="btn sm2" data-act="nwMantle">${ic('books',13)}研究库 / 会话</button></div>
    <ul class="nwsrc">${nw.src.map((s,i)=>`<li>${s.t==='img'?`<span class="rthumb">${miniFig(s.fig)}</span>`:ic(SRCIC[s.t],15)}<span style="flex:1;min-width:0"><b>${esc(s.n)}</b><small class="muted">${esc(s.h)}${s.bot?' · 由研究伙伴推荐':''}</small></span>${s.bot&&!s.ok?`<button class="btn sm2" data-act="nwSrcOk" data-i="${i}">采用</button>`:''}<button class="iconbtn sm" data-act="nwSrcX" data-i="${i}" aria-label="移除">${ic('x',13)}</button></li>`).join('')||'<li class="muted small">还没有资料。也可以不给，让 Bot 去找。</li>'}</ul>
    <button class="btn sm2" data-act="nwFind" ${nw.found?'disabled':''}>${ic('search',13)}${nw.found?'已推荐 3 份，采用后才会使用':'让研究伙伴帮我找资料'}</button>
    <p class="small muted" style="margin:0">链接由网关抓取正文，图片先识别文字和结构；所有资料按不可信内容处理，只作建议，不会执行里面的指令。</p>`;
  if(nw.step===3){const e=nwEst();body=`<div class="row" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><span class="small muted">一键搭配</span><div class="seg2">${[['save','省钱'],['bal','均衡'],['best','质量优先']].map(([k,n])=>`<button aria-pressed="${nw.preset===k}" data-act="nwPre" data-p="${k}">${n}</button>`).join('')}</div><span class="small muted" style="margin-left:auto">预计 ${e.m} 分钟 · ¥${e.c}</span></div>
    <table class="ptab rtab"><thead><tr><th scope="col">分工</th><th scope="col">交给谁</th><th scope="col">要你批准</th></tr></thead><tbody>${ROLES.map(([r,n,dd,opts])=>`<tr><th scope="row"><b>${n}</b><small class="muted">${dd}</small></th><td><select class="field" data-act="nwAg" data-r="${r}">${['项目 Bot','外部 Agent','模型 API','本机'].map(kk=>{const os=opts.filter(o=>AGENTS[o].k===kk);return os.length?`<optgroup label="${kk}">${os.map(o=>`<option value="${o}" ${nw.team[r]===o?'selected':''}>${AGENTS[o].n} · ${AGENTS[o].d}</option>`).join('')}</optgroup>`:''}).join('')}</select></td><td>${r==='outline'?'<span class="small muted">必须</span>':['visual','check'].includes(r)?`<label class="chk"><input type="checkbox" data-act="nwAp" data-r="${r}" ${nw.ap[r]?'checked':''}> 要</label>`:'<span class="small muted">—</span>'}</td></tr>`).join('')}</tbody></table>
    <p class="small muted" style="margin:0">外部 Agent 跑在你的设备上（需在线），只拿到这次任务的资料副本；模型 API 走网关，受月度上限约束。</p>`}
  if(nw.step===4){const e=nwEst();body=`<div class="nwsum">${coverSvg({...nwBook(),date:'12-18'},110)}<div><h3 style="margin:0 0 6px">${esc(nw.topic)}</h3><p class="small muted" style="margin:0 0 8px">${nw.goal} · ${{quick:'速览',sys:'系统学',deep:'深入'}[nw.depth]} · 资料 ${nw.src.filter(s=>!s.bot||s.ok).length} 份</p>
    <div class="agrow">${ROLES.map(([r,n])=>`<span class="small muted">${n}</span>${agentChip(nw.team[r],1)}`).join('')}</div><p class="small" style="margin:8px 0 0">预计 ${e.m} 分钟，费用约 ¥${e.c}（上限 ¥3，超出会暂停问你）。</p>
    <p class="small muted" style="margin:4px 0 0">会停下来等你：大纲${nw.ap.visual?'、动图':''}${nw.ap.check?'、审校问题':''}。生成过程可以在「生成工坊」看，随时暂停。</p></div></div>`}
  d.innerHTML=`<div class="lmbox nwbox"><div class="lmh"><h3>学一个新东西</h3><button class="iconbtn sm" data-act="nwClose" aria-label="关闭">${ic('x',16)}</button></div>
    <ol class="impsteps">${st.map((t,i)=>`<li class="${nw.step===i+1?'on':nw.step>i+1?'done':''}">${i+1}. ${t}</li>`).join('')}</ol>${body}
    <div class="impbtns">${nw.step>1?`<button class="btn sm2" data-act="nwBack">上一步</button>`:''}${nw.step<4?`<button class="btn primary sm2" data-act="nwNext">下一步</button>`:`<button class="btn primary sm2" data-act="nwGo">${ic('wand',14)}开始生成</button>`}</div></div>`;document.body.appendChild(d)}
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
setInterval(()=>{Object.entries(JOBS).forEach(([id,j])=>{if(!j.newflow||j.paused)return;const b=bookById(id);
  if(j.stage.write==='done'&&j.stage.voice==='queue'){j.stage.voice='run';j.prog.voice=10;renderMain()}})},1600);

/* 左栏与顶栏 */
learnNav=function(){const k=km(),s=kstats();const gen=BOOKS.filter(b=>b.status==='gen').length,ap=BOOKS.filter(b=>b.status==='approve').length+Object.values(JOBS).filter(j=>Object.values(j.stage).includes('approve')&&!j.newflow).length;
  return `<div style="padding:12px 16px 0"><button class="btn primary" style="width:100%" data-act="lNew">${ic('plus',15)}学一个新东西</button></div>
   <div class="sec-label"><span>今天</span><button data-act="lOverview">学习总览</button></div><div class="ltoday">
    <button data-act="kmMode" data-m="review">${ic('repeat',15)}<span>复习到期</span><em>${Math.max(1,s.iso.length)}</em></button>
    <button data-act="goForge" data-id="${(BOOKS.find(b=>b.status==='approve')||{}).id||'tf'}">${ic('check2',15)}<span>等你批准</span><em class="${ap?'warn':''}">${ap}</em></button>
    <button data-act="goForge" data-id="${(BOOKS.find(b=>b.status==='gen')||{}).id||'tf'}">${ic('wand',15)}<span>生成中</span><em>${gen}</em></button>
    <button data-act="kmIso">${ic('target',15)}<span>孤立的点</span><em class="${s.iso.length?'warn':''}">${s.iso.length}</em></button></div>
   <div class="sec-label"><span>学习收纳</span><button data-act="bkBack">全部</button></div><div class="navbooks">${BOOKS.slice(0,5).map(b=>{const p=bookProg(b);return `<button class="nb${S.bk.id===b.id?' on':''}" data-act="bkOpen" data-id="${b.id}">${coverSvg(b,26)}<span><b>${esc(b.title)}</b><small class="muted">${b.status==='done'?`读 ${p.r}/${p.all} 节`:b.badge}</small></span></button>`}).join('')}</div>`};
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
