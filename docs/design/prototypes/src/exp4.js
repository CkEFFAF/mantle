/* ---------- 运行记录 / 测试集评测 / 论文核验 / 周报 / 草稿 / Bot 管理 ---------- */
P.shield='<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>';
P.history='<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5M12 7v5l3 2"/>';
P.brain='<path d="M9 3a3 3 0 0 0-3 3 3 3 0 0 0-2 5 3 3 0 0 0 2 5 3 3 0 0 0 3 3V3zM15 3a3 3 0 0 1 3 3 3 3 0 0 1 2 5 3 3 0 0 1-2 5 3 3 0 0 1-3 3V3z"/>';
P.doc2='<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/>';
P.check2='<path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/>';
const SNAP={cfg:'configs/edge_pool_v2.yaml（完整配置已存档）',seed:'1234',split:'sha256:3f9a…c21e（data/split_3dssg.py · seed 2020）',env:'Python 3.11.9 · PyTorch 2.4.1 · CUDA 12.4 · 驱动 550.90',host:'lab-a100 · GPU 0 · A100-SXM4-40GB'};
const RUNS={
 'edge-pool/v1':[{id:'r-0412',st:'finished',by:'你',at:'12/06 10:12',end:'12/09 03:40',commit:'c81d0e2',ck:['ckpt/edge-pool-v1/best_val.pt（第 41 轮）','ckpt/edge-pool-v1/last.pt']},
   {id:'r-0417',st:'stopped',by:'实验员',at:'12/07 09:00',end:'12/07 15:22',commit:'c81d0e2',note:'试探 lr 2e-3',reason:'按 M-04 规则 R1 停止：第 15 轮 mR@50 19.8，低于基线 B-02 同轮 20.6',ck:['ckpt/edge-pool-v1-lr2e-3/ep15.pt']}],
 'edge-pool/v1-scalar':[{id:'r-0420',st:'poor',by:'实验员',at:'12/08 11:05',end:'12/11 02:10',commit:'d02b7aa',reason:'结果不佳：尾部只 +1.2。保留作为消融证据（F-03）',ck:['ckpt/edge-pool-v1-scalar/last.pt']}],
 'edge-pool/v2':[{id:'r-0438',st:'crashed',by:'你',at:'12/13 20:31',end:'12/17 13:05',commit:'a3f91c2',reason:'第 35 轮验证阶段 CUDA OOM（batch 16，见 F-04）',ck:['ckpt/edge-pool-v2/ep34.pt']},
   {id:'r-0451',st:'running',by:'实验员（经你批准）',at:'12/17 13:40',end:'',commit:'a3f91c2',note:'从 r-0438 第 34 轮检查点续跑，batch 12',ck:['ckpt/edge-pool-v2/ep34.pt（起点）']}],
 'ocrl-repro/base':[{id:'r-0449',st:'running',by:'你',at:'12/17 09:10',end:'',commit:'5b9e3f0',ck:[]}],
 'aux-seg/w01':[{id:'r-0391',st:'poor',by:'你',at:'11/28 10:00',end:'12/02 01:30',commit:'91aa0c4',reason:'结果不佳：在噪声内',ck:[]}],
 'aux-seg/w03':[{id:'r-0392',st:'poor',by:'你',at:'11/28 10:00',end:'12/02 01:44',commit:'91aa0c4',reason:'结果不佳：关系无变化（F-05）',ck:[]}]
};
const RST={finished:['完成','ok'],running:['运行中','run'],stopped:['已停止','warn'],crashed:['崩溃','bad'],poor:['结果不佳','warn'],failed:['失败','bad']};
S.tests={'edge-pool/v1':{by:'你',at:'12/09 15:20',ck:'best_val.pt · 第 41 轮（最优验证轮）',m:'mR@50 24.88 · 尾部 12.41 · R@50 60.3',appr:'你本人发起'}};
function runsHtml(v){const rs=RUNS[v.id]||[];if(!rs.length)return '';
  return `<section class="rruns"><h4>${ic('history',14)}运行 <span class="muted num">${rs.length}</span><span class="small muted" style="font-weight:400;margin-left:auto">失败和中止的运行也保留</span></h4>
   ${rs.map(r=>`<details class="rrun"${r.st==='running'?' open':''}><summary><span class="rst ${RST[r.st][1]}">${RST[r.st][0]}</span><code>${r.id}</code><span class="small muted">${r.by} · ${r.at}${r.end?' → '+r.end:''}</span>${r.note?`<span class="small">${esc(r.note)}</span>`:''}</summary>
     ${r.reason?`<p class="rreason">${esc(r.reason)}</p>`:''}
     <dl class="xdl rsnap"><dt>配置</dt><dd>${esc(v.id==='edge-pool/v2'?SNAP.cfg:v.cfg+'（完整配置已存档）')}</dd><dt>种子</dt><dd>${SNAP.seed}</dd><dt>数据划分</dt><dd>${SNAP.split}</dd>
       <dt>环境</dt><dd>${SNAP.env}</dd><dt>机器</dt><dd>${v.id.startsWith('ocrl')?'lab-a100 · GPU 1 · A100-SXM4-40GB':SNAP.host}</dd>
       <dt>代码</dt><dd><code>${r.commit}</code><span class="small muted">工作区干净</span></dd>
       <dt>检查点</dt><dd>${r.ck.length?r.ck.map(c=>`<code>${esc(c)}</code>`).join(''):'<span class="muted">无</span>'}</dd></dl></details>`).join('')}</section>`}
