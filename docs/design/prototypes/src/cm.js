/* ---------- 批注（Word / PDF 式编号批注）与就地问答弹窗 ---------- */
P.comment='<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/><path d="M8 9h8M8 13h5"/>';
S.cm=[
 {id:'c1',pid:'s-1-p2',quote:'we change only the aggregation step',text:'只改聚合这一步，和我们 edge-pool 的思路一致，相关工作里可以强调。',who:'你',time:'昨天 22:16',replies:[{who:'研究伙伴',text:'§2 也明确说不重采样数据，已记为核验 C-02。',time:'今天 09:12'}]},
 {id:'c2',pid:'fig-1',quote:'图 1',text:'第三步就是 edge-pool v2 改的地方，组会用这张图讲。',who:'你',time:'今天 10:03',replies:[]},
 {id:'c3',pid:'s-4-3-p1',quote:'costs 0.9 R@50',text:'和我们 v1 → v2 的观察一致（F-02）。',who:'你',time:'今天 10:20',replies:[]}];
S.cmEdit=null;S.cmReply=null;
function cmOrder(){const o=[];PAPER.forEach(s=>{s.paras.forEach((_,i)=>{o.push(`${s.id}-p${i+1}`);if(s.eq&&i===0)o.push('h-m2')});if(s.fig)o.push('fig-1');if(s.tab)o.push('tab-1')});return o}
function cmSorted(){const o=cmOrder();return [...S.cm].sort((a,b)=>o.indexOf(a.pid)-o.indexOf(b.pid))}
const cmNum=id=>cmSorted().findIndex(c=>c.id===id)+1;
function cmMark(html,pid){S.cm.filter(c=>c.pid===pid).forEach(c=>{const q=esc(c.quote),n=cmNum(c.id),sup=`<sup class="cmn" data-cm="${c.id}" data-act="cmFocus" data-id="${c.id}" title="批注 ${n}">${n}</sup>`;
  const i=html.indexOf(q);html=i>=0?html.slice(0,i)+`<mark class="cmk" data-cm="${c.id}">${q}</mark>`+sup+html.slice(i+q.length):html+sup});return html}
function cmCard(c){const n=cmNum(c.id),ed=S.cmEdit===c.id;
  return `<div class="cmc" id="cm-${c.id}" data-cm="${c.id}"><div class="cmh"><span class="cmb">${n}</span><b>${esc(c.who)}</b><span class="small muted">${c.time}</span>
    <span class="cmtools"><button class="iconbtn sm" data-act="cmEdit" data-id="${c.id}" aria-label="编辑批注 ${n}">${ic('pen',13)}</button><button class="iconbtn sm" data-act="cmDel" data-id="${c.id}" aria-label="删除批注 ${n}">${ic('x',13)}</button></span></div>
    ${ed?`<label class="sr-only" for="cmTa-${c.id}">批注 ${n}</label><textarea id="cmTa-${c.id}" class="cmta" rows="3" placeholder="写批注…">${esc(c.text)}</textarea><div class="cmbtn"><button class="btn sm2" data-act="cmCancel" data-id="${c.id}">取消</button><button class="btn primary sm2" data-act="cmSave" data-id="${c.id}">保存</button></div>`
      :`<p class="cmt">${esc(c.text)}</p>`}
    ${c.replies.map(r=>`<div class="cmr"><b>${esc(r.who)}</b> <span class="small muted">${r.time}</span><p>${esc(r.text)}</p></div>`).join('')}
    ${S.cmReply===c.id?`<form class="cmrf" data-cmreply="${c.id}"><label class="sr-only" for="cmRp-${c.id}">回复</label><input id="cmRp-${c.id}" class="field" placeholder="回复，或 @研究伙伴 请它回答"><button class="btn sm2" type="submit">回复</button></form>`:ed?'':`<button class="link cmrb" data-act="cmReplyOpen" data-id="${c.id}">回复</button>`}</div>`}
