/* ---------- 个人日常 v2：通用的 收件箱 / 集合 / 例程 ---------- */
P.layers2='<path d="m12 3 9 5-9 5-9-5z"/><path d="m3 13 9 5 9-5"/>';
P.repeat2='<path d="M17 2l4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14M7 22l-4-4 4-4"/><path d="M21 13v1a4 4 0 0 1-4 4H3"/>';
P.filter='<path d="M3 4h18l-7 9v6l-4 2v-8z"/>';
P.download='<path d="M12 3v12M7 10l5 5 5-5M5 21h14"/>';
P.table='<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M9 4v16"/>';
/* 集合：用户自定义的数据表。个人档案只是其中之一 */
const COLLS=[
 {id:'profile',n:'个人档案',ic:'user',desc:'经历、获奖、项目、技能，写简历和申请材料用',read:'所有接入的 Bot',fields:['时间','名称','类别','证明'],
  rows:[['2026.11','校级一等奖学金','获奖','',0,'和研究伙伴的对话 · 12/17，已确认'],['2026.07–09','某实验室 研究实习生','经历','',0,'和日程助手的对话 · 12/10，已确认'],['2026.05','全国大学生数学建模竞赛 省一等奖','获奖','证书.pdf'],['2026 –','Edge-Aware 长尾场景图预测（一作，在投）','项目','研究 · 3DSSG'],['2025.09 –','某大学 硕士 · 计算机 · GPA 3.8','教育','成绩单.pdf'],['—','英语 CET-6 586','技能','证书.pdf']],tpl:['简历','奖学金申请 · 个人事迹','个人陈述','获奖清单']},
 {id:'contacts',n:'联系人',ic:'users',desc:'人和关系、生日、上次联系',read:'日程助手、生活助理',fields:['姓名','关系','生日','上次联系'],rows:[['王老师','导师','—','12/15 组会'],['师兄 L','同组','03-12','12/17 邮件'],['妈妈','家人','08-21','12/16 电话',0,'和生活助理的对话 · 12/16，已确认']],tpl:['节日问候清单']},
 {id:'accounts',n:'账号与会员',ic:'key',desc:'服务、到期、续费方式（不存密码）',read:'生活助理',fields:['服务','到期','费用','续费'],rows:[['云服务器','2027-01-05','¥99 / 月','自动续费'],['视频会员','2026-12-28','¥25 / 月','手动'],['域名 effaf.me','2027-06-30','¥70 / 年','手动']],tpl:['本月订阅支出']},
 {id:'ids',n:'证件',ic:'shield',desc:'证件到期；号码为私密字段，不发给模型',read:'只有我',fields:['证件','号码','到期'],rows:[['身份证','私密','2031-04-02'],['护照','私密','2027-02-14'],['学生证','私密','2027-06-30']],tpl:[]},
 {id:'things',n:'物品与保修',ic:'briefcase',desc:'买了什么、保修到哪天、凭证在哪',read:'生活助理',fields:['物品','购买','价格','保修到期'],rows:[['显示器','2026-03-02','¥1,299','2029-03-02'],['机械键盘','2026-11-11','¥459','2027-11-11',0,'邮件 · 订单确认，已确认']],tpl:['保修清单']},
 {id:'reading',n:'读书与观影',ic:'book',desc:'读了什么、想读什么、一句话感受',read:'所有接入的 Bot',fields:['名称','类型','状态','感受'],rows:[['《深度学习》','书','在读','第 9 章卷积写得清楚'],['某纪录片','视频','想看','']],tpl:['年度书单']}];
