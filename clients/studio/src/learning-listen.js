/* L-08. Listening to a section or chapter, and blackboard lessons (m31 §4.8.7, §4.9).
 * Speech is the browser's own; nothing is sent anywhere. Without a voice the timing still runs,
 * so a lesson plays as captions. */
const VOICE_KEY = 'mantle.voice';
const voicePref = (()=>{
  let kept = {};
  try { kept = JSON.parse(localStorage.getItem(VOICE_KEY)) || {} } catch { /* unreadable settings */ }
  return {rate:Math.min(1.6,Math.max(.6,Number(kept.rate)||1)), name:typeof kept.name==='string'?kept.name:'',
    steps:kept.steps!==false};
})();
const keepVoice = ()=>{ try { localStorage.setItem(VOICE_KEY,JSON.stringify(voicePref)) } catch { /* private mode */ } };
const spoken = text => markText(text).replace(/\$([^$]+)\$/g,'$1').replace(/√/g,'根号 ').replace(/→/g,'，然后 ')
  .replace(/×/g,'乘').replace(/≤/g,'小于等于').replace(/≥/g,'大于等于').replace(/ᵀ/g,' 转置').replace(/−∞/g,'负无穷').trim();
const speech = ()=>'speechSynthesis' in window ? window.speechSynthesis : null;
const chineseVoices = ()=>(speech()?.getVoices()||[]).filter(v=>/^(zh|cmn|yue)/i.test(v.lang));
// Long utterances are cut off by some browsers, so speak a few clauses at a time.
function clauses(text) {
  const out=[];
  for (const part of spoken(text).split(/(?<=[。！？；!?;\n])/)) {
    let rest=part.trim();
    while (rest.length>110) {
      const cut=Math.max(rest.lastIndexOf('，',110),rest.lastIndexOf(',',110),rest.lastIndexOf(' ',110));
      out.push(rest.slice(0,cut>20?cut+1:110)); rest=rest.slice(cut>20?cut+1:110).trim();
    }
    if (rest) out.push(rest);
  }
  return out;
}
let talk = null;
function hushVoice() {
  if (!talk) return;
  const t=talk; talk=null;
  clearTimeout(t.timer); speech()?.cancel(); t.done(false);
}
/* Resolves true when the text was read to its end, false when something stopped it. */
async function sayText(text) {
  hushVoice();
  for (const line of clauses(text)) {
    const ended = await new Promise(done=>{
      const t=talk={done:ok=>done(ok),timer:0}, next=()=>{ if (talk!==t) return; clearTimeout(t.timer); talk=null; done(true) };
      const pace=Math.max(1200,line.length*230/voicePref.rate), engine=speech();
      if (!engine || !window.SpeechSynthesisUtterance) { t.timer=setTimeout(next,pace); return }
      const u=t.u=new SpeechSynthesisUtterance(line);
      u.lang='zh-CN'; u.rate=voicePref.rate;
      const voice=chineseVoices().find(v=>v.name===voicePref.name);
      if (voice) { u.voice=voice; u.lang=voice.lang }
      let started=false;
      u.onstart=()=>{ started=true };
      u.onend=next;
      u.onerror=()=>{ if (talk===t) { clearTimeout(t.timer); t.timer=setTimeout(next,pace) } };
      engine.cancel(); engine.speak(u);
      // A silent engine keeps the reading pace; one that forgets to end is moved on.
      t.timer=setTimeout(()=>{ if (started) t.timer=setTimeout(next,pace*2+4000); else next() },pace);
    });
    if (!ended) return false;
  }
  return true;
}

