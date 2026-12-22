// D-07. A preview cannot fire a trigger or persist a different approval policy.
export function mount({API,uid,t,current,esc,ic,toast,STEPK}) {
  const modes = {auto:'无人值守',watch:'看着做',step:'每步确认',confirm:'结果先给我看'};
  const box = document.createElement('dialog');
  const active = () => box.isConnected && current();
  let request = 0;
  function close() {
    request++;
    document.removeEventListener('visibilitychange',resume);
    box.close?.();
    box.remove();
    document.querySelector('[data-act=rtDry][data-id="'+t.id+'"]')?.focus();
  }
  const session = settingsSession(API,uid,active,()=>{
    close();
    toast('登录账号已变更，请刷新页面');
  });
  async function resume() {
    if (!current()) return close();
    if (document.visibilityState==='visible') {
      try { await session.verify() } catch { close() }
    }
  }
  box.className = 'lmodal';
  box.style.cssText = 'width:100%;height:100%;max-height:none;max-width:none;border:0;color:inherit';
  box.setAttribute('aria-labelledby','routine-preview-title');
  box.innerHTML = `<div class="lmbox" data-rt-preview>
    <div class="lmh"><h3 id="routine-preview-title">试运行</h3>
      <button class="iconbtn sm" data-close aria-label="关闭">${ic('x',15)}</button></div>
    <div class="exf"><span>监督</span><div class="seg2" style="flex-wrap:wrap">${Object.entries(modes).map(([k,n])=>
      `<button data-preview-mode="${k}" aria-pressed="false" ${k==='watch'?'disabled title="定时例程没有设备步骤"':''}>${n}</button>`
    ).join('')}</div></div>
    <p class="small muted" style="margin:0">仅预览已保存例程的步骤和停点。不会调用模型、发送消息或更改正式监督方式。</p>
    <div role="status"></div><div data-preview-flow></div>
  </div>`;
  document.body.append(box);
  if (box.showModal) box.showModal(); else box.setAttribute('open','');
  const status = box.querySelector('[role=status]');
  const flow = box.querySelector('[data-preview-flow]');
  const buttons = [...box.querySelectorAll('[data-preview-mode]')];
  async function preview(mode) {
    if (!current()) return close();
    if (mode==='watch' || !Object.hasOwn(modes,mode)) return;
    const rev = ++request;
    flow.replaceChildren();
    status.textContent = '正在核对例程和工作面…';
    for (const b of buttons) b.setAttribute('aria-pressed',String(b.dataset.previewMode===mode));
    try {
      const plan = await session.write('POST','/v1/daily/routines/'+t.id+'/dry-run',
        {version:t.version,mode},()=>active() && rev===request);
      if (rev!==request) return;
      if (!active()) return close();
      const order = mode==='auto' ? 'schedule,collect,generate,send' : 'schedule,collect,generate,confirm,send';
      if (plan.id!==t.id || plan.version!==t.version || plan.bot_id!==t.bot_id ||
          plan.conversation_id!==t.task_template.conversation_id || plan.mode!==mode ||
          plan.steps.map(s=>s.action).join()!==order ||
          plan.steps.some((s,i)=>s.stop_before!==(i===3))) throw Error();
      box.querySelector('h3').textContent = '试运行 · '+t.name;
      const note = !plan.enabled ? '已停用' : !plan.automation_allowed ? '当前不允许自动执行' : '无人值守';
      status.textContent = '正式设置：'+note+' · '+plan.cron+' · '+plan.timezone;
      flow.innerHTML = `<ol class="rtflow">${plan.steps.map(s=>{
        const [name,icon,color] = s.action==='schedule' ? ['定时','clock','--fg'] : STEPK[s.action];
        return `<li><span class="sk" style="--sc:var(${color})">${ic(icon,13)} ${name}</span>
          <span>${esc(s.expected_input)} → ${esc(s.expected_output)}</span>
          ${s.stop_before?'<span class="pill2 f-open">在此之前停下</span>':''}</li>`;
      }).join('')}</ol><div class="rtout small muted">${mode==='auto'?'试运行停在发送前。':'本例程只有一次群聊交付，预览停在发送前的确认步骤。'}</div>`;
    } catch (e) {
      if (rev!==request) return;
      if (!active()) return close();
      const errors = {404:'例程或当前群聊已不可用。',409:'例程已修改，请刷新后重试。',403:'当前无权预览。'};
      status.textContent = errors[e?.status] || '未能读取试运行结果，请重试。';
    }
  }
  box.addEventListener('click',e=>{
    if (e.target===box || e.target.closest('[data-close]')) return close();
    const b = e.target.closest('[data-preview-mode]');
    if (b && !b.disabled) void preview(b.dataset.previewMode);
  });
  box.addEventListener('keydown',e=>{
    if (e.key==='Escape') { e.preventDefault(); e.stopPropagation(); close() }
  });
  box.addEventListener('cancel',e=>{e.preventDefault(); close()});
  document.addEventListener('visibilitychange',resume);
  void preview('auto');
  return { close };
}
