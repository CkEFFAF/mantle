// D-02. The shell owns the CC panel. This controller lasts for one visit to 个人日常.
const capturesPath = '/v1/daily/captures';
const rulesPath = '/v1/daily/route-rules';
const kinds = { todo:'待办', event:'日程', row:'集合', goal_progress:'目标进展', memory:'记忆' };
const sources = { conversation:'对话', email:'邮件', file:'文件', workspace:'工作面', routine:'例程' };
const actions = { suggest:'待确认', auto_accept:'自动收下', ignore:'忽略' };
const builtins = { calendar_invite:'日历邀请', explicit_note:'你说「记一下」', learning_result:'学习考核结果' };
const canAuto = kind => kind === 'todo' || kind === 'row';
const time = iso => {
  const d = new Date(iso);
  if (!iso || !Number.isFinite(+d)) return '';
  return (d.getMonth()+1) + '/' + d.getDate() + ' ' + d.toTimeString().slice(0,5);
};
const failure = e => ({
  409:'这条内容已变更，请核对最新版本。',
  404:'内容或 Bot 已不可用，请检查工作面成员。',
  422:'规则或目标不符合要求，请修改后再试。',
  403:'没有操作权限，请重新检查授权。',
})[e?.status] || '操作未能确认，请刷新核对。';

