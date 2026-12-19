/* ---------- 个人日常：日历、目标、待办、信息库、AI 热点、设备代办、每日汇报 ---------- */
P.trophy='<path d="M8 21h8M12 17v4M7 4h10v5a5 5 0 0 1-10 0z"/><path d="M17 5h3v2a3 3 0 0 1-3 3M7 5H4v2a3 3 0 0 0 3 3"/>';
P.news='<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 8h6M7 12h10M7 16h10"/>';
P.monitor='<rect x="2" y="4" width="20" height="13" rx="2"/><path d="M8 21h8M12 17v4"/>';
P.bolt='<path d="M13 2 4 14h7l-1 8 9-12h-7z"/>';
P.user='<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>';
P.mail='<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>';
P.plug='<path d="M9 2v6M15 2v6M7 8h10v4a5 5 0 0 1-10 0zM12 17v5"/>';
P.cloud='<path d="M7 18a5 5 0 1 1 .9-9.9A6 6 0 0 1 19 10a4 4 0 0 1-1 8z"/>';
P.users='<circle cx="9" cy="8" r="3.5"/><path d="M2 20a7 7 0 0 1 14 0M16 4.5a3.5 3.5 0 0 1 0 7M22 20a7 7 0 0 0-4-6.3"/>';
P.key='<circle cx="7.5" cy="15.5" r="4.5"/><path d="m10.7 12.3 9.8-9.8M17 6l3 3M15 8l2 2"/>';
P.eye='<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>';
P.hand='<path d="M18 11V6a2 2 0 0 0-4 0v5M14 10V4a2 2 0 0 0-4 0v6M10 10.5V6a2 2 0 0 0-4 0v8a8 8 0 0 0 16 0v-3a2 2 0 0 0-4 0"/>';
P.send='<path d="m22 2-7 20-4-9-9-4z"/><path d="M22 2 11 13"/>';
P.flagS='<path d="M5 21V4h11l-2 4 2 4H5"/>';
BOT.wk={n:'办事员',i:'办',c:'teal'};BOT.nw={n:'资讯员',i:'讯',c:'accent'};BOT.pf={n:'档案员',i:'档',c:'gray'};
WS.daily.title='12 月 18 日 周五';WS.daily.sub='日历 · 目标 · 待办 · 代办';
WS.daily.convs=[{id:'g',name:'日常群聊',st:'日程助手、生活助理、办事员',members:['sc','lf','wk']},{id:'sc',name:'日程助手',st:'17:00 交本周台账'},{id:'wk',name:'办事员',st:'台账填写中 · 等你确认提交',run:true},{id:'nw',name:'资讯员',st:'今日 AI 热点已发 3 个渠道'},{id:'pf',name:'档案员',st:'从聊天里记下 3 条待确认'},{id:'lf',name:'生活助理',st:'购物清单还剩 2 项'}];
MSG.daily.wk=[{by:'wk',t:'16:40',text:'本周台账已经填好 4 行，停在「提交」前等你确认。你可以打开「设备代办」看实时画面。',card:'<button class="ref" data-act="dOpen" data-p="ops">'+ic('monitor',15)+'<span style="flex:1">每周台账 · 在线表格</span><span class="small muted">等你确认</span></button>'}];
MSG.daily.nw=[{by:'nw',t:'08:00',text:'今日 AI 热点 6 条，已发到邮箱、飞书、QQ；微信发送失败，已排队重试。'}];
MSG.daily.pf=[{by:'pf',t:'昨天',text:'你在和研究伙伴聊天时提到「拿到了校级一等奖学金」，我记成一条获奖待你确认。'}];
SUGS.daily=['明天怎么安排','把这周进度写成汇报','帮我准备奖学金材料'];
/* 共享数据 */
const DTODAY='2026-12-18';
const pd=x=>{if(x instanceof Date)return new Date(x);const [y,m,d]=x.split('-').map(Number);return new Date(y,m-1,d)};
const D2=(y,m,d)=>`${y}-${String(m).padStart(2,'0')}-${String(d).padStart(2,'0')}`;
const LV2={meet:['会议','--accent'],deadline:['截止','--rose'],remind:['提醒','--amber'],todo:['待办','--teal'],study:['学习','--violet'],life:['生活','--ok']};
S.life={day:DTODAY,view:'month',goal:'g1',todoTab:'today',pf:'award',digest:0,op:'ledger',opMode:'watch',rep:'draft',adding:null};
const EVTS=[{d:'2026-12-18',t:'14:00',e:'15:00',title:'组会',k:'meet',by:'sc'},{d:'2026-12-18',t:'15:30',e:'15:45',title:'今日复习 12 张',k:'study',by:'co'},{d:'2026-12-18',t:'17:00',title:'交本周台账',k:'deadline',by:'wk'},{d:'2026-12-18',t:'21:00',title:'每日汇报',k:'remind',by:'sc'},
 {d:'2026-12-19',t:'10:00',e:'12:00',title:'实验室开放日值班',k:'meet',by:'me'},{d:'2026-12-20',t:'20:00',title:'本周小测 6 题',k:'study',by:'co'},{d:'2026-12-21',t:'09:00',title:'奖学金材料截止',k:'deadline',by:'pf'},{d:'2026-12-22',t:'14:00',e:'16:00',title:'论文讨论',k:'meet',by:'rp'},
 {d:'2026-12-23',t:'19:00',title:'健身',k:'life',by:'lf'},{d:'2026-12-24',t:'18:00',title:'和家人吃饭',k:'life',by:'me'},{d:'2026-12-26',t:'10:00',title:'里程碑：edge-pool 消融做完',k:'deadline',by:'ex'},{d:'2026-12-31',t:'23:59',title:'年度复盘',k:'remind',by:'sc'},
 {d:'2026-12-15',t:'14:00',e:'15:00',title:'组会',k:'meet',by:'sc'},{d:'2026-12-11',t:'17:00',title:'交本周台账',k:'deadline',by:'wk'},{d:'2026-12-08',t:'14:00',e:'15:00',title:'组会',k:'meet',by:'sc'},{d:'2027-01-04',t:'09:00',title:'CVPR 补充实验截止',k:'deadline',by:'ex'}];
