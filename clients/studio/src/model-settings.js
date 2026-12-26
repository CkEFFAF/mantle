import {
  accountEdit, accountId, accountValid, cloudUrl, limitEdit, modelClient, modelValid,
  monthlyLimits, problem, providers, simpleRoute, statusText, uuid,
} from './model-accounts.js';

const namedSites = ['Kimi','阿里云百炼','智谱','SiliconFlow','火山引擎'];
const presets = Object.entries(providers).map(([adapter,[label]])=>({adapter,label}))
  .concat(namedSites.map(label=>({adapter:'openai_compat',label})));
const phases = {peak:'高峰', off_peak:'低谷', standard:'标准时段'};
const windows = {rolling_5h:'5 小时', weekly:'每周', monthly:'每月'};
const captions = {tools:'工具',json:'JSON',vision:'图像',reasoning:'推理'};
const validModels = (rows, a) => rows.filter(m => m.account_id === a.id && m.adapter === a.adapter && modelValid(m));
const shownHint = hint => typeof hint === 'string' && /^.{0,3}…(?:.{4})?$/u.test(hint) ? hint : '已配置';
const left = at => {
  const m = Math.ceil((Date.parse(at) - Date.now()) / 60000);
  return m > 0 ? (m >= 1440 ? Math.round(m / 1440) + ' 天' : m >= 60 ? Math.round(m / 60) + ' 小时' : m + ' 分钟') + '后重置' : '';
};
// How much of each plan window is used, shortest window first.
const meters = card => {
  if (card?.kind === 'deepseek') return `<p class="v6phase ${card.period==='peak'?'peak':''}">${phases[card.period] || '时段未知'}</p>`;
  if (card?.kind !== 'opencode_go') return '';
  const rows = Object.entries(windows).flatMap(([kind,name]) => {
    const w = card.windows.find(row => row.kind === kind && row.percent_used != null);
    const over = w?.resets_at && Date.parse(w.resets_at) <= Date.now(), used = over ? 0 : Number(w?.percent_used);
    if (!w || !Number.isFinite(used)) return [];
    const reset = over ? '已重置' : left(w.resets_at), shown = used > 0 && used < 1 ? '<1' : Math.round(used);
    return [`<div class="v6win ${used>=95?'hot':used>=80?'warn':''}" title="${name}额度已用 ${shown}%${reset?'，'+reset:''}">
      <span>${name}</span><b>${shown}%</b><i style="--v:${Math.min(used,100)}%"></i><small>${reset}</small></div>`];
  });
  return rows.length ? `<div class="v6wins">${rows.join('')}</div>` : '<p class="small muted v6phase">暂无额度数据</p>';
};
const button = (action, text, extra='') => `<button type="button" class="btn sm2" data-model="${action}" ${extra}>${text}</button>`;
// Bots, workspaces and spending limits refer to the first five by name. The rest are
// used by the gateway itself in the background.
const purposes = [
  ['chat','chat','聊天与日常','对话、批注回复、论文精读'],
  ['reasoning','medal','质量优先','供 Bot 和工作面选用'],
  ['fast','bolt','省钱 / 快速','供 Bot 和工作面选用'],
  ['long-context','book','长上下文','供 Bot 和工作面选用'],
  ['vision','image','图像','供 Bot 和工作面选用'],
  ['summarize','layers','摘要与整理','压缩长对话、整理经过，会把对话发给所选供应商'],
  ['distill','brain','记忆提取','从对话中提炼记忆，会把对话发给所选供应商'],
  ['classify','branch','判断分类','选择由哪个 Bot 接手'],
];
// These two read whole private conversations, so nothing is picked for the owner.
const background = ['summarize','distill'];
const stalls = {
  limit:'已暂停：到达用量上限', quota:'已暂停：供应商额度用完', rate_limited:'供应商限流，稍后自动重试',
  capability:'已暂停：所选模型不支持 JSON 输出', incomplete:'上次回复不完整，会再试几次',
  unavailable:'已暂停：所选模型不可用', credential:'密钥被供应商拒绝，请更换密钥',
};
function working(state) {
  if (!state) return null;
  if (state.source === 'none' && !state.problem) return ['已暂停：没有可用模型，请选择一个', true];
  if (state.problem) return [stalls[state.problem] || '所选模型上次没有答复，稍后自动重试', true];
  return state.source === 'device' ? ['由设备上的本地模型完成', false] : null;
}
const outcome = {
  formulas:{ok:'测试通过，公式能识别成 LaTeX', invalid:'令牌无效或额度用完，请更换', busy:'对方正在限流，请稍后再试', unreachable:'没有得到识别结果，请稍后再试'},
  arxiv:{ok:'测试通过，可以下载论文', busy:'arXiv 正在限流，请稍后再试', unreachable:'服务器连不上 arXiv，可以改为上传 PDF'},
};
const pending = (name, text) => `<label class="v5f"><span>${name}</span><input class="field" disabled value="${text}"></label>`;

