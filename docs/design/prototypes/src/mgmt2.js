/* ---------- 管理中心按工作面划分：先选「全局 / 某个工作面」，再选设置项 ---------- */
const WSB={research:['rp','ex','cd'],learning:['co','rp'],daily:['sc','lf','wk','nw','pf']};
const ALLB=['rp','ex','cd','co','sc','lf','wk','nw','pf'];
S.mg.ws=S.mg.ws||'all';
const WSEC=[['wsov','概览与默认','grid'],['bots','Bot','users'],['memory','记忆','brain'],['connectors','连接器','plug'],['auto','自动化','clock'],['channels','通知去向','send'],['library','资料','cloud'],['usage','用量','chart']];
const GSEC=[['channels','通道与凭证','send'],['models','模型供应商','chat'],['memory','全部记忆','brain'],['bots','全部 Bot','users'],['auto','全部自动化','clock'],['connectors','全部连接器','plug'],['library','资料库','cloud'],['usage','用量与上限','chart'],['account','账号与安全','key'],['admin','用户与邀请（管理员）','key']];
const inWs=b=>S.mg.ws==='all'||(WSB[S.mg.ws]||[]).includes(b);
/* 临时过滤共享数组，渲染完恢复 */
function withScope(fn){if(S.mg.ws==='all')return fn();const bak=[[AUTO,AUTO.slice()],[MCP,MCP.slice()],[SUBS,SUBS.slice()],[MEMT,MEMT.slice()]];
  AUTO.splice(0,AUTO.length,...bak[0][1].filter(a=>inWs(a.bot)));MCP.splice(0,MCP.length,...bak[1][1].filter(m=>m.bots.some(inWs)));SUBS.splice(0,SUBS.length,...bak[2][1].filter(s=>s[1]==='—'||inWs(s[1])));
  const mb={rp:'m2',sc:'m4'};MEMT.splice(0,MEMT.length,...bak[3][1].filter(m=>S.mg.ws==='research'?/3DSSG|研究/.test(m.sc+m.bots):S.mg.ws==='learning'?/学习/.test(m.sc+m.bots):/个人|日程|生活|档案|办事/.test(m.sc+m.bots)));
  try{return fn()}finally{bak.forEach(([a,c])=>a.splice(0,a.length,...c))}}
const wsName=w=>w==='all'?'全局':WS[w].name;
mgShell=function(body){const s=S.mg.s,w=S.mg.ws;const secs=w==='all'?GSEC:WSEC;
  return `<div class="mgbox" role="dialog" aria-label="设置"><div class="mgtop"><b>${ic('gear',16)} 设置</b><span class="small muted">${wsName(w)} › ${(secs.find(x=>x[0]===s)||['',''])[1]}</span><label class="ksearch" style="margin-left:16px">${ic('searchS',13)}<span class="sr-only">搜索设置</span><input placeholder="搜索设置、Bot、文件"></label><button class="iconbtn" data-act="mClose" aria-label="关闭" style="margin-left:auto">${ic('x',18)}</button></div>
  <div class="mgb"><nav class="mgnav"><div class="small muted mgg">范围</div><div class="wsscope">${[['all','全局','globe','账号、模型、通道凭证、实例']].concat(Object.entries(WS).map(([k,v])=>[k,v.name,v.icon,v.sub])).map(([k,n,i,sub])=>`<button aria-current="${k===w}" data-act="mWs" data-w="${k}">${ic(i,16)}<span><b>${n}</b><small class="muted">${sub}</small></span></button>`).join('')}<button data-act="toast" data-msg="原型：新建工作面：名称、图标、从模板（科研 / 学习 / 日常 / 空白）带出默认 Bot 和面板">${ic('plus',16)}<span><b>新工作面</b></span></button></div>
   <div class="small muted mgg">${wsName(w)}的设置</div>${secs.map(([k,n,i])=>`<button aria-current="${k===s}" data-act="mOpen" data-s="${k}">${ic(i,16)}<span>${n}</span>${k==='memory'&&w!=='research'?'<em>3</em>':k==='channels'&&w==='all'?'<em class="bad">1</em>':''}</button>`).join('')}</nav><main class="mgmain">${body}</main></div></div>`};
