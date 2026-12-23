/* ---------- 基线登记 / 对比表导出 / 队列拖拽排序 ---------- */
P.flag='<path d="M4 22V4M4 4h13l-2 4 2 4H4"/>';
P.copy='<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/>';
P.grip='<circle cx="9" cy="6" r="1"/><circle cx="15" cy="6" r="1"/><circle cx="9" cy="12" r="1"/><circle cx="15" cy="12" r="1"/><circle cx="9" cy="18" r="1"/><circle cx="15" cy="18" r="1"/>';
const MET=[['mR50','mR@50','mR@50'],['tail','尾部 mR@50','tail mR@50'],['mR20','mR@20','mR@20'],['R50','常见 R@50','R@50 (frequent)']];
S.bases=[
 {id:'B-01',name:'OCRL',kind:'论文报告',split:'官方划分',ep:'最终',m:{mR50:24.60,tail:10.20,mR20:19.10,R50:62.0},src:'OCRL 原文表 2（示例数值）',refs:[]},
 {id:'B-02',name:'OCRL',kind:'我们复现',split:'官方划分 · seed 2020',ep:'第 34 轮',m:{mR50:23.99,tail:9.71,mR20:18.67,R50:61.5},src:'',refs:['var:ocrl-repro/base']},
 {id:'B-03',name:'SGFN',kind:'论文报告',split:'官方划分',ep:'最终',m:{},src:'待从原文表格登记',refs:[]},
 {id:'B-04',name:'VL-SAT',kind:'论文报告',split:'官方划分',ep:'最终',m:{},src:'待从原文表格登记',refs:[]}
];
const OURS=[
 {id:'edge-pool/v1',name:'Ours（无残差）',ep:'第 34 轮',m:{mR50:25.05,tail:12.80,mR20:19.70,R50:60.6}},
 {id:'edge-pool/v2',name:'Ours',ep:'第 34 轮',m:{mR50:26.47,tail:14.14,mR20:20.44,R50:61.2},partial:true}
];
S.boardBase='B-02'; S.baseSel=null;
S.ex={rows:['B-01','B-02','edge-pool/v1','edge-pool/v2'],met:['mR50','tail','mR20','R50'],fmt:'latex',bold:true,ul:true,dec:2};
S.qCommitted=['edge-pool/v3','edge-pool/v2-seed2','rel-prior/count']; S.qDraft=[...S.qCommitted];
const B=id=>S.bases.find(b=>b.id===id);
const _ent=ent; ent=function(k){if(k.startsWith('base:')){const b=B(k.slice(5));return {l:b.id,sub:b.name+' · '+b.kind,ic:'flag',c:'base'}}return _ent(k)};
const _all=allEntities; allEntities=function(){return _all().concat(S.bases.map(b=>({k:'base:'+b.id,refs:b.refs})),[{k:'board',refs:['base:'+S.boardBase]}])};
const _go=goKey; goKey=function(k){if(k.startsWith('base:')){S.baseSel=k.slice(5);if(S.ws!=='research')S.ws='research';openPanel('base');render();setTimeout(()=>rdJump('row-'+S.baseSel),20);return}_go(k)};
const fmtN=(v,d)=>v==null?'—':Number(v).toFixed(d);

