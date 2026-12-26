// Instance administration. The server remains the authority for every operation.
const prefix='/admin/v1/';
const uuid=v=>typeof v==='string' && /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v);
const when=v=>typeof v==='string' && Number.isFinite(Date.parse(v));
const stamp=v=>new Date(v).toLocaleString('zh-CN',{hour12:false});
const statuses={active:'活跃',suspended:'停用',pending_approval:'待审批',pending_verification:'待验证',deleted:'已删除'};
const actions={approve:'批准加入',suspend:'停用',reactivate:'恢复使用','password-reset':'发送密码重置邮件',
  'reset-link':'生成密码重置链接',revoke:'作废',promote:'设为管理员',demote:'取消管理员'};
const user=u=>uuid(u?.id) && typeof u.username==='string' && typeof u.is_admin==='boolean' &&
  Object.hasOwn(statuses,u.status) && (u.last_seen_at==null || when(u.last_seen_at));
const invite=i=>uuid(i?.id) && uuid(i.created_by) && when(i.expires_at) && when(i.created_at) &&
  (i.used_at===null || when(i.used_at)) && (i.revoked_at===null || when(i.revoked_at));
const unused=i=>!i.used_at && !i.revoked_at && Date.parse(i.expires_at)>Date.now();
const secret=v=>typeof v==='string' && /^[A-Za-z0-9_-]{43}$/.test(v);
const button=(key,title,primary=false)=>`<button type="button" class="btn sm2${primary?' primary':''}" data-admin="${key}">${title}</button>`;
const fail=e=>({404:'对象已不可用，请刷新后核对。',409:'状态已变化，请刷新后核对。',422:'输入无效，请核对到期时间。',
  429:'操作过于频繁，请稍后再试。',503:'服务暂不可用，请稍后刷新。'}[e?.status]||'未能确认结果，请先刷新核对。');