const MARKS={'2026-12-21':['截止','--rose'],'2026-12-24':['平安夜','--ok'],'2026-12-31':['复盘','--amber'],'2026-12-12':['考试','--violet']};
const GOALS=[{id:'g1',title:'2027 年秋招拿到大模型方向研究岗 offer',why:'想做长期的多模态研究，需要工业界算力',due:'2027-09-30',color:'#3b5bdb',
  ms:[{t:'完成 3DSSG 长尾论文并投稿',due:'2027-01-04',p:.72,st:'run',links:['研究 · edge-pool-v2','实验 34/50 轮']},{t:'刷完 MySQL / 网络 / 操作系统八股',due:'2027-03-01',p:.35,st:'run',links:['学习 · MySQL 索引与事务 L1','本周小测 80%']},{t:'准备 2 个可讲的项目',due:'2027-04-30',p:.1,st:'todo',links:['信息库 · 项目 2 条']},{t:'投递 20 家、拿到 3 个面试',due:'2027-08-15',p:0,st:'todo',links:[]}],
  kr:[['论文投稿','0/1'],['八股考核通过（L2+）','14/60 个知识点'],['刷题','86/200']]},
 {id:'g2',title:'今年把身体养好',why:'久坐、睡太晚',due:'2026-12-31',color:'#2f9e44',ms:[{t:'每周运动 3 次',due:'2026-12-31',p:.6,st:'run',links:['日历 · 健身 8 次']},{t:'12 点前睡',due:'2026-12-31',p:.45,st:'run',links:['睡眠记录（手机）']}],kr:[['本月运动','8/12 次'],['体重','−2.1 kg']]}];
const TODOS=[{id:1,t:'把 edge-pool-v2 第 34 轮结果整理进周报',due:'今天',pri:1,goal:'g1',src:'和研究伙伴的对话 · 12/17',done:false},{id:2,t:'交本周台账（办事员已填好，等你确认）',due:'今天 17:00',pri:1,src:'每周定时 · 办事员',done:false},{id:3,t:'奖学金申请：补一份导师推荐信',due:'12/21',pri:1,goal:'g1',src:'档案员从聊天记下',done:false,pending:true},
 {id:4,t:'买洗衣液、牛奶',due:'今天',pri:3,src:'生活助理',done:false},{id:5,t:'回复师兄关于数据集的邮件',due:'明天',pri:2,src:'邮件 · 资讯员提取',done:false,pending:true},{id:6,t:'复习「回表」「最左前缀」',due:'今天 15:30',pri:2,goal:'g1',src:'学习 · 到期复习',done:false},{id:7,t:'订周末回家的票',due:'12/20',pri:2,src:'和日程助手的对话 · 12/16',done:true}];
/* 日历 */
function monthGrid(y,m){const first=new Date(y,m-1,1);const start=(first.getDay()+6)%7;const days=new Date(y,m,0).getDate();const cells=[];for(let i=0;i<start;i++){const d=new Date(y,m-1,1-start+i);cells.push([d.getFullYear(),d.getMonth()+1,d.getDate(),true])}for(let d=1;d<=days;d++)cells.push([y,m,d,false]);while(cells.length%7){const l=cells[cells.length-1];const d=new Date(l[0],l[1]-1,l[2]+1);cells.push([d.getFullYear(),d.getMonth()+1,d.getDate(),true])}return cells}
function dayPanel(d){const ev=EVTS.filter(e=>e.d===d).sort((a,b)=>a.t.localeCompare(b.t));const mk=MARKS[d];const dt=pd(d);
  return `<aside class="dayp"><div class="row"><b style="font-size:16px">${dt.getMonth()+1} 月 ${dt.getDate()} 日 · 周${'日一二三四五六'[dt.getDay()]}</b>${d===DTODAY?'<span class="pill2 queue">今天</span>':''}${mk?`<span class="pill2" style="color:var(${mk[1]})">${ic('flagS',12)} ${mk[0]}</span>`:''}</div>
   <ul class="evl">${ev.map(e=>`<li style="--ec:var(${LV2[e.k][1]})"><span class="num t">${e.t}${e.e?'–'+e.e:''}</span><span style="flex:1">${esc(e.title)}</span>${e.by!=='me'?`<span class="small muted">${BOT[e.by]?BOT[e.by].n:''}</span>`:''}</li>`).join('')||'<li class="muted small">这天没有安排</li>'}</ul>
   <form class="qadd" data-day="${d}"><label class="sr-only" for="qaIn">添加日程或待办</label><input id="qaIn" class="field" placeholder="说一句：下午 3 点提醒我交台账 / 周五前写完周报" autocomplete="off"><button class="btn primary sm2" type="submit">添加</button></form>
   <div class="qbtns"><span class="small muted">标记这天</span>${[['重要','--rose'],['考试','--violet'],['出差','--accent'],['休息','--ok'],['生日','--amber']].map(([n,c])=>`<button class="tchip nob" style="--ec:var(${c})" aria-pressed="${!!mk&&mk[0]===n}" data-act="dMark" data-d="${d}" data-n="${n}" data-c="${c}">${n}</button>`).join('')}</div>
   ${TODOS.filter(t=>!t.done&&(d===DTODAY?/今天/.test(t.due):false)).length?`<b class="small">这天的待办</b><ul class="tdl sm">${TODOS.filter(t=>!t.done&&/今天/.test(t.due)).map(todoLi).join('')}</ul>`:''}</aside>`}