export function mount({API,uid,current,esc,ic,toast,DAILY,INBOX,VAULT,bots,keys,repaint,changed,inputFor,readForm}) {
  const members = new Map(bots.map(b => [b.id, b.name]));
  const state = { filter:'', notice:'正在读取收件箱…', ready:false, busy:false };
  let revision = 0, stopped = false, dialog, rules;
  const active = () => !stopped && current();
  function stop() {
    stopped = true;
    revision++;
    close();
    INBOX.length = 0;
    rules = null;
  }
  const session = settingsSession(API, uid, active, () => {
    stop();
    Object.assign(state, { notice:'登录账号已变更，请刷新页面', ready:false, retry:false, footer:'' });
    repaint();
  });

  function project(c) {
    if (!c.id || !Object.hasOwn(kinds,c.kind) || c.state !== 'pending' || !Number.isInteger(c.version)) throw Error();
    const label = c.source?.label || sources[c.source?.kind] || '捕获';
    return {
      id:c.id, capture:c, text:c.text, quote:c.quote,
      kind:({row:'coll',goal_progress:'goal'})[c.kind] || c.kind,
      to:({row:'coll',goal_progress:'goal',event:'cal'})[c.kind] || c.kind,
      by:members.has(c.bot_id) ? keys[c.bot_id] : null,
      src:[label,time(c.created_at),c.trust==='untrusted' ? '外部来源' : ''].filter(Boolean).join(' · '),
      destination() {
        if (c.kind === 'row') {
          const key = c.proposal.collection;
          const collection = VAULT.list.find(x => x.key === key || x.id === key);
          return '集合：' + (collection?.name || key);
        }
        if (c.kind === 'goal_progress') return '目标：' + (DAILY.goals.get(c.proposal.goal_id)?.title || '进展');
        return kinds[c.kind];
      },
    };
  }
  function setRules(rows) {
    rules = Array.isArray(rows) ? rows : null;
    if (!rules) { state.footer = '捕获规则未加载，请打开规则重试。'; return }
    const direct = rules.filter(r => r.enabled && r.builtin).map(r => builtins[r.builtin]);
    const custom = rules.filter(r => r.enabled && !r.builtin).length;
    state.footer = (direct.length ? '可信来源直接入库：' + direct.join('、') + '。' : '内置自动入库已关闭。') +
      (custom ? '另有 ' + custom + ' 条自定义规则已启用。' : '');
  }
  async function refresh(quiet) {
    if (!active() || state.busy || dialog) return;
    const rev = ++revision;
    try {
      // Failure of the calendar, collections or rules must not hide a pending capture.
      const [rows, list] = await session.read([capturesPath+'?limit=200'],[rulesPath]);
      if (!active() || revision !== rev) return;
      INBOX.splice(0, INBOX.length, ...rows.map(project));
      setRules(list);
      state.notice = '';
      state.retry = false;
      if (INBOX.length && DAILY.on && !DAILY.real) changed();
    } catch {
      if (!active() || revision !== rev) return;
      INBOX.length = 0;
      rules = null;
      Object.assign(state, {notice:'收件箱读取失败', retry:true, footer:''});
    }
    state.ready = true;
    repaint(quiet);
  }

  async function resume() {
    if (!active()) return;
    if (!dialog) return refresh();
    // A different tab may have switched accounts while this form was open.
    try { await session.verify() }
    catch {
      if (active()) { close(); await refresh() }
    }
  }

  async function click(button) {
    if (!active() || state.busy || dialog) return;
    const data = button.dataset;
    if ('inRetry' in data) return refresh();
    if ('inKind' in data) {
      state.filter = data.inKind === state.filter ? '' : data.inKind;
      repaint();
      document.querySelector('.inbx [data-in-kind="'+data.inKind+'"]')?.focus();
      return;
    }
    if ('inRules' in data) return open();
    const c = INBOX.find(i => i.id === data.id)?.capture;
    if (c && data.act === 'inEdit') return open(null,c);
    if (!c || !['inOk','inNo'].includes(data.act)) return;
    return decide(c,data.act === 'inOk');
  }
  async function decide(c,accept,proposal) {
    if (!active() || state.busy) return;
    const path = capturesPath + '/' + c.id + (accept ? '/accept' : '/dismiss');
    const body = {version:c.version};
    if (accept) body.tz = DAILY.tz;
    if (proposal) body.proposal = proposal;
    revision++;
    state.busy = true;
    repaint();
    let suggest;
    try {
      const result = await session.write('POST', path, body, active);
      if (!active()) return;
      toast(accept ? '已放进'+kinds[c.kind] : '已丢弃');
      suggest = accept && result.suggest_rule === true && c.trust === 'internal' &&
        canAuto(c.kind) && members.has(c.bot_id);
      if (accept) changed();
    } catch (e) {
      if (active()) toast(failure(e));
    } finally {
      state.busy = false;
    }
    await refresh();
    if (suggest && active() && !dialog) await open(c);
  }

  function close() {
    if (!dialog) return;
    dialog.close?.();
    dialog.remove();
    dialog = null;
    if (active()) document.querySelector('[data-in-rules]')?.focus();
  }
  async function open(suggestion,editing) {
    const box = document.createElement('dialog');
    dialog = box;
    box.className = 'lmodal';
    box.style.cssText = 'width:100%;height:100%;max-height:none;max-width:none;border:0;color:inherit';
    box.setAttribute('aria-labelledby','capture-rules-title');
    box.innerHTML = `<div class="lmbox">
      <div class="lmh">${ic('sliders',17)}<h3 id="capture-rules-title">${editing?'编辑 · '+kinds[editing.kind]:'捕获规则'}</h3>
      <button class="iconbtn sm" data-rule="close" aria-label="关闭">${ic('x',15)}</button></div>
      <div class="small muted" role="status"></div><div data-rule-content></div></div>`;
    const here = () => active() && dialog === box;
    const status = box.querySelector('[role=status]');
    const content = box.querySelector('[data-rule-content]');
    const button = (action,label,primary=false) => `<button type="button" class="btn sm2${primary?' primary':''}" data-rule="${action}">${label}</button>`;
    document.body.append(box);
    if (box.showModal) box.showModal(); else box.setAttribute('open','');
    box.addEventListener('cancel', e => { e.preventDefault(); close() });
    box.addEventListener('keydown', e => {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close() }
    });
    const missing = r => r.match.bot_id && !members.has(r.match.bot_id);
    function describe(r) {
      const m = r.match;
      return r.builtin ? builtins[r.builtin] : [
        kinds[m.kind] || '全部类型', sources[m.source_kind] || '全部来源',
        m.bot_id ? members.get(m.bot_id) || 'Bot 已不在日常工作面' : '不限 Bot',
      ].join(' · ');
    }
    function list() {
      content.innerHTML = `<ul class="inl">${rules.map(r => `<li data-rule-id="${esc(r.id)}">
        <span class="inm"><b>${esc(describe(r))}</b>
        <small class="muted">${r.builtin?'内置 · ':''}${esc(actions[r.action])} · 命中 ${r.hits} 次${r.last_hit_at?' · '+time(r.last_hit_at):''}</small></span>
        <span class="inb">
          ${!r.builtin && !missing(r) ? button('edit','编辑') : ''}
          ${r.enabled || !missing(r) ? button('toggle',r.enabled?'停用':'启用') : ''}
          ${!r.builtin ? button('remove','删除') : ''}
        </span></li>`).join('')}</ul>
        <p class="small muted">按顺序使用第一条匹配的已启用规则。内置规则仅处理可信来源。</p>
        ${button('add','新建规则',true)}`;
    }
    function edit(r, draft) {
      const m = r?.match || { kind:draft?.kind || 'todo', bot_id:draft?.bot_id };
      const action = r?.action || (draft ? 'auto_accept' : 'suggest');
      const field = (name,label,choices,value) => `<label><span style="flex:none">${label}</span>
        <select class="field" name="${name}">${choices.map(([v,n]) =>
          `<option value="${esc(v)}" ${v===(value||'')?'selected':''}>${esc(n)}</option>`).join('')}</select></label>`;
      status.textContent = draft ? '你已连续收下 3 次。以后自动收下？保存后才会生效。' : '';
      content.innerHTML = `<form class="ptry">
        ${field('kind','类型',Object.entries(kinds),m.kind)}
        ${field('source_kind','来源',[['','全部来源'],...Object.entries(sources)],m.source_kind)}
        ${field('bot_id','Bot',[['','不限 Bot'],...members],m.bot_id)}
        ${field('action','处理方式',Object.entries(actions),action)}
        <small class="muted">仅可信来源的待办和集合记录可以自动收下。忽略会直接丢弃匹配的新捕获。</small>
        <div class="vmeta"><button class="btn primary sm2" type="submit">保存</button>${button('back','取消')}</div>
      </form>`;
      const form = content.querySelector('form');
      const {kind,source_kind,bot_id,action:choice} = form.elements;
      // Keep a pre-existing wildcard intact, without offering new catch-all rules.
      if (r && !m.kind) kind.add(new Option('全部类型','',true,true),0);
      function options() {
        const option = choice.querySelector('[value=auto_accept]');
        option.disabled = !canAuto(kind.value);
        if (option.disabled && choice.value==='auto_accept') choice.value = 'suggest';
      }
      options();
      kind.addEventListener('change',options);
      kind.focus();
      form.addEventListener('submit',e => {
        e.preventDefault();
        if (choice.value==='auto_accept' && !canAuto(kind.value)) return;
        if (bot_id.value && !members.has(bot_id.value)) return;
        const match = {kind:kind.value || null,source_kind:source_kind.value || null,bot_id:bot_id.value || null};
        void save(r,{match,action:choice.value});
      });
    }

    // Every open and mutation re-reads the server. Never replay a conflicted command.
    async function reload(message, expected, draft) {
      if (!here()) return;
      const rev = ++revision;
      status.textContent = '正在读取规则…';
      content.replaceChildren();
      try {
        const result = await session.get(rulesPath);
        if (!here() || revision !== rev) return;
        setRules(result);
        if (!rules) throw Error();
        status.textContent = expected && !expected(rules) ? '规则已变更，请核对最新版本。' : message;
        if (draft) edit(null,draft);
        else list();
      } catch {
        if (!here() || revision !== rev) return;
        setRules(null);
        status.textContent = '无法读取规则，请刷新核对。';
        content.innerHTML = button('retry','重试');
      }
      repaint();
    }
    async function save(rule, changes) {
      if (!here() || state.busy) return;
      state.busy = true;
      const remove = !changes;
      const method = remove ? 'DELETE' : rule ? 'PATCH' : 'POST';
      const path = rulesPath + (rule ? '/' + rule.id : '') + (remove ? '?version='+rule.version : '');
      const body = remove ? undefined : rule ? {version:rule.version,...changes} : changes;
      status.textContent = '正在保存…';
      content.querySelectorAll('button,select').forEach(b => { b.disabled = true });
      let message, expected;
      try {
        const result = await session.write(method,path,body,here);
        message = remove ? '已删除' : '已保存';
        expected = rows => remove ? !rows.some(x => x.id===rule.id) :
          rows.some(x => x.id===result.id && x.version===result.version && x.enabled===result.enabled);
      } catch (e) {
        message = failure(e);
      } finally {
        state.busy = false;
      }
      if (here()) await reload(message,expected);
      else if (active()) await refresh();
    }
    box.addEventListener('click',e => {
      const b = e.target.closest('[data-rule]');
      if (e.target === box || b?.dataset.rule === 'close') { close(); return }
      if (!b || !here() || state.busy) return;
      const op = b.dataset.rule;
      if (op === 'retry') return void reload('');
      if (op === 'back') { status.textContent=''; list(); return }
      if (op === 'add') return edit();
      const id = b.closest('[data-rule-id]')?.dataset.ruleId;
      const rule = rules.find(x => x.id === id);
      if (!rule) return;
      if (op === 'toggle') return void save(rule,{enabled:!rule.enabled});
      if (rule.builtin) return;
      if (op === 'edit') return edit(rule);
      if (op === 'remove') {
        status.textContent = '删除「'+describe(rule)+'」？已处理的记录不受影响。';
        content.innerHTML = `<div class="vmeta" data-rule-id="${esc(id)}">${button('delete','确认删除',true)}${button('back','取消')}</div>`;
        content.querySelector('[data-rule=back]').focus();
      } else if (op === 'delete') void save(rule);
    });
    if (editing) {
      status.textContent = '正在读取…';
      try {
        const collections = editing.kind === 'row' ? await session.get('/v1/daily/collections') : await session.verify();
        if (!here()) return;
        const editor = captureFields(editing, collections, {esc,inputFor,readForm});
        status.textContent = '确认后放入' + editor.target;
        content.innerHTML = `<form class="bform" data-capture-edit autocomplete="off">
          <div class="exset">${editor.html}</div>
          <div class="vmeta"><button class="btn primary sm2" type="submit">确认放入</button>${button('close','取消')}</div>
        </form>`;
        const form = content.querySelector('form');
        form.querySelector('input,textarea,select')?.focus();
        form.addEventListener('submit',e => {
          e.preventDefault();
          if (!here() || state.busy) return;
          const proposal = editor.read(form);
          if (!proposal) { status.textContent = '请检查必填项和时间范围'; return }
          close();
          void decide(editing,true,proposal);
        });
      } catch {
        if (here()) status.textContent = '暂时无法编辑，请核对目标及可用字段。';
      }
      return;
    }
    await reload('',null,suggestion);
  }
  return { state, refresh, resume, click, stop };
}