/* 实验队列：拖动调整优先级，提交后生效 */
PANEL_EXTRA.queue=()=>{const run=QUEUE.filter(q=>q.st==='run');const etas=['预计 18:40 开始','预计今晚开始','预计明早开始','预计明天下午'];
  const changed=S.qDraft.some((v,i)=>v!==S.qCommitted[i]);
  const runRow=q=>{const v=V(q.v);return `<div class="qrow"><button class="qmain" data-act="go" data-k="var:${q.v}"><span class="qring" style="--p:${q.prog}" aria-hidden="true"></span>
      <span class="qt"><b>${v.idea} / ${v.n}</b><span class="small muted">${esc(v.t)}</span></span><span class="qw"><span>${q.where} · ${q.txt}</span><span class="small muted">${q.eta}</span></span></button>
      <span class="qact"><button class="iconbtn sm" data-act="toast" data-msg="原型：暂停 ${q.v}" aria-label="暂停">${ic('pause',14)}</button></span></div>`};
  const qRow=(id,i)=>{const v=V(id),q=QUEUE.find(x=>x.v===id),was=S.qCommitted.indexOf(id),mv=was-i;
    return `<div class="qrow qdrag${mv?' moved':''}" draggable="true" data-qv="${id}" role="listitem">
      <span class="qgrip" aria-hidden="true">${ic('grip',14)}</span>
      <button class="qmain" data-act="go" data-k="var:${id}"><span class="qpos num">${i+1}</span>
        <span class="qt"><b>${v.idea} / ${v.n}</b><span class="small muted">${esc(v.t)}</span></span>
        <span class="qw"><span>${q.where}</span><span class="small muted">${mv?`<b class="qmv">${mv>0?'↑':'↓'}${Math.abs(mv)}</b> `:''}${etas[i]||''}</span></span></button>
      <span class="qact qkeep"><button class="iconbtn sm" data-act="qMove" data-v="${id}" data-d="-1" aria-label="上移 ${id}" ${i===0?'disabled':''}>${ic('up2',14)}</button><button class="iconbtn sm" data-act="qMove" data-v="${id}" data-d="1" aria-label="下移 ${id}" ${i===S.qDraft.length-1?'disabled':''}>${ic('chevD',14)}</button></span></div>`};
  return `<div class="qwrap"><div class="qhead"><b>实验队列</b><span class="small muted">拖动排队项调整优先级，提交后生效；点一行打开变体档案</span></div>
    <div class="qgrp">运行中 <span class="num">${run.length}</span></div><div role="list">${run.map(runRow).join('')}</div>
    <div class="qgrp">排队 <span class="num">${S.qDraft.length}</span>${changed?'<span class="qdirty">未提交</span>':''}</div>
    <div role="list" id="qlist">${S.qDraft.map(qRow).join('')}</div>
    ${changed?`<div class="qbar" role="status"><span>新顺序：${S.qDraft.map((v,i)=>`${i+1}. ${V(v).idea}/${V(v).n}`).join('　')}</span><span class="qbtns"><button class="btn sm2" data-act="qReset">撤销</button><button class="btn primary sm2" data-act="qCommit">提交到队列</button></span></div>`:''}
    <div class="qgrp">最近完成</div><div class="lks" style="padding:0 14px">${DONE.map(k=>lk('var:'+k,1)).join('')}</div>
    <p class="small muted" style="padding:10px 14px 16px;margin:0">怎么提交、怎么命名见 ${lk('man:M-02',1)}</p></div>`};

/* 实验看板：选择或登记基线 */
const _exp=PANEL_EXTRA.exp;
PANEL_EXTRA.exp=()=>{const b=B(S.boardBase),o=OURS[1];
  const d=k=>b.m[k]==null?'<span class="delta" style="color:var(--muted)">无基线值</span>':(()=>{const x=o.m[k]-b.m[k];return `<span class="delta" style="${x<0?'color:var(--warn)':''}">${x>=0?'+':'−'}${Math.abs(x).toFixed(2)}</span>`})();
  let h=_exp();
  const bar=`<div class="bsel"><span class="small muted">${ic('flag',14)} 对比基线</span><select id="boardBase" aria-label="选择对比基线">${S.bases.map(x=>`<option value="${x.id}" ${x.id===S.boardBase?'selected':''}>${x.id} · ${esc(x.name)}（${x.kind} · ${x.ep}）</option>`).join('')}</select>
    ${lk('base:'+b.id)}<button class="btn sm2" data-act="regRun" data-v="edge-pool/v2">${ic('plus',14)}把 edge-pool/v2 第 34 轮登记为基线</button></div>
    ${b.kind==='论文报告'&&b.ep!==o.ep?`<p class="bwarn">注意：基线取「${b.ep}」，edge-pool/v2 是「${o.ep}」，不是同轮对比。</p>`:''}`;
  h=h.replace('<div class="lks" style="margin-bottom:10px">',bar+'<div class="lks" style="margin-bottom:10px">');
  h=h.replace(/<div class="tiles">[\s\S]*?<\/div><\/div>\s*<div class="chart">/,`<div class="tiles">${MET.map(([k,l])=>`<div class="tile"><div class="small muted">${l}</div><span class="v num">${o.m[k]}</span>${d(k)}</div>`).join('')}</div>\n      <div class="chart">`);
  return h};