function cmSide(pid){const cs=cmSorted().filter(c=>c.pid===pid);return cs.length?`<aside class="cmside" aria-label="批注">${cs.map(cmCard).join('')}</aside>`:''}
function cmFigBadges(pid){return cmSorted().filter(c=>c.pid===pid).map(c=>`<button class="figcm" data-cm="${c.id}" data-act="cmFocus" data-id="${c.id}" aria-label="批注 ${cmNum(c.id)}">${cmNum(c.id)}</button>`).join('')}
const _pf=pipeFig,_tb=tabBlock,_eq=eqBlock;
const figWrap=(h,pid)=>{const i=h.lastIndexOf('</');return h.replace(/(<figure class="pfig" id="[^"]+">|<div class="peq[^>]*>)/,`$1<span class="figbadges">${cmFigBadges(pid)}</span><button class="figcmadd" data-act="cmAddFig" data-pid="${pid}">${ic('comment',14)}批注</button>`).slice(0,i+0)+cmSide(pid)+h.slice(i)};
pipeFig=()=>{const h=_pf();return figWrap(h,'fig-1')};
tabBlock=()=>{const h=_tb();return figWrap(h,'tab-1')};
function notesSide(){const cs=cmSorted();return (cs.length?cs.map(c=>`<button class="nitem" data-act="cmFocus" data-id="${c.id}" style="text-align:left;width:100%"><span style="display:flex;gap:6px;align-items:center"><span class="cmb">${cmNum(c.id)}</span><span class="nq" style="margin:0;flex:1">${esc(c.quote)}</span></span><span>${esc(c.text)}</span><span class="small muted">${esc(c.who)} · ${c.time}${c.replies.length?` · ${c.replies.length} 条回复`:''}</span></button>`).join(''):'<p class="small muted" style="margin:8px">还没有批注。选中文字或在图表上点「批注」。</p>')
  +(S.hlNotes.length?`<div class="kbh" style="padding:12px 4px 4px">${ic('mark',13)}高亮<span class="num">${S.hlNotes.length}</span></div>`+S.hlNotes.map(n=>`<button class="nitem" data-act="rdJump" data-to="${n.at}" style="text-align:left;width:100%"><span class="nq">${esc(n.quote)}</span><span class="small muted">${n.time}</span></button>`).join(''):'')}
function addCm(pid,quote,text){const id=uid();S.cm.push({id,pid,quote:quote.slice(0,120),text:text||'',who:'你',time:'刚刚',replies:[]});S.cmEdit=text?null:id;S.rd.side=true;S.rd.stab='notes';renderMain();
  setTimeout(()=>{rdJump('cm-'+id);const ta=document.getElementById('cmTa-'+id);if(ta)ta.focus()},30);return id}
/* 就地问答弹窗 */
let ans=null;
const BOTN={rp:'研究伙伴',ex:'实验员',cd:'代码助手',xm:'小墨'};
function answerFor(q,bot){const t=q.toLowerCase();
  if(bot==='ex')return ['对照我们的实验：edge-pool-v2 第 34 轮尾部 mR@50 14.14，比基线高 4.43；去掉残差的 v1 常见谓词掉 0.9，和这里的说法一致。',['var:edge-pool/v2','find:F-02']];
  if(bot==='cd')return ['在我们的代码里对应 models/gnn.py 的 message()：先算 g = sigmoid(gate(e_ij))，再 g * m + res_scale * m。',['file:models/gnn.py','var:edge-pool/v2']];
  if(t.includes('图 1')||t.includes('pipeline'))return ['这张图是整体流程：点云 → 物体与边嵌入 → 若干层门控消息传递 → 分类。论文唯一的改动在第三步：消息乘以由边特征算出的门控，再加残差。',['key:h-m1','key:h-m3']];
  if(t.includes('gate')||t.includes('门控')||t.includes('aggregation'))return ['意思是只改「怎么合并邻居消息」：每条边先算一个和消息同维的门控向量，按通道缩放消息。罕见关系因此不会被常见关系的消息盖过，不需要重采样数据。',['key:h-c1','key:h-k2']];
  return ['这句在说：罕见关系不是模型看不到，而是在聚合时被高频关系的消息淹没。作者因此只改聚合方式，用边特征给每条消息加权。依据见 §1 ¶1 和 §4.3。',['key:h-k1','key:h-o3']]}