// The capture proposal is a full replacement, not a patch. Retain every unedited
// field (including IDs, source-specific flags, reminders and explicit offsets).
function captureFields(c, collections, {esc,inputFor,readForm}) {
  const p = c.proposal;
  const target = kinds[c.kind];
  if (c.kind === 'row') {
    const col = collections.find(x=>x.key===p.collection || x.id===p.collection);
    if (!col || !p.values || Object.keys(p.values).some(key=>!col.fields.some(f=>f.key===key && !f.private))) throw Error();
    const fields = col.fields.filter(f=>!f.private);
    if (!fields.length) throw Error();
    const inputs = fields.map(f=>({...f,key:'cap-'+f.key}));
    return {
      target:target+' · '+col.name,
      html:inputs.map((f,i)=>inputFor(f,p.values[fields[i].key])).join(''),
      read(form) {
        const data = readForm(form,{fields:inputs},false);
        const values = {};
        for (const [i,f] of inputs.entries()) {
          const key = fields[i].key;
          const el = form.elements[f.key];
          const unchanged = el.type==='checkbox' ? el.checked===el.defaultChecked :
            el.options ? [...el.options].every(o=>o.defaultSelected===o.selected) : el.defaultValue===el.value;
          if (unchanged && Object.hasOwn(p.values,key)) values[key] = p.values[key];
          else if ((!unchanged || fields[i].required) && Object.hasOwn(data,f.key)) values[key] = data[f.key];
        }
        return Object.keys(values).length ? {...p,values} : null;
      },
    };
  }
  const label = (title,control)=>`<label class="exf"><span style="width:90px;flex:none">${title}</span>${control}</label>`;
  const line = (title,key,required=true)=>label(title,`<input class="field" name="${key}" maxlength="200" ${required?'required':''} value="${esc(p[key]||'')}">`);
  const text = (title,key,max)=>label(title,`<textarea class="field kta" name="${key}" rows="3" maxlength="${max}" ${key==='text'?'required':''}>${esc(p[key]||'')}</textarea>`);
  if (c.kind === 'memory') return {
    target, html:text('内容','text',500),
    read(form) {
      const value = form.elements.text.value.trim();
      return value ? {...p,text:value} : null;
    },
  };
  if (c.kind === 'goal_progress') return {
    target, html:label('进度变化',`<input class="field" name="delta" type="number" step="any" ${p.milestone_id?'min="-1" max="1"':''} required value="${esc(p.delta)}">`)+text('备注','note',300),
    read(form) {
      const delta = form.elements.delta.valueAsNumber;
      return delta && Number.isFinite(delta) ? {...p,delta,note:form.elements.note.value.trim()} : null;
    },
  };
  // Date-only deadlines stay dates. Show instants in the same local zone as the calendar.
  function when(title,key,required=false) {
    const original = p[key] || '';
    let day = original, hour = '';
    if (original.length>10) {
      const d = new Date(original);
      const local = new Date(+d-d.getTimezoneOffset()*60000).toISOString();
      day = local.slice(0,10);
      hour = local.slice(11,16);
    }
    return label(title,`<input class="field" type="date" name="${key}" value="${esc(day)}" ${required?'required':''}>`)+
      label(title+'时间',`<input class="field" type="time" name="${key}Time" value="${hour}">`);
  }
  const todo = c.kind === 'todo';
  const html = line('标题','title') + (todo ? when('截止','due')+
    label('优先级',`<select class="field" name="priority">${[1,2,3].map(n=>`<option ${n===(p.priority??2)?'selected':''}>${n}</option>`).join('')}</select>`) :
    when('开始','start',true)+when('结束','end')+line('地点','location',false));
  return {
    target, html,
    read(form) {
      const f = form.elements;
      const out = {...p,title:f.title.value.trim()};
      if (!out.title) return null;
      for (const key of todo ? ['due'] : ['start','end']) {
        const date = f[key], hour = f[key+'Time'];
        if (!date.value && (hour.value || key==='start')) return null;
        if (date.defaultValue===date.value && hour.defaultValue===hour.value) continue;
        if (!date.value) delete out[key];
        else out[key] = date.value + (hour.value ? 'T'+hour.value : '');
      }
      if (todo) out.priority = Number(f.priority.value);
      else {
        if (out.end && out.start.length>10 && out.end.length>10 && Date.parse(out.end)<=Date.parse(out.start)) return null;
        if (f.location.value.trim()) out.location = f.location.value.trim();
        else delete out.location;
      }
      return out;
    },
  };
}
