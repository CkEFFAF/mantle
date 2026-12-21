// W-06. The parent settings view owns the account and the workspace selection.
export function mount(root,{ws,uid,active,API,bots,stepUp,esc,ic,mgH,MKIND,TIER}) {
  let rows=[], grants=[], selected=null, cursor=null, tab='browse', seq=0, busy=false;
  const filters={q:'',kind:'',tier:''};
  const names=new Map(bots.map(b=>[b.id,b.name]));
  const sensitivity={normal:'普通',personal:'个人',sensitive:'敏感'};
  const policies={inherit:'沿用范围默认',all_bots:'范围内全部 Bot',bots:'指定 Bot',none:'仅自己'};
  const api='/v1/memory';
  const btn=(op,label,primary=false)=>`<button type="button" class="btn sm2 ${primary?'primary':''}" data-mem-op="${op}">${label}</button>`;
  const options=(list,value)=>Object.entries(list).map(([k,n])=>`<option value="${k}" ${k===value?'selected':''}>${n}</option>`).join('');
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
    return `<aside class="mdet"><span class="pill2">${MKIND[m.kind]} · ${sensitivity[m.sensitivity]}</span>
      <p style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(m.content)}</p>
      <h4>谁能读</h4>${editors}<p class="small muted">只在 Bot 已有范围内生效。修改后原授权失效。</p>
      ${grants.map((g,i)=>g.memory_id===m.id && g.version===m.version?grantActions(g,i,false):'').join('')}</aside>`;
  }
  function render(message='') {
    const pending=grants.filter(g=>g.state==='pending').length;
    const body=tab==='pending'?`<div class="mbrowse three"><div class="mlist" style="grid-column:span 2">${grants.map((g,i)=>grantActions(g,i,true)).join('')||'<p class="small muted">暂无敏感读取申请或授权</p>'}</div>${detail(selected)}</div>`:
      `<div class="mbrowse three"><form class="mfilt"><label class="ksearch">${ic('searchS',13)}<input aria-label="搜索记忆" name="q" maxlength="200" placeholder="搜索记忆" value="${esc(filters.q)}"></label>
      <b class="small muted">层级</b><div class="tchips">${[['','全部'],...Object.entries(TIER).map(([k,v])=>[k,v[0]])].map(([k,v])=>`<button type="button" class="tchip nob" aria-pressed="${filters.tier===k}" data-tier="${k}">${v}</button>`).join('')}</div>
      <b class="small muted">类型</b><div class="tchips">${[['','全部'],...Object.entries(MKIND)].map(([k,v])=>`<button type="button" class="tchip nob" aria-pressed="${filters.kind===k}" data-kind="${k}">${v}</button>`).join('')}</div></form>
      <div class="mlist">${rows.map(card).join('')||'<p class="small muted">没有符合的记忆</p>'}${cursor?btn('more','加载更多'):''}</div>${detail(selected)}</div>`;
    root.innerHTML=mgH('记忆',ws==='all'?'个人及各工作面的记忆':'此工作面和成员 Bot 的记忆',btn('refresh','刷新'))+
      `<div class="mtabs" role="tablist"><button role="tab" data-mem-op="browse" aria-selected="${tab==='browse'}">${ic('grid',14)}浏览</button>
      <button role="tab" data-mem-op="pending" aria-selected="${tab==='pending'}">${ic('inbox',14)}待处理${pending?' <em>'+pending+'</em>':''}</button></div>
      <div class="small muted" role="status">${esc(message)}</div><div class="mtb">${body}</div>`;
  }
  async function load(more=false,message='') {
    const id=++seq;
    const p=new URLSearchParams();
    if (ws!=='all') p.set('workspace',ws);
    for (const [key,value] of Object.entries(filters)) if (value) p.set(key,value);
    if (more && cursor) p.set('cursor',cursor);
    try {
      const data=await API.get(api+'/access?'+p);
      if (id!==seq || !active()) return;
      if (!Array.isArray(data.items) || data.items.some(m=>m.owner_id!==uid || m.owner_kind!=='user') || !Array.isArray(data.grants)) throw Error();
      rows=more?rows.concat(data.items):data.items;
      grants=data.grants; cursor=data.next_cursor;
      selected=tab==='browse'?rows.find(m=>m.id===selected?.id)||rows[0]:null;
      render(message);
    } catch {
      if (id===seq && active()) {
        rows=[]; grants=[]; selected=cursor=null;
        render('无法读取记忆，请刷新重试。');
      }
    }
  }
  root.addEventListener('submit',e=>{e.preventDefault();if(!busy){filters.q=e.target.elements.q.value.trim();load()}});
  root.addEventListener('change',e=>{
    if (e.target.name==='mode') root.querySelector('[data-reader-list]').hidden=e.target.value!=='bots';
  });
  root.addEventListener('click',async e=>{
    const button=e.target.closest('button');
    if (!button || !active() || busy) return;
    const {memOp:op,memId,kind,tier}=button.dataset;
    const g=grants[button.closest('[data-grant]')?.dataset.grant];
    if (kind!==undefined || tier!==undefined) {
      filters.q=root.querySelector('[name=q]').value.trim();
      if(kind!==undefined) filters.kind=kind;
      if(tier!==undefined) filters.tier=tier;
      return load();
    }
    if (op==='refresh' || op==='more') return load(op==='more');
    if (op==='browse'||op==='pending') {tab=op;selected=null;return load()}
    if (memId) {selected=rows.find(m=>m.id===memId);return render()}
    const m=selected;
    const current=()=>active() && button.isConnected;
    busy=button.disabled=true;
    try {
      if (op==='review' && g) {
        const item=await API.get(api+'/'+g.memory_id);
        if (!current()) return;
        if (item.owner_id!==uid || item.id!==g.memory_id || item.version!==g.version || item.status!=='active') return load(false,'记忆已变更，请重新核对。');
        selected=item;
        return render();
      }
      if (!m) return;
      if (op==='save'||op==='private') {
        const mode=op==='private'?'none':root.querySelector('[name=mode]').value;
        const readers=mode==='inherit'?null:{mode};
        if (mode==='bots') {
          readers.bot_ids=[...root.querySelectorAll('[name=bot]:checked')].map(b=>b.value);
          if (!readers.bot_ids.length) {root.querySelector('[role=status]').textContent='请选择至少一个 Bot。';return}
        }
        const change={version:m.version,readers};
        if (op==='save') change.sensitivity=root.querySelector('[name=sensitivity]').value;
        await API.patch(api+'/'+m.id,change);
      } else if (g && g.memory_id===m.id && g.version===m.version) {
        const send=()=>API.post(api+'/'+m.id+'/sensitive-grants',{bot_id:g.bot_id,version:m.version,mode:op,run_id:op==='revoke'?null:g.run_id});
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
  load();
}