/* 基线登记与对比表导出 */
function exportText(){const ex=S.ex;const rows=ex.rows.map(id=>{const b=B(id);if(b)return {name:b.name+(b.kind==='论文报告'?' (reported)':' (reproduced)'),m:b.m,ours:0};const o=OURS.find(x=>x.id===id);return {name:o.name,m:o.m,ours:1,partial:o.partial}}).filter(Boolean);
  const best={},second={};ex.met.forEach(k=>{const vals=[...new Set(rows.map(r=>r.m[k]).filter(v=>v!=null))].sort((a,b)=>b-a);best[k]=vals[0];second[k]=vals[1]});
  const cell=(r,k,f)=>{const v=r.m[k];if(v==null)return '—';let s=fmtN(v,ex.dec);if(ex.bold&&v===best[k])s=f==='latex'?`\\textbf{${s}}`:f==='md'?`**${s}**`:s;else if(ex.ul&&v===second[k])s=f==='latex'?`\\underline{${s}}`:f==='md'?`<u>${s}</u>`:s;return s};
  const nm=(r,f)=>r.name.replace('Ours（无残差）','Ours w/o residual')+(r.partial?(f==='latex'?'$^\\dagger$':'†'):'');
  const head=ex.met.map(k=>MET.find(m=>m[0]===k)[2]);
  const anyPartial=rows.some(r=>r.partial);
  if(ex.fmt==='latex'){const base=rows.filter(r=>!r.ours),ours=rows.filter(r=>r.ours);const line=r=>`${nm(r,'latex')} & ${ex.met.map(k=>cell(r,k,'latex')).join(' & ')} \\\\`;
    return `\\begin{table}[t]\n\\centering\n\\caption{Comparison on 3DSSG.}\n\\label{tab:main}\n\\begin{tabular}{l${'c'.repeat(ex.met.length)}}\n\\toprule\nMethod & ${head.join(' & ')} \\\\\n\\midrule\n${base.map(line).join('\n')}${base.length&&ours.length?'\n\\midrule\n':''}${ours.map(line).join('\n')}\n\\bottomrule\n\\end{tabular}${anyPartial?'\n\\\\[2pt]{\\footnotesize $^\\dagger$ Epoch 34 of 50; final numbers pending.}':''}\n\\end{table}`}
  if(ex.fmt==='md')return `| Method | ${head.join(' | ')} |\n|---|${ex.met.map(()=>'---:').join('|')}|\n${rows.map(r=>`| ${nm(r,'md')} | ${ex.met.map(k=>cell(r,k,'md')).join(' | ')} |`).join('\n')}${anyPartial?'\n\n† 第 34/50 轮，最终数值待更新。':''}`;
  return `method,${head.join(',')}\n${rows.map(r=>`"${nm(r,'csv')}",${ex.met.map(k=>r.m[k]==null?'':fmtN(r.m[k],ex.dec)).join(',')}`).join('\n')}`}
