/* ---------- 实验：记录（每个想法一份档案）/ 队列 / 看板 ---------- */
const EXPS=[
 {id:'edge-pool',name:'edge-pool：按边特征给消息加门控',st:'run',stl:'运行中',meta:'v2 · GPU 0 · 34/50 轮',runs:4,full:1},
 {id:'idea-07',name:'idea-07：OCRL 基线复现',st:'run',stl:'运行中',meta:'GPU 1 · 12/30 轮',runs:1,
  idea:'在我们的数据划分上复现 OCRL，作为所有对比的同轮基线。',src:['OCRL 原文与官方代码','12 月 3 日组会：基线必须同划分、同轮比较'],
  impl:'官方代码，只改数据加载，分支 exp/ocrl-repro。',steps:[['12/17','开跑，GPU 1']],obs:[],res:'第 12 轮 mR@50 18.2，与论文同轮数值相差 0.4。',next:'跑满 30 轮后冻结，作为后续实验的基线。'},
 {id:'idea-09',name:'idea-09：关系先验',st:'idea',stl:'想法',meta:'未实现 · 1 篇参考',runs:0,
  idea:'用训练集统计的「物体对 → 关系」先验，修正罕见关系的打分。',src:['12 月 10 日组会讨论','研究伙伴推荐的 1 篇相关论文'],
  impl:'还没开始。代码助手估计改动 1 个文件，约 80 行。',steps:[],obs:[],res:'',next:'等 edge-pool-v2 跑完，看还剩多少尾部召回空间。'},
 {id:'idea-05',name:'idea-05：辅助分割损失',st:'done',stl:'有结论 · 无效',meta:'2 次运行 · 12 月 2 日结束',runs:2,
  idea:'加一个点级语义分割的辅助损失，看能否让物体特征更好。',src:['自己的猜想'],impl:'分支 exp/aux-seg，损失权重 0.1 和 0.3 各跑一次。',
  steps:[['11/28','两组权重同时开跑'],['12/02','都结束']],obs:[['物体分类提升 0.6，但关系召回没有变化','关系错误主要不在物体特征上']],
  res:'mR@50 与基线相差在 ±0.2 内。',next:'放弃。结论记进 3DSSG 项目记忆：关系问题出在聚合，不在物体特征。'}
];
S.expSel='edge-pool'; S.refreshes=0; S.autoRef=true;
function expList(){
  const grp=[['run','运行中'],['idea','想法'],['done','有结论']];
  return grp.map(([k,n])=>{const it=EXPS.filter(e=>e.st===k);return `<div class="elh">${n} <span class="num">${it.length}</span></div>`+it.map(e=>`<button class="eli" aria-current="${S.expSel===e.id}" data-act="openExp" data-id="${e.id}"><span class="edot ${e.st}"></span><span style="flex:1;min-width:0"><b>${esc(e.name.split('：')[0])}</b><span class="small muted">${esc(e.name.split('：')[1]||'')}</span><span class="small muted" style="display:block">${esc(e.meta)}</span></span></button>`).join('')}).join('')
    +`<button class="btn" style="width:100%;margin-top:8px;border-style:dashed" data-act="toast" data-msg="原型：这里新建一个想法，填想法是什么、从哪来">${ic('plus',14)}记一个想法</button>`;
}
function dossierHtml(e){
  const nav=[['exs-idea','想法'],['exs-src','从哪来'],['exs-impl','实现'],['exs-steps','过程'],['exs-obs','现象与分析'],['exs-res','结果'],['exs-next','下一步']];
  const head=`<div class="dhead"><div class="small muted">${e.stl} · ${e.meta}</div><h2>${esc(e.name)}</h2>
    <div class="dnav">${nav.map(([id,n])=>`<button data-act="rdJump" data-to="${id}">${n}</button>`).join('')}</div></div>`;
  if(!e.full){
    return head+`<div class="dsecs">
      <section id="exs-idea"><h3>想法</h3><p>${esc(e.idea)}</p></section>
      <section id="exs-src"><h3>从哪来</h3><ul>${e.src.map(x=>`<li>${esc(x)}</li>`).join('')}</ul></section>
      <section id="exs-impl"><h3>怎么实现</h3><p>${esc(e.impl)}</p></section>
      <section id="exs-steps"><h3>过程</h3>${e.steps.length?`<ol class="steps">${e.steps.map(([d,t])=>`<li><span class="num">${d}</span><span>${esc(t)}</span></li>`).join('')}</ol>`:'<p class="muted">还没有运行。</p>'}</section>
      <section id="exs-obs"><h3>现象与分析</h3>${e.obs.length?e.obs.map(([a,b])=>`<div class="obs"><b>${esc(a)}</b><span><span class="muted">分析：</span>${esc(b)}</span></div>`).join(''):'<p class="muted">还没有现象。跑完后实验员会按运行记录补上。</p>'}</section>
      <section id="exs-res"><h3>结果</h3><p>${e.res?esc(e.res):'<span class="muted">暂无。</span>'}</p></section>
      <section id="exs-next"><h3>结论与下一步</h3><p>${esc(e.next)}</p></section></div>`;
  }
  return head+`<div class="dsecs">
    <section id="exs-idea"><h3>想法</h3><p>尾部谓词在消息聚合时被高频关系淹没。给每条边算一个逐通道门控，按边缩放消息，让罕见关系保住信号；同时保留一条不加门控的残差，避免常见谓词掉点。</p></section>
    <section id="exs-src"><h3>从哪来</h3><ul>
      <li>论文 <a href="#" data-act="goPaper" data-to="h-c1">Edge-Aware Message Passing §1 贡献 (1)</a>：门控的基本形式</li>
      <li>自己的观察：基线 OCRL 在出现少于 100 次的谓词上 R@50 不到 10</li>
      <li>12 月 3 日组会：建议先只改聚合，不动特征提取</li></ul></section>
    <section id="exs-impl"><h3>怎么实现</h3>
      <p>在 <code>models/gnn.py</code> 的消息函数里加门控，配置项 <code>gate: channel | scalar | none</code>。v2 在 v1 基础上加了残差。</p>
<pre class="code"><span class="c"># models/gnn.py · exp/edge-pool-v2 · a3f91c2</span>
def message(self, h_j, e_ij):
    m = self.phi(torch.cat([h_j, e_ij], dim=-1))
    g = torch.sigmoid(self.gate(e_ij))        <span class="c"># 逐通道门控</span>
<span class="a">+   return g * m + self.res_scale * m        # v2：保留残差</span>
<span class="d">-   return g * m</span></pre>
      <details class="dmore"><summary>代码与配置 · 分支 exp/edge-pool-v2 · 改动 2 个文件 +38 −4</summary>
        <div class="kv"><span>提交</span><code>a3f91c2</code><span>lr</span><code>1e-3 → 5e-4</code><span>res_scale</span><code>— → 0.5</code><span>batch_size</span><code>16 → 12（第 35 轮起）</code></div>
        <p class="small muted" style="margin:6px 0 0">每次运行自动记下当时的提交和完整配置。</p></details></section>
    <section id="exs-steps"><h3>过程</h3><ol class="steps">
      <li><span class="num">12/06</span><span>v1 开跑：逐通道门控，lr 1e-3，50 轮</span></li>
      <li><span class="num">12/09</span><span>v1 结束：尾部 mR@50 +3.1，但常见谓词 R@50 掉 0.9</span></li>
      <li><span class="num">12/10</span><span>组会讨论后决定加残差，lr 降到 5e-4</span></li>
      <li><span class="num">12/13</span><span>v2 开跑，GPU 0</span></li>
      <li><span class="num">12/17</span><span>第 35 轮显存不足中断，等你在审批里决定是否降 batch 继续</span></li></ol></section>
    <section id="exs-obs"><h3>现象与分析</h3>
      <div class="obs"><b>前 10 轮尾部召回涨得比基线快</b><span><span class="muted">分析：</span>门控一开始就压低高频关系的消息，罕见边的信号更早进到节点表示。和论文 §4.3 的说法一致。</span><button class="link" data-act="goExp">证据：实验看板「尾部谓词召回」</button></div>
      <div class="obs"><b>常见谓词掉点从 v1 的 0.9 缩小到 v2 的 0.3</b><span><span class="muted">分析：</span>残差让被门控压低的常见关系仍有一部分消息通过。</span><button class="link" data-act="rdJump" data-to="exs-res">证据：下方结果表</button></div>
      <div class="obs pending"><b>待确认：门控值在常见关系边上平均更低</b><span><span class="muted">分析：</span>还没统计，需要导出验证集上的门控分布。</span><span class="small" style="color:var(--amber)">已交给实验员，跑完自动补进来</span></div></section>
    <section id="exs-res"><h3>结果 <span class="small muted" style="font-weight:400">统一取第 34 轮</span></h3>
      <div style="overflow-x:auto"><table class="ptab"><thead><tr><th scope="col">运行</th><th scope="col" class="r">mR@50</th><th scope="col" class="r">尾部 mR@50</th><th scope="col" class="r">常见 R@50</th></tr></thead><tbody>
        <tr><th scope="row">基线 OCRL</th><td class="r num">23.99</td><td class="r num">9.71</td><td class="r num">61.5</td></tr>
        <tr><th scope="row">edge-pool-v1</th><td class="r num">25.05</td><td class="r num">12.80</td><td class="r num">60.6</td></tr>
        <tr class="best"><th scope="row">edge-pool-v2 <span class="small muted">未跑完</span></th><td class="r num">26.47</td><td class="r num">14.14</td><td class="r num">61.2</td></tr></tbody></table></div>
      <p class="small muted" style="margin:6px 0 0">由运行记录直接生成，刷新不调用模型。</p></section>
    <section id="exs-next"><h3>结论与下一步</h3><p><b>暂定：</b>门控加残差有效。等 v2 跑满 50 轮再定。</p>
      <ul><li>v3：lr 5e-4 → 3e-4（队列第 1 位）</li><li>seed2：同配置换随机种子，确认不是偶然（队列第 2 位）</li></ul></section>
    <p class="small muted" style="margin:0">实验员按运行记录、提交和对话整理这份档案，每段标出来源。你改过的地方它不会覆盖，有新结果只追加。</p></div>`;
}
function tailBars(){const d=[['挂在',18.4,12.1],['支撑',22.0,17.3],['覆盖',9.2,5.0],['靠着',15.1,11.2],['属于',12.3,9.4],['嵌入',7.4,4.1]];
  return `<div class="chart"><div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px;margin-bottom:8px"><b>尾部谓词召回 R@50</b><span class="legend"><span><i></i>edge-pool-v2</span><span><i style="background:var(--teal)"></i>基线 OCRL</span></span></div>
    ${d.map(([n,a,b])=>`<div class="hbar" title="${n}：v2 ${a}，基线 ${b}"><span>${n}</span><span style="display:flex;flex-direction:column;gap:2px"><span class="b" style="width:${a/25*100}%;background:var(--accent)"></span><span class="b" style="width:${b/25*100}%;background:var(--teal)"></span></span><span class="num small" style="text-align:right">${a} / ${b}</span></div>`).join('')}
    <div class="small muted" style="margin-top:6px">数据源 runs: edge-pool-v2, ocrl-base · 指标 val/R@50/{谓词}</div></div>`}
