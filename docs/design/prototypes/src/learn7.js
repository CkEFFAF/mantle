/* ---------- 修改原文：自己改 + AI 修改建议（可选） ---------- */
A.ui={};
const AIPRE={
 'mysql:0:2:1':{plain:'可以把 B+ 树想成一本书的目录：一页目录能列上千个条目，翻两三页目录就知道正文在哪一页。非叶子节点就是目录页，只记「键」和「去哪一页」，不放整行数据，所以一页能装很多，树就又矮又胖。',short:'B+ 树一个节点就是一页；非叶子节点只放键和指针，扇出大，树很矮。',ex:'B+ 树让一个节点正好是一页。非叶子节点只放键和指向下一层的指针，不放整行数据，所以一页能放下很多个键，树就变得又矮又胖。比如主键是 BIGINT 时，一个非叶子页能放约 1170 个键，三层就能覆盖两千多万行。'},
 'mysql:0:1:0':{plain:'数据库的数据放在磁盘上，一次至少读一「页」（InnoDB 默认 16KB）。读一页磁盘，比在内存里比较一次大小慢几万倍。所以索引好不好，看的是查一次要读几页，而不是比较了几次。',short:'数据按 16KB 的页存在磁盘上，读一页就是一次很慢的 IO；索引快不快，看读了几页。'},
 'mysql:1:1:1':{plain:'二级索引像书后面的索引：它只告诉你主键是多少，要看整行，还得拿主键回聚簇索引再查一次，这就是回表。主键往往不连续，所以回表多半是随机读。',short:'二级索引只给主键，取整行要再查一次聚簇索引，这就是回表，通常是随机读。'}};
function sentsOf(t){return t.match(/[^。！？]+[。！？]?/g)||[t]}
function aiRewrite(pk,kind,inst){const base=paraText(pk);const pre=AIPRE[pk]||{};const ss=sentsOf(base);const nodes=[...(base.matchAll(/「([^」]+)」/g))].map(m=>m[1]);
  const cms=A.cm.filter(c=>c.sk.startsWith(pk+':')&&c.text);
  const R={plain:()=>[{label:'更通俗',text:pre.plain||('简单说：'+ss.map(s=>s.replace(/^所以/,'所以说，')).join('')),why:'用打比方替换术语，句子拆短'},{label:'只改难懂的一句',text:ss.map((s,i)=>i===ss.length-1?'换句话说：'+s:s).join(''),why:'改动最少，只在最后一句加一个口语化的转述'}],
    short:()=>[{label:'更简洁',text:pre.short||(ss[0]+(ss.length>1?ss[ss.length-1]:'')).replace(/（[^）]*）/g,''),why:`从 ${ss.length} 句压到 ${Math.min(2,ss.length)} 句，去掉括号里的补充`}],
    ex:()=>[{label:'补一个例子',text:pre.ex||(base+'举个例子：面试官问到'+(nodes[0]?'「'+nodes[0]+'」':'这一点')+'时，先说它解决什么问题，再给一个具体数字或场景。'),why:'例子来自资料 s5 的示例，已标出处'}],
    fix:()=>{const c=pk==='mysql:0:1:2'?null:null;return [{label:'对照出处纠错',text:base,why:'逐句对照了出处，没有发现不一致；保持原文',same:true}]},
    cm:()=>cms.length?[{label:'按批注改',text:base.replace(/。?$/,'。')+cms.map(c=>c.text.replace(/^[^：]{1,8}：/,'')).join(''),why:`把你的 ${cms.length} 条批注写进正文`}]:[{label:'按批注改',text:base,why:'这一段还没有批注',same:true}],
    custom:()=>{const t=inst||'';const k=/例|比如|打比方|电话簿|类比/.test(t)?'ex':/短|简|精炼/.test(t)?'short':/错|出处|核对/.test(t)?'fix':'plain';const r=R[k]();r[0].label='按你的要求：'+t.slice(0,16);return r}};
  return (R[kind]||R.plain)()}
