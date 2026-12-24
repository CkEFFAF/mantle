// Notification destinations are personal. A workspace only chooses among verified destinations.
const transports={email:'电子邮件',web_push:'浏览器推送',telegram:'Telegram 私聊',qq:'QQ 私聊',webhook:'Webhook'};
const priorities={normal:'普通',high:'高',urgent:'紧急'};
const events={'task.done':'任务完成','task.failed':'任务失败','task.waiting':'任务等你处理','message.question':'Bot 提问',
  'approval.requested':'审批请求','memory.question':'记忆冲突','workflow.notice':'工作流通知','research.notice':'科研规则',
  'learning.exam.due':'练习测验','review.done':'审议院审完','review.redone':'退回的内容改好了','review.redo_failed':'退回的内容没有改成','learning.plan.ready':'学习方案有结果','trigger.disabled':'触发器停用','connector.tools_changed':'外部工具变化','digest.ready':'每日摘要'};
const senders={email:'inbox',web_push:'bell',telegram:'send',qq:'chat',webhook:'plug'};
const endpoint='/v1/notification-channels',preferences='/v1/notification-settings';
const validId=s=>typeof s==='string' && /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(s);
const validChannel=c=>validId(c.id) && Object.hasOwn(transports,c.kind) && Object.hasOwn(priorities,c.minimum) &&
  typeof c.name==='string' && (c.kinds==null || Array.isArray(c.kinds)) && typeof c.enabled==='boolean' && Number.isSafeInteger(c.version) && c.version>0;
const connected=c=>c.enabled && !!c.verified_at;
const button=(key,label)=>`<button class="btn sm2" type="button" data-ch="${key}">${label}</button>`;
const hint={email:'发到邮箱',web_push:'这台电脑的浏览器弹窗',telegram:'由你自己的机器人私聊你',qq:'通过 OneBot 发给你',webhook:'推给你自己的服务'};
const save=label=>`<button class="btn primary sm2" type="submit">${label}</button>`;
const menu=(key,label,values,current)=>`<label class="exf">${label}<select class="field" name="${key}">
  ${Object.entries(values).map(([k,v])=>`<option value="${k}" ${current===k?'selected':''}>${v}</option>`).join('')}</select></label>`;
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
// The kinds of channel, always in view: one click starts adding, and one that cannot be used says why.
const picker=(config,kind)=>`<div class="chadd" role="group" aria-label="添加通道">${Object.entries(transports).map(([k,name])=>{
  const blocked=reason(k,config);
  return `<button type="button" data-ch="new" data-kind="${k}" aria-pressed="${kind===k}" ${blocked?'class="off"':''}>${config.icon(senders[k])}<span><b>${name}</b><small>${blocked||hint[k]}</small></span></button>`}).join('')}</div>`;
function setup(config,kind) {
  const blocked=reason(kind,config);
  if (blocked) return `<div class="chform"><p>${blocked}${kind==='web_push'?'换用已登录的桌面浏览器再试。':'配置好以后，这里就能添加。'}</p></div>`;
  const input=(name,label,type='text',max=60,value='',tip='')=>`<label class="exf">${label}
    <input class="field" name="${name}" type="${type}" maxlength="${max}" value="${value}" ${tip?`placeholder="${tip}"`:''} required autocomplete="off" spellcheck="false"></label>`;
  const address={email:['收件地址','name@example.com'],telegram:['你的私聊 ID','给 @userinfobot 发消息可查到'],qq:['OneBot 地址','https://…/send_private_msg'],webhook:['回调地址','https://…']}[kind];
  const fields=(address?input('address',address[0],kind==='email'?'email':kind==='telegram'?'text':'url',3072,'',address[1]):'')+
    (kind==='qq'?input('recipient','你的 QQ 号','text',12):'')+
    (['telegram','webhook','qq'].includes(kind)?input('token',kind==='webhook'?'签名密钥':kind==='telegram'?'机器人令牌（@BotFather 给的）':'访问令牌','password',512):'')+
    input('channelName','显示名称','text',60,transports[kind])+minimum('normal');
  return `<form class="chform" data-cform="add" data-kind="${kind}" autocomplete="off"><div class="chgrid">${fields}</div>
    <div class="fgact">${save(kind==='web_push'?'允许并发送验证码':'发送验证码')}${button('close','取消')}<span class="small muted">填好后会收到 8 位验证码。地址和密钥加密保存。</span></div></form>`;
}
function settings(c,removing) {
  if (removing) return `<form data-cform="remove">解除绑定后将停止投递。${save('确认移除')}${button('edit','取消')}</form>`;
  return (c.verified_at?`<form data-cform="change">${minimum(c.minimum)}${kindPicker(c.kinds)}
    <div class="fgact">${save('保存')}${button('close','收起')}${button('remove','移除通道')}</div></form>`:`<form data-cform="verify" autocomplete="off">
    <label class="exf">验证码（10 分钟内有效）<input name="code" class="field" type="text" inputmode="numeric" required minlength="8" maxlength="8" autocomplete="off"></label>
    <div class="fgact">${save('验证并启用')}${button('resend','重新发送')}${button('remove','移除通道')}</div></form>`);
}

