/* Notices that say what happened and lead there: what needs an answer as cards, finished work as a list of results (0015 §5.3). */
export function mountNotices({ LIVE, S, WS, BOT, API, esc, ic, av, uiState, toast, hhmm, convId, sideGo, spaceOfScope, researchId, liveInbox, noticesPaint, closeXm, openDraft }) {
  // What needs an answer comes first, as cards. Finished work is a list of results: a row opens the message.
  function pendHtml(items){
    const done=items.filter(p=>p.done), card=p=>`<div class="item${p.kind==='info'?'':' needs'}"><div class="top2">${av(p.by,1)}<span class="kind ${p.kind}">${p.k}</span><span class="small muted">${esc(BOT[p.by]?.n || '群聊')}</span></div>
      <b${p.type==='approval'?` data-does="${esc(p.title)}"`:p.work?` data-work="${esc(p.work)}" data-by="${p.by}"`:''}>${esc(p.title)}</b>${p.body?`<span style="line-height:1.6">${esc(p.body)}</span>`:''}${p.meta?`<span class="small muted">${esc(p.meta)}</span>`:''}
      <div class="acts">${p.acts.map(([l,cls],i)=>`<button class="btn ${cls}" data-act="resolve" data-id="${p.id}" data-i="${i}">${l}</button>`).join('')}</div></div>`;
    return [...items.filter(p=>!p.done&&p.kind!=='info'),...items.filter(p=>!p.done&&p.kind==='info')].map(card).join('')+(done.length?`<div class="pdh"><span>已完成</span><button class="link small" data-act="readAll" data-ids="${done.map(p=>p.real).join()}">全部已读</button></div>
      <div class="pdl">${done.map(p=>`<button data-act="resolve" data-id="${p.id}" data-i="0">${av(p.by,1).replace(/ data-studio-bot="[^"]*"/,'')}<span><b>${esc(p.title)}</b><small${p.work?` data-work="${esc(p.work)}" data-by="${p.by}" data-bare`:''}>${esc(p.meta)}</small></span></button>`).join('')}</div>`:'');
  }
  // The feed itself carries no private text; what a task was about comes with a second read (0015 §5.3).
  const NOTICE_CN = {'Task completed':'有一个任务完成了','Task failed':'有一个任务没有完成','Task needs attention':'有一个任务在等你','Choose a task':'有一条消息要你选交给哪个任务',
    'Review a memory conflict':'有一条记忆前后不一致，等你确认','Workflow update':'工作流有新进展','Trigger disabled after five failures':'一个自动任务连续失败 5 次，已停用','Bot approval needed':'有一个操作等你批准','Device approval needed':'有一个设备操作等你批准'};
  // A bot's Markdown as plain words; the first sentence that says something is the headline.
  const plainWords = text => String(text||'').replace(/```[\s\S]*?(```|$)/g,' ').replace(/!?\[([^\]]*)\]\([^)]*\)/g,'$1').replace(/^\s*(#{1,6}|>|[-*+]|\d+[.)])\s+/gm,'').replace(/^\s*\|?[-:| ]+\|?\s*$/gm,'').replace(/[*`~|]+/g,'').trim();
  function headline(text) {
    const parts = plainWords(text).split(/(?<=[。！？!?])|(?<=\.)\s|\n+/).map(s=>s.trim()).filter(Boolean);
    const said = (parts.find(s=>[...s].length>7) || parts[0] || '').replace(/[。：:]$/,'');
    return [...said].length>90 ? [...said].slice(0,90).join('')+'…' : said;
  }
  function noticePlace(id,first=S.ws) {
    for (const ws of [first,...Object.keys(WS)]) for (const c of WS[ws]?.convs || []) if (convId(ws,c.id)===id) return [ws,c.id];
    return null;
  }
  function taskNotice(item,n,t) {
    const place = t?.conversation_id && noticePlace(t.conversation_id), ws = place?.[0] || (t?.scope_id ? spaceOfScope(t.scope_id) : S.ws);
    const by = LIVE.keyOf[n.source.bot_id] || 'g', at = hhmm(n.updated_at), title = NOTICE_CN[n.title] || n.title;
    const go = place ? {place,message:t.message_id,task:n.source.task_id} : null;
    const said = headline(t?.text), chat = place && WS[ws].convs.find(c=>c.id===place[1])?.name, base = {...item,by,ws,go,work:t?.title};
    if (n.kind==='task.done') return {...base,done:1,title:said || (t ? '完成了「'+t.title+'」' : title),
      meta:[t?.title,chat || t?.conversation_title,at].filter(Boolean).join(' · '),acts:[[go?'查看':'知道了','','已标为已读']]};
    const failed = n.kind==='task.failed', why = t?.waiting_reason && (LIVE.plain?.(t.waiting_reason) || t.waiting_reason);
    return {...base,kind:'ask',k:failed?'没有完成':'等你处理',title:t ? t.title : title,body:(failed && why) || plainWords(t?.text).slice(0,160) || why || '',meta:[chat || t?.conversation_title,at].filter(Boolean).join(' · '),
      acts:[...(go?[[failed?'看对话':'去处理','primary','']]:[]),['知道了','','已标为已读']]};
  }
  // From a waiting task to its question, with the answers ready to tap.
  function taskGo(id) {
    const t = S.tasks.find(k=>k.id===id), place = t && noticePlace(t.conv,t.ws);
    if (!place) return toast('这个对话不在列表里，可能已归档');
    noticeGo({place,task:id,ask:true});
    return true;
  }
  function noticeGo({place:[ws,cid],message,task,ask}) {
    sideGo(ws,cid);
    closeXm();
    // The chat may still be loading; a message folded into a line opens in its window.
    let left = 12;
    const find = () => {
      if (S.ws!==ws || S.conv[ws]!==cid) return;
      if (ask) message = (S.msgs[ws]?.[cid] || []).findLast(m=>m.raw?.task_id===task && m.raw.author_kind==='bot')?.id;
      const seek = () => message && document.querySelector('#abody [data-m="'+CSS.escape(message)+'"]'), el = seek();
      const show = () => { const at = seek(); at?.scrollIntoView({block:'center'}); at?.classList.add('flash') };
      // The answers open under the chat and draw it again, so the question is looked up once more.
      if (el && ask) { void LIVE.chat?.act({dataset:{chat:'toask',id:message}}); return void setTimeout(show,150) }
      if (el) return show();
      if (LIVE.acts?.open(task) || !--left) return;
      setTimeout(find,250);
    };
    setTimeout(find,60);
  }
  async function noticesRead(ids) {
    try {
      await API.post('/v1/notifications/read',{ids});
      liveInbox.items = liveInbox.items.filter(n=>!ids.includes(n.real));
      liveInbox.version++;
      noticesPaint();
      return true;
    } catch { return false }
  }
  document.addEventListener('click',async e=>{
    const b = e.target.closest('[data-act="readAll"]');
    if (!b) return;
    b.disabled = true;
    if (await noticesRead(b.dataset.ids.split(','))) toast('已全部标为已读');
    else { b.disabled = false; toast('没处理成功，请稍后重试') }
  });
  function noticeItems(rows,about=new Map()) {
    const items = [], seen = new Set(), firings = new Set();
    for (const n of rows) {
      if (!researchId(n?.id) || seen.has(n.id) || n.read_at || n.delivered?.in_app===false) continue;
      const firing = n.source?.research_firing_id;
      const item = {id:'n:'+n.id,real:n.id,type:'notice',kind:'info',k:'通知',acts:[['知道了','','已标为已读']]};
      if (n.kind==='connector.tools_changed') {
        if (!researchId(n.source?.connector_change_id) || firing!=null) continue;
        items.push({...item,by:'g',ws:S.ws,title:'连接器工具已变化',body:'请在设置的「连接器」中核对变更，再决定是否启用。'});
      } else if (n.kind==='learning.exam.due') {
        items.push({...item,by:'g',ws:'learning',title:'定期考核到时间了',body:'题目已经备好，在考核中心的「定期考核」里开始。',
          open:'learning/exam',acts:[['去考核','primary','已打开考核中心'],['知道了','','已标为已读']]});
      } else if (n.kind==='review.done') {
        // Seen already when the council is on the screen.
        items.push({...item,by:'g',ws:S.ws,title:'审议院审完了',body:'各个视角的意见都在，勾选你同意的，退回修改。',review:n.source?.review_id,
          done:[LIVE.council?.(),LIVE.learningCouncil?.()].includes(n.source?.review_id) && !document.hidden,acts:[['看意见','primary',''],['知道了','','已标为已读']]});
      } else if (n.kind==='review.redone') {
        items.push({...item,by:'g',ws:S.ws,title:'退回的内容改好了',body:'看看采纳的意见改了没有，也可以只让 Bot 审改动。',review:n.source?.review_id,
          acts:[['看改动','primary',''],['知道了','','已标为已读']]});
      } else if (n.kind==='review.redo_failed') {
        items.push({...item,by:'g',ws:S.ws,title:'退回的内容没有改成',body:'负责修改的 Bot 没有完成。采纳的意见都还在，可以原样再退一次。',resend:n.source?.review_id,
          acts:[['再退一次','primary',''],['知道了','','已标为已读']]});
      } else if (n.kind==='learning.plan.ready') {
        items.push({...item,by:'g',ws:'learning',title:'学习方案有结果了',body:'看看来源和大纲，去掉不要的，再决定是否采用。',plan:n.source?.task_id,
          acts:[['看方案','primary',''],['知道了','','已标为已读']]});
      } else if (n.kind==='research.notice' || firing!=null) {
        if (n.kind!=='research.notice' || !researchId(firing) || firings.has(firing)) continue;
        items.push({...item,by:'g',ws:'research',firing});
        firings.add(firing);
      } else if (n.kind==='approval.requested' && liveInbox.approvals.some(a=>a.real===n.source?.approval_id)) {
        continue;   // The request itself is in the list.
      } else if (/^task\.(done|failed|waiting)$/.test(n.kind)) {
        items.push(taskNotice(item,n,about.get(n.id)));
      } else {
        const place = n.kind==='message.question' && noticePlace(n.source?.conversation_id);
        items.push({...item,by:LIVE.keyOf[n.source?.bot_id] || 'g',ws:place?.[0] || S.ws,title:NOTICE_CN[n.title] || n.title,body:n.kind==='trigger.disabled' ? '在设置的「自动化」里可以看原因并重新启用。' : n.body || '',
          ...(place ? {kind:'ask',k:'等你处理',go:{place,message:n.source.message_id},acts:[['去选择','primary',''],['知道了','','已标为已读']]} : {})});
      }
      seen.add(n.id);
    }
    // Finished in the chat on the screen: the reader has it already.
    // A panel in full screen covers the chat.
    const here = S.asst && S.atab==='chat' && !S.fs && !document.hidden && S.ws+':'+S.conv[S.ws];
    const read = items.filter(n=>n.done && (n.review || n.go && n.go.place.join(':')===here)).map(n=>n.real);
    if (read.length) setTimeout(()=>void noticesRead(read),0);
    return items.filter(n=>!read.includes(n.real));
  }
  async function reviewGo(id) {
    try { const c = await API.get('/v1/reviews/'+id), at = c.redone || c.subject_id; c.kind==='research_draft' ? await openDraft(c.scope,at,'council') : (await import('/studio/learning-council.js?v=__LEARN_COUNCIL_TAG__')).mountLearningCouncil({ LIVE, API, av, esc, ic, uiState, toast }).open({ kind: c.kind, id: at }) } catch { toast('没有打开，请重试') }
  }
  async function resend(id) {
    try { await API.post('/v1/reviews/'+id+'/resend'); toast('又退回去了，改好会通知你') }
    catch (e) { toast(e.status===409 ? '这份内容后来变了，请重新审一次' : '没有成功，请稍后重试') }
  }
  async function planGo(id) {
    try { await (await import('/studio/learning-plan.js?v=__PLAN_TAG__')).mountPlan({ LIVE, API, esc, ic, toast }).show(id) } catch { toast('没有打开，请重试') }
  }
  return { resend, plan: planGo, html: pendHtml, items: noticeItems, go: noticeGo, task: taskGo, review: reviewGo };
}
