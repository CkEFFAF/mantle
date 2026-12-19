/* ---------- 知识网 2：力导向交互图 ---------- */
const G2S={};
function g2(){const key=(S.g2scope==='all'?'all':S.lc);if(!G2S[key])G2S[key]={pos:{},view:null,types:new Set(LT),showTodo:false,mode:null,pathA:null,path:null,hidden:new Set(),focus:null,grow:null,layout:'force',alpha:1,linkForm:null,edgeSel:null};return G2S[key]}
const BOOKC=()=>Object.fromEntries(BOOKS.map(b=>[b.course,b.color]));
function gdata(){const all=S.g2scope==='all';const cids=all?Object.keys(COURSES):[S.lc];const prev=S.lc;const N={},L=[],seen=new Set();
  cids.forEach(cid=>{S.lc=cid;const c=COURSES[cid],k=km();
    c.known.forEach(([id,n])=>{if(!N[id])N[id]={id,n,st:k.unknown.includes(id)?'unk':'old',cid:'_known',def:'你已经懂的'}});
    c.trunk.forEach(([id,n,d])=>{if(!N[id]||N[id].st==='todo')N[id]={id,n,def:d,cid,st:k.joined.includes(id)?'joined':k.trunkSet||cid!==prev?'trunk':'todo',trunk:true}});
    c.more.forEach(([id,n])=>{if(!N[id])N[id]={id,n,cid,def:'',st:k.joined.includes(id)?'joined':'todo'}});
    k.joined.forEach(id=>{if(N[id]&&N[id].st!=='old'&&N[id].st!=='unk')N[id].st='joined'});
    k.broken.forEach(id=>{if(N[id])N[id].broken=true});
    Object.values(N).forEach(n=>{if(n.cid===cid&&n.st==='joined')n.lv=mastery(n.id).lv});
    k.links.forEach((l,i)=>{const key=l.a+'|'+l.b+'|'+l.t;if(seen.has(key))return;seen.add(key);L.push({...l,cid,li:i})})});
  S.lc=prev;
  L.forEach(l=>{[l.a,l.b].forEach(id=>{if(N[id]&&N[id].st==='todo')N[id].st='joined'})});
  Object.values(N).forEach(n=>{n.deg=L.filter(l=>l.a===n.id||l.b===n.id).length;if(n.st==='joined'&&!n.deg)n.iso=true});
  return {N,L}}
function gvisible(D){const G=g2(),k=km(),x=kx();let ids=Object.keys(D.N).filter(id=>!G.hidden.has(id)&&(G.showTodo||D.N[id].st!=='todo'));
  let E=D.L.filter(l=>G.types.has(l.t)&&ids.includes(l.a)&&ids.includes(l.b));
  if(k.filter==='mine')E=E.filter(l=>l.mine||l.s==='ok');
  if(k.filter==='trunk')ids=ids.filter(id=>D.N[id].trunk||D.N[id].st==='old');
  const fc=G.focus||((k.filter==='focus'||x.local)&&k.sel);
  if(fc&&D.N[fc]){const nb=new Set([fc]);for(let h=0;h<2;h++)[...nb].forEach(id=>E.forEach(l=>{if(l.a===id)nb.add(l.b);if(l.b===id)nb.add(l.a)}));ids=ids.filter(id=>nb.has(id))}
  E=E.filter(l=>ids.includes(l.a)&&ids.includes(l.b));return {ids,E}}
const nodeR=n=>(n.st==='old'||n.st==='unk'?9:n.st==='todo'?6:11)+Math.min(n.deg,5)*2;
function hash(s){let h=0;for(const ch of s)h=(h*31+ch.charCodeAt(0))|0;return h}
function g2seed(D,ids){const G=g2();ids.forEach(id=>{if(G.pos[id])return;const n=D.N[id];const h=hash(id);const left=n.st==='old'||n.st==='unk';G.pos[id]={x:(left?-220:140)+(h%120),y:((h>>3)%300)-150,vx:0,vy:0}})}
function g2targets(D,ids,E){const G=g2();if(G.layout==='force')return null;const T={};
  if(G.layout==='layer'){const dep={};ids.forEach(id=>dep[id]=(D.N[id].st==='old'||D.N[id].st==='unk')?0:1);for(let it=0;it<8;it++)E.forEach(l=>{if(['前置','因果','组成'].includes(l.t)&&dep[l.b]<=dep[l.a])dep[l.b]=dep[l.a]+1});
    const cols={};ids.forEach(id=>{(cols[dep[id]]=cols[dep[id]]||[]).push(id)});Object.entries(cols).forEach(([d,arr])=>arr.forEach((id,i)=>T[id]={x:-260+d*170,y:(i-(arr.length-1)/2)*64}))}
  if(G.layout==='chapter'){const cs=CONTENT[(BOOKS.find(b=>b.course===S.lc)||{}).id]||[];const col=id=>{if(D.N[id].st==='old'||D.N[id].st==='unk')return 0;const i=cs.findIndex(c=>c.nodes.includes(id));return i<0?cs.length+1:i+1};
    const cols={};ids.forEach(id=>{(cols[col(id)]=cols[col(id)]||[]).push(id)});Object.entries(cols).forEach(([d,arr])=>arr.forEach((id,i)=>T[id]={x:-300+d*150,y:(i-(arr.length-1)/2)*60}))}
  return T}