function testHtml(v){const t=S.tests[v.id];const done=v.st==='done';
  return `<section class="rtest"><h4>${ic('shield',14)}测试集评测 <span class="small muted" style="font-weight:400">每个变体只评一次，需要你批准</span></h4>
   ${t?`<div class="rtline"><span class="rst ok">已评测</span><span>${esc(t.m)}</span></div><div class="small muted">${t.by} · ${t.at} · 检查点 ${esc(t.ck)} · ${t.appr}</div>`
   :t===null?'<div class="rtline"><span class="rst warn">待批准</span><span class="small">已提交申请，在小墨「审批」里处理</span></div>'
   :`<div class="rtline"><span class="small muted">${done?'还没在测试集上评测。':'运行结束后才能申请测试集评测。'}</span>${done?`<button class="btn sm2" data-act="testReq" data-v="${v.id}">申请测试集评测</button>`:''}</div>`}</section>`}
const _vd=varDetail; varDetail=function(v){const h=_vd(v);const i=h.indexOf('<section class="xbl">');return h.slice(0,i)+runsHtml(v)+testHtml(v)+h.slice(i)};
/* 实验手册补充 */
DOCS.push({id:'M-04',sec:'manual',t:'自动止损规则',refs:['base:B-02'],body:`<p>由 SDK 在每次记录指标时检查，触发后运行以「按规则停止」结束，原因写进运行记录。</p><table class="ptab"><thead><tr><th scope="col">规则</th><th scope="col">条件</th><th scope="col">适用</th></tr></thead><tbody>
  <tr><th scope="row">R1</th><td>第 15 轮验证 mR@50 低于看板基线同轮</td><td>所有 3DSSG 变体</td></tr>
  <tr><th scope="row">R2</th><td>loss 出现 NaN 或 Inf</td><td>全部</td></tr>
  <tr><th scope="row">R3</th><td>连续 10 轮无提升，且低于父变体同轮</td><td>派生变体</td></tr></tbody></table><p class="small muted" style="margin-top:8px">修改规则需要你确认；bot 不能放宽规则。</p>`});
DOCS.push({id:'M-05',sec:'manual',t:'测试集使用规范',refs:['man:M-01'],body:`<ul><li>调参、选检查点只看验证集。</li><li>每个变体在测试集上只评一次，必须由你批准，记录发起人、时间和检查点。</li><li>重评需要写明理由，原记录保留。</li><li>论文表格里的测试集数字必须来自这里的记录。</li></ul>`});
/* 论文结论核验 */
const CLAIMS=[
 {id:'C-01',paper:'Edge-Aware §4.3',t:'尾部提升主要出现在前 10 轮',st:'一致',note:'v2 曲线与之相符。',refs:['var:edge-pool/v2','find:F-01']},
 {id:'C-02',paper:'Edge-Aware §1',t:'只改聚合、不重采样就能提升尾部且不伤常见类',st:'部分一致',note:'v1 上常见谓词掉 0.9，加残差（v2）后才成立。',refs:['var:edge-pool/v1','find:F-02']},
 {id:'C-03',paper:'Edge-Aware §5',t:'门控只增加约 6% 训练时间',st:'未验证',note:'可从 r-0451 的耗时统计核对。',refs:[]},
 {id:'C-04',paper:'OCRL 原文表 2',t:'OCRL mR@50 为 24.6',st:'不一致',note:'我们复现第 34 轮为 23.99，相差 0.6，可能是轮次与检查点选取不同。',refs:['base:B-02','base:B-01']}];