export function mount(root,{cache,active,uid,API,stepUp,esc,ic,mgH,srow,sgroup,denied}) {
  const waiting=root.innerHTML;
  let users=[],invites=[],next={},mail=null,mode=null,seq=0,stopped=false,busy=false,panel=null,confirm=null;
  const current=()=>!stopped && root.isConnected && active();
  function clearSecret() {
    const field=root.querySelector('[data-once]');
    if (field) {field.value='';field.closest('[data-disclosure]').remove()}
  }
  function detach() {
    stopped=true;
    clearSecret();
    root.replaceChildren();
    root.onclick=root.onsubmit=null;
    document.removeEventListener('visibilitychange',onVisibility);
  }
  function block() {
    if (!current()) return;
    detach();
    root.hidden=false;
    root.textContent='账号或管理权限已变化，请重新打开设置。';
    denied();
  }
  const session=settingsSession(API,uid,current,block);
  async function authorize() {
    const me=await session.get('/v1/me');
    if (!current() || me?.user_id!==uid || me.is_admin!==true) {block();throw Error()}
  }
  const changes=u=>{
    if (!u || u.id===uid) return [];
    if (u.is_admin) return u.status==='deleted'?[]:['demote'];
    switch (u.status) {
      case 'pending_approval':return ['approve'];
      case 'suspended':return ['reactivate'];
      case 'active':return ['promote','suspend',...(mail==null?[]:[mail?'password-reset':'reset-link'])];
      default:return [];
    }
  };
  function onVisibility() {
    if (!current()) return;
    root.hidden=true;
    if (document.hidden) {
      if (root.querySelector('[data-once]')) {
        clearSecret();
        root.querySelector('[role=status]').textContent='已隐藏，完整内容无法再次查看。';
      }
      return;
    }
    void authorize().then(()=>{
      if (current() && !document.hidden) root.hidden=false;
    }).catch(block);
  }
  document.addEventListener('visibilitychange',onVisibility);

  function manage(u) {
    const choices=changes(u);
    const role=u.is_admin?'管理员':'普通用户';
    const label=esc(u.username);
    const control=choices.length?`<button type="button" class="iconbtn sm" data-admin="manage" data-id="${u.id}"
      aria-expanded="${panel===u.id}" aria-label="管理 ${label}">${ic('gear',14)}</button>`:'';
    const detail=panel===u.id?`<tr><td colspan="3"><div class="fgact">
      ${choices.map(k=>button(k,actions[k])).join('')}${button('close','收起')}</div></td></tr>`:'';
    return `<tr class="${u.status==='suspended'?'off':''}"><th scope="row"><span class="v7u">
      <span class="v7ua">${esc([...u.username][0]||'·')}</span><span><b>${label}</b>
      <small class="muted">${role}${u.status==='active'?'':' · '+statuses[u.status]}</small></span></span></th>
      <td class="small muted" data-l="最近使用">${u.last_seen_at?stamp(u.last_seen_at):'从未登录'}</td><td class="r">${control}</td></tr>${detail}`;
  }
  function inviteRow(row) {
    const used=users.find(u=>u.id===row.used_by);
    const state=row.revoked_at?'已作废':row.used_at?'已使用'+(used?' · '+esc(used.username):''):unused(row)?'未使用':'已过期';
    return srow('邀请记录 · '+row.id.slice(-8),state+' · '+stamp(row.expires_at)+' 到期',
      unused(row)?`<button type="button" class="btn sm2" data-admin="revoke" data-id="${row.id}">作废</button>`:'');
  }
  function passwordForm() {
    if (confirm) {
      const label=confirm.kind==='revoke'?'邀请记录 · '+confirm.id.slice(-8):users.find(u=>u.id===confirm.id).username;
      const note=confirm.kind==='suspend'?'停用后，该用户将无法登录。':
        confirm.kind==='promote'?'管理员可以管理用户、邀请、共享模型和实例设置，但看不到别人的内容。':
        confirm.kind==='demote'?'对方保留账号和自己的内容，只是不能再管理这个实例。':
        confirm.kind==='reset-link'?'链接只展示一次，请仅通过可信途径交给该用户。':'';
      return `<section class="mgcard" data-confirm><b>${actions[confirm.kind]} · ${esc(label)}</b>
        <p class="small muted">${note}</p><div class="fgact">${button('confirm','确认'+actions[confirm.kind],true)}
        ${button('close','取消')}</div></section>`;
    }
    if (panel==='create') return `<form data-create class="mgcard"><b>创建用户</b>
      <label class="exf">用户名<input class="field" name="username" required minlength="3" maxlength="32"
        pattern="[A-Za-z0-9][A-Za-z0-9_.\\-]+" autocomplete="off" spellcheck="false"></label>
      <label class="exf">邮箱<input class="field" name="email" type="email" required maxlength="254" autocomplete="off"></label>
      <p class="small muted">${mail===false?'创建后显示一次性链接，由对方自己设置密码。':'创建后向该邮箱发送设置密码的邮件。'}</p>
      <div class="fgact"><button type="submit" class="btn primary sm2">创建</button>${button('close','取消')}</div></form>`;
    if (panel!=='invite') return '';
    return `<form data-invite class="mgcard"><label class="exf">到期时间（本地）<input type="datetime-local"
      class="field" name="expires" required></label><p class="small muted">每个邀请码只可使用一次，完整内容只显示一次。
      ${mode==='closed'?'当前实例已关闭注册。':''}</p>
      <div class="fgact"><button type="submit" class="btn primary sm2">确认生成</button>${button('close','取消')}</div></form>`;
  }
  function render(note='') {
    clearSecret();
    root.innerHTML=mgH('用户与邀请','这个实例的用户与内测邀请。管理操作记入审计。',
      `<span style="display:flex;gap:6px">${button('invite',ic('key',14)+'生成邀请码')}
        ${button('create',ic('plus',14)+'创建用户',true)}</span>`)+
      `<p class="small muted" role="status">${esc(note)}</p><div data-result></div>${passwordForm()}
      <div class="tablewrap sgbox"><table class="ptab v7users"><thead><tr><th scope="col">用户</th>
      <th scope="col">最近使用</th><th scope="col"></th></tr></thead><tbody>${users.map(manage).join('')}</tbody></table></div>
      ${next.users?button('users','更多用户'):''}
      <section class="sgroup"><h3>内测邀请码</h3>${sgroup('',invites.map(inviteRow).join('')||'<p class="small muted">暂无邀请记录</p>')}
      ${next.invites?button('invites','更多邀请'):''}
      <p class="small muted">列表仅显示邀请记录编号。完整邀请码仅在生成时显示一次。</p></section>${button('refresh','刷新')}`;
  }
  function disclose(kind,value) {
    if (document.hidden || !current()) return;
    const isInvite=kind==='issue';
    const box=root.querySelector('[data-result]');
    box.innerHTML=`<div class="mgcard" data-disclosure><label class="exf">${isInvite?'邀请码':'密码重置链接'} · 仅显示一次
      <input data-once class="field" readonly autocomplete="off" spellcheck="false"></label>
      ${button('hide','已保存，隐藏')}</div>`;
    const field=box.querySelector('input');
    field.value=value;
    field.focus();
    field.select();
  }
  function checked(page,kind,previous=[]) {
    if (!Array.isArray(page?.items) || page.items.length>50 || !page.items.every(kind==='users'?user:invite) ||
      (page.next_cursor!==null && (!uuid(page.next_cursor)||page.items.at(-1)?.id!==page.next_cursor))) throw Error();
    const rows=previous.concat(page.items);
    if (new Set(rows.map(r=>r.id)).size!==rows.length) throw Error();
    return rows;
  }
  function failed(e,reading=false) {
    if (!current()) return;
    if (e?.status===401 || e?.status===403) return block();
    clearSecret();
    root.innerHTML=`<p role="alert">${reading?'读取实例管理失败，请重试。':fail(e)}</p>${button('refresh','刷新')}`;
  }
  async function load(note='',kind=null,force=true) {
    if (!current()) return;
    const id=++seq;
    busy=true;
    panel=confirm=null;
    clearSecret();
    if (!users.length && !cache.has('lists')) root.innerHTML = waiting;
    try {
      const path=k=>prefix+k+'?limit=50'+(kind?'&cursor='+next[k]:'');
      if (kind) {
        await authorize();
        const page=await session.get(path(kind));
        if (kind==='users') users=checked(page,kind,users);
        else invites=checked(page,kind,invites);
        next[kind]=page.next_cursor;
        if (id===seq && current()) render(note);
      } else await cache.swr('lists',async()=>{
        await authorize();
        return session.read([path('users'),path('invites')],['/v1/auth/config']);
      },([u,i,config])=>{
        if (id!==seq || !current()) return;
        users=checked(u,'users');
        invites=checked(i,'invites');
        next={users:u.next_cursor,invites:i.next_cursor};
        mail=typeof config?.mail_enabled==='boolean'?config.mail_enabled:null;
        mode=config?.registration_mode;
        render(note);
      },{force,lock:force,root,active:()=>id===seq && current(),verify:authorize});
    } catch(e) {if (id===seq) failed(e,true)}
    finally {if (id===seq) busy=false}
  }
  // The account starts with a random password that nobody sees. The owner replaces it
  // through the ordinary one-time reset, so an administrator never knows a password.
  async function create(username,email) {
    if (busy || !current()) return;
    busy=true;
    const rev=++seq,valid=()=>current() && seq===rev;
    root.querySelectorAll('button,input').forEach(b=>{b.disabled=true});
    const password=[...crypto.getRandomValues(new Uint8Array(32))].map(b=>b.toString(16).padStart(2,'0')).join('');
    const write=async(path,body)=>{
      await authorize();
      return session.write('POST',prefix+path,body,valid);
    };
    let made=null;
    try {
      const body={username,email,password};
      try {made=await write('users',body)}
      catch(e) {
        if (e?.code!=='step_up_required' || !valid()) throw e;
        if (!await stepUp()) {
          if (valid()) {await authorize();if (valid()) render('已取消验证，未提交。')}
          return;
        }
        made=await write('users',body);
      }
      if (!valid()) return;
      if (!user(made) || made.username!==username) throw Error();
      const reset=await write('users/'+made.id+(mail===false?'/reset-link':'/password-reset'));
      if (!valid()) return;
      busy=false;
      await load('已创建 '+username+(mail===false?'，请把下面的链接交给对方设置密码。':'，设置密码的邮件已发送。'));
      if (mail===false && current()) disclose('reset-link',resetLink(reset));
    } catch(e) {
      if (seq!==rev && !made) return;
      busy=false;
      if (made && current()) await load('已创建 '+username+'，但没有生成设密链接，请在用户列表里重试。');
      else if ([409,422].includes(e?.status) && valid()) {
        panel='create';
        render(e.status===409?'用户名或邮箱已被使用。':'用户名或邮箱格式不正确。');
      } else failed(e);
    } finally {if (seq===rev) busy=false}
  }
  function resetLink(result) {
    if (typeof result?.link!=='string') throw Error();
    const url=new URL(result.link,location.origin);
    if (url.origin!==location.origin || url.pathname!=='/password-reset' || url.search ||
        url.username || url.password || !url.hash.startsWith('#token=') || !secret(url.hash.slice(7))) throw Error();
    return url.href;
  }
  function target(kind,id) {
    if (kind==='issue') return panel==='invite';
    if (kind==='revoke') return invites.some(i=>i.id===id && unused(i));
    return changes(users.find(u=>u.id===id)).includes(kind);
  }
  async function change(kind,id,body) {
    if (busy || !current() || !target(kind,id)) return;
    busy=true;
    const rev=++seq,valid=()=>current() && seq===rev && target(kind,id);
    const path=prefix+(kind==='issue'?'invites':kind==='revoke'?'invites/'+id:'users/'+id+'/'+kind);
    const write=async()=>{
      await authorize();
      return session.write(kind==='revoke'?'DELETE':'POST',path,body,valid);
    };
    clearSecret();
    root.querySelectorAll('button,input').forEach(b=>{b.disabled=true});
    try {
      let result;
      try {result=await write()}
      catch(e) {
        if (e?.code!=='step_up_required' || !current() || seq!==rev) throw e;
        const verified=valid() && await stepUp();
        if (!current() || seq!==rev) return;
        if (!valid()) {await load('操作对象已变化，请重新核对。');return}
        if (!verified) {
          await authorize();
          if (current() && seq===rev) render('已取消验证，未提交。');
          return;
        }
        result=await write();
      }
      if (!current() || seq!==rev) return;
      await authorize();
      if (!current() || seq!==rev) return;
      if (kind==='issue' || kind==='reset-link') {
        panel=confirm=null;
        if (result?.secret_shown===true) {await load('该操作已处理，无法再次显示完整内容。');return}
        let value;
        if (kind==='issue') {
          if (!invite(result) || result.created_by!==uid || !secret(result.code)) throw Error();
          const {code,...record}=result;
          invites=[record,...invites.filter(i=>i.id!==record.id)];
          value=code;
        } else {
          value=resetLink(result);
        }
        render(document.hidden?'已生成并隐藏，完整内容无法再次查看。':'已生成，关闭后无法再次查看完整内容。');
        disclose(kind,value);
      } else {
        await load(kind==='password-reset'?'已提交邮件重置请求。':'已更新。');
      }
    } catch(e) {if (seq===rev) failed(e)}
    finally {if (seq===rev) busy=false}
  }
  root.onsubmit=e=>{
    e.preventDefault();
    if (!busy && current() && panel==='create' && e.target.matches('[data-create]')) {
      const {username,email}=e.target.elements;
      return void create(username.value.trim(),email.value.trim());
    }
    if (busy || !current() || panel!=='invite' || !e.target.matches('[data-invite]')) return;
    const date=new Date(e.target.elements.expires.value);
    if (!Number.isFinite(+date) || +date<=Date.now()) {
      root.querySelector('[role=status]').textContent='请选择未来的到期时间。';return;
    }
    void change('issue',null,{expires_at:date.toISOString()});
  };
  root.onclick=e=>{
    const b=e.target.closest('[data-admin]');
    if (!b || busy || !current()) return;
    clearSecret();
    const {admin:key,id}=b.dataset;
    if (key==='hide') {root.querySelector('[role=status]').textContent='已隐藏。';return}
    if (key==='refresh') {void load();return}
    if (['users','invites'].includes(key) && next[key]) {void load('',key);return}
    if (key==='confirm' && confirm) {void change(confirm.kind,confirm.id);return}
    confirm=null;
    if (key==='manage') panel=panel===id?null:id;
    else if (key==='invite'||key==='create') panel=key;
    else if (Object.hasOwn(actions,key)) {
      const subject=key==='revoke'?id:panel;
      if (!target(key,subject)) return;
      confirm={kind:key,id:subject};
      panel=null;
    } else panel=null;
    render();
    root.querySelector('[data-confirm], [data-invite], [data-disclosure]')?.scrollIntoView?.({block:'nearest'});
  };
  void load('',null,false);
  return detach;
}