const CTPL=[['日记 / 情绪','heart'],['健康记录','heart'],['记账','chart'],['投递与面试','briefcase'],['课程与成绩','cap'],['旅行','globe'],['自定义字段','table']];
/* 收件箱：Bot 从聊天、邮件、文件里捕获的所有东西，统一在这里确认并分发 */
const INBOX=[{id:'i1',kind:'coll',to:'profile',text:'获得校级一等奖学金（2026.11）',src:'和研究伙伴的对话 · 12/17 22:14',quote:'对了，我拿到校一等奖学金了',by:'pf'},
 {id:'i2',kind:'todo',to:'todo',text:'回复师兄关于数据集的邮件',due:'明天',src:'邮件 · 12/18 09:20',by:'nw'},
 {id:'i3',kind:'event',to:'cal',text:'12/22 14:00 论文讨论',src:'和研究伙伴的对话 · 12/18',quote:'下周二下午两点再讨论一次',by:'sc'},
 {id:'i4',kind:'coll',to:'things',text:'机械键盘 · ¥459 · 保修到 2027-11-11',src:'邮件 · 订单确认',by:'lf'},
 {id:'i5',kind:'goal',to:'g1',text:'里程碑「八股」进展：MySQL 第 1 章考核 90%',src:'学习 · 考核结果',by:'co'},
 {id:'i6',kind:'coll',to:'contacts',text:'妈妈 · 上次联系 12/16 电话',src:'和生活助理的对话 · 12/16',by:'lf'},
 {id:'i7',kind:'memory',to:'memory',text:'讨厌早上 9 点前开会',src:'和日程助手的对话 · 12/12',by:'sc'}];
const IK={todo:['待办','check2'],event:['日程','cal'],coll:['集合','table'],goal:['目标进展','flagS'],memory:['记忆','brain']};
/* 例程：触发 + 步骤 + 执行者 + 监督 + 输出。AI 热点、台账、日报都是例程 */
const STEPK={collect:['收集','download','--accent'],filter:['筛选','filter','--violet'],device:['设备操作','monitor','--teal'],generate:['生成','wand','--accent'],write:['写入','table','--ok'],confirm:['等你确认','hand','--amber'],send:['发送','send','--rose']};
const RTPL=[['资讯订阅','news','从网页、RSS、arXiv 收集 → 按你的研究和目标筛选 → 生成简报 → 发到通道'],['网页操作','monitor','在你的设备浏览器里填表、上传、提交；敏感操作前停下'],['网页监控','eye','定期打开某个页面，有变化就通知或存档（成绩、公告、价格）'],['汇总报告','send','汇总各工作面的进展 → 日报 / 周报 / 月报 → 给你看后发送'],['到期提醒','bell','集合里的日期字段（证件、会员、保修）到期前提醒'],['从聊天整理','chat','把聊天里出现的某类信息整理进集合'],['空白','plus','自己拼步骤']];
const ROUT=[
 {id:'news',n:'每日 AI 热点',tpl:'资讯订阅',bot:'nw',trig:['time','每天 08:00'],mode:'auto',st:'ok',last:'今天 08:00 · 6 条 · 微信重试中',out:'digest',
  steps:[['collect','arXiv、GitHub、官方博客、6 个 RSS；主题：多模态、3D 视觉、Agent、求职'],['filter','按你的研究、学习、目标给每条打分，取前 6 条，写「和你的关系」'],['generate','模板：资讯简报'],['send','邮箱、飞书、QQ、微信']]},
 {id:'ledger',n:'每周台账',tpl:'网页操作',bot:'wk',trig:['time','每周五 16:30'],mode:'watch',st:'wait',last:'今天 16:30 · 停在提交前',out:'live',
  steps:[['collect','本周日历、实验记录、已完成的待办'],['device','实验室工作站 · Chrome（已登录）：打开在线表格，定位本周，填 4 行'],['confirm','点「提交」前停下等你确认'],['write','截图存资料库，结果写进日报']]},
 {id:'daily',n:'每日汇报',tpl:'汇总报告',bot:'sc',trig:['time','每天 21:00（当天有操作时）'],mode:'confirm',st:'draft',last:'今天 · 草稿待确认',out:'report',
  steps:[['collect','今天各工作面：完成的事、Bot 代办、明天日程、需要你处理的'],['generate','模板：日报（按你改过的写法）'],['confirm','发送前给你看'],['send','邮箱、飞书']]},
 {id:'expire',n:'证件、会员、保修到期提醒',tpl:'到期提醒',bot:'lf',trig:['cond','集合「证件」「账号与会员」「物品与保修」的到期字段：前 30 天、前 7 天'],mode:'auto',st:'ok',last:'12/14 · 视频会员 12/28 到期',out:'none',
  steps:[['collect','读 3 个集合的到期字段'],['filter','只提醒 30 天和 7 天两档'],['send','手机推送、微信']]},
 {id:'grade',n:'成绩出来就存档',tpl:'网页监控',bot:'wk',trig:['cond','教务系统成绩页有变化（1 月 10 日起每天 10:00 检查）'],mode:'auto',st:'idle',last:'未开始',out:'none',
  steps:[['device','我的笔记本 · Chrome：打开成绩页，和上次比较'],['generate','有变化时导出成绩单 PDF'],['write','存资料库；更新集合「个人档案」（GPA）'],['send','手机推送']]},
 {id:'reimb',n:'收到报销邮件就准备报销单',tpl:'网页操作',bot:'wk',trig:['event','邮箱收到含「报销」「发票」的邮件'],mode:'step',st:'off',last:'12/09 你取消了',out:'none',
  steps:[['collect','邮件里的发票附件'],['device','财务系统：新建报销单、上传发票、填事由金额'],['confirm','提交前停下'],['send','提交后通知你']]}];