PANEL_EXTRA.cal=()=>{const L=S.life;const [y,m]=L.day.split('-').map(Number);const head=`<div class="calh"><div class="seg2">${[['month','月'],['week','周']].map(([k,n])=>`<button aria-pressed="${L.view===k}" data-act="dView" data-v="${k}">${n}</button>`).join('')}</div><button class="iconbtn sm" data-act="dShift" data-d="-1" aria-label="上一个">‹</button><b>${y} 年 ${m} 月${L.view==='week'?' · 第 '+Math.ceil(+L.day.slice(8)/7+0.01)+' 周':''}</b><button class="iconbtn sm" data-act="dShift" data-d="1" aria-label="下一个">›</button><button class="btn sm2" data-act="dToday">今天</button><span class="callg">${Object.entries(LV2).map(([k,[n,c]])=>`<span><i style="background:var(${c})"></i>${n}</span>`).join('')}</span></div>`;
  let grid='';
  if(L.view==='month'){grid=`<div class="mgrid">${'一二三四五六日'.split('').map(w=>`<div class="wd">周${w}</div>`).join('')}${monthGrid(y,m).map(([yy,mm,dd,out])=>{const d=D2(yy,mm,dd);const ev=EVTS.filter(e=>e.d===d);const mk=MARKS[d];return `<button class="mc${out?' out':''}${d===DTODAY?' today':''}${d===L.day?' sel':''}" data-act="dDay" data-d="${d}" aria-label="${mm} 月 ${dd} 日，${ev.length} 项"><span class="mcn">${dd}</span>${mk?`<span class="mk" style="background:var(${mk[1]})">${mk[0]}</span>`:''}${ev.slice(0,3).map(e=>`<span class="me" style="--ec:var(${LV2[e.k][1]})">${e.t.slice(0,5)} ${esc(e.title)}</span>`).join('')}${ev.length>3?`<span class="small muted">+${ev.length-3}</span>`:''}</button>`}).join('')}</div>`}
  else{const base=pd(L.day);const mon=pd(base);mon.setDate(base.getDate()-((base.getDay()+6)%7));const days=[...Array(7)].map((_,i)=>{const x=new Date(mon);x.setDate(mon.getDate()+i);return D2(x.getFullYear(),x.getMonth()+1,x.getDate())});const H=[8,9,10,11,12,13,14,15,16,17,18,19,20,21,22];
    grid=`<div class="wgrid"><div style="grid-column:1;grid-row:1"></div>${days.map((d,di)=>`<button style="grid-column:${di+2}" class="wh${d===DTODAY?' today':''}${d===L.day?' sel':''}" data-act="dDay" data-d="${d}">周${'日一二三四五六'[pd(d).getDay()]}<b>${+d.slice(8)}</b>${MARKS[d]?`<span class="mk" style="background:var(${MARKS[d][1]})">${MARKS[d][0]}</span>`:''}</button>`).join('')}
     ${H.map((h,hi)=>`<div class="wt num" style="grid-column:1;grid-row:${hi+2}">${h}:00</div>${days.map((d,di)=>`<button class="ws2" style="grid-column:${di+2};grid-row:${hi+2}" data-act="dSlot" data-d="${d}" data-h="${h}" aria-label="${d} ${h} 点添加"></button>`).join('')}`).join('')}
     ${days.map((d,i)=>EVTS.filter(e=>e.d===d).map(e=>{const s=+e.t.slice(0,2)+(+e.t.slice(3))/60,en=e.e?+e.e.slice(0,2)+(+e.e.slice(3))/60:s+.5;if(s<8||s>22.5)return '';return `<div class="wev" style="grid-column:${i+2};grid-row:${Math.floor(s-8)+2}/span ${Math.max(1,Math.ceil(en-s))};--ec:var(${LV2[e.k][1]});margin-top:${((s%1)*44).toFixed(0)}px"><b>${e.t}</b> ${esc(e.title)}</div>`}).join('')).join('')}</div>`}
  return `<div class="pad cal2">${head}<div class="calb">${grid}${dayPanel(L.day)}</div></div>`};
/* 目标 */
PANEL_EXTRA.goals=()=>{const g=GOALS.find(x=>x.id===S.life.goal)||GOALS[0];const p=g.ms.reduce((s,m)=>s+m.p,0)/g.ms.length;const days=Math.round((pd(g.due)-pd(DTODAY))/864e5);
  return `<div class="pad goals"><div class="goaltabs">${GOALS.map(x=>{const pp=x.ms.reduce((s,m)=>s+m.p,0)/x.ms.length;return `<button class="goaltab" aria-pressed="${x.id===g.id}" data-act="gSel" data-id="${x.id}"><svg viewBox="0 0 36 36" width="34" height="34"><circle cx="18" cy="18" r="15" fill="none" stroke="var(--line)" stroke-width="4"/><circle cx="18" cy="18" r="15" fill="none" stroke="${x.color}" stroke-width="4" pathLength="100" stroke-dasharray="${Math.round(pp*100)} 100" transform="rotate(-90 18 18)" stroke-linecap="round"/></svg><span><b>${esc(x.title)}</b><small class="muted">${Math.round(pp*100)}% · 截止 ${x.due}</small></span></button>`}).join('')}<button class="goaltab add" data-act="gAdd">${ic('plus',15)}新目标</button></div>
   <div class="ghero" style="--gc:${g.color}"><div><span class="small muted">终极目标</span><h2>${esc(g.title)}</h2><p class="small muted" style="margin:0">为什么：${esc(g.why)}</p></div><div class="gstat"><b class="num">${Math.round(p*100)}%</b><span class="small muted">还有 ${days} 天</span></div></div>
   <div class="gkr">${g.kr.map(([n,v])=>`<div><span class="small muted">${n}</span><b class="num">${v}</b></div>`).join('')}</div>
   <h3 class="gh">里程碑</h3><ol class="mgst">${g.ms.map((m,i)=>{const late=m.st==='run'&&m.p<(1-(pd(m.due)-pd(DTODAY))/(864e5*60));return `<li class="${m.st}"><span class="mdot">${m.p>=1?ic('check',12,2):i+1}</span><div class="mbody"><div class="row"><b>${esc(m.t)}</b><span class="small muted">截止 ${m.due}</span>${late?'<span class="pill2 bad2">进度落后</span>':''}</div><div class="bar"><i style="width:${Math.round(m.p*100)}%;background:${g.color}"></i></div><div class="mlinks">${m.links.map(l=>`<span class="pill2">${esc(l)}</span>`).join('')}<button class="link small" data-act="toast" data-msg="原型：拆成待办，加进日历">拆成待办</button></div></div></li>`}).join('')}<li class="add"><button class="link" data-act="toast" data-msg="原型：添加里程碑（标题、截止日、关联研究 / 学习 / 待办）">${ic('plus',13)}加一个里程碑</button></li></ol>
   <div class="kfollow">${ic('wand',14)}<span style="flex:1">日程助手：「完成论文并投稿」还剩 17 天、进度 72%。按现在的速度会晚 3 天；建议把消融实验排到这周末，并把周二的论文讨论提前。</span><button class="btn sm2" data-act="toast" data-msg="已把 2 个时间块加进日历草稿，等你确认">排进日历</button></div>
   <h3 class="gh">每周检查</h3><div class="wchk"><label class="sr-only" for="wkIn">这周推进了什么</label><textarea id="wkIn" class="kta" rows="2" placeholder="这周推进了什么、卡在哪（日程助手会根据日历和各工作面自动起草）">第 34 轮 mR@50 到 26.47；八股 MySQL 第 1 章考核 90%；运动 2 次。卡在：消融实验排不上 GPU。</textarea><button class="btn sm2" data-act="toast" data-msg="已记录本周检查，并更新里程碑进度">记录</button></div></div>`};