function g2step(D,ids,E){const G=g2(),P=G.pos;const T=g2targets(D,ids,E);const a=G.alpha;
  for(let i=0;i<ids.length;i++){const p=P[ids[i]];if(T){const t=T[ids[i]];p.vx+=(t.x-p.x)*.08*a;p.vy+=(t.y-p.y)*.08*a;continue}
    for(let j=i+1;j<ids.length;j++){const q=P[ids[j]];let dx=p.x-q.x,dy=p.y-q.y,d2=dx*dx+dy*dy||1;const d=Math.sqrt(d2);const min=nodeR(D.N[ids[i]])+nodeR(D.N[ids[j]])+38;let f=2600/d2;if(d<min)f+=(min-d)*.08;dx/=d;dy/=d;p.vx+=dx*f*a;p.vy+=dy*f*a;q.vx-=dx*f*a;q.vy-=dy*f*a}
    const n=D.N[ids[i]];const old=n.st==='old'||n.st==='unk';const ax=old?-230:n.st==='todo'?280:140;p.vx+=(ax-p.x)*(old?.03:.01)*a;p.vy+=(0-p.y)*.012*a}
  if(!T)E.forEach(l=>{const p=P[l.a],q=P[l.b];const dx=q.x-p.x,dy=q.y-p.y,d=Math.hypot(dx,dy)||1;const f=(d-120)*.035*a;p.vx+=dx/d*f;p.vy+=dy/d*f;q.vx-=dx/d*f;q.vy-=dy/d*f});
  ids.forEach(id=>{const p=P[id];if(p.fx!=null){p.x=p.fx;p.y=p.fy;p.vx=p.vy=0;return}p.vx*=.82;p.vy*=.82;p.x+=Math.max(-30,Math.min(30,p.vx));p.y+=Math.max(-30,Math.min(30,p.vy))});G.alpha=Math.max(0,a*.985)}
function edgePath(P,l,D,idx){const p=P[l.a],q=P[l.b];if(!p||!q)return '';const dx=q.x-p.x,dy=q.y-p.y,d=Math.hypot(dx,dy)||1;const ux=dx/d,uy=dy/d;const rs=nodeR(D.N[l.a])+2,rt=nodeR(D.N[l.b])+7;const bend=(idx%2?1:-1)*Math.min(26,d*.12);
  const x1=p.x+ux*rs,y1=p.y+uy*rs,x2=q.x-ux*rt,y2=q.y-uy*rt,cx=(x1+x2)/2-uy*bend,cy=(y1+y2)/2+ux*bend;return {d:`M${x1.toFixed(1)} ${y1.toFixed(1)} Q${cx.toFixed(1)} ${cy.toFixed(1)} ${x2.toFixed(1)} ${y2.toFixed(1)}`,mx:(x1+2*cx+x2)/4,my:(y1+2*cy+y2)/4}}
function hull(pts){if(pts.length<3)return pts;pts=[...pts].sort((a,b)=>a[0]-b[0]||a[1]-b[1]);const cr=(o,a,b)=>(a[0]-o[0])*(b[1]-o[1])-(a[1]-o[1])*(b[0]-o[0]);const lo=[],up=[];for(const p of pts){while(lo.length>=2&&cr(lo[lo.length-2],lo[lo.length-1],p)<=0)lo.pop();lo.push(p)}for(const p of [...pts].reverse()){while(up.length>=2&&cr(up[up.length-2],up[up.length-1],p)<=0)up.pop();up.push(p)}return lo.slice(0,-1).concat(up.slice(0,-1))}
function hullsSvg(D,ids){const G=g2(),P=G.pos;const groups={};ids.forEach(id=>{const n=D.N[id];const g=n.st==='old'||n.st==='unk'?'_known':S.g2scope==='all'?n.cid:null;if(g)(groups[g]=groups[g]||[]).push([P[id].x,P[id].y])});const bc=BOOKC();
  return Object.entries(groups).map(([g,pts])=>{const h=hull(pts);const col=g==='_known'?'var(--gray-soft)':`color-mix(in srgb,${bc[g]||'var(--accent)'} 16%,transparent)`;const top=h.reduce((m,p)=>p[1]<m[1]?p:m,h[0]);
    return `<g class="hull" data-g="${g}"><polygon points="${h.map(p=>p.join(',')).join(' ')}" style="fill:${col};stroke:${col}"/><text x="${top[0]}" y="${top[1]-34}" text-anchor="middle" class="hl2">${g==='_known'?'你已经懂的':esc(COURSES[g].title)}</text></g>`}).join('')}