const TRIGK={time:['定时','clock'],event:['事件','bolt'],cond:['条件','eye'],manual:['手动','hand']};
const STK={ok:['正常','run'],wait:['等你确认','f-open'],draft:['草稿待确认','f-open'],idle:['未开始',''],off:['已关闭','']};
S.life.coll=S.life.coll||'profile';S.life.rt=S.life.rt||'ledger';S.life.rtView='run';
/* 收件箱面板 */
PANEL_EXTRA.inbox=()=>{const by=k=>INBOX.filter(i=>i.kind===k).length;
  return `<div class="pad inbx"><div class="pfh"><div><h2 style="margin:0">收件箱</h2><p class="small muted" style="margin:2px 0 0">Bot 从聊天、邮件、文件、各工作面里捕获的东西都先到这里。你确认放到哪里，Bot 会学你的习惯，以后少问。</p></div><button class="btn sm2" data-act="toast" data-msg="原型：捕获规则：每种东西从哪里来、怎么识别、默认放哪、哪些直接入库不用问">${ic('sliders',14)}捕获规则</button></div>
   <div class="tchips">${Object.entries(IK).map(([k,[n,i]])=>`<span class="tchip nob" aria-pressed="true">${ic(i,12)} ${n} ${by(k)}</span>`).join('')}</div>
   <ul class="inl">${INBOX.map(it=>{const [kn,ki]=IK[it.kind];return `<li><span class="ink">${ic(ki,15)}</span><span class="inm"><b>${esc(it.text)}</b>${it.quote?`<q>${esc(it.quote)}</q>`:''}<small class="muted">${av(it.by,1)} ${BOT[it.by].n} · ${esc(it.src)}</small></span>
     <label class="sr-only" for="to-${it.id}">放到</label><select id="to-${it.id}" class="field inTo">${[['todo','待办'],['cal','日程'],['g1','目标：秋招'],['memory','记忆'],...COLLS.map(c=>[c.id,'集合：'+c.n])].map(([v,n])=>`<option value="${v}" ${v===it.to?'selected':''}>${n}</option>`).join('')}</select>
     <span class="inb"><button class="btn primary sm2" data-act="inOk" data-id="${it.id}">放进去</button><button class="iconbtn sm" data-act="inNo" data-id="${it.id}" aria-label="不要">${ic('x',13)}</button></span></li>`}).join('')||'<li class="muted">都处理完了</li>'}</ul>
   <p class="small muted">直接入库、不用问的：日历邀请、你自己说「记一下」的东西、学习考核结果。其余都先到这里。</p></div>`};