/* 待办 */
function todoLi(t){return `<li class="${t.done?'done':''} p${t.pri}"><button class="tchk" data-act="tDone" data-id="${t.id}" aria-pressed="${t.done}" aria-label="完成">${t.done?ic('check',12,2):''}</button><span class="tt"><span>${esc(t.t)}</span><small class="muted">${t.due} · ${esc(t.src)}${t.goal?' · 目标：'+esc(GOALS.find(g=>g.id===t.goal).title.slice(0,10))+'…':''}</small></span>${t.pending?`<span class="tpend"><button class="btn sm2" data-act="tOk" data-id="${t.id}">是这样</button><button class="iconbtn sm" data-act="tDel" data-id="${t.id}" aria-label="不是">${ic('x',12)}</button></span>`:''}</li>`}
PANEL_EXTRA.todo=()=>{const tab=S.life.todoTab;const f={today:t=>!t.done&&/今天/.test(t.due)&&!t.pending,soon:t=>!t.done&&!/今天/.test(t.due)&&!t.pending,inbox:t=>t.pending,done:t=>t.done}[tab];
  return `<div class="pad todo2"><form class="qadd" data-day="todo"><label class="sr-only" for="tdIn">新待办</label><input id="tdIn" class="field" placeholder="加一条待办，可以说时间：明天下午提醒我…" autocomplete="off"><button class="btn primary sm2" type="submit">添加</button></form>
   <div class="seg2">${[['today','今天'],['soon','即将'],['inbox','Bot 记下的'],['done','已完成']].map(([k,n])=>`<button aria-pressed="${tab===k}" data-act="tTab" data-t="${k}">${n} <span class="muted">${TODOS.filter({today:t=>!t.done&&/今天/.test(t.due)&&!t.pending,soon:t=>!t.done&&!/今天/.test(t.due)&&!t.pending,inbox:t=>t.pending,done:t=>t.done}[k]).length}</span></button>`).join('')}</div>
   ${tab==='inbox'?'<p class="small muted" style="margin:0">Bot 从聊天、邮件里记下的待办，你确认后才会进入清单和日历。</p>':''}
   <ul class="tdl">${TODOS.filter(f).sort((a,b)=>a.pri-b.pri).map(todoLi).join('')||'<li class="muted small">没有</li>'}</ul></div>`};
/* 个人信息库 */
const PF={basic:['基本信息','user',[['姓名','EFFAF',''],['学校 / 专业','某大学 · 计算机科学与技术 · 硕士二年级',''],['研究方向','3D 场景图生成、长尾关系识别',''],['联系方式','（只在生成文档时使用）','私密']]],
 edu:['教育经历','cap',[['2025.09 – 至今','某大学 硕士 · 计算机科学与技术 · GPA 3.8/4.0','成绩单 · 资料库'],['2021.09 – 2025.06','某大学 本科 · 软件工程 · 排名 5/120','']]],
 award:['获奖与荣誉','trophy',[['2026.11','校级一等奖学金','档案员从聊天记下 · 12/17','pending'],['2026.05','全国大学生数学建模竞赛 省一等奖','证书 · 资料库'],['2025.12','国家励志奖学金','']]],
 proj:['项目与论文','flask',[['2026 –','Edge-Aware 长尾场景图预测（一作，在投）','研究 · 3DSSG'],['2025','Mantle：个人 AI 工作台（主要开发者）','代码仓库'],['2024','基于 GNN 的推荐系统（课程项目）','']]],
 skill:['技能','code',[['编程','Python、PyTorch、TypeScript、SQL',''],['语言','英语 CET-6 586','证书 · 资料库'],['其他','LaTeX、Docker','']]],
 exp:['实践与经历','briefcase',[['2026.07 – 2026.09','某实验室 研究实习生','档案员从聊天记下 · 12/10','pending'],['2025','校学生会 技术部部长','']]]};