const TYI=t=>LT.indexOf(t);
function g2html(){const D=gdata(),{ids,E}=gvisible(D);g2seed(D,ids);const G=g2(),P=G.pos,k=km(),x=kx();
  if(matchMedia('(prefers-reduced-motion: reduce)').matches&&G.alpha>0.05){for(let i=0;i<260;i++)g2step(D,ids,E);G.alpha=0}
  if(!G.view)G.view={x:0,y:0,k:1,fit:true};
  const q=(x.q||'').trim().toLowerCase();const path=G.path||[];const onPath=(a,b)=>{for(let i=0;i<path.length-1;i++)if((path[i]===a&&path[i+1]===b)||(path[i]===b&&path[i+1]===a))return true;return false};
  const grow=G.grow;const ord=grow?grow.order:null;
  const es=E.map((l,i)=>{const ep=edgePath(P,l,D,i);return `<g class="ge${l.s==='pending'?' pend':''}${onPath(l.a,l.b)?' onpath':''}${l.mine?' mine':''}" data-a="${l.a}" data-b="${l.b}" data-i="${i}" style="--ec:var(${LTC[l.t]})"><path class="eh" d="${ep.d}"/><path class="ev" d="${ep.d}" marker-end="url(#ar${TYI(l.t)})"/><text class="el" x="${ep.mx}" y="${ep.my}">${l.t}</text></g>`}).join('');
  const bc=BOOKC();
  const ns=ids.map(id=>{const n=D.N[id],p=P[id],r=nodeR(n);const sel=k.sel===id;const hit=q&&n.n.toLowerCase().includes(q);
    const cls=`gn st-${n.st}${n.iso?' iso':''}${n.broken?' broken':''}${sel?' sel':''}${p.fx!=null?' pinned':''}${hit?' hitq':''}${q&&!hit?' dimq':''}${path.includes(id)?' onpath':''}${G.pathA===id?' patha':''}${ord&&ord.indexOf(id)>=grow.i?' gh':''}`;
    const fill=S.g2scope==='all'&&n.st!=='old'&&n.st!=='unk'&&bc[n.cid]?`style="--nc:${bc[n.cid]}"`:'';
    return `<g class="${cls}" data-id="${id}" transform="translate(${p.x.toFixed(1)},${p.y.toFixed(1)})" tabindex="0" role="button" aria-label="${esc(n.n)}，${{old:'你已懂',unk:'不太懂',joined:n.iso?'孤立':'已接入',trunk:'主干，未学',todo:'待学'}[n.st]}" ${fill}>
      <circle class="halo" r="${r+7}"/><circle class="body" r="${r}"/>${n.lv!=null?`<circle class="ring" r="${r+3.5}" pathLength="4" stroke-dasharray="${n.lv} 4" transform="rotate(-90)"/>`:''}${n.iso?`<text class="badge" y="4">!</text>`:''}${p.fx!=null?`<circle class="pinmark" cx="${r*.75}" cy="${-r*.75}" r="3"/>`:''}
      <text class="lb" y="${r+15}">${esc(n.n)}</text></g>`}).join('');
  const lf=G.linkForm;const es2=G.edgeSel!=null?E[G.edgeSel]:null;
  const isoN=ids.filter(id=>D.N[id].iso).length;
  return `<div class="kpan"><div class="kg2${G.mode?' m-'+G.mode:''}" id="kg2">
   <div class="kg2bar">
    <div class="seg2" role="group" aria-label="范围">${[['book','本书'],['all','全部学习']].map(([v,n])=>`<button aria-pressed="${(S.g2scope||'book')===v}" data-act="g2Scope" data-v="${v}">${n}</button>`).join('')}</div>
    <label class="g2sel"><span class="sr-only">布局</span><select data-act="g2Layout">${[['force','力导向'],['layer','按前置分层'],['chapter','按章节']].map(([v,n])=>`<option value="${v}" ${G.layout===v?'selected':''}>${n}</option>`).join('')}</select></label>
    <span class="g2types" role="group" aria-label="联系类型">${LT.map(t=>`<button class="tchip" style="--ec:var(${LTC[t]})" aria-pressed="${G.types.has(t)}" data-act="g2Type" data-t="${t}">${t}</button>`).join('')}</span>
    <span class="g2r"><button class="tool" data-act="g2Todo" aria-pressed="${G.showTodo}">待学的点</button><button class="tool" data-act="g2Mode" data-m="link" aria-pressed="${G.mode==='link'}">${ic('link2',14)}连线</button><button class="tool" data-act="g2Mode" data-m="path" aria-pressed="${G.mode==='path'}">${ic('branch',14)}找路径</button><button class="tool" data-act="g2Grow">${ic(grow?'stop':'play',14)}${grow?'停止':'回放生长'}</button></span></div>
   <div class="kg2stage" id="kg2stage">
    <svg class="kg2svg" id="kg2svg" role="img" aria-label="知识网：${ids.length} 个点，${E.length} 条联系"><defs>${LT.map((t,i)=>`<marker id="ar${i}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 10 5 0 10z" style="fill:var(${LTC[t]})"/></marker>`).join('')}</defs>
     <g class="vp" transform="translate(${G.view.x},${G.view.y}) scale(${G.view.k})"><g class="hulls">${hullsSvg(D,ids)}</g><g class="edges">${es}</g><g class="nodes">${ns}</g><path class="tmpl" d=""/></g></svg>
    <div class="kg2info">${ids.length} 个点 · ${E.length} 条联系${isoN?` · <b class="warnc">${isoN} 个孤立</b>`:''}${G.focus?` · 只看「${esc(D.N[G.focus]?.n||'')}」周围 <button class="link" data-act="g2Unfocus">看全部</button>`:''}${G.hidden.size?` · 隐藏 ${G.hidden.size} <button class="link" data-act="g2Unhide">显示</button>`:''}</div>
    ${G.mode==='link'?`<div class="kg2hint">从一个点拖到另一个点，建立联系</div>`:G.mode==='path'?`<div class="kg2hint">${G.pathA?`已选「${esc(D.N[G.pathA]?.n||'')}」，再点终点`:'点起点，再点终点：看两个知识点怎么连起来'}</div>`:''}
    ${path.length>1?`<div class="kg2path"><b>${ic('branch',14)} 从「${esc(D.N[path[0]].n)}」到「${esc(D.N[path[path.length-1]].n)}」</b><ol>${path.slice(0,-1).map((id,i)=>{const l=E.find(e=>(e.a===id&&e.b===path[i+1])||(e.b===id&&e.a===path[i+1]));return `<li><span>${esc(D.N[id].n)}</span><em style="color:var(${LTC[l.t]})">${l.a===id?l.t+' →':'← '+l.t}</em></li>`}).join('')}<li><span>${esc(D.N[path[path.length-1]].n)}</span></li></ol><span class="fgact"><button class="btn sm2" data-act="g2PathSay">${ic('speaker',13)}串起来讲一遍</button><button class="btn sm2" data-act="g2PathClr">清除</button></span></div>`:''}
    ${lf?`<div class="kg2form" style="left:${lf.sx}px;top:${lf.sy}px"><b>${esc(D.N[lf.a].n)} → ${esc(D.N[lf.b].n)}</b><div class="tchips">${LT.map(t=>`<button class="tchip" style="--ec:var(${LTC[t]})" aria-pressed="${lf.t===t}" data-act="g2LfT" data-t="${t}">${t}</button>`).join('')}</div><label class="sr-only" for="g2Lx">一句话说明</label><input id="g2Lx" class="field" placeholder="一句话说明这条联系" value="${esc(lf.x||'')}"><div class="fgact"><button class="btn primary sm2" data-act="g2LfOk">加上</button><button class="btn sm2" data-act="g2LfNo">取消</button><button class="btn sm2" data-act="g2LfSwap" title="交换方向">⇄</button></div></div>`:''}
    ${es2?`<div class="kg2form" style="left:${G.edgePos.x}px;top:${G.edgePos.y}px"><b>${esc(D.N[es2.a].n)} <span style="color:var(${LTC[es2.t]})">${es2.t} →</span> ${esc(D.N[es2.b].n)}</b><span class="small muted">${esc(es2.x)}${es2.s==='pending'?' · 自动接入，待验证':''}</span><div class="tchips">${LT.map(t=>`<button class="tchip" style="--ec:var(${LTC[t]})" aria-pressed="${es2.t===t}" data-act="g2EdT" data-t="${t}">${t}</button>`).join('')}</div><div class="fgact">${es2.s==='pending'?`<button class="btn primary sm2" data-act="g2EdOk">对，确认</button>`:''}<button class="btn sm2" data-act="g2EdDel">撤回这条</button><button class="btn sm2" data-act="g2EdNo">关闭</button></div></div>`:''}
    <div class="kg2zoom"><button class="iconbtn sm" data-act="g2Zoom" data-d="1" aria-label="放大">${ic('zin',14)}</button><button class="iconbtn sm" data-act="g2Zoom" data-d="-1" aria-label="缩小">${ic('zout',14)}</button><button class="iconbtn sm" data-act="g2Fit" aria-label="适应窗口">${ic('fit',14)}</button><button class="iconbtn sm" data-act="g2Legend" aria-label="图例" aria-pressed="${!!S.g2leg}">?</button></div>
    <svg class="kg2mini" id="kg2mini" aria-hidden="true"></svg>
    ${S.g2leg?`<div class="kg2leg"><b>图例</b><span><i class="lgn old"></i>你已经懂的</span><span><i class="lgn joined"></i>已接入（外圈＝掌握度 L1–L4）</span><span><i class="lgn trunk"></i>主干，还没学</span><span><i class="lgn iso"></i>孤立，只能死记</span><span><i class="lgn todo"></i>待学</span><span><i class="lgn broken"></i>费曼断口</span><span class="small muted">线色＝联系类型；虚线＝自动接入待验证；箭头＝方向</span><span class="small muted">拖动节点会固定它，双击取消固定；拖背景平移，滚轮缩放；右键更多操作</span></div>`:''}
    ${k.sel&&D.N[k.sel]?`<div class="kg2card">${nodeCard(k.sel)}<div class="kacts g2more"><button data-act="g2Focus" data-id="${k.sel}">${ic('target',13)}只看周围</button><button data-act="g2PathFrom" data-id="${k.sel}">${ic('branch',13)}从这里找路径</button>${bookOfNode(k.sel)?`<button data-act="g2Book" data-id="${k.sel}">${ic('book',13)}在书里看</button>`:''}</div></div>`:''}
    <div class="kg2tip" id="kg2tip" hidden></div></div></div></div>`}