/* 集合面板 */
PANEL_EXTRA.vault=()=>{const c=COLLS.find(x=>x.id===S.life.coll)||COLLS[0];const pend=COLLS.reduce((n,x)=>n+x.rows.filter(r=>r[4]).length,0);
  return `<div class="pad pfl"><div class="pfh"><div><h2 style="margin:0">集合</h2><p class="small muted" style="margin:2px 0 0">你自己的数据表。Bot 从聊天、邮件、文件里往里记（先进收件箱），按权限读取；任何集合都能拿来生成文档、设到期提醒。</p></div><span style="display:flex;gap:6px"><button class="btn sm2" data-act="vNew">${ic('plus',14)}新集合</button><button class="btn primary sm2" data-act="pfGen">${ic('wand',14)}用数据生成文档</button></span></div>
   ${S.life.vNew?`<div class="mgcard"><b>新建集合</b><p class="small muted" style="margin:4px 0 8px">从模板开始，或者说一句：「帮我建一个记录投递进度的表，有公司、岗位、投递日期、状态」</p><div class="tchips">${CTPL.map(([n,i])=>`<button class="tchip nob" data-act="vTpl" data-n="${n}">${ic(i,12)} ${n}</button>`).join('')}</div><div class="qadd" style="margin-top:8px"><input class="field" placeholder="用一句话描述你要记什么"><button class="btn primary sm2" data-act="vTpl" data-n="投递与面试">生成字段</button></div></div>`:''}
   ${INBOX.some(i=>i.kind==='coll')?`<div class="kfollow">${ic('inbox',14)}<span style="flex:1">收件箱里有 ${INBOX.filter(i=>i.kind==='coll').length} 条等着放进集合</span><button class="btn sm2" data-act="dOpen" data-p="inbox">去收件箱</button></div>`:''}
   <div class="pfb"><nav class="pfnav">${COLLS.map(x=>`<button aria-pressed="${x.id===c.id}" data-act="vSel" data-id="${x.id}">${ic(x.ic,15)}<span style="flex:1">${x.n}</span><span class="muted small">${x.rows.length}</span>${x.rows.some(r=>r[4])?'<i class="dotp"></i>':''}</button>`).join('')}</nav>
    <div class="pfc"><div class="row"><b>${c.n}</b><span class="small muted">${c.desc}</span></div>
     <div class="vmeta"><span class="small muted">字段</span>${c.fields.map((f,i)=>`<span class="pill2">${f}${c.id==='ids'&&i===1?' · 私密':''}</span>`).join('')}<button class="link small" data-act="toast" data-msg="原型：增删字段，设类型（文本、日期、金额、文件、私密）">编辑字段</button><span class="small muted" style="margin-left:auto">谁能读：</span><select class="field" style="width:auto;height:28px;font-size:12px" aria-label="谁能读"><option>${c.read}</option><option>所有接入的 Bot</option><option>只有我</option></select></div>
     <div class="tablewrap"><table class="ptab vtab"><thead><tr>${c.fields.map(f=>`<th scope="col">${f}</th>`).join('')}<th scope="col">来源</th></tr></thead><tbody>${c.rows.map((r,i)=>`<tr class="${r[4]?'pend':''}">${c.fields.map((_,j)=>`<td>${r[j]==='私密'?`<span class="muted">${ic('key',11)} 私密</span>`:esc(r[j]||'')}</td>`).join('')}<td class="small muted">${r[4]?`<span class="tpend"><button class="btn sm2" data-act="vOk" data-c="${c.id}" data-i="${i}">确认</button><button class="iconbtn sm" data-act="vNo" data-c="${c.id}" data-i="${i}" aria-label="不要">${ic('x',12)}</button></span>`:esc(r[5]||'手动')}</td></tr>`).join('')}</tbody></table></div>
     <div class="vfoot"><button class="link small" data-act="toast" data-msg="原型：加一行，可附文件">${ic('plus',12)}加一行</button>${c.fields.some(f=>/到期|生日/.test(f))?`<span class="small">${ic('bell',12)} 「${c.fields.find(f=>/到期|生日/.test(f))}」已接入例程 <button class="link small" data-act="rtOpen" data-id="expire">到期提醒</button></span>`:''}${c.tpl.length?`<span class="small muted">可生成：${c.tpl.join('、')}</span>`:''}</div></div></div></div>`};