P.briefcase='<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 13h18"/>';
PANEL_EXTRA.profile=()=>{const cur=S.life.pf;const [n,icn,rows]=PF[cur];const pend=Object.values(PF).reduce((a,v)=>a+v[2].filter(r=>r[3]==='pending').length,0);
  return `<div class="pad pfl"><div class="pfh"><div><h2 style="margin:0">个人信息库</h2><p class="small muted" style="margin:2px 0 0">Bot 从日常聊天里记下你的经历和成就，你确认后入库。接入的 Bot 按权限读取，写简历、申请材料时直接引用。</p></div><button class="btn primary" data-act="pfGen">${ic('wand',15)}用它生成文档</button></div>
   ${pend?`<div class="kfollow">${ic('bell',14)}<span style="flex:1">档案员从聊天里记下 ${pend} 条，等你确认</span><button class="btn sm2" data-act="pfPend">去看</button></div>`:''}
   <div class="pfb"><nav class="pfnav">${Object.entries(PF).map(([k,[nn,ii,rr]])=>`<button aria-pressed="${k===cur}" data-act="pfCat" data-k="${k}">${ic(ii,15)}<span style="flex:1">${nn}</span><span class="muted small">${rr.length}</span>${rr.some(r=>r[3]==='pending')?'<i class="dotp"></i>':''}</button>`).join('')}<button data-act="toast" data-msg="原型：新建分类，如证书、志愿、发表">${ic('plus',15)}<span>新分类</span></button></nav>
    <div class="pfc"><div class="row"><b>${n}</b><span class="small muted">谁能读：</span><select class="field" style="width:auto;height:30px" aria-label="谁能读"><option>所有接入的 Bot</option><option ${cur==='basic'?'selected':''}>只有档案员和写作时</option><option>只有我</option></select></div>
     <ul class="pfrows">${rows.map((r,i)=>`<li class="${r[3]==='pending'?'pend':''}"><span class="pfd num">${esc(r[0])}</span><span style="flex:1"><b>${esc(r[1])}</b>${r[2]?`<small class="muted">${r[2]==='私密'?ic('key',11)+' 私密，不发给模型':esc(r[2])}</small>`:''}</span>${r[3]==='pending'?`<span class="tpend"><button class="btn sm2" data-act="pfOk" data-k="${cur}" data-i="${i}">确认入库</button><button class="btn sm2" data-act="toast" data-msg="原型：编辑后入库">改一下</button><button class="iconbtn sm" data-act="pfNo" data-k="${cur}" data-i="${i}" aria-label="不对">${ic('x',12)}</button></span>`:`<button class="iconbtn sm" data-act="toast" data-msg="原型：编辑这条" aria-label="编辑">${ic('pen',13)}</button>`}</li>`).join('')}</ul>
     <button class="link small" data-act="toast" data-msg="原型：手动添加一条，可附证明材料">${ic('plus',12)}手动添加</button>
     <p class="small muted">来源：和 Bot 的聊天（自动识别「拿到了」「获得」「入选」等）、上传的证书和成绩单（识别后入库）、你手动填写。每条都能看到来源，删除后 Bot 不再引用。</p></div></div></div>`};
function pfGenModal(){document.getElementById('pfgen')?.remove();const d=document.createElement('div');d.id='pfgen';d.className='lmodal';const t=S.life.pfT||'resume';
  const tpl={resume:['简历（中文，一页）',['basic','edu','award','proj','skill']],schol:['国家奖学金申请表 · 个人事迹',['edu','award','proj']],ps:['研究生 / 博士申请 个人陈述',['proj','edu','exp']],list:['获奖清单（按时间）',['award']]};
  const [tn,cats]=tpl[t];const used=cats.flatMap(c=>PF[c][2].filter(r=>r[3]!=='pending').map(r=>[c,r]));
  d.innerHTML=`<div class="lmbox" style="max-width:860px"><div class="lmh"><h3>用信息库生成文档</h3><button class="iconbtn sm" data-act="pfgClose" aria-label="关闭">${ic('x',16)}</button></div>
   <div class="seg2">${Object.entries(tpl).map(([k,[nn]])=>`<button aria-pressed="${k===t}" data-act="pfT" data-t="${k}">${nn}</button>`).join('')}</div>
   <div class="pfgen"><div><b class="small">用到的条目 ${used.length}（取消勾选就不用）</b><ul class="pfuse">${used.map(([c,r])=>`<li><label class="chk"><input type="checkbox" checked> ${esc(r[1])}</label><small class="muted">${PF[c][0]}</small></li>`).join('')}</ul><p class="small muted">待确认的条目不会被用。私密字段只在你本机导出时填入。</p></div>
    <div class="pfprev"><b>${tn}</b>${t==='schol'?`<p>本人在硕士阶段 GPA 3.8/4.0<sup class="cite">1</sup>，聚焦 3D 场景图中的长尾关系识别。作为一作完成的 Edge-Aware 方法在尾部谓词 mR@50 上较基线提升 4.43<sup class="cite">2</sup>，论文已投稿。曾获全国大学生数学建模竞赛省一等奖<sup class="cite">3</sup>、国家励志奖学金<sup class="cite">4</sup>……</p>`:`<p><b>教育</b> 某大学 硕士 · 计算机科学与技术（2025–）GPA 3.8/4.0<sup class="cite">1</sup></p><p><b>论文</b> Edge-Aware 长尾场景图预测，一作，在投<sup class="cite">2</sup></p><p><b>荣誉</b> 数学建模省一等奖（2026）<sup class="cite">3</sup>；国家励志奖学金（2025）<sup class="cite">4</sup></p>`}<p class="small muted">每句的上标对应信息库里的一条；没有依据的内容不会写进去。</p></div></div>
   <div class="impbtns"><button class="btn sm2" data-act="toast" data-msg="原型：导出 Word / PDF">导出</button><button class="btn primary sm2" data-act="pfgSave">存到资料库并在文档中打开</button></div></div>`;document.body.appendChild(d)}