export function mount(root,{cache,active:mounted,uid,workspace,API,esc,ic,mgH,stepUp,reloadWorkspaces}) {
  const waiting=root.innerHTML;
  let config, prefs, open=null, removing=false, busy=false, stopped=false, seq=0;
  const active=()=>!stopped && mounted();
  const session=settingsSession(API,uid,active,()=>{
    settingsBadge(root,'channels',0);
    stopped=true;root.textContent='登录账号已变化，请重新打开设置。';
  });
  const say=message=>{if(active()) root.querySelector('[role=status]').textContent=message};
  const time=(key,name,value)=>`<input class="field" type="time" name="${key}" value="${esc(String(value))}" aria-label="${name}" required>`;
  const hours=q=>`<span class="chtime">${time('start','开始',q.start)}<i>到</i>${time('end','结束',q.end)}</span>`;
  const flip=(name,label,on)=>`<label class="switch"><input type="checkbox" name="${name}" aria-label="${label}" ${on?'checked':''}><span></span></label>`;
  const line=(title,note,control)=>`<div class="chrow"><div><b>${title}</b><small>${note}</small></div><div class="chc2">${control}</div></div>`;
  function card(c) {
    const failed=c.last_result==='failed', state=!c.verified_at?'待验证':!c.enabled?'已暂停':failed?'发送失败':'已连接';
    const last={sent:'成功',retrying:'重试中',failed:'失败'}[c.last_result];
    const facts=[transports[c.kind],c.minimum!=='normal'&&priorities[c.minimum]+'以上',c.kinds&&c.kinds.length+' 类事件',last&&'最近发送'+last].filter(Boolean).join(' · ');
    return `<div class="chitem" data-channel="${c.id}"><div class="chrow"><span class="chico ${connected(c)&&!failed?'on':''}">${ic(senders[c.kind],17)}</span>
      <div><b>${esc(c.name)}</b><small>${facts}</small></div><div class="chc2"><span class="pill2 ${failed?'bad2':connected(c)?'run':''}">${state}</span>
      ${workspace?'':c.verified_at?`${c.enabled?button('test','发送测试'):''}${button('edit','设置')}${flip('enabled','启用 '+esc(c.name),c.enabled)}`:open===c.id?'':button('edit','输入验证码')}</div></div>
      ${!workspace&&open===c.id?settings(c,removing):''}</div>`;
  }
  // One time zone for the person: quiet hours and the daily summary both follow it.
  function zoneNow() {
    const quiet=prefs.quiet_hours.time_zone;
    return config.schedule?.zone && config.schedule.zone!=='UTC' ? config.schedule.zone : quiet && quiet!=='UTC' ? quiet : zoneHere();
  }
  const plan=()=>({zone:zoneNow(),hour:config.schedule?.hour??8,away_hours:config.schedule?.away_hours??6});
  const span=n=>n%24?n+' 小时':n/24+' 天';
  function choices(name,label,values,current) {
    const all=values.includes(current)?values:[...values,current].sort((a,b)=>a-b);
    return `<select class="field" name="${name}" aria-label="${label}">${all.map(v=>`<option value="${v}" ${v===current?'selected':''}>${name==='hour'?String(v).padStart(2,'0')+':00':span(v)}</option>`).join('')}</select>`;
  }
  function personal() {
    const q=prefs.quiet_hours, now=plan(), digest=prefs.digest.enabled;
    return `<h3 class="mg3">什么时候通知</h3><form class="chcard" data-cform="personal">
      ${line('免打扰','这段时间只存进收件箱，紧急的照常发',(q.enabled?hours(q):'')+flip('quiet','免打扰',q.enabled))}
      ${line('每日摘要','把没看的通知汇总成一条',(digest?`<span class="chtime"><i>每天</i>${choices('hour','每日摘要的时间',[...Array(24).keys()],now.hour)}</span>`:'')+flip('digest','每日摘要',digest))}
      ${digest?line('离开后汇总','这么久没打开 Mantle，就提前汇总',choices('away_hours','离开多久后汇总',[1,3,6,12,24,48,168],now.away_hours)):''}
      ${line('时区','免打扰和摘要都按这个时间算',zoneField(now.zone,esc))}</form>`;
  }
  function routing() {
    const data=workspace.settings, chosen=data[targetKey], custom=data[hoursKey];
    const targets=config.items.filter(connected);
    const stale=chosen?.some(id=>!targets.some(c=>c.id===id));
    const values={inherit:'沿用个人设置',none:'仅收件箱',...(targets.length?{pick:'指定通道'}:{})};
    if (stale) values.keep='有通道已失效，保留原配置';
    const mode=stale?'keep':chosen?.length?'pick':chosen?'none':'inherit';
    const quiet=custom||prefs.quiet_hours;
    return `<form data-cform="workspace"><h3 class="mg3">这个工作面的通知</h3><div class="chcard">
      ${line('外发到哪里','不选时按个人设置发',`<select class="field" name="mode" aria-label="外发通知">${Object.entries(values).map(([k,v])=>`<option value="${k}" ${mode===k?'selected':''}>${v}</option>`).join('')}</select>`)}
      <div class="chpick" data-targets>${targets.map(c=>`<label><input type="checkbox" name="target" value="${c.id}" aria-label="发到 ${esc(c.name)}" ${chosen?.includes(c.id)?'checked':''}>${ic(senders[c.kind],15)}<span>${esc(c.name)}</span></label>`).join('')}</div>
      ${line('免打扰','只影响这个工作面',`<select class="field" name="custom" aria-label="免打扰">${Object.entries({inherit:'沿用个人设置',set:'单独设置'}).map(([k,v])=>`<option value="${k}" ${(custom?'set':'inherit')===k?'selected':''}>${v}</option>`).join('')}</select>`)}
      <div class="chrow chsub" data-hours>${hours(quiet)}${zoneField(custom?.tz||zoneNow(),esc)}</div></div><div class="fgact">${save('保存通知去向')}</div></form>`;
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
    const adding=!workspace && Object.hasOwn(transports,open);
    config.icon=name=>ic(name,17);
    // The time zone list may be open while a save or refresh finishes: keep it open.
    const search=root.querySelector('.tzbox input')?.value;
    root.innerHTML=mgH(workspace?'通知去向':'通道',workspace?'选择这个工作面的通知发到哪里。':'通知总会进收件箱，也可以同时发到这些地方。',
      `<span class="fgact" style="margin:0">${button('refresh','刷新')}</span>`)+
      `<p role="status" class="small muted">${esc(message)}</p>`+
      (config.items.length?`<div class="chcard">${config.items.map(card).join('')}</div>`:workspace?'<p class="small muted">还没有外发通道，先在全局「通道」里添加。</p>':'')+
      (workspace?routing():(config.items.length?'<h3 class="mg3">再加一个</h3>':'')+picker(config,adding?open:null)+(adding?setup(config,open):'')+personal());
    visibility();
    if (search===undefined) return;
    root.querySelector('[data-tz]')?.click();
    const field=root.querySelector('.tzbox input');
    if (field && search) {field.value=search;field.dispatchEvent(new Event('input',{bubbles:true}))}
  }
  async function load(message='',focus=null,force=true) {
    const id=++seq;
    if (!config && !cache.has('list')) root.innerHTML = waiting;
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
      if (active() && id===seq) root.innerHTML='<div class="mgerr" role="status"><p>无法读取最新通道，请刷新重试。</p>'+button('refresh','刷新')+'</div>';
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
      if (op==='personal') {
        // Every change is kept at once. The same time zone goes to both, whichever was touched.
        const on=k=>node.elements.namedItem(k).checked, given=(k,old)=>node.elements.namedItem(k)?.value||old, q=prefs.quiet_hours, now=plan();
        const zone=value('zone'), body={...prefs,digest:{enabled:on('digest')},quiet_hours:{enabled:on('quiet'),start:given('start',q.start),end:given('end',q.end),time_zone:zone}};
        const next={zone,hour:Number(given('hour',now.hour)),away_hours:Number(given('away_hours',now.away_hours))};
        if (JSON.stringify(body)!==JSON.stringify(prefs)) {
          const saved=await write('PUT',preferences,body);
          if (saved.version!==prefs.version+1) throw Error();
        }
        if (JSON.stringify(next)!==JSON.stringify(config.schedule)) await write('PUT',endpoint+'/schedule',next);
      } else if (op==='add') {
        const kind=node.dataset.kind, name=value('channelName'), minimum=value('minimum');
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
      } else if (op==='flip' && c?.verified_at) {
        const enabled=node.querySelector('[name=enabled]').checked;
        const saved=await write('PATCH',endpoint+'/'+c.id,{version:c.version,minimum:c.minimum,enabled,kinds:c.kinds??null});
        if (saved.id!==c.id || saved.version!==c.version+1) throw Error();
        message=enabled?'已启用。':'已暂停，不再往这里发。';focus=open;
      } else if (c && c.id===open) {
        const path=endpoint+'/'+c.id;
        if (op==='remove' && removing) {
          await write('DELETE',path+'?version='+c.version,undefined);
          message='通道已移除。';
        } else if (op==='change' && c.verified_at) {
          const picked=[...node.querySelectorAll('[name=event]:checked')].map(f=>f.value);
          if (!picked.length) {say('请至少选择一类事件，或暂停这个通道。');return}
          const saved=await write('PATCH',path,{version:c.version,minimum:value('minimum'),enabled:c.enabled,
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
      const held=op==='personal' && document.activeElement?.name;
      if (current()) await load(message,focus);
      root.querySelector('.tzbox input')?.focus();
      if (held) root.querySelector(`.chcard [name="${held}"]`)?.focus();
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
    const c=config.items.find(item=>item.id===node.closest('[data-channel]')?.dataset.channel);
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
  zonePicker(root,esc);
  // A time is typed in two parts: keep it when the person moves on, or after a pause.
  let typing, unsaved=null;
  const keep=()=>{
    clearTimeout(typing);
    const form=unsaved;unsaved=null;
    if (form?.isConnected && active() && !busy && form.reportValidity()) void mutate('personal',form);
  };
  root.addEventListener('focusout',event=>{if (unsaved && event.target.type==='time') setTimeout(()=>{if (root.querySelector('input[type=time]:focus')===null) keep()})});
  root.addEventListener('change',event=>{
    if (!active() || busy) return;
    const el=event.target, form=el.closest('[data-cform=personal]');
    clearTimeout(typing);
    if (form) {unsaved=form;typing=setTimeout(keep,el.type==='time'?1500:0)}
    else if (el.name==='enabled') void mutate('flip',el.closest('[data-channel]'));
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
    open=key==='new'?(open===el.dataset.kind?null:el.dataset.kind):key==='close'?null:id;
    removing=key==='remove';
    render();
    if (key==='new') root.querySelector('.chform .field')?.focus();
  });
  load('',null,false);
}