/* 生成文档：任意集合 + 任意模板 */
pfGenModal=function(){document.getElementById('pfgen')?.remove();const d=document.createElement('div');d.id='pfgen';d.className='lmodal';const t=S.life.pfT||'简历';const picked=S.life.gColls||['profile'];
  const used=COLLS.filter(c=>picked.includes(c.id)).flatMap(c=>c.rows.filter(r=>!r[4]).map(r=>[c,r]));
  d.innerHTML=`<div class="lmbox" style="max-width:900px"><div class="lmh"><h3>用数据生成文档</h3><button class="iconbtn sm" data-act="pfgClose" aria-label="关闭">${ic('x',16)}</button></div>
   <div class="exf"><span style="width:60px">模板</span><div class="tchips">${['简历','奖学金申请 · 个人事迹','个人陈述','获奖清单','本月订阅支出','保修清单'].map(n=>`<button class="tchip nob" aria-pressed="${n===t}" data-act="pfT" data-t="${n}">${n}</button>`).join('')}<button class="tchip nob" data-act="toast" data-msg="原型：上传 Word 模板或学校的申请表，Bot 识别要填的栏位">${ic('upload',12)} 用我的模板</button></div></div>
   <div class="exf"><span style="width:60px">数据</span><div class="tchips">${COLLS.map(c=>`<button class="tchip nob" aria-pressed="${picked.includes(c.id)}" data-act="gColl" data-id="${c.id}">${ic(c.ic,12)} ${c.n}</button>`).join('')}</div></div>
   <div class="pfgen"><div><b class="small">用到的条目 ${used.length}（取消勾选就不用）</b><ul class="pfuse">${used.map(([c,r])=>`<li><label class="chk"><input type="checkbox" checked> ${esc(r[1]||r[0])}</label><small class="muted">${c.n}</small></li>`).join('')}</ul><p class="small muted">待确认的条目、私密字段不会发给模型；私密字段只在你本机导出时填入。</p></div>
    <div class="pfprev"><b>${t}</b><p>${used.slice(0,4).map((u,i)=>`${esc(u[1][1]||u[1][0])}<sup class="cite">${i+1}</sup>`).join('；')}……</p><p class="small muted">每句的上标对应一条数据；没有依据的内容不会写进去。生成后在协同文档里打开，可以继续改或让 AI 改。</p></div></div>
   <div class="impbtns"><button class="btn sm2" data-act="toast" data-msg="原型：导出 Word / PDF">导出</button><button class="btn primary sm2" data-act="pfgSave">存到资料库并打开</button></div></div>`;document.body.appendChild(d)};
/* 例程面板 */
function rtOut(r){if(r.out==='digest')return PANEL_EXTRA.digest().replace('<div class="pad digest">','<div class="digest">');if(r.out==='report')return PANEL_EXTRA.dreport().replace('<div class="pad rep">','<div class="rep">');
  if(r.out==='live'){S.life.op='ledger';const h=PANEL_EXTRA.ops();const i=h.indexOf('<div class="opgrid">');const j=h.lastIndexOf('</div></div></div></div></div>');return i>0?h.slice(i,j+12):''}
  return `<p class="small muted">这个例程没有可预览的输出；运行记录见下方。</p>`}