/* ---------- reading a section aloud ---------- */
let listening = null;
function sectionLines(r,k) {
  const lines=[];
  r.sections[k].blocks.forEach((b,j)=>{
    const at='[data-eblock="'+k+':'+j+'"]';
    if (b.t==='p') b.s.forEach((s,n)=>lines.push({text:s.text,on:'[data-msentence="'+[k,j,n].join(':')+'"]'}));
    else if (b.t==='list') lines.push({text:b.items.join('。'),on:at});
    else if (b.t==='flow') lines.push({text:b.title+'。'+b.steps.map(x=>x.join('，')).join('。'),on:at});
    else if (['sum','note','ans30'].includes(b.t))
      lines.push({text:({sum:'小结。',note:'易错。',ans30:'面试怎么答。'})[b.t]+b.text,on:at});
    else if (b.t==='fig' && voicePref.steps) {
      const v=getLearningVisuals(r.book.space_id).find(x=>[x.id,x.key].includes(b.visual_id) && x.status==='approved');
      v?.spec.steps.forEach((s,i)=>{
        const text=v.explanation?.steps?.[i]||s.say||s.caption;
        if (typeof text==='string' && text.trim()) lines.push({text,fig:[k,j,i],on:at});
      });
    }
  });
  return lines.filter(l=>spoken(l.text));
}
function paintListening() {
  document.querySelectorAll('[data-live-book] [data-listen=section]').forEach(b=>{
    const on=!!listening && listening.k===Number(b.dataset.i);
    b.setAttribute('aria-pressed',on);
    b.innerHTML=ic(on?'stop':'speaker',14)+(on?'停止':'听这一节');
  });
  const all=document.querySelector('[data-live-book] [data-listen=chapter]');
  if (all) all.innerHTML=ic(listening?.chain?'stop':'speaker',13)+(listening?.chain?'停止朗读':'从头听这一章');
}
function stopListening() {
  const had=listening; listening=null;
  if (had) hushVoice();
  document.querySelectorAll('[data-live-book] .speaking').forEach(el=>el.classList.remove('speaking'));
  if (had) paintListening();
}
async function listenFrom(r,k,chain) {
  stopListening();
  const run=listening={r,k,chain}, live=()=>listening===run && activeReader(r) && document.querySelector('[data-live-book]');
  const still=matchMedia('(prefers-reduced-motion: reduce)').matches;
  for (;run.k<r.sections.length;run.k++) {
    paintListening();
    for (const line of [{text:r.sections[run.k].title},...sectionLines(r,run.k)]) {
      if (!live()) return stopRun(run);
      document.querySelectorAll('[data-live-book] .speaking').forEach(el=>el.classList.remove('speaking'));
      const el=line.on && document.querySelector('[data-live-book] '+line.on);
      if (el) { el.classList.add('speaking'); el.scrollIntoView({block:'center',behavior:still?'auto':'smooth'}) }
      if (line.fig) {
        const frame=document.querySelector(`[data-live-book] iframe[data-section="${r.sections[line.fig[0]].id}"][data-block="${line.fig[1]}"]`);
        figurePorts.get(frame)?.postMessage({seek:line.fig[2],elements:[]});
      }
      if (!await sayText(line.text)) return stopRun(run);
    }
    if (!chain) break;
  }
  stopRun(run);
}
const stopRun = run=>{ if (listening===run) stopListening() };
const listenButton = k=>{
  const on=listening && listening.r===reader && listening.k===k;
  return `<button class="tool" data-listen="section" data-i="${k}" aria-pressed="${!!on}">${ic(on?'stop':'speaker',14)}${on?'停止':'听这一节'}</button>
    <button class="tool" data-listen="board" data-i="${k}">${ic('board',14)}板书讲解</button>`;
};
const listenChapter = ()=>`<button class="btn sm2" data-listen="chapter">${ic(listening?.chain?'stop':'speaker',13)}${listening?.chain?'停止朗读':'从头听这一章'}</button>`;