export function mountModels(ctx) {
  const {root, owner, cache, live, esc, av, mgH, ic} = ctx;
  const waiting = root.innerHTML;
  let revision = 0, drawer = null, busy = false, tab = 'cloud', stopped = false;
  let accounts = [], catalog = [], profiles = null, limits = null, usage = [], local = null, states = [], formulas = null;
  const tried = {};
  const probes = new Map();
  const active = () => !stopped && ctx.active() && live.uid === owner;
  const api = modelClient({live,owner,active});
  const box = root.closest('.mgbox');
  const ownBots = a => live.bots.filter(b => Object.values(b.model_profiles || {}).some(
    list => Array.isArray(list) && list.some(m => m.account_id === a.id)));
  const inUse = a => (profiles || []).filter(p => p.bindings.some(m => m.account_id === a.id)).map(p => p.profile);
  const quota = a => meters(usage.find(c => c.account_id === a.id));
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
  // Whether a SimpleTex key is saved; null when this server has no papers.
  async function keySaved() {
    try { return (await api.get('/v1/papers/formula-key'))?.configured ?? null }
    catch (err) { if (err.status === 401) throw err; return null }
  }
  async function load(note='', force=true) {
    const n = ++revision;
    close();
    if (force ? !accounts.length : !cache.has('all')) root.innerHTML = waiting;
    try {
      await cache.swr('all', async () => {
        await api.session();
        return Promise.all([
          api.get('/v1/providers'),api.get('/v1/models'),optional('/v1/routing'),
          optional('/v1/usage/limits'),optional('/v1/usage/cards'),optional('/v1/routing/background/status'),
          keySaved(),
        ]);
      }, ([rows, models, routes, budgets, cards, waiting, saved]) => {
      if (!fresh(n)) return;
      if (!Array.isArray(rows) || !rows.every(accountValid) ||
          new Set(rows.map(a=>a.id)).size !== rows.length || !Array.isArray(models)) throw Error();
      accounts = rows;
      catalog = models.filter(modelValid);
      profiles = routes;
      limits = budgets;
      usage = cards || [];
      states = Array.isArray(waiting) ? waiting : [];
      formulas = saved ?? null;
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
    const options = choices();
    const same = (m,b) => m.account_id === b?.account_id && m.model === b?.model;
    return '<div class="v6use">'+purposes.map(([key,icon,name,hint])=>{
      const route = profiles?.find(p => p.profile === key), plain = simpleRoute(route);
      const slots = plain && route ? route.bindings : [];
      const behind = background.includes(key), state = behind ? working(states.find(s => s.profile === key)) : null;
      const lost = slots.some(b => !options.some(m => same(m,b)));
      const off = !profiles || !plain || !options.length ? 'disabled' : '';
      const pick = (slot,first) => {
        const bound = slots[slot], at = options.findIndex(m => same(m,bound));
        return `<select class="field" data-use="${key}" data-slot="${slot}" aria-label="${name}${slot?' · 备用':''}" ${off}>
          <option value="" ${bound?'':'selected'}>${first}</option>
          ${bound && at<0?`<option value="keep" selected disabled>${esc(bound.model)}（不可用）</option>`:''}
          ${accounts.map(a => {
            const own = options.map((m,i)=>m.account_id===a.id ? `<option value="${i}" ${bound && i===at?'selected':''}>${esc(m.model)}${m.info?.training?'（内容会被用于训练）':''}</option>` : '').join('');
            return own && `<optgroup label="${esc(a.label)}">${own}</optgroup>`;
          }).join('')}</select>`;
      };
      return `<div class="v6u"><i class="chico">${ic(icon,16)}</i><div><b>${name}</b><small class="${lost||state?.[1]?'bad':'muted'}">${lost?'所选模型已停用或移除，请重新选择。':state?.[0]||hint}</small></div><div class="v6pick">${pick(0,!profiles?'读取失败':!plain?'高级路由（多个模型或带条件）':!options.length?'没有可用模型':behind?'只用设备上的本地模型':'自动选择')}
        ${slots.length?pick(1,'不设备用'):''}</div></div>`;
    }).join('')+'</div>'+services();
  }
  // Outside services that are not chat models. Each row says what is sent there and can be tried.
  const row = (icon,name,text,bad,buttons) => `<div class="v6u"><i class="chico">${ic(icon,16)}</i><div><b>${name}</b><small class="${bad?'bad':'muted'}">${text}</small></div>
      <div class="v6pick v6try">${buttons}</div></div>`;
  function services() {
    const paper = formulas === null ? '' :
      row('eye','SimpleTex · 公式识别',outcome.formulas[tried.formulas] || (formulas ? '令牌已保存。把论文 PDF 里的公式图片识别成 LaTeX' : '未接入，PDF 里的公式显示为图片'),tried.formulas && tried.formulas!=='ok',
        (formulas ? button('try-formulas','测试') : '')+button('formulas',formulas?'设置':'填写令牌')) +
      row('book','arXiv · 论文下载',outcome.arxiv[tried.arxiv] || '按链接导入论文时使用，不需要密钥',tried.arxiv && tried.arxiv!=='ok',button('try-arxiv','测试'));
    const all = search() + paper;
    return all && `<h3 class="v6more">其他 API 服务</h3><div class="v6use">${all}</div>`;
  }
  async function attempt(name) {
    const result = await api.write('POST','/v1/papers/services/'+name+'/test',{});
    if (result?.status === 'unset') formulas = false;
    else if (!Object.hasOwn(outcome[name],result?.status)) throw Error();
    tried[name] = result.status;
    return outcome[name][result.status] || '还没有保存令牌。';
  }
  function formulaDrawer(anchor) {
    const el = showDrawer(anchor,'SimpleTex · 公式识别',
      `<label class="v5f"><span>用户授权令牌</span><input name="apiKey" class="field" type="password" autocomplete="new-password" maxlength="200" placeholder="${formulas?'已配置，填写新的会替换':'粘贴令牌'}">
      <small class="muted">在 <a href="https://simpletex.cn/user/center" target="_blank" rel="noopener">simpletex.cn 用户中心</a> 创建。加密保存，保存后不再显示。</small></label>
      <p class="small muted">只发送公式那一小块图片，不带论文标题和正文。之后导入或重新解析的 PDF 会识别公式。</p>`,
      (formulas?'<button type="button" class="btn sm2 danger" data-model="drop">停用</button>':'')+button('cancel','取消')+'<button type="button" class="btn primary sm2" data-model="save">保存并测试</button>');
    const field = el.querySelector('[name=apiKey]');
    el.onclick = e => {
      const action = e.target.closest('[data-model]')?.dataset.model;
      if (busy || !action) return;
      if (action==='cancel') return close(true);
      const key = action==='drop' ? null : field.value.trim();
      if (key === '') return drawer.say('请先粘贴令牌。');
      void exclusive(async () => {
        try { await api.write('PUT','/v1/papers/formula-key',{key}) }
        catch (err) { if (err.status!==422) throw err; return drawer.say('这不像 SimpleTex 的令牌，请重新复制。') }
        field.value = '';
        formulas = key !== null;
        delete tried.formulas;
        cache.drop();
        let note = '已停用公式识别。';
        if (key) {
          drawer?.say('已保存，正在测试…');
          try { note = '令牌已保存。'+await attempt('formulas') }
          catch (err) { if (err.status===401) throw err; note = '令牌已保存，测试没有完成，请再点「测试」。' }
        }
        close();
        render(note);
      });
    };
  }
  // Finding past conversations by meaning. Without a model, search still matches words.
  function search() {
    const state = states.find(s => s.profile === 'embed');
    if (!state) return '';
    const cards = cloudCards(), at = cards.findIndex(a => a.adapter === 'cloudflare' && a.kind !== 'instance');
    const broken = cards[at]?.id && cards[at].status === 'invalid';
    const text = broken ? '已暂停：令牌无效，请换一个新的' :
      state.source === 'none' ? '未开启，现在只按关键词查找过去的对话' :
      state.waiting || state.waiting_memories ? '正在建立索引，还有 '+[
        state.waiting && state.waiting+' 段对话',
        state.waiting_memories && state.waiting_memories+' 条记忆'
      ].filter(Boolean).join('、') :
      state.waiting_memories == null ? '对话索引已完成，记忆索引进度未知' : '按意思查找过去的对话和记忆，索引已完成';
    return row('searchS','Cloudflare · 语义搜索',text,broken,at<0 || state.source==='device' ? '<span class="small muted">由服务器本地完成</span>' :
      (cards[at].id?button('try-search','测试'):'')+button('search',cards[at].id?'设置':'接入（免费额度）'));
  }
  async function setUse(select) {
    const key = select.dataset.use, slot = Number(select.dataset.slot);
    const route = profiles.find(p => p.profile === key), options = choices();
    if (!simpleRoute(route) || drawer) return render();
    const next = (route?.bindings || []).map(b => ({account_id:b.account_id, model:b.model}));
    const chosen = select.value === '' ? null : options[Number(select.value)];
    if (select.value !== '' && !chosen) return render();
    if (chosen) next[slot] = {account_id:chosen.account_id, model:chosen.model};
    else next.splice(slot,slot ? 1 : 2);
    const twice = next.length === 2 && next[0].account_id === next[1].account_id && next[0].model === next[1].model;
    if (twice) next.pop();
    const name = purposes.find(p => p[0] === key)[2];
    await exclusive(async () => {
      select.disabled = true;
      try {
        if (next.length) await api.write('PUT','/v1/routing/'+key,{bindings:next, ...(route ? {version:route.version} : {})});
        else if (route) await api.write('DELETE','/v1/routing/'+key);
        await load(next.length ? (twice ? '备用与主模型相同，只保留了主模型。' : '已保存「'+name+'」的模型。') : '「'+name+'」已改回'+(background.includes(key)?'只用设备上的本地模型。':'自动选择。'));
      } catch (err) {
        if (active()) render();
        throw err;
      }
    });
  }

  function card(a, index) {
    const [,logo,tone] = providers[a.adapter], models = accountModels(a);
    const state = a.status === 'ok' ? 'on' : ['invalid','unreachable'].includes(a.status) ? 'bad' : '';
    const url = cloudUrl(a.base_url || providers[a.adapter][3]);
    if (!a.id) return `<div class="v6card new" data-card="${index}" role="button" tabindex="0" aria-label="配置 ${esc(a.label)}">
      <span class="v6logo ${tone}">${logo}</span><div><b>${esc(a.label)}</b><small class="muted">${a.adapter==='cloudflare'?'按意思查找过去的对话':esc(url.replace('https://','') || '自填 HTTPS 地址')}</small></div>${ic('plus',15)}</div>`;
    const note = quota(a), cf = a.adapter === 'cloudflare';
    const monthly = monthlyLimits(limits,a.id);
    const spend = monthly.length===1 && monthly[0].spent != null ?
      '本月 '+monthly[0].spent+' '+monthly[0].unit.toUpperCase() : '';
    return `<div class="v6card on ${state==='bad'?'err':''}" data-card="${index}" role="button" tabindex="0">
      <div class="v6h"><span class="v6logo ${tone}">${logo}</span><b>${esc(a.label)}</b>
      <span class="v6st ${state}"><i></i>${statusText[a.status]}</span></div>
      <dl class="v6kv"><dt>${cf?'Account ID':'Base URL'}</dt><dd>${esc((cf?accountId(url):url) || '地址已隐藏')}</dd>
      <dt>${cf?'API 令牌':'API Key'}</dt><dd class="mono">${esc(shownHint(a.masked_hint))}</dd>
        <dt>模型</dt><dd>${cf?'Qwen3 向量模型':models.filter(m=>m.enabled).length+' / '+models.length+' 个启用'}</dd>
        <dt>用途</dt><dd>${cf?'语义搜索':esc(inUse(a).map(key => purposes.find(p => p[0] === key)?.[2] || key).join('、') || (profiles?'未指定路由':'暂无数据'))}</dd></dl>
      ${note}
      <div class="v6f"><span class="small muted">${esc(a.kind==='instance'?'实例共享 · 只读':spend)}</span>
        <span class="v6who">${ownBots(a).slice(0,4).map(b=>av(live.keyOf[b.id],true)).join('')}</span>
        <span class="v6ic">${a.kind==='user'?`${button('probe','测试')}`:''}
          <button class="iconbtn sm" aria-label="配置 ${esc(a.label)}">${ic('gear',13)}</button></span></div></div>`;
  }
  function localCard(d, index) {
    return `<div class="v6card" data-card="${index}" tabindex="0" role="button"><div class="v6h">
      <span class="v6logo teal">本</span><b>${esc(d.name)}</b><span class="v6st ${d.status==='online'?'on':''}"><i></i>${d.status==='online'?'设备在线':'设备离线'}</span></div>
      <dl class="v6kv"><dt>Ollama</dt><dd>${d.ollama===true?'已检测到程序':d.ollama===false?'未检测到':'设备未提供信息'}</dd>
      <dt>模型</dt><dd>由设备端配置</dd></dl><div class="v6f"><button class="link small">查看配置</button></div></div>`;
  }
  function cloudCards() {
    return accounts.concat(presets.filter(p=>!accounts.some(a=>a.kind==='user' && a.adapter===p.adapter &&
      (p.adapter!=='openai_compat' || a.label===p.label))));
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
      ${tab==='cloud' ? (accounts.length ? `<div class="v6grid have">${accounts.map(card).join('')}</div>` : '') +
        `<h3 class="v6more">可以接入</h3><div class="v6grid slim">${cloud.slice(accounts.length).map((a,i)=>card(a,accounts.length+i)).join('')}</div>` :
        `<div class="v6grid">${!local ? '正在读取设备…' :
        local.map(localCard).join('') || (note?'':'暂无已登记的个人设备。')}</div>`}`;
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
      '<p class="small muted">网关经设备连接调用本地模型，地址和模型名在设备端配置。检测到程序仅表示已安装。</p>',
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
        ${info.training?'<span class="v6cap">内容会被用于训练</span>':''}
        ${info.context_window ? `<span class="v6cap">上下文 ${esc(info.context_window)}</span>` : ''}
        ${known?'':`<span class="small muted">${live.me?.is_admin?'':'待管理员登记'}</span>`}</span></div>
        ${!known && live.me?.is_admin?`<button type="button" class="btn sm2" data-register="${i-registered.length}">登记</button>`:''}</div>`;
    }).join('') || '<div class="v6m small muted">暂无匹配模型</div>';
  }
  const reread = async () => { catalog = (await api.get('/v1/models')).filter(modelValid) };
  async function probe(a) {
    const result = await api.write('POST','/v1/providers/'+a.id+'/test',{});
    if (!['ok','invalid','unreachable'].includes(result?.status) || !Array.isArray(result.models)) throw Error();
    const names = result.models.filter(m => typeof m==='string' && /^[a-zA-Z0-9@_.:/-]{1,128}$/.test(m));
    probes.set(a.id,[...new Set(names)]);
    a.status = result.status;
    if (a.adapter==='opencode_go') await reread();
    if (a.status==='ok' && a.adapter==='cloudflare') return '连接正常，过去的对话会在后台建立索引。';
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
    const own = a.kind !== 'instance', existing = !!a.id, cf = a.adapter === 'cloudflare';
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
       ${cf?`<label class="v5f"><span>Account ID</span><input name="endpoint" class="field mono" value="${esc(accountId(url))}" maxlength="64" autocomplete="off" spellcheck="false" placeholder="32 位字母和数字">
       <small class="muted">在 Cloudflare 的 Workers AI 页面点「Use REST API」，可以创建令牌并复制 Account ID。</small></label>
       <p class="small muted">记忆、对话摘要和搜索内容会发给 Cloudflare 计算向量。它承诺不保留、不用于训练。连接不上时自动改用关键词查找。</p>`:
       `<label class="v5f"><span>Base URL</span><input name="endpoint" type="url" class="field" value="${esc(url)}" placeholder="${esc(providers[a.adapter][3] || 'https://…/v1')}" autocomplete="off" ${disabled}>
       <small class="muted">${a.base_url&&!url?'原地址已隐藏。更改地址须重新输入密钥。':a.adapter==='openai_compat'?'填写服务商提供的 HTTPS 地址。':'留空使用官方默认地址。'}</small></label>`}
       ${own?`<label class="v5f"><span>${cf?'API 令牌':'API Key'}</span><input name="apiKey" class="field" type="password" autocomplete="new-password" placeholder="${existing?'已配置，留空保持原值':cf?'粘贴 API 令牌':'粘贴 API Key'}"><small class="muted">密钥由网关加密保存。更换地址时须重新输入。</small></label>`:
          '<span class="small muted">实例共享账号。连接由管理员管理，模型开关只影响自己。</span>'}
       ${cf?'':limit?`<label class="v5f"><span>月度上限 · ${limit.unit.toUpperCase()}</span><input class="field" name="amount" inputmode="decimal" value="${esc(limit.amount)}"><small class="muted">达到上限时${actions[limit.action] || '沿用现有规则'}</small></label>`:
          pending('月度上限',!limits?'读取失败':monthly.length?'在用量中管理':'未设单独上限')}
       ${a.adapter==='deepseek'?`<div class="v5f"><span>计价时段</span>${meter||'<p class="small muted v6phase">网关计价</p>'}</div>`:''}
       ${a.adapter==='opencode_go'?`<div class="v5f"><span>额度</span>${meter||'<p class="small muted v6phase">暂无额度数据</p>'}</div>`:''}
       <label class="v5f"><span>备注（可选）</span><textarea name="note" class="kta" rows="2" maxlength="500" ${disabled} placeholder="例如：实验室共用，月底结算">${esc(a.note||'')}</textarea></label>
       ${existing?`${own?`<div class="v6btns">${button('test',ic('play',13)+' 测试连接')}${cf?'':button('list',ic('upload',13)+' 获取模型列表')}</div>`:''}
       <div ${cf?'hidden':''}><div class="v6mh"><b class="small">管理模型</b><label class="ksearch">${ic('searchS',12)}<input name="filter" type="search" placeholder="搜索模型 ID 或名称"></label></div>
       <div class="v6ms"></div><div data-register-form></div>
       <div class="v5f"><span>谁在用</span><div class="v5tags">${ownBots(a).map(b=>`<span class="pill2">${esc(b.name)}</span>`).join('') || '<span class="small muted">暂无直接绑定的 Bot</span>'}</div></div></div>`:
         `<small class="muted">保存后将由网关测试连接${cf?'':'并读取模型列表'}。</small>`}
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
    const edits = () => accountEdit(a,field('label').value,field('endpoint').value,field('apiKey').value,field('note').value);
    async function apply(action) {
      if (!own || !active() || drawer?.el !== el) return;
      if (requested && requested !== action) { clearProof(); return say('请重新确认本次操作。') }
      const remove = action==='revoke';
      if (remove && (!existing || (!requested && !await uiAsk('撤销这个供应商账号？相关模型将不再可用。', '撤销账号', true)))) return;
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
              (edit.body.note!==undefined && saved.note!==edit.body.note) ||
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
    // Only an administrator sees this. The catalog is shared by every user of the instance.
    function registerForm(name) {
      const holder = el.querySelector('[data-register-form]');
      holder.innerHTML = `<div class="v5f" data-entry="${esc(name)}"><b class="small">登记 ${esc(name)}</b>
        <div class="v5tags">${Object.entries(captions).map(([key,text])=>`<label class="v5ck"><input type="checkbox" name="cap" value="${key}"
          ${key==='tools'||key==='json'?'checked':''}>支持${text}</label>`).join('')}</div>
        <label class="v5f"><span>上下文长度（token，可选）</span><input class="field" name="window" inputmode="numeric" placeholder="例如 128000"></label>
        <small class="muted">登记后，这个实例的所有用户都能使用此模型。请按服务商的说明勾选。</small>
        <div class="v6btns">${button('register','确认登记')}${button('register-close','取消')}</div></div>`;
      holder.scrollIntoView({block:'nearest'});
    }
    async function register() {
      const entry = el.querySelector('[data-entry]'), name = entry.dataset.entry;
      const size = entry.querySelector('[name=window]').value.trim();
      if (size && !(/^\d+$/.test(size) && +size >= 1024 && +size <= 2000000)) return say('上下文长度应为 1024 至 2000000 的整数。');
      const body = Object.fromEntries([...entry.querySelectorAll('[name=cap]')].map(c=>[c.value,c.checked]));
      if (size) body.context_window = Number(size);
      const path = '/admin/v1/models/'+a.adapter+'/'+encodeURIComponent(name);
      try { await api.write('PUT',path,body) }
      catch (err) {
        if (!err.verify) throw err;
        if (!await ctx.stepUp() || !active() || drawer?.el !== el) return say('已取消验证，没有登记。');
        await api.write('PUT',path,body);
      }
      await reread();
      entry.remove();
      say('已登记 '+name+'。');
      list();
      render();
    }
    el.onclick = e => {
      const wanted = e.target.closest('[data-register]');
      if (wanted && !busy) {
        const known = accountModels(a);
        return registerForm((probes.get(a.id) || []).filter(id=>!known.some(m=>m.model===id))[Number(wanted.dataset.register)]);
      }
      const action = e.target.closest('[data-model]')?.dataset.model;
      if (busy || !action) return;
      if (action==='register-close') return el.querySelector('[data-register-form]').replaceChildren();
      if (action==='register') return void exclusive(register);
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
        say(cf ? '正在测试连接…' : '正在读取供应商模型…');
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
    if (action==='search') return configure(cloudCards().find(a=>a.adapter==='cloudflare' && a.kind!=='instance'),e.target.closest('button'));
    if (action==='formulas') return formulaDrawer(e.target.closest('button'));
    if (action==='try-search' || action==='try-formulas' || action==='try-arxiv') {
      close();
      const service = action.slice(4), cloudflare = accounts.find(a=>a.adapter==='cloudflare' && a.kind==='user');
      return void exclusive(async () => {
        e.target.closest('button').textContent = '测试中…';
        try { render(await (service==='search' ? probe(cloudflare) : attempt(service))) }
        catch (err) { render(); throw err }
      });
    }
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
    const select = e.target.closest('[data-use]');
    if (select && !busy && profiles) void setUse(select);
  };
  void load('', false);
  return detach;
}