PANEL_EXTRA.routines=()=>{const L=S.life;const r=ROUT.find(x=>x.id===L.rt);const v=L.rtView;
  const list=`<div class="rtl"><div class="qadd"><label class="sr-only" for="rtNl">用一句话创建例程</label><input id="rtNl" class="field" placeholder="用一句话：每周五下午把本周工作填进台账 / 成绩出了告诉我"><button class="btn primary sm2" data-act="rtNl">创建</button></div>
   ${ROUT.map(x=>`<button class="opi" aria-pressed="${x.id===r.id}" data-act="rtOpen" data-id="${x.id}"><span class="rti">${ic(TRIGK[x.trig[0]][1],14)}</span><span style="flex:1;min-width:0"><b>${x.n}</b><small class="muted">${x.trig[1]} · ${BOT[x.bot].n} · ${x.tpl}</small></span><span class="pill2 ${STK[x.st][1]}">${STK[x.st][0]}</span></button>`).join('')}
   <details class="rttpl"><summary class="small"><b>从模板新建</b></summary>${RTPL.map(([n,i,d])=>`<button class="rtt" data-act="rtTpl" data-n="${n}">${ic(i,14)}<span><b>${n}</b><small class="muted">${d}</small></span></button>`).join('')}</details></div>`;
  const tabs=`<div class="seg2">${[['run','最近运行'],['edit','设置'],['hist','运行记录']].map(([k,n])=>`<button aria-pressed="${v===k}" data-act="rtView" data-v="${k}">${n}</button>`).join('')}</div>`;
  const flow=`<ol class="rtflow"><li class="trig"><span class="sk" style="--sc:var(--fg)">${ic(TRIGK[r.trig[0]][1],13)} ${TRIGK[r.trig[0]][0]}</span><span>${r.trig[1]}</span></li>${r.steps.map(([k,d],i)=>`<li><span class="sk" style="--sc:var(${STEPK[k][2]})">${ic(STEPK[k][1],13)} ${STEPK[k][0]}</span><span>${d}</span>${v==='edit'?`<span class="rtsa"><button class="iconbtn sm" aria-label="上移">↑</button><button class="iconbtn sm" data-act="toast" data-msg="原型：编辑这一步" aria-label="编辑">${ic('pen',12)}</button></span>`:''}</li>`).join('')}${v==='edit'?`<li class="addst"><span class="small muted">加一步</span>${Object.entries(STEPK).map(([k,[n,i,c]])=>`<button class="sk" style="--sc:var(${c})" data-act="toast" data-msg="原型：加一步「${n}」">${ic(i,12)} ${n}</button>`).join('')}</li>`:''}</ol>`;
  let body='';
  if(v==='run')body=`${flow}<div class="rtout"><div class="row"><b>${r.last}</b>${r.st==='wait'||r.st==='draft'?'<span class="pill2 f-open">等你</span>':''}</div>${rtOut(r)}</div>`;
  if(v==='edit')body=`${flow}<div class="bform"><label class="exf"><span style="width:80px">执行者</span><select class="field" style="width:auto">${['sc','wk','nw','lf','pf'].map(b=>`<option ${b===r.bot?'selected':''}>${BOT[b].n}</option>`).join('')}</select></label>
    <div class="exf"><span style="width:80px">监督</span><div class="seg2">${[['auto','无人值守'],['watch','看着做'],['step','每步确认'],['confirm','结果先给我看']].map(([k,n])=>`<button aria-pressed="${r.mode===k}" data-act="rtMode" data-m="${k}">${n}</button>`).join('')}</div></div>
    <p class="small muted">无论哪种监督方式，提交、发送、付款、删除这类敏感操作都会停下等你确认；花费超过 ¥1 的单次调用也会先问。</p>
    <label class="exf"><span style="width:80px">失败时</span><select class="field" style="width:auto"><option>重试 1 次，仍失败就通知我</option><option>直接通知我</option></select></label>
    <label class="exf"><span style="width:80px">费用上限</span><input class="field" value="¥0.5 / 次" style="width:120px"></label></div>`;
  if(v==='hist')body=`<ul class="mlog">${[['今天 16:30','停在确认前','4 步完成，截图 4 张','f-open'],['12/11 16:30','完成','5 步 · ¥0.08','run'],['12/04 16:30','完成','5 步 · ¥0.07','run'],['11/27 16:30','失败','在线表格要求重新登录，已通知你','bad2']].map(([t,s,d,c])=>`<li><span class="small muted num">${t}</span><span class="pill2 ${c}">${s}</span><span class="small">${d}</span><button class="link small" data-act="toast" data-msg="原型：查看这次运行的每一步、截图和花费">详情</button></li>`).join('')}</ul>`;
  return `<div class="pad opsw"><div class="ops rtops">${list}<div class="opd"><div class="row"><b style="font-size:17px">${r.n}</b><span class="small muted">${av(r.bot,1)} ${BOT[r.bot].n} · 模板：${r.tpl}</span><span style="margin-left:auto;display:flex;gap:6px"><button class="btn sm2" data-act="toast" data-msg="已开始运行">${ic('play',13)}现在运行</button><label class="chk"><input type="checkbox" ${r.st!=='off'?'checked':''}> 开启</label></span></div>${tabs}${body}</div></div></div>`};