const CST={'一致':'f-ok','部分一致':'f-open','不一致':'bad2','未验证':''};
const _ent2=ent; ent=function(k){if(k.startsWith('claim:')){const c=CLAIMS.find(x=>x.id===k.slice(6));return {l:c.id,sub:c.t,ic:'check2',c:'claim'}}return _ent2(k)};
const _all2=allEntities; allEntities=function(){return _all2().concat(CLAIMS.map(c=>({k:'claim:'+c.id,refs:c.refs})))};
const _go2=goKey; goKey=function(k){if(k.startsWith('claim:')){S.kbSel=k.slice(6);S.browse.kb=0;if(S.ws!=='research')S.ws='research';openPanel('kb');render();return}_go2(k)};
const _kbl=kbList; kbList=function(){const q=S.xq.kb.trim().toLowerCase();const it=CLAIMS.filter(c=>!q||[c.id,c.t,c.paper,c.note].join(' ').toLowerCase().includes(q));
  const h=_kbl();const extra=it.length?`<div class="kbh">${ic('check2',13)}论文结论核验<span class="num">${it.length}</span></div><p class="small muted kbsub">论文里的说法，我们的实验是否复现。</p>`+it.map(c=>`<button class="kbi${S.kbSel===c.id?' on':''}" data-act="go" data-k="claim:${c.id}"><span class="kbid">${c.id}</span><span class="kbt">${esc(c.t)}</span><span class="pill2 ${CST[c.st]}">${c.st}</span></button>`).join(''):'';
  return h.includes('没有匹配')&&extra?extra:h+extra};
const _kbd=kbDoc; kbDoc=function(){const c=CLAIMS.find(x=>x.id===S.kbSel);if(!c)return _kbd();
  return `<div class="xdoc"><div class="xcrumb small muted">研究库 / 论文结论核验 / ${c.id}</div><div class="xhead"><h2>${esc(c.t)}</h2><span class="pill2 ${CST[c.st]}">${c.st}</span></div>
    <p class="small muted" style="margin:0">出自 ${esc(c.paper)}</p><p style="font-size:15px;line-height:1.75;margin:0">${esc(c.note)}</p>
    <section><h3>我们的证据</h3><div class="lks">${c.refs.map(k=>lk(k,1)).join('')||'<span class="small muted">还没有证据</span>'}</div></section>
    <div class="seg2" role="group" aria-label="核验状态">${['一致','部分一致','不一致','未验证'].map(s=>`<button aria-pressed="${c.st===s}" data-act="claimSt" data-id="${c.id}" data-s="${s}">${s}</button>`).join('')}</div>
    ${blBlock('claim:'+c.id)}</div>`};
/* 周报：模板生成，不调用模型 */
S.repWeek='this';
function reportMd(){return `# 3DSSG 周报 · 12 月 12 日 – 12 月 18 日

## 本周结束的运行
- edge-pool/v2 r-0438：崩溃，第 35 轮 CUDA OOM（F-04）
- edge-pool/v1 r-0417：按 M-04 R1 停止

## 正在运行
- edge-pool/v2 r-0451：34/50 轮，尾部 mR@50 14.14（基线 B-02 +4.43）
- ocrl-repro/base r-0449：12/30 轮

## 新发现
- F-02 残差把常见谓词掉点从 0.9 降到 0.3（结果 · 已验证）
- F-04 40 GB 卡上 batch 16 验证阶段显存不足（问题 · 已解决）

## 待解决
- F-03 标量门控几乎无效，为什么？

## 论文结论核验
- C-04 OCRL mR@50 24.6：不一致（复现 23.99）

## 下周计划（队列顺序）
${S.qCommitted.map((v,i)=>`${i+1}. ${v}`).join('\n')}
`}
PANEL_EXTRA.report=()=>{const L=(k)=>lk(k,1);
  return `<div class="bwrap"><div class="qhead" style="padding:0"><b>周报</b><select class="chip laysel" aria-label="周期"><option>本周 · 12/12 – 12/18</option><option>上周 · 12/05 – 12/11</option></select>
      <span class="small muted">按模板 v2 从档案生成，不调用模型，每周格式一致</span>
      <span style="margin-left:auto;display:flex;gap:6px"><button class="btn sm2" data-act="repCopy">${ic('copy',14)}复制 Markdown</button><button class="btn sm2" data-act="toast" data-msg="原型：发到 3DSSG 群聊">发到群聊</button></span></div>
    <div class="rep">
      <section><h3>本周结束的运行</h3><ul><li>${L('var:edge-pool/v2')} r-0438 <span class="rst bad">崩溃</span> 第 35 轮 CUDA OOM ${L('find:F-04')}</li><li>${L('var:edge-pool/v1')} r-0417 <span class="rst warn">已停止</span> 按 ${L('man:M-04')} R1</li></ul></section>
      <section><h3>正在运行</h3><ul><li>${L('var:edge-pool/v2')} r-0451 · 34/50 轮 · 尾部 mR@50 14.14（${L('base:B-02')} +4.43）</li><li>${L('var:ocrl-repro/base')} r-0449 · 12/30 轮</li></ul></section>
      <section><h3>新发现</h3><div class="lks">${L('find:F-02')}${L('find:F-04')}</div></section>
      <section><h3>待解决</h3><div class="lks">${L('find:F-03')}</div></section>
      <section><h3>论文结论核验</h3><div class="lks">${L('claim:C-04')}<span class="small muted">不一致</span></div></section>
      <section><h3>下周计划（队列顺序）</h3><ol>${S.qCommitted.map(v=>`<li>${L('var:'+v)}</li>`).join('')}</ol></section>
    </div><pre id="repOut" hidden>${esc(reportMd())}</pre></div>`};