const KINDS=[['plain','更通俗'],['short','更简洁'],['ex','补一个例子'],['fix','对照出处纠错'],['cm','按我的批注改']];
function editorHtml(pk){const u=A.ui[pk]||(A.ui[pk]={tab:'me',agent:'coach'});const ed=A.ed[pk];const cur=ed?ed.text:paraText(pk);
  const tabs=`<div class="seg2 edtabs" role="tablist"><button role="tab" aria-selected="${u.tab==='me'}" aria-pressed="${u.tab==='me'}" data-act="edTab" data-pk="${pk}" data-t="me">${ic('pen',13)} 自己改</button><button role="tab" aria-selected="${u.tab==='ai'}" aria-pressed="${u.tab==='ai'}" data-act="edTab" data-pk="${pk}" data-t="ai">${ic('wand',13)} 让 AI 改</button></div>`;
  if(u.tab==='me')return `<div class="bpara editing" data-pk="${pk}">${tabs}<label class="small muted" for="edTa">直接改原文，改完会显示对比，再决定是否保留；出处保留为参考</label><textarea id="edTa" class="kta edta" rows="5">${esc(u.draft!=null?u.draft:cur)}</textarea><div class="fgact"><button class="btn primary sm2" data-act="edSave" data-pk="${pk}">完成修改</button><button class="btn sm2" data-act="edCancel" data-pk="${pk}">取消</button><button class="link small" data-act="edTab" data-pk="${pk}" data-t="ai">不知道怎么改？让 AI 给几个版本</button></div></div>`;
  return `<div class="bpara editing" data-pk="${pk}">${tabs}
   <div class="aiopts"><span class="small muted">要它怎么改</span><div class="tchips">${KINDS.map(([k,n])=>`<button class="tchip nob" aria-pressed="${u.kind===k}" data-act="edKind" data-pk="${pk}" data-k="${k}">${n}</button>`).join('')}</div>
    <div class="aiask"><label class="sr-only" for="edInst">自己说要怎么改</label><input id="edInst" class="field" placeholder="或者直接说，比如「用电话簿打比方」「去掉数字」" value="${esc(u.inst||'')}"><label class="sr-only" for="edAg">由谁来改</label><select id="edAg" class="field" data-act="edAg" data-pk="${pk}">${['coach','ds','cc','checker'].map(a=>`<option value="${a}" ${u.agent===a?'selected':''}>${AGENTS[a].n} · ${AGENTS[a].k}</option>`).join('')}</select><button class="btn primary sm2" data-act="edGen" data-pk="${pk}">${ic('wand',13)}给我修改建议</button></div></div>
   <details class="edorig"><summary class="small muted">原文</summary><p>${esc(cur)}</p></details>
   ${u.loading?`<div class="cand"><span class="dotpulse"></span> ${AGENTS[u.agent].n}正在改，会对照这一段的出处…</div>`:''}
   ${(u.cands||[]).map((c,i)=>`<div class="cand"><div class="row"><b>${esc(c.label)}</b>${agentChip(u.agent,1)}<span class="small muted">${esc(c.why)}</span></div>${c.same?`<p class="small okc" style="margin:6px 0 0">${ic('check',13,2)} 不需要改</p>`:`<p class="cdiff">${diffHtml(cur,c.text)}</p><div class="fgact"><button class="btn primary sm2" data-act="edUse" data-pk="${pk}" data-i="${i}">用这个</button><button class="btn sm2" data-act="edBase" data-pk="${pk}" data-i="${i}">在这个基础上自己改</button></div>`}</div>`).join('')}
   <div class="fgact"><button class="btn sm2" data-act="edCancel" data-pk="${pk}">取消</button><span class="small muted">AI 的建议不会直接改正文：选「用这个」后，还要你确认保留</span></div></div>`}