function bookOfNode(id){for(const b of BOOKS){const cs=CONTENT[b.id]||[];const i=cs.findIndex(c=>c.nodes&&c.nodes.includes(id)&&!c.gen);if(i>=0)return [b.id,i]}return null}
kmGraph=g2html;
/* 知识网面板：图在上、模式在下 */
kmapHtml=function(){const k=km(),s=kstats(),c=COURSES[S.lc];const modes=[['preview','预习','book'],['hook','挂接','link2'],['feynman','费曼','mic'],['review','复习','repeat'],['interview','面试','chat']];const ls=k.joined.map(id=>mastery(id).lv);
  return `<div class="pad kmap kmap2"><div class="km2h"><div><b class="km2t">${esc(c.title)}</b><span class="small muted"> 的知识网</span></div>
    <div class="km2s"><span><b class="num">${s.j}</b>/${s.total} 已接入</span><span><b class="num">${s.linkN}</b> 条联系</span><span><b class="num">${ls.filter(v=>v>=2).length}</b> 个考核通过</span>${s.iso.length?`<button class="warnc" data-act="kmIso"><b class="num">${s.iso.length}</b> 个孤立 →</button>`:''}</div>
    <label class="ksearch">${ic('searchS',13)}<span class="sr-only">搜索知识点</span><input id="kmQ" value="${esc(kx().q)}" placeholder="搜知识点，回车定位" autocomplete="off"></label></div>
   <div class="kgraph kgraph2">${kmGraph()}</div>
   <div class="kmodes" role="tablist">${modes.map(([m,l,i])=>`<button role="tab" aria-selected="${k.mode===m}" data-act="kmMode" data-m="${m}">${ic(i,14)}${l}</button>`).join('')}</div>
   <div class="kmode">${kmModeHtml()}</div></div>`};
PANEL_EXTRA.kmap=()=>kmapHtml();
/* 动画循环：只更新坐标 */
let g2raf=null,g2last=null;
function g2paint(){const root=document.getElementById('kg2');if(!root)return;const G=g2(),P=G.pos;const D=g2paint.D,E=g2paint.E;if(!D)return;
  root.querySelectorAll('.gn').forEach(el=>{const p=P[el.dataset.id];if(p)el.setAttribute('transform',`translate(${p.x.toFixed(1)},${p.y.toFixed(1)})`)});
  root.querySelectorAll('.ge').forEach(el=>{const l=E[+el.dataset.i];if(!l)return;const ep=edgePath(P,l,D,+el.dataset.i);if(!ep)return;el.querySelectorAll('path').forEach(p=>p.setAttribute('d',ep.d));const t=el.querySelector('text');t.setAttribute('x',ep.mx);t.setAttribute('y',ep.my)});
  const hg=root.querySelector('.hulls');if(hg)hg.innerHTML=hullsSvg(D,g2paint.ids);g2mini()}
function g2loop(){const root=document.getElementById('kg2');const G=g2();if(!root){g2raf=null;return}
  if(root!==g2last||!g2paint.D){g2last=root;const D=gdata(),v=gvisible(D);g2paint.D=D;g2paint.E=v.E;g2paint.ids=v.ids;if(G.view.fit){g2fit(true)}g2mini()}
  if(G.alpha>0.02||g2drag){g2step(g2paint.D,g2paint.ids,g2paint.E);g2paint()}g2raf=requestAnimationFrame(g2loop)}
