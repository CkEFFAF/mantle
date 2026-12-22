// Notification destinations are personal. A workspace only chooses among verified destinations.
const transports={email:'电子邮件',web_push:'浏览器推送',telegram:'Telegram 私聊',qq:'QQ 私聊',webhook:'Webhook'};
const priorities={normal:'普通',high:'高',urgent:'紧急'};
const events={'task.done':'任务完成','task.failed':'任务失败','task.waiting':'任务等你处理','message.question':'Bot 提问',
  'approval.requested':'审批请求','memory.question':'记忆冲突','workflow.notice':'工作流通知','research.notice':'科研规则',
  'learning.exam.due':'练习测验','trigger.disabled':'触发器停用','connector.tools_changed':'外部工具变化','digest.ready':'每日摘要'};
const senders={email:'inbox',web_push:'bell',telegram:'send',qq:'chat',webhook:'plug'};
const endpoint='/v1/notification-channels',preferences='/v1/notification-settings';
const validId=s=>typeof s==='string' && /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(s);
const validChannel=c=>validId(c.id) && Object.hasOwn(transports,c.kind) && Object.hasOwn(priorities,c.minimum) &&
  typeof c.name==='string' && (c.kinds==null || Array.isArray(c.kinds)) && typeof c.enabled==='boolean' && Number.isSafeInteger(c.version) && c.version>0;
const connected=c=>c.enabled && !!c.verified_at;
const button=(key,label)=>`<button class="btn sm2" type="button" data-ch="${key}">${label}</button>`;
const save=label=>`<button class="btn primary sm2" type="submit">${label}</button>`;
const menu=(key,label,values,current)=>`<label class="exf">${label}<select class="field" name="${key}">
  ${Object.entries(values).map(([k,v])=>`<option value="${k}" ${current===k?'selected':''}>${v}</option>`).join('')}</select></label>`;
const toggle=(key,label,on)=>`<label><input type="checkbox" name="${key}" ${on?'checked':''}> ${label}</label>`;
const kindPicker=chosen=>`<fieldset class="exf" style="border:0;padding:0;margin:0"><legend>发送哪些事件</legend>
  <div class="v5tags">${Object.entries(events).map(([k,v])=>`<label class="v5ck"><input type="checkbox" name="event" value="${k}"
    ${!chosen || chosen.includes(k)?'checked':''}>${v}</label>`).join('')}</div></fieldset>`;
const minimum=value=>menu('minimum','最低优先级',priorities,value);
const targetKey='notify.channels', hoursKey='notify.quiet_hours';

