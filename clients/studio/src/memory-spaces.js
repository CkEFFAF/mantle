// Included only in the lazy memory module. Never infer group access from a workspace.
const spaceRoles={owner:'管理员',editor:'编辑者',viewer:'只读成员'};
const approvals={admin_approval:'管理员审批',self_confirm:'本人确认',direct:'直接发布'};
const readRules={members_only:'仅成员',members_bots:'成员及已授权的 Bot'};
const countOK=n=>Number.isSafeInteger(n) && n>=0;
const writer=s=>s?.role==='owner'||s?.role==='editor';
const approvalFor=(s,kind)=>s.rules.admin_kinds.includes(kind)?'admin_approval':s.rules.submit;
const shareable=(s,m)=>writer(s) && m?.owner_kind==='user' && m.status==='active' &&
  m.kind!=='knowledge' && m.sensitivity!=='sensitive' && !s.rules.forbidden_sensitivity.includes(m.sensitivity);

function checkedSpaces(data) {
  if (!Array.isArray(data) || data.length>200 || new Set(data.map(s=>s.group_id)).size!==data.length) throw Error();
  for (const s of data) {
    const r=s.rules;
    if (!auditUuid(s.group_id) || typeof s.name!=='string' || !s.name || s.name.length>320 ||
        !Object.hasOwn(spaceRoles,s.role) || !countOK(s.memory_count) || !countOK(s.pending_count) ||
        !countOK(r.version) || !Object.hasOwn(approvals,r.submit) || !Object.hasOwn(readRules,r.reader_policy) ||
        !Array.isArray(r.admin_kinds) || !Array.isArray(r.forbidden_sensitivity) || typeof r.redact!=='boolean') throw Error();
  }
  return data;
}

// The session cookie can change in another tab without remounting Studio.
// Check identity after receiving data and before every mutation, including step-up retries.
function memorySession(API,uid,active,invalidate) {
  async function verify() {
    if (!active()) throw Error();
    const s=await API.get('/v1/auth/session');
    if (!active()) throw Error();
    if (!s || s.user_id!==uid || s.mfa_pending || !s.csrf_token) {
      invalidate();
      throw Error();
    }
  }
  return {
    verify,
    async read(paths,optional=[]) {
      const responses=await Promise.all([
        ...paths.map(path=>API.get(path)),
        ...optional.map(path=>API.get(path).catch(()=>null)),
      ]);
      await verify();
      return responses;
    },
    async get(path) {
      const response=await API.get(path);
      await verify();
      return response;
    },
    async write(method,path,body,current) {
      await verify();
      if (!current()) throw Error();
      const response=await API.req(method,path,body);
      await verify();
      return response;
    },
  };
}