PN.base=['基线登记','flag'];
PANEL_EXTRA.base=()=>{const ex=S.ex;
  const row=b=>`<tr id="row-${b.id}" class="${S.baseSel===b.id?'sel':''}"><td><input type="checkbox" data-act="exRow" data-id="${b.id}" ${ex.rows.includes(b.id)?'checked':''} aria-label="导出 ${b.name}"></td>
    <th scope="row"><span class="kbid">${b.id}</span> ${esc(b.name)}</th><td><span class="pill2 ${b.kind==='我们复现'?'run':''}">${b.kind}</span></td><td class="small">${esc(b.split)}</td><td class="small">${esc(b.ep)}</td>
    ${MET.map(([k])=>`<td class="r num">${fmtN(b.m[k],2)}</td>`).join('')}
    <td class="small">${b.refs.length?b.refs.map(r=>lk(r)).join(''):`<span class="muted">${esc(b.src)}</span>`}</td>
    <td class="r">${S.boardBase===b.id?'<span class="pill2 queue">看板基线</span>':`<button class="link" data-act="setBoardBase" data-id="${b.id}">设为看板基线</button>`}</td></tr>`;
  const orow=o=>`<tr><td><input type="checkbox" data-act="exRow" data-id="${o.id}" ${ex.rows.includes(o.id)?'checked':''} aria-label="导出 ${o.name}"></td><th scope="row">${esc(o.name)}${o.partial?' <span class="small muted">未跑完</span>':''}</th><td><span class="pill2 bot">我们的方法</span></td><td class="small">官方划分</td><td class="small">${o.ep}</td>${MET.map(([k])=>`<td class="r num">${fmtN(o.m[k],2)}</td>`).join('')}<td>${lk('var:'+o.id)}</td><td></td></tr>`;
  const txt=exportText();
  return `<div class="bwrap">
    <div class="qhead" style="padding:0"><b>基线登记</b><span class="small muted">全局共享：看板、档案和论文对比表都从这里取基线</span></div>
    <div class="tbl"><table class="ptab btab"><thead><tr><th scope="col" style="width:28px">导出</th><th scope="col">方法</th><th scope="col">来源</th><th scope="col">划分</th><th scope="col">轮次</th>${MET.map(([,l])=>`<th scope="col" class="r">${l}</th>`).join('')}<th scope="col">出处</th><th scope="col"></th></tr></thead>
      <tbody>${S.bases.map(row).join('')}<tr class="sep"><td colspan="${6+MET.length}"></td></tr>${OURS.map(orow).join('')}</tbody></table></div>
    <details class="breg"><summary>${ic('plus',14)} 登记新基线</summary>
      <form id="regForm" class="bform">
        <fieldset><legend class="small muted">来源</legend><label><input type="radio" name="rk" value="run" checked> 从我们的运行登记</label><label><input type="radio" name="rk" value="paper"> 从论文表格登记</label></fieldset>
        <label>方法名<input name="name" class="field" placeholder="例如 SGFN" required></label>
        <label>运行或出处<input name="src" class="field" placeholder="例如 ocrl-repro/base 第 30 轮，或「原文表 3」"></label>
        <div class="bmets">${MET.map(([k,l])=>`<label>${l}<input name="${k}" class="field" inputmode="decimal" placeholder="—"></label>`).join('')}</div>
        <button class="btn primary sm2" type="submit">登记</button></form></details>
    <section class="bexp"><div class="bexph"><b>导出论文对比表</b><span class="small muted">勾选上表的行，选指标和格式</span></div>
      <div class="bopts"><div class="seg2">${[['latex','LaTeX'],['md','Markdown'],['csv','CSV']].map(([k,l])=>`<button aria-pressed="${ex.fmt===k}" data-act="exFmt" data-f="${k}">${l}</button>`).join('')}</div>
        ${MET.map(([k,l])=>`<label class="chk"><input type="checkbox" data-act="exMet" data-k="${k}" ${ex.met.includes(k)?'checked':''}> ${l}</label>`).join('')}
        <label class="chk"><input type="checkbox" data-act="exOpt" data-k="bold" ${ex.bold?'checked':''}> 最优加粗</label><label class="chk"><input type="checkbox" data-act="exOpt" data-k="ul" ${ex.ul?'checked':''}> 次优下划线</label></div>
      ${ex.rows.some(id=>B(id)&&!Object.keys(B(id).m).length)?'<p class="bwarn">有勾选的基线还没登记数值，导出时显示为 —。</p>':''}
      ${ex.rows.some(id=>B(id)&&B(id).kind==='论文报告')&&ex.rows.includes('edge-pool/v2')?'<p class="bwarn">论文报告值是最终结果，edge-pool/v2 还在第 34 轮，导出时自动加 † 脚注。</p>':''}
      <div class="bcode"><button class="btn sm2 bcopy" data-act="exCopy">${ic('copy',14)}复制</button><pre id="exOut">${esc(txt)}</pre></div></section></div>`};
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;
  switch(b.dataset.act){
    case 'qMove':{const i=S.qDraft.indexOf(b.dataset.v),j=i+(+b.dataset.d);if(j<0||j>=S.qDraft.length)return;const a=[...S.qDraft];[a[i],a[j]]=[a[j],a[i]];S.qDraft=a;renderMain();break}
    case 'qReset':S.qDraft=[...S.qCommitted];renderMain();break;
    case 'qCommit':S.qCommitted=[...S.qDraft];renderMain();toast('已提交：队列按新顺序执行');break;
    case 'setBoardBase':S.boardBase=b.dataset.id;renderMain();toast('看板改用 '+b.dataset.id+' 作为基线');break;
    case 'regRun':{const id='B-0'+(S.bases.length+1);S.bases.push({id,name:'edge-pool v2',kind:'我们复现',split:'官方划分',ep:'第 34 轮',m:{...OURS[1].m},src:'',refs:['var:edge-pool/v2']});S.baseSel=id;renderMain();toast('已登记为 '+id+'，可在「基线登记」里查看');break}
    case 'exFmt':S.ex.fmt=b.dataset.f;renderMain();break;
    case 'exCopy':{const t=document.getElementById('exOut').textContent;const sel=()=>{const r=document.createRange();r.selectNodeContents(document.getElementById('exOut'));const s=getSelection();s.removeAllRanges();s.addRange(r);toast('复制不可用，已选中文本，请按 Ctrl/⌘+C')};
      try{navigator.clipboard.writeText(t).then(()=>toast('已复制对比表'),sel)}catch(_){sel()}break}
  }});