/* 左栏 */
dailyNav=function(){return `<div class="sec-label"><span>今天 · 12 月 18 日</span><button data-act="mOpen" data-s="auto">全部自动化</button></div><div class="ltoday">
   <button data-act="dOpen" data-p="cal">${ic('cal',15)}<span>日程</span><em>${EVTS.filter(e=>e.d===DTODAY).length}</em></button>
   <button data-act="dOpen" data-p="todo">${ic('check2',15)}<span>待办</span><em>${TODOS.filter(t=>!t.done&&/今天/.test(t.due)&&!t.pending).length}</em></button>
   <button data-act="dOpen" data-p="inbox">${ic('inbox',15)}<span>收件箱</span><em class="${INBOX.length?'warn':''}">${INBOX.length}</em></button>
   <button data-act="dOpen" data-p="routines">${ic('repeat2',15)}<span>例程等你</span><em class="warn">${ROUT.filter(r=>r.st==='wait'||r.st==='draft').length}</em></button></div>
   <div class="sec-label"><span>例程</span><button data-act="dOpen" data-p="routines">全部 ${ROUT.length}</button></div><div class="navgoal">${ROUT.slice(0,4).map(r=>`<button data-act="rtOpen" data-id="${r.id}"><span>${ic(TRIGK[r.trig[0]][1],11)} ${r.n}</span><small class="muted">${r.trig[1].slice(0,14)} · ${STK[r.st][0]}</small></button>`).join('')}</div>
   <div class="sec-label"><span>目标</span><button data-act="dOpen" data-p="goals">全部</button></div><div class="navgoal">${GOALS.map(g=>{const p=g.ms.reduce((s,m)=>s+m.p,0)/g.ms.length;return `<button data-act="gSel" data-id="${g.id}"><span>${esc(g.title)}</span><i class="bar"><b style="width:${Math.round(p*100)}%;background:${g.color}"></b></i></button>`}).join('')}</div>`};
