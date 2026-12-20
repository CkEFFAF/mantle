/* L-11. Controls edit only the session's in-memory draft. The API, not the
 * question bank or sample quiz, supplies all feedback and final answers. */
const quizForms=new WeakMap();
let quizSerial=0;
const quizList=(v,min,max)=>Array.isArray(v) && v.length>=min && v.length<=max;
const quizLabel=v=>typeof v==='string' || Number.isFinite(v);
const quizLabels=(v,min=2,max=8)=>quizList(v,min,max) && v.every(quizLabel);
const quizIndex=(i,list)=>Number.isInteger(i) && i>=0 && i<list.length;
const quizBlanks=b=>new Set([...b.text.matchAll(/\{\{(\d+)\}\}/g)].map(m=>Number(m[1]))).size;
function quizBodyOk(q) {
  const b=q?.body;
  if (!b || typeof b.q!=='string' || !b.q.trim()) return false;
  switch(q.type) {
    case 'single': case 'multi':return quizLabels(b.options);
    case 'tf':return typeof b.statement==='string' && (b.reasons==null || quizLabels(b.reasons,0,30));
    case 'blank':{
      if (typeof b.text!=='string') return false;
      const size=quizBlanks(b);
      return size>0 && size<=8 && [...b.text.matchAll(/\{\{(\d+)\}\}/g)].every(m=>m[1].length===1 && Number(m[1])<size);
    }
    case 'order':return quizLabels(b.items);
    case 'match':return quizLabels(b.left) && quizLabels(b.right);
    case 'grid':return quizLabels(b.rows,1,8) && quizList(b.cols,1,5) &&
      b.cols.every(c=>Array.isArray(c) && quizLabel(c[0]) && quizLabels(c[1],1,30));
    case 'hot':return quizLabels(b.selectable,2,30) && new Set(b.selectable).size===b.selectable.length;
    case 'crash':return quizLabels(b.steps,2,10);
    case 'short':return true;
    default:return false;
  }
}
function quizResponse(q,f) {
  if (!quizBodyOk(q)) return;
  const b=q.body;
  switch(q.type) {
    case 'single':if (quizIndex(f.index,b.options)) return {index:f.index};break;
    case 'multi':case 'hot':{
      const hot=q.type==='hot', options=hot?b.selectable:b.options;
      if (!f.indices?.length || !f.indices.every(i=>quizIndex(i,options))) return;
      return hot?{ids:f.indices.map(i=>options[i])}:{indices:[...f.indices]};
    }
    case 'tf':
      if (f.value===true) return {value:true};
      if (f.value===false) {
        if (!b.reasons?.length) return {value:false};
        if (quizIndex(f.reason,b.reasons)) return {value:false,reason:f.reason};
      }
      break;
    case 'blank':{
      const values=Array.from({length:quizBlanks(b)},(_,i)=>f.values?.[i]?.trim());
      if (values.every(Boolean)) return {values};
      break;
    }
    case 'order':
      if (f.order?.length===b.items.length && new Set(f.order).size===b.items.length &&
          f.order.every(i=>quizIndex(i,b.items))) return {order:[...f.order]};
      break;
    case 'match':
      if (b.left.every((_,i)=>quizIndex(f.pairs?.[i],b.right))) return {pairs:{...f.pairs}};
      break;
    case 'grid':
      if (b.rows.every((_,i)=>b.cols.every((c,j)=>quizIndex(f.cells?.[i+':'+j],c[1]))))
        return {cells:{...f.cells}};
      break;
    case 'crash':if (Number.isInteger(f.gap) && f.gap>=0 && f.gap<=b.steps.length) return {gap:f.gap};break;
    case 'short':if (f.text?.trim()) return {text:f.text.trim()};break;
  }
}