new MutationObserver(()=>{if(document.getElementById('kg2')){g2last=null;if(!g2raf)g2raf=requestAnimationFrame(g2loop)}}).observe(document.getElementById('main')||document.body,{childList:true,subtree:true});
function g2fit(silent){const root=document.getElementById('kg2stage');if(!root)return;const G=g2(),ids=g2paint.ids||[];if(!ids.length)return;const P=G.pos;const xs=ids.map(i=>P[i].x),ys=ids.map(i=>P[i].y);const x0=Math.min(...xs)-60,x1=Math.max(...xs)+60,y0=Math.min(...ys)-50,y1=Math.max(...ys)+60;
  const w=root.clientWidth,h=root.clientHeight;const k=Math.max(.35,Math.min(1.05,Math.min(w/(x1-x0),h/(y1-y0))));G.view={x:w/2-(x0+x1)/2*k,y:h/2-(y0+y1)/2*k,k,fit:G.alpha>0.3};setView()}
function setView(){const G=g2();const vp=document.querySelector('#kg2 .vp');if(vp)vp.setAttribute('transform',`translate(${G.view.x.toFixed(1)},${G.view.y.toFixed(1)}) scale(${G.view.k.toFixed(3)})`);const r=document.getElementById('kg2');if(r)r.classList.toggle('far',G.view.k<.7);g2mini()}
function g2mini(){const m=document.getElementById('kg2mini'),st=document.getElementById('kg2stage');if(!m||!st||!g2paint.ids)return;const G=g2(),P=G.pos,ids=g2paint.ids;if(!ids.length)return;const xs=ids.map(i=>P[i].x),ys=ids.map(i=>P[i].y);const x0=Math.min(...xs)-80,x1=Math.max(...xs)+80,y0=Math.min(...ys)-80,y1=Math.max(...ys)+80;
  m.setAttribute('viewBox',`${x0} ${y0} ${x1-x0} ${y1-y0}`);const v=G.view;const vx=-v.x/v.k,vy=-v.y/v.k,vw=st.clientWidth/v.k,vh=st.clientHeight/v.k;
  m.innerHTML=ids.map(i=>`<circle cx="${P[i].x}" cy="${P[i].y}" r="${(x1-x0)/60}" class="mn st-${g2paint.D.N[i].st}"/>`).join('')+`<rect x="${vx}" y="${vy}" width="${vw}" height="${vh}" class="mv"/>`;m.dataset.box=[x0,y0,x1-x0,y1-y0].join(',')}
/* 交互 */
let g2drag=null,g2moved=0;
const toG=(e)=>{const st=document.getElementById('kg2stage').getBoundingClientRect(),v=g2().view;return {x:(e.clientX-st.left-v.x)/v.k,y:(e.clientY-st.top-v.y)/v.k,sx:e.clientX-st.left,sy:e.clientY-st.top}};
document.addEventListener('pointerdown',e=>{const st=e.target.closest('#kg2stage');if(!st||e.button!==0)return;if(e.target.closest('.kg2card,.kg2form,.kg2zoom,.kg2path,.kg2leg,button,input,select,textarea'))return;e.stopPropagation();
  if(e.target.closest('#kg2mini')){const m=document.getElementById('kg2mini');const [bx,by,bw,bh]=m.dataset.box.split(',').map(Number);const r=m.getBoundingClientRect();const gx=bx+(e.clientX-r.left)/r.width*bw,gy=by+(e.clientY-r.top)/r.height*bh;const G=g2();G.view.x=st.clientWidth/2-gx*G.view.k;G.view.y=st.clientHeight/2-gy*G.view.k;G.view.fit=false;setView();return}
  const G=g2();const gn=e.target.closest('.gn');const p0=toG(e);G.view.fit=false;
  if(gn&&(G.mode==='link'||e.shiftKey)){g2drag={kind:'link',a:gn.dataset.id,start:p0,moved:0};}
  else if(gn){const P=G.pos[gn.dataset.id];g2drag={kind:'node',id:gn.dataset.id,start:p0,ox:P.x,oy:P.y,moved:0}}
  else g2drag={kind:'pan',start:{x:e.clientX,y:e.clientY},vx:G.view.x,vy:G.view.y,moved:0};
  st.setPointerCapture?.(e.pointerId)},true);
document.addEventListener('pointermove',e=>{const tip=document.getElementById('kg2tip');
  if(!g2drag){const gn=e.target.closest&&e.target.closest('#kg2 .gn'),ge=!gn&&e.target.closest&&e.target.closest('#kg2 .ge');const root=document.getElementById('kg2');if(!root)return;
    const hid=gn?gn.dataset.id:null;if(root.dataset.hov!==(hid||(ge?'e'+ge.dataset.i:''))){root.dataset.hov=hid||(ge?'e'+ge.dataset.i:'');root.classList.toggle('hov',!!(gn||ge));root.querySelectorAll('.nb').forEach(x=>x.classList.remove('nb'));
      if(gn){gn.classList.add('nb');root.querySelectorAll('.ge').forEach(x=>{if(x.dataset.a===hid||x.dataset.b===hid){x.classList.add('nb');root.querySelector(`.gn[data-id="${x.dataset.a===hid?x.dataset.b:x.dataset.a}"]`)?.classList.add('nb')}})}
      if(ge){ge.classList.add('nb');root.querySelector(`.gn[data-id="${ge.dataset.a}"]`)?.classList.add('nb');root.querySelector(`.gn[data-id="${ge.dataset.b}"]`)?.classList.add('nb')}}
    if(tip){if(gn||ge){const D=g2paint.D;let h='';if(gn){const n=D.N[gn.dataset.id];h=`<b>${esc(n.n)}</b><span class="small muted">${{old:'你已经懂的',unk:'标为不太懂',joined:n.iso?'已接入 · 孤立，只能死记':'已接入',trunk:'主干，还没学',todo:'待学'}[n.st]}${n.lv!=null?' · '+LV[n.lv][0]+' '+LV[n.lv][1]:''} · ${n.deg} 条联系</span>${n.def?`<span class="small">${esc(n.def)}</span>`:''}<span class="small muted">点开看详情 · 右键更多</span>`}
        else{const l=g2paint.E[+ge.dataset.i];h=`<b>${esc(D.N[l.a].n)} <span style="color:var(${LTC[l.t]})">${l.t} →</span> ${esc(D.N[l.b].n)}</b><span class="small">${esc(l.x)}</span><span class="small muted">${l.s==='pending'?'自动接入，待验证 · ':''}点击可确认、改类型或撤回</span>`}
        const st=document.getElementById('kg2stage').getBoundingClientRect();tip.innerHTML=h;tip.hidden=false;tip.style.left=Math.min(st.width-240,e.clientX-st.left+14)+'px';tip.style.top=(e.clientY-st.top+14)+'px'}else tip.hidden=true}
    return}
  if(tip)tip.hidden=true;const G=g2();
  if(g2drag.kind==='pan'){const dx=e.clientX-g2drag.start.x,dy=e.clientY-g2drag.start.y;g2drag.moved=Math.max(g2drag.moved,Math.abs(dx)+Math.abs(dy));G.view.x=g2drag.vx+dx;G.view.y=g2drag.vy+dy;setView();return}
  const p=toG(e);g2drag.moved=Math.max(g2drag.moved,Math.abs(p.sx-g2drag.start.sx)+Math.abs(p.sy-g2drag.start.sy));
  if(g2drag.kind==='node'&&g2drag.moved>3){const P=G.pos[g2drag.id];P.fx=P.x=p.x;P.fy=P.y=p.y;G.alpha=Math.max(G.alpha,.3)}
  if(g2drag.kind==='link'){const P=G.pos[g2drag.a];const t=document.querySelector('#kg2 .tmpl');if(t)t.setAttribute('d',`M${P.x} ${P.y} L${p.x} ${p.y}`)}},true);