/* AI 热点 */
const DIG=[{t:'开源多模态模型发布：在 3D 理解基准上提升明显',why:'和你的 3DSSG 研究相关：可能可以作为点云 + 图像编码器的新基线',src:'arXiv · 机构博客',tag:'研究相关'},{t:'某框架发布长上下文推理优化，吞吐提升约 2 倍',why:'实验室推理服务可参考；你的 GPU 排队时间可能下降',src:'GitHub Release',tag:'工具'},{t:'大模型岗位秋招提前批开启，多家要求有顶会论文或开源项目',why:'对应你的目标「秋招拿到研究岗」：项目准备的里程碑可提前',src:'招聘公告汇总',tag:'和目标相关'},{t:'新的长尾关系识别数据集发布',why:'可用于你论文的补充实验（截止 1/4）',src:'arXiv',tag:'研究相关'},{t:'Agent 框架支持 MCP 远程浏览器控制',why:'Mantle 的设备代办可以接入同类连接器',src:'官方文档',tag:'工具'},{t:'AI 安全：提示注入攻击的新案例分析',why:'导入网页资料时注意不可信内容',src:'安全博客',tag:'安全'}];
PANEL_EXTRA.digest=()=>`<div class="pad digest"><div class="pfh"><div><h2 style="margin:0">AI 热点 · 12 月 18 日</h2><p class="small muted" style="margin:2px 0 0">资讯员每天 08:00 汇总，按你的研究、学习和目标排序；每条写明和你有什么关系。</p></div><button class="btn sm2" data-act="mOpen" data-s="channels">${ic('send',14)}通道设置</button></div>
  <div class="dlv">${[['邮箱','ok','08:00'],['飞书','ok','08:00'],['QQ','ok','08:01'],['微信','bad','发送失败 · 10:00 重试'],['手机推送','off','未订阅']].map(([n,s,t])=>`<span class="dl ${s}">${s==='ok'?ic('check',12,2):s==='bad'?'!':'–'} ${n} <small class="muted">${t}</small></span>`).join('')}</div>
  <ol class="dg">${DIG.map((x,i)=>`<li><span class="pill2 ${x.tag==='研究相关'?'queue':x.tag==='和目标相关'?'f-open':''}">${x.tag}</span><b>${x.t}</b><span class="small">${ic('target',12)} ${x.why}</span><span class="small muted">${x.src} · <button class="link small" data-act="toast" data-msg="原型：打开原文（经网关抓取，按不可信内容展示）">原文</button> · <button class="link small" data-act="toast" data-msg="已加入研究库「待读」">存到研究库</button> · <button class="link small" data-act="toast" data-msg="以后少推这类">不感兴趣</button></span></li>`).join('')}</ol>
  <details class="dset"><summary><b>订阅设置</b></summary><div class="exf"><span>主题</span><div class="tchips">${['多模态','3D 视觉','大模型推理','Agent','求职','安全'].map((t,i)=>`<button class="tchip nob" aria-pressed="${i<5}">${t}</button>`).join('')}</div></div><div class="exf"><span>时间</span><span>每天 08:00，最多 6 条；周日给一周精选</span></div><div class="exf"><span>来源</span><span class="small">arXiv、GitHub、官方博客、你订阅的 RSS；不抓需要登录的页面</span></div></details></div>`;
/* 设备代办 */
const OPS=[{id:'ledger',title:'每周台账（在线表格）',dev:'实验室工作站 · Chrome（已登录）',sched:'每周五 16:30',st:'wait',steps:[['打开团队在线表格「2026 秋 · 每周台账」','done'],['定位到第 16 周（12/14–12/18）的空行','done'],['从实验记录和日历汇总本周工作，填 4 行','done'],['检查格式、截图留档','done'],['点击「提交 / 通知负责人」','wait']],
  rows:[['12/14','整理 edge-pool-v2 实验记录','4 h'],['12/15','组会汇报长尾结果','2 h'],['12/16','消融实验设计与排队','3 h'],['12/17','论文 §3 修改','5 h']]},
 {id:'reimb',title:'报销单填写（财务系统）',dev:'我的笔记本 · Edge（已登录）',sched:'手动',st:'idle',steps:[['打开财务系统报销页','todo'],['上传发票（资料库 · 发票 3 张）','todo'],['填写事由与金额','todo'],['提交前停下等你确认','todo']]},
 {id:'grade',title:'查本学期成绩并存档',dev:'我的笔记本 · Chrome',sched:'1 月 10 日起每天',st:'idle',steps:[['登录教务系统（已保存会话）','todo'],['导出成绩单 PDF','todo'],['存到资料库并更新个人信息库','todo']]}];