const PANEL_EXTRA={
  exprec:()=>`<div class="exprec"><nav class="elist" aria-label="实验和想法">${expList()}</nav>
    <label class="esel"><span class="small muted">实验</span><select data-act="expSel">${EXPS.map(e=>`<option value="${e.id}" ${S.expSel===e.id?'selected':''}>${esc(e.name)}</option>`).join('')}</select></label>
    <article class="dossier">${dossierHtml(EXPS.find(e=>e.id===S.expSel))}</article></div>`,
  queue:()=>{const run='<span style="color:var(--ok);font-weight:500">● 运行中</span>';
    const q=(n,name,id,need,st,act)=>`<tr><th scope="row" class="muted">${n}</th><td>${id?`<button class="link" data-act="openExp" data-id="${id}">${name}</button>`:name}</td><td>${need}</td><td>${st}</td><td class="r"><button class="btn" style="height:28px;padding:0 10px;font-size:12px" data-act="toast" data-msg="原型：${act}">${act}</button></td></tr>`;
    return `<div class="pad" style="display:flex;flex-direction:column;gap:12px">
      <div class="row" style="flex-wrap:wrap"><b>实验队列</b><span class="small muted">运行中 2 · 排队 3 · 有空卡按顺序开始</span></div>
      <pre class="code"><span class="c"># 提议的接口：mantle-sdk 现在只记录运行，还没有队列</span>
mantle.queue.submit("edge-pool-v3", idea="edge-pool",
    cmd="python train.py --gate channel --lr 3e-4",
    gpus=1, min_mem_gb=20)</pre>
      <div style="overflow-x:auto"><table class="ptab"><thead><tr><th scope="col">#</th><th scope="col">实验</th><th scope="col">需要</th><th scope="col">状态</th><th scope="col" class="r">操作</th></tr></thead><tbody>
        ${q('','edge-pool-v2','edge-pool','1 卡 · 20 GB',run+' GPU 0 · 34/50','暂停')}
        ${q('','idea-07-ocrl-repro','idea-07','1 卡 · 24 GB',run+' GPU 1','暂停')}
        ${q('1','edge-pool-v3','edge-pool','1 卡 · 20 GB','排队 · 下一个','现在开始')}
        ${q('2','edge-pool-v2-seed2','edge-pool','1 卡 · 20 GB','排队','上移')}
        ${q('3','idea-09-prior-draft','idea-09','2 卡 · 30 GB','排队 · 等 2 张空卡','上移')}</tbody></table></div>
      <p class="small muted" style="margin:0">每条运行都挂在一个想法的档案下，跑完自动写进档案的「过程」和「结果」。</p></div>`},
  exp:()=>{const t=new Date(2026,11,17,13,20,4+S.refreshes*37),hh=n=>String(n).padStart(2,'0');
    return `<div class="pad">
      <div class="btool"><label class="small muted" for="boardSel">看板</label><select id="boardSel" class="chip laysel"><option>edge-pool 对比</option><option>尾部谓词专看</option><option>资源与速度</option></select>
        <span class="small muted">研究伙伴设计 · 定义 v3</span>
        <span class="small muted num" style="margin-left:auto">更新于 ${hh(t.getHours())}:${hh(t.getMinutes())}:${hh(t.getSeconds())}</span>
        <button class="btn" style="height:30px" data-act="boardRefresh">${ic('refresh',14)}刷新</button>
        <button class="btn" style="height:30px" data-act="toast" data-msg="原型：告诉研究伙伴要加什么图，它只改一次看板定义">让助手改看板</button></div>
      <p class="small muted" style="margin:6px 0 12px">刷新只按定义重新拉运行数据，不调用模型，图和指标每次格式一致。${S.autoRef?'每 5 分钟自动刷新。':''} <button class="link" data-act="autoRef">${S.autoRef?'关闭自动刷新':'开启自动刷新'}</button></p>
      <div class="tiles"><div class="tile"><div class="small muted">mR@50 · v2</div><span class="v num">26.47</span><span class="delta">+2.48</span></div>
        <div class="tile"><div class="small muted">尾部 mR@50</div><span class="v num">14.14</span><span class="delta">+4.43</span></div>
        <div class="tile"><div class="small muted">mR@20</div><span class="v num">20.44</span><span class="delta">+1.77</span></div>
        <div class="tile"><div class="small muted">常见 R@50</div><span class="v num">61.2</span><span class="delta" style="color:var(--warn)">−0.3</span></div></div>
      <div class="chart"><div style="display:flex;justify-content:space-between;margin-bottom:6px;flex-wrap:wrap;gap:6px"><b>验证集 mR@50</b><span class="legend"><span><i></i>edge-pool-v2</span><span><i class="base"></i>基线 OCRL</span></span></div>${chartSvg()}
        <div class="small muted">数据源 runs: edge-pool-v2, ocrl-base · 指标 val/mR@50 · 横轴训练轮数</div></div>
      ${tailBars()}
      <p class="small muted">GPU 占用在小墨的「资源」里看，需要时也可以从 + 添加「GPU 监控」面板。</p></div>`}
};
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;
  switch(b.dataset.act){
    case 'openExp':S.expSel=b.dataset.id;if(!grps(S.lay[S.ws]).some(g=>g.tabs.includes('exprec'))||S.ws!=='research'){S.ws='research'}openPanel('exprec');render();break;
    case 'boardRefresh':S.refreshes++;renderMain();toast('已拉取最新运行数据（没有调用模型）');break;
    case 'autoRef':S.autoRef=!S.autoRef;renderMain();break;
  }});
document.addEventListener('change',e=>{if(e.target.matches('[data-act="expSel"]')){S.expSel=e.target.value;renderMain()}});
