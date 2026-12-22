import {
  accountEdit, accountValid, cloudUrl, limitEdit, modelClient, modelValid,
  monthlyLimits, problem, providers, simpleChat, statusText, uuid,
} from './model-accounts.js';

const namedSites = ['Kimi','阿里云百炼','智谱','SiliconFlow','火山引擎'];
const presets = Object.entries(providers).map(([adapter,[label]])=>({adapter,label}))
  .concat(namedSites.map(label=>({adapter:'openai_compat',label})));
const phases = {peak:'高峰', off_peak:'低谷', standard:'标准时段'};
const windows = {rolling_5h:'滚动 5 小时', weekly:'每周', monthly:'每月'};
const captions = {tools:'工具',json:'JSON',vision:'图像',reasoning:'推理'};
const validModels = (rows, a) => rows.filter(m => m.account_id === a.id && m.adapter === a.adapter && modelValid(m));
const shownHint = hint => typeof hint === 'string' && /^.{0,3}…(?:.{4})?$/u.test(hint) ? hint : '已配置';
const pricing = card => {
  if (card?.kind === 'deepseek') return phases[card.period] || '时段未知';
  if (card?.kind !== 'opencode_go') return '';
  return card.windows.filter(w=>Object.hasOwn(windows,w.kind) && w.percent_used != null)
    .map(w=>windows[w.kind] + ' · ' + w.percent_used + '%').join(' / ') || '暂无额度数据';
};
const button = (action, text, extra='') => `<button type="button" class="btn sm2" data-model="${action}" ${extra}>${text}</button>`;
const pending = (name, text='待定') => `<label class="v5f"><span>${name}</span><input class="field" disabled value="${text}"></label>`;