document.addEventListener('pointerup',e=>{if(!g2drag)return;const d=g2drag;g2drag=null;g2moved=d.moved;const G=g2(),k=km();
  if(d.kind==='link'){document.querySelector('#kg2 .tmpl')?.setAttribute('d','');const el=document.elementFromPoint(e.clientX,e.clientY);const to=el&&el.closest('#kg2 .gn');if(to&&to.dataset.id!==d.a){const p=toG(e);G.linkForm={a:d.a,b:to.dataset.id,t:'因果',x:'',sx:Math.max(8,Math.min(p.sx,document.getElementById('kg2stage').clientWidth-300)),sy:Math.max(8,Math.min(p.sy,document.getElementById('kg2stage').clientHeight-230))};renderMain();setTimeout(()=>document.getElementById('g2Lx')?.focus(),20)}return}
  if(d.moved>3){if(d.kind==='node'){renderMain()}return}
  if(d.kind==='node'){const id=d.id;if(G.mode==='path'){if(!G.pathA){G.pathA=id;renderMain()}else{G.path=bfs(G.pathA,id);G.pathA=null;G.mode=null;if(!G.path)toast('这两个点之间还没有联系路径：先补一条联系');renderMain()}return}
    selectNode(id);return}
  if(d.kind==='pan'){if(k.sel||G.edgeSel!=null||G.linkForm){k.sel=null;G.edgeSel=null;G.linkForm=null;renderMain()}}},true);
document.addEventListener('click',e=>{const ge=e.target.closest('#kg2 .ge');if(!ge||g2drag||g2moved>3)return;const G=g2();const st=document.getElementById('kg2stage').getBoundingClientRect();G.edgeSel=+ge.dataset.i;G.edgePos={x:Math.max(8,Math.min(st.width-300,e.clientX-st.left)),y:Math.max(8,Math.min(st.height-200,e.clientY-st.top+10))};renderMain()},true);
document.addEventListener('dblclick',e=>{const gn=e.target.closest('#kg2 .gn');if(!gn)return;const P=g2().pos[gn.dataset.id];if(P.fx!=null){P.fx=P.fy=null;g2().alpha=.5;toast('已取消固定')}else{g2().focus=gn.dataset.id}renderMain()});
document.addEventListener('wheel',e=>{const st=e.target.closest&&e.target.closest('#kg2stage');if(!st||e.target.closest('.kg2card,.kg2path,.kg2leg'))return;e.preventDefault();const G=g2();const r=st.getBoundingClientRect();const mx=e.clientX-r.left,my=e.clientY-r.top;const k2=Math.max(.3,Math.min(3,G.view.k*Math.exp(-e.deltaY*.0015)));G.view.x=mx-(mx-G.view.x)*k2/G.view.k;G.view.y=my-(my-G.view.y)*k2/G.view.k;G.view.k=k2;G.view.fit=false;setView()},{passive:false});
document.addEventListener('keydown',e=>{const gn=e.target.closest&&e.target.closest('#kg2 .gn');if(gn&&(e.key==='Enter'||e.key===' ')){e.preventDefault();selectNode(gn.dataset.id)}
  if(e.key==='Escape'&&document.getElementById('kg2')){const G=g2();if(G.mode||G.linkForm||G.edgeSel!=null||G.path){G.mode=null;G.linkForm=null;G.edgeSel=null;G.path=null;G.pathA=null;renderMain()}}});
document.addEventListener('contextmenu',e=>{const gn=e.target.closest('#kg2 .gn');if(!gn)return;e.preventDefault();document.querySelectorAll('.g2ctx').forEach(x=>x.remove());const id=gn.dataset.id,n=g2paint.D.N[id],P=g2().pos[id];const bk=bookOfNode(id);
  const m=document.createElement('div');m.className='ctxmenu g2ctx';m.style.left=e.clientX+'px';m.style.top=e.clientY+'px';
  m.innerHTML=`<div class="small muted" style="padding:6px 10px">${esc(n.n)}</div>${[['explain','wand','用我懂的讲一遍'],['review','repeat','给它补一个角度'],bk?['book','book','在书里看'] :null,['focus','target','只看它周围'],['path','branch','从这里找路径'],['link','link2','从这里连一条线'],['pin','pin',P.fx!=null?'取消固定':'固定位置'],['hide','x','先隐藏']].filter(Boolean).map(([d,i,t])=>`<button class="cmi" data-act="g2Ctx" data-do="${d}" data-id="${id}">${ic(i,14)}<span>${t}</span></button>`).join('')}`;document.body.appendChild(m)});