function reason(kind,config) {
  if (kind==='email' && !config.smtp) return '实例未配置邮件服务。';
  if (['qq','webhook'].includes(kind) && !config.relay) return '实例未配置允许的目标主机。';
  if (kind==='web_push' && !(config.application_key && window.isSecureContext &&
      'Notification' in window && 'PushManager' in window && navigator.serviceWorker)) return '当前浏览器或实例不支持推送。';
  return '';
}
async function pushDestination(key,current) {
  const registration=await navigator.serviceWorker.getRegistration();
  if (!current() || !registration?.active || !registration.pushManager) throw Error();
  if (await Notification.requestPermission()!=='granted' || !current()) throw Error();
  const applicationServerKey=Uint8Array.from(atob(key.replaceAll('-','+').replaceAll('_','/')),c=>c.charCodeAt(0));
  const sub=await registration.pushManager.subscribe({userVisibleOnly:true,applicationServerKey});
  const {p256dh,auth}=sub.toJSON().keys||{};
  if (!auth || !p256dh) throw Error();
  return {address:sub.endpoint,auth,p256dh};
}
function setup(config,kind) {
  const blocked=reason(kind,config);
  const input=(name,label,type='text',max=60)=>`<label class="exf">${label}
    <input class="field" name="${name}" type="${type}" maxlength="${max}" required autocomplete="off" spellcheck="false"></label>`;
  const addresses={email:'收件地址',telegram:'私聊 ID',qq:'OneBot HTTPS 地址（/send_private_msg）',webhook:'HTTPS 回调地址'};
  const fields=input('channelName','通道名称（公开显示，请勿填密钥）')+
    (kind==='web_push'?'':input('address',addresses[kind],kind==='email'?'email':kind==='telegram'?'text':'url',3072))+
    (kind==='qq'?input('recipient','接收人的 QQ 号','text',12):'')+
    (['telegram','webhook','qq'].includes(kind)?input('token',kind==='webhook'?'签名密钥':'访问令牌','password',512):'')+
    minimum('normal');
  return `<form class="mgcard" data-cform="add" autocomplete="off">
    ${menu('kind','通道类型',transports,kind)}
    ${blocked?`<p class="small muted">${blocked}</p>`:fields+'<p class="small muted">目标和凭证加密保存。输入收到的 8 位验证码后才会启用。</p>'}
    <div class="fgact">${blocked?'':save('发送验证码')}${button('close','取消')}</div></form>`;
}
function settings(c,removing) {
  if (removing) return `<form data-cform="remove">解除绑定后将停止投递。${save('确认移除')}${button('edit','取消')}</form>`;
  return (c.verified_at?`<form data-cform="change">${minimum(c.minimum)}${kindPicker(c.kinds)}${toggle('enabled','启用',c.enabled)}
    <div class="fgact">${save('保存')}${button('test','发送测试')}</div></form>`:`<form data-cform="verify" autocomplete="off">
    <label class="exf">验证码（10 分钟内有效）<input name="code" class="field" type="password" required minlength="8" maxlength="8" autocomplete="off"></label>
    <div class="fgact">${save('验证并启用')}${button('resend','重新发送')}</div></form>`)+
    `<div class="fgact">${button('remove','移除通道')}${button('close','收起')}</div>`;
}