/* 论文草稿：素材全部链接到档案，表格是带来源的快照 */
S.t1Fresh=false;
PANEL_EXTRA.draft=()=>{const asset=(code,title,k,fresh,extra='')=>`<div class="dasset${fresh?'':' stale'}"><div class="darow"><b>${code}</b><span>${title}</span>${fresh?'<span class="rst ok">最新</span>':'<span class="rst warn">已过期</span>'}${k}</div>${extra}</div>`;
  const t1=S.t1Fresh?'':`<p class="dwarn">3 格已过期：edge-pool/v2 从第 34 轮更新到第 40 轮（r-0451）。<button class="link" data-act="t1Upd">更新快照</button> <button class="link" data-act="toast" data-msg="原型：逐格显示旧值 → 新值">查看差异</button></p>`;
  return `<div class="bwrap"><div class="qhead" style="padding:0"><b>论文草稿</b><span class="small muted">工作标题：Gated Edge Message Passing for Long-Tail 3D Scene Graphs</span>
      <span style="margin-left:auto"><button class="btn sm2" data-act="toast" data-msg="原型：导出 LaTeX，每个数字带来源注释">导出 LaTeX</button></span></div>
    <div class="dsec"><h3>1 引言</h3><p class="small muted">论点与证据</p><div class="lks">${lk('find:F-01',1)}${lk('claim:C-02',1)}</div></div>
    <div class="dsec"><h3>3 方法</h3>${asset('图 2','Pipeline 示意',lk('paper:edge-aware'),true)}<div class="lks" style="margin-top:6px"><span class="small muted">实现</span>${lk('file:models/gnn.py',1)}${lk('var:edge-pool/v2',1)}</div></div>
    <div class="dsec"><h3>4 实验</h3>
      ${asset('表 1','主结果（快照 T-1 · 12/17 14:02）',lk('base:B-01')+lk('base:B-02'),S.t1Fresh,t1+`<table class="ptab dtab"><thead><tr><th scope="col">方法</th><th scope="col" class="r">mR@50</th><th scope="col" class="r">尾部</th></tr></thead><tbody>
        <tr><th scope="row">OCRL (reported)</th><td class="r num" title="来源 B-01">24.60</td><td class="r num" title="来源 B-01">10.20</td></tr>
        <tr><th scope="row">OCRL (reproduced)</th><td class="r num" title="来源 B-02 · r-0449">23.99</td><td class="r num" title="来源 B-02">9.71</td></tr>
        <tr><th scope="row">Ours†</th><td class="r num${S.t1Fresh?'':' stalec'}" title="来源 r-0451 第 ${S.t1Fresh?40:34} 轮">${S.t1Fresh?'26.81':'26.47'}</td><td class="r num${S.t1Fresh?'':' stalec'}" title="来源 r-0451">${S.t1Fresh?'14.52':'14.14'}</td></tr></tbody></table>
        <p class="small muted" style="margin:4px 0 0">悬停数字可看来源运行和轮次；导出的 LaTeX 里每个数字带 <code>% r-0451@40</code> 注释。</p>`)}
      ${asset('表 2','消融（快照 T-2）',lk('var:edge-pool/v1')+lk('var:edge-pool/v1-scalar')+lk('var:edge-pool/v2'),true)}
      ${asset('图 3','验证集 mR@50 曲线（快照 G-1）',lk('board'),true)}
      <div class="dsec2"><b>4.3 现象分析</b><div class="lks">${lk('find:F-01',1)}${lk('find:F-03',1)}</div><p class="dwarn">引用了未解决的问题 F-03，投稿前需要结论或删掉。</p></div></div></div>`};