/* ---------- blackboard lessons ---------- */
let board = null;
const INK = {hi:'#ffd36b',note:'#ffd36b',o:'#8be0b8',teal:'#8be0b8',x:'#ff8a8a',q:'#9fd3ff',k:'#f4a65c',v:'#c7b4f3'};
const boardNumber = n=>Number.isFinite(n)?Math.round(n*100)/100:0;
function boardMark(m,grids) {
  if (!Array.isArray(m)) return '';
  const [kind,...a]=m, n=i=>boardNumber(a[i]);
  const words=(x,y,text,cls='bt')=>`<text x="${x}" y="${y}" class="${cls}">${esc(String(text??''))}</text>`;
  if (kind==='t') return words(n(0),n(1),a[2],a[3]?'bh':'bt');
  if (kind==='l') return `<path d="M${n(0)} ${n(1)}L${n(2)} ${n(3)}" class="bl"/>`;
  if (kind==='a') return `<path d="M${n(0)} ${n(1)}L${n(2)} ${n(3)}" class="ba" marker-end="url(#board-tip)"/>`;
  if (kind==='b') return `<rect x="${n(0)}" y="${n(1)}" width="${Math.max(1,n(2))}" height="${Math.max(1,n(3))}" rx="6" class="bb"/>`+
    (a[4]?words(n(0)+12,n(1)+n(3)/2+5,a[4]):'');
  if (kind==='r') return `<circle cx="${n(0)}" cy="${n(1)}" r="${Math.max(1,n(2))}" class="bc"/>`;
  if (kind==='k' && Array.isArray(a[2])) {
    const wide=Math.max(30,...a[2].map(x=>String(x).length*9+16));
    return a[2].map((key,i)=>`<rect x="${n(0)+i*wide}" y="${n(1)}" width="${wide}" height="28" class="bb"/>`+
      words(n(0)+i*wide+8,n(1)+19,key)).join('');
  }
  if (kind==='g') {
    const [x,y,rows,cols,size]=[n(0),n(1),Math.min(12,n(2)),Math.min(16,n(3)),n(4)];
    grids.push({x,y,size});
    let out='';
    for (let i=0;i<rows*cols;i++) out+=`<rect x="${x+(i%cols)*size}" y="${y+Math.floor(i/cols)*size}" width="${size}" height="${size}" class="bb"/>`;
    return out;
  }
  const g=kind==='f' && grids[a[0]];
  return g ? `<rect x="${g.x+n(2)*g.size+1}" y="${g.y+n(1)*g.size+1}" width="${Math.max(1,g.size-2)}" height="${Math.max(1,g.size-2)}" fill="${INK[a[3]]||'#55675d'}" fill-opacity=".75"/>` : '';
}
function boardSvg(beats,at) {
  const grids=[];
  const body=beats.slice(0,at+1).map((beat,i)=>`<g class="${i===at?'draw':''}">${beat[3].map(m=>boardMark(m,grids)).join('')}</g>`).join('');
  return `<svg viewBox="0 0 640 360" role="img" aria-label="板书第 ${at+1} 拍，共 ${beats.length} 拍"><defs><marker id="board-tip" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 8 4 0 8z" fill="#ffd36b"/></marker></defs>${body}</svg>`;
}
const validLesson = (l,section)=>readerId(l?.id) && l.section_id===section.id && typeof l.title==='string' &&
  Array.isArray(l.beats) && l.beats.length>0 && l.beats.every(b=>Array.isArray(b) && typeof b[2]==='string' && Array.isArray(b[3]));