export function mount(root,{cache,active:mounted,uid,workspace,API,esc,ic,mgH,stepUp,reloadWorkspaces}) {
  let config, prefs, open=null, removing=false, busy=false, stopped=false, seq=0;
  const active=()=>!stopped && mounted();
  const session=settingsSession(API,uid,active,()=>{
    settingsBadge(root,'channels',0);
    stopped=true;root.textContent='登录账号已变化，请重新打开设置。';
  });
  const say=message=>{if(active()) root.querySelector('[role=status]').textContent=message};
  const field=(key,name,value,type='text',attrs='')=>`<label class="exf">${name}<input class="field" type="${type}"
    value="${esc(String(value))}" required name="${key}" ${attrs}></label>`;
  const hours=q=>`<div class="wrap">${field('start','开始',q.start,'time')}${field('end','结束',q.end,'time')}</div>${field('zone','时区',q.time_zone||q.tz,'text','maxlength="80"')}`;
  function card(c) {
    const failed=c.last_result==='failed', state=!c.verified_at?'待验证':!c.enabled?'已暂停':failed?'发送失败':'已连接';
    const last={sent:'成功',retrying:'重试中',failed:'失败'}[c.last_result];
    return `<div class="chc ${failed?'bad':connected(c)?'ok':'off'}" data-channel="${c.id}">
      <div class="row">${ic(senders[c.kind],18)}<b>${esc(c.name)}</b>
      <span class="pill2 ${failed?'bad2':connected(c)?'run':''}">${state}</span></div>
      <span class="small muted">${transports[c.kind]} · 最低优先级 ${priorities[c.minimum]}${c.kinds?' · '+c.kinds.length+' 类事件':''}</span>
      ${last?`<span class="small muted">最近发送：${last}</span>`:''}
      ${workspace?'':open===c.id?settings(c,removing):`<div class="fgact">${button('edit',c.verified_at?ic('gear',13)+' 设置':'输入验证码')}</div>`}</div>`;
  }
  function personal() {
    const schedule=config.schedule,q=prefs.quiet_hours;
    return `<div class="mgrow">
      <form class="mgcard" data-cform="prefs"><b>免打扰</b>
      ${toggle('quiet','开启免打扰',q.enabled)}${hours(q)}
      <p class="small muted">紧急通知除外。工作面可单独指定时段。</p>
      ${toggle('digest','接收摘要',prefs.digest.enabled)}${save('保存通知设置')}</form>
      <form class="mgcard" data-cform="schedule"><b>每日摘要</b>
      ${field('zone','时区',schedule?.zone||q.time_zone,'text','maxlength="80"')}
      ${field('hour','发送小时（整点）',schedule?.hour??8,'number','min="0" max="23"')}
      ${field('away_hours','离开多久后汇总（小时）',schedule?.away_hours??6,'number','min="1" max="168"')}
      ${save('保存摘要时间')}</form></div>`;
  }
  function routing() {
    const data=workspace.settings, chosen=data[targetKey], custom=data[hoursKey];
    const targets=config.items.filter(connected);
    const stale=chosen?.some(id=>!targets.some(c=>c.id===id));
    const values={inherit:'沿用个人设置',none:'仅收件箱',...(targets.length?{pick:'指定通道'}:{})};
    if (stale) values.keep='有通道已失效，保留原配置';
    const mode=stale?'keep':chosen?.length?'pick':chosen?'none':'inherit';
    const quiet=custom||prefs.quiet_hours;
    return `<form data-cform="workspace"><h3 class="mg3">消息发到哪里</h3>
      ${menu('mode','外发通知',values,mode)}
      <div class="tablewrap" data-targets><table class="ptab subt"><thead><tr><th scope="col">来自</th>
      ${targets.map(c=>`<th scope="col" class="c">${esc(c.name)}</th>`).join('')}</tr></thead>
      <tbody><tr><th scope="row">${esc(workspace.title)}</th>${targets.map(c=>`<td class="c">
        <input type="checkbox" name="target" value="${c.id}" aria-label="发到 ${esc(c.name)}" ${chosen?.includes(c.id)?'checked':''}></td>`).join('')}</tr></tbody></table></div>
      <div class="mgcard">${menu('custom','免打扰',{inherit:'沿用个人设置',set:'单独设置'},custom?'set':'inherit')}
      <div data-hours>${hours(quiet)}</div><div class="fgact">${save('保存通知去向')}</div></div></form>`;
  }
  function visibility() {
    const form=root.querySelector('[data-cform=workspace]');
    if (!form) return;
    const fields=form.elements;
    form.querySelector('[data-targets]').hidden=fields.mode.value!=='pick';
    const box=form.querySelector('[data-hours]');
    box.hidden=fields.custom.value!=='set';
    for (const field of box.querySelectorAll('input')) field.disabled=box.hidden;
  }
  function render(message='') {
    if (!workspace) settingsBadge(root,'channels',
      config.items.filter(c=>c.last_result==='failed').length,'最近一次投递失败的通道');
    const header=mgH(workspace?'通知去向':'通道',workspace?'工作面的选择与 Bot 权限、最低优先级同时生效。':'通道验证后可用于外发通知。工作面可另选通知去向。',
      `<span class="fgact" style="margin:0">${button('refresh','刷新')}${workspace?'':button('new',ic('plus',14)+' 添加通道')}</span>`);
    root.innerHTML=header+`<p role="status" class="small muted">${esc(message)}</p>`+
      (!workspace && open && Object.hasOwn(transports,open)?setup(config,open):'')+
      `<div class="chg">${config.items.map(card).join('')||'<p class="small muted">还没有外发通道，通知仍在收件箱中。</p>'}</div>`+
      (workspace?routing():personal());
    visibility();
  }
  async function load(message='',focus=null,force=true) {
    const id=++seq;
    if (!config && !cache.has('list')) root.innerHTML='<p class="small muted ldg" role="status">正在读取通道…</p>';
    try {
      const paths=[endpoint,preferences];
      if (workspace) paths.push('/v1/settings/effective?workspace='+workspace.id);
      await cache.swr('list',()=>session.read(paths),([result,policy,effective])=>{
      if (!active() || seq!==id) return;
      if (!Array.isArray(result.items) || result.items.length>16 || !result.items.every(validChannel) ||
          new Set(result.items.map(c=>c.id)).size!==result.items.length || !policy.quiet_hours || !policy.digest ||
          !Number.isSafeInteger(policy.version)) throw Error();
      if (workspace && (effective.workspace!==workspace.id || effective.version!==workspace.version)) throw Error();
      config=result; prefs=policy; open=focus; removing=false;
      render(message);
      },{force,lock:force,root,active:()=>active() && id===seq,verify:session.verify});
    } catch {
      if (active() && id===seq) settingsBadge(root,'channels',0);
      if (active() && id===seq) root.innerHTML='<p role="status">无法读取最新通道，请刷新重试。</p>'+button('refresh','刷新');
    }
  }
  function failure(err,op) {
    if (err.code==='cancelled') return '已取消验证，没有更改通道。';
    if (err.code==='push') return '浏览器推送未就绪，请检查站点权限和服务工作线程。';
    if (err.status===409 || err.status===404) return '设置已变化或验证码已过期，请核对最新记录。';
    if (err.status===422) return op==='verify'?'验证码无效，请核对后重试。':'请检查名称、目标、时区或其他输入。';
    if (err.status===429) return '已达到通道数量或发送频率限制，请稍后再试。';
    if (err.status===403) return '操作未获授权，请检查登录状态和目标主机配置。';
    if (err.status===503) return '实例尚未配置此投递方式，或服务暂不可用。';
    return '无法确认结果，请核对最新记录。';
  }
  async function mutate(op,node) {
    if (busy || !active()) return;
    const current=()=>active() && node.isConnected;
    const c=config.items.find(item=>item.id===node.closest('[data-channel]')?.dataset.channel);
    const value=k=>node.elements.namedItem(k).value.trim();
    const write=async(method,path,body)=>{
      try {return await session.write(method,path,body,current)}
      catch(err) {
        if (err.code!=='step_up_required' || !current()) throw err;
        if (!await stepUp() || !current()) throw Object.assign(Error(),{code:'cancelled'});
        return session.write(method,path,body,current);
      }
    };
    const wipe=()=>node.querySelectorAll('input[name=address],input[name=token],input[name=recipient],input[name=code]').forEach(f=>f.value='');
    busy=true;
    try {
      let focus=null, message='已保存。';
      if (op==='workspace' && workspace) {
        const mode=value('mode'), list=[...node.querySelectorAll('[name=target]:checked')].map(f=>f.value);
        if (mode==='pick' && (!list.length || !list.every(id=>config.items.some(c=>c.id===id && connected(c))))) {
          say('请至少选择一个已验证且启用的通道。');return;
        }
        const settings={};
        if (mode!=='keep') settings[targetKey]=mode==='inherit'?null:mode==='pick'?list:[];
        settings[hoursKey]=value('custom')==='set'?{start:value('start'),end:value('end'),tz:value('zone')}:null;
        for (const k of Object.keys(settings)) {
          if (JSON.stringify(settings[k])===JSON.stringify(workspace.settings[k]??null)) delete settings[k];
        }
        if (!Object.keys(settings).length) {say('通知去向没有变化。');return}
        await write('PATCH','/v1/workspaces/'+workspace.id,{if_version:workspace.version,settings});
        if (current()) await reloadWorkspaces();
        return;
      }
      if (workspace) return;
      if (op==='prefs') {
        const body={...prefs,digest:{enabled:node.elements.digest.checked},quiet_hours:{
          enabled:node.elements.quiet.checked,start:value('start'),end:value('end'),time_zone:value('zone')}};
        const saved=await write('PUT',preferences,body);
        if (saved.version!==prefs.version+1) throw Error();
      } else if (op==='schedule') {
        await write('PUT',endpoint+'/schedule',{zone:value('zone'),hour:Number(value('hour')),away_hours:Number(value('away_hours'))});
      } else if (op==='add') {
        const kind=value('kind'), name=value('channelName'), minimum=value('minimum');
        if (open!==kind || !Object.hasOwn(transports,kind) || reason(kind,config) || !name) {say('请检查通道类型和名称。');return}
        let destination;
        if (kind==='web_push') {
          await session.verify();
          try {destination=await pushDestination(config.application_key,current)}
          catch {throw Object.assign(Error(),{code:'push'})}
        } else {
          destination={address:value('address')};
          if (kind!=='email') destination.token=value('token');
          if (kind==='qq') destination.recipient=value('recipient');
        }
        wipe();
        const added=await write('POST',endpoint,{kind,name,minimum,destination});
        if (!validChannel(added) || added.kind!==kind || added.verified_at) throw Error();
        focus=added.id;message='已请求发送验证码，请在 10 分钟内验证。';
      } else if (c && c.id===open) {
        const path=endpoint+'/'+c.id;
        if (op==='remove' && removing) {
          await write('DELETE',path+'?version='+c.version,undefined);
          message='通道已移除。';
        } else if (op==='change' && c.verified_at) {
          const picked=[...node.querySelectorAll('[name=event]:checked')].map(f=>f.value);
          if (!picked.length) {say('请至少选择一类事件，或暂停这个通道。');return}
          const saved=await write('PATCH',path,{version:c.version,minimum:value('minimum'),enabled:node.elements.enabled.checked,
            kinds:picked.length===Object.keys(events).length?null:picked});
          if (saved.id!==c.id || saved.version!==c.version+1) throw Error();
        } else if ((op==='verify'||op==='resend') && !c.verified_at) {
          const body=op==='verify'?{code:value('code')}:{};
          wipe();
          const result=await write('POST',path+'/'+op,body);
          if (result.id!==c.id || (op==='verify' && !connected(result))) throw Error();
          if (op==='resend') focus=c.id;
          message=op==='verify'?'通道已验证并启用。':'已请求重新发送验证码。';
        } else return;
      } else return;
      if (current()) await load(message,focus);
    } catch (err) {
      if (!current()) return;
      if (workspace && [404,409].includes(err.status)) {
        root.textContent=failure(err,op);
        await reloadWorkspaces().catch(()=>{});
      } else if (op==='workspace' || err.code==='cancelled' || err.code==='push' || [422,429].includes(err.status)) {
        say(failure(err,op));
      } else await load(failure(err,op));
    } finally {wipe();busy=false}
  }
  // The message leaves from a background job, so watch the channel until its result arrives.
  async function trial(node) {
    if (busy || !active()) return;
    const c=config.items.find(item=>item.id===open);
    if (!c?.verified_at) return;
    const current=()=>active() && node.isConnected;
    busy=true;node.disabled=true;say('正在发送测试消息…');
    try {
      await session.write('POST',endpoint+'/'+c.id+'/test',{},current);
      let result;
      for (let n=0;n<12 && !result && current();n++) {
        await new Promise(done=>setTimeout(done,n?2000:200));
        if (!current()) return;
        const row=(await session.get(endpoint)).items?.find(item=>item.id===c.id);
        if (['sent','failed'].includes(row?.last_result)) result=row.last_result;
      }
      if (!current()) return;
      if (result) c.last_result=result;
      render(result==='sent'?'测试消息已送出，请在对应应用里确认。':result?'测试消息没有送达，请检查地址、凭证或对方服务。':
        '还没有收到发送结果，请稍后刷新查看。');
    } catch(err) {if (current()) say(failure(err,'test'))}
    finally {busy=false;node.disabled=false}
  }
  root.addEventListener('submit',event=>{
    event.preventDefault();
    if (event.target.dataset.cform) void mutate(event.target.dataset.cform,event.target);
  });
  root.addEventListener('change',event=>{
    if (!active() || busy) return;
    if (event.target.name==='kind') {open=event.target.value;render()}
    else visibility();
  });
  root.addEventListener('click',event=>{
    const el=event.target.closest('[data-ch]');
    if (!el || !active() || busy) return;
    const key=el.dataset.ch;
    if (key==='refresh') return workspace?reloadWorkspaces().catch(()=>say('刷新失败。')):load();
    if (workspace) return;
    if (key==='test') return trial(el);
    if (key==='resend') return mutate('resend',el.closest('form'));
    const id=el.closest('[data-channel]')?.dataset.channel;
    open=key==='new'?(config.smtp?'email':'telegram'):key==='close'?null:id;
    removing=key==='remove';
    render();
  });
  load('',null,false);
}