/* 待办的「Bot 记下的」并入收件箱 */
for(let i=TODOS.length-1;i>=0;i--)if(TODOS[i].pending)TODOS.splice(i,1);
const _todo=PANEL_EXTRA.todo;PANEL_EXTRA.todo=()=>_todo().replace(/<button aria-pressed="[^"]*" data-act="tTab" data-t="inbox">[\s\S]*?<\/button>/,'').replace('</div>\n   ','</div><button class="link small" data-act="dOpen" data-p="inbox" style="align-self:flex-start">'+ic('inbox',12)+' Bot 记下的待办在收件箱里</button>\n   ');
MSG.daily.wk[0].card='<button class="ref" data-act="rtOpen" data-id="ledger">'+ic('monitor',15)+'<span style="flex:1">例程：每周台账</span><span class="small muted">等你确认</span></button>';
MSG.daily.pf=[{by:'pf',t:'昨天',text:'你在和研究伙伴聊天时提到「拿到了校一等奖学金」，我放进了收件箱，建议记到集合「个人档案」。',card:'<button class="ref" data-act="dOpen" data-p="inbox">'+ic('inbox',15)+'<span style="flex:1">收件箱 · 7 条待处理</span></button>'}];
WS.daily.convs.find(c=>c.id==='pf').st='收件箱里 2 条等你放进集合';
/* 事件 */
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const L=S.life;
  switch(b.dataset.act){
   case 'inOk':{const i=INBOX.findIndex(x=>x.id===b.dataset.id);const it=INBOX[i];const to=document.getElementById('to-'+it.id).value;INBOX.splice(i,1);
     const c=COLLS.find(x=>x.id===to);if(c){const row=c.fields.map((_,j)=>j===1?it.text:j===0?'—':'');row[4]=0;row[5]=it.src+'，已确认';c.rows.unshift(row)}if(to==='todo')TODOS.unshift({id:Date.now(),t:it.text,due:it.due||'今天',pri:2,src:it.src,done:false});if(to==='cal')EVTS.push({d:'2026-12-22',t:'14:00',title:'论文讨论',k:'meet',by:'rp'});
     renderMain();renderSide();toast('已放进'+(c?'集合「'+c.n+'」':{todo:'待办',cal:'日历',memory:'记忆',g1:'目标进展'}[to]));break}
   case 'inNo':{INBOX.splice(INBOX.findIndex(x=>x.id===b.dataset.id),1);renderMain();renderSide();toast('已丢弃，Bot 以后少记这类');break}
   case 'vSel':L.coll=b.dataset.id;renderMain();break;
   case 'vNew':L.vNew=!L.vNew;renderMain();break;
   case 'vTpl':{const n=b.dataset.n;COLLS.push({id:'c'+Date.now(),n,ic:'table',desc:'刚创建 · 字段由 Bot 按你的描述生成，可改',read:'只有我',fields:n==='投递与面试'?['公司','岗位','投递日期','状态']:['日期','内容','备注'],rows:[],tpl:[]});L.coll=COLLS[COLLS.length-1].id;L.vNew=false;renderMain();toast('已创建集合「'+n+'」；Bot 会从聊天里识别相关内容放进收件箱');break}
   case 'vOk':{const r=COLLS.find(x=>x.id===b.dataset.c).rows[+b.dataset.i];r[4]=0;r[5]=(r[5]||'')+'，已确认';renderMain();renderSide();break}
   case 'vNo':{COLLS.find(x=>x.id===b.dataset.c).rows.splice(+b.dataset.i,1);renderMain();break}
   case 'gColl':{const a=L.gColls||(L.gColls=['profile']);const i=a.indexOf(b.dataset.id);i<0?a.push(b.dataset.id):a.splice(i,1);pfGenModal();break}
   case 'rtOpen':if(S.mg&&S.mg.s){S.mg.s=null;renderMgmt()}L.rt=b.dataset.id;L.rtView='run';S.ws='daily';openPanel('routines');render();break;
   case 'rtView':L.rtView=b.dataset.v;renderMain();break;
   case 'rtMode':ROUT.find(x=>x.id===L.rt).mode=b.dataset.m;renderMain();break;
   case 'rtTpl':case 'rtNl':{const v=document.getElementById('rtNl')?.value.trim();const n=b.dataset.n||'网页操作';const nr={id:'r'+Date.now(),n:v||('新例程 · '+n),tpl:n,bot:n==='资讯订阅'?'nw':n==='汇总报告'?'sc':n==='网页操作'||n==='网页监控'?'wk':'lf',trig:[/每|周|天|点/.test(v||'')?'time':'manual',v?(v.match(/每[^，,把让]*/)||['手动运行'])[0]:'手动运行'],mode:n==='网页操作'?'watch':'confirm',st:'idle',last:'还没运行',out:'none',
     steps:n==='网页操作'||/表|台账|填/.test(v||'')?[['collect','从日历、待办、工作面收集要填的内容'],['device','选择设备和浏览器：打开目标网页并填写'],['confirm','提交前停下等你确认'],['write','截图留档']]:n==='资讯订阅'?[['collect','选择来源'],['filter','按你的兴趣筛选'],['generate','生成简报'],['send','选择通道']]:[['collect','选择数据来源'],['generate','选择模板'],['confirm','给你看'],['send','选择通道']]};
     ROUT.unshift(nr);L.rt=nr.id;L.rtView='edit';renderMain();renderSide();toast('已按描述起草步骤，检查后开启');break}
  }});