const boardLive = b=>b && board===b && activeReader(b.r) && b.box.isConnected;
function closeBoard() {
  const b=board; board=null;
  if (!b) return;
  if (b.play) hushVoice();
  b.box.remove();
  if (b.origin?.isConnected) b.origin.focus?.({preventScroll:true});
}
async function openBoard(r,k,origin) {
  stopListening(); closeBoard(); closeReaderPop();
  const box=Object.assign(document.createElement('div'),{id:'lboard',className:'lmodal'});
  const b=board={r,s:r.sections[k],origin,box,rows:null,row:0,at:0,play:false,note:'',busy:false};
  box.setAttribute('role','dialog'); box.setAttribute('aria-modal','true'); box.setAttribute('aria-label','板书讲解');
  document.body.append(box);
  paintBoard(b);
  await readBoard(b);
}
async function readBoard(b) {
  b.error=false; paintBoard(b);
  try {
    const rows=await API.get('/v1/learning/sections/'+b.s.id+'/lessons');
    await learningOwner(b.r.owner);
    if (!boardLive(b)) return;
    b.rows=rows.filter(l=>validLesson(l,b.s)); b.row=Math.max(0,b.rows.length-1); b.at=0;
  } catch { if (!boardLive(b)) return; b.error=true }
  paintBoard(b);
}
const boardBots = ()=>LIVE.bots.filter(x=>dutyBot(x.id) && x.status==='active');
function paintBoard(b) {
  if (!boardLive(b)) return;
  const lesson=b.rows?.[b.row], close=`<button class="iconbtn sm" data-board="close" aria-label="关闭">${ic('x',16)}</button>`;
  const keep=b.box.contains(document.activeElement) ? document.activeElement.dataset.board : 'close';
  const assigned=DUTY.assigned?.['learning.voice'], bots=boardBots();
  const make=`<form data-board-form class="fgact" style="flex-wrap:wrap;gap:8px"><label class="small">负责板书的 Bot
      <select class="ansbot" name="bot" aria-label="板书 Bot" ${b.busy?'disabled':''}><option value="">选择 Bot</option>${bots.map(x=>
      `<option value="${esc(x.id)}" ${x.id===(b.bot||assigned)?'selected':''}>${esc(dutyLabel(x.id))}</option>`).join('')}</select></label>
    <input class="field" name="ask" maxlength="200" placeholder="想重点讲什么（可留空）" aria-label="板书要求" style="flex:1;min-width:180px" ${b.busy?'disabled':''}>
    <button class="btn ${lesson?'':'primary'} sm2" ${b.busy?'disabled':''}>${lesson?'再做一份':'生成板书'}</button></form>`;
  const say=lesson?.beats[b.at]?.[2];
  b.box.innerHTML=`<div class="lmbox dark-board" style="max-width:820px"><div class="lmh"><h3>板书讲解 · ${esc(lesson?.title||b.s.title)}</h3>
      ${lesson?`<span class="pill2 queue">${b.at+1}/${lesson.beats.length} 拍</span>`:''}${close}</div>
    ${b.error?uiState('error','板书没有读出来',{action:'<button class="btn sm2" data-board="reload">重试</button>'}):
      !b.rows?uiState('loading','正在读取板书…',{lines:4}):
      lesson?`<div class="blackboard">${boardSvg(lesson.beats,b.at)}</div><p class="pcap" aria-live="polite">${readerText(say)}</p>
        <div class="pctl"><button class="btn primary sm2" data-board="play">${ic(b.play?'pause2':'play',13)}${b.play?'暂停':'播放'}</button>
          <button class="iconbtn sm" data-board="back" aria-label="上一拍" ${b.at?'':'disabled'}>‹</button><button class="iconbtn sm" data-board="next" aria-label="下一拍" ${b.at<lesson.beats.length-1?'':'disabled'}>›</button>
          ${b.rows.length>1?`<select class="ansbot" data-board-row aria-label="选择板书">${b.rows.map((l,i)=>`<option value="${i}" ${i===b.row?'selected':''}>${i+1}. ${esc(l.title)}</option>`).join('')}</select>`:''}
          <button class="link small" data-board="delete" style="margin-left:auto" ${b.busy?'disabled':''}>删除这份板书</button></div>`:
      uiState('empty','这一节还没有板书',{icon:'board',hint:'Bot 会按正文分 4–12 拍画出来，每拍只多一个新元素。生成后就在这里播放。'})}
    ${b.rows&&!b.error?make:''}<p class="small" role="status">${esc(b.note)}</p></div>`;
  (b.box.querySelector('[data-board="'+keep+'"]:not(:disabled)')||b.box.querySelector('[data-board=close]')).focus({preventScroll:true});
}
async function playBoard(b) {
  const lesson=b.rows[b.row];
  if (b.at>=lesson.beats.length-1) b.at=0;
  const run=b.play={};
  while (boardLive(b) && b.play===run) {
    paintBoard(b);
    const began=Date.now(), beat=lesson.beats[b.at];
    if (!await sayText(beat[2])) { if (b.play===run) { b.play=false; paintBoard(b) } return }
    const rest=Math.min(20000,Number(beat[1])*1000||0)-(Date.now()-began);
    if (rest>0) await new Promise(ok=>setTimeout(ok,rest));
    if (!boardLive(b) || b.play!==run) return;
    if (b.at>=lesson.beats.length-1) break;
    b.at++;
  }
  if (b.play===run) { b.play=false; paintBoard(b) }
}
const pauseBoard = b=>{ if (b.play) { b.play=false; hushVoice() } };
async function makeBoard(b,bot,instruction) {
  const duty='learning.voice', assigned=DUTY.assigned?.[duty]||null;
  const say=text=>{ b.note=text; paintBoard(b) };
  if (!bot) return say('请选择 Bot');
  if (bot!==assigned && !confirm('将「'+dutyBot(bot).name+'」设为板书的负责 Bot 并生成这份板书？')) return;
  pauseBoard(b); b.busy=true; b.bot=bot; say('正在提交…');
  try {
    await learningOwner(b.r.owner);
    if (bot!==assigned) {
      const team=await API.get('/v1/duties');
      if (!boardLive(b)) return;
      if ((team[duty]||null)!==assigned) throw {status:409};
      const saved=await API.req('PUT','/v1/duties/assignments/'+duty,{bot_id:bot});
      if (saved.bot_id!==bot) throw Error();
      DUTY.assigned[duty]=bot;
    }
    if (!boardLive(b)) return;
    let task=await API.post('/v1/duties/tasks',{duty,target_id:b.s.id,...(instruction?{instruction}:{})});
    const id=task?.id;
    for (let n=0;boardLive(b);n++) {
      if (!readerId(id) || task.id!==id || task.duty!==duty || task.subject?.section_id!==b.s.id) throw Error();
      if (task.status==='done') { b.busy=false; b.note='板书已生成'; return void await readBoard(b) }
      if (!['running','queued','waiting'].includes(task.status) || n>=100) {
        b.busy=false; return say('任务状态 · '+(DUTY_STATE[task.status]||'请核对')+'。可在生成工坊查看进度。');
      }
      if (!n) say('正在生成板书，可以先关闭窗口，完成后再打开。');
      await new Promise(ok=>setTimeout(ok,3000));
      if (!boardLive(b)) return;
      task=await API.get('/v1/duties/tasks/'+id);
    }
  } catch (e) {
    if (!boardLive(b)) return;
    b.busy=false;
    say(e.status===409?'正文或分工已变化，请重新打开。':e.status===429?'当前请求过多，请稍后再试。':'没能确认生成结果，请到生成工坊核对。');
  }
}
async function dropBoard(b) {
  const lesson=b.rows[b.row];
  if (!confirm('删除「'+lesson.title+'」这份板书？不能恢复。')) return;
  pauseBoard(b); b.busy=true;
  try { await learningOwner(b.r.owner); await API.req('DELETE','/v1/learning/lessons/'+lesson.id); b.note='已删除' }
  catch (e) { b.note=e.status===404?'这份板书已不存在':'没能删除，请重试' }
  b.busy=false;
  if (boardLive(b)) await readBoard(b);
}