// Use only data and the documented component IDs. Never insert supplied SVG,
// event attributes, URLs, or markup from a question into the live document.
function quizDiagram(b) {
  const c=b.figure?.components?.[0] || b.figure, prefix=c?.id;
  if (typeof prefix==='string') {
    if (c.type==='pagetree' && quizList(c.levels,1,12) &&
        c.levels.every(row=>quizList(row,1,30) && row.every(page=>quizLabels(page,1,30))))
      return c.levels.map((row,i)=>row.map((page,j)=>({id:prefix+'.l'+i+'.p'+j,label:page.join(' | ')})));
    if (c.type==='chain' && quizList(c.items,1,30) && c.items.every(item=>quizLabel(item?.label))) {
      const items=c.items.map((item,i)=>({id:prefix+'['+i+']',label:[item.label,item.meta].filter(quizLabel).join(' · ')}));
      return c.direction==='horizontal'?[items]:items.map(item=>[item]);
    }
    if (c.type==='numberline' && quizLabels(c.records,1,30)) {
      const row=[];
      for (let i=0;i<=c.records.length;i++) {
        if (c.gaps) row.push({id:prefix+'.gap'+i,gap:true,label:'('+(c.records[i-1]??'−∞')+', '+(c.records[i]??'+∞')+')'});
        if (i<c.records.length) row.push({id:prefix+'['+i+']',label:c.records[i]});
      }
      return [row];
    }
  }
  const labels=c?.elements || c?.nodes, rows=[];
  b.selectable.forEach((id,i)=>{
    const el=Array.isArray(labels) && labels.find(x=>x?.id===id), text=el?.label??el?.text;
    if (i%3===0) rows.push([]);
    rows.at(-1).push({id,label:quizLabel(text)?text:id});
  });
  return rows;
}
function quizHot(b,f,disabled) {
  let rows=quizDiagram(b);
  if (!b.selectable.every(id=>rows.some(row=>row.some(item=>item.id===id)))) rows=quizDiagram({selectable:b.selectable});
  const w=Math.max(480,...rows.map(row=>row.length*146)), centers=[];
  const boxes=rows.map((row,l)=>row.map(({id,label,gap},j)=>{
    const x=(j+.5)*w/row.length, y=28+l*64, i=b.selectable.indexOf(id), on=!!f.indices?.includes(i);
    const color=i===-1?'rvbox':'hs'+(gap?' gap':'')+(on?' on':'');
    const attrs=i===-1?'':`data-quiz="hot" data-i="${i}" role="button" tabindex="${disabled?-1:0}" aria-disabled="${!!disabled}" aria-pressed="${on}" aria-label="${esc(label)}"`;
    const points=centers[l] ||= [];
    points.push(x);
    const short=Array.from(String(label));
    return `<g class="${color}" ${attrs}><title>${esc(label)}</title><rect x="${x-68}" y="${y-18}" width="136" height="36" rx="6"/>
      <text x="${x}" y="${y+4}" text-anchor="middle">${esc(short.length>10?short.slice(0,9).join('')+'…':label)}</text></g>`;
  }).join('')).join('');
  const tree=['pagetree','chain'].includes((b.figure?.components?.[0]||b.figure)?.type);
  const lines=tree?centers.slice(1).map((xs,i)=>xs.map((x,j)=>
    `<line x1="${centers[i][Math.floor(j*centers[i].length/xs.length)]}" y1="${46+i*64}" x2="${x}" y2="${74+i*64}"/>`).join('')).join(''):'';
  return `<div class="hswrap"><svg class="hsv" style="min-width:${w}px" viewBox="0 0 ${w} ${rows.length*64}" role="group" aria-label="点选图中元素"><g class="de">${lines}</g>${boxes}</svg></div>
    <p class="small muted">点选 ${f.indices?.length||0} 个</p>`;
}
function quizControls(q,f,disabled) {
  const b=q.body, off=disabled?'disabled':'';
  const attr=(act,i,on)=>`data-quiz="${act}" data-i="${i}" aria-pressed="${on}" ${off}`;
  const opt=(label,i,on,act='pick',extra='')=>`<button type="button" class="opt ${on?'sel':''} ${extra}" ${attr(act,i,on)}>${label}</button>`;
  const mixed=list=>{
    const order=shuffle(list.map((_,i)=>i),list.length*3+1);
    if (order.every((v,i)=>v===i)) order.push(order.shift());
    return order;
  };
  switch(q.type) {
    case 'hot':return quizHot(b,f,disabled);
    case 'single':case 'multi':{
      const multi=q.type==='multi';
      return `${multi?'<p class="small muted">可以选多个</p>':''}<div class="qopts">${b.options.map((o,i)=>{
        const on=multi?!!f.indices?.includes(i):f.index===i;
        const prefix=multi?`<span class="cbx">${on?'✓':''}</span>`:String.fromCharCode(65+i)+'. ';
        return opt(prefix+esc(o),i,on);
      }).join('')}</div>`;
    }
    case 'tf':return `${b.statement!==b.q?`<p>${esc(b.statement)}</p>`:''}
      <div class="tfrow">${['对','不对'].map((text,i)=>opt(text,i,f.value===(i===0),'pick','tfb')).join('')}</div>
      ${f.value===false && b.reasons?.length?`<p class="small muted">为什么？</p><div class="qopts">${b.reasons.map((r,i)=>opt(esc(r),i,f.reason===i,'reason')).join('')}</div>`:''}`;
    case 'blank':return `<p class="qblank">${esc(b.text).replace(/\{\{(\d)\}\}/g,(_,i)=>
      `<input class="bk-in" aria-label="第 ${+i+1} 空" autocomplete="off" data-quiz="blank" data-i="${i}" value="${esc(f.values?.[i]||'')}" ${off}>`)}</p>`;
    case 'order':return `<ol class="qorder">${(f.order ||= mixed(b.items)).map((v,i)=>
      `<li draggable="${!disabled}" data-quiz-position="${i}"><span class="grip">⋮⋮</span><span style="flex:1">${esc(b.items[v])}</span>
        <button type="button" class="iconbtn sm" data-quiz="up" data-i="${i}" aria-label="上移" ${i===0?'disabled':off}>↑</button>
        <button type="button" class="iconbtn sm" data-quiz="down" data-i="${i}" aria-label="下移" ${i===b.items.length-1?'disabled':off}>↓</button></li>`).join('')}</ol>`;
    case 'match':{
      const color=i=>'var(--'+['accent','amber','teal','violet','rose'][i%5]+')';
      const tag=i=>`<span class="mtag" style="--mc:${color(i)}">${i+1}</span>`;
      return `<div class="qmatch"><div class="qml">${b.left.map((label,i)=>{
        const paired=f.pairs?.[i]!=null;
        return `<button type="button" class="mitem ${paired?'paired':''} ${f.left===i?'pick':''}" style="--mc:${color(i)}" ${attr('left',i,f.left===i)}>${esc(label)}${paired?tag(i):''}</button>`;
      }).join('')}</div><div class="qmr">${(f.right ||= mixed(b.right)).map(i=>{
        const matched=b.left.map((_,j)=>j).filter(j=>f.pairs?.[j]===i);
        return `<button type="button" class="mitem ${matched.length?'paired':''}" style="--mc:${color(matched[0]||0)}" ${attr('right',i,!!matched.length)}>${matched.map(tag).join('')}${esc(b.right[i])}</button>`;
      }).join('')}</div></div>`;
    }
    case 'grid':return `<div class="tablewrap"><table class="ptab qgrid"><thead><tr><th></th>${b.cols.map(c=>`<th scope="col">${esc(c[0])}</th>`).join('')}</tr></thead>
      <tbody>${b.rows.map((r,i)=>`<tr><th scope="row"><code>${esc(r)}</code></th>${b.cols.map((c,j)=>{
        const key=i+':'+j;
        return `<td><div class="segq">${c[1].map((o,k)=>`<button type="button" data-cell="${key}" ${attr('cell',k,f.cells?.[key]===k)}>${esc(o)}</button>`).join('')}</div></td>`;
      }).join('')}</tr>`).join('')}</tbody></table></div>`;
    case 'crash':return `<div class="crashl">${[...b.steps,null].map((s,i)=>
      `<button type="button" class="cgap ${f.gap===i?'on':''}" ${attr('gap',i,f.gap===i)} aria-label="${s==null?'全部完成后崩溃':`在第 ${i+1} 步之前崩溃`}">${f.gap===i?'<b class="boom">崩</b>':''}</button>
        ${s==null?'':`<div class="cstep">${i+1}. ${esc(s)}</div>`}`).join('')}</div><p class="small muted">点两步之间的圆圈，放下「崩」</p>`;
    case 'short':return `<textarea aria-label="你的回答" class="kta" rows="3" data-quiz="short" autocomplete="off" placeholder="用自己的话写，不用背原文" ${off}>${esc(f.text||'')}</textarea>`;
  }
}
function liveQuestionHtml(q,form,disabled) {
  if (!quizBodyOk(q)) return '<p class="small badc" role="alert">题目数据不完整，暂时无法作答。</p>';
  if (!quizForms.has(form)) quizForms.set(form,++quizSerial);
  return `<div data-live-quiz="${quizForms.get(form)}" aria-disabled="${!!disabled}" style="overflow-wrap:anywhere">${quizControls(q,form,disabled)}</div>`;
}
function quizEvent(el) {
  const root=el?.closest('[data-live-quiz]');
  if (!root?.isConnected || root.getAttribute('aria-disabled')==='true') return;
  const ctx=currentExamQuestion();
  if (ctx && !ctx.disabled && quizForms.get(ctx.form)===Number(root.dataset.liveQuiz)) return ctx;
}
document.addEventListener('input',e=>{
  const el=e.target, act=el.dataset?.quiz;
  if (act!=='blank' && act!=='short') return;
  // The prototype also listens to .bk-in in the bubble phase.
  e.stopPropagation();
  const ctx=quizEvent(el);
  if (!ctx || ctx.q.type!==act) return;
  if (act==='short') ctx.form.text=el.value;
  else {
    const i=el.dataset.i;
    (ctx.form.values ||= [])[+i]=el.value;
    el.closest('[data-live-quiz]').querySelectorAll('[data-quiz="blank"]').forEach(peer=>{
      if (peer!==el && peer.dataset.i===i) peer.value=el.value;
    });
  }
},true);
function quizMove(f,i,j) {
  if (!quizIndex(i,f.order) || !quizIndex(j,f.order) || i===j) return;
  const [item]=f.order.splice(i,1);
  f.order.splice(j,0,item);
}
function quizChoose(el) {
  const ctx=quizEvent(el);
  if (!ctx || el.disabled) return;
  const {q,form:f}=ctx, {quiz:act,cell}=el.dataset, i=Number(el.dataset.i);
  if (!Number.isInteger(i)) return;
  switch(act) {
    case 'pick':case 'hot':
      if (q.type==='tf') f.value=i===0;
      else if (q.type==='single') f.index=i;
      else f.indices=f.indices?.includes(i)?f.indices.filter(v=>v!==i):[...(f.indices||[]),i];
      break;
    case 'reason':f.reason=i;break;
    case 'left':f.left=f.left===i?null:i;break;
    case 'right':
      if (f.left==null) return;
      (f.pairs ||= {})[f.left]=i;f.left=null;break;
    case 'cell':(f.cells ||= {})[cell]=i;break;
    case 'up':case 'down':quizMove(f,i,i+(act==='up'?-1:1));break;
    case 'gap':f.gap=i;break;
    default:return;
  }
  const focused=el===document.activeElement;
  paintLiveQuestion();
  if (focused) {
    const host=document.querySelector(`[data-live-quiz="${quizForms.get(f)}"]`);
    const next=Array.from(host?.querySelectorAll('[data-quiz]')||[]).find(x=>
      x.dataset.quiz===act && Number(x.dataset.i)===i && x.dataset.cell===cell);
    next?.focus({preventScroll:true});
  }
}
document.addEventListener('click',e=>{
  const el=e.target.closest?.('[data-quiz]');
  if (el) quizChoose(el);
});
document.addEventListener('keydown',e=>{
  const el=e.target.closest?.('[data-quiz="hot"]');
  if (el && (e.key===' ' || e.key==='Enter')) {
    e.preventDefault();
    if (!e.repeat) quizChoose(el);
  }
});
// Keep drag data inside one live list, even if a new question opens mid-drag.
for (const event of ['dragstart','dragover','drop','dragend']) document.addEventListener(event,e=>{
  const li=e.target.closest?.('[data-quiz-position]');
  if (!li) return;
  e.stopPropagation();
  const ctx=quizEvent(li);
  if (!ctx || ctx.q.type!=='order') { e.preventDefault();return }
  const list=li.parentElement;
  const clear=()=>list.querySelectorAll('.over,.dragging').forEach(x=>x.classList.remove('over','dragging'));
  if (event==='dragstart') {
    if (!e.dataTransfer) return;
    clear();li.classList.add('dragging');e.dataTransfer.effectAllowed='move';
    e.dataTransfer.setData('text/plain','');
  } else if (event==='dragend') clear();
  else {
    e.preventDefault();
    const source=list.querySelector('.dragging');
    if (!source) return;
    if (event==='dragover') {
      list.querySelector('.over')?.classList.remove('over');
      li.classList.add('over');
    } else {
      quizMove(ctx.form,Number(source.dataset.quizPosition),Number(li.dataset.quizPosition));
      clear();paintLiveQuestion();
    }
  }
},true);