export function mountModels(ctx) {
  const {root, owner, cache, live, esc, av, mgH, ic} = ctx;
  let revision = 0, drawer = null, busy = false, tab = 'cloud', stopped = false;
  let accounts = [], catalog = [], profiles = null, limits = null, usage = [], local = null;
  const probes = new Map();
  const active = () => !stopped && ctx.active() && live.uid === owner;
  const api = modelClient({live,owner,active});
  const box = root.closest('.mgbox');
  const ownBots = a => live.bots.filter(b => Object.values(b.model_profiles || {}).some(
    list => Array.isArray(list) && list.some(m => m.account_id === a.id)));
  const inUse = a => (profiles || []).filter(p => p.bindings.some(m => m.account_id === a.id)).map(p => p.profile);
  const quota = a => pricing(usage.find(c => c.account_id === a.id));
  const banner = text => { if (active()) root.querySelector('[data-model-note]').textContent = text };
  const fresh = n => active() && n === revision;
  function close(restore=false) {
    if (!drawer) return;
    const {el,anchor} = drawer;
    el.querySelectorAll('input[type=password]').forEach(f => { f.value = '' });
    el.remove();
    drawer = null;
    if (restore) anchor?.focus({preventScroll:true});
  }
  function escape(e) {
    if (!drawer || e.key !== 'Escape' || e.isComposing) return;
    e.stopImmediatePropagation();
    e.preventDefault();
    if (!busy) close(true);
  }
  function detach() {
    stopped = true;
    revision++;
    close();
    window.removeEventListener('keydown',escape,true);
    root.onclick = root.onchange = root.onkeydown = null;
  }
  window.addEventListener('keydown',escape,true);
  function report(err, prefix='') {
    if (!active()) return close();
    if (err.status === 401 && !err.verify) {
      close();
      revision++;
      root.textContent = problem(err);
    } else if (drawer) drawer.say(prefix + problem(err));
    else banner(prefix + problem(err));
  }
  async function optional(path) {
    try { const result = await api.get(path); return Array.isArray(result) ? result : null }
    catch (err) { if (err.status === 401) throw err; return null }
  }
  async function load(note='', force=true) {
    const n = ++revision;
    close();
    if (force ? !accounts.length : !cache.has('all')) root.innerHTML = '<p class="small muted ldg" role="status">正在读取模型配置…</p>';
    try {
      await cache.swr('all', async () => {
        await api.session();
        return Promise.all([
          api.get('/v1/providers'),api.get('/v1/models'),optional('/v1/routing'),
          optional('/v1/usage/limits'),optional('/v1/usage/cards'),
        ]);
      }, ([rows, models, routes, budgets, cards]) => {
      if (!fresh(n)) return;
      if (!Array.isArray(rows) || !rows.every(accountValid) ||
          new Set(rows.map(a=>a.id)).size !== rows.length || !Array.isArray(models)) throw Error();
      accounts = rows;
      catalog = models.filter(modelValid);
      profiles = routes;
      limits = budgets;
      usage = cards || [];
      local = null;
      render(note);
      }, {force, lock:force, root, active:() => fresh(n), verify:api.session});
    } catch (err) {
      if (err.status === 401) cache.drop();
      if (!fresh(n)) return;
      root.innerHTML = '<p role="alert"></p>' + button('refresh','重新读取');
      root.querySelector('p').textContent = (note ? note + ' · ' : '') +
        (err.status ? problem(err) : '模型配置读取失败，请刷新核对。');
    }
  }

  // A device inventory can report an installed executable. It cannot establish
  // the selected model, an endpoint, or authorization to change device settings.
  async function readLocal() {
    const n = revision;
    try {
      await api.session();
      const rows = new Map(), cursors = new Set();
      let cursor;
      do {
        const page = await api.get('/v1/devices?limit=100' + (cursor ? '&cursor='+cursor : ''));
        if (!fresh(n) || tab !== 'local') return;
        for (const row of page.items) {
          if (uuid(row.id) && !row.revoked_at && !row.shared_by) rows.set(row.id,row);
        }
        cursor = page.next_cursor;
        if (cursor && (!uuid(cursor) || cursors.has(cursor))) throw Error();
        cursors.add(cursor);
      } while (cursor);
      const devices = [...rows.values()];
      const queue = devices.values();
      async function inspect() {
        for (const device of queue) {
          if (!fresh(n) || tab !== 'local') return;
          try {
            const info = await api.get('/v1/devices/'+device.id+'/inventory');
            if (!info.excluded?.includes('agents_models')) device.ollama = info.data?.agents_models?.ollama;
          } catch (err) { if (err.status === 401) throw err }
        }
      }
      await Promise.all(Array.from({length:Math.min(devices.length,4)},inspect));
      if (!fresh(n) || tab !== 'local') return;
      local = devices;
      render();
    } catch (err) {
      if (!fresh(n) || tab !== 'local') return;
      local = [];
      render('设备清单读取失败。');
      if (err.status === 401) report(err);
    }
  }
  const accountModels = a => validModels(catalog,a);
  const choices = () => catalog.filter(m => m.enabled &&
    accounts.some(a=>a.id===m.account_id && a.adapter===m.adapter));
  function uses() {
    const route = profiles?.find(p => p.profile === 'chat');
    const options = choices();
    const current = simpleChat(route) ? options.findIndex(m => m.account_id === route?.bindings[0]?.account_id &&
      m.model === route.bindings[0].model) : -1;
    const canChange = profiles && simpleChat(route) && options.length && (!route || current !== -1);
    const label = !profiles ? '读取失败' : !simpleChat(route) ? '高级路由' : route ? '已绑定模型不可用' : '沿用默认';
    const chat = `<label class="v6u"><span>聊天与日常</span><select class="field" data-chat-default ${canChange?'':'disabled'}>
      <option value="" disabled ${current<0?'selected':''}>${label}</option>
      ${options.map((m,i)=>`<option value="${i}" ${i===current?'selected':''}>${esc(accounts.find(a=>a.id===m.account_id).label)} · ${esc(m.model)}</option>`).join('')}
    </select></label>`;
    return '<div class="v6use">'+chat+['质量优先','长上下文 / 图像','省钱 · 本地','记忆检索（嵌入）','朗读']
      .map(t=>`<label class="v6u"><span>${t}</span><select class="field" disabled><option>用途映射待定</option></select></label>`).join('')+'</div>';
  }

  function card(a, index) {
    if (a.pending) return `<div class="v6card" aria-disabled="true">
      <div class="v6h"><span class="v6logo teal">音</span><b>语音 API</b><span class="v6st"><i></i>待定</span></div>
      <p class="small muted">网关尚未提供语音服务配置接口。</p></div>`;
    const [,logo,tone] = providers[a.adapter], models = accountModels(a);
    const state = a.status === 'ok' ? 'on' : ['invalid','unreachable'].includes(a.status) ? 'bad' : '';
    const url = cloudUrl(a.base_url || providers[a.adapter][3]);
    const note = quota(a);
    const monthly = monthlyLimits(limits,a.id);
    const spend = monthly.length===1 && monthly[0].spent != null ?
      '本月 '+monthly[0].spent+' '+monthly[0].unit.toUpperCase() : '';
    return `<div class="v6card ${a.id?'on':''} ${state==='bad'?'err':''}" data-card="${index}" role="button" tabindex="0">
      <div class="v6h"><span class="v6logo ${tone}">${logo}</span><b>${esc(a.label)}</b>
      <span class="v6st ${state}"><i></i>${a.id ? statusText[a.status] : '未配置'}</span></div>
      <dl class="v6kv"><dt>Base URL</dt><dd>${esc(url || (a.id?'地址已隐藏':'自填 HTTPS 地址'))}</dd>
      ${a.id?`<dt>API Key</dt><dd class="mono">${esc(shownHint(a.masked_hint))}</dd>
        <dt>模型</dt><dd>${models.filter(m=>m.enabled).length} / ${models.length} 个启用</dd>
        <dt>用途</dt><dd>${esc(inUse(a).join('、') || (profiles?'未指定路由':'暂无数据'))}</dd>`:
        '<dt>模型</dt><dd class="muted">配置后获取模型列表</dd>'}</dl>
      ${note?`<p class="v6note small">${esc(note)}</p>`:''}
      <div class="v6f">${a.id?`<span class="small muted">${esc(a.kind==='instance'?'实例共享 · 只读':spend)}</span>
        <span class="v6who">${ownBots(a).slice(0,4).map(b=>av(live.keyOf[b.id],true)).join('')}</span>
        <span class="v6ic">${a.kind==='user'?`<button class="iconbtn sm" data-model="probe" aria-label="测试连接">${ic('play',13)}</button>`:''}
          <button class="iconbtn sm" aria-label="配置 ${esc(a.label)}">${ic('gear',13)}</button></span>`:
        `<span class="pill2">${esc(a.adapter)}</span><button class="link small">配置 ${esc(a.label)}</button>`}</div></div>`;
  }
  function localCard(d, index) {
    return `<div class="v6card" data-card="${index}" tabindex="0" role="button"><div class="v6h">
      <span class="v6logo teal">本</span><b>${esc(d.name)}</b><span class="v6st ${d.status==='online'?'on':''}"><i></i>${d.status==='online'?'设备在线':'设备离线'}</span></div>
      <dl class="v6kv"><dt>Ollama</dt><dd>${d.ollama===true?'已检测到程序':d.ollama===false?'未检测到':'设备未提供信息'}</dd>
      <dt>模型</dt><dd>由设备端配置</dd></dl><div class="v6f"><button class="link small">查看配置</button></div></div>`;
  }
  function cloudCards() {
    return accounts.concat(presets.filter(p=>!accounts.some(a=>a.kind==='user' && a.adapter===p.adapter &&
      (p.adapter!=='openai_compat' || a.label===p.label))), {pending:true});
  }
  function render(note='') {
    if (!active()) return;
    const cloud = cloudCards();
    root.innerHTML = mgH('模型','密钥由网关加密保存。Bot 按用途选模型，用量记到「用量与上限」。',
      `<button class="btn primary sm2" data-model="add">${ic('plus',14)}添加 OpenAI 兼容</button>`) + uses() +
      `<div class="mtabs v6tabs" role="tablist"><button role="tab" data-model="cloud" aria-selected="${tab==='cloud'}">云端 <small class="muted">${accounts.length}/${cloud.length}</small></button>
      <button role="tab" data-model="local" aria-selected="${tab==='local'}">本地 <small class="muted">${local?.length ?? ''}</small></button>
      <button class="iconbtn sm" data-model="refresh" aria-label="重新读取">${ic('refresh',14)}</button></div>
      <p class="small muted" role="status" data-model-note></p>
      <div class="v6grid">${tab==='cloud' ? cloud.map(card).join('') : !local ? '正在读取设备…' :
        local.map(localCard).join('') || (note?'':'暂无已登记的个人设备。')}</div>`;
    banner(note);
    if (tab==='local' && !local) void readLocal();
  }

  function showDrawer(anchor, title, content, footer) {
    close();
    const el = document.createElement('aside');
    el.className = 'v6dr';
    el.setAttribute('role','dialog');
    el.setAttribute('aria-label',title);
    el.innerHTML = `<div class="v6drh"><button type="button" class="iconbtn sm" data-model="cancel" aria-label="关闭">${ic('x',16)}</button><b>${esc(title)}</b></div>
      <div class="v6drb">${content}</div><p class="small muted" role="status" data-result></p>
      <div class="v6drf">${footer}</div>`;
    box.append(el);
    const say = text => { el.querySelector('[data-result]').textContent = text };
    drawer = {el,anchor,say};
    el.querySelector('[data-model=cancel]').focus({preventScroll:true});
    return el;
  }
  function localInfo(device, anchor) {
    const text = device.ollama === true ? 'Ollama（仅检测到程序）' : '未确认';
    const el = showDrawer(anchor, '本地模型 · ' + device.name,
      pending('类型',text) + pending('运行在哪台设备',esc(device.name)) +
      pending('Base URL','设备端管理') + pending('默认模型','设备端管理') +
      '<p class="small muted">网关经设备连接调用本地模型。地址和模型名仅在设备端配置，网页读写接口待定。检测到程序仅表示已安装。</p>',
      button('cancel','关闭'));
    el.onclick = e => { if (e.target.closest('[data-model=cancel]')) close(true) };
  }
  function modelList(a, host, filter='') {
    const registered = accountModels(a);
    const found = probes.get(a.id) || [];
    const extra = found.filter(id=>!registered.some(m=>m.model===id));
    const rows = registered.concat(extra.map(model=>({model})));
    host.innerHTML = rows.map((m,i) => {
      if (!m.model.toLowerCase().includes(filter.trim().toLowerCase())) return '';
      const info = m.info || {}, known = i < registered.length;
      return `<div class="v6m ${m.enabled?'':'dis'}">
        <label class="switch"><input type="checkbox" data-enable="${i}" aria-label="启用 ${esc(m.model)}"
          ${m.enabled?'checked':''} ${known?'':'disabled'}><span></span></label>
        <div class="v6mn"><b>${esc(m.model)}</b><span class="v6caps">
        ${Object.entries(captions).filter(([key])=>info[key]===true).map(([,name])=>
          `<span class="v6cap c-${name}">${name}</span>`).join('')}
        ${info.context_window ? `<span class="v6cap">上下文 ${esc(info.context_window)}</span>` : ''}
        ${known?'':'<span class="small muted">待管理员登记</span>'}</span></div></div>`;
    }).join('') || '<div class="v6m small muted">暂无匹配模型</div>';
  }
  async function probe(a) {
    const result = await api.write('POST','/v1/providers/'+a.id+'/test',{});
    if (!['ok','invalid','unreachable'].includes(result?.status) || !Array.isArray(result.models)) throw Error();
    const names = result.models.filter(m => typeof m==='string' && /^[a-zA-Z0-9@_.:/-]{1,128}$/.test(m));
    probes.set(a.id,[...new Set(names)]);
    a.status = result.status;
    return a.status==='ok' ? '连接正常，供应商返回 '+names.length+' 个模型。' : statusText[a.status]+'，请核对配置。';
  }
  async function exclusive(fn) {
    if (busy || !active()) return;
    busy = true;
    const panel = drawer?.el;
    if (panel) panel.inert = true;
    try { await fn() }
    catch (err) { report(err) }
    finally {
      busy = false;
      if (panel) panel.inert = false;
    }
  }
  function configure(a, anchor) {
    const own = a.kind !== 'instance', existing = !!a.id;
    const disabled = own ? '' : 'disabled';
    const url = cloudUrl(a.base_url);
    const monthly = monthlyLimits(limits,a.id);
    const limit = own && monthly.length===1 ? monthly[0] : null;
    const title = '配置 ' + a.label;
    const meter = quota(a);
    const actions = {warn:'提醒',pause:'暂停',ask:'询问',switch:'切换档案'};
    const el = showDrawer(anchor,title,
      pending('类型',providers[a.adapter][0]) +
      `<label class="v5f"><span>名称</span><input name="label" class="field" value="${esc(a.label)}" autocomplete="off" ${disabled}></label>
       <label class="v5f"><span>Base URL</span><input name="endpoint" type="url" class="field" value="${esc(url)}" placeholder="${esc(providers[a.adapter][3] || 'https://…/v1')}" autocomplete="off" ${disabled}>
       <small class="muted">${a.base_url&&!url?'原地址已隐藏。更改地址须重新输入密钥。':a.adapter==='openai_compat'?'填写服务商提供的 HTTPS 地址。':'留空使用官方默认地址。'}</small></label>
       ${own?`<label class="v5f"><span>API Key</span><input name="apiKey" class="field" type="password" autocomplete="new-password" placeholder="${existing?'已配置，留空保持原值':'粘贴 API Key'}"><small class="muted">密钥由网关加密保存。更换地址时须重新输入。</small></label>`:
          '<span class="small muted">实例共享账号。连接由管理员管理，模型开关只影响自己。</span>'}
       <div class="v6row2">${pending('默认模型','测试使用模型列表')}
       ${limit?`<label class="v5f"><span>月度上限 · ${limit.unit.toUpperCase()}</span><input class="field" name="amount" inputmode="decimal" value="${esc(limit.amount)}"><small class="muted">达到上限时${actions[limit.action] || '沿用现有规则'}</small></label>`:
          pending('月度上限',!limits?'读取失败':monthly.length?'在用量中管理':'未设单独上限')}</div>
       ${a.adapter==='deepseek'?pending('计价时段',esc(meter||'网关计价')):''}
       ${a.adapter==='opencode_go'?pending('额度窗口',esc(meter||'暂无额度数据')):''}
       <label class="v5f"><span>备注（可选）</span><textarea class="kta" rows="2" disabled placeholder="待定"></textarea></label>
       ${existing?`${own?`<div class="v6btns">${button('test',ic('play',13)+' 测试连接')}${button('list',ic('upload',13)+' 获取模型列表')}</div>`:''}
       <div class="v6mh"><b class="small">管理模型</b><label class="ksearch">${ic('searchS',12)}<input name="filter" type="search" placeholder="搜索模型 ID 或名称"></label></div>
       <div class="v6ms"></div>
       <div class="v5f"><span>谁在用</span><div class="v5tags">${ownBots(a).map(b=>`<span class="pill2">${esc(b.name)}</span>`).join('') || '<span class="small muted">暂无直接绑定的 Bot</span>'}</div></div>`:
         '<small class="muted">保存后将由网关测试连接并读取模型列表。</small>'}
       <div class="v5f" data-confirm hidden>
         <label class="v5f"><span>请验证身份 · 账号密码</span><input class="field" type="password" name="proof" autocomplete="current-password" disabled></label>
         <button type="button" data-model="factor" class="link small">使用验证码或恢复码</button>
       </div>`,
      (existing && own?'<button type="button" class="btn sm2 danger" data-model="revoke">撤销授权</button>':'')+button('cancel','取消')+
      (own?'<button class="btn primary sm2" data-model="save">保存</button>':''));
    const say = drawer.say, field = name => el.querySelector('[name='+name+']');
    const proof = field('proof'), verify = el.querySelector('[data-confirm]');
    let code = false, requested = null, createKey = crypto.randomUUID();
    function clearProof() {
      proof.value = '';
      proof.disabled = true;
      verify.hidden = true;
      requested = null;
    }
    function list() {
      if (existing) modelList(a,el.querySelector('.v6ms'),field('filter').value);
    }
    list();
    const edits = () => accountEdit(a,field('label').value,field('endpoint').value,field('apiKey').value);
    async function apply(action) {
      if (!own || !active() || drawer?.el !== el) return;
      if (requested && requested !== action) { clearProof(); return say('请重新确认本次操作。') }
      const remove = action==='revoke';
      if (remove && (!existing || (!requested && !confirm('确认撤销此供应商账号？相关模型将不再可用。')))) return;
      const edit = remove ? {} : edits();
      const budget = remove ? {} : limitEdit(limit,field('amount')?.value);
      if (edit.error || budget.error) return say(edit.error || budget.error);
      if (!remove && !edit.body && !budget.body) return say('没有需要保存的改动。');
      if (requested) {
        if (!proof.value) return say('请先完成身份验证。');
        try {
          const factor = code ? {code:proof.value.trim()} : {password:proof.value};
          proof.value = '';
          await api.verify(factor);
          clearProof();
        } catch (err) {
          if (err.rejectedProof && active()) return say('验证未通过，请检查凭据或重新登录。');
          throw err;
        }
      }
      let committed = false, note = '已保存';
      try {
        if (remove) {
          await api.write('DELETE','/v1/providers/'+a.id);
          probes.delete(a.id);
          return await load('已撤销授权。');
        }
        if (edit.body) {
          const saved = existing ? await api.write('PATCH','/v1/providers/'+a.id,edit.body) :
            await api.write('POST','/v1/providers',edit.body,createKey);
          if (!accountValid(saved) || saved.kind!=='user' || saved.adapter!==a.adapter ||
              (existing && (saved.id!==a.id || saved.version<=a.version)) ||
              (edit.body.label && saved.label!==edit.body.label) ||
              (edit.body.base_url && cloudUrl(saved.base_url)!==edit.body.base_url)) throw Error();
          committed = true;
          field('apiKey').value = '';
          if (edit.body.credential) {
            probes.delete(saved.id);
            try { note += ' · '+await probe(saved) }
            catch (err) { if (err.status===401) throw err; note += ' · 连接测试未完成' }
          }
        }
        if (budget.body) {
          const saved = await api.write('PUT','/v1/usage/limits/'+limit.id,budget.body);
          if (saved?.id!==limit.id || saved.version<=limit.version) throw Error();
        }
        await load(note);
      } catch (err) {
        if (committed) return await load('供应商已保存，后续操作未完成，请核对月度上限和连接状态。');
        if (err.verify) {
          requested = action;
          proof.disabled = verify.hidden = false;
          verify.scrollIntoView({block:'nearest'});
          say('验证后再次点击「'+(remove?'撤销授权':'保存')+'」。');
          return;
        }
        if (!existing && !err.status) {
          field('apiKey').value = '';
          return await load('无法确认新账号是否已保存，已刷新列表，请核对后再操作。');
        }
        if ([403,404,409].includes(err.status)) {
          field('apiKey').value = '';
          el.querySelector('[data-model=save]').disabled = true;
          el.querySelector('[data-model=revoke]')?.setAttribute('disabled','');
        }
        throw err;
      }
    }
    el.oninput = e => {
      if (e.target===field('filter')) list();
      else if (e.target!==proof) {
        clearProof();
        createKey = crypto.randomUUID();
        if (!el.querySelector('[data-model=save]')?.disabled) say('');
      }
    };
    el.onclick = e => {
      const action = e.target.closest('[data-model]')?.dataset.model;
      if (busy || !action) return;
      if (action==='cancel') return close(true);
      if (action==='factor') {
        code = !code;
        proof.value = '';
        proof.autocomplete = code ? 'one-time-code' : 'current-password';
        verify.querySelector('span').textContent = code ? '请验证身份 · 验证码或恢复码' : '请验证身份 · 账号密码';
        verify.querySelector('button').textContent = code ? '使用账号密码' : '使用验证码或恢复码';
        return;
      }
      if (action==='save' || action==='revoke') void exclusive(()=>apply(action));
      if (existing && own && ['test','list'].includes(action)) void exclusive(async () => {
        if (edits().body || edits().error) return say('请先保存连接配置，再测试或获取列表。');
        say('正在读取供应商模型…');
        say(await probe(a));
        list();
        render();
      });
    };
    el.onchange = e => {
      const toggle = e.target.closest('[data-enable]');
      if (!toggle) return;
      const m = accountModels(a)[Number(toggle.dataset.enable)];
      if (!m || busy) return list();
      const enabled = toggle.checked;
      void exclusive(async () => {
        try {
          await api.write('PATCH','/v1/models/'+a.id+'/'+encodeURIComponent(m.model),{enabled});
          const rows = await api.get('/v1/models');
          const updated = validModels(rows,a).find(row=>row.model===m.model);
          if (updated?.enabled !== enabled) throw Error();
          catalog = rows.filter(modelValid);
          say(enabled?'模型已启用':'模型已停用');
          render();
        } finally { list() }
      });
    };
  }

  root.onclick = e => {
    if (busy || !active()) return;
    const action = e.target.closest('[data-model]')?.dataset.model;
    const anchor = e.target.closest('[data-card]');
    if (action==='refresh') return void load();
    if (action==='local' || action==='cloud') {
      revision++;
      close();
      tab = action;
      return render();
    }
    if (action==='add') return configure(presets.find(p=>p.adapter==='openai_compat'),e.target.closest('button'));
    if (!anchor) return;
    const row = (tab==='local' ? local : cloudCards())[Number(anchor.dataset.card)];
    if (!row) return;
    if (tab==='local') return localInfo(row,anchor);
    if (action==='probe' && row.kind==='user') {
      close();
      return void exclusive(async () => {
        banner('正在测试连接…');
        const note = await probe(row);
        render(note);
      });
    }
    configure(row,anchor);
  };
  root.onkeydown = e => {
    if (e.target.matches('[data-card]') && ['Enter',' '].includes(e.key)) {
      e.preventDefault();
      e.target.click();
    }
  };
  root.onchange = e => {
    const select = e.target.closest('[data-chat-default]');
    if (!select || busy || !profiles || select.value==='') return;
    const chat = profiles.find(p=>p.profile==='chat');
    const model = choices()[Number(select.value)];
    if (!model || !simpleChat(chat) || drawer || !confirm('更改个人聊天默认模型？已有工作面和 Bot 的单独设置将保留。'))
      return render();
    void exclusive(async () => {
      select.disabled = true;
      const body = {bindings:[{account_id:model.account_id, model:model.model}]};
      if (chat) body.version = chat.version;
      try {
        await api.write('PUT','/v1/routing/chat',body);
        await load('已保存聊天默认模型。');
      } catch (err) {
        if (active()) render();
        throw err;
      }
    });
  };
  void load('', false);
  return detach;
}