function openAnswer(rect,quote,pid){ans={rect,quote,pid,bot:'rp',qa:[{q:'这里是什么意思？',a:null,src:[]}]};renderAns();setTimeout(()=>fillAns(),450)}
function fillAns(){if(!ans)return;const last=ans.qa[ans.qa.length-1];if(last.a)return;const [a,src]=answerFor(ans.quote+' '+last.q,ans.bot);last.a=a;last.src=src;renderAns()}
function renderAns(){let d=document.getElementById('askans');if(!ans){d&&d.remove();return}
  if(!d){d=document.createElement('div');d.id='askans';d.setAttribute('role','dialog');d.setAttribute('aria-label','问答');document.body.appendChild(d)}
  const q=ans.quote.length>160?ans.quote.slice(0,160)+'…':ans.quote;
  d.innerHTML=`<div class="ansh"><span class="small muted">问</span><label class="sr-only" for="ansBot">回答者</label><select id="ansBot" class="ansbot">${Object.entries(BOTN).map(([k,n])=>`<option value="${k}" ${ans.bot===k?'selected':''}>${n}</option>`).join('')}</select>
      <span class="small muted" style="flex:1">只在这里回答，不写进对话</span><button class="iconbtn sm" data-act="ansClose" aria-label="关闭">${ic('x',14)}</button></div>
    <blockquote class="ansq">${esc(q)}</blockquote>
    <div class="ansb">${ans.qa.map(x=>`<div class="mine" style="align-self:flex-end">${esc(x.q)}</div>${x.a?`<div class="ansa"><p>${esc(x.a)}</p><div class="lks">${x.src.map(k=>lk(k)).join('')}</div></div>`:`<div class="ansa muted"><span class="dotpulse"></span> ${BOTN[ans.bot]}正在看这段…</div>`}`).join('')}</div>
    <form class="ansf" id="ansForm"><label class="sr-only" for="ansIn">追问</label><input id="ansIn" class="field" placeholder="追问…" autocomplete="off"><button class="send" type="submit" aria-label="追问">${ic('up',15,2)}</button></form>
    <div class="ansact"><button class="btn sm2" data-act="ansToCm">${ic('comment',14)}存为批注</button><button class="btn sm2" data-act="ansToCard">${ic('cards',14)}做成卡片</button><button class="btn sm2" data-act="ansToChat">${ic('chat',14)}发到对话…</button></div>`;
  const w=Math.min(400,innerWidth-16);d.style.width=w+'px';const h=d.offsetHeight,r=ans.rect;
  d.style.left=Math.max(8,Math.min(innerWidth-w-8,r.left))+'px';d.style.top=(r.bottom+8+h<innerHeight?r.bottom+8:Math.max(8,r.top-h-8))+'px';
  const b=d.querySelector('.ansb');b.scrollTop=b.scrollHeight}
