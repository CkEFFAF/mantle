// The parent settings view owns the account and the workspace selection.
export function mount(root,{cache,ws,uid,privateBot,active:mounted,API,bots,stepUp,esc,ic,mgH,MKIND,TIER}) {
  let rows=[], grants=[], selected=null, cursor=null, tab='browse', seq=0, busy=false;
  let spaces=[], group=null, sharedId=null, preview=null, creating=false, stopped=false;
  const active=()=>!stopped && mounted();
  const session=settingsSession(API,uid,active,()=>{
    settingsBadge(root,'memory',0);
    stopped=true;
    root.textContent='登录账号已变化，请重新打开设置。';
  });
  let refreshPanel, questions=[];
  const filters={q:'',kind:'',tier:'',status:''};
  const names=new Map(bots.map(b=>[b.id,b.name]));
  const sensitivity={normal:'普通',personal:'个人',sensitive:'敏感'};
  const policies={inherit:'沿用范围默认',all_bots:'范围内全部 Bot',bots:'指定 Bot',none:'仅自己'};
  const api='/v1/memory';
  const btn=(op,label,primary=false)=>`<button type="button" class="btn sm2 ${primary?'primary':''}" data-mem-op="${op}">${label}</button>`;
  const options=(list,value)=>Object.entries(list).map(([k,n])=>`<option value="${k}" ${k===value?'selected':''}>${n}</option>`).join('');
  const shared=sharedMemoryUI({uid,esc,ic,MKIND,TIER,btn,options});
  const context={uid,session,active,esc,options};
  const card=m=>`<button class="mcard ${selected?.id===m.id?'on':''} st-active" data-mem-id="${esc(m.id)}">
    <span class="mct">${esc(m.summary || m.content)}</span><span class="mcm"><span class="pill2 ${TIER[m.tier][1]}">${TIER[m.tier][0]}</span>
    <span class="small muted">${MKIND[m.kind]}</span>${m.sensitivity==='sensitive'?'<span class="pill2 bad2">敏感</span>':''}
    <span class="small muted">${m.readers?policies[m.readers.mode]:'沿用范围默认'}</span></span></button>`;
  function grantActions(g,i,review) {
    const name=esc(names.get(g.bot_id)||'Bot'), pending=g.state==='pending';
    return `<div class="mrow ${pending?'pend':''}" data-grant="${i}"><span style="flex:1"><b>${name}</b>
      <small class="muted">${pending?'申请读取':g.run_id?'本次运行已允许':'已长期允许'}${g.run_id?' · '+esc(g.run_id.slice(0,8)):''}</small></span>
      ${review?btn('review','查看记忆'):pending?btn('once','允许本次',true)+btn('always','总是允许')+btn('deny','拒绝'):btn('revoke','撤销授权')}</div>`;
  }
  function detail(m) {
    if (!m) return '<aside class="mdet empty small muted">选择一条记忆查看可读范围</aside>';
    const mode=m.readers?.mode||'inherit', locked=m.kind==='knowledge';
    const editors=locked?`<p class="small muted">知识网同步 · ${mode==='none'?'仅自己可读':'限学习教练读取'}</p>${mode==='none'?'':btn('private','仅自己可读')}`:
      `<label class="exf">敏感度<select class="field" name="sensitivity">${options(sensitivity,m.sensitivity)}</select></label>
       <label class="exf">谁能读<select name="mode" class="field">${options(policies,mode)}</select></label>
       <div data-reader-list ${mode==='bots'?'':'hidden'}>${bots.map(b=>`<label class="exf"><input type="checkbox" value="${esc(b.id)}" name="bot" ${m.readers?.bot_ids?.includes(b.id)?'checked':''}>${esc(b.name)}</label>`).join('')||'当前没有 Bot'}</div>
       <div class="mdacts">${btn('save','保存权限',true)}</div>`;
    const editable=tab==='browse' && !locked && !preview && m.status==='active';
    const text=editable?`<textarea class="kta" name="statement" maxlength="4000" rows="3" aria-label="记忆内容">${esc(m.content)}</textarea>
      <small class="muted">保存正文后记为已确认，原文保留在谱系中。</small>
      <div class="mdacts">${btn('save-statement',m.tier==='confirmed'?'保存':'确认并保存')}
      ${btn('archive','归档')}${btn('forget','忘记')}</div><div data-forget></div>`:
      m.status==='archived'?`<p style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(m.content)}</p>
      <small class="muted">已归档。Bot 不会再读到，内容仍为你保留。</small>${locked?'':`<div class="mdacts">${btn('restore','恢复使用',true)}</div>`}`:
      `<p style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(m.content)}</p>`;
    return `<aside class="mdet"><span class="pill2">${MKIND[m.kind]} · ${sensitivity[m.sensitivity]} · ${TIER[m.tier][0]}</span>
      ${text}
      ${tab==='browse'?shared.share(spaces,m,preview):''}
      ${btn('lineage','查看谱系')}<div data-lineage></div>
      ${m.status==='archived'?'</aside>':`<h4>谁能读</h4>${editors}<p class="small muted">只在 Bot 已有范围内生效。修改后原授权失效。</p>
      ${grants.map((g,i)=>g.memory_id===m.id && g.version===m.version?grantActions(g,i,false):'').join('')}</aside>`}`;
  }
  function render(message='') {
    const pending=grants.filter(g=>g.state==='pending').length+(questions?.length||0);
    settingsBadge(root,'memory',tab==='pending'?pending:0,'当前列出的待处理记忆与读取申请');
    const picker=!privateBot && ws==='all'?shared.picker(spaces,group?.space.group_id)+(creating?shared.create():''):'';
    const title=privateBot?mgH('记忆',esc(privateBot.name)+' · Bot 私有',btn('clear-bot','全部记忆')+btn('refresh','刷新')):
      mgH('记忆',group?esc(group.space.name):ws==='all'?'个人及各工作面的记忆':'此工作面和成员 Bot 的记忆',btn('refresh','刷新'));
    if (tab==='group') {
      root.innerHTML=title+picker+`<div class="small muted" role="status">${esc(message)}</div>`+
        (group?shared.body(group.space,group,sharedId):'');
      return;
    }
    const body=tab==='audit'?'<div data-memory-audit></div>':
      tab==='set'||tab==='maint'?'<div data-governance></div>':
      tab==='pending'?`<div class="mbrowse three"><div class="mlist" style="grid-column:span 2">
        ${ws==='all'?questionCards(questions,esc):''}
        <h3 class="mg3">敏感读取</h3>${grants.map((g,i)=>grantActions(g,i,true)).join('')||'<p class="small muted">暂无敏感读取申请或授权</p>'}</div>${detail(selected)}</div>`:
      `<div class="mbrowse three"><form class="mfilt"><label class="ksearch">${ic('searchS',13)}<input aria-label="搜索记忆" name="q" maxlength="200" placeholder="搜索记忆" value="${esc(filters.q)}"></label>
      <b class="small muted">层级</b><div class="tchips">${[['','全部'],...Object.entries(TIER).map(([k,v])=>[k,v[0]])].map(([k,v])=>`<button type="button" class="tchip nob" aria-pressed="${filters.tier===k}" data-tier="${k}">${v}</button>`).join('')}</div>
      <b class="small muted">类型</b><div class="tchips">${[['','全部'],...Object.entries(MKIND)].map(([k,v])=>`<button type="button" class="tchip nob" aria-pressed="${filters.kind===k}" data-kind="${k}">${v}</button>`).join('')}</div>
      <b class="small muted">状态</b><div class="tchips">${[['','使用中'],['archived','已归档']].map(([k,v])=>`<button type="button" class="tchip nob" aria-pressed="${filters.status===k}" data-status="${k}">${v}</button>`).join('')}</div></form>
      <div class="mlist">${rows.map(card).join('')||'<p class="small muted">没有符合的记忆</p>'}${cursor?btn('more','加载更多'):''}</div>${detail(selected)}</div>`;
    root.innerHTML=title+picker+(privateBot?'':
      `<div class="mtabs" role="tablist"><button role="tab" data-mem-op="browse" aria-selected="${tab==='browse'}">${ic('grid',14)}浏览</button>
      <button role="tab" data-mem-op="pending" aria-selected="${tab==='pending'}">${ic('inbox',14)}待处理${pending?' <em>'+pending+'</em>':''}</button>
      ${ws==='all'?`<button role="tab" data-mem-op="maint" aria-selected="${tab==='maint'}">${ic('history',14)}维护记录</button>`:''}
      <button role="tab" data-mem-op="audit" aria-selected="${tab==='audit'}">${ic('audit',14)}审计</button>
      ${ws==='all'?`<button role="tab" data-mem-op="set" aria-selected="${tab==='set'}">${ic('gear',14)}规则</button>`:''}</div>`)+`
      <div class="small muted" role="status">${esc(message)}</div><div class="mtb">${body}</div>`;
    const panel=root.querySelector('[data-governance]');
    refreshPanel=tab==='set'?mountMemoryRules(panel,context):
      tab==='maint'?mountMemoryMaintenance(panel,context):
      tab==='audit'?mountAudit(root.querySelector('[data-memory-audit]'),{uid,active,API:session,names,esc,initial:group?.space}):null;
  }
  async function load(more=false,message='',force=true) {
    const id=++seq;
    preview=group=null; creating=false;
    const p=new URLSearchParams();
    if (ws!=='all') p.set('workspace',ws);
    if (privateBot) p.set('bot_id',privateBot.id);
    for (const [key,value] of Object.entries(filters)) if (value && (key!=='status' || tab==='browse')) p.set(key,value);
    if (more && cursor) p.set('cursor',cursor);
    try {
      const optional=ws==='all' && !privateBot?[api+'/spaces']:[];
      if (ws==='all' && tab==='pending') optional.push(api+'/questions?limit=50');
      const read=()=>session.read([api+'/access?'+p],optional);
      const paint=([data,list=[],pending=[]])=>{
      if (id!==seq || !active()) return;
      if (privateBot && (!auditUuid(privateBot.id) || !privateBot.scope.startsWith('user:'+uid+'/agent:') ||
          data.items.some(m=>m.scope_id!==privateBot.scope) ||
          data.grants.some(g=>!data.items.some(m=>m.id===g.memory_id)))) throw Error();
      // Missing optional services must not block sensitive grants or personal editing.
      try {spaces=checkedSpaces(list)} catch {spaces=null}
      try {questions=checkedQuestions(pending)} catch {questions=null}
      if (!Array.isArray(data.items) || data.items.some(m=>!auditUuid(m.id) || m.owner_id!==uid || m.owner_kind!=='user' ||
          !Object.hasOwn(TIER,m.tier) || !Object.hasOwn(MKIND,m.kind) || typeof m.content!=='string' || !countOK(m.version) ||
          m.status!==(tab==='browse' && filters.status || 'active')) ||
          !Array.isArray(data.grants) || data.grants.some(g=>!auditUuid(g.memory_id) || !auditUuid(g.bot_id))) throw Error();
      rows=more?rows.concat(data.items):data.items;
      grants=privateBot && more?grants.concat(data.grants):data.grants; cursor=data.next_cursor;
      selected=tab==='browse'?rows.find(m=>m.id===selected?.id)||rows[0]:null;
      render(message);
      };
      if (more) paint(await read());
      else await cache.swr(tab+'?'+p,read,paint,{force,always:true,root,active:()=>id===seq && active(),verify:session.verify});
    } catch {
      if (id===seq && active()) {
        rows=[]; grants=[]; selected=cursor=spaces=questions=null;
        render('无法读取记忆，请刷新重试。');
      }
    }
  }
  async function openGroup(key,message='',more=false) {
    const id=++seq, previous=more?group:null;
    tab='group'; group=preview=selected=null; creating=false;
    rows=[]; grants=[]; cursor=null;
    if (!more) sharedId=null;
    render('正在读取共享空间…');
    try {
      const data=await readSpace(session,key,uid,MKIND,TIER,previous);
      if (!active() || seq!==id) return;
      spaces=data.list; group=data;
      render(message);
    } catch {
      if (active() && seq===id) {
        spaces=null; tab='browse';
        await load(false,'共享空间不可用，已返回我的记忆。');
      }
    }
  }
  async function showPreview(key) {
    const s=spaces?.find(x=>x.group_id===key), m=selected;
    if (!shareable(s,m)) return;
    const id=++seq, current=()=>active() && seq===id;
    preview={group_id:key,loading:true}; render();
    try {
      const result=await session.write('POST',api+'/'+m.id+'/share/preview',{group_id:key},current);
      if (!current()) return;
      if (result.group_id!==key || result.source_version!==m.version || result.rules_version!==s.rules.version ||
          result.approval!==approvalFor(s,m.kind) || typeof result.text!=='string' || !result.text) throw Error();
      preview=result; render();
    } catch {
      if (current()) await load(false,'无法预览，请核对记忆和共享规则后重试。');
    }
  }
  async function spaceWrite(node,method,path,body,check,message) {
    const id=++seq, current=()=>active() && id===seq && node.isConnected;
    const key=group?.space.group_id;
    busy=true;
    try {
      const reply=await session.write(method,path,body,current);
      if (!current()) return;
      const destination=check(reply);
      if (!auditUuid(destination)) throw Error();
      await openGroup(destination,typeof message==='function'?message(reply):message);
    } catch(err) {
      if (!current()) return;
      const note=err.status===409?'记录或规则已变化，请核对后重试。':
        err.status===403||err.status===404?'权限或内容已变化。':'操作无法确认，请核对最新记录。';
      if (key) await openGroup(key,note);
      else await load(false,note);
    } finally {busy=false}
  }
  root.addEventListener('submit',e=>{
    const form=e.target;
    if (!form.matches('[data-space-create],[data-space-rules],.mfilt')) return;
    e.preventDefault();
    if (!active() || busy) return;
    if (form.matches('[data-space-create]') && creating) {
      const name=form.elements.spaceName.value.trim();
      if (name) return spaceWrite(form,'POST','/v1/groups',{name},
        r=>r.created_by===uid && r.role==='owner' && r.id,'共享空间已创建。');
      root.querySelector('[role=status]').textContent='请输入空间名称。';
      return;
    }
    if (form.matches('[data-space-rules]') && group?.space.role==='owner') {
      const {rules,group_id:key}=group.space;
      const body={...rules,submit:form.elements.namedItem('submit').value,redact:form.elements.redact.checked,
        reader_policy:form.elements.reader_policy.value};
      return spaceWrite(form,'PUT',api+'/spaces/'+key+'/rules',body,r=>r.version===rules.version+1 && key,'贡献规则已保存。');
    }
    if (tab==='browse' && form.matches('.mfilt')) {filters.q=form.elements.q.value.trim();load()}
  });
  root.addEventListener('change',e=>{
    if (e.target.name==='shareTarget' && active() && !busy) return showPreview(e.target.value);
    if (e.target.name==='mode') root.querySelector('[data-reader-list]').hidden=e.target.value!=='bots';
  });
  root.addEventListener('click',async e=>{
    const button=e.target.closest('button');
    if (!button || !active() || busy) return;
    const {memOp:op,memId,kind,tier,status}=button.dataset;
    if (op==='clear-bot' && privateBot) {
      privateBot=null;
      selected=cursor=null;rows=[];grants=[];
      return load();
    }
    const statement=root.querySelector('textarea[name=statement]');
    if (statement && statement.value!==statement.defaultValue && ['share','save','archive','forget','confirm-forget'].includes(op)) {
      root.querySelector('[role=status]').textContent='请先保存修改的记忆正文。';
      return;
    }
    if (op==='forget' || op==='cancel-forget') {
      root.querySelector('[data-forget]').innerHTML=op==='forget'?
        `<div class="sharebox">忘记后会移除正文和嵌入，不会撤回已发布的共享副本。
        <div class="fgact">${btn('confirm-forget','确认忘记')}${btn('cancel-forget','取消')}</div></div>`:'';
      return;
    }
    const {space,sharedId:item}=button.dataset;
    if (space==='me') {tab='browse';group=null;preview=null;creating=false;render();return load(false,'',false)}
    if (space && spaces?.some(s=>s.group_id===space)) return openGroup(space);
    if (op==='new-space'||op==='cancel-space') {
      ++seq; preview=null; creating=op==='new-space';render();
      root.querySelector('[name=spaceName]')?.focus();
      return;
    }
    if (tab==='group') {
      if (!group) return;
      const key=group.space.group_id;
      if (op==='space-audit') {tab='audit';return render()}
      if (op==='refresh'||op==='space-more') return openGroup(key,'',op==='space-more');
      if (item) {sharedId=item;return render()}
      const pid=button.closest('[data-proposal]')?.dataset.proposal;
      const states={approve:'approved',reject:'rejected',withdraw:'withdrawn'};
      if (Object.hasOwn(states,op) && group.proposals.some(p=>p.id===pid)) {
        return spaceWrite(button,'POST',api+'/proposals/'+pid+'/'+op,{},r=>
          r.group_id===key && r.id===pid && r.state===states[op] && key,'提议已处理。');
      }
      return;
    }
    if (op==='cancel-share') {++seq;preview=null;return render()}
    if (op==='share') return showPreview(spaces.find(s=>shareable(s,selected))?.group_id);
    if (op==='confirm-share' && preview && !preview.loading) {
      const {group_id,source_version,rules_version}=preview;
      return spaceWrite(button,'POST',api+'/'+selected.id+'/share',{group_id,source_version,rules_version,redact:true},
        r=>r.group_id===group_id && r.user_id===uid && r.source_memory_id===selected.id &&
          r.text===preview.text && ['pending','approved'].includes(r.state) && group_id,
        r=>r.state==='approved'?'已发布到共享空间。':'已提交，请在共享空间查看待处理提议。');
    }
    if (op==='audit'||(ws==='all' && (op==='set'||op==='maint'))) {
      if (tab!==op) {++seq;tab=op;selected=preview=group=null;creating=false;render()}
      return;
    }
    if (refreshPanel && op==='refresh') return refreshPanel();
    if (refreshPanel && op!=='browse' && op!=='pending') return;
    const g=grants[button.closest('[data-grant]')?.dataset.grant];
    if (kind!==undefined || tier!==undefined || status!==undefined) {
      filters.q=root.querySelector('[name=q]').value.trim();
      if(kind!==undefined) filters.kind=kind;
      if(tier!==undefined) filters.tier=tier;
      if(status!==undefined) filters.status=status;
      return load(false,'',false);
    }
    if (op==='refresh' || op==='more') return load(op==='more');
    if (op==='browse'||op==='pending') {
      tab=op; selected=group=preview=null;creating=false;
      render();
      return load(false,'',false);
    }
    if (memId) {++seq;preview=null;selected=rows.find(m=>m.id===memId);return render()}
    const m=selected;
    if (op==='lineage' && m) {
      const holder=root.querySelector('[data-lineage]');
      holder.innerHTML='<div></div>';
      return showMemoryLineage(holder.firstChild,context,m.id,m.version,()=>load(false,'已撤销。'));
    }
    const answer=button.dataset.answer;
    if (!op && !answer) return;
    const current=()=>active() && button.isConnected;
    busy=button.disabled=true;
    try {
      if (answer && tab==='pending') {
        const q=questions?.find(q=>q.id===button.closest('[data-question]')?.dataset.question);
        if (!q || !['keep_old','keep_both','use_new'].includes(answer) || (q.action==='expire' && answer==='keep_both')) return;
        await session.write('POST',api+'/questions/'+q.id,{answer},current);
        if (current()) await load(false,'已回答。');
        return;
      }
      if (op==='review' && g) {
        const item=await session.get(api+'/'+g.memory_id);
        if (!current()) return;
        if (item.owner_id!==uid || item.id!==g.memory_id || item.version!==g.version || item.status!=='active') return load(false,'记忆已变更，请重新核对。');
        selected=item;
        return render();
      }
      if (!m) return;
      if ((op==='save-statement'||op==='confirm-forget') && statement && m.kind!=='knowledge') {
        const forget=op==='confirm-forget', content=statement.value.trim();
        if (!forget && !content) {root.querySelector('[role=status]').textContent='记忆内容不能为空。';return}
        statement.readOnly=true;
        const item=forget?
          await session.write('POST',api+'/'+m.id+'/retract?version='+m.version,{},current):
          await session.write('PATCH',api+'/'+m.id,{version:m.version,content},current);
        if (!current()) return;
        if (item.id!==m.id || item.owner_kind!=='user' || item.owner_id!==uid || !countOK(item.version) || item.version<=m.version ||
            (forget?item.status!=='deleted':item.content!==content)) throw Error();
        await load(false,forget?'已忘记。':'记忆已保存。');
        return;
      }
      if ((op==='archive' || op==='restore') && m.kind!=='knowledge') {
        const next=op==='archive'?'archived':'active';
        const item=await session.write('POST',api+'/'+m.id+'/feedback',{signal:op,version:m.version},current);
        if (!current()) return;
        if (item.id!==m.id || item.owner_id!==uid || item.status!==next || item.version<=m.version) throw Error();
        await load(false,op==='archive'?'已归档，可在「已归档」里恢复。':'已恢复使用。');
        return;
      }
      if (op==='save'||op==='private') {
        const mode=op==='private'?'none':root.querySelector('[name=mode]').value;
        const readers=mode==='inherit'?null:{mode};
        if (mode==='bots') {
          readers.bot_ids=[...root.querySelectorAll('[name=bot]:checked')].map(b=>b.value);
          if (!readers.bot_ids.length) {root.querySelector('[role=status]').textContent='请选择至少一个 Bot。';return}
        }
        const change={version:m.version,readers};
        if (op==='save') change.sensitivity=root.querySelector('[name=sensitivity]').value;
        await session.write('PATCH',api+'/'+m.id,change,current);
      } else if (g && g.memory_id===m.id && g.version===m.version) {
        const send=()=>session.write('POST',api+'/'+m.id+'/sensitive-grants',{bot_id:g.bot_id,version:m.version,mode:op,run_id:op==='revoke'?null:g.run_id},current);
        try {await send()} catch(err) {
          if(op!=='always' || err.code!=='step_up_required') throw err;
          if(!current() || !await stepUp() || !current()) return;
          await send();
        }
      } else return;
      if(current()) await load(false,'权限已更新。');
    } catch(err) {
      if(current()) await load(false,err.status===409||err.status===404?'记录已变化，请重新核对。':'操作未完成，请刷新后重试。');
    } finally {busy=button.disabled=false}
  });
  load(false,'',false);
}

