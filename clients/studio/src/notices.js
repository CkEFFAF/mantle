/* Notices that say what happened and lead there: what needs an answer as cards, finished work as a list of results (0015 §5.3). */
const STYLE = `
.ngroup{display:flex;flex-direction:column;gap:8px;flex:none}.ngroup+.ngroup{margin-top:6px}.nhead{display:flex;align-items:center;gap:6px;margin:0;font-size:12.5px;font-weight:600;color:var(--fg)}.nhead em{font-style:normal;font-weight:400;color:var(--muted)}.nhead .link{margin-left:auto;font-weight:400}
.nlist{display:flex;flex-direction:column;border:1px solid var(--line);border-radius:12px;background:var(--surface);overflow:hidden}.needs>.nlist{border-color:var(--amber-line)}
.item{box-sizing:border-box;display:flex;gap:10px;align-items:flex-start;width:100%;padding:12px;text-align:left;font-weight:400}.item+.item{border-top:1px solid var(--line2)}button.item:hover{background:var(--gray-soft)}button.item:focus-visible{outline:2px solid var(--accent);outline-offset:-2px;border-radius:12px}button.item:disabled{opacity:.5}
.item>.av{flex:none}.nbody{flex:1;min-width:0;display:flex;flex-direction:column;gap:4px}.nwho{display:flex;align-items:center;gap:8px;min-height:20px;font-size:12px;color:var(--muted)}.nwho>span:first-child{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.nwho time{flex:none;font-variant-numeric:tabular-nums}
.nbody>b,.nsay{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden;overflow-wrap:anywhere;line-height:1.5}.nbody>b{font-size:14px;font-weight:500;color:var(--fg)}.nsay{-webkit-line-clamp:3;font-size:13px;color:var(--muted)}.nbody>small{font-size:12px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ncode{display:block;max-height:92px;overflow:auto;padding:7px 9px;border-radius:8px;background:var(--gray-soft);font:12px/1.5 var(--mono,ui-monospace,monospace);white-space:pre-wrap;overflow-wrap:anywhere}
.npill{flex:none;display:inline-flex;align-items:center;gap:5px;padding:0 8px;border-radius:10px;font-size:12px;line-height:20px;background:var(--gray-soft);color:var(--muted)}.npill.run{background:var(--accent-soft);color:var(--accent-ink)}.npill.ask{background:var(--amber-soft);color:var(--amber)}.npill.fail{background:var(--rose-soft);color:var(--rose)}
.npill.run::before{content:"";width:9px;height:9px;border:1.5px solid currentColor;border-right-color:transparent;border-radius:50%;animation:nspin .9s linear infinite}@keyframes nspin{to{transform:rotate(1turn)}}@media (prefers-reduced-motion:reduce){.npill.run::before{animation-duration:4s}}
.item .far{margin-top:3px}.item .link{font-size:13px}.item .acts{display:flex;flex-wrap:wrap;gap:8px;margin-top:6px}.item .acts .btn{height:30px;padding:0 12px;font-size:13px}
`;
export function mountNotices({ LIVE, S, WS, BOT, API, esc, ic, av, uiState, toast, hhmm, convId, sideGo, spaceOfScope, researchId, liveInbox, noticesPaint, chatView, closeXm, openDraft }) {
  document.head.append(Object.assign(document.createElement('style'),{textContent:STYLE}));
  // Tasks, approvals and notices are the same row: who and what state, what it is, what it says, what you can do.
  const face = (by,plain) => plain ? av(by,1).replace(/ data-studio-bot="[^"]*"/,'') : av(by,1);
  const place = (by,ws) => esc(BOT[by]?.n || '群聊')+(ws && WS[ws] ? ' · '+esc(WS[ws].name) : '');
  const pill = (tone,text) => `<span class="npill ${tone}">${esc(text)}</span>`;
  const when = at => at && Number.isFinite(Date.parse(at)) ? `<time title="${esc(new Date(at).toLocaleString('zh-CN'))}">${esc(hhmm(at))}</time>` : '';
  const lasted = at => { const m = Math.max(0,Math.floor((Date.now()-Date.parse(at))/6e4)); return `<time data-since="${esc(at)}" title="${esc(new Date(at).toLocaleString('zh-CN'))} 开始">${m>=60 ? Math.floor(m/60)+' 小时 '+m%60+' 分' : m+' 分'}</time>` };
  // A task is named by the first line of the message that started it: the instruction after the name is not part of it.
  const taskName = text => plainWords(text).split('\n')[0].replace(/^(退回草稿「[^」]+」).*/,'$1').replace(/[\s：:，,]+$/,'') || String(text||'');
  function row(r){
    const tag = r.attr ? 'button' : 'div';
    return `<${tag} class="item" ${r.attr||''}>${face(r.by,r.attr)}<span class="nbody"><span class="nwho"><span>${place(r.by,r.ws)}</span>${r.state||''}${r.time||''}</span>
      <b title="${esc(r.full||r.title)}"${r.mark||''}>${esc(r.title)}</b>${r.body?`<span class="nsay" title="${esc(r.body)}">${esc(r.body)}</span>`:''}${r.code?`<code class="ncode">${esc(r.code)}</code>`:''}${r.meta?`<small>${esc(r.meta)}</small>`:''}${
      r.far||''}${r.link?`<span class="link">${r.link}</span>`:''}${r.acts?`<span class="acts">${r.acts}</span>`:''}</span></${tag}>`;
  }
  const group = (name,rows,needs,extra='') => rows.length ? `<section class="ngroup${needs?' needs':''}"><h4 class="nhead">${name} <em>${rows.length}</em>${extra}</h4><div class="nlist">${rows.join('')}</div></section>` : '';
  // Parts of one piece of work (0022) stand together and say with whom.
  const mates = k => { const names = k.team && [...new Set(S.tasks.filter(t=>t.team===k.team && t.by!==k.by).map(t=>BOT[t.by]?.n).filter(Boolean))]; return names?.length ? '和 '+names.join('、')+' 分工合作' : '' };
  const together = rows => rows.filter(k=>!k.team || rows.find(t=>t.team===k.team)===k).flatMap(k=>k.team ? rows.filter(t=>t.team===k.team) : [k]);
  function tasksHtml(){
    const card = k => {
      const at = k.conv && noticePlace(k.conv,k.ws), chat = at && WS[at[0]].convs.find(c=>c.id===at[1])?.name;
      return row({by:k.by,ws:k.ws,title:taskName(k.title),full:k.title,mark:` data-work="${esc(k.title)}" data-by="${k.by}"`,attr:k.conv && `data-task-go="${k.id}"`,
        state:pill(k.you?'ask':k.run?'run':'',k.st),time:k.at ? (k.run?lasted:when)(k.at) : '',far:k.you ? '' : k.report?.percent!=null && !LIVE.far ? `<span class="small muted">${k.report.percent}%</span>` : LIVE.far?.(k.report,k.run && k.at) || '',
        body:k.why && (LIVE.plain?.(k.why) || k.why),meta:[mates(k),chat && chat!==BOT[k.by]?.n && '在「'+chat+'」'].filter(Boolean).join(' · '),link:k.you && k.conv ? (k.ask?'去回答':'去批准') : ''});
    };
    return group('等你处理',S.tasks.filter(k=>k.you).map(card),1)+group('进行中',together(S.tasks.filter(k=>!k.you)).map(card));
  }
  // The server words a request for the bot. Its action is the headline; a command stands apart.
  function asked(p){
    const {text,code} = LIVE.said ? LIVE.said(p.title) : {text:p.title}, name = BOT[p.by]?.n, task = S.tasks.find(k=>k.id===p.task);
    let title = text.replace(/[：:]$/,'');
    if (name && title.startsWith(name+' ')) title = title.slice(name.length).trim();
    return {title,mark:` data-does="${esc(title)}"`,code,body:!p.path || (title+(code||'')).includes(p.path) ? '' : p.path,meta:task ? '任务：'+taskName(task.title) : ''};
  }
  function pendHtml(items){
    if (items.some(p=>p.type==='approval') && !LIVE.said) void chatView().then(()=>LIVE.chat?.needAsks()).catch(()=>{});
    const list = [...items.filter(p=>p.ws===S.ws),...items.filter(p=>p.ws!==S.ws)], known = p => p.type!=='approval' && (p.ws!==S.ws || p.go || p.open || p.plan || p.firing) ? p.ws : '';
    const does = p => ` data-act="resolve" data-id="${p.id}"`, work = p => p.work ? ` data-work="${esc(p.work)}" data-by="${p.by}"` : '';
    const card = p => row({by:p.by,ws:known(p),title:p.title,body:p.body,meta:p.meta,mark:work(p),...(p.type==='approval' ? asked(p) : {}),
      state:p.kind==='info' ? '' : pill(p.failed?'fail':'ask',p.k),time:when(p.at),acts:p.acts.map(([l,cls],i)=>`<button class="btn ${cls}"${does(p)} data-i="${i}">${l}</button>`).join('')});
    const done = list.filter(p=>p.done);
    return group('等你处理',list.filter(p=>!p.done && p.kind!=='info').map(card),1)+group('通知',list.filter(p=>!p.done && p.kind==='info').map(card))+
      group('已完成',done.map(p=>row({by:p.by,ws:known(p),title:p.title,meta:p.meta,mark:work(p),time:when(p.at),attr:does(p)+' data-i="0"'})),0,
        `<button class="link small" data-act="readAll" data-ids="${done.map(p=>p.real).join()}">全部已读</button>`);
  }
  // The words for requests came after the list: draw it again.
  document.addEventListener('mantle:chat-parts',()=>{ if (LIVE.said && S.pending.some(p=>p.type==='approval')) { S.pending = []; noticesPaint() } });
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
    const by = LIVE.keyOf[n.source.bot_id] || 'g', title = NOTICE_CN[n.title] || n.title;
    const go = place ? {place,message:t.message_id,task:n.source.task_id} : null;
    const said = headline(t?.text), chat = place && WS[ws].convs.find(c=>c.id===place[1])?.name, base = {...item,by,ws,go,work:t?.title};
    if (n.kind==='task.done') return {...base,done:1,title:said || (t ? '完成了「'+taskName(t.title)+'」' : title),
      meta:[t && taskName(t.title),chat || t?.conversation_title].filter(Boolean).join(' · '),acts:[[go?'查看':'知道了','','已标为已读']]};
    const failed = n.kind==='task.failed', why = t?.waiting_reason && (LIVE.plain?.(t.waiting_reason) || t.waiting_reason);
    return {...base,kind:'ask',failed,k:failed?'没有完成':'等你处理',title:t ? taskName(t.title) : title,body:(failed && why) || plainWords(t?.text).slice(0,160) || why || '',meta:chat || t?.conversation_title || '',
      acts:[...(go?[[failed?'看对话':'去处理','primary','']]:[]),['知道了','','已标为已读']]};
  }
  // From a waiting task to its question, with the answers ready to tap.
  function taskGo(id) {
    const t = S.tasks.find(k=>k.id===id), place = t && noticePlace(t.conv,t.ws);
    if (!place) return toast('这个对话不在列表里，可能已归档');
    noticeGo({place,task:id,ask:t.you});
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
      // The chat holds to its end until told otherwise, and would pull the reader back there.
      const show = () => { const at = seek(); if (at) document.getElementById('abody').stick = false; at?.scrollIntoView({block:'center'}); at?.classList.add('flash') };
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
      const item = {id:'n:'+n.id,real:n.id,type:'notice',kind:'info',k:'通知',at:n.updated_at,acts:[['知道了','','已标为已读']]};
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
    return items;
  }
  // A selected chat may still be loading, or its request may have failed.
  const reading = new Set();
  function seen() {
    const cid = S.conv[S.ws], here = S.ws + ':' + cid;
    const shown = S.asst && S.atab==='chat' && !S.fs && !document.hidden &&
      LIVE.loaded[here] && LIVE.loaded[here]===convId(S.ws,cid);
    const visible = n => shown && n.go?.place.join(':')===here && n.go.message &&
      S.msgs[S.ws]?.[cid]?.some(m=>m.id===n.go.message);
    const ids = liveInbox.items.filter(n=>n.done && !reading.has(n.real) && (n.review ? !document.hidden : visible(n))).map(n=>n.real);
    if (!ids.length) return;
    ids.forEach(id=>reading.add(id));
    void noticesRead(ids).finally(()=>ids.forEach(id=>reading.delete(id)));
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
  return { seen, resend, plan: planGo, html: pendHtml, tasks: tasksHtml, items: noticeItems, go: noticeGo, task: taskGo, review: reviewGo };
}