/* 工作面概览与默认 */
SEC.wsov=()=>{const w=S.mg.ws,v=WS[w];const bots=WSB[w];const presets=Object.keys(PRESETS[w]||{});
  return mgH(v.name+' · 概览与默认','这个工作面自己的设置。这里没设的项沿用「全局」。',`<button class="btn sm2" data-act="toast" data-msg="原型：归档工作面（数据保留，可恢复）">归档</button>`)+
  `<div class="bform">${[['名称',v.name],['说明',v.sub]].map(([k,x])=>`<label class="exf"><span style="width:110px">${k}</span><input class="field" value="${esc(x)}"></label>`).join('')}
   <label class="exf"><span style="width:110px">图标</span><span style="display:flex;gap:6px">${['book','cap','cal','flask','briefcase','heart'].map(i=>`<button class="iconbtn" aria-pressed="${i===v.icon}">${ic(i,16)}</button>`).join('')}</span></label>
   <label class="exf"><span style="width:110px">默认布局</span><select class="field" style="width:auto">${presets.map(p=>`<option>${p}</option>`).join('')}</select></label>
   <label class="exf"><span style="width:110px">默认模型</span><select class="field" style="width:auto"><option>沿用全局（deepseek-v3）</option><option>qwen2.5-14b（本地，省钱）</option><option>deepseek-r1（质量优先）</option></select></label>
   <label class="exf"><span style="width:110px">记忆范围</span><select class="field" style="width:auto"><option>本工作面私有，个人偏好共享</option><option>完全共享</option><option>完全隔离</option></select></label>
   <label class="exf"><span style="width:110px">通知</span><select class="field" style="width:auto"><option>沿用全局免打扰</option><option>工作日 9–18 点才通知</option></select></label>
   <label class="exf"><span style="width:110px">月度上限</span><input class="field" value="${{research:'¥80',learning:'¥40',daily:'¥30'}[w]}" style="width:120px"></label></div>
  <h3 class="mg3">这个工作面里的 Bot</h3><div class="botchips">${bots.map(b=>`<button data-act="botSel2" data-b="${b}">${av(b,1)}${BOT[b].n}${autoBadge(b)}</button>`).join('')}<button data-act="toast" data-msg="原型：把已有 Bot 加进这个工作面，或新建">${ic('plus',12)} 加 Bot</button></div>
  <h3 class="mg3">面板</h3><div class="tchips">${(PGROUP.find(g=>g[0]===({research:'科研',learning:'学习',daily:'日常'})[w])||['',[]])[1].map(p=>`<span class="tchip nob" aria-pressed="true">${ic(PN[p][1],12)} ${PN[p][0]}</span>`).join('')}</div>`};
SEC.account=()=>mgH('账号与安全','登录方式、通行密钥、已登录的设备与会话、数据导出。')+`<div class="chg">${[['密码','上次修改 11/02','修改'],['通行密钥','2 个：笔记本、手机','管理'],['已登录','浏览器 3 · 手机 1','查看与退出'],['设备','实验室工作站、我的笔记本','设备管理'],['数据导出','全部数据打包下载','导出'],['删除账号','需要再次验证身份','删除']].map(([n,d,a])=>`<div class="chc"><b>${n}</b><span class="small muted">${d}</span><span class="fgact"><button class="btn sm2" data-act="toast" data-msg="原型：${a}">${a}</button></span></div>`).join('')}</div>`;
/* 其余设置项按范围过滤 */
['bots','memory','connectors','auto','channels','library','usage'].forEach(k=>{const f=SEC[k];SEC[k]=()=>{let h=withScope(f);if(S.mg.ws!=='all'){h=h.replace(/<p class="small muted">/,`<p class="small muted"><span class="pill2 queue">${wsName(S.mg.ws)}</span> `)}return h}});
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const M=S.mg;
  if(b.dataset.act==='mWs'){M.ws=b.dataset.w;const secs=M.ws==='all'?GSEC:WSEC;if(!secs.some(x=>x[0]===M.s))M.s=secs[0][0];M.bot=null;renderMgmt()}
  if(b.dataset.act==='botSel2'){M.s='bots';M.bot=b.dataset.b;M.botTab='basic';renderMgmt()}
},true);
