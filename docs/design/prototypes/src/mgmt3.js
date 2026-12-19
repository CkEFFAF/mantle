/* ---------- 设置布局 v2：顶部切换范围，左侧分组导航，内容居中，设置项按「说明在左、控件在右」排 ---------- */
const WSEC2=[['常规',[['wsov','概览与默认','grid']]],['成员与能力',[['bots','Bot','users'],['connectors','连接器','plug'],['auto','自动化','clock']]],['数据',[['memory','记忆','brain'],['library','资料','cloud']]],['通知与消耗',[['channels','通知去向','send'],['usage','用量','chart']]]];
const GSEC2=[['账号',[['account','账号与安全','key']]],['连接',[['channels','通道与凭证','send'],['models','模型供应商','chat'],['connectors','全部连接器','plug']]],['总览',[['bots','全部 Bot','users'],['auto','全部自动化','clock'],['memory','全部记忆','brain'],['library','资料库','cloud'],['usage','用量与上限','chart']]],['实例（管理员）',[['admin','用户与邀请','users']]]];
const srow=(label,help,ctl)=>`<div class="srow"><div class="sl"><b>${label}</b>${help?`<small class="muted">${help}</small>`:''}</div><div class="sc">${ctl}</div></div>`;
const sgroup=(title,rows,extra='')=>`<section class="sgroup">${title?`<h3>${title}</h3>`:''}<div class="sgbox">${rows}</div>${extra}</section>`;
const sel=(opts,w)=>`<select class="field" style="width:${w||'auto'}">${opts.map(o=>`<option>${o}</option>`).join('')}</select>`;
const tog=on=>`<label class="switch"><input type="checkbox" ${on?'checked':''}><span></span></label>`;
mgShell=function(body){const s=S.mg.s,w=S.mg.ws;const groups=w==='all'?GSEC2:WSEC2;const all=groups.flatMap(g=>g[1]);const cur=all.find(x=>x[0]===s)||all[0];
  return `<div class="mgbox" role="dialog" aria-label="设置"><div class="mgtop"><b>${ic('gear',16)} 设置</b>
    <div class="scopetabs" role="tablist" aria-label="范围">${[['all','全局','globe']].concat(Object.entries(WS).map(([k,v])=>[k,v.name,v.icon])).map(([k,n,i])=>`<button role="tab" aria-selected="${k===w}" data-act="mWs" data-w="${k}">${ic(i,15)}${n}</button>`).join('')}<button class="addws" data-act="toast" data-msg="原型：新建工作面：名称、图标、从模板（科研 / 学习 / 日常 / 空白）带出默认 Bot 和面板" aria-label="新工作面">${ic('plus',15)}</button></div>
    <label class="ksearch mgsearch">${ic('searchS',13)}<span class="sr-only">搜索设置</span><input placeholder="搜索设置"></label><button class="iconbtn" data-act="mClose" aria-label="关闭">${ic('x',18)}</button></div>
   <div class="mgb"><nav class="mgnav" aria-label="${wsName(w)}的设置"><div class="mgscope">${w==='all'?ic('globe',14)+' 全局':ic(WS[w].icon,14)+' '+WS[w].name}<small class="muted">${w==='all'?'对所有工作面生效':'没设的项沿用全局'}</small></div>
    ${groups.map(([g,items])=>`<div class="small muted mgg">${g}</div>${items.map(([k,n,i])=>`<button aria-current="${k===cur[0]}" data-act="mOpen" data-s="${k}">${ic(i,15)}<span>${n}</span>${k==='memory'?'<em>3</em>':k==='channels'&&w==='all'?'<em class="bad">1</em>':''}</button>`).join('')}`).join('')}</nav>
    <main class="mgmain"><div class="mgin">${body}</div></main></div></div>`};
