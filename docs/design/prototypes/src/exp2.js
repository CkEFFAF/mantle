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
  const names={idea:'想法',var:'变体',find:'发现档案',doc:'领域文档',man:'实验手册',q:'实验队列',chat:'对话'};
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
const browseShell=(kind,list,doc,ph)=>`<div class="xwrap">
  <nav class="xnav${S.browse[kind]?' open':''}" aria-label="浏览">
    <button class="xbrowse" data-act="xBrowse" data-kind="${kind}" aria-expanded="${!!S.browse[kind]}">${ic('list',15)}浏览${ic(S.browse[kind]?'chevU':'chevD',14)}</button>
    <label class="xsearch">${ic('searchS',14)}<span class="sr-only">搜索</span><input data-search="${kind}" value="${esc(S.xq[kind])}" placeholder="${ph}" autocomplete="off"></label>
    ${kind==='exp'?`<div class="xfilter">${[['all','全部'],['run','运行中'],['queue','排队'],['idea','想法'],['done','已完成']].map(([k,l])=>`<button aria-pressed="${S.xf===k}" data-act="xFilter" data-f="${k}">${l}</button>`).join('')}</div>`:''}
    <div class="xlist" data-list="${kind}">${list}</div></nav>
  <article class="xmain">${doc}</article></div>`;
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
