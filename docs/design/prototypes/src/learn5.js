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