document.addEventListener('click',e=>{if(!e.target.closest('.g2ctx'))document.querySelectorAll('.g2ctx').forEach(x=>x.remove())});
function selectNode(id){const k=km();const D=g2paint.D||gdata();const n=D.N[id];if(S.g2scope==='all'&&n&&n.cid!=='_known'&&n.cid!==S.lc&&COURSES[n.cid]){S.lc=n.cid;WS.learning.title=COURSES[n.cid].title}km().sel=id;g2().edgeSel=null;renderMain();setTimeout(()=>{const G=g2(),st=document.getElementById('kg2stage'),P=G.pos[id];if(!st||!P)return;const sx=P.x*G.view.k+G.view.x,sy=P.y*G.view.k+G.view.y;const limit=st.clientWidth-420;if(st.clientWidth>700&&(sx>limit||sx<40||sy<40||sy>st.clientHeight-40)){G.view.x+=Math.min(limit,Math.max(80,limit*.5))-sx;G.view.y+=st.clientHeight/2-sy;G.view.fit=false;setView()}},30)}
function bfs(a,b){const E=g2paint.E||[];const prev={[a]:null},q=[a];while(q.length){const c=q.shift();if(c===b)break;E.forEach(l=>{const o=l.a===c?l.b:l.b===c?l.a:null;if(o&&!(o in prev)){prev[o]=c;q.push(o)}})}if(!(b in prev))return null;const p=[];for(let c=b;c!=null;c=prev[c])p.unshift(c);return p}
function g2invalidate(alpha){const G=g2();g2paint.D=null;if(alpha)G.alpha=Math.max(G.alpha,alpha)}
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(!b)return;const G=g2(),k=km(),x=kx();
  switch(b.dataset.act){
   case 'g2Scope':S.g2scope=b.dataset.v==='all'?'all':null;g2invalidate();renderMain();break;
   case 'g2Type':{const t=b.dataset.t;G.types.has(t)?G.types.delete(t):G.types.add(t);g2invalidate(.3);renderMain();break}
   case 'g2Todo':G.showTodo=!G.showTodo;g2invalidate(.6);renderMain();break;
   case 'g2Mode':G.mode=G.mode===b.dataset.m?null:b.dataset.m;G.pathA=null;renderMain();break;
   case 'g2Zoom':{const st=document.getElementById('kg2stage');const k2=Math.max(.3,Math.min(3,G.view.k*(b.dataset.d==='1'?1.25:.8)));const mx=st.clientWidth/2,my=st.clientHeight/2;G.view.x=mx-(mx-G.view.x)*k2/G.view.k;G.view.y=my-(my-G.view.y)*k2/G.view.k;G.view.k=k2;G.view.fit=false;setView();break}
   case 'g2Fit':g2fit();break;
   case 'g2Legend':S.g2leg=!S.g2leg;renderMain();break;
   case 'g2Unfocus':G.focus=null;k.filter='all';x.local=false;g2invalidate(.4);renderMain();break;
   case 'g2Unhide':G.hidden.clear();g2invalidate(.4);renderMain();break;
   case 'g2Focus':G.focus=b.dataset.id;g2invalidate(.4);renderMain();setTimeout(()=>g2fit(),400);break;
   case 'g2PathFrom':G.mode='path';G.pathA=b.dataset.id;k.sel=null;renderMain();break;
   case 'g2Book':{const bk=bookOfNode(b.dataset.id);if(bk)openBook(bk[0],bk[1]);break}
   case 'g2PathClr':G.path=null;renderMain();break;
   case 'g2PathSay':{const D=g2paint.D,P=G.path,E=g2paint.E;const t=P.slice(0,-1).map((id,i)=>{const l=E.find(e=>(e.a===id&&e.b===P[i+1])||(e.b===id&&e.a===P[i+1]));return `${D.N[id].n}和${D.N[P[i+1]].n}是${l.t}关系：${l.x}`}).join('。');stopTour();say(t,()=>{});toast('正在讲：'+t.slice(0,40)+'…');break}
   case 'g2Grow':{if(G.grow){clearInterval(G.grow.t);G.grow=null;renderMain();break}const D=g2paint.D||gdata();const ids=gvisible(D).ids;const order=[...ids.filter(i=>D.N[i].st==='old'||D.N[i].st==='unk'),...ids.filter(i=>!(D.N[i].st==='old'||D.N[i].st==='unk'))];G.grow={order,i:0};
     G.grow.t=setInterval(()=>{G.grow.i++;const root=document.getElementById('kg2');if(root){root.querySelectorAll('.gn').forEach(el=>el.classList.toggle('gh',order.indexOf(el.dataset.id)>=G.grow.i));root.querySelectorAll('.ge').forEach(el=>el.classList.toggle('gh',order.indexOf(el.dataset.a)>=G.grow.i||order.indexOf(el.dataset.b)>=G.grow.i))}if(G.grow.i>order.length){clearInterval(G.grow.t);G.grow=null;renderMain();toast('这就是你的知识网怎么长出来的：先有旧知识，再一个个挂上去')}},420);renderMain();break}
   case 'g2LfT':G.linkForm.x=document.getElementById('g2Lx').value;G.linkForm.t=b.dataset.t;renderMain();break;
   case 'g2LfSwap':{const f=G.linkForm;f.x=document.getElementById('g2Lx').value;[f.a,f.b]=[f.b,f.a];renderMain();break}
   case 'g2LfNo':G.linkForm=null;renderMain();break;
   case 'g2LfOk':{const f=G.linkForm;const xx=document.getElementById('g2Lx').value.trim();if(!xx){toast('用一句话说明这条联系');break}const D=g2paint.D;const cid=[D.N[f.a].cid,D.N[f.b].cid].find(c=>c&&c!=='_known')||S.lc;const prev=S.lc;S.lc=cid;const kk=km();
     if(kk.links.some(l=>l.a===f.a&&l.b===f.b&&l.t===f.t)){S.lc=prev;toast('已经有这条联系了');break}kk.links.push({a:f.a,b:f.b,t:f.t,x:xx,s:'ok',mine:true});[f.a,f.b].forEach(id=>{if(!isKnown(id)&&!kk.joined.includes(id))kk.joined.push(id)});kk.broken=kk.broken.filter(n=>n!==f.a&&n!==f.b);S.lc=prev;
     G.linkForm=null;G.mode=null;g2invalidate(.5);renderMain();renderSide();toast('已加上：'+D.N[f.a].n+' '+f.t+' → '+D.N[f.b].n);break}
   case 'g2EdNo':G.edgeSel=null;renderMain();break;
   case 'g2EdOk':case 'g2EdDel':case 'g2EdT':{const l=g2paint.E[G.edgeSel];const prev=S.lc;S.lc=l.cid;const kk=km();const real=kk.links.find(z=>z.a===l.a&&z.b===l.b&&z.t===l.t);
     if(real){if(b.dataset.act==='g2EdOk'){real.s='ok';toast('已确认，变成实线')}else if(b.dataset.act==='g2EdDel'){kk.links.splice(kk.links.indexOf(real),1);toast('已撤回这条联系')}else{real.t=b.dataset.t;real.s='ok'}}S.lc=prev;G.edgeSel=null;g2invalidate(.2);renderMain();renderSide();break}
   case 'g2Ctx':{document.querySelectorAll('.g2ctx').forEach(x=>x.remove());const id=b.dataset.id,P=G.pos[id];
     ({explain:()=>{selectNode(id);x.explain=id;renderMain()},review:()=>{k.mode='review';k.rv={node:id,to:null,type:null,text:''};k.sel=id;renderMain()},book:()=>{const bk=bookOfNode(id);openBook(bk[0],bk[1])},focus:()=>{G.focus=id;g2invalidate(.4);renderMain();setTimeout(()=>g2fit(),400)},
       path:()=>{G.mode='path';G.pathA=id;renderMain()},link:()=>{G.mode='link';renderMain();toast('从「'+g2paint.D.N[id].n+'」拖到另一个点')},pin:()=>{if(P.fx!=null){P.fx=P.fy=null;G.alpha=.4}else{P.fx=P.x;P.fy=P.y}renderMain()},hide:()=>{G.hidden.add(id);if(k.sel===id)k.sel=null;g2invalidate(.3);renderMain()}})[b.dataset.do]();break}
   case 'kmFilter':case 'kmLocal':g2invalidate(.3);break;
  }},true);