let opCursor=0;
PANEL_EXTRA.ops=()=>{const o=OPS.find(x=>x.id===S.life.op);const mode=S.life.opMode;
  return `<div class="pad opsw"><div class="ops"><div class="opl">${OPS.map(x=>`<button class="opi" aria-pressed="${x.id===o.id}" data-act="opSel" data-id="${x.id}">${ic('monitor',15)}<span style="flex:1;min-width:0"><b>${x.title}</b><small class="muted">${x.dev} · ${x.sched}</small></span><span class="pill2 ${x.st==='wait'?'f-open':x.st==='run'?'queue':''}">${x.st==='wait'?'等你确认':x.st==='run'?'进行中':'未开始'}</span></button>`).join('')}<button class="opi add" data-act="toast" data-msg="原型：新建代办：用一句话描述，选设备和浏览器，办事员先给步骤计划，你确认后才执行">${ic('plus',15)}新建代办</button></div>
   <div class="opd"><div class="row"><b style="font-size:16px">${o.title}</b><span class="small muted">${ic('monitor',12)} ${o.dev}</span><span style="margin-left:auto" class="seg2">${[['auto','无人值守'],['watch','看着做'],['step','每步确认']].map(([k,n])=>`<button aria-pressed="${mode===k}" data-act="opMode" data-m="${k}">${n}</button>`).join('')}</span></div>
    <div class="opgrid"><div class="live"><div class="livebar"><span class="dotr"></span><span class="small">${mode==='auto'?'无人值守：只在敏感操作前停下':'实时画面 · 实验室工作站'}</span><span class="small muted" style="margin-left:auto">延迟 120 ms</span>${mode!=='auto'?`<button class="btn sm2" data-act="opTake">${ic('hand',13)}${S.life.taken?'交还给办事员':'我来接管'}</button>`:''}</div>
      ${mode==='auto'?`<div class="liveoff">${ic('eye',22)}<p>不看实时画面。每一步都会截图留档，敏感操作（提交、发送、付款、删除）前一定停下等你确认。</p><button class="btn sm2" data-act="opMode" data-m="watch">临时看一下</button></div>`:`<div class="browser"><div class="bchrome"><span class="bdots"><i></i><i></i><i></i></span><span class="burl">${ic('key',11)} 在线文档 · 2026 秋 · 每周台账</span></div>
       <div class="sheet"><div class="srow h"><span>日期</span><span>工作内容</span><span>时长</span><span>备注</span></div>${o.id==='ledger'?o.rows.map((r,i)=>`<div class="srow new"><span>${r[0]}</span><span>${r[1]}</span><span>${r[2]}</span><span></span></div>`).join(''):''}<div class="srow"><span></span><span></span><span></span><span></span></div>
        <button class="sbtn ${o.id==='ledger'&&o.st==='wait'?'hl':''}">提交 / 通知负责人</button>${S.life.taken?'':`<span class="cursor" style="left:${o.st==='wait'?72:40}%;top:${o.st==='wait'?86:44}%"></span>`}</div></div>`}</div>
     <div class="steps2"><b class="small">步骤计划</b><ol>${o.steps.map(([t,s])=>`<li class="${s}"><span class="sdot">${s==='done'?ic('check',11,2):s==='wait'?'!':''}</span>${t}${s==='wait'?`<div class="fgact"><button class="btn primary sm2" data-act="opOk">确认，提交</button><button class="btn sm2" data-act="opNo">先不提交</button></div><p class="small muted" style="margin:4px 0 0">敏感操作：提交后会通知表格负责人，无法撤回</p>`:''}</li>`).join('')}</ol>
      <b class="small">留档</b><div class="shots">${o.steps.filter(s=>s[1]==='done').map((s,i)=>`<button class="shot" data-act="toast" data-msg="原型：打开第 ${i+1} 步截图（存在资料库，保留 30 天）"><span>${i+1}</span></button>`).join('')||'<span class="small muted">还没有</span>'}</div>
      <p class="small muted">办事员只在这台设备的这个浏览器配置里操作，只能访问你允许的网站；登录信息不离开设备。每次运行都记进审计，结果写进每日汇报。</p></div></div></div></div>`};
/* 每日汇报 */
PANEL_EXTRA.dreport=()=>`<div class="pad rep"><div class="pfh"><div><h2 style="margin:0">每日汇报 · 12 月 18 日</h2><p class="small muted" style="margin:2px 0 0">今天有 Bot 代办或工作操作，21:00 自动生成，先给你看，确认后再发。</p></div><span class="pill2 f-open">草稿 · 21:00 发送</span></div>
  <div class="repdoc" contenteditable="true" aria-label="汇报正文，可直接修改">
   <h3>完成</h3><ul><li>edge-pool-v2 跑到第 34 轮，mR@50 26.47（比基线 +2.48）<span class="src">实验</span></li><li>组会汇报长尾结果，收到 2 条修改意见<span class="src">日历 · 对话</span></li><li>MySQL 第 1 章考核 90%，「B+ 树索引」升到 L1<span class="src">学习</span></li></ul>
   <h3>Bot 代办</h3><ul><li>办事员填好本周台账 4 行，等你确认提交（截图 4 张）<span class="src">设备代办</span></li><li>资讯员发出今日 AI 热点 6 条（微信失败已重试）<span class="src">通道</span></li><li>档案员记下 2 条获奖 / 经历待确认<span class="src">信息库</span></li></ul>
   <h3>明天</h3><ul><li>10:00–12:00 实验室开放日值班</li><li>消融实验排进队列（GPU 2 空闲后）</li><li>补导师推荐信（奖学金 12/21 截止）</li></ul>
   <h3>需要你处理</h3><ul><li>台账提交确认 · 2 条待办待确认 · 3 条信息库待确认</li></ul></div>
  <div class="row" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><span class="small muted">发到</span>${['邮箱','飞书','自己（不外发）'].map((n,i)=>`<label class="chk"><input type="checkbox" ${i<2?'checked':''}> ${n}</label>`).join('')}<span style="margin-left:auto;display:flex;gap:6px"><button class="btn sm2" data-act="toast" data-msg="原型：按周汇总成周报">生成周报</button><button class="btn primary sm2" data-act="toast" data-msg="已发送到邮箱、飞书">现在发送</button></span></div>
  <p class="small muted">每条后面的标签是来源，点开能看到原始记录。你改过的内容会被记住，以后的汇报按你的写法来。</p></div>`;
/* 左栏 */
function dailyNav(){const pend=TODOS.filter(t=>t.pending).length+Object.values(PF).reduce((a,v)=>a+v[2].filter(r=>r[3]==='pending').length,0);
  return `<div class="sec-label"><span>今天 · 12 月 18 日</span><button data-act="mOpen" data-s="auto">自动化</button></div><div class="ltoday">
   <button data-act="dOpen" data-p="cal">${ic('cal',15)}<span>日程</span><em>${EVTS.filter(e=>e.d===DTODAY).length}</em></button>
   <button data-act="dOpen" data-p="todo">${ic('check2',15)}<span>待办</span><em>${TODOS.filter(t=>!t.done&&/今天/.test(t.due)).length}</em></button>
   <button data-act="dOpen" data-p="ops">${ic('monitor',15)}<span>设备代办</span><em class="warn">1 等你</em></button>
   <button data-act="dOpen" data-p="profile">${ic('user',15)}<span>Bot 记下的，待确认</span><em class="${pend?'warn':''}">${pend}</em></button>
   <button data-act="dOpen" data-p="dreport">${ic('send',15)}<span>每日汇报</span><em>21:00</em></button></div>
   <div class="sec-label"><span>目标</span><button data-act="dOpen" data-p="goals">全部</button></div><div class="navgoal">${GOALS.map(g=>{const p=g.ms.reduce((s,m)=>s+m.p,0)/g.ms.length;return `<button data-act="gSel" data-id="${g.id}"><span>${esc(g.title)}</span><i class="bar"><b style="width:${Math.round(p*100)}%;background:${g.color}"></b></i></button>`}).join('')}</div>`}