// Only called with an explicit reveal from a final result or a draft review.
function quizRevealHtml(q,reveal) {
  if (!reveal || typeof reveal!=='object') return '';
  const b=q.body, a=reveal.answer;
  const text=x=>quizLabel(x)?esc(x):'—';
  const explain=typeof reveal.explain==='string'?`<p>${esc(reveal.explain)}</p>`:'';
  const result=html=>`<div data-quiz-reveal>${html}${explain}</div>`;
  if (q.status==='draft' && q.type==='case' && quizList(b.subs,2,4) && Array.isArray(a))
    return result(b.subs.map((sub,i)=>sub && sub.type!=='case'?`<p>${i+1}. ${text(sub.q)}</p>`+
      quizRevealHtml({type:sub.type,body:sub},{answer:a[i],explain:sub.explain,points:sub.points,outcomes:sub.outcomes}):'').join(''));
  if (!quizBodyOk(q)) return result('');
  let answer='';
  const option=(list,i)=>quizIndex(i,list)?text(list[i]):'—';
  switch(q.type) {
    case 'single':answer=option(b.options,a?.index);break;
    case 'multi':if (Array.isArray(a?.indices)) answer=a.indices.map(i=>option(b.options,i)).join('、');break;
    case 'hot':if (Array.isArray(a?.ids)) {
      const names=new Map(quizDiagram(b).flat().map(o=>[o.id,o.label]));
      answer=a.ids.map(id=>text(names.get(id)??id)).join('、');
    } break;
    case 'tf':if (typeof a?.value==='boolean') answer=a.value?'对':'不对'+
      (b.reasons?.length && a.reason!=null?' · '+option(b.reasons,a.reason):'');break;
    case 'blank':if (Array.isArray(a)) answer=a.map((x,i)=>`第 ${i+1} 空 · ${Array.isArray(x?.accept)?
      x.accept.map(text).join(' / '):text(x?.num)+(Number.isFinite(x?.tol)?' ± '+(x.tol*100)+'%':'')}`).join('<br>');break;
    case 'order':if (Array.isArray(a?.order)) answer=a.order.map(i=>option(b.items,i)).join(' → ');break;
    case 'match':if (a?.pairs) answer=b.left.map((v,i)=>text(v)+' → '+option(b.right,a.pairs[i])).join('<br>');break;
    case 'grid':if (Array.isArray(a?.cells)) answer=b.rows.map((r,i)=>text(r)+' · '+
      b.cols.map((c,j)=>text(c[0])+' '+option(c[1],a.cells[i]?.[j])).join('，')).join('<br>');break;
    case 'short':{
      const points=reveal.points;
      if (Array.isArray(points)) answer=points.map(p=>{
        const scored=typeof p?.hit==='boolean';
        const info=scored && p.quote?'「'+text(p.quote)+'」':!scored && Array.isArray(p?.rubric)?p.rubric.map(text).join('、'):'';
        return `<span class="pill2 ${scored?(p.hit?'run':'bad2'):''}">${scored?(p.hit?'命中':'缺失'):''} ${text(p?.label)}</span> ${info}`;
      }).join('<br>');
      break;
    }
    case 'crash':{
      if (!Number.isInteger(a?.gap)) break;
      answer=a.gap===b.steps.length?'全部完成后':`第 ${a.gap+1} 步之前`;
      const outcomes=reveal.outcomes;
      if (Array.isArray(outcomes) && outcomes.length===b.steps.length+1) {
        answer+=`<div class="cexp">${outcomes.map((o,i)=>`<button type="button" class="link small${a.gap===i?' on':''}" aria-pressed="${a.gap===i}" data-quiz-peek="${i}">位置 ${i+1}</button>`).join(' ')}
          ${outcomes.map((o,i)=>`<p class="small" data-quiz-outcome="${i}" ${a.gap===i?'':'hidden'}>${text(o)}</p>`).join('')}</div>`;
      }
      break;
    }
  }
  return result(answer?`<b>${q.type==='short'?'要点':'参考答案'}</b> · ${answer}`:'');
}
document.addEventListener('click',e=>{
  const btn=e.target.closest?.('[data-quiz-peek]');
  if (!btn) return;
  const root=btn.closest('.cexp');
  root.querySelectorAll('[data-quiz-peek]').forEach(x=>{
    x.classList.toggle('on',x===btn);x.setAttribute('aria-pressed',String(x===btn));
  });
  root.querySelectorAll('[data-quiz-outcome]').forEach(x=>x.hidden=x.dataset.quizOutcome!==btn.dataset.quizPeek);
});