/* ---------- voice settings ---------- */
function openVoice() {
  document.getElementById('lvoice')?.remove();
  const d=Object.assign(document.createElement('div'),{id:'lvoice',className:'lmodal'}), voices=chineseVoices();
  d.setAttribute('role','dialog'); d.setAttribute('aria-modal','true'); d.setAttribute('aria-label','配音设置');
  d.innerHTML=`<div class="lmbox" style="max-width:560px"><div class="lmh"><h3>配音设置</h3><button class="iconbtn sm" data-voice="close" aria-label="关闭">${ic('x',16)}</button></div>
    <label class="small">音色 <select class="field" name="name" ${voices.length?'':'disabled'}><option value="">系统默认中文</option>${voices.map(v=>
      `<option ${v.name===voicePref.name?'selected':''} value="${esc(v.name)}">${esc(v.name)}</option>`).join('')}</select></label>
    <label class="small" style="display:flex;gap:10px;align-items:center">语速 <b class="num">${voicePref.rate.toFixed(1)}×</b><input type="range" name="rate" min="0.6" max="1.6" step="0.1" value="${voicePref.rate}" style="flex:1"></label>
    <label class="chk"><input type="checkbox" name="steps" ${voicePref.steps?'checked':''}> 朗读时连同图解的逐步讲解</label>
    <p class="small muted" style="margin:0">${speech()?'使用浏览器自带的语音，免费，文字不会离开这台设备。'+(voices.length?'':'这个浏览器没有列出中文音色，会用系统默认。'):'这个浏览器没有语音功能，会按阅读速度只显示字幕。'}</p>
    <button class="btn sm2" data-voice="try">${ic('speaker',14)}试听</button></div>`;
  const change=()=>{
    const f=n=>d.querySelector('[name='+n+']');
    Object.assign(voicePref,{name:f('name').value,rate:Number(f('rate').value),steps:f('steps').checked});
    d.querySelector('.num').textContent=voicePref.rate.toFixed(1)+'×'; keepVoice();
  };
  d.addEventListener('input',change); d.addEventListener('change',change);
  document.body.append(d);
  d.querySelector('[data-voice=close]').focus();
}
function closeVoice() { document.getElementById('lvoice')?.remove(); if (!listening && !board?.play) hushVoice() }