/* Bot 管理：权限 / 审计 / 知识 */
S.botTab='perm';
const ACTS=[['追加或修改发现、档案','record.write'],['提交实验到队列','job.launch'],['调整队列顺序','job.move'],['停止运行','job.move'],['登记或修改基线','record.write'],['在测试集上评测','job.launch','lock'],['修改领域文档、实验手册','files.write'],['修改止损规则','record.write','lock']];
const BOTS3=[['rp','研究伙伴'],['ex','实验员'],['cd','代码助手']];
S.perm=S.perm||{rp:['auto','deny','deny','deny','ask','deny','ask','deny'],ex:['auto','ask','ask','auto','ask','ask','deny','deny'],cd:['ask','deny','deny','deny','deny','deny','deny','deny']};
S.audit=S.audit||[
 {id:'a1',who:'ex',act:'追加发现',tgt:'find:F-04',at:'12/17 13:42',d:'新建：问题 · 已解决'},
 {id:'a2',who:'ex',act:'按 M-04 停止运行',tgt:'var:edge-pool/v1',at:'12/07 15:22',d:'r-0417 → 已停止'},
 {id:'a3',who:'rp',act:'修改领域文档',tgt:'doc:D-03',at:'12/16 22:05',d:'表格新增 1 行「长尾处理」'},
 {id:'a4',who:'ex',act:'调整队列顺序（经你批准）',tgt:'q:edge-pool/v3',at:'12/16 18:30',d:'edge-pool/v3 2 → 1'},
 {id:'a5',who:'cd',act:'写入代码引用',tgt:'var:edge-pool/v3',at:'12/16 17:02',d:'configs/edge_pool_v3.yaml@e7c1209'}];