/* 事件 */
function parseQuick(v,day){const m=v.match(/(\d{1,2})\s*[点:：](\d{0,2})/);const pm=/下午|晚上/.test(v);let h=m?+m[1]:null;if(h!=null&&pm&&h<12)h+=12;let d=day;if(/明天/.test(v)){const x=pd(DTODAY);x.setDate(x.getDate()+1);d=D2(x.getFullYear(),x.getMonth()+1,x.getDate())}const title=v.replace(/(今天|明天)?(上午|下午|晚上)?\s*\d{1,2}\s*[点:：]\d{0,2}(分)?/,'').replace(/^提醒我/,'').trim()||v;return {d,h,title,remind:/提醒/.test(v)}}
document.addEventListener('submit',e=>{const f=e.target.closest('.qadd');if(!f)return;e.preventDefault();const inp=f.querySelector('input');const v=inp.value.trim();if(!v)return;
  if(f.dataset.day==='todo'){const q=parseQuick(v,DTODAY);TODOS.unshift({id:Date.now(),t:q.title,due:q.h!=null?(q.d===DTODAY?'今天 ':'明天 ')+q.h+':00':'今天',pri:2,src:'手动',done:false});if(q.h!=null)EVTS.push({d:q.d,t:String(q.h).padStart(2,'0')+':00',title:q.title,k:'todo',by:'me'});toast('已加待办'+(q.h!=null?'，并在日历上提醒':''))}
  else{const q=parseQuick(v,f.dataset.day);EVTS.push({d:q.d,t:q.h!=null?String(q.h).padStart(2,'0')+':00':'全天',title:q.title,k:q.remind?'remind':'todo',by:'me'});S.life.day=q.d;toast(`已加到 ${q.d.slice(5)} ${q.h!=null?q.h+':00':''}${q.remind?'，到时在你订阅的通道提醒':''}`)}
  renderMain();renderSide()});
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const L=S.life;
  switch(b.dataset.act){
   case 'dOpen':if(S.mg&&S.mg.s){S.mg.s=null;renderMgmt()}S.ws='daily';openPanel(b.dataset.p);render();break;
   case 'dView':L.view=b.dataset.v;renderMain();break;
   case 'dDay':L.day=b.dataset.d;renderMain();break;
   case 'dToday':L.day=DTODAY;renderMain();break;
   case 'dShift':{const x=pd(L.day);if(L.view==='month')x.setMonth(x.getMonth()+(+b.dataset.d));else x.setDate(x.getDate()+7*(+b.dataset.d));L.day=D2(x.getFullYear(),x.getMonth()+1,x.getDate());renderMain();break}
   case 'dSlot':{L.day=b.dataset.d;renderMain();setTimeout(()=>{const i=document.getElementById('qaIn');if(i){i.value=b.dataset.h+' 点 ';i.focus()}},20);break}
   case 'dMark':{const d=b.dataset.d;if(MARKS[d]&&MARKS[d][0]===b.dataset.n)delete MARKS[d];else MARKS[d]=[b.dataset.n,b.dataset.c];renderMain();break}
   case 'gSel':L.goal=b.dataset.id;S.ws='daily';openPanel('goals');render();break;
   case 'gAdd':toast('原型：新建终极目标：一句话目标、为什么、截止日；日程助手会建议拆成 3–5 个里程碑');break;
   case 'tTab':L.todoTab=b.dataset.t;renderMain();break;
   case 'tDone':{const t=TODOS.find(x=>x.id==b.dataset.id);t.done=!t.done;renderMain();renderSide();break}
   case 'tOk':{const t=TODOS.find(x=>x.id==b.dataset.id);t.pending=false;renderMain();renderSide();toast('已加入清单');break}
   case 'tDel':{TODOS.splice(TODOS.findIndex(x=>x.id==b.dataset.id),1);renderMain();renderSide();toast('已删除，Bot 以后会少记这类');break}
   case 'pfCat':L.pf=b.dataset.k;renderMain();break;
   case 'pfPend':{L.pf=Object.keys(PF).find(k=>PF[k][2].some(r=>r[3]==='pending'));renderMain();break}
   case 'pfOk':{const r=PF[b.dataset.k][2][+b.dataset.i];r[3]='';r[2]=r[2].replace('档案员从聊天记下','来自聊天，已确认');renderMain();renderSide();toast('已入库');break}
   case 'pfNo':{PF[b.dataset.k][2].splice(+b.dataset.i,1);renderMain();renderSide();toast('已丢弃');break}
   case 'pfGen':pfGenModal();break;case 'pfT':L.pfT=b.dataset.t;pfGenModal();break;case 'pfgClose':document.getElementById('pfgen')?.remove();break;
   case 'pfgSave':document.getElementById('pfgen')?.remove();toast('已存到资料库「申请材料」，并在协同文档中打开');break;
   case 'opSel':L.op=b.dataset.id;renderMain();break;
   case 'opMode':L.opMode=b.dataset.m;renderMain();break;
   case 'opTake':L.taken=!L.taken;renderMain();toast(L.taken?'办事员已暂停，你现在直接操作远程浏览器（操作同样记进审计）':'已交还给办事员');break;
   case 'opOk':{const o=OPS.find(x=>x.id===L.op);o.st='done';o.steps[o.steps.length-1][1]='done';renderMain();toast('已提交，结果写进今天的每日汇报');break}
   case 'opNo':toast('已停在提交前，表格内容保留；可以稍后在这里继续');break;
  }});