document.addEventListener('click',e=>{
  if (!LIVE.on) return;
  const voice=e.target.closest('[data-act=lVoice],[data-voice]');
  if (voice) {
    e.stopImmediatePropagation();
    if (voice.dataset.voice==='close') closeVoice();
    else if (voice.dataset.voice==='try') { stopListening(); if (board) pauseBoard(board); void sayText('B 加树的一次查询，只读三页。') }
    else openVoice();
    return;
  }
  const listen=e.target.closest('[data-live-book] [data-listen]'), r=reader;
  if (listen && activeReader(r) && r.sections?.length) {
    const k=Number(listen.dataset.i), what=listen.dataset.listen;
    if (what==='board') { if (r.sections[k]) void openBoard(r,k,listen) }
    else if (what==='chapter') listening?.chain ? stopListening() : void listenFrom(r,0,true);
    else if (r.sections[k]) listening?.k===k ? stopListening() : void listenFrom(r,k,false);
    return;
  }
  const b=board, act=e.target.closest('#lboard [data-board]')?.dataset.board;
  if (!b || !act) return;
  if (act==='close') return closeBoard();
  if (!boardLive(b)) return;
  if (act==='reload') return void readBoard(b);
  if (act==='delete') return void dropBoard(b);
  const last=b.rows[b.row].beats.length-1, playing=!!b.play;
  if (act==='play' && !playing) return void playBoard(b);
  pauseBoard(b);
  if (act==='next') b.at=Math.min(last,b.at+1);
  if (act==='back') b.at=Math.max(0,b.at-1);
  paintBoard(b);
},true);
document.addEventListener('submit',e=>{
  const form=e.target.closest('[data-board-form]');
  if (!form) return;
  e.preventDefault();
  if (boardLive(board) && !board.busy)
    void makeBoard(board,form.elements.namedItem('bot').value,form.elements.namedItem('ask').value.trim());
});
document.addEventListener('change',e=>{
  if (!e.target.matches('[data-board-row]') || !boardLive(board)) return;
  pauseBoard(board); board.row=Number(e.target.value); board.at=0; paintBoard(board);
});
document.addEventListener('keydown',e=>{
  if (e.key!=='Escape') return;
  if (document.getElementById('lvoice')) { e.stopPropagation(); closeVoice() }
  else if (board) { e.stopPropagation(); closeBoard() }
  else if (listening) stopListening();
},true);
addEventListener('pagehide',()=>{ stopListening(); closeBoard(); hushVoice() });