const KNOW={rp:[['D-01','r3','r3'],['D-02','r2','r2'],['D-03','r4','r3'],['D-04','r1','r1'],['M-03','r1','r1']],ex:[['D-04','r1','r1'],['M-01','r2','r2'],['M-04','r1','r1'],['M-05','r1','r1']],cd:[['D-04','r1','r1'],['M-02','r1','r1']]};
PANEL_EXTRA.bots=()=>{const t=S.botTab;let body='';
  if(t==='perm')body=`<p class="small muted" style="margin:0">每个 bot 对研究档案能做什么。改成更宽松需要二次确认；带锁的项最多只能设为「需批准」。</p>
    <div class="tbl"><table class="ptab ptab2"><thead><tr><th scope="col">动作</th><th scope="col">类别</th>${BOTS3.map(([id,n])=>`<th scope="col">${av(id,1)} ${n}</th>`).join('')}</tr></thead><tbody>
    ${ACTS.map(([a,c,lock],i)=>`<tr><th scope="row">${a}${lock?` <span title="至少需批准">${ic('shield',12)}</span>`:''}</th><td><code>${c}</code></td>${BOTS3.map(([id])=>`<td><select class="permsel p-${S.perm[id][i]}" data-act="perm" data-b="${id}" data-i="${i}" aria-label="${a}">${[['auto','自动'],['ask','需批准'],['deny','禁止']].filter(([v])=>!(lock&&v==='auto')).map(([v,l])=>`<option value="${v}" ${S.perm[id][i]===v?'selected':''}>${l}</option>`).join('')}</select></td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
  if(t==='audit')body=`<p class="small muted" style="margin:0">bot 对档案的每次改动都记在这里，可以撤销。撤销本身也会记录。</p>${S.audit.map(a=>`<div class="aud${a.undone?' undone':''}">${av(a.who,1)}<div class="audm"><div><b>${BOT[a.who].n}</b> ${a.act} ${lk(a.tgt)}</div><div class="small muted">${a.at} · ${esc(a.d)}</div></div>${a.undone?'<span class="small muted">已撤销</span>':`<button class="btn sm2" data-act="undoAud" data-id="${a.id}">撤销</button>`}</div>`).join('')}`;
  if(t==='know')body=`<p class="small muted" style="margin:0">bot 开始工作前会读这些文档。文档更新后，旧版本读过的 bot 标为「需要重读」。</p>${BOTS3.map(([id,n])=>{const ks=KNOW[id];const stale=ks.filter(k=>k[1]!==k[2]).length;
    return `<div class="kcard2"><div class="kch">${av(id,1)}<b>${n}</b><span class="small muted">上下文预算 ${id==='rp'?'3.1k':'1.4k'} / 4k token</span>${stale?`<button class="btn sm2" style="margin-left:auto" data-act="reread" data-b="${id}">重读 ${stale} 份更新</button>`:'<span class="rst ok" style="margin-left:auto">都是最新</span>'}</div>
      <div class="lks">${ks.map(([d,cur,read])=>`${lk((d[0]==='M'?'man:':'doc:')+d)}<span class="small ${cur===read?'muted':'kstale'}">${cur===read?'已读 '+read:'读过 '+read+' · 现为 '+cur}</span>`).join('')}</div></div>`}).join('')}`;
  return `<div class="bwrap"><div class="qhead" style="padding:0"><b>Bot 管理</b><div class="seg2">${[['perm','权限'],['audit','审计'],['know','知识']].map(([k,l])=>`<button aria-pressed="${t===k}" data-act="botTab" data-t="${k}">${l}</button>`).join('')}</div></div>${body}</div>`};
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;
  switch(b.dataset.act){
    case 'testReq':S.tests[b.dataset.v]=null;renderMain();toast('已申请测试集评测，等你在审批里确认');break;
    case 'claimSt':{const c=CLAIMS.find(x=>x.id===b.dataset.id);c.st=b.dataset.s;renderMain();break}
    case 'repCopy':{const t=document.getElementById('repOut').textContent;try{navigator.clipboard.writeText(t).then(()=>toast('已复制周报 Markdown'),()=>toast('复制失败'))}catch(_){toast('复制失败')}break}
    case 't1Upd':S.t1Fresh=true;renderMain();toast('表 1 已按最新运行更新，旧快照保留为 T-1 v1');break;
    case 'botTab':S.botTab=b.dataset.t;renderMain();break;
    case 'undoAud':{const a=S.audit.find(x=>x.id===b.dataset.id);a.undone=1;S.audit.unshift({id:uid(),who:a.who,act:'撤销：'+a.act+'（由你）',tgt:a.tgt,at:'刚刚',d:'已恢复到改动前',undone:1});renderMain();toast('已撤销');break}
    case 'reread':{KNOW[b.dataset.b].forEach(k=>k[2]=k[1]);renderMain();toast('已让 '+BOT[b.dataset.b].n+' 重读更新的文档');break}
  }});
document.addEventListener('change',e=>{const t=e.target;if(t.dataset&&t.dataset.act==='perm'){const {b,i}=t.dataset;const old=S.perm[b][i],nv=t.value,rank={deny:0,ask:1,auto:2};
  if(rank[nv]>rank[old]&&!confirmLoosen){t.value=old;pendingLoosen={b,i:+i,nv};openLoosen(t);return}S.perm[b][i]=nv;renderMain()}});
let confirmLoosen=false,pendingLoosen=null;
function openLoosen(el){document.getElementById('loosen')?.remove();const r=el.getBoundingClientRect();const d=document.createElement('div');d.id='loosen';d.className='ctxmenu';d.style.cssText=`left:${Math.min(innerWidth-260,r.left)}px;top:${r.bottom+6}px;padding:12px;gap:8px`;
  d.innerHTML=`<b>放宽权限需要二次确认</b><span class="small muted">${BOT[pendingLoosen.b].n}：${ACTS[pendingLoosen.i][0]} → ${pendingLoosen.nv==='auto'?'自动':'需批准'}</span><div style="display:flex;gap:6px"><button class="btn sm2" data-act="loosenNo">取消</button><button class="btn primary sm2" data-act="loosenYes">确认放宽</button></div>`;document.body.appendChild(d)}
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;
  if(b.dataset.act==='loosenYes'&&pendingLoosen){S.perm[pendingLoosen.b][pendingLoosen.i]=pendingLoosen.nv;pendingLoosen=null;document.getElementById('loosen')?.remove();renderMain();toast('已放宽，记入审计')}
  if(b.dataset.act==='loosenNo'){pendingLoosen=null;document.getElementById('loosen')?.remove()}});