function openAnswerFrom(b){const pid=b.dataset.pid||b.dataset.para||b.dataset.fig||(b.dataset.key&&document.getElementById(b.dataset.key)?.closest('.pp')?.id)||'';
  openAnswer(b.getBoundingClientRect(),quoteOf(b),pid);document.getElementById('selpop')?.remove()}
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;
  switch(b.dataset.act){
    case 'cmFocus':{const id=b.dataset.id;if(b.closest('.slist'));setTimeout(()=>{const card=document.getElementById('cm-'+id);rdJump(card&&card.offsetParent?'cm-'+id:id)},0);break}
    case 'cmEdit':S.cmEdit=b.dataset.id;renderMain();setTimeout(()=>document.getElementById('cmTa-'+b.dataset.id)?.focus(),20);break;
    case 'cmCancel':{const c=S.cm.find(x=>x.id===b.dataset.id);S.cmEdit=null;if(c&&!c.text)S.cm=S.cm.filter(x=>x!==c);renderMain();break}
    case 'cmSave':{const c=S.cm.find(x=>x.id===b.dataset.id);c.text=document.getElementById('cmTa-'+c.id).value.trim()||'（空批注）';S.cmEdit=null;renderMain();toast('批注 '+cmNum(c.id)+' 已保存');break}
    case 'cmDel':{const n=cmNum(b.dataset.id);S.cm=S.cm.filter(x=>x.id!==b.dataset.id);renderMain();toast('已删除批注 '+n+'，其余批注已重新编号');break}
    case 'cmReplyOpen':S.cmReply=b.dataset.id;renderMain();setTimeout(()=>document.getElementById('cmRp-'+b.dataset.id)?.focus(),20);break;
    case 'cmAddFig':{const f=FIGS.find(x=>x.id===b.dataset.pid);addCm(b.dataset.pid,f?f.n:'图表','');break}
    case 'selCm':{const p=document.getElementById('selpop');const t=String(getSelection()).trim();p&&p.remove();addCm(b.dataset.pid,t,'');break}
    case 'ansClose':ans=null;renderAns();break;
    case 'ansToCm':{if(!ans)return;const last=[...ans.qa].reverse().find(x=>x.a);const pid=ans.pid||'s-abs-p1';const id=addCm(pid,ans.quote.split(/\s+/).slice(0,6).join(' '),(last?BOTN[ans.bot]+'：'+last.a:''));ans=null;renderAns();toast('已存为批注 '+cmNum(id));break}
    case 'ansToCard':toast('已从这次问答生成复习卡草稿（学习 › 待确认）');break;
    case 'ansToChat':{if(!ans)return;const r=document.getElementById('askans').getBoundingClientRect();openAsk(r.left,r.bottom-200,ans.quote,'段');break}
  }});
document.addEventListener('change',e=>{if(e.target.id==='ansBot'&&ans){ans.bot=e.target.value;ans.qa.push({q:'换'+BOTN[ans.bot]+'来回答',a:null,src:[]});renderAns();setTimeout(fillAns,450)}});
document.addEventListener('submit',e=>{
  if(e.target.id==='ansForm'){e.preventDefault();const v=document.getElementById('ansIn').value.trim();if(!v||!ans)return;ans.qa.push({q:v,a:null,src:[]});renderAns();setTimeout(fillAns,450);return}
  const rid=e.target.dataset&&e.target.dataset.cmreply;if(rid){e.preventDefault();const c=S.cm.find(x=>x.id===rid);const v=document.getElementById('cmRp-'+rid).value.trim();if(v){c.replies.push({who:'你',text:v,time:'刚刚'});if(/@研究伙伴/.test(v))setTimeout(()=>{c.replies.push({who:'研究伙伴',text:'（原型）收到，会在这里回复并附上原文锚点。',time:'刚刚'});renderMain()},500)}S.cmReply=null;renderMain()}});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&ans&&!document.getElementById('askpop')){ans=null;renderAns()}});
document.addEventListener('mouseover',e=>{const el=e.target.closest&&e.target.closest('[data-cm]');document.querySelectorAll('[data-cm].on').forEach(x=>{if(!el||x.dataset.cm!==el.dataset.cm)x.classList.remove('on')});if(el)document.querySelectorAll(`[data-cm="${el.dataset.cm}"]`).forEach(x=>x.classList.add('on'))});
/* 选区操作条：问 / 批注 / 高亮 / 做成复习卡 */
document.addEventListener('mouseup',e=>{if(!e.target.closest('.paper2'))return;setTimeout(()=>{const p=document.getElementById('selpop');if(!p)return;const sel=getSelection();if(!sel.rangeCount)return;
  const node=sel.anchorNode&&(sel.anchorNode.nodeType===1?sel.anchorNode:sel.anchorNode.parentElement);const blk=node&&node.closest('.pp,.pfig,.peq');const pid=blk?blk.id:'';const t=String(sel).trim();
  p.innerHTML=`<button class="primary" data-act="askPick" data-q="${esc(t)}" data-pid="${pid}">${ic('ask',14)}问</button><button data-act="selCm" data-pid="${pid}">${ic('comment',14)}批注</button><button data-act="selHl">高亮</button><button data-act="toast" data-msg="已生成复习卡草稿，放进「3D 场景图基础」">做成复习卡</button>`},0)});