/* 范围切换时保留当前项（如果新范围也有） */
const mgSecKeys=g=>g.flatMap(x=>x[1]).map(x=>x[0]);
document.addEventListener('click',e=>{const b=e.target.closest('[data-act="mWs"]');if(!b)return;e.stopImmediatePropagation();const M=S.mg;M.ws=b.dataset.w;const ks=mgSecKeys(M.ws==='all'?GSEC2:WSEC2);if(!ks.includes(M.s))M.s=ks[0];M.bot=null;renderMgmt()},true);
/* 概览与默认：设置行 */
SEC.wsov=()=>{const w=S.mg.ws,v=WS[w];const bots=WSB[w];const presets=Object.keys(PRESETS[w]||{});
  return mgH(v.name,'这个工作面自己的设置；没设的项沿用全局。')+
  sgroup('基本',srow('名称','',`<input class="field" value="${esc(v.name)}" style="width:260px">`)+srow('说明','显示在左栏工作面列表里',`<input class="field" value="${esc(v.sub)}" style="width:260px">`)+srow('图标','',`<span class="icopick">${['book','cap','cal','flask','briefcase','heart'].map(i=>`<button class="iconbtn" aria-pressed="${i===v.icon}">${ic(i,16)}</button>`).join('')}</span>`)+srow('默认布局','打开这个工作面时用的面板排列',sel(presets)))+
  sgroup('模型与记忆',srow('默认模型','这个工作面里 Bot 聊天和生成用的模型',sel(['沿用全局（deepseek-v3）','qwen2.5-14b（本地，省钱）','deepseek-r1（质量优先）']))+srow('记忆范围','这里产生的记忆别的工作面能不能看到',sel(['本工作面私有，个人偏好共享','完全共享','完全隔离']))+srow('从聊天自动记录','Bot 识别到的东西先进收件箱',tog(true)))+
  sgroup('通知与消耗',srow('通知时段','',sel(['沿用全局免打扰','工作日 9–18 点才通知','不通知，只进收件箱']))+srow('月度上限','到 80% 提醒，到 100% 暂停后台任务',`<input class="field" value="${{research:'¥80',learning:'¥40',daily:'¥30'}[w]}" style="width:120px">`))+
  sgroup('成员',`<div class="srow"><div class="sl"><b>Bot</b><small class="muted">头像旁的小标记是定时 / 提醒 / 事件唤醒的数量</small></div><div class="sc wrap">${bots.map(b=>`<button class="bchip" data-act="botSel2" data-b="${b}">${av(b,1)}${BOT[b].n}${autoBadge(b)}</button>`).join('')}<button class="btn sm2" data-act="toast" data-msg="原型：把已有 Bot 加进来，或新建">${ic('plus',12)} 加 Bot</button></div></div>`+srow('面板','「+ 面板」菜单里优先显示',`<span class="wrap">${(PGROUP.find(g=>g[0]===({research:'科研',learning:'学习',daily:'日常'})[w])||['',[]])[1].map(p=>`<span class="pill2">${PN[p][0]}</span>`).join('')}</span>`))+
  sgroup('',srow('归档这个工作面','数据保留，可以随时恢复',`<button class="btn sm2" data-act="toast" data-msg="原型：归档需要再确认一次">归档</button>`),'')};
SEC.account=()=>mgH('账号与安全','登录、设备和你的数据。')+
  sgroup('登录',srow('密码','上次修改 11/02',`<button class="btn sm2" data-act="toast" data-msg="原型：修改密码">修改</button>`)+srow('通行密钥','笔记本、手机',`<button class="btn sm2" data-act="toast" data-msg="原型：管理通行密钥">管理</button>`)+srow('已登录的会话','浏览器 3 · 手机 1',`<button class="btn sm2" data-act="toast" data-msg="原型：查看并退出其他会话">查看</button>`))+
  sgroup('设备',srow('已配对设备','实验室工作站、我的笔记本',`<button class="btn sm2" data-act="toast" data-msg="原型：设备管理">管理</button>`))+
  sgroup('数据',srow('导出全部数据','打包下载对话、记忆、资料库、集合',`<button class="btn sm2" data-act="toast" data-msg="原型：开始导出">导出</button>`)+srow('删除账号','需要再次验证身份，删除后不可恢复',`<button class="btn sm2 danger" data-act="toast" data-msg="原型：删除账号">删除</button>`));