function sharedMemoryUI({uid,esc,ic,MKIND,TIER,btn,options}) {
  function picker(list,id) {
    if (list===null) return '<p class="small muted">共享空间暂时不可用，请刷新重试。</p>';
    return `<div class="mspaces">
      <button data-space="me" aria-pressed="${!id}">${ic('user',14)}我的记忆</button>
      ${list.map(s=>`<button data-space="${s.group_id}" aria-pressed="${s.group_id===id}">${ic('users',14)}${esc(s.name)}
        <small>${s.memory_count} 条${s.pending_count?' · '+s.pending_count+' 待处理':''}</small></button>`).join('')}
      <button data-mem-op="new-space">${ic('plus',14)}共享空间</button></div>`;
  }
  function create() {
    return `<form class="sharebox" data-space-create><label class="exf">共享空间名称
      <input class="field" name="spaceName" required maxlength="80" autocomplete="off"></label>
      <p class="small muted">初始只有你。默认开启脱敏，仅成员可读，贡献需管理员审批。</p>
      <div class="fgact"><button class="btn primary sm2" type="submit">创建</button>${btn('cancel-space','取消')}</div></form>`;
  }
  function share(list,m,preview) {
    const targets=list?.filter(s=>shareable(s,m))||[];
    if (!targets.length) return '';
    if (!preview) return btn('share',ic('users',12)+'分享到共享空间');
    return `<div class="sharebox"><label class="exf">分享到共享空间
      <select class="field" name="shareTarget">${targets.map(s=>`<option value="${s.group_id}" ${preview.group_id===s.group_id?'selected':''}>${esc(s.name)}</option>`).join('')}</select></label>
      <p class="small muted">只分享下方陈述，不含原对话。请检查脱敏结果，发布后副本归群组。</p>
      ${preview.loading?'<p role="status">正在生成预览…</p>':`<div class="mprev" style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(preview.text)}</div>
      <p class="small">按空间规则：${approvals[preview.approval]}</p>`}
      <div class="fgact">${preview.loading?'':btn('confirm-share','确认分享',true)}${btn('cancel-share','取消')}</div></div>`;
  }
  function rules(s) {
    const r=s.rules;
    const setting=(key,label,values)=>`<label class="exf">${label}<select name="${key}" class="field">${options(values,r[key])}</select></label>`;
    const kinds=r.admin_kinds.map(k=>MKIND[k]).filter(Boolean).join('、');
    return `<div class="mgcard"><b>${ic('shield',14)} 贡献规则</b>
      ${s.role==='owner'?`<form data-space-rules>${setting('submit','提交方式',approvals)}${setting('reader_policy','可读范围',readRules)}
        <label class="small"><input type="checkbox" name="redact" ${r.redact?'checked':''}> 强制脱敏</label>
        <button class="btn sm2" type="submit">保存规则</button></form>`:
        `<p class="small">${approvals[r.submit]} · ${readRules[r.reader_policy]} · ${r.redact?'强制脱敏':'默认脱敏'}</p>`}
      <p class="small muted">${kinds?esc(kinds)+'始终需管理员审批。':''}敏感记忆和学习投影不能分享。Bot 提议须人工确认。</p></div>`;
  }
  function proposal(p,members,space) {
    const mine=p.user_id===uid;
    const review=writer(space) && (p.approval==='self_confirm'?mine:space.role==='owner');
    const name=members.find(m=>m.user_id===p.user_id)?.username;
    return `<div class="mrow pend" data-proposal="${p.id}"><div style="flex:1;min-width:0">
      <span class="small muted">${mine?'你':esc(name||'成员')}${p.bot_id?' 的 Bot':''} · ${MKIND[p.kind]} · ${approvals[p.approval]}</span>
      <p style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(p.text)}</p>
      <div class="mdacts">${review?btn('approve',p.approval==='self_confirm'?'确认发布':'批准',true)+btn('reject','拒绝'):''}
      ${mine && writer(space)?btn('withdraw','撤回提议'):''}</div></div></div>`;
  }
  function body(s,{members,proposals,items,next_cursor},selected) {
    const m=items.find(i=>i.id===selected)||items[0];
    return `<div class="gshare"><div class="mgrow">
      <div class="mgcard"><b>${ic('users',14)} 成员 · ${members.length}</b><ul class="gmem">${members.map(u=>
        `<li><span class="gav">${esc(Array.from(u.username)[0])}</span>${esc(u.username)}${u.user_id===uid?'（你）':''}<span class="small muted">${spaceRoles[u.role]}</span></li>`).join('')}</ul></div>
      ${rules(s)}
      <div class="mgcard"><b>${ic('audit',14)} 共享记忆</b><p class="small">${s.memory_count} 条记忆 · ${s.pending_count} 条待处理</p>
        ${btn('space-audit','看审计')}</div></div>
      ${proposals.length?`<div class="mlist"><b>待处理</b>${proposals.map(p=>proposal(p,members,s)).join('')}</div>`:''}
      <div class="mbrowse"><div class="mlist">${items.map(t=>`<button class="mcard st-active ${m.id===t.id?'on':''}" data-shared-id="${t.id}">
        <span class="mct">${esc(t.content)}</span><span class="mcm">${MKIND[t.kind]} · ${TIER[t.tier][0]}</span></button>`).join('')||'<p class="small muted">暂无共享记忆</p>'}
        ${next_cursor?btn('space-more','加载更多'):''}</div>
        ${m?`<aside class="mdet"><span class="pill2">${MKIND[m.kind]} · ${TIER[m.tier][0]}</span>
          <p style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(m.content)}</p>
          <p class="small muted">共享记忆只显示陈述，不显示贡献者的对话。</p><h4>谁能读</h4>${readRules[s.rules.reader_policy]}</aside>`:''}
      </div></div>`;
  }
  return {picker,create,share,body};
}

async function readSpace(session,id,uid,MKIND,TIER,previous) {
  const scope='group:'+id, query=new URLSearchParams({scope});
  if (previous?.next_cursor) query.set('cursor',previous.next_cursor);
  const [raw,members,proposals,page]=await session.read([
    '/v1/memory/spaces','/v1/groups/'+id+'/members',
    '/v1/memory/spaces/'+id+'/proposals?state=pending','/v1/memory?'+query,
  ]);
  const list=checkedSpaces(raw), space=list.find(s=>s.group_id===id);
  if (!space || !Array.isArray(members) || !members.some(m=>m.user_id===uid && m.role===space.role) ||
      members.some(m=>!auditUuid(m.user_id) || !Object.hasOwn(spaceRoles,m.role) || typeof m.username!=='string' || !m.username) ||
      !Array.isArray(proposals) || proposals.some(p=>p.group_id!==id || p.state!=='pending' || !auditUuid(p.id) ||
        !auditUuid(p.user_id) || (p.user_id!==uid && (space.role!=='owner' || p.source_memory_id!=null)) ||
        !['admin_approval','self_confirm'].includes(p.approval) || !Object.hasOwn(MKIND,p.kind) ||
        p.kind==='knowledge' || typeof p.text!=='string') ||
      !Array.isArray(page.items) || page.items.some(m=>!auditUuid(m.id) || m.status!=='active' || m.owner_kind!=='group' ||
        m.owner_id!==id || m.scope_id!==scope || !Object.hasOwn(MKIND,m.kind) || !Object.hasOwn(TIER,m.tier) ||
        m.kind==='knowledge' || m.sensitivity==='sensitive' || typeof m.content!=='string') ||
      (page.next_cursor!=null && (typeof page.next_cursor!=='string' || page.next_cursor===previous?.next_cursor))) throw Error();
  const items=(previous?.items||[]).concat(page.items);
  if (new Set(items.map(m=>m.id)).size!==items.length) throw Error();
  return {list,space,members,proposals,items,next_cursor:page.next_cursor};
}