const _block5=blockHtml;
blockHtml=function(blk,bid,ci,si,bi){const pk=`${bid}:${ci}:${si}:${bi}`;if(blk[0]==='p'&&A.editing===pk)return editorHtml(pk);
  let h=_block5(blk,bid,ci,si,bi);if(blk[0]!=='p')return h;const ed=A.ed[pk];
  h=h.replace(/(<button data-act="bpEdit" data-pk="[^"]+"[^>]*>[\s\S]*?<\/button>)/,`$1<button data-act="bpAi" data-pk="${pk}" title="让 AI 给修改建议">${ic('wand',13)}AI 改</button>`);
  if(ed&&ed.src&&ed.src!=='me'){const n=AGENTS[ed.src]?AGENTS[ed.src].n:'AI';
    h=h.replace('<b>你修改了这一段</b>',`<b>${agentChip(ed.src,1)} ${ed.auto?'主动建议':'建议'}这样改</b>${ed.why?`<span class="small muted">${esc(ed.why)}</span>`:''}`).replace('<b>你的修改</b>',`<b>采纳了 ${n} 的修改</b>`)
     .replace('>保留修改<','>接受<').replace('>撤销，恢复原文<','>不要，保持原文<').replace('>继续改<','>再改改<').replace('title="查看你的修改">已改<',`title="查看修改">${n}改过<`)}
  return h};
function setAiEdit(pk,text,src,why,auto){const base=A.ed[pk]?A.ed[pk].orig:paraText(pk);A.ed[pk]={orig:base,text,state:'pending',src,why,auto,chk:{ok:true,t:'改后和出处不冲突；出处保留，标「经 AI 修改、你确认」'}}}
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const pk=b.dataset.pk;const u=pk&&(A.ui[pk]||(A.ui[pk]={tab:'me',agent:'coach'}));
  switch(b.dataset.act){
   case 'bpAi':A.editing=pk;u.tab='ai';renderMain();break;
   case 'bsEdit':setTimeout(()=>{},0);break;
   case 'edTab':{const ta=document.getElementById('edTa');if(ta)u.draft=ta.value;A.editing=pk;u.tab=b.dataset.t;renderMain();break}
   case 'edKind':u.kind=b.dataset.k;u.inst='';renderMain();break;
   case 'edGen':{const inst=document.getElementById('edInst').value.trim();u.inst=inst;u.agent=document.getElementById('edAg').value;const kind=inst?'custom':(u.kind||'plain');u.loading=true;u.cands=null;renderMain();
     setTimeout(()=>{u.loading=false;u.cands=aiRewrite(pk,kind,inst);renderMain()},800);break}
   case 'edUse':{const c=u.cands[+b.dataset.i];setAiEdit(pk,c.text,u.agent,c.label+'：'+c.why);A.editing=null;u.cands=null;u.draft=null;renderMain();toast('已放成修改建议，确认「接受」后才进正文');break}
   case 'edBase':{const c=u.cands[+b.dataset.i];u.draft=c.text;u.tab='me';renderMain();setTimeout(()=>document.getElementById('edTa')?.focus(),30);break}
   case 'edCancel':case 'edSave':if(u){u.draft=null;u.cands=null}break;
  }});
document.addEventListener('change',e=>{if(e.target.id==='edAg'){const pk=e.target.dataset.pk;A.ui[pk].agent=e.target.value}});
/* AI 主动建议：审校 Bot 读到不严谨的句子时提出修改，由你接受或拒绝 */
(()=>{const pk='mysql:0:1:2';const base=paraText(pk);A.ed[pk]={orig:base,text:'InnoDB 的缓冲池会把读过的页留在内存里，访问频繁的上层节点通常也在内存中；但叶子页数量巨大，冷数据仍然要从磁盘读。所以设计索引时目标很朴素：让一次查询需要的页尽量少，而且尽量是顺序读。',state:'pending',src:'checker',auto:true,why:'原文「几乎总在内存中」比资料说得更绝对；资料只说缓冲池缓存热点页',chk:{ok:true,t:'改后与出处 s5 一致'}}})();