document.addEventListener('change',e=>{const t=e.target;
  if(t.id==='boardBase'){S.boardBase=t.value;renderMain();return}
  const a=t.dataset&&t.dataset.act;if(!a)return;
  if(a==='exRow'){const id=t.dataset.id;S.ex.rows=t.checked?[...S.ex.rows,id]:S.ex.rows.filter(x=>x!==id);
    const order=[...S.bases.map(b=>b.id),...OURS.map(o=>o.id)];S.ex.rows.sort((x,y)=>order.indexOf(x)-order.indexOf(y));renderMain()}
  if(a==='exMet'){const k=t.dataset.k;S.ex.met=t.checked?MET.map(m=>m[0]).filter(x=>x===k||S.ex.met.includes(x)):S.ex.met.filter(x=>x!==k);renderMain()}
  if(a==='exOpt'){S.ex[t.dataset.k]=t.checked;renderMain()}});
document.addEventListener('submit',e=>{if(e.target.id!=='regForm')return;e.preventDefault();const f=new FormData(e.target);const id='B-0'+(S.bases.length+1);const m={};
  MET.forEach(([k])=>{const v=parseFloat(f.get(k));if(!isNaN(v))m[k]=v});const run=f.get('rk')==='run';
  S.bases.push({id,name:String(f.get('name')),kind:run?'我们复现':'论文报告',split:'官方划分',ep:run?'见出处':'最终',m,src:String(f.get('src')||''),refs:[]});S.baseSel=id;renderMain();toast('已登记 '+id)});
/* 队列拖拽 */
let qdrag=null;
document.addEventListener('dragstart',e=>{const r=e.target.closest&&e.target.closest('.qdrag');if(!r)return;qdrag=r.dataset.qv;e.dataTransfer.effectAllowed='move';try{e.dataTransfer.setData('text/plain',qdrag)}catch(_){}r.classList.add('dragging')});
document.addEventListener('dragover',e=>{if(!qdrag)return;const r=e.target.closest&&e.target.closest('.qdrag');document.querySelectorAll('.qdrag.before,.qdrag.after').forEach(x=>x.classList.remove('before','after'));
  if(!r||r.dataset.qv===qdrag)return;e.preventDefault();const rc=r.getBoundingClientRect();r.classList.add(e.clientY<rc.top+rc.height/2?'before':'after')});
document.addEventListener('drop',e=>{if(!qdrag)return;const r=e.target.closest&&e.target.closest('.qdrag');e.preventDefault();
  if(r&&r.dataset.qv!==qdrag){const after=r.classList.contains('after');const a=S.qDraft.filter(x=>x!==qdrag);let i=a.indexOf(r.dataset.qv);if(after)i++;a.splice(i,0,qdrag);S.qDraft=a}
  qdrag=null;renderMain()});
document.addEventListener('dragend',()=>{if(!qdrag)return;qdrag=null;document.querySelectorAll('.qdrag').forEach(x=>x.classList.remove('dragging','before','after'))});