const auditOps={recall:'召回',read:'读取',write:'写入',edit:'编辑',share:'分享',propose:'提议',approve:'批准',
  reject:'拒绝',reveal_sensitive:'读取敏感记忆',export:'导出',forget:'忘记'};
const auditActors={user:'用户',bot:'Bot',member_bot:'成员 Bot',system:'系统',token:'令牌'};
const auditContexts={run:'运行',task:'任务',routine:'例程',conversation:'对话',import:'导入',maintenance:'维护'};
const auditDecisions={allow:'允许',deny:'拒绝',ask:'等待批准',approved_once:'本次批准',approved_always:'长期允许'};
const auditReasons={sensitive_requires_approval:'敏感记忆需要批准',reader_not_allowed:'不在可读范围',audit_export:'导出审计记录',
  compiler_candidates:'编译候选，尚未筛选',visibility_check:'复核可见性',learning_projection:'学习知识关联'};
const auditUuid=v=>typeof v==='string' && v.length===36 && /^[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12}$/i.test(v);
const auditTime=v=>typeof v==='string' && /(?:Z|[+-]\d{2}:\d{2})$/.test(v) && Number.isFinite(Date.parse(v));
const auditCursor=v=>{
  if (v===null) return true;
  if (typeof v!=='string' || v.length>140) return false;
  const [stamp,key,...rest]=v.split('|');
  return !rest.length && auditTime(stamp) && key?.startsWith('access:') && auditUuid(key.slice(7));
};