document.addEventListener('change',e=>{if(e.target.dataset&&e.target.dataset.act==='g2Layout'){const G=g2();G.layout=e.target.value;G.alpha=1;Object.values(G.pos).forEach(p=>{p.fx=p.fy=null});G.view.fit=true;g2invalidate(1);renderMain()}});
document.addEventListener('input',e=>{if(e.target.id!=='kmQ')return;e.stopPropagation();kx().q=e.target.value;const q=e.target.value.trim().toLowerCase();const root=document.getElementById('kg2');if(!root)return;
  root.querySelectorAll('.gn').forEach(el=>{const n=g2paint.D.N[el.dataset.id];const hit=q&&n.n.toLowerCase().includes(q);el.classList.toggle('hitq',!!hit);el.classList.toggle('dimq',!!q&&!hit)})},true);
document.addEventListener('keydown',e=>{if(e.target.id!=='kmQ'||e.key!=='Enter')return;const q=e.target.value.trim().toLowerCase();const D=g2paint.D;if(!D)return;const id=(g2paint.ids||[]).find(i=>D.N[i].n.toLowerCase().includes(q));if(!id){toast('没找到');return}
  const G=g2(),st=document.getElementById('kg2stage'),P=G.pos[id];G.view.k=Math.max(G.view.k,1.2);G.view.x=st.clientWidth/2-P.x*G.view.k;G.view.y=st.clientHeight/2-P.y*G.view.k;G.view.fit=false;setView();selectNode(id)});
/* 其他地方改了联系时让图重新取数据 */
document.addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(b&&/^(km|bkHook|vfy|cfg)/.test(b.dataset.act))setTimeout(()=>g2invalidate(.25),0)});
/* 示例：MySQL 这本已经读过前两章，知识网里有一些接入的点 */
(()=>{const prev=S.lc;S.lc='mysql';const k=km(),x=kx();['clu','sec','back','cover','prefix','mvcc','undo'].forEach(id=>{if(!k.joined.includes(id))k.joined.push(id)});
  [['k4','bpt','因果','一个节点一页，层数少所以 IO 少','ok'],['k3','bpt','对立','哈希只能等值查，B+ 树能范围查','ok'],['k2','bpt','类比','B+ 树是多叉、矮胖的搜索树','ok'],['bpt','clu','组成','聚簇索引就是一棵 B+ 树','ok'],['clu','sec','对立','叶子存整行 vs 只存主键','ok'],['sec','back','因果','叶子只存主键，所以要回表','ok'],['back','cover','对立','列都在索引里就不用回表','pending'],['k1','prefix','类比','像按（姓，名）排好的电话簿','ok'],['bpt','prefix','前置','联合索引也是按列有序的 B+ 树','pending'],['undo','mvcc','组成','旧版本存在 undo log 里','ok'],['k5','mvcc','组成','隔离性的一种实现','pending']]
   .forEach(([a,b,t,xx,s])=>{if(!k.links.some(l=>l.a===a&&l.b===b))k.links.push({a,b,t,x:xx,s,mine:s==='ok'})});
  x.mem.clu={S:5,due:'12/22',reps:2,ret:.94};x.mem.sec={S:4,due:'12/21',reps:2,ret:.92};x.feynPass.push('clu','sec');S.lc=prev})();
