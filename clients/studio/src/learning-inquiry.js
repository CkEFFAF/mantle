// L-06. Reuse the prototype's selection popover. No question, reply, or
// rewrite input is placed in the layout, the sample reader or browser storage.
let readerPop = null;
function closeReaderPop() {
  const p=readerPop;
  if (!p) return;
  readerPop=null;
  p.watch.disconnect(); p.box.remove();
  if (p.origin?.isConnected) p.origin.focus?.({preventScroll:true});
}
function currentReaderPop(p) {
  return p===readerPop && activeReader(p.r) && S.ws==='learning' && !S.readerView &&
    p.box.isConnected && p.r.sections?.includes(p.s) && document.querySelector('[data-live-book]');
}
function startReaderPop(r,k,j,element,title) {
  const s=r?.sections?.[k];
  if (!activeReader(r) || S.ws!=='learning' || S.readerView || !s?.blocks[j]) return;
  closeReaderPop();
  const box=document.createElement('div');
  document.getElementById('askans')?.remove();
  box.id='askans'; box.dataset.readerPop=''; box.setAttribute('role','dialog');
  box.setAttribute('aria-label',title);
  const origin=element instanceof Element?element:null;
  const rect=origin ? origin.getBoundingClientRect() : element;
  const watch=new MutationObserver(()=>{ if (p===readerPop && !currentReaderPop(p)) closeReaderPop() });
  const p=readerPop={r,s,k,j,box,rect,origin,watch,history:[],draft:'',error:'',busy:false};
  document.body.appendChild(box);
  watch.observe(document.getElementById('main'),{subtree:true,childList:true});
  box.addEventListener('keydown',e=>{
    if (e.key==='Escape' && !e.isComposing) { e.preventDefault(); closeReaderPop() }
    e.stopPropagation();
  });
  box.addEventListener('click',e=>{
    e.stopPropagation();
    const action=e.target.closest('[data-qact]')?.dataset.qact;
    if (action==='close') closeReaderPop();
    else if (action && currentReaderPop(p) && !p.busy) transferReaderAnswer(p,action);
  });
  return p;
}
const readerPopExit='<button class="iconbtn sm" data-qact="close" aria-label="关闭">'+ic('x',14)+'</button>';
function placeReaderPop(p) {
  const b=p.box, r=p.rect, w=Math.min(410,innerWidth-16);
  b.style.cssText='width:'+w+'px;overflow-wrap:anywhere;overflow:auto';
  b.style.left=Math.max(8,Math.min(innerWidth-w-8,r.left))+'px';
  b.style.top=Math.max(8,Math.min(innerHeight-b.offsetHeight-8,
    r.bottom+8+b.offsetHeight<innerHeight?r.bottom+8:r.top-b.offsetHeight-8))+'px';
  const list=b.querySelector('.ansb');
  if (list) list.scrollTop=list.scrollHeight;
}
// 0007 §4.2 / §7.1: the question opens a quick thread with the chosen bot, whatever it runs on.
function readerResponders() {
  const domain=LIVE.scope.learning;
  return ['study-coach','research-partner','reviewer'].map(slug=>LIVE.bots.find(b=>
    b.slug===slug && dutyMember(b.id) && b.status==='active' &&
    domain && b.projects?.some(x=>x===domain || x.startsWith(domain+'/')))).filter(Boolean);
}
function openReaderQuestion(r,k,j,element,chosen,{draft='',reply=null,polish=false}={}) {
  const s=r.sections[k], b=s.blocks[j], first=b.s?.[0];
  if (!chosen && !first?.sid) return;
  const p=startReaderPop(r,k,j,element,'就地问答');
  if (!p) return;
  p.anchor=chosen || {chapter_id:r.chapter.id,section_id:s.id,block_idx:j,
    sid:first.sid,offset:0,quote:markText(first.text)};
  p.quote=p.anchor.kind==='visual' ? (b.caption||'图解')+' · 第 '+(p.anchor.step+1)+' 步' : p.anchor.quote;
  p.bots=readerResponders();
  p.bot=p.bots[0]?.id;
  Object.assign(p,{draft,reply,polish});
  renderReaderQuestion(p);
}
function renderReaderQuestion(p) {
  const {box,bot,bots,busy,history}=p, off=busy||!bot?'disabled':'';
  box.innerHTML=`<div class="ansh"><span>问</span><select aria-label="回答者" class="ansbot" style="max-width:42%" ${off}>
    ${bots.map(b=>`<option value="${esc(b.id)}" ${bot===b.id?'selected':''}>${esc(b.name)}</option>`).join('')}</select>
    <span class="small muted" style="flex:1">${p.thread?'临时对话 · 7 天无活动后清理':'临时对话，可转存'}</span>${readerPopExit}</div>
    <blockquote class="ansq" style="overflow:auto;max-height:88px;flex-shrink:0">${esc(p.quote)}</blockquote>
    <div class="ansb" aria-live="polite">${history.map(t=>`<div class="mine" style="align-self:flex-end">${esc(t.question)}</div>
      <div class="ansa"><p style="white-space:pre-wrap">${esc(t.answer)}</p></div>`).join('')}
    ${p.source?`<div class="small muted">${esc(p.source)}</div>`:''}
    ${busy?'<div class="muted"><span class="dotpulse"></span> 正在回答…</div>':''}
    ${!bot?'<span>学习工作面暂无可用的学习教练、研究伙伴或审校 Bot。</span>':''}
    ${p.error?`<span role="alert">${esc(p.error)}</span>`:''}</div>
    <form class="ansf"><input class="field" style="min-width:0" maxlength="2400" autocomplete="off" aria-label="问题" placeholder="${history.length?'追问…':'这里是什么意思？'}" ${off}>
    <button class="send" type="submit" aria-label="提问" ${off}>${ic('up',15,2)}</button></form>
    ${p.thread&&!busy?`<div class="ansact">${history.length?`${p.reply?'<button class="btn primary sm2" data-qact="reply">写进批注的回复</button>':
      p.polish?'<button class="btn primary sm2" data-qact="add">用作补充草稿</button>':'<button class="btn sm2" data-qact="mark">存为批注</button>'}
    <button class="btn sm2" data-qact="note">存为笔记</button>
    <button class="btn sm2" data-qact="card">做成复习卡</button>`:''}${p.kept?'<span class="small muted">已转存为会话</span>':
    '<button class="btn sm2" data-qact="keep">转存为会话</button>'}</div>`:''}`;
  const input=box.querySelector('input');
  input.value=p.draft;
  input.oninput=()=>{p.draft=input.value};
  box.querySelector('select').onchange=e=>{
    if (busy) return;
    p.bot=e.target.value; p.history=[]; p.source=p.error=''; p.thread=null; p.kept=false;
    renderReaderQuestion(p);
  };
  box.querySelector('form').onsubmit=e=>{e.preventDefault();void submitQuestion(p)};
  placeReaderPop(p);
  if (!off) input.focus({preventScroll:true});
  else box.querySelector('[data-qact="close"]').focus({preventScroll:true});
}
// Wait for the bot's reply in the quick thread: the newest finished assistant message after ours.
async function awaitReaderReply(p,after) {
  const until=Date.now()+180000;
  while (Date.now()<until) {
    await new Promise(ok=>setTimeout(ok,1500));
    if (!currentReaderPop(p)) return null;
    const rows=await API.get('/v1/conversations/'+p.thread+'/messages?limit=50');
    if (!Array.isArray(rows)) throw Error();
    const mine=rows.findIndex(m=>m.id===after);
    const reply=mine<0?null:rows.slice(mine+1).find(m=>m.author_kind==='bot' && m.author_id===p.bot);
    if (reply?.status==='complete') {
      const text=textOf(reply);
      if (text.trim()) return {text,id:reply.id};
      throw Error();
    }
    if (reply?.status==='failed' || reply?.status==='redacted') throw Error();
  }
  throw Object.assign(Error(),{status:504});
}
async function submitQuestion(p) {
  const question=p.draft.trim();
  if (!currentReaderPop(p) || p.busy || !question || !p.bot) return;
  p.busy=true; p.error=''; renderReaderQuestion(p);
  try {
    await learningOwner(p.r.owner);
    if (!currentReaderPop(p)) return;
    let sent;
    if (!p.thread) {
      const res=await API.post('/v1/learning/ask',{book_id:p.r.book.id, bot_id:p.bot,
        anchor:p.anchor,expected_revision:p.s.revision,question});
      if (!currentReaderPop(p)) return;
      if (res.bot_id!==p.bot || !researchId(res.conversation_id) || !researchId(res.message_id) ||
          typeof res.source_quote!=='string' || typeof res.source_title!=='string') throw Error();
      p.thread=res.conversation_id; sent=res.message_id;
      p.source=res.source_quote?'出处 · '+res.source_title+'「'+res.source_quote+'」':'';
    } else {
      const msg=await API.post('/v1/conversations/'+p.thread+'/messages',{content:[{type:'text',text:question}]});
      if (!researchId(msg?.id)) throw Error();
      sent=msg.id;
    }
    p.draft='';
    const answer=await awaitReaderReply(p,sent);
    if (answer===null || !currentReaderPop(p)) return;
    await learningOwner(p.r.owner);
    if (!currentReaderPop(p)) return;
    p.history.push({question,answer:answer.text,message:answer.id});
  } catch (e) {
    if (!currentReaderPop(p)) return;
    if ([401,403,404].includes(e.status)) { closeReaderPop(); return readerFailure(p.r) }
    p.error=e.status===409?'正文或回答者已变化，请重新打开。':e.status===429?
      '已达到提问频率或用量限制，请稍后重试。':e.status===504?'回答还没到，可稍后在转存的会话里查看。':'没有收到回答，请核对后重试。';
  }
  p.busy=false;
  if (currentReaderPop(p)) renderReaderQuestion(p);
}
async function keepReaderThread(p) {
  if (!p.thread || p.kept) return;
  p.busy=true; renderReaderQuestion(p);
  try {
    const kept=await API.post('/v1/conversations/'+p.thread+'/keep',{});
    if (kept?.id!==p.thread) throw Error();
    p.kept=true; toast('已转存为会话');
  } catch { toast('没能转存，可能已过期') }
  p.busy=false;
  if (currentReaderPop(p)) renderReaderQuestion(p);
}
function transferReaderAnswer(p,action) {
  if (action==='keep') return void keepReaderThread(p);
  const turn=p.history.at(-1);
  if (!turn) return;
  const text=turn.question+'\n'+turn.answer, r=p.r;
  if (action==='reply') {
    const row=p.reply;
    closeReaderPop();
    void writeReaderMark(r,r.marks,{anchor:row.anchor,reply:row,message:turn.message});
  } else if (action==='add') {
    const {k,j}=p;
    closeReaderPop(); openReaderEdit(r,k,j,'add',turn.answer.slice(0,2000));
  } else if (action==='card') {
    openReaderCard(r,p.k,p.j,p.rect,turn.question,turn.answer);
  } else if (action==='mark') {
    if (!mayAddMark(r.marks)) return;
    const {figure_id,...anchor}=p.anchor;
    closeReaderPop(); markForm(r.marks,anchor,turn.answer);
  } else if (action==='note') {
    closeReaderPop(); openLiveNote(r.book.space_id,text,'answer');
  } else if (action==='chat') {
    const cid=LIVE.keyOf[p.bot];
    if (!cid || cid==='g' || LIVE.idOf[cid]!==p.bot || !WS.learning.convs.some(c=>c.id===cid))
      return toast('此 Bot 暂不可用');
    closeReaderPop(); syncDraftRoom();
    S.conv.learning=cid; S.asst=true; S.atab='chat'; S.fs=null;
    render();
    const input=document.getElementById('ask');
    input.value+=(input.value?'\n':'')+p.quote+'\n'+text;
    input.focus();
    void loadMessages('learning',cid).catch(()=>toast('消息加载失败，草稿已保留'));
  }
}
// A review card is a point of the space: the question is its name, the answer its gist.
// Adding it to the queue records no rating, so it says nothing about mastery.
function openReaderCard(r,k,j,rect,question,answer) {
  const p=startReaderPop(r,k,j,rect,'做成复习卡');
  if (!p) return;
  p.box.innerHTML=`<div class="ansh"><b style="flex:1">做成复习卡</b>${readerPopExit}</div>
    <form class="ansb"><label>正面 · 问题<input class="field" name="label" maxlength="60" required autocomplete="off" style="width:100%"></label>
      <label>背面 · 答案（最多 400 字）<textarea class="cmta" name="gist" maxlength="400" rows="6" required></textarea></label>
      <span class="small muted">会作为知识点放进本书的学习空间，并加入今天的复习。</span><span role="status"></span>
      <button class="btn primary sm2" type="submit" style="align-self:flex-start">加入复习</button></form>`;
  const form=p.box.querySelector('form'), field=n=>form.elements.namedItem(n);
  field('label').value=[...question.trim()].slice(0,60).join('');
  field('gist').value=[...answer.trim()].slice(0,400).join('');
  form.onsubmit=e=>{ e.preventDefault(); void saveReaderCard(p,form,field('label').value.trim(),field('gist').value.trim()) };
  placeReaderPop(p);
  field('label').focus({preventScroll:true});
}
async function saveReaderCard(p,form,label,gist) {
  const status=form.querySelector('[role=status]'), lock=off=>{ for (const el of form.elements) el.disabled=off };
  if (p.busy || !currentReaderPop(p)) return;
  if (!label || !gist) { status.textContent='请填写问题和答案'; return }
  p.busy=true; lock(true); status.textContent='正在保存…';
  try {
    await learningOwner(p.r.owner);
    if (!currentReaderPop(p)) return;
    // Kept across a retry: a point that exists already must not be created twice.
    p.card??=await API.post('/v1/learning/nodes',{label,gist,space_id:p.r.book.space_id});
    if (!readerId(p.card?.id)) throw Error();
    await API.post('/v1/learning/review/'+p.card.id+'/enqueue',{});
    if (!currentReaderPop(p)) return;
    LEARN.graphs.delete(p.r.book.space_id);
    closeReaderPop(); toast('已加入复习');
  } catch (e) {
    if (!currentReaderPop(p)) return;
    p.busy=false; lock(false);
    status.textContent=p.card?'卡片已建好，但没能加入复习，请重试。':e.status===409?'已有同名知识点，请换个问法。':
      e.status===422?'请检查长度和内容。':'没能确认保存结果，请先到复习里核对。';
  }
}
// Targeted rewrite uses the assigned duty and existing draft review flow.
function openReaderRewrite(r,k,j,element) {
  if (r.chapter.status!=='draft' || editBlocked(r,r.edits)) return;
  const p=startReaderPop(r,k,j,element,'AI 改');
  if (!p) return;
  const assigned=p.assigned=DUTY.assigned?.['learning.rewrite'];
  const members=LIVE.bots.filter(b=>dutyMember(b.id) && b.status==='active' &&
    b.projects?.some(x=>x===LIVE.scope.learning || x.startsWith(LIVE.scope.learning+'/')));
  const comments=(r.marks?.items||[]).filter(x=>x.k===k && x.pos?.j===j && x.a.body &&
    x.a.section_revision===p.s.revision && x.a.body.length<=460);
  const methods=['更直白','更短','加例子','改错','按批注改','自定义'];
  p.box.innerHTML=`<div class="ansh"><b style="flex:1">AI 改</b>${readerPopExit}</div>
    <blockquote class="ansq" style="overflow:auto;max-height:90px">${esc(markText(editBlockText(p.s.blocks[j])))}</blockquote>
    <form class="ansb">
      <label>负责改写的 Bot <select class="ansbot" name="bot" aria-label="改写 Bot" style="max-width:100%">
        <option value="">选择 Bot</option>${members.map(b=>`<option value="${esc(b.id)}" ${b.id===assigned?'selected':''}>${esc(dutyLabel(b.id))}</option>`).join('')}</select></label>
      <label>要求 <select name="method" class="ansbot" aria-label="改写要求">${methods.map((x,i)=>`<option value="${i}" ${i===4&&!comments.length?'disabled':''}>${x}</option>`).join('')}</select></label>
      <select class="field" style="display:none" aria-label="选择一条批注" name="comment">${comments.map((x,i)=>`<option value="${i}">${esc(x.a.body)}</option>`).join('')}</select>
      <input class="field" name="custom" style="display:none" aria-label="自定义要求" maxlength="200" autocomplete="off">
      <span class="small muted">只提交这一段和选定的要求。生成建议后由你决定是否保留。</span>
      <span role="status"></span>
      <button class="btn primary sm2" type="submit" style="align-self:flex-start">生成建议</button>
    </form>`;
  const form=p.box.querySelector('form'), field=n=>form.elements.namedItem(n);
  field('method').onchange=()=>{
    field('comment').style.display=field('method').value==='4'?'':'none';
    field('custom').style.display=field('method').value==='5'?'':'none';
    placeReaderPop(p);
  };
  form.onsubmit=async e=>{
    e.preventDefault();
    const bot=field('bot').value, method=Number(field('method').value);
    const instruction=method===4?'按以下批注改：'+comments[Number(field('comment').value)].a.body:
      method===5?field('custom').value.trim():methods[method];
    if (!bot || !instruction) { form.querySelector('[role=status]').textContent='请选择 Bot 并填写要求'; return }
    if (bot!==p.assigned && !await uiAsk('将「'+dutyBot(bot).name+'」设为学习改写的负责 Bot 并生成此次建议？','生成')) return;
    void sendReaderRewrite(p,bot,instruction);
  };
  placeReaderPop(p);
  field('bot').focus({preventScroll:true});
}
async function sendReaderRewrite(p,bot,instruction) {
  if (p.busy || !currentReaderPop(p)) return;
  const status=p.box.querySelector('[role=status]');
  p.busy=true;
  for (const el of p.box.querySelector('form').elements) el.disabled=true;
  status.textContent='正在提交…';
  try {
    await learningOwner(p.r.owner);
    if (!currentReaderPop(p)) return;
    if (bot!==p.assigned) {
      const team=await API.get('/v1/duties');
      if (!currentReaderPop(p)) return;
      if ((team['learning.rewrite']||null)!==(p.assigned||null)) throw {status:409};
      const saved=await API.req('PUT','/v1/duties/assignments/learning.rewrite',{bot_id:bot});
      if (!currentReaderPop(p) || saved.bot_id!==bot) throw Error();
      DUTY.assigned['learning.rewrite']=bot;
      await learningOwner(p.r.owner);
      if (!currentReaderPop(p)) return;
    }
    let task=await API.post('/v1/duties/tasks',{duty:'learning.rewrite',target_id:p.s.id,
      bot_id:bot,expected_revision:p.s.revision,block_idx:p.j,instruction});
    const id=task?.id;
    for (let n=0; currentReaderPop(p); n++) {
      if (!readerId(id) || task.id!==id || task.duty!=='learning.rewrite' ||
          task.bot_id!==bot || task.subject?.section_id!==p.s.id) throw Error();
      if (task.status==='done') {
        await learningOwner(p.r.owner);
        if (!currentReaderPop(p)) return;
        closeReaderPop();
        const loaded=await refreshReaderEdits(p.r);
        if (activeReader(p.r)) toast(loaded?'建议已生成，请核对后决定是否保留':'建议已生成，请刷新本章建议');
        return;
      }
      if (!['running','queued','waiting'].includes(task.status) || n>=15) {
        status.textContent='任务状态 · '+(DUTY_STATE[task.status]||'请核对')+'。可在生成工坊查看进度。';
        return;
      }
      status.textContent='正在生成建议，可关闭窗口稍后刷新。';
      await new Promise(resolve=>setTimeout(resolve,2000));
      if (!currentReaderPop(p)) return;
      task=await API.get('/v1/duties/tasks/'+id);
    }
  } catch (e) {
    if (!currentReaderPop(p)) return;
    status.textContent=e.status===409?'正文或分工已变化，请重新核对。':e.status===429?'当前改写请求过多，请稍后再试。':
      '未确认生成结果，请先检查生成工坊。';
  }
}