function mountAudit(panel,{uid,active,API,names,esc,initial}) {
  const url='/v1/memory/audit', limit=40;
  const activePanel=()=>active() && panel.isConnected;
  const btn=(action,label)=>`<button type="button" class="btn sm2" data-ma-action="${action}">${label}</button>`;
  const input=(name,label,options)=>`<label class="small">${label}<input class="field" name="${name}" ${options}></label>`;
  panel.innerHTML=`<form class="bopts" aria-label="筛选记忆审计">
    <label class="small">空间<select name="space" class="field"><option value="">我的记忆</option></select></label>
    ${input('actor','操作者 ID','maxlength="36" size="16" list="memAuditActors"')}
    <datalist id="memAuditActors">${[...names].filter(([id])=>auditUuid(id)).map(([id,name])=>`<option value="${id}" label="${esc(name)}"></option>`).join('')}</datalist>
    <label class="small">操作<select name="op" class="field"><option value="">全部</option>${Object.entries(auditOps).map(([op,label])=>`<option value="${op}">${label}</option>`).join('')}</select></label>
    ${input('memory_id','记忆 ID','maxlength="36" size="16"')}
    ${input('from','开始时间','type="datetime-local"')}${input('to','结束时间','type="datetime-local"')}
    <button class="btn sm2" type="submit">筛选</button>${btn('export','导出')}${btn('export-more','导出下一页')}
    </form><p class="small muted" data-ma-status role="status"></p>
    <div class="tablewrap" style="overflow-x:auto"><table class="ptab"><thead><tr>${['时间','谁','动作','记忆','范围','用途','结果'].map(label=>`<th scope="col">${label}</th>`).join('')}</tr></thead><tbody></tbody></table></div>
    <div>${btn('more','加载更多')}</div><aside data-ma-detail hidden></aside>`;
  const form=panel.querySelector('form'), table=panel.querySelector('tbody'), status=panel.querySelector('[data-ma-status]');
  const detail=panel.querySelector('[data-ma-detail]'), space=form.elements.space;
  const more=panel.querySelector('[data-ma-action="more"]'), exportBtn=panel.querySelector('[data-ma-action="export"]');
  const exportMore=panel.querySelector('[data-ma-action="export-more"]');
  const base=()=>new URLSearchParams({view:'access',limit});
  let filters=base(), next=null, csvNext=null, csvPages=0, detailSeq=0, querySeq=0;
  if (initial) {
    space.add(new Option(initial.name,'group:'+initial.group_id,true,true));
    filters.set('space',space.value);
  }
  let loading=false, exporting=false, retention=null;
  const csvCursors=new Set(), cursors=new Set(), ids=new Set();
  function updateControls() {
    more.hidden=!next; more.disabled=loading;
    exportMore.hidden=!csvNext; exportBtn.disabled=exportMore.disabled=loading || exporting || retention===null;
  }
  function say(message='') {
    status.textContent=[retention===null?'':`审计记录保留 ${retention} 天。`,message].filter(Boolean).join(' ');
  }
  async function loadSpaces() {
    try {
      const data=await API.get('/v1/groups');
      if (!activePanel() || !Array.isArray(data?.items) || data.items.length>200) return;
      for (const group of data.items) {
        if (auditUuid(group?.id) && group.id!==initial?.group_id && typeof group.name==='string' && group.name.length<=80) {
          space.add(new Option(group.name,'group:'+group.id));
        }
      }
    } catch { /* Personal audit remains available. */ }
  }
  const owner=()=>filters.get('space')?{kind:'group',id:filters.get('space').slice(6)}:{kind:'user',id:uid};
  const link=(kind,id)=>`<button type="button" class="link small" data-ma-link="${kind}" data-id="${id}" aria-label="${kind==='run'?'查看运行':'查看记忆'} ${id}">${id.slice(0,8)}</button>`;
  function row(r) {
    const expected=owner();
    const scope=expected.kind+':'+expected.id;
    if (!auditUuid(r?.id) || r.owner?.id!==expected.id || r.owner.kind!==expected.kind || !auditTime(r.at) ||
        !auditUuid(r.actor?.id) || !Object.hasOwn(auditActors,r.actor.kind) || !Object.hasOwn(auditOps,r.op) ||
        !Object.hasOwn(auditDecisions,r.decision) || !Array.isArray(r.memory_ids) ||
        r.memory_ids.length>32 || !r.memory_ids.every(auditUuid) ||
        (r.scope_id!==null && (typeof r.scope_id!=='string' || r.scope_id.length>1024 ||
          (r.scope_id!==scope && !r.scope_id.startsWith(scope+'/')))) ||
        (r.context!==null && (!auditUuid(r.context?.id) || !Object.hasOwn(auditContexts,r.context.kind)))) throw Error();
    const actor=names.get(r.actor.id)||auditActors[r.actor.kind];
    const context=r.context, purpose=context?(context.kind==='run'?'运行 '+link('run',context.id):auditContexts[context.kind]+' · '+context.id.slice(0,8)):'—';
    const tone=r.decision==='deny'?'bad2':r.decision==='ask'?'f-open':'run';
    const reason=Object.hasOwn(auditReasons,r.reason)?`<small class="muted" style="display:block">${auditReasons[r.reason]}</small>`:'';
    return `<tr data-ma-row="${r.id}"><td class="small num"><time datetime="${esc(r.at)}">${esc(new Date(r.at).toLocaleString('zh-CN'))}</time></td>
      <td class="small">${esc(actor)}<small class="muted" style="display:block">${r.actor.id}</small></td><td class="small">${auditOps[r.op]}</td>
      <td class="small">${r.memory_ids.map(id=>link('memory',id)).join(' ')||'—'}</td><td class="small">${esc(r.scope_id || (expected.kind==='group'?'共享空间':'个人'))}</td>
      <td class="small muted">${purpose}</td><td><span class="pill2 ${tone}">${auditDecisions[r.decision]}</span>${reason}</td></tr>`;
  }
  function closeDetail() { ++detailSeq; detail.hidden=true; detail.replaceChildren() }
  function clearResults() {
    ids.clear(); cursors.clear(); csvCursors.clear(); next=csvNext=null; csvPages=0; exporting=false;
    table.replaceChildren(); retention=null; closeDetail();
  }
  function unavailable() {
    ++querySeq;
    filters=new URLSearchParams(filters);
    loading=false; clearResults(); updateControls(); say('审计空间不可用。');
  }
  async function load(cursor=null) {
    const request=++querySeq, query=new URLSearchParams(filters);
    if (cursor) query.set('cursor',cursor);
    else clearResults();
    loading=true; updateControls(); say('正在读取审计记录…');
    try {
      const data=await API.get(url+'?'+query);
      if (!activePanel() || querySeq!==request) return;
      if (!Array.isArray(data?.items) || data.items.length>limit || data.retention_days!==180 ||
          !auditCursor(data.next_cursor) || (data.next_cursor && (cursors.has(data.next_cursor) || !data.items.length))) throw Error();
      const pageIds=new Set(data.items.map(r=>r?.id));
      if (pageIds.size!==data.items.length || [...pageIds].some(id=>ids.has(id))) throw Error();
      table.insertAdjacentHTML('beforeend',data.items.map(row).join(''));
      for (const id of pageIds) ids.add(id);
      retention=data.retention_days; next=data.next_cursor;
      if (next) cursors.add(next);
      say(ids.size?'':'没有符合的审计记录。');
    } catch (err) {
      if (!activePanel() || querySeq!==request) return;
      if (err.status===404) unavailable();
      else say('无法读取审计记录，请刷新重试。');
    } finally {
      if (activePanel() && querySeq===request) {loading=false;updateControls()}
    }
  }
  async function exportPage(cursor) {
    const selected=filters, query=new URLSearchParams(filters);
    const current=()=>activePanel() && filters===selected;
    query.set('format','csv'); query.set('limit','100');
    if (cursor) query.set('cursor',cursor);
    exporting=true; updateControls();
    try {
      await API.verify();
      if (!current()) return;
      const response=await fetch(url+'?'+query,{credentials:'same-origin',redirect:'error',headers:{Accept:'text/csv'}});
      if (response.status===401 && current()) location.replace('/login');
      if (response.status===404 && current()) return unavailable();
      if (!response.ok || response.headers.get('Content-Type')?.split(';',1)[0].trim()!=='text/csv') throw Error();
      const continuation=response.headers.get('X-Mantle-Next-Cursor'), file=await response.blob();
      await API.verify();
      if (!current()) return;
      if (!auditCursor(continuation) || (cursor && csvCursors.has(continuation)) || file.size>64*1024) throw Error();
      if (!cursor) {csvCursors.clear();csvPages=0}
      const href=URL.createObjectURL(file), download=document.createElement('a');
      download.href=href; download.download=`mantle-memory-audit-${++csvPages}.csv`; download.click();
      setTimeout(()=>URL.revokeObjectURL(href),1000);
      csvNext=continuation;
      if (csvNext) csvCursors.add(csvNext);
      say(`已导出第 ${csvPages} 页。`);
    } catch {
      if (current()) say('无法导出审计记录，请重试。');
    } finally {if(current()){exporting=false;updateControls()}}
  }
  async function showDetail(kind,id) {
    const request=++detailSeq, expected=owner(), section=kind==='memory'?'记忆':'运行';
    const current=()=>activePanel() && request===detailSeq;
    detail.hidden=false;
    detail.innerHTML=`<div class="mgcard"><b>${section} ${id}</b><p class="small" data-ma-detail-text>正在读取…</p>${btn('close','关闭')}</div>`;
    const text=detail.querySelector('[data-ma-detail-text]');
    try {
      const item=await API.get((kind==='memory'?'/v1/memory/':'/v1/runs/')+id);
      if (!current()) return;
      if (item?.id!==id) throw Error();
      if (kind==='memory') {
        if (item.owner_id!==expected.id || item.owner_kind!==expected.kind || typeof item.content!=='string') throw Error();
        text.textContent=item.content;
        text.style.whiteSpace='pre-wrap'; text.style.overflowWrap='anywhere';
      } else {
        if (typeof item.status!=='string' || item.status.length>32) throw Error();
        const labels={running:'进行中',paused:'已暂停',waiting:'等待中',done:'已完成',failed:'失败',cancelled:'已取消',lost:'已失联'};
        text.textContent=Object.hasOwn(labels,item.status)?labels[item.status]:item.status;
      }
    } catch {if(current()) text.textContent=`此${section}不可用。`}
  }
  form.addEventListener('submit',event=>{
    event.preventDefault();
    const data=new FormData(form), query=base();
    for (const field of ['actor','memory_id']) {
      const value=data.get(field).trim();
      if (value && !auditUuid(value)) return say('操作者和记忆 ID 必须是有效的 UUID。');
      if (value) query.set(field,value.toLowerCase());
    }
    for (const field of ['from','to']) {
      const value=data.get(field);
      if (!value) continue;
      const time=new Date(value);
      if (!Number.isFinite(time.valueOf())) return say('请输入有效的时间。');
      query.set(field,time.toISOString());
    }
    if (query.has('from') && query.has('to') && query.get('from')>query.get('to')) return say('开始时间须早于或等于结束时间。');
    for (const field of ['op','space']) if (data.get(field)) query.set(field,data.get(field));
    filters=query;
    load();
  });
  panel.addEventListener('click',event=>{
    const button=event.target.closest('button');
    if (!button || !activePanel()) return;
    const {maAction,maLink,id}=button.dataset;
    if (maAction==='close') return closeDetail();
    if (maLink && auditUuid(id)) return showDetail(maLink,id);
    if (loading) return;
    if (maAction==='more' && next) return load(next);
    if (exporting) return;
    if (maAction==='export') return exportPage(null);
    if (maAction==='export-more' && csvNext) return exportPage(csvNext);
  });
  loadSpaces(); load();
  return ()=>{filters=new URLSearchParams(filters);return load()};
}
